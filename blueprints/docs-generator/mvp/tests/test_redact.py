"""Secret patterns: redacted before Claude sees the code, and searched for again in the docs."""

from __future__ import annotations

import pytest

from app.redact import REDACTED, find_secrets, redact

# Built at runtime so this file never holds a string that looks like a real key to secret
# scanners (including GitHub push protection).
AWS = "AKIA" + "Q" * 16
SLACK = "xoxb-" + "1234567890-abc"
KEY_BEGIN, KEY_END = "-----BEGIN RSA " + "PRIVATE KEY-----", "-----END RSA " + "PRIVATE KEY-----"


@pytest.mark.parametrize(
    ("line", "kind"),
    [
        (f"key = {AWS}", "AWS access key ID"),
        ("token: ghp_" + "a" * 36, "GitHub token"),
        ("export ANTHROPIC_API_KEY=sk-ant-api03-" + "b" * 30, "Anthropic API key"),
        (f"SLACK={SLACK}", "Slack token"),
        ('password = "hunter2hunter2"', "Hard-coded credential"),
        ("adminToken: 'dev-only-token-4f9a2c',", "Hard-coded credential"),
    ],
)
def test_known_secret_formats_are_redacted(line: str, kind: str) -> None:
    clean, found = redact(line)
    assert REDACTED in clean
    assert kind in [k for _, k in found]


def test_only_the_value_of_a_named_credential_is_replaced() -> None:
    clean, _ = redact('DB_PASSWORD = "s3cret-value"')
    assert clean == f'DB_PASSWORD = "{REDACTED}"'


@pytest.mark.parametrize(
    "line",
    [
        'api_key = os.getenv("API_KEY")',
        'token = "${GITHUB_TOKEN}"',
        "password: '<your password>'",
        'secret = "{{ vault.secret }}"',
        'API_KEY = ""',
        'token = "short"',
        "the word secret in a sentence",
    ],
)
def test_references_placeholders_and_prose_are_not_secrets(line: str) -> None:
    assert redact(line) == (line, [])


def test_every_line_of_a_private_key_is_replaced_and_line_numbers_stay_right() -> None:
    text = f"a = 1\n{KEY_BEGIN}\nMIIEow\nabc\n{KEY_END}\nb = 2"
    clean, found = redact(text)
    assert clean.split("\n") == ["a = 1", REDACTED, REDACTED, REDACTED, REDACTED, "b = 2"]
    assert found == [(2, "Private key")]


def test_find_secrets_also_reports_a_copied_redaction_marker() -> None:
    text = f"# App\n\nSet the token to `[REDACTED_SECRET]`.\nKey: {AWS}"
    assert find_secrets(text) == [(3, "Redacted value copied into the docs"), (4, "AWS access key ID")]
    assert find_secrets("# Clean README\n") == []
