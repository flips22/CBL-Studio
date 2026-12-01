"""Fetch one reading-order page. Only the page the user points at is downloaded."""

from __future__ import annotations

import requests

from ..models import ImportResult
from .html import parse_html

USER_AGENT = "Mozilla/5.0 (compatible; CBLStudio/0.1; reading list builder)"


class FetchError(Exception):
    pass


def fetch(url: str, timeout: float = 30) -> str:
    try:
        r = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=timeout)
    except requests.RequestException as e:
        raise FetchError(f"Could not reach {url}: {e}") from e
    if r.status_code in (403, 429, 503) and ("cloudflare" in r.text.lower() or "cf-ray" in r.headers):
        raise FetchError(
            f"{url} blocks automated downloads (Cloudflare). Save the page from your browser "
            "and import the HTML file, or paste the text instead."
        )
    if r.status_code >= 400:
        raise FetchError(f"{url} returned HTTP {r.status_code}.")
    return r.text


def parse_url(url: str) -> ImportResult:
    return parse_html(fetch(url), url=url)
