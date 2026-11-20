"""Small Markdown helpers shared by render.py and checks.py. Not a Markdown parser:
just enough to tell code from prose, which is all the checks need.

    blocks(text)        -> [Block]: fenced code blocks and the prose between them
    inline_code(prose)  -> [(line offset, code)]: the `code spans` in a piece of prose
    without_code(prose) -> the prose with code spans blanked out
    cell(text)          -> text that is safe inside a Markdown table cell
    code(text)          -> text as an inline code span
    rewrite_links(text, fn) -> the text with every link target outside code passed through fn
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})\s*([^\s`]*)")
CODE_SPAN_RE = re.compile(r"(`+)(?!`)(.+?)(?<!`)\1(?!`)")
LINK_RE = re.compile(r"(!?\[[^\]\n]*\]\()(<[^>\n]*>|[^)\s]+)((?:\s+\"[^\"\n]*\")?\))")
SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")


@dataclass
class Block:
    kind: str  # "code" or "prose"
    text: str
    line: int  # line number (1-based) of the block's first line of content
    lang: str = ""  # the code block's info string, lower case: bash, python, ...


def blocks(text: str) -> list[Block]:
    """Split Markdown into fenced code blocks and prose. An unclosed fence runs to the end."""
    out: list[Block] = []
    lines = text.split("\n")
    prose: list[str] = []
    prose_start = 1
    i = 0
    while i < len(lines):
        match = FENCE_RE.match(lines[i])
        if not match:
            if not prose:
                prose_start = i + 1
            prose.append(lines[i])
            i += 1
            continue
        if prose:
            out.append(Block("prose", "\n".join(prose), prose_start))
            prose = []
        fence, lang = match.group(1), match.group(2).lower()
        body: list[str] = []
        start = i + 2
        i += 1
        while i < len(lines):
            closing = re.match(r"^ {0,3}(`{3,}|~{3,})\s*$", lines[i])
            if closing and closing.group(1)[0] == fence[0] and len(closing.group(1)) >= len(fence):
                i += 1
                break
            body.append(lines[i])
            i += 1
        out.append(Block("code", "\n".join(body), start, lang))
    if prose:
        out.append(Block("prose", "\n".join(prose), prose_start))
    return out


def inline_code(prose: str) -> list[tuple[int, str]]:
    """(line offset within the prose, code) for each `code span`."""
    return [(prose.count("\n", 0, m.start()), m.group(2).strip()) for m in CODE_SPAN_RE.finditer(prose)]


def without_code(prose: str) -> str:
    """Blank out code spans (keeping line breaks), so prose checks don't see code."""
    return CODE_SPAN_RE.sub(lambda m: " " * len(m.group(0)), prose)


def cell(text: str) -> str:
    """One line, with pipes escaped, for a Markdown table cell."""
    return " ".join(str(text).split()).replace("|", "\\|")


def code(text: str) -> str:
    """`text` as an inline code span, even when it contains backticks."""
    text = str(text)
    ticks = "`" * (max((len(run) for run in re.findall(r"`+", text)), default=0) + 1)
    pad = " " if text.startswith("`") or text.endswith("`") else ""
    return f"{ticks}{pad}{text}{pad}{ticks}"


def is_relative_link(target: str) -> bool:
    return bool(target) and not SCHEME_RE.match(target) and not target.startswith(("#", "/", "//"))


def code_lines(lines: list[str]) -> list[bool]:
    """For each line: True if it is part of a fenced code block (fences included)."""
    flags: list[bool] = []
    fence = ""
    for line in lines:
        if fence:
            flags.append(True)
            closing = re.match(r"^ {0,3}(`{3,}|~{3,})\s*$", line)
            if closing and closing.group(1)[0] == fence[0] and len(closing.group(1)) >= len(fence):
                fence = ""
            continue
        match = FENCE_RE.match(line)
        if match:
            fence = match.group(1)
        flags.append(bool(match))
    return flags


def rewrite_links(text: str, rewrite: Callable[[str], str]) -> str:
    """Apply rewrite(target) -> new target to every Markdown link and image outside code.
    Every other byte is kept as it was."""

    lines = text.split("\n")
    out = []
    for line, in_code in zip(lines, code_lines(lines)):
        if in_code:
            out.append(line)
            continue
        # Find links in a copy with code spans masked (same length), so `[x](y)` inside
        # backticks is not a link but [`app/`](app/) still is; then edit the original line.
        masked = CODE_SPAN_RE.sub(lambda m: "x" * len(m.group(0)), line)
        pieces, last = [], 0
        for match in LINK_RE.finditer(masked):
            start, end = match.span(2)
            target = line[start:end]
            if target != masked[start:end]:
                continue  # the target is inside a code span
            bare = target[1:-1] if target.startswith("<") else target
            new = rewrite(bare)
            pieces += [line[last:start], f"<{new}>" if target.startswith("<") else new]
            last = end
        out.append("".join(pieces) + line[last:])
    return "\n".join(out)
