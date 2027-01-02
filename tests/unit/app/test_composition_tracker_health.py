"""``build_app_context`` wires ``TrackerHealth`` into the tracker registry it builds (K5 P11b).

``TrackerHealth`` and the factory's ``health=`` / ``on_outcome=`` hooks exist since P11; these tests pin the
composition that passes them, so a tracker switched off for a failure is skipped in production and every
search's outcome is recorded. Each test fails when the wiring is removed from ``build_app_context``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.acquire.events import TrackerAuthFailed
from personalscraper.acquire.store import ConcreteAcquireStore
from personalscraper.api.tracker._errors import TrackerConfigError
from personalscraper.api.tracker._ranking import RankingConfig
from personalscraper.app.composition import attach_tracker_health, build_app_context
from personalscraper.conf.models.api_config import TrackerConfig, TrackerProviderConfig
from personalscraper.core._contracts import ApiError
from personalscraper.core.circuit import CircuitBreakerOpened

_NOW = 1_800_000_000


class _Tracker:
    """A tracker client stub: every search raises ``fail`` when it is set, else answers empty."""

    fail: Exception | None = None

    @classmethod
    def from_env(cls, *, env: Any, event_bus: Any, required: Any, provider_cfg: Any, retry: Any = None) -> _Tracker:
        """Build the stub through the uniform ``from_env`` contract.

        Returns:
            A stub client.
        """
        return cls()

    def search(self, query: str, media_type: Any = None, year: int | None = None) -> list[Any]:
        """Answer an empty result list, or raise the configured failure.

        Returns:
            An empty list.

        Raises:
            Exception: ``fail`` when set.
        """
        if self.fail is not None:
            raise self.fail
        return []


_STUB_CLASSES = {
    "draupnirr": "tests.unit.app.test_composition_tracker_health:_Tracker",
    "c411": "tests.unit.app.test_composition_tracker_health:_Tracker",
}


def _config(tmp_path: Path) -> MagicMock:
    """Build a config with two enabled trackers and a real ``acquire.db`` path.

    Args:
        tmp_path: The test's directory.

    Returns:
        The config.
    """
    cfg = MagicMock()
    cfg.thresholds.circuit_breaker_threshold = 5
    cfg.thresholds.circuit_breaker_cooldown = 300.0
    cfg.torrent.active = ""
    cfg.acquire.db_path = tmp_path / "acquire.db"
    cfg.tracker = TrackerConfig(
        providers={"draupnirr": TrackerProviderConfig(enabled=True), "c411": TrackerProviderConfig(enabled=True)},
        priority=["draupnirr", "c411"],
    )
    cfg.ranking = RankingConfig()
    return cfg


def _switch_off(tmp_path: Path, tracker: str) -> None:
    """Record, in ``acquire.db``, a switch-off of the tracker for a failure.

    Args:
        tmp_path: The directory holding ``acquire.db``.
        tracker: The tracker to switch off.
    """
    store = ConcreteAcquireStore(tmp_path / "acquire.db")
    try:
        store.tracker_health.disable(tracker, "unreachable", "unanswered for an hour", _NOW)
    finally:
        store.close()


def _build(config: MagicMock) -> Any:
    """Build the application context over stub tracker clients, the metadata registry mocked.

    Args:
        config: The config from :func:`_config`.

    Returns:
        The :class:`~personalscraper.core.app_context.AppContext`.
    """
    with (
        patch("personalscraper.api.metadata.registry.ProviderRegistry", return_value=MagicMock()),
        patch("personalscraper.api.tracker._factory._TRACKER_CLASSES", _STUB_CLASSES),
        patch("personalscraper.api.transport._http.HttpTransport"),
        patch.dict("os.environ", {"DRAUPNIRR_API_KEY": "k", "C411_API_KEY": "k"}),
    ):
        return build_app_context(config, MagicMock())


def test_a_tracker_switched_off_for_a_failure_is_not_built(tmp_path: Path) -> None:
    """The factory skips the tracker ``tracker_health`` holds disabled; the other one is built."""
    _switch_off(tmp_path, "c411")

    context = _build(_config(tmp_path))

    assert list(context.acquire.tracker_registry._trackers) == ["draupnirr"]
    context.acquire.close()


def test_a_tracker_switched_off_needs_no_credentials(tmp_path: Path) -> None:
    """A tracker off for a failure is skipped before its credentials are read: no boot error for it."""
    _switch_off(tmp_path, "c411")
    config = _config(tmp_path)

    with (
        patch("personalscraper.api.metadata.registry.ProviderRegistry", return_value=MagicMock()),
        patch("personalscraper.api.tracker._factory._TRACKER_CLASSES", _STUB_CLASSES),
        patch("personalscraper.api.transport._http.HttpTransport"),
        patch.dict("os.environ", {"DRAUPNIRR_API_KEY": "k"}, clear=True),
    ):
        context = build_app_context(config, MagicMock())

    assert list(context.acquire.tracker_registry._trackers) == ["draupnirr"]
    context.acquire.close()


def test_without_a_switch_off_every_enabled_tracker_is_built(tmp_path: Path) -> None:
    """Nothing recorded for a tracker: it is built as it always was."""
    context = _build(_config(tmp_path))

    assert sorted(context.acquire.tracker_registry._trackers) == ["c411", "draupnirr"]
    context.acquire.close()


def test_a_search_outcome_is_recorded_in_tracker_health(tmp_path: Path) -> None:
    """The registry's per-search outcome reaches ``tracker_health``: an answer and a failure."""
    context = _build(_config(tmp_path))
    registry = context.acquire.tracker_registry
    registry._trackers["draupnirr"].fail = ApiError(provider="draupnirr", http_status=503, message="boom")

    registry.search_candidates("query")

    health = context.acquire.store.tracker_health
    answered = health.get("c411")
    failed = health.get("draupnirr")
    assert answered is not None and answered.last_ok_at is not None
    assert failed is not None and failed.last_failure_at is not None and failed.failure_kind == "timeout"
    context.acquire.close()


def test_the_context_carries_the_health_the_processes_attach(tmp_path: Path) -> None:
    """``attach_tracker_health`` subscribes the context's health to its bus: a breaker opening is recorded."""
    config = _config(tmp_path)
    context = _build(config)
    attach_tracker_health(context.tracker_health, context.event_bus)

    context.event_bus.emit(
        CircuitBreakerOpened(
            breaker="c411",
            failure_count=5,
            last_error_class="ApiError",
            last_error_message="boom",
            cooldown_seconds=300.0,
        )
    )

    row = context.acquire.store.tracker_health.get("c411")
    assert row is not None and row.failure_kind == "circuit"
    context.acquire.close()


def test_an_unreadable_acquire_db_does_not_stop_the_boot(tmp_path: Path) -> None:
    """The health read is fail-open: a store that cannot open leaves every enabled tracker built."""
    config = _config(tmp_path)
    (tmp_path / "acquire.db").write_bytes(b"this is not a sqlite database" * 100)

    context = _build(config)

    assert sorted(context.acquire.tracker_registry._trackers) == ["c411", "draupnirr"]
    context.acquire.close()


def test_a_tracker_misconfigured_still_fails_loud(tmp_path: Path) -> None:
    """The wiring does not soften the boot validation: an enabled tracker with no key still raises."""
    config = _config(tmp_path)

    with (
        patch("personalscraper.api.metadata.registry.ProviderRegistry", return_value=MagicMock()),
        patch("personalscraper.api.tracker._factory._TRACKER_CLASSES", _STUB_CLASSES),
        patch("personalscraper.api.transport._http.HttpTransport"),
        patch.dict("os.environ", {}, clear=True),
        pytest.raises(TrackerConfigError),
    ):
        build_app_context(config, MagicMock())


def test_a_tracker_switched_off_after_the_boot_is_not_searched_and_its_lift_is(tmp_path: Path) -> None:
    """The registry the composition builds asks the health at every search: no restart sees a switch-off or a lift."""
    context = _build(_config(tmp_path))
    registry = context.acquire.tracker_registry
    store = context.acquire.store

    store.tracker_health.disable("c411", "unreachable", "unanswered for an hour", _NOW)
    assert registry.search_candidates("query").queried_names == ["draupnirr"]

    store.tracker_health.lift("c411", _NOW + 1)
    assert registry.search_candidates("query").queried_names == ["draupnirr", "c411"]
    context.acquire.close()


def test_the_health_and_the_context_share_one_store(tmp_path: Path) -> None:
    """The store the health was built over is the one ``context.acquire`` holds (one handle, one connection)."""
    context = _build(_config(tmp_path))

    context.acquire.store.tracker_health.disable("c411", "unreachable", "unanswered for an hour", _NOW)

    assert context.tracker_health.disabled("c411") is True
    assert context.tracker_health._store._store is context.acquire.store
    context.acquire.close()


def test_the_per_step_boundary_attaches_the_health_once_to_the_bus_of_its_context(tmp_path: Path) -> None:
    """A short-lived process (the supervised workers, ``search``, ``seed``, ``cross-seed``) hears of real calls.

    One refused download emitted on the boundary's bus is recorded once: attached, and not twice.
    """
    from personalscraper.cli_helpers import per_step_boundary

    config = _config(tmp_path)
    with (
        patch("personalscraper.api.metadata.registry.ProviderRegistry", return_value=MagicMock()),
        patch("personalscraper.api.tracker._factory._TRACKER_CLASSES", _STUB_CLASSES),
        patch("personalscraper.api.transport._http.HttpTransport"),
        patch.dict("os.environ", {"DRAUPNIRR_API_KEY": "k", "C411_API_KEY": "k"}),
        per_step_boundary(config, MagicMock()) as context,
    ):
        context.event_bus.emit(TrackerAuthFailed(tracker="c411", http_status=401, media_ref=MagicMock()))
        row = context.acquire.store.tracker_health.get("c411")

    assert row is not None and row.auth_failures == 1
