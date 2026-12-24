# smriti-memory

Your goals, projects, interests and working rules in one Markdown file on your computer, which your AI tools can read and update over [MCP](https://modelcontextprotocol.io). It is for people who use several AI tools and want them to share one memory that stays local and editable by hand.

This repository holds code only. Your memory lives in `~/.local/share/smriti-memory/`, outside the repository, and this code never uploads it.

## Example

An agent tries to save a fact that conflicts with an older one. (Output of `memory_write`, shortened.)

```text
memory_write(section="Identity", text="Strict vegetarian")
  status: needs_decision
  active_lines: [{id: "f3a91c", text: "Eats chicken", since: "2026-12-23"}]
  warnings: ["Nothing saved: Identity already has facts. ..."]

memory_write(section="Identity", text="Strict vegetarian", supersedes=["f3a91c"])
  status: written
  active_lines: [{id: "f77b20", text: "Strict vegetarian", since: "2026-12-23"}]
```

The old line moves to `history.md`, so the profile holds only what is true now.

## Quick start

You need [uv](https://docs.astral.sh/uv/) and git, on macOS or Linux. Clone this repository, then run these inside it:

```bash
uv sync --frozen
uv run smriti init
```

Register the server in Claude Code, with the path of your clone:

```bash
claude mcp add --scope user smriti -- uv --directory /path/to/smriti-memory run --frozen smriti-mcp
```

Any other MCP client works with the same command, over stdio.

Install from the clone only. The `smriti-memory` package on PyPI is a different project.

### Fill the profile from a draft

Write a Markdown draft, or have an agent write one, with any of the five headings:

```markdown
## Identity
- Example person who builds small tools
- Example private fact <!-- sensitive -->

## Goals
- Ship the example project
```

```bash
uv run smriti seed draft.md --dry-run   # check it, save nothing
uv run smriti seed draft.md
```

`seed` saves the whole draft or none of it. It refuses secrets, contact details, more than about 1,500 tokens, and a profile that already has facts.

## Tools

| Tool | What it does |
|---|---|
| `memory_read` | Returns the profile or one section, with a `profile_hash` and the file path. `Notes` is returned only when asked for by name. |
| `memory_write` | Saves one fact. If the section already has facts, the caller must pass `supersedes=[ids]` or `keep_both=true`; otherwise nothing is saved and the current lines come back. |
| `memory_list` | Lists the Markdown files with paths, hashes, token estimates and modified times. |

`profile_hash` changes when a fact or its sensitive tag changes. Edits to Notes, ids, dates and spacing leave it the same. Token counts are estimates (bytes divided by four).

## Your files

```text
~/.local/share/smriti-memory/    readable by you only
  profile.md                     Identity, Goals, Active AI Projects,
                                 High-Level Interests, Organizing Rules, Notes
  history.md                     facts that were replaced
  .git/                          local history, no remote
```

Open the folder in Obsidian or any editor. A line you type under one of the five headings counts as a fact, with no id needed. Tools never change `## Notes` or anything below it, and they ignore other `## ` sections. To drop a fact without replacing it, delete its line.

Set `SMRITI_HOME` to keep the folder somewhere else.

## Privacy

- Text with an API key, token, private key, `password: value` pair or valid card number is refused, and the error names the rule without repeating the value. If you type a secret into the file yourself, tools hide it in replies and leave the file out of git until you remove it. The rules match known formats, so an unusual password in a sentence can get through.
- Facts marked sensitive, and lines with an email address, phone number or US Social Security number, are left out of reads unless the caller sets `include_sensitive`. Code that passes memory to a cloud embedder, scorer or model should keep that default.
- What a tool reads goes to the AI model you use with it.
- Git keeps old versions, including replaced and sensitive facts, and your computer's backups may copy the folder.
- Editors ignore the lock that tools use. A save from an editor at the same instant as a tool's write can still be lost; the window is a few milliseconds.

## Status

The first version works on macOS with Python 3.11 and 3.13. Linux is untested. There is no search, import or sync between computers yet.

## Development

```bash
uv run pytest
```

The tests run offline in temporary folders and never open your real memory.

```text
smriti_memory/
  config.py    names, paths and limits
  profile.py   finding and editing facts in the text
  privacy.py   secret and contact-detail rules
  gitlog.py    local git history
  store.py     folder, lock, atomic writes, and the operations
  server.py    the MCP tools
  cli.py       smriti init and smriti seed
```

## Credits and licence

MIT, see [LICENSE](LICENSE). The secret formats are adapted from [gitleaks](https://github.com/gitleaks/gitleaks) (MIT).
