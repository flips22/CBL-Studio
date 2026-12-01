"""A small client for your Mylar server's API (the same calls YearInReview.py used).

    getIndex          -> every series you track (ComicVine volume IDs)
    getComic&id=...   -> one series' issues (and annuals) with their status
    queueIssue&id=... -> mark an issue Wanted (id is Mylar's IssueID); Mylar searches
                         for it straight away
    addComic&id=...   -> start tracking a series
    comicDetails?ComicID=... is the series page in Mylar's web UI.

The API key stays on this side: the app calls Mylar itself rather than putting the
key into links on the page.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

import requests

from .normalize import norm_issue

# Issue statuses that mean you have the issue.
HAVE = {"downloaded", "archived"}


class MylarError(Exception):
    pass


class Mylar:
    def __init__(self, base_url: str, api_key: str, timeout: float = 30):
        self.base = base_url.rstrip("/") + "/"
        self.key = api_key
        self.timeout = timeout

    def _call(self, cmd: str, plain_ok: bool = False, **params) -> dict:
        """Call the API. With plain_ok, a plain "OK" reply (queueIssue gives one) counts as success."""
        try:
            r = requests.get(f"{self.base}api", params={"apikey": self.key, "cmd": cmd, **params},
                             timeout=self.timeout)
        except requests.RequestException as e:
            raise MylarError(f"Couldn't reach Mylar at {self.base}: {e}") from e
        if r.status_code >= 400:
            raise MylarError(f"Mylar returned HTTP {r.status_code} for {cmd}.")
        if plain_ok and r.text.strip().strip('"').upper() == "OK":
            return {"success": True}
        try:
            data = r.json()
        except ValueError as e:
            raise MylarError(f"Mylar's reply to {cmd} wasn't JSON. Check the address and API key.") from e
        if isinstance(data, dict) and data.get("success") is False:
            raise MylarError(f"Mylar refused {cmd}: {data.get('error') or data}")
        return data

    def series_ids(self) -> set[int]:
        """ComicVine volume IDs of every series in Mylar."""
        data = self._call("getIndex")
        rows = data.get("data", []) if isinstance(data, dict) else data
        ids = set()
        for row in rows or []:
            try:
                ids.add(int(row.get("id") or row.get("ComicID")))
            except (TypeError, ValueError, AttributeError):
                continue
        return ids

    def issue_statuses(self, volume_id: int) -> dict[str, str]:
        """A tracked series' issues and annuals: {"id:<ComicVine issue id>": status,
        "num:<issue number>": status}, plus {"idnum:<issue number>": Mylar's issue id} for
        marking an issue wanted. Status is Mylar's: Downloaded, Wanted, Skipped..."""
        data = self._call("getComic", id=str(volume_id))
        body = data.get("data", data) if isinstance(data, dict) else {}
        if isinstance(body, list):  # some versions wrap it in a list
            body = body[0] if body else {}
        out: dict[str, str] = {}
        for part in ("issues", "annuals"):
            for issue in body.get(part) or []:
                status = str(issue.get("status") or issue.get("Status") or "").strip() or "Unknown"
                iid = issue.get("id") or issue.get("IssueID")
                if iid:
                    out[f"id:{iid}"] = status
                number = issue.get("number") or issue.get("Issue_Number")
                if number is not None and part == "issues":
                    out.setdefault(f"num:{norm_issue(str(number))}", status)
                    if iid:
                        out.setdefault(f"idnum:{norm_issue(str(number))}", str(iid))
        return out

    def want(self, issue_id: str) -> None:
        """Mark an issue Wanted. Mylar starts searching for it right away."""
        self._call("queueIssue", plain_ok=True, id=str(issue_id))

    def add(self, volume_id: int) -> None:
        self._call("addComic", id=str(volume_id))

    def view_url(self, volume_id: int) -> str:
        return f"{self.base}comicDetails?ComicID={volume_id}"


@dataclass
class ListCheck:
    """A reading list compared with Mylar: which volumes you track and each issue's status."""
    tracked: set[int] = field(default_factory=set)  # every series in Mylar
    issues: dict[int, dict[str, str]] = field(default_factory=dict)  # volume -> Mylar.issue_statuses()
    errors: list[str] = field(default_factory=list)

    def row_status(self, volume_id: int, issue_id: int, number: str) -> str:
        """"Not tracked", Mylar's status for the issue, or "Not in Mylar" when the series is
        tracked but Mylar doesn't list the issue (often: it hasn't refreshed the series yet)."""
        if volume_id not in self.tracked:
            return "Not tracked"
        statuses = self.issues.get(volume_id)
        if statuses is None:
            return "Couldn't read"
        if not statuses:
            return "Mylar refreshing"  # just added: Mylar is still fetching its issues
        return (statuses.get(f"id:{issue_id}") or statuses.get(f"num:{norm_issue(number)}")
                or "Not in Mylar")

    def mylar_issue(self, volume_id: int, issue_id: int, number: str) -> str | None:
        """Mylar's id for this issue (to mark it wanted), or None if Mylar doesn't list it."""
        statuses = self.issues.get(volume_id) or {}
        if f"id:{issue_id}" in statuses:
            return str(issue_id)
        return statuses.get(f"idnum:{norm_issue(number)}")

    def set_status(self, volume_id: int, mylar_id: str, number: str, status: str) -> None:
        """Record a status change made from the app (until Mylar is checked again)."""
        statuses = self.issues.setdefault(volume_id, {})
        statuses[f"id:{mylar_id}"] = status
        statuses[f"num:{norm_issue(number)}"] = status


def check_list(mylar: Mylar, volume_ids: Iterable[int],
               progress: Callable[[str], None] = lambda _: None) -> ListCheck:
    """Compare a list's volumes with Mylar: one call for the series you track, then one
    per tracked volume for its issues."""
    check = ListCheck(tracked=mylar.series_ids())
    wanted = [v for v in dict.fromkeys(volume_ids) if v in check.tracked]
    for n, vid in enumerate(wanted, 1):
        progress(f"Reading series {n} of {len(wanted)} from Mylar")
        try:
            check.issues[vid] = mylar.issue_statuses(vid)
        except MylarError as e:
            check.errors.append(f"{vid}: {e}")
    return check
