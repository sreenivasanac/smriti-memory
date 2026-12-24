from __future__ import annotations

import os

import pytest


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    """Point both the memory folder and HOME at a temp folder, so no test can reach real memory.

    GIT_* variables go too: a run started from a git hook inherits them, and they would send git to that repository.
    """
    for name in [name for name in os.environ if name.startswith("GIT_")]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("HOME", str(tmp_path / "user"))
    monkeypatch.setenv("SMRITI_HOME", str(tmp_path / "memory"))
    return tmp_path / "memory"
