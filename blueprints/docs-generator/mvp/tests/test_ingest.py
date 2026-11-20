"""Reading a repository safely: zip slip, symlinks, zip bombs, secrets, limits."""

from __future__ import annotations

import io
import zipfile
from dataclasses import replace

import pytest

from app.ingest import RepoError, Snapshot, read_dir, read_zip, safe_path, skip_reason
from tests.fakes import make_zip


def reasons(snapshot: Snapshot) -> dict[str, str]:
    return {s["path"]: s["reason"] for s in snapshot.skipped}


def test_reads_text_files_sorted_and_strips_the_common_top_folder(settings) -> None:
    data = make_zip({"src/b.py": "b = 1\n", "README.md": "# Hi\n", "src/a.py": "a = 1\n"}, root="owner-repo-1a2b3c/")
    snapshot = read_zip(data, settings)
    assert list(snapshot.files) == ["README.md", "src/a.py", "src/b.py"]
    assert snapshot.skipped == []


def test_a_zip_without_one_top_folder_keeps_its_paths(settings) -> None:
    snapshot = read_zip(make_zip({"app.py": "x = 1\n", "lib/util.py": "y = 2\n"}), settings)
    assert list(snapshot.files) == ["app.py", "lib/util.py"]


@pytest.mark.parametrize("bad", ["../evil.py", "/etc/passwd", "a/../../evil.py", "C:/windows/x.py", "..\\evil.py"])
def test_unsafe_paths_are_never_read(settings, bad: str) -> None:
    snapshot = read_zip(make_zip({bad: "boom", "ok.py": "x = 1\n"}), settings)
    assert list(snapshot.files) == ["ok.py"]
    assert "unsafe path (absolute or with ..)" in reasons(snapshot).values()


def test_symlinks_are_skipped(settings) -> None:
    data = make_zip({"link.py": "/etc/passwd", "ok.py": "x = 1\n"}, symlinks=("link.py",))
    snapshot = read_zip(data, settings)
    assert list(snapshot.files) == ["ok.py"]
    assert reasons(snapshot)["link.py"] == "symbolic link"


def test_secret_files_are_never_read_but_env_examples_are(settings) -> None:
    files = {".env": "KEY=real", ".env.production": "KEY=real", "id_rsa": "key", "certs/server.pem": "pem",
             ".npmrc": "//registry/:_authToken=x", ".env.example": "KEY=\n", "app.py": "x = 1\n"}
    snapshot = read_zip(make_zip(files), settings)
    assert set(snapshot.files) == {".env.example", "app.py"}
    for path in (".env", ".env.production", "id_rsa", "certs/server.pem", ".npmrc"):
        assert reasons(snapshot)[path] == "may contain secrets: never read"


def test_dependency_folders_are_listed_once_not_per_file(settings) -> None:
    files = {f"node_modules/pkg{i}/index.js": "x" for i in range(30)} | {"web/node_modules/a.js": "x", "index.js": "1"}
    snapshot = read_zip(make_zip(files), settings)
    assert list(snapshot.files) == ["index.js"]
    assert reasons(snapshot) == {"node_modules/": "dependency or build folder",
                                 "web/node_modules/": "dependency or build folder"}


def test_lockfiles_binaries_and_minified_files_are_skipped(settings) -> None:
    files = {"package-lock.json": "{}", "logo.png": b"\x89PNG\x00\x00", "app.min.js": "x", "data.bin": b"\x00\x01",
             "notes.txt": "hello"}
    snapshot = read_zip(make_zip(files), settings)
    assert list(snapshot.files) == ["notes.txt"]
    assert reasons(snapshot) == {"package-lock.json": "lockfile", "logo.png": "binary file",
                                 "app.min.js": "minified or generated file", "data.bin": "binary file"}


def test_binary_content_without_a_binary_extension_is_skipped(settings) -> None:
    snapshot = read_zip(make_zip({"weird.txt": b"abc\x00def", "latin.txt": "caf\xe9".encode("latin-1"),
                                  "ok.txt": "fine"}), settings)
    assert list(snapshot.files) == ["ok.txt"]
    assert set(reasons(snapshot).values()) == {"binary or not UTF-8 text"}


def test_line_endings_and_bom_are_normalised(settings) -> None:
    snapshot = read_zip(make_zip({"a.py": "\ufeffx = 1\r\ny = 2\rz = 3\n"}), settings)
    assert snapshot.files["a.py"] == "x = 1\ny = 2\nz = 3\n"


def lie_about_size(data: bytes, name: str, size: int) -> bytes:
    """Change the uncompressed size the central directory claims for one entry (what a zip bomb does)."""
    out = bytearray(data)
    position = 0
    while (position := out.find(b"PK\x01\x02", position)) >= 0:
        name_length = int.from_bytes(out[position + 28:position + 30], "little")
        if out[position + 46:position + 46 + name_length] == name.encode():
            out[position + 24:position + 28] = size.to_bytes(4, "little")
            return bytes(out)
        position += 4
    raise AssertionError(f"{name} not in the zip")


def big_zip(size: int) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("big.py", "x" * size)
        archive.writestr("ok.py", "y = 1\n")
    return buffer.getvalue()


def test_a_file_bigger_than_the_limit_is_skipped(settings) -> None:
    snapshot = read_zip(big_zip(settings.max_file_bytes + 10), settings)
    assert list(snapshot.files) == ["ok.py"]
    assert reasons(snapshot)["big.py"] == "larger than 200 KB"


def test_a_header_that_lies_about_the_size_never_gets_the_file_read(settings) -> None:
    # The header claims 10 bytes, so the cheap size check passes; the real data is then
    # cut short and fails the zip's checksum, so the entry is skipped, never half-read.
    data = lie_about_size(big_zip(settings.max_file_bytes + 10), "big.py", 10)
    snapshot = read_zip(data, settings)
    assert list(snapshot.files) == ["ok.py"]
    assert reasons(snapshot)["big.py"] == "can't be unpacked (damaged, encrypted or unsupported)"


def test_the_file_limit_and_the_text_limit(settings) -> None:
    files = {f"f{i:02}.py": "x" * 6000 for i in range(5)}
    snapshot = read_zip(make_zip(files), replace(settings, max_files=3))
    assert list(snapshot.files) == ["f00.py", "f01.py", "f02.py"]
    assert reasons(snapshot)["f04.py"] == "file limit reached (3 files)"
    snapshot = read_zip(make_zip(files), replace(settings, max_repo_chars=13_000))
    assert len(snapshot.files) == 2
    assert reasons(snapshot)["f02.py"] == "repository text limit reached (13,000 characters)"


def test_secrets_inside_files_are_redacted_with_their_line(settings) -> None:
    text = 'import os\nAPI_KEY = "' + "sk-ant-api03-" + "x" * 26 + '"\n'  # built at runtime: no key-like literal
    snapshot = read_zip(make_zip({"config.py": text}), settings)
    assert "sk-ant-api03" not in snapshot.files["config.py"]
    # One finding: once the key is replaced, the "named credential" pattern sees the marker and skips it.
    assert snapshot.redactions == [{"path": "config.py", "line": 2, "kind": "Anthropic API key"}]
    assert snapshot.files["config.py"] == 'import os\nAPI_KEY = "[REDACTED_SECRET]"\n'


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"not a zip", "This file isn't a valid zip archive."),
        (make_zip({"logo.png": b"\x89PNG"}), "No readable text files found in this repository."),
    ],
)
def test_unreadable_repositories_raise_a_clear_error(settings, data: bytes, message: str) -> None:
    with pytest.raises(RepoError, match=message):
        read_zip(data, settings)


def test_a_zip_over_the_upload_limit_is_refused_before_reading(settings) -> None:
    with pytest.raises(RepoError, match="larger than 1 MB"):
        read_zip(b"x" * (1024 * 1024 + 1), replace(settings, max_upload_bytes=1024 * 1024))


def test_the_skipped_list_is_capped_for_huge_repositories(settings) -> None:
    files = {f"img{i:04}.png": b"\x89PNG" for i in range(520)} | {"a.py": "x = 1\n"}
    snapshot = read_zip(make_zip(files), settings)
    assert len(snapshot.skipped) == 501
    assert snapshot.skipped[-1] == {"path": "…", "reason": "and 20 more files not listed"}


def test_read_dir_reads_a_sample(settings) -> None:
    from app.config import SAMPLES_DIR

    snapshot = read_dir(SAMPLES_DIR / "bazaar-rates-js", settings)
    assert "src/server.js" in snapshot.files
    assert snapshot.redactions == [{"path": "config/dev.js", "line": 3, "kind": "Hard-coded credential"}]
    assert "dev-only-token" not in snapshot.files["config/dev.js"]


def test_snapshot_round_trips_through_a_dict(settings) -> None:
    snapshot = read_zip(make_zip({"a.py": "x = 1\n", ".env": "K=v"}), settings)
    assert Snapshot.from_dict(snapshot.to_dict()) == snapshot


@pytest.mark.parametrize(
    ("raw", "clean"),
    [("a/b.py", "a/b.py"), ("./a//b.py", "a/b.py"), ("a\\b.py", "a/b.py"), ("../a", None), ("/a", None), ("", None)],
)
def test_safe_path(raw: str, clean: str | None) -> None:
    assert safe_path(raw) == clean


def test_skip_reason_by_path() -> None:
    assert skip_reason("src/app.py") is None
    assert skip_reason("dist/bundle.js") == "dependency or build folder"
    assert skip_reason(".env.local") == "may contain secrets: never read"
    assert skip_reason(".env.sample") is None
