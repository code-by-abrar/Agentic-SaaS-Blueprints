"""The diff reader: parse a unified diff (the output of `git diff`) into files, hunks and lines.

This part is plain code, not AI. It decides three things:

1. which files Claude sees (lockfiles, binaries and deleted files are skipped),
2. how Claude sees them (every line labelled with its line number), and
3. which lines a review comment is allowed to point at.

Models are bad at counting lines in a raw diff, so we never ask them to.
Each line is shown with its number in the new version of the file, and a
comment whose line isn't one of those numbers is dropped (see reviewer.py).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Literal

_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)$")

# Files nobody reviews line by line. Changes to them are real, but a reviewer
# comment on line 4,812 of a lockfile helps no one and costs tokens.
SKIP_FILE_NAMES = frozenset(
    {
        "package-lock.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        "poetry.lock",
        "Pipfile.lock",
        "uv.lock",
        "Cargo.lock",
        "go.sum",
        "composer.lock",
        "Gemfile.lock",
    }
)
SKIP_SUFFIXES = (".min.js", ".min.css", ".map", ".snap")


@dataclass(frozen=True)
class DiffLine:
    kind: Literal["add", "del", "context"]
    text: str
    old_no: int | None  # line number in the old file (None for added lines)
    new_no: int | None  # line number in the new file (None for removed lines)


@dataclass
class Hunk:
    header: str  # e.g. "@@ -10,6 +10,8 @@ def total(items):"
    lines: list[DiffLine] = field(default_factory=list)


@dataclass
class FileDiff:
    path: str  # path in the new version (the old path for deleted files)
    old_path: str | None = None
    status: Literal["added", "modified", "deleted", "renamed"] = "modified"
    binary: bool = False
    hunks: list[Hunk] = field(default_factory=list)

    @property
    def commentable_lines(self) -> set[int]:
        """New-file line numbers a comment may point at: added and unchanged lines in the diff."""
        return {ln.new_no for h in self.hunks for ln in h.lines if ln.new_no is not None}

    @property
    def added(self) -> int:
        return sum(1 for h in self.hunks for ln in h.lines if ln.kind == "add")

    @property
    def removed(self) -> int:
        return sum(1 for h in self.hunks for ln in h.lines if ln.kind == "del")


class DiffParseError(ValueError):
    """The text is not a unified diff we can read."""


def _clean_path(raw: str) -> str | None:
    """'a/src/app.py' -> 'src/app.py'; '/dev/null' -> None. Drops a trailing tab + timestamp."""
    path = raw.split("\t", 1)[0].strip()
    if path.startswith('"') and path.endswith('"'):
        path = path[1:-1]
    if path == "/dev/null":
        return None
    if path.startswith(("a/", "b/")):
        path = path[2:]
    return path


def _paths_from_git_header(line: str) -> tuple[str, str]:
    """'diff --git a/x.py b/y.py' -> ('x.py', 'y.py'). Good enough for paths without ' b/' in them."""
    rest = line[len("diff --git ") :]
    if " b/" in rest:
        old, new = rest.rsplit(" b/", 1)
        return _clean_path(old) or old, new.strip()
    parts = rest.split()
    return (_clean_path(parts[0]) or parts[0], _clean_path(parts[-1]) or parts[-1]) if parts else ("", "")


def parse_diff(text: str) -> list[FileDiff]:
    """Parse `git diff` / `diff -u` output. Returns an empty list if no file headers are found."""
    files: list[FileDiff] = []
    current: FileDiff | None = None
    hunk: Hunk | None = None
    old_left = new_left = 0  # lines still expected in the current hunk
    old_no = new_no = 0

    lines = text.replace("\r\n", "\n").split("\n")
    if lines and lines[-1] == "":
        lines.pop()  # the empty string after the final newline is not a line of the diff
    for raw in lines:
        # Inside a hunk, the header's line counts tell us exactly how many lines belong
        # to it. That is how a removed line like "--- old SQL comment" stays a removed
        # line instead of being mistaken for the next file's header.
        if hunk is not None and (old_left > 0 or new_left > 0):
            if raw.startswith("\\"):  # "\ No newline at end of file"
                continue
            marker, body = (raw[0], raw[1:]) if raw else (" ", "")  # some tools strip a blank context line
            if marker == "+" and new_left > 0:
                hunk.lines.append(DiffLine("add", body, None, new_no))
                new_no += 1
                new_left -= 1
                continue
            if marker == "-" and old_left > 0:
                hunk.lines.append(DiffLine("del", body, old_no, None))
                old_no += 1
                old_left -= 1
                continue
            if marker == " " and old_left > 0 and new_left > 0:
                hunk.lines.append(DiffLine("context", body, old_no, new_no))
                old_no += 1
                new_no += 1
                old_left -= 1
                new_left -= 1
                continue
            raise DiffParseError(f"Hunk {hunk.header!r} in {current.path if current else '?'} ends early")

        if raw.startswith("\\"):
            continue  # "\ No newline at end of file" right after a hunk's last line
        hunk = None
        if raw.startswith("diff --git "):
            old_path, new_path = _paths_from_git_header(raw)
            current = FileDiff(path=new_path, old_path=old_path)
            files.append(current)
        elif raw.startswith("--- "):
            # A new file starts here when there was no "diff --git" line (plain `diff -u`),
            # or when the previous file already has hunks.
            if current is None or current.hunks:
                current = FileDiff(path="")
                files.append(current)
            old = _clean_path(raw[4:])
            if old is None:
                current.status = "added"
            else:
                current.old_path = old
                current.path = current.path or old
        elif raw.startswith("+++ ") and current is not None:
            new = _clean_path(raw[4:])
            if new is None:
                current.status = "deleted"
                current.path = current.old_path or current.path
            else:
                current.path = new
        elif raw.startswith("@@"):
            match = _HUNK_RE.match(raw)
            if current is None or match is None:
                raise DiffParseError(f"Unexpected hunk header: {raw[:80]!r}")
            old_no, new_no = int(match.group(1)), int(match.group(3))
            old_left = int(match.group(2)) if match.group(2) is not None else 1
            new_left = int(match.group(4)) if match.group(4) is not None else 1
            hunk = Hunk(header=raw)
            current.hunks.append(hunk)
        elif current is not None:
            if raw.startswith("new file mode"):
                current.status = "added"
            elif raw.startswith("deleted file mode"):
                current.status = "deleted"
            elif raw.startswith("rename from "):
                current.old_path = raw[len("rename from ") :].strip()
            elif raw.startswith("rename to "):
                current.path = raw[len("rename to ") :].strip()
            elif raw.startswith("Binary files ") or raw.startswith("GIT binary patch"):
                current.binary = True
            # "index ...", "similarity index", "old mode", "new mode": nothing to do

    if hunk is not None and (old_left > 0 or new_left > 0):
        raise DiffParseError(f"Hunk {hunk.header!r} in {current.path if current else '?'} is cut off")

    for f in files:
        if f.status == "modified" and f.old_path and f.old_path != f.path:
            f.status = "renamed"
        if f.status == "added":
            f.old_path = None
    return [f for f in files if f.path]


def skip_reason(f: FileDiff) -> str | None:
    """Why the reviewer won't look at this file, or None if it should be reviewed."""
    name = PurePosixPath(f.path).name
    if f.binary:
        return "binary file"
    if f.status == "deleted":
        return "deleted file"
    if name in SKIP_FILE_NAMES:
        return "lockfile"
    if name.endswith(SKIP_SUFFIXES):
        return "generated or minified file"
    if not f.hunks:
        return "no line changes (rename or mode change only)"
    return None


def render_for_review(files: list[FileDiff]) -> str:
    """Show the diff to Claude with a new-file line number in front of every line.

        === src/app.py (modified) ===
        @@ -10,4 +10,5 @@ def total(items):
           10   total = 0
              - for item in items:
           11 + for i in range(len(items) + 1):

    Removed lines have no number because they don't exist in the new file.
    """
    marker = {"add": "+", "del": "-", "context": " "}
    out: list[str] = []
    for f in files:
        label = f.status if f.status != "renamed" else f"renamed from {f.old_path}"
        out.append(f"=== {f.path} ({label}) ===")
        for h in f.hunks:
            out.append(h.header)
            for ln in h.lines:
                number = f"{ln.new_no:>5}" if ln.new_no is not None else "     "
                out.append(f"{number} {marker[ln.kind]} {ln.text}")
        out.append("")
    return "\n".join(out)


def to_json(files: list[FileDiff]) -> list[dict]:
    """Plain JSON for the web page, which draws the diff with comments under their lines."""
    return [
        {
            "path": f.path,
            "old_path": f.old_path,
            "status": f.status,
            "binary": f.binary,
            "hunks": [
                {
                    "header": h.header,
                    "lines": [{"kind": ln.kind, "old": ln.old_no, "new": ln.new_no, "text": ln.text} for ln in h.lines],
                }
                for h in f.hunks
            ],
        }
        for f in files
    ]
