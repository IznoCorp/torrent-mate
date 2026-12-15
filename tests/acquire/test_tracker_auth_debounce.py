"""A ``tracker_auth`` verdict never abandons a row (operator, 2026-12-12).

Making the ``auth`` taxon reachable (D4) armed a live blast radius: the verdict
is terminal, so the FIRST search pass that finds every tracker's key broken
would abandon every row it walks. During an ordinary passkey rotation — the
window where all keys really are invalid at once — that is the whole queue
abandoned in one pass, on a condition that resolves itself minutes later.

That guard was first a debounce (abandon on the second consecutive all-auth
search). The operator then ruled that only pausing or removing a follow drops a
request: every all-auth search RECORDS ``tracker_auth`` as the row's verdict and
leaves it 'pending', however many times it repeats.

These tests pin the first occurrence, the repeat, and the reset.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from personalscraper.acquire.domain import WantedItem
from personalscraper.acquire.events import TrackerAuthFailed, WantedAbandoned
from personalscraper.acquire.orchestrator import SearchVerdict
from personalscraper.acquire.service import AcquisitionService
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.identity import MediaRef
from tests._follows import follow_of


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a store on a temp acquire.db and close it afterwards."""
    s = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield s
    finally:
        s.close()


def _pending_row(store: ConcreteAcquireStore) -> int:
    """Insert a plain queued row, due for its first search."""
    return store.wanted.add(
        WantedItem(
            media_ref=MediaRef(tvdb_id=42),
            kind="movie",
            status="pending",
            enqueued_at=int(time.time()),
            followed_id=follow_of(store, MediaRef(tvdb_id=42), "movie"),
        )
    )


def _verdict(outcome: str) -> SearchVerdict:
    """Build the SearchVerdict the orchestrator returns for *outcome*."""
    disposition = {
        "tracker_auth": "terminal",
        "available": "available",
        "no_candidates": "not_found",
    }.get(outcome, "retryable")
    return SearchVerdict(disposition=disposition, outcome=outcome, found=None, chosen=None)  # type: ignore[arg-type]


def _service(store: ConcreteAcquireStore, bus: MagicMock) -> tuple[AcquisitionService, MagicMock]:
    """Build the search service over a real store and a scripted orchestrator."""
    config = MagicMock()
    config.acquire = AcquireConfig()
    orchestrator = MagicMock()
    return (
        AcquisitionService(store=store, orchestrator=orchestrator, event_bus=bus, config=config),
        orchestrator,
    )


def _search_with(
    service: AcquisitionService,
    orchestrator: MagicMock,
    outcome: str,
    store: ConcreteAcquireStore,
) -> None:
    """Run ONE search pass that really reaches the orchestrator.

    Rewinds ``last_search_at`` first: consecutive passes in a test happen within
    the same second, and the cadence gate would skip every one after the first —
    the row would never be re-searched and every assertion below would pass
    vacuously. Rewinding is what the real clock does between two cron ticks.
    """
    store._conn.execute("UPDATE wanted SET last_search_at = ?", (int(time.time()) - 30 * 86_400,))
    store._conn.commit()
    orchestrator.search.return_value = _verdict(outcome)
    before = orchestrator.search.call_count
    service.run_search()
    assert orchestrator.search.call_count > before, "the pass must actually reach the orchestrator"


def _emitted_abandons(bus: MagicMock) -> list[object]:
    """Every ``WantedAbandoned`` the bus received."""
    return [c.args[0] for c in bus.emit.call_args_list if isinstance(c.args[0], WantedAbandoned)]


class TestFirstAllAuthVerdictDoesNotAbandon:
    """One broken-key search states the verdict but keeps the row queued."""

    def test_row_stays_pending_with_the_auth_verdict(self, store: ConcreteAcquireStore) -> None:
        """The evidence is recorded; the sentence is not passed yet."""
        rowid = _pending_row(store)
        bus = MagicMock()
        service, orchestrator = _service(store, bus)

        _search_with(service, orchestrator, "tracker_auth", store)

        row = store.wanted.get(rowid)
        assert row is not None
        assert row.status == "pending", "a single all-auth pass must not abandon"
        assert row.last_search_outcome == "tracker_auth", "the verdict is still recorded honestly"

    def test_no_abandon_event_on_the_first_occurrence(self, store: ConcreteAcquireStore) -> None:
        """No WantedAbandoned — nothing was abandoned."""
        _pending_row(store)
        bus = MagicMock()
        service, orchestrator = _service(store, bus)

        _search_with(service, orchestrator, "tracker_auth", store)

        assert _emitted_abandons(bus) == []


class TestABrokenKeyIsKeptAndShownBlocked:
    """The row is neither abandoned nor read as « still searching »: it waits on the operator's settings."""

    def test_row_stays_queued_and_reads_pending_not_unverified(self, store: ConcreteAcquireStore) -> None:
        """A ``tracker_auth`` verdict keeps the row and its card state is ``pending`` (the blocked bucket)."""
        from personalscraper.app.acquisition.states import derive_episode_state

        rowid = _pending_row(store)
        bus = MagicMock()
        service, orchestrator = _service(store, bus)

        _search_with(service, orchestrator, "tracker_auth", store)

        row = store.wanted.get(rowid)
        assert row is not None and row.status == "pending"
        assert _emitted_abandons(bus) == []
        state = derive_episode_state(
            owned=False,
            wanted_status=row.status,
            last_search_outcome=row.last_search_outcome,
            last_search_found=row.last_search_found,
        )
        assert state == "pending"

    def test_tracker_auth_still_does_not_count_as_a_concluded_search(self) -> None:
        """It stays in ``INCONCLUSIVE_OUTCOMES``: the attempts refund and the no-abandon rule depend on it."""
        from personalscraper.acquire.orchestrator import INCONCLUSIVE_OUTCOMES

        assert "tracker_auth" in INCONCLUSIVE_OUTCOMES


class TestRepeatedAllAuthKeepsTheRow:
    """A broken key is recorded on every pass, never turned into an abandon."""

    def test_row_stays_queued(self, store: ConcreteAcquireStore) -> None:
        """Two consecutive all-auth searches: the verdict says so, the request is kept."""
        rowid = _pending_row(store)
        bus = MagicMock()
        service, orchestrator = _service(store, bus)

        _search_with(service, orchestrator, "tracker_auth", store)
        _search_with(service, orchestrator, "tracker_auth", store)

        row = store.wanted.get(rowid)
        assert row is not None
        assert row.status == "pending"
        assert row.last_search_outcome == "tracker_auth"

    def test_no_abandon_event_is_emitted(self, store: ConcreteAcquireStore) -> None:
        """No WantedAbandoned: nothing was abandoned."""
        _pending_row(store)
        bus = MagicMock()
        service, orchestrator = _service(store, bus)

        _search_with(service, orchestrator, "tracker_auth", store)
        _search_with(service, orchestrator, "tracker_auth", store)

        assert _emitted_abandons(bus) == []


class TestAnInterveningVerdictResetsTheCount:
    """The counter is the row's own last verdict — recovery resets it."""

    @pytest.mark.parametrize("intervening", ["available", "no_candidates", "trackers_unavailable"])
    def test_a_non_auth_verdict_resets(self, store: ConcreteAcquireStore, intervening: str) -> None:
        """Auth → recovery → auth is TWO first occurrences, not a confirmation."""
        rowid = _pending_row(store)
        bus = MagicMock()
        service, orchestrator = _service(store, bus)

        _search_with(service, orchestrator, "tracker_auth", store)
        _search_with(service, orchestrator, intervening, store)
        # The row may now be 'available'; put it back in the search queue.
        store.wanted.set_status(rowid, "pending")
        _search_with(service, orchestrator, "tracker_auth", store)

        row = store.wanted.get(rowid)
        assert row is not None
        assert row.status == "pending", "the streak was broken — this is a first occurrence again"
        assert _emitted_abandons(bus) == []


class TestAllAuthSearchStillAlerts:
    """A broken key at search time is signalled once per pass, and costs no attempt."""

    def test_one_signal_per_pass(self, store: ConcreteAcquireStore) -> None:
        """Three rows refused by every tracker: ONE TrackerAuthFailed, not three."""
        for _ in range(3):
            _pending_row(store)
        bus = MagicMock()
        service, orchestrator = _service(store, bus)

        _search_with(service, orchestrator, "tracker_auth", store)

        signals = [c.args[0] for c in bus.emit.call_args_list if isinstance(c.args[0], TrackerAuthFailed)]
        assert len(signals) == 1, "the operator must hear of the broken key, once per pass"

    def test_attempts_are_refunded(self, store: ConcreteAcquireStore) -> None:
        """An auth refusal concluded nothing: the row's attempt counter does not grow."""
        rowid = _pending_row(store)
        bus = MagicMock()
        service, orchestrator = _service(store, bus)

        _search_with(service, orchestrator, "tracker_auth", store)
        _search_with(service, orchestrator, "tracker_auth", store)

        row = store.wanted.get(rowid)
        assert row is not None
        assert row.attempts == 0
