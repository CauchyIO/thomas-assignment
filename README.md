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
        A[Chat agent in a Databricks App]
    end

    D -->|serverless pipeline| P
    P -->|ai_prep_search| K
    K --> X
    I -->|GitHub search API| T
    X -.-> C
    T -.-> C
    C -.-> V
    V -.-> G
    G -.-> R
    G -.-> A
    X --> A

    classDef planned stroke-dasharray: 5 5
    class C,V,G,R planned
```

Solid boxes and lines work today. Dashed ones are planned.

1. **Load:** a pipeline downloads the MLflow GenAI docs from GitHub and splits them into chunks for search. It also loads the 100 newest open issues about bugs or docs. If GitHub limits or fails the request for the issues, the pipeline waits and tries again, up to four times.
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

You need the [Databricks CLI](https://docs.databricks.com/dev-tools/cli/install), [uv](https://docs.astral.sh/uv/), and a workspace. Databricks Free Edition is enough.

1. In `databricks.yml`, set `host` to your workspace and `catalog` to a catalog that exists there.
2. Log in, deploy, and load the docs:

```bash
databricks auth login --host <your-workspace-url> --profile docs-gap
databricks bundle deploy --profile docs-gap
databricks bundle run ingest --profile docs-gap
```

The result is a `pages` table with 237 docs pages, a `chunks` table, and an `issues` table with 100 issues. To load a newer version of the docs, change `docs_commit` in `databricks.yml`, then deploy and run again.

## Chat with the docs

The chat is a web page in a Databricks App. First build the search index. On the first run, this can take 30 minutes:

```bash
databricks bundle run refresh --profile docs-gap
```

The app has its own identity, a service principal. Let it use your catalog. `databricks apps get docs-gap` shows its `service_principal_client_id`:

```sql
GRANT USE CATALOG ON CATALOG <catalog> TO `<service-principal-client-id>`;
```

Then start the app. The command shows the link to the chat page:

```bash
databricks bundle run chat --profile docs-gap
```

At the first start, the app downloads the chat page from GitHub and npm, so the workspace must allow both. On Free Edition, an app stops after 24 hours. Run the command again to start it.

Each answer ends with links to the docs pages. If the docs do not have the answer, the chat says so. The experiment in Databricks shows the searches behind each answer.

## Check the code

You need [uv](https://docs.astral.sh/uv/). These commands run on your laptop, without a workspace:

```bash
uv sync
uv run ruff check .
uv run ruff format --check .
uv run ty check
uv run pydoclint src
```

## Score the answers

```bash
databricks bundle run evaluate --profile docs-gap
```

The `evaluate` job asks the agent 10 questions and scores the results. Run it after the search index is ready. On the first run, a Databricks service writes the questions from a sample of the docs pages, and stores them in the `evaluation_questions` table. Later runs use the same questions, so you can compare two runs. The scores are in the experiment in Databricks:

| Part | Scores |
|---|---|
| Search | `source_page_found`, `retrieval_relevance`, `retrieval_sufficiency` |
| Evidence | `retrieval_groundedness`, `cites_sources` |
| Answer | `relevance_to_query`, `correctness` |

Code calculates `source_page_found`. A model, `judge_model` in `databricks.yml`, gives all the other scores. **No person tested this judge model**, so read some of its verdicts before you trust the numbers. The questions are also not from real users, and with only 10 of them, a small difference between two runs means nothing.

## Status

The [issues](https://github.com/CauchyIO/thomas-assignment/issues) show the plan and the progress. Images in the docs are not loaded, only the text.

## Credits

Based on [native-db-rag](https://github.com/revodatanl/native-db-rag) (MIT license), my open-source project to chat with a Confluence wiki.
