"""This repo is public: no tracked file may carry a home path, an email address, a secret or a memory file."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from smriti_memory import privacy

ROOT = Path(__file__).parent.parent
HOME_PATH = re.compile(r"/(?:Users|home)/[A-Za-z][\w.-]*")
EMAIL = re.compile(r"[\w.+-]+@((?:[\w-]+\.)+[A-Za-z]{2,})")
ALLOWED_EMAILS = {"git@github.com"}


def has_personal_email(line: str) -> bool:
    return any(m[1] != "example.com" and m[0] not in ALLOWED_EMAILS for m in EMAIL.finditer(line))


def test_only_the_reserved_domain_is_exempt():
    assert not has_personal_email("a@example.com, git@github.com")
    assert has_personal_email("a@" + "example.com.org")


def test_no_personal_data_in_tracked_files():
    listed = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, text=True, check=False)
    if listed.returncode:
        pytest.skip("not a git checkout")
    problems = []
    for name in filter(None, listed.stdout.split("\0")):
        if Path(name).name in ("profile.md", "history.md"):
            problems.append(f"{name}: memory file")
        if not (ROOT / name).is_file():
            continue
        text = (ROOT / name).read_text("utf-8")
        for number, line in enumerate(text.split("\n"), 1):
            if HOME_PATH.search(line) or has_personal_email(line):
                problems.append(f"{name}:{number}: home path or email")
        for found in privacy.find_secrets(text):
            if not (name.startswith("tests/") and found.rule == "card-number"):  # published test card numbers
                problems.append(f"{name}:{found.line}: {found.rule}")
    assert not problems, "\n".join(problems)
