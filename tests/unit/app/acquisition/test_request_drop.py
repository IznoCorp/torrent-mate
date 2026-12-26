"""A one-off request dropped by its only requester (`deleteFollow`) is neither searched, grabbed, polled nor listed.

« Abandonner la demande » (row 1016) is drawn on the existing ``deleteFollow``: ``FollowService.remove`` takes the
caller off the requesters and the last one leaving removes the request softly. Its waiting wanted rows that hold no
torrent are closed ``abandoned`` by the removal (row 921); one a pass is working on is left, and the pause gate both
passes share skips it (``AcquisitionService._build_queue``: ``if fs is not None and not fs.active``), since the
projection writes ``active = 0`` for a removed follow (``FollowRepository``'s save). This holds the whole path for a
scope-``request`` follow, through the service the route calls, on one ``pending`` season want and one ``available``
one:

- before the removal, the search pass searches the pending want and the grab pass grabs the available one (the
  control: the checks below are not vacuous);
- after it, the search pass and the grab pass each take nothing of it, the rows are closed;
- detect's ``list_requests`` no longer polls it;
- the queue's read (``AcquireFacts.open_acquisitions``) no longer lists either want.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.acquire.domain import FollowRequester
from personalscraper.acquire.orchestrator import GrabOrchestrator, GrabOutcome, SearchVerdict
from personalscraper.acquire.service import AcquisitionService
from personalscraper.app.acquisition.model import AcquisitionKey
from personalscraper.app.tunnels.facts import AcquireFacts
from personalscraper.conf.models.acquire import AcquireConfig
from tests.unit.app.acquisition.follow_world import ALICE, NOW, OWNER, FollowWorld, actor

SHOW = AcquisitionKey.parse("tvdb:81189")
PENDING_SEASON = 4
AVAILABLE_SEASON = 5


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


@pytest.fixture(autouse=True)
def _pin_service_clock() -> Iterator[None]:
    """Pin the passes' clock at the world's ``NOW``, so the fresh rows are due."""
    with patch("personalscraper.acquire.service.time.time", return_value=NOW):
        yield


def _one_off(world: FollowWorld) -> tuple[int, int, int]:
    """Lay a one-off request ALICE alone asked for, with one pending and one available season want.

    Args:
        world: The world.

    Returns:
        The request's row, its pending want and its available want.
    """
    row = world.legacy_follow(SHOW.ref(), title="Request")
    asked = FollowRequester(followed_id=row, account_id=ALICE, via="request", floor=None, paused=False, since=NOW)
    world.store.requesters.save_follow(row, [asked], removed_at=None, min_resolution=None, active=True, scope="request")
    return row, world.season_row(row, PENDING_SEASON), world.season_row(row, AVAILABLE_SEASON, status="available")


def _orchestrator() -> MagicMock:
    """An orchestrator whose search finds nothing and whose grab succeeds; its two calls are watched.

    Returns:
        The mock.
    """
    orch = MagicMock(spec=GrabOrchestrator)
    orch.scope_allows_grab.return_value = True
    orch.search.return_value = SearchVerdict(disposition="not_found", outcome="no_candidates", found=0)
    orch.grab.return_value = GrabOutcome(disposition="success", info_hash="abc123", found=3)
    return orch


def _passes(world: FollowWorld, orch: MagicMock) -> AcquisitionService:
    """The acquisition service both passes run on, over the world's store.

    Args:
        world: The world.
        orch: The watched orchestrator.

    Returns:
        The service.
    """
    config = MagicMock()
    config.acquire = AcquireConfig()
    return AcquisitionService(store=world.store, orchestrator=orch, event_bus=MagicMock(), config=config)  # type: ignore[arg-type]


def _listed(world: FollowWorld) -> set[int]:
    """The wanted rows the queue's read lists.

    Args:
        world: The world.

    Returns:
        Their ids.
    """
    facts = AcquireFacts(open_store=world.open_store, name_of=lambda account: (account, False), owner=lambda: OWNER)
    return {one.wanted_id for one in facts.open_acquisitions()}


def test_before_the_drop_the_passes_take_the_one_off(world: FollowWorld) -> None:
    """The control: a standing one-off is searched, grabbed, polled and listed."""
    row, pending, available = _one_off(world)
    search, grab = _orchestrator(), _orchestrator()

    _passes(world, search).run_search()
    _passes(world, grab).run()

    assert search.search.called
    assert grab.grab.called
    assert [one.id for one in world.store.follow.list_requests()] == [row]
    assert {pending, available} <= _listed(world)


def test_the_dropped_one_off_is_neither_searched_grabbed_polled_nor_listed(world: FollowWorld) -> None:
    """Its only requester leaves it: its wants are closed, no pass takes one, detect polls it no more, no card."""
    row, pending, available = _one_off(world)

    world.follows.remove(actor(ALICE), SHOW)
    orch = _orchestrator()
    searched = _passes(world, orch).run_search()
    grabbed = _passes(world, orch).run()

    orch.search.assert_not_called()
    orch.grab.assert_not_called()
    # The removal closes the wants that hold no torrent (row 921): no pass even lists them, where each
    # used to skip one open row, kept for ever and shown on no screen.
    assert (searched.skipped, grabbed.skipped) == (0, 0)
    assert (world.status(pending), world.status(available)) == ("abandoned", "abandoned")
    assert world.row(row).removed_at is not None
    assert world.store.follow.list_requests() == []
    assert not {pending, available} & _listed(world)
