"""v1's two provider searches count their failures on the process's circuits (row 356)."""

from __future__ import annotations

import pytest
import requests

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.composition import ONE_ATTEMPT, build_app_services, build_provider_registry
from personalscraper.app.decisions.search import ProviderSearchError
from personalscraper.app.errors import AppUnavailable
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.circuit import CircuitState
from personalscraper.core.event_bus import EventBus


def test_two_failing_searches_count_on_one_circuit(test_config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """An acquisition search then a decision search against a dead TMDB open the process's TMDB circuit.

    The circuit opens at two failures here: it stays closed if either search asks a registry of its own.

    Args:
        test_config: The synthetic configuration.
        monkeypatch: The test's patcher.
    """

    def dead(*_args: object, **_kwargs: object) -> object:
        raise requests.ConnectionError("tmdb down")

    monkeypatch.setattr(requests.Session, "request", dead)
    config = test_config.model_copy(
        update={"thresholds": test_config.thresholds.model_copy(update={"circuit_breaker_threshold": 2})}
    )
    settings = Settings(_env_file=None, tmdb_api_key="key", tvdb_api_key="key")  # type: ignore[call-arg]
    event_bus = EventBus()
    registry = build_provider_registry(config, settings, event_bus=event_bus, retry=ONE_ATTEMPT)
    services = build_app_services(config, settings, event_bus=event_bus, providers=registry)
    actor = Actor.system(InstanceCeiling(forbidden=frozenset(), read_only=False), account_id="o", name="Owner")
    try:
        with pytest.raises(AppUnavailable):
            services.acquisition.search.search(actor, "row 356", "movie")
        with pytest.raises(ProviderSearchError):
            services.tunnels.decisions._search("movie", "row 356", None)

        assert registry.status()["tmdb"].circuit_state is CircuitState.OPEN
    finally:
        services.close()
        registry.close()
