"""Row 706 — one rule for « the aired episodes of a season », and a season on a break is not finished.

The aired cache holds the announced episodes beside the aired ones, and leaves out an episode listed
with no date. Three readers took every cached row of a season for an aired episode (the season
fallback, the landed pack's gaps, the pack coverage count), and two took a season whose dated
episodes had all aired for a finished season (detect's season mint, the search pass's escalation).
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from personalscraper.acquire._factory import build_orchestrator_resolvers
from personalscraper.acquire._season_fallback import fall_back_to_episodes
from personalscraper.acquire.airing import poll_catalog
from personalscraper.acquire.detect import DetectOutcome
from personalscraper.acquire.domain import FollowedSeries, WantedItem, aired_of_season
from personalscraper.acquire.reconcile import season_ownership
from personalscraper.acquire.service import AcquisitionService
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from tests.acquire.test_airing_whole_or_nothing import TODAY, _detect, _Provider, _registry

_REF = MediaRef(tvdb_id=990706)
_NOW = 1_700_000_000  # 2023-11-14
_AIRED = "2023-10-01"
_ANNOUNCED = "2099-01-01"


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a store on a temp acquire.db and close it afterwards."""
    opened = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield opened
    finally:
        opened.close()


def _follow(store: ConcreteAcquireStore, *, undated: tuple[int, ...] = (), announced: bool = True) -> int:
    """Follow a show whose season 2 has two aired episodes and, when asked, one announced."""
    fid = store.follow.add(FollowedSeries(media_ref=_REF, title="Show", added_at=1))
    rows = [(2, 1, "One", _AIRED), (2, 2, "Two", _AIRED)]
    if announced:
        rows.append((2, 3, "Three", _ANNOUNCED))
    store.aired.replace_for_followed(fid, rows, now=1, undated_seasons=undated)
    return fid


def _season_row(store: ConcreteAcquireStore, fid: int) -> WantedItem:
    """A season-2 wanted row of the follow, read back with its id."""
    rowid = store.wanted.add(
        WantedItem(media_ref=_REF, kind="season", status="pending", enqueued_at=_NOW, followed_id=fid, season=2)
    )
    row = store.wanted.get(rowid)
    assert row is not None
    return row


def test_the_aired_episodes_of_a_season_are_those_dated_by_today(store: ConcreteAcquireStore) -> None:
    """The announced episode of the cache is not an aired one."""
    fid = _follow(store)
    rows = store.aired.list_for_followed(fid)
    assert [row.episode for row in aired_of_season(rows, 2, date(2023, 11, 14))] == [1, 2]
    assert [row.episode for row in aired_of_season(rows, 2, date(2099, 1, 1))] == [1, 2, 3]


def test_a_season_falling_back_queues_no_episode_not_yet_aired(store: ConcreteAcquireStore) -> None:
    """The fallback of a whole season hands the request to its aired episodes, never to an announced one."""
    fid = _follow(store)
    season = _season_row(store, fid)

    fall_back_to_episodes(store, season, now=_NOW, event_bus=EventBus())

    queued = sorted(row.episode for row in store.wanted.list_for_followed(fid, kind="episode"))
    assert queued == [1, 2]


def test_an_announced_episode_is_no_gap_of_a_landed_pack(store: ConcreteAcquireStore) -> None:
    """A pack that brought every aired episode leaves no gap: the announced one is not missing."""
    fid = _follow(store)
    season = _season_row(store, fid)
    ownership = SimpleNamespace(owns=lambda _ref, *, kind, season, episode: episode in (1, 2))

    answer = season_ownership(store, ownership, season)  # type: ignore[arg-type]

    assert (answer.aired, answer.missing) == (2, ())


def test_a_pack_is_covered_by_the_aired_episodes(store: ConcreteAcquireStore) -> None:
    """The count a pack's coverage is proven against is the aired episodes', not the announced ones'."""
    fid = _follow(store)
    season = _season_row(store, fid)

    assert build_orchestrator_resolvers(store, {})["episode_count_resolver"](season) == 2


def test_the_poll_names_the_seasons_with_an_undated_episode() -> None:
    """A season the provider lists an undated episode of is said undated; a whole dated season is not."""
    provider = _Provider("tvdb", {1: [(1, "2026-01-01")], 2: [(1, "2026-02-01"), (2, "")]})
    follow = FollowedSeries(media_ref=_REF, title="Show", added_at=1, id=1)

    (catalog,) = poll_catalog([follow], _registry(provider), today=TODAY)

    assert catalog.undated_seasons == (2,)
    assert [(ep.season, ep.episode) for ep in catalog.episodes] == [(1, 1), (2, 1)]


def test_detect_mints_no_season_for_a_season_on_a_break(store: ConcreteAcquireStore) -> None:
    """Every dated episode aired long ago, one more listed with no date: the season is not over."""
    fid = store.follow.add(FollowedSeries(media_ref=_REF, title="Show", added_at=1))
    on_a_break = _Provider("tvdb", {1: [(1, "2026-01-01"), (2, "2026-01-08"), (3, "")]})

    result = _detect(store, _registry(on_a_break))

    assert [action.kind for action in result.actions if action.outcome is DetectOutcome.ENQUEUED] == [
        "episode",
        "episode",
    ]
    assert store.wanted.list_for_followed(fid, kind="season") == []
    assert store.aired.undated_seasons(fid) == frozenset({1})


@pytest.mark.parametrize(
    ("status", "asked"),
    [("Ended", ["season"]), ("Canceled", ["season"]), ("Continuing", ["episode", "episode"]), (None, ["episode"] * 2)],
)
def test_an_undated_episode_of_an_ended_show_is_no_break(
    store: ConcreteAcquireStore, status: str | None, asked: list[str]
) -> None:
    """« Caméra Café », over since 2004: its seasons are asked whole; a running show keeps its break."""
    fid = store.follow.add(FollowedSeries(media_ref=_REF, title="Show", added_at=1))
    provider = _Provider("tvdb", {1: [(1, "2002-01-01"), (2, "2002-01-08"), (3, "")]}, status=status)

    _detect(store, _registry(provider))

    rows = [row for kind in ("season", "episode") for row in store.wanted.list_for_followed(fid, kind=kind)]
    assert [row.kind for row in rows if row.status == "pending"] == asked
    assert store.aired.undated_seasons(fid) == frozenset({1}), "the catalogue keeps what the provider said"


def test_the_undated_episode_of_an_ended_show_is_missing_until_held(store: ConcreteAcquireStore) -> None:
    """Its show is over, so it has aired: « T'choupi et Doudou » closed on one episode of sixty-six (2026-12-30)."""
    fid = store.follow.add(FollowedSeries(media_ref=_REF, title="Show", added_at=1))
    registry = _registry(_Provider("tvdb", {1: [(1, "2002-01-01"), (2, "2002-01-08"), (3, "")]}, status="Ended"))
    _detect(store, registry)
    (season,) = store.wanted.list_for_followed(fid, kind="season")

    holds_dated = SimpleNamespace(owns=lambda *_a, episode=None, **_k: episode in (1, 2))

    answer = season_ownership(store, holds_dated, season)  # type: ignore[arg-type]
    assert (answer.aired, answer.missing) == (3, (3,))
    assert build_orchestrator_resolvers(store, {})["episode_count_resolver"](season) == 3


def test_a_season_with_no_date_at_all_of_an_ended_show_is_asked_whole(store: ConcreteAcquireStore) -> None:
    """One row a season, its episodes absorbed, and the search pass reads it as one whose every episode aired."""
    fid = store.follow.add(FollowedSeries(media_ref=_REF, title="Show", added_at=1))

    _detect(store, _registry(_Provider("tvdb", {1: [(1, "2002-01-01")], 2: [(1, ""), (2, "")]}, status="Ended")))

    assert sorted(row.season or 0 for row in store.wanted.list_for_followed(fid, kind="season")) == [1, 2]
    assert {row.status for row in store.wanted.list_for_followed(fid, kind="episode")} == {"absorbed"}
    config = MagicMock()
    config.acquire = AcquireConfig()
    service = AcquisitionService(store=store, orchestrator=MagicMock(), event_bus=MagicMock(), config=config)
    assert service._season_fully_aired(fid, 2, TODAY) is True


def test_an_ended_show_with_an_episode_dated_ahead_is_counted_by_dates() -> None:
    """Its provider says it ended and still dates an episode ahead: nothing says the undated one has aired."""
    provider = _Provider("tvdb", {1: [(1, "2026-01-01"), (2, "2099-01-01"), (3, "")]}, status="Ended")
    follow = FollowedSeries(media_ref=_REF, title="Show", added_at=1, id=1)

    (catalog,) = poll_catalog([follow], _registry(provider), today=TODAY)

    assert [ep.episode for ep in catalog.episodes] == [1, 2]


def test_a_show_that_runs_again_loses_its_undated_episodes_at_once(store: ConcreteAcquireStore) -> None:
    """Fewer episodes than the cache held, and no truncated answer: what is not dated is to come again."""
    fid = store.follow.add(FollowedSeries(media_ref=_REF, title="Show", added_at=1))
    seasons = {1: [(1, "2002-01-01"), (2, "")]}
    _detect(store, _registry(_Provider("tvdb", seasons, status="Ended")))
    assert [row.episode for row in store.aired.list_for_followed(fid)] == [1, 2]

    _detect(store, _registry(_Provider("tvdb", seasons, status="Continuing")))

    assert [row.episode for row in store.aired.list_for_followed(fid)] == [1]


def test_detect_still_mints_the_season_once_every_episode_is_dated(store: ConcreteAcquireStore) -> None:
    """The control: the same season with no undated episode is minted, and the store forgets the break."""
    fid = store.follow.add(FollowedSeries(media_ref=_REF, title="Show", added_at=1))
    store.aired.replace_for_followed(fid, [(1, 1, "One", "2026-01-01")], now=1, undated_seasons=(1,))
    whole = _Provider("tvdb", {1: [(1, "2026-01-01"), (2, "2026-01-08")]})

    _detect(store, _registry(whole))

    assert [row.season for row in store.wanted.list_for_followed(fid, kind="season")] == [1]
    assert store.aired.undated_seasons(fid) == frozenset()


def test_the_search_pass_escalates_no_season_on_a_break(store: ConcreteAcquireStore) -> None:
    """A season with an undated episode is not fully aired, whatever its dated episodes say."""
    config = MagicMock()
    config.acquire = AcquireConfig()
    service = AcquisitionService(store=store, orchestrator=MagicMock(), event_bus=MagicMock(), config=config)
    fid = _follow(store, undated=(2,), announced=False)

    assert service._season_fully_aired(fid, 2, date(2023, 11, 14)) is False
    store.follow.set_series_status(fid, "Ended")
    assert service._season_fully_aired(fid, 2, date(2023, 11, 14)) is True, "over: nothing more of it airs"
    store.follow.set_series_status(fid, "Continuing")

    store.aired.replace_for_followed(fid, [(2, 1, "One", _AIRED), (2, 2, "Two", _AIRED)], now=2)
    assert service._season_fully_aired(fid, 2, date(2023, 11, 14)) is True


def test_the_poll_names_a_season_listed_before_any_of_its_episodes() -> None:
    """A season the provider lists with no episode at all is announced without a date."""
    provider = _Provider("tvdb", {1: [(1, "2026-01-01")], 2: []})
    follow = FollowedSeries(media_ref=_REF, title="Show", added_at=1, id=1)

    (catalog,) = poll_catalog([follow], _registry(provider), today=TODAY)

    assert catalog.undated_seasons == (2,)
