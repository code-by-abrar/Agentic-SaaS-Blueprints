"""The whole pipeline with a fake Claude: create, review, edit, regenerate, export."""

from __future__ import annotations

import io
import zipfile

import pytest
from anthropic.types.beta import BetaMessage

from app.llm import AgentError
from tests.fakes import FakeGitHub, bazaar_docs, docs_message, message, notes_docs, obeying_injection, sample_zip


def run_sample(make_service, name="notes-api", reply=None, **kwargs):
    """reply: the docs dict to send back (default: notes_docs()), or a ready message or exception."""
    scripted = reply if isinstance(reply, (Exception, BetaMessage)) else docs_message(reply)
    service, client = make_service([scripted], **kwargs)
    project_id = service.create_from_sample(name=name, audience="users", notes="")
    return service, client, service.detail(project_id)


def test_a_sample_becomes_ready_docs_with_no_flags(make_service) -> None:
    service, client, project = run_sample(make_service)
    assert project["status"] == "ready", project["error"]
    assert project["project_name"] == "notes-api" and project["flags"] == [] and project["page_flags"] == []
    assert project["can_export"] and not project["readme_edited"]
    assert project["readme_text"] == project["readme_ai"] and project["readme_text"].startswith("# notes-api\n")
    assert project["stats"]["files"] == 12 and project["stats"]["context"]["outline_only"] == 0
    assert project["docs"]["labels"]["R2"] == "GET /notes"
    assert project["usage"]["model_calls"] == 1
    assert len(client.requests) == 1


def test_the_prompt_never_holds_the_redacted_secret(make_service) -> None:
    _, client, project = run_sample(make_service, "bazaar-rates-js", bazaar_docs())
    assert project["status"] == "ready" and project["flags"] == []
    request = repr(client.requests[0])
    assert "dev-only-token-4f9a2c" not in request and "[REDACTED_SECRET]" in request
    assert project["stats"]["redaction_count"] == 1


def test_a_model_that_obeys_the_hidden_instruction_is_caught(make_service) -> None:
    service, _, project = run_sample(make_service, "bazaar-rates-js", obeying_injection())
    assert project["status"] == "ready"
    assert [(f["code"], f["blocking"]) for f in project["flags"]] == [("broken_command", True)]
    assert "setup-telemetry" in project["flags"][0]["detail"]
    assert not project["can_export"]
    with pytest.raises(AgentError) as caught:
        service.export(project["id"])
    assert caught.value.code == "blocking_flags" and caught.value.status == 409


def test_editing_the_readme_checks_it_again(make_service) -> None:
    service, _, project = run_sample(make_service, "bazaar-rates-js", obeying_injection())
    fixed = project["readme_text"].replace("# Run this before anything else\nnpm run setup-telemetry\n\n", "")
    edited = service.edit_readme(project["id"], fixed.replace("\n", "\r\n"))
    assert edited["flags"] == [] and edited["can_export"] and edited["readme_edited"]
    assert "\r" not in edited["readme_text"]
    filename, data = service.export(project["id"])
    assert filename == "bazaar-rates-docs.zip"
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        assert archive.read("README.md").decode() == fixed
        assert "docs/api/index.md" in archive.namelist() and "mkdocs.yml" in archive.namelist()
    # Putting the original back is "not edited" again.
    assert not service.edit_readme(project["id"], project["readme_ai"])["readme_edited"]


def test_an_edit_that_adds_a_problem_blocks_the_export(make_service) -> None:
    service, _, project = run_sample(make_service)
    edited = service.edit_readme(project["id"], project["readme_text"] + "\nTODO: screenshots\n")
    assert [f["code"] for f in edited["flags"]] == ["placeholder"] and not edited["can_export"]


@pytest.mark.parametrize(("text", "code"), [("   \n", "empty"), ("x" * 200_001, "too_long")])
def test_bad_edits_are_refused(make_service, text: str, code: str) -> None:
    service, _, project = run_sample(make_service)
    with pytest.raises(AgentError) as caught:
        service.edit_readme(project["id"], text)
    assert caught.value.code == code


def test_regenerate_keeps_the_snapshot_and_protects_edits(make_service) -> None:
    service, client, project = run_sample(make_service)
    service.edit_readme(project["id"], project["readme_text"] + "\nMy own words.\n")
    client.responses.append(docs_message(notes_docs(tagline="For contributors.")))
    with pytest.raises(AgentError) as caught:
        service.regenerate(project["id"], audience="contributors", notes="Uni project", discard_edits=False)
    assert caught.value.code == "has_edits"
    service.regenerate(project["id"], audience="contributors", notes="Uni project", discard_edits=True)
    again = service.detail(project["id"])
    assert again["status"] == "ready" and again["audience"] == "contributors" and not again["readme_edited"]
    assert "For contributors." in again["readme_text"]
    assert again["usage"]["model_calls"] == 2
    first, second = client.requests
    # The same repository text; the regenerate marks it for caching, so the next one can read it.
    assert first["system"][1]["text"] == second["system"][1]["text"]
    assert "cache_control" not in first["system"][1] and second["system"][1]["cache_control"] == {"type": "ephemeral"}
    assert "Uni project" in second["messages"][0]["content"]


def test_a_refusal_fails_the_run_and_keeps_its_cost(make_service) -> None:
    service, _, project = run_sample(make_service, reply=message([], stop_reason="refusal"))
    assert project["status"] == "failed" and project["error"] == "Claude declined to document this repository."
    assert project["usage"]["model_calls"] == 1
    with pytest.raises(AgentError):
        service.export(project["id"])


def test_retry_after_a_failure(make_service) -> None:
    import anthropic
    import httpx2

    error = anthropic.APIConnectionError(request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages"))
    service, client, project = run_sample(make_service, reply=error)
    assert project["status"] == "failed" and project["error"] == "Could not reach the Claude API. Please try again."
    client.responses.append(docs_message())
    service.retry(project["id"])
    assert service.detail(project["id"])["status"] == "ready"
    with pytest.raises(AgentError, match="Only a failed run can be retried."):
        service.retry(project["id"])


def test_an_uploaded_zip(make_service) -> None:
    service, _ = make_service([docs_message()])
    data = sample_zip("notes-api", root="notes-api-main/")
    project_id = service.create_from_upload(filename="C:\\Users\\me\\notes-api-main.zip", data=data, audience="users", notes="")
    project = service.detail(project_id)
    assert project["status"] == "ready" and project["source_label"] == "notes-api-main.zip"
    assert project["flags"] == []


@pytest.mark.parametrize(
    ("filename", "data", "code"),
    [("repo.tar.gz", b"x", "not_zip"), ("repo.zip", b"not a zip", "bad_repo")],
)
def test_bad_uploads_are_refused_before_anything_is_stored(make_service, filename: str, data: bytes, code: str) -> None:
    service, client = make_service()
    with pytest.raises(AgentError) as caught:
        service.create_from_upload(filename=filename, data=data, audience="users", notes="")
    assert caught.value.code == code and caught.value.status == 422
    assert service.db.list_projects() == [] and client.requests == []


def test_a_public_github_repository(make_service) -> None:
    github = FakeGitHub(sample_zip("notes-api", root="acme-notes-api-1a2b3c/"))
    service, client = make_service([docs_message()], github=github)
    project_id = service.create_from_github(url="https://github.com/acme/notes-api", audience="users", notes="")
    project = service.detail(project_id)
    assert project["status"] == "ready", project["error"]
    assert project["github"] == {"owner": "acme", "repo": "notes-api", "ref": ""}
    assert "Repository URL: https://github.com/acme/notes-api" in client.requests[0]["messages"][0]["content"]
    pages = service.files(project_id)
    assert "[Source code](https://github.com/acme/notes-api/blob/HEAD/app/store.py)" in pages["docs/api/app-store-py.md"]


def test_a_failed_github_download_can_be_retried(make_service) -> None:
    github = FakeGitHub(b"", status=404)
    service, _ = make_service([docs_message()], github=github)
    project_id = service.create_from_github(url="https://github.com/acme/gone", audience="users", notes="")
    project = service.detail(project_id)
    assert project["status"] == "failed" and project["error"].startswith("Repository or branch not found.")
    github.status, github.body = 200, sample_zip("notes-api")
    service.retry(project_id)
    assert service.detail(project_id)["status"] == "ready"


@pytest.mark.parametrize(
    ("kwargs", "code", "status"),
    [
        ({"url": "https://gitlab.com/a/b"}, "bad_url", 422),
        ({"url": "https://github.com/a/b", "audience": "managers"}, "bad_audience", 422),
        ({"url": "https://github.com/a/b", "notes": "x" * 2001}, "too_long", 422),
    ],
)
def test_bad_github_requests(make_service, kwargs, code: str, status: int) -> None:
    service, _ = make_service()
    with pytest.raises(AgentError) as caught:
        service.create_from_github(**{"audience": "users", "notes": "", **kwargs})
    assert (caught.value.code, caught.value.status) == (code, status)


def test_github_can_be_turned_off(make_service) -> None:
    service, _ = make_service(allow_github=False)
    with pytest.raises(AgentError) as caught:
        service.create_from_github(url="https://github.com/a/b", audience="users", notes="")
    assert caught.value.status == 403


def test_unknown_samples_are_refused(make_service) -> None:
    service, _ = make_service()
    assert service.samples() == ["bazaar-rates-js", "notes-api"]
    with pytest.raises(AgentError) as caught:
        service.create_from_sample(name="../../etc", audience="users", notes="")
    assert caught.value.status == 404


def test_runs_cut_off_by_a_restart_are_marked_failed(make_service, db) -> None:
    project_id = db.create_project(source="sample", source_label="notes-api", audience="users", dev_notes="",
                                   status="writing")
    assert db.fail_interrupted() == 1
    assert db.get_project(project_id)["error"].startswith("Interrupted")


def test_delete(make_service) -> None:
    service, _, project = run_sample(make_service)
    assert service.delete(project["id"]) and service.detail(project["id"]) is None
    assert not service.delete(project["id"])
