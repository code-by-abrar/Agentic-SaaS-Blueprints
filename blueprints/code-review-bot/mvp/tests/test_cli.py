import io
import json
import os

import pytest

from app import cli
from tests.conftest import SAMPLES, sample
from tests.fakes import FakeClient, comment, review_message


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch, tmp_path):
    # Run from an empty folder with a private copy of the environment, without CR_* settings,
    # so neither a developer's own .env nor the .env loader changes other tests.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(os, "environ", {k: v for k, v in os.environ.items() if not k.startswith("CR_")})


def run(argv, responses, stdin_text=""):
    out, err = io.StringIO(), io.StringIO()
    code = cli.main(argv, client=FakeClient(responses), stdin=io.StringIO(stdin_text), stdout=out, stderr=err)
    return code, out.getvalue(), err.getvalue()


def test_text_output_and_exit_code_1_on_high(tmp_path) -> None:
    code, out, err = run(
        [str(SAMPLES / "python-billing.diff")],
        [review_message([comment("app/users.py", 14, "high", "security", "SQL injection", suggestion="use ?")])],
    )
    assert code == 1 and err == ""
    assert out.startswith("Verdict: changes requested | 2 comment(s) | 1 file(s) reviewed, 0 skipped")
    assert "app/users.py:14  [high, security]  SQL injection" in out
    assert "    Suggestion:\n        use ?" in out
    assert "app/users.py:5  [high, security]  Possible secret committed" in out


def test_fail_on_never_and_stdin() -> None:
    code, out, _ = run(["-", "--fail-on", "never"], [review_message([comment("app/users.py", 14)])],
                       stdin_text=sample("python-billing"))
    assert code == 0
    assert "Summary: Adds a feature." in out


def test_medium_comment_passes_by_default_and_fails_with_fail_on_medium() -> None:
    diff = sample("javascript-orders")
    reply = lambda: [review_message([comment("src/pagination.js", 3, "medium")])]  # noqa: E731
    assert run(["-"], reply(), stdin_text=diff)[0] == 0
    assert run(["-", "--fail-on", "medium"], reply(), stdin_text=diff)[0] == 1


def test_json_output() -> None:
    code, out, _ = run(["-", "--format", "json"], [review_message([])], stdin_text=sample("python-refactor"))
    data = json.loads(out)
    assert code == 0
    assert data["verdict"] == "no_issues_found"
    assert set(data) == {"summary", "verdict", "comments", "files_reviewed", "files_skipped", "filtered", "usage", "model"}


def test_errors_exit_with_code_2() -> None:
    code, out, err = run(["-"], [], stdin_text="not a diff")
    assert (code, out) == (2, "")
    assert err.startswith("error: This doesn't look like a unified diff")

    code, _, err = run(["missing.diff"], [])
    assert code == 2 and err.startswith("error:")


def test_env_file_is_loaded_without_overriding(tmp_path, monkeypatch) -> None:
    (tmp_path / ".env").write_text("# comment\nCR_EFFORT=low\nCR_MODEL='claude-haiku-5-5'\nEMPTY=\n", encoding="utf-8")
    monkeypatch.setenv("CR_EFFORT", "medium")
    client = FakeClient([review_message([])])
    cli.main(["-"], client=client, stdin=io.StringIO(sample("python-refactor")), stdout=io.StringIO(), stderr=io.StringIO())
    [request] = client.requests
    assert request["model"] == "claude-haiku-5-5"  # from .env
    assert request["output_config"]["effort"] == "medium"  # already set in the environment, so kept
