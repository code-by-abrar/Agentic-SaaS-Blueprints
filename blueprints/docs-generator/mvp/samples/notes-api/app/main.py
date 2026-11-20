"""The FastAPI application."""

from fastapi import FastAPI

from .config import load_settings
from .routers import notes
from .store import NoteStore


def create_app() -> FastAPI:
    """Build the app: settings, the note store and the routes."""
    settings = load_settings()
    app = FastAPI(title="notes-api")
    app.state.settings = settings
    app.state.store = NoteStore(settings.db_path)
    app.include_router(notes.router, prefix="/notes")

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok"}

    return app
