"""Unit tests for :class:`TrackerActivation`: the bounded probe, and the refusal of a switch-on (K5 P11).

A fake client counts its calls: the bound is the point (one call per tracker per pass, none within 30
minutes of a real call, NE-DOIT-PAS-8).
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
import requests

from personalscraper.acquire.events import TrackerDisabled, TrackerReenabled
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api._contracts import ApiError, CircuitOpenError
from personalscraper.api.tracker._base import TrackerAccountStats
from personalscraper.api.tracker._errors import TrackerAuthError, TrackerConfigError, TrackerConfigIssue
from personalscraper.app.errors import RefusalCode
from personalscraper.app.trackers.activation import ProbeRefusal, TrackerActivation
from personalscraper.app.trackers.health import (
    PROBE_IDLE_SECONDS,
    REFUSAL_SPAN_SECONDS,
    UNREACHABLE_SECONDS,
    TrackerHealth,
)
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.units import ByteSize

T0 = 1_764_000_000


class _Clock:
    """A clock the test moves."""

    def __init__(self) -> None:
        self.now = float(T0)

    def __call__(self) -> float:
        return self.now


class _CapsClient:
    """A Torznab-like client: it lists categories (``t=caps``), it does not claim account stats."""

    def __init__(self, error: BaseException | None = None) -> None:
        self.calls = 0
        self.error = error
        self.closed = False

    def get_categories(self) -> dict[str, str]:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return {"Movies": "2000"}


class _StatsClient(_CapsClient):
    """A client that claims ``account_stats``: the probe prefers it to ``t=caps``."""

    def __init__(self, error: BaseException | None = None) -> None:
        super().__init__(error)
        self.stats_calls = 0

    def account_stats(self) -> TrackerAccountStats:
        self.stats_calls += 1
        if self.error is not None:
            raise self.error
        return TrackerAccountStats(
            provider="c411",
            uploaded=ByteSize(bytes=1),
            downloaded=ByteSize(bytes=1),
            ratio=1.0,
            bonus=None,
            observed_at=float(T0),
        )


class _Searchless:
    """A client with no probe at all."""


class Rig:
    """The activation under test, with its health, clock and the clients it was asked for."""

    def __init__(self, store: ConcreteAcquireStore) -> None:
        """Wire a health and an activation over *store*.

        Args:
            store: The acquire store.
        """
        self.store = store
        self.clock = _Clock()
        self.bus = EventBus()
        self.events: list[object] = []
        self.bus.subscribe(TrackerDisabled, self.events.append)
        self.bus.subscribe(TrackerReenabled, self.events.append)
        self.health = TrackerHealth(
            store.tracker_health, self.clock, event_bus=self.bus, trackers=("c411", "draupnirr")
        )
        self.clients: dict[str, object] = {"c411": _CapsClient(), "draupnirr": _CapsClient()}
        self.built: list[str] = []
        self.activation = TrackerActivation(self.health, self._client_for)

    def _client_for(self, name: str) -> object:
        self.built.append(name)
        client = self.clients[name]
        if isinstance(client, TrackerConfigError):
            raise client
        return client


@pytest.fixture
def rig(tmp_path: Path) -> Iterator[Rig]:
    """An activation over a fresh ``acquire.db``.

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


# -- the bounded probe ----------------------------------------------------------------------------------------


def test_an_idle_tracker_gets_one_caps_call_and_is_recorded_ok(rig: Rig) -> None:
    """No real call ever touched it: one ``t=caps``, an answer."""
    report = rig.activation.probe_idle(["c411"])

    client = rig.clients["c411"]
    assert isinstance(client, _CapsClient)
    assert client.calls == 1
    assert (report.probed, report.failed) == (1, 0)
    assert rig.health.answering("c411") is True


def test_a_claimed_account_stats_is_the_probe_instead_of_caps(rig: Rig) -> None:
    """A client that publishes account stats is probed with that call, and no ``t=caps``."""
    client = _StatsClient()
    rig.clients["c411"] = client

    rig.activation.probe_idle(["c411"])

    assert (client.stats_calls, client.calls) == (1, 0)


def test_no_probe_within_thirty_minutes_of_a_real_call(rig: Rig) -> None:
    """A tracker a real call touched less than 30 minutes ago is not probed: the counting fake sees nothing."""
    rig.health.record_ok("c411")
    rig.clock.now += PROBE_IDLE_SECONDS - 1

    report = rig.activation.probe_idle(["c411", "draupnirr"])

    assert rig.built == ["draupnirr"]
    assert isinstance(rig.clients["c411"], _CapsClient)
    assert rig.clients["c411"].calls == 0  # type: ignore[attr-defined]
    assert report.probed == 1


def test_one_probe_per_tracker_per_pass(rig: Rig) -> None:
    """Probing records the call, so a second pass at once finds the tracker busy and probes nothing."""
    rig.activation.probe_idle(["c411", "draupnirr"])
    rig.activation.probe_idle(["c411", "draupnirr"])

    assert [rig.clients[n].calls for n in ("c411", "draupnirr")] == [1, 1]  # type: ignore[attr-defined]


def test_a_failed_probe_is_recorded_and_does_not_stop_the_pass(rig: Rig) -> None:
    """The first tracker down: it is recorded unreachable and the second is still probed."""
    rig.clients["c411"] = _CapsClient(requests.ConnectionError("refused"))

    report = rig.activation.probe_idle(["c411", "draupnirr"])

    assert (report.probed, report.failed) == (2, 1)
    assert rig.health.answering("c411") is False
    assert rig.health.answering("draupnirr") is True


def test_a_tracker_with_no_probe_is_skipped_without_a_record(rig: Rig) -> None:
    """A client that can neither list categories nor read stats: nothing to ask, nothing recorded."""
    rig.clients["c411"] = _Searchless()

    report = rig.activation.probe_idle(["c411"])

    assert report.probed == 0
    assert rig.store.tracker_health.get("c411") is None


def test_a_tracker_that_cannot_be_built_is_not_a_health_failure(rig: Rig) -> None:
    """A missing key is the operator's config, not the tracker's answer: no row, the pass goes on."""
    rig.clients["c411"] = TrackerConfigError(
        [TrackerConfigIssue(severity="error", code="missing_credentials", provider="c411", message="no key")]
    )

    report = rig.activation.probe_idle(["c411", "draupnirr"])

    assert rig.store.tracker_health.get("c411") is None
    assert report.probed == 1


def test_a_fault_on_one_tracker_does_not_stop_the_pass(rig: Rig) -> None:
    """A bug raised by one client is logged; the next tracker is still probed."""
    rig.clients["c411"] = _CapsClient(RuntimeError("bug"))

    report = rig.activation.probe_idle(["c411", "draupnirr"])

    assert isinstance(rig.clients["draupnirr"], _CapsClient)
    assert rig.clients["draupnirr"].calls == 1  # type: ignore[attr-defined]
    assert report.probed == 1


def test_the_pass_judges_a_tracker_unreachable_for_an_hour(rig: Rig) -> None:
    """Probes keep failing across an hour of passes: the pass that sees the hour switches the tracker off."""
    rig.clients["c411"] = _CapsClient(CircuitOpenError("c411", 30.0))
    rig.activation.probe_idle(["c411"])
    assert rig.health.disabled("c411") is False

    rig.clock.now += UNREACHABLE_SECONDS
    rig.activation.probe_idle(["c411"])

    assert rig.health.disabled("c411") is True
    assert [type(e) for e in rig.events] == [TrackerDisabled]


def test_the_probe_of_a_tracker_off_for_unreachable_lifts_it_when_it_answers(rig: Rig) -> None:
    """The tracker is skipped by the factory, so the pass's probe is how an ``unreachable`` switch-off ends."""
    rig.clients["c411"] = _CapsClient(requests.Timeout("slow"))
    rig.activation.probe_idle(["c411"])
    rig.clock.now += UNREACHABLE_SECONDS
    rig.activation.probe_idle(["c411"])
    assert rig.health.disabled("c411") is True

    rig.clients["c411"] = _CapsClient()
    rig.clock.now += PROBE_IDLE_SECONDS
    rig.activation.probe_idle(["c411"])

    assert rig.health.disabled("c411") is False
    assert [type(e) for e in rig.events] == [TrackerDisabled, TrackerReenabled]


def test_refusals_at_two_passes_ten_minutes_apart_switch_the_tracker_off(rig: Rig) -> None:
    """Two probes refused by the tracker, ten minutes apart: ``identifierRefused``."""
    rig.clients["c411"] = _CapsClient(TrackerAuthError(provider="c411", http_status=401, message="bad key"))
    rig.activation.probe_idle(["c411"])
    rig.clock.now += max(REFUSAL_SPAN_SECONDS, PROBE_IDLE_SECONDS)
    rig.activation.probe_idle(["c411"])

    row = rig.store.tracker_health.get("c411")
    assert row is not None
    assert row.disabled_reason == "identifierRefused"


# -- the refusal ----------------------------------------------------------------------------------------------


def test_the_refusal_is_none_while_the_tracker_answers(rig: Rig) -> None:
    """A fresh probe passes: nothing refuses the switch."""
    assert rig.activation.refusal("c411") is None
    assert rig.health.answering("c411") is True


def test_the_refusal_holds_while_the_probe_fails(rig: Rig) -> None:
    """A fresh probe refused by the tracker: the engine's message, and the failure is on the record."""
    rig.clients["c411"] = _CapsClient(TrackerAuthError(provider="c411", http_status=403, message="bad key"))

    message = rig.activation.refusal("c411")

    assert message
    assert "c411" in message
    row = rig.store.tracker_health.get("c411")
    assert row is not None
    assert row.failure_kind == "auth"


@pytest.mark.parametrize(
    "error",
    [CircuitOpenError("c411", 5.0), requests.ConnectionError("http://x/?apikey=SECRET"), ApiError("c411", 502)],
)
def test_the_refusal_names_an_unreachable_tracker_without_leaking_the_request(rig: Rig, error: Exception) -> None:
    """An outage is refused too, and the message never carries the request's URL (a connection error holds the key)."""
    rig.clients["c411"] = _CapsClient(error)

    message = rig.activation.refusal("c411")

    assert message
    assert "SECRET" not in message
    assert "apikey" not in message


def test_the_refusal_of_a_missing_credential_says_so(rig: Rig) -> None:
    """A tracker the engine cannot even build is refused with the factory's own message."""
    rig.clients["c411"] = TrackerConfigError(
        [
            TrackerConfigIssue(
                severity="error", code="missing_credentials", provider="c411", message="missing C411_API_KEY"
            )
        ]
    )

    assert rig.activation.refusal("c411") == "missing C411_API_KEY"


def test_a_passing_refusal_lifts_an_identifier_refused_switch_off(rig: Rig) -> None:
    """The operator replaced the key and asks the switch: the probe passes, the engine's switch-off lifts."""
    rig.clients["c411"] = _CapsClient(TrackerAuthError(provider="c411", http_status=401, message="bad key"))
    rig.activation.refusal("c411")
    rig.clock.now += REFUSAL_SPAN_SECONDS
    rig.activation.refusal("c411")
    assert rig.health.disabled("c411") is True

    rig.clients["c411"] = _CapsClient()
    assert rig.activation.refusal("c411") is None

    assert rig.health.disabled("c411") is False
    assert [type(e) for e in rig.events] == [TrackerDisabled, TrackerReenabled]


def test_a_failing_refusal_keeps_an_identifier_refused_switch_off(rig: Rig) -> None:
    """The refusal holds while the probe fails: the tracker stays off."""
    rig.clients["c411"] = _CapsClient(TrackerAuthError(provider="c411", http_status=401, message="bad key"))
    rig.activation.refusal("c411")
    rig.clock.now += REFUSAL_SPAN_SECONDS
    rig.activation.refusal("c411")

    assert rig.activation.refusal("c411") is not None
    assert rig.health.disabled("c411") is True
    assert [type(e) for e in rig.events] == [TrackerDisabled]


# -- review-1026-r1: an unprobeable tracker, and a key known to be refused ------------------------------------


def _switch_off_as_refused(rig: Rig) -> None:
    """Switch c411 off as ``identifierRefused`` through two refused probes, then leave its client healthy.

    Args:
        rig: The rig.
    """
    rig.clients["c411"] = _CapsClient(TrackerAuthError(provider="c411", http_status=401, message="bad key"))
    rig.activation.refusal("c411")
    rig.clock.now += REFUSAL_SPAN_SECONDS
    rig.activation.refusal("c411")
    assert rig.health.disabled("c411") is True
    rig.events.clear()


def test_the_refusal_of_an_unprobeable_tracker_lifts_nothing(rig: Rig) -> None:
    """No probe could run: « no probe ran » is not « the probe passed », the switch-off stays."""
    _switch_off_as_refused(rig)
    rig.clients["c411"] = _Searchless()

    message = rig.activation.refusal("c411")

    assert message
    assert "c411" in message
    assert rig.health.disabled("c411") is True
    assert rig.events == []


def test_the_pass_does_not_judge_a_stale_row_of_an_unprobeable_tracker(rig: Rig) -> None:
    """A row unreachable for an hour that nothing refreshed is not switched off by a pass that cannot probe it."""
    rig.health.record_failure("c411", "timeout")
    rig.clock.now += UNREACHABLE_SECONDS
    rig.clients["c411"] = _Searchless()

    report = rig.activation.probe_idle(["c411"])

    assert report.probed == 0
    assert rig.health.disabled("c411") is False
    assert rig.events == []


def test_the_pass_does_not_judge_a_tracker_that_cannot_be_built(rig: Rig) -> None:
    """A missing key is no probe either: the stale row is left as it is."""
    rig.health.record_failure("c411", "timeout")
    rig.clock.now += UNREACHABLE_SECONDS
    rig.clients["c411"] = TrackerConfigError(
        [TrackerConfigIssue(severity="error", code="missing_credentials", provider="c411", message="no key")]
    )

    rig.activation.probe_idle(["c411"])

    assert rig.health.disabled("c411") is False


def test_the_pass_judges_a_tracker_a_recent_real_call_refreshed(rig: Rig) -> None:
    """A tracker touched by a real call within the half hour is not probed, and its fresh row is judged."""
    rig.health.record_failure("c411", "timeout")
    rig.clock.now += UNREACHABLE_SECONDS - 60
    rig.store.tracker_health.record_failure("c411", int(rig.clock.now), "timeout", answered=False)
    rig.clock.now += 60

    report = rig.activation.probe_idle(["c411"])

    assert report.probed == 0
    assert rig.health.disabled("c411") is True


def test_the_pass_never_probes_a_tracker_held_off_for_its_identifier(rig: Rig) -> None:
    """No call with a key the engine knows is refused: the operator's key change and his switch lift it."""
    _switch_off_as_refused(rig)
    client = _CapsClient()
    rig.clients["c411"] = client
    rig.clock.now += PROBE_IDLE_SECONDS * 3

    report = rig.activation.probe_idle(["c411"])

    assert client.calls == 0
    assert report.probed == 0
    assert rig.health.disabled("c411") is True


def test_the_pass_still_probes_a_tracker_held_off_as_unreachable(rig: Rig) -> None:
    """The probe is the only way back for an ``unreachable`` switch-off: the counting fake is called once."""
    rig.health.record_failure("c411", "timeout")
    rig.clock.now += UNREACHABLE_SECONDS
    rig.health.disable_if_persistent("c411")
    assert rig.health.disabled("c411") is True
    client = _CapsClient()
    rig.clients["c411"] = client

    rig.activation.probe_idle(["c411"])

    assert client.calls == 1
    assert rig.health.disabled("c411") is False


# -- statistics refused to a key that otherwise works ----------------------------------------------------------


class _ScopeLessClient(_StatsClient):
    """A key that lists categories and is answered 403 on the statistics alone, with no auth error."""

    def account_stats(self) -> TrackerAccountStats:
        self.stats_calls += 1
        raise ApiError(provider="c411", http_status=403, message="the key lacks the profile scope")


def test_statistics_refused_for_want_of_a_scope_are_probed_by_the_caps_call(rig: Rig) -> None:
    """The statistics are one right of the key: refused alone, the probe asks what a non-claiming client is asked."""
    client = _ScopeLessClient()
    rig.clients["c411"] = client

    report = rig.activation.probe_idle(["c411"])

    assert (client.stats_calls, client.calls) == (1, 1)
    assert (report.probed, report.failed) == (1, 0)
    assert rig.health.answering("c411") is True


def test_a_key_without_the_statistics_scope_can_switch_the_tracker_on(rig: Rig) -> None:
    """The switch is not refused, and it lifts a switch-off the engine holds."""
    rig.clients["c411"] = _CapsClient(TrackerAuthError(provider="c411", http_status=401, message="bad key"))
    rig.activation.refusal("c411")
    rig.clock.now += REFUSAL_SPAN_SECONDS
    rig.activation.refusal("c411")
    assert rig.health.disabled("c411") is True

    rig.clients["c411"] = _ScopeLessClient()

    assert rig.activation.refusal("c411") is None
    assert rig.health.disabled("c411") is False


def test_a_scope_less_key_the_caps_call_refuses_is_refused(rig: Rig) -> None:
    """The fallback's own answer is the verdict: a key refused there is a refused identifier."""
    rig.clients["c411"] = _ScopeLessClient(TrackerAuthError(provider="c411", http_status=401, message="bad key"))

    assert rig.activation.refusal("c411") == "c411 refused the account identifier."


def test_statistics_refused_as_an_auth_error_get_no_fallback(rig: Rig) -> None:
    """A client that raises its 403 as an auth error (v3x, draupnirr) is refused as before, without a caps call."""
    client = _StatsClient(TrackerAuthError(provider="c411", http_status=403, message="bad key"))
    rig.clients["c411"] = client

    assert rig.activation.refusal("c411") == "c411 refused the account identifier."
    assert (client.stats_calls, client.calls) == (1, 0)


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (TrackerAuthError(provider="c411", http_status=401, message="bad key"), ProbeRefusal.KEY_REFUSED),
        (CircuitOpenError("c411", 30), ProbeRefusal.CIRCUIT_OPEN),
        (ApiError(provider="c411", http_status=404, message="boom"), ProbeRefusal.API_ERROR),
        (requests.ConnectionError("https://example.invalid/?apikey=CANARY"), ProbeRefusal.NO_ANSWER),
    ],
)
def test_the_coded_refusal_names_why_the_probe_failed(rig: Rig, error: Exception, reason: ProbeRefusal) -> None:
    """The coded twin of the refusal: the code and the reason, never the exception's text."""
    rig.clients["c411"] = _CapsClient(error)

    assert rig.activation.probe_code("c411") == (RefusalCode.TRACKER_STILL_FAILING, reason)


@pytest.mark.parametrize(
    ("issue_code", "reason"),
    [("missing_credentials", ProbeRefusal.NO_CREDENTIAL), ("unknown_provider", ProbeRefusal.NO_CLIENT)],
)
def test_the_coded_refusal_of_a_client_that_cannot_be_built(rig: Rig, issue_code: str, reason: ProbeRefusal) -> None:
    """A tracker with no key, or with no client, is refused with the reason that says which."""
    rig.clients["c411"] = TrackerConfigError(
        [TrackerConfigIssue(severity="error", code=issue_code, provider="c411", message="no")]
    )

    assert rig.activation.probe_code("c411") == (RefusalCode.TRACKER_STILL_FAILING, reason)


def test_the_coded_refusal_of_an_unprobeable_tracker(rig: Rig) -> None:
    """A client with no probe is never taken for one that answers."""
    rig.clients["c411"] = _Searchless()

    assert rig.activation.probe_code("c411") == (RefusalCode.TRACKER_STILL_FAILING, ProbeRefusal.UNPROBEABLE)


def test_a_passing_coded_refusal_is_none_and_lifts_nothing(rig: Rig) -> None:
    """A probe that passes refuses nothing; an ``identifierRefused`` switch-off stands until the switch is written."""
    rig.store.tracker_health.disable("c411", "identifierRefused", "refused", T0)

    assert rig.activation.probe_code("c411") is None
    assert rig.health.disabled("c411") is True
