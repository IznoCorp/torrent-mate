"""Unit tests for the three repositories of migration 023: schedules, components, boot digests.

Each row round-trips, a second save of the same key replaces it, and a save joins the store's
transaction (``AppStore.immediate``), so the scheduler writes its boundary with its ask.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.app.store.boot_repository import ConfigurationBoot
from personalscraper.app.store.component_repository import Component, ComponentKind, ComponentState
from personalscraper.app.store.schedule_repository import ScheduleState
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.ids import RunUid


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


class TestSchedules:
    """Where each scheduled job stands."""

    def test_an_unknown_job_has_no_state(self, store: AppStore) -> None:
        """Nothing is read for a job never saved."""
        assert store.schedules.get("seed-sweep") is None
        assert store.schedules.all() == ()

    def test_a_state_round_trips_and_is_replaced(self, store: AppStore) -> None:
        """The first save has no ask yet; the next one replaces it."""
        first = ScheduleState(job="seed-sweep", last_boundary=100.0)
        store.schedules.save(first)
        assert store.schedules.get("seed-sweep") == first

        asked = ScheduleState(job="seed-sweep", last_boundary=200.0, last_asked_at=201.0, last_uid=RunUid("a" * 32))
        store.schedules.save(asked)
        assert store.schedules.get("seed-sweep") == asked
        assert store.schedules.all() == (asked,)

    def test_a_save_joins_the_stores_transaction(self, store: AppStore) -> None:
        """A transaction that fails leaves no state behind."""
        with pytest.raises(RuntimeError, match="boom"), store.immediate():
            store.schedules.save(ScheduleState(job="index-full", last_boundary=1.0))
            raise RuntimeError("boom")
        assert store.schedules.get("index-full") is None


class TestComponents:
    """What the watch last saw of each service and dependency."""

    def test_a_component_round_trips_and_is_replaced(self, store: AppStore) -> None:
        """The key is the kind and the id together."""
        web = Component(ComponentKind.SERVICE, "web", ComponentState.REACHABLE, since=10.0, checked_at=70.0)
        redis = Component(ComponentKind.DEPENDENCY, "web", ComponentState.OFFLINE, since=20.0, checked_at=80.0)
        store.components.save(web)
        store.components.save(redis)
        assert store.components.get(ComponentKind.SERVICE, "web") == web
        assert store.components.get(ComponentKind.DEPENDENCY, "web") == redis

        failed = Component(
            ComponentKind.SERVICE, "web", ComponentState.OFFLINE, since=130.0, checked_at=130.0, failures=2
        )
        store.components.save(failed)
        assert store.components.all() == (redis, failed)

    def test_a_component_not_judged_yet_has_no_state(self, store: AppStore) -> None:
        """A first look that failed counts, without claiming the component reachable."""
        unjudged = Component(ComponentKind.DEPENDENCY, "plex", None, since=None, checked_at=5.0, failures=1)
        store.components.save(unjudged)
        assert store.components.get(ComponentKind.DEPENDENCY, "plex") == unjudged

    def test_an_unknown_component_is_none(self, store: AppStore) -> None:
        """Nothing is read for a component never looked at."""
        assert store.components.get(ComponentKind.SERVICE, "web") is None
        assert store.components.all() == ()


class TestBoots:
    """What each long-running process loaded when it started."""

    def test_a_boot_round_trips_and_the_next_replaces_it(self, store: AppStore) -> None:
        """One row per process: its last start."""
        first = ConfigurationBoot("web", booted_at=10.0, digests={"pipeline.json5": "aaa", "env": "bbb"})
        store.boots.save(first)
        assert store.boots.get("web") == first

        again = ConfigurationBoot("web", booted_at=20.0, digests={"env": "ccc"})
        supervisor = ConfigurationBoot("supervisor", booted_at=15.0, digests={})
        store.boots.save(again)
        store.boots.save(supervisor)
        assert store.boots.get("web") == again
        assert store.boots.all() == (supervisor, again)

    def test_an_unknown_process_is_none(self, store: AppStore) -> None:
        """Nothing is read for a process that never recorded a boot."""
        assert store.boots.get("web") is None
