"""Secret and contact-detail rules. Fake keys are assembled at run time so no scanner mistakes this file for a leak."""

from __future__ import annotations

import time

import pytest
from hypothesis import given
from hypothesis import strategies as st

from smriti_memory import privacy

AN = "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8s9T0"  # 40 letters and digits

SECRETS = {
    "sk-key": ["sk-" + "ant-api03-" + AN, "sk-" + "proj-" + AN, "sk-" + AN],
    "xai-key": ["xai" + "-" + AN],
    "github-token": ["ghp" + "_" + AN[:36], "gho" + "_" + AN[:36], "github" + "_pat_" + AN],
    "gitlab-token": ["glpat" + "-" + AN[:20]],
    "aws-key": ["AKIA" + "ABCDEFGH12345678"],
    "google-key": ["AIza" + AN[:35]],
    "slack-token": ["xoxb" + "-123456789012-" + AN[:24]],
    "stripe-key": ["sk" + "_live_" + AN[:24], "rk" + "_test_" + AN[:24]],
    "huggingface-token": ["hf" + "_" + AN[:34]],
    "npm-token": ["npm" + "_" + AN[:36]],
    "jwt": ["eyJ" + AN[:20] + "." + "eyJ" + AN[:20] + "." + AN[:20]],
    "private-key": ["-----BEGIN " + "OPENSSH PRIVATE KEY-----\nabc\ndef\n-----END OPENSSH PRIVATE KEY-----"],
    "assigned-secret": [
        "pass" + "word: hunter2hunter2",
        "OPENAI_API" + "_KEY=abcd1234efgh",
        "to" + 'ken = "abcd1234efgh"',
    ],
    "card-number": [
        "4111 1111 1111 1111",
        "4111-1111-1111-1111",
        "4111111111111111",
        "12 4111 1111 1111 1111",
        "378282246310005",
        "5555 5555 5555 4444",
        "6011111111111117",
        "pan+378282246310005",  # a "+" that does not start a phone number
        "+4111 1111 1111 1111",
        "+378282246310005",
        "+30569309025904",
    ],
}


@pytest.mark.parametrize(("rule", "value"), [(rule, v) for rule, values in SECRETS.items() for v in values])
def test_secret_is_found_and_removed(rule, value):
    text = f"first line\nbefore {value} after"
    found = privacy.find_secrets(text)
    assert [(s.rule, s.line) for s in found] == [(rule, 2)]
    clean = privacy.redact(text)
    assert f"[secret removed: {rule}]" in clean
    assert clean.startswith("first line\nbefore ") and clean.endswith(" after")
    assert privacy.find_secrets(clean) == []
    assert clean.count("\n") == text.count("\n")  # line numbers must still match the file


@pytest.mark.parametrize(
    "text",
    [
        "Learning sk-learn and task-management",
        "Post 1871234567890123456 on X",
        "Post 2003456789012345678 on X",
        "4111 1111 1111 1112",  # fails Luhn
        "9111111111111111",  # no card network starts with 9
        "Budget 1,500 tokens: keep it short",
        "password: use a manager",
        "Secret: he likes tea",
        "Released 2026-12-23, version 2.14.4",
        "- Fact <!-- id:f411111 since:2026-12-23 src:agent -->",
        "Call +49 1512 3456787",  # a phone number that passes the card checksum
    ],
)
def test_ordinary_text_is_not_a_secret(text):
    assert privacy.find_secrets(text) == []
    assert privacy.redact(text) == text


@pytest.mark.parametrize(
    "text",
    [
        "Write to someone@example.com",
        "Call 415-555-0100.",
        "Call (415) 555-0100",
        "Call 415.555.0100",
        "Call +1 415 555 0100",
        "Call 1-415-555-0100",
        "Call 1.415.555.0100",
        "Call 1 (415) 555-0100",
        "Call +49 1512 3456787",  # passes the card checksum
        "Call +44 20 7946 0958",
        "Call +919876543210",
        "SSN 123-45-6789",
    ],
)
def test_contact_details_are_sensitive(text):
    assert privacy.has_contact_details(text)


@pytest.mark.parametrize(
    "text",
    [
        "Since 2026-12-23",
        "From 2026-12-23 to 2027-01-11",
        "mcp 2.4.1, pydantic 2.14.4, build 10.15.7.1234",
        "At most 1,500 tokens or 1,500,000 bytes",
        "Post 1871234567890123456",
        "Clone git@github.com:owner/repo",
        "Install pkg@1.2.3 with C++ 20",
        "Works 9-5, 24/7, in 2026",
    ],
)
def test_ordinary_numbers_are_not_contact_details(text):
    assert not privacy.has_contact_details(text)


def test_long_runs_of_digit_groups_stay_fast():
    started = time.perf_counter()
    assert privacy.find_secrets("1 " * 100_000) == []
    assert time.perf_counter() - started < 5  # under 1 s; copying the rest of the run for each group took 10 s


@given(st.text())
def test_redaction_leaves_no_secret_and_keeps_lines(text):
    clean = privacy.redact(text)
    assert clean.count("\n") == text.count("\n")
    assert privacy.find_secrets(clean) == []


@given(st.text(alphabet="0123456789 -", max_size=60))
def test_redaction_of_digit_runs_leaves_no_card(text):
    assert privacy.find_secrets(privacy.redact(text)) == []
