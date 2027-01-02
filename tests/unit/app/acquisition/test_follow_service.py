"""``FollowService``: the follows' use cases on a real acquire store, ``app.db`` and supervisor queue (K3 P7).

A follow is one row shared by its requesters: a second ask joins, the last leaving removes it softly,
``restore`` puts it back as it was. What the requesters put in force is projected on the row the engine
reads (``min_resolution``, ``active``). Reads are filtered by membership unless the reader holds
``acquisition.see.others`` — ``acquisition.pilot.any`` is the acts' scope, not the reads'. A write that
starts a follow taking work asks the supervisor for one ``prime`` of it; the ask never breaks the write.
"""

from __future__ import annotations

import contextlib
import dataclasses
import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest

from personalscraper.acquire._filters import apply_hard_filters
from personalscraper.acquire._requester_store import _RequesterSubStore
from personalscraper.acquire.cadence import Cadence, CadenceTier
from personalscraper.acquire.catalogue import CatalogueEpisode, CatalogueStore
from personalscraper.acquire.desired import quality_profile_from_json
from personalscraper.acquire.domain import FollowRequester, WantedItem
from personalscraper.acquire.events import AcquisitionChanged, SeriesFollowed, SeriesUnfollowed, WantedAbandoned
from personalscraper.acquire.obligations import DEFAULT_CONFIRM_ABSENT_AFTER_S
from personalscraper.acquire.reconcile import ABSENT_SINCE
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.events import AccountRightsChanged, RightsChangeCause
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.accounts.rights import Right
from personalscraper.app.acquisition.follow_repository import FollowRepository
from personalscraper.app.acquisition.follows import (
    PAUSED_STATUS,
    AskCounts,
    ChosenProfile,
    FollowService,
    RefusalCause,
    RefusedSearch,
    SearchRefusals,
    account_rights,
    reproject_before_detection,
)
from personalscraper.app.acquisition.model import AcquisitionKey, QualityFloor
from personalscraper.app.errors import AppConflict, AppForbidden, AppNotFound, AppRefusal, AppUnavailable, RefusalCode
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.model import AcquisitionJob, JobKind, RunTrigger, Settlement
from personalscraper.conf.models.config import Config
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.units import ByteSize
from tests.conftest import LoggedEvents
from tests.fixtures.acquire_rows import cadence_json, remove_follow_row
from tests.unit.app.acquisition.follow_world import (
    ACCOUNTS,
    ALICE,
    BOB,
    CAROL,
    DAVE,
    ERIN,
    FRANK,
    MEMBER,
    MEMBER_RIGHTS,
    NO_CEILING,
    NOW,
    OWNER,
    READ_ONLY,
    SEER,
    SYSTEM,
    TODAY,
    FollowWorld,
    actor,
)

SHOW = AcquisitionKey.parse("tvdb:81189")
FILM = AcquisitionKey.parse("tmdb:603")
#: How long before a day's or a week's gap has passed a row is due (``acquire.cadence``).
EARLY = 3_600


@pytest.fixture
def world(tmp_path: Path) -> Iterator[FollowWorld]:
    """A world with an empty acquire store, the seeded roster and an empty queue.

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The world.
    """
    built = FollowWorld(tmp_path)
    try:
        yield built
    finally:
        built.close()


def _create(world: FollowWorld, account: AccountId, key: AcquisitionKey = SHOW) -> int:
    """Follow a medium as an account and return the follow's row.

    Args:
        world: The world.
        account: Who follows.
        key: The medium.

    Returns:
        The row.
    """
    world.follows.create(actor(account), key, title="Breaking Bad", kind="show", year=2008)
    rows = world.store.follow.find_all_by_ref(key.ref(), kind="show")
    assert len(rows) == 1
    assert rows[0].id is not None
    return rows[0].id


def _code(refusal: pytest.ExceptionInfo[AppRefusal]) -> RefusalCode | None:
    """The code a refusal carries.

    Args:
        refusal: The caught refusal.

    Returns:
        Its code.
    """
    return refusal.value.code


class TestRequesters:
    """One follow, several requesters: join, leave, restore."""

    def test_two_accounts_creating_make_one_follow_with_two_requesters(self, world: FollowWorld) -> None:
        """A second ask joins: one row, both accounts among its requesters (DOIT-4)."""
        first = _create(world, ALICE)
        second = _create(world, BOB)

        assert first == second
        assert len(world.store.follow.list_all()) == 1
        assert set(world.requesters(first)) == {ALICE, BOB}

    def test_one_of_two_leaving_keeps_the_follow_for_the_other(self, world: FollowWorld) -> None:
        """The leaving account goes; the follow stands for the one left."""
        row = _create(world, ALICE)
        _create(world, BOB)

        world.follows.remove(actor(ALICE), SHOW)

        assert set(world.requesters(row)) == {BOB}
        assert world.row(row).removed_at is None
        assert world.row(row).active is True

    def test_the_last_leaving_removes_softly_and_restore_puts_it_back_as_it_was(self, world: FollowWorld) -> None:
        """The last leaving removes the follow, row and history kept; restore answers the same ``addedAt``."""
        row = _create(world, ALICE)
        created = world.row(row)

        world.clock += 3600
        world.follows.remove(actor(ALICE), SHOW)

        removed = world.row(row)
        assert removed.removed_at == NOW + 3600
        assert removed.active is False
        assert world.follows.read_follows(actor(ALICE)) == []

        world.clock += 3600
        restored = world.follows.restore(actor(ALICE), SHOW)

        assert restored.added_at == created.added_at
        assert world.row(row).removed_at is None
        assert world.row(row).active is True
        assert set(world.requesters(row)) == {ALICE}

    def test_a_removal_closes_the_asks_that_hold_no_torrent_and_keeps_those_in_flight(self, world: FollowWorld) -> None:
        """The last leaving abandons the waiting rows; a row holding a torrent, or a search running, goes on.

        A removed follow's open rows were kept, skipped by every pass and listed on no screen: asks nothing
        would ever answer nor show (row 921). The download a row holds is still on its way, and is kept.
        """
        row = _create(world, ALICE)
        waiting = world.searched_row(row, 1, last_search_at=NOW - 3_600, outcome="no_candidates")
        found = world.searched_row(row, 2, last_search_at=NOW - 3_600, status="available", outcome="available")
        searching = world.searched_row(row, 3, last_search_at=NOW - 60, status="searching")
        grabbed = world.searched_row(row, 4, last_search_at=NOW - 3_600, status="grabbed")
        # A row reset to « à récupérer » while its torrent is still on it: the torrent is in flight.
        holding = world.searched_row(row, 5, last_search_at=NOW - 60, status="searching")
        assert world.store.wanted.record_grab_intent(holding, "a" * 40)
        world.store.wanted.set_status(holding, "available")
        abandoned: list[WantedAbandoned] = []
        world.bus.subscribe(WantedAbandoned, abandoned.append)

        world.follows.remove(actor(ALICE), SHOW)

        assert [world.status(one) for one in (waiting, found, searching, grabbed, holding)] == [
            "abandoned",
            "abandoned",
            "searching",
            "grabbed",
            "available",
        ]
        # Each row closed leaves the queue aloud, as a row any other path gives up does.
        assert [one.reason for one in abandoned] == ["follow_removed", "follow_removed"]

    def test_one_of_two_leaving_closes_no_ask(self, world: FollowWorld) -> None:
        """The follow stands for the one left: its asks go on."""
        row = _create(world, ALICE)
        _create(world, BOB)
        waiting = world.searched_row(row, 1, last_search_at=NOW - 3_600, outcome="no_candidates")

        world.follows.remove(actor(ALICE), SHOW)

        assert world.status(waiting) == "pending"

    def test_restore_with_nothing_removed_is_refused(self, world: FollowWorld) -> None:
        """Nothing under the key, or the actor already asking: ``follow.not_restorable``."""
        with pytest.raises(AppNotFound) as nothing:
            world.follows.restore(actor(ALICE), SHOW)
        _create(world, ALICE)
        with pytest.raises(AppNotFound) as standing:
            world.follows.restore(actor(ALICE), SHOW)

        assert _code(nothing) is RefusalCode.FOLLOW_NOT_RESTORABLE
        assert _code(standing) is RefusalCode.FOLLOW_NOT_RESTORABLE

    def test_removing_a_follow_not_asked_for_is_refused(self, world: FollowWorld) -> None:
        """An own-scoped act on someone else's follow: ``acquisition.not_requester``, nothing written."""
        row = _create(world, ALICE)

        with pytest.raises(AppForbidden) as refused:
            world.follows.remove(actor(BOB, role=SEER), SHOW)

        assert _code(refused) is RefusalCode.ACQUISITION_NOT_REQUESTER
        assert set(world.requesters(row)) == {ALICE}

    def test_an_act_on_nothing_is_not_found(self, world: FollowWorld) -> None:
        """No follow under the key: ``acquisition.not_found``."""
        with pytest.raises(AppNotFound) as refused:
            world.follows.set_pause(actor(ALICE), SHOW, True)

        assert _code(refused) is RefusalCode.ACQUISITION_NOT_FOUND

    def test_two_joins_interleaved_keep_both(self, world: FollowWorld) -> None:
        """Two joins whose loads interleave keep both requesters: the load and the save are serialised.

        The save sets the requesters to the snapshot it was given, so two joins loading the same
        snapshot would each write theirs and lose the other's. The load is slowed so the two overlap.
        """
        row = _create(world, ALICE)
        load = FollowRepository.get

        def slow_get(repository: FollowRepository, *args: object, **kwargs: object) -> object:
            found = load(repository, *args, **kwargs)  # type: ignore[arg-type]
            time.sleep(0.05)
            return found

        errors: list[BaseException] = []

        def join(account: AccountId) -> None:
            try:
                world.follows.create(actor(account), SHOW, title="Breaking Bad", kind="show", year=2008)
            except BaseException as exc:  # pragma: no cover — reported below
                errors.append(exc)

        with patch.object(FollowRepository, "get", slow_get):
            threads = [threading.Thread(target=join, args=(one,)) for one in (BOB, DAVE)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()

        assert errors == []
        assert set(world.requesters(row)) == {ALICE, BOB, DAVE}


class TestAFilmAsked:
    """A film asked is in the queue from the ask."""

    def test_a_film_just_asked_has_its_ask_in_the_queue_before_its_search_runs(self, world: FollowWorld) -> None:
        """Its search waits its turn: with no row until then, « En cours » did not show the film asked."""
        world.follows.create(actor(ALICE), FILM, title="Matrix", kind="movie", year=1999)

        (film,) = world.store.follow.find_all_by_ref(FILM.ref(), kind="movie")
        assert film.id is not None
        rows = world.store.wanted.list_for_followed(film.id, kind="movie")
        assert [(one.status, one.trigger, one.last_search_at) for one in rows] == [("pending", "automatic", None)]

    def test_a_film_asked_by_a_second_account_opens_no_second_ask(self, world: FollowWorld) -> None:
        """One film, one ask, whoever joins it."""
        world.follows.create(actor(ALICE), FILM, title="Matrix", kind="movie", year=1999)
        world.follows.create(actor(BOB), FILM, title="Matrix", kind="movie", year=1999)

        (film,) = world.store.follow.find_all_by_ref(FILM.ref(), kind="movie")
        assert film.id is not None
        assert len(world.store.wanted.list_for_followed(film.id, kind="movie")) == 1


class TestSettings:
    """Quality and pause, and their projection on the row the engine reads."""

    def test_a_setting_by_a_non_requester_is_refused(self, world: FollowWorld) -> None:
        """``setAcquisitionProfile`` on a follow the actor did not ask for: ``acquisition.not_requester``."""
        row = _create(world, ALICE)

        with pytest.raises(AppForbidden) as refused:
            world.follows.set_profile(actor(BOB, role=SEER), SHOW, ChosenProfile(floor=QualityFloor.P2160))

        assert _code(refused) is RefusalCode.ACQUISITION_NOT_REQUESTER
        assert world.profile_floor(row) is None

    def test_the_projection_follows_each_write(self, world: FollowWorld) -> None:
        """The highest floor among the holders, and the pause when every holder paused, are on the row."""
        row = _create(world, ALICE)
        _create(world, BOB)
        world.settle_all()

        world.follows.set_profile(actor(ALICE), SHOW, ChosenProfile(floor=QualityFloor.P1080))
        assert world.profile_floor(row) == 1080
        world.follows.set_profile(actor(BOB), SHOW, ChosenProfile(floor=QualityFloor.P2160))
        assert world.profile_floor(row) == 2160
        world.follows.set_profile(actor(BOB), SHOW, ChosenProfile(floor=None))
        assert world.profile_floor(row) == 1080

        world.follows.set_pause(actor(ALICE), SHOW, True)
        assert world.row(row).active is True
        view = world.follows.set_pause(actor(BOB), SHOW, True)
        assert world.row(row).active is False
        assert (view.paused, view.own_paused, view.status) == (True, True, "disabled")

    def test_the_generic_pause_on_a_shared_follow_is_refused(self, world: FollowWorld) -> None:
        """``updateFollow`` by a co-requester: ``acquisition.follow_shared``, nothing paused."""
        row = _create(world, ALICE)
        _create(world, BOB)

        with pytest.raises(AppForbidden) as refused:
            world.follows.set_status(actor(ALICE), SHOW, "disabled")

        assert _code(refused) is RefusalCode.ACQUISITION_FOLLOW_SHARED
        assert world.row(row).active is True

    def test_the_generic_pause_of_a_sole_requester_is_its_own(self, world: FollowWorld) -> None:
        """On a follow only the actor asked for, ``updateFollow`` sets the actor's pause."""
        row = _create(world, ALICE)

        world.follows.set_status(actor(ALICE), SHOW, "disabled")

        assert world.requesters(row)[ALICE][2] is True
        assert world.row(row).active is False

    def test_a_pilot_any_holder_pauses_the_whole_follow(self, world: FollowWorld) -> None:
        """``acquisition.pilot.any`` lifts the shared refusal: every requester's pause is set."""
        row = _create(world, ALICE)
        _create(world, BOB)

        world.follows.set_status(actor(CAROL), SHOW, "disabled")

        assert {account: paused for account, (_, _, paused) in world.requesters(row).items()} == {
            ALICE: True,
            BOB: True,
        }
        assert world.row(row).active is False

    def test_the_floor_saved_is_the_one_the_search_filters_on(self, world: FollowWorld) -> None:
        """``setAcquisitionProfile`` writes the profile the hard filters read: a release under the floor is refused."""
        row = _create(world, ALICE)

        def release(resolution: str) -> TrackerResult:
            return TrackerResult(
                provider="c411",
                tracker_id=resolution,
                title=f"Le.Verger.Bleu.2020.{resolution}.BluRay.x264-NOGRP",
                size=ByteSize(8_000_000_000),
                seeders=20,
                leechers=0,
                resolution=resolution,
                language=None,
            )

        candidates = [release("720p"), release("1080p")]

        def kept() -> list[TrackerResult]:
            profile = quality_profile_from_json(world.row(row).quality_profile_json)
            return apply_hard_filters(candidates, profile, None, original_language="fr")

        assert kept() == candidates

        world.follows.set_profile(actor(ALICE), SHOW, ChosenProfile(floor=QualityFloor.P1080))

        assert kept() == candidates[1:]

    def test_a_role_losing_the_quality_right_is_reprojected(self, world: FollowWorld) -> None:
        """``AccountRightsChanged``: the floor of a requester whose role lost the right stops counting."""
        bus = EventBus()
        world.follows.subscribe(bus)
        row = _create(world, ALICE)
        world.follows.set_profile(actor(ALICE), SHOW, ChosenProfile(floor=QualityFloor.P2160))
        assert world.profile_floor(row) == 2160

        world.app_store.roles.update_role(
            MEMBER, name=None, rights=MEMBER_RIGHTS - {Right.ACQUISITION_QUALITY_OWN}, now=2.0
        )
        bus.emit(AccountRightsChanged(account_ids=(ALICE, BOB), cause=RightsChangeCause.ROLE_RIGHTS_CHANGED))

        assert world.profile_floor(row) is None
        assert world.requesters(row)[ALICE][1] == 2160  # the setting itself is kept

    def test_a_detection_projects_the_rights_in_force_first(
        self, world: FollowWorld, test_config: Config, tmp_path: Path
    ) -> None:
        """A role's change whose event was lost left the engine on the old settings until a maintenance by hand."""
        row = _create(world, ALICE)
        world.follows.set_profile(actor(ALICE), SHOW, ChosenProfile(floor=QualityFloor.P1080))
        world.app_store.roles.update_role(
            MEMBER, name=None, rights=MEMBER_RIGHTS - {Right.ACQUISITION_QUALITY_OWN}, now=2.0
        )
        assert world.profile_floor(row) == 1080

        with patch("personalscraper.app.store.store.build_app_store", return_value=AppStore(tmp_path / "app.db")):
            reproject_before_detection(test_config, world.store)

        assert world.profile_floor(row) is None

    def test_the_maintenance_reprojection_covers_every_follow(self, world: FollowWorld) -> None:
        """``acquisition-follows-reproject`` re-saves every follow with requesters, legacy ones left alone."""
        row = _create(world, ALICE)
        world.follows.set_profile(actor(ALICE), SHOW, ChosenProfile(floor=QualityFloor.P1080))
        world.legacy_follow(MediaRef(tvdb_id=1))
        world.app_store.roles.update_role(
            MEMBER, name=None, rights=MEMBER_RIGHTS - {Right.ACQUISITION_QUALITY_OWN}, now=2.0
        )

        count = world.follows.reproject(Actor.system(NO_CEILING, account_id=OWNER, name="owner"))

        assert count == 1
        assert world.profile_floor(row) is None


class TestReads:
    """The membership filter of ``readFollows``, and the answer's facts."""

    def test_reads_are_filtered_by_membership_without_see_others(self, world: FollowWorld) -> None:
        """Alice reads hers, Bob nothing, a ``pilot.any`` holder its own only, ``see.others`` every one."""
        _create(world, ALICE)
        world.legacy_follow(MediaRef(tvdb_id=2), title="Legacy")

        assert [view.key for view in world.follows.read_follows(actor(ALICE))] == [SHOW.wire]
        assert world.follows.read_follows(actor(BOB)) == []
        assert world.follows.read_follows(actor(CAROL)) == []
        assert {view.title for view in world.follows.read_follows(actor(DAVE))} == {"Breaking Bad", "Legacy"}

    def test_a_legacy_follow_reads_as_the_owners(self, world: FollowWorld) -> None:
        """A follow with no requester row is the owner's ask (ruling 9)."""
        world.legacy_follow(MediaRef(tvdb_id=2), title="Legacy")

        (view,) = world.follows.read_follows(actor(DAVE))

        assert [one.id for one in view.requesters] == [OWNER]
        assert view.requesters[0].name == "Owner"
        assert (view.own_quality, view.own_paused) == (None, False)

    def test_a_follow_with_no_title_is_never_a_blank_card(self, world: FollowWorld) -> None:
        """An old follow holds no title: its card names it by its id, never by nothing."""
        world.legacy_follow(MediaRef(tvdb_id=2), title="")

        (view,) = world.follows.read_follows(actor(DAVE))

        assert view.title == "tvdb:2"

    def test_the_answer_carries_the_cards_facts(self, world: FollowWorld) -> None:
        """Counts, next air date, searches and the reader's own settings come from the stores."""
        row = _create(world, ALICE)
        world.aired(row, [(1, 1, "2026-01-01"), (1, 2, "2026-01-08"), (1, 3, "2026-12-24")])
        world.ownership.pairs = {(1, 1)}
        world.follows.set_profile(actor(ALICE), SHOW, ChosenProfile(floor=QualityFloor.P1080))

        (view,) = world.follows.read_follows(actor(ALICE))

        assert (view.aired, view.owned, view.next_air_date) == (2, 1, "2026-12-24")
        assert (view.own_quality, view.quality) == (QualityFloor.P1080, QualityFloor.P1080)
        assert view.ids == MediaRef(tvdb_id=81189)
        assert view.searches == 0
        assert view.kind == "show" and view.year == 2008

    def test_an_empty_aired_cache_reads_the_cards_counts_from_the_catalogue(self, world: FollowWorld) -> None:
        """No detect pass yet: the card counts the library catalogue's aired episodes, as the matrix does.

        Before the catalogue was read, such a card read no count and « unverified ». A show in
        neither table still reads so.
        """
        world.legacy_follow(MediaRef(tvdb_id=81189), title="Breaking Bad")
        world.legacy_follow(MediaRef(tvdb_id=2), title="Neither")
        catalogue = CatalogueStore(world.acquire_db)
        try:
            catalogue.replace_show(
                "tvdb",
                "81189",
                "Continuing",
                [
                    CatalogueEpisode(0, 1, date(2025, 12, 1), "Special"),
                    CatalogueEpisode(1, 1, date(2026, 1, 1), None),
                    CatalogueEpisode(1, 2, None, None),
                    CatalogueEpisode(2, 1, date(2026, 11, 1), None),
                    CatalogueEpisode(2, 2, date(2026, 12, 24), None),
                ],
                float(NOW - 50),
            )
        finally:
            catalogue.close()
        world.ownership.pairs = {(1, 1), (2, 1)}

        views = {view.title: view for view in world.follows.read_follows(actor(DAVE))}
        matrix = world.completeness.read(actor(DAVE), SHOW)

        caught_up, neither = views["Breaking Bad"], views["Neither"]
        assert (caught_up.aired, caught_up.owned, caught_up.next_air_date) == (2, 2, "2026-12-24")
        assert caught_up.status == "up_to_date"
        assert (sum(s.total for s in matrix.seasons), sum(s.owned for s in matrix.seasons)) == (2, 2)
        assert (neither.aired, neither.owned, neither.status) == (None, None, "unverified")

    def test_a_queued_prime_reads_verifying(self, world: FollowWorld) -> None:
        """While the follow's prime waits in the queue, its status reads ``verifying``."""
        view = world.follows.create(actor(ALICE), SHOW, title="Breaking Bad", kind="show", year=2008)

        assert view.status == "verifying"

    def test_a_search_asked_reads_verifying_and_says_no_later_date(self, world: FollowWorld) -> None:
        """« Chercher maintenant » said nothing on « Suivis »: the old date stood while the queue said it searched."""
        row = _create(world, ALICE)
        world.settle_all()
        world.searched_row(row, 1, last_search_at=NOW - 3_600)
        world.runs.ask_acquisition(SYSTEM, AcquisitionJob(JobKind.SEARCH, followed_id=row))

        (view,) = world.follows.read_follows(actor(ALICE))

        assert (view.status, view.next_search_at) == ("verifying", None)

    def test_a_search_held_to_other_rows_leaves_the_follow_its_state(self, world: FollowWorld) -> None:
        """A profile changed asks again the rows it made due, and those alone: the rest of the show keeps its date."""
        row = _create(world, ALICE)
        world.settle_all()
        held = world.searched_row(row, 1, last_search_at=NOW - 3_600)
        world.runs.ask_acquisition(SYSTEM, AcquisitionJob(JobKind.PRIME, followed_id=row, wanted_ids=(held + 1,)))

        (view,) = world.follows.read_follows(actor(ALICE))
        world.settle_all()
        world.runs.ask_acquisition(SYSTEM, AcquisitionJob(JobKind.PRIME, followed_id=row, wanted_ids=(held,)))
        (theirs,) = world.follows.read_follows(actor(ALICE))

        assert view.status != "verifying"
        assert view.next_search_at is not None
        # The row a pass is held to waits its turn, whatever its last search said.
        assert (theirs.status, theirs.search_under_way) == ("verifying", "waiting")

    def test_a_release_being_taken_reads_on_its_way(self, world: FollowWorld) -> None:
        """« Suivis » said « À récupérer » for two seconds while « En cours » named the release being taken."""
        row = _create(world, ALICE)
        world.settle_all()
        world.aired(row, [(1, 1, "2008-01-20")])
        world.episode(row, 1, 1, "available")
        (waits,) = world.follows.read_follows(actor(ALICE))
        world.runs.ask_acquisition(SYSTEM, AcquisitionJob(JobKind.GRAB, followed_id=row))

        (taken,) = world.follows.read_follows(actor(ALICE))

        assert (waits.status, taken.status) == ("to_grab", "acquiring")

    def test_a_paused_follow_reads_paused_while_its_prime_is_queued(self, world: FollowWorld) -> None:
        """A prime verifies nothing of a paused follow (no pass takes its rows): its card says paused."""
        world.follows.create(actor(ALICE), SHOW, title="Breaking Bad", kind="show", year=2008)

        paused = world.follows.set_pause(actor(ALICE), SHOW, PAUSED_STATUS)
        (listed,) = world.follows.read_follows(actor(ALICE))

        assert world.primes(), "the prime is still queued: the test would check nothing without it"
        assert (paused.status, listed.status) == (PAUSED_STATUS, PAUSED_STATUS)

    def test_a_request_row_is_no_follow(self, world: FollowWorld) -> None:
        """A one-off request is never listed among the follows."""
        row = world.legacy_follow(MediaRef(tvdb_id=3), title="Request")
        world.store.requesters.save_follow(row, [], removed_at=None, min_resolution=None, active=True, scope="request")

        assert world.follows.read_follows(actor(DAVE)) == []


class TestSearchUnderWay:
    """A follow's ``search_under_way``: said by the follow itself, so no screen reads it off another answer."""

    @staticmethod
    def _admit(world: FollowWorld) -> None:
        """Start every queued acquisition request, as the supervisor admits it."""
        for request in world.runs.queue_view().acquisition_queued:
            request.admit(None, world.clock)
            with world.app_store.immediate():
                world.app_store.runs.save(request)

    def test_a_queued_search_waits_and_an_admitted_one_runs(self, world: FollowWorld) -> None:
        """From the tap to the end: waiting its turn, running, then nothing."""
        view = world.follows.create(actor(ALICE), SHOW, title="Breaking Bad", kind="show", year=2008)
        assert view.search_under_way == "waiting"

        self._admit(world)
        (running,) = world.follows.read_follows(actor(ALICE))
        for request in world.app_store.runs.running():
            request.settle(Settlement.SUCCESS, world.clock)
            with world.app_store.immediate():
                world.app_store.runs.save(request)
        (ended,) = world.follows.read_follows(actor(ALICE))

        assert (running.search_under_way, ended.search_under_way) == ("running", None)

    def test_a_pass_over_every_follow_says_the_one_whose_row_it_searches(self, world: FollowWorld) -> None:
        """The scheduled pass names no follow: the row it holds says it, and no later date is promised."""
        row = _create(world, ALICE)
        world.settle_all()
        world.searched_row(row, 1, last_search_at=NOW - 3_600)
        world.searched_row(row, 2, last_search_at=NOW - 3_600, status="searching")
        (left,) = world.follows.read_follows(actor(ALICE))
        world.runs.ask_acquisition(SYSTEM, AcquisitionJob(JobKind.SEARCH))
        self._admit(world)

        (view,) = world.follows.read_follows(actor(ALICE))

        # A row left « searching » with no pass running is a claim a crash left: nothing searches it.
        assert left.search_under_way is None
        assert (view.search_under_way, view.next_search_at) == ("running", None)

    def test_a_paused_follow_says_no_search(self, world: FollowWorld) -> None:
        """No pass takes its rows, whatever is still queued for it."""
        world.follows.create(actor(ALICE), SHOW, title="Breaking Bad", kind="show", year=2008)

        paused = world.follows.set_pause(actor(ALICE), SHOW, PAUSED_STATUS)

        assert paused.search_under_way is None


class TestNextSearch:
    """A follow's ``next_search_at``: when the pass takes its waiting rows, never the job's next fire (row 611)."""

    def test_it_is_the_earliest_back_off_of_its_waiting_rows(self, world: FollowWorld) -> None:
        """Two searched rows, five days old (the day-apart tier): the follow is searched at the sooner."""
        row = _create(world, ALICE)
        world.settle_all()  # its first pass ended: a follow being searched says no date
        world.searched_row(row, 1, last_search_at=NOW - 3_600)
        world.searched_row(row, 2, last_search_at=NOW - 7_200)

        (view,) = world.follows.read_follows(actor(ALICE))

        assert view.next_search_at == NOW - 7_200 + 86_400 - EARLY

    def test_the_date_said_is_the_pass_that_finds_it_due(self, world: FollowWorld) -> None:
        """The due time is handed to the schedule: the follow says the pass, as the queue's card does."""
        row = _create(world, ALICE)
        world.settle_all()  # its first pass ended: a follow being searched says no date
        world.searched_row(row, 1, last_search_at=NOW - 7_200)
        due = NOW - 7_200 + 86_400 - EARLY
        world.search_fire = lambda asked: int(asked) + 500

        (view,) = world.follows.read_follows(actor(ALICE))

        assert view.next_search_at == due + 500

    def test_a_paused_follow_names_no_date(self, world: FollowWorld) -> None:
        """No pass takes a paused follow's rows: its card promises no search."""
        row = _create(world, ALICE)
        world.settle_all()  # its first pass ended: a follow being searched says no date
        world.searched_row(row, 1, last_search_at=NOW - 7_200)
        world.follows.set_pause(actor(ALICE), SHOW, PAUSED_STATUS)

        (view,) = world.follows.read_follows(actor(ALICE))

        assert (view.status, view.next_search_at) == (PAUSED_STATUS, None)

    def test_the_follows_own_cadence_overrides_the_global_policy(self, world: FollowWorld) -> None:
        """A follow with a ``cadence_json`` is searched by its own tier: a week apart here, a day for the global one."""
        row = _create(world, ALICE)
        world.settle_all()  # its first pass ended: a follow being searched says no date
        weekly = Cadence(tiers=(CadenceTier(86_400 * 30, 7 * 86_400),), cutoff_s=86_400 * 30)
        world.store._ensure_open().execute(  # noqa: SLF001 — no store verb writes a follow's cadence
            "UPDATE followed_series SET cadence_json = ? WHERE id = ?", (cadence_json(weekly), row)
        )
        world.searched_row(row, 1, last_search_at=NOW - 3_600)

        (view,) = world.follows.read_follows(actor(ALICE))

        assert view.next_search_at == NOW - 3_600 + 7 * 86_400 - EARLY

    def test_a_film_just_out_is_named_for_the_day_after_its_last_search(self, world: FollowWorld) -> None:
        """Whatever its own cadence: the queue's card reads the same two facts, and says the same date."""
        world.follows.create(actor(ALICE), FILM, title="Matrix", kind="movie", year=1999)
        world.settle_all()
        (film,) = world.store.follow.find_all_by_ref(FILM.ref(), kind="movie")
        row = film.id
        assert row is not None
        weekly = Cadence(tiers=(CadenceTier(86_400 * 30, 7 * 86_400),), cutoff_s=86_400 * 30)
        world.store._ensure_open().execute(  # noqa: SLF001 — no store verb writes a follow's cadence
            "UPDATE followed_series SET cadence_json = ? WHERE id = ?", (cadence_json(weekly), row)
        )
        world.store._ensure_open().execute("DELETE FROM wanted WHERE followed_id = ?", (row,))  # noqa: SLF001 — idem
        world.store.follow.set_release(
            row, release_date=(TODAY - timedelta(days=40)).isoformat(), unreleased=False, read_at=NOW
        )
        world.store.wanted.add(
            WantedItem(
                media_ref=world.row(row).media_ref,
                kind="movie",
                status="pending",
                enqueued_at=NOW - 100 * 86_400,
                last_search_at=NOW - 3_600,
                followed_id=row,
            )
        )

        (view,) = world.follows.read_follows(actor(ALICE))

        assert view.next_search_at == NOW - 3_600 + 86_400 - EARLY

    def test_a_row_an_outage_left_unsearched_is_named_one_hot_interval_later(self, world: FollowWorld) -> None:
        """The served hour says the truth: an outage is retried an hour later here, not a day."""
        row = _create(world, ALICE)
        world.settle_all()  # its first pass ended: a follow being searched says no date
        world.searched_row(row, 1, last_search_at=NOW - 600, outcome="trackers_unavailable")

        (view,) = world.follows.read_follows(actor(ALICE))

        assert view.next_search_at == NOW - 600 + 3_600

    def test_a_row_whose_outage_retries_are_spent_is_named_at_its_tier(self, world: FollowWorld) -> None:
        """An outage that lasts stops being retried hourly: the served hour is the row's own tier again."""
        row = _create(world, ALICE)
        world.settle_all()  # its first pass ended: a follow being searched says no date
        world.searched_row(row, 1, last_search_at=NOW - 600, outcome="trackers_unavailable", outage_streak=4)

        (view,) = world.follows.read_follows(actor(ALICE))

        assert view.next_search_at == NOW - 600 + 86_400 - EARLY

    def test_a_row_the_pass_never_took_is_due_at_the_next_pass(self, world: FollowWorld) -> None:
        """Nothing is later than the next pass for a row never searched: no date is named."""
        row = _create(world, ALICE)
        world.settle_all()  # its first pass ended: a follow being searched says no date
        world.searched_row(row, 1, last_search_at=NOW - 3_600)
        world.searched_row(row, 2, last_search_at=None)

        (view,) = world.follows.read_follows(actor(ALICE))

        assert view.next_search_at is None

    def test_a_row_waiting_on_no_search_names_none(self, world: FollowWorld) -> None:
        """A grabbed row waits on its download: the follow has no search due."""
        row = _create(world, ALICE)
        world.settle_all()  # its first pass ended: a follow being searched says no date
        world.searched_row(row, 1, last_search_at=NOW - 3_600, status="grabbed")

        (view,) = world.follows.read_follows(actor(ALICE))

        assert view.next_search_at is None


class TestAllFiltered:
    """A follow's ``all_filtered``: releases exist, the profile rejects them all; not « nothing found » (row 615)."""

    def test_a_waiting_row_whose_releases_all_failed_the_profile_says_so(self, world: FollowWorld) -> None:
        """One season row concluded ``all_filtered``: the follow says releases exist."""
        row = _create(world, ALICE)
        world.searched_row(row, 1, last_search_at=NOW - 3_600, outcome="all_filtered")

        (view,) = world.follows.read_follows(actor(ALICE))

        assert view.all_filtered is True

    def test_a_search_that_found_nothing_does_not(self, world: FollowWorld) -> None:
        """``no_candidates`` is nothing found: the follow must not say releases exist."""
        row = _create(world, ALICE)
        world.searched_row(row, 1, last_search_at=NOW - 3_600, outcome="no_candidates")

        (view,) = world.follows.read_follows(actor(ALICE))

        assert view.all_filtered is False

    def test_a_row_no_longer_waiting_does_not(self, world: FollowWorld) -> None:
        """A grabbed row keeps its old verdict: it waits on its download, not on the profile."""
        row = _create(world, ALICE)
        world.searched_row(row, 1, last_search_at=NOW - 3_600, status="grabbed", outcome="all_filtered")

        (view,) = world.follows.read_follows(actor(ALICE))

        assert view.all_filtered is False


class TestInconclusiveSearch:
    """A follow's ``search_inconclusive``: a search ran and concluded nothing about what the trackers hold (review)."""

    @pytest.mark.parametrize("outcome", ["trackers_unavailable", "circuit_open", "tracker_auth", "search_api_error"])
    def test_a_search_the_trackers_did_not_answer_is_inconclusive(self, world: FollowWorld, outcome: str) -> None:
        """An outage or a broken key says nothing about the releases: never « nothing found »."""
        row = _create(world, ALICE)
        world.searched_row(row, 1, last_search_at=NOW - 3_600, outcome=outcome)

        (view,) = world.follows.read_follows(actor(ALICE))

        assert view.search_inconclusive is True

    @pytest.mark.parametrize("outcome", ["no_candidates", "no_matching_episode", "no_matching_season", "all_filtered"])
    def test_a_search_that_concluded_is_not(self, world: FollowWorld, outcome: str) -> None:
        """Nothing found and « releases exist, the profile rejects them » are verdicts, each with its own words."""
        row = _create(world, ALICE)
        world.searched_row(row, 1, last_search_at=NOW - 3_600, outcome=outcome)

        (view,) = world.follows.read_follows(actor(ALICE))

        assert view.search_inconclusive is False

    def test_a_search_every_tracker_refused_the_key_of_says_which_kind(self, world: FollowWorld) -> None:
        """[888]: a broken key is inconclusive AND named: its sentence is not the outage's."""
        row = _create(world, ALICE)
        world.searched_row(row, 1, last_search_at=NOW - 3_600, outcome="tracker_auth")

        (view,) = world.follows.read_follows(actor(ALICE))

        assert view.search_key_refused is True

    @pytest.mark.parametrize("outcome", ["trackers_unavailable", "circuit_open", "search_api_error", "no_candidates"])
    def test_an_outage_or_a_verdict_is_no_refused_key(self, world: FollowWorld, outcome: str) -> None:
        """Only the trackers refusing their identifier is one."""
        row = _create(world, ALICE)
        world.searched_row(row, 1, last_search_at=NOW - 3_600, outcome=outcome)

        (view,) = world.follows.read_follows(actor(ALICE))

        assert view.search_key_refused is False

    def test_a_row_never_searched_is_not(self, world: FollowWorld) -> None:
        """No search ran: « not searched yet », not an inconclusive search."""
        row = _create(world, ALICE)
        world.searched_row(row, 1, last_search_at=None)

        (view,) = world.follows.read_follows(actor(ALICE))

        assert view.search_inconclusive is False

    def test_a_row_no_longer_waiting_is_not(self, world: FollowWorld) -> None:
        """A grabbed row keeps its old verdict but waits on its download."""
        row = _create(world, ALICE)
        world.searched_row(row, 1, last_search_at=NOW - 3_600, status="grabbed", outcome="trackers_unavailable")

        (view,) = world.follows.read_follows(actor(ALICE))

        assert view.search_inconclusive is False


class TestSearchUnread:
    """A follow's ``search_unread``: what stopped a search that concluded nothing, so the card says it."""

    @pytest.mark.parametrize(
        ("outcome", "unread"),
        [
            ("trackers_unavailable", "silent"),
            ("trackers_degraded", "partly"),
            ("circuit_open", "not_asked"),
            ("search_api_error", "failed"),
            ("no_seeders", None),
            ("tracker_auth", None),
            ("no_candidates", None),
        ],
    )
    def test_each_inconclusive_outcome_names_what_stopped_it(
        self, world: FollowWorld, outcome: str, unread: str | None
    ) -> None:
        """A dead swarm is said by its refusals, a refused key by its own flag."""
        row = _create(world, ALICE)
        world.searched_row(row, 1, last_search_at=NOW - 3_600, outcome=outcome)

        (view,) = world.follows.read_follows(actor(ALICE))

        assert view.search_unread == unread

    def test_a_release_gone_after_its_grab_is_no_inconclusive_search(self, world: FollowWorld) -> None:
        """Its search FOUND a release: a row queued again after its download left is not « inconclusive »."""
        row = _create(world, ALICE)
        world.searched_row(row, 1, last_search_at=NOW - 3_600, outcome="available")

        (view,) = world.follows.read_follows(actor(ALICE))

        assert view.search_inconclusive is False
        assert view.ask_counts is not None and view.ask_counts.inconclusive == 0


class TestUnreadableCriteria:
    """A waiting request whose stored criteria cannot be read is said by its follow."""

    def test_a_damaged_row_is_said(self, world: FollowWorld) -> None:
        """The card of the follow says it, and no other follow's does."""
        row = _create(world, ALICE)
        wanted = world.episode(row, 1, 1, "pending")
        world.store.wanted.set_criteria(wanted, "{broken")

        (view,) = world.follows.read_follows(actor(ALICE))

        assert view.criteria_unreadable

    def test_a_damaged_profile_is_said_and_the_list_still_reads(self, world: FollowWorld) -> None:
        """A profile nothing decodes never takes the whole list down."""
        row = _create(world, ALICE)
        world.episode(row, 1, 1, "pending")
        # The damage no writer of the application makes; no requester, so the row's own settings are read.
        world.store.follow._conn.execute("UPDATE followed_series SET quality_profile_json = '{broken'")
        world.store.follow._conn.execute("DELETE FROM acquisition_requester")

        (view,) = world.follows.read_follows(SYSTEM)

        assert view.criteria_unreadable

    def test_a_readable_request_is_not(self, world: FollowWorld) -> None:
        """Nothing is said of an ordinary row."""
        row = _create(world, ALICE)
        world.episode(row, 1, 1, "pending")

        (view,) = world.follows.read_follows(actor(ALICE))

        assert not view.criteria_unreadable


class TestAskCounts:
    """A follow's ``ask_counts``: its waiting wanted rows counted per outcome, a fact about the asks (row 633)."""

    def test_eighteen_rows_that_found_nothing_are_eighteen_asks_that_found_nothing(self, world: FollowWorld) -> None:
        """The « Unknown Serial Killers of America » shape: no catalogue, every season row searched, nothing found."""
        row = _create(world, ALICE)
        for season in range(1, 19):
            world.searched_row(row, season, last_search_at=NOW - 3_600, outcome="no_candidates")

        (view,) = world.follows.read_follows(actor(ALICE))

        assert view.ask_counts == AskCounts(found_nothing=18, all_filtered=0, inconclusive=0, not_searched=0)

    def test_each_row_is_counted_under_its_own_outcome(self, world: FollowWorld) -> None:
        """Nothing found, rejected by the profile, an outage and never searched are four counts, never one."""
        row = _create(world, ALICE)
        world.searched_row(row, 1, last_search_at=NOW - 3_600, outcome="no_matching_season")
        world.searched_row(row, 2, last_search_at=NOW - 3_600, outcome="all_filtered")
        world.searched_row(row, 3, last_search_at=NOW - 3_600, outcome="all_filtered")
        world.searched_row(row, 4, last_search_at=NOW - 3_600, outcome="trackers_unavailable")
        world.searched_row(row, 5, last_search_at=None)

        (view,) = world.follows.read_follows(actor(ALICE))

        # The season's search met releases, none of that season: « rien trouvé » would be false of it.
        assert view.ask_counts == AskCounts(
            found_nothing=1, all_filtered=2, inconclusive=1, not_searched=1, found_others=1
        )

    def test_the_row_being_searched_stays_counted(self, world: FollowWorld) -> None:
        """A pass searching one season of three: the card still says three asks, as « En cours » shows three."""
        row = _create(world, ALICE)
        world.searched_row(row, 1, last_search_at=NOW, status="searching")
        world.searched_row(row, 2, last_search_at=NOW - 3_600, status="searching", outcome="no_candidates")
        world.searched_row(row, 3, last_search_at=None)

        (view,) = world.follows.read_follows(actor(ALICE))

        assert view.ask_counts == AskCounts(found_nothing=1, all_filtered=0, inconclusive=0, not_searched=2)

    def test_a_row_no_longer_waiting_is_not_an_ask(self, world: FollowWorld) -> None:
        """A grabbed row waits on its download: it is no ask on the trackers."""
        row = _create(world, ALICE)
        world.searched_row(row, 1, last_search_at=NOW - 3_600, status="grabbed", outcome="no_candidates")

        (view,) = world.follows.read_follows(actor(ALICE))

        assert view.ask_counts is None


class TestSearchRefusals:
    """A follow's ``search_refusals``: what its latest concluded search found and why it kept none (row 857)."""

    def test_the_row_searched_last_speaks(self, world: FollowWorld) -> None:
        """Of two refused rows, the one searched last names the counts the card shows."""
        row = _create(world, ALICE)
        older = world.searched_row(row, 1, last_search_at=NOW - 7_200, outcome="all_filtered")
        newer = world.searched_row(row, 2, last_search_at=NOW - 3_600, outcome="all_filtered")
        stale = SearchRefusals(raw=5, causes={RefusalCause.LANGUAGE: 2}, accepted_audio=("VF",))
        latest = SearchRefusals(raw=3, causes={RefusalCause.LANGUAGE: 3}, accepted_audio=("VF", "VOSTFR"))
        world.store.wanted.record_search_outcome(older, "all_filtered", 0, refusals=stale)
        world.store.wanted.record_search_outcome(newer, "all_filtered", 0, refusals=latest)

        (view,) = world.follows.read_follows(actor(ALICE))

        assert view.search_refusals == RefusedSearch(refusals=latest, season=2, episode=None, searched_at=NOW - 3_600)

    def test_a_refused_season_speaks_before_a_later_search_that_found_nothing(self, world: FollowWorld) -> None:
        """The refusal the card counts is the one it words: a later « nothing » of another season lost the size."""
        row = _create(world, ALICE)
        refused_row = world.searched_row(row, 1, last_search_at=NOW - 7_200, outcome="all_filtered")
        other = world.searched_row(row, 2, last_search_at=NOW - 3_600, outcome="no_matching_season")
        refused = SearchRefusals(
            raw=2,
            causes={RefusalCause.OVER_SIZE: 2},
            accepted_audio=("VF",),
            max_release_size_gb=50.0,
            max_release_size_for="season",
        )
        world.store.wanted.record_search_outcome(refused_row, "all_filtered", 0, refusals=refused)
        met_others = SearchRefusals(raw=4, causes={RefusalCause.TITLE: 4}, accepted_audio=("VF",))
        world.store.wanted.record_search_outcome(other, "no_matching_season", 0, refusals=met_others)

        (view,) = world.follows.read_follows(actor(ALICE))

        assert view.search_refusals == RefusedSearch(refusals=refused, season=1, episode=None, searched_at=NOW - 7_200)

    def test_a_row_no_longer_waiting_does_not_speak(self, world: FollowWorld) -> None:
        """A grabbed row keeps its old refusal, but the follow waits on its download: no cause served."""
        row = _create(world, ALICE)
        wid = world.searched_row(row, 1, last_search_at=NOW - 3_600, status="grabbed", outcome="all_filtered")
        refused = SearchRefusals(raw=1, causes={RefusalCause.LANGUAGE: 1}, accepted_audio=("VF",))
        world.store.wanted.record_search_outcome(wid, "all_filtered", 0, refusals=refused)

        (view,) = world.follows.read_follows(actor(ALICE))

        assert view.search_refusals is None

    @pytest.mark.parametrize(("status", "outcome"), [("available", "available"), ("grabbed", "grabbed")])
    def test_a_tracker_silent_at_the_choice_is_named_until_the_release_is_filed(
        self, world: FollowWorld, status: str, outcome: str
    ) -> None:
        """The search that kept a release, then the grab's own, say which tracker did not answer them."""
        row = _create(world, ALICE)
        wid = world.searched_row(row, 1, last_search_at=NOW - 3_600, status=status, outcome=outcome)
        aside = SearchRefusals(raw=1, accepted_audio=("VF",), unanswered_trackers=("v3x",))
        world.store.wanted.record_search_outcome(wid, outcome, 1, refusals=aside)

        (view,) = world.follows.read_follows(actor(ALICE))

        assert view.search_set_aside == RefusedSearch(refusals=aside, season=1, episode=None, searched_at=NOW - 3_600)

    def test_a_dead_swarm_speaks_with_its_seeders_count(self, world: FollowWorld) -> None:
        """A search whose releases all lacked seeders concluded nothing, yet says what it read and why."""
        row = _create(world, ALICE)
        wid = world.searched_row(row, 1, last_search_at=NOW - 3_600, outcome="no_seeders")
        starved = SearchRefusals(raw=2, causes={RefusalCause.SEEDERS: 2}, accepted_audio=("VF",))
        world.store.wanted.record_search_outcome(wid, "no_seeders", None, refusals=starved)

        (view,) = world.follows.read_follows(actor(ALICE))

        assert view.search_refusals == RefusedSearch(refusals=starved, season=1, episode=None, searched_at=NOW - 3_600)
        assert view.search_inconclusive is True

    def test_releases_kept_for_a_pick_outlive_a_search_that_concluded_nothing(self, world: FollowWorld) -> None:
        """The door to them, and why they wait, stay served beside the outage; an ordinary refusal does not."""
        row = _create(world, ALICE)
        wid = world.searched_row(row, 1, last_search_at=NOW - 3_600, outcome="all_filtered")
        for cause, served in ((RefusalCause.YEAR, {RefusalCause.YEAR: 2}), (RefusalCause.LANGUAGE, None)):
            refused = SearchRefusals(raw=2, causes={cause: 2}, accepted_audio=("VF",))
            world.store.wanted.record_search_outcome(wid, "all_filtered", 0, refusals=refused)
            world.store.wanted.record_search_outcome(wid, "trackers_unavailable", None)

            (view,) = world.follows.read_follows(actor(ALICE))

            assert view.search_inconclusive is True
            assert (None if view.search_refusals is None else view.search_refusals.refusals.causes) == served


class TestCeiling:
    """A read-only instance refuses every write before anything is written."""

    def test_every_write_is_refused_on_a_read_only_ceiling(self, world: FollowWorld) -> None:
        """Create, pause, quality, removal, restore: ``instance.read_only`` or a forbidden write; no row."""
        frozen = actor(ALICE, ceiling=READ_ONLY)
        writes = [
            lambda: world.follows.create(frozen, SHOW, title="x", kind="show", year=None),
            lambda: world.follows.set_status(frozen, SHOW, "disabled"),
            lambda: world.follows.set_pause(frozen, SHOW, True),
            lambda: world.follows.set_profile(frozen, SHOW, ChosenProfile(floor=QualityFloor.P720)),
            lambda: world.follows.remove(frozen, SHOW),
            lambda: world.follows.restore(frozen, SHOW),
        ]
        for write in writes:
            with pytest.raises(AppForbidden):
                write()

        assert world.store.follow.list_all() == []


class TestPrime:
    """A follow that starts taking work is primed once; the ask never breaks the write."""

    def test_a_created_follow_is_primed_once(self, world: FollowWorld) -> None:
        """Created → one ``prime`` of its row in the supervisor's queue, asked by its requester."""
        row = _create(world, ALICE)

        assert world.primes() == [row]
        (request,) = world.runs.queue_view().acquisition_queued
        assert request.asked_by == ALICE

    def test_a_second_requester_joining_asks_none(self, world: FollowWorld) -> None:
        """A follow already taking work is not primed again by a join."""
        row = _create(world, ALICE)
        _create(world, BOB)

        assert world.primes() == [row]

    @pytest.mark.parametrize(("first", "second"), [(ALICE, BOB), (BOB, ALICE), (ALICE, CAROL), (CAROL, ALICE)])
    @pytest.mark.parametrize("paused", [False, True])
    def test_joining_a_show_on_its_way_asks_no_season_again(
        self, world: FollowWorld, first: AccountId, second: AccountId, paused: bool
    ) -> None:
        """Five seasons downloading, one held, one set aside, and another account follows too: nothing moves.

        No second search, no second grab: the rows stay as they were, torrents included. A follow its every follower
        had paused wakes, and the one pass it is then given reads these same rows (operator, 2026-12-30).
        """
        row = _create(world, first)
        for season in range(1, 6):
            world.grabbed(world.season_row(row, season, "grabbed"), f"{season:040x}")
        world.searched_row(row, 6, last_search_at=NOW - 60, status="available", outcome="available")
        world.season_row(row, 7)
        world.follows.set_episode_aside(actor(first), SHOW, 7, None)
        if paused:
            world.follows.set_pause(actor(first), SHOW, True)
        world.settle_all()

        def asked() -> tuple[list[object], list[object]]:
            """The show's rows whole, and what was set aside of it."""
            return (
                [one for one in world.store.wanted.list_for_followed(row, kind="season")],
                [*world.store.set_aside.list_for(row)],
            )

        before = asked()
        _create(world, second)

        assert set(world.requesters(row)) == {first, second}
        assert asked() == before
        assert world.row(row).active is True
        assert world.primes() == ([row] if paused else [])

    def test_a_follow_names_who_keeps_it_going_beside_the_reader(self, world: FollowWorld) -> None:
        """The pause of one says who still follows; once the other pauses too, nobody does (operator, 2026-12-30)."""
        _create(world, DAVE)
        _create(world, CAROL)

        assert [one.id for one in world.follows.read_follows(actor(DAVE))[0].kept_going_by] == [CAROL]
        first = world.follows.set_pause(actor(DAVE), SHOW, True)
        assert (first.paused, [one.id for one in first.kept_going_by]) == (False, [CAROL])
        last = world.follows.set_pause(actor(CAROL), SHOW, True)
        assert (last.paused, last.kept_going_by) == (True, ())
        # ONE RESUMES: it goes on again, and the other reads who keeps it going.
        world.follows.set_pause(actor(CAROL), SHOW, False)
        again = world.follows.read_follows(actor(DAVE))[0]
        assert (again.paused, [one.id for one in again.kept_going_by]) == (False, [CAROL])
        world.follows.remove(actor(CAROL), SHOW)
        left = world.follows.read_follows(actor(DAVE))[0]
        assert (left.paused, left.kept_going_by) == (True, ())

    def test_a_request_that_becomes_a_follow_is_primed(self, world: FollowWorld) -> None:
        """A season asked, then the show followed: its other seasons get their first look at once."""
        row = world.legacy_follow(SHOW.ref(), title="Breaking Bad")
        world.store.requesters.save_follow(row, [], removed_at=None, min_resolution=None, active=True, scope="request")
        world.season_row(row, 1)

        assert _create(world, ALICE) == row

        assert world.row(row).scope == "follow"
        assert world.primes() == [row]

    def test_a_revived_and_a_restored_follow_are_primed(self, world: FollowWorld) -> None:
        """Removed then created again, or restored: each comes back taking work, primed once more."""
        row = _create(world, ALICE)
        world.runs.queue_view()
        world.settle_all()

        world.follows.remove(actor(ALICE), SHOW)
        _create(world, ALICE)
        assert world.primes() == [row]
        world.settle_all()

        world.follows.remove(actor(ALICE), SHOW)
        world.follows.restore(actor(ALICE), SHOW)
        assert world.primes() == [row]

    def test_the_last_pause_lifted_primes(self, world: FollowWorld) -> None:
        """The pause lifted turns the follow back on: one prime."""
        row = _create(world, ALICE)
        world.settle_all()
        world.follows.set_pause(actor(ALICE), SHOW, True)
        assert world.primes() == []

        world.follows.set_pause(actor(ALICE), SHOW, False)

        assert world.primes() == [row]

    def test_an_ask_that_raises_leaves_the_follow_written(
        self, world: FollowWorld, logged_events: LoggedEvents
    ) -> None:
        """The supervisor refusing or failing: the follow stands, ``app.follows.prime_ask_failed`` is logged."""
        with (
            patch.object(world.runs, "ask_acquisition", side_effect=RuntimeError("queue down")),
            logged_events() as events,
        ):
            row = _create(world, ALICE)

        assert set(world.requesters(row)) == {ALICE}
        assert world.row(row).active is True
        assert "app.follows.prime_ask_failed" in [event["event"] for event in events]


class TestRestoreScope:
    """``restoreFollow`` puts back a removed FOLLOW; it is no back door into a follow or a request (§ 2.5)."""

    def test_an_account_without_the_request_right_cannot_join_a_standing_follow_by_restore(
        self, world: FollowWorld
    ) -> None:
        """Frank holds ``acquisition.follow`` but not ``acquisition.request``: Alice's follow refuses him."""
        row = _create(world, ALICE)

        with pytest.raises(AppNotFound) as refused:
            world.follows.restore(actor(FRANK), SHOW)

        assert _code(refused) is RefusalCode.FOLLOW_NOT_RESTORABLE
        assert set(world.requesters(row)) == {ALICE}

    def test_a_requester_who_left_a_shared_follow_is_taken_back(self, world: FollowWorld) -> None:
        """Bob left a follow Alice still asks for; his restore takes him back (§ 2.5)."""
        row = _create(world, ALICE)
        _create(world, BOB)
        world.follows.remove(actor(BOB), SHOW)

        world.follows.restore(actor(BOB), SHOW)

        assert set(world.requesters(row)) == {ALICE, BOB}

    def test_an_ended_request_is_not_restorable(self, world: FollowWorld) -> None:
        """A one-off request its season ended stays ended: ``follow.not_restorable``, nothing revived."""
        row = world.legacy_follow(SHOW.ref(), title="Request")
        world.store.requesters.save_follow(row, [], removed_at=None, min_resolution=None, active=True, scope="request")
        world.season_row(row, 1, status="done")
        assert world.store.follow.end_request(row, now=NOW)

        with pytest.raises(AppNotFound) as refused:
            world.follows.restore(actor(ALICE), SHOW)

        assert _code(refused) is RefusalCode.FOLLOW_NOT_RESTORABLE
        assert world.row(row).removed_at == NOW
        assert world.row(row).active is False
        assert world.requesters(row) == {}

    def test_a_standing_request_is_not_restorable(self, world: FollowWorld) -> None:
        """A request still open is no follow to restore."""
        row = world.legacy_follow(SHOW.ref(), title="Request")
        world.store.requesters.save_follow(row, [], removed_at=None, min_resolution=None, active=True, scope="request")

        with pytest.raises(AppNotFound) as refused:
            world.follows.restore(actor(ALICE), SHOW)

        assert _code(refused) is RefusalCode.FOLLOW_NOT_RESTORABLE
        assert world.requesters(row) == {}


class TestGenericPauseRefusals:
    """``updateFollow``: an own-scoped act, then a shared one (§ 2.13)."""

    def test_a_non_requester_is_refused_as_not_requester_even_on_a_shared_follow(self, world: FollowWorld) -> None:
        """Bob asked nothing of a follow Alice and Dave share: ``acquisition.not_requester``, not ``follow_shared``."""
        row = _create(world, ALICE)
        _create(world, DAVE)

        with pytest.raises(AppForbidden) as refused:
            world.follows.set_status(actor(BOB, role=SEER), SHOW, "disabled")

        assert _code(refused) is RefusalCode.ACQUISITION_NOT_REQUESTER
        assert world.row(row).active is True


class TestReassign:
    """``reassignRequester``: one requester's ask moved onto another account (§ 2.6, O-10 A)."""

    def test_a_target_outside_the_roster_is_account_unknown(self, world: FollowWorld) -> None:
        """No such account: ``account.unknown``, nothing moved."""
        row = _create(world, ALICE)

        with pytest.raises(AppNotFound) as refused:
            world.follows.reassign(actor(ERIN), "follow", SHOW, ALICE, AccountId("account-nobody"))

        assert _code(refused) is RefusalCode.ACCOUNT_UNKNOWN
        assert set(world.requesters(row)) == {ALICE}

    def test_a_follow_named_on_a_request_row_is_not_found(self, world: FollowWorld) -> None:
        """``kind: follow`` on a one-off request: ``acquisition.not_found``; ``kind: card`` moves it."""
        row = world.legacy_follow(SHOW.ref(), title="Request")
        world.store.requesters.save_follow(row, [], removed_at=None, min_resolution=None, active=True, scope="request")
        world.store.requesters.save_follow(
            row,
            [_stored_requester(row, ALICE, via="request")],
            removed_at=None,
            min_resolution=None,
            active=True,
        )

        with pytest.raises(AppNotFound) as refused:
            world.follows.reassign(actor(ERIN), "follow", SHOW, ALICE, BOB)
        assert _code(refused) is RefusalCode.ACQUISITION_NOT_FOUND
        assert set(world.requesters(row)) == {ALICE}

        world.follows.reassign(actor(ERIN), "card", SHOW, ALICE, BOB)
        assert world.requesters(row) == {BOB: ("request", None, False)}

    def test_a_source_that_did_not_ask_is_not_requester(self, world: FollowWorld) -> None:
        """Bob asked nothing: moving his ask is ``acquisition.not_requester``, said to who sees the follow."""
        erin = actor(ERIN)
        seeing = dataclasses.replace(erin, role_rights=erin.role_rights | {Right.ACQUISITION_SEE_OTHERS})
        row = _create(world, ALICE)

        with pytest.raises(AppForbidden) as refused:
            world.follows.reassign(seeing, "follow", SHOW, BOB, DAVE)

        assert _code(refused) is RefusalCode.ACQUISITION_NOT_REQUESTER
        assert set(world.requesters(row)) == {ALICE}

    def test_the_moved_settings_do_not_travel_and_the_projection_drops_them(self, world: FollowWorld) -> None:
        """Alice's floor leaves with her: Bob asks from now with none, the row's floor falls."""
        row = _create(world, ALICE)
        world.follows.set_profile(actor(ALICE), SHOW, ChosenProfile(floor=QualityFloor.P2160))

        world.clock += 60
        world.follows.reassign(actor(ERIN), "follow", SHOW, ALICE, BOB)

        assert world.requesters(row) == {BOB: ("follow", None, False)}
        (moved,) = world.store.requesters.list_for(row)
        assert moved.since == NOW + 60
        assert world.profile_floor(row) is None

    def test_a_target_already_asking_merges(self, world: FollowWorld) -> None:
        """Bob already asks: Alice simply leaves, Bob's own settings kept."""
        row = _create(world, ALICE)
        _create(world, BOB)
        world.follows.set_profile(actor(BOB), SHOW, ChosenProfile(floor=QualityFloor.P720))

        world.follows.reassign(actor(ERIN), "follow", SHOW, ALICE, BOB)

        assert world.requesters(row) == {BOB: ("follow", 720, False)}

    def test_a_reassign_answers_the_requesters_after_the_move(self, world: FollowWorld) -> None:
        """Alice moved onto Bob, who joins; Carol keeps her ask: the answer names Carol and Bob, by name."""
        _create(world, ALICE)
        _create(world, CAROL)

        after = world.follows.reassign(actor(ERIN), "follow", SHOW, ALICE, BOB)

        assert sorted((one.id, one.name) for one in after) == [(BOB, "Bob"), (CAROL, "Carol")]

    def test_a_reassign_that_turns_the_follow_on_primes_it(self, world: FollowWorld) -> None:
        """Alice alone paused it; moved onto Bob, who paused nothing, it takes work again: one prime."""
        row = _create(world, ALICE)
        world.settle_all()
        world.follows.set_pause(actor(ALICE), SHOW, True)
        assert world.row(row).active is False

        world.follows.reassign(actor(ERIN), "follow", SHOW, ALICE, BOB)

        assert world.row(row).active is True
        assert world.primes() == [row]


class TestProjectionAfterEachWrite:
    """The floor and the pause in force are written on the row after every write (§ 2.4)."""

    def test_removal_by_the_highest_floor_drops_the_floor_and_by_the_last_turns_it_off(
        self, world: FollowWorld
    ) -> None:
        """Bob's 2160p leaves with him, Alice's 1080p is in force; Alice leaving turns the row off."""
        row = _create(world, ALICE)
        _create(world, BOB)
        world.follows.set_profile(actor(ALICE), SHOW, ChosenProfile(floor=QualityFloor.P1080))
        world.follows.set_profile(actor(BOB), SHOW, ChosenProfile(floor=QualityFloor.P2160))

        world.follows.remove(actor(BOB), SHOW)
        assert (world.profile_floor(row), world.row(row).active) == (1080, True)

        world.follows.remove(actor(ALICE), SHOW)
        assert world.row(row).active is False

    def test_restore_turns_the_row_back_on_with_the_floor_its_requester_left_with(self, world: FollowWorld) -> None:
        """Journeys of 2026-12-25: « Annuler » after a removal put the follow back with no floor, without a word.

        The removal deleted the leaver's ask, and the restore rebuilt a blank one: the floor set on the
        follow was gone. The ask is kept on the removed row and handed back to the account that left.
        """
        row = _create(world, ALICE)
        world.follows.set_profile(actor(ALICE), SHOW, ChosenProfile(floor=QualityFloor.P1080))
        world.follows.remove(actor(ALICE), SHOW)
        assert world.requesters(row) == {}

        restored = world.follows.restore(actor(ALICE), SHOW)

        assert (world.profile_floor(row), world.row(row).active) == (1080, True)
        assert restored.own_quality == QualityFloor.P1080

    def test_restore_by_another_account_takes_none_of_the_leavers_settings(self, world: FollowWorld) -> None:
        """The ask kept is the leaver's own: another account restoring the follow asks with no floor."""
        row = _create(world, ALICE)
        world.follows.set_profile(actor(ALICE), SHOW, ChosenProfile(floor=QualityFloor.P1080))
        world.follows.remove(actor(ALICE), SHOW)

        restored = world.follows.restore(actor(BOB), SHOW)

        assert (world.profile_floor(row), restored.own_quality) == (None, None)
        assert set(world.requesters(row)) == {BOB}

    def test_restore_gives_back_the_date_of_a_follow_removed_then_followed_again(self, world: FollowWorld) -> None:
        """Journeys of 2026-12-25: a follow first made days ago, removed, followed again today, removed, restored.

        The restore dated the ask from the row's first-ever ``added_at``: « suivi depuis » jumped back by days
        and « Nouveau » went. The ask the leaver held says the date, and it comes back unchanged.
        """
        row = _create(world, ALICE)
        world.clock += 86_400 * 11
        world.follows.remove(actor(ALICE), SHOW)
        world.clock += 60
        _create(world, ALICE)
        (again,) = world.follows.read_follows(actor(ALICE))
        assert again.added_at == NOW + 86_400 * 11 + 60

        world.clock += 60
        world.follows.remove(actor(ALICE), SHOW)
        world.clock += 5
        restored = world.follows.restore(actor(ALICE), SHOW)

        assert restored.added_at == again.added_at
        assert world.row(row).removed_at is None

    def test_a_follow_followed_again_does_not_count_the_searches_of_its_first_life(self, world: FollowWorld) -> None:
        """Journeys of 2026-12-25: « suivi depuis le 25 décembre · 4 recherches » for searches made on the 14th.

        A follow removed and followed again keeps its closed rows and their attempts; the count is read
        beside the date of the reader's ask, and says the searches made since.
        """
        row = _create(world, ALICE)
        old = world.searched_row(row, 1, last_search_at=NOW + 3_600, status="done")
        world.attempts(old, 2)
        world.clock += 86_400 * 11
        world.follows.remove(actor(ALICE), SHOW)
        world.clock += 60
        _create(world, ALICE)

        (view,) = world.follows.read_follows(actor(ALICE))
        assert view.searches == 0

        new = world.searched_row(row, 2, last_search_at=int(world.clock) + 30)
        world.attempts(new, 3)
        (view,) = world.follows.read_follows(actor(ALICE))
        assert view.searches == 3

    def test_every_follower_reads_one_count_of_the_follow_s_searches(self, world: FollowWorld) -> None:
        """One follow said « 5 recherches » to one account and « 4 » to the other, each counted from its own date."""
        row = _create(world, ALICE)
        first = world.searched_row(row, 1, last_search_at=NOW + 30)
        world.attempts(first, 1)
        world.clock += 86_400
        _create(world, BOB)
        second = world.searched_row(row, 2, last_search_at=int(world.clock) + 30)
        world.attempts(second, 4)

        (alice,) = world.follows.read_follows(actor(ALICE))
        (bob,) = world.follows.read_follows(actor(BOB))

        assert (alice.searches, bob.searches) == (5, 5)

    def test_a_join_lifts_a_pause_the_joiner_does_not_share(self, world: FollowWorld) -> None:
        """Alice paused alone; Bob joining unpaused means not every holder paused: the row turns on."""
        row = _create(world, ALICE)
        world.follows.set_pause(actor(ALICE), SHOW, True)
        assert world.row(row).active is False

        _create(world, BOB)

        assert world.row(row).active is True

    def test_the_pilot_any_pause_and_resume_are_projected(self, world: FollowWorld) -> None:
        """Carol's generic pause turns the row off; her resume turns it on."""
        row = _create(world, ALICE)
        _create(world, BOB)

        world.follows.set_status(actor(CAROL), SHOW, "disabled")
        assert world.row(row).active is False
        world.follows.set_status(actor(CAROL), SHOW, "active")
        assert world.row(row).active is True

    def test_a_create_on_a_request_makes_it_a_follow_with_both_asks(self, world: FollowWorld) -> None:
        """« Suivre » on a request's card: scope ``follow`` stored, the request's asker kept ``via request``."""
        row = world.legacy_follow(SHOW.ref(), title="Breaking Bad")
        world.store.requesters.save_follow(
            row,
            [_stored_requester(row, ALICE, via="request")],
            removed_at=None,
            min_resolution=None,
            active=True,
            scope="request",
        )

        world.follows.create(actor(BOB), SHOW, title="Breaking Bad", kind="show", year=2008)

        assert world.row(row).scope == "follow"
        assert world.requesters(row) == {ALICE: ("request", None, False), BOB: ("follow", None, False)}
        assert [view.key for view in world.follows.read_follows(actor(BOB))] == [SHOW.wire]

    def test_a_follow_is_dated_by_the_readers_own_ask_not_the_subject_rows(self, world: FollowWorld) -> None:
        """« Suivi depuis » is the reader's own follow date (row 586): the row dates from the first ask, a request's."""
        row = world.legacy_follow(SHOW.ref(), title="Breaking Bad")
        world.store.requesters.save_follow(
            row,
            [_stored_requester(row, ALICE, via="request")],
            removed_at=None,
            min_resolution=None,
            active=True,
            scope="request",
        )
        world.clock = float(NOW + 86_400)

        world.follows.create(actor(BOB), SHOW, title="Breaking Bad", kind="show", year=2008)

        (bob,) = world.follows.read_follows(actor(BOB))
        assert bob.added_at == NOW + 86_400
        assert world.row(row).added_at != bob.added_at

    def test_a_reader_who_does_not_follow_is_told_when_the_followers_asked(self, world: FollowWorld) -> None:
        """A follow revived kept its first date for who only sees it, beside the follower's own later one."""
        row = _create(world, ALICE)
        world.follows.remove(actor(ALICE), SHOW)
        world.clock += 86_400
        _create(world, BOB)

        (seen,) = world.follows.read_follows(actor(DAVE, role=SEER))
        (bob,) = world.follows.read_follows(actor(BOB))

        assert seen.added_at == bob.added_at == NOW + 86_400
        assert world.row(row).added_at == NOW


class TestOneTransaction:
    """A write is one store transaction: a failure part-way leaves nothing behind (§ 2.7, § 2.4)."""

    def test_a_create_whose_save_fails_leaves_no_row(self, world: FollowWorld) -> None:
        """The row insert and the requesters commit together: the save failing undoes the insert."""
        with (
            patch.object(_RequesterSubStore, "save_follow", side_effect=RuntimeError("disk full")),
            pytest.raises(RuntimeError),
        ):
            world.follows.create(actor(ALICE), SHOW, title="Breaking Bad", kind="show", year=2008)

        assert world.store.follow.list_all() == []
        assert world.primes() == []

    def test_a_reprojection_in_another_process_never_drops_a_join(self, world: FollowWorld, tmp_path: Path) -> None:
        """A second service on the same ``acquire.db`` (another process: its own connection, no shared lock).

        Its re-projection loads Alice alone and is slowed before its save; Bob's join lands meanwhile.
        The re-projection's transaction holds the writer lock from its load, so the join waits for it
        and both requesters stand.
        """
        row = _create(world, ALICE)
        other = FollowService(
            open_store=world.open_store,
            open_ownership=lambda: world.ownership,
            app_store=world.app_store,
            runs=world.runs,
            owner=lambda: OWNER,
            system=lambda: SYSTEM,
            bus=world.bus,
            clock=lambda: world.clock,
            today=lambda: TODAY,
        )
        load = FollowRepository.get_by_id
        loaded = threading.Event()

        def slow_get_by_id(repository: FollowRepository, *args: object, **kwargs: object) -> object:
            found = load(repository, *args, **kwargs)  # type: ignore[arg-type]
            if threading.current_thread().name == "reproject":
                loaded.set()
                time.sleep(0.2)
            return found

        errors: list[BaseException] = []

        def reproject() -> None:
            try:
                other.reproject(SYSTEM)
            except BaseException as exc:  # pragma: no cover — reported below
                errors.append(exc)

        with patch.object(FollowRepository, "get_by_id", slow_get_by_id):
            thread = threading.Thread(target=reproject, name="reproject")
            thread.start()
            assert loaded.wait(5)
            world.follows.create(actor(BOB), SHOW, title="Breaking Bad", kind="show", year=2008)
            thread.join()

        assert errors == []
        assert set(world.requesters(row)) == {ALICE, BOB}


class TestReprojectionPrimes:
    """A re-projection that turns a follow back on asks its prime, as the system actor (§ 2.3)."""

    def test_a_pause_that_stops_counting_primes_the_follow(self, world: FollowWorld) -> None:
        """Alice alone paused it; her role loses ``pause.own``: the row turns on, one prime asked by the system."""
        bus = EventBus()
        world.follows.subscribe(bus)
        row = _create(world, ALICE)
        world.settle_all()
        world.follows.set_pause(actor(ALICE), SHOW, True)
        assert world.row(row).active is False

        world.app_store.roles.update_role(
            MEMBER, name=None, rights=MEMBER_RIGHTS - {Right.ACQUISITION_PAUSE_OWN}, now=2.0
        )
        bus.emit(AccountRightsChanged(account_ids=(ALICE,), cause=RightsChangeCause.ROLE_RIGHTS_CHANGED))

        assert world.row(row).active is True
        assert world.primes() == [row]
        (request,) = world.runs.queue_view().acquisition_queued
        assert request.asked_by == OWNER

    def test_the_maintenance_action_primes_what_it_turns_on(self, world: FollowWorld) -> None:
        """The same through ``acquisition-follows-reproject``."""
        row = _create(world, ALICE)
        world.settle_all()
        world.follows.set_pause(actor(ALICE), SHOW, True)
        world.app_store.roles.update_role(
            MEMBER, name=None, rights=MEMBER_RIGHTS - {Right.ACQUISITION_PAUSE_OWN}, now=2.0
        )

        world.follows.reproject(SYSTEM)

        assert world.primes() == [row]


class TestSystemPrimes:
    """A prime nobody asked for is asked by the system, and its trigger says so (review-934, carried to P12)."""

    def test_a_reassign_primes_as_the_system_whatever_the_reassigning_actor_holds(self, world: FollowWorld) -> None:
        """Alice alone paused it; Erin, who may reassign but pilots only what she asked for, moves it onto Bob.

        The prime is the follow's consequence, not Erin's act: it is asked as the system actor
        (as the rights' re-projection asks it) and carries the system's trigger, so it is neither
        refused for lack of ``acquisition.pilot.any`` nor logged as the web's.
        """
        row = _create(world, ALICE)
        world.settle_all()
        world.follows.set_pause(actor(ALICE), SHOW, True)
        reassigner = dataclasses.replace(actor(ERIN), role_rights=MEMBER_RIGHTS | {Right.ACQUISITION_REASSIGN})

        world.follows.reassign(reassigner, "follow", SHOW, ALICE, BOB)

        assert world.primes() == [row]
        (request,) = world.runs.queue_view().acquisition_queued
        assert (request.asked_by, request.trigger) == (OWNER, RunTrigger.SYSTEM)

    def test_a_reprojection_prime_carries_the_system_trigger(self, world: FollowWorld) -> None:
        """The prime a re-projection asks is the system's in its trigger as well as its asker."""
        bus = EventBus()
        world.follows.subscribe(bus)
        _create(world, ALICE)
        world.settle_all()
        world.follows.set_pause(actor(ALICE), SHOW, True)
        world.app_store.roles.update_role(
            MEMBER, name=None, rights=MEMBER_RIGHTS - {Right.ACQUISITION_PAUSE_OWN}, now=2.0
        )

        bus.emit(AccountRightsChanged(account_ids=(ALICE,), cause=RightsChangeCause.ROLE_RIGHTS_CHANGED))

        (request,) = world.runs.queue_view().acquisition_queued
        assert (request.asked_by, request.trigger) == (OWNER, RunTrigger.SYSTEM)

    def test_a_prime_asked_for_an_actors_own_write_stays_the_webs(self, world: FollowWorld) -> None:
        """A create is the person's act: its prime is asked by them, under the web's trigger."""
        _create(world, ALICE)

        (request,) = world.runs.queue_view().acquisition_queued
        assert (request.asked_by, request.trigger) == (ALICE, RunTrigger.WEB)


class TestTheFollowsAnnounce:
    """A follow made or left through the service is said on the bus, so another screen's follows move."""

    def test_a_follow_made_joined_or_restored_is_announced_and_one_already_held_is_not(
        self, world: FollowWorld
    ) -> None:
        """Create, join and restore each publish ``SeriesFollowed``; following what one follows does not."""
        followed: list[SeriesFollowed] = []
        world.bus.subscribe(SeriesFollowed, followed.append)

        _create(world, ALICE)
        _create(world, ALICE)
        _create(world, BOB)
        world.follows.remove(actor(ALICE), SHOW)
        world.follows.restore(actor(ALICE), SHOW)

        assert [(one.media_ref, one.title) for one in followed] == [(SHOW.ref(), "Breaking Bad")] * 3

    def test_a_follow_left_is_announced_once_written(self, world: FollowWorld) -> None:
        """``SeriesUnfollowed`` is published after the commit; a refused leave publishes nothing."""
        row = _create(world, ALICE)
        seen: list[tuple[MediaRef, bool]] = []

        def read_back(event: SeriesUnfollowed) -> None:
            reader = world.open_store()  # another handle: it sees what is committed
            found = reader.follow.get(row)
            seen.append((event.media_ref, found is not None and found.removed_at is not None))
            reader.close()

        world.bus.subscribe(SeriesUnfollowed, read_back)

        world.follows.remove(actor(ALICE), SHOW)
        with pytest.raises(AppNotFound):
            world.follows.remove(actor(ALICE), SHOW)

        assert seen == [(SHOW.ref(), True)]


class TestTheSettingsAnnounce:
    """A pause, a floor or a requester moved is said on the bus, so another screen's follows and queue move."""

    def test_each_write_that_changes_a_follow_is_announced_and_a_repeat_is_not(self, world: FollowWorld) -> None:
        """Pause, resume, floor, generic pause and reassign each publish ``AcquisitionChanged`` once."""
        _create(world, ALICE)
        changed: list[AcquisitionChanged] = []
        world.bus.subscribe(AcquisitionChanged, changed.append)

        for _ in range(2):
            world.follows.set_pause(actor(ALICE), SHOW, True)
        for _ in range(2):
            world.follows.set_status(actor(ALICE), SHOW, "up_to_date")
        for _ in range(2):
            world.follows.set_profile(actor(ALICE), SHOW, ChosenProfile(floor=QualityFloor.P1080))
        world.follows.set_status(actor(ALICE), SHOW, "disabled")
        world.follows.reassign(actor(ERIN), "follow", SHOW, ALICE, BOB)

        assert [one.media_ref for one in changed] == [SHOW.ref()] * 5

    def test_leaving_a_one_off_request_is_announced(self, world: FollowWorld) -> None:
        """A request is no follow, so no ``SeriesUnfollowed``; its card names its requesters, who moved."""
        row = world.legacy_follow(SHOW.ref(), title="Request")
        world.store.requesters.save_follow(
            row,
            [_stored_requester(row, ALICE, via="request")],
            removed_at=None,
            min_resolution=None,
            active=True,
            scope="request",
        )
        changed: list[AcquisitionChanged] = []
        world.bus.subscribe(AcquisitionChanged, changed.append)

        world.follows.remove(actor(ALICE), SHOW)

        assert [one.media_ref for one in changed] == [SHOW.ref()]


def _stored_requester(followed_id: int, account: AccountId, *, via: str) -> FollowRequester:
    """A stored requester with no setting, asking since :data:`NOW`.

    Args:
        followed_id: The follow.
        account: The asking account.
        via: How it asked.

    Returns:
        The row.
    """
    return FollowRequester(followed_id=followed_id, account_id=account, via=via, floor=None, paused=False, since=NOW)  # type: ignore[arg-type]


class TestThePosters:
    """A follow stored with no poster reads the provider's, and keeps it (tm-design list, 2026-12-10)."""

    def test_a_posterless_follow_reads_and_stores_the_providers_poster(self, world: FollowWorld) -> None:
        """The create stores no poster: the follow's own id resolves it, and it is stored.

        A follow written before the fix (no poster on its row) heals the same way.
        """

        @dataclasses.dataclass(frozen=True)
        class Image:
            type: str
            url: str

        @dataclasses.dataclass(frozen=True)
        class Details:
            images: tuple[Image, ...]

        class Tvdb:
            def get_series(self, tvdb_id: int) -> Details:
                return Details(images=(Image(type="poster", url=f"https://artworks.example/{tvdb_id}.jpg"),))

        @contextlib.contextmanager
        def clients() -> Iterator[tuple[object, object]]:
            yield object(), Tvdb()

        follows = FollowService(
            open_store=world.open_store,
            open_ownership=lambda: world.ownership,
            app_store=world.app_store,
            runs=world.runs,
            owner=lambda: OWNER,
            system=lambda: SYSTEM,
            bus=world.bus,
            clock=lambda: world.clock,
            today=lambda: TODAY,
            clients=clients,
        )
        legacy = world.legacy_follow(MediaRef(tvdb_id=350665), title="The Rookie")

        created = follows.create(actor(DAVE), SHOW, title="Breaking Bad", kind="show", year=2008)
        came = threading.Event()
        world.bus.subscribe(
            AcquisitionChanged, lambda event: came.set() if event.media_ref == MediaRef(tvdb_id=350665) else None
        )
        follows.read_follows(actor(DAVE))
        assert came.wait(10)
        posters = {view.title: view.poster for view in follows.read_follows(actor(DAVE))}

        assert created.poster == "https://artworks.example/81189.jpg"
        assert posters == {
            "Breaking Bad": "https://artworks.example/81189.jpg",
            "The Rookie": "https://artworks.example/350665.jpg",
        }
        card = world.store.follow.card(legacy)
        assert card is not None and card.poster_url == "https://artworks.example/350665.jpg"


class TestHeldPick:
    """A follow's ``pick_held``: why the release a person picked for one of its waiting rows was not taken."""

    @pytest.mark.parametrize(
        ("reason", "said"),
        [
            ("chosen_release_over_size", "over_size"),
            ("chosen_release_not_freeleech", "not_freeleech"),
            ("chosen_release_gone", "gone"),
            ("chosen_release_failed", "failed"),
        ],
    )
    def test_a_row_held_for_a_pick_says_which_hold(self, world: FollowWorld, reason: str, said: str) -> None:
        """The limit that refused the pick is said by the follow, never left in the log alone."""
        row = _create(world, ALICE)
        held = world.searched_row(row, 1, last_search_at=NOW - 3_600, status="available", outcome="available")
        world.store.wanted.record_grab_failure(held, reason, NOW - 60)

        (view,) = world.follows.read_follows(actor(ALICE))

        assert view.pick_held == said

    def test_a_failure_that_holds_nothing_is_no_held_pick(self, world: FollowWorld) -> None:
        """An ordinary failed grab (the engine's own choice) holds no row: nothing is said of a pick."""
        row = _create(world, ALICE)
        failed = world.searched_row(row, 1, last_search_at=NOW - 3_600, status="available", outcome="available")
        world.store.wanted.record_grab_failure(failed, "fetch_failed", NOW - 60)

        (view,) = world.follows.read_follows(actor(ALICE))

        assert view.pick_held is None

    @pytest.mark.parametrize(
        ("reason", "said"),
        [("fetch_failed", "fetch_failed"), ("add_failed", "client_refused"), ("a_reason_with_no_word", "failed")],
    )
    def test_a_release_found_and_not_taken_says_why(self, world: FollowWorld, reason: str, said: str) -> None:
        """A follow frozen on « à récupérer » names what stopped it, until a search runs again."""  # french-ok: a label
        row = _create(world, ALICE)
        failed = world.searched_row(row, 1, last_search_at=NOW - 3_600, status="available", outcome="available")
        world.store.wanted.record_grab_failure(failed, reason, NOW - 60)
        (view,) = world.follows.read_follows(actor(ALICE))
        assert view.grab_failed == said

        world.store.wanted.record_grab_failure(failed, reason, NOW - 7_200)  # searched since
        (searched,) = world.follows.read_follows(actor(ALICE))
        assert searched.grab_failed is None

    def test_a_paused_follow_promises_no_next_try(self, world: FollowWorld) -> None:
        """No pass takes its rows: the card says the pause alone."""
        row = _create(world, ALICE)
        failed = world.searched_row(row, 1, last_search_at=NOW - 3_600, status="available", outcome="available")
        world.store.wanted.record_grab_failure(failed, "fetch_failed", NOW - 60)
        world.follows.set_pause(actor(ALICE), SHOW, True)

        (view,) = world.follows.read_follows(actor(ALICE))

        assert view.grab_failed is None

    def test_a_row_no_longer_waiting_to_be_taken_says_nothing(self, world: FollowWorld) -> None:
        """A row whose release was grabbed since is the pick met."""
        row = _create(world, ALICE)
        grabbed = world.searched_row(row, 1, last_search_at=NOW - 3_600, status="grabbed", outcome="available")
        world.store.wanted.record_grab_failure(grabbed, "chosen_release_over_size", NOW - 60)

        (view,) = world.follows.read_follows(actor(ALICE))

        assert view.pick_held is None


class TestUpToDateBesideAnAsk:
    """« À jour » is never said beside an ask still waiting on a search (row 895)."""

    def test_a_show_whose_aired_episodes_are_held_and_one_ask_waits_is_not_up_to_date(self, world: FollowWorld) -> None:
        """Every aired episode is held and a season row still waits on a search: the follow reads « pending »."""
        row = world.legacy_follow(MediaRef(tvdb_id=81189), title="Breaking Bad")
        world.aired(row, [(1, 1, "2026-01-01"), (1, 2, "2026-01-08")])
        world.ownership.pairs = {(1, 1), (1, 2)}
        world.searched_row(row, 2, last_search_at=NOW - 3_600, outcome="no_candidates")

        (view,) = world.follows.read_follows(actor(DAVE))

        assert view.ask_counts == AskCounts(found_nothing=1, all_filtered=0, inconclusive=0, not_searched=0)
        assert view.status == "pending"

    def test_an_ask_never_searched_reads_unverified(self, world: FollowWorld) -> None:
        """A waiting row no search visited yet is not known: « unverified », never « à jour »."""
        row = world.legacy_follow(MediaRef(tvdb_id=81189), title="Breaking Bad")
        world.aired(row, [(1, 1, "2026-01-01")])
        world.ownership.pairs = {(1, 1)}
        world.searched_row(row, 2, last_search_at=None)

        (view,) = world.follows.read_follows(actor(DAVE))

        assert view.status == "unverified"

    def test_a_show_with_no_waiting_ask_stays_up_to_date(self, world: FollowWorld) -> None:
        """The control: nothing waits, every aired episode is held."""
        row = world.legacy_follow(MediaRef(tvdb_id=81189), title="Breaking Bad")
        world.aired(row, [(1, 1, "2026-01-01")])
        world.ownership.pairs = {(1, 1)}

        (view,) = world.follows.read_follows(actor(DAVE))

        assert view.status == "up_to_date"


class TestRemovalEndsWhatWillNeverArrive:
    """Leaving a follow ends the grabbed ask whose complete download the arrival watch will never take."""

    def test_a_grabbed_ask_the_watch_will_never_take_is_closed_and_its_torrent_left(self, world: FollowWorld) -> None:
        """The request ends with the follow; nothing is asked of the client, the torrent keeps seeding."""
        row = _create(world, ALICE)
        kept = world.searched_row(row, 1, last_search_at=NOW - 3_600, status="grabbed", outcome="available")
        coming = world.searched_row(row, 2, last_search_at=NOW - 3_600, status="grabbed", outcome="available")
        world.grabbed(kept, "k" * 40)
        world.grabbed(coming, "c" * 40)
        world.never_taken = {"k" * 40}

        world.follows.remove(actor(ALICE), SHOW)

        assert world.status(kept) == "abandoned"
        assert world.status(coming) == "grabbed", "a download on its way still lands"
        assert world.asked_of_client == [{"k" * 40, "c" * 40}], "one read of the client, and no write"

    def test_a_client_that_does_not_answer_closes_nothing(self, world: FollowWorld) -> None:
        """Unknown is not « never taken »: the ask is left to the reconciliation, as before."""
        row = _create(world, ALICE)
        kept = world.searched_row(row, 1, last_search_at=NOW - 3_600, status="grabbed", outcome="available")
        world.grabbed(kept, "k" * 40)
        world.never_taken = set()

        world.follows.remove(actor(ALICE), SHOW)

        assert world.status(kept) == "grabbed"


class TestAnAskWhoseFollowIsAlreadyGone:
    """« Abandonner la demande » on a follow removed before: its card stood for ever, the act answered 404."""

    @staticmethod
    def _left(world: FollowWorld, key: AcquisitionKey = SHOW) -> tuple[int, int]:
        """A follow removed while its download ran, the download then kept for seeding only.

        Args:
            world: The stores.
            key: The medium.

        Returns:
            The follow's row and its grabbed ask's.
        """
        row = _create(world, ALICE, key)
        ask = world.searched_row(row, 1, last_search_at=NOW - 3_600, status="grabbed", outcome="available")
        world.grabbed(ask, "k" * 40)
        world.follows.remove(actor(ALICE), key)
        assert world.status(ask) == "grabbed"
        world.never_taken = {"k" * 40}
        return row, ask

    def test_the_act_ends_the_ask_and_says_so_on_the_bus(self, world: FollowWorld) -> None:
        """The ask is closed, the follow stays removed, and the queue hears it."""
        row, ask = self._left(world)
        removed_at = world.row(row).removed_at
        heard: list[str] = []
        world.bus.subscribe(WantedAbandoned, lambda event: heard.append(event.reason))

        world.follows.remove(actor(ALICE), SHOW)

        assert world.status(ask) == "abandoned"
        assert world.row(row).removed_at == removed_at
        assert heard == ["follow_removed"]

    def test_a_second_time_finds_nothing_left_and_changes_nothing(self, world: FollowWorld) -> None:
        """The answer is « nothing here », as for any follow gone, and nothing is said twice."""
        _row, ask = self._left(world)
        world.follows.remove(actor(ALICE), SHOW)
        heard: list[object] = []
        world.bus.subscribe(WantedAbandoned, heard.append)

        with pytest.raises(AppNotFound):
            world.follows.remove(actor(ALICE), SHOW)

        assert world.status(ask) == "abandoned"
        assert heard == []

    def test_a_download_still_awaited_is_left_and_the_act_says_so(self, world: FollowWorld) -> None:
        """A right download is still filed: refused, never « done »."""
        _row, ask = self._left(world)
        world.never_taken = set()

        with pytest.raises(AppConflict) as refusal:
            world.follows.remove(actor(ALICE), SHOW)

        assert refusal.value.code is RefusalCode.ACQUISITION_STILL_ARRIVING
        assert world.status(ask) == "grabbed"

    def test_a_client_that_does_not_answer_is_said_as_such(self, world: FollowWorld) -> None:
        """Whether its download is awaited is not known: nothing moves, and the refusal says that, not the other."""
        _row, ask = self._left(world)
        world.client_silent = True

        with pytest.raises(AppUnavailable) as refusal:
            world.follows.remove(actor(ALICE), SHOW)

        assert refusal.value.code is RefusalCode.ACQUISITION_CLIENT_SILENT
        assert world.status(ask) == "grabbed"
        assert world.follows.end_left_asks() == 0
        assert world.status(ask) == "grabbed"

    def test_the_act_ends_the_ask_of_a_torrent_the_client_no_longer_holds(self, world: FollowWorld) -> None:
        """Its torrent removed once its seeding was met: nothing is « still awaited »."""
        _row, ask = self._left(world)
        world.never_taken, world.gone = set(), {"k" * 40}

        world.follows.remove(actor(ALICE), SHOW)

        assert world.status(ask) == "abandoned"

    @pytest.mark.parametrize("why", ["just grabbed", "carried by a journey"])
    def test_a_torrent_the_client_does_not_hold_yet_is_still_awaited(self, world: FollowWorld, why: str) -> None:
        """A torrent just added may not be listed yet, and one a journey files needs its torrent no more."""
        _row, ask = self._left(world)
        world.never_taken, world.gone = set(), {"k" * 40}
        if why == "just grabbed":
            world.store.provenance.upsert_grab(
                "k" * 40, followed_id=None, media_ref=SHOW.ref(), kind="season", grabbed_at=NOW - 60
            )
        else:
            world.carried = {"k" * 40}

        with pytest.raises(AppConflict) as refusal:
            world.follows.remove(actor(ALICE), SHOW)

        assert refusal.value.code is RefusalCode.ACQUISITION_STILL_ARRIVING
        assert world.status(ask) == "grabbed"

    def test_the_watch_ends_the_ask_once_the_absence_is_confirmed(self, world: FollowWorld) -> None:
        """One reading lacking a torrent is no removal (row 705): the second, the delay later, is."""
        _row, ask = self._left(world)
        world.never_taken, world.gone = set(), {"k" * 40}

        assert world.follows.end_left_asks() == 0
        assert world.store.watch.get_marks(ABSENT_SINCE) == {"k" * 40: NOW}
        world.clock = NOW + DEFAULT_CONFIRM_ABSENT_AFTER_S - 1
        assert world.follows.end_left_asks() == 0
        assert world.status(ask) == "grabbed"
        world.clock = NOW + DEFAULT_CONFIRM_ABSENT_AFTER_S
        assert world.follows.end_left_asks() == 1

        assert world.status(ask) == "abandoned"
        assert world.store.watch.get_marks(ABSENT_SINCE) == {}, "a later grab of the torrent starts its own count"

    def test_a_torrent_seen_again_starts_the_count_over(self, world: FollowWorld) -> None:
        """A client restarting answers before its torrents are loaded; one that does not answer says nothing."""
        _row, ask = self._left(world)
        world.never_taken, world.gone = set(), {"k" * 40}
        world.follows.end_left_asks()
        world.clock = NOW + 60
        world.client_silent = True
        world.follows.end_left_asks()
        assert world.store.watch.get_marks(ABSENT_SINCE) == {"k" * 40: NOW}
        world.client_silent, world.gone = False, set()
        world.follows.end_left_asks()
        assert world.store.watch.get_marks(ABSENT_SINCE) == {}
        world.gone = {"k" * 40}
        world.clock = NOW + DEFAULT_CONFIRM_ABSENT_AFTER_S

        assert world.follows.end_left_asks() == 0
        assert world.status(ask) == "grabbed"

    def test_a_journey_filing_an_absent_torrent_keeps_the_ask_and_its_mark(self, world: FollowWorld) -> None:
        """The reconciliation counts on that mark to end the journey of a torrent gone: it is never reset here."""
        _row, ask = self._left(world)
        world.never_taken, world.gone, world.carried = set(), {"k" * 40}, {"k" * 40}
        world.store.watch.set_marks(ABSENT_SINCE, {"k" * 40: NOW - 10_000})

        assert world.follows.end_left_asks() == 0

        assert world.status(ask) == "grabbed"
        assert world.store.watch.get_marks(ABSENT_SINCE) == {"k" * 40: NOW - 10_000}

    def test_another_account_is_told_nothing_of_it(self, world: FollowWorld) -> None:
        """Rights as they were: whoever does not hold the ask reads « not found », and nothing moves."""
        _row, ask = self._left(world)

        with pytest.raises(AppNotFound):
            world.follows.remove(actor(BOB), SHOW)

        assert world.status(ask) == "grabbed"

    def test_the_sweep_ends_the_ask_with_no_hand(self, world: FollowWorld) -> None:
        """A download marked after the removal leaves no orphan: the next look closes its ask, once, aloud."""
        _row, ask = self._left(world)
        world.store.provenance.upsert_grab(
            "k" * 40, followed_id=None, media_ref=SHOW.ref(), kind="season", grabbed_at=NOW - 60
        )
        heard: list[str] = []
        world.bus.subscribe(WantedAbandoned, lambda event: heard.append(event.reason))

        assert (world.follows.end_left_asks(), world.follows.end_left_asks()) == (1, 0)

        assert world.status(ask) == "abandoned"
        assert heard == ["follow_removed"]
        assert world.asked_since[-1] == {"k" * 40: NOW - 60}, "the row's own journey, ended filed, is no refusal"

    def test_the_sweep_leaves_a_standing_follow_and_a_download_on_its_way(self, world: FollowWorld) -> None:
        """A standing follow's card waits for a person; a removed one's right download is still filed."""
        standing = world.searched_row(
            _create(world, ALICE), 1, last_search_at=NOW - 3_600, status="grabbed", outcome="available"
        )
        world.grabbed(standing, "k" * 40)
        world.never_taken = {"k" * 40}

        assert world.follows.end_left_asks() == 0
        assert world.asked_of_client == [], "nothing is asked of the client while no removed follow holds a torrent"

        world.never_taken = set()
        world.follows.remove(actor(ALICE), SHOW)
        assert world.follows.end_left_asks() == 0
        assert world.status(standing) == "grabbed"

    def test_the_watch_ends_what_waits_on_no_torrent_under_a_removed_follow(self, world: FollowWorld) -> None:
        """Left open since before a removal closed its asks: no pass took them, and no screen showed them.

        The episodes their season had absorbed end with it; those of a season on its way stay on it, and a
        standing follow keeps everything. No client is needed.
        """
        row = _create(world, ALICE)
        standing = world.season_row(row, 9)
        assert world.follows.end_left_asks() == 0
        remove_follow_row(world.store, row, now=NOW)
        waiting, coming = world.season_row(row, 1), world.season_row(row, 2)
        of_waiting, of_coming = world.episode(row, 1, 1, "pending"), world.episode(row, 2, 1, "pending")
        world.store.wanted.absorb_episodes(waiting, (of_waiting,))
        world.store.wanted.absorb_episodes(coming, (of_coming,))
        world.store.wanted.mark_grabbed(coming, "c" * 40)
        world.client_silent = True
        heard: list[str] = []
        world.bus.subscribe(WantedAbandoned, lambda event: heard.append(event.reason))

        assert (world.follows.end_left_asks(), world.follows.end_left_asks()) == (2, 0)

        assert [world.status(one) for one in (standing, waiting, of_waiting)] == ["abandoned"] * 3
        assert [world.status(one) for one in (coming, of_coming)] == ["grabbed", "absorbed"]
        assert heard == ["follow_removed"] * 2

    def test_the_watch_writes_who_follows_a_standing_follow(self, world: FollowWorld) -> None:
        """A follow stored with its asker « by request » is written right, with no hand."""
        row = _create(world, ALICE)
        with closing(sqlite3.connect(world.acquire_db)) as conn, conn:
            conn.execute("UPDATE acquisition_requester SET via = 'request'")

        world.follows.end_left_asks()

        with closing(sqlite3.connect(world.acquire_db)) as conn:
            assert conn.execute("SELECT followed_id, via FROM acquisition_requester").fetchall() == [(row, "follow")]

    def test_a_replacement_ends_with_its_ask(self, world: FollowWorld) -> None:
        """A film's replacement flag left raised would ask the film again at each detection."""
        row = world.legacy_follow(FILM.ref(), kind="movie", title="Matrix")
        ask = world.store.wanted.add(
            WantedItem(
                media_ref=FILM.ref(),
                kind="movie",
                status="grabbed",
                enqueued_at=NOW,
                followed_id=row,
                trigger="automatic",
            )
        )
        world.grabbed(ask, "k" * 40)
        world.store.follow.set_replace_owned(row)
        holder = actor(OWNER, role=ACCOUNTS[ALICE])
        world.follows.remove(holder, FILM)
        assert world.row(row).replace_owned
        world.never_taken = {"k" * 40}

        world.follows.remove(holder, FILM)

        assert world.status(ask) == "abandoned"
        assert not world.row(row).replace_owned


class TestADeletedAccount:
    """A deleted account's requests stay, said to be a removed account's (product intent, §17)."""

    def test_its_follow_stands_and_names_it_as_removed(self, world: FollowWorld) -> None:
        """The follow is still there, its requester named as it was and said removed; the others are not."""
        _create(world, ALICE)
        _create(world, DAVE)
        name = world.app_store.accounts.account(ALICE)
        assert name is not None

        world.delete_account(ALICE)

        (view,) = world.follows.read_follows(actor(DAVE))
        assert [(one.id, one.name, one.removed) for one in view.requesters] == [
            (ALICE, name.name, True),
            (DAVE, world.app_store.accounts.account(DAVE).name, False),  # type: ignore[union-attr]
        ]

    def test_what_it_had_set_stays_in_force(self, world: FollowWorld) -> None:
        """A follow it had paused does not start taking work because its account went; its floor holds too."""
        row = _create(world, ALICE)
        world.follows.set_profile(actor(ALICE), SHOW, ChosenProfile(floor=QualityFloor(1080)))
        world.follows.set_pause(actor(ALICE), SHOW, True)

        world.delete_account(ALICE)
        world.follows.on_rights_changed(
            AccountRightsChanged(account_ids=(ALICE,), cause=RightsChangeCause.ROLE_ASSIGNED)
        )

        follow = FollowRepository(world.store).get_by_id(row)
        assert follow is not None
        assert world.store.follow.get(row).active is False  # type: ignore[union-attr]
        assert follow.in_force(account_rights(world.app_store)).floor is QualityFloor(1080)

    def test_its_ask_is_given_to_another_account(self, world: FollowWorld) -> None:
        """« Réattribuer » moves a removed account's ask like any other's."""
        _create(world, ALICE)
        world.delete_account(ALICE)

        left = world.follows.reassign(SYSTEM, "follow", SHOW, ALICE, BOB)

        assert [(one.id, one.removed) for one in left] == [(BOB, False)]
