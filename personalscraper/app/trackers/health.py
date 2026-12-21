"""A tracker's health, and T2: the switch-off of a tracker that keeps failing (K5 DESIGN § 2.4, O-6 A, O-7 A).

:class:`TrackerHealth` records the outcome of every REAL call into a tracker in ``acquire.db``
``tracker_health`` (passive, O-7 A). The calls it hears of are:

- the registry's per-search outcomes (:meth:`TrackerHealth.on_search_outcome`, the registry's callback seam);
- ``TrackerAuthFailed``, a grab's refused download;
- the tracker's breaker events (``CircuitBreakerOpened`` / ``CircuitBreakerClosed``);
- the stats poll and the bounded probe, which call :meth:`record_ok` / :meth:`record_failure` themselves.

It then applies O-6 A:

- an identifier refused on two passes at least :data:`REFUSAL_SPAN_SECONDS` apart switches the tracker off
  as ``identifierRefused``; that one waits for the operator's switch (:meth:`lift`);
- a tracker unanswered for :data:`UNREACHABLE_SECONDS` switches off as ``unreachable``; that one lifts itself on
  the tracker's next answer (:meth:`lift_if_answering`).

``TrackerDisabled`` is emitted once per switch-off and ``TrackerReenabled`` once per lift. The state lives in
``tracker_health``, never in the operator's overlay: the tracker factory asks :meth:`disabled` before it builds a
client.
"""

from __future__ import annotations

from collections.abc import Callable, Collection
from typing import TYPE_CHECKING, Final

from personalscraper.acquire.domain import TRACKER_FAILURE_AUTH, TrackerDisabledReason, TrackerHealthRow
from personalscraper.acquire.events import TrackerAuthFailed, TrackerDisabled, TrackerReenabled
from personalscraper.core.circuit import CircuitBreakerClosed, CircuitBreakerOpened

if TYPE_CHECKING:
    from personalscraper.acquire._ports import TrackerHealthSubStore
    from personalscraper.core.event_bus import EventBus, SubscriptionToken

__all__ = [
    "ANSWERED_KINDS",
    "PROBE_IDLE_SECONDS",
    "REFUSAL_SPAN_SECONDS",
    "UNREACHABLE_SECONDS",
    "TrackerHealth",
]

#: Two refusals of the identifier switch the tracker off only when this far apart: two passes, not one burst.
REFUSAL_SPAN_SECONDS: Final = 10 * 60

#: A tracker unanswered for this long is switched off as ``unreachable``.
UNREACHABLE_SECONDS: Final = 60 * 60

#: A tracker no real call touched for this long is probed once at the sweep's pass (never one call per reader).
PROBE_IDLE_SECONDS: Final = 30 * 60

#: The failure kinds that prove the tracker is up: it refused the identifier, or answered with an error body.
#: Any other kind (``circuit``, ``timeout``…) is a call that went unanswered.
ANSWERED_KINDS: Final = frozenset({TRACKER_FAILURE_AUTH, "api"})

#: The suffix of a tracker's download breaker (``api/transport/_http.py``), whose events count for the tracker.
_DOWNLOAD_BREAKER_SUFFIX: Final = "-download"

_REFUSED_MESSAGE: Final = (
    "The tracker refused the account identifier on two passes at least 10 minutes apart; "
    "it stays off until the key is replaced and the tracker is switched on again."
)
_UNREACHABLE_MESSAGE: Final = "The tracker has not answered for an hour; it is served again as soon as it answers."


class TrackerHealth:
    """The record of every tracker's health, and T2's switch-off and lift."""

    def __init__(
        self,
        store: TrackerHealthSubStore,
        clock: Callable[[], float],
        *,
        event_bus: EventBus,
        trackers: Collection[str] = (),
    ) -> None:
        """Hold the store, the clock and the bus the events go out on.

        Args:
            store: The ``tracker_health`` sub-store of ``acquire.db``.
            clock: Unix epoch seconds now (``time.time``; a test moves its own).
            event_bus: Where ``TrackerDisabled`` and ``TrackerReenabled`` are emitted.
            trackers: The configured tracker names; a breaker event is recorded only when its breaker is one
                of them (or its download twin), so a metadata provider's breaker writes no row.
        """
        self._store = store
        self._clock = clock
        self._bus = event_bus
        self._trackers = frozenset(trackers)

    # -- reads ---------------------------------------------------------------------------------------------------

    def disabled(self, tracker: str) -> bool:
        """Say whether the engine switched the tracker off for a failure.

        This is the ``health`` callable the tracker factory is given: it skips a tracker for which this answers
        ``True``, as it skips ``enabled: false``.

        Args:
            tracker: The tracker's name.

        Returns:
            ``True`` while ``tracker_health`` holds a switch-off for it.
        """
        row = self._store.get(tracker)
        return row is not None and row.disabled_reason is not None

    def refused(self, tracker: str) -> bool:
        """Say whether the engine holds the tracker off because its identifier was refused.

        Only the operator's key change and his switch lift that one, so no call into the tracker has a purpose
        while it lasts.

        Args:
            tracker: The tracker's name.

        Returns:
            ``True`` while the switch-off is ``identifierRefused``.
        """
        row = self._store.get(tracker)
        return row is not None and row.disabled_reason == "identifierRefused"

    def answering(self, tracker: str) -> bool:
        """Say whether the tracker's last call was answered.

        What the lift probe of a ``tracker_unreachable`` block reads (K4b). A tracker nothing was ever recorded
        for is not answering: there is no evidence either way, and a block must not lift blind.

        Args:
            tracker: The tracker's name.

        Returns:
            ``True`` when a call was recorded and the latest one was answered (an error body is an answer).
        """
        row = self._store.get(tracker)
        if row is None or (row.last_ok_at is None and row.last_failure_at is None):
            return False
        return row.reachable

    def idle(self, tracker: str) -> bool:
        """Say whether no real call touched the tracker for :data:`PROBE_IDLE_SECONDS`.

        A tracker that is idle gets the one bounded probe of the sweep's pass; one a reader, a tunnel or the poll
        just called does not (NE-DOIT-PAS-8: no call with no purpose).

        Args:
            tracker: The tracker's name.

        Returns:
            ``True`` when the tracker was never called, or its last call (answered or not) is old enough.
        """
        row = self._store.get(tracker)
        if row is None:
            return True
        dates = [at for at in (row.last_ok_at, row.last_failure_at) if at is not None]
        return not dates or self._now() - max(dates) >= PROBE_IDLE_SECONDS

    # -- recording -----------------------------------------------------------------------------------------------

    def record_ok(self, tracker: str) -> None:
        """Record a call the tracker answered, and lift an ``unreachable`` switch-off.

        Args:
            tracker: The tracker's name.
        """
        self._store.record_ok(tracker, self._now())
        self.lift_if_answering(tracker)

    def record_failure(self, tracker: str, kind: str) -> None:
        """Record a failed call, then judge the tracker.

        A failure the tracker answered (:data:`ANSWERED_KINDS`) proves it is up, so it lifts an ``unreachable``
        switch-off like an ok does; a refusal of the identifier also counts toward T2. The judgement runs right
        after the write: the row keeps the date of the first refusal and of the last failure only, so the run
        of refusals is judged at the moment the second one is known.

        Args:
            tracker: The tracker's name.
            kind: What failed: ``"auth"`` (the identifier was refused), ``"api"`` (an error body), ``"circuit"``
                (the breaker is open), ``"timeout"`` (≥ 500, timeout or connection error).
        """
        answered = kind in ANSWERED_KINDS
        self._store.record_failure(tracker, self._now(), kind, answered=answered)
        if answered:
            self.lift_if_answering(tracker)
        self.disable_if_persistent(tracker)

    def record_stats_refusal(self, tracker: str, kind: str | None) -> None:
        """Record what the account read came to: the kind it failed with, ``None`` when it gave figures.

        Judges nothing and counts nothing: the account read's refusal is the reason the card gives for an
        unknown ratio, while reachability and T2 follow the calls that record a real outcome.

        Args:
            tracker: The tracker's name.
            kind: :data:`~personalscraper.acquire.domain.TRACKER_STATS_REFUSAL_SCOPE` for a key without the right
                to the statistics, else the failure's kind (see :meth:`record_failure`); ``None`` when it gave
                figures.
        """
        self._store.record_stats_refusal(tracker, self._now(), kind)

    def on_search_outcome(self, tracker: str, kind: str | None) -> None:
        """Record one search's outcome: the callback the tracker registry calls per tracker (its seam).

        Args:
            tracker: The tracker's name.
            kind: ``None`` when the search was answered, else the failure kind (see :meth:`record_failure`).
        """
        if kind is None:
            self.record_ok(tracker)
        else:
            self.record_failure(tracker, kind)

    def attach(self, bus: EventBus) -> tuple[SubscriptionToken, ...]:
        """Subscribe to the events that are real calls: the grab's refusal and the trackers' breakers.

        Args:
            bus: The event bus the transports and the grab emit on.

        Returns:
            The tokens, for :meth:`detach`.
        """
        return (
            bus.subscribe(TrackerAuthFailed, self._on_auth_failed),
            bus.subscribe(CircuitBreakerOpened, self._on_breaker_opened),
            bus.subscribe(CircuitBreakerClosed, self._on_breaker_closed),
        )

    def detach(self, bus: EventBus, tokens: tuple[SubscriptionToken, ...]) -> None:
        """Undo :meth:`attach`.

        Args:
            bus: The bus passed to :meth:`attach`.
            tokens: What :meth:`attach` returned.
        """
        for token in tokens:
            bus.unsubscribe(token)

    # -- T2 ------------------------------------------------------------------------------------------------------

    def disable_if_persistent(self, tracker: str) -> bool:
        """Switch the tracker off when its failure is persistent (O-6 A), emitting ``TrackerDisabled`` once.

        Persistent is, in this order:

        - the identifier refused on two passes at least :data:`REFUSAL_SPAN_SECONDS` apart: ``identifierRefused``.
          The row dates the first refusal and the latest failure, so the run is judged only while the latest
          failure IS a refusal: it is judged right after each refusal is recorded, and again at each pass;
        - no answer since :data:`UNREACHABLE_SECONDS`: ``unreachable``.

        Args:
            tracker: The tracker's name.

        Returns:
            ``True`` when this call switched the tracker off, ``False`` when it did not (it is fine, the failure
            is not persistent yet, or it was already off).
        """
        row = self._store.get(tracker)
        if row is None or row.disabled_reason is not None:
            return False
        now = self._now()
        if _refusals_persistent(row):
            reason: TrackerDisabledReason = "identifierRefused"
            message = _REFUSED_MESSAGE
        elif _unreachable_persistent(row, now):
            reason = "unreachable"
            message = _UNREACHABLE_MESSAGE
        else:
            return False
        if not self._store.disable(tracker, reason, message, now):
            return False
        self._bus.emit(TrackerDisabled(tracker=tracker, reason=reason, since=now))
        return True

    def lift_if_answering(self, tracker: str) -> bool:
        """Lift an ``unreachable`` switch-off once the tracker answers, emitting ``TrackerReenabled``.

        An ``identifierRefused`` switch-off is never lifted here: an answer does not say the key was replaced.

        Args:
            tracker: The tracker's name.

        Returns:
            ``True`` when the switch-off was lifted.
        """
        row = self._store.get(tracker)
        if row is None or row.disabled_reason != "unreachable" or not row.reachable:
            return False
        return self.lift(tracker)

    def lift(self, tracker: str) -> bool:
        """Lift a switch-off whatever its reason, emitting ``TrackerReenabled``: the operator's switch.

        Args:
            tracker: The tracker's name.

        Returns:
            ``True`` when the tracker was switched off and is no longer, ``False`` when there was nothing to lift.
        """
        if not self._store.lift(tracker, self._now()):
            return False
        self._bus.emit(TrackerReenabled(tracker=tracker))
        return True

    # -- internals -----------------------------------------------------------------------------------------------

    def _now(self) -> int:
        """Return the clock's instant in whole seconds.

        Returns:
            Unix epoch seconds.
        """
        return int(self._clock())

    def _tracker_of(self, breaker: str) -> str | None:
        """Name the configured tracker a breaker belongs to.

        Args:
            breaker: The breaker's name (``"c411"``, ``"c411-download"``, ``"tmdb"``…).

        Returns:
            The tracker, ``None`` when the breaker is not a tracker's.
        """
        name = breaker.removesuffix(_DOWNLOAD_BREAKER_SUFFIX)
        return name if name in self._trackers else None

    def _on_auth_failed(self, event: TrackerAuthFailed) -> None:
        """Record a grab's refused download as a refusal of the identifier.

        Args:
            event: The event.
        """
        self.record_failure(event.tracker, TRACKER_FAILURE_AUTH)

    def _on_breaker_opened(self, event: CircuitBreakerOpened) -> None:
        """Record a tracker's breaker opening as an unanswered call.

        Args:
            event: The event.
        """
        tracker = self._tracker_of(event.breaker)
        if tracker is not None:
            self.record_failure(tracker, "circuit")

    def _on_breaker_closed(self, event: CircuitBreakerClosed) -> None:
        """Record a tracker's breaker closing as an answer.

        Args:
            event: The event.
        """
        tracker = self._tracker_of(event.breaker)
        if tracker is not None:
            self.record_ok(tracker)


def _refusals_persistent(row: TrackerHealthRow) -> bool:
    """Say whether a row holds a refused identifier on two passes at least ten minutes apart.

    Args:
        row: The tracker's health row.

    Returns:
        ``True`` when at least two refusals ran, the latest failure is a refusal, and it came
        :data:`REFUSAL_SPAN_SECONDS` or more after the first.
    """
    return (
        row.failure_kind == TRACKER_FAILURE_AUTH
        and row.auth_failures >= 2
        and row.first_auth_failure_at is not None
        and row.last_failure_at is not None
        and row.last_failure_at - row.first_auth_failure_at >= REFUSAL_SPAN_SECONDS
    )


def _unreachable_persistent(row: TrackerHealthRow, now: int) -> bool:
    """Say whether a row holds a tracker unanswered for an hour.

    Args:
        row: The tracker's health row.
        now: Unix epoch seconds now.

    Returns:
        ``True`` when the tracker is unreachable and has been since :data:`UNREACHABLE_SECONDS` or more.
    """
    return (
        not row.reachable and row.unreachable_since is not None and now - row.unreachable_since >= UNREACHABLE_SECONDS
    )
