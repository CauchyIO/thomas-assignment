"""An agent with one tool, `search_docs`, that answers questions from the MLflow docs."""

import os

import mlflow
from databricks.sdk import WorkspaceClient
from databricks_langchain import ChatDatabricks
from langchain.agents import create_agent
from langchain.tools import tool

mlflow.langchain.autolog()

SYSTEM_PROMPT = """You answer questions about MLflow from its docs.
Always call search_docs before answering, even if you expect no results. If the results look thin, search again with a reformulated query.
Answer only from the results. End with "Sources:" and the full link of each page you used, copied from the results.
Do not use citation markers such as 【0†L1-L5】.
If the results do not contain the answer, reply only: The docs do not contain this."""

w = WorkspaceClient()


@tool
def search_docs(query: str) -> list[dict]:
    """Search the MLflow docs for passages relevant to a query."""
    response = w.vector_search_indexes.query_index(
        index_name=os.environ["VECTOR_SEARCH_INDEX"],
        columns=["chunk_to_retrieve", "path"],
        query_text=query,
        query_type="HYBRID",
        num_results=5,
    )
    rows = response.result.data_array if response.result else None
    return [{"text": text, "link": link} for text, link, _score in rows or []]


agent = create_agent(
    model=ChatDatabricks(model="system.ai.gpt-oss-120b", use_ai_gateway=True),
    tools=[search_docs],
    system_prompt=SYSTEM_PROMPT,
)
