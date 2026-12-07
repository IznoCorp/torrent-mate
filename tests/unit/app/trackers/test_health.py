"""Unit tests for :class:`TrackerHealth`, the record of a tracker's health and T2's switch (K5 P11).

Run over a real ``acquire.db`` in ``tmp_path`` and a clock the test moves: what the rules read is
the stored row, so a fake store would only restate them.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.acquire.events import TrackerAuthFailed, TrackerDisabled, TrackerReenabled
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.app.trackers.health import (
    PROBE_IDLE_SECONDS,
    REFUSAL_SPAN_SECONDS,
    UNREACHABLE_SECONDS,
    TrackerHealth,
)
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.circuit import CircuitBreakerClosed, CircuitBreakerOpened
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef

T0 = 1_764_000_000


class Clock:
    """A clock the test moves."""

    def __init__(self) -> None:
        """Start at :data:`T0`."""
        self.now = float(T0)

    def __call__(self) -> float:
        """Return the current instant.

        Returns:
            Unix epoch seconds.
        """
        return self.now

    def advance(self, seconds: int) -> None:
        """Move the clock forward.

        Args:
            seconds: How far.
        """
        self.now += seconds


class Rig:
    """The health under test with its store, clock and the events it emitted."""

    def __init__(self, store: ConcreteAcquireStore) -> None:
        """Wire a :class:`TrackerHealth` over *store*.

        Args:
            store: The acquire store.
        """
        self.store = store
        self.clock = Clock()
        self.bus = EventBus()
        self.events: list[object] = []
        self.bus.subscribe(TrackerDisabled, self.events.append)
        self.bus.subscribe(TrackerReenabled, self.events.append)
        self.health = TrackerHealth(
            store.tracker_health, self.clock, event_bus=self.bus, trackers=("c411", "draupnirr")
        )

    def disabled_events(self) -> list[TrackerDisabled]:
        """Return the ``TrackerDisabled`` events seen so far.

        Returns:
            The events, in order.
        """
        return [e for e in self.events if isinstance(e, TrackerDisabled)]

    def reenabled_events(self) -> list[TrackerReenabled]:
        """Return the ``TrackerReenabled`` events seen so far.

        Returns:
            The events, in order.
        """
        return [e for e in self.events if isinstance(e, TrackerReenabled)]


@pytest.fixture
def rig(tmp_path: Path) -> Iterator[Rig]:
    """A health over a fresh ``acquire.db``.

    Args:
        tmp_path: The test's directory.

    Yields:
        The rig.
    """
    store = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield Rig(store)
    finally:
        store.close()


# -- T2, the identifier ---------------------------------------------------------------------------------------


def test_one_auth_failure_leaves_the_tracker_on(rig: Rig) -> None:
    """A single refusal switches nothing off."""
    rig.health.record_failure("c411", "auth")

    assert rig.health.disabled("c411") is False
    assert rig.disabled_events() == []


def test_two_refusals_less_than_ten_minutes_apart_leave_the_tracker_on(rig: Rig) -> None:
    """Two refusals in the same pass are one pass: the second needs ten minutes of distance."""
    rig.health.record_failure("c411", "auth")
    rig.clock.advance(REFUSAL_SPAN_SECONDS - 1)
    rig.health.record_failure("c411", "auth")

    assert rig.health.disabled("c411") is False


def test_two_refusals_ten_minutes_apart_switch_the_tracker_off_once(rig: Rig) -> None:
    """The second refusal, at least ten minutes after the first, disables the tracker and emits one event."""
    rig.health.record_failure("c411", "auth")
    rig.clock.advance(REFUSAL_SPAN_SECONDS)
    rig.health.record_failure("c411", "auth")
    rig.clock.advance(60)
    rig.health.record_failure("c411", "auth")

    row = rig.store.tracker_health.get("c411")
    assert row is not None
    assert row.disabled_reason == "identifierRefused"
    assert row.disabled_since == T0 + REFUSAL_SPAN_SECONDS
    assert row.disabled_message
    assert rig.health.disabled("c411") is True
    assert len(rig.disabled_events()) == 1
    assert rig.disabled_events()[0].tracker == "c411"
    assert rig.disabled_events()[0].reason == "identifierRefused"
    assert rig.disabled_events()[0].since == T0 + REFUSAL_SPAN_SECONDS


def test_an_answer_between_two_refusals_ends_the_run(rig: Rig) -> None:
    """A call the tracker answered resets the run: the later refusal counts as a first one."""
    rig.health.record_failure("c411", "auth")
    rig.clock.advance(300)
    rig.health.record_ok("c411")
    rig.clock.advance(REFUSAL_SPAN_SECONDS)
    rig.health.record_failure("c411", "auth")

    assert rig.health.disabled("c411") is False


def test_a_refusal_run_is_judged_when_the_pass_comes_later_too(rig: Rig) -> None:
    """The sweep's pass judges a run recorded by two calls that each saw less than ten minutes of it."""
    rig.health.record_failure("c411", "auth")
    rig.clock.advance(REFUSAL_SPAN_SECONDS - 1)
    rig.health.record_failure("c411", "auth")
    # No new refusal: the run spans nine minutes fifty-nine seconds, still not persistent.
    rig.clock.advance(30)

    assert rig.health.disable_if_persistent("c411") is False
    assert rig.health.disabled("c411") is False


# -- T2, unreachable ------------------------------------------------------------------------------------------


def test_an_hour_unreachable_switches_the_tracker_off(rig: Rig) -> None:
    """Unanswered since an hour: ``unreachable``, one event; less than an hour: still on."""
    rig.health.record_failure("c411", "circuit")
    rig.clock.advance(UNREACHABLE_SECONDS - 1)
    assert rig.health.disable_if_persistent("c411") is False

    rig.clock.advance(1)
    assert rig.health.disable_if_persistent("c411") is True
    assert rig.health.disable_if_persistent("c411") is False

    row = rig.store.tracker_health.get("c411")
    assert row is not None
    assert row.disabled_reason == "unreachable"
    assert [e.reason for e in rig.disabled_events()] == ["unreachable"]


def test_the_next_answer_lifts_an_unreachable_switch_off_and_emits_reenabled(rig: Rig) -> None:
    """An ``unreachable`` switch-off lifts itself on the next answer."""
    rig.health.record_failure("c411", "timeout")
    rig.clock.advance(UNREACHABLE_SECONDS)
    rig.health.disable_if_persistent("c411")
    assert rig.health.disabled("c411") is True

    rig.clock.advance(60)
    rig.health.record_ok("c411")

    assert rig.health.disabled("c411") is False
    assert [e.tracker for e in rig.reenabled_events()] == ["c411"]


def test_an_answered_error_lifts_an_unreachable_switch_off_too(rig: Rig) -> None:
    """A refusal is an answer: the tracker is up, so the unreachable switch-off lifts."""
    rig.health.record_failure("c411", "timeout")
    rig.clock.advance(UNREACHABLE_SECONDS)
    rig.health.disable_if_persistent("c411")

    rig.health.record_failure("c411", "auth")

    assert rig.health.disabled("c411") is False
    assert len(rig.reenabled_events()) == 1


def test_an_identifier_refused_switch_off_never_lifts_by_itself(rig: Rig) -> None:
    """Answers keep arriving (a fixed key works at the next probe): the switch-off waits for the operator."""
    rig.health.record_failure("c411", "auth")
    rig.clock.advance(REFUSAL_SPAN_SECONDS)
    rig.health.record_failure("c411", "auth")
    assert rig.health.disabled("c411") is True

    rig.clock.advance(60)
    rig.health.record_ok("c411")

    assert rig.health.lift_if_answering("c411") is False
    assert rig.health.disabled("c411") is True
    assert rig.reenabled_events() == []


def test_the_operators_switch_lifts_an_identifier_refused_switch_off(rig: Rig) -> None:
    """``lift`` is the operator's hand: it lifts whatever the reason and emits ``TrackerReenabled``."""
    rig.health.record_failure("c411", "auth")
    rig.clock.advance(REFUSAL_SPAN_SECONDS)
    rig.health.record_failure("c411", "auth")

    assert rig.health.lift("c411") is True
    assert rig.health.lift("c411") is False

    assert rig.health.disabled("c411") is False
    assert len(rig.reenabled_events()) == 1


def test_a_lifted_tracker_is_not_switched_off_again_at_once(rig: Rig) -> None:
    """The lift forgets the run of refusals: one more refusal does not switch the tracker off again."""
    rig.health.record_failure("c411", "auth")
    rig.clock.advance(REFUSAL_SPAN_SECONDS)
    rig.health.record_failure("c411", "auth")
    rig.health.lift("c411")

    rig.clock.advance(60)
    rig.health.record_failure("c411", "auth")

    assert rig.health.disabled("c411") is False
    assert len(rig.disabled_events()) == 1


# -- answering, idleness --------------------------------------------------------------------------------------


def test_a_tracker_answers_once_a_call_was_answered_and_stops_when_one_is_not(rig: Rig) -> None:
    """``answering`` reads the last call: unknown and unreachable are both « not answering »."""
    assert rig.health.answering("c411") is False

    rig.health.record_ok("c411")
    assert rig.health.answering("c411") is True

    rig.clock.advance(1)
    rig.health.record_failure("c411", "circuit")
    assert rig.health.answering("c411") is False

    rig.clock.advance(1)
    rig.health.record_failure("c411", "auth")
    assert rig.health.answering("c411") is True


def test_a_row_made_by_the_alert_alone_is_not_an_answer(rig: Rig) -> None:
    """A row exists with ``reachable`` defaulting to 1, but no call was ever recorded: no evidence of an answer."""
    rig.store.tracker_health.mark_alerted("c411", T0)

    assert rig.health.answering("c411") is False
    assert rig.health.idle("c411") is True


def test_no_probe_is_due_within_thirty_minutes_of_a_real_call(rig: Rig) -> None:
    """A tracker a real call touched less than 30 minutes ago is not idle; past that it is."""
    assert rig.health.idle("c411") is True

    rig.health.record_ok("c411")
    rig.clock.advance(PROBE_IDLE_SECONDS - 1)
    assert rig.health.idle("c411") is False

    rig.clock.advance(1)
    assert rig.health.idle("c411") is True


def test_a_failed_call_is_a_real_call_for_idleness(rig: Rig) -> None:
    """A recent failure counts as a call too: it is not probed again within the half hour."""
    rig.health.record_failure("c411", "circuit")
    rig.clock.advance(PROBE_IDLE_SECONDS - 1)

    assert rig.health.idle("c411") is False


# -- the recording sources ------------------------------------------------------------------------------------


def test_a_grab_auth_failure_event_is_recorded_as_a_refusal(rig: Rig) -> None:
    """``TrackerAuthFailed`` is a refusal of the tracker's identifier."""
    rig.health.attach(rig.bus)
    rig.bus.emit(TrackerAuthFailed(tracker="c411", http_status=401, media_ref=MediaRef(tmdb_id=27205)))

    row = rig.store.tracker_health.get("c411")
    assert row is not None
    assert (row.auth_failures, row.failure_kind) == (1, "auth")


def test_the_breakers_events_record_a_trackers_outage_and_its_recovery(rig: Rig) -> None:
    """A tracker's breaker opening is an unanswered call; its closing, an answer. The download breaker counts too."""
    rig.health.attach(rig.bus)
    rig.bus.emit(
        CircuitBreakerOpened(breaker="c411", failure_count=5, last_error_class="ApiError", last_error_message="500")
    )
    assert rig.health.answering("c411") is False

    rig.clock.advance(10)
    rig.bus.emit(CircuitBreakerClosed(breaker="c411-download"))
    assert rig.health.answering("c411") is True


def test_a_breaker_of_something_else_is_ignored(rig: Rig) -> None:
    """A metadata provider's breaker writes no health row."""
    rig.health.attach(rig.bus)
    rig.bus.emit(
        CircuitBreakerOpened(breaker="tmdb", failure_count=5, last_error_class="ApiError", last_error_message="500")
    )

    assert rig.store.tracker_health.get("tmdb") is None


def test_detach_stops_recording(rig: Rig) -> None:
    """After ``detach`` the events no longer reach the health."""
    tokens = rig.health.attach(rig.bus)
    rig.health.detach(rig.bus, tokens)
    rig.bus.emit(TrackerAuthFailed(tracker="c411", http_status=401, media_ref=MediaRef(tmdb_id=27205)))

    assert rig.store.tracker_health.get("c411") is None


def test_the_outcome_callback_records_ok_and_failure(rig: Rig) -> None:
    """The registry's seam: ``None`` is an answer, a kind is a failure."""
    rig.health.on_search_outcome("c411", None)
    assert rig.health.answering("c411") is True

    rig.health.on_search_outcome("c411", "circuit")
    assert rig.health.answering("c411") is False


def test_refused_is_true_only_for_an_identifier_refused_switch_off(rig: Rig) -> None:
    """``refused`` separates the switch-off only the operator lifts from the one that lifts itself."""
    assert rig.health.refused("c411") is False

    rig.health.record_failure("draupnirr", "timeout")
    rig.clock.advance(UNREACHABLE_SECONDS)
    rig.health.disable_if_persistent("draupnirr")
    assert rig.health.refused("draupnirr") is False

    rig.health.record_failure("c411", "auth")
    rig.clock.advance(REFUSAL_SPAN_SECONDS)
    rig.health.record_failure("c411", "auth")
    assert rig.health.refused("c411") is True
