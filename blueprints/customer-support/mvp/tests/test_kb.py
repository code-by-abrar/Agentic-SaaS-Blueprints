from pathlib import Path

import pytest

from app.kb import KnowledgeBase, parse_article, tokenize


def test_articles_are_split_into_sections(kb: KnowledgeBase) -> None:
    ids = {chunk.id for chunk in kb.chunks}
    assert "shipping#delivery-times" in ids
    assert "returns-and-refunds#return-window" in ids
    chunk = next(c for c in kb.chunks if c.id == "shipping#delivery-times")
    assert chunk.title == "Shipping > Delivery times"
    assert len(chunk.paragraphs) == 2


@pytest.mark.parametrize(
    ("query", "expected_top"),
    [
        ("how long does express shipping take", "shipping#delivery-times"),
        ("return window", "returns-and-refunds#return-window"),
        ("reset password", "account#resetting-your-password"),
        ("damaged item", "returns-and-refunds#damaged-or-wrong-items"),
        ("charged twice", "payments#failed-or-double-payments"),
        ("warranty electronics", "warranty#warranty-period"),
    ],
)
def test_search_ranks_the_right_section_first(kb: KnowledgeBase, query: str, expected_top: str) -> None:
    results = kb.search(query)
    assert results, f"no results for {query!r}"
    assert results[0][0].id == expected_top


def test_search_returns_nothing_for_unrelated_text(kb: KnowledgeBase) -> None:
    assert kb.search("xyzzy qwerty") == []
    assert kb.search("the and of") == []  # only stopwords


def test_search_result_block_is_citable(kb: KnowledgeBase) -> None:
    chunk = kb.search("return window")[0][0]
    block = chunk.to_search_result()
    assert block["type"] == "search_result"
    assert block["source"] == "kb://returns-and-refunds#return-window"
    assert block["citations"] == {"enabled": True}
    assert all(item["type"] == "text" and item["text"] for item in block["content"])


def test_tokenize_stems_and_drops_stopwords() -> None:
    assert tokenize("How long does shipping take?") == ["long", "ship", "take"]
    assert tokenize("Refunds") == tokenize("refund")


def test_parse_article_ignores_text_before_first_section(tmp_path: Path) -> None:
    path = tmp_path / "faq.md"
    path.write_text("# FAQ\n\nIntro text.\n\n## Question one\n\nAnswer one.\n", encoding="utf-8")
    chunks = parse_article(path)
    assert [(c.id, c.title, c.paragraphs) for c in chunks] == [("faq#question-one", "FAQ > Question one", ("Answer one.",))]
