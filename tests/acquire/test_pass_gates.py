"""R6: Season cutoff fallback — re-enqueue missing episodes, set fallback_episodes.

Tests for the :meth:`PassGatesMixin._apply_cutoff_gate` season branch
and :meth:`PassGatesMixin._fallback_season`.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.acquire.cadence import Cadence, CadenceTier
from personalscraper.acquire.domain import FollowedSeries, WantedItem
from personalscraper.acquire.events import SeasonFellBackToEpisodes
from personalscraper.acquire.orchestrator import SearchVerdict
from personalscraper.acquire.service import AcquisitionService
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.identity import MediaRef

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a store on a temp acquire.db and close it afterwards."""
    cfg = AcquireConfig(db_path=tmp_path / "acquire.db")
    s = build_acquire_store(cfg)
    try:
        yield s
    finally:
        s.close()


def _finds_nothing() -> MagicMock:
    """Give an orchestrator whose searches find nothing: the split's episodes are searched in the same pass.

    Returns:
        The orchestrator.
    """
    orchestrator = MagicMock()
    orchestrator.search.return_value = SearchVerdict(disposition="not_found", outcome="no_candidates", found=0)
    return orchestrator


# Clock pinned so the cutoff math is deterministic. The items below are
# enqueued exactly at the 30d cutoff edge (ENQUEUED_CUTOFF), making them
# eligible for the cutoff gate.
_NOW = 2_000_000
_ENQUEUED_CUTOFF = _NOW - (30 * 24 * 3600)  # exactly 30d → past cutoff


def _canon_cadence() -> Cadence:
    """Return the canonical Hot/Warm/Cold/30d cadence (same as test_service_cadence)."""
    return Cadence(
        tiers=(
            CadenceTier(max_age_s=72 * 3600, interval_s=2 * 3600),  # Hot
            CadenceTier(max_age_s=14 * 24 * 3600, interval_s=86400),  # Warm
            CadenceTier(max_age_s=30 * 24 * 3600, interval_s=7 * 86400),  # Cold
        ),
        cutoff_s=30 * 24 * 3600,
    )


def _season_item(followed_id: int = 1, season: int = 3) -> WantedItem:
    """Minimal pending season WantedItem at the cutoff edge."""
    return WantedItem(
        media_ref=MediaRef(tvdb_id=99),
        kind="season",
        status="pending",
        enqueued_at=_ENQUEUED_CUTOFF,
        followed_id=followed_id,
        season=season,
        episode=None,
        attempts=0,
    )


# ---------------------------------------------------------------------------
# R6: Season Cutoff Fallback tests
# ---------------------------------------------------------------------------


def test_season_cutoff_falls_back_to_episodes(store: ConcreteAcquireStore) -> None:
    """R6: season past cutoff → fallback_episodes + re-enqueue missing eps.

    When a season wanted is past its cadence cutoff, the gate transitions
    the season row to ``fallback_episodes``, re-enqueues the aired episodes
    individually, and emits ``SeasonFellBackToEpisodes``.
    """
    # Create the parent followed series so the FK resolves.
    store.follow.add(
        FollowedSeries(
            media_ref=MediaRef(tvdb_id=99),
            title="Test Show",
            added_at=1,
        )
    )

    # Seed the aired catalog with 8 episodes in season 3.
    episodes = [(3, i, f"E{i:02d}", f"1970-01-{i:02d}") for i in range(1, 9)]
    store.aired.replace_for_followed(1, episodes, now=_NOW)

    # Add the season wanted item and capture the real SQLite-assigned rowid.
    season_wid = store.wanted.add(_season_item())

    config = MagicMock()
    config.acquire = AcquireConfig()
    event_bus = MagicMock()

    svc = AcquisitionService(
        store=store,  # type: ignore[arg-type]
        orchestrator=_finds_nothing(),
        event_bus=event_bus,  # type: ignore[arg-type]
        config=config,
    )

    # The search pass runs the cutoff gate — it has cadence_gates which include cutoff.
    with patch("personalscraper.acquire.service.time.time", return_value=_NOW):
        svc.run_search()

    # The season row must be in fallback_episodes status.
    season_after = store.wanted.get(season_wid)
    assert season_after is not None
    assert season_after.status == "fallback_episodes", f"expected fallback_episodes, got {season_after.status!r}"

    # 8 new episode wanteds must have been enqueued (one per aired ep).
    pending = store.wanted.list_pending()
    episode_pending = [i for i in pending if i.kind == "episode" and i.season == 3]
    assert len(episode_pending) == 8, f"expected 8 re-enqueued episodes, got {len(episode_pending)}"

    # SeasonFellBackToEpisodes must have been emitted.
    fallback_calls = [c for c in event_bus.emit.call_args_list if isinstance(c[0][0], SeasonFellBackToEpisodes)]
    assert len(fallback_calls) >= 1, "SeasonFellBackToEpisodes must be emitted"
    emitted = fallback_calls[0][0][0]
    assert emitted.season_wanted_id == season_wid
    assert emitted.season == 3
    assert emitted.reenqueued_count == 8


def test_season_fallback_reenqueues_exact_missing_count(store: ConcreteAcquireStore) -> None:
    """R6: reenqueued_count matches the aired episode count.

    Prove the count in the emitted event matches the number of aired
    episodes in the catalog.
    """
    store.follow.add(
        FollowedSeries(
            media_ref=MediaRef(tvdb_id=99),
            title="Test Show",
            added_at=1,
        )
    )

    # Only 5 aired episodes in season 2.
    episodes = [(2, i, f"E{i:02d}", f"1970-01-{i:02d}") for i in range(1, 6)]
    store.aired.replace_for_followed(1, episodes, now=_NOW)

    store.wanted.add(_season_item(season=2))

    config = MagicMock()
    config.acquire = AcquireConfig()
    event_bus = MagicMock()

    svc = AcquisitionService(
        store=store,  # type: ignore[arg-type]
        orchestrator=_finds_nothing(),
        event_bus=event_bus,  # type: ignore[arg-type]
        config=config,
    )

    with patch("personalscraper.acquire.service.time.time", return_value=_NOW):
        svc.run_search()

    fallback_calls = [c for c in event_bus.emit.call_args_list if isinstance(c[0][0], SeasonFellBackToEpisodes)]
    assert len(fallback_calls) >= 1
    emitted = fallback_calls[0][0][0]
    assert emitted.reenqueued_count == 5, f"expected reenqueued_count=5, got {emitted.reenqueued_count}"

    # Verify the re-enqueued episodes have exactly the 5 episode numbers.
    pending = store.wanted.list_pending()
    episode_pending = [i for i in pending if i.kind == "episode" and i.season == 2]
    assert len(episode_pending) == 5
    reenqueued_numbers = sorted(i.episode for i in episode_pending if i.episode is not None)
    assert reenqueued_numbers == [1, 2, 3, 4, 5]


def test_season_fallback_skips_episode_with_open_row(store: ConcreteAcquireStore) -> None:
    """F11 REGRESSION: the fallback never duplicates an OPEN episode row.

    One episode of the season already holds an open pending wanted row when
    the season hits its cutoff. The fallback must reuse it (no duplicate
    ``(follow, season, episode)`` row) and ``reenqueued_count`` must reflect
    only the rows actually created.
    """
    from personalscraper.acquire.orchestrator import GrabOrchestrator, SearchVerdict

    store.follow.add(
        FollowedSeries(
            media_ref=MediaRef(tvdb_id=99),
            title="Test Show",
            added_at=1,
        )
    )

    # 5 aired episodes in season 2.
    episodes = [(2, i, f"E{i:02d}", f"1970-01-{i:02d}") for i in range(1, 6)]
    store.aired.replace_for_followed(1, episodes, now=_NOW)

    store.wanted.add(_season_item(season=2))
    # Episode 2 already has a LIVE pending row (recent — not past cutoff itself).
    preexisting_wid = store.wanted.add(
        WantedItem(
            media_ref=MediaRef(tvdb_id=99),
            kind="episode",
            status="pending",
            enqueued_at=_NOW - 3600,
            followed_id=1,
            season=2,
            episode=2,
            attempts=0,
        )
    )

    config = MagicMock()
    config.acquire = AcquireConfig()
    event_bus = MagicMock()
    # A spec'd orchestrator with a clean verdict: the pre-existing pending row
    # is also walked by this pass and must persist a real verdict.
    orch = MagicMock(spec=GrabOrchestrator)
    orch.search.return_value = SearchVerdict(disposition="not_found", outcome="no_candidates", found=0)

    svc = AcquisitionService(
        store=store,  # type: ignore[arg-type]
        orchestrator=orch,  # type: ignore[arg-type]
        event_bus=event_bus,  # type: ignore[arg-type]
        config=config,
    )

    with patch("personalscraper.acquire.service.time.time", return_value=_NOW):
        svc.run_search()

    # Only 4 rows were created — episode 2 was NOT duplicated.
    fallback_calls = [c for c in event_bus.emit.call_args_list if isinstance(c[0][0], SeasonFellBackToEpisodes)]
    assert len(fallback_calls) == 1
    emitted = fallback_calls[0][0][0]
    assert emitted.reenqueued_count == 4, f"expected reenqueued_count=4, got {emitted.reenqueued_count}"

    # Exactly ONE row exists for (follow=1, S02E02) — the pre-existing one.
    all_eps = store.wanted.list_for_followed(1, kind="episode")
    ep2_rows = [r for r in all_eps if r.season == 2 and r.episode == 2]
    assert len(ep2_rows) == 1, f"expected a single S02E02 row, got {len(ep2_rows)}"
    assert ep2_rows[0].id == preexisting_wid

    # The season's episode queue covers all 5 episodes, once each.
    numbers = sorted(r.episode for r in all_eps if r.season == 2 and r.episode is not None)
    assert numbers == [1, 2, 3, 4, 5]


def test_season_fallback_not_triggered_for_episode(store: ConcreteAcquireStore) -> None:
    """R6 guard: an episode past cutoff is neither abandoned nor sent through the season fallback."""
    store.follow.add(
        FollowedSeries(
            media_ref=MediaRef(tvdb_id=99),
            title="Test Show",
            added_at=1,
        )
    )

    episode_item = WantedItem(
        media_ref=MediaRef(tvdb_id=99),
        kind="episode",
        status="pending",
        enqueued_at=_ENQUEUED_CUTOFF,
        followed_id=1,
        season=3,
        episode=5,
        attempts=0,
    )
    ep_wid = store.wanted.add(episode_item)

    config = MagicMock()
    config.acquire = AcquireConfig()
    event_bus = MagicMock()

    orchestrator = MagicMock()
    orchestrator.search.return_value = SearchVerdict(disposition="not_found", outcome="no_candidates", found=0)
    svc = AcquisitionService(
        store=store,  # type: ignore[arg-type]
        orchestrator=orchestrator,
        event_bus=event_bus,  # type: ignore[arg-type]
        config=config,
    )

    with patch("personalscraper.acquire.service.time.time", return_value=_NOW):
        svc.run_search()

    # Episode is never abandoned (operator, 2026-12-12) nor fallback_episodes.
    after = store.wanted.get(ep_wid)
    assert after is not None
    assert after.status not in ("abandoned", "fallback_episodes"), f"got {after.status!r}"

    # No SeasonFellBackToEpisodes should have been emitted.
    fallback_calls = [c for c in event_bus.emit.call_args_list if isinstance(c[0][0], SeasonFellBackToEpisodes)]
    assert len(fallback_calls) == 0, "episode cutoff must not trigger season fallback"


def test_an_episode_past_cutoff_keeps_being_searched(store: ConcreteAcquireStore) -> None:
    """An episode past the cutoff is never abandoned: it is searched at the coldest tier.

    Operator, 2026-12-12: a requested film or show is never abandoned; only
    pausing or removing the follow stops a request.
    """
    store.follow.add(FollowedSeries(media_ref=MediaRef(tvdb_id=99), title="Test Show", added_at=1))
    wid = store.wanted.add(
        WantedItem(
            media_ref=MediaRef(tvdb_id=99),
            kind="episode",
            status="pending",
            enqueued_at=_ENQUEUED_CUTOFF - 90 * 86400,
            followed_id=1,
            season=3,
            episode=5,
            attempts=0,
        )
    )
    config = MagicMock()
    config.acquire = AcquireConfig()
    orchestrator = MagicMock()
    orchestrator.search.return_value = SearchVerdict(disposition="not_found", outcome="no_candidates", found=0)
    svc = AcquisitionService(
        store=store,  # type: ignore[arg-type]
        orchestrator=orchestrator,
        event_bus=MagicMock(),  # type: ignore[arg-type]
        config=config,
    )

    with patch("personalscraper.acquire.service.time.time", return_value=_NOW):
        svc.run_search()

    after = store.wanted.get(wid)
    assert after is not None and after.status == "pending"
    assert orchestrator.search.call_count == 1


@pytest.mark.parametrize(
    ("outcome", "streak", "searched"),
    [
        ("trackers_unavailable", 1, 1),
        ("trackers_unavailable", 3, 1),
        # An outage that lasts: three retries in a row were spent, the row waits its tier.
        ("trackers_unavailable", 4, 0),
        # One tracker down beside a healthy one: what it holds was not searched, the same bound holds.
        ("trackers_degraded", 1, 1),
        ("trackers_degraded", 4, 0),
        ("no_candidates", 0, 0),
    ],
)
def test_a_search_an_outage_left_inconclusive_is_retried_before_its_tier(
    store: ConcreteAcquireStore, outcome: str, streak: int, searched: int
) -> None:
    """A warm-tier row searched three hours ago is searched again after an outage, not after a real « nothing »."""
    store.follow.add(FollowedSeries(media_ref=MediaRef(tvdb_id=99), title="Test Show", added_at=1))
    wid = store.wanted.add(
        WantedItem(
            media_ref=MediaRef(tvdb_id=99),
            kind="episode",
            status="pending",
            enqueued_at=_NOW - 5 * 86400,  # warm tier: a day between two searches
            last_search_at=_NOW - 3 * 3600,
            last_search_outcome=outcome,
            outage_streak=streak,
            followed_id=1,
            season=3,
            episode=5,
            attempts=0,
        )
    )
    config = MagicMock()
    config.acquire = AcquireConfig()
    orchestrator = MagicMock()
    orchestrator.search.return_value = SearchVerdict(disposition="not_found", outcome="no_candidates", found=0)
    svc = AcquisitionService(
        store=store,  # type: ignore[arg-type]
        orchestrator=orchestrator,
        event_bus=MagicMock(),  # type: ignore[arg-type]
        config=config,
    )

    with patch("personalscraper.acquire.service.time.time", return_value=_NOW):
        svc.run_search()

    assert orchestrator.search.call_count == searched
    after = store.wanted.get(wid)
    assert after is not None and after.status == "pending"


def test_a_season_fallback_that_requeues_nothing_leaves_its_season_row(store: ConcreteAcquireStore) -> None:
    """No aired episode known for the season: the season row is not closed over nothing, and nothing is announced."""
    store.follow.add(FollowedSeries(media_ref=MediaRef(tvdb_id=99), title="Test Show", added_at=1))
    # The cache holds another season only: the fallback of season 3 has no episode to queue.
    store.aired.replace_for_followed(1, [(2, 1, "E01", "1970-01-01")], now=_NOW)
    season_wid = store.wanted.add(_season_item())
    config = MagicMock()
    config.acquire = AcquireConfig()
    event_bus = MagicMock()
    orchestrator = MagicMock()
    orchestrator.search.return_value = SearchVerdict(disposition="not_found", outcome="no_candidates", found=0)
    svc = AcquisitionService(
        store=store,  # type: ignore[arg-type]
        orchestrator=orchestrator,
        event_bus=event_bus,  # type: ignore[arg-type]
        config=config,
    )

    with patch("personalscraper.acquire.service.time.time", return_value=_NOW):
        svc.run_search()

    after = store.wanted.get(season_wid)
    assert after is not None and after.status == "pending", "the season is still asked"
    assert [i for i in store.wanted.list_pending() if i.kind == "episode"] == []
    assert not [c for c in event_bus.emit.call_args_list if isinstance(c[0][0], SeasonFellBackToEpisodes)]
    assert orchestrator.search.call_count == 1, "it goes on being searched as a season"


def test_a_season_fallback_whose_episodes_all_hold_an_open_row_still_closes(store: ConcreteAcquireStore) -> None:
    """A re-run after a crash queues nothing new, yet the request is carried by its open episode rows."""
    store.follow.add(FollowedSeries(media_ref=MediaRef(tvdb_id=99), title="Test Show", added_at=1))
    store.aired.replace_for_followed(1, [(3, 1, "E01", "1970-01-01")], now=_NOW)
    store.wanted.add(
        WantedItem(
            media_ref=MediaRef(tvdb_id=99),
            kind="episode",
            status="grabbed",
            enqueued_at=1,
            followed_id=1,
            season=3,
            episode=1,
        )
    )
    season_wid = store.wanted.add(_season_item())
    config = MagicMock()
    config.acquire = AcquireConfig()
    svc = AcquisitionService(
        store=store,  # type: ignore[arg-type]
        orchestrator=MagicMock(),
        event_bus=MagicMock(),  # type: ignore[arg-type]
        config=config,
    )

    with patch("personalscraper.acquire.service.time.time", return_value=_NOW):
        svc.run_search()

    after = store.wanted.get(season_wid)
    assert after is not None and after.status == "fallback_episodes"
