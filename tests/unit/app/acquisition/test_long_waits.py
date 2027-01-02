"""A show nothing has come of for two years is PROPOSED to leave the follows, to each of its followers (2027-01-02).

Through the real :class:`FollowService` on a real acquire store: what a person followed, kept or left is written by its
acts alone, the aired catalogue by its own writer. Every « not proposed » case differs by ONE fact from the show that
is. All titles are invented.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.acquisition.long_waits import PROPOSED_AFTER, LongWaits
from personalscraper.app.acquisition.model import AcquisitionKey
from personalscraper.app.errors import AppBadRequest, AppForbidden, AppNotFound
from tests._aired import seed_aired, seed_status
from tests.unit.app.acquisition.follow_world import ALICE, BOB, CAROL, OWNER, TODAY, FollowWorld, actor

SHOW = AcquisitionKey.parse("tvdb:990072")
FILM = AcquisitionKey.parse("tmdb:990813")
LAST = TODAY - timedelta(days=1000)


def _epoch(day: date) -> int:
    """Noon of a day, epoch seconds."""
    return int(datetime(day.year, day.month, day.day, 12).timestamp())


class _Scene:
    """A show whose last episode is a thousand days old, followed by Alice ever since."""

    def __init__(self, world: FollowWorld) -> None:
        """Follow the show.

        Args:
            world: The stores and the service.
        """
        self.world = world
        self.episodes = [(1, 1, "One", LAST.isoformat()), (1, 2, "Two", LAST.isoformat())]
        self.status = "Continuing"
        self.undated: tuple[int, ...] = ()
        self.read_on = TODAY
        self.follow(ALICE, LAST)
        rows = world.store.follow.find_all_by_ref(SHOW.ref(), kind="show")
        assert rows[0].id is not None
        self.id = rows[0].id

    def follow(self, account: AccountId, day: date) -> None:
        """Follow the show for an account, on a day."""
        before, self.world.clock = self.world.clock, float(_epoch(day))
        self.world.follows.create(actor(account), SHOW, title="Nebula", kind="show", year=2019)
        self.world.clock = before

    def proposed(self, account: AccountId = ALICE) -> list[date]:
        """The last air dates of what an account is asked about, once its catalogue is read."""
        seed_status(self.world.store, self.id, self.status)
        seed_aired(self.world.store, self.id, self.episodes, now=_epoch(self.read_on), undated_seasons=self.undated)
        reads = LongWaits(self.world.open_store, owner=lambda: OWNER, clock=lambda: _epoch(TODAY), today=lambda: TODAY)
        return [one.last_aired for one in reads.of(account)]


@pytest.fixture
def scene(tmp_path: Path) -> Iterator[_Scene]:
    """The show nothing has come of."""
    world = FollowWorld(tmp_path)
    try:
        yield _Scene(world)
    finally:
        world.close()


def test_a_show_silent_for_two_years_is_proposed_and_still_followed(scene: _Scene) -> None:
    """It is asked about; nothing leaves by itself."""
    assert scene.proposed() == [LAST]
    assert scene.world.row(scene.id).removed_at is None


def test_two_years_is_the_line(scene: _Scene) -> None:
    """One day short of it, nothing is asked."""
    line = TODAY - PROPOSED_AFTER
    scene.episodes = [(1, 1, "One", line.isoformat())]
    assert scene.proposed() == [line]
    scene.episodes = [(1, 1, "One", (line + timedelta(days=1)).isoformat())]
    assert scene.proposed() == []


@pytest.mark.parametrize(
    "fact",
    ["a date ahead", "an undated season ahead", "ended", "no status", "an old reading", "an episode still asked"],
)
def test_what_is_announced_asked_or_unknown_proposes_nothing(scene: _Scene, fact: str) -> None:
    """Each alone keeps it from being asked about."""
    if fact == "a date ahead":
        scene.episodes.append((2, 1, "Three", (TODAY + timedelta(days=90)).isoformat()))
    elif fact == "an undated season ahead":
        scene.undated = (2,)
    elif fact == "ended":
        scene.status = "Ended"
    elif fact == "no status":
        scene.status = ""
    elif fact == "an old reading":
        scene.read_on = TODAY - timedelta(days=30)
    else:
        scene.world.episode(scene.id, 1, 2, "pending")
    assert scene.proposed() == []


def test_one_followed_lately_is_not_asked_about(scene: _Scene) -> None:
    """Somebody who follows it again waits for its next season: its own date counts, not another's."""
    scene.follow(BOB, TODAY - timedelta(days=10))
    assert scene.proposed(BOB) == []
    assert scene.proposed(ALICE) == [LAST]


def test_each_follower_answers_for_itself(scene: _Scene) -> None:
    """Kept by one, left by the other: neither speaks for both, and who does not follow it is asked nothing."""
    scene.follow(BOB, LAST)
    assert scene.proposed(ALICE) == scene.proposed(BOB) == [LAST]
    assert scene.proposed(CAROL) == []

    scene.world.follows.keep(actor(ALICE), SHOW)
    assert scene.proposed(ALICE) == []
    assert scene.proposed(BOB) == [LAST]

    scene.world.follows.remove(actor(BOB), SHOW)
    assert scene.proposed(BOB) == []
    assert scene.world.row(scene.id).removed_at is None


def test_kept_is_for_good_until_an_episode_airs(scene: _Scene) -> None:
    """The same silence asks nothing more; a later episode, itself two years old, asks again."""
    scene.proposed()
    scene.world.follows.keep(actor(ALICE), SHOW)
    assert scene.proposed() == []
    later = TODAY - PROPOSED_AFTER
    scene.episodes.append((2, 1, "Three", later.isoformat()))
    assert scene.proposed() == [later]


def test_only_a_follower_of_a_show_keeps_it(scene: _Scene) -> None:
    """Another account, a film and a show nobody follows are refused, and nothing is written."""
    scene.proposed()
    scene.world.follows.create(actor(ALICE), FILM, title="A film", kind="movie", year=2019)
    with pytest.raises((AppForbidden, AppNotFound)):
        scene.world.follows.keep(actor(CAROL), SHOW)
    with pytest.raises(AppBadRequest):
        scene.world.follows.keep(actor(ALICE), FILM)
    with pytest.raises(AppNotFound):
        scene.world.follows.keep(actor(ALICE), AcquisitionKey.parse("tvdb:1"))
    assert scene.proposed() == [LAST]
