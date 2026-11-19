"""Knowledge base: load Markdown articles, split them into sections, search with BM25.

The MVP uses BM25 (keyword search) so it runs with zero extra services.
The production design (see ../02-architecture.md) adds vector search on top
(hybrid retrieval) with PostgreSQL + pgvector.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_STOPWORDS = frozenset(
    "a an and are as at be by can do does for from how i if in is it my of on or "
    "the to was what when where which who why will with you your me we our".split()
)


def _stem(token: str) -> str:
    """Very small stemmer: 'takes' -> 'take', 'refunds' -> 'refund', 'shipping' -> 'ship'.

    Good enough for a help center. Production search uses a real analyzer
    (e.g. PostgreSQL full-text search) plus vector search.
    """
    if len(token) > 5 and token.endswith("ing"):
        token = token[:-3]
        if len(token) > 2 and token[-1] == token[-2]:  # 'shipp' -> 'ship'
            token = token[:-1]
    elif len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
        token = token[:-1]
    return token


def tokenize(text: str) -> list[str]:
    return [_stem(t) for t in _TOKEN_RE.findall(text.lower()) if t not in _STOPWORDS]


def _slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


@dataclass(frozen=True)
class Chunk:
    """One section (## heading) of a knowledge base article."""

    id: str  # e.g. "shipping#delivery-times"
    title: str  # e.g. "Shipping > Delivery times"
    paragraphs: tuple[str, ...]

    @property
    def text(self) -> str:
        return "\n\n".join(self.paragraphs)

    def to_search_result(self) -> dict:
        """Format as a `search_result` content block so Claude can cite it.

        Each paragraph is its own text block, so a citation points at the exact
        paragraph the answer came from.
        """
        return {
            "type": "search_result",
            "source": f"kb://{self.id}",
            "title": self.title,
            "content": [{"type": "text", "text": p} for p in self.paragraphs],
            "citations": {"enabled": True},
        }


def parse_article(path: Path) -> list[Chunk]:
    """Split a Markdown file into chunks, one per `## ` section."""
    lines = path.read_text(encoding="utf-8").splitlines()
    doc_title = path.stem.replace("-", " ").title()
    chunks: list[Chunk] = []
    heading: str | None = None
    buffer: list[str] = []

    def flush() -> None:
        if heading is None:
            return
        paragraphs = tuple(p.strip() for p in "\n".join(buffer).split("\n\n") if p.strip())
        if paragraphs:
            chunks.append(
                Chunk(
                    id=f"{path.stem}#{_slugify(heading)}",
                    title=f"{doc_title} > {heading}",
                    paragraphs=paragraphs,
                )
            )

    for line in lines:
        if line.startswith("# "):
            doc_title = line[2:].strip()
        elif line.startswith("## "):
            flush()
            heading = line[3:].strip()
            buffer = []
        else:
            buffer.append(line)
    flush()
    return chunks


@dataclass
class KnowledgeBase:
    chunks: list[Chunk]
    k1: float = 1.5
    b: float = 0.75
    _doc_tokens: list[Counter] = field(init=False, repr=False)
    _doc_len: list[int] = field(init=False, repr=False)
    _idf: dict[str, float] = field(init=False, repr=False)
    _avg_len: float = field(init=False, repr=False)

    def __post_init__(self) -> None:
        # Index the title too, so "refund" matches a section titled "Refunds".
        tokenized = [tokenize(f"{c.title} {c.text}") for c in self.chunks]
        self._doc_tokens = [Counter(t) for t in tokenized]
        self._doc_len = [len(t) for t in tokenized]
        self._avg_len = (sum(self._doc_len) / len(self._doc_len)) if self._doc_len else 0.0
        n = len(self.chunks)
        df: Counter = Counter()
        for counts in self._doc_tokens:
            df.update(counts.keys())
        self._idf = {term: math.log(1 + (n - freq + 0.5) / (freq + 0.5)) for term, freq in df.items()}

    @classmethod
    def from_directory(cls, directory: Path) -> "KnowledgeBase":
        chunks: list[Chunk] = []
        for path in sorted(directory.glob("*.md")):
            chunks.extend(parse_article(path))
        return cls(chunks)

    def search(self, query: str, k: int = 3) -> list[tuple[Chunk, float]]:
        """Return up to k chunks with a positive BM25 score, best first."""
        terms = tokenize(query)
        if not terms or not self.chunks:
            return []
        scores: list[tuple[float, int]] = []
        for i, counts in enumerate(self._doc_tokens):
            score = 0.0
            for term in terms:
                tf = counts.get(term, 0)
                if not tf:
                    continue
                norm = tf * (self.k1 + 1) / (
                    tf + self.k1 * (1 - self.b + self.b * self._doc_len[i] / self._avg_len)
                )
                score += self._idf.get(term, 0.0) * norm
            if score > 0:
                scores.append((score, i))
        scores.sort(key=lambda pair: (-pair[0], pair[1]))
        return [(self.chunks[i], score) for score, i in scores[:k]]
