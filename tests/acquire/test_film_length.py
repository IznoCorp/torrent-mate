"""A release alone for its film and too light for the film's length: kept for a person, never taken alone.

What each must get was written from outside the code: the lightest film of a real library weighs 1 300 kb/s in 1080p
and 1 172 in 720p; a fake of a two-hour film weighs a few hundred megabytes. The tests drive the real service,
orchestrator and store; the trackers, the torrent client and TMDB are fakes.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.acquire._factory import build_orchestrator_resolvers
from personalscraper.acquire.domain import release_handle, takes_a_pick
from personalscraper.acquire.film_length import ProviderFilmLength
from personalscraper.acquire.refusals import RefusalCause
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core._contracts import ApiError
from personalscraper.core.identity import MediaRef
from personalscraper.core.units import ByteSize
from tests.acquire.test_other_film import NOW, _result, _tmdb, _World

FAKE = "Mulan.2020.MULTi.1080p.WEB.H264-GRP"


def _release(title: str, megabytes: int, resolution: str = "1080p") -> TrackerResult:
    """A conforming French release of a size."""
    return replace(_result(title, 90), size=ByteSize(megabytes * 1_000_000), resolution=resolution)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a real acquire store on a temp acquire.db, closed afterwards."""
    s = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield s
    finally:
        s.close()


def _world(store: ConcreteAcquireStore, results: list[TrackerResult], minutes: int | None) -> tuple[_World, MagicMock]:
    """The followed film, *minutes* long at TMDB, and what the trackers offer of it."""
    registry, tmdb = _tmdb()
    tmdb.film_facts.return_value = SimpleNamespace(runtime_minutes=minutes)
    world = _World(store, results, registry)
    resolvers = build_orchestrator_resolvers(store, {}, film_length=ProviderFilmLength(registry))
    world.orchestrator._film_length_resolver = resolvers["film_length_resolver"]
    return world, tmdb


@pytest.mark.parametrize(
    ("title", "megabytes", "resolution", "minutes", "taken"),
    [
        # Fakes: two hours of 1080p in 400 MB, an hour and a half of H.264 in 450 MB, a 2160p film in 1 GB.
        (FAKE, 400, "1080p", 115, False),
        ("Mulan.2020.FRENCH.1080p.WEB-GRP", 350, "1080p", 95, False),
        (FAKE, 450, "1080p", 90, False),
        # The same whose name states no codec, which no real release of the library's trackers leaves out.
        ("Mulan.2020.FRENCH.1080p.WEB-GRP", 450, "1080p", 90, False),
        ("Mulan.2020.FRENCH.1080p.WEB-GRP", 600, "1080p", 90, False),
        ("Mulan.2020.MULTi.2160p.WEB.x265-GRP", 1_000, "2160p", 115, False),
        ("Mulan.2020.MULTi.720p.WEB.x264-GRP", 250, "720p", 115, False),
        # A short film, an old one of an hour, a light animation, AV1 and x265: all real sizes.
        (FAKE, 60, "1080p", 5, True),
        (FAKE, 400, "1080p", 28, True),
        ("Mulan.2020.MULTi.1080p.BluRay.x264-GRP", 700, "1080p", 62, True),
        ("Mulan.2020.MULTi.1080p.WEB.x265-GRP", 700, "1080p", 75, True),
        ("Mulan.2020.MULTi.1080p.WEB.AV1-GRP", 500, "1080p", 100, True),
        ("Mulan.2020.MULTi.720p.WEB.x265-GRP", 420, "720p", 95, True),
        # The lightest film of that library, its codec left out of the name; and one of an hour and a half in x265.
        ("Mulan.2020.FRENCH.1080p.WEB-GRP", 702, "1080p", 72, True),
        ("Mulan.2020.MULTi.1080p.WEB.x265-GRP", 600, "1080p", 90, True),
        # Nothing to judge by: no length at TMDB, or a length of zero, as it gives a film not out.
        (FAKE, 400, "1080p", None, True),
        (FAKE, 400, "1080p", 0, True),
    ],
)
def test_a_release_alone_is_judged_by_the_films_length(
    store: ConcreteAcquireStore, title: str, megabytes: int, resolution: str, minutes: int | None, taken: bool
) -> None:
    """Too light, it waits for a person with its cause; any real size is taken as before."""
    world, _ = _world(store, [_release(title, megabytes, resolution)], minutes)

    row = world.search()

    assert row.status == ("available" if taken else "pending")
    assert world.kept() == [title]
    if not taken:
        assert takes_a_pick(row)
        assert row.last_search_outcome == "all_filtered"
        assert row.last_search_refusals is not None
        assert dict(row.last_search_refusals.causes) == {RefusalCause.UNDERSIZED: 1}


def test_one_beside_a_whole_film_is_left_and_the_film_taken(store: ConcreteAcquireStore) -> None:
    """One other release alone compares nothing: the length sets the fake aside, and the other one is taken."""
    whole = replace(_release("Mulan.2020.MULTi.1080p.BluRay.x265-GRP", 900), seeders=1, info_hash="ab" * 20)
    world, _ = _world(store, [_release(FAKE, 450), whole], 115)

    row = world.search()

    assert row.status == "available"
    assert world.kept() == [whole.title]


def test_a_release_of_an_ordinary_size_asks_tmdb_nothing(store: ConcreteAcquireStore) -> None:
    """Most searches cost no request."""
    world, tmdb = _world(store, [_release(FAKE, 5_000)], 115)

    assert world.search().status == "available"

    tmdb.film_facts.assert_not_called()


def test_a_length_that_cannot_be_read_concludes_nothing(store: ConcreteAcquireStore) -> None:
    """An outage is not « a film of no length »: the row is searched again."""
    world, tmdb = _world(store, [_release(FAKE, 400)], 115)
    tmdb.film_facts.side_effect = ApiError(provider="tmdb", http_status=503, message="down")

    row = world.search()

    assert (row.status, row.last_search_outcome) == ("pending", "search_api_error")


def test_a_person_can_pick_it_all_the_same(store: ConcreteAcquireStore) -> None:
    """The list offers it, and the pick is taken without a second judgement."""
    world, _ = _world(store, [_release(FAKE, 400)], 115)
    world.search()
    handle = release_handle(world.wid, provider="c411", title=FAKE, info_hash=f"{90:040x}", size_bytes=400_000_000)

    with (
        patch(
            "personalscraper.acquire.orchestrator.resolve_first_available", side_effect=RuntimeError("no add")
        ) as walk,
        patch("personalscraper.acquire.service.time.time", return_value=NOW),
        contextlib.suppress(RuntimeError),
    ):
        world.service.run(followed_id=world.fid, release=FAKE, wanted_id=world.wid, release_id=handle)

    assert [pair[0].title for pair in walk.call_args.args[0]] == [FAKE]


def test_a_length_is_read_once_a_day() -> None:
    """The scheduled searches of a day ask it once; a film with no TMDB id asks nothing."""
    registry, tmdb = _tmdb()
    tmdb.film_facts.return_value = SimpleNamespace(runtime_minutes=115)
    now = [0.0]
    length = ProviderFilmLength(registry, clock=lambda: now[0])

    assert [length(MediaRef(tmdb_id=1)), length(MediaRef(tmdb_id=1)), length(MediaRef(imdb_id="tt1"))] == [115, 115, 0]
    assert tmdb.film_facts.call_count == 1
    now[0] = 90_000.0
    length(MediaRef(tmdb_id=1))
    assert tmdb.film_facts.call_count == 2
