"""What is on its way to the library: the releases taken and the journeys not ended, read together.

The operator, 2026-12-30, several seasons recovering at once: seasons on their way were said missing, and each
screen counted them its own way.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from personalscraper.acquire.arriving import read_arriving
from personalscraper.acquire.domain import WantedItem
from personalscraper.app.acquisition.model import AcquisitionKey
from personalscraper.app.tunnels.facts import AcquireFacts
from personalscraper.app.tunnels.model import BlockReason, Resumes, Rung, Tunnel, TunnelId, TunnelState
from personalscraper.app.tunnels.on_its_way import NOTHING_COMING, OnItsWay
from personalscraper.core.ownership import OwnershipUnknown
from tests.unit.app.acquisition.follow_world import ALICE, NOW, FollowWorld, actor

SHOW = AcquisitionKey.parse("tvdb:81189")
HASH = "a" * 40


@pytest.fixture
def world(tmp_path: Path) -> Iterator[FollowWorld]:
    """A followed show whose season 3 aired two episodes and season 4 one, none held.

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The world.
    """
    built = FollowWorld(tmp_path)
    built.follows.create(actor(ALICE), SHOW, title="Breaking Bad", kind="show", year=2008)
    built.settle_all()
    built.aired(1, [(3, 1, "2026-01-01"), (3, 2, "2026-01-08"), (4, 1, "2026-02-01")])
    try:
        yield built
    finally:
        built.close()


def _journey(world: FollowWorld, state: TunnelState, *, carried: tuple[tuple[int, int], ...] = ()) -> None:
    """A journey of season 3's pack.

    Args:
        world: The world.
        state: Where it stands.
        carried: The episodes its files name, once sorted.
    """
    blocked = state is TunnelState.BLOCKED
    world.app_store.tunnels.save(
        Tunnel(
            id=TunnelId("t"),
            created_at=NOW,
            updated_at=NOW,
            info_hash=HASH,
            media_key=SHOW.wire,
            season=3,
            carried=carried,
            rung=Rung.PLEX,
            state=state,
            block_reason=BlockReason.PLEX_MATCH if blocked else None,
            resumes=Resumes.HAND if blocked else None,
            blocked_since=NOW if blocked else None,
        )
    )


def _ask(world: FollowWorld, status: str) -> None:
    """Season 3's ask, its release's torrent held.

    Args:
        world: The world.
        status: The row's status.
    """
    world.grabbed(world.season_row(1, 3, status=status), HASH)


def _figures(world: FollowWorld) -> tuple[int, int]:
    """Season 3's count on its sheet, and the show's on the follows' list.

    Args:
        world: The world.

    Returns:
        Both.
    """
    seasons = {one.season: one for one in world.completeness.read(actor(ALICE), SHOW).seasons}
    (follow,) = world.follows.read_follows(actor(ALICE))
    assert seasons[4].on_its_way == 0
    return seasons[3].on_its_way, follow.on_its_way


@pytest.mark.parametrize("status", ["pending", "searching", "available"])
def test_a_season_asked_and_not_taken_yet_is_missing_on_no_screen(world: FollowWorld, status: str) -> None:
    """Its request stands, « Demandée » on its row: counted on its way, and no release said taken."""
    world.season_row(1, 3, status=status)
    assert _figures(world) == (2, 2)
    assert world.on_its_way.read().taken({"tvdb": 81189}) == frozenset()


@pytest.mark.parametrize("outcome", ["no_matching_season", "trackers_unavailable"])
def test_a_season_searched_in_vain_stays_asked_while_its_request_stands(world: FollowWorld, outcome: str) -> None:
    """Asked by a person: no card stands in the queue, no screen says it missing, and nothing brings it."""
    world.store.wanted.ask_by_person((world.searched_row(1, 3, last_search_at=NOW - 60, outcome=outcome),))
    assert _figures(world) == (2, 2)
    (follow,) = world.follows.read_follows(actor(ALICE))
    assert follow.only_asked == 2
    coming = world.on_its_way.read()
    assert (coming.only_asked({"tvdb": 81189}), coming.taken({"tvdb": 81189})) == ({(3, None)}, frozenset())


def test_the_seasons_asked_unread_leave_what_is_taken_and_are_logged_once(
    world: FollowWorld, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Whatever stops that part, the season downloading stays on its way, and the log says it once."""
    _ask(world, "grabbed")

    def unread() -> list[tuple[frozenset[str], int]]:
        """Fail, as an unreadable queue does."""
        raise ValueError("unreadable")

    reader = OnItsWay(app_db=tmp_path / "app.db", acquire_db=world.acquire_db, asked=unread)
    with caplog.at_level("WARNING"):
        read = [reader.read().of({"tvdb": 81189}) for _ in range(3)]
    assert read == [frozenset({(3, None)})] * 3
    assert caplog.text.count("asked_seasons_unreadable") == 1


def test_a_paused_follows_ask_brings_nothing(world: FollowWorld) -> None:
    """No pass takes a paused follow's row: its season stays missing."""
    world.season_row(1, 3)
    world.follows.set_pause(actor(ALICE), SHOW, True)
    assert _figures(world) == (0, 0)


def test_a_release_taken_brings_its_season_before_its_journey_opens(world: FollowWorld) -> None:
    """Downloading: both episodes are on their way, on the list as on the sheet."""
    _ask(world, "grabbed")
    assert _figures(world) == (2, 2)


@pytest.mark.parametrize("state", [TunnelState.QUEUED, TunnelState.RUNNING, TunnelState.BLOCKED])
def test_a_journey_brings_what_its_files_name(world: FollowWorld, state: TunnelState) -> None:
    """Sorted, the pack names one episode of the two: the other is missing."""
    _ask(world, "grabbed")
    _journey(world, state)
    assert _figures(world) == (2, 2)
    _journey(world, state, carried=((3, 1),))
    assert _figures(world) == (1, 1)
    (season,) = [one for one in world.completeness.read(actor(ALICE), SHOW).seasons if one.season == 3]
    assert [one.on_its_way for one in season.episodes] == [True, False]


def test_a_season_filed_is_on_its_way_until_the_library_counts_it(world: FollowWorld) -> None:
    """Its ask closed at the filing and its Plex check owed: on its way, then held, never missing between."""
    _ask(world, "done")
    _journey(world, TunnelState.QUEUED, carried=((3, 1), (3, 2)))
    assert _figures(world) == (2, 2)
    world.ownership.pairs = {(3, 1), (3, 2)}
    assert _figures(world) == (0, 0)


@pytest.mark.parametrize("state", [TunnelState.DONE, TunnelState.CLOSED])
def test_a_journey_ended_brings_nothing_more(world: FollowWorld, state: TunnelState) -> None:
    """Ended, the ask still holding its torrent: what it left out is missing again."""
    _ask(world, "grabbed")
    _journey(world, state)
    assert _figures(world) == (0, 0)


def test_a_show_whose_pass_still_searches_says_what_already_comes(tmp_path: Path) -> None:
    """One season downloading while the pass searches the next: « acquiring », never « verifying » to its end."""
    world = FollowWorld(tmp_path)
    try:
        world.follows.create(actor(ALICE), SHOW, title="Breaking Bad", kind="show", year=2008)
        world.aired(1, [(3, 1, "2026-01-01"), (4, 1, "2026-02-01")])
        assert [one.status for one in world.follows.read_follows(actor(ALICE))] == ["verifying"]
        _ask(world, "grabbed")
        assert [one.status for one in world.follows.read_follows(actor(ALICE))] == ["acquiring"]
    finally:
        world.close()


def test_a_film_added_by_hand_says_one_thing_on_the_follows_and_in_the_queue(tmp_path: Path) -> None:
    """Its journey under way: « acquiring » with no next search, and no card of its waiting request beside its own."""
    world = FollowWorld(tmp_path)
    try:
        film = AcquisitionKey.parse("tmdb:10001")
        world.follows.create(actor(ALICE), film, title="Nebula", kind="movie", year=2026)
        world.settle_all()
        world.store.wanted.add(
            WantedItem(media_ref=film.ref(), kind="movie", status="pending", enqueued_at=NOW, followed_id=1)
        )
        cards = AcquireFacts(
            open_store=world.open_store,
            name_of=lambda account: (str(account), False),
            owner=lambda: ALICE,
            on_its_way=world.on_its_way,
        )
        assert len(cards.open_acquisitions()) == 1
        journey = Tunnel(id=TunnelId("t"), created_at=NOW, updated_at=NOW, info_hash=HASH, media_key=film.wire)
        world.app_store.tunnels.save(journey)
        (follow,) = world.follows.read_follows(actor(ALICE))
        assert (follow.status, follow.next_search_at) == ("acquiring", None)
        assert cards.open_acquisitions() == []
        journey.done(NOW)
        world.app_store.tunnels.save(journey)
        assert [one.status for one in world.follows.read_follows(actor(ALICE))] == ["unverified"]
        assert len(cards.open_acquisitions()) == 1
    finally:
        world.close()


def test_a_download_that_will_never_be_filed_is_on_its_way_nowhere(world: FollowWorld) -> None:
    """Kept for its seeding, the pack waited « to handle » in the queue while the follows said « acquiring »."""
    world.settle_all()
    _ask(world, "grabbed")
    assert [one.status for one in world.follows.read_follows(actor(ALICE))] == ["acquiring"]

    world.never_filed = lambda torrents: {HASH.lower()} & set(torrents)

    assert _figures(world) == (0, 0)
    # Its other season, never searched, is what the follow says now.
    assert [one.status for one in world.follows.read_follows(actor(ALICE))] == ["unverified"]
    assert not world.on_its_way.taken_now().brings(SHOW.ref(), 3, 1)  # nor for the engine


def test_a_film_whose_download_will_never_be_filed_is_not_acquiring(tmp_path: Path) -> None:
    """The same of a film: its card waits for a person, and its follow no longer says that it comes."""
    world = FollowWorld(tmp_path)
    try:
        film = AcquisitionKey.parse("tmdb:10001")
        world.follows.create(actor(ALICE), film, title="Nebula", kind="movie", year=2026)
        world.settle_all()
        row = world.store.wanted.add(
            WantedItem(media_ref=film.ref(), kind="movie", status="grabbed", enqueued_at=NOW, followed_id=1)
        )
        world.grabbed(row, HASH)
        assert [one.status for one in world.follows.read_follows(actor(ALICE))] == ["acquiring"]
        world.never_filed = set
        assert [one.status for one in world.follows.read_follows(actor(ALICE))] == ["pending"]
    finally:
        world.close()


@pytest.mark.parametrize("carried", [(), ((3, 1), (3, 2))], ids=["whole", "its episodes named"])
def test_a_season_added_by_hand_says_one_thing_on_the_follows_and_in_the_queue(
    tmp_path: Path, carried: tuple[tuple[int, int], ...]
) -> None:
    """Asked whole, every aired episode of it brought by hand: no next search and no second card, sorted or not."""
    world = FollowWorld(tmp_path)
    try:
        show = AcquisitionKey.parse("tvdb:81189")
        world.follows.create(actor(ALICE), show, title="Breaking Bad", kind="show", year=2008)
        world.settle_all()
        world.aired(1, [(3, 1, "2020-01-01"), (3, 2, "2020-01-08")])
        world.store.wanted.add(
            WantedItem(
                media_ref=show.ref(),
                kind="season",
                status="pending",
                enqueued_at=NOW,
                followed_id=1,
                season=3,
                last_search_at=NOW - 3_600,
            )
        )
        cards = AcquireFacts(
            open_store=world.open_store,
            name_of=lambda account: (str(account), False),
            owner=lambda: ALICE,
            open_ownership=lambda: world.ownership,
            on_its_way=world.on_its_way,
        )
        journey = Tunnel(
            id=TunnelId("t"),
            created_at=NOW,
            updated_at=NOW,
            info_hash=HASH,
            media_key=show.wire,
            season=3,
            carried=carried,
        )
        world.app_store.tunnels.save(journey)
        (follow,) = world.follows.read_follows(actor(ALICE))
        assert (follow.next_search_at, cards.open_acquisitions()) == (None, [])
        journey.done(NOW)
        world.app_store.tunnels.save(journey)
        (follow,) = world.follows.read_follows(actor(ALICE))
        assert follow.next_search_at is not None
        assert len(cards.open_acquisitions()) == 1
    finally:
        world.close()


@pytest.mark.parametrize(
    ("unknown", "held_back"), [(None, False), ("scan_running", True)], ids=["library read", "library unread"]
)
def test_a_season_of_a_library_nobody_can_read_waits_for_what_comes(
    tmp_path: Path, unknown: str | None, held_back: bool
) -> None:
    """One episode of two comes: the season is asked, but not while nobody can say what the library lacks."""
    world = FollowWorld(tmp_path)
    try:
        show = AcquisitionKey.parse("tvdb:81189")
        world.follows.create(actor(ALICE), show, title="Breaking Bad", kind="show", year=2008)
        world.settle_all()
        world.aired(1, [(3, 1, "2020-01-01"), (3, 2, "2020-01-08")])
        season = WantedItem(
            media_ref=show.ref(),
            kind="season",
            status="pending",
            enqueued_at=NOW,
            followed_id=1,
            season=3,
            last_search_at=NOW - 3_600,
        )
        world.store.wanted.add(season)
        journey = Tunnel(
            id=TunnelId("t"), created_at=NOW, updated_at=NOW, info_hash=HASH, media_key=show.wire, carried=((3, 1),)
        )
        world.app_store.tunnels.save(journey)
        world.ownership.unknown = unknown

        engine = MagicMock()
        engine.owns.side_effect = OwnershipUnknown("scan_running") if unknown else (lambda *_a, **_k: False)
        del engine.why_unknown  # the engine's checker raises
        assert read_arriving(world.store, world.on_its_way, engine).holds_back(season) is held_back
        (follow,) = world.follows.read_follows(actor(ALICE))
        assert (follow.next_search_at is None) is held_back
    finally:
        world.close()


def test_databases_not_there_bring_nothing(tmp_path: Path) -> None:
    """A first start reads no figure from files nothing wrote."""
    assert OnItsWay(app_db=tmp_path / "app.db", acquire_db=tmp_path / "acquire.db").read() == NOTHING_COMING
