from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    """Point both the memory folder and HOME at a temp folder, so no test can reach real memory."""
    monkeypatch.setenv("HOME", str(tmp_path / "user"))
    monkeypatch.setenv("SMRITI_HOME", str(tmp_path / "memory"))
    return tmp_path / "memory"
