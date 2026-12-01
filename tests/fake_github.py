"""A small stand-in for GitHub's API, enough for share(): no real GitHub is touched.

Used by the tests, and runnable on its own to try the Share dialog in the app:
    python tests/fake_github.py 8096      (then set [github] api_url = "http://127.0.0.1:8096")
"""

from __future__ import annotations

import json
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

UPSTREAM = "DieselTech/CBL-ReadingLists"
START_SHA = "a" * 40
EXISTING = ["README.md", "Marvel/Events/LoCG/[2025-Present] One World Under Doom (Marvel Comics)(LoCG).cbl",
            "Marvel/Events/CBRO/1972-1981 - Part 2/[Marvel] Thanos War (WEB-CBRO).cbl",
            "Marvel/Master Reading Order/Marvel Guides/[Marvel] 2004-2012 Part 12.1 Welcome to the New Age (MG).cbl",
            "DC/Events/LoCG/[2024] Absolute Power (LoCG).cbl"]


class State:
    def __init__(self, login: str = "tester", token: str = "good", fork_delay: int = 1, taken_branches=()):
        self.login, self.token = login, token
        self.fork_delay = fork_delay  # GETs of the new fork that answer 404 before it exists
        self.forked = False
        self.branches = {f"{login}/CBL-ReadingLists": set(taken_branches)}
        self.calls: list[tuple[str, str, dict | None]] = []
        self.trees: list[dict] = []
        self.commits: list[dict] = []
        self.pulls: list[dict] = []
        self.pull_info: dict[int, dict] = {}  # number -> extra fields, e.g. {"merged": True, "comments": 2}


def make_handler(state: State):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, code: int, body):
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _body(self):
            n = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(n) or b"{}") if n else {}

        def _handle(self, method: str):
            url = urlparse(self.path)
            path, query = url.path, {k: v[0] for k, v in parse_qs(url.query).items()}
            body = self._body() if method in ("POST", "PATCH") else None
            state.calls.append((method, path, body))
            if self.headers.get("Authorization") != f"Bearer {state.token}":
                return self._send(401, {"message": "Bad credentials"})
            fork = f"{state.login}/CBL-ReadingLists"

            if method == "GET" and path == "/user":
                return self._send(200, {"login": state.login})
            if method == "GET" and path == f"/repos/{UPSTREAM}":
                return self._send(200, {"full_name": UPSTREAM, "default_branch": "main"})
            if method == "GET" and path == f"/repos/{fork}":
                if not state.forked or state.fork_delay > 0:
                    state.fork_delay -= 1
                    return self._send(404, {"message": "Not Found"})
                return self._send(200, {"full_name": fork})
            if method == "POST" and path == f"/repos/{UPSTREAM}/forks":
                state.forked = True
                return self._send(202, {"full_name": fork})
            if method == "POST" and path == f"/repos/{fork}/merge-upstream":
                return self._send(200, {"merge_type": "fast-forward"})
            if method == "GET" and path == f"/repos/{UPSTREAM}/git/ref/heads/main":
                return self._send(200, {"object": {"sha": START_SHA}})
            if method == "GET" and path == f"/repos/{UPSTREAM}/git/trees/{START_SHA}":
                assert query.get("recursive") == "1"
                return self._send(200, {"tree": [{"path": p, "type": "blob"} for p in EXISTING]
                                                + [{"path": "Marvel", "type": "tree"}]})
            if method == "POST" and path == f"/repos/{fork}/git/refs":
                name = body["ref"].removeprefix("refs/heads/")
                if name in state.branches[fork]:
                    return self._send(422, {"message": "Reference already exists"})
                state.branches[fork].add(name)
                return self._send(201, {"ref": body["ref"]})
            if method == "GET" and re.fullmatch(f"/repos/{fork}/git/commits/[0-9a-f]+", path):
                return self._send(200, {"sha": path.rsplit("/", 1)[1], "tree": {"sha": "t" * 40}})
            if method == "POST" and path == f"/repos/{fork}/git/trees":
                state.trees.append(body)
                return self._send(201, {"sha": "b" * 40})
            if method == "POST" and path == f"/repos/{fork}/git/commits":
                state.commits.append(body)
                return self._send(201, {"sha": "c" * 40})
            if method == "PATCH" and path.startswith(f"/repos/{fork}/git/refs/heads/"):
                return self._send(200, {"object": {"sha": body["sha"]}})
            if method == "GET" and path.startswith(f"/repos/{fork}/git/ref/heads/"):
                name = path.removeprefix(f"/repos/{fork}/git/ref/heads/")
                if name not in state.branches[fork]:
                    return self._send(404, {"message": "Not Found"})
                return self._send(200, {"object": {"sha": "c" * 40}})
            if method == "GET" and re.fullmatch(f"/repos/{UPSTREAM}/pulls/[0-9]+", path):
                n = int(path.rsplit("/", 1)[1])
                if not 401 <= n < 401 + len(state.pulls):
                    return self._send(404, {"message": "Not Found"})
                pr = state.pulls[n - 401]
                info = {"number": n, "state": "open", "merged": False, "comments": 0, "review_comments": 0,
                        "html_url": f"https://github.com/{UPSTREAM}/pull/{n}",
                        "head": {"ref": pr["head"].split(":", 1)[1]}}
                info.update(state.pull_info.get(n, {}))
                return self._send(200, info)
            if method == "POST" and path == f"/repos/{UPSTREAM}/pulls":
                state.pulls.append(body)
                n = 400 + len(state.pulls)
                return self._send(201, {"number": n, "html_url": f"https://github.com/{UPSTREAM}/pull/{n}"})
            return self._send(404, {"message": f"fake GitHub has no {method} {path}"})

        def do_GET(self):  # noqa: N802
            self._handle("GET")

        def do_POST(self):  # noqa: N802
            self._handle("POST")

        def do_PATCH(self):  # noqa: N802
            self._handle("PATCH")

    return Handler


def start(state: State, port: int = 0) -> tuple[HTTPServer, str]:
    server = HTTPServer(("127.0.0.1", port), make_handler(state))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}"


if __name__ == "__main__":
    st = State(token=sys.argv[2] if len(sys.argv) > 2 else "good")
    srv, url = start(st, int(sys.argv[1]) if len(sys.argv) > 1 else 8096)
    print(f"fake GitHub on {url}", flush=True)
    try:
        threading.Event().wait()
    finally:
        srv.shutdown()
        print(json.dumps({"pulls": st.pulls, "trees": st.trees}, indent=1)[:4000], flush=True)
