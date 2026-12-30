"""The aired episodes of a show are one list: every caller's answer about it, in one table.

Both writers of the list are the real ones (the detection pass and the library's catalogue refresh), fed by
recorded provider answers; every answer is read through the reader's own code.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from personalscraper.acquire._search_pass import SearchPassMixin
from personalscraper.acquire._search_record import SearchRecordMixin
from personalscraper.acquire.catalogue import CatalogueStore, ProviderClients, refresh_catalogue
from personalscraper.acquire.detect import DetectService
from personalscraper.acquire.domain import FollowedSeries, WantedItem
from personalscraper.acquire.reconcile import season_ownership
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.metadata._contracts import EpisodeFetcher, TvDetailsProvider
from personalscraper.app.acquisition.completeness import episode_states
from personalscraper.app.acquisition.seasons import SeasonAsk
from personalscraper.app.library.completeness import CatalogueView
from personalscraper.app.library.reread import SheetReread
from personalscraper.app.tunnels.show_ending import EndedShows
from personalscraper.conf.models.acquire import AcquireConfig, CadenceConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef

TODAY = date.today()
PAST, LATER, AHEAD = "2020-01-01", "2020-03-01", "2099-01-01"

#: A provider's reading of a show: its status, and each season's ``(episode, air date)``.
Reading = tuple[str, dict[int, list[tuple[int, str]]]]

RUNNING: Reading = ("Continuing", {0: [(1, PAST)], 1: [(1, PAST), (2, PAST)], 2: [(1, LATER), (2, AHEAD), (3, "")]})
OVER: Reading = ("Ended", {1: [(1, PAST), (2, "")], 2: [(1, "")]})
OVER_UNTIL_NOW: Reading = ("Ended", {1: [(1, PAST), (2, PAST)]})
BACK: Reading = ("Continuing", {1: [(1, PAST), (2, PAST)], 2: [(1, LATER)]})


class _Provider:
    """A recorded provider: one reading."""

    def __init__(self, name: str, reading: Reading) -> None:
        self.provider_name = name
        self._status, self._seasons = reading

    def get_tv(self, provider_id: object) -> SimpleNamespace:
        seasons = [SimpleNamespace(season_number=n) for n in self._seasons]
        return SimpleNamespace(seasons=seasons, series_status=self._status)

    def get_episodes(self, provider_id: object, season: int) -> list[SimpleNamespace]:
        return [
            SimpleNamespace(episode_number=n, season_number=season, air_date=air, title="")
            for n, air in self._seasons[season]
        ]


class _Owns:
    """A library holding one episode: S01E01."""

    def owns(self, media_ref: MediaRef, **kwargs: object) -> bool:
        return (kwargs.get("season"), kwargs.get("episode")) == (1, 1)

    def owned_pairs(self, media_ref: MediaRef) -> set[tuple[int, int]]:
        return {(1, 1)}

    def close(self) -> None:
        pass


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """A real acquire store."""
    s = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield s
    finally:
        s.close()


def _detect(store: ConcreteAcquireStore, reading: Reading, provider: str = "tvdb") -> None:
    registry = MagicMock()
    source = _Provider(provider, reading)
    registry.chain.side_effect = lambda cap: [source] if cap in (TvDetailsProvider, EpisodeFetcher) else []
    registry.get.return_value = source
    config = SimpleNamespace(acquire=SimpleNamespace(cadence=CadenceConfig()))
    DetectService(store=store, ownership=_Owns(), registry=registry, event_bus=EventBus(), config=config).run(
        series=None, dry_run=False, today=TODAY, now=2_000_000_000
    )


def _refresh(tmp_path: Path, ref: MediaRef, reading: Reading, now: float, provider: str = "tvdb") -> None:
    index = sqlite3.connect(":memory:")
    index.execute("CREATE TABLE media_item (id INTEGER, kind TEXT, canonical_provider TEXT, external_ids_json TEXT)")
    ids = {provider: {"series_id": str(ref.tvdb_id if provider == "tvdb" else ref.tmdb_id)}}
    index.execute("INSERT INTO media_item VALUES (1, 'show', ?, ?)", (provider, json.dumps(ids)))
    catalogue = CatalogueStore(tmp_path / "acquire.db")
    source = _Provider(provider, reading)
    try:
        refresh_catalogue(catalogue, index, ProviderClients(tvdb=source, tmdb=source), now=now, max_shows=5)
    finally:
        catalogue.close()
        index.close()


def _answers(tmp_path: Path, store: ConcreteAcquireStore, fid: int, ref: MediaRef, provider: str) -> dict[str, object]:
    """What every caller says of one followed show, seasons 1 and 2."""
    ownership = _Owns()
    follow = store.follow.get(fid)
    assert follow is not None
    states, *_ = episode_states(store, ownership, follow, TODAY)
    card = store.follow.card(fid)
    over = EndedShows._over(store, fid, today=TODAY, now=2_000_000_000)  # noqa: SLF001
    ask = SimpleNamespace(_today=lambda: TODAY)
    subject = SimpleNamespace(follow=SimpleNamespace(id=fid, scope=follow.scope), held=None, row=follow)
    reader = SimpleNamespace(_store=store)
    answers: dict[str, object] = {
        "follow": [f"{e.season}.{e.episode} {e.state}" for e in states],
        "status": card.series_status if card else None,
        "over": None if over is None else sorted(over),
    }
    for season in (1, 2):
        row = WantedItem(media_ref=ref, kind="season", followed_id=fid, status="pending", enqueued_at=1, season=season)
        owned = season_ownership(store, ownership, row)
        listed = SeasonAsk._aired_unowned(ask, store, ownership, subject, season)  # type: ignore[arg-type]  # noqa: SLF001
        answers[f"s{season}"] = (
            (owned.aired, owned.missing),
            None if listed is None else (sorted(listed[0]), sorted(listed[1])),
            SearchPassMixin._season_fully_aired(reader, fid, season, TODAY),  # type: ignore[arg-type]  # noqa: SLF001
            SearchRecordMixin._aired_episodes_for_season(reader, fid, season),  # type: ignore[arg-type]  # noqa: SLF001
        )
    view = CatalogueView(catalogue=CatalogueStore.read_only(tmp_path / "acquire.db"), ownership=ownership)  # type: ignore[arg-type]
    ids = {provider: ref.tvdb_id if provider == "tvdb" else ref.tmdb_id}
    item = SimpleNamespace(kind="show", ids=ids, canonical_provider=provider, media_ref=lambda: ref)
    measured = view.completeness(item, TODAY)  # type: ignore[arg-type]
    view.close()
    answers["library"] = None if measured is None else (measured.aired, measured.owned)
    return answers


#: The table: the answers each case must give. ``s1`` / ``s2`` read: (the pack's aired count and gaps, the season
#: ask's aired and lacking numbers, whether a pack can cover the season, the episodes aired).
_RUNNING = {
    "follow": ["1.1 in_library", "1.2 unverified", "2.1 unverified", "2.2 announced"],
    "status": "Continuing",
    "over": None,
    "s1": ((2, (2,)), ([1, 2], [2]), True, [1, 2]),
    "s2": ((1, (1,)), ([1], [1]), False, [1]),
    "library": (3, 1),
}
_OVER = {
    "follow": ["1.1 in_library", "1.2 unverified", "2.1 unverified"],
    "status": "Ended",
    "over": None,
    "s1": ((2, (2,)), ([1, 2], [2]), True, [1, 2]),
    "s2": ((1, (1,)), ([1], [1]), True, [1]),
    "library": (3, 1),
}
_BACK = {
    "follow": ["1.1 in_library", "1.2 unverified", "2.1 unverified"],
    "status": "Continuing",
    "over": None,
    "s1": ((2, (2,)), ([1, 2], [2]), True, [1, 2]),
    "s2": ((1, (1,)), ([1], [1]), True, [1]),
    "library": (3, 1),
}


@pytest.mark.parametrize(
    ("ref", "reading", "expected"),
    [
        (MediaRef(tvdb_id=468000), RUNNING, _RUNNING),
        (MediaRef(tvdb_id=468000), OVER, _OVER),
        (MediaRef(tmdb_id=777), RUNNING, _RUNNING),
    ],
    ids=["running", "over-and-undated", "tmdb-only"],
)
def test_every_caller_answers_the_same_of_a_show_both_writers_read(
    tmp_path: Path, store: ConcreteAcquireStore, ref: MediaRef, reading: Reading, expected: dict[str, object]
) -> None:
    """Both writers read the same answer: every caller's answer is the table's."""
    provider = "tvdb" if ref.tvdb_id is not None else "tmdb"
    fid = store.follow.add(FollowedSeries(media_ref=ref, title="Show", added_at=1))
    _refresh(tmp_path, ref, reading, 1_999_000_000, provider)
    _detect(store, reading, provider)

    assert _answers(tmp_path, store, fid, ref, provider) == expected


def test_an_ended_show_that_comes_back_is_seen_by_every_caller_at_once(
    tmp_path: Path, store: ConcreteAcquireStore
) -> None:
    """The library read it while it was over; the detection reads it back on air: one answer everywhere."""
    ref = MediaRef(tvdb_id=468000)
    fid = store.follow.add(FollowedSeries(media_ref=ref, title="Show", added_at=1))
    _refresh(tmp_path, ref, OVER_UNTIL_NOW, 1_000_000_000)

    _detect(store, BACK)

    assert _answers(tmp_path, store, fid, ref, "tvdb") == _BACK


@pytest.mark.parametrize("answer", [("Continuing", {}), ("Continuing", {1: [(1, PAST)]})], ids=["empty", "shortened"])
def test_a_refresh_never_takes_from_the_follows_what_the_detection_read(
    tmp_path: Path, store: ConcreteAcquireStore, answer: Reading
) -> None:
    """The library's refresh writes the list the engine reads: a provider's short answer erases nothing."""
    ref = MediaRef(tvdb_id=468000)
    fid = store.follow.add(FollowedSeries(media_ref=ref, title="Show", added_at=1))
    _detect(store, RUNNING)
    before = _answers(tmp_path, store, fid, ref, "tvdb")

    _refresh(tmp_path, ref, answer, 2_000_000_000 + 86_400)

    assert _answers(tmp_path, store, fid, ref, "tvdb") == before


@pytest.mark.parametrize("fails", [False, True], ids=["answered", "failed"])
def test_a_sheet_reread_writes_what_it_reads_and_a_failure_changes_nothing(
    tmp_path: Path, store: ConcreteAcquireStore, fails: bool
) -> None:
    """The reading made behind a sheet: a show that came back is written; a provider down leaves every row."""
    ref = MediaRef(tvdb_id=468000)
    _refresh(tmp_path, ref, OVER_UNTIL_NOW, 1_000_000_000)
    source = _Provider("tvdb", BACK)
    if fails:
        source.get_tv = MagicMock(side_effect=RuntimeError("down"))  # type: ignore[method-assign]
    catalogue = CatalogueStore(tmp_path / "acquire.db")
    rows = "SELECT * FROM catalogue_show"
    before = sqlite3.connect(tmp_path / "acquire.db").execute(rows).fetchall()
    reread = SheetReread(
        db_path=tmp_path / "acquire.db",
        providers=ProviderClients(tvdb=source, tmdb=None),
        clock=lambda: 2_000_000_000,
        spawn=lambda work: work(),
    )

    reread.ask(("tvdb", "468000"), 1_000_000_000)

    assert len(catalogue.episodes("tvdb", "468000") or []) == (2 if fails else 3)
    assert (sqlite3.connect(tmp_path / "acquire.db").execute(rows).fetchall() == before) is fails
    catalogue.close()


def test_a_shorter_reading_is_believed_only_once_a_second_one_confirms_it(tmp_path: Path) -> None:
    """A provider that truncates one answer about an ended show erases nothing, however old the stored reading."""
    ref = MediaRef(tvdb_id=468000)
    truncated: Reading = ("Ended", {1: [(1, PAST)]})
    day, start = 86_400, 2_000_000_000  # a real date: « aired » is judged on the reading's day
    catalogue = CatalogueStore(tmp_path / "acquire.db")

    def held() -> int:
        return len(catalogue.episodes("tvdb", "468000") or [])

    _refresh(tmp_path, ref, OVER_UNTIL_NOW, start)
    _refresh(tmp_path, ref, truncated, start + 31 * day)
    assert held() == 2
    assert catalogue.due(start + 38 * day) == [("tvdb", "468000")]
    _refresh(tmp_path, ref, OVER_UNTIL_NOW, start + 38 * day)
    _refresh(tmp_path, ref, truncated, start + 70 * day)
    assert held() == 2  # the whole answer in between cancelled the first short one
    _refresh(tmp_path, ref, truncated, start + 77 * day)
    assert held() == 1
    catalogue.close()
