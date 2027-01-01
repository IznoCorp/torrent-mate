"""A season's search that takes no pack goes by the season's episodes at once (operator, 2027-01-01).

The case seen on development on 2027-01-01: « Récupérer la saison » of a season with no French pack anywhere, its
episodes E01 to E08 offered one by one, free, French, within the profile, E09 and E10 subtitled only. It waited
thirty days, or for a gesture.
"""

from __future__ import annotations

from collections.abc import Collection, Iterator
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.acquire.cost_limits import CostLimits
from personalscraper.acquire.desired import SourceCriteria, source_criteria_to_json
from personalscraper.acquire.domain import HOLD_REASONS, FollowedSeries, WantedItem
from personalscraper.acquire.orchestrator import GrabOrchestrator
from personalscraper.acquire.service import AcquisitionService
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api._contracts import ApiError, MediaType
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._ranking import RankingConfig
from personalscraper.api.tracker._registry import TrackerRegistry
from personalscraper.conf.models.acquire import AcquireConfig, BandwidthConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.units import ByteSize
from tests._aired import seed_aired

_NOW = 1_700_003_600
_DAY = 86_400
_REF = MediaRef(tvdb_id=99)
_GB = 1_000_000_000


def _release(
    name: str, *, tracker: str = "v3x", size: float = 2, seeders: int = 12, free: bool = True
) -> TrackerResult:
    """Build one row as a tracker answers it."""
    return TrackerResult(
        provider=tracker,
        tracker_id=name,
        title=name,
        size=ByteSize(int(size * _GB)),
        seeders=seeders,
        leechers=0,
        resolution="1080p",
        info_hash=f"{tracker}-{name}".lower(),
        download_url=f"https://{tracker}.test/{name}",
        is_freeleech=free,
        freeleech_stated=True,
        download_factor=0.0 if free else 1.0,
    )


def _french(number: int, **facts: object) -> TrackerResult:
    """One French episode of season 2."""
    return _release(f"Test.Show.S02E{number:02d}.FRENCH.1080p.WEB.H264-ONE", **facts)  # type: ignore[arg-type]


def _subbed(number: int) -> TrackerResult:
    """One subtitled episode of season 2."""
    return _release(f"Test.Show.S02E{number:02d}.VOSTFR.1080p.WEB.H264-SUB")


#: Packs of the season, none to be taken: subtitled, or another season's.
_PACKS = [
    _release("Test.Show.S02.VOSTFR.1080p.WEB.H264-PACK", size=20),
    _release("Test.Show.S01.FRENCH.1080p.WEB.H264-OLD", size=20),
]

#: What development answered: eight French episodes, two subtitled only, no French pack.
_SEEN = [*_PACKS, _french(1, tracker="draupnirr"), *(_french(n) for n in range(1, 9)), _subbed(9), _subbed(10)]


class _Tracker:
    """A tracker that answers a season's query with its rows, its episodes among them."""

    def __init__(self, name: str, rows: Collection[TrackerResult]) -> None:
        """Bind the rows."""
        self.provider_name = name
        self.rows = [one for one in rows if one.provider == name]
        self.asked: list[str] = []

    def search(self, query: str, media_type: MediaType, year: int | None = None) -> list[TrackerResult]:
        """Record the query; answer the season's rows to it, an episode's own rows to its query."""
        self.asked.append(query)
        marker = query.rsplit(" ", 1)[-1]
        if "E" in marker:
            return [one for one in self.rows if marker in one.title]
        return list(self.rows)


class _Library:
    """What the library holds of the season."""

    def __init__(self, held: Collection[int] = ()) -> None:
        """Bind the episodes held."""
        self.held = set(held)

    def owns(self, media_ref: MediaRef, *, kind: str, season: int | None = None, episode: int | None = None) -> bool:
        """Answer for an episode."""
        return episode in self.held


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """A followed show whose second season has ten aired episodes."""
    opened = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    opened.follow.add(FollowedSeries(media_ref=_REF, title="Test Show", added_at=1))
    seed_aired(opened, 1, [(2, n, f"E{n}", f"2023-01-{n:02d}") for n in range(1, 11)], now=1)
    try:
        yield opened
    finally:
        opened.close()


def _season(store: ConcreteAcquireStore, **facts: object) -> int:
    """Ask season 2 whole, by hand."""
    return store.wanted.add(
        WantedItem(
            media_ref=_REF,
            kind="season",
            status="pending",
            enqueued_at=_NOW - 60,
            followed_id=1,
            season=2,
            trigger="manual",
            **facts,  # type: ignore[arg-type]
        )
    )


def _pass(
    store: ConcreteAcquireStore,
    rows: Collection[TrackerResult],
    *,
    library: _Library | None = None,
    limits: CostLimits | None = None,
    now: int = _NOW,
) -> list[_Tracker]:
    """Run one search pass over the recorded rows with the real selection; answer the trackers, and their queries."""
    names = sorted({one.provider for one in rows}) or ["v3x"]
    trackers = [_Tracker(name, rows) for name in names]
    ranking = RankingConfig(min_seeders=1)
    registry = TrackerRegistry(
        trackers={one.provider_name: one for one in trackers},  # type: ignore[misc]
        priority=names,
        ranking=ranking,
    )
    orchestrator = GrabOrchestrator(
        tracker_registry=registry,
        torrent_client=None,
        event_bus=EventBus(),
        ranking=ranking,
        title_resolver=lambda _item: "Test Show",
        episode_count_resolver=lambda _item: 10,
        bandwidth=BandwidthConfig(),
        cost_limits=limits or CostLimits(),
    )
    config = MagicMock()
    config.acquire = AcquireConfig()
    service = AcquisitionService(
        store=store,
        orchestrator=orchestrator,
        event_bus=MagicMock(),
        config=config,
        ownership=library or _Library(),  # type: ignore[arg-type]
    )
    with patch("personalscraper.acquire.service.time.time", return_value=now):
        service.run_search()
    return trackers


def _episodes(store: ConcreteAcquireStore, season_id: int) -> dict[int | None, str]:
    """The season went by its episodes: each one's status after the pass, by its number."""
    row = store.wanted.get(season_id)
    assert row is not None and row.status == "fallback_episodes"
    return {one.episode: one.status for one in store.wanted.list_for_followed(1, kind="episode")}


def test_a_season_with_no_pack_goes_by_its_episodes_in_the_same_pass(store: ConcreteAcquireStore) -> None:
    """Eight are found at once, the two with no French release are searched on their own; nobody taps nor waits."""
    season = _season(store)

    trackers = _pass(store, _SEEN)

    assert _episodes(store, season) == {
        **dict.fromkeys(range(1, 9), "available"),
        **dict.fromkeys((9, 10), "pending"),
    }
    assert {one.trigger for one in store.wanted.list_for_followed(1, kind="episode")} == {"manual"}
    assert "Test Show S02E09" in {query for one in trackers for query in one.asked}


def test_a_season_nothing_is_found_of_goes_by_its_episodes_too(store: ConcreteAcquireStore) -> None:
    """Subtitled packs and episodes only: each episode is awaited by itself."""
    season = _season(store)

    _pass(store, [*_PACKS, _subbed(1), _subbed(2)])

    assert _episodes(store, season) == dict.fromkeys(range(1, 11), "pending")


def test_a_pack_nobody_shares_is_no_season_to_wait_for(store: ConcreteAcquireStore) -> None:
    """A French pack with no seeder: its episodes are taken."""
    season = _season(store)

    _pass(store, [_release("Test.Show.S02.FRENCH.1080p.WEB.H264-DEAD", size=20, seeders=0), _french(1)])

    assert _episodes(store, season)[1] == "available"


class _Silent(_Tracker):
    """A tracker that does not answer."""

    def search(self, query: str, media_type: MediaType, year: int | None = None) -> list[TrackerResult]:
        """Fail as an outage does."""
        raise ApiError(provider=self.provider_name, http_status=503, message="down")


def test_a_search_that_did_not_conclude_splits_nothing(
    store: ConcreteAcquireStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An outage is no answer: the season is asked again, whole."""
    season = _season(store)
    monkeypatch.setitem(globals(), "_Tracker", _Silent)

    _pass(store, _SEEN)

    row = store.wanted.get(season)
    assert row is not None and row.status == "pending"
    assert store.wanted.list_for_followed(1, kind="episode") == []


class _Unread(_Library):
    """A library that cannot answer."""

    def why_unknown(self) -> str:
        """Say why."""
        return "locked"


def test_a_library_that_does_not_answer_splits_nothing(store: ConcreteAcquireStore) -> None:
    """Split blind, a season would download again the episodes already held."""
    season = _season(store)

    _pass(store, _SEEN, library=_Unread())

    row = store.wanted.get(season)
    assert row is not None and row.status == "pending"


def test_a_pack_to_be_taken_is_taken_and_no_episode_is_offered(store: ConcreteAcquireStore) -> None:
    """A French pack: the season is available, whole."""
    season = _season(store)

    _pass(store, [*_SEEN, _release("Test.Show.S02.FRENCH.1080p.WEB.H264-WHOLE", size=20)])

    row = store.wanted.get(season)
    assert row is not None and row.status == "available"


def test_the_ceiling_the_freeleech_rule_and_the_seeders_are_the_episodes_own(store: ConcreteAcquireStore) -> None:
    """An episode over the episode ceiling, a counted one of a freeleech-only tracker and a dead one are not taken."""
    season = _season(store)
    rows = [
        *_PACKS,
        _french(1),
        _french(2, size=5),
        _french(3, tracker="c411", free=False),
        _french(4, seeders=0),
        _french(5, tracker="c411"),
    ]

    _pass(
        store,
        rows,
        limits=CostLimits(max_episode_gb=3, max_season_gb=50, freeleech_only=frozenset({"c411"})),
    )

    assert {number for number, status in _episodes(store, season).items() if status == "available"} == {1, 5}


def test_a_held_episode_is_never_asked_again(store: ConcreteAcquireStore) -> None:
    """What the library holds is no episode to take."""
    season = _season(store)

    _pass(store, _SEEN, library=_Library(held={1, 2}))

    assert set(_episodes(store, season)) == set(range(3, 11))


def test_a_season_whose_episodes_were_taken_is_never_asked_whole_again(store: ConcreteAcquireStore) -> None:
    """A French pack appearing later is not taken on top of the episodes the person chose."""
    season = _season(store, criteria_json=source_criteria_to_json(SourceCriteria(by_episodes=True)))
    assert store.wanted.fallback_season(season)
    for number in (9, 10):
        store.wanted.add(
            WantedItem(
                media_ref=_REF,
                kind="episode",
                status="pending",
                enqueued_at=_NOW - 20 * _DAY,
                followed_id=1,
                season=2,
                episode=number,
                attempts=13,
            )
        )

    _pass(store, [_release("Test.Show.S02.FRENCH.1080p.WEB.H264-LATE", size=20)], library=_Library(held=range(1, 5)))

    row = store.wanted.get(season)
    assert row is not None and row.status == "fallback_episodes"


@pytest.mark.parametrize("reason", sorted(HOLD_REASONS))
def test_a_season_held_for_a_person_own_pick_is_never_split(store: ConcreteAcquireStore, reason: str) -> None:
    """Their pick failed or is gone: the choice is theirs to make again, and the engine takes nothing in its place."""
    season = _season(store)
    store.wanted.record_grab_failure(season, reason, _NOW - 30)

    _pass(store, _SEEN)

    row = store.wanted.get(season)
    assert row is not None and row.status == "pending"
    assert store.wanted.list_for_followed(1, kind="episode") == []


def test_a_person_who_asks_during_the_search_is_the_episodes_asker(
    store: ConcreteAcquireStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A tap while the trackers answer: the episodes are theirs, not the engine's."""
    season = store.wanted.add(
        WantedItem(
            media_ref=_REF,
            kind="season",
            status="pending",
            enqueued_at=_NOW - 60,
            followed_id=1,
            season=2,
            trigger="automatic",
        )
    )

    class _Tapped(_Tracker):
        """A tracker during whose answer a person asks for the season."""

        def search(self, query: str, media_type: MediaType, year: int | None = None) -> list[TrackerResult]:
            """Ask, then answer."""
            store.wanted.ask_by_person((season,))
            return super().search(query, media_type, year)

    monkeypatch.setitem(globals(), "_Tracker", _Tapped)
    _pass(store, _SEEN)

    assert {one.trigger for one in store.wanted.list_for_followed(1, kind="episode")} == {"manual"}
