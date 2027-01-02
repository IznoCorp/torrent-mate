"""A quality profile overridden for ONE acquisition: when adding it and afterwards, by whom, and what is searched again.

The operator, 2026-08-30: « une surcharge propre à l'acquisition, jamais l'édition du profil lui-même ».
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.acquire._pass_gates import resolve_effective_profile
from personalscraper.acquire.desired import ProfileOverride, QualityProfile, quality_profile_from_json
from personalscraper.acquire.domain import (
    CHOSEN_RELEASE_GONE,
    CHOSEN_RELEASE_OFF_PROFILE,
    HOLD_REASONS,
    WantedCandidate,
    WantedItem,
)
from personalscraper.acquire.refusals import RefusalCause, SearchRefusals
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.acquisition.follows import ChosenProfile
from personalscraper.app.acquisition.model import AcquisitionKey, QualityFloor
from personalscraper.app.errors import AppForbidden, AppNotFound
from personalscraper.app.supervisor.model import AcquisitionJob, JobKind
from tests.unit.app.acquisition.follow_world import ALICE, BOB, CAROL, NOW, SEER, FollowWorld, actor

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


def _breaks(*_args: object, **_kwargs: object) -> None:
    """Fail as the store does on a full disk.

    Args:
        *_args: Ignored.
        **_kwargs: Ignored.

    Raises:
        sqlite3.OperationalError: Always.
    """
    raise sqlite3.OperationalError("database or disk is full")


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

    view = world.follows.set_profile(actor(ALICE), SHOW, ChosenProfile(override=DISC))

    assert view.profile_override == DISC
    assert [
        resolve_effective_profile(world.store, item, QualityProfile()).override for item in items if item is not None
    ] == [
        DISC,
        NOTHING,
    ]


def test_the_floor_the_exception_and_the_override_stand_beside_each_other(world: FollowWorld) -> None:
    """Each act writes its own part, whatever the order, and clearing the override leaves the two others."""
    row = _follow(world)
    world.follows.set_profile(actor(ALICE), SHOW, ChosenProfile(override=DISC))
    world.follows.set_profile(actor(ALICE), SHOW, ChosenProfile(floor=QualityFloor.P1080))
    view = world.follows.set_profile(actor(ALICE), SHOW, ChosenProfile(subtitles_accepted=True))
    assert (view.profile_override, view.quality, view.subtitles_accepted) == (DISC, QualityFloor.P1080, True)

    view = world.follows.set_profile(actor(ALICE), SHOW, ChosenProfile(override=NOTHING))

    assert (view.profile_override.empty, view.quality, view.subtitles_accepted) == (True, QualityFloor.P1080, True)
    assert world.profile_floor(row) == 1080


def test_what_the_profile_refused_is_due_again_and_nothing_else(world: FollowWorld) -> None:
    """A row refused by the profile loses its verdict; one that found nothing, or met a size limit, waits its turn."""
    row = _follow(world)
    refused = [_refused(world, row, 1, RefusalCause.SOURCE), _refused(world, row, 2, RefusalCause.LANGUAGE)]
    others = [_refused(world, row, 3), _refused(world, row, 4, RefusalCause.OVER_SIZE)]
    grabbed = world.episode(row, 5, 1, "grabbed")
    before = len(world.primes())

    world.follows.set_profile(actor(ALICE), SHOW, ChosenProfile(override=DISC))

    assert _due(world, *refused, *others) == [True, True, False, False]
    assert world.status(grabbed) == "grabbed"
    assert len(world.primes()) == before + 1


def test_the_same_override_twice_and_a_second_change_ask_nothing_more(world: FollowWorld) -> None:
    """Once: the rows have no verdict left to clear, so changes in a row send no second pass."""
    row = _follow(world)
    _refused(world, row, 1, RefusalCause.SOURCE)
    world.follows.set_profile(actor(ALICE), SHOW, ChosenProfile(override=DISC))
    world.settle_all()
    before = len(world.primes())

    world.follows.set_profile(actor(ALICE), SHOW, ChosenProfile(override=DISC))
    world.follows.set_profile(actor(ALICE), SHOW, ChosenProfile(override=NOTHING))

    assert len(world.primes()) == before


def test_a_paused_follow_is_made_due_and_searched_by_nobody(world: FollowWorld) -> None:
    """The pause stands: its rows are due the day it is lifted."""
    row = _follow(world)
    waiting = _refused(world, row, 1, RefusalCause.SOURCE)
    world.follows.set_pause(actor(ALICE), SHOW, True)
    before = len(world.primes())

    world.follows.set_profile(actor(ALICE), SHOW, ChosenProfile(override=DISC))

    assert _due(world, waiting) == [True]
    assert len(world.primes()) == before


def test_a_floor_that_moves_makes_what_it_refused_due_again(world: FollowWorld) -> None:
    """The floor is a demand of the same profile: lowered, its refusals are searched again; unchanged, never."""
    row = _follow(world)
    world.follows.set_profile(actor(ALICE), SHOW, ChosenProfile(floor=QualityFloor.P2160))
    waiting = _refused(world, row, 1, RefusalCause.RESOLUTION)
    before = len(world.primes())

    world.follows.set_profile(actor(ALICE), SHOW, ChosenProfile(floor=QualityFloor.P2160))
    assert (_due(world, waiting), len(world.primes())) == ([False], before)

    world.follows.set_profile(actor(ALICE), SHOW, ChosenProfile(floor=QualityFloor.P1080))
    assert (_due(world, waiting), len(world.primes())) == ([True], before + 1)


def test_who_did_not_ask_for_it_is_refused_and_who_pilots_them_all_is_not(world: FollowWorld) -> None:
    """The rights of the follow's existing quality acts."""
    _follow(world)

    with pytest.raises(AppForbidden):
        world.follows.set_profile(actor(BOB, role=SEER), SHOW, ChosenProfile(override=DISC))
    assert world.follows.set_profile(actor(CAROL), SHOW, ChosenProfile(override=DISC)).profile_override == DISC


def test_a_show_added_with_its_profile_is_searched_under_it(world: FollowWorld) -> None:
    """Written with the follow, in one transaction: the first pass is asked once, and reads it."""
    chosen = ChosenProfile(floor=QualityFloor.P1080, subtitles_accepted=True, override=DISC)
    world.follows.create(actor(ALICE), SHOW, title="Nebula", kind="show", year=2020, profile=chosen)
    row = world.store.follow.find_all_by_ref(SHOW.ref(), kind="show")[0].id
    assert row is not None and world.primes() == [row]

    item = world.store.wanted.get(world.season_row(row, 1))
    assert item is not None
    profile = resolve_effective_profile(world.store, item, QualityProfile())
    assert (profile.min_resolution, profile.required_audio, profile.override) == (1080, {"VF", "VOSTFR"}, DISC)


def test_joining_a_show_without_choosing_leaves_its_override(world: FollowWorld) -> None:
    """A second requester who sets nothing changes nothing of what the first one set."""
    _follow(world)
    world.follows.set_profile(actor(ALICE), SHOW, ChosenProfile(override=DISC))

    world.follows.create(actor(BOB), SHOW, title="Nebula", kind="show", year=2020)

    (view,) = world.follows.read_follows(actor(ALICE))
    assert view.profile_override == DISC


def test_a_follow_restored_keeps_its_override_and_one_asked_anew_does_not(world: FollowWorld) -> None:
    """The override belonged to the ask that ended, as the VOSTFR exception does."""
    _follow(world)
    world.follows.set_profile(actor(ALICE), SHOW, ChosenProfile(override=DISC))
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

    world.follows.set_profile(actor(ALICE), SHOW, ChosenProfile(override=DISC))

    assert list(world.store.candidates.list_for(waiting)) == []


def _prime_rows(world: FollowWorld) -> list[tuple[int, ...]]:
    """The rows each queued pass is held to, in the order asked; an empty tuple for a whole amorce.

    Args:
        world: The world.

    Returns:
        Their rowids.
    """
    return [request.job.wanted_ids for request in world.runs.queue_view().acquisition_queued]  # type: ignore[union-attr]


def test_an_account_that_joins_replaces_neither_the_override_nor_the_exception(world: FollowWorld) -> None:
    """Its own floor is taken; what it sent of the two others is not, and the answer says which are in force."""
    row = _follow(world)
    world.follows.set_profile(actor(ALICE), SHOW, ChosenProfile(override=DISC, subtitles_accepted=True))
    chosen = ChosenProfile(
        floor=QualityFloor.P1080, subtitles_accepted=False, override=ProfileOverride(codecs=frozenset({"x264"}))
    )

    view = world.follows.create(actor(BOB), SHOW, title="Nebula", kind="show", year=2020, profile=chosen)

    assert (view.profile_override, view.subtitles_accepted, view.quality) == (DISC, True, QualityFloor.P1080)
    assert world.profile_floor(row) == 1080


def test_an_add_with_an_empty_choice_empties_nothing(world: FollowWorld) -> None:
    """« Left out » is not « emptied on purpose »: its own requester adding the title again changes nothing."""
    _follow(world)
    world.follows.set_profile(
        actor(ALICE), SHOW, ChosenProfile(floor=QualityFloor.P1080, override=DISC, subtitles_accepted=True)
    )

    view = world.follows.create(actor(ALICE), SHOW, title="Nebula", kind="show", year=2020, profile=ChosenProfile())
    assert (view.profile_override, view.subtitles_accepted, view.quality) == (DISC, True, QualityFloor.P1080)

    emptied = ChosenProfile(floor=None, override=NOTHING, subtitles_accepted=False)
    view = world.follows.create(actor(ALICE), SHOW, title="Nebula", kind="show", year=2020, profile=emptied)
    assert (view.profile_override, view.subtitles_accepted, view.quality) == (NOTHING, False, None)


def test_the_three_parts_are_one_write_and_one_search(world: FollowWorld) -> None:
    """Floor, exception and override together: one transaction, and one pass that reads all three."""
    row = _follow(world)
    refused = _refused(world, row, 1, RefusalCause.SOURCE)

    view = world.follows.set_profile(
        actor(ALICE), SHOW, ChosenProfile(floor=QualityFloor.P1080, override=DISC, subtitles_accepted=True)
    )

    assert (view.quality, view.profile_override, view.subtitles_accepted) == (QualityFloor.P1080, DISC, True)
    assert _prime_rows(world) == [(refused,)]


EVERYTHING = ChosenProfile(floor=QualityFloor.P1080, subtitles_accepted=True, override=DISC)


@pytest.mark.parametrize("failing", ["set_profile_override", "search_refused_again"])
def test_a_profile_write_that_fails_leaves_nothing_of_itself(
    world: FollowWorld, monkeypatch: pytest.MonkeyPatch, failing: str
) -> None:
    """The floor and the exception are written first: a failure after them undoes both, and asks no pass."""
    row = _follow(world)
    refused = _refused(world, row, 1, RefusalCause.SOURCE)
    before, asked = world.row(row), world.primes()
    monkeypatch.setattr(type(world.store.follow), failing, _breaks)

    with pytest.raises(sqlite3.OperationalError):
        world.follows.set_profile(actor(ALICE), SHOW, EVERYTHING)

    assert (world.row(row), world.primes(), _due(world, refused)) == (before, asked, [False])


@pytest.mark.parametrize("failing", ["set_profile_override", "search_refused_again"])
def test_an_add_whose_profile_cannot_be_written_adds_nothing(
    world: FollowWorld, monkeypatch: pytest.MonkeyPatch, failing: str
) -> None:
    """The title would be searched under a profile nobody chose: neither the follow nor its request stands."""
    monkeypatch.setattr(type(world.store.follow), failing, _breaks)

    with pytest.raises(sqlite3.OperationalError):
        world.follows.create(actor(ALICE), SHOW, title="Nebula", kind="show", year=2020, profile=EVERYTHING)

    assert world.store.follow.find_all_by_ref(SHOW.ref(), kind="show") == []
    assert world.primes() == []


@pytest.mark.parametrize(
    "chosen",
    [
        ChosenProfile(floor=QualityFloor.P1080),
        ChosenProfile(subtitles_accepted=True),
        ChosenProfile(override=DISC),
    ],
    ids=["floor", "exception", "override"],
)
def test_the_pass_asked_is_held_to_the_requests_the_profile_refused(world: FollowWorld, chosen: ChosenProfile) -> None:
    """Every other request keeps its clock and its verdict, and the pass is not asked for it."""
    row = _follow(world)
    refused = _refused(world, row, 1, RefusalCause.LANGUAGE)
    others = [_refused(world, row, 2), _refused(world, row, 3, RefusalCause.OVER_SIZE)]

    world.follows.set_profile(actor(ALICE), SHOW, chosen)

    assert _prime_rows(world) == [(refused,)]
    assert _due(world, refused, *others) == [True, False, False]


def test_a_refusal_the_reprise_carried_is_lifted_by_the_change(world: FollowWorld) -> None:
    """Its date was emptied and its verdict kept: the change left it saying a refusal of the former profile."""
    row = _follow(world)
    carried = world.searched_row(row, 1, last_search_at=None, outcome="all_filtered")

    world.follows.set_profile(actor(ALICE), SHOW, ChosenProfile(override=DISC))

    assert _due(world, carried) == [True]
    assert _prime_rows(world) == [(carried,)]


def test_the_follow_says_how_many_requests_a_change_searches_again(world: FollowWorld) -> None:
    """What the screen says before the tap: none once they are due, none while the follow is paused."""
    row = _follow(world)
    _refused(world, row, 1, RefusalCause.SOURCE)
    _refused(world, row, 2)
    (view,) = world.follows.read_follows(actor(ALICE))
    assert view.refused_by_profile == 1

    assert world.follows.set_profile(actor(ALICE), SHOW, ChosenProfile(override=DISC)).refused_by_profile == 0

    _refused(world, row, 3, RefusalCause.SOURCE)
    assert world.follows.set_pause(actor(ALICE), SHOW, True).refused_by_profile == 0


def test_a_pick_the_profile_refused_is_held_no_more_once_it_changes(world: FollowWorld) -> None:
    """The sentence promises it: held for a release off the profile, the row is searched again under the new one."""
    row = _follow(world)
    held = world.searched_row(row, 1, last_search_at=NOW - 60, status="available", outcome="available")
    world.store.wanted.record_grab_failure(held, CHOSEN_RELEASE_OFF_PROFILE, NOW)
    gone = world.searched_row(row, 2, last_search_at=NOW - 60, status="available", outcome="available")
    world.store.wanted.record_grab_failure(gone, CHOSEN_RELEASE_GONE, NOW)

    world.follows.set_profile(actor(ALICE), SHOW, ChosenProfile(override=DISC))

    assert (world.status(held), world.status(gone)) == ("pending", "available")
    assert _due(world, held, gone) == [True, False]
    assert world.store.wanted.ids_with_grab_reason(HOLD_REASONS) == {gone}
    assert _prime_rows(world) == [(held,)]


def _picked_off_profile(world: FollowWorld, row: int, picker: AccountId | None) -> int:
    """A row held because the profile refuses the release an account picked for it.

    Args:
        world: The world.
        row: The follow.
        picker: Who picked; ``None`` when no request kept says so.

    Returns:
        The row.
    """
    held = world.searched_row(row, 1, last_search_at=NOW - 60, status="available", outcome="available")
    if picker is not None:
        job = AcquisitionJob(JobKind.GRAB, followed_id=row, release="Nebula.S01-NOGRP", wanted_id=held)
        world.runs.ask_acquisition(actor(picker), job)
        world.settle_all()
    world.store.wanted.record_grab_failure(held, CHOSEN_RELEASE_OFF_PROFILE, NOW)
    return held


@pytest.mark.parametrize(
    ("picker", "changer", "released"),
    [(ALICE, BOB, False), (ALICE, ALICE, True), (None, BOB, False)],
    ids=["another-s-pick", "its-own-pick", "nobody-knows"],
)
def test_a_pick_is_let_go_by_its_own_pickers_change_alone(
    world: FollowWorld, picker: AccountId | None, changer: AccountId, released: bool
) -> None:
    """Two accounts ask for the show: the change of one never gives up the release the other picked by hand."""
    row = _follow(world)
    world.follows.create(actor(BOB), SHOW, title="Nebula", kind="show", year=2020)
    world.settle_all()
    held = _picked_off_profile(world, row, picker)
    (view,) = world.follows.read_follows(actor(changer))
    assert view.refused_by_profile == int(released)

    world.follows.set_profile(actor(changer), SHOW, ChosenProfile(override=DISC))

    assert _due(world, held) == [released]
    assert world.store.wanted.ids_with_grab_reason(HOLD_REASONS) == (set() if released else {held})


def test_a_pick_whose_author_left_is_let_go_by_any_requesters_change(world: FollowWorld) -> None:
    """REGRESSION: nobody was left to give it up, and the row stayed held under a profile that had changed."""
    row = _follow(world)
    world.follows.create(actor(BOB), SHOW, title="Nebula", kind="show", year=2020)
    world.settle_all()
    held = _picked_off_profile(world, row, ALICE)
    world.follows.remove(actor(ALICE), SHOW)
    (view,) = world.follows.read_follows(actor(BOB))
    assert view.refused_by_profile == 1

    world.follows.set_profile(actor(BOB), SHOW, ChosenProfile(override=DISC))

    assert _due(world, held) == [True]
    assert world.store.wanted.ids_with_grab_reason(HOLD_REASONS) == set()


def test_two_accounts_picking_in_turn_the_last_one_holds_the_row(world: FollowWorld) -> None:
    """Both picks in the same second, the first asked again after: the release held is the last one's, whoever asks."""
    for first, last in ((ALICE, BOB), (BOB, ALICE)):
        row = _follow(world)
        world.follows.create(actor(BOB), SHOW, title="Nebula", kind="show", year=2020)
        world.settle_all()
        held = _picked_off_profile(world, row, first)
        again = AcquisitionJob(JobKind.GRAB, followed_id=row, release="Nebula.S01-OTHER", wanted_id=held)
        world.runs.ask_acquisition(actor(last), again)
        world.settle_all()
        world.store.wanted.record_grab_failure(held, CHOSEN_RELEASE_OFF_PROFILE, NOW)

        assert world.runs.picker_of(held) == last
        for account in (first, last):
            view = world.follows.read_follows(actor(account))[0]
            assert view.refused_by_profile == int(account == last)
        world.store.wanted.set_status(held, "abandoned")


def test_a_title_removed_then_added_with_a_profile_has_that_one_alone(world: FollowWorld) -> None:
    """The ended ask's choices do not come back beside the new ones, and the first search reads the new."""
    row = _follow(world)
    ended = ProfileOverride(codecs=frozenset({"x264"}), prefers={"resolution": "720p"})
    world.follows.set_profile(
        actor(ALICE), SHOW, ChosenProfile(floor=QualityFloor.P2160, subtitles_accepted=True, override=ended)
    )
    world.follows.remove(actor(ALICE), SHOW)

    view = world.follows.create(
        actor(ALICE), SHOW, title="Nebula", kind="show", year=2020, profile=ChosenProfile(override=DISC)
    )

    assert (view.quality, view.subtitles_accepted, view.profile_override) == (None, False, DISC)
    stored = world.store.follow.get(row)
    assert stored is not None
    assert quality_profile_from_json(stored.quality_profile_json) == QualityProfile(override=DISC)


def test_a_film_still_to_come_out_is_not_said_searched_at_once(world: FollowWorld) -> None:
    """No pass searches it before its date: the page announces none, none is asked, and its request is due that day."""
    film = AcquisitionKey.parse("tmdb:603")
    world.follows.create(actor(ALICE), film, title="Film", kind="movie", year=2020)
    row = world.store.follow.find_all_by_ref(film.ref(), kind="movie")[0].id
    assert row is not None
    world.settle_all()
    want = world.store.wanted.add(
        WantedItem(media_ref=film.ref(), kind="movie", status="pending", enqueued_at=NOW, followed_id=row)
    )
    world.store.wanted.claim_for_search(want, NOW - 60)
    refused = SearchRefusals(raw=1, causes={RefusalCause.SOURCE: 1})
    world.store.wanted.record_search_outcome(want, "all_filtered", 0, refusals=refused)
    world.store.wanted.set_status(want, "pending")
    (view,) = world.follows.read_follows(actor(ALICE))
    assert view.refused_by_profile == 1, "out: searched at once"
    world.store.follow.set_release(row, release_date="2999-01-01", unreleased=True, read_at=NOW)
    (view,) = world.follows.read_follows(actor(ALICE))
    assert view.refused_by_profile == 0

    world.follows.set_profile(actor(ALICE), film, ChosenProfile(override=DISC))

    assert world.primes() == []
    assert _due(world, want) == [True]


def test_who_pilots_every_acquisition_sets_no_floor_for_one_it_did_not_ask_for(world: FollowWorld) -> None:
    """A floor is one requester's own; the override is the acquisition's. Refused, nothing of the write stands."""
    _follow(world)

    with pytest.raises(AppNotFound):  # she pilots every acquisition, and reads no other's
        world.follows.set_profile(actor(CAROL), SHOW, ChosenProfile(floor=QualityFloor.P1080, override=DISC))

    (view,) = world.follows.read_follows(actor(ALICE))
    assert (view.quality, view.profile_override) == (None, NOTHING)
