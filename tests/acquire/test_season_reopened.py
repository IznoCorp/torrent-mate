"""A season split into its episodes is asked whole again the day a pack of it is found, and never twice for one.

The switchover's rehearsal of 2026-12-30: « Les Groos » and « Unknown Serial Killers of America » came from v0 with
their season rows split (``fallback_episodes``) and their episodes asked one by one. An episode's query brings back
no pack (« Les Groos S01E01 » answered nothing where « Les Groos S01 » answered one on two trackers), and the season's
own search found it, then left it: a split season was never reopened.
"""

from __future__ import annotations

from collections.abc import Collection, Iterator
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.acquire._dedup import SearchOutcome
from personalscraper.acquire.cost_limits import CostLimits
from personalscraper.acquire.desired import QualityProfile
from personalscraper.acquire.domain import (
    CHOSEN_RELEASE_FAILED,
    CHOSEN_RELEASE_GONE,
    CHOSEN_RELEASE_NOT_BETTER,
    CHOSEN_RELEASE_NOT_FREELEECH,
    CHOSEN_RELEASE_OFF_PROFILE,
    CHOSEN_RELEASE_OVER_SIZE,
    HOLD_REASONS,
    FollowedSeries,
    WantedItem,
)
from personalscraper.acquire.orchestrator import GrabOrchestrator, SearchVerdict
from personalscraper.acquire.service import AcquisitionService
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._ranking import RankingConfig
from personalscraper.conf.models.acquire import AcquireConfig, BandwidthConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.ownership import OwnershipUnknown
from personalscraper.core.units import ByteSize
from tests._aired import seed_aired

_NOW = 1_700_003_600
_DAY = 86_400
_REF = MediaRef(tvdb_id=99)
#: An old request, past the cadence's cutoff.
_LONG_AGO = _NOW - 60 * _DAY

_NOTHING = SearchVerdict(disposition="not_found", outcome="no_candidates", found=0)
_REFUSED = SearchVerdict(disposition="not_found", outcome="all_filtered", found=0)


def _release(name: str, info_hash: str | None) -> TrackerResult:
    """Build a pack as a tracker offers it; digitalcore publishes no hash."""
    return TrackerResult(
        provider="c411" if info_hash else "digitalcore",
        tracker_id="77",
        title=name,
        size=ByteSize(8_000_000_000),
        seeders=12,
        leechers=0,
        info_hash=info_hash,
        download_url="/api/77",
    )


class _Trackers:
    """The search chain: one verdict for every episode, and the packs of a season by their hash, or by name alone."""

    def __init__(
        self, episode: SearchVerdict = _NOTHING, packs: Collection[str] = (), hashless: Collection[str] = ()
    ) -> None:
        """Bind the answers."""
        self._episode = episode
        self._packs = set(packs)
        self._hashless = hashless
        self.seasons_asked: list[int | None] = []

    def search(
        self, item: WantedItem, profile: QualityProfile, *, exclude_hashes: frozenset[str] = frozenset()
    ) -> SearchVerdict:
        """Answer an episode with its verdict; a season with a pack nobody excluded."""
        if item.kind != "season":
            return self._episode
        self.seasons_asked.append(item.season)
        left = [_release(f"Test.Show.S03.{one}", one) for one in sorted(self._packs - exclude_hashes)]
        left += [_release(name, None) for name in self._hashless]
        if not left:
            return _REFUSED
        ranked = tuple((one, 1) for one in left)
        return SearchVerdict(
            disposition="available", outcome="available", found=len(left), ranked=ranked, chosen=left[0]
        )


class _Library:
    """What the library holds of the season."""

    def __init__(self, held: Collection[int] = (), *, blind: bool = False) -> None:
        """Bind the episodes held."""
        self._held = held
        self._blind = blind

    def owns(self, media_ref: MediaRef, *, kind: str, season: int | None = None, episode: int | None = None) -> bool:
        """Answer for an episode, or say the index cannot be read."""
        if self._blind:
            raise OwnershipUnknown("unread")
        return episode in self._held


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """A store with a followed show whose third season has six aired episodes."""
    opened = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    opened.follow.add(FollowedSeries(media_ref=_REF, title="Test Show", added_at=1))
    seed_aired(opened, 1, [(3, n, f"E{n}", f"2023-01-0{n}") for n in range(1, 7)], now=1)
    try:
        yield opened
    finally:
        opened.close()


def _split_season(store: ConcreteAcquireStore, *, held: str | None = None, episodes: Collection[int] = range(1, 7)):
    """Write a season split into its episodes, each searched in vain; answer the season's row and theirs."""
    season = WantedItem(media_ref=_REF, kind="season", status="pending", enqueued_at=_LONG_AGO, followed_id=1, season=3)
    season_id = store.wanted.add(season)
    if held is not None:
        store.wanted.set_carried_grabbed_hash(season_id, held)
    assert store.wanted.fallback_season(season_id)
    rows = [
        store.wanted.add(replace(season, kind="episode", episode=number, enqueued_at=_NOW - 20 * _DAY, attempts=13))
        for number in episodes
    ]
    return season_id, rows


def _search(store: ConcreteAcquireStore, trackers: _Trackers, library: _Library | None = None, *, now: int = _NOW):
    """Run one search pass."""
    config = MagicMock()
    config.acquire = AcquireConfig()
    service = AcquisitionService(
        store=store,
        orchestrator=trackers,  # type: ignore[arg-type]
        event_bus=MagicMock(),
        config=config,
        ownership=library or _Library(),  # type: ignore[arg-type]
    )
    with patch("personalscraper.acquire.service.time.time", return_value=now):
        service.run_search()


def test_a_pack_found_reopens_the_split_season_with_a_fresh_clock(store: ConcreteAcquireStore) -> None:
    """The season is asked whole again, its episodes with it, and the next pass takes the pack instead of splitting."""
    season_id, episodes = _split_season(store)

    _search(store, _Trackers(packs={"pack"}))

    season = store.wanted.get(season_id)
    assert season is not None and (season.status, season.enqueued_at, season.last_search_at) == ("pending", _NOW, None)
    assert {store.wanted.get(one).status for one in episodes} == {"absorbed"}  # type: ignore[union-attr]
    assert len(store.wanted.list_for_followed(1, kind="season")) == 1

    _search(store, _Trackers(packs={"pack"}), now=_NOW + _DAY // 2)

    assert store.wanted.get(season_id).status == "available"  # type: ignore[union-attr]


def test_no_pack_leaves_the_season_split_and_asks_once_a_pass(store: ConcreteAcquireStore) -> None:
    """Six episodes in vain ask their season once, and nothing moves."""
    season_id, episodes = _split_season(store)
    trackers = _Trackers()

    _search(store, trackers)

    assert trackers.seasons_asked == [3]
    assert store.wanted.get(season_id).status == "fallback_episodes"  # type: ignore[union-attr]
    assert {store.wanted.get(one).status for one in episodes} == {"pending"}  # type: ignore[union-attr]


def test_the_pack_the_season_already_took_never_reopens_it(store: ConcreteAcquireStore) -> None:
    """The one that landed short, and the ones that failed before it, are no proof; another one is, and all are kept."""
    season_id, _episodes = _split_season(store, held="SHORT")
    store.wanted.append_tried_hash(season_id, "dead")

    _search(store, _Trackers(packs={"short", "dead"}))
    assert store.wanted.get(season_id).status == "fallback_episodes"  # type: ignore[union-attr]

    _search(store, _Trackers(packs={"short", "dead", "new"}), now=_NOW + 30 * _DAY)
    season = store.wanted.get(season_id)
    assert season is not None and season.status == "pending" and season.grabbed_hash is None
    assert set(store.wanted.list_tried_hashes(season_id)) == {"short", "dead"}


@pytest.mark.parametrize(
    ("held", "reopened"),
    [((), True), ((1, 2, 3), True), ((1, 2, 3, 4), False)],
    ids=["none held", "half held", "more than half held"],
)
def test_a_season_mostly_held_is_not_brought_back(
    store: ConcreteAcquireStore, held: tuple[int, ...], reopened: bool
) -> None:
    """The detection's own rule: past half of the season held, its gaps are filled episode by episode."""
    missing = [n for n in range(1, 7) if n not in held]
    season_id, _episodes = _split_season(store, episodes=missing)
    trackers = _Trackers(packs={"pack"})

    _search(store, trackers, _Library(held))

    assert (store.wanted.get(season_id).status == "pending") is reopened  # type: ignore[union-attr]
    # No tracker is asked for a season nothing may reopen.
    assert trackers.seasons_asked == ([3] if reopened else [])


def test_a_library_that_cannot_be_read_reopens_nothing(store: ConcreteAcquireStore) -> None:
    """Nobody knows what the pack would bring back."""
    season_id, _episodes = _split_season(store)

    _search(store, _Trackers(packs={"pack"}), _Library(blind=True))

    assert store.wanted.get(season_id).status == "fallback_episodes"  # type: ignore[union-attr]


def test_an_episode_under_way_is_not_taken_twice(store: ConcreteAcquireStore) -> None:
    """One episode of the season is downloading: its season waits for it to land."""
    season_id, episodes = _split_season(store)
    assert store.wanted.claim_for_search(episodes[0], _NOW - _DAY)
    store.wanted.mark_grabbed(episodes[0], "episode-one")

    _search(store, _Trackers(packs={"pack"}))

    assert store.wanted.get(season_id).status == "fallback_episodes"  # type: ignore[union-attr]


@pytest.mark.parametrize("status", ["abandoned", "done"])
def test_a_season_abandoned_or_acquired_stays_ended(store: ConcreteAcquireStore, status: str) -> None:
    """Only a split season goes on through its episodes: the others were ended on purpose."""
    season_id, _episodes = _split_season(store)
    store._conn.execute("UPDATE wanted SET status = ? WHERE id = ?", (status, season_id))
    store._conn.commit()

    _search(store, _Trackers(packs={"pack"}))

    assert store.wanted.get(season_id).status == status  # type: ignore[union-attr]


def test_a_season_with_an_episode_set_aside_by_hand_stays_split(store: ConcreteAcquireStore) -> None:
    """Its pack would bring that episode back, and the pass splits such a season at once: reopened, it would loop."""
    season_id, _episodes = _split_season(store, episodes=range(1, 6))
    store.set_aside.mark(1, 3, 6, at=_LONG_AGO, account_id=None)

    _search(store, _Trackers(packs={"fresh"}))

    assert store.wanted.get(season_id).status == "fallback_episodes"


def test_a_season_whose_picked_pack_is_gone_is_reopened_and_then_taken(store: ConcreteAcquireStore) -> None:
    """The mark speaks of a pack no longer offered: left on the row, every grab pass set the new one aside."""
    season_id, _episodes = _split_season(store)
    store.wanted.record_grab_failure(season_id, CHOSEN_RELEASE_GONE, _LONG_AGO)

    _search(store, _Trackers(packs={"fresh"}))
    _search(store, _Trackers(packs={"fresh"}), now=_NOW + _DAY)

    assert store.wanted.get(season_id).status == "available"  # type: ignore[union-attr]
    assert season_id not in store.wanted.ids_with_grab_reason(HOLD_REASONS), "every grab pass would leave it"


@pytest.mark.parametrize(
    "reason",
    [
        CHOSEN_RELEASE_FAILED,
        CHOSEN_RELEASE_OVER_SIZE,
        CHOSEN_RELEASE_NOT_FREELEECH,
        CHOSEN_RELEASE_NOT_BETTER,
        CHOSEN_RELEASE_OFF_PROFILE,
    ],
)
def test_a_season_waiting_for_a_person_s_answer_stays_split(store: ConcreteAcquireStore, reason: str) -> None:
    """Their pick may still be offered, and is theirs to make again; the episodes go on being searched meanwhile."""
    season_id, episodes = _split_season(store)
    store.wanted.record_grab_failure(season_id, reason, _LONG_AGO)

    _search(store, _Trackers(packs={"fresh"}))

    assert store.wanted.get(season_id).status == "fallback_episodes"  # type: ignore[union-attr]
    assert season_id in store.wanted.ids_with_grab_reason({reason})
    rows = [store.wanted.get(one) for one in episodes]
    assert {(row.status, row.last_search_at) for row in rows if row is not None} == {("pending", _NOW)}


@pytest.mark.parametrize(
    ("known_as", "offered", "reopened"),
    [
        ("Test.Show.S03.MULTi.1080p-GRP", "Test Show S03 MULTi 1080p-GRP", False),
        ("Test.Show.S03.MULTi.1080p-GRP", "Test.Show.S03.FRENCH.720p-OTHER", True),
        (None, "Test.Show.S03.FRENCH.720p-OTHER", False),
    ],
    ids=["the one it took", "another one", "nobody knows"],
)
def test_a_pack_with_no_hash_is_told_from_the_one_taken_by_its_name(
    store: ConcreteAcquireStore, known_as: str | None, offered: str, reopened: bool
) -> None:
    """Digitalcore publishes no hash: the pack taken there reopened its season, and the grab refused it each time."""
    season_id, _episodes = _split_season(store, held="short")
    store.provenance.upsert_grab(
        "short", followed_id=1, media_ref=_REF, kind="season", grabbed_at=_LONG_AGO, release_name=known_as
    )
    store._conn.execute("UPDATE staging_provenance SET dispatched_at = ?", (_LONG_AGO,))
    store._conn.commit()

    _search(store, _Trackers(hashless=[offered]))

    row = store.wanted.get(season_id)
    assert row is not None and (row.status == "pending") is reopened


def test_a_pack_with_no_hash_reopens_a_season_that_never_took_one(store: ConcreteAcquireStore) -> None:
    """Nothing was tried: there is nothing to mistake it for."""
    season_id, _episodes = _split_season(store)

    _search(store, _Trackers(hashless=["Test.Show.S03.MULTi.1080p-GRP"]))

    assert store.wanted.get(season_id).status == "pending"  # type: ignore[union-attr]


@pytest.mark.parametrize(
    ("held", "age", "asked"),
    [
        ((), 0, True),
        ((1, 2, 3), 0, True),
        ((1, 2, 3, 4, 5), 0, False),
        ((1, 2, 3, 4, 5), 30 * _DAY - 1, False),
        ((1, 2, 3, 4, 5), 30 * _DAY, True),
    ],
    ids=["none held", "half held", "the finale alone missing", "a second before thirty days", "thirty days"],
)
def test_a_missing_finale_is_taken_as_its_whole_season_only_after_the_cutoff(
    store: ConcreteAcquireStore, held: tuple[int, ...], age: int, asked: bool
) -> None:
    """Five of six held and a pack to take: the episode is given its thirty days to come by itself."""
    finale = store.wanted.add(
        WantedItem(
            media_ref=_REF,
            kind="episode",
            status="pending",
            enqueued_at=_NOW - age,
            followed_id=1,
            season=3,
            episode=6,
            attempts=1,
        )
    )
    trackers = _Trackers(packs={"pack"})

    _search(store, trackers, _Library(held))

    assert bool(store.wanted.list_for_followed(1, kind="season")) is asked
    row = store.wanted.get(finale)
    assert row is not None and row.status == ("absorbed" if asked else "pending")
    assert trackers.seasons_asked == ([3] if asked else []), "no tracker is asked for a season nothing may bring back"


def test_an_older_sibling_asks_what_a_younger_one_may_not(store: ConcreteAcquireStore) -> None:
    """The memo of the pass is the trackers' alone: a refusal for the young episode's age hid the old one's turn."""
    row = WantedItem(media_ref=_REF, kind="episode", status="pending", enqueued_at=_NOW, followed_id=1, season=3)
    young = store.wanted.add(replace(row, episode=5, attempts=1))
    old = store.wanted.add(replace(row, episode=6, attempts=1, enqueued_at=_LONG_AGO))
    trackers = _Trackers(packs={"pack"})

    _search(store, trackers, _Library((1, 2, 3, 4)))

    assert trackers.seasons_asked == [3]
    assert {store.wanted.get(one).status for one in (young, old)} == {"absorbed"}  # type: ignore[union-attr]


@pytest.mark.parametrize("enqueued_at", [_NOW, _LONG_AGO], ids=["asked today", "past the cutoff"])
def test_an_unread_library_asks_no_whole_season(store: ConcreteAcquireStore, enqueued_at: int) -> None:
    """Nobody knows how much of it is held: the episode goes on, the next pass asks again."""
    row = WantedItem(media_ref=_REF, kind="episode", status="pending", enqueued_at=enqueued_at, followed_id=1, season=3)
    store.wanted.add(replace(row, episode=6, attempts=1))

    _search(store, _Trackers(packs={"pack"}), _Library(blind=True))

    assert store.wanted.list_for_followed(1, kind="season") == []


@pytest.mark.parametrize(
    ("audio", "size", "asked"),
    [("MULTi.VFF", 8, True), ("VOSTFR", 8, False), ("MULTi.VFF", 40, False)],
    ids=["one it takes", "no French audio", "over the ceiling"],
)
@pytest.mark.parametrize(
    ("held", "enqueued_at"), [((), _NOW), ((1, 2, 3, 4, 5), _LONG_AGO)], ids=["none held", "mostly held, long asked"]
)
def test_a_pack_among_an_episode_s_answers_is_judged_by_the_season_s_own_search(
    store: ConcreteAcquireStore, held: tuple[int, ...], enqueued_at: int, audio: str, size: int, asked: bool
) -> None:
    """The real search and filters: a pack nobody would take turned an episode into a season request."""
    pack = _release(f"Test.Show.S03.{audio}.1080p.WEB.H264-GRP", "ab" * 20)
    pack = replace(pack, size=ByteSize(size * 1_000_000_000))
    registry = MagicMock()
    registry.search_candidates.side_effect = lambda *_a, **_k: SearchOutcome(
        results=[pack], trackers_queried=1, trackers_errored=0
    )
    chain = GrabOrchestrator(
        tracker_registry=registry,
        torrent_client=None,
        event_bus=EventBus(),
        ranking=RankingConfig(min_seeders=0),
        title_resolver=lambda _item: "Test Show",
        original_language_resolver=lambda _item: "en",
        accepted_audio=frozenset({"VF"}),
        cost_limits=CostLimits(max_episode_gb=3, max_season_gb=15),
        bandwidth=BandwidthConfig(),
    )
    row = WantedItem(media_ref=_REF, kind="episode", status="pending", enqueued_at=enqueued_at, followed_id=1, season=3)
    episode = store.wanted.add(replace(row, episode=6, attempts=1))

    _search(store, chain, _Library(held))  # type: ignore[arg-type]

    assert bool(store.wanted.list_for_followed(1, kind="season")) is asked
    assert store.wanted.get(episode).status == ("absorbed" if asked else "pending")  # type: ignore[union-attr]
