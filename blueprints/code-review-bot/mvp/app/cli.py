"""Review a diff from the command line. Nothing is saved; the result is printed.

    git diff main | python -m app.cli
    python -m app.cli samples/python-billing.diff
    python -m app.cli changes.diff --format json --fail-on medium

Exit codes (handy in CI):
    0  review finished, no comment at or above --fail-on
    1  review finished, at least one comment at or above --fail-on
    2  the review could not run (bad input, API error, ...)
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, TextIO

import anthropic

from .config import SEVERITIES, load_settings
from .main import claude_error
from .reviewer import Reviewer, ReviewError, ReviewResult


def load_env_file(path: Path) -> None:
    """Minimal .env loader: KEY=VALUE lines, # comments. Never overrides variables already set."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and value and key not in os.environ:
            os.environ[key] = value


def should_fail(result: ReviewResult, fail_on: str) -> bool:
    if fail_on == "never":
        return False
    threshold = SEVERITIES.index(fail_on)
    return any(SEVERITIES.index(c.severity) <= threshold for c in result.comments)


def format_text(result: ReviewResult) -> str:
    verdict = result.verdict.replace("_", " ")
    out = [
        f"Verdict: {verdict} | {len(result.comments)} comment(s) | "
        f"{len(result.files_reviewed)} file(s) reviewed, {len(result.files_skipped)} skipped",
    ]
    if result.usage:
        out.append(
            f"Model: {result.model} | {result.usage.get('input_tokens', 0)} input tokens | "
            f"{result.usage.get('output_tokens', 0)} output tokens"
        )
    for c in result.comments:
        out += ["", f"{c.path}:{c.line}  [{c.severity}, {c.category}]  {c.title}"]
        out += [f"    {line}" for line in c.body.splitlines()]
        if c.suggestion:
            out.append("    Suggestion:")
            out += [f"        {line}" for line in c.suggestion.splitlines()]
    for s in result.files_skipped:
        out.append(f"\nSkipped {s['path']}: {s['reason']}")
    dropped = sum(result.filtered.values())
    if dropped:
        details = ", ".join(f"{k.replace('_', ' ')}: {v}" for k, v in result.filtered.items() if v)
        out.append(f"\n{dropped} comment(s) left out ({details})")
    out += ["", f"Summary: {result.summary}"]
    return "\n".join(out)


def main(argv: list[str] | None = None, *, client: Any = None, stdin: TextIO | None = None,
         stdout: TextIO | None = None, stderr: TextIO | None = None) -> int:
    stdin, stdout, stderr = stdin or sys.stdin, stdout or sys.stdout, stderr or sys.stderr
    parser = argparse.ArgumentParser(prog="python -m app.cli", description="Review a unified diff with Claude.")
    parser.add_argument("diff", nargs="?", default="-", help="diff file, or - for stdin (default)")
    parser.add_argument("--title", default="", help="pull request title, gives the reviewer context")
    parser.add_argument("--format", choices=["text", "json"], default="text")
    parser.add_argument("--fail-on", choices=[*SEVERITIES, "never"], default="high",
                        help="exit with code 1 if any comment is at least this severe (default: high)")
    parser.add_argument("--env-file", default=".env", help="read settings from this file if it exists")
    args = parser.parse_args(argv)

    load_env_file(Path(args.env_file))
    for stream in (stdout, stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")  # CI logs and Git Bash expect UTF-8
    try:
        settings = load_settings()
        if args.diff == "-":
            # Read bytes and decode as UTF-8 ourselves: piped stdin on Windows defaults to cp1252.
            raw = stdin.buffer.read() if hasattr(stdin, "buffer") else stdin.read()
            diff_text = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else raw
        else:
            diff_text = Path(args.diff).read_text(encoding="utf-8", errors="replace")
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=stderr)
        return 2

    try:
        result = Reviewer(client or anthropic.Anthropic(), settings).review(diff_text, args.title)
    except ReviewError as exc:
        print(f"error: {exc.message}", file=stderr)
        return 2
    except Exception as exc:
        mapped = claude_error(exc)
        if mapped is None:
            raise
        print(f"error: {mapped.detail}", file=stderr)
        return 2

    if args.format == "json":
        print(json.dumps(result.to_dict(), indent=2), file=stdout)
    else:
        print(format_text(result), file=stdout)
    return 1 if should_fail(result, args.fail_on) else 0


if __name__ == "__main__":
    sys.exit(main())
