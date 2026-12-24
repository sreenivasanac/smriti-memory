"""`smriti`: set up the memory folder and fill it from a prepared draft."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import config, store


def _warn(warnings: list[str]) -> None:
    for warning in warnings:
        print(f"Warning: {warning}", file=sys.stderr)


def _init() -> None:
    home, warnings = store.init()
    _warn(warnings)
    print(f"Memory is ready: {home / config.PROFILE_FILE}")


def _seed(source: str, dry_run: bool) -> None:
    try:
        data = sys.stdin.buffer.read() if source == "-" else Path(source).read_bytes()
        draft = data.decode("utf-8-sig")  # some editors save a byte order mark
    except OSError as error:
        raise store.SmritiError(f"Cannot read the draft {source}: {error.strerror}") from None
    except UnicodeDecodeError:
        raise store.SmritiError(f"The draft {source} is not valid UTF-8.") from None
    result = store.seed(draft, dry_run)
    _warn(result.warnings)
    for section, count in result.facts.items():
        print(f"{section}: {count}")
    print(f"About {result.tokens_estimate} of {config.TOKEN_BUDGET} tokens")
    print(f"Saved: {result.path}" if result.saved else f"Dry run, nothing saved. Would write: {result.path}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="smriti", description="Local personal memory in Markdown.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init", help="create the memory folder (safe to repeat)")
    seed = commands.add_parser("seed", help="fill an empty profile from a prepared draft")
    seed.add_argument("draft", help='Markdown draft with the profile headings, or "-" for standard input')
    seed.add_argument("--dry-run", action="store_true", help="check the draft without saving")
    args = parser.parse_args(argv)
    try:
        if args.command == "init":
            _init()
        else:
            _seed(args.draft, args.dry_run)
    except store.SmritiError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
