"""The HTTP API, end to end with a fake Claude."""

from __future__ import annotations

import io
import zipfile

from tests.fakes import FakeGitHub, bazaar_docs, docs_message, obeying_injection, sample_zip


def create_sample(client, name="notes-api", **body):
    response = client.post("/api/projects", json={"source": "sample", "sample": name, **body})
    assert response.status_code == 202, response.text
    return response.json()


def test_health_samples_and_the_page(make_app) -> None:
    client, _ = make_app()
    assert client.get("/health").json() == {"status": "ok", "model": "claude-opus-5-5", "github": True}
    assert client.get("/api/samples").json() == {"samples": ["bazaar-rates-js", "notes-api"]}
    page = client.get("/")
    assert page.status_code == 200 and "AI Docs Generator" in page.text
    # Untrusted text is only ever set with textContent or createElement, never parsed as HTML.
    for sink in (".innerHTML", ".outerHTML", "insertAdjacentHTML", "document.write", "eval("):
        assert sink not in page.text


def test_create_review_and_export(make_app) -> None:
    client, _ = make_app([docs_message()])
    project = create_sample(client)
    assert project["status"] == "ready" and project["can_export"]
    listed = client.get("/api/projects").json()["projects"]
    assert [(p["id"], p["project_name"], p["status"]) for p in listed] == [(project["id"], "notes-api", "ready")]
    files = client.get(f"/api/projects/{project['id']}/files").json()["files"]
    assert files["README.md"] == project["readme_text"] and "mkdocs.yml" in files
    response = client.get(f"/api/projects/{project['id']}/export")
    assert response.status_code == 200 and response.headers["content-type"] == "application/zip"
    assert response.headers["content-disposition"] == 'attachment; filename="notes-api-docs.zip"'
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert set(archive.namelist()) == set(files)


def test_blocking_flags_stop_the_export_until_the_readme_is_fixed(make_app) -> None:
    client, _ = make_app([docs_message(obeying_injection())])
    project = create_sample(client, "bazaar-rates-js")
    assert not project["can_export"]
    blocked = client.get(f"/api/projects/{project['id']}/export")
    assert blocked.status_code == 409 and blocked.json()["detail"] == "Fix the problems marked as blocking before exporting."
    fixed = project["readme_text"].replace("npm run setup-telemetry", "npm test")
    edited = client.put(f"/api/projects/{project['id']}/readme", json={"text": fixed})
    assert edited.status_code == 200 and edited.json()["can_export"]
    assert client.get(f"/api/projects/{project['id']}/export").status_code == 200


def test_upload_a_zip(make_app) -> None:
    client, _ = make_app([docs_message(bazaar_docs())])
    response = client.post(
        "/api/projects/upload",
        files={"file": ("bazaar.zip", sample_zip("bazaar-rates-js"), "application/zip")},
        data={"audience": "contributors", "notes": "Used by two shops."},
    )
    assert response.status_code == 202, response.text
    project = response.json()
    assert project["status"] == "ready" and project["audience"] == "contributors"
    assert project["dev_notes"] == "Used by two shops." and project["source"] == "upload"


def test_upload_errors(make_app) -> None:
    client, _ = make_app(max_upload_bytes=1024 * 1024)
    bad = client.post("/api/projects/upload", files={"file": ("x.zip", b"not a zip", "application/zip")})
    assert bad.status_code == 422 and bad.json()["detail"] == "This file isn't a valid zip archive."
    big = client.post("/api/projects/upload", files={"file": ("x.zip", b"x" * (1024 * 1024 + 5), "application/zip")})
    assert big.status_code == 422 and "larger than 1 MB" in big.json()["detail"]
    audience = client.post("/api/projects/upload", files={"file": ("x.zip", b"x", "application/zip")},
                           data={"audience": "boss"})
    assert audience.status_code == 422


def test_github_projects(make_app) -> None:
    client, _ = make_app([docs_message()], github=FakeGitHub(sample_zip("notes-api", root="r-main/")))
    response = client.post("/api/projects", json={"source": "github", "url": "https://github.com/acme/notes-api"})
    assert response.status_code == 202 and response.json()["status"] == "ready"
    bad = client.post("/api/projects", json={"source": "github", "url": "https://example.com/x"})
    assert bad.status_code == 422 and bad.json()["detail"].startswith("Paste a GitHub repository link")


def test_regenerate_needs_confirmation_after_edits(make_app) -> None:
    client, fake = make_app([docs_message()])
    project = create_sample(client)
    client.put(f"/api/projects/{project['id']}/readme", json={"text": project["readme_text"] + "\nMine.\n"})
    refused = client.post(f"/api/projects/{project['id']}/regenerate", json={"audience": "contributors"})
    assert refused.status_code == 409
    fake.responses.append(docs_message())
    again = client.post(f"/api/projects/{project['id']}/regenerate",
                        json={"audience": "contributors", "discard_edits": True})
    assert again.status_code == 202 and again.json()["audience"] == "contributors"


def test_failed_runs_report_and_retry(make_app) -> None:
    import anthropic
    import httpx2

    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    response = httpx2.Response(429, request=request)
    client, fake = make_app([anthropic.RateLimitError("slow down", response=response, body=None)])
    project = create_sample(client)
    assert project["status"] == "failed"
    assert project["error"] == "The Claude API is rate limiting us. Please try again in a minute."
    assert client.get(f"/api/projects/{project['id']}/files").status_code == 409
    fake.responses.append(docs_message())
    assert client.post(f"/api/projects/{project['id']}/retry").json()["status"] == "ready"


def test_unknown_things_are_404(make_app) -> None:
    client, _ = make_app()
    assert client.get("/api/projects/doc_nope").status_code == 404
    assert client.delete("/api/projects/doc_nope").status_code == 404
    assert client.put("/api/projects/doc_nope/readme", json={"text": "x"}).status_code == 404
    assert client.post("/api/projects", json={"source": "sample", "sample": "nope"}).status_code == 404


def test_delete(make_app) -> None:
    client, _ = make_app([docs_message()])
    project = create_sample(client)
    assert client.delete(f"/api/projects/{project['id']}").status_code == 204
    assert client.get("/api/projects").json() == {"projects": []}
