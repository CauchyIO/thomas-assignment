# Databricks notebook source
# MAGIC %md
# MAGIC # Evaluate
# MAGIC
# MAGIC Scores what the agent finds and what it answers, on a fixed set of questions.
# MAGIC
# MAGIC On the first run, `generate_evals_df` writes the questions from a sample of the docs
# MAGIC pages. Each question comes with the facts that a right answer contains, and with the
# MAGIC page it was written from. They are stored as an MLflow evaluation dataset, the table
# MAGIC `evaluation_questions`. Later runs use the same questions, so you can compare the scores
# MAGIC of two runs. To get new questions, drop the table.

# COMMAND ----------

import os

import mlflow
from databricks.agents.evals import generate_evals_df
from mlflow.entities import SpanType, Trace
from mlflow.genai.datasets import create_dataset, get_dataset
from mlflow.genai.scorers import (
    Correctness,
    Guidelines,
    RelevanceToQuery,
    RetrievalGroundedness,
    RetrievalRelevance,
    RetrievalSufficiency,
    scorer,
)
from pyspark.sql import functions as F

catalog = dbutils.widgets.get("catalog")
schema = dbutils.widgets.get("schema")
num_questions = int(dbutils.widgets.get("num_questions"))
# Not the model that answers: a model that judges itself prefers its own answers.
judge = f"databricks:/{dbutils.widgets.get('judge_model')}"

# The agent reads these two, so they must be set before its import below.
os.environ["LLM_MODEL"] = dbutils.widgets.get("llm_model")
os.environ["VECTOR_SEARCH_INDEX"] = f"{catalog}.{schema}.chunks_index"
# The experiment of the chat, so the scores are next to its traces.
mlflow.set_experiment(experiment_id=dbutils.widgets.get("experiment_id"))

# COMMAND ----------

questions_table = f"{catalog}.{schema}.evaluation_questions"
if not spark.catalog.tableExists(questions_table):
    pages = (
        spark.table(f"{catalog}.{schema}.page_documents")
        # A page with almost no text gives a placeholder instead of a question.
        .where(F.length("content") >= 500)
        .select("content", F.col("path").alias("doc_uri"))
        .orderBy(F.rand(seed=42))
        .limit(num_questions)
    )
    questions = generate_evals_df(
        pages,
        num_evals=num_questions,
        agent_description="A chat assistant that answers questions about MLflow from the MLflow docs.",
        # A question that repeats the words of its page is too easy to find.
        question_guidelines="Ask as an MLflow user who has not read the page: in their own words, not the page's.",
    )
    create_dataset(name=questions_table).merge_records(questions)
dataset = get_dataset(name=questions_table)

# COMMAND ----------

from docs_gap.agent import agent  # noqa: E402


def answer(messages: list[dict]) -> str:
    """Ask the agent one question; autolog records the trace that the scorers read."""
    return agent.invoke({"messages": messages})["messages"][-1].text


@scorer
def source_page_found(expectations: dict, trace: Trace) -> bool | None:
    """Check in code, without a judge, that search_docs found the page the question was written from."""
    expected = {page["doc_uri"] for page in (expectations or {}).get("expected_retrieved_context") or []}
    searches = trace.search_spans(span_type=SpanType.RETRIEVER)  # ty: ignore[invalid-argument-type]
    found = {hit["link"] for search in searches for hit in search.outputs or []}
    return bool(expected & found) if expected else None


results = mlflow.genai.evaluate(
    data=dataset,
    predict_fn=answer,
    scorers=[
        # The search: the right page, relevant passages, and enough in them to answer.
        source_page_found,
        RetrievalRelevance(model=judge),
        RetrievalSufficiency(model=judge),
        # The evidence: the passages support the answer, and the answer links to its pages.
        RetrievalGroundedness(model=judge),
        Guidelines(
            name="cites_sources",
            guidelines="The response links to the docs pages it used, or says that the docs do not contain the answer.",
            model=judge,
        ),
        # The answer: about the question, and with the expected facts.
        RelevanceToQuery(model=judge),
        Correctness(model=judge),
    ],
)
print(results.metrics)

# One failed score does not stop the run. A scorer that fails on every question has a wrong setting,
# such as a judge model that the workspace does not allow, so then the job must fail.
errors = results.tables["eval_results"].filter(like="/error_message")
broken = errors.columns[errors.notna().all()]
if len(broken):
    raise RuntimeError(f"No scores from {list(broken)}. The first error: {errors[broken[0]].iloc[0]}")
