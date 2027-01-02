"""A film's release whose name states no year, for a title another film bears: kept for a person, never taken alone.

« Mulan » is a film of 1998 and one of 2020, and ``Mulan.MULTi.1080p`` may be either. The tests drive the real
service, orchestrator and store; the trackers, the torrent client and TMDB are fakes.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.acquire._catalogue_titles import CACHE_SECONDS, FAILURE_SECONDS
from personalscraper.acquire._dedup import SearchOutcome
from personalscraper.acquire._factory import build_orchestrator_resolvers
from personalscraper.acquire._filters import states_a_year
from personalscraper.acquire.domain import FollowedSeries, WantedItem, release_handle, takes_a_pick
from personalscraper.acquire.orchestrator import GrabOrchestrator
from personalscraper.acquire.other_film import ProviderOtherFilm
from personalscraper.acquire.refusals import RefusalCause
from personalscraper.acquire.service import AcquisitionService
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._ranking import RankingConfig
from personalscraper.app.acquisition.releases import ReleaseReads
from personalscraper.conf.models.acquire import AcquireConfig, BandwidthConfig
from personalscraper.core._contracts import ApiError
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.units import ByteSize

FILM = MediaRef(tmdb_id=337401)
NOW = 1_798_369_200
UNSAID = "Mulan.MULTi.1080p.BluRay.x264-GRP"
SAID = "Mulan.2020.MULTi.1080p.BluRay.x264-GRP"


def _result(title: str, seeders: int, tmdb_id: int | None = None) -> TrackerResult:
    """A conforming French release."""
    return TrackerResult(
        provider="c411",
        tracker_id=title,
        title=title,
        size=ByteSize(5_000_000_000 + seeders),
        seeders=seeders,
        leechers=0,
        resolution="1080p",
        info_hash=f"{seeders:040x}",
        download_url="https://tracker.test/torrent/1",
        language="MULTI",
        tracker_language="FRENCH",
        tmdb_id=tmdb_id,
    )


def _film(provider_id: str, title: str, year: int | None, original_title: str = "") -> object:
    """A TMDB search result."""
    return SimpleNamespace(provider_id=provider_id, title=title, original_title=original_title, year=year)


def _tmdb(*found: object, fail: Exception | None = None) -> tuple[MagicMock, MagicMock]:
    """A metadata registry over a TMDB client whose film search answers *found*, or raises *fail*."""
    client = MagicMock()
    client.search_movie.side_effect = fail
    client.search_movie.return_value = list(found)
    registry = MagicMock()
    registry.get.return_value = client
    return registry, client


OWN = _film("337401", "Mulan", 2020)
NAMESAKE = _film("10674", "Mulan", 1998)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a real acquire store on a temp acquire.db, closed afterwards."""
    s = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield s
    finally:
        s.close()


class _World:
    """The followed « Mulan » of 2020, its wanted row, and the service over fake trackers."""

    def __init__(self, store: ConcreteAcquireStore, results: list[TrackerResult], registry: MagicMock) -> None:
        """Follow the film and wire the service.

        Args:
            store: The acquire store.
            results: What the trackers answer.
            registry: The metadata registry.
        """
        self.store = store
        self.now = NOW
        self.fid = store.follow.add(
            FollowedSeries(
                media_ref=FILM, title="Mulan", original_title="Mulan", added_at=1, kind="movie", year=2020
            )  # fmt: skip
        )
        self.wid = store.wanted.add(
            WantedItem(media_ref=FILM, kind="movie", status="pending", enqueued_at=NOW - 3600, followed_id=self.fid)
        )
        trackers = MagicMock()
        self.trackers = trackers
        self.offer(results)
        trackers.transports.return_value = {"c411": MagicMock()}
        orchestrator = GrabOrchestrator(
            torrent_client=MagicMock(),
            tracker_registry=trackers,
            event_bus=EventBus(),
            ranking=RankingConfig(min_seeders=0),
            bandwidth=BandwidthConfig(),
            **build_orchestrator_resolvers(
                store, {}, other_film=ProviderOtherFilm(registry, clock=lambda: float(self.now))
            ),
        )
        config = SimpleNamespace(acquire=AcquireConfig(min_resolution="any"))
        self.orchestrator = orchestrator
        self.service = AcquisitionService(
            store=store, orchestrator=orchestrator, event_bus=EventBus(), config=config
        )  # type: ignore[arg-type]  # fmt: skip

    def offer(self, results: list[TrackerResult], *, errored: int = 0) -> None:
        """Set what the one tracker answers from now on, *errored* being 1 when it does not."""
        self.trackers.search_candidates.return_value = SearchOutcome(
            results=results, trackers_queried=1, trackers_errored=errored
        )

    def search(self) -> WantedItem:
        """Run the scheduled search and return the row it leaves."""
        with patch("personalscraper.acquire.service.time.time", return_value=self.now):
            self.service.run_search()
        return self.row()

    def search_again(self) -> WantedItem:
        """Run the scheduled search once the cadence allows another one."""
        self.now += 8 * 86_400
        return self.search()

    def grab(self) -> WantedItem:
        """Run the scheduled grab and return the row it leaves."""
        with patch("personalscraper.acquire.service.time.time", return_value=self.now):
            self.service.run()
        return self.row()

    def row(self) -> WantedItem:
        """Return the wanted row."""
        row = self.store.wanted.get(self.wid)
        assert row is not None
        return row

    def kept(self) -> list[str]:
        """Return the names of the releases the search kept, the best first."""
        return [one.title for one in self.store.candidates.list_for(self.wid)]


@pytest.mark.parametrize(
    ("name", "titles", "states"),
    [
        (SAID, ("Mulan",), True),
        (UNSAID, ("Mulan",), False),
        ("1917.MULTi.1080p.BluRay.x264-GRP", ("1917",), False),
        ("1917.2019.MULTi.1080p.BluRay.x264-GRP", ("1917",), True),
        ("1984.1984.MULTi.1080p.BluRay.x264-GRP", ("1984",), True),
        ("Blade.Runner.2049.MULTi.2160p.BluRay.x265-GRP", ("Blade Runner 2049", None), False),
    ],
)
def test_when_a_name_states_a_year(name: str, titles: tuple[str | None, ...], states: bool) -> None:
    """A year-like word of the film's own title is no year."""
    assert states_a_year(name, titles) is states


def test_a_release_that_states_the_year_goes_first(store: ConcreteAcquireStore) -> None:
    """It is preferred to a better-seeded one that does not, and TMDB is asked nothing."""
    registry, tmdb = _tmdb(OWN, NAMESAKE)
    world = _World(store, [_result(UNSAID, 900), _result(SAID, 10)], registry)

    assert world.search().status == "available"

    assert world.kept() == [SAID, UNSAID]
    tmdb.search_movie.assert_not_called()


def test_no_release_without_a_year_is_taken_for_a_title_two_films_bear(store: ConcreteAcquireStore) -> None:
    """The search keeps them for a person, says why, and goes on looking."""
    registry, _ = _tmdb(OWN, NAMESAKE)
    world = _World(store, [_result(UNSAID, 900)], registry)

    row = world.search()

    assert row.status == "pending"
    assert row.last_search_refusals is not None
    assert dict(row.last_search_refusals.causes) == {RefusalCause.YEAR: 1}
    assert world.kept() == [UNSAID]
    assert takes_a_pick(row)


@pytest.mark.parametrize("found", [(OWN,), (OWN, _film("1", "Mulan 2", 2004)), ()])
def test_one_film_of_the_title_leaves_no_doubt(store: ConcreteAcquireStore, found: tuple[object, ...]) -> None:
    """With no namesake in the catalogue, a name without a year is taken as before."""
    registry, _ = _tmdb(*found)
    assert _World(store, [_result(UNSAID, 900)], registry).search().status == "available"


def test_a_release_filed_under_the_films_own_id_leaves_no_doubt(store: ConcreteAcquireStore) -> None:
    """The tracker's TMDB id says which film it is, whatever the name leaves out."""
    registry, _ = _tmdb(OWN, NAMESAKE)
    assert _World(store, [_result(UNSAID, 900, tmdb_id=337401)], registry).search().status == "available"


def test_a_catalogue_that_does_not_answer_concludes_nothing(store: ConcreteAcquireStore) -> None:
    """An outage is not « no other film »: the row is searched again."""
    registry, _ = _tmdb(fail=ApiError(provider="tmdb", http_status=503, message="down"))
    row = _World(store, [_result(UNSAID, 900)], registry).search()
    assert (row.status, row.last_search_outcome) == ("pending", "search_api_error")


def test_a_grab_never_falls_back_on_a_release_without_a_year(store: ConcreteAcquireStore) -> None:
    """The scheduled grab walks the releases that state the year alone."""
    registry, _ = _tmdb(OWN, NAMESAKE)
    world = _World(store, [_result(UNSAID, 900), _result(SAID, 10)], registry)
    world.search()
    with patch("personalscraper.acquire.orchestrator.resolve_first_available") as walk:
        walk.side_effect = RuntimeError("stop here")
        with pytest.raises(RuntimeError):
            world.orchestrator.grab(world.row(), world.service._resolve_profile(world.row()))
    assert [pair[0].title for pair in walk.call_args.args[0]] == [SAID]


def test_a_person_can_pick_one_the_engine_leaves(store: ConcreteAcquireStore) -> None:
    """The list offers it, saying its name states no year, and the pick is taken from the waiting row."""
    registry, _ = _tmdb(OWN, NAMESAKE)
    world = _World(store, [_result(UNSAID, 900)], registry)
    attempts = world.search().attempts
    (offer,) = ReleaseReads(store, owner=MagicMock())._offers_of_row(world.row())
    assert offer.year_unsaid
    handle = release_handle(
        world.wid, provider="c411", title=UNSAID, info_hash=f"{900:040x}", size_bytes=5_000_000_900
    )  # fmt: skip

    with (
        patch(
            "personalscraper.acquire.orchestrator.resolve_first_available", side_effect=RuntimeError("no add")
        ) as walk,
        patch("personalscraper.acquire.service.time.time", return_value=NOW),
        contextlib.suppress(RuntimeError),
    ):
        world.service.run(followed_id=world.fid, release=UNSAID, wanted_id=world.wid, release_id=handle)

    assert [pair[0].title for pair in walk.call_args.args[0]] == [UNSAID]
    assert world.row().attempts == attempts, "a grab counts as no search"


def _outage(world: _World, tmdb: MagicMock) -> None:
    """The tracker does not answer."""
    world.offer([], errored=1)


def _dead_swarm(world: _World, tmdb: MagicMock) -> None:
    """The release is still listed, and nobody seeds it."""
    world.orchestrator._ranking = RankingConfig(min_seeders=1)
    world.offer([_result(UNSAID, 0)])


def _tmdb_silent(world: _World, tmdb: MagicMock) -> None:
    """TMDB does not say whether another film bears the title."""
    tmdb.search_movie.side_effect = ApiError(provider="tmdb", http_status=503, message="down")


@pytest.mark.parametrize(
    ("meets", "outcome"),
    [(_outage, "trackers_unavailable"), (_dead_swarm, "no_seeders"), (_tmdb_silent, "search_api_error")],
)
def test_a_search_that_does_not_conclude_keeps_the_pick(
    store: ConcreteAcquireStore, meets: Callable[[_World, MagicMock], None], outcome: str
) -> None:
    """The releases stay listed, so a pick of one stays possible, for the reason the last conclusion gave."""
    registry, tmdb = _tmdb(OWN, NAMESAKE)
    world = _World(store, [_result(UNSAID, 900)], registry)
    world.search()
    meets(world, tmdb)

    for _ in range(2):
        row = world.search_again()

        assert (row.status, row.last_search_outcome, row.last_search_found) == ("pending", outcome, None)
        assert world.kept() == [UNSAID]
        assert takes_a_pick(row)
        assert row.last_search_refusals is not None
        assert row.last_search_refusals.causes[RefusalCause.YEAR] == 1
        assert (RefusalCause.SEEDERS in row.last_search_refusals.causes) is (outcome == "no_seeders")


def test_the_next_search_that_concludes_says_its_own_verdict(store: ConcreteAcquireStore) -> None:
    """The doubt lasts as long as the releases kept: a search that finds none ends both."""
    registry, tmdb = _tmdb(OWN, NAMESAKE)
    world = _World(store, [_result(UNSAID, 900)], registry)
    world.search()
    _outage(world, tmdb)
    world.search_again()
    world.offer([])

    row = world.search_again()

    assert (row.last_search_outcome, world.kept(), takes_a_pick(row)) == ("no_candidates", [], False)


def test_other_audio_accepted_ends_the_pick_with_its_releases(store: ConcreteAcquireStore) -> None:
    """They were kept under the audio accepted before: the next search says what the new one lets through."""
    registry, _ = _tmdb(OWN, NAMESAKE)
    world = _World(store, [_result(UNSAID, 900)], registry)
    world.search()

    assert store.follow.set_subtitles_accepted(world.fid, True)
    assert store.follow.search_refused_again(world.fid) == [world.row().id]

    assert (world.kept(), takes_a_pick(world.row())) == ([], False)


def test_a_grab_that_meets_the_doubt_keeps_the_releases_for_a_pick(store: ConcreteAcquireStore) -> None:
    """The release that stated the year is gone at the grab: what is left is a person's to choose, and it says why."""
    registry, _ = _tmdb(OWN, NAMESAKE)
    world = _World(store, [_result(SAID, 10), _result(UNSAID, 900)], registry)
    assert world.search().status == "available"
    world.offer([_result(UNSAID, 900)])

    row = world.grab()

    assert (row.status, row.last_search_outcome, row.last_search_found) == ("pending", "all_filtered", 0)
    assert row.last_search_refusals is not None
    assert dict(row.last_search_refusals.causes) == {RefusalCause.YEAR: 1}
    assert world.kept() == [UNSAID]
    assert takes_a_pick(row)


def test_a_grab_that_finds_nothing_left_offers_nothing(store: ConcreteAcquireStore) -> None:
    """Nothing on the trackers any more: the list empties, and the verdict says the trackers returned none."""
    registry, _ = _tmdb(OWN)
    world = _World(store, [_result(UNSAID, 900)], registry)
    assert world.search().status == "available"
    world.offer([])

    row = world.grab()

    assert (row.status, row.last_search_outcome) == ("pending", "no_candidates")
    assert row.last_search_refusals is not None and row.last_search_refusals.raw == 0
    assert (world.kept(), takes_a_pick(row)) == ([], False)


class TestProviderOtherFilm:
    """The catalogue read: exact titles, another id, few requests."""

    def test_the_original_title_counts(self) -> None:
        """A namesake of the original title is one: releases are named in it."""
        registry, _ = _tmdb(_film("2", "Autre chose", 1990, original_title="The Gift"))  # french-ok: a French title
        assert ProviderOtherFilm(registry)(MediaRef(tmdb_id=1), ("Le Cadeau", "The Gift"), 2015) is True

    def test_with_no_tmdb_id_another_year_is_another_film(self) -> None:
        """The film's own entry is told by its year when no id tells it."""
        ref = MediaRef(imdb_id="tt9900153")
        assert ProviderOtherFilm(_tmdb(OWN)[0])(ref, ("Mulan",), 2020) is False
        assert ProviderOtherFilm(_tmdb(OWN, NAMESAKE)[0])(ref, ("Mulan",), 2020) is True

    def test_a_title_is_searched_once_a_day(self) -> None:
        """The answer is kept, a failure for a shorter while."""
        now = [0.0]
        registry, tmdb = _tmdb(OWN)
        ask = ProviderOtherFilm(registry, clock=lambda: now[0])
        for _ in range(3):
            ask(FILM, ("Mulan", "Mulan"), 2020)
        assert tmdb.search_movie.call_count == 1
        now[0] = CACHE_SECONDS + 1
        ask(FILM, ("Mulan",), 2020)
        assert tmdb.search_movie.call_count == 2

        registry, tmdb = _tmdb(fail=ApiError(provider="tmdb", http_status=503, message="down"))
        ask = ProviderOtherFilm(registry, clock=lambda: now[0])
        assert ask(FILM, ("Mulan",), 2020) is None
        assert ask(FILM, ("Mulan",), 2020) is None
        assert tmdb.search_movie.call_count == 1
        now[0] += FAILURE_SECONDS + 1
        ask(FILM, ("Mulan",), 2020)
        assert tmdb.search_movie.call_count == 2
