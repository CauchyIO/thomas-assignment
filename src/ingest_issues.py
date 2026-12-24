# Databricks notebook source
# MAGIC %md
# MAGIC # Ingest issues
# MAGIC
# MAGIC Loads the 100 newest open MLflow issues with the label `bug` or `area/docs` from the
# MAGIC GitHub search API into `issues`: one row per issue.

# COMMAND ----------

import requests

# The local pyspark is older than the runtime of the pipeline and has no pipelines module.
from pyspark import pipelines as dp  # ty: ignore[missing-module-member]
from pyspark.sql import DataFrame

SCHEMA = "number int, title string, url string, body string, labels array<string>, created_at string"


@dp.materialized_view(comment="The newest open MLflow issues about bugs and docs.")
def issues() -> DataFrame:
    """Get the issues in one request."""
    response = requests.get(
        "https://api.github.com/search/issues",
        params={
            "q": "repo:mlflow/mlflow is:issue is:open label:bug,area/docs",
            "sort": "created",
            "per_page": 100,
        },
        timeout=30,
    )
    response.raise_for_status()
    rows = [
        (i["number"], i["title"], i["html_url"], i["body"], [label["name"] for label in i["labels"]], i["created_at"])
        for i in response.json()["items"]
    ]
    return spark.createDataFrame(rows, SCHEMA)
