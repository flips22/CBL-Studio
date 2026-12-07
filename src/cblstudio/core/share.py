"""What a shared pull request contains: file paths, the folder to use, title and text.

CBL-ReadingLists keeps lists under Publisher/Category/Site/..., for example
Marvel/Events/LoCG or Marvel/Master Reading Order/Marvel Guides, and not every
publisher uses every level. So the app suggests a folder from the repository's own
folders and you can change it before anything is sent.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import PurePosixPath

from .cbl import safe_filename, to_xml
from .matcher import ListMatch
from .naming import main_publisher
from .validate import ListReport

# ComicVine publisher -> top folder in CBL-ReadingLists.
PUBLISHER_FOLDERS = {
    "marvel": "Marvel", "dc comics": "DC", "image": "Image", "idw publishing": "IDW",
    "dark horse comics": "Dark Horse", "boom! studios": "Boom", "valiant": "Valiant", "vertigo": "Vertigo",
    "rebellion": "Rebellion", "2000 ad": "Rebellion", "zenescope entertainment": "Zenescope",
}
# Site abbreviation (the "(MG)" in a list name) -> the folder name the repository uses for it.
SITE_FOLDERS = {"MG": "Marvel Guides", "CBRO": "CBRO", "LoCG": "LoCG", "CBT": "CBT", "CMRO": "CMRO",
                "Marvel.com": "Official", "DC.com": "Official", "HTLC": "HTLC", "CBH": "CBH"}


def publisher_folder(publisher: str) -> str:
    return PUBLISHER_FOLDERS.get((publisher or "").strip().lower(), "Other")


def folders_of(paths: list[str]) -> list[str]:
    """Every folder that holds a file, from a list of file paths, sorted."""
    out = set()
    for p in paths:
        parent = PurePosixPath(p).parent
        while str(parent) not in (".", ""):
            out.add(str(parent))
            parent = parent.parent
    return sorted(out, key=str.lower)


def suggest_folder(publisher: str, site: str, folders: list[str]) -> str:
    """The most likely folder for a list from this publisher and site."""
    top = publisher_folder(publisher)
    site_dir = SITE_FOLDERS.get(site, site)
    have = {f.lower(): f for f in folders}
    if site_dir:
        for category in ("Events", "Master Reading Order", "Characters", "Teams"):
            if (hit := have.get(f"{top}/{category}/{site_dir}".lower())):
                return hit
        if top != "Other":  # "Other" mixes publishers, so a site folder there is someone else's
            for f in folders:  # any folder of this publisher named after the site
                if f.lower().startswith(top.lower() + "/") and PurePosixPath(f).name.lower() == site_dir.lower():
                    return f
    for fallback in (f"{top}/Events/unsorted", f"{top}/unsorted", top):
        if (hit := have.get(fallback.lower())):
            return hit
    return f"{top}/Events/{site_dir}" if site_dir else f"{top}/unsorted"


def clean_folder(folder: str) -> str:
    """A repository folder as typed: forward slashes, no leading/trailing slash, no "..".

    Each part is made file-system safe the same way list names are.
    """
    parts = [p for p in folder.replace("\\", "/").split("/") if p.strip() and p.strip() not in (".", "..")]
    return "/".join(safe_filename(p.strip()) for p in parts)


@dataclass
class ShareFile:
    name: str          # the list name (also the file name, without .cbl)
    path: str          # where it goes in the repository
    xml: str
    issues: int
    exists: bool = False             # a file is already at this path (it gets replaced)
    same_name_elsewhere: str = ""    # a file with this name is in another folder
    # With replacing on and this name in several folders: every one of them. Until you
    # pick one (`picked`), `path` is only the first and `unpicked` is set.
    choices: list[str] = field(default_factory=list)
    unpicked: bool = False


def build_files(items: list[tuple[str, ListMatch, ListReport]], folder: str, repo_paths: list[str],
                include_review: bool = True, replace_same_name: bool = False,
                picked: dict[str, str] | None = None) -> list[ShareFile]:
    """The .cbl files to share: (list name, list, checks) -> path and contents.

    With `replace_same_name`, a list whose file name is already in the repository goes
    where that file is, replacing it (fixing a list opened from that CBL), whatever
    `folder` says; the others go in `folder`. When that name is in several folders, `picked`
    (file name, lower case -> path) says which one is replaced."""
    folder = clean_folder(folder)
    existing = {p.lower(): p for p in repo_paths}
    by_name: dict[str, list[str]] = {}
    for p in repo_paths:
        by_name.setdefault(PurePosixPath(p).name.lower(), []).append(p)
    picked = {k.lower(): v for k, v in (picked or {}).items()}
    out = []
    for name, lm, rep in items:
        name = safe_filename(name)
        path = f"{folder}/{name}.cbl" if folder else f"{name}.cbl"
        key = f"{name}.cbl".lower()
        same = sorted(by_name.get(key, []), key=str.lower)
        other = same[0] if same else ""
        choices: list[str] = []
        unpicked = False
        if replace_same_name and same:
            if len(same) > 1:
                choices = same
                pick = picked.get(key, "")
                unpicked = pick not in same
                other = same[0] if unpicked else pick
            path = other
        rl = lm.to_reading_list(name, include_review=include_review)
        out.append(ShareFile(name, path, to_xml(rl), rep.will_write, path.lower() in existing,
                             other if other and other.lower() != path.lower() else "",
                             choices, unpicked))
    return out


def pull_title(files: list[ShareFile], group: str) -> str:
    if files and all(f.exists for f in files):  # every file replaces one already there
        return f"Fix {files[0].name}" if len(files) == 1 else f"Fix {len(files)} reading lists"
    if len(files) == 1:
        return f"Add {files[0].name}"
    return f"Add {len(files)} reading lists: {group}" if group else f"Add {len(files)} reading lists"


def pull_body(files: list[ShareFile], items: list[tuple[str, ListMatch, ListReport]], source: str,
              year_range: tuple[int, int] | None, changes: dict[str, list[str]] | None = None) -> str:
    """The pull request's description: where the lists came from and how they were checked.

    `changes` ({path: bullet lines}, from cbldiff.cbl_changes) says what a fix changed in
    a file it replaces."""
    lines = []
    if source.startswith(("http://", "https://")):
        lines.append(f"Reading order from {source}")
    if year_range:
        lines.append(f"Year range used for matching: {year_range[0]}-{year_range[1]}")
    lines += ["", "| List | Issues | Notes |", "| --- | --- | --- |"]
    for f, (_, lm, rep) in zip(files, items):
        notes = []
        left = sum(1 for p in rep.problems if p.severity == "left_out")
        if left:
            notes.append(f"{left} issue(s) left out (no ComicVine match or not confirmed)")
        if rep.duplicates_removed:
            notes.append(f"{rep.duplicates_removed} duplicate(s) removed")
        warn = sum(1 for p in rep.problems if p.severity == "warn")
        if warn:
            notes.append(f"{warn} check warning(s)")
        if f.exists:
            notes.append("replaces the existing file")
        lines.append(f"| `{f.path}` | {f.issues} | {'; '.join(notes) or 'all issues matched'} |")
    for f in files:
        if f.exists and (f.path in (changes or {})):
            lines += ["", f"**Changes to `{f.path}`**", ""]
            lines += changes[f.path] or ["- No change to the issues: same books, same order."]
    publisher = main_publisher(items[0][1]) if items else ""
    lines += ["",
              "Every issue was matched to ComicVine IDs against a local ComicVine database and checked "
              "for duplicates and out-of-order cover dates."
              + (f" Main publisher: {publisher}." if publisher else ""),
              "", "Made with CBL Studio."]
    return "\n".join(lines).lstrip("\n")  # no blank first line when there's no source page
