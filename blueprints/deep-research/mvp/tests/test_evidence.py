from app.evidence import (
    Finding,
    Page,
    VerifiedFinding,
    build_sources,
    collect_activity,
    collect_pages,
    normalize_url,
    quote_in_text,
    verify_findings,
)
from tests.fakes import (
    PAGE_TEXT,
    PAGE_URL,
    QUOTE,
    fetch,
    fetch_error,
    fetch_pdf,
    fetch_result,
    message,
    search,
    search_error,
    search_results,
)

PAGE = Page(url=PAGE_URL, title="Solar Report 2026", text=PAGE_TEXT)


def test_normalize_url() -> None:
    assert normalize_url("HTTPS://Example.ORG/Report/#section") == "https://example.org/Report"
    assert normalize_url(" https://example.org/ ") == "https://example.org"
    assert normalize_url("https://example.org/a?b=1") == "https://example.org/a?b=1"
    assert normalize_url("not a url") == "not a url"


def test_quote_matches_despite_case_spacing_quotes_and_markdown() -> None:
    page = 'The agency said: “Installations **grew** by 40 percent” – a record.'
    assert quote_in_text('installations grew by 40 percent" - a record', page)
    assert quote_in_text("The agency said:   \"Installations grew", page)


def test_quote_with_ellipsis_needs_every_part_in_order() -> None:
    assert quote_in_text("Rooftop solar installations grew ... according to the national energy agency", PAGE_TEXT)
    assert quote_in_text("Rooftop solar installations grew [...] Costs fell for the third year", PAGE_TEXT)
    assert not quote_in_text("Costs fell for the third year ... Rooftop solar installations grew", PAGE_TEXT)


def test_quote_not_on_page_or_too_short_fails() -> None:
    assert not quote_in_text("Rooftop solar installations grew by 90 percent in 2025", PAGE_TEXT)
    assert not quote_in_text("solar", PAGE_TEXT)
    assert not quote_in_text("", PAGE_TEXT)


def test_collect_pages_handles_redirects_pdfs_and_errors() -> None:
    response = message(
        [
            fetch("s1", "http://example.org/old"),
            fetch_result("s1", "https://example.org/new", "Moved page text.", title="New page"),
            fetch("s2", "https://example.org/report.pdf"),
            fetch_pdf("s2", "https://example.org/report.pdf"),
            fetch("s3", "https://example.org/broken"),
            fetch_error("s3"),
        ],
        "end_turn",
    )
    pages = collect_pages([response])
    # Reachable under the URL Claude asked for and the URL it ended up at.
    assert pages["http://example.org/old"].text == "Moved page text."
    assert pages["https://example.org/new"].title == "New page"
    assert pages["https://example.org/report.pdf"].text is None
    assert "https://example.org/broken" not in pages


def test_collect_activity_counts_searches_fetches_and_errors() -> None:
    response = message(
        [
            search("s1", "solar growth"),
            search_results("s1", [(PAGE_URL, "Solar")]),
            search("s2", "solar costs"),
            search_error("s2"),
            fetch("s3", PAGE_URL),
            fetch_error("s3"),
        ]
    )
    activity = collect_activity([response])
    assert activity.searches == ["solar growth", "solar costs"]
    assert activity.fetches == [PAGE_URL]
    assert activity.search_errors == 1 and activity.fetch_errors == 1


def test_verify_findings_keeps_only_quotes_on_fetched_pages() -> None:
    pdf = Page(url="https://example.org/r.pdf", title="PDF", text=None)
    pages = {normalize_url(PAGE_URL): PAGE, normalize_url(pdf.url): pdf}
    findings = [
        Finding("Solar grew 40%.", PAGE_URL + "/", QUOTE),  # trailing slash still matches
        Finding("Solar grew 90%.", PAGE_URL, "Rooftop solar installations grew by 90 percent"),
        Finding("Costs fell.", "https://other.example/never-fetched", "Costs fell for the third year in a row."),
        Finding("Too short.", PAGE_URL, "grew"),
        Finding("Solar grew 40% again.", PAGE_URL, QUOTE),
        Finding("PDF says so.", pdf.url, "A quote that can't be checked in a PDF."),
    ]
    kept, dropped = verify_findings(findings, pages, max_findings=8)

    assert [k.claim for k in kept] == ["Solar grew 40%.", "PDF says so."]
    assert kept[0].quote_checked is True and kept[0].url == PAGE_URL and kept[0].title == "Solar Report 2026"
    assert kept[1].quote_checked is False
    assert dropped == {"not_fetched": 1, "quote_not_found": 1, "bad_quote": 1, "duplicate": 1, "over_limit": 0}


def test_verify_findings_applies_the_limit() -> None:
    pages = {normalize_url(PAGE_URL): PAGE}
    findings = [
        Finding("One.", PAGE_URL, QUOTE),
        Finding("Two.", PAGE_URL, "Costs fell for the third year in a row."),
        Finding("Three.", PAGE_URL, "according to the national energy agency"),
    ]
    kept, dropped = verify_findings(findings, pages, max_findings=2)
    assert [k.claim for k in kept] == ["One.", "Two."]
    assert dropped["over_limit"] == 1


def _vf(url: str, quote: str, title: str = "T") -> VerifiedFinding:
    return VerifiedFinding(claim="c", url=url, title=title, quote=quote, quote_checked=True)


def test_build_sources_numbers_pages_in_task_order_and_merges_quotes() -> None:
    a, b, c = "https://a.example/x", "https://b.example/y", "https://c.example/z"
    sources = build_sources(
        [
            [_vf(b, "quote one from b"), _vf(a, "quote from a")],
            [_vf(b + "/", "quote two from b"), _vf(c, "quote from c"), _vf(b, "quote one from b")],
        ]
    )
    assert [(s.number, s.url) for s in sources] == [(1, b), (2, a), (3, c)]
    assert [f.quote for f in sources[0].findings] == ["quote one from b", "quote two from b"]
