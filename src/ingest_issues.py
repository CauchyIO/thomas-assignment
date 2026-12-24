# Databricks notebook source
# MAGIC %md
# MAGIC # Ingest issues
# MAGIC
# MAGIC Loads the 100 newest open MLflow issues with the label `bug` or `area/docs` from the
# MAGIC GitHub search API into `issues`: one row per issue.
# MAGIC
# MAGIC After a rate limit or a temporary failure, it waits and tries again. If GitHub still gives
# MAGIC no complete answer after five tries, the run fails and `issues` keeps its old rows.

# COMMAND ----------

import time

import requests
from pyspark import pipelines as dp
from pyspark.sql import DataFrame

SCHEMA = "number int, title string, url string, body string, labels array<string>, created_at string"

MAX_TRIES = 5
# GitHub uses both for rate limits. A public search needs no permission, so 403 means nothing else here.
RATE_LIMITED = {403, 429}


def wait_seconds(response: requests.Response, attempt: int) -> float:
    """Decide how long to wait; for a rate limit, follow the order in GitHub's guidelines."""
    if response.status_code not in RATE_LIMITED:
        return 2**attempt
    headers = response.headers
    if "retry-after" in headers:
        return int(headers["retry-after"])
    if headers.get("x-ratelimit-remaining") == "0":
        return max(int(headers["x-ratelimit-reset"]) - time.time(), 0) + 1
    return 60 * 2**attempt


def search_issues() -> list[dict]:
    """Get the issues in one request, and try again when GitHub gives no complete answer."""
    problem = ""
    for attempt in range(MAX_TRIES):
        try:
            response = requests.get(
                "https://api.github.com/search/issues",
                params={
                    "q": "repo:mlflow/mlflow is:issue is:open label:bug,area/docs",
                    "sort": "created",
                    "per_page": 100,
                },
                timeout=30,
            )
        except (requests.ConnectionError, requests.Timeout) as error:
            problem, wait = repr(error), 2**attempt
        else:
            if response.status_code in RATE_LIMITED or response.status_code >= 500:
                problem = f"HTTP {response.status_code}"
            else:
                response.raise_for_status()  # Another error is a mistake in the request, so do not try again.
                result = response.json()
                if not result["incomplete_results"]:
                    return result["items"]
                problem = "the search ran out of time and is not complete"  # This has status 200.
            wait = wait_seconds(response, attempt)
        if attempt < MAX_TRIES - 1:
            print(f"Try {attempt + 1} of {MAX_TRIES} failed: {problem}. Waiting {wait:.0f} seconds.")
            time.sleep(wait)
    raise RuntimeError(f"No complete answer from GitHub after {MAX_TRIES} tries. Last problem: {problem}")


@dp.materialized_view(comment="The newest open MLflow issues about bugs and docs.")
def issues() -> DataFrame:
    """Turn the issues into rows."""
    rows = [
        (i["number"], i["title"], i["html_url"], i["body"], [label["name"] for label in i["labels"]], i["created_at"])
        for i in search_issues()
    ]
    return spark.createDataFrame(rows, SCHEMA)
