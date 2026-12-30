"""A filed film's correction that does not finish leaves the film whole under one identity, with a way to finish it.

The replay of 2026-12-29: the new sheet could not be written over a directory of its name. The folder kept the new
film's name over the former one's files and sheet, the index dropped it, « Relancer » looked for the former name and
closed the journey, and « Corriger » found no journey. The scrape runs for real over real folders and stores.
"""

from __future__ import annotations

import errno
import itertools
import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from personalscraper.acquire.store import build_acquire_store
from personalscraper.app.accounts.rights import Right
from personalscraper.app.decisions.staged_medium import DecisionMedia
from personalscraper.app.trackers.corrected import CorrectedMediaRead
from personalscraper.app.trackers.downloads import DownloadsRead
from personalscraper.app.trackers.media_cross_seed import MediaCrossSeedRead
from personalscraper.app.trackers.pairs import PairsRead
from personalscraper.app.tunnels.blocks import DETAIL_STEP_REASON
from personalscraper.app.tunnels.closures import VanishedTunnels
from personalscraper.app.tunnels.decisions import DecisionService
from personalscraper.app.tunnels.folder_mark import mark_of
from personalscraper.app.tunnels.model import (
    BlockReason,
    ClosureReason,
    Rung,
    Tunnel,
    TunnelId,
    TunnelState,
)
from personalscraper.app.tunnels.plex import held_key, held_keys, held_title
from personalscraper.app.tunnels.read_model import CardReads, CardRequester, RequesterVia
from personalscraper.app.tunnels.service import TunnelService
from personalscraper.app.tunnels.steps import TunnelRunContext, TunnelRunOutcome, run_tunnel
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.http_v1.models.cards import QueueCardModel
from personalscraper.http_v1.models.decisions import SettledDecisionModel
from personalscraper.io_utils import atomic_write_text
from tests.dispatch.test_filing_precedence import config, disk
from tests.fixtures.acquire_rows import file_journey
from tests.unit.app.trackers.read_fixtures import FakeClient, Session, config_with, entry
from tests.unit.app.tunnels.test_card_reads import (
    OWNER,
    FakeAcquisitions,
    FakeDownloads,
    FakeFolders,
    _actor,
)
from tests.unit.app.tunnels.test_corrected_identity import _CHOSEN, _FORMER, _HASH, _Chain, _ids_said, chain
from tests.unit.app.tunnels.test_decisions import _SYSTEM

__all__ = ["chain", "config", "disk"]

_B = TunnelId("b")
_NEW = "Winter Harbour (2021)"


class _Correction:
    """A filed film, and the journey that corrects it into another."""

    def __init__(self, film: _Chain) -> None:
        """File the film, then choose another for it.

        Args:
            film: What stages and files it.
        """
        self.film = film
        self.at = _B
        self._clock = itertools.count(3000).__next__
        film.identify(_FORMER, "Autumn Quarry", "2018-03-02")
        assert film.climb() is TunnelRunOutcome.DONE
        self.former = film.folder
        (self.former / "Autumn Quarry.fr.srt").write_bytes(b"subtitle")
        # Heavier than a sheet, as a film is: it is what proves the folder on the disk.
        (self.former / "Autumn Quarry.mkv").write_bytes(b"\x00" * 100_000)
        self.renamed = self.former.with_name(_NEW)
        #: Where the new film's sheet goes: a directory there refuses it.
        self.obstacle = "Winter Harbour.nfo"
        (self.former / self.obstacle).mkdir()
        film.identify_filed(_CHOSEN, "Winter Harbour", "2021-05-04")
        journey = Tunnel(
            id=_B, created_at=2000, updated_at=2000, staging_path=str(self.former), filed_path=str(self.former)
        )
        journey.media_key = f"tmdb:{_FORMER}"
        journey.advance(Rung.SCRAPE, 2000)
        journey.block(BlockReason.IDENTITY_PENDING, {}, 2000)
        film.store.tunnels.save(journey)

    @property
    def journey(self) -> Tunnel:
        """The correction under way, as the store holds it."""
        journey = self.film.store.tunnels.get(self.at)
        assert journey is not None
        return journey

    def run(self) -> TunnelRunOutcome:
        """« Relancer »: resume the correction and run it.

        Returns:
            How it ended.
        """
        journey = self.journey
        if journey.state is TunnelState.BLOCKED:
            journey.resume(self._clock())
            self.film.store.tunnels.save(journey)
        context = TunnelRunContext(
            tunnels=self.film.store.tunnels,
            kernels={Rung.SCRAPE: self.film.kernels().scrape},
            data_dir=self.film.config.paths.data_dir,
            event_bus=EventBus(),
            clock=self._clock,
            writer_running=lambda: False,
        )
        return run_tunnel(self.at, context)

    def choose_again(self, folder: Path) -> None:
        """« Corriger » again, for the film it was: a journey of its own takes over.

        Args:
            folder: The folder the decision is on.
        """
        decision = self.film.decisions.upsert(folder, "movie", "x", None, "mid_band", "[]", None)
        assert decision is not None
        decisions = DecisionService(
            db_path=self.film.config.app_db_path,
            store=self.film.store,
            tunnels=self.service(),
            search=lambda *_asked: [],
            staging_root=self.film.config.paths.staging_dir,
            bus=EventBus(),
            clock=lambda: 4000.0,
            new_id=lambda: TunnelId("c"),
        )
        decisions.resolve(_SYSTEM, str(decision), "tmdb", _FORMER, via="search_override")
        self.at = TunnelId("c")

    def listed(self) -> list[str]:
        """The folders of the media the library lists.

        Returns:
            Them.
        """
        index = self.film.config.indexer.db_path
        assert index is not None
        with closing(sqlite3.connect(index)) as conn:
            return [
                row[0]
                for row in conn.execute(
                    "SELECT a.value FROM media_item i JOIN item_attribute a ON a.item_id = i.id"
                    " WHERE a.key = 'dispatch_path'"
                )
            ]

    def service(self) -> TunnelService:
        """The journeys' service over the same store.

        Returns:
            It.
        """
        return TunnelService(store=self.film.store, event_bus=EventBus(), clock=lambda: 4000.0)


@pytest.fixture
def correction(chain: Callable[[str], _Chain]) -> _Correction:
    """A filed film whose correction cannot write the new sheet.

    Args:
        chain: What stages a film.

    Returns:
        It.
    """
    return _Correction(chain("movie"))


def _names(folder: Path) -> set[str]:
    """The files of a folder.

    Args:
        folder: The folder.

    Returns:
        Their names.
    """
    return {one.name for one in folder.iterdir() if one.is_file()}


def test_a_correction_whose_sheet_is_not_written_leaves_the_film_as_it_was(correction: _Correction) -> None:
    """The folder has its name back with its files: the sheet, the journey, the decision and the disk name one film."""
    before = _names(correction.former)

    assert correction.run() is TunnelRunOutcome.BLOCKED

    assert not correction.renamed.exists()
    assert _names(correction.former) == before
    assert _ids_said_by_files(correction.former) == {str(_FORMER)}
    assert correction.listed() == [str(correction.former)]
    journey = correction.journey
    assert (journey.block_reason, journey.staging_path, journey.filed_path, journey.folder_mark) == (
        BlockReason.STEP_ERROR,
        str(correction.former),
        str(correction.former),
        None,
    )


def _ids_said_by_files(folder: Path) -> set[str]:
    """The ids the sheets of a folder name, a directory of that name left out.

    Args:
        folder: The folder.

    Returns:
        Them.
    """
    obstacle = folder / "Winter Harbour.nfo"
    aside = obstacle.rename(folder / "aside") if obstacle.is_dir() else None
    try:
        return _ids_said(folder)
    finally:
        if aside is not None:
            aside.rename(obstacle)


def test_the_relaunch_finishes_the_correction(correction: _Correction) -> None:
    """What stopped it gone, « Relancer » makes the film the one chosen, and the library lists it."""
    correction.run()
    (correction.former / correction.obstacle).rmdir()

    assert correction.run() is TunnelRunOutcome.DONE

    assert not correction.former.exists()
    assert _ids_said(correction.renamed) == {str(_CHOSEN)}
    assert {"Winter Harbour.mkv", "Winter Harbour.fr.srt"} <= _names(correction.renamed)
    assert (correction.journey.staging_path, correction.journey.filed_path) == (str(correction.renamed),) * 2
    assert str(correction.renamed) in correction.listed()
    assert correction.journey.folder_mark is None


@pytest.mark.parametrize("sheet", [False, True], ids=["before the sheet", "after the sheet"])
def test_a_correction_killed_once_the_folder_is_renamed_is_finished_after_the_restart(
    correction: _Correction, monkeypatch: pytest.MonkeyPatch, sheet: bool
) -> None:
    """The process dies with the folder under its new name: the relaunch finds it by the disk's own proof."""
    (correction.former / correction.obstacle).rmdir()
    _killed_at(correction, monkeypatch, "remove_former_medium" if sheet else "settle_root_videos")
    assert correction.renamed.is_dir() and not correction.former.exists()
    assert correction.journey.staging_path == str(correction.former)

    assert correction.run() is TunnelRunOutcome.DONE

    assert not correction.former.exists()
    assert _ids_said(correction.renamed) == {str(_CHOSEN)}
    assert correction.journey.filed_path == str(correction.renamed)


def test_a_correction_killed_then_chosen_again_finds_its_folder(
    correction: _Correction, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The journey « Corriger » opens takes the proof over: it would else close on files said absent."""
    _killed_at(correction, monkeypatch, "settle_root_videos")
    journey = correction.journey
    journey.block(BlockReason.STEP_ERROR, {}, 3500)  # what the supervisor does of a worker that died
    correction.film.store.tunnels.save(journey)

    correction.choose_again(correction.former)
    assert correction.run() is TunnelRunOutcome.DONE

    assert correction.former.is_dir() and not correction.renamed.exists()
    assert _ids_said_by_files(correction.former) == {str(_FORMER)}


def test_a_correction_whose_folder_nothing_proves_is_never_said_gone(
    correction: _Correction, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Killed, then moved away by hand: the journey waits and says it does not know, and the watch does not close it."""
    _killed_at(correction, monkeypatch, "settle_root_videos")
    correction.renamed.rename(tmp_path / "away")

    assert correction.run() is TunnelRunOutcome.BLOCKED

    blocked = correction.journey
    assert blocked.block_reason is BlockReason.STEP_ERROR and blocked.folder_mark is not None
    assert not _watch(correction).folder_gone(blocked)


def _killed_at(correction: _Correction, monkeypatch: pytest.MonkeyPatch, step: str) -> None:
    """Run the correction in a process killed at a step: nothing it would do on its way out is done.

    Args:
        correction: The correction.
        monkeypatch: The test's monkeypatch.
        step: The function of the film's scrape it dies in.
    """

    def dies(*_heard: object, **_said: object) -> None:
        """End the process.

        Raises:
            SystemExit: Always.
        """
        raise SystemExit(137)

    with monkeypatch.context() as dying:
        dying.setattr("personalscraper.scraper._film_subtitles.NamesGiven.give_back", lambda _self: None)
        dying.setattr(f"personalscraper.scraper.movie_service.{step}", dies)
        with pytest.raises(SystemExit):
            correction.run()


def _watch(correction: _Correction) -> VanishedTunnels:
    """The watch that closes the journeys whose folder left.

    Args:
        correction: The correction.

    Returns:
        It.
    """
    return VanishedTunnels(
        tunnels=correction.film.store.tunnels,
        event_bus=EventBus(),
        data_dir=correction.film.config.paths.data_dir,
        writer_running=lambda: False,
        clock=lambda: 5000.0,
        mounted=lambda _volume: True,
    )


def _stranded(correction: _Correction) -> Tunnel:
    """Leave the correction as an earlier version did: the folder renamed, the journey closed on the former name.

    Args:
        correction: The correction.

    Returns:
        The journey.
    """
    correction.former.rename(correction.renamed)
    correction.film.decisions.follow(correction.former, correction.renamed)
    journey = correction.journey
    journey.resume(2100)
    journey.advance(Rung.SCRAPE, 2100)
    journey.filed_path = str(correction.renamed)
    journey.block(BlockReason.STEP_ERROR, {"error": "scrape failed: no sheet"}, 2101)
    journey.resume(2102)
    journey.close(ClosureReason.FILES_ABSENT, None, 2103)
    correction.film.store.tunnels.save(journey)
    return journey


def test_a_correction_an_earlier_version_stranded_waits_again(correction: _Correction) -> None:
    """« Carrie au bal du diable (1976) » on dev: closed over files that are there. It waits, and can be finished."""
    _stranded(correction)

    assert correction.service().take_up_stranded_corrections(_SYSTEM) == 1

    journey = correction.journey
    assert (journey.state, journey.block_reason, journey.closure_reason) == (
        TunnelState.BLOCKED,
        BlockReason.STEP_ERROR,
        None,
    )
    assert (journey.staging_path, journey.filed_path) == (str(correction.renamed),) * 2
    assert journey.block_details["error"] == "scrape failed: no sheet"
    assert correction.service().take_up_stranded_corrections(_SYSTEM) == 0
    (correction.renamed / correction.obstacle).rmdir()
    assert correction.run() is TunnelRunOutcome.DONE
    assert _ids_said(correction.renamed) == {str(_CHOSEN)}


def test_a_stranded_correction_is_finished_by_choosing_the_film_it_is(correction: _Correction) -> None:
    """The obstacle still there, the former film is chosen again: the folder takes its name back and is listed."""
    _stranded(correction)
    correction.service().take_up_stranded_corrections(_SYSTEM)
    correction.choose_again(correction.renamed)

    assert correction.run() is TunnelRunOutcome.DONE

    assert correction.former.is_dir() and not correction.renamed.exists()
    assert _ids_said_by_files(correction.former) == {str(_FORMER)}
    assert str(correction.former) in correction.listed()


@pytest.mark.parametrize("case", ["folder gone", "former there", "filed again since"])
def test_a_closed_correction_is_left_closed_where_nothing_was_stranded(correction: _Correction, case: str) -> None:
    """Only a folder that is there under the new name, and that no later journey took, waits again."""
    journey = _stranded(correction)
    if case == "folder gone":
        correction.renamed.rename(correction.renamed.with_name("elsewhere"))
    elif case == "former there":
        correction.former.mkdir()
    else:
        later = Tunnel(id=TunnelId("later"), created_at=journey.created_at + 1, updated_at=2200)
        later.advance(Rung.DISPATCH, 2200)
        later.filing_complete(str(correction.renamed), 2200)
        later.done(2201)
        correction.film.store.tunnels.save(later)

    assert correction.service().take_up_stranded_corrections(_SYSTEM) == 0
    assert correction.journey.state is TunnelState.CLOSED


def test_a_refused_correction_closes_with_its_film(correction: _Correction) -> None:
    """The film deleted, its card said for ever that the new name is taken."""
    correction.run()
    away = correction.former.rename(correction.former.with_name("deleted"))

    assert correction.service().library_folder_deleted(str(correction.former)) == 1
    assert correction.journey.closure_reason is ClosureReason.FILES_ABSENT
    assert away.is_dir()


def test_the_watch_closes_a_refused_correction_whose_film_left(correction: _Correction) -> None:
    """Deleted outside the application, the film takes its card with it too; one still there keeps it."""
    correction.run()
    watch = _watch(correction)
    assert not watch.folder_gone(correction.journey)

    correction.former.rename(correction.former.with_name("deleted"))

    assert watch.folder_gone(correction.journey)
    assert correction.journey.state is TunnelState.CLOSED


def test_a_folder_whose_former_name_was_taken_meanwhile_keeps_the_new_one(
    correction: _Correction, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing is renamed over what took the name; the journey and the decision stand where the film is."""
    from personalscraper.scraper import movie_service

    real = movie_service.settle_root_videos

    def taken(*heard: Any, **said: Any) -> Any:
        """Give the former name to another folder while the scrape works.

        Args:
            *heard: What the scrape gives.
            **said: Idem.

        Returns:
            What the scrape is answered.
        """
        correction.former.mkdir()
        (correction.former / "other.mkv").write_bytes(b"other")
        return real(*heard, **said)

    monkeypatch.setattr(movie_service, "settle_root_videos", taken)

    assert correction.run() is TunnelRunOutcome.BLOCKED

    assert _names(correction.former) == {"other.mkv"}
    assert "Autumn Quarry.mkv" in _names(correction.renamed)
    journey = correction.journey
    assert (journey.staging_path, journey.filed_path) == (str(correction.renamed),) * 2


def test_a_folder_whose_records_cannot_follow_back_keeps_the_new_name(
    correction: _Correction, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The seeding records name the folder where it is, or it is not renamed: they would lose what it owes."""
    from personalscraper.acquire.store import ConcreteAcquireStore

    seed = type(correction.film.acquire.seed)
    assert isinstance(correction.film.acquire, ConcreteAcquireStore)
    real = seed.moving_filed

    def refused(self: Any, old: Path, new: Path) -> Any:
        """Refuse the way back only.

        Args:
            self: The records.
            old: The folder.
            new: Its new name.

        Returns:
            The transaction, for the way in.

        Raises:
            sqlite3.OperationalError: On the way back.
        """
        if new == correction.former:
            raise sqlite3.OperationalError("database is locked")
        return real(self, old, new)

    monkeypatch.setattr(seed, "moving_filed", refused)

    assert correction.run() is TunnelRunOutcome.BLOCKED

    assert correction.renamed.is_dir() and not correction.former.exists()
    assert (correction.journey.staging_path, correction.journey.filed_path) == (str(correction.renamed),) * 2


def test_a_film_no_category_takes_is_not_said_corrected(
    correction: _Correction, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing was written for it: the journey says so, over the film as it was."""
    monkeypatch.setattr("personalscraper.scraper.scraper.Scraper._classify_item", lambda *_heard, **_said: None)

    assert correction.run() is TunnelRunOutcome.BLOCKED

    journey = correction.journey
    assert (journey.block_reason, journey.media_key) == (BlockReason.STEP_ERROR, f"tmdb:{_FORMER}")
    assert correction.former.is_dir() and not correction.renamed.exists()


def test_a_sheet_that_cannot_be_placed_leaves_nothing_beside_it(tmp_path: Path) -> None:
    """Its own temporary goes when the target refuses it; what refused stays as it is."""
    target = tmp_path / "Winter Harbour.nfo"
    target.mkdir()

    with pytest.raises(OSError):
        atomic_write_text(target, "<movie/>")

    assert list(tmp_path.iterdir()) == [target]


def test_a_folder_that_holds_the_film_is_never_renamed_for_it(
    correction: _Correction, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The film's folder was put whole in another film's by hand: that one is not the journey's to rename."""
    _killed_at(correction, monkeypatch, "settle_root_videos")
    host = correction.former.with_name("Another Film (1999)")
    host.mkdir()
    correction.renamed.rename(host / correction.renamed.name)

    assert correction.run() is TunnelRunOutcome.BLOCKED

    assert (host / correction.renamed.name / "Autumn Quarry.mkv").is_file()
    assert not correction.former.exists()


def test_a_correction_killed_past_its_sheet_stands_on_the_new_name_even_if_the_relaunch_fails(
    correction: _Correction, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only the new film's sheet is left: the folder, the journey and the library name that film."""
    (correction.former / correction.obstacle).rmdir()
    _killed_at(correction, monkeypatch, "remove_former_medium")
    assert _ids_said(correction.renamed) == {str(_CHOSEN)}

    def unreachable(*_heard: object, **_said: object) -> None:
        """Fail before the scrape begins.

        Raises:
            OSError: Always.
        """
        raise OSError("no provider")

    monkeypatch.setattr("personalscraper.app.tunnels.kernels.EngineKernels._scraped", unreachable)

    assert correction.run() is TunnelRunOutcome.BLOCKED

    assert not correction.former.exists()
    journey = correction.journey
    assert (journey.staging_path, journey.filed_path) == (str(correction.renamed),) * 2
    assert correction.listed() == [str(correction.renamed)]


def test_a_correction_whose_video_keeps_its_name_ends_on_one_folder(
    correction: _Correction, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The video's rename refused, the film is the one chosen all the same: no folder without a film is left beside."""
    (correction.former / correction.obstacle).rmdir()
    monkeypatch.setattr("personalscraper.scraper.movie_service.rename_video", lambda video, _new, _result: video)

    assert correction.run() is TunnelRunOutcome.DONE

    assert [one.name for one in correction.former.parent.iterdir()] == [_NEW]
    assert _ids_said(correction.renamed) == {str(_CHOSEN)}
    assert {"Autumn Quarry.mkv", "Autumn Quarry.fr.srt"} <= _names(correction.renamed)
    assert (correction.journey.staging_path, correction.journey.filed_path) == (str(correction.renamed),) * 2
    assert correction.listed() == [str(correction.renamed)]


def test_a_correction_whose_video_keeps_its_name_and_whose_sheet_fails_goes_back_whole(
    correction: _Correction, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The subtitles given back first, the folder still goes back when the sheet is refused after."""
    before = _names(correction.former)
    monkeypatch.setattr("personalscraper.scraper.movie_service.rename_video", lambda video, _new, _result: video)

    assert correction.run() is TunnelRunOutcome.BLOCKED

    assert [one.name for one in correction.former.parent.iterdir()] == [correction.former.name]
    assert _names(correction.former) == before


@pytest.mark.parametrize("said", [_FORMER, _CHOSEN], ids=["the former sheet", "the new sheet"])
@pytest.mark.parametrize("sheet", ["Autumn Quarry.nfo", "tvshow.nfo"], ids=["film", "show"])
def test_a_folder_found_after_a_kill_is_named_by_the_medium_its_sheet_says(
    correction: _Correction, sheet: str, said: int
) -> None:
    """Two media of one title and two years: the sheet's name is the same, only its identity tells them apart."""
    remake = correction.former.with_name("Autumn Quarry (1950)")
    journey = correction.journey
    journey.folder_mark = mark_of(correction.former)
    for one in correction.former.glob("*.nfo"):
        if one.is_file():
            one.unlink()
    root = "tvshow" if sheet == "tvshow.nfo" else "movie"
    (correction.former / sheet).write_text(
        f'<{root}><title>Autumn Quarry</title><uniqueid type="tmdb" default="true">{said}</uniqueid></{root}>'
    )
    correction.former.rename(remake)

    found = correction.film.kernels()._staged(journey, correction.former)

    expected = correction.former if said == _FORMER else remake
    assert found == expected
    assert [one.name for one in correction.former.parent.iterdir()] == [expected.name]
    assert (journey.staging_path, journey.filed_path) == (str(expected),) * 2


def test_one_unreadable_folder_does_not_keep_the_others_stranded(
    correction: _Correction, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It is left for a later look, and the supervisor's loop goes on."""
    journey = _stranded(correction)
    unreadable = Tunnel(id=TunnelId("u"), created_at=2500, updated_at=2500, staging_path="/x/Old (1999)")
    unreadable.filed_path = "/x/Unreadable (2000)"
    unreadable.advance(Rung.SCRAPE, 2500)
    unreadable.close(ClosureReason.FILES_ABSENT, None, 2501)
    correction.film.store.tunnels.save(unreadable)
    real = Path.is_dir

    def is_dir(path: Path, **options: Any) -> bool:
        """Refuse to say of the unreadable folder.

        Args:
            path: The folder.
            **options: What the caller asks.

        Returns:
            Whether it is one.

        Raises:
            PermissionError: For the unreadable one.
        """
        if path.name == "Unreadable (2000)":
            raise PermissionError(13, "Permission denied", str(path))
        return real(path, **options)

    monkeypatch.setattr(Path, "is_dir", is_dir)

    assert correction.service().take_up_stranded_corrections(_SYSTEM) == 1
    assert correction.journey.id == journey.id and correction.journey.state is TunnelState.BLOCKED


def test_a_store_that_does_not_answer_never_stops_the_supervisors_look(
    correction: _Correction, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The look is made again at the next cycle; raised, thirty in a row would stop the supervisor."""

    def locked(_self: object) -> list[Tunnel]:
        """Answer nothing.

        Raises:
            sqlite3.OperationalError: Always.
        """
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(type(correction.film.store.tunnels), "stranded_corrections", locked)

    assert correction.service().take_up_stranded_corrections(_SYSTEM) == 0


def _stop_on_the_former_sheet(correction: _Correction, monkeypatch: pytest.MonkeyPatch) -> None:
    """Run the correction with the former film's sheet protected: it stops with the new one written.

    Args:
        correction: The correction.
        monkeypatch: Protects the sheet, for this run alone.
    """
    (correction.former / correction.obstacle).rmdir()
    unlink = Path.unlink

    def denied(path: Path, missing_ok: bool = False) -> None:
        """Refuse to remove the former film's sheet, as a protected file is.

        Args:
            path: The file.
            missing_ok: As ``Path.unlink`` takes it.

        Raises:
            PermissionError: For that sheet.
        """
        if path.name == "Autumn Quarry.nfo":
            raise PermissionError(errno.EACCES, "Permission denied", str(path))
        unlink(path, missing_ok=missing_ok)

    with monkeypatch.context() as protected:
        protected.setattr(Path, "unlink", denied)
        assert correction.run() is TunnelRunOutcome.BLOCKED


def _served(correction: _Correction) -> tuple[QueueCardModel, SettledDecisionModel]:
    """What the interface is served of the correction, wired as the composition root wires it.

    Args:
        correction: The correction.

    Returns:
        Its card, and its settled decision.
    """
    film = correction.film
    reads = CardReads(
        film.store.tunnels,
        FakeAcquisitions(),
        FakeDownloads(),
        FakeFolders(),
        owner=CardRequester(OWNER, "Owner", RequesterVia.QBITTORRENT),
        staging_root=film.config.paths.staging_dir,
        held_title=held_title,
        held_key=held_key,
    )
    queue = reads.queue(_actor(OWNER))
    [card] = [one for one in (*queue.blocked, *queue.arrivals) if one.journey_id == correction.at]
    media = DecisionMedia(
        film.store.tunnels,
        FakeFolders(),
        staging_root=film.config.paths.staging_dir,
        held_key=held_key,
        held_keys=held_keys,
    )
    decisions = DecisionService(
        db_path=film.config.app_db_path,
        store=film.store,
        tunnels=correction.service(),
        search=lambda *_asked: [],
        staging_root=film.config.paths.staging_dir,
        bus=EventBus(),
    )
    # The latest: the film's own identification stays beside the correction's.
    [settled, *_former] = decisions.read(_actor(OWNER, Right.PIPELINE_CONTROL)).settled
    return QueueCardModel.from_card(card), SettledDecisionModel.from_settled(settled, media.places([settled.folder]))


def test_a_correction_stopped_past_its_new_sheet_leads_to_the_film_the_library_holds(
    correction: _Correction, monkeypatch: pytest.MonkeyPatch
) -> None:
    """« Voir la fiche » opened the former film: neither « Corriger » nor « Supprimer » on its sheet."""
    _stop_on_the_former_sheet(correction, monkeypatch)

    card, decision = _served(correction)

    assert correction.listed() == [str(correction.renamed)]
    assert (card.title, card.ids) == ("Winter Harbour", {"tmdb": _CHOSEN})
    # THE SHEET OF THE FILM CHOSEN CORRECTS IT AGAIN: its decision is no longer said « not applied ».
    assert decision.choice is not None and int(decision.choice.id) == _CHOSEN
    assert "held_as" not in decision.model_fields_set
    # The journey itself keeps the former key: the relaunch compares it to know the folder was corrected.
    assert correction.journey.media_key == f"tmdb:{_FORMER}"


def test_a_correction_whose_sheet_was_not_written_still_leads_to_the_former_film(correction: _Correction) -> None:
    """The witness: the library holds the former film, whose sheet the card and the decision name."""
    assert correction.run() is TunnelRunOutcome.BLOCKED

    card, decision = _served(correction)

    assert card.ids == {"tmdb": _FORMER}
    assert decision.held_as is not None and decision.held_as.id == _FORMER
    assert "applying" not in decision.model_fields_set

    # Relaunched, it is on its way again: nothing says it is refused.
    journey = correction.journey
    journey.resume(9_000.0)
    correction.film.store.tunnels.save(journey)
    assert _served(correction)[1].applying is True


@pytest.mark.parametrize(
    ("sheet", "former", "expected"),
    [
        ("<uniqueid type='tvdb'>20</uniqueid><uniqueid type='tmdb'>2</uniqueid>", "tvdb:10", "tvdb:20"),
        ("<uniqueid type='tvdb'>10</uniqueid><uniqueid type='tmdb'>1</uniqueid>", "tmdb:1", "tmdb:1"),
        ("<uniqueid type='tmdb'>2</uniqueid>", None, "tmdb:2"),
        ("", "tvdb:10", "tvdb:10"),
    ],
    ids=["another_show", "still_the_former", "no_key_yet", "no_id"],
)
def test_a_show_s_folder_is_the_show_its_own_sheet_names(
    tmp_path: Path, sheet: str, former: str | None, expected: str
) -> None:
    """Its episodes were said « Hors médiathèque » on the former show's sheet, the library holding them all.

    Args:
        tmp_path: The folder.
        sheet: The ids its ``tvshow.nfo`` holds.
        former: The key its journey carries.
        expected: The key served.
    """
    (tmp_path / "tvshow.nfo").write_text(f"<tvshow><title>X</title>{sheet}</tvshow>", encoding="utf-8")

    assert held_key(tmp_path, former) == expected


def test_a_former_sheet_that_cannot_be_removed_is_said_and_the_relaunch_ends_the_correction(
    correction: _Correction, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its card said the step alone, and a relaunch no more; the disk writable again, « Relancer » finishes."""
    _stop_on_the_former_sheet(correction, monkeypatch)

    said = json.loads(str(correction.journey.block_details[DETAIL_STEP_REASON]))
    assert (said["code"], said["params"]["cause"]) == ("step.scrape.former_left", "denied")
    assert "Autumn Quarry.nfo" in _names(correction.renamed)

    assert correction.run() is TunnelRunOutcome.DONE
    assert _ids_said(correction.renamed) == {str(_CHOSEN)}
    assert "Autumn Quarry.nfo" not in _names(correction.renamed)


class _Trackers:
    """What Trackers and a sheet's cross-seed block read of the film's torrent, wired as the application wires them."""

    def __init__(self, correction: _Correction) -> None:
        """Wire them over the correction's stores.

        Args:
            correction: The correction.
        """
        tunnels, config = correction.film.store.tunnels, config_with(correction.film.config)
        #: The folders whose own sheet was read.
        self.sheets: list[Path] = []

        def read_sheet(folder: Path, former: str | None) -> str | None:
            """Read a folder's sheet, and keep that it was.

            Args:
                folder: The folder.
                former: The key its correction carries.

            Returns:
                What it names.
            """
            self.sheets.append(folder)
            return held_key(folder, former)

        corrected = CorrectedMediaRead(tunnels, read_sheet)
        pairs = PairsRead(tunnels, lambda: ())
        session = Session(FakeClient([entry(_HASH, name="Working.Title.1080p.WEB-GRP", tags=["c411"])]))

        def store() -> Any:
            """Open ``acquire.db``.

            Returns:
                The store.
            """
            return build_acquire_store(config.acquire)

        self._downloads = DownloadsRead(
            config, store, tunnels, session, pairs=pairs, switches=lambda: config, corrected=corrected
        )
        self._sheet = MediaCrossSeedRead(
            config, store, tunnels, session, pairs=pairs, switches=lambda: config, corrected=corrected
        )

    def film_of_the_card(self) -> MediaRef | None:
        """The medium the torrent's card names.

        Returns:
            Its ids.
        """
        [card] = self._downloads.read().downloads
        return card.ids

    def torrents_of(self, film: int) -> list[str]:
        """The torrents a film's sheet lists.

        Args:
            film: Its TMDB id.

        Returns:
            Their hashes.
        """
        return [one.info_hash for one in self._sheet.read(MediaRef(tmdb_id=film), "movie") or ()]


@pytest.mark.parametrize("recorded", [True, False], ids=["its folder recorded", "added by hand"])
def test_a_torrent_names_the_film_its_folder_was_corrected_into(correction: _Correction, recorded: bool) -> None:
    """A finished correction left its torrent's card on the former film, of nothing the library has."""
    if recorded:
        file_journey(correction.film.acquire, _HASH, dispatch_path=str(correction.former), dispatched_at=1)
    else:
        journey = correction.journey
        journey.release_name, journey.chosen_at = correction.film.tunnel.release_name, correction.film.tunnel.chosen_at
        correction.film.store.tunnels.save(journey)
    trackers = _Trackers(correction)
    (correction.former / correction.obstacle).rmdir()
    assert trackers.film_of_the_card() == MediaRef(tmdb_id=_FORMER)
    trackers.sheets.clear()

    assert correction.run() is TunnelRunOutcome.DONE
    climbed = correction.journey
    climbed.rung = Rung.PLEX  # where a finished correction ends: this chain stops at its scrape
    correction.film.store.tunnels.save(climbed)

    assert trackers.film_of_the_card() == MediaRef(tmdb_id=_CHOSEN)
    assert (trackers.torrents_of(_CHOSEN), trackers.torrents_of(_FORMER)) == ([_HASH], [])
    assert trackers.sheets == [], "a finished correction is known without a look at the disk"


@pytest.mark.parametrize("past_its_sheet", [True, False], ids=["past the new sheet", "before it"])
def test_a_torrent_names_what_the_folder_of_a_stopped_correction_holds(
    correction: _Correction, monkeypatch: pytest.MonkeyPatch, past_its_sheet: bool
) -> None:
    """As its journey's card does: the film chosen once its sheet is written, else the former one."""
    file_journey(correction.film.acquire, _HASH, dispatch_path=str(correction.former), dispatched_at=1)
    if past_its_sheet:
        _stop_on_the_former_sheet(correction, monkeypatch)
    else:
        assert correction.run() is TunnelRunOutcome.BLOCKED

    trackers = _Trackers(correction)

    assert trackers.film_of_the_card() == MediaRef(tmdb_id=_CHOSEN if past_its_sheet else _FORMER)
    assert len(trackers.sheets) == 1


def test_a_film_filed_since_in_a_corrected_folder_is_itself(correction: _Correction) -> None:
    """A journey opened after the correction names its own film: the correction was not of it."""
    file_journey(correction.film.acquire, _HASH, dispatch_path=str(correction.former), dispatched_at=1)
    (correction.former / correction.obstacle).rmdir()
    assert correction.run() is TunnelRunOutcome.DONE
    later = correction.film.tunnel
    later.created_at, later.media_key = 9000, "tmdb:7"
    correction.film.store.tunnels.save(later)

    assert _Trackers(correction).film_of_the_card() == MediaRef(tmdb_id=7)
