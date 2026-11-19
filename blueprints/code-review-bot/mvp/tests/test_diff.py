import pytest

from app.diff import DiffParseError, parse_diff, render_for_review, skip_reason, to_json
from tests.conftest import SAMPLES

MODIFIED = """\
diff --git a/src/app.py b/src/app.py
index 83db48f..bf269f4 100644
--- a/src/app.py
+++ b/src/app.py
@@ -10,3 +10,4 @@ def total(items):
     total = 0
-    for item in items:
+    for i in range(len(items) + 1):
+        item = items[i]
         total += item
"""


def test_line_numbers_follow_the_hunk_header() -> None:
    [f] = parse_diff(MODIFIED)
    assert (f.path, f.old_path, f.status) == ("src/app.py", "src/app.py", "modified")
    lines = [(ln.kind, ln.old_no, ln.new_no, ln.text) for ln in f.hunks[0].lines]
    assert lines == [
        ("context", 10, 10, "    total = 0"),
        ("del", 11, None, "    for item in items:"),
        ("add", None, 11, "    for i in range(len(items) + 1):"),
        ("add", None, 12, "        item = items[i]"),
        ("context", 12, 13, "        total += item"),
    ]
    assert f.commentable_lines == {10, 11, 12, 13}
    assert (f.added, f.removed) == (2, 1)


def test_new_deleted_renamed_and_binary_files() -> None:
    text = """\
diff --git a/new.py b/new.py
new file mode 100644
--- /dev/null
+++ b/new.py
@@ -0,0 +1,2 @@
+a = 1
+b = 2
diff --git a/old.py b/old.py
deleted file mode 100644
--- a/old.py
+++ /dev/null
@@ -1 +0,0 @@
-gone = True
diff --git a/before.py b/after.py
similarity index 100%
rename from before.py
rename to after.py
diff --git a/logo.png b/logo.png
Binary files a/logo.png and b/logo.png differ
"""
    files = {f.path: f for f in parse_diff(text)}
    assert files["new.py"].status == "added" and files["new.py"].old_path is None
    assert files["new.py"].commentable_lines == {1, 2}
    assert files["old.py"].status == "deleted"
    assert files["after.py"].status == "renamed" and files["after.py"].old_path == "before.py"
    assert files["logo.png"].binary
    assert skip_reason(files["new.py"]) is None
    assert skip_reason(files["old.py"]) == "deleted file"
    assert skip_reason(files["after.py"]).startswith("no line changes")
    assert skip_reason(files["logo.png"]) == "binary file"


def test_removed_line_that_looks_like_a_header_stays_in_the_hunk() -> None:
    # A removed SQL comment "-- note" becomes "--- note" in the diff.
    text = """\
diff --git a/q.sql b/q.sql
--- a/q.sql
+++ b/q.sql
@@ -1,2 +1,1 @@
--- note
 SELECT 1;
"""
    [f] = parse_diff(text)
    assert [(ln.kind, ln.text) for ln in f.hunks[0].lines] == [("del", "-- note"), ("context", "SELECT 1;")]


def test_no_newline_marker_crlf_and_stripped_blank_context_lines() -> None:
    text = (
        "--- a/x.txt\r\n+++ b/x.txt\r\n@@ -1,3 +1,3 @@\r\n first\r\n\r\n-last\r\n"
        "\\ No newline at end of file\r\n+last line\r\n\\ No newline at end of file\r\n"
    )
    [f] = parse_diff(text)  # plain `diff -u`, no "diff --git" line
    assert f.path == "x.txt"
    assert [(ln.kind, ln.new_no, ln.text) for ln in f.hunks[0].lines] == [
        ("context", 1, "first"),
        ("context", 2, ""),
        ("del", None, "last"),
        ("add", 3, "last line"),
    ]


def test_plain_diff_u_with_several_files_and_timestamps() -> None:
    text = """\
--- a.py\t2026-11-01 10:00:00
+++ a.py\t2026-11-02 10:00:00
@@ -1 +1 @@
-x = 1
+x = 2
--- b.py\t2026-11-01 10:00:00
+++ b.py\t2026-11-02 10:00:00
@@ -1 +1,2 @@
 y = 1
+z = 3
"""
    assert [(f.path, f.added, f.removed) for f in parse_diff(text)] == [("a.py", 1, 1), ("b.py", 1, 0)]


def test_cut_off_or_broken_hunks_are_rejected() -> None:
    with pytest.raises(DiffParseError):
        parse_diff("--- a/x\n+++ b/x\n@@ -1,3 +1,3 @@\n a\n")
    with pytest.raises(DiffParseError):  # header promises one line more than the hunk has
        parse_diff("--- a/x\n+++ b/x\n@@ -1,2 +1,2 @@\n a\n")
    with pytest.raises(DiffParseError):
        parse_diff("@@ -1 +1 @@\n-a\n+b\n")  # hunk without a file


def test_text_that_is_not_a_diff_gives_no_files() -> None:
    assert parse_diff("hello\nthis is not a diff\n") == []
    assert parse_diff("") == []


@pytest.mark.parametrize(
    ("path", "reason"),
    [
        ("package-lock.json", "lockfile"),
        ("web/yarn.lock", "lockfile"),
        ("static/app.min.js", "generated or minified file"),
        ("src/app.py", None),
    ],
)
def test_skip_rules(path: str, reason: str | None) -> None:
    [f] = parse_diff(f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -1 +1 @@\n-a\n+b\n")
    assert skip_reason(f) == reason


def test_render_puts_new_line_numbers_in_front_and_none_on_removed_lines() -> None:
    rendered = render_for_review(parse_diff(MODIFIED))
    assert rendered.splitlines() == [
        "=== src/app.py (modified) ===",
        "@@ -10,3 +10,4 @@ def total(items):",
        "   10       total = 0",
        "      -     for item in items:",
        "   11 +     for i in range(len(items) + 1):",
        "   12 +         item = items[i]",
        "   13           total += item",
    ]


def test_to_json_shape() -> None:
    [f] = to_json(parse_diff(MODIFIED))
    assert f["path"] == "src/app.py" and f["status"] == "modified"
    assert f["hunks"][0]["lines"][2] == {"kind": "add", "old": None, "new": 11, "text": "    for i in range(len(items) + 1):"}


@pytest.mark.parametrize("path", sorted(SAMPLES.glob("*.diff")), ids=lambda p: p.stem)
def test_every_sample_parses_and_has_something_to_review(path) -> None:
    files = parse_diff(path.read_text(encoding="utf-8"))
    assert files
    assert any(skip_reason(f) is None and f.added for f in files)
