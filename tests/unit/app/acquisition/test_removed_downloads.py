"""A download removed from the torrent client is searched again at a person's tap, and by one search alone."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from personalscraper.acquire.domain import TORRENT_GONE, SeedObligation, WantedItem
from personalscraper.acquire.download_readings import DownloadReading
from personalscraper.acquire.events import AcquisitionChanged, TorrentRemoved
from personalscraper.app.acquisition.model import AcquisitionKey
from personalscraper.app.acquisition.seasons import HeldShow
from personalscraper.app.acquisition.triggers import AcquisitionRuns
from personalscraper.app.errors import AppConflict, AppForbidden, AppUnavailable, RefusalCode
from personalscraper.app.supervisor.model import Lane
from personalscraper.app.tunnels.model import Rung, Tunnel, TunnelId, TunnelState
from tests._aired import seed_show
from tests.unit.app.acquisition.follow_world import ALICE, BOB, DAVE, NOW, OWNER, FollowWorld, actor

SHOW = AcquisitionKey.parse("tvdb:81189")
FILM = AcquisitionKey.parse("tmdb:438631")
HASH = "a" * 40
OTHER = "b" * 40
SEASON = 3
AIRED = frozenset({(SEASON, 1), (SEASON, 2)})


@pytest.fixture
def world(tmp_path: Path) -> Iterator[FollowWorld]:
    """A followed show whose season 3 holds a torrent, two episodes aired and none held.

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The world.
    """
    built = FollowWorld(tmp_path)
    built.follows.create(actor(ALICE), SHOW, title="Breaking Bad", kind="show", year=2008)
    built.settle_all()
    built.aired(1, [(SEASON, 1, "2026-01-01"), (SEASON, 2, "2026-01-08")])
    try:
        yield built
    finally:
        built.close()


def _taken(world: FollowWorld, *, removed: bool = True, info_hash: str = HASH) -> int:
    """Season 3's request, holding a torrent the watcher read.

    Args:
        world: The world.
        removed: Whether two of its answers lacked it, and the client lacks it still; else it is paused.
        info_hash: Its torrent.

    Returns:
        The row.
    """
    row = world.season_row(1, SEASON, status="grabbed")
    world.grabbed(row, info_hash)
    _read(world, info_hash, removed=removed)
    return row


def _read(world: FollowWorld, info_hash: str, *, removed: bool) -> None:
    """Hold the watcher's reading of a torrent.

    Args:
        world: The world.
        info_hash: The torrent.
        removed: See :func:`_taken`.
    """
    gone = {"missed_at": NOW - 90, "removed_at": NOW - 30} if removed else {}
    world.store.download_readings.settle([DownloadReading(info_hash, "paused", 0.4, NOW - 100, **gone)])
    if removed:
        world.gone.add(info_hash)


def _search(world: FollowWorld) -> AcquisitionRuns:
    """The search a person asks of a follow.

    Args:
        world: The world.

    Returns:
        The service.
    """
    return AcquisitionRuns(
        open_store=world.open_store,
        runs=world.runs,
        owner=lambda: OWNER,
        clock=lambda: world.clock,
        removed=world.removed,
        on_its_way=world.on_its_way.taken_now,
    )


def _queued(world: FollowWorld) -> list[object]:
    """What waits in the acquisition lane.

    Args:
        world: The world.

    Returns:
        The requests.
    """
    return list(world.app_store.runs.queued(Lane.ACQUISITION))


def _still_taken(world: FollowWorld, row: int, info_hash: str = HASH) -> bool:
    """Whether a request still holds its torrent, nothing asked.

    Args:
        world: The world.
        row: The request.
        info_hash: The torrent.

    Returns:
        It.
    """
    held = world.store.wanted.get(row)
    assert held is not None
    return (held.status, held.grabbed_hash) == ("grabbed", info_hash) and _queued(world) == []


def test_the_season_is_counted_missing_and_a_tap_searches_it_once(world: FollowWorld) -> None:
    """The figures and the ask read one condition; the second tap finds the request waiting."""
    row = _taken(world)
    assert world.on_its_way.taken_now().taken(SHOW.ref()) == frozenset()
    said: list[object] = []
    world.bus.subscribe(TorrentRemoved, said.append)
    world.bus.subscribe(AcquisitionChanged, said.append)

    first = world.seasons.ask(actor(ALICE), SHOW, SEASON)
    second = world.seasons.ask(actor(ALICE), SHOW, SEASON)

    assert (first.reused, first.queued, second.reused, second.queued) == (False, True, True, False)
    assert len(_queued(world)) == 1
    held = world.store.wanted.get(row)
    assert held is not None and (held.status, held.grabbed_hash) == ("pending", None)
    assert world.store.wanted.list_tried_hashes(row) == (HASH,)
    assert world.store.wanted.grab_reason(row) == TORRENT_GONE
    assert [type(one) for one in said] == [TorrentRemoved, AcquisitionChanged]
    assert world.asked_of_client[-1] == {HASH}


def test_a_paused_torrent_is_on_its_way_and_the_client_is_not_asked(world: FollowWorld) -> None:
    """Never on a torrent only paused, or standing still."""
    row = _taken(world, removed=False)
    asked = len(world.asked_of_client)

    assert world.seasons.ask(actor(ALICE), SHOW, SEASON).reused
    assert _still_taken(world, row)
    assert len(world.asked_of_client) == asked
    assert world.on_its_way.taken_now().taken(SHOW.ref()) == {(SEASON, None)}


@pytest.mark.parametrize("ask", ["season", "search"])
@pytest.mark.parametrize(
    ("set_up", "refusal", "code"),
    [
        (lambda world: setattr(world, "client_silent", True), AppUnavailable, RefusalCode.ACQUISITION_CLIENT_SILENT),
        (lambda world: world.gone.clear(), AppConflict, RefusalCode.ACQUISITION_STILL_ARRIVING),
    ],
    ids=["silent", "back"],
)
def test_a_client_that_does_not_say_it_is_gone_refuses(
    world: FollowWorld,
    ask: str,
    set_up: Callable[[FollowWorld], object],
    refusal: type[AppConflict | AppUnavailable],
    code: RefusalCode,
) -> None:
    """The tap is a third reading, and it decides."""
    row = _taken(world)
    set_up(world)

    with pytest.raises(refusal) as refused:
        if ask == "season":
            world.seasons.ask(actor(ALICE), SHOW, SEASON)
        else:
            _search(world).search(actor(ALICE), SHOW)

    assert refused.value.code is code
    assert _still_taken(world, row)


#: The show by an id its row does not name, which the library alone links to it.
BY_LIBRARY = AcquisitionKey.parse("tmdb:1396")


@pytest.mark.parametrize("kind", ["season", "episode"])
@pytest.mark.parametrize("answer", ["silent", "back", "gone"])
@pytest.mark.parametrize("row_is", ["removed", "removed-by-another", "found-by-the-library"])
def test_a_row_the_ask_revives_or_finds_by_the_library_has_its_torrent_asked_too(
    world: FollowWorld, row_is: str, answer: str, kind: str
) -> None:
    """The client is asked of the very row the ask is written on, and one search leaves at the first tap or none."""
    seed_show(world.acquire_db, int(SHOW.provider_id), sorted(AIRED))
    show = HeldShow(ref=SHOW.ref(), title="Breaking Bad", year=2008, owned=frozenset())
    world.shows.shows |= {SHOW.wire: show, BY_LIBRARY.wire: show}
    if kind == "season":
        rows = [_taken(world)]
    else:
        rows = [world.episode(1, SEASON, one, "grabbed") for one in (1, 2)]
        for row in rows:
            world.grabbed(row, HASH)
        _read(world, HASH, removed=True)
    if row_is != "found-by-the-library":
        world.follows.remove(actor(ALICE), SHOW)
    who, key = {
        "removed": (ALICE, SHOW),
        "removed-by-another": (BOB, SHOW),
        "found-by-the-library": (ALICE, BY_LIBRARY),
    }[row_is]
    world.client_silent = answer == "silent"
    if answer == "back":
        world.gone.clear()

    if answer != "gone":
        with pytest.raises(AppUnavailable if answer == "silent" else AppConflict):
            world.seasons.ask(actor(who), key, SEASON)
        assert all(_still_taken(world, row) for row in rows)
        return
    asked = world.seasons.ask(actor(who), key, SEASON)

    assert (asked.reused, asked.queued, len(_queued(world))) == (False, True, 1)
    held = [world.store.wanted.get(row) for row in rows]
    assert [one.grabbed_hash for one in held if one is not None] == [None] * len(rows)


def test_a_request_given_another_torrent_is_left_alone(world: FollowWorld) -> None:
    """What was read removed is the former torrent: the row's new one downloads."""
    row = _taken(world)
    world.grabbed(row, OTHER)

    assert world.seasons.ask(actor(ALICE), SHOW, SEASON).reused
    assert _still_taken(world, row, OTHER)


def test_a_torrent_whose_journey_opened_is_the_journey_s(world: FollowWorld) -> None:
    """Its files arrived before it was removed: they are being filed."""
    row = _taken(world)
    world.app_store.tunnels.save(
        Tunnel(
            id=TunnelId("t"),
            created_at=NOW,
            updated_at=NOW,
            info_hash=HASH,
            media_key=SHOW.wire,
            season=SEASON,
            rung=Rung.PLEX,
            state=TunnelState.RUNNING,
        )
    )

    assert world.seasons.ask(actor(ALICE), SHOW, SEASON).reused
    assert _still_taken(world, row)


def test_the_client_is_asked_nothing_for_somebody_else(world: FollowWorld) -> None:
    """Refused to who sees the follow and is not in it, before anything is read of its torrent."""
    row = _taken(world)
    asked = len(world.asked_of_client)

    with pytest.raises(AppForbidden):
        world.seasons.ask(actor(DAVE), SHOW, SEASON)

    assert len(world.asked_of_client) == asked
    assert _still_taken(world, row)


@pytest.mark.parametrize("client", ["gone", "back", "silent"])
def test_who_joins_unseen_is_told_nothing_of_the_torrent(world: FollowWorld, client: str) -> None:
    """Searched again when it is gone, joined as it stands otherwise: the same answer each time."""
    row = _taken(world)
    world.shows.shows["tvdb:81189"] = HeldShow(title="Breaking Bad", year=2008, ref=SHOW.ref(), owned=frozenset())
    if client == "back":
        world.gone.clear()
    world.client_silent = client == "silent"

    answer = world.seasons.ask(actor(BOB), SHOW, SEASON)

    assert (answer.queued, answer.reused) == (True, False)
    assert set(world.requesters(1)) == {ALICE, BOB}
    assert _still_taken(world, row) is (client != "gone")


def test_a_search_puts_back_an_episode_and_twice_asks_one_run(world: FollowWorld) -> None:
    """« Chercher maintenant », for an episode as for a film: they have no other act."""
    row = world.episode(1, SEASON, 1, "grabbed")
    world.grabbed(row, HASH)
    _read(world, HASH, removed=True)

    first = _search(world).search(actor(ALICE), SHOW)
    second = _search(world).search(actor(ALICE), SHOW)

    assert first == second
    held = world.store.wanted.get(row)
    assert held is not None and (held.status, held.grabbed_hash) == ("pending", None)


def test_a_silent_client_refuses_no_search_of_what_waits(world: FollowWorld) -> None:
    """Another episode waits on a search: it is searched, the removed one left as it is."""
    row = _taken(world)
    world.episode(1, 4, 1, "pending")
    world.client_silent = True

    _search(world).search(actor(ALICE), SHOW)

    held = world.store.wanted.get(row)
    assert held is not None and held.grabbed_hash == HASH
    assert len(_queued(world)) == 1


def test_the_seeding_obligation_is_left_as_it_is(world: FollowWorld) -> None:
    """The former torrent owes what it owed: only the engine's own sweep releases it."""
    _taken(world)
    world.store.seed.add(
        SeedObligation(info_hash=HASH, source_tracker="c411", min_seed_time_s=259_200, min_ratio=1.0, added_at=NOW)
    )
    before = [tuple(row) for row in world.store._conn.execute("SELECT * FROM seed_obligation")]
    assert before

    world.seasons.ask(actor(ALICE), SHOW, SEASON)

    assert [tuple(row) for row in world.store._conn.execute("SELECT * FROM seed_obligation")] == before


@pytest.mark.parametrize("kind", ["season", "episode"])
def test_a_season_whose_download_will_never_be_filed_is_searched_again_without_it(
    world: FollowWorld, kind: str
) -> None:
    """The screens say it missing: so does the ask. Its torrent stays held and owing, its release is never retaken."""
    if kind == "season":
        rows = [_taken(world, removed=False)]
    else:
        # Mostly held: episode 3 alone is lacking, and its own torrent will never be filed.
        world.aired(1, [(SEASON, one, "2026-01-01") for one in (1, 2, 3)])
        world.ownership.pairs = {(SEASON, 1), (SEASON, 2)}
        rows = [world.episode(1, SEASON, 3, "grabbed")]
        world.grabbed(rows[0], HASH)
    world.store.seed.add(
        SeedObligation(info_hash=HASH, source_tracker="c411", min_seed_time_s=259_200, min_ratio=1.0, added_at=NOW)
    )
    owed = [tuple(row) for row in world.store._conn.execute("SELECT * FROM seed_obligation")]
    said: list[object] = []
    world.bus.subscribe(TorrentRemoved, said.append)
    assert world.seasons.ask(actor(ALICE), SHOW, SEASON).reused
    world.never_filed = lambda torrents: {HASH} & torrents.keys()
    assert world.on_its_way.taken_now().taken(SHOW.ref()) == frozenset()

    first = world.seasons.ask(actor(ALICE), SHOW, SEASON)
    second = world.seasons.ask(actor(ALICE), SHOW, SEASON)

    assert (first.reused, first.queued, second.reused, second.queued) == (False, True, True, False)
    assert len(_queued(world)) == 1
    held = world.store.wanted.get(rows[0])
    assert held is not None and (held.status, held.grabbed_hash) == ("pending", None)
    # THE TORRENT: tried, so no search takes it again; never said removed; its obligation as it was.
    assert world.store.wanted.list_tried_hashes(rows[0]) == (HASH,)
    assert not world.store.wanted.tried_a_removed(rows[0])
    assert world.store.wanted.grab_reason(rows[0]) is None
    assert said == []
    assert [tuple(row) for row in world.store._conn.execute("SELECT * FROM seed_obligation")] == owed


@pytest.mark.parametrize("kind", ["season", "episode", "film"])
def test_a_search_takes_again_what_will_never_be_filed_without_its_release(world: FollowWorld, kind: str) -> None:
    """« Chercher maintenant » does as the season's ask: one search, the torrent and what it owes left as they are."""
    key = FILM if kind == "film" else SHOW
    if kind == "film":
        world.follows.create(actor(ALICE), FILM, title="Dune", kind="movie", year=2021)
        world.settle_all()
        world.store._conn.execute("DELETE FROM wanted")  # noqa: SLF001 — the film has the one ask, grabbed
        row = world.store.wanted.add(
            WantedItem(
                media_ref=FILM.ref(),
                kind="movie",
                status="grabbed",
                enqueued_at=NOW,
                followed_id=2,
                season=None,
                episode=None,
            )
        )
    elif kind == "season":
        row = world.season_row(1, SEASON, status="grabbed")
    else:
        row = world.episode(1, SEASON, 1, "grabbed")
    world.grabbed(row, HASH)
    # Another request's download still runs: it is left alone.
    running = world.episode(1, 4, 1, "grabbed")
    world.grabbed(running, OTHER)
    world.store.seed.add(
        SeedObligation(info_hash=HASH, source_tracker="c411", min_seed_time_s=259_200, min_ratio=1.0, added_at=NOW)
    )
    owed = [tuple(one) for one in world.store._conn.execute("SELECT * FROM seed_obligation")]
    said: list[object] = []
    world.bus.subscribe(TorrentRemoved, said.append)
    with pytest.raises(AppConflict) as nothing:
        _search(world).search(actor(ALICE), key)
    assert nothing.value.code is RefusalCode.ACQUISITION_NOTHING_SOUGHT
    world.never_filed = lambda torrents: {HASH} & torrents.keys()
    if kind == "film":
        # Its panel offers the search: nothing of it is said coming.
        assert {one.title: one.status for one in world.follows.read_follows(actor(ALICE))}["Dune"] == "pending"

    first = _search(world).search(actor(ALICE), key)
    second = _search(world).search(actor(ALICE), key)

    assert first == second
    assert len(_queued(world)) == 1
    held, other = world.store.wanted.get(row), world.store.wanted.get(running)
    assert held is not None and (held.status, held.grabbed_hash) == ("pending", None)
    assert other is not None and (other.status, other.grabbed_hash) == ("grabbed", OTHER)
    assert world.store.wanted.list_tried_hashes(row) == (HASH,)
    assert not world.store.wanted.tried_a_removed(row)
    assert said == []
    assert [tuple(one) for one in world.store._conn.execute("SELECT * FROM seed_obligation")] == owed
