"""Tests for src/load_issues.py, against a local server that acts like the GitHub API.

python3 -m unittest discover tests
"""

import json
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))
import load_issues


def issue(number: int, *labels: str, body: str = "text") -> dict:
    return {
        "number": number,
        "title": f"Issue {number}",
        "url": f"https://github.com/mlflow/mlflow/issues/{number}",
        "body": body,
        "createdAt": "2026-12-01T00:00:00Z",
        "updatedAt": "2026-12-02T00:00:00Z",
        "comments": {"totalCount": 0},
        "labels": {"nodes": [{"name": label} for label in labels]},
    }


class FakeGitHub(HTTPServer):
    """Serves issues page by page. Responses in `failures` go out first, one per request."""

    def __init__(self, issues: list[dict]) -> None:
        super().__init__(("127.0.0.1", 0), Handler)
        self.issues = issues
        self.failures: list[tuple[int, dict, dict]] = []
        self.requests: list[dict] = []
        self.url = f"http://127.0.0.1:{self.server_port}/graphql"


class Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        variables = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["variables"]
        self.server.requests.append(variables)
        if self.server.failures:
            self.reply(*self.server.failures.pop(0))
            return
        found = [i for i in self.server.issues if {"name": variables["label"]} in i["labels"]["nodes"]]
        start = int(variables["after"] or 0)
        end = start + variables["first"]
        page = {"pageInfo": {"hasNextPage": end < len(found), "endCursor": str(end)}, "nodes": found[start:end]}
        self.reply(200, {}, {"data": {"repository": {"issues": page}}})

    def reply(self, status: int, headers: dict, body: dict) -> None:
        payload = json.dumps(body).encode()
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args: object) -> None:
        pass


class LoadIssuesTest(unittest.TestCase):
    def setUp(self) -> None:
        self.github = FakeGitHub(
            [issue(n, "bug") for n in range(1, 6)] + [issue(6, "bug", "area/docs"), issue(7, "area/docs")]
        )
        threading.Thread(target=self.github.serve_forever, daemon=True).start()
        self.addCleanup(self.github.server_close)
        self.addCleanup(self.github.shutdown)

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.output = Path(folder.name) / "issues.jsonl"

        sleep = mock.patch.object(load_issues.time, "sleep")
        self.sleep = sleep.start()
        self.addCleanup(sleep.stop)
        load_issues.log.disabled = True

    def load(self, limit: int = 50, page_size: int = 2) -> list[dict]:
        load_issues.load(self.output, limit, page_size, "token", self.github.url)
        return [json.loads(line) for line in self.output.read_text().splitlines()]

    def waits(self) -> list[float]:
        return [call.args[0] for call in self.sleep.call_args_list]

    def test_loads_all_pages_and_writes_an_issue_with_both_labels_once(self) -> None:
        rows = self.load()
        self.assertEqual([row["number"] for row in rows], [1, 2, 3, 4, 5, 6, 7])
        self.assertEqual(rows[5]["labels"], ["bug", "area/docs"])

    def test_second_run_makes_no_duplicates(self) -> None:
        self.assertEqual(self.load(), self.load())

    def test_limit_applies_to_each_label(self) -> None:
        self.assertEqual([row["number"] for row in self.load(limit=1)], [1, 6])

    def test_continues_from_the_saved_page_after_a_stop(self) -> None:
        original = load_issues.call_api
        with mock.patch.object(load_issues, "call_api", side_effect=[self.first_page(original), KeyboardInterrupt]):
            with self.assertRaises(KeyboardInterrupt):
                self.load()
        self.assertFalse(self.output.exists())

        self.github.requests.clear()
        rows = self.load()
        self.assertEqual(self.github.requests[0]["after"], "2")
        self.assertEqual([row["number"] for row in rows], [1, 2, 3, 4, 5, 6, 7])

    def first_page(self, call_api) -> dict:
        return call_api(self.github.url, "token", {"label": "bug", "first": 2, "after": None})

    def test_obeys_retry_after(self) -> None:
        self.github.failures = [(429, {"retry-after": "7", "x-ratelimit-remaining": "0"}, {})]
        self.assertEqual(len(self.load()), 7)
        self.assertEqual(self.waits(), [7])

    def test_waits_for_the_reset_when_no_requests_are_left(self) -> None:
        reset = str(int(time.time()) + 100)
        self.github.failures = [(403, {"x-ratelimit-remaining": "0", "x-ratelimit-reset": reset}, {})]
        self.load()
        self.assertAlmostEqual(self.waits()[0], 100, delta=3)

    def test_ignores_the_reset_when_requests_are_left(self) -> None:
        headers = {"x-ratelimit-remaining": "4000", "x-ratelimit-reset": str(int(time.time()) + 3000)}
        self.github.failures = [(403, headers, {"message": "You have exceeded a secondary rate limit"})]
        self.load()
        self.assertEqual(self.waits(), [60])

    def test_finds_a_rate_limit_error_in_a_response_with_status_200(self) -> None:
        self.github.failures = [(200, {"retry-after": "3"}, {"errors": [{"type": "RATE_LIMITED", "message": "limit"}]})]
        self.assertEqual(len(self.load()), 7)
        self.assertEqual(self.waits(), [3])

    def test_waits_longer_each_time_and_stops_after_five_tries(self) -> None:
        self.github.failures = [(502, {}, {})] * 5
        with self.assertRaises(load_issues.GitHubError):
            self.load()
        self.assertEqual(self.waits(), [60, 120, 240, 480])
        self.assertEqual(len(self.github.requests), 5)

    def test_does_not_retry_an_error_that_a_retry_cannot_fix(self) -> None:
        for failure in [
            (401, {}, {"message": "Bad credentials"}),
            (403, {"x-ratelimit-remaining": "4000"}, {"message": "Resource not accessible"}),
            (200, {}, {"data": None, "errors": [{"type": "NOT_FOUND", "message": "No repository"}]}),
        ]:
            with self.subTest(failure=failure):
                self.github.failures = [failure]
                with self.assertRaises(load_issues.GitHubError):
                    self.load()
                self.assertEqual(self.waits(), [])

    def test_removes_user_names_but_keeps_code(self) -> None:
        code = "```python\n@trace\ndef f(): ...\n```"
        self.github.issues = [issue(1, "bug", body=f"Thanks @some-user. Use @mlflow.trace or `@trace`.\n{code}")]
        body = self.load()[0]["body"]
        self.assertEqual(body, f"Thanks @user. Use @mlflow.trace or `@trace`.\n{code}")

    def test_removes_user_names_from_home_folders_also_in_code(self) -> None:
        body = 'See /home/jane/app.py\n```\nFile "/Users/jane.doe/app.py"\nC:\\Users\\Jane\\app.py\n```'
        self.github.issues = [issue(1, "bug", body=body)]
        expected = 'See /home/user/app.py\n```\nFile "/Users/user/app.py"\nC:\\Users\\user\\app.py\n```'
        self.assertEqual(self.load()[0]["body"], expected)


if __name__ == "__main__":
    unittest.main()
