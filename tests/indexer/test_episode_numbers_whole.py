"""The index holds every episode a file's name says, each under its own number.

Before, ``S01E01E02`` filed by hand was held as episode 1 alone, so episode 2 read as missing and could be asked for
again; ``S01E1015`` was held as episode 101. A temporary disk and an in-memory index only.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from personalscraper.indexer.ownership import owned_episode_pairs
from personalscraper.indexer.release_linker import (
    get_or_create_default_release,
    get_or_create_episode,
    parse_episode_span,
)
from personalscraper.indexer.scanner._modes._item_stage import _upsert_seasons_and_episodes
from personalscraper.indexer.schema import SeasonRow
from tests.indexer.test_second_folder import _Library

_TVDB = 4343


def _held(library: _Library) -> set[int]:
    """The episodes of the show's season 1 the library holds.

    Args:
        library: The disk and its index.

    Returns:
        Their numbers.
    """
    return {number for season, number in owned_episode_pairs(library.conn, tvdb_id=_TVDB) if season == 1}


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Library:
    """An indexed disk holding a show: a chained double, an episode past 999 and a plain one.

    Args:
        tmp_path: The test's directory.
        monkeypatch: Skips the disk's identity file, which lies at the volume's root.

    Returns:
        The disk and its index, scanned once.
    """
    monkeypatch.setattr("personalscraper.indexer.scanner.guard_disk_mounted", lambda disk: None)
    made = _Library(tmp_path)
    season = made.series / "Invented Long Show (2020)" / "Saison 01"
    season.mkdir(parents=True)
    (season.parent / "tvshow.nfo").write_text(
        f'<tvshow><title>Invented Long Show</title><uniqueid type="tvdb">{_TVDB}</uniqueid></tvshow>'
    )
    for number, stem in enumerate(("S01E01E02 - Pilot", "S01E1015 - Late", "S01E05 - Plain")):
        (season / f"{stem}.mkv").write_bytes(b"\x01" * (1000 + number))
    made.index()
    return made


def test_each_file_is_held_as_its_name_says(library: _Library) -> None:
    """Both halves of the double, and 1015 under its own number."""
    assert _held(library) == {1, 2, 5, 1015}


def test_the_next_scan_corrects_what_the_index_held_wrong(library: _Library) -> None:
    """An index written by the former reading (1 alone, 101 for 1015) is corrected by one scan, 5 untouched."""
    conn = library.conn
    season_id = conn.execute("SELECT id FROM season WHERE number = 1").fetchone()[0]
    for like, number in (("S01E01E02%", 1), ("S01E1015%", 101)):
        release = get_or_create_default_release(conn, episode_id=get_or_create_episode(conn, season_id, number))
        conn.execute("UPDATE media_file SET release_id = ? WHERE filename LIKE ?", (release, like))
    assert _held(library) == {1, 5, 101}

    library.index()

    assert _held(library) == {1, 2, 5, 1015}


def test_the_middle_of_a_file_on_another_disk_stays_held(library: _Library, tmp_path: Path) -> None:
    """A walk that meets no file of a span keeps every episode of it. Before: 11 of « 10 to 12 » was un-held."""
    conn = library.conn
    season_id, item_id = conn.execute("SELECT id, item_id FROM season WHERE number = 1").fetchone()
    ends = [get_or_create_episode(conn, season_id, number) for number in (10, 11, 12)]
    release = get_or_create_default_release(conn, episode_id=ends[0], episode_end_id=ends[2])
    conn.execute("UPDATE media_file SET release_id = ? WHERE filename LIKE 'S01E05%'", (release,))
    phantom = get_or_create_episode(conn, season_id, 40)
    row = SeasonRow(id=0, item_id=item_id, number=1, episode_count=1, has_poster=False, episodes_with_nfo=0)

    _upsert_seasons_and_episodes(conn, item_id, [(tmp_path / "nothing here", row)])

    assert {10, 11, 12} <= _held(library)
    assert conn.execute("SELECT 1 FROM episode WHERE id = ?", (phantom,)).fetchone() is None


@pytest.mark.parametrize(
    ("name", "span"),
    [
        ("S01E01E02E03 - Pilot.mkv", (1, 3)),
        ("S01E01E02-E04.mkv", (1, 4)),
        ("S01E02E01.mkv", (1, 2)),
        # 2 is not in the file: never said held.
        ("S01E01E03.mkv", (1, 1)),
        ("S01E1015-1016.mkv", (1015, 1016)),
        ("S01E1015-E1016 - Late.mkv", (1015, 1016)),
        ("S01E1050-1080p.mkv", (1050, 1050)),
        ("S01E05-1080p.mkv", (5, 5)),
        ("S01E01-2023.mkv", (1, 1)),
        ("S01E10158.mkv", None),
    ],
)
def test_a_name_gives_its_whole_span(name: str, span: tuple[int, int] | None) -> None:
    """The chained episodes and the numbers past 999, never a resolution nor a year."""
    assert parse_episode_span(name) == span
