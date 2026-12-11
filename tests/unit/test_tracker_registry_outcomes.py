"""The tracker registry reports each tracker's per-search outcome through its callback seam (K5 P11).

``on_outcome=None`` is today's behaviour; given, the callback hears ``(tracker, None)`` for an answered
search and ``(tracker, kind)`` for a failed one, ``kind`` being what ``TrackerHealth.record_failure`` takes.
"""

from __future__ import annotations

import xml.parsers.expat

import pytest
import requests

from personalscraper.api._contracts import ApiError, CircuitOpenError
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._errors import TrackerAuthError
from personalscraper.api.tracker._ranking import RankingConfig
from personalscraper.api.tracker._registry import TrackerRegistry, failure_kind
from personalscraper.core.units import ByteSize


class _Tracker:
    """A tracker whose search returns one result, or raises the exception it was given."""

    def __init__(self, name: str, exc: BaseException | None = None) -> None:
        self._name = name
        self._exc = exc

    def search(self, query: str, media_type: str = "movie", year: int | None = None) -> list[TrackerResult]:
        if self._exc is not None:
            raise self._exc
        return [
            TrackerResult(
                provider=self._name,
                tracker_id=f"{self._name}-1",
                title=query,
                size=ByteSize(bytes=1_000_000_000),
                seeders=10,
                leechers=1,
            )
        ]


def _registry(trackers: dict[str, _Tracker], outcomes: list[tuple[str, str | None]] | None) -> TrackerRegistry:
    """Build a registry over *trackers*; *outcomes* collects the callback's calls, ``None`` for no callback."""
    return TrackerRegistry(
        trackers=dict(trackers),  # type: ignore[arg-type]
        priority=list(trackers),
        ranking=RankingConfig(),
        on_outcome=(lambda tracker, kind: outcomes.append((tracker, kind))) if outcomes is not None else None,
    )


def test_an_answered_search_is_reported_ok_per_tracker() -> None:
    """Every tracker queried and answered is reported with ``None``."""
    outcomes: list[tuple[str, str | None]] = []
    registry = _registry({"c411": _Tracker("c411"), "draupnirr": _Tracker("draupnirr")}, outcomes)

    registry.search_candidates("Inception")

    assert outcomes == [("c411", None), ("draupnirr", None)]


@pytest.mark.parametrize(
    ("exc", "kind"),
    [
        (TrackerAuthError(provider="c411", http_status=401, message="bad key"), "auth"),
        (CircuitOpenError("c411", 30.0), "circuit"),
        (ApiError(provider="c411", http_status=503, message="down"), "timeout"),
        (requests.ConnectionError("refused"), "timeout"),
        (ApiError(provider="c411", http_status=429, message="slow down"), "api"),
        (ValueError("not json"), "api"),
        (xml.parsers.expat.ExpatError("bad xml"), "api"),
    ],
)
def test_a_failed_search_is_reported_with_its_kind(exc: Exception, kind: str) -> None:
    """The kind tells a refusal and an outage from a tracker that answered badly; the search outcome is unchanged."""
    outcomes: list[tuple[str, str | None]] = []
    registry = _registry({"c411": _Tracker("c411", exc), "draupnirr": _Tracker("draupnirr")}, outcomes)

    outcome = registry.search_candidates("Inception")

    assert outcomes == [("c411", kind), ("draupnirr", None)]
    assert outcome.errored_names == ["c411"]
    assert len(outcome.results) == 1


def test_a_callback_that_raises_never_breaks_the_search() -> None:
    """Recording health is a side effect: a fault there is logged, the search goes on."""

    def boom(tracker: str, kind: str | None) -> None:
        raise RuntimeError("store is down")

    registry = TrackerRegistry(
        trackers={"c411": _Tracker("c411")},  # type: ignore[arg-type]
        priority=["c411"],
        ranking=RankingConfig(),
        on_outcome=boom,
    )

    outcome = registry.search_candidates("Inception")

    assert len(outcome.results) == 1


def test_without_a_callback_the_search_is_today_s() -> None:
    """``on_outcome=None``: same outcome as before the seam existed."""
    registry = _registry(
        {"c411": _Tracker("c411", TrackerAuthError(provider="c411", http_status=401, message="x"))}, None
    )

    outcome = registry.search_candidates("Inception")

    assert outcome.errors == {"c411": "auth"}


def test_failure_kind_names_what_health_records() -> None:
    """``failure_kind`` is the one place that maps an exception to the kind (the probe uses it too)."""
    assert failure_kind(TrackerAuthError(provider="c411", http_status=403, message="")) == "auth"
    assert failure_kind(CircuitOpenError("c411", 1.0)) == "circuit"
    assert failure_kind(ApiError(provider="c411", http_status=500)) == "timeout"
    assert failure_kind(requests.Timeout("slow")) == "timeout"
    assert failure_kind(ApiError(provider="c411", http_status=404)) == "api"
    assert failure_kind(TypeError("shape")) == "api"
