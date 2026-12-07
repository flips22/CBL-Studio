"""Turn a source (pasted text, a web page, saved HTML) into reading lists.

All sources end up as a sequence of (kind, text) items that go through the same
line classifier, so a fix to issue-line parsing helps every source at once.
"""

from .cblfile import CBLError, parse_cbl, parse_cbls
from .html import parse_html
from .text import parse_text
from .web import FetchError, fetch, parse_url

__all__ = ["parse_text", "parse_html", "parse_url", "parse_cbl", "parse_cbls", "fetch", "FetchError", "CBLError"]
