"""Download a PUBLIC GitHub repository as a zip, without git and without a token.

    parse_github_url("https://github.com/owner/repo")          -> GitHubRepo
    download_zip(repo, client, max_bytes)                      -> bytes (read with ingest.read_zip)

The server builds the download URL itself from a strict owner/repo pattern, so a
pasted link can never make it fetch some other address (SSRF). It follows at most
a few redirects, and only to GitHub's own download hosts. The size limit is
checked while the bytes arrive, not trusted from a header.

Private repositories need a GitHub App with read-only "contents" permission;
that is the production design in ../02-architecture.md, not part of the MVP.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import quote, urlsplit

import httpx

API_HOST = "api.github.com"
ALLOWED_HOSTS = frozenset({API_HOST, "codeload.github.com"})
MAX_REDIRECTS = 3

_URL_RE = re.compile(
    r"^https://github\.com/"
    r"(?P<owner>[A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))/"
    r"(?P<repo>[A-Za-z0-9._-]{1,100}?)"
    r"(?:\.git)?"
    r"(?:/tree/(?P<ref>[A-Za-z0-9._/-]{1,200}?))?"
    r"/?$"
)


class GitHubError(ValueError):
    """The repository can't be downloaded. The message is for people; `status` is the HTTP status to return."""

    def __init__(self, message: str, status: int = 422):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class GitHubRepo:
    owner: str
    repo: str
    ref: str = ""  # branch, tag or commit; empty means the default branch

    @property
    def url(self) -> str:
        return f"https://github.com/{self.owner}/{self.repo}"

    def blob_url(self, path: str, line: int | None = None) -> str:
        """A link to a file in the docs. HEAD means the default branch."""
        url = f"{self.url}/blob/{self.ref or 'HEAD'}/{quote(path)}"
        return f"{url}#L{line}" if line else url

    def to_dict(self) -> dict[str, str]:
        return {"owner": self.owner, "repo": self.repo, "ref": self.ref}


def parse_github_url(url: str) -> GitHubRepo:
    match = _URL_RE.match(url.strip())
    if not match or match["repo"] in (".", ".."):
        raise GitHubError("Paste a GitHub repository link like https://github.com/owner/repo")
    ref = match["ref"] or ""
    if ".." in ref:
        raise GitHubError("That branch name isn't valid.")
    return GitHubRepo(owner=match["owner"], repo=match["repo"], ref=ref)


def _zip_url(repo: GitHubRepo) -> str:
    url = f"https://{API_HOST}/repos/{repo.owner}/{repo.repo}/zipball"
    return f"{url}/{quote(repo.ref)}" if repo.ref else url


def download_zip(repo: GitHubRepo, client: httpx.Client, max_bytes: int) -> bytes:
    """The repository's zip. `client` must not follow redirects by itself: we check each hop."""
    url = _zip_url(repo)
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "docs-generator-mvp"}
    for _ in range(MAX_REDIRECTS + 1):
        try:
            with client.stream("GET", url, headers=headers) as response:
                if response.status_code in (301, 302, 303, 307, 308):
                    url = response.headers.get("location", "")
                    parts = urlsplit(url)
                    if parts.scheme != "https" or parts.hostname not in ALLOWED_HOSTS:
                        raise GitHubError("GitHub redirected the download somewhere unexpected; stopped.", 502)
                    continue
                if response.status_code == 404:
                    raise GitHubError(
                        "Repository or branch not found. The MVP reads public repositories only.", 404
                    )
                if response.status_code in (403, 429):
                    raise GitHubError(
                        "GitHub's download limit for this server was reached. Try again later, or upload a zip.", 503
                    )
                if response.status_code != 200:
                    raise GitHubError(f"GitHub answered with an error ({response.status_code}).", 502)
                chunks: list[bytes] = []
                total = 0
                for chunk in response.iter_bytes():
                    total += len(chunk)
                    if total > max_bytes:
                        raise GitHubError(
                            f"The repository is larger than {max_bytes // (1024 * 1024)} MB (DOCS_MAX_UPLOAD_MB).", 413
                        )
                    chunks.append(chunk)
                return b"".join(chunks)
        except httpx.HTTPError:
            raise GitHubError("Could not reach GitHub. Check the server's internet connection.", 502) from None
    raise GitHubError("Too many redirects from GitHub.", 502)


def make_client() -> httpx.Client:
    return httpx.Client(timeout=httpx.Timeout(30.0), follow_redirects=False)
