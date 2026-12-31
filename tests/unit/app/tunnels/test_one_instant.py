"""One show read at one instant by every screen: the queue, the follow, its seasons and the incomplete list.

Preprod, 2026-12-31: « En cours » drew a card for each episode a pack lacked while the season said them missing, and a
season whose release was just found left « En cours » for as long as the show's other seasons were searched.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from personalscraper.acquire._season_fallback import fall_back_to_episodes
from personalscraper.acquire.refusals import RefusalCause, SearchRefusals
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.accounts.rights import Right
from personalscraper.app.acquisition.follows import account_rights, prime
from personalscraper.app.acquisition.model import AcquisitionKey
from personalscraper.app.library.reads import LibraryReads, SeasonsFacts
from personalscraper.app.notifications.to_handle import WaitingItem
from personalscraper.app.tunnels import on_its_way
from personalscraper.app.tunnels.facts import AcquireFacts, queued_follow_passes, searches_under_way, takes_under_way
from personalscraper.app.tunnels.read_model import Card, CardReads, CardRequester, Queue, RequesterVia, StageState
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.sqlite import connect_read_only
from personalscraper.indexer.library_view import LibraryIndex
from tests.unit.app.acquisition.follow_world import ALICE, BOB, DAVE, NOW, OWNER, FollowWorld, actor
from tests.unit.app.library.world import World, catalogued, world
from tests.unit.app.tunnels.test_card_reads import FakeDownloads, FakeFolders

__all__ = ["world"]

SHOW = AcquisitionKey.parse("tvdb:81189")
_AIRED = "2026-01-01"


class Screens:
    """A followed show whose season 1 aired eight episodes, five of them held, and what each screen reads of it."""

    def __init__(self, library: World, root: Path) -> None:
        """Build the show, followed, its first pass over.

        Args:
            library: The library's world.
            root: A directory for the follow's stores.
        """
        root.mkdir()
        self.world = FollowWorld(root)
        self.world.follows.create(actor(ALICE), SHOW, title="Kestrel", kind="show", year=2022)
        self.world.settle_all()
        self.world.aired(1, [(1, number, _AIRED) for number in range(1, 9)])
        self.world.ownership.pairs = {(1, number) for number in range(1, 6)}
        held = library.index.item("Kestrel", kind="show", tvdb="81189")
        library.index.episodes(held, 1, [1, 2, 3, 4, 5])
        catalogued(library.store, "tvdb", "81189", {1: [date(2026, 1, 1)] * 8})
        self._library = LibraryReads(
            index=LibraryIndex(library.index.path),
            view=library.view,
            sheets=library.sheets,
            on_its_way=self.world.on_its_way.read,
        )
        runs = self.world.app_store.runs
        self._cards = CardReads(
            self.world.app_store.tunnels,
            AcquireFacts(
                open_store=self.world.open_store,
                name_of=lambda account: (str(account), False),
                owner=lambda: OWNER,
                open_ownership=lambda: self.world.ownership,
                queued_follows=lambda: queued_follow_passes(runs),
                searches=lambda: searches_under_way(runs),
                takes=lambda: takes_under_way(runs),
                holds=lambda: account_rights(self.world.app_store),
                on_its_way=self.world.on_its_way,
            ),
            FakeDownloads(),
            FakeFolders(),
            owner=CardRequester(OWNER, "Owner", RequesterVia.QBITTORRENT),
            staging_root=root,
        )

    def queue(self, account: AccountId = ALICE) -> Queue:
        """What the queue serves an account.

        Args:
            account: It.

        Returns:
            Its queue.
        """
        return self._cards.queue(actor(account))

    def waiting(self) -> list[WaitingItem]:
        """What waits for a person, as its push reads it: every account's, each with whose it is.

        Returns:
            Them.
        """
        return list(self._cards.waiting_for_a_hand(actor(DAVE)))

    def _in_the_library(self, account: AccountId) -> Actor:
        """An account that also reads the library.

        Args:
            account: It.

        Returns:
            It, with its own rights over the others' acquisitions.
        """
        own = actor(account)
        return replace(own, role_rights=own.role_rights | {Right.LIBRARY_READ})

    def seasons(self, account: AccountId = ALICE) -> SeasonsFacts:
        """What the show's sheet and panel read.

        Args:
            account: Who reads.

        Returns:
            It.
        """
        return self._library.read_seasons(self._in_the_library(account), SHOW.ref())

    def asked(self, account: AccountId = ALICE) -> set[tuple[str, int]]:
        """How many episodes each screen says asked, and missing none of them.

        Args:
            account: Who reads.

        Returns:
            Each screen with its figure.
        """
        (follow,) = self.world.follows.read_follows(actor(account))
        (incomplete,) = self._library.read_incomplete(self._in_the_library(account))
        (season,) = self.world.completeness.read(actor(account), SHOW).seasons
        numbers = self.seasons(account).only_asked.get(1, ())
        cards = [one for one in self.queue(account).in_flight if one.episode is not None]
        assert follow.on_its_way == follow.only_asked and incomplete.on_its_way == incomplete.only_asked
        assert self.seasons(account).on_its_way.get(1, ()) == numbers
        return {
            ("follow", follow.only_asked),
            ("incomplete", incomplete.only_asked),
            ("season", season.on_its_way),
            ("sheet", len(numbers)),
            ("queue", len(cards)),
        }


@pytest.fixture
def screens(world: World, tmp_path: Path) -> Iterator[Screens]:  # noqa: F811 — the fixture imported above
    """The show and its screens, the stores closed after.

    Args:
        world: The library's world.
        tmp_path: The test's directory.

    Yields:
        Them.
    """
    built = Screens(world, tmp_path / "follow")
    try:
        yield built
    finally:
        built.world.close()


def _everywhere(count: int) -> set[tuple[str, int]]:
    """The same figure on every screen.

    Args:
        count: It.

    Returns:
        Each screen with it.
    """
    return {(one, count) for one in ("follow", "incomplete", "season", "sheet", "queue")}


@pytest.mark.parametrize("status", ["pending", "searching"])
def test_episodes_asked_by_themselves_are_asked_on_every_screen(screens: Screens, status: str) -> None:
    """Three episodes a pack lacked, or new ones waiting for the next pass: three cards, « 3 demandés »."""
    for number in (6, 7, 8):
        screens.world.episode(1, 1, number, status)
    assert screens.asked() == _everywhere(3)
    assert (screens.seasons().asked, screens.seasons().searching) == ((), (1,) if status == "searching" else ())


def test_an_episode_searched_in_vain_is_missing_again(screens: Screens) -> None:
    """Its card leaves the queue and every figure says it missing, one season only asked whole keeping its own."""
    rows = [screens.world.episode(1, 1, number, "pending") for number in (6, 7, 8)]
    screens.world.store.wanted.record_search_outcome(rows[0], "no_matching_episode", 0)
    assert screens.asked() == _everywhere(2)
    assert screens.seasons().only_asked == {1: (7, 8)}


def test_the_season_says_a_search_waits_or_runs_for_its_episodes(screens: Screens) -> None:
    """« Récupérer la saison » is offered until a pass is asked, queued or running, and again once it ended."""
    for number in (6, 7, 8):
        screens.world.episode(1, 1, number, "pending")
    assert screens.seasons().searching == ()
    screens.world.runs.ask_acquisition(actor(ALICE), prime(1))
    assert screens.seasons().searching == (1,)
    assert screens.asked() == _everywhere(3)
    screens.world.settle_all()
    assert screens.seasons().searching == ()


def test_a_season_found_keeps_its_card_while_the_others_are_searched(screens: Screens) -> None:
    """Found, its take waits for the same pass to search the other seasons: its card stands."""
    screens.world.runs.ask_acquisition(actor(ALICE), prime(1))
    found, other = screens.world.season_row(1, 1, "pending"), screens.world.season_row(1, 2, "searching")

    def cards() -> dict[int | None, Card]:
        """The cards « En cours », by wanted row."""
        return {one.wanted_id: one for one in screens.queue().in_flight}

    assert set(cards()) == {found, other}
    screens.world.store.wanted.record_search_outcome(found, "available", 3)
    screens.world.store.wanted.set_status(found, "available")
    assert set(cards()) == {found, other}
    ladder = {stage.rung.value: stage.state for stage in cards()[found].ladder}
    assert (ladder["searched"], cards()[found].next_search_at) == (StageState.DONE, None)
    assert screens.queue().takeable == ()
    screens.world.settle_all()
    assert [one.wanted_id for one in screens.queue().takeable] == [found]


def _paused_beside_another(screens: Screens) -> None:
    """Three follow the show and all pause it; one, whom Alice does not see, takes it up again.

    Args:
        screens: The show.
    """
    for account in (BOB, DAVE):
        screens.world.follows.create(actor(account), SHOW, title="Kestrel", kind="show", year=2022)
    for account in (ALICE, BOB, DAVE):
        screens.world.follows.set_pause(actor(account), SHOW, True)
    screens.world.follows.set_pause(actor(BOB), SHOW, False)
    screens.world.settle_all()


@pytest.mark.parametrize("status", ["pending", "searching", "available"])
def test_a_reader_who_paused_reads_no_search_made_for_another(screens: Screens, status: str) -> None:
    """Its follow reads paused: no card and no figure « demandé » anywhere; who resumed or sees all keeps them."""
    _paused_beside_another(screens)
    for number in (6, 7, 8):
        screens.world.episode(1, 1, number, status)

    (follow,) = screens.world.follows.read_follows(actor(ALICE))
    assert (follow.paused, follow.status) == (True, "disabled")
    assert screens.asked(ALICE) == _everywhere(0)
    assert (screens.queue(ALICE).takeable, screens.queue(ALICE).blocked) == ((), ())
    assert (screens.seasons(ALICE).asked, screens.seasons(ALICE).searching) == ((), ())
    for account in (BOB, DAVE):
        queue = screens.queue(account)
        assert len(queue.in_flight + queue.takeable) == 3
        assert {one for one in screens.asked(account) if one[0] != "queue"} == _everywhere(3) - {("queue", 3)}


def test_a_reader_who_paused_keeps_the_download_already_begun(screens: Screens) -> None:
    """A release taken comes whoever paused: its card stays, and every figure says the episode on its way."""
    _paused_beside_another(screens)
    screens.world.episode(1, 1, 6, "grabbed")
    screens.world.episode(1, 1, 7, "pending")

    assert [one.episode for one in screens.queue(ALICE).in_flight] == [6]
    assert screens.seasons(ALICE).on_its_way == {1: (6,)}
    (follow,) = screens.world.follows.read_follows(actor(ALICE))
    assert (follow.on_its_way, follow.only_asked) == (1, 0)


def test_a_request_refused_waits_for_nobody_who_paused(screens: Screens) -> None:
    """« À traiter »: the card is not the paused reader's, and its push is addressed to who still asks."""
    _paused_beside_another(screens)
    season = screens.world.searched_row(1, 1, last_search_at=NOW)
    refused = SearchRefusals(raw=1, causes={RefusalCause.LANGUAGE: 1}, accepted_audio=("VF",))
    screens.world.store.wanted.record_search_outcome(season, "all_filtered", 0, refusals=refused)

    assert screens.queue(ALICE).blocked == ()
    assert [one.wanted_id for one in screens.queue(BOB).blocked] == [season]
    (item,) = screens.waiting()
    assert item.askers == {BOB}


def _word(screens: Screens) -> set[tuple[int, int]]:
    """What the screens say of the three episodes season 1 lacks.

    Args:
        screens: The show.

    Returns:
        How many are asked and how many missing, by the follow, its season, the sheet and the incomplete list: one pair
        while they agree.
    """
    counted = {one for name, one in screens.asked() if name != "queue"}
    return {(one, 3 - one) for one in counted}


def _found_nothing(screens: Screens, row: int) -> None:
    """A search of a request ends in vain.

    Args:
        screens: The show.
        row: The request.
    """
    screens.world.store.wanted.set_status(row, "pending")
    screens.world.store.wanted.record_search_outcome(row, "no_candidates", 0)


@pytest.mark.parametrize("asked", ["season", "episodes"])
def test_one_word_for_a_season_and_its_episodes_searched_again_and_again(screens: Screens, asked: str) -> None:
    """A follow's own: asked, then missing once searched in vain, and at each search after; tapped, asked for good."""
    world = screens.world
    rows = [world.season_row(1, 1)] if asked == "season" else [world.episode(1, 1, one, "pending") for one in (6, 7, 8)]
    said = [_word(screens)]
    for _ in range(2):
        for row in rows:
            _found_nothing(screens, row)
        said.append(_word(screens))
        world.runs.ask_acquisition(actor(ALICE), prime(1))
        said.append(_word(screens))
        assert screens.seasons().searching == (1,), "its season is not to be asked while this search runs"
        for row in rows:
            world.store.wanted.set_status(row, "searching")
        said.append(_word(screens))
        world.settle_all()
    assert said == [{(3, 0)}] + [{(0, 3)}] * 6

    for row in rows:
        _found_nothing(screens, row)
    world.seasons.ask(actor(ALICE), SHOW, 1)
    said = [_word(screens)]
    world.settle_all()
    for row in rows:
        _found_nothing(screens, row)
    said.append(_word(screens))
    assert said == [{(3, 0)}] * 2


def test_an_episode_a_person_asked_stays_theirs_through_the_engines_season(screens: Screens) -> None:
    """Taken into the season the engine asks in vain, then handed back to its episode: asked throughout, alone."""
    world = screens.world
    theirs, own = (world.episode(1, 1, one, "pending") for one in (6, 7))
    world.store.wanted.ask_by_person((theirs,))
    season = world.season_row(1, 1)
    world.store.wanted.absorb_episodes(season, (theirs, own))
    _found_nothing(screens, season)
    assert screens.seasons().only_asked == {1: (6,)}

    item = world.store.wanted.get(season)
    assert item is not None
    fall_back_to_episodes(world.store, item, now=int(world.clock), event_bus=world.bus, episodes=(6, 7))
    for row in world.store.wanted.list_pending():
        assert row.id is not None
        _found_nothing(screens, row.id)
    assert screens.seasons().only_asked == {1: (6,)}


_TAKEN = "a" * 40


def _take(screens: Screens, row: int) -> list[Callable[[], object]]:
    """The writes of one take, in the order the grab makes them.

    Args:
        screens: The show.
        row: The request, its release found.

    Returns:
        The claim, the hash written before the torrent is added, the verdict, and the torrent taken.
    """
    wanted = screens.world.store.wanted
    return [
        lambda: wanted.claim_for_grab(row, NOW),
        lambda: wanted.record_grab_intent(row, _TAKEN),
        lambda: wanted.record_search_outcome(row, "grabbed", 3),
        lambda: wanted.mark_grabbed(row, _TAKEN),
    ]


def _found(screens: Screens) -> int:
    """Season 1 asked, its release found, the pass that takes it running.

    Args:
        screens: The show.

    Returns:
        Its request.
    """
    screens.world.runs.ask_acquisition(actor(ALICE), prime(1))
    row = screens.world.season_row(1, 1, "searching")
    screens.world.store.wanted.record_search_outcome(row, "available", 3)
    screens.world.store.wanted.set_status(row, "available")
    return row


def test_a_season_being_taken_stays_in_progress_at_every_write(screens: Screens) -> None:
    """« En cours » holds its one card from the release found to the torrent taken, and no figure says it missing."""
    row = _found(screens)
    for write in _take(screens, row):
        write()
        queue = screens.queue()
        assert ([one.wanted_id for one in queue.in_flight], queue.takeable) == ([row], ())
        assert screens.seasons().on_its_way == {1: (6, 7, 8)}


@pytest.mark.parametrize("step", range(4), ids=["claimed", "hash written", "verdict written", "taken"])
@pytest.mark.parametrize("screen", ["queue", "seasons"])
def test_a_take_that_moves_during_a_read_hides_nothing(
    screens: Screens, monkeypatch: pytest.MonkeyPatch, screen: str, step: int
) -> None:
    """Preprod, 2026-12-31: the season's mark went out for the time of one answer, as its release was taken.

    The write lands just before each statement of the read in turn, until a read has none left for it.
    """
    row = _found(screens)
    writes = _take(screens, row)
    for write in writes[:step]:
        write()
    held = screens.world.store.wanted.get(row)
    assert held is not None
    opened = build_acquire_store
    left: list[int] = []

    def _count(statement: str) -> None:
        """Make the write as its turn comes, before the statement runs."""
        if statement.lstrip().upper().startswith("SELECT") and left:
            left[0] -= 1
            if left[0] == 0:
                writes[step]()

    def _watched(config: AcquireConfig) -> ConcreteAcquireStore:
        """The store a reader opens, its statements counted."""
        store = opened(config)
        store.wanted._conn.set_trace_callback(_count)
        return store

    def _read_only(path: Path) -> sqlite3.Connection:
        """The connection what comes is read through, its statements counted."""
        conn = connect_read_only(path)
        conn.set_trace_callback(_count)
        return conn

    monkeypatch.setattr(on_its_way, "connect_read_only", _read_only)
    monkeypatch.setattr("tests.unit.app.acquisition.follow_world.build_acquire_store", _watched)
    for turn in range(1, 200):
        left[:] = [turn]
        if screen == "queue":
            queue = screens.queue()
            assert [one.wanted_id for one in (*queue.in_flight, *queue.takeable)] == [row], f"statement {turn}"
        else:
            assert screens.seasons().on_its_way == {1: (6, 7, 8)}, f"statement {turn}"
        if left[0] > 0:
            break
        # Put back as it stood, for the next statement's turn.
        screens.world.store.wanted._conn.execute(
            "UPDATE wanted SET status = ?, grabbed_hash = ?, last_search_outcome = ? WHERE id = ?",
            (held.status, held.grabbed_hash, held.last_search_outcome, row),
        )
        screens.world.store.wanted._conn.commit()
    assert turn > 2
