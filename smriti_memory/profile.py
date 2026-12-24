"""Pure text logic for profile.md: find facts, add or remove whole lines, hash, estimate tokens.

A change only inserts or deletes whole fact lines. The rest of the file, `## Notes` above all, is never
re-rendered, so whatever a person typed stays byte for byte.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass

from .config import NOTES, SECTIONS

_HEADING = re.compile(r" {0,3}##[ \t]+(.+?)[ \t]*#*[ \t]*")
_BULLET = re.compile(r"^[-*+](?:\s+|$)")
# Our own metadata: a comment holding nothing but known keys. Values are short, so none can be a secret: a longer one
# stays part of the text, where redaction sees it.
_META = re.compile(r"[ \t]*<!--((?:\s+(?:(?:id|since|src):[\w-]{1,12}|sensitive))+)\s*-->", re.I)
# Any comment naming "sensitive" hides the fact: when an owner's tag is unusual, hiding is the safe reading.
_SENSITIVE = re.compile(r"\bsensitive\b", re.I)
_CANONICAL = {name.lower(): name for name in (*SECTIONS, NOTES)}


@dataclass(frozen=True)
class Fact:
    section: str
    id: str
    text: str
    since: str
    sensitive: bool
    start: int  # line range in the file, end excluded
    end: int


@dataclass(frozen=True)
class Profile:
    lines: list[str]  # with their line endings
    facts: list[Fact]
    headings: dict[str, int]  # line of the first heading of each canonical section
    notes: int  # line of `## Notes`, or the end of the file

    def in_section(self, section: str) -> list[Fact]:
        return [fact for fact in self.facts if fact.section == section]


def heading_of(line: str) -> str | None:
    """The title of a `## ` heading, in its canonical spelling when it is one of ours."""
    match = _HEADING.fullmatch(line.rstrip("\r\n"))
    return _CANONICAL.get(match[1].lower(), match[1]) if match else None


def split_lines(text: str) -> list[str]:
    """Split on LF only. str.splitlines also splits on characters that may occur inside a line."""
    return re.findall(r"[^\n]*\n|[^\n]+", text)


def has_sensitive_tag(text: str) -> bool:
    """True for a comment naming "sensitive". It runs to its "-->", so a ">" inside ("budget > 100") does not end it."""
    start = text.find("<!--")
    while start >= 0 and (end := text.find("-->", start + 4)) >= 0:
        if _SENSITIVE.search(text, start + 4, end):
            return True
        start = text.find("<!--", end + 3)
    return False


def without_meta(raw: str) -> str:
    return _META.sub("", raw).replace("\r\n", "\n").rstrip()


def without_bullet(text: str) -> str:
    return _BULLET.sub("", text, count=1)


def fact_text(raw: str) -> str:
    return without_bullet(without_meta(raw).strip()).strip()


def collapse(text: str) -> str:
    """The text with each run of whitespace as one space, for hashing."""
    return " ".join(text.split())


def match_key(text: str) -> str:
    """Equal for two texts that differ only in case and spacing."""
    return collapse(text).casefold()


def _make_fact(section: str, raw: str, start: int, end: int) -> Fact | None:
    text = fact_text(raw)
    if not text:
        return None
    meta = _META.search(raw)
    keys = dict(part.split(":", 1) for part in meta[1].split() if ":" in part) if meta else {}
    derived = "h" + hashlib.sha256(collapse(text).encode()).hexdigest()[:8]
    return Fact(
        section=section,
        id=keys.get("id", derived),
        text=text,
        since=keys.get("since", "unknown"),
        sensitive=has_sensitive_tag(raw),
        start=start,
        end=end,
    )


def parse(text: str) -> Profile:
    lines = split_lines(text)
    headings: dict[str, int] = {}
    ranges: list[tuple[str, int, int]] = []
    section = None  # the canonical section we are in; None inside any other text
    notes = len(lines)
    for index, line in enumerate(lines):
        title = heading_of(line)
        if title == NOTES:
            notes = index
            break
        if title is not None:
            section = title if title in SECTIONS else None
            if section:
                headings.setdefault(section, index)
                ranges.append((section, index, index))  # empty marker, so facts never join across a heading
        elif section and line.strip():
            if line[0] in " \t" and ranges[-1][2] > ranges[-1][1]:
                ranges[-1] = (section, ranges[-1][1], index + 1)
            else:
                ranges.append((section, index, index + 1))
    facts = [_make_fact(name, "".join(lines[start:end]), start, end) for name, start, end in ranges]
    return Profile(lines, [fact for fact in facts if fact], headings, notes)


def edit(text: str, section: str, add: str | None = None, retire: Sequence[Fact] = ()) -> str:
    """Remove the `retire` facts and add one line at the end of `section`, creating the section if needed."""
    profile = parse(text)
    newline = "\r\n" if profile.lines and profile.lines[0].endswith("\r\n") else "\n"
    gone = {index for fact in retire for index in range(fact.start, fact.end)}
    present = profile.in_section(section)
    if present:
        at = present[-1].end
    elif section in profile.headings:
        at = profile.headings[section] + 1
    else:
        at = profile.notes

    before = [line for index, line in enumerate(profile.lines[:at]) if index not in gone]
    after = [line for index, line in enumerate(profile.lines[at:], at) if index not in gone]
    if add is not None:
        if before and not before[-1].endswith("\n"):
            before[-1] += newline
        if section not in profile.headings:
            if before and before[-1].strip():
                before.append(newline)
            before.append(f"## {section}{newline}")
            if after:
                after.insert(0, newline)
        before.append(add + newline)
    return "".join(before + after)


def mark_sensitive(text: str, fact: Fact) -> str:
    """Add the sensitive tag to a fact. A hand-typed fact gets the tag alone, so its derived id is unchanged."""
    lines = split_lines(text)
    raw = "".join(lines[fact.start : fact.end])
    meta = _META.search(raw)
    if meta:
        raw = raw[: meta.end(1)] + " sensitive" + raw[meta.end(1) :]
    else:
        first = lines[fact.start].rstrip("\r\n")
        raw = first + " <!-- sensitive -->" + raw[len(first) :]
    return "".join([*lines[: fact.start], raw, *lines[fact.end :]])


def profile_hash(text: str) -> str:
    """SHA-256 of the section names, fact texts and sensitive tags. Ids, dates, spacing and Notes are left out."""
    profile = parse(text)
    content = [
        [name, [[collapse(fact.text), fact.sensitive] for fact in profile.in_section(name)]] for name in SECTIONS
    ]
    packed = json.dumps(content, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(packed.encode()).hexdigest()


def estimate_tokens(text: str) -> int:
    """UTF-8 bytes / 4, rounded up. An estimate: real tokenizers need a vocabulary download."""
    return -(-len(text.encode()) // 4)
