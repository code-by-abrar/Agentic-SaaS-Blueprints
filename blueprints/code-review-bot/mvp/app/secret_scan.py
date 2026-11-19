"""Find likely secrets in a diff, and redact them before the diff leaves your machine.

Plain regular expressions, no AI. Two reasons this runs before Claude sees anything:

1. Known key formats are found every time, at no cost. A model may miss one.
2. A secret pasted into a diff should not be sent to any third-party service,
   including the Claude API. The reviewer only ever sees `[REDACTED_SECRET]`.

These patterns are a starting point, not a complete scanner. In production, run a
dedicated tool (for example gitleaks or GitHub secret scanning) as well.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .diff import FileDiff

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


@dataclass(frozen=True)
class SecretFinding:
    path: str
    line: int  # line number in the new file
    kind: str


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


def redact_text(diff_text: str) -> str:
    """Redact secrets anywhere in the raw diff text, keeping every line in place.

    Line-by-line on purpose: line numbers in the diff must not move. Private key
    blocks span several lines, so every line between BEGIN and END is replaced,
    keeping its first character (the diff marker: '+', '-' or ' ').
    """
    out: list[str] = []
    in_key = False
    for line in diff_text.replace("\r\n", "\n").split("\n"):
        if in_key or _KEY_BEGIN.search(line):
            out.append((line[:1] if line[:1] in "+- " else "") + REDACTED)
            in_key = not _KEY_END.search(line)
            continue
        out.append(_redact_line(line)[0])
    return "\n".join(out)


def find_secrets(files: list[FileDiff]) -> list[SecretFinding]:
    """Secrets on lines this change adds. Secrets already in the file before are not reported."""
    findings: list[SecretFinding] = []
    for f in files:
        for hunk in f.hunks:
            in_key = False
            for ln in hunk.lines:
                if ln.kind == "del":
                    continue
                starts_key = bool(_KEY_BEGIN.search(ln.text))
                if ln.kind == "add" and starts_key and ln.new_no is not None:
                    findings.append(SecretFinding(f.path, ln.new_no, "Private key"))
                if in_key or starts_key:
                    in_key = not _KEY_END.search(ln.text)
                    continue
                if ln.kind != "add" or ln.new_no is None:
                    continue
                for kind in dict.fromkeys(_redact_line(ln.text)[1]):
                    findings.append(SecretFinding(f.path, ln.new_no, kind))
    return findings
