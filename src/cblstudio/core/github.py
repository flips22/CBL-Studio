"""Share lists as a pull request from your fork, using only GitHub's web API.

No git and no local copy of the repository are needed (so it works in the Docker
image). The steps, for share():

1. who you are (GET /user)
2. your fork of the repository, made if you don't have one (POST /repos/{repo}/forks)
3. bring the fork's default branch up to date (POST .../merge-upstream; best effort)
4. a new branch in the fork, starting at the repository's latest commit
5. one commit with every file (git trees and commits API)
6. the pull request from fork:branch to the repository (POST /repos/{repo}/pulls)

The token needs to be able to fork and open pull requests on a public repository:
a classic personal access token with the "public_repo" scope does.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Callable

import requests


class GitHubError(Exception):
    pass


@dataclass
class ShareResult:
    pr_url: str
    pr_number: int
    branch: str
    fork: str
    files: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass
class PullStatus:
    number: int
    state: str  # open, merged or closed
    comments: int  # conversation comments plus review comments
    url: str = ""
    branch: str = ""


class GitHub:
    def __init__(self, token: str, api_url: str = "https://api.github.com", timeout: float = 30,
                 wait: Callable[[float], None] = time.sleep):
        self.token = token.strip()
        self.api = api_url.rstrip("/")
        self.timeout = timeout
        self.wait = wait  # replaced in tests so waiting for a new fork takes no time
        self.session = requests.Session()
        self.session.headers.update({
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "cblstudio",
        })
        if self.token:
            self.session.headers["Authorization"] = f"Bearer {self.token}"

    # ---------- plumbing ----------

    def _call(self, method: str, path: str, ok: tuple[int, ...] = (200, 201), **kwargs) -> requests.Response:
        try:
            r = self.session.request(method, f"{self.api}{path}", timeout=self.timeout, **kwargs)
        except requests.RequestException as e:
            raise GitHubError(f"Couldn't reach GitHub: {e}") from e
        if r.status_code not in ok:
            raise GitHubError(self._explain(r, method, path))
        return r

    @staticmethod
    def _explain(r: requests.Response, method: str, path: str) -> str:
        try:
            data = r.json()
            msg = data.get("message", "")
            errors = "; ".join(str(e.get("message") or e) for e in data.get("errors", []) if e)
        except ValueError:
            msg, errors = r.text[:200], ""
        if r.status_code == 401:
            return "GitHub didn't accept the token (401). Check GITHUB_TOKEN or [github] token."
        if r.status_code == 403 and "rate limit" in msg.lower():
            return "GitHub's rate limit was reached. Try again in a while."
        if r.status_code in (403, 404) and method != "GET":
            return (f"GitHub refused {method} {path} ({r.status_code}: {msg}). The token may be missing the "
                    "public_repo scope (classic tokens) or permission to fork and open pull requests.")
        return f"GitHub {method} {path} failed ({r.status_code}): {msg}" + (f" ({errors})" if errors else "")

    # ---------- reading ----------

    def login(self) -> str:
        return self._call("GET", "/user").json()["login"]

    def repo(self, full_name: str) -> dict:
        return self._call("GET", f"/repos/{full_name}").json()

    def branch_sha(self, full_name: str, branch: str) -> str:
        return self._call("GET", f"/repos/{full_name}/git/ref/heads/{branch}").json()["object"]["sha"]

    def tree_paths(self, full_name: str, branch: str) -> list[str]:
        """Every file path in the repository's branch."""
        sha = self.branch_sha(full_name, branch)
        data = self._call("GET", f"/repos/{full_name}/git/trees/{sha}", params={"recursive": "1"}).json()
        return [e["path"] for e in data.get("tree", []) if e.get("type") == "blob"]

    def open_pull_for(self, full_name: str, head: str) -> dict | None:
        """An open pull request from `head` ("user:branch"), if there is one."""
        pulls = self._call("GET", f"/repos/{full_name}/pulls", params={"head": head, "state": "open"}).json()
        return pulls[0] if pulls else None

    # ---------- writing ----------

    def fork(self, full_name: str, login: str) -> str:
        """Your fork of `full_name`, made if needed. Returns its full name."""
        data = self._call("POST", f"/repos/{full_name}/forks", ok=(200, 201, 202), json={}).json()
        fork = data.get("full_name") or f"{login}/{full_name.split('/')[1]}"
        # A new fork takes a moment before it can be used.
        for delay in (1, 2, 3, 5, 8, 13):
            r = self.session.get(f"{self.api}/repos/{fork}", timeout=self.timeout)
            if r.status_code == 200:
                return fork
            self.wait(delay)
        raise GitHubError(f"GitHub is still creating the fork {fork}. Try again in a minute.")

    def sync_fork(self, fork: str, branch: str) -> str | None:
        """Bring the fork's branch up to date with the repository. Returns a warning, or None."""
        r = self.session.post(f"{self.api}/repos/{fork}/merge-upstream", json={"branch": branch},
                              timeout=self.timeout)
        if r.status_code == 200:
            return None
        return (f"Couldn't bring your fork's {branch} branch up to date ({r.status_code}); "
                "the pull request still starts from the repository's latest version.")

    def create_branch(self, fork: str, name: str, sha: str) -> str:
        """Make branch `name` (or name-2, name-3 ... if taken) at commit `sha`."""
        for n in range(1, 50):
            candidate = name if n == 1 else f"{name}-{n}"
            r = self.session.post(f"{self.api}/repos/{fork}/git/refs",
                                  json={"ref": f"refs/heads/{candidate}", "sha": sha}, timeout=self.timeout)
            if r.status_code == 201:
                return candidate
            if r.status_code != 422:  # 422 = the branch exists already
                raise GitHubError(self._explain(r, "POST", f"/repos/{fork}/git/refs"))
        raise GitHubError(f"Couldn't find a free branch name for {name}")

    def commit_files(self, fork: str, branch: str, parent_sha: str, files: dict[str, str], message: str,
                     remove: list[str] = ()) -> str:
        """One commit on `branch` adding or replacing `files` ({path: text}) and deleting the
        paths in `remove` (a list renamed since). Returns its sha."""
        parent = self._call("GET", f"/repos/{fork}/git/commits/{parent_sha}").json()
        tree = self._call("POST", f"/repos/{fork}/git/trees", json={
            "base_tree": parent["tree"]["sha"],
            "tree": [{"path": p, "mode": "100644", "type": "blob", "content": text} for p, text in files.items()]
                    + [{"path": p, "mode": "100644", "type": "blob", "sha": None} for p in remove if p not in files],
        }).json()
        commit = self._call("POST", f"/repos/{fork}/git/commits", json={
            "message": message, "tree": tree["sha"], "parents": [parent_sha]}).json()
        self._call("PATCH", f"/repos/{fork}/git/refs/heads/{branch}", json={"sha": commit["sha"]})
        return commit["sha"]

    def open_pull(self, full_name: str, head: str, base: str, title: str, body: str) -> dict:
        return self._call("POST", f"/repos/{full_name}/pulls", json={
            "title": title, "head": head, "base": base, "body": body, "maintainer_can_modify": True}).json()

    def pull_status(self, repo: str, number: int) -> PullStatus:
        """Where a pull request stands: open, merged or closed, and how many comments it has."""
        pr = self._call("GET", f"/repos/{repo}/pulls/{number}").json()
        state = "merged" if pr.get("merged") or pr.get("merged_at") else pr.get("state", "open")
        return PullStatus(number, state, int(pr.get("comments") or 0) + int(pr.get("review_comments") or 0),
                          pr.get("html_url", ""), (pr.get("head") or {}).get("ref", ""))

    def update_pull(self, repo: str, number: int, fork: str, branch: str, files: dict[str, str], message: str,
                    remove: list[str] = (), progress: Callable[[str], None] = lambda _: None) -> PullStatus:
        """Add a commit with new versions of `files` to an open pull request's branch, e.g.
        after fixing what a reviewer commented on. The pull request shows the change."""
        if not files:
            raise GitHubError("Nothing to share")
        progress("Checking the pull request")
        status = self.pull_status(repo, number)
        if status.state != "open":
            raise GitHubError(f"Pull request #{number} is {status.state}, so it can't take changes. "
                              "Open a new one instead.")
        progress(f"Committing {len(files)} file(s) to {branch}")
        self.commit_files(fork, branch, self.branch_sha(fork, branch), files, message, remove)
        return status

    # ---------- the whole thing ----------

    def share(self, repo: str, files: dict[str, str], title: str, body: str, branch_hint: str,
              progress: Callable[[str], None] = lambda _: None) -> ShareResult:
        """Fork (if needed), branch, commit `files` and open a pull request to `repo`."""
        if not files:
            raise GitHubError("Nothing to share")
        progress("Checking your GitHub account")
        login = self.login()
        info = self.repo(repo)
        base = info.get("default_branch") or "main"
        if repo.split("/")[0].lower() == login.lower():
            fork = repo  # your own repository: branch in it directly
        else:
            progress(f"Finding your fork of {repo}")
            fork = self.fork(repo, login)
        warnings = []
        if fork != repo:
            progress("Bringing your fork up to date")
            if warning := self.sync_fork(fork, base):
                warnings.append(warning)
        start = self.branch_sha(repo, base)
        progress("Making a branch")
        branch = self.create_branch(fork, branch_name(branch_hint), start)
        progress(f"Committing {len(files)} file(s)")
        self.commit_files(fork, branch, start, files, title)
        progress("Opening the pull request")
        pr = self.open_pull(repo, f"{fork.split('/')[0]}:{branch}", base, title, body)
        return ShareResult(pr["html_url"], pr["number"], branch, fork, list(files), warnings)


def branch_name(hint: str) -> str:
    """"[Marvel] 2025 One World Under Doom (MG)" -> "cblstudio/marvel-2025-one-world-under-doom-mg"."""
    slug = re.sub(r"[^a-z0-9]+", "-", hint.lower()).strip("-")[:60].strip("-")
    return f"cblstudio/{slug or 'reading-list'}"
