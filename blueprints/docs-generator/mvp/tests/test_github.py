"""Public GitHub downloads: a strict URL pattern, checked redirects, a streamed size limit."""

from __future__ import annotations

import httpx
import pytest

from app.github import GitHubError, GitHubRepo, download_zip, parse_github_url
from tests.fakes import FakeGitHub


@pytest.mark.parametrize(
    ("url", "repo"),
    [
        ("https://github.com/owner/repo", GitHubRepo("owner", "repo")),
        ("https://github.com/owner/repo/", GitHubRepo("owner", "repo")),
        ("https://github.com/owner/repo.git", GitHubRepo("owner", "repo")),
        ("  https://github.com/my-org/my.repo_2  ", GitHubRepo("my-org", "my.repo_2")),
        ("https://github.com/owner/repo/tree/dev", GitHubRepo("owner", "repo", "dev")),
        ("https://github.com/owner/repo/tree/release/1.2", GitHubRepo("owner", "repo", "release/1.2")),
    ],
)
def test_parse_github_url(url: str, repo: GitHubRepo) -> None:
    assert parse_github_url(url) == repo


@pytest.mark.parametrize(
    "url",
    [
        "http://github.com/owner/repo",
        "https://gitlab.com/owner/repo",
        "https://github.com.evil.com/owner/repo",
        "https://github.com/owner",
        "https://github.com/owner/repo/blob/main/x.py",
        "https://github.com/owner/../repo",
        "https://github.com/owner/repo/tree/../../x",
        "https://user@github.com/owner/repo",
        "file:///etc/passwd",
    ],
)
def test_other_links_are_refused(url: str) -> None:
    with pytest.raises(GitHubError):
        parse_github_url(url)


def test_blob_links_point_at_the_branch_or_head() -> None:
    assert GitHubRepo("o", "r").blob_url("app/main.py", 12) == "https://github.com/o/r/blob/HEAD/app/main.py#L12"
    assert GitHubRepo("o", "r", "dev").blob_url("a b.py") == "https://github.com/o/r/blob/dev/a%20b.py"


def test_download_follows_the_redirect_to_codeload() -> None:
    github = FakeGitHub(b"zip-bytes")
    with github.client() as client:
        assert download_zip(GitHubRepo("o", "r", "dev"), client, 1000) == b"zip-bytes"
    assert github.urls == ["https://api.github.com/repos/o/r/zipball/dev", "https://codeload.github.com/o/r/zip"]


@pytest.mark.parametrize("target", ["https://evil.example.com/x.zip", "http://codeload.github.com/o/r/zip", ""])
def test_a_redirect_anywhere_else_is_refused(target: str) -> None:
    github = FakeGitHub(b"zip", redirect_to=target)
    with github.client() as client, pytest.raises(GitHubError, match="redirected the download somewhere unexpected"):
        download_zip(GitHubRepo("o", "r"), client, 1000)
    assert len(github.urls) == 1


@pytest.mark.parametrize(
    ("status", "http_status", "message"),
    [
        (404, 404, "Repository or branch not found. The MVP reads public repositories only."),
        (403, 503, "GitHub's download limit for this server was reached. Try again later, or upload a zip."),
        (500, 502, "GitHub answered with an error (500)."),
    ],
)
def test_github_errors_become_clear_messages(status: int, http_status: int, message: str) -> None:
    github = FakeGitHub(b"", status=status)
    with github.client() as client, pytest.raises(GitHubError) as caught:
        download_zip(GitHubRepo("o", "r"), client, 1000)
    assert str(caught.value) == message
    assert caught.value.status == http_status


def test_the_size_limit_is_checked_while_downloading() -> None:
    github = FakeGitHub(b"x" * 3 * 1024 * 1024)
    with github.client() as client, pytest.raises(GitHubError, match="larger than 2 MB") as caught:
        download_zip(GitHubRepo("o", "r"), client, 2 * 1024 * 1024)
    assert caught.value.status == 413


def test_too_many_redirects_stop() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "https://codeload.github.com/again"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client, pytest.raises(GitHubError, match="Too many"):
        download_zip(GitHubRepo("o", "r"), client, 1000)


def test_network_errors_become_a_clear_message() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client, pytest.raises(GitHubError, match="Could not reach"):
        download_zip(GitHubRepo("o", "r"), client, 1000)
