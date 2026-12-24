"""The three MCP tools: schemas, replies and errors, in memory and over a real stdio process."""

from __future__ import annotations

import sys
from typing import get_args

import anyio
import pytest
from mcp.client import Client
from mcp.client.stdio import StdioServerParameters, stdio_client

from smriti_memory import config, server, store

FAKE_KEY = "ghp" + "_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"


def session(use, target=None):
    """Run `use(client)` against the server object, or against `target`."""

    async def run():
        async with Client(target or server.server) as client:
            return await use(client)

    return anyio.run(run)


def call(name, **arguments):
    return session(lambda client: client.call_tool(name, arguments))


def test_section_choices_match_the_config():
    assert get_args(server.Section) == config.SECTIONS


def test_tool_schemas_and_annotations():
    tools = {tool.name: tool for tool in session(lambda client: client.list_tools()).tools}
    assert set(tools) == {"memory_read", "memory_write", "memory_list"}
    write = tools["memory_write"].input_schema
    assert write["required"] == ["text", "section"]
    assert set(write["properties"]) == {
        "text", "section", "supersedes", "keep_both", "sensitive", "include_sensitive"
    }  # fmt: skip
    assert write["properties"]["section"]["enum"] == list(config.SECTIONS)
    assert set(tools["memory_read"].input_schema["properties"]) == {"section", "include_sensitive"}
    for name, read_only in (("memory_read", True), ("memory_write", False), ("memory_list", True)):
        assert tools[name].annotations.read_only_hint is read_only
        assert tools[name].output_schema["type"] == "object"
    assert tools["memory_write"].annotations.destructive_hint is True  # it can move facts out of the profile
    for name in ("memory_read", "memory_write"):
        assert {"path", "profile_hash", "tokens_estimate", "warnings"} <= set(tools[name].output_schema["properties"])


def test_supersede_exchange(home):
    store.init()
    first = call("memory_write", text="Eats chicken", section="Identity").structured_content
    assert first["status"] == "written"
    asked = call("memory_write", text="Strict vegetarian", section="Identity").structured_content
    assert asked["status"] == "needs_decision"
    assert asked["active_lines"][0]["text"] == "Eats chicken"
    done = call(
        "memory_write", text="Strict vegetarian", section="Identity", supersedes=[asked["active_lines"][0]["id"]]
    ).structured_content
    assert (done["status"], [line["text"] for line in done["active_lines"]]) == ("written", ["Strict vegetarian"])
    both = call("memory_write", text="Likes tea", section="Identity", keep_both=True).structured_content
    assert len(both["active_lines"]) == 2

    read = call("memory_read", section="Identity").structured_content
    assert read["content"] == "## Identity\n- Strict vegetarian\n- Likes tea\n"
    assert (read["profile_hash"], read["path"]) == (both["profile_hash"], str(home / "profile.md"))
    listed = call("memory_list").structured_content["files"]
    assert [file["path"] for file in listed] == [str(home / "history.md"), str(home / "profile.md")]
    assert listed[1]["profile_hash"] == read["profile_hash"]


def test_sensitive_is_withheld_over_mcp():
    store.init()
    call("memory_write", text="Hidden plan", section="Goals", sensitive=True)
    default = call("memory_read").structured_content
    assert ("Hidden plan" in default["content"], default["sensitive_withheld"]) == (False, 1)
    assert "Hidden plan" in call("memory_read", include_sensitive=True).structured_content["content"]


@pytest.mark.parametrize(
    ("arguments", "says"),
    [
        ({"text": f"key {FAKE_KEY}", "section": "Goals"}, "github-token"),
        ({"text": "x", "section": "Goals", "supersedes": [FAKE_KEY]}, "not active in Goals"),
        ({"text": "x", "section": FAKE_KEY}, ""),
        ({"text": [FAKE_KEY], "section": "Goals"}, ""),
    ],
)
def test_errors_reach_the_caller_without_the_value(arguments, says, caplog):
    store.init()
    result = call("memory_write", **arguments)
    assert result.is_error
    assert says in result.content[0].text
    assert FAKE_KEY not in repr(result) + caplog.text


def test_missing_memory_names_the_command():
    for name in ("memory_read", "memory_list"):
        result = call(name)
        assert result.is_error and "smriti init" in result.content[0].text


def test_real_stdio_process(home, monkeypatch, tmp_path):
    """The installed command speaks the protocol: anything else on stdout would break this session."""
    store.init()
    command = StdioServerParameters(
        command=f"{sys.prefix}/bin/smriti-mcp", env={"SMRITI_HOME": str(home), "HOME": str(tmp_path)}
    )

    async def use(client):
        tools = await client.list_tools()
        written = await client.call_tool("memory_write", {"text": "Over stdio", "section": "Goals"})
        return [tool.name for tool in tools.tools], written.structured_content

    names, written = session(use, stdio_client(command))
    assert names == ["memory_read", "memory_write", "memory_list"]
    assert (written["status"], written["committed"]) == ("written", True)
    assert "- Over stdio" in (home / "profile.md").read_text()
