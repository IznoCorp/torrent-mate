"""One show read at one instant by every screen: the queue, the follow, its seasons and the incomplete list.

Preprod, 2026-12-31: « En cours » drew a card for each episode a pack lacked while the season said them missing, and a
season whose release was just found left « En cours » for as long as the show's other seasons were searched.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest

from personalscraper.app.acquisition.follows import prime
from personalscraper.app.acquisition.model import AcquisitionKey
from personalscraper.app.library.reads import LibraryReads, SeasonsFacts
from personalscraper.app.tunnels.facts import AcquireFacts, queued_follow_passes, searches_under_way, takes_under_way
from personalscraper.app.tunnels.read_model import Card, CardReads, CardRequester, Queue, RequesterVia, StageState
from personalscraper.indexer.library_view import LibraryIndex
from tests.unit.app.acquisition.follow_world import ALICE, OWNER, FollowWorld, actor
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
        self._reader = library.actor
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
            ),
            FakeDownloads(),
            FakeFolders(),
            owner=CardRequester(OWNER, "Owner", RequesterVia.QBITTORRENT),
            staging_root=root,
        )

    def queue(self) -> Queue:
        """What the queue serves.

        Returns:
            It.
        """
        return self._cards.queue(actor(ALICE))

    def seasons(self) -> SeasonsFacts:
        """What the show's sheet and panel read.

        Returns:
            It.
        """
        return self._library.read_seasons(self._reader, SHOW.ref())

    def asked(self) -> set[tuple[str, int]]:
        """How many episodes each screen says asked, and missing none of them.

        Returns:
            Each screen with its figure.
        """
        (follow,) = self.world.follows.read_follows(actor(ALICE))
        (incomplete,) = self._library.read_incomplete(self._reader)
        (season,) = self.world.completeness.read(actor(ALICE), SHOW).seasons
        numbers = self.seasons().only_asked.get(1, ())
        cards = [one for one in self.queue().in_flight if one.episode is not None]
        assert follow.on_its_way == follow.only_asked and incomplete.on_its_way == incomplete.only_asked
        assert self.seasons().on_its_way.get(1, ()) == numbers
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
