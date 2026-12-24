"""A followed film with no year is not searched before its year is read and stored (row 851).

The year is what tells a sequel from its first film on a title-based tracker. A follow
created with none has it read once from the provider, at the moment its search would
start, through the resolvers both orchestrators are built with
(:func:`~personalscraper.acquire._factory.build_orchestrator_resolvers`). A read that
fails is not an answer: no tracker is asked, the row stays queued and its attempt is
refunded. A provider that answers with no year lets the search run under the
word-for-word title rule.

Over one real ``acquire.db``; the tracker registry and the provider read are fakes.
All titles are invented.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.acquire._dedup import SearchOutcome
from personalscraper.acquire._factory import build_acquire_context, build_orchestrator_resolvers, build_search_service
from personalscraper.acquire.desired import QualityProfile, Resolution, quality_profile_to_json
from personalscraper.acquire.detect import DetectService
from personalscraper.acquire.domain import FollowedSeries, WantedItem
from personalscraper.acquire.film_year import FilmYearUnresolved
from personalscraper.acquire.orchestrator import GrabOrchestrator
from personalscraper.acquire.service import AcquisitionService
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._ranking import RankingConfig
from personalscraper.conf.models.acquire import AcquireConfig, BandwidthConfig, CadenceConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.units import ByteSize

_DETECT_NOW = 1_700_000_000
_PINNED_NOW = _DETECT_NOW + 3600
_TMDB_ID = 990001
_FIRST_FILM = "Invented.Saga.2009.MULTi.1080p.BluRay.DDP.5.1.x264-GRP"
_SEQUEL = "Invented.Saga.5.MULTi.1080p.WEB-DL.x264-GRP"


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a real acquire store on a temp acquire.db, closed afterwards."""
    s = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield s
    finally:
        s.close()


class _NoOwnership:
    """Owns nothing."""

    def owns(self, media_ref: MediaRef, **_kw: object) -> bool:
        return False


class _FilmYear:
    """The provider read: answers a year, ``None``, or fails, and counts its calls."""

    def __init__(self, answer: int | None = None, *, fail: bool = False) -> None:
        self.answer = answer
        self.fail = fail
        self.calls: list[MediaRef] = []

    def __call__(self, media_ref: MediaRef) -> int | None:
        self.calls.append(media_ref)
        if self.fail:
            raise FilmYearUnresolved("circuit open")
        return self.answer


def _result(title: str, info_hash: str, seeders: int = 50) -> TrackerResult:
    """A conforming 1080p release from a fake tracker."""
    return TrackerResult(
        provider="c411",
        tracker_id=info_hash,
        title=title,
        size=ByteSize(5_000_000_000),
        seeders=seeders,
        leechers=0,
        resolution="1080p",
        info_hash=info_hash,
        download_url=f"https://tracker.test/torrent/{info_hash}",
    )


def _registry(results: list[TrackerResult]) -> MagicMock:
    """A tracker registry answering canned results."""
    registry = MagicMock()
    registry.search_candidates.return_value = SearchOutcome(results=results, trackers_queried=1, trackers_errored=0)
    registry.transports.return_value = {"c411": MagicMock()}
    return registry


def _config() -> SimpleNamespace:
    """The config slice the services read."""
    return SimpleNamespace(acquire=SimpleNamespace(cadence=CadenceConfig()))


def _follow_undated_sequel(store: ConcreteAcquireStore) -> int:
    """Follow « Invented Saga 5 » with no year, and let detect queue it.

    Args:
        store: The acquire store.

    Returns:
        The follow's id.
    """
    fid = store.follow.add(
        FollowedSeries(
            media_ref=MediaRef(tmdb_id=_TMDB_ID),
            title="Invented Saga 5",
            added_at=_DETECT_NOW,
            kind="movie",
            year=None,
            original_title="Invented Saga 5",
            quality_profile_json=quality_profile_to_json(QualityProfile(min_resolution=Resolution.R720P)),
        )
    )
    DetectService(
        store=store,
        ownership=_NoOwnership(),
        registry=MagicMock(),
        event_bus=EventBus(),
        config=_config(),  # type: ignore[arg-type]
    ).run(series=None, dry_run=False, today=date(2010, 7, 16), now=_DETECT_NOW)
    return fid


def _service(store: ConcreteAcquireStore, registry: MagicMock, film_year: _FilmYear) -> AcquisitionService:
    """The search pass over the real resolvers, the provider read given.

    Args:
        store: The acquire store.
        registry: The fake tracker registry.
        film_year: The fake provider read.

    Returns:
        The service.
    """
    orchestrator = GrabOrchestrator(
        tracker_registry=registry,
        torrent_client=None,
        event_bus=EventBus(),
        ranking=RankingConfig(min_seeders=0),
        bandwidth=BandwidthConfig(),
        **build_orchestrator_resolvers(store, {}, film_year),
    )
    return AcquisitionService(
        store=store,
        orchestrator=orchestrator,
        event_bus=EventBus(),
        config=_config(),  # type: ignore[arg-type]
    )


def _wanted(store: ConcreteAcquireStore, fid: int) -> WantedItem:
    """The follow's film row."""
    row = store.wanted.find(followed_id=fid, kind="movie", season=None, episode=None)
    assert row is not None
    return row


class TestFilmYearGate:
    """The search of an undated film waits for its year."""

    def test_a_failed_read_asks_no_tracker_and_leaves_the_row_queued(self, store: ConcreteAcquireStore) -> None:
        """The provider fails: no tracker call, the row pending, its attempt refunded, the year still unknown."""
        fid = _follow_undated_sequel(store)
        before = _wanted(store, fid)
        registry = _registry([_result(_FIRST_FILM, "first-hash", seeders=999)])
        film_year = _FilmYear(fail=True)

        with patch("personalscraper.acquire.service.time.time", return_value=_PINNED_NOW):
            _service(store, registry, film_year).run_search(limit=10)

        registry.search_candidates.assert_not_called()
        after = _wanted(store, fid)
        assert after.status == "pending"
        assert after.attempts == before.attempts
        assert after.last_search_outcome == "search_api_error"
        assert film_year.calls == [MediaRef(tmdb_id=_TMDB_ID)]
        follow = store.follow.get(fid)
        assert follow is not None and follow.year is None

    def test_the_year_read_is_stored_before_the_search_and_refuses_the_first_film(
        self, store: ConcreteAcquireStore
    ) -> None:
        """The provider answers a future year: stored, the query carries it, the first film is refused."""
        fid = _follow_undated_sequel(store)
        registry = _registry([_result(_FIRST_FILM, "first-hash", seeders=999)])

        with patch("personalscraper.acquire.service.time.time", return_value=_PINNED_NOW):
            _service(store, registry, _FilmYear(2031)).run_search(limit=10)

        follow = store.follow.get(fid)
        assert follow is not None and follow.year == 2031
        query = registry.search_candidates.call_args.args[0]
        assert query == "Invented Saga 5 2031"
        after = _wanted(store, fid)
        assert after.status == "pending"
        assert after.last_search_outcome == "all_filtered"

    def test_a_stored_year_is_read_once(self, store: ConcreteAcquireStore) -> None:
        """A second pass reads the stored year: no second provider read."""
        fid = _follow_undated_sequel(store)
        registry = _registry([])
        film_year = _FilmYear(2031)

        with patch("personalscraper.acquire.service.time.time", return_value=_PINNED_NOW):
            _service(store, registry, film_year).run_search(limit=10)
        store.wanted.set_status(_wanted(store, fid).id or 0, "pending")
        with patch("personalscraper.acquire.service.time.time", return_value=_PINNED_NOW + 7 * 86400):
            _service(store, registry, film_year).run_search(limit=10)

        assert registry.search_candidates.call_count == 2
        assert len(film_year.calls) == 1

    def test_no_year_from_the_provider_searches_under_the_word_for_word_rule(self, store: ConcreteAcquireStore) -> None:
        """The provider answers no year: the search runs, the first film is refused, the sequel kept."""
        fid = _follow_undated_sequel(store)
        registry = _registry([_result(_FIRST_FILM, "first-hash", seeders=999), _result(_SEQUEL, "sequel-hash")])

        with patch("personalscraper.acquire.service.time.time", return_value=_PINNED_NOW):
            _service(store, registry, _FilmYear(None)).run_search(limit=10)

        registry.search_candidates.assert_called_once()
        after = _wanted(store, fid)
        assert after.status == "available"
        kept = {c.info_hash for c in store.candidates.list_for(after.id or 0)}
        assert kept == {"sequel-hash"}

    def test_a_show_is_never_read(self, store: ConcreteAcquireStore) -> None:
        """The read is for films only: an episode row of an undated show asks the provider nothing."""
        fid = store.follow.add(
            FollowedSeries(media_ref=MediaRef(tvdb_id=880001), title="Invented Show", added_at=_DETECT_NOW, kind="show")
        )
        item = WantedItem(
            media_ref=MediaRef(tvdb_id=880001),
            kind="episode",
            season=1,
            episode=1,
            status="searching",
            enqueued_at=_DETECT_NOW,
            followed_id=fid,
        )
        film_year = _FilmYear(2031)
        assert build_orchestrator_resolvers(store, {}, film_year)["year_resolver"](item) is None
        assert film_year.calls == []


class TestBothOrchestratorsReadTheYear:
    """The reader given to the context reaches the grab's orchestrator and the search pass's."""

    def test_the_grab_and_the_search_read_an_undated_film_through_the_reader(
        self, store: ConcreteAcquireStore, tmp_path: Path
    ) -> None:
        """Each orchestrator built by the production builders reads the provider for an undated film."""
        config = MagicMock()
        config.acquire = AcquireConfig(db_path=tmp_path / "acquire.db")
        config.acquire.bandwidth = BandwidthConfig()
        config.ranking = RankingConfig(min_seeders=0)
        config.tracker.providers = {}
        config.torrent.active_scope.return_value = None
        config.torrent.active_sandbox_categories.return_value = ()
        film_year = _FilmYear(None)  # answers no year: nothing is stored, so each orchestrator reads anew
        with patch("personalscraper.acquire._factory.build_tracker_registry", return_value=_registry([])):
            context = build_acquire_context(
                config,
                MagicMock(),
                event_bus=EventBus(),
                cb_policy=MagicMock(),
                torrent_client=MagicMock(),
                store=store,
                film_year=film_year,
            )
        assert context.grab is not None
        fid = store.follow.add(
            FollowedSeries(media_ref=MediaRef(tmdb_id=_TMDB_ID), title="Invented Saga 5", added_at=1, kind="movie")
        )
        item = WantedItem(
            media_ref=MediaRef(tmdb_id=_TMDB_ID), kind="movie", status="searching", enqueued_at=1, followed_id=fid
        )
        search_orchestrator = build_search_service(context, config, EventBus())._orchestrator

        context.grab.orchestrator._year_resolver(item)  # type: ignore[misc]
        assert len(film_year.calls) == 1, "the grab's orchestrator must read through the reader"
        search_orchestrator._year_resolver(item)  # type: ignore[misc]
        assert len(film_year.calls) == 2, "the search pass's orchestrator must read through the reader"
