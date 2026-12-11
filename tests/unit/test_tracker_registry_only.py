"""``TrackerRegistry.search_candidates`` restricted to named trackers through ``only`` (K6 P3).

With ``only``, no other client is called and ``queried_names`` holds none other. Without it, every tracker of
the priority is called, in the priority's order, as before the argument existed.
"""

from __future__ import annotations

from collections.abc import Callable

from personalscraper.api._contracts import MediaType
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._ranking import RankingConfig
from personalscraper.api.tracker._registry import TrackerRegistry
from personalscraper.core.units import ByteSize

_PRIORITY = ["c411", "draupnirr", "v3x", "digitalcore"]


class _Tracker:
    """A tracker that notes its search in a journal shared with the others and returns one result."""

    def __init__(self, name: str, calls: list[str]) -> None:
        """Keep the tracker's name and the shared journal.

        Args:
            name: The tracker's name.
            calls: The journal each search appends the name to.
        """
        self._name = name
        self._calls = calls

    def search(self, query: str, media_type: str = "movie", year: int | None = None) -> list[TrackerResult]:
        """Note the call and answer one result.

        Args:
            query: The searched title.
            media_type: Ignored.
            year: Ignored.

        Returns:
            One result named after this tracker.
        """
        self._calls.append(self._name)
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


def _registry(
    calls: list[str],
    outcomes: list[tuple[str, str | None]] | None = None,
    health: Callable[[str], bool] | None = None,
) -> TrackerRegistry:
    """Build a registry of four trackers writing their searches to *calls*.

    Args:
        calls: The journal of searched tracker names, in call order.
        outcomes: Collects the outcome callback's calls; ``None`` for no callback.
        health: The registry's failure hold-off; ``None`` holds nothing off.

    Returns:
        The registry.
    """
    return TrackerRegistry(
        trackers={name: _Tracker(name, calls) for name in _PRIORITY},  # type: ignore[misc]
        priority=_PRIORITY,
        ranking=RankingConfig(),
        on_outcome=(lambda tracker, kind: outcomes.append((tracker, kind))) if outcomes is not None else None,
        health=health,
    )


def test_only_the_named_tracker_is_called() -> None:
    """One name in ``only``: one call, one queried name, one outcome reported."""
    calls: list[str] = []
    outcomes: list[tuple[str, str | None]] = []

    outcome = _registry(calls, outcomes).search_candidates("Inception", MediaType.MOVIE, only={"v3x"})

    assert calls == ["v3x"]
    assert outcome.queried_names == ["v3x"]
    assert outcome.trackers_queried == 1
    assert [result.provider for result in outcome.results] == ["v3x"]
    assert outcomes == [("v3x", None)]


def test_without_only_every_tracker_is_called_in_priority_order() -> None:
    """No ``only``: the four calls of the priority, in its order."""
    calls: list[str] = []

    outcome = _registry(calls).search_candidates("Inception", MediaType.MOVIE)

    assert calls == _PRIORITY
    assert outcome.queried_names == _PRIORITY


def test_the_priority_orders_the_named_trackers() -> None:
    """``only`` restricts the priority's walk and does not reorder it."""
    calls: list[str] = []

    outcome = _registry(calls).search_candidates("Inception", only=["digitalcore", "draupnirr"])

    assert calls == ["draupnirr", "digitalcore"]
    assert outcome.queried_names == ["draupnirr", "digitalcore"]


def test_an_empty_only_calls_nobody() -> None:
    """An empty collection names no tracker: it is not read as « no restriction »."""
    calls: list[str] = []

    outcome = _registry(calls).search_candidates("Inception", only=set())

    assert calls == []
    assert outcome.trackers_queried == 0
    assert outcome.queried_names == []


def test_naming_a_tracker_does_not_lift_its_hold_off() -> None:
    """A tracker the engine holds off for a failure stays uncalled even when ``only`` names it."""
    calls: list[str] = []

    outcome = _registry(calls, health=lambda name: name == "v3x").search_candidates("Inception", only={"v3x"})

    assert calls == []
    assert outcome.queried_names == []
