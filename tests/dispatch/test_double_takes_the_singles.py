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
    monkeypatch.setattr(doubles, "seconds_of", lambda video, **_: lengths.get(video.name, 0.0))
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


@pytest.mark.parametrize("unread", ["S01E05-E06 - Both.mkv", "S01E06 - Six.mkv"])
def test_a_length_nobody_read_takes_neither(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, unread: str) -> None:
    """Without the length of each, nothing proves the double holds both: both stay."""
    stayed, destroyed = _filing(tmp_path, monkeypatch, {**_LENGTHS, unread: 0.0}, "S01E05-E06 - Both.mkv")
    assert {"S01E05 - Five.mkv", "S01E06 - Six.mkv", "S01E06 - Six.nfo"} <= stayed
    assert destroyed == set()


@pytest.mark.parametrize(("minutes", "holds"), [(45, False), (64, True)])
def test_a_double_is_measured_against_both_together(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, minutes: int, holds: bool
) -> None:
    """E05 lasts 20 minutes and E06 45: a double of 45 is longer than two E05, and holds E06 alone."""
    lengths = {"S01E05-E06 - Both.mkv": minutes * 60.0, "S01E05 - Five.mkv": 1200.0, "S01E06 - Six.mkv": 2700.0}
    stayed, destroyed = _filing(tmp_path, monkeypatch, lengths, "S01E05-E06 - Both.mkv")
    singles = {"S01E05 - Five.mkv", "S01E06 - Six.mkv"}
    assert stayed & singles == (set() if holds else singles)
    assert destroyed == (singles if holds else set())


def _both(tmp_path: Path) -> tuple[Path, Path]:
    """A staged double beside another episode, and a season holding E05 and E06."""
    source, dest = tmp_path / "staging" / "Show (2016)", tmp_path / "library" / "Show (2016)"
    for show, names in (
        (source, ("S01E05-E06 - Both.mkv", "S01E08 - Eight.mkv")),
        (dest, ("S01E05 - Five.mkv", "S01E06 - Six.mkv")),
    ):
        (show / "Saison 01").mkdir(parents=True)
        for name in names:
            (show / "Saison 01" / name).write_bytes(b"x")
    return source, dest


def test_a_filing_reads_the_lengths_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Unread when the seeding was asked and read at the removal, a length would remove what nobody was asked about."""
    source, dest = _both(tmp_path)
    monkeypatch.setattr(doubles, "seconds_of", lambda _video, **_: 0.0)
    decided = doubles.singles_met(source, dest)
    monkeypatch.setattr(doubles, "seconds_of", lambda video, **_: _LENGTHS[video.name])
    purge_episode_conflicts(source, dest, tmp_path / "backup", singles=decided)
    assert len(list((dest / "Saison 01").iterdir())) == 2


def test_a_double_set_aside_since_replaces_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A later choice took the double out of the staged show after the decision: the singles stay."""
    source, dest = _both(tmp_path)
    monkeypatch.setattr(doubles, "seconds_of", lambda video, **_: _LENGTHS[video.name])
    decided = doubles.singles_met(source, dest)
    assert len(decided.held) == 2
    (source / "Saison 01" / "S01E05-E06 - Both.mkv").unlink()
    assert _merge_impact(source, dest, singles=decided)[0] == []
    purge_episode_conflicts(source, dest, tmp_path / "backup", singles=decided)
    assert len(list((dest / "Saison 01").iterdir())) == 2


def test_a_single_still_replaces_its_own_beside_a_short_double(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """E05 comes again alone too: its last arrival replaces it, whatever the double is."""
    lengths = {**_LENGTHS, "S01E05-E06 - Both.mkv": 25 * 60.0}
    stayed, _ = _filing(tmp_path, monkeypatch, lengths, "S01E05-E06 - Both.mkv", "S01E05 - Cinq.mkv")
    assert "S01E05 - Five.mkv" not in stayed
    assert "S01E06 - Six.mkv" in stayed
