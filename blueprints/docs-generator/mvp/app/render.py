"""Turn Claude's JSON into Markdown: the README, the API reference and a MkDocs site.

    resolve(raw, facts, targets)        -> (docs, notes)  keep only IDs that exist and were asked for
    render_readme(docs, facts)          -> README.md
    render_api(docs, facts, links)      -> {"docs/api/index.md": ..., "docs/api/<module>.md": ...}
    export_files(readme, pages, facts)  -> every file in the export, by path
    build_zip(files, when)              -> the zip the developer downloads

The split of work: Claude writes prose and picks facts by ID; code writes everything
that can be looked up. Signatures, default values, which variables are required, the
route table, line numbers and links all come from facts.py, so they are complete and
correct even where the prose is thin.

In the API reference a description from the author's own docstring is shown as it is,
and one Claude wrote is marked "AI-written", so readers can tell which ones nobody has
checked. The README has no such marks: the whole README is a draft that the developer
reviews and edits before export.
"""

from __future__ import annotations

import io
import json
import re
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import quote

from .facts import RepoFacts
from .ingest import ENV_EXAMPLES
from .mdtext import cell, code, is_relative_link, rewrite_links
from .writer import Targets, route_handlers

AI_MARK = "*(AI-written)*"
NO_DESCRIPTION = "*No description yet.*"
API_DIR = "docs/api"
FENCE_LANGUAGES = {"python": "python", "javascript": "javascript", "typescript": "typescript"}
_ID_GROUP_RE = re.compile(r"\s*\(\s*([FDSRE]\d+(?:\s*[,;]\s*[FDSRE]\d+)*)\s*\)")


@dataclass(frozen=True)
class Links:
    """Where the API reference links to source files.

    For a GitHub repository: github.com blob links, which also work on the MkDocs site.
    Otherwise: paths relative to the page (docs/api/x.md -> ../../app/x.py), which work
    wherever the repository is browsed (GitHub, GitLab, an editor).
    """

    blob_base: str = ""  # "https://github.com/owner/repo/blob/HEAD/"

    def source(self, path: str, line: int | None = None) -> str:
        url = (self.blob_base or "../../") + quote(path)
        return f"{url}#L{line}" if line else url


# ---------- step 1: keep only what the code backs ----------


def _one_line(text: str) -> str:
    return " ".join(str(text).split())


def _paragraphs(text: str) -> str:
    paras = (" ".join(p.split()) for p in re.split(r"\n\s*\n", str(text).strip()))
    return "\n\n".join(p for p in paras if p)


def _note(code_: str, message: str) -> dict[str, str]:
    return {"code": code_, "message": message}


def resolve(raw: dict[str, Any], facts: RepoFacts, targets: Targets) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """Claude's validated JSON -> docs that only refer to things in the repository.

    - IDs that don't exist are dropped (and listed in the notes);
    - a feature or requirement that points to nothing in the code is left out;
    - descriptions are kept only for the items Claude was asked to describe, so an
      author's own docstring is never replaced;
    - IDs written into the prose, like "(F3, S12)", are removed.
    """
    table = facts.by_id()
    notes: list[dict[str, str]] = []
    unknown: list[str] = []

    def strip_ids(value: str) -> str:
        def drop(match: re.Match[str]) -> str:
            ids = [i.strip() for i in re.split(r"[,;]", match.group(1))]
            return "" if all(i in table for i in ids) else match.group(0)

        return _ID_GROUP_RE.sub(drop, value)

    def text(value: str, *, paragraphs: bool = False) -> str:
        value = strip_ids(str(value))
        return _paragraphs(value) if paragraphs else _one_line(value)

    def known(ref: str, kinds: str) -> str | None:
        ref_id = ref.strip().upper()
        if ref_id in table and ref_id[0] in kinds:
            return ref_id
        unknown.append(ref.strip())
        return None

    def claims(items: list[dict[str, Any]], label: str) -> list[dict[str, Any]]:
        kept = []
        for item in items:
            value = text(item["text"])
            evidence: list[str] = []
            for ref in item["evidence"]:
                ref_id = known(ref, "FDSR")
                if ref_id and ref_id not in evidence:
                    evidence.append(ref_id)
            if not value:
                continue
            if not evidence:
                notes.append(_note("no_evidence", f"Left out a {label} that points to nothing in the code: \"{value}\""))
                continue
            kept.append({"text": value, "evidence": evidence})
        return kept

    def steps(items: list[dict[str, Any]]) -> list[dict[str, str]]:
        kept = []
        for item in items:
            command = "\n".join(line.rstrip() for line in str(item["command"]).strip().split("\n"))
            if command:
                kept.append({"command": command, "note": text(item["note"])})
        return kept

    def described(items: list[dict[str, Any]], field: str, kinds: str, asked: list[str] | None = None) -> dict[str, str]:
        out: dict[str, str] = {}
        allowed = set(asked) if asked is not None else None
        for item in items:
            ref_id = known(item["ref"], kinds)
            value = text(item[field])
            if ref_id is None or not value or ref_id in out:
                continue
            if allowed is not None and ref_id not in allowed:
                continue  # it has the author's own description, or wasn't asked for
            out[ref_id] = value
        return out

    docs: dict[str, Any] = {
        "project_name": text(raw["project_name"]) or facts.name or "Project",
        "tagline": text(raw["tagline"]),
        "overview": text(raw["overview"], paragraphs=True),
        "features": claims(raw["features"], "feature"),
        "prerequisites": claims(raw["prerequisites"], "requirement"),
        "install": steps(raw["install"]),
        "run": steps(raw["run"]),
        "test": steps(raw["test"]),
        "configuration": described(raw["configuration"], "description", "E"),
        "structure": described(raw["structure"], "description", "DF"),
        "modules": described(raw["modules"], "summary", "F", targets.modules),
        "symbols": described(raw["symbols"], "summary", "S", targets.symbols),
        "routes": described(raw["routes"], "summary", "R", targets.routes),
        "open_questions": [q for q in (text(q) for q in raw["open_questions"]) if q],
    }

    if unknown:
        listed = ", ".join(sorted(set(unknown))[:10]) + (" ..." if len(set(unknown)) > 10 else "")
        notes.append(_note("unknown_ids", f"Claude referred to IDs that aren't in the repository ({listed}); they were left out."))
    asked = len(targets.modules) + len(targets.symbols) + len(targets.routes)
    missing = asked - len(docs["modules"]) - len(docs["symbols"]) - len(docs["routes"])
    if missing:
        notes.append(_note("missing_descriptions",
                           f"{missing} of the {asked} items Claude was asked to describe got no description; "
                           "they show \"No description yet.\""))
    if targets.symbols_left_out:
        notes.append(_note("symbols_left_out",
                           f"{targets.symbols_left_out} more functions and classes have no docstring and were not "
                           "described, to stay within DOCS_MAX_SYMBOLS."))
    return docs, notes


def evidence_labels(docs: dict[str, Any], facts: RepoFacts) -> dict[str, str]:
    """ID -> a readable name, for the evidence shown next to each feature and requirement."""
    table = facts.by_id()
    labels: dict[str, str] = {}
    for item in docs["features"] + docs["prerequisites"]:
        for ref in item["evidence"]:
            fact = table[ref]
            kind = ref[0]
            labels[ref] = (f"{fact.path}/" if kind == "D" else fact.path if kind == "F" else fact.name if kind == "S"
                           else f"{fact.method} {fact.path}")
    return labels


# ---------- step 2: the README ----------


def _fence(text: str) -> str:
    longest = max((len(run) for run in re.findall(r"`{3,}", text)), default=2)
    return "`" * (longest + 1)


def _commands(steps: list[dict[str, str]]) -> str:
    body: list[str] = []
    for i, step in enumerate(steps):
        if i:
            body.append("")
        if step["note"]:
            body.append(f"# {step['note']}")
        body.append(step["command"])
    joined = "\n".join(body)
    fence = _fence(joined)
    return f"{fence}bash\n{joined}\n{fence}"


def env_example_file(facts: RepoFacts) -> str:
    return next((f.path for f in facts.files if PurePosixPath(f.path).name in ENV_EXAMPLES), "")


def _env_table(docs: dict[str, Any], facts: RepoFacts) -> str:
    rows = ["| Variable | Required | Default | Description |", "| --- | --- | --- | --- |"]
    for env in facts.env:
        description = docs["configuration"].get(env.id, "")
        if not env.uses:
            required, default = "unknown", "-"
            description = (description + " " if description else "") + "(In the example file, but not read in the code.)"
        elif env.default is None:
            required, default = "yes", "-"
        elif env.default == "(computed)":
            required, default = "no", "set in the code"
        else:
            required, default = "no", code(env.default) if env.default else "(empty)"
        rows.append(f"| {code(env.name)} | {required} | {cell(default)} | {cell(description)} |")
    return "\n".join(rows)


def _route_description(docs: dict[str, Any], route: Any) -> str:
    return route.doc or docs["routes"].get(route.id, "")


def render_readme(docs: dict[str, Any], facts: RepoFacts, *, has_api_pages: bool) -> str:
    table = facts.by_id()
    parts = [f"# {docs['project_name']}"]
    if docs["tagline"]:
        parts.append(docs["tagline"])
    if docs["overview"]:
        parts.append(docs["overview"])
    if docs["features"]:
        parts.append("## Features\n\n" + "\n".join(f"- {f['text']}" for f in docs["features"]))
    if docs["prerequisites"]:
        parts.append("## Requirements\n\n" + "\n".join(f"- {p['text']}" for p in docs["prerequisites"]))
    for title, key in (("Installation", "install"), ("Running", "run"), ("Tests", "test")):
        if docs[key]:
            parts.append(f"## {title}\n\n{_commands(docs[key])}")
    if facts.env:
        example = env_example_file(facts)
        intro = "Settings are read from environment variables. A variable with no default must be set."
        if example:
            intro += f" {code(example)} lists them."
        parts.append(f"## Configuration\n\n{intro}\n\n{_env_table(docs, facts)}")
    if facts.routes:
        rows = ["| Method | Path | Description |", "| --- | --- | --- |"]
        rows += [f"| {code(r.method)} | {code(r.path)} | {cell(_route_description(docs, r))} |" for r in facts.routes]
        parts.append("## API\n\n" + "\n".join(rows))
    if docs["structure"]:
        lines = []
        for ref, description in docs["structure"].items():
            path = table[ref].path + ("/" if ref.startswith("D") else "")
            lines.append(f"- [{code(path)}]({quote(path)}): {description}")
        parts.append("## Project structure\n\n" + "\n".join(lines))
    if has_api_pages:
        parts.append("## Documentation\n\n- [API reference](docs/api/index.md): every module, function, class and "
                     "route, with its signature and a link to the code.")
    if facts.license_file:
        link = f"[{facts.license_file}]({quote(facts.license_file)})"
        name = facts.license_name
        parts.append("## License\n\n" + (f"See {link}." if name.startswith("Custom") else f"{name}. See {link}."))
    return "\n\n".join(parts) + "\n"


# ---------- step 3: the API reference ----------


def module_pages(facts: RepoFacts) -> dict[str, str]:
    """Source file -> its API page, for every file with symbols or routes. Stable names."""
    out: dict[str, str] = {}
    used: set[str] = set()
    for path in sorted({s.file for s in facts.symbols} | {r.file for r in facts.routes}):
        base = re.sub(r"[^A-Za-z0-9_]+", "-", path).strip("-").lower() or "module"
        slug, n = base, 2
        while slug in used or slug == "index":
            slug, n = f"{base}-{n}", n + 1
        used.add(slug)
        out[path] = f"{API_DIR}/{slug}.md"
    return out


def _describe(own: str, ai: str | None) -> str:
    if own:
        return own
    return f"{ai} {AI_MARK}" if ai else NO_DESCRIPTION


def _module_summary(docs: dict[str, Any], facts: RepoFacts, path: str) -> str:
    fact = facts.file(path)
    own = fact.doc if fact else ""
    ai = docs["modules"].get(fact.id) if fact else None
    return own or (f"{ai} {AI_MARK}" if ai else "")


def _page_name(page: str) -> str:
    return page.rsplit("/", 1)[-1]


def render_api(docs: dict[str, Any], facts: RepoFacts, links: Links) -> dict[str, str]:
    pages = module_pages(facts)
    if not pages:
        return {}
    handlers = route_handlers(facts)
    out: dict[str, str] = {}

    index = [
        "# API reference",
        "Every public module, function, class and HTTP route found in the code. Signatures, routes, default "
        "values and line numbers come from the code itself. Descriptions come from the code's own docstrings and "
        f"comments; the ones marked {AI_MARK} were written by Claude from the code and should be checked.",
        "## Modules",
        "\n".join(
            ["| Module | Summary |", "| --- | --- |"]
            + [f"| [{code(path)}]({_page_name(page)}) | {cell(_module_summary(docs, facts, path))} |"
               for path, page in pages.items()]
        ),
    ]
    if facts.routes:
        rows = ["| Method | Path | Handler | Description |", "| --- | --- | --- | --- |"]
        for r in facts.routes:
            handler = f"{code(r.handler)} in " if r.handler else ""
            where = f"{handler}[{code(r.file)}]({_page_name(pages[r.file])})"
            description = _describe(r.doc, docs["routes"].get(r.id))
            rows.append(f"| {code(r.method)} | {code(r.path)} | {where} | {cell(description)} |")
        index += ["## HTTP routes", "\n".join(rows)]
    out[f"{API_DIR}/index.md"] = "\n\n".join(index) + "\n"

    for path, page in pages.items():
        fact = facts.file(path)
        language = FENCE_LANGUAGES.get(fact.language if fact else "", "text")
        parts = [f"# {code(path)}"]
        summary = _module_summary(docs, facts, path)
        if summary:
            parts.append(summary)
        parts.append(f"[Source code]({links.source(path)})")

        routes = [r for r in facts.routes if r.file == path]
        if routes:
            rows = ["| Method | Path | Handler | Description |", "| --- | --- | --- | --- |"]
            for r in routes:
                handler = f"[{code(r.handler)}]({links.source(path, r.line)})" if r.handler else (
                    f"[inline, line {r.line}]({links.source(path, r.line)})"
                )
                description = _describe(r.doc, docs["routes"].get(r.id))
                rows.append(f"| {code(r.method)} | {code(r.path)} | {handler} | {cell(description)} |")
            parts += ["## HTTP routes", "\n".join(rows)]

        symbols = [s for s in facts.symbols if s.file == path and (s.file, s.name) not in handlers]
        if symbols:
            parts.append("## Classes and functions")
            for s in symbols:
                fence = _fence(s.signature)
                parts += [
                    f"### {code(s.name)}",
                    f"{fence}{language}\n{s.signature}\n{fence}",
                    _describe(s.doc, docs["symbols"].get(s.id)),
                    f"Defined in [{path}, line {s.line}]({links.source(path, s.line)}).",
                ]
        out[page] = "\n\n".join(parts) + "\n"
    return out


# ---------- step 4: the export ----------


def docs_home(readme: str) -> str:
    """docs/index.md for MkDocs: the README with its relative links moved one folder down."""

    def move(target: str) -> str:
        if not is_relative_link(target):
            return target
        target = target.removeprefix("./")
        return target.removeprefix("docs/") if target.startswith("docs/") else "../" + target

    return rewrite_links(readme, move)


def mkdocs_yml(project_name: str, facts: RepoFacts) -> str:
    """A minimal MkDocs config. Strings are written as JSON, which YAML reads as quoted strings."""
    lines = [f"site_name: {json.dumps(project_name)}", "theme:", "  name: readthedocs", "nav:", "  - Home: index.md"]
    pages = module_pages(facts)
    if pages:
        lines += ["  - API reference:", "      - Overview: api/index.md"]
        lines += [f"      - {json.dumps(path)}: {page.removeprefix('docs/')}" for path, page in pages.items()]
    return "\n".join(lines) + "\n"


def generated_paths(facts: RepoFacts) -> set[str]:
    """Files and folders the export adds. A README may refer to them before they exist."""
    paths = {"README.md", "mkdocs.yml", "docs", "docs/index.md"}
    pages = module_pages(facts)
    if pages:
        paths |= {API_DIR, f"{API_DIR}/index.md", *pages.values()}
    return paths


def export_files(readme: str, pages: dict[str, str], facts: RepoFacts, project_name: str) -> dict[str, str]:
    files = {"README.md": readme, "docs/index.md": docs_home(readme), "mkdocs.yml": mkdocs_yml(project_name, facts)}
    files.update(pages)
    return dict(sorted(files.items()))


def build_zip(files: dict[str, str], when: datetime) -> bytes:
    """Unzip at the root of the repository. The same files and time give the same bytes."""
    stamp = (max(when.year, 1980), when.month, when.day, when.hour, when.minute, when.second)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, text in files.items():
            info = zipfile.ZipInfo(path, date_time=stamp)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, text.encode("utf-8"))
    return buffer.getvalue()
