"""Read a repository (a zip file or a folder) into memory, safely.

    read_zip(data)   an uploaded zip, or a GitHub download
    read_dir(path)   a bundled sample repository

Nothing is ever extracted to disk and no file from the repository is ever run.
The zip is read entry by entry, with limits checked on the bytes actually read,
not on the sizes the zip claims (a zip bomb lies about those):

- paths with `..`, absolute paths and symlinks are skipped (zip slip);
- at most `max_files` files, `max_file_bytes` per file, `max_repo_chars` in total;
- dependency and build folders, lockfiles and binary files are skipped;
- files that usually hold secrets (.env, private keys) are never read, and
  secrets inside other files are redacted (redact.py) before Claude sees them.

Every skipped file is listed with its reason, so the developer can see what the
docs are (and aren't) based on.
"""

from __future__ import annotations

import io
import stat
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from .config import Settings
from .redact import redact

# Folders that hold dependencies, build output or tool caches, never the project's own code.
SKIP_DIRS = frozenset(
    {
        ".git", ".hg", ".svn", "node_modules", "bower_components", "vendor", "dist", "build", "out", "target",
        ".venv", "venv", "env", "__pycache__", ".mypy_cache", ".pytest_cache", ".ruff_cache", ".tox", ".nox",
        ".next", ".nuxt", ".cache", ".parcel-cache", "coverage", "htmlcov", "site-packages", ".idea", ".vscode",
        ".gradle", ".terraform", "site",
    }
)
LOCKFILES = frozenset(
    {
        "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "Pipfile.lock", "uv.lock",
        "Cargo.lock", "composer.lock", "Gemfile.lock", "go.sum", "npm-shrinkwrap.json", "bun.lockb",
    }
)
# Example env files are documentation; real ones hold secrets.
ENV_EXAMPLES = frozenset({".env.example", ".env.sample", ".env.template", ".env.dist"})
SECRET_NAMES = frozenset(
    {
        ".npmrc", ".pypirc", ".netrc", ".git-credentials", "credentials.json", "service-account.json",
        "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519",
    }
)
SECRET_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".jks", ".keystore", ".gpg", ".asc", ".kdbx")
BINARY_SUFFIXES = frozenset(
    {
        ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".bmp", ".svg", ".pdf", ".zip", ".gz", ".tgz", ".bz2",
        ".xz", ".7z", ".rar", ".jar", ".war", ".whl", ".exe", ".dll", ".so", ".dylib", ".o", ".a", ".class",
        ".pyc", ".pyo", ".woff", ".woff2", ".ttf", ".otf", ".eot", ".mp3", ".mp4", ".wav", ".mov", ".avi",
        ".sqlite", ".sqlite3", ".db", ".parquet", ".pkl", ".npy", ".bin", ".onnx", ".pt", ".h5",
    }
)
MINIFIED_SUFFIXES = (".min.js", ".min.css", ".map")

# A zip with more entries than this is refused before we look at any of them.
MAX_ZIP_ENTRIES = 50_000


class RepoError(ValueError):
    """The repository can't be read at all (not a zip, too big, empty). The message is for people."""


@dataclass
class Snapshot:
    """The repository as text: what Claude may read, and what was left out and why."""

    files: dict[str, str] = field(default_factory=dict)  # path -> text, secrets redacted
    skipped: list[dict[str, str]] = field(default_factory=list)  # {"path", "reason"}
    redactions: list[dict[str, Any]] = field(default_factory=list)  # {"path", "line", "kind"}

    def to_dict(self) -> dict[str, Any]:
        return {"files": self.files, "skipped": self.skipped, "redactions": self.redactions}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Snapshot:
        return cls(files=dict(data["files"]), skipped=list(data["skipped"]), redactions=list(data["redactions"]))


def skip_reason(path: str) -> str | None:
    """Why a file is left out by its path alone, or None to read it."""
    parts = PurePosixPath(path).parts
    name = parts[-1]
    lower = name.lower()
    if any(part in SKIP_DIRS for part in parts[:-1]):
        return "dependency or build folder"
    if name in ENV_EXAMPLES:
        return None
    if lower == ".env" or lower.startswith(".env.") or lower in SECRET_NAMES or lower.endswith(SECRET_SUFFIXES):
        return "may contain secrets: never read"
    if name in LOCKFILES:
        return "lockfile"
    if PurePosixPath(lower).suffix in BINARY_SUFFIXES:
        return "binary file"
    if lower.endswith(MINIFIED_SUFFIXES):
        return "minified or generated file"
    return None


def safe_path(raw: str) -> str | None:
    """A clean relative path with forward slashes, or None if it could escape the repository."""
    path = raw.replace("\\", "/")
    if path.startswith("/") or (len(path) > 1 and path[1] == ":"):
        return None
    parts = [p for p in path.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        return None
    return "/".join(parts)


def _decode(data: bytes) -> str | None:
    """UTF-8 text with LF line endings, or None for binary data."""
    if b"\x00" in data[:8192]:
        return None
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return text.removeprefix("﻿").replace("\r\n", "\n").replace("\r", "\n")


class _Builder:
    """Applies the limits and filters the same way for zips and folders."""

    # Keep the "left out" list readable (and the database small) for huge repositories.
    MAX_SKIPPED_LISTED = 500

    def __init__(self, settings: Settings):
        self.settings = settings
        self.snapshot = Snapshot()
        self.chars = 0
        self.skipped_folders: set[str] = set()
        self.unlisted = 0

    def skip(self, path: str, reason: str) -> None:
        if reason == "dependency or build folder":
            # One line per folder (node_modules/), not one per file inside it.
            parts = path.split("/")
            cut = next(i for i, part in enumerate(parts[:-1]) if part in SKIP_DIRS)
            path = "/".join(parts[: cut + 1]) + "/"
            if path in self.skipped_folders:
                return
            self.skipped_folders.add(path)
        if len(self.snapshot.skipped) >= self.MAX_SKIPPED_LISTED:
            self.unlisted += 1
            return
        self.snapshot.skipped.append({"path": path, "reason": reason})

    def wants(self, path: str, size: int) -> bool:
        """Check the cheap things before reading the file."""
        reason = skip_reason(path)
        if reason is None and size > self.settings.max_file_bytes:
            reason = f"larger than {self.settings.max_file_bytes // 1024} KB"
        if reason is None and len(self.snapshot.files) >= self.settings.max_files:
            reason = f"file limit reached ({self.settings.max_files} files)"
        if reason:
            self.skip(path, reason)
            return False
        return True

    def add(self, path: str, data: bytes) -> None:
        if len(data) > self.settings.max_file_bytes:
            self.skip(path, f"larger than {self.settings.max_file_bytes // 1024} KB")
            return
        text = _decode(data)
        if text is None:
            self.skip(path, "binary or not UTF-8 text")
            return
        if self.chars + len(text) > self.settings.max_repo_chars:
            self.skip(path, f"repository text limit reached ({self.settings.max_repo_chars:,} characters)")
            return
        clean, found = redact(text)
        self.snapshot.redactions.extend({"path": path, "line": line, "kind": kind} for line, kind in found)
        self.snapshot.files[path] = clean
        self.chars += len(clean)

    def finish(self) -> Snapshot:
        if not self.snapshot.files:
            raise RepoError("No readable text files found in this repository.")
        self.snapshot.files = dict(sorted(self.snapshot.files.items()))
        self.snapshot.skipped.sort(key=lambda s: s["path"])
        if self.unlisted:
            self.snapshot.skipped.append({"path": "…", "reason": f"and {self.unlisted:,} more files not listed"})
        return self.snapshot


def _common_root(names: list[str]) -> str:
    """GitHub zips (and most hand-made ones) put everything in one top folder. Find it to strip it."""
    tops = {name.split("/", 1)[0] for name in names}
    if len(tops) == 1 and all("/" in name for name in names):
        return tops.pop() + "/"
    return ""


def read_zip(data: bytes, settings: Settings) -> Snapshot:
    if len(data) > settings.max_upload_bytes:
        raise RepoError(f"The zip is larger than {settings.max_upload_bytes // (1024 * 1024)} MB (DOCS_MAX_UPLOAD_MB).")
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise RepoError("This file isn't a valid zip archive.") from None
    with archive:
        infos = archive.infolist()
        if len(infos) > MAX_ZIP_ENTRIES:
            raise RepoError(f"The zip has more than {MAX_ZIP_ENTRIES:,} entries.")
        entries: list[tuple[str, zipfile.ZipInfo]] = []
        builder = _Builder(settings)
        for info in infos:
            if info.is_dir():
                continue
            path = safe_path(info.filename)
            if path is None:
                builder.skip(info.filename, "unsafe path (absolute or with ..)")
                continue
            if stat.S_ISLNK(info.external_attr >> 16):
                builder.skip(path, "symbolic link")
                continue
            entries.append((path, info))
        root = _common_root([path for path, _ in entries])
        for path, info in sorted(entries, key=lambda e: e[0]):
            path = path[len(root):]
            if not builder.wants(path, info.file_size):
                continue
            try:
                with archive.open(info) as handle:
                    # Read one byte past the limit: the size in the zip header can't be trusted.
                    content = handle.read(settings.max_file_bytes + 1)
            except (zipfile.BadZipFile, NotImplementedError, RuntimeError, OSError):
                builder.skip(path, "can't be unpacked (damaged, encrypted or unsupported)")
                continue
            builder.add(path, content)
    return builder.finish()


def read_dir(folder: Path, settings: Settings) -> Snapshot:
    """A folder on the server: only used for the bundled samples. Symlinks are not followed."""
    builder = _Builder(settings)
    for item in sorted(folder.rglob("*")):
        if item.is_symlink() or not item.is_file():
            continue
        path = item.relative_to(folder).as_posix()
        if builder.wants(path, item.stat().st_size):
            builder.add(path, item.read_bytes())
    return builder.finish()
