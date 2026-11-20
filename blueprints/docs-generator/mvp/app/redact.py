"""Find likely secrets in repository files, and redact them before anything leaves your machine.

Plain regular expressions, no AI. Two reasons this runs before Claude sees the code:

1. Known key formats are found every time, at no cost. A model may miss one.
2. A secret committed to a repository should not be sent to any third-party
   service, including the Claude API, and must never be copied into the docs.
   Claude only ever sees `[REDACTED_SECRET]`.

The same patterns run again on the generated README (checks.py), so a secret
that slipped through, or one a person pasted while editing, blocks the export.

These patterns are a starting point, not a complete scanner. In production, run a
dedicated tool (for example gitleaks or GitHub secret scanning) as well.
"""

from __future__ import annotations

import re

REDACTED = "[REDACTED_SECRET]"

# (name, pattern). For patterns with a capture group only the group is redacted,
# so `API_KEY = "..."` stays readable as `API_KEY = "[REDACTED_SECRET]"`.
PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("AWS access key ID", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("GitHub token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b")),
    ("Anthropic API key", re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{20,}")),
    ("Slack token", re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}")),
    (
        "Hard-coded credential",
        # NAME_WITH_KEY/SECRET/PASSWORD/TOKEN = "literal of 8+ chars". Values that look like
        # references (${VAR}, {{ var }}, <placeholder>) or were already redacted ([...]) are skipped.
        re.compile(
            r"""(?i)\b[\w-]*(?:api[_-]?key|secret|passw(?:or)?d|token)[\w-]*["']?\s*[:=]\s*["'](?![$<{\[])([^"'\s]{8,})["']"""
        ),
    ),
]
_KEY_BEGIN = re.compile(r"-----BEGIN (?:[A-Z]+ )*PRIVATE KEY-----")
_KEY_END = re.compile(r"-----END (?:[A-Z]+ )*PRIVATE KEY-----")


def _redact_line(text: str) -> tuple[str, list[str]]:
    """Return the line with secrets replaced, and the kinds of secret found in it."""
    kinds: list[str] = []
    for name, pattern in PATTERNS:

        def replace(match: re.Match[str]) -> str:
            kinds.append(name)
            if match.groups():
                start, end = match.span(1)
                whole_start = match.start()
                return match.group(0)[: start - whole_start] + REDACTED + match.group(0)[end - whole_start :]
            return REDACTED

        text = pattern.sub(replace, text)
    return text, kinds


def redact(text: str) -> tuple[str, list[tuple[int, str]]]:
    """(text with secrets replaced, [(line number, kind), ...]).

    Line by line, so line numbers stay correct for the API reference. Every line of a
    private key block (BEGIN to END) is replaced.
    """
    out: list[str] = []
    found: list[tuple[int, str]] = []
    in_key = False
    for number, line in enumerate(text.split("\n"), start=1):
        if in_key or _KEY_BEGIN.search(line):
            if not in_key:
                found.append((number, "Private key"))
            out.append(REDACTED)
            in_key = not _KEY_END.search(line)
            continue
        new_line, kinds = _redact_line(line)
        found.extend((number, kind) for kind in kinds)
        out.append(new_line)
    return "\n".join(out), found


def find_secrets(text: str) -> list[tuple[int, str]]:
    """Secrets in a text, without changing it. Also reports the redaction marker itself:
    a README that shows `[REDACTED_SECRET]` copied a value that was removed on purpose."""
    found = redact(text)[1]
    for number, line in enumerate(text.split("\n"), start=1):
        if REDACTED in line:
            found.append((number, "Redacted value copied into the docs"))
    return sorted(set(found))
