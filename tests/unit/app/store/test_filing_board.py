"""Where a filing stands, kept in ``app.db`` by the worker that copies and read by the screens (migration 034)."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest

from personalscraper.app.store.filing_board import RUN_OWNER, AppFilingBoard
from personalscraper.app.store.store import AppStore
from personalscraper.app.tunnels.model import Rung, RungEntry, RungState, Tunnel, TunnelId, TunnelState
from personalscraper.dispatch.filing_progress import FilingProgress, FilingState

_REPORT = FilingProgress(
    item="Film (2024)",
    disk="disk1",
    folder="movies/Film (2024)",
    state=FilingState.COPYING,
    since=1000.0,
    arrived_at=990.0,
    bytes_done=5,
    bytes_total=12,
    eta_s=480,
)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[AppStore]:
    """A fresh ``app.db`` on ``tmp_path``.

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The store.
    """
    app_store = AppStore(tmp_path / "app.db")
    try:
        yield app_store
    finally:
        app_store.close()


def _tunnel(
    store: AppStore, name: str, *, state: TunnelState = TunnelState.RUNNING, rung: Rung = Rung.DISPATCH
) -> TunnelId:
    """Save a tunnel.

    Args:
        store: The store.
        name: Its id.
        state: Its state.
        rung: The rung it is on.

    Returns:
        Its id.
    """
    tunnel_id = TunnelId(name)
    store.tunnels.save(
        Tunnel(
            id=tunnel_id,
            created_at=900,
            updated_at=900,
            info_hash=name.ljust(40, "0"),
            state=state,
            rung=rung,
            rungs=[RungEntry(rung=rung, state=RungState.RUNNING, entered_at=950)],
        )
    )
    return tunnel_id


def _board(store: AppStore, tmp_path: Path, owner: str) -> AppFilingBoard:
    """The board of one dispatch, the store open.

    Args:
        store: The store.
        tmp_path: Where it is.
        owner: Whose dispatch.

    Returns:
        The board.
    """
    assert store.filings.of_run(0) is None  # opens the store
    return AppFilingBoard(tmp_path / "app.db", owner)


def test_a_report_round_trips_is_replaced_and_forgotten(store: AppStore, tmp_path: Path) -> None:
    """One row per dispatch: the last report stands, none after the clear."""
    tunnel = _tunnel(store, "a")
    board = _board(store, tmp_path, tunnel)

    board.write(_REPORT)
    assert store.filings.of_tunnels() == {tunnel: _REPORT}
    stalled = replace(_REPORT, state=FilingState.STALLED, bytes_done=None, eta_s=None)
    board.write(stalled)
    assert store.filings.of_tunnels() == {tunnel: stalled}

    board.clear()
    assert store.filings.of_tunnels() == {}


@pytest.mark.parametrize(
    ("state", "rung"),
    [
        (TunnelState.QUEUED, Rung.DISPATCH),
        (TunnelState.BLOCKED, Rung.DISPATCH),
        (TunnelState.RUNNING, Rung.PLEX),
    ],
)
def test_a_report_a_killed_worker_left_is_not_a_copy_under_way(
    store: AppStore, tmp_path: Path, state: TunnelState, rung: Rung
) -> None:
    """The row outlives its worker: only a tunnel running its dispatch copies."""
    tunnel = _tunnel(store, "a", state=state, rung=rung)
    _board(store, tmp_path, tunnel).write(_REPORT)

    assert store.filings.of_tunnels() == {}


def test_a_filing_that_waits_knows_its_place_behind_the_one_that_copies(store: AppStore, tmp_path: Path) -> None:
    """The one that holds the disk is first, whenever it arrived; another disk's filings do not count."""
    waiting = replace(_REPORT, state=FilingState.WAITING, bytes_done=0, eta_s=None)
    arrivals = {
        "second": (waiting, 100.0),
        "holder": (_REPORT, 200.0),
        "third": (waiting, 150.0),
        "elsewhere": (replace(waiting, disk="disk2"), 50.0),
    }
    for name, (report, arrived) in arrivals.items():
        _board(store, tmp_path, _tunnel(store, name)).write(replace(report, arrived_at=arrived))

    ranks = {str(name): (one.position, one.queue_length) for name, one in store.filings.of_tunnels().items()}

    assert ranks == {"holder": (None, None), "second": (2, 3), "third": (3, 3), "elsewhere": (1, 1)}


def test_a_run_reads_only_what_was_written_since_it_began(store: AppStore, tmp_path: Path) -> None:
    """The row a killed run left is not the next run's copy."""
    _board(store, tmp_path, RUN_OWNER).write(replace(_REPORT, position=3, queue_length=12))

    found = store.filings.of_run(0.0)
    assert found is not None and (found.position, found.queue_length) == (3, 12)
    assert store.filings.of_run(4_000_000_000.0) is None
    assert store.filings.of_tunnels() == {}
