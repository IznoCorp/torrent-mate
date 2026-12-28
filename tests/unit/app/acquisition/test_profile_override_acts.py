"""A quality profile overridden for ONE acquisition: when adding it and afterwards, by whom, and what is searched again.

The operator, 2026-08-30: « une surcharge propre à l'acquisition, jamais l'édition du profil lui-même ».
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.acquire._pass_gates import resolve_effective_profile
from personalscraper.acquire.desired import ProfileOverride
from personalscraper.acquire.domain import WantedCandidate
from personalscraper.acquire.refusals import RefusalCause, SearchRefusals
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.acquisition.follows import ChosenProfile
from personalscraper.app.acquisition.model import AcquisitionKey, QualityFloor
from personalscraper.app.errors import AppForbidden
from tests.unit.app.acquisition.follow_world import ALICE, BOB, CAROL, NOW, FollowWorld, actor

SHOW = AcquisitionKey.parse("tvdb:81189")
OTHER = AcquisitionKey.parse("tvdb:4242")
DISC = ProfileOverride(sources=frozenset({"BluRay"}))
NOTHING = ProfileOverride()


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


def _follow(
    world: FollowWorld,
    account: AccountId = ALICE,
    key: AcquisitionKey = SHOW,
) -> int:
    """Follow a show, and let its first pass settle.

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
    world.settle_all()
    return row


def _refused(world: FollowWorld, row: int, season: int, *causes: RefusalCause) -> int:
    """A waiting season whose last search found one release per cause and refused it.

    Args:
        world: The world.
        row: The follow.
        season: The season.
        *causes: What refused them; none for a search that found nothing.

    Returns:
        Its row.
    """
    waiting = world.searched_row(row, season, last_search_at=NOW - 60)
    world.store.wanted.record_search_outcome(
        waiting,
        outcome="all_filtered" if causes else "no_candidates",
        found=0,
        refusals=SearchRefusals(raw=len(causes), causes=dict.fromkeys(causes, 1)),
    )
    return waiting


def _due(world: FollowWorld, *rows: int) -> list[bool]:
    """Whether each row lost its verdict and its clock.

    Args:
        world: The world.
        *rows: The rows.

    Returns:
        One answer a row.
    """
    items = [world.store.wanted.get(one) for one in rows]
    return [item is not None and (item.last_search_at, item.last_search_outcome) == (None, None) for item in items]


def test_the_override_is_its_acquisitions_alone(world: FollowWorld) -> None:
    """Two shows, one overridden: every search and grab of the first reads it, none of the second."""
    asked, other = _follow(world), _follow(world, key=OTHER)
    items = [world.store.wanted.get(world.season_row(one, 1)) for one in (asked, other)]

    view = world.follows.set_profile(actor(ALICE), SHOW, DISC)

    assert view.profile_override == DISC
    assert [resolve_effective_profile(world.store, item).override for item in items if item is not None] == [
        DISC,
        NOTHING,
    ]


def test_the_floor_the_exception_and_the_override_stand_beside_each_other(world: FollowWorld) -> None:
    """Each act writes its own part, whatever the order, and clearing the override leaves the two others."""
    row = _follow(world)
    world.follows.set_profile(actor(ALICE), SHOW, DISC)
    world.follows.set_quality(actor(ALICE), SHOW, QualityFloor.P1080)
    view = world.follows.set_subtitles_accepted(actor(ALICE), SHOW, True)
    assert (view.profile_override, view.quality, view.subtitles_accepted) == (DISC, QualityFloor.P1080, True)

    view = world.follows.set_profile(actor(ALICE), SHOW, NOTHING)

    assert (view.profile_override.empty, view.quality, view.subtitles_accepted) == (True, QualityFloor.P1080, True)
    assert world.profile_floor(row) == 1080


def test_what_the_profile_refused_is_due_again_and_nothing_else(world: FollowWorld) -> None:
    """A row refused by the profile loses its verdict; one that found nothing, or met a size limit, waits its turn."""
    row = _follow(world)
    refused = [_refused(world, row, 1, RefusalCause.SOURCE), _refused(world, row, 2, RefusalCause.LANGUAGE)]
    others = [_refused(world, row, 3), _refused(world, row, 4, RefusalCause.OVER_SIZE)]
    grabbed = world.episode(row, 5, 1, "grabbed")
    before = len(world.primes())

    world.follows.set_profile(actor(ALICE), SHOW, DISC)

    assert _due(world, *refused, *others) == [True, True, False, False]
    assert world.status(grabbed) == "grabbed"
    assert len(world.primes()) == before + 1


def test_the_same_override_twice_and_a_second_change_ask_nothing_more(world: FollowWorld) -> None:
    """Once: the rows have no verdict left to clear, so changes in a row send no second pass."""
    row = _follow(world)
    _refused(world, row, 1, RefusalCause.SOURCE)
    world.follows.set_profile(actor(ALICE), SHOW, DISC)
    world.settle_all()
    before = len(world.primes())

    world.follows.set_profile(actor(ALICE), SHOW, DISC)
    world.follows.set_profile(actor(ALICE), SHOW, NOTHING)

    assert len(world.primes()) == before


def test_a_paused_follow_is_made_due_and_searched_by_nobody(world: FollowWorld) -> None:
    """The pause stands: its rows are due the day it is lifted."""
    row = _follow(world)
    waiting = _refused(world, row, 1, RefusalCause.SOURCE)
    world.follows.set_pause(actor(ALICE), SHOW, True)
    before = len(world.primes())

    world.follows.set_profile(actor(ALICE), SHOW, DISC)

    assert _due(world, waiting) == [True]
    assert len(world.primes()) == before


def test_a_floor_that_moves_makes_what_it_refused_due_again(world: FollowWorld) -> None:
    """The floor is a demand of the same profile: lowered, its refusals are searched again; unchanged, never."""
    row = _follow(world)
    world.follows.set_quality(actor(ALICE), SHOW, QualityFloor.P2160)
    waiting = _refused(world, row, 1, RefusalCause.RESOLUTION)
    before = len(world.primes())

    world.follows.set_quality(actor(ALICE), SHOW, QualityFloor.P2160)
    assert (_due(world, waiting), len(world.primes())) == ([False], before)

    world.follows.set_quality(actor(ALICE), SHOW, QualityFloor.P1080)
    assert (_due(world, waiting), len(world.primes())) == ([True], before + 1)


def test_who_did_not_ask_for_it_is_refused_and_who_pilots_them_all_is_not(world: FollowWorld) -> None:
    """The rights of the follow's existing quality acts."""
    _follow(world)

    with pytest.raises(AppForbidden):
        world.follows.set_profile(actor(BOB), SHOW, DISC)
    assert world.follows.set_profile(actor(CAROL), SHOW, DISC).profile_override == DISC


def test_a_show_added_with_its_profile_is_searched_under_it(world: FollowWorld) -> None:
    """Written with the follow, in one transaction: the first pass is asked once, and reads it."""
    chosen = ChosenProfile(floor=QualityFloor.P1080, subtitles_accepted=True, override=DISC)
    world.follows.create(actor(ALICE), SHOW, title="Nebula", kind="show", year=2020, profile=chosen)
    row = world.store.follow.find_all_by_ref(SHOW.ref(), kind="show")[0].id
    assert row is not None and world.primes() == [row]

    item = world.store.wanted.get(world.season_row(row, 1))
    assert item is not None
    profile = resolve_effective_profile(world.store, item)
    assert (profile.min_resolution, profile.required_audio, profile.override) == (1080, {"VF", "VOSTFR"}, DISC)


def test_joining_a_show_without_choosing_leaves_its_override(world: FollowWorld) -> None:
    """A second requester who sets nothing changes nothing of what the first one set."""
    _follow(world)
    world.follows.set_profile(actor(ALICE), SHOW, DISC)

    world.follows.create(actor(BOB), SHOW, title="Nebula", kind="show", year=2020)

    (view,) = world.follows.read_follows(actor(ALICE))
    assert view.profile_override == DISC


def test_a_follow_restored_keeps_its_override_and_one_asked_anew_does_not(world: FollowWorld) -> None:
    """The override belonged to the ask that ended, as the VOSTFR exception does."""
    _follow(world)
    world.follows.set_profile(actor(ALICE), SHOW, DISC)
    world.follows.remove(actor(ALICE), SHOW)
    assert world.follows.restore(actor(ALICE), SHOW).profile_override == DISC

    world.follows.remove(actor(ALICE), SHOW)
    anew = world.follows.create(actor(ALICE), SHOW, title="Nebula", kind="show", year=2020)
    assert anew.profile_override.empty


def test_the_releases_kept_under_another_profile_leave_with_the_verdict(world: FollowWorld) -> None:
    """A list kept for a person's pick answered the old profile: the next search writes it anew."""
    row = _follow(world)
    waiting = _refused(world, row, 1, RefusalCause.YEAR)
    kept = WantedCandidate(
        rank=1,
        provider="c411",
        title="Nebula.S01.MULTi.1080p.WEB-DL.x264-NOGRP",
        info_hash=None,
        size_bytes=4_000_000_000,
        seeders=3,
        resolution="1080p",
        source="WEB-DL",
        language="MULTI",
        score=100,
        season=1,
        episode=None,
        searched_at=NOW - 60,
    )
    world.store.candidates.replace(waiting, [kept])

    world.follows.set_profile(actor(ALICE), SHOW, DISC)

    assert list(world.store.candidates.list_for(waiting)) == []
