"""Sharing lists as a pull request, against a fake GitHub (no real GitHub is touched)."""

import pytest

from cblstudio.core.github import GitHub, GitHubError, branch_name
from cblstudio.core.parsers import parse_text
from cblstudio.core.share import (
    build_files, clean_folder, folders_of, pull_body, pull_title, suggest_folder,
)
from cblstudio.core.validate import check_list

from fake_github import EXISTING, START_SHA, UPSTREAM, State, start


@pytest.fixture
def fake():
    state = State()
    server, url = start(state)
    yield state, url
    server.shutdown()


def _gh(url, token="good"):
    return GitHub(token, url, wait=lambda _: None)


def test_share_forks_branches_commits_and_opens_the_pull_request(fake):
    state, url = fake
    files = {"Marvel/Events/LoCG/[Marvel] Test (LoCG).cbl": "<ReadingList/>", "Marvel/Events/LoCG/B.cbl": "<x/>"}
    steps = []
    res = _gh(url).share(UPSTREAM, files, "Add 2 reading lists: Test", "body text", "[Marvel] Test (LoCG)",
                         steps.append)
    assert res.pr_url == f"https://github.com/{UPSTREAM}/pull/401" and res.pr_number == 401
    assert res.fork == "tester/CBL-ReadingLists" and res.branch == "cblstudio/marvel-test-locg"
    assert res.warnings == []
    # The fork was made, then waited for (the first GET answered 404).
    methods = [(m, p) for m, p, _ in state.calls]
    assert ("POST", f"/repos/{UPSTREAM}/forks") in methods
    assert methods.count(("GET", "/repos/tester/CBL-ReadingLists")) == 2
    # One commit with both files, on top of the repository's latest commit.
    assert [t["path"] for t in state.trees[0]["tree"]] == list(files)
    assert state.trees[0]["tree"][0]["content"] == "<ReadingList/>"
    assert state.commits[0]["parents"] == [START_SHA] and state.commits[0]["message"].startswith("Add 2")
    pr = state.pulls[0]
    assert pr["head"] == "tester:cblstudio/marvel-test-locg" and pr["base"] == "main"
    assert pr["title"] == "Add 2 reading lists: Test" and pr["body"] == "body text" and pr["maintainer_can_modify"]
    assert steps[0] == "Checking your GitHub account" and steps[-1] == "Opening the pull request"


def test_taken_branch_names_get_a_number():
    state = State(taken_branches={"cblstudio/x", "cblstudio/x-2"})
    server, url = start(state)
    try:
        res = _gh(url).share(UPSTREAM, {"a.cbl": "x"}, "t", "b", "x")
        assert res.branch == "cblstudio/x-3"
    finally:
        server.shutdown()


def test_own_repository_needs_no_fork():
    state = State(login="DieselTech")
    server, url = start(state)
    try:
        state.branches[UPSTREAM] = set()
        res = _gh(url).share(UPSTREAM, {"a.cbl": "x"}, "t", "b", "x")
        assert res.fork == UPSTREAM
        assert not any(p.endswith("/forks") for _, p, _ in state.calls)
    finally:
        server.shutdown()


def test_bad_token_is_explained(fake):
    _, url = fake
    with pytest.raises(GitHubError, match="didn't accept the token"):
        _gh(url, token="wrong").share(UPSTREAM, {"a.cbl": "x"}, "t", "b", "x")
    with pytest.raises(GitHubError, match="Couldn't reach GitHub"):
        GitHub("good", "http://127.0.0.1:1", timeout=2).login()


def test_tree_paths_lists_files_only(fake):
    _, url = fake
    assert _gh(url).tree_paths(UPSTREAM, "main") == EXISTING


def test_branch_name():
    assert branch_name("[Marvel] 2025 One World Under Doom (MG)") == "cblstudio/marvel-2025-one-world-under-doom-mg"
    assert branch_name("!!!") == "cblstudio/reading-list"


# ---------- what goes into the pull request ----------

FOLDERS = folders_of(EXISTING + ["Marvel/Events/unsorted/a.cbl", "Other/Star Wars/CBRO/b.cbl"])


def test_folder_suggestions():
    assert suggest_folder("Marvel", "LoCG", FOLDERS) == "Marvel/Events/LoCG"
    assert suggest_folder("Marvel", "MG", FOLDERS) == "Marvel/Master Reading Order/Marvel Guides"
    assert suggest_folder("Marvel", "HTLC", FOLDERS) == "Marvel/Events/unsorted"
    assert suggest_folder("DC Comics", "LoCG", FOLDERS) == "DC/Events/LoCG"
    # A publisher without its own folder doesn't land in someone else's site folder.
    assert suggest_folder("Archie Comics", "CBRO", FOLDERS) == "Other"
    assert suggest_folder("Archie Comics", "CBRO", FOLDERS + ["Other/unsorted"]) == "Other/unsorted"
    assert clean_folder(" Marvel\\Events/../LoCG: x/ ") == "Marvel/Events/LoCG- x"


def test_build_files_title_and_body(matcher):
    lm = matcher.match_list(parse_text("Fantastic Four (2023) #28\nNo Such Series (1991) #1\n"
                                       "Fantastic Four (2023) #29").lists[0], (2025, 2026))
    rep = check_list(lm)
    items = [("[Marvel] Thanos War (WEB-CBRO)", lm, rep)]
    files = build_files(items, "Marvel/Events/LoCG", EXISTING)
    f = files[0]
    assert f.path == "Marvel/Events/LoCG/[Marvel] Thanos War (WEB-CBRO).cbl" and f.issues == 2
    assert not f.exists and f.same_name_elsewhere == "Marvel/Events/CBRO/1972-1981 - Part 2/[Marvel] Thanos War (WEB-CBRO).cbl"
    assert "<Name>[Marvel] Thanos War (WEB-CBRO)</Name>" in f.xml and f.xml.count("<Book ") == 2

    same = build_files(items, "Marvel/Events/CBRO/1972-1981 - Part 2", EXISTING)[0]
    assert same.exists and not same.same_name_elsewhere

    # Fixing a list opened from the repository's CBL: it replaces that file where it is.
    fix = build_files(items, "Marvel/Events/LoCG", EXISTING, replace_same_name=True)
    assert fix[0].path == "Marvel/Events/CBRO/1972-1981 - Part 2/[Marvel] Thanos War (WEB-CBRO).cbl"
    assert fix[0].exists and not fix[0].same_name_elsewhere
    assert pull_title(fix, "Doom") == "Fix [Marvel] Thanos War (WEB-CBRO)"
    fix_body = pull_body(fix, items, "", None, {fix[0].path: ["- Removed (1):", "  - X (2000) #1"]})
    assert f"**Changes to `{fix[0].path}`**" in fix_body and "  - X (2000) #1" in fix_body
    assert "- No change to the issues" in pull_body(fix, items, "", None, {fix[0].path: []})
    assert "Changes to" not in pull_body(fix, items, "", None)
    # A name the repository doesn't have still goes in the chosen folder.
    new = build_files([("Brand New", lm, rep)], "Marvel/Events/LoCG", EXISTING, replace_same_name=True)[0]
    assert new.path == "Marvel/Events/LoCG/Brand New.cbl" and not new.exists
    assert not fix[0].choices and not fix[0].unpicked

    # The same file name in two folders: you pick which one is replaced.
    twice = EXISTING + ["Marvel/Other/[Marvel] Thanos War (WEB-CBRO).cbl"]
    both = build_files(items, "Marvel/Events/LoCG", twice, replace_same_name=True)[0]
    assert both.unpicked and both.choices == sorted(
        [fix[0].path, "Marvel/Other/[Marvel] Thanos War (WEB-CBRO).cbl"], key=str.lower)
    picked = build_files(items, "Marvel/Events/LoCG", twice, replace_same_name=True,
                         picked={"[marvel] thanos war (web-cbro).cbl": "Marvel/Other/[Marvel] Thanos War (WEB-CBRO).cbl"})[0]
    assert picked.path == "Marvel/Other/[Marvel] Thanos War (WEB-CBRO).cbl" and picked.exists and not picked.unpicked
    assert picked.choices and not picked.same_name_elsewhere
    # A pick that isn't one of them still asks; with replacing off nothing is asked.
    assert build_files(items, "", twice, replace_same_name=True, picked={"[marvel] thanos war (web-cbro).cbl": "x.cbl"})[0].unpicked
    off = build_files(items, "Marvel/Events/LoCG", twice)[0]
    assert not off.choices and not off.unpicked and off.path.startswith("Marvel/Events/LoCG/")

    assert pull_title(files, "Doom") == "Add [Marvel] Thanos War (WEB-CBRO)"
    body = pull_body(files, items, "https://leagueofcomicgeeks.com/x", (2025, 2026))
    assert "Reading order from https://leagueofcomicgeeks.com/x" in body and "2025-2026" in body
    assert "1 issue(s) left out" in body and "Made with CBL Studio." in body


def test_pull_status_and_update(fake):
    state, url = fake
    gh = _gh(url)
    res = gh.share(UPSTREAM, {"Marvel/Events/LoCG/A.cbl": "<v1/>"}, "Add A", "b", "A")
    st = gh.pull_status(UPSTREAM, res.pr_number)
    assert (st.state, st.comments, st.branch) == ("open", 0, res.branch)

    state.pull_info[res.pr_number] = {"comments": 2, "review_comments": 1}
    assert gh.pull_status(UPSTREAM, res.pr_number).comments == 3

    # A fix after review: a new commit on the same branch, the renamed file's old path removed.
    gh.update_pull(UPSTREAM, res.pr_number, res.fork, res.branch, {"Marvel/Events/LoCG/B.cbl": "<v2/>"},
                   "Fix A", remove=["Marvel/Events/LoCG/A.cbl"])
    tree = state.trees[-1]["tree"]
    assert {"path": "Marvel/Events/LoCG/B.cbl", "mode": "100644", "type": "blob", "content": "<v2/>"} in tree
    assert {"path": "Marvel/Events/LoCG/A.cbl", "mode": "100644", "type": "blob", "sha": None} in tree
    assert state.commits[-1]["message"] == "Fix A" and len(state.pulls) == 1  # no second pull request

    state.pull_info[res.pr_number] = {"merged": True, "state": "closed"}
    assert gh.pull_status(UPSTREAM, res.pr_number).state == "merged"
    with pytest.raises(GitHubError, match="is merged"):
        gh.update_pull(UPSTREAM, res.pr_number, res.fork, res.branch, {"x.cbl": "x"}, "m")
