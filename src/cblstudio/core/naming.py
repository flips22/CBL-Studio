"""Default .cbl names in the CBL-ReadingLists style.

    [Marvel] 2012-2015 Part 6.5 World of Avengers (MG)

{publisher} is the most common publisher among the list's matches, {years} the
year range (or the list's own cover-date span), {part} and {title} come from the
page, and {site} is a short name for the site the list came from.
"""

from __future__ import annotations

import re
from collections import Counter
from urllib.parse import urlparse

from .matcher import ListMatch

DEFAULT_TEMPLATE = "[{publisher}] {years} Part {part} {title} ({site})"
NAME_FIELDS = ("publisher", "years", "part", "title", "site", "era", "group")

# Abbreviations used in CBL-ReadingLists file names. Add more in cblstudio.toml [sites].
SITE_ABBREVIATIONS = {
    "marvelguides.com": "MG",
    "leagueofcomicgeeks.com": "LoCG",
    "comicbookreadingorders.com": "CBRO",
    "readingorders.com": "RO",
    "cmro.travis-starnes.com": "CMRO",
    "comicbookherald.com": "CBH",
    "howtolovecomics.com": "HTLC",
    "comicbooktreasury.com": "CBT",
    "comicsbackissues.com": "CBI",
    "marvel.com": "Marvel.com",
    "dc.com": "DC.com",
}


def site_abbreviation(source: str, extra: dict[str, str] | None = None) -> str:
    """"https://marvelguides.com/..." -> "MG". Pasted text and files give ""."""
    if not source or not source.lower().startswith(("http://", "https://")):
        return ""
    host = (urlparse(source).hostname or "").lower().removeprefix("www.")
    table = {**SITE_ABBREVIATIONS, **{k.lower(): v for k, v in (extra or {}).items()}}
    for domain, abbr in table.items():
        if host == domain or host.endswith("." + domain):
            return abbr
    return host


def main_publisher(lm: ListMatch) -> str:
    """The publisher of most matched issues in the list."""
    counts = Counter(r.group.chosen.volume.publisher for r in lm.rows
                     if r.issue and not r.deleted and r.group.chosen and r.group.chosen.volume.publisher)
    return counts.most_common(1)[0][0] if counts else ""


def list_years(lm: ListMatch, year_range: tuple[int, int] | None = None) -> str:
    """"2012-2015" from the year range you gave, else the span of the list's cover dates."""
    if year_range:
        lo, hi = year_range
    else:
        years = [r.issue.cover_year for r in lm.rows if r.issue and not r.deleted and r.issue.cover_year]
        if not years:
            return ""
        lo, hi = min(years), max(years)
    return str(lo) if lo == hi else f"{lo}-{hi}"


def format_name(template: str, **fields: str) -> str:
    """Fill a name template, dropping parts whose field is empty.

    "Part {part}" disappears when there is no part, and empty "[]" or "()" go away,
    so a pasted list without a site or part still gets a clean name.
    """
    values = {k: (str(fields.get(k) or "")).strip() for k in NAME_FIELDS}
    if not values["part"]:
        template = re.sub(r"\bPart\s*\{part\}", "", template, flags=re.I)
    name = template
    for key, value in values.items():
        name = name.replace("{" + key + "}", value)
    name = re.sub(r"\[\s*\]|\(\s*\)", "", name)
    return " ".join(name.split()).strip(" -")


def default_name(lm: ListMatch, template: str = DEFAULT_TEMPLATE, source: str = "",
                 year_range: tuple[int, int] | None = None, era: str = "", group: str = "",
                 sites: dict[str, str] | None = None, site: str = "") -> str:
    """`site` is the abbreviation an adapter recognized from a saved page ("Redwing");
    it can be renamed in cblstudio.toml [sites] by using it as the key."""
    if site:
        site = {k.lower(): v for k, v in (sites or {}).items()}.get(site.lower(), site)
    return format_name(
        template,
        publisher=main_publisher(lm),
        years=list_years(lm, year_range),
        part=lm.part,
        title=lm.title,
        site=site or site_abbreviation(source, sites),
        era=era,
        group=group,
    )
