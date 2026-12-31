"""Asking to follow a show that is over and held whole: refused and said, never added to vanish (2026-12-29)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest

from personalscraper.acquire.domain import AiredEpisode, SeriesCatalog
from personalscraper.app.acquisition.model import AcquisitionKey
from personalscraper.app.errors import AppConflict, RefusalCode
from personalscraper.core.identity import MediaRef
from tests._aired import seed_aired, seed_status
from tests.unit.app.acquisition.follow_world import ALICE, BOB, SEER, FollowWorld, actor

SHOW = AcquisitionKey.parse("tvdb:81189")


@pytest.fixture
def world(tmp_path: Path) -> Iterator[FollowWorld]:
    """A world whose library holds a show whole, which its provider announces ended.

    Args:
        tmp_path: The test's directory.

    Yields:
        The world.
    """
    built = FollowWorld(tmp_path)
    built.ownership.pairs = {(1, 1), (1, 2)}
    built.read_show = lambda ref, title, today: _catalog(ref)
    try:
        yield built
    finally:
        built.close()


def _catalog(
    ref: MediaRef,
    *,
    status: str | None = "Ended",
    episodes: tuple[int, ...] = (1, 2),
    undated: tuple[int, ...] = (),
    unread: tuple[int, ...] = (),
) -> SeriesCatalog:
    """What the provider answers.

    Args:
        ref: The show.
        status: Its production status.
        episodes: The aired episodes of its season 1.
        undated: The seasons listed without a date.
        unread: The seasons that could not be read.

    Returns:
        The catalogue.
    """
    aired = [AiredEpisode(ref, 1, one, date(2020, 1, one), "") for one in episodes]
    return SeriesCatalog(None, ref, status, aired, unread, undated)


def _ask(world: FollowWorld) -> None:
    """Alice follows the show.

    Args:
        world: The world.
    """
    world.follows.create(actor(ALICE), SHOW, title="Breaking Bad", kind="show", year=2008)


def test_an_ended_show_held_whole_is_refused_and_nothing_is_written(world: FollowWorld) -> None:
    """The person is told why; no follow is made, that the next pass would take away without a word."""
    with pytest.raises(AppConflict) as refused:
        _ask(world)

    assert refused.value.code is RefusalCode.FOLLOW_COMPLETE
    assert world.store.follow.list_all() == []


@pytest.mark.parametrize(
    "facts",
    [{"status": "Continuing"}, {"status": None}, {"episodes": (1, 2, 3)}, {"undated": (2,)}, {"unread": (2,)}],
    ids=["running", "status unknown", "an episode missing", "a season to come", "a season unread"],
)
def test_a_show_with_something_to_wait_for_is_followed(world: FollowWorld, facts: dict[str, object]) -> None:
    """Only a show announced ended and held whole has nothing to follow."""
    world.read_show = lambda ref, title, today: _catalog(ref, **facts)  # type: ignore[arg-type]

    _ask(world)

    assert len(world.store.follow.list_active()) == 1


def test_a_provider_that_fails_refuses_nothing(world: FollowWorld) -> None:
    """The follow is made whatever the provider answers."""

    def fails(ref: MediaRef, title: str, today: date) -> SeriesCatalog | None:
        raise RuntimeError("down")

    world.read_show = fails

    _ask(world)

    assert len(world.store.follow.list_active()) == 1


def test_a_show_the_library_does_not_hold_asks_no_provider(world: FollowWorld) -> None:
    """The ordinary add costs no reading of the provider."""
    world.ownership.pairs = set()
    asked: list[str] = []
    world.read_show = lambda ref, title, today: asked.append(title)

    _ask(world)

    assert asked == []


def test_an_account_joins_a_standing_follow_whatever_the_show(world: FollowWorld) -> None:
    """A follow still waiting for its Plex check takes a second requester, as a film's."""
    row = world.legacy_follow(SHOW.ref(), title="Breaking Bad")

    world.follows.create(actor(BOB), SHOW, title="Breaking Bad", kind="show", year=2008)

    assert "account-bob" in world.requesters(row)


def test_a_card_never_says_ended_of_a_show_with_a_season_to_come(world: FollowWorld) -> None:
    """The status word reads the undated season the provider lists, and no old undated episode."""
    row = world.legacy_follow(SHOW.ref())
    seed_status(world.store, row, "Ended")

    def status(undated: tuple[int, ...]) -> str:
        seed_aired(
            world.store, row, [(1, 1, None, "2020-01-01"), (1, 2, None, "2020-01-02")], now=1, undated_seasons=undated
        )
        (view,) = world.follows.read_follows(actor(ALICE, role=SEER))
        return view.status

    assert status((2,)) == "up_to_date"
    assert status((0, 1)) == "ended"
