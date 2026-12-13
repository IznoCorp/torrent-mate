"""The bounded probe of a tracker, and the refusal of a switch-on (K5 DESIGN § 2.4, O-7 A).

Two callers, one probe:

- **The sweep's pass** (:meth:`TrackerActivation.probe_idle`): a tracker no real call touched for
  :data:`~personalscraper.app.trackers.health.PROBE_IDLE_SECONDS` gets ONE call, ``account_stats`` where its
  client claims it, else ``t=caps``. Never one call per reader or per tunnel (NE-DOIT-PAS-8). It is also how a
  tracker the factory skips (it is switched off for a failure) can answer again: the probe builds its own
  fresh client, which the factory never withholds. One case makes a second call: statistics answered 403 with
  no auth error (C411's key without the profile scope, :func:`lacks_statistics_right`) leave the key's other
  rights untouched, so ``t=caps`` is then asked and its answer is the probe's. The sweep's stats poll applies the
  same rule to the call it makes itself.
- **The operator's switch** (:meth:`TrackerActivation.refusal`, and :meth:`TrackerActivation.refusal_code`):
  K8's configuration write asks the coded one before it lets ``enabled`` turn true, and answers the 422 with the
  code and the reason it returns.

Both record the probe as a real call into :class:`~personalscraper.app.trackers.health.TrackerHealth`, which is
what judges T2 (O-6 A) at the end of the pass.
"""

from __future__ import annotations

import xml.parsers.expat
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

import requests

from personalscraper.api.tracker import (
    AccountStatsReadable,
    CategoryListable,
    TrackerAuthError,
    TrackerConfigError,
    failure_kind,
)
from personalscraper.app.errors import RefusalCode
from personalscraper.app.trackers.health import TrackerHealth
from personalscraper.core import ApiError, CircuitOpenError
from personalscraper.logger import get_logger

__all__ = ["PROBE_FAILURES", "ProbeRefusal", "ProbeReport", "TrackerActivation", "lacks_statistics_right"]

log = get_logger("app.trackers.activation")

#: What a fresh probe may raise for the tracker's own reasons: an outcome to record, not a bug to propagate.
PROBE_FAILURES: Final = (
    ApiError,
    CircuitOpenError,
    requests.RequestException,
    ValueError,  # JSON decode, payload validation
    TypeError,  # response-shape drift
    xml.parsers.expat.ExpatError,  # malformed XML from a Torznab indexer
)

#: The engine's message by failure kind. Fixed text, never the exception's own: a connection error's text
#: carries the request URL, and that URL carries the tracker's key.
_MESSAGES: Final = {
    "auth": "{tracker} refused the account identifier.",
    "circuit": "{tracker} is not answering: its circuit is open.",
    "api": "{tracker} answered with an error.",
}
_NO_ANSWER_MESSAGE: Final = "{tracker} did not answer."
_UNPROBEABLE_MESSAGE: Final = "{tracker} cannot be probed: its client has neither account stats nor categories."


class ProbeRefusal(StrEnum):
    """Why a probe did not pass, as a code the interface words."""

    KEY_REFUSED = "key_refused"
    CIRCUIT_OPEN = "circuit_open"
    API_ERROR = "api_error"
    NO_ANSWER = "no_answer"
    NO_CREDENTIAL = "no_credential"
    NO_CLIENT = "no_client"
    UNPROBEABLE = "unprobeable"


#: The reason by failure kind; a kind not listed is a tracker that did not answer.
_REASONS: Final = {
    "auth": ProbeRefusal.KEY_REFUSED,
    "circuit": ProbeRefusal.CIRCUIT_OPEN,
    "api": ProbeRefusal.API_ERROR,
}


def lacks_statistics_right(exc: BaseException) -> bool:
    """Say whether a statistics call was refused for want of that one right, the key itself being good.

    A 403 that is no auth error: C411's key without the profile scope. v3x and draupnirr raise their 403 as an
    auth error, so this is never true of them.

    Args:
        exc: What ``account_stats()`` raised.

    Returns:
        ``True`` when the tracker's other calls are the ones to judge the key by.
    """
    return isinstance(exc, ApiError) and not isinstance(exc, TrackerAuthError) and exc.http_status == 403


@dataclass(frozen=True)
class ProbeReport:
    """What one pass of :meth:`TrackerActivation.probe_idle` did.

    Attributes:
        probed: Trackers a probe call was made for.
        failed: Of those, trackers whose call failed (the failure is on their health row).
    """

    probed: int
    failed: int


class TrackerActivation:
    """The one fresh, bounded call into a tracker, for the sweep's pass and for the operator's switch."""

    def __init__(self, health: TrackerHealth, client_for: Callable[[str], object]) -> None:
        """Hold the health the probes are recorded in and the way to get a fresh client.

        Args:
            health: Where each probe's outcome is recorded, and which judges T2.
            client_for: Builds one FRESH client of a tracker by name, whatever the config's ``enabled`` says
                (``api.tracker._factory.build_tracker_client`` over the loaded config). Raises
                :class:`TrackerConfigError` when it cannot (no credential, no client implementation).
        """
        self._health = health
        self._client_for = client_for

    def refusal(self, name: str) -> str | None:
        """Ask whether the engine refuses to switch a tracker on: one fresh bounded probe.

        The seam K8's configuration write calls. While the failure persists the answer is the engine's message
        (the 422's body). When the probe passes, a switch-off the engine holds for the tracker is lifted: the
        operator replaced the key and asked for the switch, and the tracker answers.

        Args:
            name: The tracker's configured name.

        Returns:
            The engine's message while the tracker cannot be reached, refuses its identifier, cannot be built or
            has no probe, ``None`` only when a fresh probe ran and passed.
        """
        _, message, _ = self._probe(name)
        if message is not None:
            return message
        # Reached only when a probe ran and passed: ``_probe`` gives a message to every outcome that is not one.
        self._health.lift(name)
        return None

    def refusal_code(self, name: str) -> tuple[RefusalCode, ProbeRefusal] | None:
        """Ask what :meth:`refusal` asks, answered by code: one fresh bounded probe, the same lift when it passes.

        Args:
            name: The tracker's configured name.

        Returns:
            ``tracker.still_failing`` and why, or ``None`` only when a fresh probe ran and passed.
        """
        refused = self.probe_code(name)
        if refused is None:
            self._health.lift(name)
        return refused

    def probe_code(self, name: str) -> tuple[RefusalCode, ProbeRefusal] | None:
        """Ask what :meth:`refusal_code` asks and lift nothing: for a caller with more to settle first.

        The probe is recorded as any call is, so an ``unreachable`` switch-off the tracker's answer
        ends is ended by the health itself.

        Args:
            name: The tracker's configured name.

        Returns:
            ``tracker.still_failing`` and why, or ``None`` only when a fresh probe ran and passed.
        """
        _, _, reason = self._probe(name)
        return None if reason is None else (RefusalCode.TRACKER_STILL_FAILING, reason)

    def probe_idle(self, names: Iterable[str]) -> ProbeReport:
        """Probe each idle tracker once, then judge the ones whose record is fresh: the sweep's pass.

        A tracker held off as ``identifierRefused`` is left alone: no call with a key the engine knows is
        refused (the operator's key change and his switch lift it). One whose client cannot be built or has no
        probe is not judged either: its row is stale, and nothing could lift a switch-off made on it. A fault
        on one tracker is logged and never stops the pass.

        Args:
            names: The configured trackers to look after.

        Returns:
            How many were probed and how many of those failed.
        """
        probed = 0
        failed = 0
        for name in names:
            try:
                if self._health.refused(name):
                    continue
                if self._health.idle(name):
                    ran, message, _ = self._probe(name)
                    if not ran:
                        continue
                    probed += 1
                    failed += 1 if message is not None else 0
                self._health.disable_if_persistent(name)
            except Exception:  # one tracker's fault must not stop the pass over the others
                log.warning("tracker_probe_faulted", tracker=name, exc_info=True)
        return ProbeReport(probed=probed, failed=failed)

    def _probe(self, name: str) -> tuple[bool, str | None, ProbeRefusal | None]:
        """Probe a tracker with one fresh call and record its outcome (see the module docstring for the second).

        Args:
            name: The tracker's configured name.

        Returns:
            ``(ran, message, reason)``: whether a call was made (not when the tracker cannot be built, or its
            client has no probe: nothing is then recorded), and the engine's message and its reason for every
            outcome that is not a probe that ran and passed. Both are ``None`` together, only with ``ran`` true.
        """
        try:
            client = self._client_for(name)
        except TrackerConfigError as exc:
            missing = any(issue.code == "missing_credentials" for issue in exc.issues)
            reason = ProbeRefusal.NO_CREDENTIAL if missing else ProbeRefusal.NO_CLIENT
            return False, "; ".join(issue.message for issue in exc.issues), reason
        try:
            if isinstance(client, AccountStatsReadable):
                try:
                    client.account_stats()
                except ApiError as exc:
                    if not lacks_statistics_right(exc) or not isinstance(client, CategoryListable):
                        raise
                    client.get_categories()
            elif isinstance(client, CategoryListable):
                client.get_categories()
            else:
                log.debug("tracker_probe_unsupported", tracker=name)
                return False, _UNPROBEABLE_MESSAGE.format(tracker=name), ProbeRefusal.UNPROBEABLE
        except PROBE_FAILURES as exc:
            kind = failure_kind(exc)
            self._health.record_failure(name, kind)
            message = _MESSAGES.get(kind, _NO_ANSWER_MESSAGE).format(tracker=name)
            return True, message, _REASONS.get(kind, ProbeRefusal.NO_ANSWER)
        finally:
            _close(client)
        self._health.record_ok(name)
        return True, None, None


def _close(client: object) -> None:
    """Release the transport of a probe's client, as the tracker registry does at teardown.

    Peeks ``_open_transport`` (a lazy transport is never built to be closed). A fault is swallowed: the probe's
    outcome is already known.

    Args:
        client: The client the probe built.
    """
    transport = getattr(client, "_open_transport", None)
    close = getattr(transport, "close", None)
    if not callable(close):
        return
    try:
        close()
    except Exception:  # closing a probe's session must not change its outcome
        log.debug("tracker_probe_close_failed", exc_info=True)
