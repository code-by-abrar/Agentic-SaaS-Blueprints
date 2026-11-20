"""Pack the repository into one prompt block, within a character budget.

    build_context(snapshot, facts, max_chars) -> (text, report)

Layout, always in the same order (the same repository gives byte-identical text, so a
regenerate within 5 minutes reads it from the prompt cache):

    <repo>
    <tree>   every kept file and folder, with its ID         (always)
    <facts>  symbols, routes, env vars, scripts, license     (always)
    <file>   whole files, most useful first                  (until the budget is used)
    </repo>

A file that doesn't fit is still in the tree, and its symbols are still in the facts,
so Claude knows it exists and what it defines ("outline only"). This is the "repo map"
idea: a 1,000-file repository fits as an outline even when its code doesn't.
The report says which files went in whole, cut, or as an outline only.
"""

from __future__ import annotations

from typing import Any

from .facts import RepoFacts
from .ingest import Snapshot

# One huge file shouldn't use the whole budget; its start is kept, the rest is cut.
MAX_CHARS_PER_FILE = 30_000
MAX_SYMBOL_LINES = 1500
MAX_DEPENDENCIES = 100

# Lower number = included first. A license's text adds nothing (the facts name it).
ROLE_PRIORITY = {"readme": 0, "manifest": 1, "entry": 2, "docs": 3, "source": 5, "test": 6, "other": 7}


def _escape(text: str) -> str:
    """Repository text can't close our tags early."""
    return text.replace("</file>", "<\\/file>").replace("</repo>", "<\\/repo>")


def _tree(facts: RepoFacts) -> str:
    entries = [(d.path + "/", f"{d.id} {d.path}/") for d in facts.dirs]
    for f in facts.files:
        kind = f.language or "text"
        entries.append((f.path, f"{f.id} {f.path}  ({kind}, {f.role}, {f.lines} lines)"))
    return "\n".join(line for _, line in sorted(entries))


def _facts(facts: RepoFacts) -> str:
    ids = {f.path: f.id for f in facts.files}
    lines = [
        f"Project name in the manifests: {facts.name or '(none)'}",
        f"Python version: {facts.python_requires or '(not stated)'}",
        f"Node.js version: {facts.node_engine or '(not stated)'}",
        f"Package manager: {facts.package_manager or '(none)'}",
        "License: " + (f"{facts.license_name} ({facts.license_file})" if facts.license_file else "(no license file)"),
        "Docker: " + (f"{facts.dockerfile}" + (f" (EXPOSE {', '.join(facts.ports)})" if facts.ports else "")
                      if facts.dockerfile else "(no Dockerfile)")
        + "; compose file: " + (facts.compose_file or "(none)"),
        "npm scripts: " + (" | ".join(f"{k} = {v}" for k, v in facts.npm_scripts.items()) or "(none)"),
        "package.json bin commands: " + (", ".join(facts.bins) or "(none)"),
        "pyproject scripts: " + (" | ".join(f"{k} = {v}" for k, v in facts.py_scripts.items()) or "(none)"),
        "Makefile targets: " + (", ".join(facts.make_targets) or "(none)"),
        "Dependencies: " + (", ".join(facts.dependencies[:MAX_DEPENDENCIES])
                            + (" ..." if len(facts.dependencies) > MAX_DEPENDENCIES else "") or "(none found)"),
        f"Test files: {sum(1 for f in facts.files if f.role == 'test')}",
        "",
        "Symbols: the public functions, classes and methods found by code. [doc] means it has a docstring.",
    ]
    for s in facts.symbols[:MAX_SYMBOL_LINES]:
        doc = "[doc]" if s.doc else "[no doc]"
        lines.append(f"{s.id} {ids.get(s.file, '?')} {s.file}:{s.line} {s.kind} {s.signature}  {doc}")
    if len(facts.symbols) > MAX_SYMBOL_LINES:
        lines.append(f"({len(facts.symbols) - MAX_SYMBOL_LINES} more symbols not listed)")
    if not facts.symbols:
        lines.append("(none found)")
    lines += ["", "HTTP routes, with router prefixes applied:"]
    for r in facts.routes:
        handler = f" -> {r.handler}" if r.handler else ""
        lines.append(f"{r.id} {r.method} {r.path}{handler}  ({ids.get(r.file, '?')} {r.file}:{r.line})")
    if not facts.routes:
        lines.append("(none found)")
    lines += ["", "Environment variables:"]
    for e in facts.env:
        default = f'default "{e.default}"' if e.default is not None else "no default (must be set)"
        where = ", ".join(e.uses[:3]) or "not read in the code found"
        example = "; listed in .env.example" if e.in_example else ""
        lines.append(f"{e.id} {e.name}  {default}; read in {where}{example}")
    if not facts.env:
        lines.append("(none found)")
    if facts.notes:
        lines += ["", "Notes: " + "; ".join(facts.notes)]
    return "\n".join(lines)


def build_context(snapshot: Snapshot, facts: RepoFacts, max_chars: int) -> tuple[str, dict[str, Any]]:
    head = f"<repo>\n<tree>\n{_tree(facts)}\n</tree>\n<facts>\n{_facts(facts)}\n</facts>\n"
    budget = max_chars - len(head) - len("</repo>")
    report: dict[str, Any] = {"whole": [], "cut": [], "outline_only": [], "chars": 0, "estimated_tokens": 0}

    order = sorted(
        (f for f in facts.files if f.role != "license"),
        key=lambda f: (ROLE_PRIORITY.get(f.role, 7), f.path),
    )
    blocks: list[tuple[str, str]] = []
    for f in order:
        text = snapshot.files.get(f.path, "")
        cut = len(text) > MAX_CHARS_PER_FILE
        if cut:
            text = text[:MAX_CHARS_PER_FILE] + f"\n[... cut: the rest of this file ({f.lines} lines in all) is not shown]"
        block = f'<file id="{f.id}" path="{f.path}">\n{_escape(text)}\n</file>\n'
        if len(block) > budget:
            report["outline_only"].append(f.path)
            continue
        blocks.append((f.path, block))
        budget -= len(block)
        report["cut" if cut else "whole"].append(f.path)

    # Files go in priority order to fill the budget, but are written in path order:
    # the text depends only on WHICH files fit, which keeps it stable.
    text = head + "".join(block for _, block in sorted(blocks)) + "</repo>"
    report["chars"] = len(text)
    report["estimated_tokens"] = len(text) // 4  # a rough rule of thumb; code is often closer to 3.5 chars a token
    return text, report
