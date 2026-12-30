"""Unit tests for the DETECT service layer (ACQUIRE-03 — grab parity).

Drives :class:`~personalscraper.acquire.detect.DetectService` directly against a
REAL :class:`ConcreteAcquireStore` + a REAL :class:`EventBus`, mirroring how the
grab tests drive ``AcquisitionService``. The resurrection cadence-cutoff gate
gets its own coverage here (it used to be buried in the CLI command).
"""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Iterator
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Literal
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.acquire.detect import DetectOutcome, DetectService, DetectStatus
from personalscraper.acquire.domain import CHOSEN_RELEASE_GONE, AiredEpisode, FollowedSeries, SeriesCatalog, WantedItem
from personalscraper.acquire.events import FilmAcquired, SeasonAbsorbedEpisodes, WantedEnqueued
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.conf.models.acquire import AcquireConfig, CadenceConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef


def _catalogs(episodes: list[AiredEpisode], *, series_status: str | None = None) -> list[SeriesCatalog]:
    """Wrap a flat episode list the way ``poll_catalog`` returns it.

    The detect pass reads catalogues (episodes + the series' production status)
    rather than a flat episode list: « Terminé » needs a positive end-of-series
    fact, and the poll already had it in hand. These tests still describe their
    input as « the episodes the provider returns », so the shape conversion
    lives here instead of in twenty call sites.

    Args:
        episodes: The episodes the fake provider returns, any series.
        series_status: The production status to attribute to every series.

    Returns:
        One :class:`SeriesCatalog` per distinct ``media_ref``.
    """
    by_ref: dict[MediaRef, list[AiredEpisode]] = {}
    for ep in episodes:
        by_ref.setdefault(ep.media_ref, []).append(ep)
    return [
        SeriesCatalog(followed_id=None, media_ref=ref, series_status=series_status, episodes=eps)
        for ref, eps in by_ref.items()
    ]


class _StubOwnership:
    """Ownership stub: owns exactly the media_refs it was given."""

    def __init__(self, owned: set[MediaRef]) -> None:
        self._owned = owned

    def owns(
        self,
        media_ref: MediaRef,
        *,
        kind: Literal["movie", "episode"],
        season: int | None = None,
        episode: int | None = None,
    ) -> bool:
        return media_ref in self._owned


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a real acquire store on a temp acquire.db, closed afterwards."""
    s = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield s
    finally:
        s.close()


def _config() -> SimpleNamespace:
    """A minimal config exposing only ``acquire.cadence`` (all the service reads)."""
    return SimpleNamespace(acquire=SimpleNamespace(cadence=CadenceConfig()))


def _service(store: ConcreteAcquireStore, ownership: _StubOwnership, bus: EventBus) -> DetectService:
    """Build a DetectService with a MagicMock registry (the poll is patched)."""
    return DetectService(store=store, ownership=ownership, registry=MagicMock(), event_bus=bus, config=_config())


def test_detect_service_no_active_status(store: ConcreteAcquireStore) -> None:
    """An empty active set → status NO_ACTIVE, no actions."""
    result = _service(store, _StubOwnership(set()), EventBus()).run(
        series=None, dry_run=False, today=date(2024, 1, 1), now=1
    )
    assert result.status is DetectStatus.NO_ACTIVE
    assert result.actions == []


def test_detect_service_no_match_status(store: ConcreteAcquireStore) -> None:
    """A --series filter with no match → status NO_MATCH."""
    store.follow.add(FollowedSeries(media_ref=MediaRef(tvdb_id=99), title="Silo", added_at=1))
    result = _service(store, _StubOwnership(set()), EventBus()).run(
        series="Nonexistent", dry_run=False, today=date(2024, 1, 1), now=1
    )
    assert result.status is DetectStatus.NO_MATCH


def test_detect_service_movie_enqueue_grab_parity(store: ConcreteAcquireStore) -> None:
    """An unowned movie follow → OK result with one ENQUEUED action + a real wanted row."""
    ref = MediaRef(tmdb_id=1184918)
    fid = store.follow.add(FollowedSeries(media_ref=ref, title="Le Robot sauvage", added_at=1, kind="movie"))
    bus = EventBus()
    emitted: list[WantedEnqueued] = []
    bus.subscribe(WantedEnqueued, emitted.append)

    with patch("personalscraper.acquire.detect.poll_catalog", return_value=_catalogs([])):
        result = _service(store, _StubOwnership(set()), bus).run(
            series=None, dry_run=False, today=date(2024, 1, 1), now=100
        )

    assert result.status is DetectStatus.OK
    assert [a.outcome for a in result.actions] == [DetectOutcome.ENQUEUED]
    assert result.summary.enqueued == 1
    assert result.summary.detected == 1
    row = store.wanted.find(followed_id=fid, kind="movie", season=None, episode=None)
    assert row is not None and row.status == "pending"
    assert len(emitted) == 1 and emitted[0].kind == "movie"


def test_detect_service_movie_owned_retires_and_emits(store: ConcreteAcquireStore) -> None:
    """An OWNED movie follow → FILM_ACQUIRED action, follow retired, FilmAcquired emitted."""
    ref = MediaRef(tmdb_id=1184918)
    fid = store.follow.add(FollowedSeries(media_ref=ref, title="Le Robot sauvage", added_at=1, kind="movie"))
    wid = store.wanted.add(WantedItem(media_ref=ref, kind="movie", status="pending", enqueued_at=1, followed_id=fid))
    store.wanted.mark_grabbed(wid, "abcd1234")
    bus = EventBus()
    films: list[FilmAcquired] = []
    bus.subscribe(FilmAcquired, films.append)

    with patch("personalscraper.acquire.detect.poll_catalog", return_value=_catalogs([])):
        result = _service(store, _StubOwnership({ref}), bus).run(
            series=None, dry_run=False, today=date(2024, 1, 1), now=100
        )

    assert [a.outcome for a in result.actions] == [DetectOutcome.FILM_ACQUIRED]
    assert result.summary.skipped_owned == 1
    follow = store.follow.get(fid)
    # REMOVED, not paused: deactivating wrote the same state as « Mettre en
    # pause », so an acquired film and one the operator set aside were the
    # same row (operator report 2026-08-08). Its closed wanted row keeps its
    # follow (k9 P17b: ``wanted.followed_id`` is NOT NULL), so the follow stays
    # as a removed row and leaves every list of the follows.
    assert follow is not None and follow.removed_at is not None, "an acquired film leaves the follows"
    assert follow.active is False
    assert store.follow.list_active() == []
    assert len(films) == 1 and films[0].followed_id == fid


def test_detect_service_follows_again_a_film_acquired_then_gone(store: ConcreteAcquireStore) -> None:
    """Following a film again, after its acquisition closed the first follow, wants it again.

    The acquisition leaves the follow as a REMOVED row holding the closed (``done``) wanted row
    (k9 P17b). Following the film again revives that row (``add`` clears ``removed_at``); the closed
    row is history, so the dedup must not read it as « already wanted » and skip the film for good —
    before 038 the removal nulled the row's follow, and the new follow found nothing.
    """
    ref = MediaRef(tmdb_id=1184918)
    fid = store.follow.add(FollowedSeries(media_ref=ref, title="Le Robot sauvage", added_at=1, kind="movie"))
    wid = store.wanted.add(WantedItem(media_ref=ref, kind="movie", status="pending", enqueued_at=1, followed_id=fid))
    store.wanted.mark_grabbed(wid, "abcd1234")
    with patch("personalscraper.acquire.detect.poll_catalog", return_value=_catalogs([])):
        _service(store, _StubOwnership({ref}), EventBus()).run(
            series=None, dry_run=False, today=date(2024, 1, 1), now=100
        )
    removed = store.follow.get(fid)
    assert removed is not None and removed.removed_at is not None

    again = store.follow.add(FollowedSeries(media_ref=ref, title="Le Robot sauvage", added_at=200, kind="movie"))
    with patch("personalscraper.acquire.detect.poll_catalog", return_value=_catalogs([])):
        result = _service(store, _StubOwnership(set()), EventBus()).run(
            series=None, dry_run=False, today=date(2024, 1, 1), now=300
        )

    assert again == fid, "the same medium is the same row"
    revived = store.follow.get(fid)
    assert revived is not None and revived.removed_at is None and revived.active is True
    assert [a.outcome for a in result.actions] == [DetectOutcome.ENQUEUED]
    rows = [r for r in store.wanted.list_pending() if r.followed_id == fid]
    assert len(rows) == 1 and rows[0].enqueued_at == 300
    done = store.wanted.get(wid)
    assert done is not None and done.status == "done", "the closed row is history and stays"


class _FailingOwnership:
    """Ownership stub whose library cannot be read: ``owns`` raises."""

    def owns(self, media_ref: MediaRef, **_: object) -> bool:
        raise OSError("library store unavailable")


def test_detect_service_keeps_a_done_film_row_as_a_duplicate_when_ownership_cannot_answer(
    store: ConcreteAcquireStore,
) -> None:
    """With the library unreadable, a ``done`` row may be the file it holds: the film is not enqueued again.

    A grab or search reconcile closes the row (``done``) without retiring the follow; the next detect then
    reads ownership. If that read raises, the row is the only proof the film was acquired.
    """
    ref = MediaRef(tmdb_id=1184918)
    fid = store.follow.add(FollowedSeries(media_ref=ref, title="Le Robot sauvage", added_at=1, kind="movie"))
    wid = store.wanted.add(WantedItem(media_ref=ref, kind="movie", status="pending", enqueued_at=1, followed_id=fid))
    store.wanted.mark_grabbed(wid, "abcd1234")
    assert store.wanted.mark_done(wid)

    with patch("personalscraper.acquire.detect.poll_catalog", return_value=_catalogs([])):
        result = _service(store, _FailingOwnership(), EventBus()).run(  # type: ignore[arg-type]
            series=None, dry_run=False, today=date(2024, 1, 1), now=300
        )

    assert [a.outcome for a in result.actions] == [DetectOutcome.OWNERSHIP_UNKNOWN]
    assert store.wanted.list_pending() == []
    follow = store.follow.get(fid)
    assert follow is not None and follow.active is True and follow.removed_at is None


def test_detect_service_replaces_an_owned_film_when_authorised(store: ConcreteAcquireStore) -> None:
    """A film the operator chose to REPLACE is acquired, not closed on sight.

    Operator, 2026-08-08: « un film déjà en médiathèque doit être
    re-téléchargé et remplacé ». The §5 dialog promises exactly that; detect
    used to close the follow the moment it saw the film owned, so nothing was
    ever fetched and the promise was false.
    """
    ref = MediaRef(tmdb_id=1184918)
    fid = store.follow.add(
        FollowedSeries(
            media_ref=ref,
            title="Le Robot sauvage",
            added_at=1,
            kind="movie",
            replace_owned=True,
        )
    )
    bus = EventBus()
    films: list[FilmAcquired] = []
    bus.subscribe(FilmAcquired, films.append)

    with patch("personalscraper.acquire.detect.poll_catalog", return_value=_catalogs([])):
        result = _service(store, _StubOwnership({ref}), bus).run(
            series=None, dry_run=False, today=date(2024, 1, 1), now=100
        )

    # It enqueued instead of closing — the follow survives and wants something.
    assert result.summary.skipped_owned == 0
    assert DetectOutcome.FILM_ACQUIRED not in [a.outcome for a in result.actions]
    assert store.follow.get(fid) is not None
    assert films == [], "nothing was acquired yet — the fetch has not run"
    # And the authorisation LIVES AS LONG AS THE REPLACEMENT (row 1012, flag lifetime § 2): it stays raised
    # past the enqueue, so the card says the held copy will be replaced; the filing, the want abandoned with no
    # torrent, the torrent removed or the staged medium abandoned lowers it.
    follow = store.follow.get(fid)
    assert follow is not None and follow.replace_owned is True


def test_detect_service_reopens_an_abandoned_film_of_an_active_follow(store: ConcreteAcquireStore) -> None:
    """A followed film whose wanted row aged out is searched again, whatever its age.

    The prod shape (The Odyssey, 2026-12-12): followed while only CAMs existed, its
    row reached the 30-day cutoff and went 'abandoned'; the status-agnostic dedup
    then skipped the film every night while C411 had its releases for months.
    """
    ref = MediaRef(tmdb_id=1368337)
    fid = store.follow.add(FollowedSeries(media_ref=ref, title="The Odyssey", added_at=1, kind="movie"))
    wid = store.wanted.add(WantedItem(media_ref=ref, kind="movie", status="pending", enqueued_at=1, followed_id=fid))
    store.wanted.set_status(wid, "abandoned")
    now = 100 * 86_400

    with patch("personalscraper.acquire.detect.poll_catalog", return_value=_catalogs([])):
        result = _service(store, _StubOwnership(set()), EventBus()).run(
            series=None, dry_run=False, today=date(2024, 1, 1), now=now
        )

    assert [a.outcome for a in result.actions] == [DetectOutcome.RESURRECTED]
    row = store.wanted.get(wid)
    assert row is not None and row.status == "pending" and row.enqueued_at == now


def test_detect_service_leaves_abandoned_the_film_of_an_owned_or_paused_follow(store: ConcreteAcquireStore) -> None:
    """An owned film closes its follow, a paused follow is not polled: neither row reopens."""
    owned_ref, paused_ref = MediaRef(tmdb_id=101), MediaRef(tmdb_id=102)
    owned_fid = store.follow.add(FollowedSeries(media_ref=owned_ref, title="Film A", added_at=1, kind="movie"))
    paused_fid = store.follow.add(
        FollowedSeries(media_ref=paused_ref, title="Film B", added_at=1, kind="movie", active=False)
    )
    wids = []
    for ref, fid in ((owned_ref, owned_fid), (paused_ref, paused_fid)):
        row = WantedItem(media_ref=ref, kind="movie", status="pending", enqueued_at=1, followed_id=fid)
        wid = store.wanted.add(row)
        store.wanted.set_status(wid, "abandoned")
        wids.append(wid)

    with patch("personalscraper.acquire.detect.poll_catalog", return_value=_catalogs([])):
        result = _service(store, _StubOwnership({owned_ref}), EventBus()).run(
            series=None, dry_run=False, today=date(2024, 1, 1), now=100 * 86_400
        )

    assert DetectOutcome.RESURRECTED not in [a.outcome for a in result.actions]
    assert [store.wanted.get(w).status for w in wids] == ["done", "abandoned"]  # type: ignore[union-attr]


def test_detect_service_reopens_an_abandoned_film_the_operator_asked_to_replace(
    store: ConcreteAcquireStore,
) -> None:
    """An owned film with a replacement request is a live request: its abandoned row reopens."""
    ref = MediaRef(tmdb_id=1184918)
    fid = store.follow.add(
        FollowedSeries(media_ref=ref, title="The Wild Robot", added_at=1, kind="movie", replace_owned=True)
    )
    wid = store.wanted.add(WantedItem(media_ref=ref, kind="movie", status="pending", enqueued_at=1, followed_id=fid))
    store.wanted.set_status(wid, "abandoned")

    with patch("personalscraper.acquire.detect.poll_catalog", return_value=_catalogs([])):
        result = _service(store, _StubOwnership({ref}), EventBus()).run(
            series=None, dry_run=False, today=date(2024, 1, 1), now=100 * 86_400
        )

    assert [a.outcome for a in result.actions] == [DetectOutcome.RESURRECTED]
    assert store.wanted.get(wid).status == "pending"  # type: ignore[union-attr]
    assert store.follow.get(fid) is not None


def test_detect_service_reopens_the_abandoned_row_behind_an_older_absorbed_one(store: ConcreteAcquireStore) -> None:
    """The prod shape: an older ``absorbed`` row of the same episode hides the abandoned one.

    A season pack absorbed the episode, fell back, re-enqueued it, and that
    new row aged out. The status-agnostic dedup lookup returns the OLDEST row
    (absorbed), so the abandoned one must be found on its own and reopened.
    """
    ref = MediaRef(tvdb_id=99)
    fid = store.follow.add(FollowedSeries(media_ref=ref, title="Silo", added_at=1))
    old = store.wanted.add(
        WantedItem(media_ref=ref, kind="episode", status="pending", enqueued_at=1, followed_id=fid, season=1, episode=1)
    )
    store.wanted.set_status(old, "absorbed")
    new = store.wanted.add(
        WantedItem(media_ref=ref, kind="episode", status="pending", enqueued_at=2, followed_id=fid, season=1, episode=1)
    )
    store.wanted.set_status(new, "abandoned")
    ep = AiredEpisode(media_ref=ref, season=1, episode=1, air_date=date(2024, 1, 1), title="Ep")

    with patch("personalscraper.acquire.detect.poll_catalog", return_value=_catalogs([ep])):
        result = _service(store, _StubOwnership(set()), EventBus()).run(
            series=None, dry_run=False, today=date(2024, 1, 1), now=100 * 86_400
        )

    assert DetectOutcome.RESURRECTED in [a.outcome for a in result.actions]
    assert store.wanted.get(new).status == "pending"  # type: ignore[union-attr]
    assert store.wanted.get(old).status == "absorbed"  # type: ignore[union-attr]


def test_detect_service_resurrects_abandoned_within_cutoff(store: ConcreteAcquireStore) -> None:
    """An abandoned aired-unowned episode within cutoff → RESURRECTED (cadence gate)."""
    ref = MediaRef(tvdb_id=99)
    fid = store.follow.add(FollowedSeries(media_ref=ref, title="Silo", added_at=1))
    wid = store.wanted.add(
        WantedItem(
            media_ref=ref,
            kind="episode",
            status="pending",
            enqueued_at=int(time.time()) - 3600,
            followed_id=fid,
            season=3,
            episode=4,
        )
    )
    store.wanted.set_status(wid, "abandoned")
    ep = AiredEpisode(media_ref=ref, season=3, episode=4, air_date=date(2024, 1, 1), title="Ep")

    with patch("personalscraper.acquire.detect.poll_catalog", return_value=_catalogs([ep])):
        result = _service(store, _StubOwnership(set()), EventBus()).run(
            series=None, dry_run=False, today=date(2024, 1, 1), now=int(time.time())
        )

    assert [a.outcome for a in result.actions] == [DetectOutcome.RESURRECTED]
    assert result.summary.resurrected == 1
    assert store.wanted.get(wid).status == "pending"  # type: ignore[union-attr]


def test_detect_service_reopens_an_abandoned_episode_past_cutoff(store: ConcreteAcquireStore) -> None:
    """An abandoned aired-unowned episode is reopened whatever its age (operator, 2026-12-12)."""
    ref = MediaRef(tvdb_id=99)
    fid = store.follow.add(FollowedSeries(media_ref=ref, title="Silo", added_at=1))
    wid = store.wanted.add(
        WantedItem(
            media_ref=ref, kind="episode", status="pending", enqueued_at=1_000_000, followed_id=fid, season=3, episode=4
        )
    )
    store.wanted.set_status(wid, "abandoned")
    ep = AiredEpisode(media_ref=ref, season=3, episode=4, air_date=date(2024, 1, 1), title="Ep")

    with patch("personalscraper.acquire.detect.poll_catalog", return_value=_catalogs([ep])):
        result = _service(store, _StubOwnership(set()), EventBus()).run(
            series=None, dry_run=False, today=date(2024, 1, 1), now=int(time.time())
        )

    assert [a.outcome for a in result.actions] == [DetectOutcome.RESURRECTED]
    assert result.summary.resurrected == 1
    assert store.wanted.get(wid).status == "pending"  # type: ignore[union-attr]


def test_future_episode_goes_to_cache_but_never_to_wanted(store: ConcreteAcquireStore) -> None:
    """THE INVARIANT (episode-states D1 / ACC-01): a future episode is cached, NOT enqueued.

    ``poll_known`` returns an aired AND a future episode for the same series.
    After detect:

    - the ``aired_episode`` cache holds BOTH (the future is what the matrix will
      read as ``announced``);
    - the ``wanted`` queue holds ONLY the aired episode — a future is not
      searchable on trackers, so it must never become a wanted row.
    """
    ref = MediaRef(tvdb_id=99)
    fid = store.follow.add(FollowedSeries(media_ref=ref, title="Severance", added_at=1))
    today = date(2024, 6, 15)
    aired = AiredEpisode(media_ref=ref, season=2, episode=1, air_date=date(2024, 6, 1), title="Aired")
    future = AiredEpisode(media_ref=ref, season=2, episode=2, air_date=date(2025, 1, 1), title="Announced")

    with patch("personalscraper.acquire.detect.poll_catalog", return_value=_catalogs([aired, future])):
        result = _service(store, _StubOwnership(set()), EventBus()).run(
            series=None, dry_run=False, today=today, now=int(time.time())
        )

    # Only the aired episode produced an enqueue action — the future produced
    # none, and the announced future also blocks the R1 season mint (F2).
    assert [a.outcome for a in result.actions] == [DetectOutcome.ENQUEUED]
    assert result.summary.enqueued == 1

    # The cache holds BOTH the aired and the announced episode.
    cached = {(r.season, r.episode): r.air_date for r in store.aired.list_for_followed(fid)}
    assert cached == {(2, 1): "2024-06-01", (2, 2): "2025-01-01"}, "the cache must learn the future"

    # The wanted queue holds the aired episode ONLY — the future is never enqueued.
    wanted = store.wanted.list_for_followed(fid, kind="episode")
    assert [(w.season, w.episode) for w in wanted] == [(2, 1)], "a future must NEVER become a wanted row"

    # NO season wanted: the announced S02E02 proves the season is still running.
    season_row = store.wanted.find(followed_id=fid, kind="season", season=2, episode=None)
    assert season_row is None, "a season with an announced future episode must not be minted"


# ── season detection (R1 + R5) ─────────────────────────────────────────


class _StubPerEpisodeOwnership:
    """Ownership stub that checks per-episode ownership via a set of (season, episode)."""

    def __init__(self, owned_eps: set[tuple[int, int]]) -> None:
        self._owned_eps = owned_eps

    def owns(
        self,
        media_ref: MediaRef,
        *,
        kind: Literal["movie", "episode"],
        season: int | None = None,
        episode: int | None = None,
    ) -> bool:
        if kind == "episode" and season is not None and episode is not None:
            return (season, episode) in self._owned_eps
        return False


def _aired_season(
    ref: MediaRef, season: int, count: int, *, today: date, last_days_ago: int = 14
) -> list[AiredEpisode]:
    """Build aired episodes for one season, all aired before ``today``.

    The last episode (highest episode number) airs ``last_days_ago`` days
    before ``today``; earlier episodes are spread further back.
    """
    eps = []
    for ep_num in range(1, count + 1):
        days_back = last_days_ago + (count - ep_num)  # ep 1 = oldest, ep N = last_days_ago ago
        eps.append(
            AiredEpisode(
                media_ref=ref,
                season=season,
                episode=ep_num,
                air_date=today - timedelta(days=days_back),
                title=f"Ep{ep_num}",
            )
        )
    return eps


def test_season_detect_enqueues_when_conditions_met(store: ConcreteAcquireStore) -> None:
    """R1: last ep aired >= 7d, owned <= half → season wanted enqueued."""
    ref = MediaRef(tvdb_id=99)
    fid = store.follow.add(FollowedSeries(media_ref=ref, title="Severance", added_at=1))
    today = date(2024, 6, 15)
    eps = _aired_season(ref, 2, 6, today=today, last_days_ago=14)
    # Own 2 of 6 → 2 <= 3 (half) → enqueue
    owned = _StubPerEpisodeOwnership({(2, 1), (2, 2)})
    bus = EventBus()
    enqueued: list[WantedEnqueued] = []
    bus.subscribe(WantedEnqueued, enqueued.append)

    svc = DetectService(
        store=store,
        ownership=owned,
        registry=MagicMock(),
        event_bus=bus,
        config=_config(),
    )
    with patch("personalscraper.acquire.detect.poll_catalog", return_value=_catalogs(eps)):
        result = svc.run(series=None, dry_run=False, today=today, now=100)

    assert result.status is DetectStatus.OK
    season_actions = [a for a in result.actions if a.kind == "season"]
    assert len(season_actions) == 1
    assert season_actions[0].outcome is DetectOutcome.ENQUEUED
    season_wanted = store.wanted.find(followed_id=fid, kind="season", season=2, episode=None)
    assert season_wanted is not None and season_wanted.kind == "season"
    season_emitted = [e for e in enqueued if e.kind == "season"]
    assert len(season_emitted) == 1


def test_season_detect_skips_mid_season_break_and_keeps_episodes_live(store: ConcreteAcquireStore) -> None:
    """F2 REGRESSION: a mid-season break must NOT mint a season wanted.

    10-episode season, 4 aired (last one 20 days ago), 6 announced future.
    The old code counted only AIRED episodes, so the break looked like a
    finished 4-episode season: it minted the season and absorbed the live
    episode wanteds. R1 requires the season's LAST episode to have aired.
    """
    ref = MediaRef(tvdb_id=99)
    fid = store.follow.add(FollowedSeries(media_ref=ref, title="Severance", added_at=1))
    today = date(2024, 6, 15)
    known = [
        AiredEpisode(
            media_ref=ref,
            season=2,
            episode=n,
            air_date=today - timedelta(days=20 + (4 - n)),  # eps 1-4 aired, last 20d ago
            title=f"Ep{n}",
        )
        for n in range(1, 5)
    ] + [
        AiredEpisode(
            media_ref=ref,
            season=2,
            episode=n,
            air_date=today + timedelta(days=(n - 4) * 7),  # eps 5-10 announced future
            title=f"Ep{n}",
        )
        for n in range(5, 11)
    ]
    # Live episode wanteds for the 4 aired episodes (what detect enqueued before).
    live_ids = [
        store.wanted.add(
            WantedItem(
                media_ref=ref,
                kind="episode",
                status="pending",
                enqueued_at=1,
                followed_id=fid,
                season=2,
                episode=n,
            )
        )
        for n in range(1, 5)
    ]

    bus = EventBus()
    absorbed_events: list[SeasonAbsorbedEpisodes] = []
    bus.subscribe(SeasonAbsorbedEpisodes, absorbed_events.append)

    svc = DetectService(
        store=store,
        ownership=_StubPerEpisodeOwnership(set()),
        registry=MagicMock(),
        event_bus=bus,
        config=_config(),
    )
    with patch("personalscraper.acquire.detect.poll_catalog", return_value=_catalogs(known)):
        result = svc.run(series=None, dry_run=False, today=today, now=100)

    # NO season action, NO season row.
    assert [a for a in result.actions if a.kind == "season"] == []
    assert store.wanted.find(followed_id=fid, kind="season", season=2, episode=None) is None

    # The live episode wanteds were NOT absorbed.
    assert absorbed_events == []
    for wid in live_ids:
        row = store.wanted.get(wid)
        assert row is not None and row.status == "pending", f"episode {wid} must stay live"


def test_season_detect_skips_when_last_aired_six_days_ago(store: ConcreteAcquireStore) -> None:
    """F2: all aired but the last episode aired 6 days ago → NOT enqueued.

    Pins the exact 7-day threshold from the inside (the 3-day test is weaker):
    6 days is one short of the inclusive >= 7d edge.
    """
    ref = MediaRef(tvdb_id=99)
    fid = store.follow.add(FollowedSeries(media_ref=ref, title="Severance", added_at=1))
    today = date(2024, 6, 15)
    eps = _aired_season(ref, 2, 6, today=today, last_days_ago=6)

    svc = DetectService(
        store=store,
        ownership=_StubPerEpisodeOwnership(set()),
        registry=MagicMock(),
        event_bus=EventBus(),
        config=_config(),
    )
    with patch("personalscraper.acquire.detect.poll_catalog", return_value=_catalogs(eps)):
        result = svc.run(series=None, dry_run=False, today=today, now=100)

    assert [a for a in result.actions if a.kind == "season"] == []
    assert store.wanted.find(followed_id=fid, kind="season", season=2, episode=None) is None


def test_season_detect_skips_when_last_ep_recent(store: ConcreteAcquireStore) -> None:
    """R1(b): last ep aired < 7d ago → no season wanted."""
    ref = MediaRef(tvdb_id=99)
    store.follow.add(FollowedSeries(media_ref=ref, title="Severance", added_at=1))
    today = date(2024, 6, 15)
    eps = _aired_season(ref, 2, 4, today=today, last_days_ago=3)  # 3d ago < 7d
    owned = _StubPerEpisodeOwnership(set())

    svc = DetectService(
        store=store,
        ownership=owned,
        registry=MagicMock(),
        event_bus=EventBus(),
        config=_config(),
    )
    with patch("personalscraper.acquire.detect.poll_catalog", return_value=_catalogs(eps)):
        result = svc.run(series=None, dry_run=False, today=today, now=100)

    season_actions = [a for a in result.actions if a.kind == "season"]
    assert len(season_actions) == 0


def test_season_detect_skips_when_more_than_half_owned(store: ConcreteAcquireStore) -> None:
    """R1(c): owned > total/2 → skip."""
    ref = MediaRef(tvdb_id=99)
    store.follow.add(FollowedSeries(media_ref=ref, title="Severance", added_at=1))
    today = date(2024, 6, 15)
    eps = _aired_season(ref, 2, 6, today=today, last_days_ago=14)
    owned = _StubPerEpisodeOwnership({(2, 1), (2, 2), (2, 3), (2, 4)})  # 4 of 6

    svc = DetectService(
        store=store,
        ownership=owned,
        registry=MagicMock(),
        event_bus=EventBus(),
        config=_config(),
    )
    with patch("personalscraper.acquire.detect.poll_catalog", return_value=_catalogs(eps)):
        result = svc.run(series=None, dry_run=False, today=today, now=100)

    season_actions = [a for a in result.actions if a.kind == "season"]
    assert len(season_actions) == 0


def test_season_detect_skips_when_fully_owned(store: ConcreteAcquireStore) -> None:
    """R1(e): owned == total → skip."""
    ref = MediaRef(tvdb_id=99)
    store.follow.add(FollowedSeries(media_ref=ref, title="Severance", added_at=1))
    today = date(2024, 6, 15)
    eps = _aired_season(ref, 2, 4, today=today, last_days_ago=14)
    owned = _StubPerEpisodeOwnership({(2, 1), (2, 2), (2, 3), (2, 4)})

    svc = DetectService(
        store=store,
        ownership=owned,
        registry=MagicMock(),
        event_bus=EventBus(),
        config=_config(),
    )
    with patch("personalscraper.acquire.detect.poll_catalog", return_value=_catalogs(eps)):
        result = svc.run(series=None, dry_run=False, today=today, now=100)

    season_actions = [a for a in result.actions if a.kind == "season"]
    assert len(season_actions) == 0


def test_season_detect_skips_when_duplicate(store: ConcreteAcquireStore) -> None:
    """R1(d): live season wanted already exists → skip."""
    ref = MediaRef(tvdb_id=99)
    fid = store.follow.add(FollowedSeries(media_ref=ref, title="Severance", added_at=1))
    # Pre-insert a season wanted
    store.wanted.add(
        WantedItem(
            media_ref=ref,
            kind="season",
            status="pending",
            enqueued_at=1,
            followed_id=fid,
            season=2,
            episode=None,
        )
    )
    today = date(2024, 6, 15)
    eps = _aired_season(ref, 2, 6, today=today, last_days_ago=14)
    owned = _StubPerEpisodeOwnership(set())

    svc = DetectService(
        store=store,
        ownership=owned,
        registry=MagicMock(),
        event_bus=EventBus(),
        config=_config(),
    )
    with patch("personalscraper.acquire.detect.poll_catalog", return_value=_catalogs(eps)):
        result = svc.run(series=None, dry_run=False, today=today, now=100)

    season_actions = [a for a in result.actions if a.kind == "season"]
    assert len(season_actions) == 0


def test_season_detect_reopens_an_abandoned_season(store: ConcreteAcquireStore) -> None:
    """R1(d): an abandoned season row of an unowned season is reopened, never skipped for life."""
    ref = MediaRef(tvdb_id=99)
    fid = store.follow.add(FollowedSeries(media_ref=ref, title="Severance", added_at=1))
    wid = store.wanted.add(
        WantedItem(
            media_ref=ref, kind="season", status="pending", enqueued_at=1, followed_id=fid, season=2, episode=None
        )
    )
    store.wanted.set_status(wid, "abandoned")
    today = date(2024, 6, 15)
    eps = _aired_season(ref, 2, 6, today=today, last_days_ago=14)

    svc = DetectService(
        store=store,
        ownership=_StubPerEpisodeOwnership(set()),
        registry=MagicMock(),
        event_bus=EventBus(),
        config=_config(),
    )
    with patch("personalscraper.acquire.detect.poll_catalog", return_value=_catalogs(eps)):
        result = svc.run(series=None, dry_run=False, today=today, now=100 * 86_400)

    assert [a.outcome for a in result.actions if a.kind == "season"] == [DetectOutcome.RESURRECTED]
    assert store.wanted.get(wid).status == "pending"  # type: ignore[union-attr]


def test_a_reopened_season_absorbs_its_episodes(store: ConcreteAcquireStore) -> None:
    """The season's ask back beside six of its episodes' asked for each release twice, and listed them all."""
    ref = MediaRef(tvdb_id=99)
    fid = store.follow.add(FollowedSeries(media_ref=ref, title="Severance", added_at=1))
    wid = store.wanted.add(
        WantedItem(
            media_ref=ref, kind="season", status="pending", enqueued_at=1, followed_id=fid, season=2, episode=None
        )
    )
    store.wanted.set_status(wid, "abandoned")
    today = date(2024, 6, 15)
    bus = EventBus()
    absorbed: list[SeasonAbsorbedEpisodes] = []
    bus.subscribe(SeasonAbsorbedEpisodes, absorbed.append)
    svc = DetectService(
        store=store,
        ownership=_StubPerEpisodeOwnership(set()),
        registry=MagicMock(),
        event_bus=bus,
        config=_config(),
    )

    eps = _aired_season(ref, 2, 6, today=today, last_days_ago=14)
    with patch("personalscraper.acquire.detect.poll_catalog", return_value=_catalogs(eps)):
        svc.run(series=None, dry_run=False, today=today, now=100 * 86_400)

    episodes = store.wanted.list_for_followed(fid, kind="episode")
    assert [(one.status, one.absorbed_by) for one in episodes] == [("absorbed", wid)] * 6
    assert [(one.season_wanted_id, len(one.absorbed_ids)) for one in absorbed] == [(wid, 6)]


def test_a_show_is_written_as_one_unit_and_said_once_written(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """« In progress » read 246, then 15: the queue listed each episode of long seasons before their seasons did.

    Another connection reads the store at each write of the pass, and each event: none sees an episode
    waiting beside its season, nor a show half written.
    """
    ref = MediaRef(tvdb_id=99)
    store.follow.add(FollowedSeries(media_ref=ref, title="Severance", added_at=1))
    today = date(2024, 6, 15)
    seen: list[tuple[int, int]] = []

    def look(*_: object) -> None:
        with closing(sqlite3.connect(tmp_path / "acquire.db")) as conn:
            rows = conn.execute("SELECT kind, COUNT(*) FROM wanted WHERE status = 'pending' GROUP BY kind").fetchall()
        waiting = dict(rows)
        seen.append((waiting.get("season", 0), waiting.get("episode", 0)))

    add = store.wanted.add

    def add_and_look(item: WantedItem) -> int:
        row = add(item)
        look()
        return row

    bus = EventBus()
    bus.subscribe(WantedEnqueued, look)
    bus.subscribe(SeasonAbsorbedEpisodes, look)
    svc = DetectService(
        store=store, ownership=_StubPerEpisodeOwnership(set()), registry=MagicMock(), event_bus=bus, config=_config()
    )
    eps = [
        *_aired_season(ref, 1, 6, today=today, last_days_ago=300),
        *_aired_season(ref, 2, 6, today=today, last_days_ago=14),
    ]
    with (
        patch("personalscraper.acquire.detect.poll_catalog", return_value=_catalogs(eps)),
        patch.object(store.wanted, "add", side_effect=add_and_look),
    ):
        svc.run(series=None, dry_run=False, today=today, now=100 * 86_400)

    assert set(seen) == {(0, 0), (2, 0)}


def test_season_detect_absorbs_episode_wanteds(store: ConcreteAcquireStore) -> None:
    """R5: enqueued season absorbs live episode wanteds."""
    ref = MediaRef(tvdb_id=99)
    fid = store.follow.add(FollowedSeries(media_ref=ref, title="Severance", added_at=1))
    # Pre-insert episode wanteds for the season
    for ep_num in range(1, 7):
        store.wanted.add(
            WantedItem(
                media_ref=ref,
                kind="episode",
                status="pending",
                enqueued_at=1,
                followed_id=fid,
                season=2,
                episode=ep_num,
            )
        )
    today = date(2024, 6, 15)
    eps = _aired_season(ref, 2, 6, today=today, last_days_ago=14)
    owned = _StubPerEpisodeOwnership({(2, 1), (2, 2)})  # 2 owned, 4 unowned → 2 <= 3
    bus = EventBus()
    absorbed_events: list[SeasonAbsorbedEpisodes] = []
    bus.subscribe(SeasonAbsorbedEpisodes, absorbed_events.append)

    svc = DetectService(
        store=store,
        ownership=owned,
        registry=MagicMock(),
        event_bus=bus,
        config=_config(),
    )
    with patch("personalscraper.acquire.detect.poll_catalog", return_value=_catalogs(eps)):
        result = svc.run(series=None, dry_run=False, today=today, now=100)

    assert result.status is DetectStatus.OK
    assert len(absorbed_events) == 1
    assert absorbed_events[0].season == 2
    assert len(absorbed_events[0].absorbed_ids) == 4  # 4 unowned → 4 pending eps absorbed

    # Verify episode rows are now absorbed (or done for reconcile-closed owned ones)
    for ep_num in range(1, 7):
        row = store.wanted.find(followed_id=fid, kind="episode", season=2, episode=ep_num)
        assert row is not None
        if (2, ep_num) in owned._owned_eps:
            assert row.status == "done"  # reconcile closed these owned pre-inserted rows
        else:
            assert row.status == "absorbed"


def test_season_detect_names_only_the_rows_it_absorbed(store: ConcreteAcquireStore) -> None:
    """Row 713: a sibling held for a person's pick stays live, and the event does not name it."""
    ref = MediaRef(tvdb_id=99)
    fid = store.follow.add(FollowedSeries(media_ref=ref, title="Severance", added_at=1))
    ids = [
        store.wanted.add(
            WantedItem(
                media_ref=ref,
                kind="episode",
                status="pending",
                enqueued_at=1,
                followed_id=fid,
                season=2,
                episode=n,
            )
        )
        for n in range(1, 7)
    ]
    held = ids[2]
    store.wanted.record_grab_failure(held, CHOSEN_RELEASE_GONE, 1)
    today = date(2024, 6, 15)
    bus = EventBus()
    absorbed_events: list[SeasonAbsorbedEpisodes] = []
    bus.subscribe(SeasonAbsorbedEpisodes, absorbed_events.append)
    svc = DetectService(
        store=store,
        ownership=_StubPerEpisodeOwnership(set()),
        registry=MagicMock(),
        event_bus=bus,
        config=_config(),
    )

    with patch(
        "personalscraper.acquire.detect.poll_catalog",
        return_value=_catalogs(_aired_season(ref, 2, 6, today=today, last_days_ago=14)),
    ):
        svc.run(series=None, dry_run=False, today=today, now=100)

    assert store.wanted.get(held).status == "pending", "the held row is still its person's to choose"  # type: ignore[union-attr]
    (event,) = absorbed_events
    assert sorted(event.absorbed_ids) == sorted(i for i in ids if i != held), "the event names what the store absorbed"


def test_season_detect_boundary_exactly_7_days(store: ConcreteAcquireStore) -> None:
    """R1 boundary: last ep aired exactly 7 days ago → enqueue."""
    ref = MediaRef(tvdb_id=99)
    store.follow.add(FollowedSeries(media_ref=ref, title="Severance", added_at=1))
    today = date(2024, 6, 15)
    eps = _aired_season(ref, 2, 6, today=today, last_days_ago=7)  # exactly 7
    owned = _StubPerEpisodeOwnership(set())

    svc = DetectService(
        store=store,
        ownership=owned,
        registry=MagicMock(),
        event_bus=EventBus(),
        config=_config(),
    )
    with patch("personalscraper.acquire.detect.poll_catalog", return_value=_catalogs(eps)):
        result = svc.run(series=None, dry_run=False, today=today, now=100)

    season_actions = [a for a in result.actions if a.kind == "season"]
    assert len(season_actions) == 1


def test_season_detect_boundary_exactly_half_owned(store: ConcreteAcquireStore) -> None:
    """R1 boundary: exactly half owned → enqueue."""
    ref = MediaRef(tvdb_id=99)
    store.follow.add(FollowedSeries(media_ref=ref, title="Severance", added_at=1))
    today = date(2024, 6, 15)
    eps = _aired_season(ref, 2, 6, today=today, last_days_ago=14)
    owned = _StubPerEpisodeOwnership({(2, 1), (2, 2), (2, 3)})  # exactly 3 of 6

    svc = DetectService(
        store=store,
        ownership=owned,
        registry=MagicMock(),
        event_bus=EventBus(),
        config=_config(),
    )
    with patch("personalscraper.acquire.detect.poll_catalog", return_value=_catalogs(eps)):
        result = svc.run(series=None, dry_run=False, today=today, now=100)

    season_actions = [a for a in result.actions if a.kind == "season"]
    assert len(season_actions) == 1


def test_season_detect_dry_run_no_writes(store: ConcreteAcquireStore) -> None:
    """Dry-run: actions recorded but no wanted rows / events."""
    ref = MediaRef(tvdb_id=99)
    store.follow.add(FollowedSeries(media_ref=ref, title="Severance", added_at=1))
    today = date(2024, 6, 15)
    eps = _aired_season(ref, 2, 6, today=today, last_days_ago=14)
    owned = _StubPerEpisodeOwnership(set())

    bus = EventBus()
    emitted: list[WantedEnqueued] = []
    bus.subscribe(WantedEnqueued, emitted.append)

    svc = DetectService(
        store=store,
        ownership=owned,
        registry=MagicMock(),
        event_bus=bus,
        config=_config(),
    )
    with patch("personalscraper.acquire.detect.poll_catalog", return_value=_catalogs(eps)):
        result = svc.run(series=None, dry_run=True, today=today, now=100)

    season_actions = [a for a in result.actions if a.kind == "season"]
    assert len(season_actions) == 1
    # Dry-run: no wanted row persisted
    assert store.wanted.find(followed_id=1, kind="season", season=2, episode=None) is None
    # Dry-run: no events emitted
    assert len(emitted) == 0


class TestSeriesStatusPersistence:
    """Detect records the provider's production status — and never blanks it.

    « Terminé » on a card rests on this column. What writes it must therefore be
    as careful as what reads it: a poll that says nothing is ignorance, and
    overwriting a known « Ended » with ignorance silently demotes a finished
    series back to « À jour ».
    """

    def test_a_named_status_is_written(self, store: ConcreteAcquireStore) -> None:
        """The status the provider named lands on the follow row."""
        ref = MediaRef(tvdb_id=371572)
        fid = store.follow.add(FollowedSeries(media_ref=ref, title="Silo", added_at=1))
        catalog = SeriesCatalog(followed_id=fid, media_ref=ref, series_status="Ended", episodes=[])

        with patch("personalscraper.acquire.detect.poll_catalog", return_value=[catalog]):
            _service(store, _StubOwnership(set()), EventBus()).run(
                series=None, dry_run=False, today=date(2024, 1, 1), now=100
            )

        assert _series_status_of(store, fid) == "Ended"

    def test_a_silent_provider_does_not_blank_a_known_status(self, store: ConcreteAcquireStore) -> None:
        """A poll that names no status leaves the stored one alone.

        This is the demotion guard: ``NULL`` reads as « not known to have
        ended », so blanking « Ended » on one silent pass would move a finished
        series back to « À jour » with nothing having changed in the world.
        """
        ref = MediaRef(tvdb_id=371572)
        fid = store.follow.add(FollowedSeries(media_ref=ref, title="Silo", added_at=1))
        store.follow.set_series_status(fid, "Ended")
        silent = SeriesCatalog(followed_id=fid, media_ref=ref, series_status=None, episodes=[])

        with patch("personalscraper.acquire.detect.poll_catalog", return_value=[silent]):
            _service(store, _StubOwnership(set()), EventBus()).run(
                series=None, dry_run=False, today=date(2024, 1, 1), now=100
            )

        assert _series_status_of(store, fid) == "Ended"

    def test_a_dry_run_writes_nothing(self, store: ConcreteAcquireStore) -> None:
        """--dry-run stays read-only, statuses included."""
        ref = MediaRef(tvdb_id=371572)
        fid = store.follow.add(FollowedSeries(media_ref=ref, title="Silo", added_at=1))
        catalog = SeriesCatalog(followed_id=fid, media_ref=ref, series_status="Ended", episodes=[])

        with patch("personalscraper.acquire.detect.poll_catalog", return_value=[catalog]):
            _service(store, _StubOwnership(set()), EventBus()).run(
                series=None, dry_run=True, today=date(2024, 1, 1), now=100
            )

        assert _series_status_of(store, fid) is None

    def test_a_status_change_is_followed(self, store: ConcreteAcquireStore) -> None:
        """A series that ends between two polls has its row updated.

        The status is not write-once: « Continuing » becomes « Ended » the day
        the provider says so, and the card must follow the same day.
        """
        ref = MediaRef(tvdb_id=371572)
        fid = store.follow.add(FollowedSeries(media_ref=ref, title="Silo", added_at=1))
        store.follow.set_series_status(fid, "Continuing")
        ended = SeriesCatalog(followed_id=fid, media_ref=ref, series_status="Ended", episodes=[])

        with patch("personalscraper.acquire.detect.poll_catalog", return_value=[ended]):
            _service(store, _StubOwnership(set()), EventBus()).run(
                series=None, dry_run=False, today=date(2024, 1, 1), now=100
            )

        assert _series_status_of(store, fid) == "Ended"


def _series_status_of(store: ConcreteAcquireStore, followed_id: int) -> str | None:
    """Read the stored production status straight from the row.

    Args:
        store: The open acquire store.
        followed_id: Rowid of the follow.

    Returns:
        The stored ``series_status``, or ``None``.
    """
    # the column has no reader yet
    row = store._conn.execute("SELECT series_status FROM followed_series WHERE id = ?", (followed_id,)).fetchone()
    return None if row is None else row[0]


# ---------------------------------------------------------------------------
# Original-title backfill (#435 — cross-language movie identity)
# ---------------------------------------------------------------------------


class _FakeMovieDetails:
    """Minimal movie-details payload carrying only what the backfill reads."""

    def __init__(self, original_title: str, year: int | None = None, original_language: str | None = None) -> None:
        self.original_title = original_title
        self.year = year
        self.original_language = original_language


class _FakeTmdb:
    """TMDB stand-in recording get_movie / get_tv calls."""

    def __init__(
        self,
        original_title: str = "Before I Go to Sleep",
        *,
        boom: Exception | None = None,
        year: int | None = None,
        original_language: str | None = None,
    ) -> None:
        self._original_title = original_title
        self._boom = boom
        self._year = year
        self._original_language = original_language
        self.calls: list[int] = []
        self.tv_calls: list[int] = []

    def get_movie(self, movie_id: int) -> _FakeMovieDetails:
        self.calls.append(movie_id)
        if self._boom is not None:
            raise self._boom
        return _FakeMovieDetails(self._original_title, self._year, self._original_language)

    def get_tv(self, tv_id: int) -> _FakeMovieDetails:
        self.tv_calls.append(tv_id)
        if self._boom is not None:
            raise self._boom
        return _FakeMovieDetails(self._original_title, self._year, self._original_language)


def _registry_with(tmdb: _FakeTmdb) -> MagicMock:
    """A registry whose ``get('tmdb')`` returns the fake client."""
    registry = MagicMock()
    registry.get.side_effect = lambda name: tmdb if name == "tmdb" else (_ for _ in ()).throw(KeyError(name))
    return registry


def _movie_follow(
    store: ConcreteAcquireStore, *, original_title: str | None = None, original_language: str | None = None
) -> int:
    """Persist an active movie follow (the prod #435 row shape) and return its id."""
    return store.follow.add(
        FollowedSeries(
            media_ref=MediaRef(tmdb_id=204922),
            title="Avant d'aller dormir",
            added_at=1,
            kind="movie",
            year=2014,
            original_title=original_title,
            original_language=original_language,
        )
    )


def _original_title_of(store: ConcreteAcquireStore, followed_id: int) -> str | None:
    """Read the stored original title straight from the row."""
    fetched = store.follow.get(followed_id)
    assert fetched is not None
    return fetched.original_title


def test_detect_backfills_missing_movie_original_title(store: ConcreteAcquireStore) -> None:
    """#435: an un-healed movie follow gets its original title from TMDB at detect."""
    fid = _movie_follow(store)
    tmdb = _FakeTmdb()
    service = DetectService(
        store=store,
        ownership=_StubOwnership(set()),
        registry=_registry_with(tmdb),
        event_bus=EventBus(),
        config=_config(),
    )

    service.run(series=None, dry_run=False, today=date(2024, 1, 1), now=100)

    assert tmdb.calls == [204922], "the backfill must query TMDB with its OWN id"
    assert _original_title_of(store, fid) == "Before I Go to Sleep"


def _detect_with(store: ConcreteAcquireStore, tmdb: _FakeTmdb) -> None:
    """Run one detect pass whose registry serves *tmdb*."""
    DetectService(
        store=store,
        ownership=_StubOwnership(set()),
        registry=_registry_with(tmdb),
        event_bus=EventBus(),
        config=_config(),
    ).run(series=None, dry_run=False, today=date(2024, 1, 1), now=100)


def test_detect_stores_an_undated_film_year_with_its_original_title(store: ConcreteAcquireStore) -> None:
    """Row 851: the backfill's answer carries the film's year, stored when the follow has none."""
    fid = store.follow.add(
        FollowedSeries(media_ref=MediaRef(tmdb_id=990002), title="Invented Saga 5", added_at=1, kind="movie")
    )

    _detect_with(store, _FakeTmdb(original_title="Invented Saga 5", year=2031))

    fetched = store.follow.get(fid)
    assert fetched is not None and fetched.year == 2031


def test_detect_keeps_a_film_year_already_stored(store: ConcreteAcquireStore) -> None:
    """Row 851: a follow's own year is never replaced by the provider's."""
    fid = _movie_follow(store)

    _detect_with(store, _FakeTmdb(year=2031))

    fetched = store.follow.get(fid)
    assert fetched is not None and fetched.year == 2014


def test_detect_stores_an_undated_show_year(store: ConcreteAcquireStore) -> None:
    """A show followed while its provider was away gets its year with the answer that heals its titles."""
    fid = store.follow.add(
        FollowedSeries(media_ref=MediaRef(tmdb_id=990003), title="Invented Show", added_at=1, kind="show")
    )

    _detect_with(store, _FakeTmdb(original_title="Invented Show", year=2031))

    fetched = store.follow.get(fid)
    assert fetched is not None and fetched.year == 2031


def test_detect_backfill_skips_healed_rows(store: ConcreteAcquireStore) -> None:
    """#435, row 857: a non-NULL original_title and original_language mean healed — no provider call, ever."""
    healed = _movie_follow(store, original_title="Before I Go to Sleep", original_language="en")
    # Its release was read too (row 813): a released film is asked nothing more.
    store.follow.set_release(healed, release_date="2014-09-05", unreleased=False, read_at=1)
    tmdb = _FakeTmdb()
    service = DetectService(
        store=store,
        ownership=_StubOwnership(set()),
        registry=_registry_with(tmdb),
        event_bus=EventBus(),
        config=_config(),
    )

    service.run(series=None, dry_run=False, today=date(2024, 1, 1), now=100)

    assert tmdb.calls == [], "a healed row must never be refetched"


def test_detect_backfill_heals_the_original_language_of_a_titled_row(store: ConcreteAcquireStore) -> None:
    """Row 857: a row whose title is healed but not its language is asked once; the title stays."""
    fid = _movie_follow(store, original_title="Kept Original")
    tmdb = _FakeTmdb(original_title="Provider Original", original_language="en")
    service = DetectService(
        store=store,
        ownership=_StubOwnership(set()),
        registry=_registry_with(tmdb),
        event_bus=EventBus(),
        config=_config(),
    )

    service.run(series=None, dry_run=False, today=date(2024, 1, 1), now=100)
    service.run(series=None, dry_run=False, today=date(2024, 1, 1), now=200)

    row = store.follow.get(fid)
    assert row is not None
    assert row.original_language == "en"
    assert row.original_title == "Kept Original"
    assert tmdb.calls == [204922], "healed by the first run, never asked again"


def test_detect_backfill_stores_und_when_the_provider_names_no_language(store: ConcreteAcquireStore) -> None:
    """Row 857: an answer with no original language heals the row as ``und`` (unknown, not French)."""
    fid = _movie_follow(store)
    service = DetectService(
        store=store,
        ownership=_StubOwnership(set()),
        registry=_registry_with(_FakeTmdb()),
        event_bus=EventBus(),
        config=_config(),
    )

    service.run(series=None, dry_run=False, today=date(2024, 1, 1), now=100)

    row = store.follow.get(fid)
    assert row is not None
    assert row.original_language == "und"


def test_detect_backfill_provider_failure_is_fail_soft(store: ConcreteAcquireStore) -> None:
    """#435: a TMDB outage logs and leaves the row NULL — detect completes normally."""
    fid = _movie_follow(store)
    tmdb = _FakeTmdb(boom=RuntimeError("tmdb down"))
    service = DetectService(
        store=store,
        ownership=_StubOwnership(set()),
        registry=_registry_with(tmdb),
        event_bus=EventBus(),
        config=_config(),
    )

    result = service.run(series=None, dry_run=False, today=date(2024, 1, 1), now=100)

    assert result.status is DetectStatus.OK
    assert _original_title_of(store, fid) is None


def test_detect_backfill_blank_provider_answer_heals_with_display_title(store: ConcreteAcquireStore) -> None:
    """#435 review: a SUCCESSFUL answer with no usable original title still heals.

    ``MediaDetails.original_title`` defaults to ``""`` — leaving such a row
    NULL would refetch it on every detect run forever, breaking the
    « fetched at most once » contract. The display title is persisted instead
    (VERBATIM rule: non-NULL ⇒ healed), and the second run makes no call.
    """
    fid = _movie_follow(store)
    tmdb = _FakeTmdb(original_title="")
    service = DetectService(
        store=store,
        ownership=_StubOwnership(set()),
        registry=_registry_with(tmdb),
        event_bus=EventBus(),
        config=_config(),
    )

    service.run(series=None, dry_run=False, today=date(2024, 1, 1), now=100)
    assert _original_title_of(store, fid) == "Avant d'aller dormir", "blank answer heals with the display title"

    service.run(series=None, dry_run=False, today=date(2024, 1, 2), now=200)
    assert tmdb.calls == [204922], "healed row must not be refetched on the next run"


def test_detect_backfill_skipped_on_dry_run(store: ConcreteAcquireStore) -> None:
    """#435: dry-run makes no provider call and persists nothing."""
    fid = _movie_follow(store)
    tmdb = _FakeTmdb()
    service = DetectService(
        store=store,
        ownership=_StubOwnership(set()),
        registry=_registry_with(tmdb),
        event_bus=EventBus(),
        config=_config(),
    )

    service.run(series=None, dry_run=True, today=date(2024, 1, 1), now=100)

    assert tmdb.calls == []
    assert _original_title_of(store, fid) is None


def test_detect_backfill_covers_shows_via_get_tv(store: ConcreteAcquireStore) -> None:
    """#435 (open item 3): a show follow heals through get_tv with its OWN tmdb id.

    Shows need the original title too — not for the identity filter (episode
    identity is the SxxEyy marker) but for the original-title retry QUERY.
    """
    fid = store.follow.add(
        FollowedSeries(
            media_ref=MediaRef(tvdb_id=359570, tmdb_id=71325),
            title="La Défunte",
            added_at=1,
            kind="show",
        )
    )
    tmdb = _FakeTmdb(original_title="Dead to Me")
    service = DetectService(
        store=store,
        ownership=_StubOwnership(set()),
        registry=_registry_with(tmdb),
        event_bus=EventBus(),
        config=_config(),
    )

    with patch("personalscraper.acquire.detect.poll_catalog", return_value=[]):
        service.run(series=None, dry_run=False, today=date(2024, 1, 1), now=100)

    assert tmdb.tv_calls == [71325], "a show heals via get_tv with the TMDB id, never the TVDB one"
    assert tmdb.calls == [], "a show must never go through get_movie"
    assert _original_title_of(store, fid) == "Dead to Me"


def test_detect_backfill_is_capped_per_run(store: ConcreteAcquireStore, monkeypatch: pytest.MonkeyPatch) -> None:
    """#435 review: the synchronous heal is bounded per run; the next run drains more."""
    from personalscraper.acquire import detect as detect_module

    monkeypatch.setattr(detect_module, "_ORIGINAL_TITLE_BACKFILL_CAP", 1)
    fid_a = store.follow.add(FollowedSeries(media_ref=MediaRef(tmdb_id=101), title="Film A", added_at=1, kind="movie"))
    fid_b = store.follow.add(FollowedSeries(media_ref=MediaRef(tmdb_id=102), title="Film B", added_at=1, kind="movie"))
    tmdb = _FakeTmdb(original_title="Original")
    service = DetectService(
        store=store,
        ownership=_StubOwnership(set()),
        registry=_registry_with(tmdb),
        event_bus=EventBus(),
        config=_config(),
    )

    service.run(series=None, dry_run=False, today=date(2024, 1, 1), now=100)
    assert len(tmdb.calls) == 1, "one run heals at most CAP rows"
    assert _original_title_of(store, fid_a) == "Original"
    assert _original_title_of(store, fid_b) is None

    service.run(series=None, dry_run=False, today=date(2024, 1, 2), now=200)
    assert _original_title_of(store, fid_b) == "Original", "the next run drains the remainder"


# ---------------------------------------------------------------------------
# TVDB-only show heal — a follow named in the ORIGINAL language (One Punch Man)
# ---------------------------------------------------------------------------

#: The TVDB search card's ``name`` for tvdb 293088: the ORIGINAL-language title.
_ORIGINAL_LANGUAGE_TITLE = "\u30ef\u30f3\u30d1\u30f3\u30de\u30f3"  # ワンパンマン
#: TVDB's by-id details in the configured language for the same series.
_LOCALIZED_TITLE = "One-Punch Man"
#: A real c411 release of that season (the pack the operator pointed at).
_REAL_SEASON_ONE_PACK = "One.Punch.Man.2015.S01.OAV.MULTI.VFF.1080p.BluRay.EAC3.2.0.x265-ASKO"


class _FakeTvdb:
    """TVDB stand-in answering ``get_tv`` with a localized title, and the original language when given."""

    def __init__(self, title: str, original_language: str | None = None, default_title: str | None = None) -> None:
        self._title = title
        self._original_language = original_language
        self._default_title = default_title
        self.tv_calls: list[int] = []

    def get_tv(self, tv_id: int) -> SimpleNamespace:
        self.tv_calls.append(tv_id)
        answer = SimpleNamespace(
            title=self._title, original_title="", original_language=self._original_language, year=2015
        )
        if self._default_title is not None:
            answer.default_title = self._default_title
        return answer


def _registry_with_tvdb(tvdb: _FakeTvdb) -> MagicMock:
    """A registry that knows only TVDB (``get('tmdb')`` raises, as with no TMDB id)."""
    registry = MagicMock()
    registry.get.side_effect = lambda name: tvdb if name == "tvdb" else (_ for _ in ()).throw(KeyError(name))
    return registry


def _tvdb_only_show(store: ConcreteAcquireStore) -> int:
    """Persist the production row shape: TVDB id only, original-language title, no original_title."""
    return store.follow.add(
        FollowedSeries(
            media_ref=MediaRef(tvdb_id=293088),
            title=_ORIGINAL_LANGUAGE_TITLE,
            added_at=1,
            kind="show",
        )
    )


def test_detect_heals_tvdb_only_show_named_in_original_language(store: ConcreteAcquireStore) -> None:
    """A TVDB-only show named in its original language gets the localized name.

    The web add-by-search stored the TVDB card's ``name`` (« ワンパンマン »),
    and the TMDB-only heal never reached a follow with no TMDB id: every
    season search sent « ワンパンマン S01 » and the season identity guard,
    comparing the real « One.Punch.Man… » packs to the Japanese title alone,
    dropped them all (no_matching_season). The heal gives the follow the TVDB
    name in the configured language as its title and keeps the original one,
    so the query and the guard carry both spellings.
    """
    from personalscraper.acquire._filters import filter_to_season
    from personalscraper.api.tracker._base import TrackerResult
    from personalscraper.core.units import ByteSize

    fid = _tvdb_only_show(store)
    tvdb = _FakeTvdb(_LOCALIZED_TITLE)
    service = DetectService(
        store=store,
        ownership=_StubOwnership(set()),
        registry=_registry_with_tvdb(tvdb),
        event_bus=EventBus(),
        config=_config(),
    )

    with patch("personalscraper.acquire.detect.poll_catalog", return_value=[]):
        service.run(series=None, dry_run=False, today=date(2024, 1, 1), now=100)

    healed = store.follow.get(fid)
    assert healed is not None
    assert tvdb.tv_calls == [293088], "the heal queries TVDB with its OWN id"
    assert healed.title == _LOCALIZED_TITLE
    assert healed.original_title == _ORIGINAL_LANGUAGE_TITLE
    assert healed.year == 2015, "its card had no year"

    real_pack = TrackerResult(
        provider="c411",
        tracker_id="t1",
        title=_REAL_SEASON_ONE_PACK,
        size=ByteSize(10_236_174_467),
        seeders=50,
        leechers=0,
        resolution="1080p",
        info_hash="06e151c768f488ce5dfb36ada03dc30f51643e0d",
        download_url="https://c411.test/torrent/1",
    )
    kept = filter_to_season([real_pack], 1, expected_count=12, titles=[healed.title, healed.original_title])
    assert kept == [real_pack], "the season guard must keep the real pack once the follow carries both names"


def test_detect_heal_of_tvdb_only_show_with_same_name_keeps_title(store: ConcreteAcquireStore) -> None:
    """When the localized name IS the stored title, only original_title heals (VERBATIM rule)."""
    fid = store.follow.add(
        FollowedSeries(media_ref=MediaRef(tvdb_id=350665), title="The Rookie", added_at=1, kind="show")
    )
    tvdb = _FakeTvdb("The Rookie")
    service = DetectService(
        store=store,
        ownership=_StubOwnership(set()),
        registry=_registry_with_tvdb(tvdb),
        event_bus=EventBus(),
        config=_config(),
    )

    with patch("personalscraper.acquire.detect.poll_catalog", return_value=[]):
        service.run(series=None, dry_run=False, today=date(2024, 1, 1), now=100)
        service.run(series=None, dry_run=False, today=date(2024, 1, 2), now=200)

    healed = store.follow.get(fid)
    assert healed is not None
    assert healed.title == "The Rookie"
    assert healed.original_title == "The Rookie"
    assert tvdb.tv_calls == [350665], "a healed row is never refetched"


def _detect_once(store: ConcreteAcquireStore, tvdb: object) -> None:
    """Run one detect pass over the store with TVDB as the only provider."""
    service = DetectService(
        store=store,
        ownership=_StubOwnership(set()),
        registry=_registry_with_tvdb(tvdb),  # type: ignore[arg-type]  # a duck-typed fake
        event_bus=EventBus(),
        config=_config(),
    )
    with patch("personalscraper.acquire.detect.poll_catalog", return_value=[]):
        service.run(series=None, dry_run=False, today=date(2024, 1, 1), now=100)


def test_detect_heal_keeps_the_default_name_when_the_stored_title_is_already_translated(
    store: ConcreteAcquireStore,
) -> None:
    """The add screen posts the translated title: the heal then keeps TVDB's default name as the original."""
    fid = store.follow.add(
        FollowedSeries(media_ref=MediaRef(tvdb_id=900001), title="Kadrin Lowlands", added_at=1, kind="show")
    )
    _detect_once(store, _FakeTvdb("Kadrin Lowlands", default_title="Kadrin Vale"))
    healed = store.follow.get(fid)
    assert healed is not None
    assert healed.title == "Kadrin Lowlands"
    assert healed.original_title == "Kadrin Vale"


def test_detect_heal_keeps_the_default_name_when_the_translation_differs_from_the_posted_title(
    store: ConcreteAcquireStore,
) -> None:
    """A posted translated title that TVDB's by-id name differs from: the default name, not the posted one, is kept."""
    fid = store.follow.add(
        FollowedSeries(media_ref=MediaRef(tvdb_id=900001), title="Kadrin Lowlands", added_at=1, kind="show")
    )
    _detect_once(store, _FakeTvdb("Kadrin Lowland Chronicles", default_title="Kadrin Vale"))
    healed = store.follow.get(fid)
    assert healed is not None
    assert healed.title == "Kadrin Lowland Chronicles"
    assert healed.original_title == "Kadrin Vale"


def test_detect_heal_with_the_default_name_posted_is_unchanged(store: ConcreteAcquireStore) -> None:
    """A follow stored under the default name (the old card) heals as before: it becomes the original title."""
    fid = store.follow.add(
        FollowedSeries(media_ref=MediaRef(tvdb_id=900001), title="Kadrin Vale", added_at=1, kind="show")
    )
    _detect_once(store, _FakeTvdb("Kadrin Lowlands", default_title="Kadrin Vale"))
    healed = store.follow.get(fid)
    assert healed is not None
    assert (healed.title, healed.original_title) == ("Kadrin Lowlands", "Kadrin Vale")


def test_a_failed_heal_is_retried_by_the_next_detect_and_ends_with_the_default_name(
    store: ConcreteAcquireStore,
) -> None:
    """A heal TVDB could not answer leaves ``original_title`` NULL, and the next detect pass heals it.

    The window is a delay, not a wrong grab: the row is never marked healed by a failure.
    """

    class _DownThenUp(_FakeTvdb):
        """TVDB failing on its first by-id call, answering from the second."""

        def get_tv(self, tv_id: int) -> SimpleNamespace:
            if not self.tv_calls:
                self.tv_calls.append(tv_id)
                raise RuntimeError("TVDB is down")
            return super().get_tv(tv_id)

    fid = store.follow.add(
        FollowedSeries(media_ref=MediaRef(tvdb_id=900001), title="Kadrin Lowlands", added_at=1, kind="show")
    )
    tvdb = _DownThenUp("Kadrin Lowlands", default_title="Kadrin Vale")

    _detect_once(store, tvdb)
    first = store.follow.get(fid)
    assert first is not None
    assert (first.title, first.original_title) == ("Kadrin Lowlands", None), "a failed heal writes nothing"

    _detect_once(store, tvdb)
    second = store.follow.get(fid)
    assert second is not None
    assert (second.title, second.original_title) == ("Kadrin Lowlands", "Kadrin Vale")
    assert len(tvdb.tv_calls) == 2, "asked again by the next pass, then never again once healed"


def test_a_show_added_in_its_translated_title_is_still_found_by_its_default_name(
    store: ConcreteAcquireStore,
) -> None:
    """The whole chain, invented names: search card → posted title → heal → the season guard of the search pass.

    A TVDB search card with a ``fra`` translation shows the translated title on the add screen, the
    follow is stored under it, the heal reads TVDB's by-id answer and the search pass's season guard
    then accepts a release named by the default name and refuses one of another show.
    """
    from personalscraper.acquire._filters import filter_to_season
    from personalscraper.api.metadata.tvdb import TVDBClient
    from personalscraper.api.tracker._base import TrackerResult
    from personalscraper.app.acquisition.search import _medium_of
    from personalscraper.core.units import ByteSize
    from personalscraper.scraper.search_ranking import rank_search_results

    transport = MagicMock()
    client = TVDBClient.__new__(TVDBClient)
    client._api_key = "fake"  # type: ignore[attr-defined]
    client._tvdb_lang = "fra"  # type: ignore[attr-defined]
    client._language = "fr-FR"  # type: ignore[attr-defined]
    client._transport = transport  # type: ignore[attr-defined]

    # The add screen: the search card, ranked and shown.
    card = {
        "tvdb_id": "900001",
        "name": "Kadrin Vale",
        "type": "series",
        "year": "2021",
        "translations": {"eng": "Kadrin Vale", "fra": "Kadrin Lowlands"},
    }
    transport.get.return_value = {"status": "success", "data": [card]}
    ranked = rank_search_results("kadrin", client.search_series("kadrin"), kind="tv", now_year=2026)
    posted_title = _medium_of(ranked[0]).title
    assert posted_title == "Kadrin Lowlands"

    # createFollow stores the posted title verbatim (TVDB id only, no original title yet).
    fid = store.follow.add(
        FollowedSeries(media_ref=MediaRef(tvdb_id=900001), title=posted_title, added_at=1, kind="show")
    )

    # The prime's detect heals it through the real client: extended (default name) then the fra translation.
    transport.get.side_effect = [
        {"status": "success", "data": {"id": 900001, "name": "Kadrin Vale", "overview": ""}},
        {"status": "success", "data": {"name": "Kadrin Lowlands", "language": "fra"}},
    ]
    _detect_once(store, client)
    healed = store.follow.get(fid)
    assert healed is not None
    assert (healed.title, healed.original_title) == ("Kadrin Lowlands", "Kadrin Vale")

    def release(name: str, info_hash: str) -> TrackerResult:
        return TrackerResult(
            provider="tracker-a",
            tracker_id=name,
            title=name,
            size=ByteSize(10_000_000_000),
            seeders=10,
            leechers=0,
            resolution="1080p",
            info_hash=info_hash,
            download_url="https://tracker.test/torrent/1",
        )

    by_default_name = release("Kadrin.Vale.2021.S01.MULTI.1080p.WEB.x264-GRP", "a" * 40)
    other_show = release("Zorvak.Reach.2021.S01.MULTI.1080p.WEB.x264-GRP", "b" * 40)
    kept = filter_to_season(
        [by_default_name, other_show], 1, expected_count=10, titles=[healed.title, healed.original_title]
    )
    assert kept == [by_default_name]


def test_detect_heals_the_original_language_of_a_tvdb_only_show(store: ConcreteAcquireStore) -> None:
    """Row 857: a show keyed on TVDB alone stores the language TVDB's answer carries, so its untagged releases count."""
    fid = _tvdb_only_show(store)
    service = DetectService(
        store=store,
        ownership=_StubOwnership(set()),
        registry=_registry_with_tvdb(_FakeTvdb(_LOCALIZED_TITLE, original_language="fr")),
        event_bus=EventBus(),
        config=_config(),
    )

    with patch("personalscraper.acquire.detect.poll_catalog", return_value=[]):
        service.run(series=None, dry_run=False, today=date(2024, 1, 1), now=100)

    healed = store.follow.get(fid)
    assert healed is not None
    assert healed.original_language == "fr"


def test_detect_heals_the_original_language_of_a_one_off_request(store: ConcreteAcquireStore) -> None:
    """Row 857: a one-off request's season row is searched, so the request is healed like a follow."""
    fid = store.follow.add(
        FollowedSeries(media_ref=MediaRef(tmdb_id=990857), title="Invented Request", added_at=1, kind="show")
    )
    store._ensure_open().execute(  # noqa: SLF001 — no public writer of the request scope exists
        "UPDATE followed_series SET scope = 'request' WHERE id = ?", (fid,)
    )
    assert [r.id for r in store.follow.list_requests()] == [fid] and store.follow.list_active() == []
    tmdb = _FakeTmdb(original_title="Invented Request", original_language="fr")
    service = DetectService(
        store=store,
        ownership=_StubOwnership(set()),
        registry=_registry_with(tmdb),
        event_bus=EventBus(),
        config=_config(),
    )

    with patch("personalscraper.acquire.detect.poll_catalog", return_value=[]):
        service.run(series=None, dry_run=False, today=date(2024, 1, 1), now=100)

    healed = store.follow.get(fid)
    assert healed is not None
    assert healed.scope == "request"
    assert healed.original_language == "fr"
    assert tmdb.tv_calls == [990857]
