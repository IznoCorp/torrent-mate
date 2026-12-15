"""Unit tests for :class:`PipelineLevers` — the automatic trigger as the supervisor runs it.

Over a ``tmp_path`` ``app.db`` and data directory; no supervisor, no ``library.db``.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.model import COMMAND_HOLDER
from personalscraper.app.tunnels.levers import PipelineLevers
from personalscraper.core.event_bus import EventBus
from personalscraper.indexer.library_view import LibraryIndex

_SYSTEM = Actor.system(
    InstanceCeiling(forbidden=frozenset(), read_only=False), account_id=AccountId("account-admin"), name="admin"
)


def test_a_trigger_the_configuration_turned_off_reads_off_with_no_sentinel(tmp_path: Path) -> None:
    """``watch.enabled`` false, no ``watcher.paused``: off and not offered (the supervisor opens nothing)."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    index = tmp_path / "library.db"
    levers = PipelineLevers(
        store=AppStore(tmp_path / "app.db"),
        data_dir=data_dir,
        open_index=LibraryIndex(index).reader,
        index_path=index,
        bus=EventBus(),
        watch_enabled=False,
    )

    view = levers.read(_SYSTEM)

    assert (view.watcher_enabled, view.watcher_configured, view.watcher_down) == (False, False, False)


def test_a_hand_command_holding_the_lease_leaves_the_watcher_down(tmp_path: Path) -> None:
    """The watcher half runs in the supervisor: a command's lease is not it, so a trigger left on reads down."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    index = tmp_path / "library.db"
    store = AppStore(tmp_path / "app.db")
    levers = PipelineLevers(
        store=store,
        data_dir=data_dir,
        open_index=LibraryIndex(index).reader,
        index_path=index,
        bus=EventBus(),
        watch_enabled=True,
    )
    assert store.lease.claim(
        os.getpid(), "host", time.time(), 60.0, lambda pid: True, holder_kind=COMMAND_HOLDER, holder_command="run"
    )

    assert levers.read(_SYSTEM).watcher_down is True
    store.lease.release(os.getpid(), "host")
    assert store.lease.claim(os.getpid(), "host", time.time(), 60.0, lambda pid: True)
    assert levers.read(_SYSTEM).watcher_down is False
