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
        H[(Lakebase: conversations and votes)]
    end

    subgraph OUT[What the user sees]
        R[Gap report]
        A[Chat agent in a Databricks App]
    end

    D -->|serverless pipeline| P
    P -->|ai_prep_search| K
    K --> X
    I -->|GitHub search API| T
    X --> C
    T --> C
    C --> V
    V --> G
    G -.-> R
    G -.-> A
    X --> A
    A <-.-> H

    classDef planned stroke-dasharray: 5 5
    class R,H planned
```

Solid boxes and lines are built. Dashed ones are planned, or not merged yet: Lakebase is in [pull request #27](https://github.com/CauchyIO/thomas-assignment/pull/27). The compare step is built, but it does not have a successful run yet, so the `issue_gaps` table does not exist yet.

1. **Load:** a pipeline downloads the MLflow GenAI docs from GitHub and splits them into chunks for search. It also loads the 100 newest open issues about bugs or docs. If GitHub limits or fails the request for the issues, the pipeline waits and tries again, up to four times.
2. **Compare:** for each issue, a job finds the five most relevant docs chunks and asks a model for a label, with an exact quote as evidence. Code then checks that the page and the quote come from those chunks. If they do not, the label becomes `unsure`. If the docs miss information, there is nothing to quote, so the quote can be empty. The results go to the `issue_gaps` table.
3. **Chat:** a chat agent in a Databricks App answers questions from the docs.
4. **Report (planned):** list the pages with the most gaps, with links to the issues and the docs. The chat agent will also answer questions about these results.

| Label | Meaning |
|---|---|
| `answered` | The docs already answer the issue |
| `docs_gap` | The docs are wrong, or information is missing |
| `not_docs` | The issue is about the code, not the docs |
| `unsure` | The evidence is not good enough |

A label is a signal, not proof: a person still reads the issue before changing the docs.

### How the pipeline finds changes

![The ingest pipeline: docs_snapshot, pages, page_changes, page_documents, chunk_snapshot and chunks in a row, with issues as a separate table](images/pipeline.jpg)

Two views compare everything, and one view streams only the changes. The one that streams is in front of the slow AI step (`ai_prep_search`), so that step processes only changed pages.

| View | What it reads | How the changes are found |
|---|---|---|
| `docs_snapshot` | All docs pages, downloaded from GitHub | Databricks compares them with `pages`, and writes only the differences |
| `page_changes` | The change feed of `pages` | It gets only the changed pages |
| `chunk_snapshot` | All rows in `page_documents` | Databricks compares them with `chunks`, and writes only the differences |

On the first run, every page is new. A new `docs_commit` also changes every page, because the link to each page contains the commit. In both cases, all pages go through the AI step. If you run the pipeline again with the same commit, no pages do.

The `issues` table is separate from the docs. Every run loads it again in full.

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

## Build the index and compare the issues

The `refresh` job runs the pipeline, builds the search index, and compares the issues with the docs:

```bash
databricks bundle run refresh --profile docs-gap
```

The first build of the index can take 30 minutes, and the job does not wait for it. When the index is ready, run the command again, so that the comparison uses the full index.

## Chat with the docs

The chat is a web page in a Databricks App. It needs the search index from the previous step.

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

### Conversations and votes (not merged yet)

This part is in [pull request #27](https://github.com/CauchyIO/thomas-assignment/pull/27). It was tested on a laptop with a local Postgres database, but not yet with Lakebase.

**Conversations:** the chat page saves conversations in Lakebase, the Postgres database of Databricks, so they are still there after a restart. In the chat, users see only their own conversations. The owner of the Lakebase project can read all of them.

The deploy creates the Lakebase project `docs-gap`. Free Edition permits one Lakebase project for each account, so the deploy fails if you already have another one. The database stops after 5 minutes without use, and the next message starts it again.

**Votes:** every answer has a thumbs up and a thumbs down. Each vote is saved as `user_feedback` on the trace of that answer: `true` for up, `false` for down, with the email address of the user. To see the votes, open the **Traces** tab of the experiment. The database also keeps the votes, so the page shows them again after a reload.

The chat page cannot delete a conversation that has a vote. This is a fault in the chat page from Databricks.

To delete the project and all conversations permanently, stop the app and delete the project:

```bash
databricks apps stop docs-gap --profile docs-gap
databricks postgres delete-project projects/docs-gap --purge --profile docs-gap
```

Without `--purge`, Databricks keeps the project for some days, so that you can restore it. `databricks bundle destroy` also deletes the project without `--purge`.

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

See the [evaluation run of 24 December 2026](https://dbc-a5b41d13-92c0.cloud.databricks.com/?o=7474649083383934#job/242859716114258/run/302565610527183). You need access to the workspace to open it.

## Status

The [project board](https://github.com/users/thms317/projects/1/views/2) and the [issues](https://github.com/CauchyIO/thomas-assignment/issues) show the plan and the progress. Images in the docs are not loaded, only the text.

## Credits

Based on [native-db-rag](https://github.com/revodatanl/native-db-rag) (MIT license), my open-source project to chat with a Confluence wiki.
