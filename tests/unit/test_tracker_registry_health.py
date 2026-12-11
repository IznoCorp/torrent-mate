"""``TrackerRegistry`` skips a tracker the engine holds disabled for a failure, at search time (K5 P11b).

The factory skips such a tracker when it builds the registry; a long-lived process (``web``, ``supervise``,
``watch``) builds the registry once, so the registry asks the same ``health`` callable on every search: a
tracker switched off later is no longer queried, and one lifted later is queried again, with no restart.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

from personalscraper.api._contracts import MediaType
from personalscraper.api.tracker._ranking import RankingConfig
from personalscraper.api.tracker._registry import TrackerRegistry


def _registry(disabled: set[str] | None, **kwargs: Any) -> tuple[TrackerRegistry, dict[str, MagicMock]]:
    """Build a two-tracker registry whose health answers from *disabled* (``None``: no health at all).

    Args:
        disabled: The names the health holds off, mutated by a test to switch one off or lift it; ``None`` builds
            the registry with no ``health``.
        **kwargs: More registry arguments.

    Returns:
        The registry and its tracker stubs.
    """
    trackers = {name: MagicMock(**{"search.return_value": []}) for name in ("draupnirr", "c411")}
    health = None if disabled is None else (lambda name: name in disabled)
    registry = TrackerRegistry(
        trackers=trackers,  # type: ignore[arg-type]
        priority=["draupnirr", "c411"],
        ranking=RankingConfig(),
        health=health,
        **kwargs,
    )
    return registry, trackers


def test_search_candidates_skips_a_tracker_disabled_by_failure() -> None:
    """The disabled tracker is not queried, not counted as queried, and reports no outcome."""
    outcomes: list[tuple[str, str | None]] = []
    registry, trackers = _registry({"c411"}, on_outcome=lambda name, kind: outcomes.append((name, kind)))

    outcome = registry.search_candidates("query", MediaType.MOVIE)

    trackers["c411"].search.assert_not_called()
    trackers["draupnirr"].search.assert_called_once()
    assert outcome.queried_names == ["draupnirr"]
    assert outcome.trackers_queried == 1
    assert outcomes == [("draupnirr", None)]


def test_search_all_skips_a_tracker_disabled_by_failure() -> None:
    """``search_all`` leaves the disabled tracker alone too."""
    registry, trackers = _registry({"draupnirr"})

    registry.search_all("query", MediaType.MOVIE)

    trackers["draupnirr"].search.assert_not_called()
    trackers["c411"].search.assert_called_once()


def test_a_disable_after_the_build_is_seen_and_so_is_its_lift() -> None:
    """The health is asked per search: a tracker switched off later is skipped, lifted later is queried again."""
    disabled: set[str] = set()
    registry, trackers = _registry(disabled)

    registry.search_candidates("query", MediaType.MOVIE)
    disabled.add("c411")
    registry.search_candidates("query", MediaType.MOVIE)
    disabled.clear()
    registry.search_candidates("query", MediaType.MOVIE)

    assert trackers["draupnirr"].search.call_count == 3
    assert trackers["c411"].search.call_count == 2


def test_queryable_for_leaves_out_a_tracker_disabled_by_failure() -> None:
    """Cross-seed reads ``queryable_for``: it names only the trackers a search would query."""
    registry, _ = _registry({"c411"})

    assert registry.queryable_for("movie") == {"draupnirr"}


def test_without_health_every_tracker_is_queried() -> None:
    """``health=None`` is today's registry."""
    registry, trackers = _registry(None)

    outcome = registry.search_candidates("query", MediaType.MOVIE)

    assert outcome.queried_names == ["draupnirr", "c411"]
    assert registry.queryable_for("movie") == {"draupnirr", "c411"}
    trackers["c411"].search.assert_called_once()
