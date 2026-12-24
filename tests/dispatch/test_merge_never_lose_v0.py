"""v0 never-lose (row 645), ported to develop: the conflict purge keeps a file whose markers disagree.

Production's test of the same name (``origin/prod:tests/dispatch/test_merge_never_lose_v0.py``), table
row 52 of row 927: a reversed or equal episode span leaves the coverage unknown, so the merge purge never
moves the library file aside. Each test builds a real tree under ``tmp_path`` and runs the real purge.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from personalscraper.dispatch import _tv
from personalscraper.dispatch._item import _covered_episodes


def _tree(root: Path, files: dict[str, bytes]) -> Path:
    """Create *root* with *files* (relative path → content).

    Args:
        root: The folder to create.
        files: The files to write under it.

    Returns:
        *root*.
    """
    for rel, data in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return root


@pytest.mark.parametrize(
    ("staged", "library_name"),
    [
        (["S01E10 - New.mkv"], "S01E10-05 - Old.mkv"),
        (["S01E10 - New.mkv"], "S01E10-E05 - Old.mkv"),
        (["S01E05 - New.mkv"], "S01E05-05 - Old.mkv"),
    ],
    ids=["reversed-span", "reversed-e-span", "equal-span"],
)
def test_the_purge_keeps_a_file_whose_markers_disagree(tmp_path: Path, staged: list[str], library_name: str) -> None:
    """A reversed or equal span leaves the coverage unknown: the library file stays.

    On origin/develop the span was dropped and the file read as its first episode alone, which the staged
    show covers: it went to the merge backup.
    """
    source = _tree(tmp_path / "staging" / "Show (2024)", {f"Saison 01/{name}": b"new" for name in staged})
    dest = _tree(tmp_path / "disk" / "Show (2024)", {f"Saison 01/{library_name}": b"old"})
    backup = dest / ".merge_backup"

    _tv.purge_episode_conflicts(source, dest, backup)

    assert (dest / "Saison 01" / library_name).read_bytes() == b"old"
    assert not backup.exists()


@pytest.mark.parametrize("name", ["S01E10-05 - Old.mkv", "S01E10-E05 - Old.mkv", "S01E05-05 - Old.mkv"])
def test_a_reversed_or_equal_span_reads_unknown_but_its_marker_stays_readable(name: str) -> None:
    """The coverage is unknown (``None``); read on its marker alone, the first episode stays (never ``None``)."""
    assert _covered_episodes(name) is None
    assert _covered_episodes(name, marked_only=True) == ((1, int(name[4:6])),)
