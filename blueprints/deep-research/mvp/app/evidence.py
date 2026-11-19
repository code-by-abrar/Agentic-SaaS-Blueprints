"""Evidence checks: the code that decides which findings are allowed into the report.

A research worker submits findings as (claim, url, quote). Before a finding can
be used, code checks that:

1. the URL is a page the worker actually fetched in this run, and
2. the quote really appears in the text of that page.

Findings that fail are dropped and counted. The writer only ever sees quotes
that passed, so every citation in the final report points at text that was on
a real page. The model can't invent a source or a quote and get it through.

Everything here is pure functions over response blocks and plain data, so it
is easy to test.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit, urlunsplit

MIN_QUOTE_CHARS = 20
MAX_QUOTE_CHARS = 600
_MIN_PART_CHARS = 8

_CHAR_MAP = str.maketrans(
    {
        "‘": "'", "’": "'", "‚": "'", "‛": "'",
        "“": '"', "”": '"', "„": '"', "‟": '"',
        "‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-", "−": "-",
        " ": " ",
    }
)
_MARKUP_RE = re.compile(r"[*_`#>|]+")
_SPACE_RE = re.compile(r"\s+")
_ELLIPSIS_RE = re.compile(r"\.{3,}|…|\[\.\.\.\]")


@dataclass(frozen=True)
class Page:
    """A page a worker fetched with web_fetch. `text` is None for PDFs and other non-text content."""

    url: str
    title: str
    text: str | None
    retrieved_at: str | None = None


@dataclass(frozen=True)
class Finding:
    """A finding as the worker submitted it (not checked yet)."""

    claim: str
    url: str
    quote: str


@dataclass(frozen=True)
class VerifiedFinding:
    claim: str
    url: str
    title: str
    quote: str
    quote_checked: bool  # False when the page wasn't text (e.g. a PDF), so the quote couldn't be checked


@dataclass
class Activity:
    """What a worker did on the web, counted from the response blocks."""

    searches: list[str] = field(default_factory=list)
    fetches: list[str] = field(default_factory=list)
    search_errors: int = 0
    fetch_errors: int = 0


@dataclass
class Source:
    """One web page in the final report, with every checked quote taken from it."""

    number: int
    url: str
    title: str
    findings: list[VerifiedFinding] = field(default_factory=list)


def normalize_url(url: str) -> str:
    """Comparable form of a URL: lowercase scheme and host, no fragment, no trailing slash."""
    url = url.strip()
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    if not parts.scheme or not parts.netloc:
        return url
    path = parts.path.rstrip("/") if parts.path not in ("", "/") else ""
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, parts.query, ""))


def normalize_text(text: str) -> str:
    """Lowercase, plain punctuation, no Markdown markers, single spaces."""
    text = unicodedata.normalize("NFKC", text).translate(_CHAR_MAP)
    text = _MARKUP_RE.sub(" ", text)
    return _SPACE_RE.sub(" ", text).strip().lower()


def quote_in_text(quote: str, text: str) -> bool:
    """True when the quote appears in the text, ignoring case, spacing, curly quotes and Markdown.

    A quote may skip words with an ellipsis ("first part ... second part"); then
    every part must appear, in order.
    """
    haystack = normalize_text(text)
    parts = [normalize_text(p) for p in _ELLIPSIS_RE.split(quote)]
    parts = [p.strip(" .,;:") for p in parts]
    parts = [p for p in parts if len(p) >= _MIN_PART_CHARS]
    if not parts or sum(len(p) for p in parts) < MIN_QUOTE_CHARS:
        return False
    position = 0
    for part in parts:
        found = haystack.find(part, position)
        if found < 0:
            return False
        position = found + len(part)
    return True


def _blocks(responses: Iterable[Any]) -> Iterable[Any]:
    for response in responses:
        yield from response.content


def collect_activity(responses: Iterable[Any]) -> Activity:
    """Searches and fetches the worker made, and how many failed."""
    activity = Activity()
    for block in _blocks(responses):
        if block.type == "server_tool_use" and block.name == "web_search":
            activity.searches.append(str(block.input.get("query", "")))
        elif block.type == "server_tool_use" and block.name == "web_fetch":
            activity.fetches.append(str(block.input.get("url", "")))
        elif block.type == "web_search_tool_result" and not isinstance(block.content, list):
            activity.search_errors += 1  # an error object instead of a list of results
        elif block.type == "web_fetch_tool_result" and block.content.type != "web_fetch_result":
            activity.fetch_errors += 1
    return activity


def collect_pages(responses: Iterable[Any]) -> dict[str, Page]:
    """Every page fetched successfully, keyed by normalized URL.

    A page is stored under the URL Claude asked for and under the URL in the
    result (they differ after a redirect), so a finding can use either.
    """
    blocks = list(_blocks(responses))
    requested = {
        b.id: str(b.input.get("url", ""))
        for b in blocks
        if b.type == "server_tool_use" and b.name == "web_fetch"
    }
    pages: dict[str, Page] = {}
    for block in blocks:
        if block.type != "web_fetch_tool_result" or block.content.type != "web_fetch_result":
            continue
        result = block.content
        document = result.content
        text = document.source.data if document.source.type == "text" else None
        page = Page(url=result.url, title=(document.title or "").strip() or result.url, text=text,
                    retrieved_at=result.retrieved_at)
        for url in (result.url, requested.get(block.tool_use_id, "")):
            if url:
                pages.setdefault(normalize_url(url), page)
    return pages


def verify_findings(
    findings: list[Finding], pages: dict[str, Page], max_findings: int
) -> tuple[list[VerifiedFinding], dict[str, int]]:
    """Keep findings whose URL was fetched and whose quote is on that page. Count the rest by reason."""
    dropped: Counter[str] = Counter({"not_fetched": 0, "quote_not_found": 0, "bad_quote": 0, "duplicate": 0,
                                     "over_limit": 0})
    kept: list[VerifiedFinding] = []
    seen: set[tuple[str, str]] = set()
    for finding in findings:
        claim = " ".join(finding.claim.split())
        quote = " ".join(finding.quote.split())
        page = pages.get(normalize_url(finding.url))
        if page is None:
            dropped["not_fetched"] += 1
            continue
        if not claim or not MIN_QUOTE_CHARS <= len(quote) <= MAX_QUOTE_CHARS:
            dropped["bad_quote"] += 1
            continue
        checked = page.text is not None
        if checked and not quote_in_text(quote, page.text or ""):
            dropped["quote_not_found"] += 1
            continue
        key = (normalize_url(page.url), normalize_text(quote))
        if key in seen:
            dropped["duplicate"] += 1
            continue
        seen.add(key)
        kept.append(VerifiedFinding(claim=claim, url=page.url, title=page.title, quote=quote, quote_checked=checked))
    dropped["over_limit"] = max(0, len(kept) - max_findings)
    return kept[:max_findings], dict(dropped)


def build_sources(findings_per_task: list[list[VerifiedFinding]]) -> list[Source]:
    """One numbered source per page, in a stable order: first task first, then the order of findings."""
    by_url: dict[str, Source] = {}
    for findings in findings_per_task:
        for finding in findings:
            key = normalize_url(finding.url)
            if key not in by_url:
                by_url[key] = Source(number=len(by_url) + 1, url=finding.url, title=finding.title)
            source = by_url[key]
            if all(normalize_text(f.quote) != normalize_text(finding.quote) for f in source.findings):
                source.findings.append(finding)
    return list(by_url.values())
