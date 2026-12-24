"""Line-level editing of profile.md: what counts as a fact, what a change may touch, what the hash covers."""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from smriti_memory import profile
from smriti_memory.config import PROFILE_TEMPLATE

SAMPLE = """---
tags: [me]
---
# Profile

## Identity
- Eats chicken <!-- id:f3a91c since:2026-01-02 src:agent -->
- Typed by hand
  with a second line

  and a third
- Private <!-- id:f77b20 since:2026-01-02 src:agent sensitive -->

## Reading list
- Not a fact

## Goals
Ship it

## Notes
## Goals
- Not a goal
"""


def facts(text, section):
    return [f.text for f in profile.parse(text).in_section(section)]


def test_facts_are_top_level_lines_of_canonical_sections_only():
    assert facts(SAMPLE, "Identity") == [
        "Eats chicken",
        "Typed by hand\n  with a second line\n\n  and a third",
        "Private",
    ]
    assert facts(SAMPLE, "Goals") == ["Ship it"]
    assert len(profile.parse(SAMPLE).facts) == 4


def test_only_a_leading_bullet_is_removed():
    assert facts("## Goals\nShip C++ code - soon\n* a - b\n", "Goals") == ["Ship C++ code - soon", "a - b"]


def test_metadata_is_read_and_hidden():
    first, hand, private = profile.parse(SAMPLE).in_section("Identity")
    assert (first.id, first.since, first.sensitive) == ("f3a91c", "2026-01-02", False)
    assert private.sensitive
    assert hand.id.startswith("h") and len(hand.id) == 9


def test_hand_typed_id_survives_edits_elsewhere():
    before = profile.parse(SAMPLE).in_section("Goals")[0].id
    after = profile.parse(SAMPLE.replace("Eats chicken", "Eats fish")).in_section("Goals")[0].id
    assert before == after


@pytest.mark.parametrize("tag", ["<!-- sensitive -->", "<!-- Sensitive -->", "<!-- very sensitive, hide -->", "<!-- sensitive: budget > 100 -->"])
def test_owner_can_tag_a_line_sensitive_by_hand(tag):
    fact = profile.parse(f"## Goals\n- Plan {tag}\n").facts[0]
    assert fact.sensitive


def test_add_goes_after_the_last_fact():
    out = profile.edit(SAMPLE, "Identity", add="- New")
    assert "src:agent sensitive -->\n- New\n\n## Reading list" in out
    assert out.replace("- New\n", "") == SAMPLE


def test_retire_removes_the_whole_fact_and_nothing_else():
    hand = profile.parse(SAMPLE).in_section("Identity")[1]
    out = profile.edit(SAMPLE, "Identity", retire=[hand])
    assert out == SAMPLE.replace("- Typed by hand\n  with a second line\n\n  and a third\n", "")


def test_missing_section_is_created_just_above_notes():
    out = profile.edit("# Me\n## Notes\nmine", "Goals", add="- New")
    assert out == "# Me\n\n## Goals\n- New\n\n## Notes\nmine"


def test_file_without_final_newline_or_notes():
    assert profile.edit("## Goals\n- a", "Goals", add="- b") == "## Goals\n- a\n- b\n"
    assert profile.edit("## Goals", "Goals", add="- b") == "## Goals\n- b\n"
    assert profile.edit("", "Goals", add="- b") == "## Goals\n- b\n"


def test_crlf_files_stay_crlf():
    text = "## Goals\r\n- a\r\n\r\n## Notes\r\nx\n"
    assert profile.edit(text, "Goals", add="- b") == "## Goals\r\n- a\r\n- b\r\n\r\n## Notes\r\nx\n"
    assert profile.parse(text).facts[0].text == "a"


def test_mark_sensitive_keeps_text_and_id():
    text = "## Goals\r\n- typed\r\n- tool <!-- id:fabc123 since:2026-01-02 src:agent -->\r\n"
    for index in (0, 1):
        before = profile.parse(text).facts[index]
        after = profile.parse(profile.mark_sensitive(text, before)).facts[index]
        assert after.sensitive
        assert (after.id, after.text, after.since) == (before.id, before.text, before.since)


# Random characters rarely form headings, so documents are also built from the pieces that matter.
PIECES = ["## Goals", "## Identity", " ## notes ##", "## Other", "- a", "* b", "  more", "-", "", " ", "\t", "\r"]
PIECES += ["<!-- id:f1 -->", "- c <!-- id:f2 sensitive -->", "<!-- sensitive -->", "\n", "\r\n", "\u2028", "\x0c"]
ANY_TEXT = st.text(st.characters(exclude_categories=["Cs"])) | st.lists(st.sampled_from(PIECES)).map("\n".join)


@given(notes=ANY_TEXT, newline=st.sampled_from(["\n", "\r\n"]))
def test_notes_are_never_changed(notes, newline):
    """Whatever is typed under Notes, adding, retiring and tagging leave it identical."""
    head = newline.join(["# P", "## Identity", "- a", "", ""])
    tail = f"## Notes{newline}{notes}"
    text = head + tail
    fact = profile.parse(text).facts[0]
    for out in (
        profile.edit(text, "Identity", add="- b", retire=[fact]),
        profile.edit(text, "Goals", add="- b"),
        profile.mark_sensitive(text, fact),
    ):
        assert out.encode().endswith(tail.encode())
        assert len(profile.parse(out).facts) in (1, 2)


@given(ANY_TEXT)
def test_any_text_parses_and_an_added_fact_is_found_once(text):
    before = profile.parse(text).facts
    out = profile.edit(text, "Goals", add="- zebra <!-- id:fzzzzzz -->")
    after = profile.parse(out).facts
    assert [f.id for f in after].count("fzzzzzz") == 1
    assert [f.text for f in after if f.id != "fzzzzzz"] == [f.text for f in before]


# Computed by hand with `printf '%s' '<json>' | shasum -a 256`, not by the code under test.
EMPTY_HASH = "95fa72a307c844b5b31464f47740c5fed261feb326b47833a2678fd4945f7cf9"
ONE_FACT_HASH = "d69a4d24539dc277392f40ccb2a38a64fd5ff012f8e0d03e79bc5e8efbeb353d"


def test_hash_matches_fixed_values():
    assert profile.profile_hash(PROFILE_TEMPLATE) == EMPTY_HASH
    assert profile.profile_hash("## Goals\n- Ship it\n") == ONE_FACT_HASH


@pytest.mark.parametrize(
    "same",
    [
        "## Goals\n* Ship   it <!-- id:f111111 since:2026-01-02 src:agent -->\n",
        "# T\r\n\r\n## Goals\r\n\r\n- Ship it\r\n\r\n## Notes\r\nanything\r\n",
        "## Other\nx\n## Goals\n- Ship it",
    ],
)
def test_hash_ignores_notes_metadata_and_spacing(same):
    assert profile.profile_hash(same) == ONE_FACT_HASH


@pytest.mark.parametrize(
    "different",
    ["## Goals\n- Ship it now\n", "## Identity\n- Ship it\n", "## Goals\n- Ship it <!-- sensitive -->\n"],
)
def test_hash_changes_with_facts(different):
    assert profile.profile_hash(different) != ONE_FACT_HASH


def test_tokens_are_bytes_over_four_rounded_up():
    assert [profile.estimate_tokens(t) for t in ("", "a", "abcd", "abcde", "éé")] == [0, 1, 1, 2, 1]
