"""An unreadable library index answers « unknown », never « not owned » (row 703).

The library is a file that is not a database: the checker the composition root builds for the engine
cannot read it. Every test here goes through that production checker, so each falls when the engine
reads the unreadable index as « the library holds nothing ».
"""

from __future__ import annotations

import io
from collections.abc import Callable, Iterator
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from rich.console import Console

from personalscraper.acquire.detect import DetectOutcome, DetectService
from personalscraper.acquire.domain import AiredEpisode, FollowedSeries, SeriesCatalog, WantedItem
from personalscraper.acquire.reconcile import ReconcileSummary, reconcile_wanted
from personalscraper.acquire.service import RunSummary, SearchRunSummary
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.app.composition import build_ownership_checker
from personalscraper.app.supervisor.acquisition_execution import (
    AcquisitionEngine,
    AcquisitionUnavailable,
    run_acquisition_job,
)
from personalscraper.app.supervisor.model import AcquisitionJob, JobKind
from personalscraper.commands.acquisition_surroundings import reconcile_before_run, reconcile_before_search
from personalscraper.conf.models.acquire import AcquireConfig, CadenceConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.ownership import OwnershipChecker

_TODAY = date(2026, 6, 1)
_SHOW = MediaRef(tvdb_id=4242)
_FILM = MediaRef(tmdb_id=1184918)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """A real acquire store on a temp ``acquire.db``, closed afterwards."""
    s = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield s
    finally:
        s.close()


@pytest.fixture
def blind(tmp_path: Path) -> OwnershipChecker:
    """The engine's ownership checker over a ``library.db`` that is not a database (cannot be read)."""
    library = tmp_path / "library.db"
    library.write_bytes(b"this is not a sqlite database" * 64)
    return build_ownership_checker(
        SimpleNamespace(indexer=SimpleNamespace(db_path=library), paths=SimpleNamespace(data_dir=library.parent))
    )  # type: ignore[arg-type]


def _detect(store: ConcreteAcquireStore, ownership: OwnershipChecker, episodes: list[AiredEpisode]):  # noqa: ANN202
    """Run one real detect pass over *episodes* with the given ownership."""
    service = DetectService(
        store=store,
        ownership=ownership,
        registry=MagicMock(),
        event_bus=EventBus(),
        config=SimpleNamespace(acquire=SimpleNamespace(cadence=CadenceConfig())),  # type: ignore[arg-type]
    )
    catalogs = [SeriesCatalog(followed_id=None, media_ref=_SHOW, series_status=None, episodes=episodes)]
    with patch("personalscraper.acquire.detect.poll_catalog", return_value=catalogs):
        return service.run(series=None, dry_run=False, today=_TODAY, now=1_000)


def _episodes(count: int, *, days_ago: int) -> list[AiredEpisode]:
    """*count* aired episodes of season 1 of the show, the last one aired *days_ago* days ago."""
    return [
        AiredEpisode(
            media_ref=_SHOW, season=1, episode=n, air_date=_TODAY - timedelta(days=days_ago + count - n), title=f"E{n}"
        )
        for n in range(1, count + 1)
    ]


def test_detect_enqueues_nothing_when_the_library_cannot_be_read(
    store: ConcreteAcquireStore, blind: OwnershipChecker
) -> None:
    """A film and an aired episode, an index nobody can read: no want, said so with the reason code."""
    store.follow.add(FollowedSeries(media_ref=_FILM, title="Film", added_at=1, kind="movie"))
    store.follow.add(FollowedSeries(media_ref=_SHOW, title="Show", added_at=1))

    # Season 1 still airs (a future episode), so only the film and the aired episode are in play.
    future = AiredEpisode(media_ref=_SHOW, season=1, episode=2, air_date=_TODAY + timedelta(days=3), title="E2")
    result = _detect(store, blind, [*_episodes(1, days_ago=2), future])

    assert store.wanted.list_pending() == []
    assert {a.outcome for a in result.actions} == {DetectOutcome.OWNERSHIP_UNKNOWN}
    assert result.summary.ownership_unknown == 2
    assert result.summary.enqueued == 0


def test_detect_mints_no_season_want_on_a_blind_index(store: ConcreteAcquireStore, blind: OwnershipChecker) -> None:
    """A finished season, its live episode rows, a blind index: no season want, no row absorbed."""
    fid = store.follow.add(FollowedSeries(media_ref=_SHOW, title="Show", added_at=1))
    episode_ids = [
        store.wanted.add(
            WantedItem(
                media_ref=_SHOW,
                kind="episode",
                status="pending",
                enqueued_at=1,
                followed_id=fid,
                season=1,
                episode=n,
            )
        )
        for n in (1, 2, 3)
    ]

    result = _detect(store, blind, _episodes(3, days_ago=30))

    assert store.wanted.find(followed_id=fid, kind="season", season=1, episode=None) is None
    assert [getattr(store.wanted.get(i), "status", None) for i in episode_ids] == ["pending"] * 3
    assert result.summary.enqueued == 0 and result.summary.resurrected == 0


def test_detect_resurrects_no_abandoned_season_want_on_a_blind_index(
    store: ConcreteAcquireStore, blind: OwnershipChecker
) -> None:
    """An abandoned season want stays abandoned while the library cannot say what it holds."""
    fid = store.follow.add(FollowedSeries(media_ref=_SHOW, title="Show", added_at=1))
    season_id = store.wanted.add(
        WantedItem(
            media_ref=_SHOW,
            kind="season",
            status="abandoned",
            enqueued_at=1,
            followed_id=fid,
            season=1,
            episode=None,
        )
    )

    result = _detect(store, blind, _episodes(3, days_ago=30))

    row = store.wanted.get(season_id)
    assert row is not None and row.status == "abandoned"
    assert result.summary.resurrected == 0


def test_reconcile_requeues_and_closes_nothing_when_the_library_cannot_be_read(
    store: ConcreteAcquireStore, blind: OwnershipChecker
) -> None:
    """A grabbed row whose torrent left the client is NOT requeued: the library may well own its medium."""
    fid = store.follow.add(FollowedSeries(media_ref=_SHOW, title="Show", added_at=1))
    wid = store.wanted.add(
        WantedItem(
            media_ref=_SHOW, kind="episode", status="pending", enqueued_at=1, followed_id=fid, season=1, episode=1
        )
    )
    store.wanted.mark_grabbed(wid, "abcd1234")

    summary = reconcile_wanted(store, blind, client_items={}, event_bus=EventBus())

    row = store.wanted.get(wid)
    assert row is not None and row.status == "grabbed"
    assert (summary.unknown, summary.requeued_missing, summary.closed_owned) == (1, 0, 0)
    assert summary.blind


def _acquire(store: ConcreteAcquireStore, ownership: OwnershipChecker) -> SimpleNamespace:
    """The slice of the acquisition context the reconcile before a pass reads."""
    return SimpleNamespace(store=store, ownership=ownership, torrent_client=None, delete_authority=None)


def _blind_sweep(store: ConcreteAcquireStore, ownership: OwnershipChecker) -> Callable[[str], ReconcileSummary]:
    """A reconcile before the given pass ("search" or "grab"), over a store holding one grabbed row."""
    fid = store.follow.add(FollowedSeries(media_ref=_SHOW, title="Show", added_at=1))
    wid = store.wanted.add(
        WantedItem(
            media_ref=_SHOW, kind="episode", status="pending", enqueued_at=1, followed_id=fid, season=1, episode=1
        )
    )
    store.wanted.mark_grabbed(wid, "abcd1234")
    acquire = _acquire(store, ownership)
    console = Console(file=io.StringIO())

    def sweep(pass_name: str) -> ReconcileSummary:
        if pass_name == "search":
            return reconcile_before_search(acquire, EventBus(), console)  # type: ignore[arg-type]
        return reconcile_before_run(acquire, EventBus(), console, scope=None)  # type: ignore[arg-type]

    return sweep


@pytest.mark.parametrize("cause", ["unreadable library", "sweep raises"])
@pytest.mark.parametrize("pass_name", ["search", "grab"])
def test_a_pass_opens_and_grabs_nothing_when_its_reconcile_could_not_read(
    store: ConcreteAcquireStore, blind: OwnershipChecker, pass_name: str, cause: str
) -> None:
    """SV-5: a reconcile that failed is no « nothing to reconcile »: the pass after it does not run."""
    sweep = _blind_sweep(store, blind)
    ran: list[str] = []
    service = SimpleNamespace(
        run_search=lambda **_: ran.append("search") or SearchRunSummary(),
        run=lambda **_: ran.append("grab") or RunSummary(),
    )
    kind = JobKind.SEARCH if pass_name == "search" else JobKind.GRAB
    engine = AcquisitionEngine(
        search=service if pass_name == "search" else None,  # type: ignore[arg-type]
        grab=service if pass_name == "grab" else None,  # type: ignore[arg-type]
        before_search=lambda: sweep("search"),
        before_grab=lambda: sweep("grab"),
    )

    if cause == "sweep raises":
        with (
            patch("personalscraper.acquire.reconcile.reconcile_wanted", side_effect=RuntimeError("boom")),
            pytest.raises(AcquisitionUnavailable, match="ownership_unknown"),
        ):
            run_acquisition_job(AcquisitionJob(kind), engine, run_uid="uid")  # type: ignore[arg-type]
    else:
        with pytest.raises(AcquisitionUnavailable, match="ownership_unknown"):
            run_acquisition_job(AcquisitionJob(kind), engine, run_uid="uid")  # type: ignore[arg-type]

    assert ran == []
