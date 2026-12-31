"""The carried writes of the acquisition store: a follow, its requester, a wanted row, a medium in flight.

Each keeps the date it is given, answers ``carried``, ``already there`` or ``differs`` and never
overwrites, refuses what the API refuses with the API's own code, and announces and asks nothing.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import pytest

from personalscraper.acquire._provenance_store import ProvenanceRow
from personalscraper.acquire._wanted_store import _WantedSubStore
from personalscraper.acquire.catalogue import CatalogueStore
from personalscraper.acquire.domain import FollowedSeries, WantedItem
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.acquisition.carried import (
    carry_follow,
    carry_in_flight,
    carry_requester,
    carry_wanted,
)
from personalscraper.app.errors import AppRefusal, RefusalCode
from personalscraper.core.carried import CarriedAnswer
from personalscraper.core.event_bus import Event
from personalscraper.core.identity import MediaRef
from tests._aired import seed_status
from tests.fixtures.acquire_rows import remove_follow_row
from tests.unit.app.acquisition.follow_world import OWNER, FollowWorld

SHOW = MediaRef(tvdb_id=81189, tmdb_id=1396, imdb_id="tt0903747")
FILM = MediaRef(tmdb_id=603)
#: Dates long before any clock the test world runs, so a stamp of « now » cannot pass for them.
FOLLOWED_AT = 1_600_000_000
ASKED_AT = 1_600_000_100
HASH = "a" * 40
OTHER_HASH = "b" * 40


@pytest.fixture
def world(tmp_path: Path) -> Iterator[FollowWorld]:
    """The stores, the queue and the bus of one test.

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The world.
    """
    built = FollowWorld(tmp_path)
    yield built
    built.close()


def _series(**changes: object) -> FollowedSeries:
    """An invented show follow as v0 held it.

    Args:
        **changes: Fields replaced.

    Returns:
        The follow.
    """
    base = FollowedSeries(media_ref=SHOW, title="Invented Show", added_at=FOLLOWED_AT, kind="show", year=2008)
    return replace(base, **changes)  # type: ignore[arg-type]


def _carry_show(world: FollowWorld) -> int:
    """Carry the invented show and give its v1 row.

    Args:
        world: The test world.

    Returns:
        The follow's row.
    """
    carry_follow(world.open_store, _series())
    [row] = world.store.follow.find_all_by_ref(SHOW, kind="show")
    assert row.id is not None
    return row.id


def _wanted(**changes: object) -> WantedItem:
    """An invented episode row as v0 held it.

    Args:
        **changes: Fields replaced.

    Returns:
        The row.
    """
    base = WantedItem(
        media_ref=SHOW,
        kind="episode",
        status="abandoned",
        enqueued_at=FOLLOWED_AT,
        season=1,
        episode=2,
        last_search_at=FOLLOWED_AT + 50,
        attempts=7,
        tried_hashes=(HASH, OTHER_HASH),
        followed_id=1,
    )
    return replace(base, **changes)  # type: ignore[arg-type]


def _journey(**changes: object) -> ProvenanceRow:
    """An invented medium v0 had ingested and not filed.

    Args:
        **changes: Fields replaced.

    Returns:
        The journey.
    """
    base = ProvenanceRow(
        info_hash=HASH,
        followed_id=999,
        media_ref=SHOW,
        kind="episode",
        ingest_path="/staging/097/Invented.S01E02",
        current_path="/staging/097/Invented.S01E02",
        scraped_ref=None,
        dispatch_path=None,
        grabbed_at=FOLLOWED_AT,
        ingested_at=FOLLOWED_AT + 10,
        scraped_at=None,
        dispatched_at=None,
        status="ingested",
        release_name="Invented.S01E02.1080p",
        season=1,
        episode=2,
    )
    return replace(base, **changes)  # type: ignore[arg-type]


def _refused(code: RefusalCode, excinfo: pytest.ExceptionInfo[AppRefusal], *fields: str) -> None:
    """Assert a refusal's code, and the fields it names when asked.

    Args:
        code: The code expected.
        excinfo: The raised refusal.
        *fields: The fields ``request.invalid`` names.
    """
    assert excinfo.value.code is code
    if fields:
        assert excinfo.value.params["fields"] == list(fields)


# ── the follow ───────────────────────────────────────────────────────────


def test_a_carried_follow_keeps_its_date_and_its_metadata(world: FollowWorld) -> None:
    """The follow is written as v0 held it, its date included, with no requester of its own."""
    answer = carry_follow(
        world.open_store,
        _series(active=False, original_title="Original"),
        poster_url="https://example.invalid/poster.jpg",
        overview="A synopsis.",
        series_status="Ended",
    )

    assert answer is CarriedAnswer.CARRIED
    [found] = world.store.follow.find_all_by_ref(SHOW, kind="show")
    row = world.row(found.id or 0)
    assert (row.added_at, row.title, row.year, row.active) == (FOLLOWED_AT, "Invented Show", 2008, False)
    assert (row.media_ref, row.original_title, row.scope, row.removed_at) == (SHOW, "Original", "follow", None)
    card = world.store.follow.card(row.id or 0)
    assert card is not None
    assert (card.poster_url, card.series_status) == ("https://example.invalid/poster.jpg", "Ended")
    assert world.requesters(row.id or 0) == {}


def test_a_follow_carried_twice_is_already_there(world: FollowWorld) -> None:
    """A second run writes nothing."""
    carry_follow(world.open_store, _series(), series_status="Ended")

    assert carry_follow(world.open_store, _series(), series_status="Ended") is CarriedAnswer.ALREADY_THERE
    assert len(world.store.follow.list_all()) == 1


def test_a_follow_v1_changed_differs_and_is_left(world: FollowWorld) -> None:
    """A pause made in v1 between two runs is kept."""
    followed_id = _carry_show(world)
    world.store.follow.set_active(followed_id, False)

    assert carry_follow(world.open_store, _series()) is CarriedAnswer.DIFFERS
    assert world.row(followed_id).active is False


def test_a_metadata_v0_never_knew_is_no_difference(world: FollowWorld) -> None:
    """A poster or a status v1 resolved since does not make the line differ."""
    followed_id = _carry_show(world)
    seed_status(world.store, followed_id, "Continuing")

    assert carry_follow(world.open_store, _series()) is CarriedAnswer.ALREADY_THERE


def test_an_original_language_detect_healed_since_is_no_difference(world: FollowWorld) -> None:
    """v0 never knew the original language: the one detect stored since does not make the line differ (row 857)."""
    followed_id = _carry_show(world)
    world.store.follow.merge_metadata(followed_id, poster_url=None, overview=None, year=None, original_language="fr")

    assert carry_follow(world.open_store, _series()) is CarriedAnswer.ALREADY_THERE


def test_a_follow_of_the_other_kind_under_the_same_ids_is_never_overwritten(world: FollowWorld) -> None:
    """The engine's ``add`` would turn that row into the carried kind: the carried form leaves it."""
    followed_id = world.legacy_follow(SHOW, kind="movie", title="Their film")

    assert carry_follow(world.open_store, _series()) is CarriedAnswer.DIFFERS
    assert (world.row(followed_id).kind, world.row(followed_id).title) == ("movie", "Their film")


def test_a_follow_cut_before_its_end_leaves_nothing(world: FollowWorld) -> None:
    """The follow and its metadata are one write: a cut run is simply run again."""
    with patch.object(CatalogueStore, "note_status", side_effect=RuntimeError("cut")):
        with pytest.raises(RuntimeError):
            carry_follow(world.open_store, _series(), series_status="Ended")

    assert world.store.follow.list_all() == []
    assert carry_follow(world.open_store, _series(), series_status="Ended") is CarriedAnswer.CARRIED


def test_a_follow_with_an_id_the_api_refuses_is_refused(world: FollowWorld) -> None:
    """``createFollow`` refuses a provider id no provider can hold; so does the carried form."""
    with pytest.raises(AppRefusal) as refused:
        carry_follow(world.open_store, _series(media_ref=MediaRef(tvdb_id=0)))

    _refused(RefusalCode.REQUEST_INVALID, refused, "providerId")
    assert world.store.follow.list_all() == []


def test_a_follow_two_rows_hold_is_refused_as_ambiguous(world: FollowWorld) -> None:
    """Two rows holding the ids are a duplicate the carried form does not choose between."""
    world.legacy_follow(MediaRef(tvdb_id=81189))
    world.legacy_follow(MediaRef(tmdb_id=1396))

    with pytest.raises(AppRefusal) as refused:
        carry_follow(world.open_store, _series())

    _refused(RefusalCode.FOLLOW_AMBIGUOUS, refused)


# ── its requester ────────────────────────────────────────────────────────


def _carry_owner(world: FollowWorld, **changes: object) -> CarriedAnswer:
    """Carry the owner's ask on the invented show.

    Args:
        world: The test world.
        **changes: Arguments replaced.

    Returns:
        The answer.
    """
    arguments: dict[str, object] = {"ref": SHOW, "kind": "show", "account": OWNER, "since": ASKED_AT}
    arguments.update(changes)
    return carry_requester(world.open_store, world.app_store, **arguments)  # type: ignore[arg-type]


def test_a_carried_requester_keeps_its_date_and_its_settings(world: FollowWorld) -> None:
    """The ask is written as given."""
    followed_id = _carry_show(world)

    assert _carry_owner(world, floor=1080, paused=True) is CarriedAnswer.CARRIED
    [requester] = world.store.requesters.list_for(followed_id)
    assert (requester.account_id, requester.via, requester.since) == (OWNER, "follow", ASKED_AT)
    assert (requester.floor, requester.paused) == (1080, True)


def test_a_requester_carried_twice_is_already_there(world: FollowWorld) -> None:
    """A second run writes nothing."""
    _carry_show(world)
    _carry_owner(world)

    assert _carry_owner(world) is CarriedAnswer.ALREADY_THERE


def test_a_requester_v1_changed_differs_and_is_left(world: FollowWorld) -> None:
    """A pause the owner set in v1 is kept."""
    followed_id = _carry_show(world)
    _carry_owner(world)

    assert _carry_owner(world, paused=True) is CarriedAnswer.DIFFERS
    assert world.requesters(followed_id)[OWNER] == ("follow", None, False)


def test_a_requester_of_a_follow_v1_removed_differs(world: FollowWorld) -> None:
    """An ask is not written onto a follow removed since."""
    followed_id = _carry_show(world)
    remove_follow_row(world.store, followed_id, now=ASKED_AT)

    assert _carry_owner(world) is CarriedAnswer.DIFFERS
    assert world.requesters(followed_id) == {}


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"account": AccountId("account-nobody")}, RefusalCode.ACCOUNT_UNKNOWN),
        ({"ref": MediaRef(tvdb_id=5)}, RefusalCode.ACQUISITION_NOT_FOUND),
        ({"kind": "serial"}, RefusalCode.REQUEST_INVALID),
        ({"floor": 480}, RefusalCode.REQUEST_INVALID),
    ],
)
def test_a_requester_the_api_would_refuse_is_refused(
    world: FollowWorld, changes: dict[str, object], code: RefusalCode
) -> None:
    """Each refusal carries the API's code, and nothing is written."""
    followed_id = _carry_show(world)

    with pytest.raises(AppRefusal) as refused:
        _carry_owner(world, **changes)

    _refused(code, refused)
    assert world.requesters(followed_id) == {}


# ── a wanted row ─────────────────────────────────────────────────────────


def test_a_carried_wanted_row_keeps_its_dates_status_and_tried_releases(world: FollowWorld) -> None:
    """The row is written whole on the v1 follow, its torrent included."""
    followed_id = _carry_show(world)
    item = _wanted(status="grabbed", grabbed_hash=OTHER_HASH, tried_hashes=(HASH,))

    carried = carry_wanted(world.open_store, SHOW, "show", item)

    assert carried.answer is CarriedAnswer.CARRIED
    row = world.store.wanted.get(carried.wanted_id)
    assert row is not None
    assert (row.followed_id, row.status, row.season, row.episode) == (followed_id, "grabbed", 1, 2)
    assert (row.enqueued_at, row.last_search_at, row.attempts) == (FOLLOWED_AT, FOLLOWED_AT + 50, 7)
    assert (row.grabbed_hash, row.tried_hashes) == (OTHER_HASH, (HASH,))


def test_a_wanted_row_carried_twice_is_already_there(world: FollowWorld) -> None:
    """A second run writes nothing and names the same row."""
    followed_id = _carry_show(world)
    first = carry_wanted(world.open_store, SHOW, "show", _wanted())

    second = carry_wanted(world.open_store, SHOW, "show", _wanted())

    assert (second.answer, second.wanted_id) == (CarriedAnswer.ALREADY_THERE, first.wanted_id)
    assert len(world.store.wanted.list_for_followed(followed_id, kind="episode")) == 1


def test_a_wanted_row_v1_changed_differs_and_is_left(world: FollowWorld) -> None:
    """A status v1 moved is kept."""
    _carry_show(world)
    first = carry_wanted(world.open_store, SHOW, "show", _wanted(status="pending"))
    world.store.wanted.set_status(first.wanted_id, "done")

    second = carry_wanted(world.open_store, SHOW, "show", _wanted(status="pending"))

    assert (second.answer, second.wanted_id) == (CarriedAnswer.DIFFERS, first.wanted_id)
    row = world.store.wanted.get(first.wanted_id)
    assert row is not None and row.status == "done"


def test_two_episodes_of_one_season_are_two_lines(world: FollowWorld) -> None:
    """The episode is part of the key."""
    followed_id = _carry_show(world)
    carry_wanted(world.open_store, SHOW, "show", _wanted(episode=2))

    second = carry_wanted(world.open_store, SHOW, "show", _wanted(episode=3))

    assert second.answer is CarriedAnswer.CARRIED
    assert [row.episode for row in world.store.wanted.list_for_followed(followed_id, kind="episode")] == [2, 3]


def test_a_wanted_row_cut_before_its_end_leaves_nothing(world: FollowWorld) -> None:
    """The row and its tried releases are one write: a cut run is simply run again."""
    followed_id = _carry_show(world)
    with patch.object(_WantedSubStore, "append_tried_hash", side_effect=RuntimeError("cut")):
        with pytest.raises(RuntimeError):
            carry_wanted(world.open_store, SHOW, "show", _wanted())

    assert world.store.wanted.list_for_followed(followed_id, kind="episode") == []
    assert carry_wanted(world.open_store, SHOW, "show", _wanted()).answer is CarriedAnswer.CARRIED


def test_an_absorbed_episode_points_at_the_carried_season(world: FollowWorld) -> None:
    """The caller names the season row carried before it."""
    _carry_show(world)
    season = carry_wanted(world.open_store, SHOW, "show", _wanted(kind="season", episode=None, tried_hashes=()))

    episode = carry_wanted(world.open_store, SHOW, "show", _wanted(status="absorbed", absorbed_by=season.wanted_id))

    row = world.store.wanted.get(episode.wanted_id)
    assert row is not None and row.absorbed_by == season.wanted_id


@pytest.mark.parametrize(
    ("item", "code", "field"),
    [
        (_wanted(kind="season", season=0, episode=None), RefusalCode.REQUEST_INVALID, "season"),
        (_wanted(season=None), RefusalCode.REQUEST_INVALID, "season"),
        (_wanted(kind="season"), RefusalCode.REQUEST_INVALID, "episode"),
        (_wanted(kind="movie", season=None, episode=None), RefusalCode.REQUEST_INVALID, "kind"),
        (_wanted(absorbed_by=404), RefusalCode.REQUEST_INVALID, "absorbedBy"),
        (_wanted(media_ref=MediaRef(tvdb_id=0)), RefusalCode.REQUEST_INVALID, "providerId"),
    ],
)
def test_a_wanted_row_the_api_would_refuse_is_refused(
    world: FollowWorld, item: WantedItem, code: RefusalCode, field: str
) -> None:
    """Each refusal carries the API's code, and nothing is written."""
    followed_id = _carry_show(world)

    with pytest.raises(AppRefusal) as refused:
        carry_wanted(world.open_store, SHOW, "show", item)

    _refused(code, refused, field)
    for kind in ("episode", "season", "movie"):
        assert world.store.wanted.list_for_followed(followed_id, kind=kind) == []  # type: ignore[arg-type]


def test_a_wanted_row_with_no_follow_is_refused(world: FollowWorld) -> None:
    """The parent is carried first: a row with none is refused as the API refuses an unknown key."""
    with pytest.raises(AppRefusal) as refused:
        carry_wanted(world.open_store, SHOW, "show", _wanted())

    _refused(RefusalCode.ACQUISITION_NOT_FOUND, refused)


# ── a medium in flight ───────────────────────────────────────────────────


def test_a_carried_medium_in_flight_keeps_its_dates_and_its_follow(world: FollowWorld) -> None:
    """The journey is written with the v1 follow in place of v0's row id."""
    followed_id = _carry_show(world)

    answer = carry_in_flight(world.open_store, _journey(), follow_ref=SHOW, follow_kind="show")

    assert answer is CarriedAnswer.CARRIED
    row = world.store.provenance.by_hash(HASH)
    assert row == replace(_journey(), followed_id=followed_id)


def test_a_medium_in_flight_carried_twice_is_already_there(world: FollowWorld) -> None:
    """A second run writes nothing, whatever the case of the hash."""
    _carry_show(world)
    carry_in_flight(world.open_store, _journey(), follow_ref=SHOW, follow_kind="show")

    answer = carry_in_flight(world.open_store, _journey(info_hash=HASH.upper()), follow_ref=SHOW, follow_kind="show")

    assert answer is CarriedAnswer.ALREADY_THERE


def test_two_media_in_flight_are_two_lines(world: FollowWorld) -> None:
    """The hash is the key."""
    carry_in_flight(world.open_store, _journey())

    second = carry_in_flight(world.open_store, _journey(info_hash=OTHER_HASH))

    assert second is CarriedAnswer.CARRIED
    assert world.store.provenance.by_hash(HASH) is not None
    assert world.store.provenance.by_hash(OTHER_HASH) is not None


def test_a_medium_v1_advanced_differs_and_is_left(world: FollowWorld) -> None:
    """A journey v1 moved on keeps v1's stage."""
    _carry_show(world)
    carry_in_flight(world.open_store, _journey(), follow_ref=SHOW, follow_kind="show")
    folder = world.store.provenance.by_hash(HASH)
    assert folder is not None and folder.current_path is not None
    world.store.provenance.set_scrape_run(folder.current_path, run_uid=None, scraped_at=FOLLOWED_AT + 90)

    assert carry_in_flight(world.open_store, _journey(), follow_ref=SHOW, follow_kind="show") is CarriedAnswer.DIFFERS
    row = world.store.provenance.by_hash(HASH)
    assert row is not None and row.status == "scraped"


@pytest.mark.parametrize(
    ("journey", "field"),
    [
        (_journey(info_hash="  "), "infoHash"),
        (_journey(status="dispatched"), "status"),
        (_journey(kind="album"), "kind"),
        (_journey(status="scraped", dispatch_path="/library/Invented (2020)"), "status"),
        (_journey(media_ref=MediaRef(tvdb_id=0, imdb_id="garbage")), "providerId"),
        (_journey(scraped_ref=MediaRef(tmdb_id=-5)), "providerId"),
    ],
)
def test_a_medium_in_flight_the_api_would_refuse_is_refused(
    world: FollowWorld, journey: ProvenanceRow, field: str
) -> None:
    """A filed medium is not one in flight; nothing is written."""
    with pytest.raises(AppRefusal) as refused:
        carry_in_flight(world.open_store, journey)

    _refused(RefusalCode.REQUEST_INVALID, refused, field)
    assert world.store.provenance.by_hash(journey.info_hash) is None


# ── silence ──────────────────────────────────────────────────────────────


def test_nothing_is_announced_and_nothing_is_asked(world: FollowWorld) -> None:
    """A bus that records stays empty, and no detection, search or job is queued."""
    heard: list[Event] = []
    world.bus.subscribe(Event, heard.append)

    _carry_show(world)
    _carry_owner(world)
    carry_wanted(world.open_store, SHOW, "show", _wanted(status="pending"))
    carry_in_flight(world.open_store, _journey(), follow_ref=SHOW, follow_kind="show")

    assert heard == []
    view = world.runs.queue_view()
    assert not view.acquisition_queued
    assert view.acquisition_running is None
