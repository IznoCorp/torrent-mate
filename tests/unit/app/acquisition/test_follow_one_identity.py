"""A follow is written under the show's identity as the library holds it, so both read one catalogue."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.acquire.catalogue import follow_keys
from personalscraper.app.acquisition.model import AcquisitionKey
from personalscraper.app.acquisition.seasons import HeldShow
from personalscraper.app.library.catalogue import catalogue_key
from personalscraper.core.identity import MediaRef
from tests.unit.app.acquisition.follow_world import ALICE, FollowWorld, actor

#: Invented ids: the library names the show by both, the screen the person followed it from by one.
LIBRARY = MediaRef(tvdb_id=468000, tmdb_id=579000)
ASKED = AcquisitionKey.parse("tmdb:579000")


@pytest.fixture
def world(tmp_path: Path) -> Iterator[FollowWorld]:
    """A world whose library holds the show under both ids.

    Args:
        tmp_path: The test's directory.

    Yields:
        The world.
    """
    built = FollowWorld(tmp_path)
    built.shows.shows = {
        "tmdb:579000": HeldShow(title="Show", year=2019, ref=LIBRARY, owned=frozenset(), canonical_provider="tvdb")
    }
    try:
        yield built
    finally:
        built.close()


def _refs(world: FollowWorld) -> list[MediaRef]:
    return [row.media_ref for row in world.store.follow.list_all()]


def test_a_follow_of_a_held_show_reads_the_librarys_catalogue(world: FollowWorld) -> None:
    """Followed from a TMDB card, the show is polled and read under the key its library sheet reads."""
    world.follows.create(actor(ALICE), ASKED, title="Show", kind="show", year=2019)

    (ref,) = _refs(world)
    assert follow_keys(ref)[0] == catalogue_key({"tvdb": 468000, "tmdb": 579000}, "tvdb")


def test_a_removed_follow_that_comes_back_learns_the_librarys_ids(world: FollowWorld) -> None:
    """A row written before under one id alone takes the library's when followed again."""
    world.shows.shows = {}
    world.follows.create(actor(ALICE), ASKED, title="Show", kind="show", year=2019)
    (row,) = world.store.follow.list_all()
    assert row.id is not None
    world.follows.remove(actor(ALICE), ASKED)
    world.shows.shows = {
        "tmdb:579000": HeldShow(title="Show", year=2019, ref=LIBRARY, owned=frozenset(), canonical_provider="tvdb")
    }

    world.follows.create(actor(ALICE), ASKED, title="Show", kind="show", year=2019)

    assert _refs(world) == [LIBRARY]
