"""Regression tests of the scraper's never-lose correction round: each one shown red first, then green.

A second root video goes only when each side of a proven merge held exactly one (R-1); a hidden file is no
root video; the newest of several root copies replaces an organised episode, once (R-3); an organised or
root name holding a further episode marker is of unknown coverage, never replaced nor removed (R-3, R-7);
a phantom-season file left unrenamed is said (R-8); a refused put-back keeps the older copy, said (R-3).
Every tree is real, under ``tmp_path``; the stubs are the filesystem's own refusals.
"""

from __future__ import annotations

import errno
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.conf.models.config import Config
from personalscraper.naming_patterns import NamingPatterns
from personalscraper.reports.reasons import StepReason, StepReasonCode
from tests._destruction_journal import RecordingJournal
from tests.conftest import LoggedEvents
from tests.scraper.test_scraper_never_lose import (  # noqa: F401 — fixtures
    _TMDB_ID,
    _codes,
    _forced,
    _nfo,
    _patch_transport,
    _root_payloads,
    _scraper,
    _show,
    _video,
)

# --- Finding 1: each side of the merge holds exactly one root video ----------------------------------------------


def test_a_proven_merge_that_brought_no_video_keeps_both_cuts_of_the_target(
    tmp_path: Path, mock_registry: MagicMock, test_config: Config
) -> None:
    """R-1: the target held two cuts and the merge brought none: both stay, ``SCRAPE_ROOT_VIDEOS_KEPT``.

    Before: any proven merge let every root video but the newest go: the Theatrical cut was removed.
    """
    movies = test_config.paths.staging_dir / "001-MOVIES"
    source = movies / "Gourou (2025)"
    target = movies / "Gourou (2026)"
    source.mkdir(parents=True)
    _nfo(source, "movie.nfo", _TMDB_ID)
    _video(target / "Gourou.Theatrical.mkv", b"THEATRICAL", 1_000_000)
    _video(target / "Gourou.Extended.mkv", b"EXTENDED", 2_000_000)
    _nfo(target, "Gourou.nfo", _TMDB_ID)

    result = _forced(_scraper(mock_registry, test_config, RecordingJournal()), source, "Gourou", 2026)

    assert _root_payloads(target) == {b"THEATRICAL", b"EXTENDED"}
    assert StepReasonCode.SCRAPE_ROOT_VIDEOS_KEPT in _codes(result)


def test_a_proven_merge_of_one_video_onto_two_keeps_all_three(
    tmp_path: Path, mock_registry: MagicMock, test_config: Config
) -> None:
    """R-1: one video brought onto a folder holding two: nothing tells which is the film twice: all stay."""
    movies = test_config.paths.staging_dir / "001-MOVIES"
    source = movies / "Gourou (2025)"
    target = movies / "Gourou (2026)"
    _video(source / "Gourou.1080p.mkv", b"BROUGHT", 3_000_000)
    _nfo(source, "movie.nfo", _TMDB_ID)
    _video(target / "Gourou.Theatrical.mkv", b"THEATRICAL", 1_000_000)
    _video(target / "Gourou.Extended.mkv", b"EXTENDED", 2_000_000)
    _nfo(target, "Gourou.nfo", _TMDB_ID)

    result = _forced(_scraper(mock_registry, test_config, RecordingJournal()), source, "Gourou", 2026)

    assert _root_payloads(target) == {b"BROUGHT", b"THEATRICAL", b"EXTENDED"}
    assert StepReasonCode.SCRAPE_ROOT_VIDEOS_KEPT in _codes(result)


def test_a_proven_merge_of_two_videos_onto_one_of_the_same_name_keeps_both(
    tmp_path: Path, mock_registry: MagicMock, test_config: Config
) -> None:
    """R-1: two cuts brought, one replacing its namesake: two remain, but the source held two: both stay."""
    movies = test_config.paths.staging_dir / "001-MOVIES"
    source = movies / "Gourou (2025)"
    target = movies / "Gourou (2026)"
    _video(source / "Gourou.Theatrical.mkv", b"THEATRICAL", 2_000_000)
    _video(source / "Gourou.Extended.mkv", b"EXTENDED", 3_000_000)
    _nfo(source, "movie.nfo", _TMDB_ID)
    _video(target / "Gourou.Theatrical.mkv", b"OLD THEATRICAL", 1_000_000)
    _nfo(target, "Gourou.nfo", _TMDB_ID)

    result = _forced(_scraper(mock_registry, test_config, RecordingJournal()), source, "Gourou", 2026)

    assert _root_payloads(target) == {b"THEATRICAL", b"EXTENDED"}
    assert StepReasonCode.SCRAPE_ROOT_VIDEOS_KEPT in _codes(result)


# --- Finding 2: a hidden file is no root video -------------------------------------------------------------------


@pytest.mark.parametrize("extra", ["._B.mkv", "B-sample.mkv"])
def test_a_sidecar_or_a_sample_is_no_root_video_after_a_proven_merge(
    tmp_path: Path, mock_registry: MagicMock, test_config: Config, extra: str
) -> None:
    """R-1: ``._B.mkv`` (newest) or a sample beside ``B.mkv``: not the film; the newest real video stays.

    One real video each side: the same film twice, the older goes; the extra file is neither counted nor
    removed. Before: the sidecar was counted, kept as the newest, and both real videos were removed.
    """
    movies = test_config.paths.staging_dir / "001-MOVIES"
    source = movies / "Gourou (2025)"
    target = movies / "Gourou (2026)"
    _video(source / "A.mkv", b"OLD", 1_000_000)
    _nfo(source, "movie.nfo", _TMDB_ID)
    _video(target / "B.mkv", b"NEW", 2_000_000)
    kept = _video(target / extra, b"EXTRA", 3_000_000)
    _nfo(target, "Gourou.nfo", _TMDB_ID)

    _forced(_scraper(mock_registry, test_config, RecordingJournal()), source, "Gourou", 2026)

    assert _root_payloads(target) == {b"NEW", b"EXTRA"}
    assert kept.read_bytes() == b"EXTRA"


# --- Finding 3: the newest of several root copies replaces the organised episode, once ---------------------------


def test_the_newest_of_two_root_copies_replaces_the_organised_episode_whatever_the_listing_order(
    tmp_path: Path, mock_registry: MagicMock, test_config: Config
) -> None:
    """R-3: two root copies of S01E01: the newest takes the organised file's place, the other stays at the root.

    Before: each root copy replaced the organised file in listing order: the newest was set aside and removed.
    """
    show = _show(tmp_path)
    organised_file = _video(show / "Saison 01" / "S01E01 - Pilot.mkv", b"ORG", 1_000_000)
    newer = _video(show / "Show.S01E01.720p.mkv", b"NEWROOT", 3_000_000)
    older = _video(show / "Show.S01E01.1080p.mkv", b"OLDROOT", 2_000_000)
    journal = RecordingJournal()

    _scraper(mock_registry, test_config, journal)._repair_season_dir(show)

    assert organised_file.read_bytes() == b"NEWROOT"
    assert not newer.exists()
    assert older.read_bytes() == b"OLDROOT"
    assert len([row for row in journal.rows if row["op"] == "delete"]) == 2  # one act: its intent, then its close


def test_an_appledouble_sidecar_at_the_root_never_replaces_an_organised_episode(
    tmp_path: Path, mock_registry: MagicMock, test_config: Config
) -> None:
    """R-3: ``._Show.S01E01.mkv``, the newest, at the root: no copy of the episode; nothing moves."""
    show = _show(tmp_path)
    organised_file = _video(show / "Saison 01" / "S01E01 - Pilot.mkv", b"ORG", 1_000_000)
    sidecar = _video(show / "._Show.S01E01.1080p.mkv", b"AD", 3_000_000)
    journal = RecordingJournal()

    _scraper(mock_registry, test_config, journal)._repair_season_dir(show)

    assert organised_file.read_bytes() == b"ORG"
    assert sidecar.read_bytes() == b"AD"
    assert journal.rows == []


def test_root_copies_whose_time_cannot_be_read_all_stay(
    tmp_path: Path, mock_registry: MagicMock, test_config: Config
) -> None:
    """R-3: the newest copy's ``stat`` answers EIO once listed: no order is proven, nothing replaces the episode.

    The stub is the filesystem's answer on that one file, on the read of the copies' times, after the listing
    (``is_file``) saw it.
    """
    show = _show(tmp_path)
    organised_file = _video(show / "Saison 01" / "S01E01 - Pilot.mkv", b"ORG", 1_000_000)
    first = _video(show / "Show.S01E01.1080p.mkv", b"ROOT A", 2_000_000)
    second = _video(show / "Show.S01E01.720p.mkv", b"ROOT B", 3_000_000)
    real_stat = Path.stat

    def _stat(self: Path, *args: object, **kwargs: object) -> object:
        # Only the read of the copies' times fails: the listing's ``is_file`` saw the file, then the disk erred.
        if self == second and sys._getframe(1).f_code.co_name == "_newest_root_copy":
            raise OSError(errno.EIO, "Input/output error")
        return real_stat(self, *args, **kwargs)  # type: ignore[arg-type]

    journal = RecordingJournal()
    with patch.object(Path, "stat", _stat):
        _scraper(mock_registry, test_config, journal)._repair_season_dir(show)

    assert organised_file.read_bytes() == b"ORG"
    assert (first.read_bytes(), second.read_bytes()) == (b"ROOT A", b"ROOT B")
    assert journal.rows == []


# --- Finding 4: a further episode marker makes the coverage unknown at R-3 and R-7 -------------------------------


def test_an_organised_double_with_a_further_marker_is_never_replaced_by_a_single(
    tmp_path: Path, mock_registry: MagicMock, test_config: Config
) -> None:
    """R-3: an organised ``S01E01 & E02`` and a root ``S01E01``: its coverage is unknown, both stay.

    Before: ``S01E01 & E02`` read as S01E01 alone, the same as the root single, which replaced it: E02 lost.
    """
    show = _show(tmp_path)
    double = _video(show / "Saison 01" / "S01E01 & E02 - Pilot.mkv", b"DOUBLE", 1_000_000)
    single = _video(show / "Show.S01E01.1080p.mkv", b"SINGLE", 2_000_000)
    journal = RecordingJournal()

    _scraper(mock_registry, test_config, journal)._repair_season_dir(show)

    assert double.read_bytes() == b"DOUBLE"
    assert single.read_bytes() == b"SINGLE"
    assert journal.rows == []


def test_an_older_root_double_with_a_further_marker_stays_beside_the_filed_single(tmp_path: Path) -> None:
    """R-7: ``Show.S01E01.E02`` and a newer ``Show.S01E01`` at the root: the double's coverage is unknown, it stays.

    Before: ``S01E01.E02`` read as S01E01 alone, inside the keeper's coverage: removed, E02 lost.
    """
    from personalscraper.scraper.existing_validator_repair import _dedup_and_move_root_episode

    show = _show(tmp_path)
    double = _video(show / "Show.S01E01.E02.mkv", b"DOUBLE", 1_000_000)
    single = _video(show / "Show.S01E01.FRENCH.720p.mkv", b"SINGLE", 2_000_000)

    _dedup_and_move_root_episode(
        show,
        1,
        1,
        [double, single],
        {(1, 1): {"title": "Pilot"}},
        NamingPatterns(),
        False,
        journal=RecordingJournal(),
    )

    assert double.read_bytes() == b"DOUBLE"
    assert (show / "Saison 01" / "S01E01 - Pilot.mkv").read_bytes() == b"SINGLE"


# --- Finding 6: R-8 says the file it leaves unrenamed ------------------------------------------------------------


def test_a_phantom_season_file_left_beside_a_renamed_episode_is_said(
    tmp_path: Path, mock_registry: MagicMock, test_config: Config
) -> None:
    """R-8 « with a reason »: S01E01 renamed, ``S05E02`` (no season 5) left unrenamed: the scrape names it.

    Before: a reason came only when no episode at all was renamed; one phantom file beside matched ones
    stayed at the root with a log line alone.
    """
    from tests.scraper.test_tv_service_write_collisions import _scrape

    show = tmp_path / "Fallout (2024)"
    show.mkdir()
    _video(show / "Fallout.S01E01.1080p.mkv", b"E01", 1_000_000)
    phantom = _video(show / "Fallout.S05E02.1080p.mkv", b"PHANTOM", 1_000_000)
    scraper = _scraper(mock_registry, test_config, RecordingJournal())

    result = _scrape(scraper, show)

    assert phantom.read_bytes() == b"PHANTOM"
    unmatched = [r for r in result.reasons if r.code is StepReasonCode.SCRAPE_EPISODES_UNMATCHED]
    assert unmatched == [StepReason(StepReasonCode.SCRAPE_EPISODES_UNMATCHED, {"files": [phantom.name]})]


# --- Finding 7: a refused put-back keeps the older copy, said ----------------------------------------------------


def test_a_refused_put_back_keeps_the_older_copy_and_the_next_repair_names_it(
    tmp_path: Path, mock_registry: MagicMock, test_config: Config, logged_events: LoggedEvents
) -> None:
    """R-3: the aside's removal is refused, then the root copy's way back too: the older copy stays, named.

    The two refusals are the filesystem's (EACCES), stubbed on the two calls only; the function under test is
    not. Before: the second refusal kept the aside's own put-back from running; nothing named the hidden copy.
    """
    show = _show(tmp_path)
    organised_file = _video(show / "Saison 01" / "S01E01 - Pilot.mkv", b"OLD", 1_000_000)
    root = _video(show / "Show.S01E01.1080p.mkv", b"NEW", 2_000_000)
    aside = show / "Saison 01" / ".replacing-S01E01 - Pilot.mkv"
    real_unlink, real_rename = Path.unlink, Path.rename

    def _unlink(self: Path, *args: object, **kwargs: object) -> None:
        if self == aside:
            raise OSError(errno.EACCES, "Permission denied")
        real_unlink(self, *args, **kwargs)  # type: ignore[arg-type]

    def _rename(self: Path, target: object) -> Path:
        if self == organised_file and Path(str(target)) == root:
            raise OSError(errno.EACCES, "Permission denied")
        return real_rename(self, target)  # type: ignore[arg-type]

    scraper = _scraper(mock_registry, test_config, RecordingJournal())
    with patch.object(Path, "unlink", _unlink), patch.object(Path, "rename", _rename), logged_events() as events:
        scraper._repair_season_dir(show)

    kept = {p.read_bytes() for p in (show / "Saison 01").iterdir()}
    assert {b"OLD", b"NEW"} <= kept, "neither copy is lost"
    assert any(e["event"] == "replace_put_back_failed" for e in events)

    with logged_events() as again:
        scraper._repair_season_dir(show)

    assert [e["aside"] for e in again if e["event"] == "replace_aside_found"] == [str(aside)]
    assert aside.read_bytes() == b"OLD"
