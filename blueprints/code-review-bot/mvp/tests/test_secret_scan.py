"""Secret patterns are built at runtime so this file never contains a string that
looks like a real key to secret scanners (including GitHub push protection)."""

import pytest

from app.diff import parse_diff
from app.secret_scan import REDACTED, find_secrets, redact_text

AWS = "AKIA" + "Q" * 16
GITHUB = "ghp_" + "a1" * 18
ANTHROPIC = "sk-ant-" + "x" * 30
SLACK = "xoxb-" + "1234567890-abc"


def added_file(*lines: str, path: str = "config.py") -> str:
    body = "".join(f"+{line}\n" for line in lines)
    return f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -0,0 +1,{len(lines)} @@\n{body}"


@pytest.mark.parametrize(
    ("line", "kind"),
    [
        (f'AWS_ID = "{AWS}"', "AWS access key ID"),
        (f"token = {GITHUB}", "GitHub token"),
        (f"client = Anthropic(api_key='{ANTHROPIC}')", "Anthropic API key"),
        (f"SLACK = {SLACK}", "Slack token"),
        ('DB_PASSWORD = "hunter2hunter2"', "Hard-coded credential"),
        ('"stripe_secret_key": "abcd1234efgh5678"', "Hard-coded credential"),
    ],
)
def test_known_secret_formats_are_found_on_added_lines(line: str, kind: str) -> None:
    findings = find_secrets(parse_diff(added_file(line)))
    assert [(f.path, f.line) for f in findings] == [("config.py", 1)]
    assert kind in {f.kind for f in findings}


@pytest.mark.parametrize(
    "line",
    [
        'password = os.environ["DB_PASSWORD"]',
        'token: "${GITHUB_TOKEN}"',
        'api_key = "{{ vault_api_key }}"',
        'secret = "<your secret here>"',
        'API_KEY = "short"',
        "def check_password(password):",
    ],
)
def test_references_and_placeholders_are_not_flagged(line: str) -> None:
    assert find_secrets(parse_diff(added_file(line))) == []


def test_only_added_lines_are_reported_but_every_line_is_redacted() -> None:
    text = f"""\
diff --git a/settings.py b/settings.py
--- a/settings.py
+++ b/settings.py
@@ -1,2 +1,2 @@
 OLD_KEY = "{AWS}"
-NAME = "a"
+NAME = "{ANTHROPIC}"
"""
    findings = find_secrets(parse_diff(text))
    assert [(f.line, f.kind) for f in findings] == [(2, "Anthropic API key")]

    redacted = redact_text(text)
    assert AWS not in redacted and ANTHROPIC not in redacted
    assert redacted.count(REDACTED) == 2
    assert len(redacted.splitlines()) == len(text.splitlines())


def test_generic_credential_keeps_the_name_and_hides_the_value() -> None:
    assert redact_text('+DB_PASSWORD = "hunter2hunter2"') == f'+DB_PASSWORD = "{REDACTED}"'


def test_private_key_blocks_are_redacted_line_by_line() -> None:
    lines = ["-----BEGIN RSA PRIVATE KEY-----", "MIIEowIBAAKCAQEA0Z3VS5JJcds3", "-----END RSA PRIVATE KEY-----", "x = 1"]
    text = added_file(*lines, path="key.pem")
    findings = find_secrets(parse_diff(text))
    assert [(f.line, f.kind) for f in findings] == [(1, "Private key")]

    redacted = redact_text(text).splitlines()
    assert redacted[-4:-1] == [f"+{REDACTED}"] * 3
    assert redacted[-1] == "+x = 1"
    # The redacted diff is still a valid diff with the same line numbers.
    [f] = parse_diff(redact_text(text))
    assert f.commentable_lines == {1, 2, 3, 4}


def test_sample_billing_diff_has_one_hard_coded_key() -> None:
    from tests.conftest import sample

    findings = find_secrets(parse_diff(sample("python-billing")))
    assert [(f.path, f.line, f.kind) for f in findings] == [("app/users.py", 5, "Hard-coded credential")]
