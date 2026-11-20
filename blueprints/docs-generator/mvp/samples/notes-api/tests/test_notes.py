from fastapi.testclient import TestClient

from app.main import create_app

HEADERS = {"X-API-Token": "t0k3n"}


def make_client(tmp_path, monkeypatch) -> TestClient:
    monkeypatch.setenv("NOTES_DB_PATH", str(tmp_path / "test.db"))
    monkeypatch.setenv("NOTES_API_TOKEN", "t0k3n")
    return TestClient(create_app())


def test_create_read_and_delete_a_note(tmp_path, monkeypatch):
    client = make_client(tmp_path, monkeypatch)
    created = client.post("/notes", json={"title": "Groceries", "body": "eggs, bread"}, headers=HEADERS)
    assert created.status_code == 201
    note_id = created.json()["id"]
    assert client.get(f"/notes/{note_id}").json()["title"] == "Groceries"
    assert client.delete(f"/notes/{note_id}", headers=HEADERS).status_code == 204
    assert client.get(f"/notes/{note_id}").status_code == 404


def test_writing_needs_the_token(tmp_path, monkeypatch):
    client = make_client(tmp_path, monkeypatch)
    assert client.post("/notes", json={"title": "x"}).status_code == 401
