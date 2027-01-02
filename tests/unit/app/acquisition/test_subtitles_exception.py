"""The VOSTFR exception: asked from a screen for ONE acquisition, read by everything that picks its release.

French audio stays the rule of every other acquisition (the operator, 2026-12-23): the exception is written on
the follow's own quality profile, which the search, the automatic grab and the list of releases all read.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.acquire._pass_gates import resolve_effective_profile
from personalscraper.acquire.desired import QualityProfile
from personalscraper.acquire.orchestrator import rank_candidates
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._ranking import RankingConfig, RankingCriterion
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.acquisition.follows import ChosenProfile
from personalscraper.app.acquisition.model import AcquisitionKey, QualityFloor
from personalscraper.app.errors import AppForbidden
from personalscraper.core.units import ByteSize
from tests.unit.app.acquisition.follow_world import ALICE, BOB, CAROL, DAVE, NOW, SEER, FollowWorld, actor

SHOW = AcquisitionKey.parse("tvdb:81189")
OTHER = AcquisitionKey.parse("tvdb:4242")
FRENCH_ONLY = frozenset({"VF"})


@pytest.fixture
def world(tmp_path: Path) -> Iterator[FollowWorld]:
    """A world with an empty acquire store.

    Args:
        tmp_path: The test's directory.

    Yields:
        The world.
    """
    built = FollowWorld(tmp_path)
    try:
        yield built
    finally:
        built.close()


def _follow(world: FollowWorld, account: AccountId = ALICE, key: AcquisitionKey = SHOW) -> int:
    """Follow a show.

    Args:
        world: The world.
        account: Who follows.
        key: The show.

    Returns:
        Its row.
    """
    world.follows.create(actor(account), key, title="Nebula", kind="show", year=2020)
    row = world.store.follow.find_all_by_ref(key.ref(), kind="show")[0].id
    assert row is not None
    return row


def _release(title: str, seeders: int) -> TrackerResult:
    """A release a tracker offers.

    Args:
        title: Its name.
        seeders: Its seeders.

    Returns:
        The release.
    """
    return TrackerResult(
        provider="c411", tracker_id=title, title=title, size=ByteSize(4_000_000_000), seeders=seeders, leechers=0
    )


SUBTITLED = _release("Nebula.S01.VOSTFR.1080p.WEB.x264-NOGRP", 900)
DUBBED = _release("Nebula.S01.FRENCH.1080p.WEB.x264-NOGRP", 3)
ORIGINAL = _release("Nebula.S01.VO.1080p.WEB.x264-NOGRP", 900)


def _kept(profile: QualityProfile) -> list[str]:
    """The releases a profile keeps, best first, as the passes and the picker compute them.

    Args:
        profile: The profile in force.

    Returns:
        Their names.
    """
    # A ranking that would put the subtitled release first: the exception stays a second choice all the same.
    ranking = RankingConfig(
        criteria=[RankingCriterion(field="language", values={"VOSTFR": 100, "FRENCH": 1})], min_seeders=0
    )
    _, ranked = rank_candidates(
        [SUBTITLED, DUBBED, ORIGINAL], profile, None, ranking, original_language="en", accepted_audio=FRENCH_ONLY
    )
    return [result.title for result, _score in ranked]


def test_the_exception_holds_for_its_acquisition_alone(world: FollowWorld) -> None:
    """Asked for one show, its search takes a subtitled release; another show stays French only."""
    asked, other = _follow(world), _follow(world, key=OTHER)
    rows = [world.season_row(one, 1) for one in (asked, other)]

    view = world.follows.set_profile(actor(ALICE), SHOW, ChosenProfile(subtitles_accepted=True))

    assert view.subtitles_accepted is True
    asked_item, other_item = (world.store.wanted.get(one) for one in rows)
    assert asked_item is not None and other_item is not None
    assert _kept(resolve_effective_profile(world.store, asked_item, QualityProfile())) == [
        DUBBED.title,
        SUBTITLED.title,
    ]
    assert _kept(resolve_effective_profile(world.store, other_item, QualityProfile())) == [DUBBED.title]


def test_withdrawn_the_acquisition_is_french_only_again(world: FollowWorld) -> None:
    """The rule of every acquisition comes back, and the floor set beside the exception is kept."""
    row = _follow(world)
    world.follows.set_profile(actor(ALICE), SHOW, ChosenProfile(floor=QualityFloor.P1080))
    world.follows.set_profile(actor(ALICE), SHOW, ChosenProfile(subtitles_accepted=True))
    assert world.profile_floor(row) == 1080

    view = world.follows.set_profile(actor(ALICE), SHOW, ChosenProfile(subtitles_accepted=False))

    assert view.subtitles_accepted is False
    assert world.profile_floor(row) == 1080


def test_asked_it_searches_the_waiting_rows_again(world: FollowWorld) -> None:
    """The last verdict refused the very releases now accepted: it is cleared, and a pass is asked at once."""
    row = _follow(world)
    waiting = world.searched_row(row, 1, last_search_at=NOW - 60, outcome="all_filtered")
    held = world.episode(row, 2, 1, "grabbed")
    world.settle_all()
    before = len(world.primes())

    world.follows.set_profile(actor(ALICE), SHOW, ChosenProfile(subtitles_accepted=True))

    item = world.store.wanted.get(waiting)
    assert item is not None
    assert (item.last_search_at, item.last_search_outcome) == (None, None)
    assert world.status(held) == "grabbed"
    assert len(world.primes()) == before + 1


def test_the_same_answer_twice_asks_nothing_again(world: FollowWorld) -> None:
    """A second tap changes nothing: no verdict cleared, no pass asked."""
    row = _follow(world)
    world.follows.set_profile(actor(ALICE), SHOW, ChosenProfile(subtitles_accepted=True))
    waiting = world.searched_row(row, 1, last_search_at=NOW - 60, outcome="all_filtered")
    world.settle_all()
    before = len(world.primes())

    world.follows.set_profile(actor(ALICE), SHOW, ChosenProfile(subtitles_accepted=True))

    item = world.store.wanted.get(waiting)
    assert item is not None and item.last_search_outcome == "all_filtered"
    assert len(world.primes()) == before


def test_an_account_that_did_not_ask_for_it_is_refused(world: FollowWorld) -> None:
    """Only a requester of the acquisition grants it an exception."""
    _follow(world)

    with pytest.raises(AppForbidden):
        world.follows.set_profile(actor(BOB, role=SEER), SHOW, ChosenProfile(subtitles_accepted=True))


def test_who_pilots_every_acquisition_settles_the_exception_of_another(world: FollowWorld) -> None:
    """An Admin settles every acquisition: with its requester gone, nobody else could take the exception back."""
    _follow(world)
    world.follows.set_profile(actor(ALICE), SHOW, ChosenProfile(subtitles_accepted=True))

    assert (
        world.follows.set_profile(actor(CAROL), SHOW, ChosenProfile(subtitles_accepted=False)).subtitles_accepted
        is False
    )
    assert (
        world.follows.set_profile(actor(CAROL), SHOW, ChosenProfile(subtitles_accepted=True)).subtitles_accepted is True
    )


def test_what_a_follow_says_is_told_to_its_requesters_and_to_who_reads_them_all(world: FollowWorld) -> None:
    """The exception and the failed grab are on the follow alone: another account's lists and refusals say neither."""
    row = _follow(world)
    waiting = world.episode(row, 1, 1, "pending")
    world.store.wanted.record_grab_failure(waiting, "fetch_failed", NOW)
    world.follows.set_profile(actor(ALICE), SHOW, ChosenProfile(subtitles_accepted=True))

    for reader in (ALICE, DAVE):
        (view,) = world.follows.read_follows(actor(reader))
        assert (view.subtitles_accepted, view.grab_failed) == (True, "fetch_failed")
    assert world.follows.read_follows(actor(BOB)) == []


def test_the_exception_a_deleted_account_asked_stays_with_its_acquisition(world: FollowWorld) -> None:
    """A deletion changes nothing of what is searched, and an Admin still withdraws the exception."""
    _follow(world)
    world.follows.set_profile(actor(ALICE), SHOW, ChosenProfile(subtitles_accepted=True))
    world.delete_account(ALICE)

    (view,) = world.follows.read_follows(actor(DAVE))
    assert (view.subtitles_accepted, [one.removed for one in view.requesters]) == (True, [True])
    assert (
        world.follows.set_profile(actor(CAROL), SHOW, ChosenProfile(subtitles_accepted=False)).subtitles_accepted
        is False
    )


def test_a_follow_removed_and_asked_anew_starts_french_only(world: FollowWorld) -> None:
    """The exception belonged to the ask that ended; the follow restored as it was keeps it."""
    _follow(world)
    world.follows.set_profile(actor(ALICE), SHOW, ChosenProfile(subtitles_accepted=True))
    world.follows.remove(actor(ALICE), SHOW)

    restored = world.follows.restore(actor(ALICE), SHOW)
    assert restored.subtitles_accepted is True

    world.follows.remove(actor(ALICE), SHOW)
    anew = world.follows.create(actor(ALICE), SHOW, title="Nebula", kind="show", year=2020)
    assert anew.subtitles_accepted is False
