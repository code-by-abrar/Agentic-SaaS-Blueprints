from dataclasses import replace

import pytest

from app.evidence import Source, VerifiedFinding
from app.llm import AgentError
from app.writer import TaskNotes, Writer, build_writer_input, measure_coverage, render_report
from tests.conftest import TODAY
from tests.fakes import FakeClient, cite, message, report_message, text

A = "https://a.example/solar"
B = "https://b.example/costs"


def _source(number: int, url: str, quotes: list[str], title: str = "Page") -> Source:
    return Source(number, url, title, [VerifiedFinding("claim", url, title, q, True) for q in quotes])


SOURCES = [
    _source(1, A, ["Rooftop solar installations grew by 40 percent in 2025"], title="Solar Report"),
    _source(2, B, ["Panel prices fell 12 percent in 2025.", "Installation labour costs rose slightly."]),
]
NOTES = [
    TaskNotes("How fast did it grow?", "done", "It grew fast.", "No 2026 data."),
    TaskNotes("Who pays for it?", "failed"),
]


def test_writer_input_has_one_citable_search_result_per_page() -> None:
    content = build_writer_input("Is solar growing?", "Solar", "Assuming Pakistan.", NOTES, SOURCES, TODAY)

    intro = content[0]["text"]
    assert "Research question: Is solar growing?" in intro
    assert "Assumptions agreed with the user: Assuming Pakistan." in intro
    assert "1. How fast did it grow?\n   Summary: It grew fast.\n   Gaps: No 2026 data." in intro
    assert "2. Who pays for it?\n   Not researched" in intro
    assert content[1] == {
        "type": "search_result",
        "source": A,
        "title": "Solar Report",
        "content": [{"type": "text", "text": "Rooftop solar installations grew by 40 percent in 2025"}],
        "citations": {"enabled": True},
    }
    assert [b["text"] for b in content[2]["content"]] == [
        "Panel prices fell 12 percent in 2025.",
        "Installation labour costs rose slightly.",
    ]
    assert content[-1] == {"type": "text", "text": "Write the report now."}


def test_render_puts_numbers_after_cited_text_and_adds_the_source_list() -> None:
    content = message(
        [
            text("# Solar\n\n"),
            text("Installations grew 40% and panels got cheaper.\n\n", [
                cite(B, "Panel prices fell 12 percent in 2025.", index=1),
                cite(A, "Rooftop solar installations grew by 40 percent in 2025", index=0),
                cite(B, "Panel prices fell 12 percent in 2025.", index=1),
            ]),
            text("This sentence has no source at all, which is worth noticing."),
        ]
    ).content
    report = render_report(content, SOURCES)

    assert report.markdown == (
        "# Solar\n\nInstallations grew 40% and panels got cheaper.[1][2]\n\n"
        "This sentence has no source at all, which is worth noticing."
    )
    assert [(c.number, c.cited_text) for c in report.citations] == [
        (2, "Panel prices fell 12 percent in 2025."),
        (1, "Rooftop solar installations grew by 40 percent in 2025"),
    ]
    assert report.full_markdown.endswith(
        "## Sources\n\n1. [Solar Report](https://a.example/solar)\n2. [Page](https://b.example/costs)\n"
    )
    assert report.coverage == {"statements": 2, "cited_statements": 1, "cited_share": 0.5}
    assert report.warnings == []


def test_citation_with_unknown_source_falls_back_to_its_index() -> None:
    content = message([text("A fact stated in a full sentence here.", [cite("kb://renamed", "q", index=1)])]).content
    report = render_report(content, SOURCES)
    assert report.markdown.endswith("[2]")


def test_reports_without_citations_or_with_few_are_flagged() -> None:
    uncited = render_report(message([text("A fact stated in a full sentence here.")]).content, SOURCES)
    assert "no citations" in uncited.warnings[0]

    few = render_report(
        message([
            text("One fact stated in a full sentence here.", [cite(A, "q")]),
            text("\nTwo facts stated in a full sentence here.\nThree facts stated in a full sentence here."),
        ]).content,
        SOURCES,
    )
    assert "Less than half" in few.warnings[0]


def test_coverage_ignores_headings_and_short_lines() -> None:
    assert measure_coverage("# Title\n\n## Key findings\n\n- Short\n- A longer statement with a source [1]") == {
        "statements": 1, "cited_statements": 1, "cited_share": 1.0,
    }


def _writer(settings, responses, **overrides):
    client = FakeClient(responses)
    return Writer(client, replace(settings, **overrides)), client


def test_writer_streams_with_a_generous_output_limit(settings) -> None:
    writer, client = _writer(settings, [report_message(url=A, quote=SOURCES[0].findings[0].quote)])
    report, usage = writer.write("Is solar growing?", "Solar", "", NOTES, SOURCES, TODAY)

    assert client.streamed == [True]
    request = client.requests[0]
    assert request["max_tokens"] == 64000
    assert request["output_config"] == {"effort": "high"}
    assert "tools" not in request
    assert request["messages"][0]["role"] == "user"
    assert "[1]" in report.markdown
    assert usage.output_tokens == 1500


def test_writer_refusal_and_empty_reports_raise(settings) -> None:
    writer, _ = _writer(settings, [message([], "refusal")])
    with pytest.raises(AgentError) as info:
        writer.write("q", "t", "", NOTES, SOURCES, TODAY)
    assert info.value.code == "refused"

    writer, _ = _writer(settings, [message([text("   ")])])
    with pytest.raises(AgentError) as info:
        writer.write("q", "t", "", NOTES, SOURCES, TODAY)
    assert info.value.code == "empty_report"


def test_cut_off_report_is_kept_with_a_warning(settings) -> None:
    writer, _ = _writer(settings, [report_message(url=A, stop_reason="max_tokens")])
    report, _ = writer.write("q", "t", "", NOTES, SOURCES, TODAY)
    assert report.warnings[0] == "The report was cut off before it finished."
