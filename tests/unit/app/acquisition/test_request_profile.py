"""The quality profile of a season asked once: read by its key, written and searched as a follow's is.

The operator, 2026-08-30: « une surcharge propre à l'acquisition, jamais l'édition du profil lui-même ». A season
asked of a show nobody follows is an acquisition: it has the same page, the same acts and the same stored override.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.acquire._pass_gates import resolve_effective_profile
from personalscraper.acquire.desired import ProfileOverride, QualityProfile
from personalscraper.acquire.reconcile import _end_finished_requests
from personalscraper.acquire.refusals import RefusalCause, SearchRefusals
from personalscraper.app.acquisition.follows import ChosenProfile, FollowView
from personalscraper.app.acquisition.model import AcquisitionKey, QualityFloor
from personalscraper.app.acquisition.seasons import HeldShow
from personalscraper.core.identity import MediaRef
from tests._aired import seed_show
from tests.unit.app.acquisition.follow_world import ALICE, BOB, NOW, FollowWorld, actor

OWNED = AcquisitionKey.parse("tvdb:4242")
DISC = ProfileOverride(sources=frozenset({"BluRay"}))


@pytest.fixture
def world(tmp_path: Path) -> Iterator[FollowWorld]:
    """A world whose library holds one show nobody follows.

    Args:
        tmp_path: The test's directory.

    Yields:
        The world.
    """
    built = FollowWorld(tmp_path)
    seed_show(built.acquire_db, int(OWNED.provider_id), [(1, 1), (1, 2), (2, 1)])
    built.shows.shows[OWNED.wire] = HeldShow(
        title="Owned Show",
        year=2020,
        ref=MediaRef(tvdb_id=4242, tmdb_id=99),
        owned=frozenset(),
    )
    try:
        yield built
    finally:
        built.close()


def _asked(world: FollowWorld, season: int = 1) -> int:
    """Alice asks one season, and its prime is settled away.

    Args:
        world: The world.
        season: The season.

    Returns:
        The request's row.
    """
    world.seasons.ask(actor(ALICE), OWNED, season)
    (row,) = world.store.follow.find_all_by_ref(OWNED.ref(), kind="show")
    assert row.id is not None
    world.settle_all()
    return row.id


def _read(world: FollowWorld) -> list[FollowView]:
    """The one-off request as its asker reads it.

    Args:
        world: The world.

    Returns:
        The reading.
    """
    return world.follows.read_follows(actor(ALICE), request_of=OWNED)


def test_a_request_is_read_by_its_key_with_its_own_profile_and_stays_unlisted(world: FollowWorld) -> None:
    """The page's read: the request alone, what was written on it; the follows list and others' reads hold nothing."""
    _asked(world)

    world.follows.set_profile(actor(ALICE), OWNED, ChosenProfile(floor=QualityFloor.P1080, override=DISC))

    (view,) = _read(world)
    assert (view.key, view.own_quality, view.quality, view.profile_override) == (
        OWNED.wire,
        QualityFloor.P1080,
        QualityFloor.P1080,
        DISC,
    )
    assert world.follows.read_follows(actor(ALICE)) == []
    assert world.follows.read_follows(actor(BOB), request_of=OWNED) == []


def test_the_search_reads_a_requests_profile_and_looks_again_for_what_it_refused(world: FollowWorld) -> None:
    """The season the old profile refused is due again, once, and the engine reads the new one on its row."""
    row = _asked(world)
    (season,) = world.store.wanted.list_for_followed(row, kind="season")
    assert season.id is not None
    world.store.wanted.record_search_outcome(
        season.id, outcome="all_filtered", found=0, refusals=SearchRefusals(raw=1, causes={RefusalCause.SOURCE: 1})
    )

    world.follows.set_profile(actor(ALICE), OWNED, ChosenProfile(floor=QualityFloor.P1080, override=DISC))

    again = world.store.wanted.get(season.id)
    assert again is not None and again.last_search_outcome is None
    assert world.primes() == [row]
    profile = resolve_effective_profile(world.store, again, QualityProfile())
    assert (profile.override, profile.min_resolution) == (DISC, 1080)


def test_following_the_show_keeps_the_requests_profile_once(world: FollowWorld) -> None:
    """One row becomes the follow: its override goes on, listed once, and no request is read beside it."""
    _asked(world)
    world.follows.set_profile(actor(ALICE), OWNED, ChosenProfile(floor=QualityFloor.P1080, override=DISC))

    world.follows.create(actor(ALICE), OWNED, title="Owned Show", kind="show", year=2020)

    (view,) = world.follows.read_follows(actor(ALICE))
    assert (view.profile_override, view.own_quality) == (DISC, QualityFloor.P1080)
    assert len(world.store.follow.list_all()) == 1
    assert _read(world) == []


def test_the_profile_ends_with_its_request(world: FollowWorld) -> None:
    """The season filed, the request ends; the next ask of the show starts from the profile again."""
    row = _asked(world)
    world.follows.set_profile(actor(ALICE), OWNED, ChosenProfile(floor=QualityFloor.P1080, override=DISC))
    (season,) = world.store.wanted.list_for_followed(row, kind="season")
    assert season.id is not None
    world.store.wanted.set_status(season.id, "done")

    _end_finished_requests(world.store, now=NOW)

    assert _read(world) == []
    _asked(world, 2)
    (view,) = _read(world)
    assert (view.profile_override.empty, view.quality) == (True, None)


def test_who_would_join_is_told_the_choices_in_force_and_no_more(world: FollowWorld) -> None:
    """A member who sees only their own joins: the source and the VOSTFR in force are said, the asker's are theirs."""
    _asked(world)
    world.follows.set_profile(actor(ALICE), OWNED, ChosenProfile(override=DISC, subtitles_accepted=True))

    joined = world.follows.read_joined_profile(actor(BOB), OWNED, "show")
    assert (joined.joins, joined.override, joined.subtitles_accepted) == (True, DISC, True)
    assert world.follows.read_joined_profile(actor(ALICE), OWNED, "show").joins is False
    assert world.follows.read_joined_profile(actor(BOB), OWNED, "movie").joins is False
