"""Run a check once per tree: the same tree, checked with the same tool version, is not checked again.

    python3 scripts/check_once.py <tool> -- <command holding the tool's name...>

A green run leaves a stamp named by the working tree (`tree_state.working_tree`), the command, the
tool's `--version` and the checks' environment, under `stamps/` in the queue's home (`HEAVY_HOME`,
default `/private/tmp/tm-heavy`, emptied by a reboot). A DOUBT CHECKS: an unreadable tree or version,
an ignored source file, a stamp that cannot be read or written, a tree that moved under the run.
Read by the push hook (`scripts/pre-push`) and `make lint`.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from tree_state import digest, working_tree  # noqa: E402

#: Seconds a tool may take to say its version.
VERSION_TIMEOUT_S = 120


def stamps() -> Path:
    """Where the stamps are kept.

    Returns:
        The folder.
    """
    return Path(os.environ.get("HEAVY_HOME") or "/private/tmp/tm-heavy") / "stamps"


def stamp_key(tool: str, command: list[str]) -> str | None:
    """The stamp's name for a tool's check of the tree as it is now.

    Args:
        tool: The tool, as the command names it.
        command: The check.

    Returns:
        The name, or ``None`` when the tree or the version cannot be said.
    """
    tree = working_tree()
    if tree is None or tool not in command:
        return None
    try:
        version = subprocess.run(
            [*command[: command.index(tool) + 1], "--version"],
            capture_output=True,
            text=True,
            check=True,
            timeout=VERSION_TIMEOUT_S,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    return digest(tree, command, version) if version else None


def main(argv: list[str]) -> int:
    """Skips a check already green on this tree, or runs it and stamps a green.

    Args:
        argv: The tool, ``--``, then the command.

    Returns:
        The check's exit code, 0 when it was already green.
    """
    if len(argv) < 3 or argv[1] != "--":
        print("usage: check_once.py <tool> -- <command...>", file=sys.stderr)
        return 2
    tool, command = argv[0], argv[2:]
    key = stamp_key(tool, command)
    if key is not None:
        try:
            checked = (stamps() / key).read_text(encoding="utf-8").strip()
        except OSError:
            checked = ""
        if checked:
            print(f"{tool}: already green on this tree at {checked} — not checked again")
            return 0
    status = subprocess.run(command, check=False).returncode
    if status == 0 and key is not None and stamp_key(tool, command) == key:
        try:
            stamps().mkdir(parents=True, exist_ok=True)
            (stamps() / key).write_text(time.strftime("%Y-%m-%d %H:%M:%S") + "\n", encoding="utf-8")
        except OSError as error:
            print(f"{tool}: green, but the stamp could not be written ({error})", file=sys.stderr)
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
