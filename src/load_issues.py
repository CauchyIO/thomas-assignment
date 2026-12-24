"""Load open MLflow issues from the GitHub GraphQL API into a JSON Lines file.

Runs on a laptop, because Databricks Free Edition blocks many outside websites:

    python3 src/load_issues.py --limit 50

The token comes from GITHUB_TOKEN, or else from the GitHub CLI (`gh auth login`).

After each page, the position and the issues so far go to a progress file next to the
output. If the run stops, the same command continues from the saved page. A complete run
writes the output, one line per issue number, and removes the progress file.
"""

import argparse
import json
import logging
import os
import re
import subprocess
import sys
import time
from collections.abc import Mapping
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

API_URL = "https://api.github.com/graphql"
LABELS = ("bug", "area/docs")
MAX_TRIES = 5
DEFAULT_OUTPUT = Path(__file__).parent.parent / "scratch" / "issues.jsonl"

# The query leaves out the author, because the loader does not save user names.
QUERY = """
query($label: String!, $first: Int!, $after: String) {
  repository(owner: "mlflow", name: "mlflow") {
    issues(states: OPEN, labels: [$label], first: $first, after: $after,
           orderBy: {field: CREATED_AT, direction: DESC}) {
      pageInfo { hasNextPage endCursor }
      nodes {
        number title url body createdAt updatedAt
        comments { totalCount }
        labels(first: 50) { nodes { name } }
      }
    }
  }
}
"""

CODE = re.compile(r"(```.*?(?:```|\Z)|`[^`\n]*`)", re.DOTALL)
# Not a mention: an email address, a decorator such as @mlflow.trace, a package such as @mlflow/core.
MENTION = re.compile(r"(?<![\w/.@])@[A-Za-z0-9][A-Za-z0-9-]*(?![\w/(-]|\.\w)")
# The user name in a home folder, for example in a stack trace.
HOME_FOLDER = re.compile(r"((?:/Users/|/home/|[A-Za-z]:\\Users\\))[^/\\\s\"'`]+")

log = logging.getLogger("load_issues")


class GitHubError(Exception):
    """The API gave an error that a retry cannot fix, or that stayed after the last try."""


def wait_seconds(headers: Mapping[str, str], attempt: int) -> float:
    """Follow GitHub's order: retry-after, then the reset time, then one minute and longer each time."""
    if retry_after := headers.get("retry-after"):
        return int(retry_after)
    # Every response has a reset time. It only matters when no requests are left.
    reset = headers.get("x-ratelimit-reset")
    if reset and headers.get("x-ratelimit-remaining") == "0":
        return max(int(reset) - time.time(), 0) + 1
    return 60 * 2 ** (attempt - 1)


def is_rate_limit(headers: Mapping[str, str], text: str) -> bool:
    """Tell a rate limit from a permission problem, because both can have status 403."""
    return "retry-after" in headers or headers.get("x-ratelimit-remaining") == "0" or "rate limit" in text.lower()


def call_api(api_url: str, token: str, variables: dict) -> dict:
    """Send the query and return its data. Retry rate limits, server errors and network errors."""
    request = Request(
        api_url,
        data=json.dumps({"query": QUERY, "variables": variables}).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    for attempt in range(1, MAX_TRIES + 1):
        headers: Mapping[str, str] = {}
        try:
            with urlopen(request, timeout=30) as response:
                headers = response.headers
                body = json.load(response)
            # A request over the limit can have status 200, with the error in the body.
            errors = body.get("errors")
            if not errors:
                return body["data"]
            problem = "; ".join(error.get("message", "unknown error") for error in errors)
            can_retry = any(error.get("type") == "RATE_LIMITED" for error in errors) or is_rate_limit(headers, problem)
        except HTTPError as error:
            headers = error.headers
            text = error.read().decode(errors="replace")
            problem = f"HTTP {error.code}: {text[:200]}"
            can_retry = error.code == 429 or error.code >= 500 or (error.code == 403 and is_rate_limit(headers, text))
        except (OSError, HTTPException, json.JSONDecodeError) as error:
            problem = f"No valid response: {error!r}"
            can_retry = True

        if not can_retry:
            raise GitHubError(problem)
        if attempt < MAX_TRIES:
            wait = wait_seconds(headers, attempt)
            log.warning("Try %d of %d failed (%s). Waiting %.0f seconds.", attempt, MAX_TRIES, problem, wait)
            time.sleep(wait)
    raise GitHubError(f"Stopped after {MAX_TRIES} tries. Last problem: {problem}")


def remove_user_names(text: str) -> str:
    """Replace the names in @mentions and home folders. In code, @ starts a decorator, so it stays."""
    parts = CODE.split(HOME_FOLDER.sub(r"\1user", text))
    parts[::2] = [MENTION.sub("@user", part) for part in parts[::2]]
    return "".join(parts)


def to_row(node: dict) -> dict:
    """Keep the fields that the issues table needs."""
    return {
        "number": node["number"],
        "title": remove_user_names(node["title"]),
        "url": node["url"],
        "body": remove_user_names(node["body"]),
        "labels": [label["name"] for label in node["labels"]["nodes"]],
        "comment_count": node["comments"]["totalCount"],
        "created_at": node["createdAt"],
        "updated_at": node["updatedAt"],
    }


def write_file(path: Path, text: str) -> None:
    """Replace the file in one step, so that a stop never leaves half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(text)
    temporary.replace(path)


def load(output: Path, limit: int, page_size: int, token: str, api_url: str = API_URL) -> None:
    """Load up to `limit` issues for each label, and continue from the progress file if there is one."""
    progress_file = output.with_name(output.name + ".progress")
    if progress_file.exists():
        progress = json.loads(progress_file.read_text())
        log.info("Continuing a stopped run with %d issues saved.", len(progress["issues"]))
    else:
        progress = {"labels": {}, "issues": {}}

    for label in LABELS:
        position = progress["labels"].setdefault(label, {"cursor": None, "loaded": 0, "has_next": True})
        if position["loaded"]:
            log.info("%s: %d issues were loaded before the stop.", label, position["loaded"])
        while position["has_next"] and position["loaded"] < limit:
            first = min(page_size, limit - position["loaded"])
            data = call_api(api_url, token, {"label": label, "first": first, "after": position["cursor"]})
            page = data["repository"]["issues"]
            # An issue can have both labels. Its number is the key, so it is saved once.
            progress["issues"].update({str(node["number"]): to_row(node) for node in page["nodes"]})
            position["cursor"] = page["pageInfo"]["endCursor"]
            position["has_next"] = page["pageInfo"]["hasNextPage"]
            position["loaded"] += len(page["nodes"])
            # One file holds the position and the data, so they always agree.
            write_file(progress_file, json.dumps(progress))
            log.info("%s: saved a page, %d issues loaded.", label, position["loaded"])

    rows = sorted(progress["issues"].values(), key=lambda row: row["number"])
    write_file(output, "".join(json.dumps(row) + "\n" for row in rows))
    progress_file.unlink(missing_ok=True)
    log.info("Done: %d different issues in %s.", len(rows), output.name)


def get_token() -> str:
    """Read the token from the environment, or else from the GitHub CLI."""
    if token := os.environ.get("GITHUB_TOKEN"):
        return token
    return subprocess.run(["gh", "auth", "token"], check=True, capture_output=True, text=True).stdout.strip()


def main() -> None:
    """Read the options and load the issues."""
    parser = argparse.ArgumentParser(description="Load open MLflow issues into a JSON Lines file.")
    parser.add_argument("--limit", type=int, default=50, help="issues for each label (default: 50)")
    parser.add_argument("--page-size", type=int, default=25, choices=range(1, 101), metavar="1-100")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        load(args.output, args.limit, args.page_size, get_token())
    except GitHubError as error:
        sys.exit(f"{error}\nThe saved pages are safe. Run the same command to continue.")


if __name__ == "__main__":
    main()
