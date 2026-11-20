"""The pipeline: a repository -> facts -> one Claude call -> README + API reference -> review -> export.

    create_from_upload/_sample/_github   read the repository (or queue the GitHub download)
    _run(id)          background: download (GitHub only), pack the prompt, one Claude call, then
                      code keeps only what the repository backs, renders the Markdown and checks it
    edit_readme()     the developer edits the README; every edit is checked again
    regenerate()      another audience or new notes: a new call on the same snapshot (within
                      5 minutes the repository part of the prompt is read from the cache)
    export()          the zip: README.md, docs/ and mkdocs.yml

Rules enforced here, in code:
- The app never writes to the repository and never runs its code. The developer
  downloads the zip, reads the diff and commits it themselves.
- No export while a blocking flag remains: a secret, a placeholder, or a command that
  can't work in this repository.
- A regenerate never throws away the developer's edits by accident: it needs discard_edits.
"""

from __future__ import annotations

import logging
import re
import threading
from collections.abc import Callable
from concurrent.futures import Executor
from datetime import datetime
from pathlib import PurePosixPath
from typing import Any

from .checks import RepoView, check_pages, check_readme, has_blocking
from .config import AUDIENCES, SAMPLES_DIR, Settings
from .context import build_context
from .db import Database
from .facts import RepoFacts, extract
from .github import GitHubError, GitHubRepo, download_zip, make_client, parse_github_url
from .ingest import RepoError, Snapshot, read_dir, read_zip
from .llm import AgentError, describe_api_error
from .render import (
    Links, build_zip, evidence_labels, export_files, generated_paths, render_api, render_readme, resolve,
)
from .writer import DocsWriter, Options, choose_targets

logger = logging.getLogger("docs")

MAX_NOTES_CHARS = 2000
MAX_README_CHARS = 200_000
MAX_REDACTIONS_LISTED = 200


class InlineExecutor(Executor):
    """Runs submitted work immediately in the calling thread. Used by the tests."""

    def submit(self, fn: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Any:  # type: ignore[override]
        fn(*args, **kwargs)
        return None


class DaemonExecutor(Executor):
    """Runs each submitted job on its own daemon thread, at most `max_workers` at a time.

    Daemon threads don't keep the process alive, so stopping or reloading the server
    never waits for a run. A run cut off this way is marked failed the next time the
    server starts, and can be retried.
    """

    def __init__(self, max_workers: int):
        self._slots = threading.BoundedSemaphore(max_workers)

    def submit(self, fn: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Any:  # type: ignore[override]
        def run() -> None:
            with self._slots:
                fn(*args, **kwargs)

        threading.Thread(target=run, daemon=True, name="docs-run").start()
        return None


def _github(project: dict[str, Any]) -> GitHubRepo | None:
    return GitHubRepo(**project["github"]) if project.get("github") else None


def _links(repo: GitHubRepo | None) -> Links:
    return Links(blob_base=f"{repo.url}/blob/{repo.ref or 'HEAD'}/") if repo else Links()


def _stats(snapshot: Snapshot, facts: RepoFacts) -> dict[str, Any]:
    """What the run is based on, shown to the developer without unpacking the snapshot."""
    return {
        "files": len(snapshot.files),
        "symbols": len(facts.symbols),
        "routes": len(facts.routes),
        "env": len(facts.env),
        "skipped": snapshot.skipped,
        "redactions": snapshot.redactions[:MAX_REDACTIONS_LISTED],
        "redaction_count": len(snapshot.redactions),
        "parse_notes": facts.notes,
    }


def _context_summary(report: dict[str, Any]) -> dict[str, Any]:
    return {
        "whole": len(report["whole"]),
        "cut": len(report["cut"]),
        "outline_only": len(report["outline_only"]),
        "outline_files": report["outline_only"][:50],
        "estimated_tokens": report["estimated_tokens"],
    }


class DocsService:
    def __init__(
        self,
        client_factory: Callable[[], Any],
        settings: Settings,
        db: Database,
        *,
        executor: Executor | None = None,
        github_client_factory: Callable[[], Any] = make_client,
    ):
        self.settings = settings
        self.db = db
        self._client_factory = client_factory
        self._client: Any = None
        self._github_client_factory = github_client_factory
        # Runs wait on the network, not the CPU, so two can run side by side.
        self.executor = executor or DaemonExecutor(max_workers=2)

    def client(self) -> Any:
        # Created on first use, so the app starts (and samples can be browsed) without an API key.
        if self._client is None:
            self._client = self._client_factory()
        return self._client

    # ---------- step 1: a repository ----------

    def _options(self, audience: str, notes: str) -> tuple[str, str]:
        if audience not in AUDIENCES:
            raise AgentError("bad_audience", f"audience must be one of: {', '.join(AUDIENCES)}.", 422)
        notes = notes.strip()
        if len(notes) > MAX_NOTES_CHARS:
            raise AgentError("too_long", f"Notes can be at most {MAX_NOTES_CHARS:,} characters.", 422)
        return audience, notes

    def _snapshot_data(self, snapshot: Snapshot) -> tuple[dict[str, Any], dict[str, Any]]:
        facts = extract(snapshot)
        return {"snapshot": snapshot.to_dict(), "facts": facts.to_dict()}, _stats(snapshot, facts)

    def _start(self, *, source: str, label: str, audience: str, notes: str, snapshot: Snapshot) -> str:
        data, stats = self._snapshot_data(snapshot)
        project_id = self.db.create_project(
            source=source, source_label=label, audience=audience, dev_notes=notes, status="queued"
        )
        self.db.save_snapshot(project_id, data, stats)
        self.executor.submit(self._run_safely, project_id)
        return project_id

    def create_from_upload(self, *, filename: str, data: bytes, audience: str, notes: str) -> str:
        audience, notes = self._options(audience, notes)
        if not filename.lower().endswith(".zip"):
            raise AgentError("not_zip", "Upload the repository as a .zip file.", 422)
        try:
            snapshot = read_zip(data, self.settings)
        except RepoError as exc:
            raise AgentError("bad_repo", str(exc), 422) from None
        label = PurePosixPath(filename.replace("\\", "/")).name[:200]
        return self._start(source="upload", label=label, audience=audience, notes=notes, snapshot=snapshot)

    def samples(self) -> list[str]:
        """The bundled sample repositories. Only these names are ever read: never a path from a request."""
        if not SAMPLES_DIR.is_dir():
            return []
        return sorted(p.name for p in SAMPLES_DIR.iterdir() if p.is_dir() and not p.name.startswith("."))

    def create_from_sample(self, *, name: str, audience: str, notes: str) -> str:
        audience, notes = self._options(audience, notes)
        if name not in self.samples():
            raise AgentError("unknown_sample", "Unknown sample", 404)
        snapshot = read_dir(SAMPLES_DIR / name, self.settings)
        return self._start(source="sample", label=name, audience=audience, notes=notes, snapshot=snapshot)

    def create_from_github(self, *, url: str, audience: str, notes: str) -> str:
        audience, notes = self._options(audience, notes)
        if not self.settings.allow_github:
            raise AgentError("github_off", "Reading from GitHub is turned off on this server (DOCS_ALLOW_GITHUB).", 403)
        try:
            repo = parse_github_url(url)
        except GitHubError as exc:
            raise AgentError("bad_url", str(exc), exc.status) from None
        label = repo.url + (f"/tree/{repo.ref}" if repo.ref else "")
        project_id = self.db.create_project(
            source="github", source_label=label, audience=audience, dev_notes=notes, status="fetching",
            github=repo.to_dict(),
        )
        self.executor.submit(self._run_safely, project_id)
        return project_id

    # ---------- step 2: the background run ----------

    def _run_safely(self, project_id: str) -> None:
        try:
            self._run(project_id)
        except AgentError as exc:
            if exc.usage is not None:
                self.db.add_usage(project_id, exc.usage.to_dict())
            self.db.set_status(project_id, "failed", error=exc.message)
        except (RepoError, GitHubError) as exc:
            self.db.set_status(project_id, "failed", error=str(exc))
        except Exception as exc:  # noqa: BLE001 - a background job must always end in a final state
            described = describe_api_error(exc)
            if described is None:
                logger.exception("Docs run %s crashed", project_id)
            self.db.set_status(project_id, "failed", error=described[1] if described else "Unexpected error. See the server log.")

    def _load(self, project_id: str) -> tuple[Snapshot, RepoFacts]:
        stored = self.db.get_snapshot(project_id)
        if stored is None:
            raise AgentError("no_snapshot", "This project has no repository yet.", 409)
        return Snapshot.from_dict(stored["snapshot"]), RepoFacts.from_dict(stored["facts"])

    def _fetch(self, project: dict[str, Any]) -> None:
        repo = _github(project)
        if repo is None:
            raise AgentError("no_snapshot", "This project has no repository. Create it again.", 409)
        self.db.set_status(project["id"], "fetching")
        with self._github_client_factory() as http:
            data = download_zip(repo, http, self.settings.max_upload_bytes)
        snapshot_data, stats = self._snapshot_data(read_zip(data, self.settings))
        self.db.save_snapshot(project["id"], snapshot_data, stats)

    def _run(self, project_id: str) -> None:
        project = self.db.get_project(project_id)
        if project is None:
            return
        if not project["has_snapshot"]:
            self._fetch(project)
            project = self.db.get_project(project_id) or project
        self.db.set_status(project_id, "writing")
        snapshot, facts = self._load(project_id)

        context, report = build_context(snapshot, facts, self.settings.max_context_chars)
        self.db.update_stats(project_id, project["stats"] | {"context": _context_summary(report)})
        targets = choose_targets(facts, self.settings.max_symbols)
        repo = _github(project)
        options = Options(audience=project["audience"], notes=project["dev_notes"], repo_url=repo.url if repo else "")
        # A project that already has docs is being regenerated: from now on, cache the repository.
        regenerating = project["docs"] is not None
        raw, usage = DocsWriter(self.client(), self.settings).write(context, options, targets, cache=regenerating)
        self.db.add_usage(project_id, usage.to_dict())

        docs, run_notes = resolve(raw, facts, targets)
        docs["labels"] = evidence_labels(docs, facts)
        pages = render_api(docs, facts, _links(repo))
        readme = render_readme(docs, facts, has_api_pages=bool(pages))
        flags = check_readme(readme, self._view(project, snapshot, facts, docs))
        self.db.save_docs(project_id, docs=docs, run_notes=run_notes, readme=readme, flags=flags,
                          page_flags=check_pages(pages))

    def _view(self, project: dict[str, Any], snapshot: Snapshot, facts: RepoFacts, docs: dict[str, Any]) -> RepoView:
        repo = _github(project)
        names = {docs["project_name"], facts.name.rsplit("/", 1)[-1]}
        if repo:
            names.add(repo.repo)
        elif project["source"] == "upload":
            names.add(project["source_label"].removesuffix(".zip").removesuffix(".ZIP"))
        else:
            names.add(project["source_label"])
        extra = {s["path"] for s in snapshot.skipped} | generated_paths(facts)
        return RepoView(facts, extra_paths=extra, project_names={n for n in names if n},
                        repo_url=repo.url if repo else "")

    def retry(self, project_id: str) -> None:
        project = self._project(project_id)
        to_status = "queued" if project["has_snapshot"] else "fetching"
        if project["status"] != "failed" or not self.db.requeue(project_id, from_status="failed", to_status=to_status):
            raise AgentError("not_failed", "Only a failed run can be retried.", 409)
        self.executor.submit(self._run_safely, project_id)

    # ---------- step 3: review, edit, regenerate ----------

    def _project(self, project_id: str) -> dict[str, Any]:
        project = self.db.get_project(project_id)
        if project is None:
            raise AgentError("not_found", "Unknown project", 404)
        return project

    def _ready(self, project_id: str) -> dict[str, Any]:
        project = self._project(project_id)
        if project["status"] != "ready":
            raise AgentError("not_ready", "The docs aren't ready yet.", 409)
        return project

    def edit_readme(self, project_id: str, text: str) -> dict[str, Any]:
        project = self._ready(project_id)
        text = text.replace("\r\n", "\n")
        if not text.strip():
            raise AgentError("empty", "The README can't be empty.", 422)
        if len(text) > MAX_README_CHARS:
            raise AgentError("too_long", f"The README can be at most {MAX_README_CHARS:,} characters.", 422)
        snapshot, facts = self._load(project_id)
        flags = check_readme(text, self._view(project, snapshot, facts, project["docs"]))
        if not self.db.update_readme(project_id, text, flags):
            raise AgentError("not_ready", "The docs changed while you were editing. Reload and try again.", 409)
        return self.detail(project_id)  # type: ignore[return-value]

    def regenerate(self, project_id: str, *, audience: str, notes: str, discard_edits: bool) -> None:
        project = self._ready(project_id)
        audience, notes = self._options(audience, notes)
        if project["readme_edited"] and not discard_edits:
            raise AgentError("has_edits", "You edited this README. Regenerating replaces your edits: confirm first.", 409)
        if not self.db.requeue(project_id, from_status="ready", to_status="queued", audience=audience, dev_notes=notes):
            raise AgentError("not_ready", "The docs aren't ready yet.", 409)
        self.executor.submit(self._run_safely, project_id)

    # ---------- step 4: export ----------

    def files(self, project_id: str) -> dict[str, str]:
        """Every file the export holds, rendered now from the stored docs and the developer's README."""
        project = self._ready(project_id)
        _, facts = self._load(project_id)
        docs = project["docs"]
        pages = render_api(docs, facts, _links(_github(project)))
        return export_files(project["readme_text"], pages, facts, docs["project_name"])

    def export(self, project_id: str) -> tuple[str, bytes]:
        project = self._ready(project_id)
        if has_blocking(project["flags"]) or has_blocking(project["page_flags"]):
            raise AgentError("blocking_flags", "Fix the problems marked as blocking before exporting.", 409)
        files = self.files(project_id)
        name = re.sub(r"[^A-Za-z0-9._-]+", "-", project["docs"]["project_name"]).strip("-.") or "project"
        return f"{name}-docs.zip", build_zip(files, datetime.fromisoformat(project["updated_at"]))

    # ---------- reading ----------

    def detail(self, project_id: str) -> dict[str, Any] | None:
        project = self.db.get_project(project_id)
        if project is None:
            return None
        project["can_export"] = (
            project["status"] == "ready" and not has_blocking(project["flags"]) and not has_blocking(project["page_flags"])
        )
        return project

    def delete(self, project_id: str) -> bool:
        return self.db.delete_project(project_id)
