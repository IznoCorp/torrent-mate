"""An episode a person stopped waiting for is never asked again until the mark is lifted.

« Ne plus attendre cet épisode » closes the episode's request and writes a mark (``episode_set_aside``,
migration 052). Closing the row alone was undone by the next detection, which reopens an abandoned row of
a standing follow. These tests drive a real store, a real :class:`DetectService` and a real
:class:`AcquisitionService`: the detection writes and reopens nothing, no season is asked whole, neither
pass claims a row the mark covers, and lifting the mark (« Reprendre ») restores all of it.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Literal
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.acquire._season_fallback import fall_back_to_episodes
from personalscraper.acquire.detect import DetectOutcome, DetectResult, DetectService
from personalscraper.acquire.domain import AiredEpisode, FollowedSeries, SeriesCatalog, WantedItem
from personalscraper.acquire.orchestrator import GrabOrchestrator, GrabOutcome, SearchVerdict
from personalscraper.acquire.service import AcquisitionService
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.conf.models.acquire import AcquireConfig, CadenceConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from tests._aired import seed_aired

_REF = MediaRef(tvdb_id=4242)
_TODAY = date(2024, 6, 15)
_ENQUEUED_AT = 1_700_000_000
_NOW = _ENQUEUED_AT + 3600
_SEASON = 2


class _Ownership:
    """Ownership stub: the library holds the episodes it was given, nothing by default."""

    def __init__(self, held: frozenset[int] = frozenset()) -> None:
        """Remember the episode numbers the library holds."""
        self._held = held

    def owns(
        self,
        media_ref: MediaRef,
        *,
        kind: Literal["movie", "episode"],
        season: int | None = None,
        episode: int | None = None,
    ) -> bool:
        """Answer « owned » for the held episodes alone."""
        return episode in self._held


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a real acquire store on a temp acquire.db, closed afterwards."""
    s = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield s
    finally:
        s.close()


@pytest.fixture(autouse=True)
def _pin_service_clock() -> Iterator[None]:
    """Pin the passes' clock so the fixture rows stay due."""
    with patch("personalscraper.acquire.service.time.time", return_value=_NOW):
        yield


def _follow(store: ConcreteAcquireStore) -> int:
    """Add the followed show and return its rowid."""
    return store.follow.add(FollowedSeries(media_ref=_REF, title="Invented Show", added_at=1))


def _episode(number: int, *, days_ago: int = 30) -> AiredEpisode:
    """Build one aired episode of the season."""
    return AiredEpisode(
        media_ref=_REF, season=_SEASON, episode=number, air_date=_TODAY - timedelta(days=days_ago), title=f"Ep{number}"
    )


def _detect(
    store: ConcreteAcquireStore, episodes: list[AiredEpisode], *, held: frozenset[int] = frozenset()
) -> DetectResult:
    """Run one detect pass whose provider answers *episodes* and whose library holds *held*; return its result."""
    service = DetectService(
        store=store,
        ownership=_Ownership(held),
        registry=MagicMock(),
        event_bus=EventBus(),
        config=SimpleNamespace(acquire=SimpleNamespace(cadence=CadenceConfig())),
    )
    catalogs = [SeriesCatalog(followed_id=None, media_ref=_REF, series_status=None, episodes=episodes)]
    with patch("personalscraper.acquire.detect.poll_catalog", return_value=catalogs):
        return service.run(series=None, dry_run=False, today=_TODAY, now=_NOW)


def _row(store: ConcreteAcquireStore, fid: int, episode: int | None, *, status: str = "pending") -> int:
    """Insert a wanted row of the season (an episode's, or the season's own) in the given status."""
    wid = store.wanted.add(
        WantedItem(
            media_ref=_REF,
            kind="season" if episode is None else "episode",
            status="pending",
            enqueued_at=_ENQUEUED_AT,
            followed_id=fid,
            season=_SEASON,
            episode=episode,
        )
    )
    if status == "available":
        store.wanted.claim_for_search(wid, _NOW)
        store.wanted.record_search_outcome(wid, "available", 3)
        store.wanted.set_status(wid, "available")
    elif status != "pending":
        store.wanted.set_status(wid, status)  # type: ignore[arg-type]
    return wid


def _rows(store: ConcreteAcquireStore, fid: int, kind: str = "episode") -> list[tuple[int | None, str]]:
    """The follow's wanted rows of one kind, as ``(episode, status)``, by id."""
    return [(row.episode, row.status) for row in store.wanted.list_for_followed(fid, kind=kind)]  # type: ignore[arg-type]


def _status(store: ConcreteAcquireStore, wanted_id: int) -> str:
    """A wanted row's status."""
    row = store.wanted.get(wanted_id)
    assert row is not None
    return row.status


def _service(store: ConcreteAcquireStore) -> tuple[AcquisitionService, MagicMock]:
    """Build an acquisition service over a mock orchestrator whose search finds nothing and whose grab takes."""
    orch = MagicMock(spec=GrabOrchestrator)
    orch.scope_allows_grab.return_value = True
    orch.search.return_value = SearchVerdict(disposition="not_found", outcome="no_candidates", found=0)
    orch.grab.return_value = GrabOutcome(disposition="success", info_hash="abc123", found=3)
    config = MagicMock()
    config.acquire = AcquireConfig()
    service = AcquisitionService(
        store=store,  # type: ignore[arg-type]
        orchestrator=orch,
        event_bus=MagicMock(),
        config=config,
    )
    return service, orch


# --- the detection ------------------------------------------------------------


def test_detection_does_not_reopen_the_abandoned_row_of_an_episode_set_aside(store: ConcreteAcquireStore) -> None:
    """The row the act closed stays ``abandoned`` under the mark: the 12-12 reopening does not apply."""
    fid = _follow(store)
    _row(store, fid, 5, status="abandoned")
    store.set_aside.mark(fid, _SEASON, 5, at=_NOW, account_id="owner")

    result = _detect(store, [_episode(5)])

    assert _rows(store, fid) == [(5, "abandoned")]
    assert [action.outcome for action in result.actions] == [DetectOutcome.SKIPPED_SET_ASIDE]
    assert result.summary.skipped_set_aside == 1
    assert result.summary.resurrected == 0


def test_detection_writes_no_row_for_an_episode_set_aside(store: ConcreteAcquireStore) -> None:
    """An episode with no row at all gets none while the mark stands; its sibling is asked as before."""
    fid = _follow(store)
    store.set_aside.mark(fid, _SEASON, 5, at=_NOW, account_id=None)

    _detect(store, [_episode(5), _episode(6), _episode(7, days_ago=-3)])

    assert _rows(store, fid) == [(6, "pending")]


def test_detection_asks_no_whole_season_while_an_episode_of_it_is_set_aside(store: ConcreteAcquireStore) -> None:
    """A season the library holds nothing of is asked whole, but not when its pack would bring the episode back."""
    fid = _follow(store)
    store.set_aside.mark(fid, _SEASON, 1, at=_NOW, account_id=None)

    _detect(store, [_episode(1), _episode(2), _episode(3)])

    assert _rows(store, fid, "season") == []
    assert _rows(store, fid) == [(2, "pending"), (3, "pending")]


def test_a_whole_season_set_aside_covers_each_of_its_episodes(store: ConcreteAcquireStore) -> None:
    """A season's own mark (no episode) is read for every episode of the season."""
    fid = _follow(store)
    store.set_aside.mark(fid, _SEASON, None, at=_NOW, account_id=None)

    _detect(store, [_episode(1), _episode(2)])

    assert _rows(store, fid) == []
    assert _rows(store, fid, "season") == []


def test_lifting_the_mark_restores_the_episode_at_the_next_detection(store: ConcreteAcquireStore) -> None:
    """« Reprendre » deletes the season's marks; the next detection reopens the abandoned row."""
    fid = _follow(store)
    _row(store, fid, 5, status="abandoned")
    store.set_aside.mark(fid, _SEASON, 5, at=_NOW, account_id=None)
    _detect(store, [_episode(5), _episode(6, days_ago=-3)])
    assert _rows(store, fid) == [(5, "abandoned")]

    assert store.set_aside.lift_season(fid, _SEASON) == 1
    result = _detect(store, [_episode(5), _episode(6, days_ago=-3)])

    assert _rows(store, fid) == [(5, "pending")]
    assert result.summary.resurrected == 1


def test_a_mark_the_library_answered_is_lifted_by_the_detection(store: ConcreteAcquireStore) -> None:
    """An episode set aside that the library now holds loses its mark: nothing of it is set aside any more.

    The season sheet counts no held episode as set aside, so « Reprendre » was not offered for it, while
    the mark went on keeping the season from being asked whole and its row from being claimed.
    """
    fid = _follow(store)
    store.set_aside.mark(fid, _SEASON, 5, at=_NOW, account_id=None)
    store.set_aside.mark(fid, _SEASON, 6, at=_NOW, account_id=None)

    _detect(store, [_episode(5), _episode(6)], held=frozenset({5}))

    assert [(mark.season, mark.episode) for mark in store.set_aside.list_for(fid)] == [(_SEASON, 6)]


def test_a_season_set_aside_whole_keeps_its_mark_when_one_episode_is_held(store: ConcreteAcquireStore) -> None:
    """The season's own mark is the person's word on the whole season: one held episode does not lift it."""
    fid = _follow(store)
    store.set_aside.mark(fid, _SEASON, None, at=_NOW, account_id=None)

    _detect(store, [_episode(5), _episode(6)], held=frozenset({5}))

    assert [(mark.season, mark.episode) for mark in store.set_aside.list_for(fid)] == [(_SEASON, None)]
    assert _rows(store, fid) == []


# --- the passes ---------------------------------------------------------------


def test_the_search_pass_never_searches_a_row_of_an_episode_set_aside(store: ConcreteAcquireStore) -> None:
    """A row still ``pending`` under the mark is neither claimed nor searched; its sibling is."""
    fid = _follow(store)
    marked = _row(store, fid, 5)
    other = _row(store, fid, 6)
    store.set_aside.mark(fid, _SEASON, 5, at=_NOW, account_id=None)
    service, orch = _service(store)

    service.run_search()

    assert [call.args[0].id for call in orch.search.call_args_list] == [other]
    row = store.wanted.get(marked)
    assert row is not None
    assert (row.status, row.attempts, row.last_search_at) == ("pending", 0, None)


def test_the_grab_pass_never_grabs_a_row_of_an_episode_set_aside(store: ConcreteAcquireStore) -> None:
    """An ``available`` row under the mark is not claimed: nothing is added to the client for it."""
    fid = _follow(store)
    marked = _row(store, fid, 5, status="available")
    store.set_aside.mark(fid, _SEASON, 5, at=_NOW, account_id=None)
    service, orch = _service(store)

    summary = service.run()

    orch.grab.assert_not_called()
    assert summary.grabbed == 0
    row = store.wanted.get(marked)
    assert row is not None
    assert (row.status, row.grabbed_hash) == ("available", None)


def test_a_season_row_is_not_claimed_while_an_episode_of_it_is_set_aside(store: ConcreteAcquireStore) -> None:
    """A season's pack would bring the episode back: its row is not claimed under any mark of the season."""
    fid = _follow(store)
    season_row = _row(store, fid, None)
    store.set_aside.mark(fid, _SEASON, 3, at=_NOW, account_id=None)

    assert store.wanted.claim_for_search(season_row, _NOW) is False
    store.set_aside.lift_season(fid, _SEASON)
    assert store.wanted.claim_for_search(season_row, _NOW) is True


def _aired(store: ConcreteAcquireStore, fid: int, numbers: list[int]) -> None:
    """Seed the follow's aired cache with episodes of the season aired before the passes' clock."""
    aired_on = (date.fromtimestamp(_NOW) - timedelta(days=60)).isoformat()
    seed_aired(store, fid, [(_SEASON, number, f"Ep{number}", aired_on) for number in numbers], now=_NOW)


@pytest.mark.parametrize("status", ["pending", "available"])
def test_an_open_season_row_falls_back_to_its_other_episodes_under_an_episode_mark(
    store: ConcreteAcquireStore, status: str
) -> None:
    """A season row open when one episode is set aside hands the others on at the next pass.

    No pass claims a season row under a mark of its season, and an open season row covers its episodes
    (the detection writes none under it): left as it was, the other episodes were neither searched nor
    grabbed until the cutoff. The row falls back to its episodes, the one set aside excepted.
    """
    fid = _follow(store)
    _aired(store, fid, [4, 5, 6])
    season_row = _row(store, fid, None, status=status)
    store.set_aside.mark(fid, _SEASON, 5, at=_NOW, account_id=None)
    service, orch = _service(store)

    if status == "pending":
        service.run_search()
    else:
        service.run()

    orch.grab.assert_not_called()
    assert _status(store, season_row) == "fallback_episodes"
    assert [episode for episode, _ in _rows(store, fid)] == [4, 6]
    assert all(row_status in {"pending", "available", "searching"} for _, row_status in _rows(store, fid))


def test_a_season_wholly_set_aside_keeps_its_row_closed_to_the_passes(store: ConcreteAcquireStore) -> None:
    """A season row in flight under the season's own mark hands no episode on: every one is set aside."""
    fid = _follow(store)
    _aired(store, fid, [4, 5, 6])
    season_row = _row(store, fid, None)
    store.set_aside.mark(fid, _SEASON, None, at=_NOW, account_id=None)
    service, orch = _service(store)

    service.run_search()

    orch.search.assert_not_called()
    assert _status(store, season_row) == "pending"
    assert _rows(store, fid) == []


def test_lifting_the_mark_lets_the_passes_take_the_row_again(store: ConcreteAcquireStore) -> None:
    """Once « Reprendre » lifted the mark the same row is grabbed by the next pass."""
    fid = _follow(store)
    marked = _row(store, fid, 5, status="available")
    store.set_aside.mark(fid, _SEASON, 5, at=_NOW, account_id=None)
    service, orch = _service(store)
    service.run()
    orch.grab.assert_not_called()

    store.set_aside.lift_season(fid, _SEASON)
    summary = service.run()

    orch.grab.assert_called_once()
    assert summary.grabbed == 1
    assert _status(store, marked) == "grabbed"


def test_a_season_falling_back_hands_no_row_to_an_episode_set_aside(store: ConcreteAcquireStore) -> None:
    """The fallback re-queues the season's episodes one by one, the one set aside excepted."""
    fid = _follow(store)
    season_row = _row(store, fid, None)
    store.set_aside.mark(fid, _SEASON, 2, at=_NOW, account_id=None)
    item = store.wanted.get(season_row)
    assert item is not None

    fall_back_to_episodes(store, item, now=_NOW, event_bus=EventBus(), episodes=[1, 2, 3])

    assert _rows(store, fid) == [(1, "pending"), (3, "pending")]


# --- the act's own writer -----------------------------------------------------


def test_the_act_closes_the_untaken_rows_and_the_stranded_download_only(store: ConcreteAcquireStore) -> None:
    """The episode's waiting row and its never-filed download close; a download in flight is left to land."""
    fid = _follow(store)
    waiting = _row(store, fid, 5)
    stranded = _row(store, fid, 5)
    store.wanted.claim_for_search(stranded, _NOW)
    store.wanted.mark_grabbed(stranded, "AAAA")
    in_flight = _row(store, fid, 6)
    store.wanted.claim_for_search(in_flight, _NOW)
    store.wanted.mark_grabbed(in_flight, "bbbb")

    closed = store.wanted.abandon_set_aside(fid, _SEASON, 5, ["aaaa"])

    assert sorted(row.id or 0 for row in closed) == sorted([waiting, stranded])
    assert (_status(store, waiting), _status(store, stranded), _status(store, in_flight)) == (
        "abandoned",
        "abandoned",
        "grabbed",
    )


def test_a_mark_is_written_once_and_listed(store: ConcreteAcquireStore) -> None:
    """A second act on the same episode keeps the first mark; a follow's marks are listed by season."""
    fid = _follow(store)

    assert store.set_aside.mark(fid, _SEASON, 5, at=_NOW, account_id="owner") is True
    assert store.set_aside.mark(fid, _SEASON, 5, at=_NOW + 9, account_id="other") is False
    assert store.set_aside.mark(fid, 1, None, at=_NOW, account_id=None) is True

    assert [
        (mark.season, mark.episode, mark.set_aside_at, mark.account_id) for mark in store.set_aside.list_for(fid)
    ] == [
        (1, None, _NOW, None),
        (_SEASON, 5, _NOW, "owner"),
    ]
