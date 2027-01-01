"""« Prendre les épisodes »: a season's request that found no pack is turned into its episodes.

The operator, 2027-01-01: nothing leaves without this gesture. The episodes found and the others are each asked on
their own row; the season is never asked whole again by the engine; whoever may ask the season may do it.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.acquire.desired import source_criteria_from_json
from personalscraper.acquire.refusals import EpisodesAlone, RefusalCause, SearchRefusals
from personalscraper.app.errors import AppConflict, AppNotFound, RefusalCode
from personalscraper.app.supervisor.model import Lane
from tests.unit.app.acquisition.follow_world import ALICE, BOB, NOW, FollowWorld, actor
from tests.unit.app.acquisition.test_season_ask import SHOW, _followed

_ALONE = EpisodesAlone(found=(1, 2), missing=(3,), causes={RefusalCause.LANGUAGE: 1}, until=NOW + 100)
_REFUSALS = SearchRefusals(raw=4, causes={RefusalCause.LANGUAGE: 4}, accepted_audio=("VF",), alone=_ALONE)


@pytest.fixture
def world(tmp_path: Path) -> Iterator[FollowWorld]:
    """A world with an empty acquire store, the seeded roster and an empty queue."""
    built = FollowWorld(tmp_path)
    try:
        yield built
    finally:
        built.close()


def _searched(
    world: FollowWorld,
    *,
    status: str = "pending",
    outcome: str | None = "all_filtered",
    refusals: SearchRefusals | None = _REFUSALS,
) -> tuple[int, int]:
    """Alice's follow, season 1 aired 1-3, its season row searched and no pack taken."""
    row = _followed(world)
    world.aired(row, [(1, 1, "2020-01-01"), (1, 2, "2020-01-08"), (1, 3, "2020-01-15")])
    season = world.searched_row(row, 1, last_search_at=NOW - 60, status=status, outcome=outcome)
    if refusals is not None:
        world.store.wanted.record_search_outcome(season, outcome or "all_filtered", 0, refusals=refusals)
    return row, season


def _episodes(world: FollowWorld, follow_id: int) -> dict[int, tuple[str, str]]:
    """Each episode row of the follow: its status and who asked it."""
    return {
        one.episode: (one.status, one.trigger)
        for one in world.store.wanted.list_for_followed(follow_id, kind="episode")
        if one.episode is not None
    }


def test_the_seasons_request_becomes_its_episodes(world: FollowWorld) -> None:
    """Every missing episode asked by a person, the season closed and marked, the passes primed."""
    row, season = _searched(world)

    asked = world.seasons.take_episodes(actor(ALICE), SHOW, 1)

    assert (asked.absorbed_count, asked.reused, asked.queued) == (3, False, True)
    assert _episodes(world, row) == {n: ("pending", "manual") for n in (1, 2, 3)}
    written = world.store.wanted.get(season)
    assert written is not None and written.status == "fallback_episodes"
    assert source_criteria_from_json(written.criteria_json).by_episodes
    assert world.primes() == [row]


def test_the_search_is_of_that_season_alone(world: FollowWorld) -> None:
    """Another season still missing keeps its own turn: the pass asked holds the episodes' rows and no other."""
    row, _season = _searched(world)
    other = world.searched_row(row, 2, last_search_at=NOW - 60, status="pending", outcome="no_candidate")

    world.seasons.take_episodes(actor(ALICE), SHOW, 1)

    episodes = {one.id for one in world.store.wanted.list_for_followed(row, kind="episode")}
    [asked] = [request.job.wanted_ids for request in world.app_store.runs.queued(Lane.ACQUISITION)]
    assert set(asked) == episodes and other not in asked


def test_a_second_tap_asks_nothing_more(world: FollowWorld) -> None:
    """Double fire: the same episodes, said already asked."""
    row, _season = _searched(world)
    world.seasons.take_episodes(actor(ALICE), SHOW, 1)
    world.settle_all()

    again = world.seasons.take_episodes(actor(ALICE), SHOW, 1)

    assert (again.absorbed_count, again.reused, again.queued) == (3, True, False)
    assert len(_episodes(world, row)) == 3
    assert world.primes() == []


def test_a_search_pass_holding_the_row_does_not_stop_the_gesture(world: FollowWorld) -> None:
    """The conversion wins: the pass's verdict finds the season's row ended."""
    _row, season = _searched(world, status="searching")

    world.seasons.take_episodes(actor(ALICE), SHOW, 1)

    written = world.store.wanted.get(season)
    assert written is not None and written.status == "fallback_episodes"
    # A grab of the same pass can no longer reserve a torrent on it: nothing is added twice.
    assert not world.store.wanted.record_grab_intent(season, "b" * 40)


@pytest.mark.parametrize(("status", "outcome"), [("available", "available"), ("searching", "available")])
def test_a_pack_found_between_the_card_and_the_tap_is_refused(world: FollowWorld, status: str, outcome: str) -> None:
    """A pack arrived: the episodes are not taken on top of it."""
    row, _season = _searched(world, status=status, outcome=outcome)

    with pytest.raises(AppConflict) as refused:
        world.seasons.take_episodes(actor(ALICE), SHOW, 1)

    assert refused.value.code == RefusalCode.ACQUISITION_SEASON_PACK_FOUND
    assert _episodes(world, row) == {}


def test_a_pack_downloading_is_refused(world: FollowWorld) -> None:
    """A season's row holding a torrent."""
    row, season = _searched(world, status="searching")
    world.grabbed(season, "a" * 40)

    with pytest.raises(AppConflict) as refused:
        world.seasons.take_episodes(actor(ALICE), SHOW, 1)

    assert refused.value.code == RefusalCode.ACQUISITION_SEASON_PACK_FOUND
    assert _episodes(world, row) == {}


def test_a_search_that_offered_nothing_is_refused(world: FollowWorld) -> None:
    """No episode read: nothing to take, said."""
    _searched(world, refusals=None)

    with pytest.raises(AppConflict) as refused:
        world.seasons.take_episodes(actor(ALICE), SHOW, 1)

    assert refused.value.code == RefusalCode.ACQUISITION_NOTHING_TO_TAKE


def test_everything_held_since_is_refused(world: FollowWorld) -> None:
    """The library got the episodes between the card and the tap."""
    _searched(world)
    world.ownership.pairs.update({(1, 1), (1, 2), (1, 3)})

    with pytest.raises(AppConflict) as refused:
        world.seasons.take_episodes(actor(ALICE), SHOW, 1)

    assert refused.value.code == RefusalCode.ACQUISITION_NOTHING_TO_TAKE


def test_one_who_did_not_ask_for_it_may_not(world: FollowWorld) -> None:
    """The same right as asking the season."""
    row, _season = _searched(world)

    with pytest.raises(AppNotFound):
        world.seasons.take_episodes(actor(BOB), SHOW, 1)

    assert _episodes(world, row) == {}
