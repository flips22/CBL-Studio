"""Settings loaded from cblstudio.toml (and a few environment variables, for Docker)."""

from __future__ import annotations

import json
import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

CONFIG_NAME = "cblstudio.toml"
SHARE_REPO = "DieselTech/CBL-ReadingLists"  # where shared lists go, unless [github] repo says otherwise


@dataclass
class MatchSettings:
    publisher_blacklist: list[str] = field(default_factory=list)
    publisher_preferred: list[str] = field(default_factory=list)
    series_blacklist: list[int] = field(default_factory=list)
    # Status thresholds (score is 0-100).
    ok_threshold: float = 85.0
    review_threshold: float = 55.0
    # A confident match must beat the runner-up by at least this much.
    margin: float = 5.0


@dataclass
class Settings:
    localcv_path: Path | None = None
    index_path: Path | None = None
    learned_path: Path = Path("data/learned.db")
    output_dir: Path = Path("output")
    matching: MatchSettings = field(default_factory=MatchSettings)
    sites: dict[str, str] = field(default_factory=dict)  # extra site abbreviations: domain -> "MG"
    mylar_url: str = ""  # e.g. http://mylar:8090/  (Year in Review compares against it)
    mylar_api_key: str = ""
    comicvine_api_key: str = ""  # Data management: add issues localcv.db is missing
    github_token: str = ""  # for sharing lists as pull requests; GITHUB_TOKEN overrides it
    github_repo: str = SHARE_REPO
    github_api: str = "https://api.github.com"
    password: str = ""  # [gui] password / CBLSTUDIO_PASSWORD: asked for before any page opens
    # Saved copies of followed pages (events, a timeline's reading orders); 0 days = off.
    page_cache_path: Path | None = None
    page_cache_days: float = 14
    releases_path: Path | None = None  # weekly releases (releases.db); next to localcv.db by default
    source: Path | None = None  # the file these settings came from

    @property
    def resolved_index_path(self) -> Path | None:
        if self.index_path:
            return self.index_path
        if self.localcv_path:
            return self.localcv_path.with_name("cblstudio-index.db")
        return None

    @property
    def resolved_releases_path(self) -> Path:
        if self.releases_path:
            return self.releases_path
        if self.localcv_path:
            return self.localcv_path.with_name("releases.db")
        return self.learned_path.with_name("releases.db")

    @property
    def resolved_page_cache_path(self) -> Path:
        return self.page_cache_path or self.learned_path.with_name("cblstudio-pages.db")

    def page_cache(self):
        from .core.pagecache import PageCache

        return PageCache(self.resolved_page_cache_path, self.page_cache_days)


def find_config(start: Path | None = None) -> Path | None:
    candidates = [(start or Path.cwd()) / CONFIG_NAME, Path.home() / ".cblstudio" / CONFIG_NAME]
    return next((p for p in candidates if p.is_file()), None)


def _env(settings: Settings) -> Settings:
    """Environment variables win over the file, so secrets can stay out of it (Docker).

    Only when set to something: compose.yaml passes them through even when empty.
    """
    settings.github_token = (os.environ.get("GITHUB_TOKEN") or settings.github_token).strip()
    settings.mylar_url = (os.environ.get("CBLSTUDIO_MYLAR_URL") or settings.mylar_url).strip()
    settings.mylar_api_key = (os.environ.get("CBLSTUDIO_MYLAR_API_KEY") or settings.mylar_api_key).strip()
    settings.comicvine_api_key = (os.environ.get("CBLSTUDIO_COMICVINE_API_KEY") or settings.comicvine_api_key).strip()
    settings.password = os.environ.get("CBLSTUDIO_PASSWORD") or settings.password  # spaces count in a password
    # Where localcv.db is (the Docker image sets it when a /comicvine folder is mapped in).
    # The indexes and releases.db go next to it unless the file names them.
    localcv = (os.environ.get("CBLSTUDIO_LOCALCV_PATH") or "").strip()
    if localcv:
        settings.localcv_path = Path(localcv).expanduser()
    return settings


def load_settings(path: Path | None = None) -> Settings:
    path = path or find_config()
    if path is None:
        return _env(Settings())
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    base = path.parent

    def p(key: str) -> Path | None:
        val = raw.get(key)
        if not val:
            return None
        val = Path(val).expanduser()
        return val if val.is_absolute() else base / val

    m = raw.get("matching", {})
    gh = raw.get("github", {})
    return _env(Settings(
        localcv_path=p("localcv_path"),
        index_path=p("index_path"),
        learned_path=p("learned_path") or base / "data" / "learned.db",
        output_dir=p("output_dir") or base / "output",
        matching=MatchSettings(
            publisher_blacklist=list(m.get("publisher_blacklist", [])),
            publisher_preferred=list(m.get("publisher_preferred", [])),
            series_blacklist=[int(x) for x in m.get("series_blacklist", [])],
        ),
        sites={str(k): str(v) for k, v in raw.get("sites", {}).items()},
        mylar_url=str(raw.get("mylar", {}).get("url", "")),
        mylar_api_key=str(raw.get("mylar", {}).get("api_key", "")),
        comicvine_api_key=str(raw.get("comicvine", {}).get("api_key", "")),
        github_token=str(gh.get("token", "")),
        github_repo=str(gh.get("repo", "") or SHARE_REPO),
        github_api=str(gh.get("api_url", "") or "https://api.github.com"),
        password=str(raw.get("gui", {}).get("password", "")),
        page_cache_path=p("page_cache_path"),
        page_cache_days=float(raw.get("page_cache_days", 14)),
        releases_path=p("releases_path"),
        source=path,
    ))


# ---------- saving the publisher blacklist from the app ----------

def _toml_list(names: list[str]) -> str:
    """A TOML array of strings, a few per line like the example config."""
    items = [json.dumps(n, ensure_ascii=False) for n in names]
    lines, line = [], ""
    for item in items:
        if line and len(line) + len(item) + 2 > 88:
            lines.append(line.rstrip())
            line = ""
        line += item + ", "
    if line:
        lines.append(line.rstrip())
    return "[\n" + "".join(f"    {l}\n" for l in lines) + "]" if lines else "[]"


def _array_end(text: str, start: int) -> int:
    """Where the TOML array starting at text[start] == "[" ends (just past its "]")."""
    i, in_str, quote = start + 1, False, ""
    while i < len(text):
        ch = text[i]
        if in_str:
            if ch == "\\" and quote == '"':
                i += 1
            elif ch == quote:
                in_str = False
        elif ch in "\"'":
            in_str, quote = True, ch
        elif ch == "#":
            while i < len(text) and text[i] != "\n":
                i += 1
        elif ch == "]":
            return i + 1
        i += 1
    raise ValueError("publisher_blacklist's list isn't closed")


def save_publisher_blacklist(settings: Settings, names: list[str]) -> Path:
    """Write the blacklist into cblstudio.toml's [matching] section (comments and the rest of
    the file stay as they are), and use it straight away. Returns the file written."""
    names = sorted(dict.fromkeys(n.strip() for n in names if n and n.strip()), key=str.lower)
    path = settings.source or Path(CONFIG_NAME)
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    value = _toml_list(names)
    m = re.search(r"(?m)^\s*publisher_blacklist\s*=\s*", text)
    if m and text.find("[", m.end()) == m.end():
        text = text[:m.end()] + value + text[_array_end(text, m.end()):]
    else:
        section = re.search(r"(?m)^\[matching\]\s*$", text)
        if section:
            at = section.end()
            text = text[:at] + f"\npublisher_blacklist = {value}" + text[at:]
        else:
            text = text.rstrip("\n") + ("\n\n" if text else "") + f"[matching]\npublisher_blacklist = {value}\n"
    tomllib.loads(text)  # never write a file the app can't read back
    path.write_text(text, encoding="utf-8")
    settings.matching.publisher_blacklist = names
    settings.source = path
    return path


def save_comicvine_key(settings: Settings, key: str) -> Path:
    """Write [comicvine] api_key into cblstudio.toml (the rest of the file stays as it is)."""
    key = key.strip()
    path = settings.source or Path(CONFIG_NAME)
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    line = f"api_key = {json.dumps(key)}"
    section = re.search(r"(?m)^\[comicvine\]\s*$", text)
    if section:
        nxt = re.search(r"(?m)^\[", text[section.end():])
        end = section.end() + (nxt.start() if nxt else len(text) - section.end())
        body = text[section.end():end]
        m = re.search(r"(?m)^\s*api_key\s*=.*$", body)
        body = body[:m.start()] + "\n" + line + body[m.end():] if m else "\n" + line + body
        text = text[:section.end()] + body + text[end:]
    else:
        text = text.rstrip("\n") + ("\n\n" if text else "") + f"[comicvine]\n{line}\n"
    tomllib.loads(text)  # never write a file the app can't read back
    path.write_text(text, encoding="utf-8")
    settings.comicvine_api_key = key
    settings.source = path
    return path
