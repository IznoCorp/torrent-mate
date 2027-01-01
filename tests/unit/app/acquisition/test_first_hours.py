"""What « Suivis » and « En cours » say between the reprise and the first pass.

The reprise empties the date of a waiting request, so the first pass takes it at once, and keeps its attempts and what
v0's last search concluded. « Suivis » read the empty date as « never searched » and left those attempts out, while
« À traiter » read the verdict: the two pages contradicted each other until the first pass. A film whose year is ahead
was promised a search the pass never makes. Each test reads both pages over one store.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.acquire.domain import WantedItem
from personalscraper.acquire.film_release import followed_film_can_exist
from personalscraper.app.acquisition.follows import AskCounts, FollowView
from personalscraper.app.acquisition.model import AcquisitionKey
from personalscraper.app.tunnels.facts import AcquireFacts
from personalscraper.app.tunnels.read_model import Acquisition
from personalscraper.core.identity import MediaRef
from tests.unit.app.acquisition.follow_world import ALICE, CADENCE, NOW, OWNER, TODAY, FollowWorld, actor

#: The pass that fires next, whatever the row's own date.
FIRE = NOW + 7_200
FILM = MediaRef(tmdb_id=990_813)
FILM_KEY = AcquisitionKey.parse("tmdb:990813")
SHOW = AcquisitionKey.parse("tvdb:81189")


@pytest.fixture
def world(tmp_path: Path) -> Iterator[FollowWorld]:
    """A world with an empty acquire store.

    Args:
        tmp_path: The test's directory.

    Yields:
        The world.
    """
    made = FollowWorld(tmp_path)
    yield made
    made.close()


def _read(world: FollowWorld) -> tuple[FollowView, list[Acquisition]]:
    """Read the one follow and the queue's rows, as the two pages do.

    Args:
        world: The world.

    Returns:
        The follow, and the acquisitions.
    """
    world.search_fire = lambda _due: FIRE
    facts = AcquireFacts(
        open_store=world.open_store,
        name_of=lambda account: (account, False),
        owner=lambda: OWNER,
        cadence=CADENCE,
        search_fire=lambda _due: FIRE,
        clock=lambda: NOW,
        today=lambda: TODAY,
    )
    (view,) = world.follows.read_follows(actor(ALICE))
    return view, list(facts.open_acquisitions())


def _film(world: FollowWorld, *, year: int | None, outcome: str | None = None, attempts: int = 0) -> int:
    """Follow a film whose release was never read, its request waiting with no date, as the reprise writes it.

    Args:
        world: The world.
        year: The film's year.
        outcome: What v0's last search concluded.
        attempts: The searches v0 made.

    Returns:
        The follow's row.
    """
    world.follows.create(actor(ALICE), FILM_KEY, title="Glass Harbour", kind="movie", year=year)
    world.settle_all()
    followed = world.store.follow.list_all()[0].id
    assert followed is not None
    world.store._conn.execute("DELETE FROM wanted")  # the ask the follow opened gives way to the reprise's
    world.store.wanted.add(
        WantedItem(
            media_ref=FILM,
            kind="movie",
            status="pending",
            enqueued_at=int(world.clock),
            followed_id=followed,
            attempts=attempts,
            last_search_outcome=outcome,
            carried=True,
        )
    )
    return followed


def test_a_film_v0_refused_says_so_on_both_pages(world: FollowWorld) -> None:
    """Releases exist and none passes the profile: « Suivis » said « never searched » and counted no search."""
    _film(world, year=2020, outcome="all_filtered", attempts=12)

    view, (request,) = _read(world)

    assert request.last_search_outcome == "all_filtered"
    assert view.ask_counts == AskCounts(found_nothing=0, all_filtered=1, inconclusive=0, not_searched=0)
    assert (view.all_filtered, view.searches) == (True, 12)
    assert view.next_search_at == request.next_search_at == FIRE


def test_the_searches_of_a_carried_season_are_all_counted(world: FollowWorld) -> None:
    """A row with a date and one without add up: the total dropped until the next search, then came back."""
    world.follows.create(actor(ALICE), SHOW, title="Breaking Bad", kind="show", year=2008)
    row = world.store.follow.list_all()[0].id
    assert row is not None
    world.settle_all()
    since = world.clock
    dated = world.searched_row(row, 1, last_search_at=int(since) + 10, status="done", outcome="no_candidates")
    waiting = world.searched_row(row, 2, last_search_at=None, outcome="no_candidates")
    world.attempts(dated, 32)
    world.attempts(waiting, 203)
    world.store._conn.execute("UPDATE wanted SET enqueued_at = ?", (int(since),))
    world.store._conn.commit()

    view, _ = _read(world)

    assert view.searches == 235
    assert view.ask_counts == AskCounts(found_nothing=1, all_filtered=0, inconclusive=0, not_searched=0)


def test_a_request_no_search_reached_is_still_never_searched(world: FollowWorld) -> None:
    """The control: no date and no verdict is a request no search reached, and nothing dates its first."""
    _film(world, year=2020)

    view, (request,) = _read(world)

    assert view.ask_counts == AskCounts(found_nothing=0, all_filtered=0, inconclusive=0, not_searched=1)
    assert (view.searches, view.next_search_at, request.next_search_at) == (0, None, None)


@pytest.mark.parametrize("outcome", [None, "no_candidates"])
def test_a_film_whose_year_is_ahead_is_promised_no_search(world: FollowWorld, outcome: str | None) -> None:
    """Its release was never read, and the pass leaves it alone for its year: both pages say it is announced."""
    followed = _film(world, year=TODAY.year + 1, outcome=outcome, attempts=12)

    view, (request,) = _read(world)

    assert not followed_film_can_exist(world.store, followed, TODAY)  # what the pass asks before taking it
    assert (view.status, view.release_date, view.release_undated) == ("announced", None, True)
    assert (request.release_date, request.release_undated) == (None, True)
    # NOBODY ASKED THE PROVIDER: « date inconnue » would say it names none.
    assert (view.release_unread, request.release_unread) == (True, True)
    assert (view.next_search_at, request.next_search_at) == (None, None)


def test_a_film_announced_with_no_date_is_promised_no_search(world: FollowWorld) -> None:
    """The provider says it is not out and names no date: the pass takes it at no hour, and none is said."""
    followed = _film(world, year=None, outcome="no_candidates")
    world.store.follow.set_release(followed, release_date=None, unreleased=True, read_at=NOW)
    (row,) = world.store.wanted.list_for_followed(followed, kind="movie")
    assert row.id is not None
    # A person's own search dated it: nothing but the release keeps the next one from being said.
    world.store._conn.execute("UPDATE wanted SET last_search_at = ? WHERE id = ?", (NOW - 60, row.id))
    world.store._conn.commit()

    view, (request,) = _read(world)

    assert not followed_film_can_exist(world.store, followed, TODAY)
    assert (view.release_undated, view.next_search_at, request.next_search_at) == (True, None, None)
    assert (view.release_unread, request.release_unread) == (False, False)


@pytest.mark.parametrize("year", [TODAY.year, None])
def test_a_film_of_this_year_is_searched(world: FollowWorld, year: int | None) -> None:
    """The control: this year's film, or one whose year is not known, is taken by the next pass."""
    _film(world, year=year, outcome="no_candidates")

    view, (request,) = _read(world)

    assert (view.release_undated, request.release_undated) == (False, False)
    assert view.next_search_at == request.next_search_at == FIRE


def test_a_film_to_replace_is_searched_whatever_its_year(world: FollowWorld) -> None:
    """The library holds a copy: a release exists, so the film is awaited on neither page."""
    followed = _film(world, year=TODAY.year + 1, outcome="no_candidates")
    world.store._conn.execute("UPDATE followed_series SET replace_owned = 1 WHERE id = ?", (followed,))
    world.store._conn.commit()

    _, (request,) = _read(world)

    assert (request.release_undated, request.next_search_at) == (False, FIRE)
