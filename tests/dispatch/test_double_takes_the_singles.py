"""A double episode replaces the two single ones it holds, and neither when it is too short to hold them."""

from __future__ import annotations

from pathlib import Path

import pytest

from personalscraper.dispatch import doubles
from personalscraper.dispatch._item import _merge_impact
from personalscraper.dispatch._tv import purge_episode_conflicts

_LENGTHS = {"S01E05-E06 - Both.mkv": 50 * 60.0, "S01E05 - Five.mkv": 25 * 60.0, "S01E06 - Six.mkv": 26 * 60.0}


def _filing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lengths: dict[str, float], *staged: str
) -> tuple[set[str], set[str]]:
    """File the staged episodes over a season holding E05, E06 with its sheet, and E07.

    Args:
        tmp_path: The test's folder.
        monkeypatch: Gives the lengths ffprobe would read.
        lengths: What it reads, by file name; ``0`` for the others.
        staged: The staged files.

    Returns:
        What stays in the library before the merge, and the videos the merge says it destroys.
    """
    monkeypatch.setattr(doubles, "seconds_of", lambda video: lengths.get(video.name, 0.0))
    source, dest = tmp_path / "staging" / "Show (2016)", tmp_path / "library" / "Show (2016)"
    for show, names in (
        (source, staged),
        (dest, ("S01E05 - Five.mkv", "S01E06 - Six.mkv", "S01E06 - Six.nfo", "S01E07 - Seven.mkv")),
    ):
        (show / "Saison 01").mkdir(parents=True)
        for name in names:
            (show / "Saison 01" / name).write_bytes(b"x")
    destroyed = {one.name for one in _merge_impact(source, dest)[0]}
    purge_episode_conflicts(source, dest, tmp_path / "backup")
    return {one.name for one in (dest / "Saison 01").iterdir()}, destroyed


def test_a_double_that_holds_both_takes_both(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Fifty minutes for two episodes of twenty-five: E05 and E06 go, E06's sheet with it."""
    stayed, destroyed = _filing(tmp_path, monkeypatch, _LENGTHS, "S01E05-E06 - Both.mkv")
    assert stayed == {"S01E07 - Seven.mkv"}
    assert destroyed == {"S01E05 - Five.mkv", "S01E06 - Six.mkv"}


def test_a_double_as_long_as_one_episode_takes_neither(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Named as two, long as one: which of them it holds is unknown, and both singles stay."""
    lengths = {**_LENGTHS, "S01E05-E06 - Both.mkv": 25 * 60.0}
    stayed, destroyed = _filing(tmp_path, monkeypatch, lengths, "S01E05-E06 - Both.mkv")
    assert {"S01E05 - Five.mkv", "S01E06 - Six.mkv", "S01E06 - Six.nfo"} <= stayed
    assert destroyed == set()


def test_a_double_whose_length_is_unread_never_takes_the_second(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without a length, nothing proves the double holds E06: it stays."""
    stayed, destroyed = _filing(tmp_path, monkeypatch, {}, "S01E05-E06 - Both.mkv")
    assert "S01E06 - Six.mkv" in stayed
    assert "S01E06 - Six.mkv" not in destroyed


def test_a_single_still_replaces_its_own_beside_a_short_double(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """E05 comes again alone too: its last arrival replaces it, whatever the double is."""
    lengths = {**_LENGTHS, "S01E05-E06 - Both.mkv": 25 * 60.0}
    stayed, _ = _filing(tmp_path, monkeypatch, lengths, "S01E05-E06 - Both.mkv", "S01E05 - Cinq.mkv")
    assert "S01E05 - Five.mkv" not in stayed
    assert "S01E06 - Six.mkv" in stayed
