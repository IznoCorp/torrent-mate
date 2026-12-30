"""A follow without a poster is read at once; its poster is asked apart, once, and its absence remembered."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

from personalscraper.acquire.events import AcquisitionChanged
from personalscraper.api._contracts import ApiError
from personalscraper.app.acquisition import follows as follows_module
from personalscraper.app.acquisition.follow_poster_asks import FOLLOW_POSTER
from personalscraper.app.acquisition.follows import FollowService
from personalscraper.app.acquisition.model import AcquisitionKey
from personalscraper.app.owed.model import DAY_S, HOUR_S
from personalscraper.app.owed.work import _FILED_WITHIN_S
from personalscraper.app.store.owed_repository import OwedRow
from personalscraper.core.identity import MediaRef
from tests.unit.app.acquisition.follow_world import CADENCE, DAVE, OWNER, SYSTEM, TODAY, FollowWorld, actor

_OTHER = AcquisitionKey.parse("tvdb:990012")
_POSTER = "https://img.test/poster.jpg"
_ID = 990011
_MEDIUM = f"tvshow:tvdb:{_ID}"


class _Tvdb:
    """A TVDB that answers when it is let to, and counts what it is asked."""

    def __init__(self) -> None:
        """It has no poster, and answers at once."""
        self.poster: str | None = None
        self.error: Exception | None = None
        self.answers = threading.Event()
        self.answers.set()
        self.asked = 0

    def get_series(self, _provider_id: int) -> object:
        """Answer a show's details.

        Returns:
            Them.
        """
        self.asked += 1
        self.answers.wait(20)
        if self.error is not None:
            raise self.error
        images = [SimpleNamespace(type="poster", url=self.poster)] if self.poster else []
        return SimpleNamespace(title="Invented Show", year=2030, overview=None, images=images)


@pytest.fixture
def tvdb() -> Iterator[_Tvdb]:
    """The provider; let to answer at the end, so that no ask outlives its test."""
    provider = _Tvdb()
    yield provider
    provider.answers.set()


@pytest.fixture
def world(tmp_path: Path) -> Iterator[FollowWorld]:
    """A world whose stores hold one follow with no poster."""
    built = FollowWorld(tmp_path)
    built.legacy_follow(MediaRef(tvdb_id=_ID), title="Invented Show")
    try:
        yield built
    finally:
        built.close()


@pytest.fixture
def follows(world: FollowWorld, tvdb: _Tvdb) -> Iterator[FollowService]:
    """The service over them and the provider."""
    service = FollowService(
        open_store=world.open_store,
        open_ownership=lambda: world.ownership,
        app_store=world.app_store,
        runs=world.runs,
        owner=lambda: OWNER,
        system=lambda: SYSTEM,
        bus=world.bus,
        clock=lambda: world.clock,
        today=lambda: TODAY,
        cadence=CADENCE,
        clients=lambda: nullcontext((object(), tvdb)),
    )
    yield service
    tvdb.answers.set()
    service.close()


def _until(true: Callable[[], object]) -> None:
    """Wait for what another thread does.

    Args:
        true: Whether it is done.
    """
    end = time.monotonic() + 10
    while not true():
        assert time.monotonic() < end, "it never came"
        time.sleep(0.005)


def _posters(follows: FollowService) -> list[str | None]:
    """The posters a read answers.

    Args:
        follows: The service.

    Returns:
        Them.
    """
    return [one.poster for one in follows.read_follows(actor(DAVE))]


def _remembered(world: FollowWorld) -> OwedRow | None:
    """What is remembered of the follow's poster.

    Args:
        world: The world.

    Returns:
        It, or ``None``.
    """
    return next((one for one in world.app_store.owed.rows([_MEDIUM]) if one.kind == FOLLOW_POSTER), None)


def test_a_provider_that_never_answers_does_not_slow_the_read(follows: FollowService, tvdb: _Tvdb) -> None:
    """The follow is there at once with what is known, however often it is read, and one ask is out."""
    tvdb.answers.clear()
    began = time.monotonic()
    assert [_posters(follows) for _ in range(3)] == [[None]] * 3
    assert time.monotonic() - began < 5
    _until(lambda: tvdb.asked)
    assert tvdb.asked == 1


def test_a_poster_that_comes_later_is_told_then_shown(world: FollowWorld, follows: FollowService, tvdb: _Tvdb) -> None:
    """The page hears ``AcquisitionChanged`` once the poster is stored, reads again and shows it."""
    told: list[AcquisitionChanged] = []
    read_when_told: list[list[str | None]] = []
    world.bus.subscribe(
        AcquisitionChanged, lambda event: (told.append(event), read_when_told.append(_posters(follows)))
    )
    tvdb.poster = _POSTER
    tvdb.answers.clear()
    assert _posters(follows) == [None]
    assert told == []

    tvdb.answers.set()
    _until(lambda: read_when_told)

    assert [event.media_ref for event in told] == [MediaRef(tvdb_id=_ID)]
    assert read_when_told == [[_POSTER]]
    assert tvdb.asked == 1
    assert _remembered(world) is None


@pytest.mark.parametrize(
    ("error", "cause", "waits"),
    [
        (None, "none_found", [7 * DAY_S, 7 * DAY_S]),
        (ApiError(provider="tvdb", http_status=404, message="not found"), "none_found", [7 * DAY_S, 7 * DAY_S]),
        (
            ApiError(provider="tvdb", http_status=503, message="down"),
            "failed",
            [HOUR_S, 3 * HOUR_S, 12 * HOUR_S, DAY_S, DAY_S],
        ),
        (OSError("no route"), "failed", [HOUR_S, 3 * HOUR_S]),
    ],
)
def test_no_poster_and_a_failure_are_remembered_with_their_next_try(
    world: FollowWorld, follows: FollowService, tvdb: _Tvdb, error: Exception | None, cause: str, waits: list[float]
) -> None:
    """No read asks again before that time, and the first one after it does."""
    tvdb.error = error
    for tries, wait in enumerate(waits, start=1):
        assert _posters(follows) == [None]
        _until(lambda tries=tries: (kept := _remembered(world)) and kept.attempts == tries)
        kept = _remembered(world)
        assert kept is not None
        assert (kept.cause, kept.next_try) == (cause, world.clock + wait)
        world.clock += wait - 1
        _until(lambda: not follows._posters._asking)
        assert _posters(follows) == [None]
        assert tvdb.asked == tries
        world.clock += 1


def test_the_poster_kept_is_the_one_the_scrape_will_file(world: FollowWorld, tvdb: _Tvdb) -> None:
    """The choice it is given names the poster, from the provider's client and details; a poster kept is not asked."""
    asked: list[tuple[object, str]] = []

    def choose(client: object, details: object, kind: str) -> str:
        """Choose another poster than the first."""
        asked.append((client, kind))
        return "https://img.test/own.jpg"

    tvdb.poster = _POSTER
    service = FollowService(
        open_store=world.open_store,
        open_ownership=lambda: world.ownership,
        app_store=world.app_store,
        runs=world.runs,
        owner=lambda: OWNER,
        system=lambda: SYSTEM,
        bus=world.bus,
        clock=lambda: world.clock,
        today=lambda: TODAY,
        cadence=CADENCE,
        clients=lambda: nullcontext((object(), tvdb)),
        poster_of=choose,
    )
    _posters(service)
    _until(lambda: _posters(service) == ["https://img.test/own.jpg"])
    assert [_posters(service) for _ in range(3)] == [["https://img.test/own.jpg"]] * 3
    service.close()

    assert (asked, tvdb.asked) == ([(tvdb, "show")], 1)


def test_no_wait_outlives_what_the_hourly_pass_keeps() -> None:
    """The pass drops a row of a medium the library does not hold this long after its last try: it is due by then."""
    assert _FILED_WITHIN_S >= 7 * DAY_S


def test_a_poster_the_store_refuses_is_not_asked_at_every_read(
    world: FollowWorld, follows: FollowService, tvdb: _Tvdb, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A locked store counts as a failure, with its wait."""
    tvdb.poster = _POSTER
    monkeypatch.setattr(follows._posters, "_open_store", lambda: (_ for _ in ()).throw(OSError("locked")))
    assert _posters(follows) == [None]
    _until(lambda: _remembered(world))
    _until(lambda: not follows._posters._asking)
    assert _posters(follows) == [None]
    assert tvdb.asked == 1


def test_the_creation_waits_for_its_poster_but_not_for_ever(
    follows: FollowService, tvdb: _Tvdb, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A person's tap shows the poster of a provider that answers, and is not held by one that does not."""
    monkeypatch.setattr(follows_module, "PERSON_WAIT_S", 0.2)
    tvdb.answers.clear()
    began = time.monotonic()
    created = follows.create(actor(DAVE), _OTHER, title="Another Show", kind="show", year=2008)
    assert created.poster is None
    assert time.monotonic() - began < 5


def test_the_creation_shows_the_poster_that_came_in_time(follows: FollowService, tvdb: _Tvdb) -> None:
    """The answer of the tap holds it."""
    tvdb.poster = _POSTER
    assert follows.create(actor(DAVE), _OTHER, title="Another Show", kind="show", year=2008).poster == _POSTER


def test_a_closed_service_asks_nothing(follows: FollowService, tvdb: _Tvdb) -> None:
    """The process stops: a read still answers."""
    follows.close()
    assert _posters(follows) == [None]
    assert tvdb.asked == 0
