"""``askReplacement``: a film the library holds asked again, the held copy replaced at its filing (row 1012).

One acquire transaction writes the whole ask: the follow created or joined, its replacement flag raised, its
movie want open and the held copy's hashes in its ``tried_hashes``. The flag lives as long as the replacement:
removing the follow ends it only when its want holds no torrent. A show is refused before anything is
written, so is a film the library does not hold.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import pytest

from personalscraper.acquire._pass_gates import resolve_effective_profile
from personalscraper.acquire.desired import (
    HeldCopy,
    ProfileOverride,
    QualityProfile,
    held_copy_of,
    quality_profile_from_json,
)
from personalscraper.acquire.domain import SeedObligation, WantedItem
from personalscraper.acquire.events import AcquisitionChanged, SeriesFollowed
from personalscraper.acquire.refusals import RefusalCause, SearchRefusals
from personalscraper.app.acquisition.follows import ChosenProfile
from personalscraper.app.acquisition.held_films import HeldFilm
from personalscraper.app.acquisition.model import AcquisitionKey, QualityFloor
from personalscraper.app.acquisition.owned_copy import ProfileInForce
from personalscraper.app.errors import AppConflict, AppForbidden, AppUnavailable, RefusalCode
from tests.fixtures.acquire_rows import file_journey
from tests.unit.app.acquisition.follow_world import ALICE, GRACE, HEIDI, NOW, FollowWorld, actor

FILM = AcquisitionKey.parse("tmdb:603")
FOLDER = Path("/library/disk1/Films/Film (1999)")
HELD_HASH = "a" * 40
FILED_HASH = "b" * 40


@pytest.fixture
def world(tmp_path: Path) -> Iterator[FollowWorld]:
    """A world whose library holds the film in one readable folder.

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The world.
    """
    built = FollowWorld(tmp_path)
    built.held_films.films["tmdb:603"] = HeldFilm(folders=(FOLDER,), disk_readable=True)
    try:
        yield built
    finally:
        built.close()


def _ask(world: FollowWorld, account=GRACE) -> None:  # type: ignore[no-untyped-def]
    """Ask the film's replacement as an account, the year given (no provider read).

    Args:
        world: The world.
        account: Who asks.
    """
    world.follows.ask_replacement(actor(account), FILM, title="Film", year=1999)


def _follow_id(world: FollowWorld) -> int:
    """The film's one follow row.

    Args:
        world: The world.

    Returns:
        Its id.
    """
    rows = world.store.follow.find_all_by_ref(FILM.ref(), kind="movie")
    assert len(rows) == 1 and rows[0].id is not None
    return rows[0].id


def _want(world: FollowWorld, followed_id: int) -> WantedItem:
    """The follow's one movie want, read whole.

    Args:
        world: The world.
        followed_id: The follow.

    Returns:
        The want, its ``tried_hashes`` read.
    """
    wants = world.store.wanted.list_for_followed(followed_id, kind="movie")
    assert len(wants) == 1 and wants[0].id is not None
    found = world.store.wanted.get(wants[0].id)
    assert found is not None
    return found


def _file_the_copy(world: FollowWorld) -> None:
    """Record the held copy's releases: one provenance filing and one obligation row under its folder."""
    world.store.provenance.upsert_grab(HELD_HASH, followed_id=None, media_ref=FILM.ref(), kind="movie", grabbed_at=1)
    file_journey(world.store, HELD_HASH, dispatch_path=str(FOLDER), dispatched_at=2)
    world.store.seed.add(
        SeedObligation(
            info_hash=FILED_HASH,
            source_tracker="tracker-a",
            min_seed_time_s=0,
            min_ratio=1.0,
            added_at=1,
            dispatched_path=str(FOLDER / "Film.mkv"),
        )
    )


class TestTheAsk:
    """The ask writes the follow, the flag, the want and the held hashes, in one transaction."""

    def test_the_ask_writes_the_want_the_flag_and_the_held_hashes(self, world: FollowWorld) -> None:
        """REGRESSION (row 1012): asking a replacement WRITES the film's want, the copy held excluded."""
        _file_the_copy(world)

        _ask(world)

        followed_id = _follow_id(world)
        assert world.row(followed_id).replace_owned is True
        want = _want(world, followed_id)
        assert want.status == "pending" and want.trigger == "manual"
        assert want.tried_hashes == (HELD_HASH, FILED_HASH)
        assert set(world.requesters(followed_id)) == {GRACE}

    def test_a_copy_with_no_known_hash_is_accepted_with_nothing_tried(self, world: FollowWorld) -> None:
        """CONDITION 5: a copy no record names (dropped by hand) is still replaced; ``tried`` stays empty."""
        _ask(world)

        want = _want(world, _follow_id(world))
        assert want.tried_hashes == ()
        assert world.row(_follow_id(world)).replace_owned is True

    def test_a_copy_on_a_disk_not_mounted_is_accepted(self, world: FollowWorld) -> None:
        """A copy whose disk does not answer is still held: the ask is accepted, the filing waits for the disk."""
        world.held_films.films["tmdb:603"] = HeldFilm(folders=(FOLDER,), disk_readable=False)

        _ask(world)

        assert world.row(_follow_id(world)).replace_owned is True

    def test_asked_while_a_replacement_stands_it_is_refused_and_changes_nothing(self, world: FollowWorld) -> None:
        """``replacement.already_asked`` (409): one replacement at a time, whoever asks; the first ask is untouched."""
        _ask(world, GRACE)
        followed_id = _follow_id(world)

        for account in (GRACE, HEIDI):
            with pytest.raises(AppConflict) as refusal:
                _ask(world, account)
            assert refusal.value.code is RefusalCode.REPLACEMENT_ALREADY_ASKED

        assert len(world.store.wanted.list_for_followed(followed_id, kind="movie")) == 1
        assert set(world.requesters(followed_id)) == {GRACE}
        assert world.row(followed_id).replace_owned is True

    def test_an_ended_replacement_can_be_asked_again(self, world: FollowWorld) -> None:
        """Once the flag is lowered (the replacement ended), the film is asked again: a requester already there.

        A new requester is a follow taken (``SeriesFollowed``); an account asking again changed its acquisition only.
        """
        events: list[object] = []
        world.bus.subscribe(SeriesFollowed, events.append)
        world.bus.subscribe(AcquisitionChanged, events.append)
        _ask(world, GRACE)
        world.store.follow.clear_replace_owned(_follow_id(world))

        _ask(world, GRACE)

        assert world.row(_follow_id(world)).replace_owned is True
        assert [type(one) for one in events] == [SeriesFollowed, AcquisitionChanged]

    def test_an_abandoned_want_is_reopened(self, world: FollowWorld) -> None:
        """The film's want that aged out is reopened with a fresh clock, not doubled."""
        followed_id = world.legacy_follow(FILM.ref(), kind="movie", title="Film")
        wid = world.store.wanted.add(
            WantedItem(media_ref=FILM.ref(), kind="movie", status="abandoned", enqueued_at=1, followed_id=followed_id)
        )

        _ask(world)

        assert _follow_id(world) == followed_id
        want = _want(world, followed_id)
        assert want.id == wid and want.status == "pending" and want.enqueued_at == NOW

    def test_an_open_want_is_kept_as_it_is(self, world: FollowWorld) -> None:
        """A want already waiting stays the one the replacement runs on."""
        followed_id = world.legacy_follow(FILM.ref(), kind="movie", title="Film")
        wid = world.store.wanted.add(
            WantedItem(media_ref=FILM.ref(), kind="movie", status="pending", enqueued_at=5, followed_id=followed_id)
        )

        _ask(world)

        want = _want(world, followed_id)
        assert want.id == wid and want.enqueued_at == 5


class TestTheHeldCopysFacts:
    """The request carries what the library knows of the copy in place: the floor the engine reads."""

    def test_the_want_carries_the_held_copys_facts(self, world: FollowWorld) -> None:
        """Resolution, source and size are written in the want's criteria, in the ask's transaction."""
        world.held_films.films["tmdb:603"] = HeldFilm(
            folders=(FOLDER,), disk_readable=True, quality="1080p", source="WEB-DL", size_bytes=8_000_000_000
        )

        _ask(world)

        want = _want(world, _follow_id(world))
        assert held_copy_of(want.criteria_json) == HeldCopy(
            resolution="1080p", source="WEB-DL", size_bytes=8_000_000_000
        )

    def test_the_follow_says_which_copy_a_replacement_is_compared_with(self, world: FollowWorld) -> None:
        """A preference may take a lower version: the profile's page names the one held."""
        world.held_films.films["tmdb:603"] = HeldFilm(
            folders=(FOLDER,), disk_readable=True, quality="2160p", source="BluRay", size_bytes=8_000_000_000
        )

        _ask(world)

        (view,) = world.follows.read_follows(actor(GRACE))
        assert view.replaced_copy == HeldCopy(resolution="2160p", source="BluRay", size_bytes=8_000_000_000)

    def test_a_copy_of_unknown_quality_is_carried_as_unknown(self, world: FollowWorld) -> None:
        """No stream read: the want says so, and the engine sets no floor (the person confirmed knowing it)."""
        _ask(world)

        held = held_copy_of(_want(world, _follow_id(world)).criteria_json)
        assert held is not None and held.known is False

    def test_a_reopened_want_takes_the_facts(self, world: FollowWorld) -> None:
        """An abandoned want reopened for the replacement carries the floor like a new one."""
        world.held_films.films["tmdb:603"] = HeldFilm(folders=(FOLDER,), disk_readable=True, quality="2160p")
        followed_id = world.legacy_follow(FILM.ref(), kind="movie", title="Film")
        world.store.wanted.add(
            WantedItem(media_ref=FILM.ref(), kind="movie", status="abandoned", enqueued_at=1, followed_id=followed_id)
        )

        _ask(world)

        held = held_copy_of(_want(world, followed_id).criteria_json)
        assert held is not None and held.resolution == "2160p"

    def test_an_open_want_kept_takes_the_facts(self, world: FollowWorld) -> None:
        """A want already waiting becomes the replacement's: it carries the floor from the ask on."""
        world.held_films.films["tmdb:603"] = HeldFilm(folders=(FOLDER,), disk_readable=True, quality="720p")
        followed_id = world.legacy_follow(FILM.ref(), kind="movie", title="Film")
        world.store.wanted.add(
            WantedItem(media_ref=FILM.ref(), kind="movie", status="pending", enqueued_at=5, followed_id=followed_id)
        )

        _ask(world)

        held = held_copy_of(_want(world, followed_id).criteria_json)
        assert held is not None and held.resolution == "720p"


class TestAWantWhoseReleaseIsTheCopyInPlace:
    """The film was just filed by its follow: its want is still open, holding the hash of the copy in place."""

    def test_it_is_closed_and_a_new_want_runs_the_replacement(self, world: FollowWorld) -> None:
        """Kept, the want would read « landed » at the next sweep: nothing searched, nothing replaced."""
        followed_id = world.legacy_follow(FILM.ref(), kind="movie", title="Film")
        first = world.store.wanted.add(
            WantedItem(media_ref=FILM.ref(), kind="movie", status="pending", enqueued_at=1, followed_id=followed_id)
        )
        assert world.store.wanted.mark_grabbed(first, HELD_HASH)
        world.store.provenance.upsert_grab(
            HELD_HASH, followed_id=followed_id, media_ref=FILM.ref(), kind="movie", grabbed_at=1
        )
        file_journey(world.store, HELD_HASH, dispatch_path=str(FOLDER), dispatched_at=2)

        _ask(world)

        wants = {one.id: one for one in world.store.wanted.list_for_followed(followed_id, kind="movie")}
        assert wants[first].status == "done"
        (second,) = [one for wid, one in wants.items() if wid != first]
        assert second.id is not None
        fresh = world.store.wanted.get(second.id)
        assert fresh is not None and fresh.status == "pending" and fresh.grabbed_hash is None
        assert fresh.trigger == "manual" and fresh.tried_hashes == (HELD_HASH,)
        assert world.row(followed_id).replace_owned is True

    def test_a_want_whose_torrent_is_in_flight_is_kept(self, world: FollowWorld) -> None:
        """A release still downloading is no copy in place: the want stays the replacement's."""
        followed_id = world.legacy_follow(FILM.ref(), kind="movie", title="Film")
        first = world.store.wanted.add(
            WantedItem(media_ref=FILM.ref(), kind="movie", status="pending", enqueued_at=1, followed_id=followed_id)
        )
        assert world.store.wanted.mark_grabbed(first, "c" * 40)

        _ask(world)

        want = _want(world, followed_id)
        assert want.id == first and want.status == "grabbed"


class TestTheRead:
    """« Suivis » reads the replacement: ``replacing``, and the film not owned on its old copy."""

    def test_the_follow_reads_replacing_and_not_owned_on_the_old_copy(self, world: FollowWorld) -> None:
        """The library holds the film: under a replacement it reads as a film still wanted (the one predicate)."""
        world.ownership.movies = True
        _ask(world)
        world.settle_all()
        replacing = world.follows.read_follows(actor(GRACE))
        world.store.follow.clear_replace_owned(_follow_id(world))
        ended = world.follows.read_follows(actor(GRACE))

        assert [view.replacing for view in replacing] == [True]
        assert [view.replacing for view in ended] == [False]
        assert replacing[0].status != ended[0].status, "the old copy held must not read the film owned"

    def test_a_film_with_no_replacement_reads_no_replacing(self, world: FollowWorld) -> None:
        """A film followed by createFollow reads ``replacing`` false."""
        world.follows.create(actor(GRACE), FILM, title="Film", kind="movie", year=1999)

        assert [view.replacing for view in world.follows.read_follows(actor(GRACE))] == [False]


class TestRefusals:
    """What the ask refuses, and that a refusal writes nothing."""

    def test_a_film_the_library_does_not_hold_is_refused_and_nothing_is_written(self, world: FollowWorld) -> None:
        """``replacement.not_held`` (409): no follow, no want."""
        world.held_films.films.clear()

        with pytest.raises(AppConflict) as refusal:
            _ask(world)

        assert refusal.value.code is RefusalCode.REPLACEMENT_NOT_HELD
        assert refusal.value.status == 409
        assert world.store.follow.list_all() == []

    def test_an_unreadable_library_is_ownership_unknown_and_nothing_is_written(self, world: FollowWorld) -> None:
        """``replacement.ownership_unknown`` (503): the held copy cannot be known, nothing is asked."""
        world.held_films.unreadable = True

        with pytest.raises(AppUnavailable) as refusal:
            _ask(world)

        assert refusal.value.code is RefusalCode.REPLACEMENT_OWNERSHIP_UNKNOWN
        assert refusal.value.status == 503
        assert world.store.follow.list_all() == []

    def test_an_actor_without_library_delete_is_refused(self, world: FollowWorld) -> None:
        """``right.missing``: replacing deletes the copy held, the right is ``library.delete`` (auditor's Q1)."""
        with pytest.raises(AppForbidden):
            _ask(world, ALICE)

        assert world.store.follow.list_all() == []

    def test_a_failure_inside_the_transaction_writes_nothing(self, world: FollowWorld) -> None:
        """The ask is one transaction: a want that cannot be written leaves no follow and no flag."""
        with (
            patch.object(type(world.store.wanted), "add", side_effect=RuntimeError("disk full")),
            pytest.raises(RuntimeError),
        ):
            _ask(world)

        assert world.store.follow.list_all() == []


class TestRemovalEnds:
    """Removing the follow ends the replacement only when its want holds no torrent."""

    def test_removing_the_follow_with_no_torrent_abandons_the_want_and_lowers_the_flag(
        self, world: FollowWorld
    ) -> None:
        """END 2: the want abandoned and the flag lowered, in the removal's transaction."""
        _ask(world)
        followed_id = _follow_id(world)

        world.follows.remove(actor(GRACE), FILM)

        assert world.row(followed_id).replace_owned is False
        assert _want(world, followed_id).status == "abandoned"

    def test_removing_the_follow_with_a_torrent_in_flight_keeps_both(self, world: FollowWorld) -> None:
        """A torrent in flight still lands and replaces the copy: the flag and the want stay."""
        _ask(world)
        followed_id = _follow_id(world)
        wid = _want(world, followed_id).id
        assert wid is not None
        world.store.wanted.set_status(wid, "searching")
        assert world.store.wanted.mark_grabbed(wid, "c" * 40)

        world.follows.remove(actor(GRACE), FILM)

        assert world.row(followed_id).replace_owned is True
        assert _want(world, followed_id).status == "grabbed"

    def test_one_of_two_leaving_ends_nothing(self, world: FollowWorld) -> None:
        """The follow stands for the other requester: the replacement goes on."""
        _ask(world, GRACE)
        world.follows.create(actor(HEIDI), FILM, title="Film", kind="movie", year=1999)
        followed_id = _follow_id(world)

        world.follows.remove(actor(GRACE), FILM)

        assert world.row(followed_id).replace_owned is True
        assert _want(world, followed_id).status == "pending"


LOWER_FIRST = {"resolution": "720p"}
SHOWN = ProfileInForce(override=ProfileOverride(prefers=LOWER_FIRST))


class TestWhatAReplacementMayLower:
    """Fixed when it is confirmed, by who may delete from the library; no later profile lets another copy replace."""

    @staticmethod
    def _asked(world: FollowWorld, confirmed: ProfileInForce | None = None) -> int:
        """Ask the replacement of a held 2160p.

        Args:
            world: The world.
            confirmed: What the confirmation showed.

        Returns:
            The follow's row.
        """
        world.held_films.films["tmdb:603"] = HeldFilm(
            folders=(FOLDER,), disk_readable=True, quality="2160p", source="BluRay"
        )
        world.follows.ask_replacement(actor(GRACE), FILM, title="Film", year=1999, confirmed=confirmed)
        world.settle_all()
        return _follow_id(world)

    @staticmethod
    def _prefers(world: FollowWorld, followed_id: int) -> dict[str, str]:
        """What the engine puts first for the replacement, as every pass resolves it.

        Args:
            world: The world.
            followed_id: The follow.

        Returns:
            The preferences.
        """
        return dict(resolve_effective_profile(world.store, _want(world, followed_id)).scoring.prefers)

    def test_an_account_that_joins_and_prefers_a_lower_version_confirms_nothing(self, world: FollowWorld) -> None:
        """REGRESSION: with no right to delete, « 720p first » let the engine replace the 2160p by a 720p."""
        followed_id = self._asked(world)
        world.follows.create(actor(ALICE), FILM, title="Film", kind="movie", year=1999)

        world.follows.set_profile(
            actor(ALICE), FILM, ChosenProfile(override=ProfileOverride(prefers={**LOWER_FIRST, "codec": "x265"}))
        )

        assert self._prefers(world, followed_id) == {}

    def test_the_confirmation_that_showed_it_lets_it(self, world: FollowWorld) -> None:
        """Shown and confirmed: compared under it, until the film puts something else first."""
        world.follows.create(actor(GRACE), FILM, title="Film", kind="movie", year=1999)
        world.follows.set_profile(actor(GRACE), FILM, ChosenProfile(override=ProfileOverride(prefers=LOWER_FIRST)))

        followed_id = self._asked(world, SHOWN)
        assert self._prefers(world, followed_id) == LOWER_FIRST

        both = {**LOWER_FIRST, "source": "HDTV"}
        world.follows.set_profile(actor(GRACE), FILM, ChosenProfile(override=ProfileOverride(prefers=both)))
        assert self._prefers(world, followed_id) == {}

    def test_a_confirmation_that_read_no_profile_lets_nothing_lower(self, world: FollowWorld) -> None:
        """The dialog could not read what the film puts first: nothing lower was confirmed."""
        world.follows.create(actor(GRACE), FILM, title="Film", kind="movie", year=1999)
        world.follows.set_profile(actor(GRACE), FILM, ChosenProfile(override=ProfileOverride(prefers=LOWER_FIRST)))

        assert self._prefers(world, self._asked(world)) == {}

    def test_confirmed_again_it_is_compared_under_the_new_preference(self, world: FollowWorld) -> None:
        """The second ask is taken once, for what stands and no other, and what was refused is searched again."""
        followed_id = self._asked(world)
        world.follows.set_profile(actor(GRACE), FILM, ChosenProfile(override=ProfileOverride(prefers=LOWER_FIRST)))
        want = _want(world, followed_id)
        assert want.id is not None
        world.store.wanted.claim_for_search(want.id, NOW - 60)
        world.store.wanted.record_search_outcome(
            want.id, "all_filtered", 0, refusals=SearchRefusals(raw=1, causes={RefusalCause.NOT_BETTER: 1})
        )
        world.store.wanted.set_status(want.id, "pending")
        for shown in (None, ProfileInForce(), replace(SHOWN, floor=QualityFloor.P1080)):
            with pytest.raises(AppConflict):
                world.follows.ask_replacement(actor(GRACE), FILM, title="Film", year=1999, confirmed=shown)

        world.follows.ask_replacement(actor(GRACE), FILM, title="Film", year=1999, confirmed=SHOWN)

        assert self._prefers(world, followed_id) == LOWER_FIRST
        assert _want(world, followed_id).last_search_at is None
        assert world.primes() == [followed_id]
        with pytest.raises(AppConflict):
            world.follows.ask_replacement(actor(GRACE), FILM, title="Film", year=1999, confirmed=SHOWN)

    def test_only_who_may_delete_confirms_again(self, world: FollowWorld) -> None:
        """The right is the first ask's."""
        self._asked(world)
        world.follows.create(actor(ALICE), FILM, title="Film", kind="movie", year=1999)
        world.follows.set_profile(actor(ALICE), FILM, ChosenProfile(override=ProfileOverride(prefers=LOWER_FIRST)))

        with pytest.raises(AppForbidden):
            world.follows.ask_replacement(actor(ALICE), FILM, title="Film", year=1999, confirmed=SHOWN)

    def test_a_release_already_taken_is_past_confirming(self, world: FollowWorld) -> None:
        """Its torrent is in flight: the second ask is refused as ever."""
        followed_id = self._asked(world)
        world.follows.set_profile(actor(GRACE), FILM, ChosenProfile(override=ProfileOverride(prefers=LOWER_FIRST)))
        want = _want(world, followed_id)
        assert want.id is not None
        world.grabbed(want.id, "c" * 40)

        with pytest.raises(AppConflict):
            world.follows.ask_replacement(actor(GRACE), FILM, title="Film", year=1999, confirmed=SHOWN)

    @pytest.mark.parametrize(
        "changed",
        [
            ChosenProfile(override=ProfileOverride(sources=frozenset({"DVDRip"}))),
            ChosenProfile(floor=QualityFloor.P720),
            ChosenProfile(subtitles_accepted=True),
        ],
        ids=["kept-lists", "floor", "exception"],
    )
    def test_whatever_part_changes_it_is_to_confirm_again_whole(
        self, world: FollowWorld, changed: ChosenProfile
    ) -> None:
        """REGRESSION: only the preferences were fixed; « DVDRip only », set by who may not delete, was applied."""
        followed_id = self._asked(world, ProfileInForce())
        (view,) = world.follows.read_follows(actor(GRACE))
        assert view.replacement_confirmable is False
        world.follows.create(actor(ALICE), FILM, title="Film", kind="movie", year=1999)

        world.follows.set_profile(actor(ALICE), FILM, changed)

        (view,) = world.follows.read_follows(actor(GRACE))
        assert view.replacement_confirmable is True
        assert view.replaced_copy is not None and view.replaced_copy.confirmed == QualityProfile()
        assert resolve_effective_profile(world.store, _want(world, followed_id)).confirmed == QualityProfile()

        row = world.row(followed_id)
        now = quality_profile_from_json(row.quality_profile_json)
        world.follows.ask_replacement(actor(GRACE), FILM, title="Film", year=1999, confirmed=ProfileInForce.of(now))

        assert resolve_effective_profile(world.store, _want(world, followed_id)) == now != QualityProfile()

    def test_a_profile_moved_since_it_was_shown_is_not_confirmed(self, world: FollowWorld) -> None:
        """Changed between the dialog and the tap: nobody read the one in force, the plain one is confirmed."""
        world.follows.create(actor(ALICE), FILM, title="Film", kind="movie", year=1999)
        world.follows.set_profile(
            actor(ALICE), FILM, ChosenProfile(override=ProfileOverride(sources=frozenset({"DVDRip"})))
        )

        followed_id = self._asked(world, ProfileInForce())

        assert resolve_effective_profile(world.store, _want(world, followed_id)).confirmed == QualityProfile()
        (view,) = world.follows.read_follows(actor(GRACE))
        assert view.replacement_confirmable is True
