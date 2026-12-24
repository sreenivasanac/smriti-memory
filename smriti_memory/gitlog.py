"""Local git history for the memory folder. A safety net: a failure here never undoes a saved fact."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from .config import GIT_EMAIL, GIT_NAME, GIT_TIMEOUT_S

# The owner's own git setup (hooks, signing, ignores) must not affect or block a memory commit.
_OPTIONS = [
    f"user.name={GIT_NAME}",
    f"user.email={GIT_EMAIL}",
    "core.hooksPath=/dev/null",
    "core.autocrlf=false",
    "core.attributesFile=/dev/null",
    "core.fsmonitor=false",
    "commit.gpgSign=false",
    "gc.auto=0",
    "maintenance.auto=false",
]


class GitError(Exception):
    pass


def _run(folder: Path, *args: str) -> int:
    """Run git in `folder` and return its exit code. Its output is dropped, as it could quote file content."""
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env |= {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0"}
    env["GIT_CEILING_DIRECTORIES"] = str(folder.parent)  # never use a parent's repo when .git is missing
    command = ["git", *(part for option in _OPTIONS for part in ("-c", option))]
    try:
        # stdin is closed off because in the MCP server it carries the protocol.
        process = subprocess.Popen(
            [*command, *args],
            cwd=folder,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError as error:
        raise GitError(f"git could not start ({error.strerror})") from error
    try:
        return process.wait(GIT_TIMEOUT_S)
    except subprocess.TimeoutExpired as error:
        process.terminate()  # lets git remove its index.lock, which a kill would leave behind
        try:
            process.wait(1)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        raise GitError("git took too long") from error


def _check(folder: Path, *args: str) -> None:
    code = _run(folder, *args)
    if code:
        raise GitError(f"git {args[0]} failed with exit code {code}")


def init(folder: Path) -> None:
    _check(folder, "init", "--quiet", "--template=", "--initial-branch=main")


def commit(folder: Path, names: list[str], message: str) -> None:
    """Commit these files if they changed. Anything else the owner staged is left out."""
    _check(folder, "add", "--force", "--", *names)
    has_commit = _run(folder, "rev-parse", "--verify", "--quiet", "HEAD") == 0
    if has_commit and _run(folder, "diff", "--quiet", "HEAD", "--", *names) == 0:
        return
    _check(folder, "commit", "--quiet", "--message", message, "--", *names)
