"""The memory folder: safe writes, the supersede rule, sensitive withholding, git history, init and seed."""

from __future__ import annotations

import fcntl
import hashlib
import multiprocessing
import os
import re
import subprocess

import pytest

from smriti_memory import config, gitlog, store
from smriti_memory.store import SmritiError

FAKE_KEY = "ghp" + "_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"


@pytest.fixture
def memory(home):
    store.init()
    return home


def git(home, *args):
    return subprocess.run(["git", *args], cwd=home, capture_output=True, text=True, check=True).stdout


def texts(result):
    return [line.text for line in result.active_lines]


def put(home, text):
    (home / "profile.md").write_bytes(text.encode())


# --- the supersede rule ---------------------------------------------------------------------------------------


def test_changed_fact_needs_a_decision_then_replaces_the_old_one(memory):
    first = store.write_fact("Eats chicken", "Identity")
    assert (first.status, texts(first), first.committed) == ("written", ["Eats chicken"], True)
    before = (memory / "profile.md").read_bytes()

    asked = store.write_fact("Strict vegetarian", "Identity")
    assert (asked.status, texts(asked)) == ("needs_decision", ["Eats chicken"])
    assert "supersedes" in asked.warnings[0]
    assert (memory / "profile.md").read_bytes() == before

    old = asked.active_lines[0].id
    done = store.write_fact("Strict vegetarian", "Identity", supersedes=[old])
    assert (done.status, texts(done)) == ("written", ["Strict vegetarian"])
    assert done.profile_hash != first.profile_hash
    assert "Eats chicken" not in (memory / "profile.md").read_text()
    history = (memory / "history.md").read_text()
    assert re.search(
        rf"- Eats chicken <!-- id:{old} section:Identity since:\S+ until:\S+ by:{done.active_lines[0].id} -->", history
    )


def test_supersede_leaves_the_other_lines(memory):
    store.write_fact("One", "Goals")
    two = store.write_fact("Two", "Goals", keep_both=True)
    assert texts(two) == ["One", "Two"]
    done = store.write_fact("Uno", "Goals", supersedes=[two.active_lines[0].id])
    assert texts(done) == ["Two", "Uno"]


def test_empty_supersedes_is_not_a_decision(memory):
    store.write_fact("One", "Goals")
    assert store.write_fact("Two", "Goals", supersedes=[]).status == "needs_decision"


def test_unknown_id_saves_nothing(memory):
    store.write_fact("One", "Goals")
    before = (memory / "profile.md").read_bytes()
    with pytest.raises(SmritiError, match="not active in Goals"):
        store.write_fact("Two", "Goals", supersedes=["f000000"])
    assert (memory / "profile.md").read_bytes() == before


def test_repeating_a_fact_changes_nothing(memory):
    store.write_fact("Likes tea", "Identity")
    before = (memory / "profile.md").read_bytes()
    again = store.write_fact("  likes   TEA ", "Identity")
    assert (again.status, texts(again)) == ("unchanged", ["Likes tea"])
    assert (memory / "profile.md").read_bytes() == before


def test_repeating_a_fact_can_still_retire_others_and_add_the_tag(memory):
    store.write_fact("One", "Goals")
    both = store.write_fact("Two", "Goals", keep_both=True)
    one, two = both.active_lines
    done = store.write_fact("Two", "Goals", supersedes=[one.id, two.id], sensitive=True, include_sensitive=True)
    assert [(line.id, line.text, line.sensitive) for line in done.active_lines] == [(two.id, "Two", True)]
    untagged = store.write_fact("Two", "Goals", sensitive=False)
    assert untagged.status == "unchanged" and untagged.active_lines[0].sensitive


def test_spelling_can_be_corrected(memory):
    old = store.write_fact("Uses an iphone", "Identity").active_lines[0].id
    assert texts(store.write_fact("Uses an iPhone", "Identity", supersedes=[old])) == ["Uses an iPhone"]


def test_two_lines_with_one_id_are_both_retired_and_both_kept_in_history(memory):
    put(memory, "## Goals\n- A <!-- id:f111111 -->\n- B <!-- id:f111111 -->\n")
    assert texts(store.write_fact("C", "Goals", supersedes=["f111111"])) == ["C"]
    history = (memory / "history.md").read_text()
    assert "- A <!--" in history and "- B <!--" in history


def test_a_write_that_would_make_the_profile_unreadable_is_refused(memory, monkeypatch):
    old = store.write_fact("One", "Goals").active_lines[0].id
    before = [(memory / name).read_bytes() for name in ("profile.md", "history.md")]
    monkeypatch.setattr(config, "MAX_PROFILE_BYTES", len(before[0]) + 50)
    with pytest.raises(SmritiError, match="Nothing saved"):
        store.write_fact("x" * 100, "Goals", supersedes=[old])
    assert [(memory / name).read_bytes() for name in ("profile.md", "history.md")] == before
    assert store.write_fact("Two", "Goals", supersedes=[old]).status == "written"


def test_hand_typed_line_can_be_superseded(memory):
    put(memory, "## Goals\n- Mine\n  more\n\n## Notes\nx")
    asked = store.write_fact("New", "Goals")
    assert texts(asked) == ["Mine\n  more"]
    store.write_fact("New", "Goals", supersedes=[asked.active_lines[0].id])
    assert re.search(r"- Mine\n  more <!-- id:h\w{8} ", (memory / "history.md").read_text())


# --- notes ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "notes",
    ["## Notes\n## Goals\n- mine\n", "## Notes\r\n\r\nodd   spacing\t\r\nend", "## Notes\n\n\n<!-- id:f1 -->\n\n"],
)
def test_notes_bytes_survive_every_kind_of_write(memory, notes):
    put(memory, "# P\n\n## Goals\n- old\n\n" + notes)
    old = store.write_fact("x", "Goals").active_lines[0].id
    store.write_fact("new", "Goals", supersedes=[old])
    store.write_fact("first", "Identity")
    data = (memory / "profile.md").read_bytes()
    start = data.lower().index(b"## notes")
    assert hashlib.sha256(data[start:]).digest() == hashlib.sha256(notes.encode()).digest()


# --- bad input -----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text", ["", "  ", "-", "two\nlines", "a\r## Goals", "bell\x07", "a\u2028b", "x <!-- id:f1 -->", "x -->", "a" * 501]
)
def test_malformed_text_is_refused(memory, text):
    before = (memory / "profile.md").read_bytes()
    with pytest.raises(SmritiError, match="Nothing saved"):
        store.write_fact(text, "Goals")
    assert (memory / "profile.md").read_bytes() == before


def test_longest_fact_and_leading_bullet_are_accepted(memory):
    assert texts(store.write_fact("a" * 500, "Goals")) == ["a" * 500]
    assert texts(store.write_fact("- tea", "Identity")) == ["tea"]


def test_unknown_section_and_too_many_ids(memory):
    with pytest.raises(SmritiError, match="Unknown section"):
        store.write_fact("x", "Notes")
    with pytest.raises(SmritiError, match="Unknown section"):
        store.read_profile("Diary")
    with pytest.raises(SmritiError, match="at most 20"):
        store.write_fact("x", "Goals", supersedes=[str(n) for n in range(21)])


def test_file_that_is_not_utf8_is_left_alone(memory):
    (memory / "profile.md").write_bytes(b"## Goals\n- caf\xe9\n")
    with pytest.raises(SmritiError, match="UTF-8"):
        store.write_fact("x", "Goals", keep_both=True)
    assert (memory / "profile.md").read_bytes() == b"## Goals\n- caf\xe9\n"


# --- privacy -------------------------------------------------------------------------------------------------


def everything_on_disk(home):
    """All files plus every git object, so a value hidden in history is found too."""
    files = b"".join(p.read_bytes() for p in home.rglob("*") if p.is_file())
    return (
        files
        + subprocess.run(
            ["git", "cat-file", "--batch-all-objects", "--batch"], cwd=home, capture_output=True, check=True
        ).stdout
    )


def test_secret_is_never_stored(memory):
    with pytest.raises(SmritiError, match="github-token") as error:
        store.write_fact(f"My key is {FAKE_KEY}", "Goals")
    assert FAKE_KEY not in str(error.value)
    assert FAKE_KEY.encode() not in everything_on_disk(memory)


def test_secret_typed_into_notes_stays_out_of_git_and_replies(memory):
    put(memory, f"## Goals\n\n## Notes\nmine\nkey {FAKE_KEY}\n")
    done = store.write_fact("Ship", "Goals")
    assert (done.status, done.committed) == ("written", False)
    assert any("line 6" in w and "github-token" in w for w in done.warnings)
    assert FAKE_KEY not in repr(done) + repr(store.read_profile("Notes", include_sensitive=True))
    assert "key [secret removed: github-token]" in store.read_profile("Notes").content
    assert b"- Ship" in (memory / "profile.md").read_bytes()
    assert git(memory, "log", "--format=%s").split("\n")[0] == "Set up memory"


def test_private_key_pasted_over_several_lines_is_hidden_in_a_section(memory):
    body = "b3BlbnNzaC1rZXktdjEAAAAA"
    put(memory, "## Goals\n- a\n-----BEGIN " + f"RSA PRIVATE KEY-----\n{body}\n-----END RSA PRIVATE KEY-----\n- b\n")
    assert body not in repr(store.read_profile()) + repr(store.write_fact("c", "Goals"))


def test_secret_typed_by_hand_is_not_copied_to_history(memory):
    put(memory, f"## Goals\n- key {FAKE_KEY}\n")
    old = store.write_fact("x", "Goals").active_lines[0]
    assert old.text == "key [secret removed: github-token]"
    done = store.write_fact("No key", "Goals", supersedes=[old.id])
    assert done.committed
    assert FAKE_KEY.encode() not in everything_on_disk(memory)


@pytest.mark.parametrize("key", ["id", "since"])
def test_secret_in_the_metadata_is_hidden_too(memory, key):
    put(memory, f"## Goals\n- a <!-- {key}:{FAKE_KEY} -->\n")
    asked = store.write_fact("b", "Goals")
    store.write_fact("b", "Goals", supersedes=[asked.active_lines[0].id])
    assert FAKE_KEY not in repr(asked) + (memory / "history.md").read_text()


def test_sensitive_facts_are_withheld_unless_asked_for(memory):
    store.write_fact("Has a hidden plan", "Goals", sensitive=True)
    shown = store.write_fact("Open plan", "Goals", keep_both=True)
    assert [line.sensitive for line in shown.active_lines] == [True, False]
    assert "hidden" not in repr(shown)

    hidden, full = store.read_profile(), store.read_profile(include_sensitive=True)
    assert ("hidden" in hidden.content, hidden.sensitive_withheld) == (False, 1)
    assert ("hidden" in full.content, full.sensitive_withheld) == (True, 0)
    assert hidden.profile_hash == full.profile_hash
    assert hidden.tokens_estimate == full.tokens_estimate


def test_contact_details_are_tagged_or_detected(memory):
    store.write_fact("Mail someone@example.com", "Identity")
    assert " sensitive -->" in (memory / "profile.md").read_text()
    put(memory, "## Identity\n- Call 415-555-0100\n\n## Notes\nopen\nCall 415-555-0100\nshh <!-- sensitive -->\n")
    assert store.read_profile().sensitive_withheld == 1
    notes = store.read_profile("Notes")
    assert (notes.content, notes.sensitive_withheld, notes.has_notes) == ("open", 2, True)
    assert "415-555-0100" in store.read_profile("Notes", include_sensitive=True).content


def test_sensitive_tag_follows_the_fact_into_history(memory):
    old = store.write_fact("Private", "Goals", sensitive=True).active_lines[0].id
    store.write_fact("New", "Goals", supersedes=[old])
    assert re.search(r"- Private <!-- .* sensitive by:\w+ -->", (memory / "history.md").read_text())


# --- read and list ------------------------------------------------------------------------------------------


def test_read_returns_clean_markdown_and_path(memory):
    store.write_fact("Ship", "Goals")
    goals = store.read_profile("Goals")
    assert goals.content == "## Goals\n- Ship\n"
    assert goals.path == str(memory / "profile.md")
    everything = store.read_profile()
    assert re.findall("## (.*)", everything.content) == list(config.SECTIONS)
    assert everything.has_notes is False


def test_over_budget_warns_but_saves(memory):
    put(memory, "## Goals\n" + "".join(f"- fact {n} {'x' * 400}\n" for n in range(16)))
    done = store.write_fact("One more", "Goals", keep_both=True)
    assert (done.status, done.over_budget) == ("written", True)
    assert any("1500" in w for w in done.warnings)


def test_list_gives_paths_hashes_and_tokens(memory):
    (memory / "extra.md").write_text("12345")
    (memory / "link.md").symlink_to("/etc/hosts")
    files = {f.path: f for f in store.list_files().files}
    assert set(files) == {str(memory / name) for name in ("extra.md", "history.md", "profile.md")}
    extra = files[str(memory / "extra.md")]
    assert (extra.file_hash, extra.tokens_estimate) == (hashlib.sha256(b"12345").hexdigest(), 2)
    assert files[str(memory / "profile.md")].profile_hash == store.read_profile().profile_hash


@pytest.mark.parametrize(
    "call",
    [store.read_profile, store.list_files, lambda: store.write_fact("x", "Goals")],
    ids=["read", "list", "write"],
)
def test_missing_folder_names_the_init_command(call, home):
    with pytest.raises(SmritiError, match="smriti init"):
        call()
    assert not home.exists()


# --- safe writes --------------------------------------------------------------------------------------------


def test_failed_replace_leaves_the_old_file_whole(memory, monkeypatch):
    store.write_fact("One", "Goals")
    before = (memory / "profile.md").read_bytes()

    def fail(*_):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(SmritiError, match="No space left"):
        store.write_fact("Two", "Goals", keep_both=True)
    assert (memory / "profile.md").read_bytes() == before
    assert not list(memory.glob("*.tmp")) + list(memory.glob(".*.tmp"))


def test_crash_between_history_and_profile_does_not_repeat_history(memory, monkeypatch):
    old = store.write_fact("One", "Goals").active_lines[0].id
    real = os.replace

    def fail_on_profile(source, target):
        if str(target).endswith("profile.md"):
            raise OSError(5, "Input/output error")
        real(source, target)

    monkeypatch.setattr(os, "replace", fail_on_profile)
    with pytest.raises(SmritiError):
        store.write_fact("Two", "Goals", supersedes=[old])
    monkeypatch.setattr(os, "replace", real)
    assert "- One" in (memory / "profile.md").read_text()
    new = store.write_fact("Two", "Goals", supersedes=[old]).active_lines[0].id
    history = (memory / "history.md").read_text()
    assert history.count("- One ") == 1
    assert re.findall(r" by:(\S+)", history) == [new]


def _write_five(worker):
    config.LOCK_TIMEOUT_S = 60  # 40 commits share one lock, and test machines can be slow
    for n in range(5):
        store.write_fact(f"worker {worker} fact {n}", "Goals", keep_both=True)


def test_parallel_writers_lose_nothing(memory):
    with multiprocessing.get_context("spawn").Pool(8) as pool:
        pool.map(_write_five, range(8), chunksize=1)
    lines = store.write_fact("worker 0 fact 0", "Goals").active_lines
    assert {line.text for line in lines} == {f"worker {w} fact {n}" for w in range(8) for n in range(5)}
    assert len({line.id for line in lines}) == len(lines) == 40
    assert git(memory, "status", "--porcelain") == ""


def test_held_lock_gives_a_busy_error(memory, monkeypatch):
    monkeypatch.setattr(config, "LOCK_TIMEOUT_S", 0.1)
    with open(memory / ".lock") as other:
        fcntl.flock(other, fcntl.LOCK_EX)
        with pytest.raises(SmritiError, match="busy"):
            store.write_fact("x", "Goals")
    assert store.write_fact("x", "Goals").status == "written"


def edit_during_write(monkeypatch, memory, times):
    """Simulate an editor that saves between our read and our replace, `times` times."""
    real, done = gitlog.commit, []

    def commit(folder, names, message):
        real(folder, names, message)
        if message == "Edits made by hand" and len(done) < times:
            done.append(1)
            with (memory / "profile.md").open("a") as file:
                file.write(f"typed {len(done)}\n")

    monkeypatch.setattr(gitlog, "commit", commit)


def test_edit_arriving_mid_write_is_kept(memory, monkeypatch):
    edit_during_write(monkeypatch, memory, times=2)
    assert store.write_fact("Ship", "Goals").status == "written"
    text = (memory / "profile.md").read_text()
    assert "- Ship" in text and text.endswith("typed 1\ntyped 2\n")


def test_endless_edits_abort_without_touching_history(memory, monkeypatch):
    old = store.write_fact("One", "Goals").active_lines[0].id
    history = (memory / "history.md").read_bytes()
    edit_during_write(monkeypatch, memory, times=99)
    with pytest.raises(SmritiError, match="keeps changing"):
        store.write_fact("Two", "Goals", supersedes=[old])
    assert (memory / "history.md").read_bytes() == history
    assert "Two" not in (memory / "profile.md").read_text()


# --- git ----------------------------------------------------------------------------------------------------


def test_hand_edits_get_their_own_commit_and_messages_hold_no_text(memory):
    (memory / "profile.md").write_text((memory / "profile.md").read_text() + "typed by hand\n")
    done = store.write_fact("Quiet words", "Goals")
    log = git(memory, "log", "--format=%s").splitlines()
    assert log == [f"Goals: add {done.active_lines[0].id}", "Edits made by hand", "Set up memory"]
    assert git(memory, "remote") == ""


def test_git_failure_keeps_the_fact_and_warns(memory, monkeypatch):
    monkeypatch.setenv("PATH", "/nonexistent")
    done = store.write_fact("Ship", "Goals")
    assert (done.status, done.committed) == ("written", False)
    assert "not added to the local git history" in done.warnings[0]
    assert "- Ship" in (memory / "profile.md").read_text()


def test_owner_git_setup_does_not_interfere(memory, monkeypatch, tmp_path):
    hook = memory / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "elsewhere"))
    assert store.write_fact("Ship", "Goals").committed


def test_deleted_git_folder_never_falls_back_to_a_parent_repo(home, tmp_path):
    store.init()
    (home / ".git").rename(home / "gone")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    assert store.write_fact("Ship", "Goals").committed is False


# --- init and seed ------------------------------------------------------------------------------------------


def test_init_creates_private_files_and_is_repeatable(home):
    path, warnings = store.init()
    assert (path, warnings) == (home, [])
    assert home.stat().st_mode & 0o777 == 0o700
    names = ["profile.md", "history.md", ".gitignore", ".lock"]
    assert {(home / name).stat().st_mode & 0o777 for name in names} == {0o600}
    assert (home / "profile.md").read_text() == config.PROFILE_TEMPLATE

    store.write_fact("Mine", "Goals")
    before = (home / "profile.md").read_bytes()
    home.chmod(0o755)
    store.init()
    assert (home / "profile.md").read_bytes() == before
    assert home.stat().st_mode & 0o777 == 0o700
    assert (home / "profile.md").stat().st_mode & 0o777 == 0o600


def test_init_refuses_a_folder_inside_another_repo(home, tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    with pytest.raises(SmritiError, match="inside the git repository"):
        store.init()
    assert not home.exists()


def test_init_refuses_a_folder_used_for_something_else(home):
    home.mkdir()
    (home / "main.py").write_text("x")
    with pytest.raises(SmritiError, match="other files"):
        store.init()
    assert os.listdir(home) == ["main.py"]


def test_symlinked_profile_is_refused(memory, tmp_path):
    target = tmp_path / "real.md"
    (memory / "profile.md").rename(target)
    (memory / "profile.md").symlink_to(target)
    for call in (store.init, store.read_profile, lambda: store.write_fact("x", "Goals")):
        with pytest.raises(SmritiError, match="symlink"):
            call()


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write anywhere")
def test_init_names_an_unwritable_folder(home, monkeypatch, tmp_path):
    locked = tmp_path / "locked"
    locked.mkdir(mode=0o500)
    monkeypatch.setenv("SMRITI_HOME", str(locked / "memory"))
    with pytest.raises(SmritiError, match=re.escape(str(locked / "memory"))):
        store.init()


DRAFT = """# Draft

## Identity
- Example person
- Example private fact <!-- sensitive -->

## Goals
* Ship the example
"""


def test_seed_fills_an_empty_profile_once(home):
    result = store.seed(DRAFT)
    assert result.saved and result.facts["Identity"] == 2 and result.facts["Goals"] == 1
    read = store.read_profile()
    assert "- Example person\n" in read.content and read.sensitive_withheld == 1
    assert (home / "profile.md").read_text().endswith(f"## Notes\n{config.NOTES_HINT}\n")
    assert " src:seed" in (home / "profile.md").read_text()

    before = (home / "profile.md").read_bytes()
    with pytest.raises(SmritiError, match="already has facts"):
        store.seed(DRAFT)
    assert (home / "profile.md").read_bytes() == before


def test_seed_keeps_existing_notes(memory):
    put(memory, "# P\n\n## Notes\nkeep me")
    store.seed(DRAFT)
    assert (memory / "profile.md").read_text().endswith("## Notes\nkeep me")


def test_dry_run_creates_nothing(home):
    result = store.seed(DRAFT, dry_run=True)
    assert not result.saved and result.tokens_estimate > 0
    assert not home.exists()


@pytest.mark.parametrize(
    ("draft", "problem"),
    [
        ("", "no facts"),
        ("## Goals\n- a\n## Diary\n- b", "line 3: only these headings"),
        ("## Goals\n- a\n## Notes\nb", "line 3: only these headings"),
        ("stray\n## Goals\n- a", "line 1: text before"),
        ("## Goals\nplain", "line 2: each fact must be a bullet"),
        ("## Goals\n- a\n  b", "line 2: A fact must be one line"),
        ("## Goals\n- a\n- A", "line 3: repeats"),
        ("## Goals\n- ask someone@example.com", "line 2: contains contact details"),
        (f"## Goals\n- a\n- key {FAKE_KEY}", "line 3 contains a secret"),
        ("## Goals\n" + "".join(f"- {n} {'x' * 480}\n" for n in range(13)), "over 1500"),
    ],
)
def test_bad_draft_saves_nothing_and_names_the_line(memory, draft, problem):
    before = (memory / "profile.md").read_bytes()
    with pytest.raises(SmritiError, match=problem) as error:
        store.seed(draft)
    assert FAKE_KEY not in str(error.value)
    assert (memory / "profile.md").read_bytes() == before


# --- gaps CodeRabbit found on the first pull request -----------------------------------------------------------


def test_notes_hide_a_whole_item_like_the_fact_sections_do(memory):
    put(
        memory,
        "## Notes\n- Plan <!-- sensitive: over > 100 -->\n  the detail\n\n  more detail\n- Open\n  open detail\n"
        "- Parent\n  Call 415-555-0100\n",
    )
    notes = store.read_profile("Notes")
    assert (notes.content, notes.sensitive_withheld) == ("- Open\n  open detail", 2)
    assert "more detail" in store.read_profile("Notes", include_sensitive=True).content


@pytest.mark.parametrize("name", ["..gitignore.ab_12cd3.tmp", ".profile.md.ab_12cd3.tmp", ".history.md.ab_12cd3.tmp"])
def test_a_first_run_after_a_killed_one_cleans_up_and_works(home, name):
    home.mkdir()
    (home / name).write_text("half")
    store.init()
    assert (home / "profile.md").is_file() and not (home / name).exists()


def test_a_hand_edit_that_lands_during_the_save_is_kept(memory, monkeypatch):
    old = store.write_fact("Eats chicken", "Identity").active_lines[0].id
    append, edits = store._append_history, []

    def edit_meanwhile(home, entries):
        append(home, entries)
        if not edits:
            edits.append(1)
            with (home / "profile.md").open("a") as file:
                file.write("typed by hand\n")

    monkeypatch.setattr(store, "_append_history", edit_meanwhile)
    done = store.write_fact("Strict vegetarian", "Identity", supersedes=[old])
    assert texts(done) == ["Strict vegetarian"]
    assert (memory / "profile.md").read_text().endswith("typed by hand\n")
    assert (memory / "history.md").read_text().count("- Eats chicken") == 1
    assert not list(memory.glob(".*.tmp"))


def test_a_failed_attempt_leaves_no_retirement_in_history(memory, monkeypatch):
    old = store.write_fact("Eats chicken", "Identity").active_lines[0].id
    append = store._append_history

    def same_edit_by_hand(home, entries):
        append(home, entries)
        path = home / "profile.md"
        path.write_text(path.read_text().replace("Eats chicken", "Strict vegetarian"))

    monkeypatch.setattr(store, "_append_history", same_edit_by_hand)
    done = store.write_fact("Strict vegetarian", "Identity", supersedes=[old])
    assert (done.status, texts(done)) == ("unchanged", ["Strict vegetarian"])
    assert "Eats chicken" not in (memory / "history.md").read_text()
