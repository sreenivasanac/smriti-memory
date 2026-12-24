"""Every path, name and limit in one place."""

from __future__ import annotations

import os
from pathlib import Path

HOME_ENV = "SMRITI_HOME"
DEFAULT_HOME = "~/.local/share/smriti-memory"

PROFILE_FILE = "profile.md"
HISTORY_FILE = "history.md"
LOCK_FILE = ".lock"

SECTIONS = ("Identity", "Goals", "Active AI Projects", "High-Level Interests", "Organizing Rules")
NOTES = "Notes"
NOTES_HINT = "Yours. Tools never change anything below this heading."

PROFILE_TEMPLATE = (
    "# Profile\n\n" + "".join(f"## {name}\n\n" for name in SECTIONS) + f"## {NOTES}\n{NOTES_HINT}\n"
)
HISTORY_TEMPLATE = "# History\n\nFacts that were replaced, oldest first.\n\n"
GITIGNORE = ".lock\n*.tmp\n.obsidian/\n.DS_Store\n"

TOKEN_BUDGET = 1500
MAX_FACT_CHARS = 500
MAX_SUPERSEDES = 20
MAX_PROFILE_BYTES = 1_000_000
LOCK_TIMEOUT_S = 10.0
GIT_TIMEOUT_S = 10.0
EDIT_RETRIES = 3

GIT_NAME = "smriti-memory"
GIT_EMAIL = "smriti-memory@localhost"


def data_home() -> Path:
    """The memory folder. Read on every call so tests and callers can change SMRITI_HOME."""
    return Path(os.environ.get(HOME_ENV) or DEFAULT_HOME).expanduser().resolve()
