"""An episode or a season's pack too light for its episodes' lengths: kept for a person, never taken alone.

What each must get was written from outside the code. The real sizes are those of the lightest kinds of episodes a
library of 10 919 holds: a sketch of two minutes in 13 MB, a cartoon of seven in 42 MB, one of ten in 67 MB. The fakes
are samples: an episode of three quarters of an hour in 60 MB. The tests drive the real service, orchestrator and
store; the trackers, the torrent client and the providers are fakes.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.acquire._dedup import SearchOutcome
from personalscraper.acquire._factory import build_orchestrator_resolvers, build_search_service
from personalscraper.acquire._reswitch import reswitch_stalled
from personalscraper.acquire.context import AcquireContext
from personalscraper.acquire.domain import FollowedSeries, WantedItem, takes_a_pick
from personalscraper.acquire.episode_names import episodes_listed
from personalscraper.acquire.orchestrator import GrabOrchestrator
from personalscraper.acquire.refusals import RefusalCause
from personalscraper.acquire.service import AcquisitionService
from personalscraper.acquire.show_length import ProviderShowLength, SeasonLength
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._ranking import RankingConfig
from personalscraper.conf.models.acquire import AcquireConfig, BandwidthConfig
from personalscraper.core._contracts import ApiError
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.units import ByteSize
from tests._aired import seed_aired
from tests.acquire.test_other_film import NOW, _result
from tests.acquire.test_reswitch import _FakeClient, _positive_readings, _torrent  # noqa: F401 — an autouse fixture

SHOW = MediaRef(tvdb_id=5, tmdb_id=6)
EPISODE = "Quiet.Quay.S01E05.MULTi.1080p.WEB.H264-GRP"
PACK = "Quiet.Quay.S01.MULTi.1080p.WEB.H264-GRP"
DOWN = ApiError(provider="tvdb", http_status=503, message="down")
UNHELD = ApiError(provider="tvdb", http_status=404, message="no such record")


def _release(title: str, megabytes: int, resolution: str = "1080p", seeders: int = 90) -> TrackerResult:
    """A conforming French release of a size."""
    return replace(_result(title, seeders), size=ByteSize(megabytes * 1_000_000), resolution=resolution)


def _listed(minutes: int | None, count: int = 10, air_date: str = "2020-01-01") -> list[SimpleNamespace]:
    """A season's episodes at a provider, each of a length."""
    return [
        SimpleNamespace(episode_number=number, runtime_minutes=minutes, air_date=air_date)
        for number in range(1, count + 1)
    ]


def _provider(episodes: list[SimpleNamespace] | Exception, own: int | Exception | None = None) -> MagicMock:
    """A registry over one provider client: a season's *episodes*, and the show's *own* minutes an episode."""
    client = MagicMock()
    client.get_episodes.side_effect = episodes if isinstance(episodes, Exception) else lambda *_: episodes
    client.get_tv.side_effect = own if isinstance(own, Exception) else lambda *_: SimpleNamespace(runtime_minutes=own)
    registry = MagicMock()
    registry.get.return_value = client
    return registry


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a real acquire store on a temp acquire.db, closed afterwards."""
    s = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield s
    finally:
        s.close()


def _wanted(
    store: ConcreteAcquireStore,
    results: list[TrackerResult],
    registry: MagicMock,
    episode: int | None = 5,
    **catalogue: Any,
) -> tuple[AcquisitionService, int]:
    """Follow the show and want its episode, or its season for ``None``, over what the trackers offer."""
    fid = store.follow.add(FollowedSeries(media_ref=SHOW, title="Quiet Quay", added_at=1, kind="show"))
    wid = store.wanted.add(
        WantedItem(
            media_ref=SHOW,
            kind="season" if episode is None else "episode",
            season=1,
            episode=episode,
            status="pending",
            enqueued_at=NOW - 3600,
            followed_id=fid,
        )
    )
    trackers = MagicMock()
    trackers.search_candidates.return_value = SearchOutcome(results=results, trackers_queried=1, trackers_errored=0)
    trackers.transports.return_value = {"c411": MagicMock()}
    orchestrator = GrabOrchestrator(
        torrent_client=MagicMock(),
        tracker_registry=trackers,
        event_bus=EventBus(),
        ranking=RankingConfig(min_seeders=0),
        bandwidth=BandwidthConfig(),
        **build_orchestrator_resolvers(store, {}, show_length=ProviderShowLength(registry), **catalogue),
    )
    service = AcquisitionService(
        store=store,
        orchestrator=orchestrator,
        event_bus=EventBus(),
        config=SimpleNamespace(acquire=AcquireConfig(min_resolution="any")),  # type: ignore[arg-type]
    )
    return service, wid


def _searched(
    store: ConcreteAcquireStore, service: AcquisitionService, wid: int, now: int = NOW
) -> tuple[WantedItem, list[str]]:
    """Run the scheduled search, and return the row it leaves and the releases it keeps, the best first."""
    with patch("personalscraper.acquire.service.time.time", return_value=now):
        service.run_search()
    row = store.wanted.get(wid)
    assert row is not None
    return row, [one.title for one in store.candidates.list_for(wid)]


def _search(
    store: ConcreteAcquireStore, results: list[TrackerResult], registry: MagicMock, episode: int | None = 5
) -> tuple[WantedItem, list[str]]:
    """Want the episode, or its season for ``None``, and search it."""
    return _searched(store, *_wanted(store, results, registry, episode))


@pytest.mark.parametrize(
    ("title", "megabytes", "resolution", "minutes", "taken"),
    [
        # Samples and fakes: three quarters of an hour in 60 MB, in 200 MB of H.264, an hour of 2160p in 400 MB.
        (EPISODE, 60, "1080p", 45, False),
        (EPISODE, 200, "1080p", 45, False),
        ("Quiet.Quay.S01E05.MULTi.2160p.WEB.x265-GRP", 400, "2160p", 60, False),
        ("Quiet.Quay.S01E05.MULTi.720p.WEB.x264-GRP", 30, "720p", 22, False),
        # Two episodes in one release weigh two.
        ("Quiet.Quay.S01E05E06.MULTi.1080p.WEB.H264-GRP", 350, "1080p", 45, False),
        ("Quiet.Quay.S01E05E06.MULTi.1080p.WEB.H264-GRP", 550, "1080p", 45, True),
        # Real ones: a sketch, two cartoons, an anime, a light hour, and an ordinary one.
        ("Quiet.Quay.S01E05.FRENCH.1080p.WEB.x265-GRP", 15, "1080p", 3, True),
        ("Quiet.Quay.S01E05.FRENCH.720p.WEB.x264-GRP", 42, "720p", 7, True),
        ("Quiet.Quay.S01E05.FRENCH.1080p.WEB.x264-GRP", 68, "1080p", 11, True),
        ("Quiet.Quay.S01E05.VOSTFR.MULTi.1080p.WEB.x265-GRP", 180, "1080p", 24, True),
        ("Quiet.Quay.S01E05.MULTi.1080p.WEB.x265-GRP", 400, "1080p", 60, True),
        (EPISODE, 1_500, "1080p", 45, True),
    ],
)
def test_an_episode_alone_is_judged_by_its_length(
    store: ConcreteAcquireStore, title: str, megabytes: int, resolution: str, minutes: int, taken: bool
) -> None:
    """Too light, it waits for a person with its cause; any real size is taken as before."""
    row, kept = _search(store, [_release(title, megabytes, resolution)], _provider(_listed(minutes)))

    assert row.status == ("available" if taken else "pending")
    assert kept == [title]
    if not taken:
        assert takes_a_pick(row)
        assert row.last_search_outcome == "all_filtered"
        assert row.last_search_refusals is not None
        assert dict(row.last_search_refusals.causes) == {RefusalCause.UNDERSIZED: 1}


@pytest.mark.parametrize(
    ("title", "megabytes", "minutes", "taken"),
    [
        # Ten episodes of three quarters of an hour in the weight of two; in that of ten.
        (PACK, 600, 45, False),
        (PACK, 2_000, 45, False),
        (PACK, 5_000, 45, True),
        # Ten sketches, ten cartoons, ten episodes of an anime.
        ("Quiet.Quay.S01.FRENCH.1080p.WEB.x265-GRP", 140, 3, True),
        ("Quiet.Quay.S01.FRENCH.1080p.WEB.x264-GRP", 680, 11, True),
        ("Quiet.Quay.S01.MULTi.1080p.WEB.x265-GRP", 1_800, 24, True),
    ],
)
def test_a_seasons_pack_is_judged_by_all_its_episodes(
    store: ConcreteAcquireStore, title: str, megabytes: int, minutes: int, taken: bool
) -> None:
    """A pack weighs its ten episodes, those still to come left out."""
    coming = [SimpleNamespace(episode_number=11, runtime_minutes=5_000, air_date="2999-01-01")]
    row, kept = _search(store, [_release(title, megabytes)], _provider([*_listed(minutes), *coming]), episode=None)

    assert (row.status, kept) == ("available" if taken else "pending", [title])


def test_the_light_one_is_left_and_the_lightest_whole_one_taken(store: ConcreteAcquireStore) -> None:
    """The rule that takes the lightest would put the sample first: the next one is taken."""
    whole = _release("Quiet.Quay.S01E05.MULTi.1080p.WEB.H264-WHOLE", 900, seeders=5)
    heavy = _release("Quiet.Quay.S01E05.MULTi.1080p.WEB.H264-HEAVY", 2_500, seeders=70)

    row, kept = _search(store, [heavy, _release(EPISODE, 60), whole], _provider(_listed(45)))

    assert (row.status, kept) == ("available", [whole.title, heavy.title])
    assert row.last_search_refusals is not None
    assert dict(row.last_search_refusals.causes) == {RefusalCause.TOO_SMALL: 1}


@pytest.mark.parametrize(
    ("episodes", "own", "status", "outcome"),
    [
        # The show's own figure stands for an episode that has none, or that is not listed.
        (_listed(None), 45, "pending", "all_filtered"),
        ([], 45, "pending", "all_filtered"),
        (UNHELD, 45, "pending", "all_filtered"),
        # The provider gives no length, or holds no such show: an answer, which judges nothing.
        (_listed(None), None, "available", "available"),
        (_listed(0), 0, "available", "available"),
        (UNHELD, UNHELD, "available", "available"),
        # It could not be read: nothing is concluded, and the row is searched again.
        (DOWN, 45, "pending", "search_api_error"),
        (_listed(None), DOWN, "pending", "search_api_error"),
    ],
)
def test_what_an_unknown_length_does(
    store: ConcreteAcquireStore,
    episodes: list[SimpleNamespace] | Exception,
    own: int | Exception | None,
    status: str,
    outcome: str,
) -> None:
    """A show whose provider gives no length is never held up; an outage is no answer."""
    row, _ = _search(store, [_release(EPISODE, 60)], _provider(episodes, own))

    assert (row.status, row.last_search_outcome) == (status, outcome)


@pytest.mark.parametrize(("title", "megabytes", "episode"), [(EPISODE, 1_100, 5), (PACK, 60_000, None)])
def test_an_ordinary_size_asks_the_provider_nothing(
    store: ConcreteAcquireStore, title: str, megabytes: int, episode: int | None
) -> None:
    """The catalogue is read for a doubt alone."""
    registry = _provider(_listed(45))

    row, _ = _search(store, [_release(title, megabytes)], registry, episode)

    assert row.status == "available"
    registry.get.assert_not_called()


def test_a_pack_is_doubted_by_the_number_of_episodes_out(store: ConcreteAcquireStore) -> None:
    """Eight gigabytes are ordinary for ten episodes, the catalogue the follow holds saying they are ten."""
    registry = _provider(_listed(45))
    service, wid = _wanted(store, [_release(PACK, 8_000)], registry, None)
    row = store.wanted.get(wid)
    assert row is not None
    seed_aired(store, row.followed_id, [(1, n, f"Ep{n}", "2020-01-01") for n in range(1, 11)], now=1)

    assert _searched(store, service, wid)[0].status == "available"
    registry.get.assert_not_called()


@pytest.mark.parametrize(
    ("name", "episodes", "spelled"),
    [
        (EPISODE, (5,), (5,)),
        ("Quiet.Quay.S01E05E06.1080p", (5, 6), (5, 6)),
        ("Quiet.Quay.S01E05.E06.1080p", (5, 6), (5, 6)),
        ("Quiet.Quay.S01E05-E08.1080p", (5, 6, 7, 8), (5, 6, 7, 8)),
        ("Quiet.Quay.S01E05-08.1080p", (5, 6, 7, 8), (5,)),
        # A title or a picture that begins with a number is no episode.
        ("Quiet.Quay.S01E05.6.Feet.1080p", (5,), (5,)),
        ("Quiet.Quay.S01E05-1080p", (5,), (5,)),
        ("Quiet.Quay.S01E05-720p", (5,), (5,)),
        ("Quiet.Quay.S01E05-03.1080p", (5,), (5,)),
        # A number without its « E » ends the list of the caller that does not take it.
        ("Quiet.Quay.S01E05E06-07.1080p", (5, 6, 7), (5, 6)),
        ("Quiet.Quay.S01E05-06-E07.1080p", (5, 6, 7), (5,)),
        (PACK, (), ()),
    ],
)
def test_the_episodes_a_name_lists(name: str, episodes: tuple[int, ...], spelled: tuple[int, ...]) -> None:
    """One by one or as a range; a number written without its ``E`` for the caller that takes it alone."""
    assert episodes_listed(name, bare_numbers=True) == episodes
    assert episodes_listed(name, bare_numbers=False) == spelled


def test_the_shows_own_provider_is_asked_once_a_day() -> None:
    """TVDB in its numbering, TMDB for a show it alone knows, none for a show neither does."""
    registry = _provider(_listed(45))
    now = [0.0]
    length = ProviderShowLength(registry, clock=lambda: now[0])

    assert length(SHOW, 1) == length(SHOW, 1)
    assert [call.args for call in registry.get.call_args_list] == [("tvdb",)]
    registry.get.return_value.get_episodes.assert_called_once_with(5, 1)
    registry.get.return_value.get_tv.assert_not_called()
    length(MediaRef(tmdb_id=6), 1)
    assert registry.get.call_args.args == ("tmdb",)
    assert length(MediaRef(imdb_id="tt1"), 1) == SeasonLength()
    now[0] = 90_000.0
    length(SHOW, 1)
    assert registry.get.call_count == 3


def test_a_season_with_no_date_is_whole() -> None:
    """A provider that dates no episode still says how many there are."""
    length = ProviderShowLength(_provider(_listed(20, count=4, air_date="")))(SHOW, 1)

    assert length is not None
    assert length.minutes_of(()) == 80


def test_a_light_release_is_not_said_to_be_a_namesakes_too(store: ConcreteAcquireStore) -> None:
    """Kept for its size, its show is not asked for: one cause, one sentence."""
    title = "Quiet Quay (2005)"
    namesakes = MagicMock(return_value=(1963,))
    service, wid = _wanted(store, [_release(EPISODE, 60)], _provider(_listed(45)), namesake_shows=namesakes)
    service._orchestrator._title_resolver = lambda _item: title  # type: ignore[attr-defined]

    row, _ = _searched(store, service, wid)

    assert row.last_search_refusals is not None
    assert dict(row.last_search_refusals.causes) == {RefusalCause.UNDERSIZED: 1}


def test_the_search_pass_judges_by_the_length_the_context_reads(store: ConcreteAcquireStore) -> None:
    """The scheduled search is built apart from the grab: it must be handed the same reader."""
    read = MagicMock(return_value=SeasonLength(own=45))
    context = AcquireContext(tracker_registry=MagicMock(), store=store, show_length=read)
    fid = store.follow.add(FollowedSeries(media_ref=SHOW, title="Quiet Quay", added_at=1, kind="show"))
    config = SimpleNamespace(
        tracker=SimpleNamespace(providers={}), ranking=RankingConfig(), acquire=AcquireConfig(), torrent=MagicMock()
    )
    resolver = build_search_service(context, config, EventBus())._orchestrator._show_length_resolver  # type: ignore[arg-type,attr-defined]
    item = WantedItem(
        media_ref=SHOW, kind="season", season=2, episode=None, status="pending", enqueued_at=1, followed_id=fid
    )

    assert resolver(item) == SeasonLength(own=45)
    read.assert_called_once_with(SHOW, 2)


def test_a_download_that_never_starts_is_replaced_by_the_next_lightest(store: ConcreteAcquireStore) -> None:
    """The lightest is taken with one source; dead, the switch puts the lightest of the others in its place."""
    light, middle, heavy = (
        _release(f"Quiet.Quay.S01E05.MULTi.1080p.WEB.H264-{name}", megabytes, seeders=seeders)
        for name, megabytes, seeders in (("LIGHT", 700, 1), ("MIDDLE", 900, 2), ("HEAVY", 2_500, 80))
    )
    service, wid = _wanted(store, [heavy, middle, light], _provider(_listed(45)))
    kept = []
    for dead in (light, middle):
        row, names = _searched(store, service, wid)
        kept.append(names)
        assert row.status == "available"
        assert store.wanted.claim_for_grab(wid, NOW)
        store.wanted.mark_grabbed(wid, dead.info_hash)
        store.stall_watch.record_read_pass(NOW - 600)
        client = _FakeClient([_torrent(str(dead.info_hash), added_on_ts=NOW - 900)])
        assert reswitch_stalled(store, client, NOW, event_bus=EventBus(), scope=None).reswitched == 1
    kept.append(_searched(store, service, wid)[1])

    assert kept == [
        [light.title, middle.title, heavy.title],
        [middle.title, heavy.title],
        [heavy.title],
    ]
