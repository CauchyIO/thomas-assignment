"""Requests to the GitHub API."""

import requests
from requests.adapters import HTTPAdapter
from urllib3.util import Retry

# GitHub uses 403 and 429 for rate limits, and its search limit starts again every minute.
# The waits are 0, 60, 120 and 120 seconds, or the time that GitHub gives in `retry-after`.
RETRIES = Retry(total=4, status_forcelist=[403, 429, 500, 502, 503, 504], backoff_factor=30)


def search_issues(query: str) -> list[dict]:
    """Return the 100 newest issues that match a GitHub search."""
    with requests.Session() as session:
        session.mount("https://", HTTPAdapter(max_retries=RETRIES))
        response = session.get(
            "https://api.github.com/search/issues",
            params={"q": query, "sort": "created", "per_page": 100},
            timeout=30,
        )
    response.raise_for_status()
    result = response.json()
    if result["incomplete_results"]:
        raise RuntimeError("The GitHub search ran out of time, so some issues are missing.")
    return result["items"]
