import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

import pytest

from cblstudio.core.mylar import Mylar, MylarError
from cblstudio.core.yearreview import ReviewVolume, classify, load_volumes, summarize


@pytest.mark.parametrize(
    "name, description, issues, start, first_issue, first_desc, want",
    [
        ("X", "<p>A digital series from Marvel's Infinity Comics line.</p>", 6, 2024, None, None, "Digital"),
        ("X", "Trade paperback collecting Marvel Team-Up #9-11.", 1, 2023, None, None, "Reprint"),
        ("X", "Hardcover edition of the complete saga.", 1, 2023, None, None, "HC"),
        ("X", "An original graphic novel set in the Marvel Universe.", 1, 2023, None, None, "GN"),
        ("X", "A one-shot celebrating 85 years of Marvel.", 1, 2024, None, None, "One-Shot"),
        ("X", "Following the one-shot, the story continues here.", 5, 2024, None, None, "Print"),
        ("X", "The main Marvel crossover event of 2025.", 9, 2025, None, None, "Print"),
        ("X", None, 4, 2025, None, None, "None"),
        ("X", None, 1, 2020, None, None, "One-Shot"),
        ("X", None, 1, 2020, "TPB", None, "TPB"),
        ("Daredevil Epic Collection", None, 1, 2024, None, None, "Reprint"),
        ("X-Men No. 131 Facsimile Edition", "A new printing.", 1, 2025, None, None, "Reprint"),
        ("X", "The event continues.", 5, 2025, None, "Collects issues #1-5.", "Reprint"),
        ("Wolverine Infinity Comic", "A digital series from Marvel's Infinity Comics line.", 6, 2024, None, None,
         "Infinity"),
        ("Marvel's Voices Infinity Comic", None, 1, 2022, None, None, "Infinity"),  # not One-Shot
        ("Infinity Gauntlet", "The cosmic event.", 6, 1991, None, None, "Print"),  # just "Infinity"
    ],
)
def test_classify(name, description, issues, start, first_issue, first_desc, want):
    assert classify(name, description, issues, start, first_issue, first_desc, this_year=2026) == want


def test_classify_uses_decks_when_given():
    assert classify("X", "Some story.", 5, 2024, deck="Digital exclusive.", this_year=2026) == "Digital"
    assert classify("X", "Some story.", 5, 2024, issue_deck="TPB", this_year=2026) == "TPB"


def test_load_and_summarize(cv):
    vols = load_volumes(cv, [31], 2025, 2025)
    names = {v.name for v in vols}
    assert {"One World Under Doom", "Fantastic Four", "Thunderbolts: Doomstrike"} <= names
    assert all(v.start_year == 2025 and v.publisher == "Marvel" for v in vols)
    owud = next(v for v in vols if v.name == "One World Under Doom")
    assert owud.first_cover_date.startswith("2025-04") and owud.url.endswith("/4050-162403/")
    years = summarize(vols, {162403})
    assert [(y.year, y.in_mylar) for y in years] == [(2025, 1)]
    assert years[0].missing == years[0].total - 1


def test_summarize_without_mylar():
    vols = [ReviewVolume(1, "A", 2024, "Marvel", 3, "Print", None, None),
            ReviewVolume(2, "B", 2025, "Marvel", 1, "One-Shot", None, None)]
    assert [(y.year, y.total, y.in_mylar) for y in summarize(vols, None)] == [(2024, 1, 0), (2025, 1, 0)]


# ---------- Mylar API (a fake server, so no real Mylar is touched) ----------

class _FakeMylar(BaseHTTPRequestHandler):
    added: list[str] = []
    wanted: list[str] = []

    def do_GET(self):  # noqa: N802
        q = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
        if q.get("apikey") != "secret":
            body = {"success": False, "error": "Wrong API key"}
        elif q.get("cmd") == "getIndex":
            body = {"success": True, "data": [{"id": "162403", "name": "One World Under Doom"}, {"id": "bad"}]}
        elif q.get("cmd") == "getComic" and q.get("id") == "162403":
            body = {"success": True, "data": {"comic": [{"id": "162403"}], "issues": [
                {"id": "900001", "number": "1", "status": "Downloaded"},
                {"id": "900002", "number": "2", "status": "Wanted"},
                {"number": "3", "status": "Skipped"}],
                "annuals": [{"id": "900100", "number": "1", "status": "Archived"}]}}
        elif q.get("cmd") == "getComic":
            body = {"success": False, "error": "no such comic"}
        elif q.get("cmd") == "queueIssue":
            _FakeMylar.wanted.append(q["id"])
            data = b"OK"  # Mylar answers queueIssue with plain text, not JSON
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(data)
            return
        elif q.get("cmd") == "addComic":
            _FakeMylar.added.append(q["id"])
            body = {"success": True}
        else:
            body = {"success": False, "error": "unknown command"}
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


@pytest.fixture
def fake_mylar():
    server = HTTPServer(("127.0.0.1", 0), _FakeMylar)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    _FakeMylar.added = []
    _FakeMylar.wanted = []
    yield f"http://127.0.0.1:{server.server_port}/"
    server.shutdown()


def test_mylar_series_and_add(fake_mylar):
    mylar = Mylar(fake_mylar, "secret")
    assert mylar.series_ids() == {162403}
    mylar.add(170000)
    assert _FakeMylar.added == ["170000"]
    assert mylar.view_url(162403) == f"{fake_mylar}comicDetails?ComicID=162403"


def test_check_a_list_against_mylar(fake_mylar):
    from cblstudio.core.mylar import check_list

    steps = []
    check = check_list(Mylar(fake_mylar, "secret"), [162403, 170000, 162403], steps.append)
    assert check.tracked == {162403} and list(check.issues) == [162403] and not check.errors
    assert steps == ["Reading series 1 of 1 from Mylar"]
    assert check.row_status(162403, 900001, "1") == "Downloaded"  # by ComicVine issue id
    assert check.row_status(162403, 0, "3") == "Skipped"          # by number when Mylar gives no id
    assert check.row_status(162403, 900100, "1") == "Archived"    # an annual, by its id
    assert check.row_status(162403, 5, "7") == "Not in Mylar"
    assert check.row_status(170000, 1, "1") == "Not tracked"
    check.tracked.add(170000)
    check.issues[170000] = {}  # just added
    assert check.row_status(170000, 1, "1") == "Mylar refreshing"

    # Marking a skipped issue wanted needs Mylar's issue id: by ComicVine id, or by number.
    assert check.mylar_issue(162403, 900002, "2") == "900002"
    assert check.mylar_issue(162403, 0, "2") == "900002"
    assert check.mylar_issue(162403, 0, "3") is None  # Mylar gave no id for #3
    Mylar(fake_mylar, "secret").want("900002")
    assert _FakeMylar.wanted == ["900002"]
    check.set_status(162403, "900002", "2", "Wanted")
    assert check.row_status(162403, 0, "2") == "Wanted"


def test_mylar_errors_are_explained(fake_mylar):
    with pytest.raises(MylarError, match="Wrong API key"):
        Mylar(fake_mylar, "nope").series_ids()
    with pytest.raises(MylarError, match="Couldn't reach Mylar"):
        Mylar("http://127.0.0.1:1/", "secret", timeout=2).series_ids()
