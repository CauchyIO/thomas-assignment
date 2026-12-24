# MLflow docs gap finder

MLflow has a large manual and many open issues on GitHub. To find out whether the docs cause a problem, a person must read every issue. This project does that first reading.

It is for the people who maintain the MLflow docs, and answers two questions:

1. Which docs pages should I fix first?
2. Which issues can I close with a link to the docs?

## How it works

```mermaid
flowchart TD
    subgraph SRC[GitHub: mlflow/mlflow]
        D[Docs pages]
        I[Open issues]
    end

    subgraph DBX[Databricks]
        P[pages table]
        K[chunks table]
        X[Search index]
        T[issues table]
        C[Compare each issue with the docs]
        V[Evidence check in code]
        G[issue_gaps table]
    end

    subgraph OUT[What the user sees]
        R[Gap report]
        A[Chat agent in the terminal]
    end

    D -->|serverless pipeline| P
    P -->|ai_prep_search| K
    K -.-> X
    I -->|GitHub search API| T
    X -.-> C
    T -.-> C
    C -.-> V
    V -.-> G
    G -.-> R
    G -.-> A
    X -.-> A

    classDef planned stroke-dasharray: 5 5
    class X,C,V,G,R,A planned
```

Solid boxes and lines work today. Dashed ones are planned.

1. **Load:** a pipeline downloads the MLflow GenAI docs from GitHub and splits them into chunks for search. It also loads the 100 newest open issues about bugs or docs. If GitHub limits or fails the request for the issues, the pipeline waits as long as GitHub asks and tries again, up to five times.
2. **Compare:** for each issue, find the most relevant docs pages and ask a model for a label, with an exact quote as evidence. Code then checks that the quote is really on the page.
3. **Report:** list the pages with the most gaps, with links to the issues and the docs. A chat agent answers questions about the same results.

| Label | Meaning |
|---|---|
| `answered` | The docs already answer the issue |
| `docs_gap` | The docs are wrong, or information is missing |
| `not_docs` | The issue is about the code, not the docs |
| `unsure` | The evidence is not good enough |

A label is a signal, not proof: a person still reads the issue before changing the docs.

## Run it

You need the [Databricks CLI](https://docs.databricks.com/dev-tools/cli/install) and a workspace. Databricks Free Edition is enough.

1. In `databricks.yml`, set `host` to your workspace and `catalog` to a catalog that exists there.
2. Log in, deploy, and load the docs:

```bash
databricks auth login --host <your-workspace-url> --profile docs-gap
databricks bundle deploy --profile docs-gap
databricks bundle run ingest --profile docs-gap
```

The result is a `pages` table with 237 docs pages, a `chunks` table, and an `issues` table with 100 issues. To load a newer version of the docs, change `docs_commit` in `databricks.yml`, then deploy and run again.

## Check the code

You need [uv](https://docs.astral.sh/uv/). These commands run on your laptop, without a workspace:

```bash
uv sync
uv run ruff check .
uv run ruff format --check .
uv run ty check
uv run pydoclint src
```

## Status

The [issues](https://github.com/CauchyIO/thomas-assignment/issues) show the plan and the progress. Images in the docs are not loaded, only the text.

## Credits

Based on [native-db-rag](https://github.com/revodatanl/native-db-rag) (MIT license), my open-source project to chat with a Confluence wiki.
