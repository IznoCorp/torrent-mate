"""``RatioAlert``: one alert per crossing under the tracker's threshold, re-armed at threshold + 0.05 (O-4 A)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.acquire.events import RatioAlertRaised, RatioMeasured
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.tracker._registry import TrackerRegistry
from personalscraper.app.trackers.alert import RatioAlert
from personalscraper.app.trackers.stats_poll import AccountStatsPoll
from personalscraper.conf.models._ranking import RankingConfig
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import TrackerConfig, TrackerEconomyConfig, TrackerProviderConfig
from personalscraper.core.event_bus import EventBus

_NOW = 2_000_000_000


def _economy(**extra: float | None) -> TrackerEconomyConfig:
    """Build an economy block with the given extra keys.

    Args:
        **extra: ``alert_threshold`` when the block gives one (``None`` is an explicit null).

    Returns:
        The block.
    """
    return TrackerEconomyConfig.model_validate({"target_ratio": 2.0, "min_ratio": 1.0, "min_seed_time": 3600, **extra})


class _Rig:
    """An alert over a real ``acquire.db``, with the events it raised.

    Attributes:
        store: The acquire store.
        bus: The bus the measurements come on and the alerts go out on.
        raised: Every ``RatioAlertRaised`` seen.
    """

    def __init__(self, tmp_path: Path, providers: dict[str, TrackerProviderConfig]) -> None:
        """Wire the alert.

        Args:
            tmp_path: Where ``acquire.db`` lives.
            providers: The configured trackers.
        """
        self.store: ConcreteAcquireStore = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
        self.bus = EventBus()
        self.raised: list[RatioAlertRaised] = []
        self.bus.subscribe(RatioAlertRaised, self.raised.append)
        config = TrackerConfig(providers=providers, priority=list(providers))
        RatioAlert(self.store.tracker_health, config, event_bus=self.bus, clock=lambda: _NOW).subscribe()

    def measure(self, ratio: float, tracker: str = "v3x") -> None:
        """Say the tracker published *ratio*.

        Args:
            ratio: The published ratio.
            tracker: The tracker's name.
        """
        self.bus.emit(RatioMeasured(tracker=tracker, observed_ratio=ratio, target_ratio=2.0))

    def alerted_at(self, tracker: str = "v3x") -> int | None:
        """Read the alert's mark.

        Args:
            tracker: The tracker's name.

        Returns:
            ``ratio_alerted_at``, ``None`` when not alerted.
        """
        row = self.store.tracker_health.get(tracker)
        return None if row is None else row.ratio_alerted_at


@pytest.fixture
def rig(tmp_path: Path) -> Iterator[_Rig]:
    """A ``v3x`` with no economy block: the default threshold 1.2.

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The rig.
    """
    built = _Rig(tmp_path, {"v3x": TrackerProviderConfig(enabled=True)})
    yield built
    built.store.close()


def test_a_crossing_under_the_threshold_raises_one_alert(rig: _Rig) -> None:
    """Under 1.2 and not alerted: one event carrying the ratio and the threshold, and the mark."""
    rig.measure(1.1)

    assert [(e.tracker, e.ratio, e.threshold) for e in rig.raised] == [("v3x", 1.1, 1.2)]
    assert rig.alerted_at() == _NOW


def test_a_second_observation_under_raises_nothing(rig: _Rig) -> None:
    """One push per crossing, never a repeat while under."""
    rig.measure(1.1)
    rig.measure(0.9)

    assert len(rig.raised) == 1


def test_a_ratio_at_the_threshold_raises_nothing(rig: _Rig) -> None:
    """The alert is strictly under the threshold."""
    rig.measure(1.2)

    assert rig.raised == []
    assert rig.alerted_at() is None


def test_a_recovery_short_of_the_margin_does_not_rearm(rig: _Rig) -> None:
    """Between the threshold and threshold + 0.05 the alert stays marked."""
    rig.measure(1.1)
    rig.measure(1.24)
    rig.measure(1.1)

    assert len(rig.raised) == 1
    assert rig.alerted_at() == _NOW


@pytest.mark.parametrize("recovered", [1.25, 3.0])
def test_a_recovery_to_threshold_plus_the_margin_rearms(rig: _Rig, recovered: float) -> None:
    """At or above threshold + 0.05 the next crossing alerts again."""
    rig.measure(1.1)
    rig.measure(recovered)
    assert rig.alerted_at() is None
    rig.measure(1.1)

    assert len(rig.raised) == 2


def test_a_configured_threshold_is_the_one_crossed(tmp_path: Path) -> None:
    """The tracker's own ``alert_threshold`` replaces the default."""
    built = _Rig(tmp_path, {"v3x": TrackerProviderConfig(enabled=True, economy=_economy(alert_threshold=0.8))})

    built.measure(1.0)
    built.measure(0.7)
    built.store.close()

    assert [(e.ratio, e.threshold) for e in built.raised] == [(0.7, 0.8)]


def test_an_explicit_null_threshold_never_alerts(tmp_path: Path) -> None:
    """``alert_threshold: null`` switches the alert off."""
    built = _Rig(tmp_path, {"v3x": TrackerProviderConfig(enabled=True, economy=_economy(alert_threshold=None))})

    built.measure(0.01)
    alerted_at = built.alerted_at()
    built.store.close()

    assert built.raised == []
    assert alerted_at is None


def test_a_tracker_that_publishes_no_account_never_alerts(rig: _Rig) -> None:
    """An UNKNOWN tracker: its client claims no statistics, so nothing is measured and nothing alerts."""

    class _SearchOnly:
        def search(self, query: str, media_type: object = None, year: int | None = None) -> list[object]:
            """Find nothing."""
            return []

    registry = TrackerRegistry(trackers={"v3x": _SearchOnly()}, priority=["v3x"], ranking=RankingConfig())

    AccountStatsPoll(registry, rig.store, rig.bus, lambda: float(_NOW)).run()

    assert rig.raised == []


def test_a_tracker_the_configuration_does_not_name_never_alerts(rig: _Rig) -> None:
    """There is no threshold to cross for a tracker that is not configured."""
    rig.measure(0.1, tracker="elsewhere")

    assert rig.raised == []
