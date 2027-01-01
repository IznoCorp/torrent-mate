"""What a check or a demand is about: the checkout's working tree, named as one git object.

Read by `check_once.py` (the same tree is not checked twice) and by `heavy.sh` (the same demand is
not played twice). A DOUBT RUNS: every function answers ``None`` when it cannot say for certain, and
its caller then runs the command.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

#: Seconds a git command may take.
GIT_TIMEOUT_S = 60

#: The variables that change what a check reads or does: part of its identity.
ENVIRONMENT = re.compile(r"^(?:PYTEST|PERSONALSCRAPER|TM|PERF|VITEST|NODE|MYPY|RUFF|GOLDEN|UPDATE|TZ$|CI$)")

#: Ignored files of these kinds, under these folders, are read by a check and named by no tree.
IGNORED_KINDS = (".py", ".pyi", ".toml", ".ini", ".cfg")
CHECKED_FOLDERS = ("personalscraper", "tests", "scripts")

#: An argument that makes a command write, update, or read something outside the tree.
NOT_A_PURE_CHECK = re.compile(
    r"^(?:--junit-?xml|--cov|--fix|-u$|--update|--outputFile|--reporter|--lf|--ff|--last-failed|--snapshot)"
    r"|e2e|network|perf|--watch"
)
SHELLS = ("sh", "bash", "zsh")
SHELL_SYNTAX = set(";&|<>`$()\n")


def _git(*arguments: str, index: str | None = None) -> str:
    """One git command's output.

    Args:
        *arguments: The command, without ``git``.
        index: An index file to use instead of the checkout's.

    Returns:
        Its standard output, stripped.
    """
    environment = {**os.environ, "GIT_INDEX_FILE": index} if index else None
    return subprocess.run(
        ["git", *arguments], capture_output=True, text=True, check=True, env=environment, timeout=GIT_TIMEOUT_S
    ).stdout.strip()


def working_tree() -> str | None:
    """The tree object of the working tree: commit, staged, uncommitted and untracked alike.

    The checkout's own index is left alone: a copy of it takes the whole tree.

    Returns:
        The tree's id, or ``None`` when it does not say everything a check reads.
    """
    try:
        top = _git("rev-parse", "--show-toplevel")
        ignored = _git("-C", top, "ls-files", "-o", "-i", "--exclude-standard", "--", *CHECKED_FOLDERS)
        if any(name.endswith(IGNORED_KINDS) for name in ignored.splitlines()):
            return None
        index = Path(_git("rev-parse", "--git-path", "index")).resolve()
        with tempfile.TemporaryDirectory() as folder:
            copy = str(Path(folder) / "index")
            if index.exists():
                shutil.copy2(index, copy)
            _git("-C", top, "add", "-A", index=copy)
            return _git("write-tree", index=copy)
    except (OSError, subprocess.SubprocessError):
        return None


def digest(*parts: object) -> str:
    """One name for what the parts say.

    Args:
        *parts: JSON-serialisable values.

    Returns:
        Their sha256, the checks' environment included.
    """
    environment = sorted((name, value) for name, value in os.environ.items() if ENVIRONMENT.match(name))
    return hashlib.sha256(json.dumps([*parts, environment]).encode()).hexdigest()


def is_pure_check(command: list[str]) -> bool:
    """Whether a command only reads its checkout and answers by its exit code.

    Args:
        command: The command's words.

    Returns:
        True for pytest, vitest, the typecheck, mypy, ruff and `make lint` or `make check`, with
        nothing that writes or reaches outside; False otherwise, and on any doubt.
    """
    words = list(command)
    if len(words) == 3 and words[0].rsplit("/", 1)[-1] in SHELLS and words[1] == "-c":
        script = words[2]
        moved = re.match(r"cd [\w./-]+ && ", script)
        script = script[moved.end() :] if moved else script
        if SHELL_SYNTAX & set(script):
            return False
        try:
            words = shlex.split(script)
        except ValueError:
            return False
    if not words or any(NOT_A_PURE_CHECK.search(word) for word in words[1:]):
        return False
    if words[:2] == ["uv", "run"]:
        words = words[2:]
        while words and words[0].startswith("-"):
            words = words[2:] if words[0] in ("--extra", "--group", "--with", "--python") else words[1:]
        if not words:
            return False
    name = words[0].rsplit("/", 1)[-1]
    if name.startswith("python") and words[1:2] == ["-m"]:
        words = words[2:]
        name = words[0] if words else ""
    if name == "npx":
        words = words[1:]
        name = words[0] if words else ""
    if name in ("pytest", "vitest", "mypy"):
        return True
    if name == "ruff":
        return words[1:2] == ["check"] or (words[1:2] == ["format"] and "--check" in words)
    if name == "npm":
        return words[1:2] == ["test"] or words[1:3] in (["run", "test"], ["run", "typecheck"])
    return name == "make" and words[1:] in (["lint"], ["check"])


def demand_key(command: list[str]) -> str | None:
    """The identity of a demand: this checkout, its working tree, the folder and the command.

    The checkout is part of it: two checkouts on one tree write their own caches and builds.

    Args:
        command: The command's words.

    Returns:
        The key, or ``None`` for a command that is not a pure check, or on any doubt.
    """
    if not is_pure_check(command):
        return None
    tree = working_tree()
    if tree is None:
        return None
    return digest(os.getcwd(), tree, command)


def main(argv: list[str]) -> int:
    """`tree_state.py key -- <command...>`: prints the demand's key, nothing on a doubt.

    Args:
        argv: The command line after the script's name.

    Returns:
        0 when a key was printed, 1 when there is none.
    """
    if argv[:2] != ["key", "--"]:
        print("usage: tree_state.py key -- <command...>", file=sys.stderr)
        return 2
    key = demand_key(argv[2:])
    if key is None:
        return 1
    print(key)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
