"""The guard that keeps a medium from being matched by its title outside ``lib/same-medium.ts``."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check-title-match.py"
_SPEC = importlib.util.spec_from_file_location("check_title_match", _SCRIPT)
assert _SPEC is not None and _SPEC.loader is not None
guard = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(guard)


@pytest.mark.parametrize(
    "line",
    [
        "return followed.find((one) => one.title === medium.title);",
        "const held = cards.filter((card) => card.title === title);",
        "return followedTitles().includes(title);",
        'return card.title.normalize("NFC") === wanted;',
        "const mine = brought.has(show.title);",
        "if (baseTitle(row.title) === followed) return row;",
        "return other !== one.followTitle;",
    ],
)
def test_a_title_compared_is_refused(line: str) -> None:
    """A comparison or a lookup by a title is a violation.

    Args:
        line: A line of interface source.
    """
    assert [number for number, _ in guard.read_source(line)] == [1]


@pytest.mark.parametrize(
    "line",
    [
        'if (title === "") return null;',
        "if (answer === undefined || title === undefined) return false;",
        "return row.title !== null ? row.title : number;",
        'return typeof raw.title === "string" ? raw.title : "";',
        " * two media of one `title === other.title` are not one",
        "return one.mediaId === two.mediaId;",
    ],
)
def test_a_line_that_matches_no_medium_passes(line: str) -> None:
    """A title held against a literal, a comment, and a comparison of identifiers pass.

    Args:
        line: A line of interface source.
    """
    assert list(guard.read_source(line)) == []


def test_an_exception_says_why() -> None:
    """A pragma with its reason passes; one with none, or on a line comparing no title, does not."""
    compared = "return path === title; // title-ok: the screen's own address"
    assert list(guard.read_source(compared)) == []
    assert len(list(guard.read_source("return path === title; // title-ok:"))) == 1
    assert len(list(guard.read_source("const path = here(); // title-ok: nothing is compared"))) == 1


def test_the_interface_holds_the_rule() -> None:
    """The sources as they stand have no violation."""
    assert guard.main() == 0
