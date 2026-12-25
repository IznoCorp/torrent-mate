"""A closed (``done``) wanted row is history once the library no longer holds its medium.

``done`` is written only on the library's own answer (``mark_done``), so an episode or a season that
reads « not owned » afterwards was acquired, then removed: an active follow asks it again, as it
already did for a film. An open row still stops a second ask, and an unreadable index asks nothing.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Literal
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.acquire.detect import DetectOutcome, DetectService
from personalscraper.acquire.domain import AiredEpisode, FollowedSeries, SeriesCatalog, WantedItem
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.conf.models.acquire import AcquireConfig, CadenceConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef

_REF = MediaRef(tvdb_id=99)
_TODAY = date(2024, 6, 15)


class _Ownership:
    """Ownership stub: owns the ``(season, episode)`` pairs it was given, or raises when blind."""

    def __init__(self, owned: set[tuple[int, int]], *, blind: bool = False) -> None:
        self._owned = owned
        self._blind = blind

    def owns(
        self,
        media_ref: MediaRef,
        *,
        kind: Literal["movie", "episode"],
        season: int | None = None,
        episode: int | None = None,
    ) -> bool:
        """Answer for one episode.

        Args:
            media_ref: The show.
            kind: The medium's kind.
            season: Season number.
            episode: Episode number.

        Returns:
            Whether the stub owns the pair.

        Raises:
            RuntimeError: When the stub plays an unreadable index.
        """
        if self._blind:
            raise RuntimeError("index unreadable")
        return (season, episode) in self._owned  # type: ignore[comparison-overlap]


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a real acquire store on a temp acquire.db, closed afterwards."""
    s = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield s
    finally:
        s.close()


def _run(store: ConcreteAcquireStore, ownership: _Ownership, episodes: list[AiredEpisode], *, today: date = _TODAY):
    """Run one detect pass over ``episodes``.

    Args:
        store: The acquire store.
        ownership: What the library answers.
        episodes: The aired episodes the provider returns.
        today: The pass's day.

    Returns:
        The detect result.
    """
    service = DetectService(
        store=store,
        ownership=ownership,
        registry=MagicMock(),
        event_bus=EventBus(),
        config=SimpleNamespace(acquire=SimpleNamespace(cadence=CadenceConfig())),
    )
    catalogs = [SeriesCatalog(followed_id=None, media_ref=_REF, series_status=None, episodes=episodes)]
    with patch("personalscraper.acquire.detect.poll_catalog", return_value=catalogs):
        return service.run(series=None, dry_run=False, today=today, now=1_000)


def _episode(number: int, *, days_ago: int = 1) -> AiredEpisode:
    """Build one aired episode of season 3.

    Args:
        number: Episode number.
        days_ago: How long before the pass's day it aired.

    Returns:
        The aired episode.
    """
    return AiredEpisode(
        media_ref=_REF, season=3, episode=number, air_date=_TODAY - timedelta(days=days_ago), title=f"Ep{number}"
    )


def _follow(store: ConcreteAcquireStore) -> int:
    """Add the followed show.

    Args:
        store: The acquire store.

    Returns:
        The follow's rowid.
    """
    return store.follow.add(FollowedSeries(media_ref=_REF, title="Silo", added_at=1))


def _row(
    store: ConcreteAcquireStore,
    fid: int,
    *,
    kind: str,
    episode: int | None,
    status: str = "pending",
    carried: bool = False,
) -> int:
    """Add one wanted row of season 3 and set its status.

    Args:
        store: The acquire store.
        fid: The follow's rowid.
        kind: ``"episode"`` or ``"season"``.
        episode: Episode number, ``None`` for a season row.
        status: The status the row ends in.
        carried: Whether the reprise wrote the row from v0's store.

    Returns:
        The row's id.
    """
    wid = store.wanted.add(
        WantedItem(
            media_ref=_REF,
            kind=kind,  # type: ignore[arg-type]
            status="pending",
            enqueued_at=1,
            followed_id=fid,
            season=3,
            episode=episode,
            carried=carried,
        )
    )
    if status != "pending":
        store.wanted.set_status(wid, status)  # type: ignore[arg-type]
    return wid


def test_an_episode_acquired_then_deleted_is_asked_again(store: ConcreteAcquireStore) -> None:
    """A ``done`` episode row the library no longer backs does not stop a new ask."""
    fid = _follow(store)
    done = _row(store, fid, kind="episode", episode=4, status="done")

    result = _run(store, _Ownership(set()), [_episode(4)])

    assert [a.outcome for a in result.actions] == [DetectOutcome.ENQUEUED]
    pending = [r for r in store.wanted.list_pending() if r.followed_id == fid]
    assert [(r.season, r.episode) for r in pending] == [(3, 4)]
    assert store.wanted.get(done).status == "done", "the closed row is history and stays"  # type: ignore[union-attr]


def test_an_open_row_beside_the_done_one_still_stops_a_second_ask(store: ConcreteAcquireStore) -> None:
    """The episode asked again is asked once: its open row is a duplicate at the next pass."""
    fid = _follow(store)
    _row(store, fid, kind="episode", episode=4, status="done")
    _row(store, fid, kind="episode", episode=4)

    result = _run(store, _Ownership(set()), [_episode(4)])

    assert [a.outcome for a in result.actions] == [DetectOutcome.SKIPPED_DUP]
    assert len([r for r in store.wanted.list_pending() if r.followed_id == fid]) == 1


def test_a_done_episode_asks_nothing_while_the_index_cannot_answer(store: ConcreteAcquireStore) -> None:
    """Ownership « unknown » is no « not owned »: nothing is asked."""
    fid = _follow(store)
    _row(store, fid, kind="episode", episode=4, status="done")

    result = _run(store, _Ownership(set(), blind=True), [_episode(4)])

    assert DetectOutcome.ENQUEUED not in [a.outcome for a in result.actions]
    assert [r for r in store.wanted.list_pending() if r.followed_id == fid] == []


def test_an_episode_absorbed_by_a_done_season_then_deleted_is_asked_again(store: ConcreteAcquireStore) -> None:
    """An absorbed row speaks for its season row: under a ``done`` season it is history."""
    fid = _follow(store)
    season = _row(store, fid, kind="season", episode=None)
    absorbed = _row(store, fid, kind="episode", episode=4)
    store.wanted.absorb_episodes(season, [absorbed])
    store.wanted.set_status(season, "done")

    # Three of four still held: one deleted episode is asked on its own, no season row.
    result = _run(store, _Ownership({(3, 1), (3, 2), (3, 3)}), [_episode(n, days_ago=20) for n in (1, 2, 3, 4)])

    assert [(a.kind, a.episode, a.outcome) for a in result.actions if a.outcome == DetectOutcome.ENQUEUED] == [
        ("episode", 4, DetectOutcome.ENQUEUED)
    ]


@pytest.mark.parametrize("closed", ["fallback_episodes", "abandoned"])
def test_an_episode_absorbed_by_a_season_that_closed_otherwise_is_asked_again(
    store: ConcreteAcquireStore, closed: str
) -> None:
    """An absorbed row stands only while its season row is open: a season that fell back to its episodes is history."""
    fid = _follow(store)
    season = _row(store, fid, kind="season", episode=None)
    absorbed = _row(store, fid, kind="episode", episode=4)
    store.wanted.absorb_episodes(season, [absorbed])
    store.wanted.set_status(season, closed)  # type: ignore[arg-type]
    # The fallback minted a fresh row for the episode, which was acquired, then deleted from the library.
    _row(store, fid, kind="episode", episode=4, status="done")

    result = _run(store, _Ownership({(3, 1), (3, 2), (3, 3)}), [_episode(n, days_ago=20) for n in (1, 2, 3, 4)])

    assert [(a.kind, a.episode, a.outcome) for a in result.actions if a.outcome == DetectOutcome.ENQUEUED] == [
        ("episode", 4, DetectOutcome.ENQUEUED)
    ]
    assert store.wanted.get(absorbed).status == "absorbed", "the absorbed row is history and stays"  # type: ignore[union-attr]


def test_an_absorbed_episode_whose_season_row_cannot_be_read_stays_a_duplicate(store: ConcreteAcquireStore) -> None:
    """A season row that cannot be read is no proof of history: nothing is asked."""
    fid = _follow(store)
    season = _row(store, fid, kind="season", episode=None)
    absorbed = _row(store, fid, kind="episode", episode=4)
    store.wanted.absorb_episodes(season, [absorbed])
    store.wanted.set_status(season, "fallback_episodes")

    with patch.object(type(store.wanted), "get", return_value=None):
        result = _run(store, _Ownership({(3, 1), (3, 2), (3, 3)}), [_episode(n, days_ago=20) for n in (1, 2, 3, 4)])

    assert DetectOutcome.ENQUEUED not in [a.outcome for a in result.actions]


def test_an_episode_absorbed_by_an_open_season_stays_a_duplicate(store: ConcreteAcquireStore) -> None:
    """An absorbed row under a season still being searched asks nothing on its own."""
    fid = _follow(store)
    season = _row(store, fid, kind="season", episode=None)
    absorbed = _row(store, fid, kind="episode", episode=4)
    store.wanted.absorb_episodes(season, [absorbed])

    result = _run(store, _Ownership({(3, 1), (3, 2), (3, 3)}), [_episode(n, days_ago=20) for n in (1, 2, 3, 4)])

    assert DetectOutcome.ENQUEUED not in [a.outcome for a in result.actions]
    assert [r.kind for r in store.wanted.list_pending() if r.followed_id == fid] == ["season"]


def test_an_episode_v0_had_ended_is_not_asked_again(store: ConcreteAcquireStore) -> None:
    """A ``done`` row the reprise carried stands: v0's history is not judged against the library."""
    fid = _follow(store)
    _row(store, fid, kind="episode", episode=4, status="done", carried=True)

    result = _run(store, _Ownership(set()), [_episode(4)])

    assert [a.outcome for a in result.actions] == [DetectOutcome.SKIPPED_DUP]
    assert [r for r in store.wanted.list_pending() if r.followed_id == fid] == []


def test_a_season_v0_had_ended_is_not_asked_again(store: ConcreteAcquireStore) -> None:
    """A ``done`` season row the reprise carried stops a season ask, and its carried episodes theirs."""
    fid = _follow(store)
    _row(store, fid, kind="season", episode=None, status="done", carried=True)
    for number in (1, 2, 3, 4):
        _row(store, fid, kind="episode", episode=number, status="done", carried=True)

    result = _run(store, _Ownership(set()), [_episode(n, days_ago=20) for n in (1, 2, 3, 4)])

    assert DetectOutcome.ENQUEUED not in [a.outcome for a in result.actions]
    assert [r for r in store.wanted.list_pending() if r.followed_id == fid] == []


def test_a_season_acquired_then_deleted_is_asked_again(store: ConcreteAcquireStore) -> None:
    """A ``done`` season row whose season the library lost does not stop a new season ask."""
    fid = _follow(store)
    _row(store, fid, kind="season", episode=None, status="done")

    result = _run(store, _Ownership(set()), [_episode(n, days_ago=20) for n in (1, 2, 3, 4)])

    assert [a.outcome for a in result.actions if a.kind == "season"] == [DetectOutcome.ENQUEUED]
    assert [r.kind for r in store.wanted.list_pending() if r.followed_id == fid and r.kind == "season"] == ["season"]
