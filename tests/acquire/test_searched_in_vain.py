"""What four trackers really answered for the requests production searched in vain, judged end to end.

``tests/fixtures/acquire/searched_in_vain.json`` holds, by query and tracker, the releases answered on 2026-12-30 for
a film and two shows carried from v0: ``[name, language label, category, bytes, seeders, TMDB id]``. The adult releases
and the music C411 answered for « LOLA 2023 » are left out. The whole search runs over them (query, identity,
filters, ranking, verdict, season escalation) with the rows as v0 left them: seasons split, episodes asked one by one.

NOTHING WAS TO BE TAKEN THAT DAY, and that is the first thing held here: the film was only there in VOSTFR, the one
French pack is another season's, the other show is in English alone. The rest says what is taken the day a right
release is added to those same answers.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.acquire.cost_limits import CostLimits
from personalscraper.acquire.domain import FollowedSeries, WantedItem
from personalscraper.acquire.orchestrator import GrabOrchestrator, season_year_window
from personalscraper.acquire.service import AcquisitionService
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api._contracts import MediaType
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._quality import parse_title_quality
from personalscraper.api.tracker._ranking import RankingConfig
from personalscraper.api.tracker._registry import TrackerRegistry
from personalscraper.conf.models.acquire import AcquireConfig, BandwidthConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.units import ByteSize

_ANSWERS: dict[str, dict[str, list[list[Any]]]] = json.loads(
    (Path(__file__).parent.parent / "fixtures/acquire/searched_in_vain.json").read_text(encoding="utf-8")
)
_TRACKERS = ("c411", "draupnirr", "v3x", "digitalcore")
_NOW = 1_798_585_800
_DAY = 86_400

_FILM = FollowedSeries(
    media_ref=MediaRef(tmdb_id=941019),
    title="LOLA",
    original_title="LOLA",
    original_language="en",
    year=2023,
    kind="movie",
    added_at=1,
)
_GROOS = FollowedSeries(
    media_ref=MediaRef(tvdb_id=478476),
    title="Les Groos",
    original_title="Les Groos",
    original_language="fr",
    year=2022,
    added_at=1,
)
_KILLERS = FollowedSeries(
    media_ref=MediaRef(tvdb_id=463026),
    title="Unknown Serial Killers of America",
    original_title="Unknown Serial Killers of America",
    original_language="en",
    year=2025,
    added_at=1,
)
#: The aired episodes: season, how many, the year of the first and of the last.
_AIRED = {_GROOS.title: ((1, 13, 2022, 2023), (2, 12, 2026, 2026)), _KILLERS.title: ((1, 6, 2025, 2025),)}


class _Recorded:
    """A tracker answering what it answered that day, and what a test adds to it."""

    def __init__(self, name: str, asked: list[str], added: dict[str, str]) -> None:
        """Bind its name, the shared list of the queries sent, and the releases added by query."""
        self.provider_name = name
        self._asked = asked
        self._added = added

    def search(self, query: str, media_type: MediaType, year: int | None = None) -> list[TrackerResult]:
        """Answer a query; one nobody recorded had no answer."""
        self._asked.append(f"{self.provider_name}: {query}")
        rows = list(_ANSWERS.get(query, {}).get(self.provider_name, []))
        if query in self._added and self.provider_name == "c411":
            rows.append([self._added[query], None, "5000", 9_000_000_000, 12, None])
        return [self._result(row) for row in rows]

    def _result(self, row: list[Any]) -> TrackerResult:
        """Build the result the tracker's client makes of a recorded release."""
        name, label, category, size, seeders, tmdb_id = row
        read = parse_title_quality(name)
        return TrackerResult(
            provider=self.provider_name,
            tracker_id=name,
            title=name,
            size=ByteSize(size),
            seeders=seeders,
            leechers=0,
            category=category,
            info_hash=f"{self.provider_name}-{name}".lower(),
            download_url=f"https://{self.provider_name}.test/1",
            tracker_language=label,
            tmdb_id=tmdb_id,
            **{key: read.get(key) for key in ("codec", "source", "resolution", "audio", "language")},
        )


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """An empty acquire store."""
    opened = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield opened
    finally:
        opened.close()


def _asked(store: ConcreteAcquireStore, follow: FollowedSeries) -> int:
    """Write a follow with its first season split and that season's episodes waiting, as v0 left them; or its film."""
    followed_id = store.follow.add(follow)
    row = WantedItem(
        media_ref=follow.media_ref,
        kind="movie",
        status="pending",
        enqueued_at=_NOW - 17 * _DAY,
        followed_id=followed_id,
        attempts=13,
    )
    if follow.kind == "movie":
        store.wanted.add(row)
        return followed_id
    aired = [
        (season, number, "", f"{first if number < count else last}-01-01")
        for season, count, first, last in _AIRED[follow.title]
        for number in range(1, count + 1)
    ]
    store.aired.replace_for_followed(followed_id, aired, now=1)
    assert store.wanted.fallback_season(store.wanted.add(replace(row, kind="season", season=1)))
    for season, number, *_ in aired:
        if season == 1:
            store.wanted.add(replace(row, kind="episode", season=1, episode=number))
    return followed_id


def _pass(
    store: ConcreteAcquireStore, followed_id: int, *, added: dict[str, str] | None = None, now: int = _NOW
) -> list[str]:
    """Run the real search pass over the recorded answers, one follow asked; answer the queries sent."""
    asked: list[str] = []
    follow = store.follow.get(followed_id)
    assert follow is not None
    ranking = RankingConfig(min_seeders=1)
    registry = TrackerRegistry(
        trackers={name: _Recorded(name, asked, added or {}) for name in _TRACKERS},  # type: ignore[misc]
        priority=list(_TRACKERS),
        ranking=ranking,
    )
    orchestrator = GrabOrchestrator(
        tracker_registry=registry,
        torrent_client=None,
        event_bus=EventBus(),
        ranking=ranking,
        title_resolver=lambda _i: follow.title,
        year_resolver=lambda _i: follow.year,
        original_title_resolver=lambda _i: follow.original_title,
        original_language_resolver=lambda _i: follow.original_language,
        season_years_resolver=lambda item: (
            season_year_window(store.aired.list_for_followed(followed_id), item.season)
            if item.season is not None
            else None
        ),
        bandwidth=BandwidthConfig(),
        cost_limits=CostLimits(15, 15, 15),
    )
    config = MagicMock()
    config.acquire = AcquireConfig(max_episode_size_gb=15, max_season_size_gb=15)
    service = AcquisitionService(
        store=store,
        orchestrator=orchestrator,
        event_bus=EventBus(),
        config=config,
        ownership=SimpleNamespace(owns=lambda *_a, **_k: False),  # type: ignore[arg-type]
    )
    with patch("personalscraper.acquire.service.time.time", return_value=now):
        service.run_search(followed_id=followed_id)
    return asked


def _outcomes(store: ConcreteAcquireStore, followed_id: int, kind: Any) -> list[tuple[str, str | None]]:
    """Read what became of a follow's rows of a kind: their status and last outcome."""
    return [(one.status, one.last_search_outcome) for one in store.wanted.list_for_followed(followed_id, kind=kind)]


def test_the_film_is_there_in_vostfr_alone_and_waits(store: ConcreteAcquireStore) -> None:
    """French subtitles are not French audio: refused, unless the film's own profile accepts them."""
    film = _asked(store, _FILM)

    _pass(store, film)
    assert _outcomes(store, film, "movie") == [("pending", "all_filtered")]

    profile = json.dumps({"required_audio": ["VOSTFR"]})
    store._conn.execute("UPDATE followed_series SET quality_profile_json = ?", (profile,))
    store._conn.commit()
    _pass(store, film, now=_NOW + _DAY)
    assert _outcomes(store, film, "movie") == [("available", "available")]


def test_the_french_pack_of_another_season_is_not_taken(store: ConcreteAcquireStore) -> None:
    """``Les.Groos.2026.S01`` is the season the provider numbers 2: the first one stays split, asked once whole."""
    show = _asked(store, _GROOS)

    asked = _pass(store, show)

    assert [status for status, _said in _outcomes(store, show, "season")] == ["fallback_episodes"]
    assert {status for status, _said in _outcomes(store, show, "episode")} == {"pending"}
    assert [one for one in asked if one.endswith(" S01")] == [f"{name}: Les Groos S01" for name in _TRACKERS]


def test_a_show_in_english_alone_is_not_taken_and_its_season_is_asked_once(store: ConcreteAcquireStore) -> None:
    """Every episode is on one tracker in English: refused, and the season is asked whole, once for the pass."""
    show = _asked(store, _KILLERS)

    asked = _pass(store, show)

    assert set(_outcomes(store, show, "episode")) == {("pending", "all_filtered")}
    assert [status for status, _said in _outcomes(store, show, "season")] == ["fallback_episodes"]
    assert len([one for one in asked if one.endswith(" S01")]) == len(_TRACKERS)


def test_the_french_pack_beside_the_english_episodes_is_taken(store: ConcreteAcquireStore) -> None:
    """The day the pack is on C411, under the name a pack has: no episode's query brings it back, the season's does."""
    show = _asked(store, _KILLERS)
    pack = {f"{_KILLERS.title} S01": "Unknown.Serial.Killers.of.America.S01.MULTi.VFF.1080p.WEB.H264-NOTAG"}

    _pass(store, show, added=pack)
    _pass(store, show, added=pack, now=_NOW + _DAY // 2)

    assert _outcomes(store, show, "season") == [("available", "available")]
    assert {status for status, _said in _outcomes(store, show, "episode")} == {"absorbed"}
