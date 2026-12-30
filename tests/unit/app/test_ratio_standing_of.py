"""``ratio_standing_of``: the preview's standing resolver, reading its newest reading on every call.

The grab fills ``TrackerResult.tracker_ratio_state`` from ``RatioStanding``; the preview must read the
same derivation, never off a ranked result.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.acquire.domain import TrackerObservation
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.app.composition import ratio_standing_of
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import TrackerEconomyConfig

_ECONOMY = TrackerEconomyConfig(target_ratio=2.0, account_min_ratio=1.0, min_seed_time="72h")


@pytest.fixture
def opened(tmp_path: Path) -> Iterator[list[ConcreteAcquireStore]]:
    """Collect the stores the resolver opens, and close any left at teardown.

    Args:
        tmp_path: Pytest temp directory.

    Yields:
        The list the opener appends to.
    """
    stores: list[ConcreteAcquireStore] = []
    yield stores
    for store in stores:
        store.close()


def _opener(tmp_path: Path, opened: list[ConcreteAcquireStore]):  # noqa: ANN202 — a test helper returning a lambda
    """Build an opener over the temp ``acquire.db`` that records each store it hands out.

    Args:
        tmp_path: Pytest temp directory.
        opened: Where each opened store is noted.

    Returns:
        The opener.
    """

    def open_store() -> ConcreteAcquireStore:
        store = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
        opened.append(store)
        return store

    return open_store


def test_a_tracker_without_an_economy_has_no_standing_and_opens_nothing(
    tmp_path: Path, opened: list[ConcreteAcquireStore]
) -> None:
    """No policy, no standing: a ratio alone says nothing without a floor, so the store is not touched."""
    standing_of = ratio_standing_of(_opener(tmp_path, opened), {})

    assert standing_of("c411") is None
    assert opened == []


def test_a_tracker_with_an_economy_and_no_recorded_ratio_has_no_standing(
    tmp_path: Path, opened: list[ConcreteAcquireStore]
) -> None:
    """Before its account's first reading a tracker's standing is ``None``."""
    assert ratio_standing_of(_opener(tmp_path, opened), {"draupnirr": _ECONOMY})("draupnirr") is None


def test_a_recorded_ratio_is_read_against_the_trackers_own_economy(
    tmp_path: Path, opened: list[ConcreteAcquireStore]
) -> None:
    """The standing follows the ratio as written, read afresh at each call."""
    standing_of = ratio_standing_of(_opener(tmp_path, opened), {"draupnirr": _ECONOMY})
    writer = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    opened.append(writer)

    writer.tracker_observations.append(TrackerObservation("draupnirr", 1, 0, 0, ratio=0.4))
    assert standing_of("draupnirr") == "under_floor"
    writer.tracker_observations.append(TrackerObservation("draupnirr", 2, 0, 0, ratio=1.5))
    assert standing_of("draupnirr") == "under_target"
    writer.tracker_observations.append(TrackerObservation("draupnirr", 3, 0, 0, ratio=3.0))
    assert standing_of("draupnirr") == "comfortable"
    writer.tracker_observations.append(TrackerObservation("draupnirr", 4, 0, 0, ratio_infinite=True))
    assert standing_of("draupnirr") is None  # the last finite one is no longer the account's
