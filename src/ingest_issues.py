# Databricks notebook source
# MAGIC %md
# MAGIC # Ingest issues
# MAGIC
# MAGIC Loads the 100 newest open MLflow issues with the label `bug` or `area/docs` from the
# MAGIC GitHub search API into `issues`: one row per issue.

# COMMAND ----------

from pyspark import pipelines as dp
from pyspark.sql import DataFrame

from docs_gap.github import search_issues

SCHEMA = "number int, title string, url string, body string, labels array<string>, created_at string"


@dp.materialized_view(comment="The newest open MLflow issues about bugs and docs.")
def issues() -> DataFrame:
    """Turn the issues into rows."""
    rows = [
        (i["number"], i["title"], i["html_url"], i["body"], [label["name"] for label in i["labels"]], i["created_at"])
        for i in search_issues("repo:mlflow/mlflow is:issue is:open label:bug,area/docs")
    ]
    return spark.createDataFrame(rows, SCHEMA)
