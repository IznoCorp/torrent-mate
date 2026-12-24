"""An empty coverage never lets a library repair delete or replace a file (row 930).

The two repairs that remove a copy of an episode, the root duplicate removal (R-7,
``_dedup_and_move_root_episode``) and the organised-episode replacement (R-3,
``_replace_organised_episode``), compare dispatch's coverage of the two names. An empty coverage is a
name no reader parses: what it holds is unknown, and the file is kept. Before, ``set() <= set()`` let
the removal through: on a year-numbered season (``S1946E14``, which dispatch did not read) and on any
name nothing parses. Titles are invented; the year-season names keep the production shape.
"""

from __future__ import annotations

from pathlib import Path

from personalscraper.naming_patterns import NamingPatterns
from personalscraper.scraper.existing_validator import _replace_organised_episode
from personalscraper.scraper.existing_validator_repair import _dedup_and_move_root_episode
from tests._destruction_journal import RecordingJournal
from tests.scraper.test_scraper_never_lose import _show, _video


def test_r7_an_older_year_season_double_stays_beside_the_filed_single(tmp_path: Path) -> None:
    """``Show.S1946E14E15`` and a newer ``Show.S1946E14`` at the root: the double stays, E15 with it.

    Before: neither name read an episode, the empty coverages compared as covered, the double was removed.
    """
    show = _show(tmp_path)
    double = _video(show / "Show.S1946E14E15.mkv", b"DOUBLE", 1_000_000)
    single = _video(show / "Show.S1946E14.1080p.mkv", b"SINGLE", 2_000_000)

    _dedup_and_move_root_episode(
        show,
        1946,
        14,
        [double, single],
        {(1946, 14): {"title": "Invented Title"}},
        NamingPatterns(),
        False,
        journal=RecordingJournal(),
    )

    assert double.read_bytes() == b"DOUBLE"
    assert (show / "Saison 1946" / "S1946E14 - Invented Title.mkv").read_bytes() == b"SINGLE"


def test_r7_an_older_copy_no_reader_parses_is_kept(tmp_path: Path) -> None:
    """A newer ``Show.S01E05`` and an older file whose name nothing parses: the older file stays.

    Before: its empty coverage was a subset of the keeper's, and it was removed.
    """
    show = _show(tmp_path)
    unparsed = _video(show / "Invented Title part five.mkv", b"UNPARSED", 1_000_000)
    keeper = _video(show / "Show.S01E05.1080p.mkv", b"KEEPER", 2_000_000)
    journal = RecordingJournal()

    _dedup_and_move_root_episode(
        show,
        1,
        5,
        [unparsed, keeper],
        {(1, 5): {"title": "Invented Title"}},
        NamingPatterns(),
        False,
        journal=journal,
    )

    assert unparsed.read_bytes() == b"UNPARSED"
    assert (show / "Saison 01" / "S01E05 - Invented Title.mkv").read_bytes() == b"KEEPER"
    assert journal.rows == []


def test_r3_an_organised_year_season_double_is_never_replaced_by_a_single(tmp_path: Path) -> None:
    """An organised ``S1946E14E15`` and a root ``Show.S1946E14``: nothing is touched.

    Before: both coverages read empty, compared equal, and the single replaced the double: E15 lost.
    """
    show = _show(tmp_path)
    double = _video(show / "Saison 1946" / "S1946E14E15 - Invented Title.mkv", b"DOUBLE", 1_000_000)
    single = _video(show / "Show.S1946E14.1080p.mkv", b"SINGLE", 2_000_000)
    journal = RecordingJournal()

    replaced = _replace_organised_episode(double, single, show, journal, dry_run=False)

    assert replaced is False
    assert double.read_bytes() == b"DOUBLE"
    assert single.read_bytes() == b"SINGLE"
    assert journal.rows == []


def test_r3_an_organised_file_no_reader_parses_is_never_replaced(tmp_path: Path) -> None:
    """An organised file and a root file whose names nothing parses: nothing is touched.

    Before: two empty coverages compared equal and the root file replaced the organised one.
    """
    show = _show(tmp_path)
    organised = _video(show / "Saison 01" / "Invented Title part five.mkv", b"ORGANISED", 1_000_000)
    root = _video(show / "Invented Title part five.1080p.mkv", b"ROOT", 2_000_000)
    journal = RecordingJournal()

    replaced = _replace_organised_episode(organised, root, show, journal, dry_run=False)

    assert replaced is False
    assert organised.read_bytes() == b"ORGANISED"
    assert root.read_bytes() == b"ROOT"
    assert journal.rows == []
