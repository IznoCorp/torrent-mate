"""``SeasonAsk``: a whole season asked by medium, of a follow or as a one-off request (K3 P7, DESIGN § 2.7).

A followed show gets a season row ``trigger='manual'`` absorbing its live episodes, and one ``prime``;
an owned show nobody follows gets a request row (scope ``request``, the caller its requester ``via
request``), never listed among the follows; neither is ``acquisition.not_found``. An open season row
on its way, or whose search is queued or running, answers ``reused``; else it is searched.
``absorbedCount`` counts the season's aired episodes the library does not hold; a request whose season
neither the catalogue nor an aired cache knows is ``acquisition.season_unknown``.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from pathlib import Path
from unittest.mock import patch

import pytest

from personalscraper.acquire._wanted_store import _WantedSubStore
from personalscraper.acquire.catalogue import CatalogueStore
from personalscraper.acquire.desired import ProfileOverride, quality_profile_from_json
from personalscraper.acquire.domain import CHOSEN_RELEASE_GONE, SeasonReason, WantedItem
from personalscraper.acquire.events import AcquisitionChanged, SeasonAbsorbedEpisodes, WantedAbandoned, WantedEnqueued
from personalscraper.acquire.service import fall_back_to_episodes
from personalscraper.app.acquisition.follows import ChosenProfile
from personalscraper.app.acquisition.model import AcquisitionKey
from personalscraper.app.acquisition.seasons import HeldShow, IndexedShows
from personalscraper.app.errors import AppBadRequest, AppConflict, AppForbidden, AppNotFound, RefusalCode
from personalscraper.app.library.completeness import CatalogueView
from personalscraper.app.supervisor.model import (
    AcquisitionJob,
    JobKind,
    Lane,
    RunKind,
    RunRequest,
    RunTrigger,
    Settlement,
)
from personalscraper.app.tunnels.model import BlockReason, Resumes, Rung, Tunnel, TunnelId, TunnelState
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.indexer.library_view import LibraryIndex
from personalscraper.indexer.ownership import IndexerOwnershipChecker
from tests._aired import seed_show
from tests.fixtures.acquire_rows import remove_follow_row
from tests.unit.app.acquisition.follow_world import ALICE, BOB, DAVE, MEMBER, NOW, OWNER, SEER, FollowWorld, actor
from tests.unit.app.library.world import FixtureIndex, catalogued

SHOW = AcquisitionKey.parse("tvdb:81189")
OWNED = AcquisitionKey.parse("tvdb:4242")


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


def _followed(world: FollowWorld) -> int:
    """Alice follows :data:`SHOW`; its prime is settled away so the queue is empty.

    Args:
        world: The world.

    Returns:
        The follow's row.
    """
    world.follows.create(actor(ALICE), SHOW, title="Breaking Bad", kind="show", year=2008)
    (row,) = world.store.follow.find_all_by_ref(SHOW.ref(), kind="show")
    assert row.id is not None
    world.settle_all()
    return row.id


def _hold_owned(world: FollowWorld) -> None:
    """The library holds :data:`OWNED`: season 1 aired 1–3, episode 1 held.

    Args:
        world: The world.
    """
    seed_show(world.acquire_db, 4242, [(1, 1), (1, 2), (1, 3), (2, 1)])
    world.shows.shows["tvdb:4242"] = HeldShow(
        title="Owned Show",
        year=2020,
        ref=MediaRef(tvdb_id=4242, tmdb_id=99),
        owned=frozenset({(1, 1)}),
    )


def test_a_followed_shows_season_is_written_manual_absorbs_and_is_primed(world: FollowWorld) -> None:
    """Season row ``trigger='manual'``; a pending episode absorbed, a grabbed one only pointed; one prime."""
    row = _followed(world)
    pending = world.episode(row, 1, 1, "pending")
    grabbed = world.episode(row, 1, 2, "grabbed")
    other = world.episode(row, 2, 1, "pending")

    asked = world.seasons.ask(actor(ALICE), SHOW, 1)

    (season,) = world.store.wanted.list_for_followed(row, kind="season")
    assert (season.season, season.trigger, season.status) == (1, "manual", "pending")
    assert world.store.wanted.get(pending).status == "absorbed"  # type: ignore[union-attr]
    kept = world.store.wanted.get(grabbed)
    assert kept is not None and (kept.status, kept.absorbed_by) == ("grabbed", season.id)
    assert world.store.wanted.get(other).status == "pending"  # type: ignore[union-attr]
    assert world.primes() == [row]
    assert (asked.reused, asked.queued) == (False, True)
    assert asked.run_uid is not None


def test_an_owned_unfollowed_show_gets_a_request_row_never_listed(world: FollowWorld) -> None:
    """The library owns it, nobody follows it: a request row, the caller ``via request``, no follow listed."""
    _hold_owned(world)

    asked = world.seasons.ask(actor(ALICE), OWNED, 1)

    (found,) = world.store.follow.find_all_by_ref(OWNED.ref(), kind="show")
    assert found.id is not None
    row = world.row(found.id)
    assert (row.scope, row.removed_at, row.title, row.year) == ("request", None, "Owned Show", 2020)
    assert row.media_ref == MediaRef(tvdb_id=4242, tmdb_id=99)
    assert world.requesters(row.id) == {ALICE: ("request", None, False)}
    assert world.follows.read_follows(actor(DAVE)) == []
    assert world.primes() == [row.id]
    assert asked.absorbed_count == 2


def test_neither_followed_nor_owned_is_not_found(world: FollowWorld) -> None:
    """No follow, no request, nothing the library owns: ``acquisition.not_found``, nothing written."""
    with pytest.raises(AppNotFound) as refused:
        world.seasons.ask(actor(ALICE), SHOW, 1)

    assert refused.value.code is RefusalCode.ACQUISITION_NOT_FOUND
    assert world.store.follow.list_all() == []


def _run(world: FollowWorld, job: AcquisitionJob, *, running: bool) -> None:
    """Ask a pass, waiting in the queue or started now.

    Args:
        world: The world.
        job: The pass.
        running: Whether the supervisor admitted it.
    """
    request = RunRequest.ask(RunKind.ACQUISITION, RunTrigger.SCHEDULE, job, OWNER, world.clock)
    with world.app_store.immediate():
        world.app_store.runs.insert(request)
        if running:
            request.admit(None, world.clock)
            world.app_store.runs.save(request)


@pytest.mark.parametrize("taps", [1, 2])
@pytest.mark.parametrize(
    ("status", "searched_at", "passing", "starts"),
    [
        # Nothing brings it: one tap, one search.
        ("pending", NOW - 60, None, True),
        ("searching", NOW - 60, None, True),  # the claim a crash left
        ("available", NOW - 60, None, True),
        ("pending", NOW - 60, (JobKind.DETECT, None, True), True),
        ("pending", NOW + 1, (JobKind.PRIME, 1, True), True),  # the pass running has already searched it
        ("pending", NOW - 60, (JobKind.PRIME, 1, False), False),
        ("pending", NOW - 60, (JobKind.SEARCH, 1, False), False),
        ("pending", NOW - 60, (JobKind.PRIME, 1, True), False),
        ("searching", NOW - 60, (JobKind.PRIME, 1, True), False),
        ("searching", NOW - 60, (JobKind.SEARCH, None, True), False),  # the schedule's own pass
        ("available", NOW - 60, (JobKind.PRIME, 1, True), False),
        ("grabbed", NOW - 60, None, False),
    ],
)
def test_an_open_season_is_searched_unless_something_brings_it(
    world: FollowWorld,
    status: str,
    searched_at: int,
    passing: tuple[JobKind, int | None, bool] | None,
    starts: bool,
    taps: int,
) -> None:
    """Searched in vain, it answered « already asked » and started nothing; two taps still start one search."""
    follow = _followed(world)
    row = world.searched_row(follow, 1, last_search_at=searched_at, status=status, outcome="not_found")
    if status == "grabbed":
        world.grabbed(row, "a" * 40)
    if passing is not None:
        kind, scoped, running = passing
        _run(world, AcquisitionJob(kind, followed_id=scoped), running=running)
    before = len(world.app_store.runs.queued(Lane.ACQUISITION))

    answers = [world.seasons.ask(actor(ALICE), SHOW, 1) for _ in range(taps)]

    assert [(one.reused, one.run_uid is not None) for one in answers] == [(not starts, starts), (True, False)][:taps]
    assert len(world.app_store.runs.queued(Lane.ACQUISITION)) == before + starts
    assert [one.id for one in world.store.wanted.list_for_followed(follow, kind="season")] == [row]


@pytest.mark.parametrize("taps", [1, 2])
@pytest.mark.parametrize("status", [None, "pending", "available", "grabbed"])
def test_a_season_of_a_paused_follow_says_the_pause_unless_it_downloads(
    world: FollowWorld, status: str | None, taps: int
) -> None:
    """No pass takes a row of it: « asked » would be said of a search that never leaves."""
    follow = _followed(world)
    if status is not None:
        row = world.searched_row(follow, 1, last_search_at=NOW - 60, status=status, outcome="not_found")
        if status == "grabbed":
            world.grabbed(row, "a" * 40)
    world.follows.set_status(actor(ALICE), SHOW, "disabled")
    rows = world.store.wanted.list_for_followed(follow, kind="season")

    for _ in range(taps):
        if status == "grabbed":
            assert world.seasons.ask(actor(ALICE), SHOW, 1).reused
        else:
            with pytest.raises(AppConflict) as refused:
                world.seasons.ask(actor(ALICE), SHOW, 1)
            assert refused.value.code is RefusalCode.FOLLOW_PAUSED

    assert world.app_store.runs.queued(Lane.ACQUISITION) == ()
    left = world.store.wanted.list_for_followed(follow, kind="season")
    # WHAT DOWNLOADS IS THEIRS once they tapped, whoever opened its request; nothing else moved.
    assert left == [replace(one, trigger="manual") if status == "grabbed" else one for one in rows]


@pytest.mark.parametrize("taps", [1, 2])
@pytest.mark.parametrize(
    ("held", "passing", "starts"),
    [
        # Every episode it lacks was searched in vain: one tap, one search.
        (("pending", "pending"), None, True),
        (("available", "searching"), None, True),
        (("grabbed", "pending"), None, True),  # one comes, the other nothing brings
        (("pending", "pending"), (JobKind.PRIME, 1, False), False),
        (("pending", "pending"), (JobKind.SEARCH, 1, False), False),
        (("searching", "pending"), (JobKind.PRIME, 1, True), False),
        (("grabbed", "grabbed"), None, False),
    ],
)
def test_a_season_mostly_held_is_searched_unless_something_brings_its_episodes(
    world: FollowWorld, held: tuple[str, str], passing: tuple[JobKind, int, bool] | None, starts: bool, taps: int
) -> None:
    """Asked episode by episode, it holds no season row: its episodes say whether it comes; two taps, one search."""
    follow = _followed(world)
    world.aired(follow, [(1, one, "2026-01-01") for one in range(1, 7)])
    world.ownership.pairs = {(1, one) for one in range(1, 5)}
    rows = [world.episode(follow, 1, number, status) for number, status in zip((5, 6), held, strict=True)]
    if passing is not None:
        kind, scoped, running = passing
        _run(world, AcquisitionJob(kind, followed_id=scoped), running=running)
    before = len(world.app_store.runs.queued(Lane.ACQUISITION))

    answers = [world.seasons.ask(actor(ALICE), SHOW, 1) for _ in range(taps)]

    assert [(one.reused, one.run_uid is not None) for one in answers] == [(not starts, starts), (True, False)][:taps]
    assert len(world.app_store.runs.queued(Lane.ACQUISITION)) == before + starts
    assert [one.id for one in world.store.wanted.list_for_followed(follow, kind="episode")] == rows
    assert world.store.wanted.list_for_followed(follow, kind="season") == []


@pytest.mark.parametrize("asked", [False, True])
def test_a_season_mostly_held_of_a_paused_follow_says_the_pause(world: FollowWorld, asked: bool) -> None:
    """No pass takes its episodes either, asked before or not: nothing is written."""
    follow = _followed(world)
    world.aired(follow, [(1, one, "2026-01-01") for one in range(1, 4)])
    world.ownership.pairs = {(1, 1), (1, 2)}
    if asked:
        world.episode(follow, 1, 3, "pending")
    world.follows.set_status(actor(ALICE), SHOW, "disabled")
    rows = world.store.wanted.list_for_followed(follow, kind="episode")

    with pytest.raises(AppConflict) as refused:
        world.seasons.ask(actor(ALICE), SHOW, 1)

    assert refused.value.code is RefusalCode.FOLLOW_PAUSED
    assert world.app_store.runs.queued(Lane.ACQUISITION) == ()
    assert world.store.wanted.list_for_followed(follow, kind="episode") == rows


@pytest.mark.parametrize("kind", ["season", "episode"])
def test_who_joins_unseen_what_was_searched_in_vain_starts_one_search(world: FollowWorld, kind: str) -> None:
    """Answered as an ask it opened, then, one of its followers, as its own ask."""
    follow = _followed(world)
    owned = frozenset({(1, 1), (1, 2)}) if kind == "episode" else frozenset()
    world.aired(follow, [(1, one, "2026-01-01") for one in (1, 2, 3)])
    world.ownership.pairs = set(owned)
    world.shows.shows[SHOW.wire] = HeldShow(title="Breaking Bad", year=2008, ref=SHOW.ref(), owned=owned)
    if kind == "season":
        world.searched_row(follow, 1, last_search_at=NOW - 60, outcome="not_found")
    else:
        world.episode(follow, 1, 3, "pending")

    first = world.seasons.ask(actor(BOB), SHOW, 1)
    second = world.seasons.ask(actor(BOB), SHOW, 1)

    assert (first.queued, first.reused, second.reused) == (True, False, True)
    assert len(world.app_store.runs.queued(Lane.ACQUISITION)) == 1


def test_a_season_the_engine_asked_is_the_persons_once_they_ask_it(world: FollowWorld) -> None:
    """The open row is reused, and no longer comes « for lack of another release »: they want it whole."""
    row = _followed(world)
    reason = SeasonReason((2,), 3, 2)
    season = world.store.wanted.add(
        WantedItem(
            media_ref=SHOW.ref(),
            kind="season",
            status="pending",
            enqueued_at=1,
            followed_id=row,
            season=1,
            season_reason=reason,
        )
    )

    assert world.seasons.ask(actor(ALICE), SHOW, 1).queued

    kept = world.store.wanted.get(season)
    assert kept is not None and kept.season_reason is None


def test_absorbed_count_counts_aired_episodes_not_owned(world: FollowWorld) -> None:
    """B-380: the season's aired episodes the library lacks — not the rows absorbed, not the announced."""
    row = _followed(world)
    world.aired(row, [(1, 1, "2026-01-01"), (1, 2, "2026-01-08"), (1, 3, "2026-01-15"), (1, 4, "2026-12-31")])
    world.ownership.pairs = {(1, 1)}

    asked = world.seasons.ask(actor(ALICE), SHOW, 1)

    assert asked.absorbed_count == 2


def test_a_follow_not_the_actors_is_refused(world: FollowWorld) -> None:
    """A season of someone else's follow, without ``pilot.any``: ``acquisition.not_requester`` to who sees it."""
    _followed(world)

    with pytest.raises(AppForbidden) as refused:
        world.seasons.ask(actor(BOB, role=SEER), SHOW, 1)

    assert refused.value.code is RefusalCode.ACQUISITION_NOT_REQUESTER


def test_a_season_below_one_is_refused(world: FollowWorld) -> None:
    """Season 0: ``request.invalid`` naming ``season``."""
    with pytest.raises(AppBadRequest) as refused:
        world.seasons.ask(actor(ALICE), SHOW, 0)

    assert refused.value.params == {"fields": ["season"]}


def _hold_show(world: FollowWorld) -> None:
    """The library holds :data:`SHOW` too, catalogued, so a removed follow of it may be asked as a request.

    Args:
        world: The world.
    """
    seed_show(world.acquire_db, 81189, [(1, 5), (1, 6), (2, 1)])
    world.shows.shows["tvdb:81189"] = HeldShow(
        title="Breaking Bad",
        year=2008,
        ref=MediaRef(tvdb_id=81189),
        owned=frozenset(),
    )


def test_a_legacy_follows_owner_gets_its_season_primed(world: FollowWorld) -> None:
    """A follow with no requester row is the owner's: its season ask writes the owner's row, and is primed.

    The owner here pilots its own acquisitions only (no ``pilot.any``): the supervisor authorises
    the prime against the follow's requester rows, so the owner's ask must be one of them.
    """
    row = world.legacy_follow(SHOW.ref(), title="Breaking Bad")
    owner = actor(OWNER, role=MEMBER)

    asked = world.seasons.ask(owner, SHOW, 1)

    assert (asked.reused, asked.queued) == (False, True)
    assert world.primes() == [row]
    assert set(world.requesters(row)) == {OWNER}


def test_a_request_whose_season_write_fails_leaves_nothing(world: FollowWorld) -> None:
    """The request row, its requester and the season commit together: the season failing undoes the request."""
    _hold_owned(world)

    with (
        patch.object(_WantedSubStore, "add", side_effect=RuntimeError("disk full")),
        pytest.raises(RuntimeError),
    ):
        world.seasons.ask(actor(ALICE), OWNED, 1)

    assert world.store.follow.list_all() == []
    assert world.primes() == []


def test_a_followed_season_whose_absorb_fails_leaves_no_season_row(world: FollowWorld) -> None:
    """The season row and its absorptions commit together: never a pending season its episodes ignore."""
    row = _followed(world)
    pending = world.episode(row, 1, 1, "pending")

    with (
        patch.object(_WantedSubStore, "absorb_episodes", side_effect=RuntimeError("disk full")),
        pytest.raises(RuntimeError),
    ):
        world.seasons.ask(actor(ALICE), SHOW, 1)

    assert world.store.wanted.list_for_followed(row, kind="season") == []
    assert world.status(pending) == "pending"


def test_a_removed_follow_asked_one_season_gives_up_its_other_seasons(world: FollowWorld) -> None:
    """Revived as a request of season 2: season 1's waiting rows stay closed, its grabbed one left to run.

    The removal closed every waiting row that held no torrent (row 921), season 2's episode among them: the
    season row asked now carries that season, and the closed episode row is not taken back on its own.
    """
    _hold_show(world)
    row = _followed(world)
    first_season = world.season_row(row, 1)
    first_episode = world.episode(row, 1, 5, "available")
    first_grabbed = world.episode(row, 1, 6, "grabbed")
    second_episode = world.episode(row, 2, 1, "pending")
    world.follows.remove(actor(ALICE), SHOW)

    asked = world.seasons.ask(actor(BOB), SHOW, 2)

    assert world.row(row).scope == "request"
    assert world.row(row).active is True
    assert world.requesters(row) == {BOB: ("request", None, False)}
    assert (world.status(first_season), world.status(first_episode)) == ("abandoned", "abandoned")
    assert world.status(first_grabbed) == "grabbed"
    assert world.status(second_episode) == "abandoned"
    assert (asked.reused, asked.queued) == (False, True)


def test_a_removed_follow_asked_one_season_starts_with_the_profile(world: FollowWorld) -> None:
    """The override and the VOSTFR exception belonged to the follow that ended: a season asked since has neither."""
    row = _followed(world)
    _hold_show(world)
    chosen = ChosenProfile(override=ProfileOverride(sources=frozenset({"BluRay"})), subtitles_accepted=True)
    world.follows.set_profile(actor(ALICE), SHOW, chosen)
    remove_follow_row(world.store, row, now=NOW)

    world.seasons.ask(actor(ALICE), SHOW, 1)

    stored = quality_profile_from_json(world.row(row).quality_profile_json)
    assert (stored.override, stored.required_audio) == (ProfileOverride(), frozenset())


def test_a_removed_follow_whose_season_is_still_open_keeps_its_row_and_is_primed(world: FollowWorld) -> None:
    """The kept season row is searched again, and no other is written.

    A removal keeps only the rows in flight (row 921): the season row is one a search ran on, ended since.
    """
    _hold_show(world)
    row = _followed(world)
    world.season_row(row, 2, status="searching")
    world.follows.remove(actor(ALICE), SHOW)
    world.settle_all()

    asked = world.seasons.ask(actor(BOB), SHOW, 2)

    assert (asked.reused, asked.queued) == (False, True)
    assert asked.run_uid is not None
    assert world.primes() == [row]
    assert len(world.store.wanted.list_for_followed(row, kind="season")) == 1


def test_an_asked_season_is_announced_with_what_it_absorbs_and_a_reused_one_is_not(world: FollowWorld) -> None:
    """``WantedEnqueued`` and ``SeasonAbsorbedEpisodes`` move the queue; a grabbed episode is not absorbed."""
    row = _followed(world)
    pending = world.episode(row, 1, 1, "pending")
    world.episode(row, 1, 2, "grabbed")
    queued: list[WantedEnqueued] = []
    absorbed: list[SeasonAbsorbedEpisodes] = []
    world.bus.subscribe(WantedEnqueued, queued.append)
    world.bus.subscribe(SeasonAbsorbedEpisodes, absorbed.append)

    world.seasons.ask(actor(ALICE), SHOW, 1)
    world.seasons.ask(actor(ALICE), SHOW, 1)

    (season,) = world.store.wanted.list_for_followed(row, kind="season")
    assert [(one.media_ref, one.kind, one.season, one.episode, one.trigger) for one in queued] == [
        (SHOW.ref(), "season", 1, None, "manual")
    ]
    assert [(one.season_wanted_id, one.season, one.absorbed_ids) for one in absorbed] == [(season.id, 1, (pending,))]


def test_a_persons_season_ask_absorbs_a_held_episode(world: FollowWorld) -> None:
    """Row 713: a person asking for the whole season has made the newer choice, so a held sibling goes with it.

    The engine's season want leaves a row held for a pick alone (the three engine doors); the person's own ask
    is not the engine's, and the event names the held row because the store absorbed it.
    """
    row = _followed(world)
    held = world.episode(row, 1, 1, "available")
    world.store.wanted.record_grab_failure(held, CHOSEN_RELEASE_GONE, 1)
    absorbed: list[SeasonAbsorbedEpisodes] = []
    world.bus.subscribe(SeasonAbsorbedEpisodes, absorbed.append)

    world.seasons.ask(actor(ALICE), SHOW, 1)

    kept = world.store.wanted.get(held)
    assert kept is not None and kept.status == "absorbed"
    assert [one.absorbed_ids for one in absorbed] == [(held,)]


def test_an_asked_season_names_only_the_rows_the_store_absorbed(world: FollowWorld) -> None:
    """A live episode holding a torrent (the D2 crash window) is pointed, not absorbed: the event leaves it out."""
    row = _followed(world)
    plain = world.episode(row, 1, 1, "pending")
    in_flight = world.episode(row, 1, 2, "pending")
    assert world.store.wanted.claim_for_search(in_flight, 1)
    assert world.store.wanted.record_grab_intent(in_flight, "deadbeef")
    absorbed: list[SeasonAbsorbedEpisodes] = []
    world.bus.subscribe(SeasonAbsorbedEpisodes, absorbed.append)

    world.seasons.ask(actor(ALICE), SHOW, 1)

    kept = world.store.wanted.get(in_flight)
    assert kept is not None and (kept.status, kept.grabbed_hash) == ("searching", "deadbeef")
    assert [one.absorbed_ids for one in absorbed] == [(plain,)]


def test_a_revived_request_announces_the_rows_it_gives_up(world: FollowWorld) -> None:
    """Each row abandoned outside the asked season leaves the queue: ``WantedAbandoned``.

    The removal already closed the waiting rows (row 921); the two given up here are those a search was
    running on when the follow was removed, which the removal leaves.
    """
    _hold_show(world)
    row = _followed(world)
    world.season_row(row, 1, status="searching")
    world.episode(row, 1, 5, "searching")
    world.follows.remove(actor(ALICE), SHOW)
    abandoned: list[WantedAbandoned] = []
    world.bus.subscribe(WantedAbandoned, abandoned.append)

    world.seasons.ask(actor(BOB), SHOW, 2)

    assert [(one.media_ref, one.reason) for one in abandoned] == [(SHOW.ref(), "narrowed_to_season")] * 2


def _hold_uncatalogued(world: FollowWorld) -> None:
    """The library holds :data:`OWNED`, whose episode list the catalogue never fetched.

    Args:
        world: The world.
    """
    world.store._ensure_open().execute("DELETE FROM catalogue_show WHERE provider_id = '4242'")  # noqa: SLF001
    world.shows.shows["tvdb:4242"] = HeldShow(
        title="Owned Show", year=2020, ref=MediaRef(tvdb_id=4242), owned=frozenset({(1, 1)})
    )


def test_a_one_off_season_nothing_knows_is_refused_and_leaves_nothing(world: FollowWorld) -> None:
    """No catalogue, no aired cache: ``acquisition.season_unknown``, never 0 — nothing written, nothing primed."""
    _hold_uncatalogued(world)

    with pytest.raises(AppConflict) as refused:
        world.seasons.ask(actor(ALICE), OWNED, 1)

    assert refused.value.code is RefusalCode.ACQUISITION_SEASON_UNKNOWN
    assert refused.value.params == {"followedId": "tvdb:4242"}
    assert world.store.follow.list_all() == []
    assert world.primes() == []


def test_an_open_season_nothing_knows_any_more_is_refused_not_reused(world: FollowWorld) -> None:
    """A request's season still open, its show no longer catalogued: refused, never ``reused`` with 0."""
    _hold_owned(world)
    world.seasons.ask(actor(ALICE), OWNED, 1)
    world.settle_all()
    _hold_uncatalogued(world)

    with pytest.raises(AppConflict) as refused:
        world.seasons.ask(actor(BOB), OWNED, 1)

    assert refused.value.code is RefusalCode.ACQUISITION_SEASON_UNKNOWN
    (found,) = world.store.follow.find_all_by_ref(OWNED.ref(), kind="show")
    assert found.id is not None
    assert set(world.requesters(found.id)) == {ALICE}
    assert world.primes() == []


def test_a_one_off_season_the_catalogue_knows_to_be_empty_answers_zero(world: FollowWorld) -> None:
    """The catalogue lists no aired episode of the season: known, so taken, with 0 missing."""
    _hold_owned(world)

    asked = world.seasons.ask(actor(ALICE), OWNED, 3)

    assert (asked.absorbed_count, asked.reused, asked.queued) == (0, False, True)


def test_a_one_off_of_a_show_catalogued_with_nothing_aired_answers_zero(world: FollowWorld) -> None:
    """The catalogue knows the show and lists nothing aired: known, so taken, with 0."""
    seed_show(world.acquire_db, 4242, [])
    world.shows.shows["tvdb:4242"] = HeldShow(
        title="Owned Show", year=2020, ref=MediaRef(tvdb_id=4242), owned=frozenset()
    )

    asked = world.seasons.ask(actor(ALICE), OWNED, 1)

    assert (asked.absorbed_count, asked.reused, asked.queued) == (0, False, True)


def test_a_one_off_the_library_never_catalogued_is_counted_from_its_own_reading(world: FollowWorld) -> None:
    """A removed follow keeps its show's reading: revived as a request, its season is counted from it."""
    row = _followed(world)
    world.aired(row, [(2, 1, "2026-01-01"), (2, 2, "2026-01-08")])
    world.follows.remove(actor(ALICE), SHOW)
    world.settle_all()
    world.shows.shows["tvdb:81189"] = HeldShow(
        title="Breaking Bad", year=2008, ref=MediaRef(tvdb_id=81189), owned=frozenset()
    )
    world.ownership.pairs = {(2, 1)}

    asked = world.seasons.ask(actor(BOB), SHOW, 2)

    assert asked.absorbed_count == 1


def test_the_library_index_answers_a_held_show(tmp_path: Path) -> None:
    """``IndexedShows`` over a real ``library.db`` and catalogue: the show, its ids, aired and owned pairs."""
    index = FixtureIndex(tmp_path / "library.db")
    item = index.item("Owned Show", kind="show", year=2020, tvdb="4242")
    index.episodes(item, 1, [1])
    index.conn.close()
    catalogue = CatalogueStore(tmp_path / "acquire.db")
    catalogued(catalogue, "tvdb", "4242", {1: [date(2026, 1, 1), date(2026, 1, 8), date(2027, 1, 1)]})
    shows = IndexedShows(
        index=LibraryIndex(index.path),
        view=CatalogueView(catalogue=catalogue, ownership=IndexerOwnershipChecker(index.path)),
    )

    held = shows.held_show(MediaRef(tvdb_id=4242))

    assert held is not None
    assert (held.title, held.year, held.ref.tvdb_id) == ("Owned Show", 2020, 4242)
    assert held.owned == frozenset({(1, 1)})
    assert shows.held_show(MediaRef(tvdb_id=9999)) is None


def test_a_requester_joining_an_open_season_is_announced_once(world: FollowWorld) -> None:
    """The row is reused, so nothing is enqueued: ``AcquisitionChanged`` says the card gained a requester."""
    _hold_show(world)
    world.seasons.ask(actor(ALICE), SHOW, 2)
    changed: list[AcquisitionChanged] = []
    world.bus.subscribe(AcquisitionChanged, changed.append)

    first = world.seasons.ask(actor(BOB), SHOW, 2)
    again = world.seasons.ask(actor(BOB), SHOW, 2)

    # Bob does not see that Alice asked first: his ask is answered as one it opened, then as his own.
    assert (first.reused, again.reused) == (False, True)
    assert [one.media_ref for one in changed] == [SHOW.ref()]


def test_a_season_asked_then_the_show_followed_is_no_longer_dropped_alone(world: FollowWorld) -> None:
    """« Drop the request » on a card drawn before the follow removed the whole follow (the preprod, 2026-12-28)."""
    _hold_owned(world)
    world.seasons.ask(actor(ALICE), OWNED, 2)
    (found,) = world.store.follow.find_all_by_ref(OWNED.ref(), kind="show")
    assert found.id is not None
    world.follows.create(actor(ALICE), OWNED, title="Owned Show", kind="show", year=2020)

    assert world.requesters(found.id) == {ALICE: ("follow", None, False)}
    with pytest.raises(AppConflict) as refusal:
        world.follows.remove(actor(ALICE), OWNED, request_only=True)
    assert refusal.value.code is RefusalCode.ACQUISITION_NOW_FOLLOWED
    assert (world.row(found.id).active, world.row(found.id).removed_at) == (True, None)

    world.follows.remove(actor(ALICE), OWNED)
    assert world.row(found.id).removed_at is not None


def test_a_season_asked_once_is_dropped_alone(world: FollowWorld) -> None:
    """Nobody follows the show: the request ends, its season with it."""
    _hold_owned(world)
    world.seasons.ask(actor(ALICE), OWNED, 2)
    (found,) = world.store.follow.find_all_by_ref(OWNED.ref(), kind="show")
    assert found.id is not None

    world.follows.remove(actor(ALICE), OWNED, request_only=True)

    assert world.row(found.id).removed_at is not None
    assert [one.status for one in world.store.wanted.list_for_followed(found.id, kind="season")] == ["abandoned"]


def test_a_season_left_waiting_under_a_removed_follow_is_not_already_asked(world: FollowWorld) -> None:
    """No pass took it: asked again, it is a new ask, with one open row and no episode left on the ended one."""
    _hold_show(world)
    row = _followed(world)
    remove_follow_row(world.store, row, now=NOW)
    left = world.season_row(row, 2)
    absorbed = world.episode(row, 2, 1, "pending")
    world.store.wanted.absorb_episodes(left, (absorbed,))

    asked = world.seasons.ask(actor(BOB), SHOW, 2)

    assert (asked.reused, asked.queued) == (False, True)
    seasons = world.store.wanted.list_for_followed(row, kind="season")
    assert [one.status for one in seasons if one.id != left] == ["pending"]
    assert world.status(left) == "abandoned"


@pytest.mark.parametrize("followed", [True, False], ids=["the follow's journey", "a release added by hand"])
@pytest.mark.parametrize("state", [TunnelState.QUEUED, TunnelState.RUNNING, TunnelState.BLOCKED])
def test_a_season_a_journey_carries_is_not_taken_a_second_time(
    world: FollowWorld, state: TunnelState, followed: bool
) -> None:
    """Filed, its row closed, its journey on its Plex check: « already asked », no row, no search. Another season is."""
    row = _followed(world)
    world.season_row(row, 1, status="done")
    blocked = state is TunnelState.BLOCKED
    world.app_store.tunnels.save(
        Tunnel(
            id=TunnelId("t"),
            created_at=NOW,
            updated_at=NOW,
            followed_id=row if followed else None,
            media_key=SHOW.wire,
            season=1,
            rung=Rung.PLEX,
            state=state,
            block_reason=BlockReason.PLEX_MATCH if blocked else None,
            resumes=Resumes.HAND if blocked else None,
            blocked_since=NOW if blocked else None,
        )
    )

    again = world.seasons.ask(actor(ALICE), SHOW, 1)

    assert (again.reused, again.queued, again.run_uid) == (True, False, None)
    assert [one.status for one in world.store.wanted.list_for_followed(row, kind="season")] == ["done"]
    assert world.primes() == []
    assert world.seasons.ask(actor(ALICE), SHOW, 2).reused is False


def test_a_season_its_journey_ended_without_is_asked_again(world: FollowWorld) -> None:
    """A journey closed carries nothing any more: the season is searched again."""
    row = _followed(world)
    world.app_store.tunnels.save(
        Tunnel(
            id=TunnelId("t"),
            created_at=NOW,
            updated_at=NOW,
            followed_id=row,
            media_key=SHOW.wire,
            season=1,
            state=TunnelState.CLOSED,
        )
    )

    assert world.seasons.ask(actor(ALICE), SHOW, 1).reused is False
    assert world.primes() == [row]


def test_a_followed_season_held_whole_is_not_taken(world: FollowWorld) -> None:
    """A screen left behind asks a season just counted: nothing is written nor searched."""
    row = _followed(world)
    world.aired(row, [(1, 1, "2026-01-01"), (1, 2, "2026-01-08")])
    world.ownership.pairs = {(1, 1), (1, 2)}

    asked = world.seasons.ask(actor(ALICE), SHOW, 1)

    assert (asked.reused, asked.absorbed_count, asked.run_uid) == (False, 0, None)
    assert world.store.wanted.list_for_followed(row, kind="season") == []
    assert world.primes() == []


def test_a_season_held_whole_of_a_show_nobody_follows_opens_no_request(world: FollowWorld) -> None:
    """The same tap on a show nobody follows leaves no request row behind."""
    _hold_owned(world)
    held = world.shows.shows["tvdb:4242"]
    world.shows.shows["tvdb:4242"] = replace(held, owned=frozenset({(1, 1), (1, 2), (1, 3)}))

    asked = world.seasons.ask(actor(ALICE), OWNED, 1)

    assert (asked.reused, asked.absorbed_count, asked.run_uid) == (False, 0, None)
    assert world.store.follow.list_all() == []
    assert world.primes() == []


@pytest.mark.parametrize(
    ("season", "carried", "taken_again"),
    [
        (1, ((1, 1), (1, 2)), True),
        (1, ((1, 1), (1, 2), (1, 3)), False),
        (None, ((1, 1), (1, 2), (1, 3), (2, 1)), False),
    ],
    ids=["a double episode", "the whole season", "a pack of two seasons"],
)
def test_what_a_journeys_files_name_says_whether_the_season_is_coming(
    world: FollowWorld, season: int | None, carried: tuple[tuple[int, int], ...], taken_again: bool
) -> None:
    """A season an episode of which nothing brings is searched; one wholly inside a wider pack is not."""
    row = _followed(world)
    world.aired(row, [(1, 1, "2026-01-01"), (1, 2, "2026-01-08"), (1, 3, "2026-01-15"), (2, 1, "2026-02-01")])
    world.app_store.tunnels.save(
        Tunnel(id=TunnelId("t"), created_at=NOW, updated_at=NOW, media_key=SHOW.wire, season=season, carried=carried)
    )

    asked = world.seasons.ask(actor(ALICE), SHOW, 1)

    assert asked.reused is not taken_again
    assert world.primes() == ([row] if taken_again else [])


def _passes(world: FollowWorld) -> list[tuple[int, ...]]:
    """The rows each waiting pass is held to, in the order the supervisor would start them.

    Args:
        world: The world.

    Returns:
        One tuple for each waiting request, the next one first.
    """
    taken: list[tuple[int, ...]] = []
    runs = world.app_store.runs
    while (head := runs.first_queued(Lane.ACQUISITION)) is not None:
        taken.append(head.job.wanted_ids)
        world.clock += 1
        head.admit(None, world.clock)
        head.settle(Settlement.SUCCESS, world.clock)
        with world.app_store.immediate():
            runs.save(head)
    return taken


def _tap(world: FollowWorld, season: int) -> None:
    """Alice taps a season of :data:`SHOW`, a moment after what came before.

    Args:
        world: The world.
        season: The season.
    """
    world.clock += 1
    world.seasons.ask(actor(ALICE), SHOW, season)


def _missing(world: FollowWorld, *seasons: int) -> tuple[int, list[int]]:
    """Alice's follow with seasons searched in vain.

    Args:
        world: The world.
        *seasons: The seasons.

    Returns:
        The follow, and each season's row.
    """
    follow = _followed(world)
    return follow, [world.searched_row(follow, one, last_search_at=NOW - 60, outcome="not_found") for one in seasons]


def test_a_tapped_season_is_searched_alone_and_another_is_tapped_meanwhile(world: FollowWorld) -> None:
    """One tap asked the trackers of every missing season, and every one read « asked » for the whole search."""
    _follow_row, (first, second, third) = _missing(world, 1, 2, 3)

    _tap(world, 2)

    cards = world.facts.acquisitions([first, second, third])
    assert [cards[one].search_queued for one in (first, second, third)] == [False, True, False]
    assert [cards[one].search_under_way for one in (first, second, third)] == [False, True, False]
    assert {(one.season, one.searching) for one in world.facts.asked() if one.searching} == {(2, True)}

    _tap(world, 3)

    assert world.facts.acquisition(third).search_queued is True  # type: ignore[union-attr]
    assert sorted(_passes(world)) == [(second,), (third,)]


@pytest.mark.parametrize(
    ("taps", "order"),
    [
        ((1, 2), (2, 1)),
        ((1, 2, 3), (3, 2, 1)),
        ((1, 2, 1), (1, 2)),  # tapped again while it waits: first again
    ],
)
def test_the_season_tapped_last_is_searched_first(
    world: FollowWorld, taps: tuple[int, ...], order: tuple[int, ...]
) -> None:
    """A row once tapped stayed « manual », and two of them kept the order of their rows."""
    _follow_row, rows = _missing(world, 1, 2, 3)

    for season in taps:
        _tap(world, season)

    assert _passes(world) == [(rows[season - 1],) for season in order]


def test_a_season_tapped_again_once_searched_goes_before_one_that_waits(world: FollowWorld) -> None:
    """Season 1 tapped, searched, season 2 tapped, season 1 tapped again: season 1 goes first."""
    _follow_row, (first, second) = _missing(world, 1, 2)
    _tap(world, 1)
    assert _passes(world) == [(first,)]

    _tap(world, 2)
    _tap(world, 1)

    assert _passes(world) == [(first,), (second,)]


def test_a_season_split_by_itself_is_said_by_its_episodes_never_as_a_season(world: FollowWorld) -> None:
    """A person's season with no pack: each episode is theirs and asked, the season itself no longer awaited."""
    follow = _followed(world)
    world.aired(follow, [(1, 1, "2020-01-01"), (1, 2, "2020-01-08")])
    world.seasons.ask(actor(ALICE), SHOW, 1)
    (season,) = world.store.wanted.list_for_followed(follow, kind="season")

    fall_back_to_episodes(world.store, season, now=NOW, event_bus=EventBus(), episodes=(1, 2))

    assert {(one.season, one.episode, one.missing) for one in world.facts.asked()} == {(1, 1, False), (1, 2, False)}
