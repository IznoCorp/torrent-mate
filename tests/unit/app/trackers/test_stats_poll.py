"""``AccountStatsPoll``: one account call per claiming tracker, the tracker's own figures only (K5 DESIGN § 2.2)."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
import requests

from personalscraper.acquire.domain import RatioState, TrackerObservation
from personalscraper.acquire.events import RatioMeasured, TrackerDisabled
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.tracker._base import TrackerAccountStats
from personalscraper.api.tracker._errors import TrackerAuthError
from personalscraper.api.tracker._registry import TrackerRegistry
from personalscraper.api.tracker.c411 import C411Client
from personalscraper.app.trackers.health import TrackerHealth
from personalscraper.app.trackers.stats_poll import OBSERVATION_RETENTION_SECONDS, AccountStatsPoll, StatsPollReport
from personalscraper.conf.models._ranking import RankingConfig
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import TrackerEconomyConfig
from personalscraper.core import ApiError, CircuitOpenError
from personalscraper.core.event_bus import EventBus
from personalscraper.core.units import ByteSize

_NOW = 2_000_000_000


def _stats(
    provider: str = "v3x",
    *,
    ratio: float | None = 1.5,
    infinite: bool = False,
    hnr_count: int | None = 2,
    observed_at: float = _NOW,
) -> TrackerAccountStats:
    """Build what a tracker publishes of an account.

    Args:
        provider: The tracker's name.
        ratio: The published ratio.
        infinite: Whether the published ratio is infinite.
        hnr_count: The published hit-and-run count.
        observed_at: When the tracker answered.

    Returns:
        The account statistics.
    """
    return TrackerAccountStats(
        provider=provider,
        uploaded=ByteSize(3_000),
        downloaded=ByteSize(2_000),
        ratio=ratio,
        bonus=42.0,
        observed_at=observed_at,
        infinite=infinite,
        hnr_count=hnr_count,
    )


class _Searchable:
    """A tracker client that publishes no account statistics."""

    def search(self, query: str, media_type: object = None, year: int | None = None) -> list[Any]:
        """Find nothing.

        Args:
            query: Ignored.
            media_type: Ignored.
            year: Ignored.

        Returns:
            No result.
        """
        return []


class _Claiming(_Searchable):
    """A tracker client that claims ``account_stats`` and counts its calls."""

    def __init__(self, answer: TrackerAccountStats | BaseException) -> None:
        """Hold what the call answers.

        Args:
            answer: The statistics returned, or the error raised.
        """
        self.calls = 0
        self._answer = answer

    def account_stats(self) -> TrackerAccountStats:
        """Answer one statistics call.

        Returns:
            The statistics.

        Raises:
            BaseException: The error the client was given.
        """
        self.calls += 1
        if isinstance(self._answer, BaseException):
            raise self._answer
        return self._answer


class _RaisingSubStore:
    """A sub-store that refuses every call made on it."""

    def __getattr__(self, name: str) -> Callable[..., Any]:
        """Return a method that raises.

        Args:
            name: The method asked for.

        Returns:
            A callable raising ``AssertionError``.
        """

        def refuse(*args: object, **kwargs: object) -> None:
            raise AssertionError(f"unexpected store call: {name}")

        return refuse


class _RaisingStore:
    """An acquire store nothing may read or write."""

    ratio = _RaisingSubStore()
    tracker_health = _RaisingSubStore()
    tracker_observations = _RaisingSubStore()


@pytest.fixture()
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a tmp ``acquire.db``.

    Args:
        tmp_path: Pytest temp directory.

    Yields:
        The store, closed afterwards.
    """
    built = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    yield built
    built.close()


def _registry(clients: dict[str, Any], health: Callable[[str], bool] | None = None) -> TrackerRegistry:
    """Build a real registry over fake clients.

    Args:
        clients: Tracker name to client.
        health: The engine's switch-off question.

    Returns:
        The registry.
    """
    return TrackerRegistry(trackers=clients, priority=list(clients), ranking=RankingConfig(), health=health)


def _poll(
    clients: dict[str, Any],
    store: Any,
    *,
    now: float = _NOW,
    economy: dict[str, TrackerEconomyConfig] | None = None,
    health: Callable[[str], bool] | None = None,
) -> tuple[StatsPollReport, list[Any]]:
    """Run one poll.

    Args:
        clients: Tracker name to client.
        store: The acquire store.
        now: The clock's instant.
        economy: The trackers' economy blocks.
        health: The engine's switch-off question.

    Returns:
        ``(report, events)``.
    """
    bus = EventBus()
    events: list[Any] = []
    bus.subscribe(RatioMeasured, events.append)
    bus.subscribe(TrackerDisabled, events.append)
    poll = AccountStatsPoll(_registry(clients, health), store, bus, lambda: now, economy=economy or {})
    return poll.run(), events


def test_a_claiming_tracker_writes_one_observation_one_ratio_row_and_one_event(store: ConcreteAcquireStore) -> None:
    """The tracker's own figures are kept as published, the ratio as the latest, and measured once."""
    economy = {"v3x": TrackerEconomyConfig(target_ratio=2.0, min_ratio=0.5, min_seed_time=3600)}

    report, events = _poll({"v3x": _Claiming(_stats())}, store, economy=economy)

    assert report == StatsPollReport(observed=1, unknown=0, failed=0)
    assert store.tracker_observations.latest("v3x") == TrackerObservation(
        tracker="v3x",
        observed_at=_NOW,
        uploaded_bytes=3_000,
        downloaded_bytes=2_000,
        ratio=1.5,
        ratio_infinite=False,
        bonus=42.0,
        hnr_count=2,
    )
    assert store.ratio.get("v3x") == RatioState("v3x", 1.5, 0, 2, _NOW)
    assert [(e.tracker, e.observed_ratio, e.target_ratio) for e in events] == [("v3x", 1.5, 2.0)]


def test_a_tracker_without_an_economy_is_measured_against_the_default_threshold(store: ConcreteAcquireStore) -> None:
    """The event still goes out for it: the alert applies to every tracker (O-5 A)."""
    _, events = _poll({"v3x": _Claiming(_stats(hnr_count=None))}, store)

    assert [e.target_ratio for e in events] == [1.2]
    observation = store.tracker_observations.latest("v3x")
    assert observation is not None
    assert observation.hnr_count is None
    assert store.ratio.get("v3x") == RatioState("v3x", 1.5, 0, 0, _NOW)


def test_an_answered_poll_is_recorded_as_a_real_call(store: ConcreteAcquireStore) -> None:
    """The health row dates the call, so the pass's probe does not call the tracker again."""
    _poll({"v3x": _Claiming(_stats())}, store)

    row = store.tracker_health.get("v3x")
    assert row is not None
    assert row.last_ok_at == _NOW


def test_a_tracker_that_does_not_claim_the_capability_writes_nothing() -> None:
    """No figure is derived for it: it is unknown, and nothing is read or written."""
    report, events = _poll({"c411": _Searchable()}, _RaisingStore())

    assert report == StatsPollReport(observed=0, unknown=1, failed=0)
    assert events == []


@pytest.mark.parametrize(
    ("error", "kind"),
    [
        (TrackerAuthError(provider="v3x", http_status=401, message="no"), "auth"),
        (CircuitOpenError("v3x", 30.0), "circuit"),
        (ApiError(provider="v3x", http_status=503, message="down"), "timeout"),
        (ApiError(provider="v3x", http_status=0, message="drift"), "api"),
        (requests.exceptions.ConnectTimeout(), "timeout"),
    ],
)
def test_a_failed_call_records_the_health_and_no_figure(
    store: ConcreteAcquireStore, error: BaseException, kind: str
) -> None:
    """A failure is a health fact, never a figure."""
    client = _Claiming(error)

    report, events = _poll({"v3x": client}, store)

    assert report == StatsPollReport(observed=0, unknown=0, failed=1)
    row = store.tracker_health.get("v3x")
    assert row is not None
    assert (row.failure_kind, row.last_failure_at) == (kind, _NOW)
    assert store.tracker_observations.latest("v3x") is None
    assert store.ratio.get("v3x") is None
    assert events == []
    assert client.calls == 1


def test_two_refusals_far_apart_switch_the_tracker_off_once(store: ConcreteAcquireStore) -> None:
    """The poll's failures are judged by T2 like any real call's."""
    refused = TrackerAuthError(provider="v3x", http_status=401, message="no")
    _poll({"v3x": _Claiming(refused)}, store)

    _, events = _poll({"v3x": _Claiming(refused)}, store, now=_NOW + 3600)

    assert [type(e) for e in events] == [TrackerDisabled]


def test_each_tracker_is_called_once_per_run(store: ConcreteAcquireStore) -> None:
    """One account call per tracker per pass."""
    clients = {"v3x": _Claiming(_stats()), "draupnirr": _Claiming(_stats("draupnirr")), "c411": _Searchable()}

    report, _ = _poll(clients, store)

    assert report == StatsPollReport(observed=2, unknown=1, failed=0)
    assert clients["v3x"].calls == 1
    assert clients["draupnirr"].calls == 1


def test_a_tracker_switched_off_by_failure_is_not_called(store: ConcreteAcquireStore) -> None:
    """The engine holds it off: no call, and it is not counted."""
    client = _Claiming(_stats())

    report, _ = _poll({"v3x": client}, store, health=lambda name: True)

    assert report == StatsPollReport(observed=0, unknown=0, failed=0)
    assert client.calls == 0


def test_an_infinite_ratio_is_observed_as_infinite_and_keeps_no_ratio_row(store: ConcreteAcquireStore) -> None:
    """Draupnirr's ``null``: flagged infinite, distinct from unknown; ``ratio_state`` cannot hold it."""
    client = _Claiming(_stats("draupnirr", ratio=None, infinite=True))

    report, events = _poll({"draupnirr": client}, store)

    assert report == StatsPollReport(observed=1, unknown=0, failed=0)
    observation = store.tracker_observations.latest("draupnirr")
    assert observation is not None
    assert (observation.ratio, observation.ratio_infinite, observation.hnr_count) == (None, True, 2)
    assert store.ratio.get("draupnirr") is None
    assert events == []


def test_volumes_without_a_ratio_are_observed_and_nothing_divides_them(store: ConcreteAcquireStore) -> None:
    """An absent ratio stays absent."""
    _, events = _poll({"v3x": _Claiming(_stats(ratio=None))}, store)

    observation = store.tracker_observations.latest("v3x")
    assert observation is not None
    assert (observation.ratio, observation.ratio_infinite) == (None, False)
    assert store.ratio.get("v3x") is None
    assert events == []


@pytest.mark.parametrize("infinite", [True, False], ids=["infinite", "absent"])
def test_a_finite_ratio_followed_by_none_leaves_no_ratio_row(store: ConcreteAcquireStore, infinite: bool) -> None:
    """The latest reading has no finite ratio: the earlier one is stale, and the standing is unknown again."""
    store.ratio.upsert(RatioState("digitalcore", 3.0, 0, 0, _NOW))
    _poll({"v3x": _Claiming(_stats())}, store)

    _poll({"v3x": _Claiming(_stats(ratio=None, infinite=infinite, observed_at=_NOW + 3600))}, store, now=_NOW + 3600)

    assert store.ratio.get("v3x") is None
    assert store.ratio.get("digitalcore") is not None


def test_a_failed_call_keeps_the_ratio_row(store: ConcreteAcquireStore) -> None:
    """A failure says nothing of the ratio: the last published one stays."""
    _poll({"v3x": _Claiming(_stats())}, store)

    _poll({"v3x": _Claiming(ApiError(provider="v3x", http_status=503, message="down"))}, store, now=_NOW + 3600)

    assert store.ratio.get("v3x") == RatioState("v3x", 1.5, 0, 2, _NOW)


def test_one_trackers_unexpected_fault_does_not_stop_the_others(store: ConcreteAcquireStore) -> None:
    """A bug in one client is counted and logged; the next tracker is still read."""
    clients = {"v3x": _Claiming(RuntimeError("bug")), "draupnirr": _Claiming(_stats("draupnirr"))}

    report, _ = _poll(clients, store)

    assert report == StatsPollReport(observed=1, unknown=0, failed=1)
    assert store.tracker_observations.latest("draupnirr") is not None


def test_observations_older_than_thirty_days_are_pruned(store: ConcreteAcquireStore) -> None:
    """The history the trend reads is kept thirty days."""
    assert OBSERVATION_RETENTION_SECONDS == 30 * 24 * 60 * 60
    cutoff = _NOW - OBSERVATION_RETENTION_SECONDS
    for at in (cutoff - 1, cutoff):
        store.tracker_observations.append(TrackerObservation("digitalcore", at, 1, 1, ratio=1.0))

    _poll({"v3x": _Claiming(_stats())}, store)

    kept = store.tracker_observations.newest_before("digitalcore", cutoff)
    assert kept is not None
    assert kept.observed_at == cutoff
    assert store.tracker_observations.newest_before("digitalcore", cutoff - 1) is None


def _c411_answering(status: int) -> C411Client:
    """Build a real C411 client whose profile call is refused with *status*.

    Args:
        status: The HTTP status the transport reports.

    Returns:
        The client.
    """
    transport = MagicMock()
    transport.get_json_with_header_key.side_effect = ApiError(provider="c411", http_status=status, message="refused")
    return C411Client(transport)


@pytest.mark.parametrize(("status", "switched_off"), [(403, False), (401, True)], ids=["no-scope", "bad-key"])
def test_two_passes_of_a_refused_c411_profile(store: ConcreteAcquireStore, status: int, switched_off: bool) -> None:
    """A key without the profile scope still searches: its refusals never switch C411 off; a bad key's do."""
    clients: dict[str, Any] = {"c411": _c411_answering(status)}

    _poll(clients, store)
    report, _ = _poll(clients, store, now=_NOW + 3600)

    row = store.tracker_health.get("c411")
    assert row is not None
    assert (row.disabled_reason is not None) is switched_off
    assert report.failed == 1


def _c411_scope_less(caps: Any) -> C411Client:
    """Build a real C411 client whose key lacks the profile scope.

    Args:
        caps: What the transport answers to ``t=caps``, or the exception it raises.

    Returns:
        The client.
    """
    transport = MagicMock()
    transport.get_json_with_header_key.side_effect = ApiError(provider="c411", http_status=403, message="refused")
    if isinstance(caps, Exception):
        transport.get.side_effect = caps
    else:
        transport.get.return_value = caps
    return C411Client(transport)


def test_a_scope_less_pass_clears_an_earlier_refused_search(store: ConcreteAcquireStore) -> None:
    """The pass asks ``t=caps`` for a key without the scope: its answer ends the run of refusals."""
    TrackerHealth(store.tracker_health, lambda: _NOW, event_bus=EventBus()).record_failure("c411", "auth")

    report, _ = _poll({"c411": _c411_scope_less({"caps": {}})}, store, now=_NOW + 3600)
    TrackerHealth(store.tracker_health, lambda: _NOW + 4200, event_bus=EventBus()).record_failure("c411", "auth")

    row = store.tracker_health.get("c411")
    assert row is not None
    assert row.disabled_reason is None
    assert report == StatsPollReport(observed=0, unknown=0, failed=1)
    assert store.tracker_observations.latest("c411") is None


@pytest.mark.parametrize(
    ("caps", "kind"),
    [
        (ApiError(provider="c411", http_status=401, message="bad key"), "auth"),
        (ApiError(provider="c411", http_status=502, message="boom"), "timeout"),
        (ValueError("not XML"), "api"),
    ],
    ids=["refused", "down", "unreadable"],
)
def test_a_scope_less_pass_records_what_caps_answered(store: ConcreteAcquireStore, caps: Exception, kind: str) -> None:
    """The health record is that of the ``t=caps`` call, a refusal there counting as one."""
    report, _ = _poll({"c411": _c411_scope_less(caps)}, store)

    row = store.tracker_health.get("c411")
    assert row is not None
    assert row.failure_kind == kind
    assert report.failed == 1


def test_a_scope_less_key_is_recorded_as_the_account_reads_refusal(store: ConcreteAcquireStore) -> None:
    """Row 535: the 403 « the key lacks the profile scope » is kept, though ``t=caps`` then answers fine.

    Only ``t=caps``'s outcome reached the health, so c411's card said « Ratio inconnu » with no reason.
    """
    _poll({"c411": _c411_scope_less({"caps": {}})}, store)

    row = store.tracker_health.get("c411")
    assert row is not None
    assert row.stats_refusal == "scope"
    assert row.reachable is True


@pytest.mark.parametrize(
    ("error", "kind"),
    [
        (TrackerAuthError(provider="v3x", http_status=401, message="no"), "auth"),
        (CircuitOpenError("v3x", 30.0), "circuit"),
        (ApiError(provider="v3x", http_status=503, message="down"), "timeout"),
        (ApiError(provider="v3x", http_status=0, message="drift"), "api"),
    ],
)
def test_a_failed_account_read_is_recorded_with_its_kind(
    store: ConcreteAcquireStore, error: BaseException, kind: str
) -> None:
    """Whatever refused the read, the health row says it, for the card's reason."""
    _poll({"v3x": _Claiming(error)}, store)

    row = store.tracker_health.get("v3x")
    assert row is not None
    assert row.stats_refusal == kind


def test_a_read_that_gives_figures_clears_the_refusal(store: ConcreteAcquireStore) -> None:
    """The key was re-issued: the next pass reads the account and the refusal is gone."""
    _poll({"c411": _c411_scope_less({"caps": {}})}, store)

    _poll({"c411": _Claiming(_stats("c411"))}, store, now=_NOW + 3600)

    row = store.tracker_health.get("c411")
    assert row is not None
    assert row.stats_refusal is None


def test_the_days_are_kept_before_their_readings_are_pruned(store: ConcreteAcquireStore) -> None:
    """A tracker nobody reads any more too: its readings leave with the others', its days stay."""
    old = _NOW - OBSERVATION_RETENTION_SECONDS - 86_400
    for hour in range(3):
        store.tracker_observations.append(TrackerObservation("digitalcore", old + 3600 * hour, 100 * hour, 10 * hour))

    _poll({"v3x": _Claiming(_stats())}, store)

    assert store.tracker_observations.latest("digitalcore") is None
    kept = store.tracker_observations.days("digitalcore", "1970-01-01")
    assert sum(day.uploaded_delta or 0 for day in kept) == 200
    assert sum(day.downloaded_delta or 0 for day in kept) == 20
    assert [day.tracker for day in store.tracker_observations.days("v3x", "1970-01-01")] == ["v3x"]


def test_a_fold_that_fails_prunes_nothing(store: ConcreteAcquireStore, monkeypatch: pytest.MonkeyPatch) -> None:
    """The next pass folds what this one could not, and the pass itself goes on."""

    def fail(*args: object) -> None:
        raise RuntimeError("no fold")

    old = _NOW - OBSERVATION_RETENTION_SECONDS - 86_400
    store.tracker_observations.append(TrackerObservation("digitalcore", old, 1, 1))
    monkeypatch.setattr("personalscraper.app.trackers.stats_poll.fresh_days", fail)

    report, _ = _poll({"v3x": _Claiming(_stats())}, store)

    assert report.observed == 1
    assert store.tracker_observations.latest("digitalcore") is not None
