"""The repository is public: no tracked file names a home folder or the machine the project runs on.

A path under a home folder says whose machine it is, and it is wrong on every other one: it is written ``~/``,
or read from the environment. A test that needs an account's name invents one.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]

#: A macOS home folder, written as a path or as the slug a scratchpad folder makes of it.
_HOME_FOLDER = re.compile(rb"[/-]Users[/-]([A-Za-z][A-Za-z0-9._]*)")

#: The invented account names the tests write.
_INVENTED_ACCOUNTS = frozenset({b"someone", b"foo"})

#: The machine's name, in two halves so that this file does not match itself.
_MACHINE = re.compile(b"izno" + b"server", re.IGNORECASE)

#: What still names one of them, by path prefix, and why it stays.
_EXCEPTIONS = {
    "docs/production/": "describes v0, frozen until the switchover; rewritten or deleted with v0 (K9 P18)",
    "docs/reference/operator-method.md": "the operator's own document, whose § 3 the operator alone amends",
}


def _names_someone(line: bytes) -> bool:
    """Say whether a line names a home folder or the machine.

    Args:
        line: One line of a tracked file.

    Returns:
        True when it does.
    """
    if _MACHINE.search(line):
        return True
    return any(found not in _INVENTED_ACCOUNTS for found in _HOME_FOLDER.findall(line))


@pytest.fixture(scope="module")
def naming_lines() -> dict[str, list[int]]:
    """Read every tracked file for the lines that name a home folder or the machine.

    Returns:
        The line numbers, by the tracked file's path.
    """
    listed = subprocess.run(["git", "ls-files", "-z"], cwd=_ROOT, capture_output=True, check=True).stdout
    found: dict[str, list[int]] = {}
    for name in filter(None, listed.decode().split("\0")):
        path = _ROOT / name
        if not path.is_file():
            continue
        numbers = [number for number, line in enumerate(path.read_bytes().split(b"\n"), 1) if _names_someone(line)]
        if numbers:
            found[name] = numbers
    return found


def test_no_tracked_file_names_a_home_folder_or_the_machine(naming_lines: dict[str, list[int]]) -> None:
    """Outside the listed exceptions, no tracked file names a home folder or the machine.

    Args:
        naming_lines: The lines that do, by file.
    """
    offenders = [
        f"{name}:{number}"
        for name, numbers in sorted(naming_lines.items())
        if not name.startswith(tuple(_EXCEPTIONS))
        for number in numbers
    ]
    assert offenders == [], "write ~/ or read it from the environment:\n" + "\n".join(offenders)


@pytest.mark.parametrize("prefix", sorted(_EXCEPTIONS))
def test_every_exception_still_names_one(prefix: str, naming_lines: dict[str, list[int]]) -> None:
    """An exception whose files name nothing any more leaves the list.

    Args:
        prefix: A listed path prefix.
        naming_lines: The lines that name one, by file.
    """
    assert any(name.startswith(prefix) for name in naming_lines), f"{prefix}: {_EXCEPTIONS[prefix]} — no longer needed"


@pytest.mark.parametrize(
    ("line", "named"),
    [
        (b"cd /Users/" + b"jane/dev", True),
        (b"/private/tmp/claude-501/-Users-" + b"jane-dev/scratchpad", True),
        (b"holder_host='Izno" + b"Server'", True),
        (b"/Users/someone/.env", False),
        (b"~/deploy/torrentmate and $HOME/.torrentmate", False),
    ],
)
def test_the_search_tells_a_named_folder_from_an_invented_one(line: bytes, named: bool) -> None:
    """The search finds a real home folder and the machine, and leaves the invented ones.

    Args:
        line: A line to judge.
        named: Whether it names one.
    """
    assert _names_someone(line) is named
