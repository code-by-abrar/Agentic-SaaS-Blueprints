"""FastAPI app: give it a repository, review the README and API reference it writes, export them.

Run:  uvicorn --factory app.main:create_app --env-file .env --reload
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from concurrent.futures import Executor
from pathlib import Path
from typing import Any, Literal

import anthropic
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from .config import Settings, load_settings
from .db import Database
from .llm import AgentError, describe_api_error
from .service import MAX_NOTES_CHARS, MAX_README_CHARS, DocsService

logger = logging.getLogger("docs")
STATIC_DIR = Path(__file__).resolve().parent / "static"
Audience = Literal["users", "contributors"]


class NewProject(BaseModel):
    """A sample or a public GitHub repository. Zip uploads use POST /api/projects/upload."""

    source: Literal["sample", "github"]
    sample: str = Field(default="", max_length=100)
    url: str = Field(default="", max_length=400)
    audience: Audience = "users"
    notes: str = Field(default="", max_length=MAX_NOTES_CHARS)


class ReadmeEdit(BaseModel):
    text: str = Field(max_length=MAX_README_CHARS)


class Regenerate(BaseModel):
    audience: Audience = "users"
    notes: str = Field(default="", max_length=MAX_NOTES_CHARS)
    discard_edits: bool = False


def create_app(
    settings: Settings | None = None,
    client: Any | None = None,
    executor: Executor | None = None,
    github_client_factory: Callable[[], Any] | None = None,
) -> FastAPI:
    settings = settings or load_settings()
    db = Database(settings.db_path)
    db.init()
    interrupted = db.fail_interrupted()
    if interrupted:
        logger.warning("Marked %d interrupted docs run(s) as failed", interrupted)

    extra = {"github_client_factory": github_client_factory} if github_client_factory else {}
    service = DocsService(lambda: client or anthropic.Anthropic(), settings, db, executor=executor, **extra)
    app = FastAPI(title="AI Docs Generator (MVP)", version="0.1.0")

    def call(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        """Run a service method; turn our errors and Claude API errors into clear HTTP errors."""
        try:
            return fn(*args, **kwargs)
        except AgentError as exc:
            raise HTTPException(status_code=exc.status, detail=exc.message) from None
        except Exception as exc:
            described = describe_api_error(exc)
            if described is None:
                raise
            raise HTTPException(status_code=described[0], detail=described[1]) from None

    def detail_or_404(project_id: str) -> dict[str, Any]:
        project = service.detail(project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Unknown project")
        return project

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "model": settings.model, "github": settings.allow_github}

    @app.get("/api/samples")
    def list_samples() -> dict[str, Any]:
        return {"samples": service.samples()}

    # ---------- projects ----------

    @app.post("/api/projects", status_code=202)
    def create_project(body: NewProject) -> dict[str, Any]:
        if body.source == "sample":
            project_id = call(service.create_from_sample, name=body.sample, audience=body.audience, notes=body.notes)
        else:
            project_id = call(service.create_from_github, url=body.url, audience=body.audience, notes=body.notes)
        return detail_or_404(project_id)

    @app.post("/api/projects/upload", status_code=202)
    def upload_project(
        file: UploadFile = File(...),
        audience: Audience = Form("users"),
        notes: str = Form("", max_length=MAX_NOTES_CHARS),
    ) -> dict[str, Any]:
        """A zip of the repository. It is read in memory and never unpacked to disk."""
        # Read one byte past the limit, so a too-large file is refused without reading all of it.
        data = file.file.read(settings.max_upload_bytes + 1)
        project_id = call(service.create_from_upload, filename=file.filename or "upload.zip", data=data,
                          audience=audience, notes=notes)
        return detail_or_404(project_id)

    @app.get("/api/projects")
    def list_projects() -> dict[str, Any]:
        return {"projects": db.list_projects()}

    @app.get("/api/projects/{project_id}")
    def get_project(project_id: str) -> dict[str, Any]:
        return detail_or_404(project_id)

    @app.get("/api/projects/{project_id}/files")
    def get_files(project_id: str) -> dict[str, Any]:
        """Every file the export will hold, for the preview."""
        return {"files": call(service.files, project_id)}

    @app.put("/api/projects/{project_id}/readme")
    def edit_readme(project_id: str, edit: ReadmeEdit) -> dict[str, Any]:
        """The human-in-the-loop step: the developer edits the README; code checks it again."""
        return call(service.edit_readme, project_id, edit.text)

    @app.post("/api/projects/{project_id}/regenerate", status_code=202)
    def regenerate(project_id: str, body: Regenerate) -> dict[str, Any]:
        call(service.regenerate, project_id, audience=body.audience, notes=body.notes,
             discard_edits=body.discard_edits)
        return detail_or_404(project_id)

    @app.post("/api/projects/{project_id}/retry", status_code=202)
    def retry(project_id: str) -> dict[str, Any]:
        call(service.retry, project_id)
        return detail_or_404(project_id)

    @app.get("/api/projects/{project_id}/export")
    def export(project_id: str) -> Response:
        """The zip to unpack at the root of the repository. Refused while blocking flags remain."""
        filename, data = call(service.export, project_id)
        return Response(
            content=data,
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @app.delete("/api/projects/{project_id}", status_code=204)
    def delete_project(project_id: str) -> Response:
        """Deletes the project, its copy of the repository and the docs."""
        if not service.delete(project_id):
            raise HTTPException(status_code=404, detail="Unknown project")
        return Response(status_code=204)

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    return app
