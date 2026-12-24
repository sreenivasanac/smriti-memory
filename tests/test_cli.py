from __future__ import annotations

import io
import sys

from smriti_memory.cli import main

DRAFT = "## Goals\n- Ship the example\n"


def test_init_then_seed(home, tmp_path, capsys):
    draft = tmp_path / "draft.md"
    draft.write_text(DRAFT)
    assert main(["init"]) == 0
    assert str(home / "profile.md") in capsys.readouterr().out
    assert main(["seed", str(draft), "--dry-run"]) == 0
    assert "nothing saved" in capsys.readouterr().out
    assert main(["seed", str(draft)]) == 0
    out = capsys.readouterr().out
    assert "Goals: 1" in out and "Ship the example" not in out
    assert "- Ship the example" in (home / "profile.md").read_text()


def test_seed_reads_standard_input(home, monkeypatch):
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(DRAFT.encode())))
    assert main(["seed", "-"]) == 0
    assert "- Ship the example" in (home / "profile.md").read_text()


def test_seed_accepts_a_byte_order_mark(home, tmp_path):
    draft = tmp_path / "draft.md"
    draft.write_bytes(b"\xef\xbb\xbf" + DRAFT.encode())
    assert main(["seed", str(draft)]) == 0


def test_errors_exit_1_on_stderr(tmp_path, capsys):
    bad = tmp_path / "bad.md"
    bad.write_bytes(b"\xff\xfe")
    assert main(["seed", str(bad)]) == 1
    assert main(["seed", str(tmp_path / "missing.md")]) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and "not valid UTF-8" in captured.err and "Cannot read" in captured.err
