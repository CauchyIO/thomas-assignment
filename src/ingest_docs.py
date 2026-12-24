# Databricks notebook source
# MAGIC %md
# MAGIC # Ingest docs
# MAGIC
# MAGIC Downloads the MLflow docs from GitHub and turns them into chunks for the vector index:
# MAGIC
# MAGIC - `pages`: one row per page, with its Markdown as it is on GitHub and a link that is
# MAGIC   pinned to the docs commit.
# MAGIC - `page_documents`: every page with its chunks from `ai_prep_search`.
# MAGIC - `chunks`: one row per chunk, the vector index's source.
# MAGIC
# MAGIC Every run downloads all pages, but Auto CDC writes only the differences to `pages`.
# MAGIC `page_documents` streams the change feed of `pages`, so only new and changed pages go
# MAGIC through `ai_prep_search`, and removed pages disappear. `chunks` follows in the same
# MAGIC way, so the index embeds only the chunks that changed.

# COMMAND ----------

# The local pyspark is older than the runtime of the pipeline and has no pipelines module.
from pyspark import pipelines as dp  # ty: ignore[missing-module-member]
from pyspark.sql import DataFrame
from pyspark.sql import functions as F
from pyspark.sql.functions import udf

docs_commit = spark.conf.get("docs_commit")

DOCS_DIR = "docs/docs/genai/"

# ai_prep_search has no Python binding, so it goes through F.expr. It returns two
# texts per chunk: chunk_to_embed (for the index) and chunk_to_retrieve (for the
# model). CHUNKS is the part of its output this pipeline keeps.
CHUNKS = "array<struct<chunk_position: int, chunk_to_embed: string, chunk_to_retrieve: string>>"


@udf("array<struct<id: string, content: string>>")
def download_docs(commit: str) -> list[tuple[str, str]]:
    """Download the repository at a commit and return the path and the text of every docs page."""
    import tarfile
    import urllib.request

    url = f"https://codeload.github.com/mlflow/mlflow/tar.gz/{commit}"
    pages = []
    with urllib.request.urlopen(url, timeout=60) as response, tarfile.open(fileobj=response, mode="r|gz") as archive:
        for file in archive:
            # Every path in the archive starts with a folder for the repository.
            path = file.name.partition("/")[2]
            if path.startswith(DOCS_DIR) and path.endswith(".mdx") and (page := archive.extractfile(file)):
                pages.append((path, page.read().decode()))
    if not pages:
        # Without this check, an empty download would delete every page.
        raise ValueError(f"No docs pages in {DOCS_DIR} at commit {commit}")
    return pages


@dp.temporary_view()
def docs_snapshot() -> DataFrame:
    """Return every docs page at the pinned commit."""
    lines = F.split("content", "\n")
    first_heading = F.get(F.filter(lines, lambda line: line.startswith("# ")), 0)
    file_name = F.substring_index(F.substring_index("id", "/", -1), ".mdx", 1)
    return (
        spark.range(1)
        .select(F.inline(download_docs(F.lit(docs_commit))))
        .withColumn("heading", first_heading)
        .select(
            "id",
            # A page without a heading gets its file name.
            F.coalesce(F.expr("trim(substr(heading, 3))"), file_name).alias("title"),
            F.concat(F.lit(f"https://github.com/mlflow/mlflow/blob/{docs_commit}/"), "id").alias("web_url"),
            "content",
        )
    )


dp.create_streaming_table(
    "pages",
    comment="One row per MLflow docs page, with a link pinned to the docs commit.",
    table_properties={"delta.enableChangeDataFeed": "true"},
)
dp.create_auto_cdc_from_snapshot_flow(target="pages", source="docs_snapshot", keys=["id"])


@dp.temporary_view()
def page_changes() -> DataFrame:
    """Chunk each changed page; a removed page gets no content, which makes it a delete."""
    return (
        spark.readStream.option("readChangeFeed", "true")
        .table("pages")
        .where("_change_type != 'update_preimage'")
        .select(
            "id",
            "title",
            F.col("web_url").alias("path"),
            F.when(F.col("_change_type") != "delete", F.col("content")).alias("content"),
            "_commit_version",
        )
        .withColumn("chunks", F.variant_get(F.expr("ai_prep_search(content)"), "$.document.contents", CHUNKS))
    )


dp.create_streaming_table("page_documents", comment="Current pages as Markdown, with their chunks.")
dp.create_auto_cdc_flow(
    target="page_documents",
    source="page_changes",
    keys=["id"],
    sequence_by="_commit_version",
    apply_as_deletes="content IS NULL",
    except_column_list=["_commit_version"],
)


@dp.temporary_view()
def chunk_snapshot() -> DataFrame:
    """Explode every document's chunks into rows with a stable id."""
    return (
        spark.read.table("page_documents")
        .select("id", "path", F.explode("chunks").alias("chunk"))
        .select(
            F.concat_ws("-", "id", "chunk.chunk_position").alias("chunk_id"),
            "path",
            "chunk.chunk_to_embed",
            "chunk.chunk_to_retrieve",
        )
    )


# Every run compares chunk_snapshot with chunks: new chunks are inserted, changed ones
# updated, missing ones deleted, unchanged ones left alone.
dp.create_streaming_table(
    "chunks",
    comment="One row per chunk, the vector index's source.",
    table_properties={"delta.enableChangeDataFeed": "true"},
)
dp.create_auto_cdc_from_snapshot_flow(target="chunks", source="chunk_snapshot", keys=["chunk_id"])
