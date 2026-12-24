"""The memory folder: setup, locking, atomic writes, and the read, write, list and seed operations."""

from __future__ import annotations

import fcntl
import hashlib
import os
import re
import secrets
import tempfile
import time
import unicodedata
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Literal

from . import config, gitlog, privacy, profile
from .config import HISTORY_FILE, NOTES, PROFILE_FILE, SECTIONS, TOKEN_BUDGET
from .profile import Fact

# Entries that may exist before the first init. Anything else means the folder is used for something else.
_OWN_ENTRIES = {config.LOCK_FILE, ".git", ".gitignore", ".obsidian", ".DS_Store", HISTORY_FILE}
# A temporary file of _atomic_write, left behind by a write that was killed.
_LEFTOVER = re.compile(rf"\.(?:{'|'.join(map(re.escape, ('.gitignore', PROFILE_FILE, HISTORY_FILE)))})\.\w+\.tmp")
_WITHHELD = "[sensitive: withheld]"


class SmritiError(Exception):
    """A failure with a message that is safe to show: it never quotes memory text."""


@dataclass
class ReadResult:
    content: str
    profile_hash: str
    path: str
    tokens_estimate: int  # of the whole profile, sensitive facts included
    sensitive_withheld: int
    has_notes: bool
    warnings: list[str]


@dataclass
class ActiveLine:
    id: str
    text: str
    since: str
    sensitive: bool


@dataclass
class WriteResult:
    status: Literal["written", "unchanged", "needs_decision"]
    active_lines: list[ActiveLine]
    profile_hash: str
    path: str
    tokens_estimate: int
    over_budget: bool
    committed: bool
    warnings: list[str]


@dataclass
class MemoryFile:
    path: str
    file_hash: str
    tokens_estimate: int
    modified: str
    profile_hash: str | None = None


@dataclass
class ListResult:
    files: list[MemoryFile]


@dataclass
class SeedResult:
    facts: dict[str, int]  # count per section
    tokens_estimate: int
    path: str
    saved: bool
    warnings: list[str]


@dataclass
class _Change:
    """What an operation wants to do to the profile text it was shown."""

    text: str
    message: str  # git commit message: ids and section names only
    retired: list[str] = field(default_factory=list)  # history.md entries


# --- files -----------------------------------------------------------------------------------------------------


@contextmanager
def _os_errors(home: Path) -> Iterator[None]:
    try:
        yield
    except OSError as error:
        raise SmritiError(f"Cannot use the memory folder {home}: {error.strerror or 'input/output error'}") from error


def _atomic_write(path: Path, data: bytes, expected: bytes | None = None) -> bool:
    """Replace the file in one step, so a reader or a crash sees either the old file or the new one.

    With `expected`, the file is left alone and False returned when it no longer holds those bytes. Editors ignore the
    lock, so that is checked last, once the slow part (writing and syncing the new file) is done.
    """
    handle, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")  # mode 600
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        if expected is not None and path.read_bytes() != expected:
            Path(temp).unlink()
            return False
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise
    folder = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(folder)
    finally:
        os.close(folder)
    return True


@contextmanager
def _locked(home: Path) -> Iterator[None]:
    """One writer at a time, across processes and threads.

    The lock is on its own file: an atomic replace swaps profile.md itself, so a lock on that would not hold.
    """
    handle = os.open(home / config.LOCK_FILE, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        deadline = time.monotonic() + config.LOCK_TIMEOUT_S
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise SmritiError(
                        "Memory is busy: another write holds the lock. Nothing saved; try again."
                    ) from None
                time.sleep(0.02)
        for entry in list(home.iterdir()):
            if _LEFTOVER.fullmatch(entry.name):  # no other writer is running now
                entry.unlink(missing_ok=True)
        yield
    finally:
        os.close(handle)  # also releases the lock


def _refuse_symlinks(home: Path) -> None:
    for name in (PROFILE_FILE, HISTORY_FILE):
        if (home / name).is_symlink():
            raise SmritiError(f"{home / name} is a symlink. Memory files must be real files in the memory folder.")


def _require_home() -> Path:
    home = config.data_home()
    with _os_errors(home):
        _refuse_symlinks(home)
        if not (home / PROFILE_FILE).is_file():
            raise SmritiError(
                f"No memory at {home} yet. Create it with: smriti init (from the code folder: uv run smriti init)"
            )
    return home


def _decode(data: bytes, path: Path) -> str:
    if len(data) > config.MAX_PROFILE_BYTES:
        raise SmritiError(f"{path} is larger than {config.MAX_PROFILE_BYTES} bytes. Shorten it in an editor.")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise SmritiError(f"{path} is not valid UTF-8. It was not changed; save it as UTF-8 and try again.") from None


# --- what a caller may see ------------------------------------------------------------------------------------


def _is_sensitive(fact: Fact) -> bool:
    return fact.sensitive or privacy.has_contact_details(fact.text)


def _visible_lines(text: str) -> list[str]:
    """The file with secrets replaced. Line numbers match the original, so facts can be looked up by position."""
    return profile.split_lines(privacy.redact(text))


def _render(parsed: profile.Profile, visible: list[str], sections: Sequence[str], include_sensitive: bool) -> str:
    blocks = []
    for name in sections:
        lines = [f"## {name}"]
        for fact in parsed.in_section(name):
            if include_sensitive or not _is_sensitive(fact):
                lines.append(profile.without_meta("".join(visible[fact.start : fact.end])))
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks) + "\n"


def _profile_tokens(text: str) -> int:
    return profile.estimate_tokens(_render(profile.parse(text), _visible_lines(text), SECTIONS, True))


def _active_lines(text: str, section: str, include_sensitive: bool) -> list[ActiveLine]:
    visible = _visible_lines(text)
    result = []
    for fact in profile.parse(text).in_section(section):
        sensitive = _is_sensitive(fact)
        shown = profile.fact_text("".join(visible[fact.start : fact.end]))
        result.append(
            ActiveLine(fact.id, _WITHHELD if sensitive and not include_sensitive else shown, fact.since, sensitive)
        )
    return result


def _secret_warnings(name: str, text: str) -> list[str]:
    return [
        f"{name} line {found.line} contains a secret ({found.rule}). Remove it in an editor."
        for found in privacy.find_secrets(text)
    ]


def _budget_warnings(tokens: int) -> list[str]:
    if tokens <= TOKEN_BUDGET:
        return []
    return [f"The profile is about {tokens} tokens, over its {TOKEN_BUDGET} target. Replace or shorten some facts."]


# --- commit ---------------------------------------------------------------------------------------------------


def _commit(home: Path, message: str) -> list[str]:
    """Commit the memory files and return warnings. A file holding a secret is not committed: git would keep it."""
    names = [name for name in (".gitignore", PROFILE_FILE, HISTORY_FILE) if (home / name).is_file()]
    problems = [
        warning
        for name in names
        for warning in _secret_warnings(name, (home / name).read_bytes().decode("utf-8", "replace"))
    ]
    if problems:
        return [*problems, "Not added to the local git history because of the secret above."]
    try:
        gitlog.commit(home, names, message)
    except gitlog.GitError as error:
        return [f"The files are saved, but not added to the local git history: {error}."]
    return []


# --- the one write path --------------------------------------------------------------------------------------


def _apply(home: Path, decide: Callable[[str], _Change | None]) -> tuple[str, bool, list[str]]:
    """Run `decide` on the current profile under the lock and save its change.

    Returns the profile text now on disk, whether it was committed, and warnings.
    Editors ignore the lock, so the file is compared again as it is replaced and `decide` re-runs if it moved.
    history.md is written first: a crash in between then repeats a fact there rather than losing it.
    """
    path = home / PROFILE_FILE
    with _os_errors(home), _locked(home):
        for _ in range(config.EDIT_RETRIES):
            before = path.read_bytes()
            change = decide(_decode(before, path))
            if change is None:
                return _decode(before, path), False, []
            _commit(home, "Edits made by hand")  # its warnings, if any, come up again in the commit below
            if path.read_bytes() != before:
                continue
            data = change.text.encode()
            if len(data) > config.MAX_PROFILE_BYTES:
                raise SmritiError(f"{path} would grow past {config.MAX_PROFILE_BYTES} bytes. Nothing saved.")
            history = _history_text(home)
            if change.retired:
                _append_history(home, change.retired)
            if _atomic_write(path, data, expected=before):
                break
            if change.retired:  # nothing was retired after all
                _atomic_write(home / HISTORY_FILE, history.encode("utf-8", "surrogateescape"))
        else:
            raise SmritiError("profile.md keeps changing in another program. Nothing saved; try again.")
        warnings = _commit(home, change.message)
        return change.text, not warnings, warnings


def _history_text(home: Path) -> str:
    path = home / HISTORY_FILE
    return path.read_bytes().decode("utf-8", "surrogateescape") if path.is_file() else config.HISTORY_TEMPLATE


def _append_history(home: Path, entries: list[str]) -> None:
    text = _history_text(home)
    if text and not text.endswith("\n"):
        text += "\n"
    for entry in entries:
        # Up to "by:" an entry says which fact was retired and when. After a crash and a retry it is already there,
        # naming a replacement that was never saved, so it is updated in place.
        retired = re.escape(entry.rpartition(" by:")[0]) + r" by:[\w-]+ -->"
        text, found = re.subn(retired, lambda _, entry=entry: entry, text)
        if not found:
            text += entry + "\n"
    _atomic_write(home / HISTORY_FILE, text.encode("utf-8", "surrogateescape"))


def _history_entry(fact: Fact, visible: list[str], replaced_by: str) -> str:
    """The retired text with its metadata. A secret typed in by hand is not carried over."""
    raw = profile.without_meta("".join(visible[fact.start : fact.end])).strip()
    tag = " sensitive" if _is_sensitive(fact) else ""
    section = fact.section.replace(" ", "-")
    return (
        f"{raw} <!-- id:{fact.id} section:{section} since:{fact.since} until:{date.today()}{tag} by:{replaced_by} -->"
    )


# --- operations ----------------------------------------------------------------------------------------------


def read_profile(section: str | None = None, include_sensitive: bool = False) -> ReadResult:
    """Read all five sections, one of them, or Notes. Sensitive lines are left out unless asked for."""
    if section is not None and section not in (*SECTIONS, NOTES):
        raise SmritiError(f"Unknown section. Use one of: {', '.join((*SECTIONS, NOTES))}.")
    home = _require_home()
    path = home / PROFILE_FILE
    with _os_errors(home):
        text = _decode(path.read_bytes(), path)
    parsed = profile.parse(text)
    visible = _visible_lines(text)
    notes = visible[parsed.notes + 1 :]

    if section == NOTES:
        # An item is a line and the indented lines below it, as in the fact sections; one match hides all of it.
        items: list[list[int]] = []
        for index, line in enumerate(notes):
            if line.strip() and not (line[0] in " \t" and items):
                items.append([])
            if line.strip():
                items[-1].append(index)
        joined = ["".join(notes[index] for index in item) for item in items]
        private = [profile.has_sensitive_tag(text) or privacy.has_contact_details(text) for text in joined]
        withheld = 0 if include_sensitive else sum(private)
        hidden_lines = {index for item, hide in zip(items, private, strict=True) if hide for index in item}
        shown = [line for index, line in enumerate(notes) if include_sensitive or index not in hidden_lines]
        content = "".join(shown).replace("\r\n", "\n").strip("\n")
    else:
        sections = [section] if section else SECTIONS
        content = _render(parsed, visible, sections, include_sensitive)
        hidden = [fact for name in sections for fact in parsed.in_section(name) if _is_sensitive(fact)]
        withheld = 0 if include_sensitive else len(hidden)

    tokens = _profile_tokens(text)
    return ReadResult(
        content=content,
        profile_hash=profile.profile_hash(text),
        path=str(path),
        tokens_estimate=tokens,
        sensitive_withheld=withheld,
        has_notes="".join(notes).strip() not in ("", config.NOTES_HINT),
        warnings=_secret_warnings(PROFILE_FILE, text) + _budget_warnings(tokens),
    )


def _clean_fact(text: str) -> str:
    """Check one fact and return it without its bullet. Errors name the rule, never the text."""
    text = text.strip()
    if any(unicodedata.category(char) in ("Cc", "Cs", "Zl", "Zp") for char in text):
        raise SmritiError("A fact must be one line without control characters. Nothing saved.")
    text = profile.without_bullet(text)
    if not text or len(text) > config.MAX_FACT_CHARS:
        raise SmritiError(f"A fact must have 1 to {config.MAX_FACT_CHARS} characters. Nothing saved.")
    if "<!--" in text or "-->" in text:
        raise SmritiError("A fact cannot contain an HTML comment. Nothing saved.")
    found = privacy.find_secrets(text)
    if found:
        raise SmritiError(f"Blocked: the text contains a secret ({found[0].rule}). Nothing saved.")
    return text


def _new_id(taken: str) -> str:
    while True:
        new = "f" + secrets.token_hex(3)
        if f"id:{new}" not in taken:
            return new


def _fact_line(text: str, fact_id: str, source: str, sensitive: bool) -> str:
    tag = " sensitive" if sensitive else ""
    return f"- {text} <!-- id:{fact_id} since:{date.today()} src:{source}{tag} -->"


def write_fact(
    text: str,
    section: str,
    supersedes: Sequence[str] | None = None,
    keep_both: bool = False,
    sensitive: bool = False,
    include_sensitive: bool = False,
) -> WriteResult:
    """Save one fact. If the section already has facts, the caller must say what happens to them."""
    if section not in SECTIONS:
        raise SmritiError(f"Unknown section. Use one of: {', '.join(SECTIONS)}. Nothing saved.")
    replaced = set(supersedes or ())
    if len(replaced) > config.MAX_SUPERSEDES:
        raise SmritiError(f"supersedes takes at most {config.MAX_SUPERSEDES} ids. Nothing saved.")
    fact = _clean_fact(text)
    sensitive = sensitive or privacy.has_contact_details(fact)
    home = _require_home()
    status: Literal["written", "unchanged", "needs_decision"] = "written"

    def decide(current: str) -> _Change | None:
        nonlocal status
        active = profile.parse(current).in_section(section)
        if replaced - {line.id for line in active}:
            raise SmritiError(f"supersedes names an id that is not active in {section}. Nothing saved.")
        # Superseding a line with a respelling of itself ("iphone" to "iPhone") is a correction, not a repeat.
        key = profile.match_key(fact)
        same = next(
            (a for a in active if a.text == fact or (a.id not in replaced and profile.match_key(a.text) == key)), None
        )
        retire = [line for line in active if line.id in replaced and line is not same]
        if same is None and active and not replaced and not keep_both:
            status = "needs_decision"
            return None
        add_tag = same is not None and sensitive and not same.sensitive
        if same is not None and not retire and not add_tag:
            status = "unchanged"
            return None

        status = "written"
        if same is not None:
            new_id, line = same.id, None
        else:
            new_id = _new_id(current + _history_text(home))
            line = _fact_line(fact, new_id, "agent", sensitive)
        visible = _visible_lines(current)
        # The tag goes first: it keeps every line in place, so the ranges in `retire` stay right.
        updated = profile.mark_sensitive(current, same) if same is not None and add_tag else current
        updated = profile.edit(updated, section, add=line, retire=retire)
        message = f"{section}: {'add' if line else 'keep'} {new_id}"
        if retire:
            message += f", supersede {' '.join(old.id for old in retire)}"
        return _Change(updated, message, [_history_entry(old, visible, new_id) for old in retire])

    current, committed, warnings = _apply(home, decide)
    if status == "needs_decision":
        warnings.append(
            f"Nothing saved: {section} already has facts. If the new fact changes or contradicts any of active_lines, "
            "call again with supersedes=[their ids]. Only if all of them stay true, call again with keep_both=true."
        )
    tokens = _profile_tokens(current)
    return WriteResult(
        status=status,
        active_lines=_active_lines(current, section, include_sensitive),
        profile_hash=profile.profile_hash(current),
        path=str(home / PROFILE_FILE),
        tokens_estimate=tokens,
        over_budget=tokens > TOKEN_BUDGET,
        committed=committed,
        warnings=warnings + _budget_warnings(tokens),
    )


def list_files() -> ListResult:
    """Every Markdown file in the memory folder, without its contents."""
    home = _require_home()
    files = []
    with _os_errors(home):
        for path in sorted(home.glob("*.md")):
            if path.is_symlink() or not path.is_file():
                continue
            data = path.read_bytes()
            entry = MemoryFile(
                path=str(path),
                file_hash=hashlib.sha256(data).hexdigest(),
                tokens_estimate=-(-len(data) // 4),
                modified=datetime.fromtimestamp(path.stat().st_mtime).astimezone().isoformat(timespec="seconds"),
            )
            if path.name == PROFILE_FILE:
                text = _decode(data, path)
                entry.profile_hash = profile.profile_hash(text)
                entry.tokens_estimate = _profile_tokens(text)
            files.append(entry)
    return ListResult(files)


def init() -> tuple[Path, list[str]]:
    """Create the folder, its files and its git history. Safe to repeat: an existing profile is never changed."""
    home = config.data_home()
    with _os_errors(home):
        _check_location(home)
        home.mkdir(mode=0o700, parents=True, exist_ok=True)
        home.chmod(0o700)
        with _locked(home):
            for name, content in (
                (".gitignore", config.GITIGNORE),
                (HISTORY_FILE, config.HISTORY_TEMPLATE),
                (PROFILE_FILE, config.PROFILE_TEMPLATE),
            ):
                if not (home / name).exists():
                    _atomic_write(home / name, content.encode())
                (home / name).chmod(0o600)
            try:
                if not (home / ".git").exists():
                    gitlog.init(home)
            except gitlog.GitError as error:
                return home, [f"The folder is ready, but without a local git history: {error}."]
            return home, _commit(home, "Set up memory")


def _check_location(home: Path) -> None:
    _refuse_symlinks(home)
    for parent in home.parents:
        if (parent / ".git").exists():
            raise SmritiError(f"{home} is inside the git repository {parent}. Memory must stay out of other repos.")
    if home.is_dir() and not (home / PROFILE_FILE).exists():
        if any(entry.name not in _OWN_ENTRIES and not _LEFTOVER.fullmatch(entry.name) for entry in home.iterdir()):
            raise SmritiError(f"{home} already holds other files. Choose an empty folder in {config.HOME_ENV}.")


def _check_draft(draft: str) -> list[Fact]:
    """Validate a whole draft, naming line numbers and rules but never the text."""
    problems = _secret_warnings("Draft", draft)
    for number, line in enumerate(profile.split_lines(draft), 1):
        title = profile.heading_of(line)
        if title is not None and title not in SECTIONS:
            problems.append(f"Draft line {number}: only these headings are allowed: {', '.join(SECTIONS)}.")
    parsed = profile.parse(draft)
    first = min(parsed.headings.values(), default=len(parsed.lines))
    for number, line in enumerate(parsed.lines[:first], 1):
        if line.strip() and not line.startswith("# "):
            problems.append(f"Draft line {number}: text before the first section.")
    seen: set[tuple[str, str]] = set()
    for fact in parsed.facts:
        where = f"Draft line {fact.start + 1}"
        if not parsed.lines[fact.start].startswith(("- ", "* ", "+ ")):
            problems.append(f"{where}: each fact must be a bullet.")
        try:
            if not privacy.find_secrets(fact.text):  # already reported above
                _clean_fact(fact.text)
        except SmritiError as error:
            problems.append(f"{where}: {error}")
        if privacy.has_contact_details(fact.text):
            problems.append(f"{where}: contains contact details (email, phone or SSN).")
        key = (fact.section, profile.match_key(fact.text))
        if key in seen:
            problems.append(f"{where}: repeats an earlier fact.")
        seen.add(key)
    if not parsed.facts and not problems:
        problems.append("The draft has no facts.")
    if problems:
        raise SmritiError("Nothing saved.\n" + "\n".join(problems))
    return parsed.facts


def seed(draft: str, dry_run: bool = False) -> SeedResult:
    """Fill an empty profile from a prepared draft: all of it or nothing."""
    facts = _check_draft(draft)
    home = config.data_home()
    with _os_errors(home):
        _check_location(home)
        exists = (home / PROFILE_FILE).is_file()
    warnings: list[str] = []
    if not dry_run and not exists:
        _, warnings = init()

    def decide(current: str) -> _Change:
        if profile.parse(current).facts:
            raise SmritiError("The profile already has facts, so it was not seeded. Use memory_write or an editor.")
        for fact in facts:
            line = _fact_line(fact.text, _new_id(current), "seed", fact.sensitive)
            current = profile.edit(current, fact.section, add=line)
        tokens = _profile_tokens(current)
        if tokens > TOKEN_BUDGET:
            raise SmritiError(f"The profile would be about {tokens} tokens, over {TOKEN_BUDGET}. Nothing saved.")
        return _Change(current, f"Seed {len(facts)} facts")

    if dry_run:
        with _os_errors(home):
            path = home / PROFILE_FILE
            now = _decode(path.read_bytes(), path) if exists else config.PROFILE_TEMPLATE
        text = decide(now).text
    else:
        text, _, more = _apply(home, decide)
        warnings += more
    return SeedResult(
        facts={name: sum(fact.section == name for fact in facts) for name in SECTIONS},
        tokens_estimate=_profile_tokens(text),
        path=str(home / PROFILE_FILE),
        saved=not dry_run,
        warnings=warnings,
    )
