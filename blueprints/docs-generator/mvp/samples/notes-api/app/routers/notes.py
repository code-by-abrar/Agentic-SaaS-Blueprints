"""HTTP routes for notes."""

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field

router = APIRouter(tags=["notes"])


class NewNote(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    body: str = ""


def store(request: Request):
    return request.app.state.store


def require_token(request: Request, x_api_token: str = Header(default="")) -> None:
    """Allow the request only with the right X-API-Token header."""
    if x_api_token != request.app.state.settings.api_token:
        raise HTTPException(status_code=401, detail="Wrong or missing X-API-Token")


@router.get("")
def list_notes(limit: int = 50, notes=Depends(store)):
    return notes.list(limit)


@router.post("", status_code=201, dependencies=[Depends(require_token)])
def create_note(new: NewNote, request: Request):
    """Create a note. Needs the X-API-Token header."""
    settings = request.app.state.settings
    if len(new.body) > settings.max_length:
        raise HTTPException(status_code=422, detail=f"body is longer than {settings.max_length} characters")
    return request.app.state.store.add(new.title, new.body)


@router.get("/{note_id}")
def get_note(note_id: int, notes=Depends(store)):
    note = notes.get(note_id)
    if note is None:
        raise HTTPException(status_code=404, detail="Note not found")
    return note


@router.delete("/{note_id}", status_code=204, dependencies=[Depends(require_token)])
def delete_note(note_id: int, notes=Depends(store)) -> None:
    if not notes.delete(note_id):
        raise HTTPException(status_code=404, detail="Note not found")
