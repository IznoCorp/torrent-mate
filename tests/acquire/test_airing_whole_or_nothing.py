"""Row 712 — an airing poll replaces the aired cache whole, in the followed id's numbering, or not at all.

Drives the REAL poll (:func:`~personalscraper.acquire.airing.poll_catalog`) and the REAL
:class:`~personalscraper.acquire.detect.DetectService` against a real tmp store, with fake providers
(no real TMDB/TVDB, no real store).
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from personalscraper.acquire.detect import DetectAction, DetectOutcome, DetectResult, DetectService
from personalscraper.acquire.domain import FollowedSeries
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api._contracts import ApiError
from personalscraper.api.metadata._contracts import EpisodeFetcher, TvDetailsProvider
from personalscraper.conf.models.acquire import AcquireConfig, CadenceConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from tests._aired import listed, seed_aired
from tests.conftest import LoggedEvents

TODAY = date(2026, 12, 1)
SEEDED = [(1, 1, "Seeded one", "2026-01-01"), (2, 1, "Seeded two", "2026-02-01")]


class _Provider:
    """A fake chain provider: details with the given seasons, episodes per season (or an error)."""

    def __init__(
        self, name: str, seasons: dict[int, list[tuple[int, str]] | Exception], *, status: str | None = None
    ) -> None:
        self.provider_name = name
        self._seasons = seasons
        self._status = status
        self.calls: list[tuple[str, object]] = []

    def get_tv(self, provider_id: object) -> SimpleNamespace:
        self.calls.append(("get_tv", provider_id))
        seasons = [SimpleNamespace(season_number=n) for n in self._seasons]
        return SimpleNamespace(seasons=seasons, series_status=self._status)

    def get_episodes(self, provider_id: str, season: int) -> list[SimpleNamespace]:
        self.calls.append(("get_episodes", (provider_id, season)))
        result = self._seasons[season]
        if isinstance(result, Exception):
            raise result
        return [SimpleNamespace(episode_number=n, season_number=season, air_date=air, title="") for n, air in result]


def _registry(*providers: _Provider) -> MagicMock:
    """A registry whose chains hold *providers* in order (an open circuit = absent from the list)."""
    registry = MagicMock()
    registry.chain.side_effect = lambda cap: list(providers) if cap in (TvDetailsProvider, EpisodeFetcher) else []
    return registry


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a real acquire store on a temp acquire.db, closed afterwards."""
    s = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield s
    finally:
        s.close()


def _follow_seeded(store: ConcreteAcquireStore, ref: MediaRef) -> int:
    """Follow a show and seed its aired cache with :data:`SEEDED`."""
    fid = store.follow.add(FollowedSeries(media_ref=ref, title="Show", added_at=1))
    seed_aired(store, fid, SEEDED, now=1)
    return fid


def _detect(store: ConcreteAcquireStore, registry: MagicMock) -> DetectResult:
    """Run one real detect pass over the store with *registry*."""
    config = SimpleNamespace(acquire=SimpleNamespace(cadence=CadenceConfig()))
    ownership = SimpleNamespace(owns=lambda *a, **k: False)
    return DetectService(store=store, ownership=ownership, registry=registry, event_bus=EventBus(), config=config).run(
        series=None, dry_run=False, today=TODAY, now=int(time.time())
    )


def _cache(store: ConcreteAcquireStore, fid: int) -> list[tuple[int, int, str | None, str]]:
    return [(r.season, r.episode, r.title, r.air_date.isoformat() if r.air_date else "") for r in listed(store, fid)]


def test_tvdb_circuit_open_leaves_the_cache_of_a_tvdb_followed_show_alone(store: ConcreteAcquireStore) -> None:
    """TVDB's circuit open (TMDB alone in the chains): no TMDB-numbered poll, the cache is unchanged."""
    fid = _follow_seeded(store, MediaRef(tvdb_id=468000, tmdb_id=777))
    tmdb = _Provider("tmdb", {1: [(1, "2026-03-01"), (2, "2026-03-08")]})

    _detect(store, _registry(tmdb))

    assert _cache(store, fid) == [(s, e, t, d) for s, e, t, d in SEEDED]
    assert tmdb.calls == [], "a TVDB-followed show is never read in TMDB numbering"


def test_a_tvdb_followed_show_is_not_completed_from_tmdb_when_tvdb_has_nothing_for_a_season() -> None:
    """The per-season fall-through to TMDB is gone for a TVDB-followed show (a TMDB-numbered season)."""
    from personalscraper.acquire.airing import poll_catalog

    tvdb = _Provider("tvdb", {1: []})
    tmdb = _Provider("tmdb", {1: [(1, "2026-03-01")]})
    fs = SimpleNamespace(id=1, title="Show", media_ref=MediaRef(tvdb_id=468000, tmdb_id=777))

    catalogs = poll_catalog([fs], _registry(tvdb, tmdb), today=TODAY)  # type: ignore[list-item]

    assert [e for c in catalogs for e in c.episodes] == []
    assert not any(call[0] == "get_episodes" for call in tmdb.calls)


def test_a_season_that_fails_to_read_leaves_the_cache_unchanged(store: ConcreteAcquireStore) -> None:
    """One season read fails: the cache is NOT replaced whole without that season."""
    fid = _follow_seeded(store, MediaRef(tvdb_id=468000))
    tvdb = _Provider(
        "tvdb",
        {1: [(1, "2026-03-01")], 2: ApiError(provider="tvdb", http_status=500, message="season 2 down")},
    )

    _detect(store, _registry(tvdb))

    assert _cache(store, fid) == [(s, e, t, d) for s, e, t, d in SEEDED]


def test_a_complete_poll_in_the_right_numbering_still_replaces_the_cache(store: ConcreteAcquireStore) -> None:
    """Green guard: every season read, TVDB numbering: the cache is replaced by the poll."""
    fid = _follow_seeded(store, MediaRef(tvdb_id=468000, tmdb_id=777))
    tvdb = _Provider("tvdb", {1: [(1, "2026-03-01")], 2: [(1, "2026-04-01"), (2, "2026-04-08")]})
    tmdb = _Provider("tmdb", {1: [(9, "2026-09-09")]})

    _detect(store, _registry(tvdb, tmdb))

    assert [(s, e) for s, e, _t, _d in _cache(store, fid)] == [(1, 1), (2, 1), (2, 2)]
    assert tmdb.calls == []


def test_a_one_off_request_whose_poll_lost_a_season_keeps_its_cache(store: ConcreteAcquireStore) -> None:
    """The request arm of the partial filter: a request (no follow of the show) is held to the same rule."""
    fid = _follow_seeded(store, MediaRef(tvdb_id=468000))
    store._ensure_open().execute(  # noqa: SLF001 — no public writer of the request scope exists
        "UPDATE followed_series SET scope = 'request' WHERE id = ?", (fid,)
    )
    assert [r.id for r in store.follow.list_requests()] == [fid] and store.follow.list_active() == []
    tvdb = _Provider(
        "tvdb",
        {1: [(1, "2026-03-01")], 2: ApiError(provider="tvdb", http_status=500, message="season 2 down")},
    )

    _detect(store, _registry(tvdb))

    assert _cache(store, fid) == [(s, e, t, d) for s, e, t, d in SEEDED]


def test_a_season_read_with_no_tvdb_numbered_fetcher_left_is_unread_not_empty(store: ConcreteAcquireStore) -> None:
    """TVDB's circuit opens during the poll: a season with no TVDB-numbered fetcher left is unread, not empty."""
    fid = _follow_seeded(store, MediaRef(tvdb_id=468000, tmdb_id=777))
    tvdb = _Provider("tvdb", {1: [(1, "2026-03-01")], 2: [(1, "2026-04-01")]})
    tmdb = _Provider("tmdb", {1: [(9, "2026-09-09")], 2: [(9, "2026-09-09")]})
    episode_chains = iter([[tvdb], [tmdb]])  # season 1 reads through TVDB, then its circuit is open
    registry = MagicMock()
    registry.chain.side_effect = lambda cap: [tvdb] if cap is TvDetailsProvider else next(episode_chains)

    _detect(store, registry)

    assert _cache(store, fid) == [(s, e, t, d) for s, e, t, d in SEEDED]
    assert not any(call[0] == "get_episodes" for call in tmdb.calls)


def test_a_show_with_a_season_unread_does_nothing_this_pass_and_enqueues_when_read_whole(
    store: ConcreteAcquireStore,
) -> None:
    """A partial show feeds neither the enqueue nor the season mint, says which season is lost, and recovers."""
    fid = store.follow.add(FollowedSeries(media_ref=MediaRef(tvdb_id=468000), title="Show", added_at=1))
    season_1 = [(1, "2026-01-01"), (2, "2026-01-08"), (3, "2026-01-15")]
    season_2 = [(1, "2026-02-01"), (2, "2026-02-08")]
    down = ApiError(provider="tvdb", http_status=500, message="season 2 down")

    first = _detect(store, _registry(_Provider("tvdb", {1: season_1, 2: down})))

    assert store.wanted.list_for_followed(fid, kind="episode") == []
    assert store.wanted.find(followed_id=fid, kind="season", season=1, episode=None) is None
    assert first.summary.enqueued == 0
    assert first.summary.skipped_partial == 1
    assert [(a.outcome, a.title, a.unread_seasons) for a in first.actions] == [
        (DetectOutcome.SKIPPED_PARTIAL, "Show", (2,))
    ]

    second = _detect(store, _registry(_Provider("tvdb", {1: season_1, 2: season_2})))

    assert second.summary.skipped_partial == 0
    assert second.summary.enqueued > 0
    assert store.wanted.list_for_followed(fid, kind="episode") or store.wanted.find(
        followed_id=fid, kind="season", season=1, episode=None
    )


def test_a_withheld_show_is_rendered_with_the_seasons_it_lost() -> None:
    """The CLI row of a partial show names its lost seasons, never the « enqueued » label."""
    from personalscraper.commands.follow import _detect_row
    from personalscraper.i18n import t

    action = DetectAction(
        kind="show",
        title="Show",
        season=None,
        episode=None,
        air_date=None,
        episode_title=None,
        outcome=DetectOutcome.SKIPPED_PARTIAL,
        unread_seasons=(2, 4),
    )

    row = _detect_row(action, dry_run=False)

    assert row[:5] == ("Show", "—", "—", "—", ""), "a show has no season, episode or date: no literal None"
    assert row[-1] == "[yellow]" + t("cli_acquisition.follow.detect.cell_skipped_partial", seasons="2, 4") + "[/yellow]"
    assert "2, 4" in row[-1]


def test_a_reading_shorter_than_the_cache_replaces_nothing(
    store: ConcreteAcquireStore, logged_events: LoggedEvents
) -> None:
    """Every season answered, with fewer episodes than the cache holds: the cache stays, and it is said."""
    fid = _follow_seeded(store, MediaRef(tvdb_id=468000))
    seed_aired(store, fid, SEEDED, now=int(time.time()) - 3_600)
    tvdb = _Provider("tvdb", {1: [(1, "2026-01-01")]})

    with logged_events() as logs:
        _detect(store, _registry(tvdb))

    assert _cache(store, fid) == [(s, e, t, d) for s, e, t, d in SEEDED]
    kept = [entry for entry in logs if entry["event"] == "acquire.catalogue.shorter_reading_kept"]
    assert [(entry["provider_id"], entry["cached"], entry["read"]) for entry in kept] == [("468000", 2, 1)]


def test_an_announced_episode_the_provider_withdraws_is_no_shorter_reading(store: ConcreteAcquireStore) -> None:
    """Only aired episodes are counted: a reading that lost an episode still to come replaces the cache at once."""
    fid = store.follow.add(FollowedSeries(media_ref=MediaRef(tvdb_id=468000), title="Show", added_at=1))
    to_come = (TODAY + timedelta(days=30)).isoformat()
    aired = (TODAY - timedelta(days=30)).isoformat()
    seed_aired(store, fid, [(1, 1, "Aired", aired), (1, 2, "Announced", to_come)], now=int(time.time()) - 3_600)
    tvdb = _Provider("tvdb", {1: [(1, aired)]})

    _detect(store, _registry(tvdb))

    assert [(s, e) for s, e, _t, _d in _cache(store, fid)] == [(1, 1)]


def test_a_shorter_reading_replaces_the_cache_once_a_later_one_confirms_it(store: ConcreteAcquireStore) -> None:
    """A provider correction is believed in the end: said again a week later, however old the cache is."""
    fid = _follow_seeded(store, MediaRef(tvdb_id=468000))
    seed_aired(store, fid, SEEDED, now=int(time.time()) - 30 * 86_400)
    tvdb = _Provider("tvdb", {1: [(1, "2026-01-01")]})

    _detect(store, _registry(tvdb))
    assert _cache(store, fid) == [(s, e, t, d) for s, e, t, d in SEEDED]
    store.follow._conn.execute("UPDATE catalogue_show SET shorter_at = shorter_at - 8 * 86400")  # a week passes
    _detect(store, _registry(tvdb))

    assert [(s, e) for s, e, _t, _d in _cache(store, fid)] == [(1, 1)]


def test_a_tvdb_id_is_asked_of_no_other_source() -> None:
    """TVDB away and a third source in the chains: the show is skipped, its TVDB id handed to nobody."""
    from personalscraper.acquire.airing import poll_catalog

    other = _Provider("trakt", {1: [(1, "2026-03-01")]})
    fs = SimpleNamespace(id=1, title="Show", shown_title="Show", media_ref=MediaRef(tvdb_id=468000))

    catalogs = poll_catalog([fs], _registry(other), today=TODAY)  # type: ignore[list-item]

    assert catalogs == []
    assert other.calls == []
