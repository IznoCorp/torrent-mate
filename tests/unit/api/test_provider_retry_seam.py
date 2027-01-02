"""A request's provider calls are bounded: the retry override seam and its single attempt.

The pipeline's retry policy (``max_attempts=4`` with backoff over a 10 s / 15 s timeout) made a host
that accepted the connection and never answered cost minutes per lookup inside a request. The bound
is a construction seam, ``retry`` threaded through the provider registry's factory, never a mutation
of a client's frozen transport policy (on TVDB, merely reading ``_transport`` fires the login). v1's
``web`` process builds its context with ``provider_retry=ONE_ATTEMPT``.

No real sleeps: the bound is asserted on the attempt count the transport is configured for, and on
the attempts a failing call actually makes.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest

from personalscraper.api.transport._policy import RetryPolicy
from personalscraper.app.composition import ONE_ATTEMPT, build_provider_registry
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus


class TestPolicyOverrideSeam:
    """The override reaches both metadata clients through construction."""

    def test_tmdb_policy_takes_the_retry_override(self) -> None:
        """``TMDBClient.policy(retry=…)`` wins over the provider default."""
        from personalscraper.api.metadata.tmdb import TMDBClient

        policy = TMDBClient.policy("k", retry=RetryPolicy(max_attempts=1))

        assert policy.retry.max_attempts == 1
        assert policy.timeout_seconds == 10.0, "the existing timeout must NOT change"

    def test_tmdb_policy_default_is_untouched(self) -> None:
        """Every pipeline path (no override) keeps the retrying policy."""
        from personalscraper.api.metadata.tmdb import TMDBClient

        assert TMDBClient.policy("k").retry.max_attempts == 4

    def test_tvdb_policy_takes_the_retry_override(self) -> None:
        """``TVDBClient.policy(retry=…)`` wins, timeout preserved."""
        from personalscraper.api.metadata.tvdb import TVDBClient

        policy = TVDBClient.policy("jwt", retry=RetryPolicy(max_attempts=1))

        assert policy.retry.max_attempts == 1
        assert policy.timeout_seconds == 15.0

    def test_tvdb_client_stores_the_override_without_logging_in(self) -> None:
        """The client keeps the policy for its LAZY transport — no bootstrap fired.

        Reading ``_transport`` would trigger the ``POST /login``; the constructor
        must therefore store the retry rather than build anything.
        """
        from personalscraper.api.metadata.tvdb import TVDBClient

        client = TVDBClient("key", retry=RetryPolicy(max_attempts=1), event_bus=MagicMock())

        assert client._retry_policy.max_attempts == 1
        assert client._TVDBClient__transport is None  # type: ignore[attr-defined]

    def test_registry_forwards_the_override_to_the_built_client(self) -> None:
        """End of the seam: a registry built with ``retry`` yields bounded clients."""
        captured: dict[str, Any] = {}

        def _fake_build_providers(
            names: list[str],
            settings: object,
            cb_policy: object,
            event_bus: object,
            retry: object = None,
            *,
            language: str = "fr-FR",
            backends: dict[str, object] | None = None,
        ) -> dict[str, object]:
            captured["retry"] = retry
            return {}

        from personalscraper.api.metadata.registry import _factory

        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(_factory, "build_providers", _fake_build_providers)
            from personalscraper.api.metadata.registry import ProviderRegistry

            providers_config = MagicMock()
            providers_config.model_dump.return_value = {}
            try:
                ProviderRegistry(
                    settings=MagicMock(),
                    event_bus=MagicMock(),
                    cb_policy=MagicMock(),
                    providers_config=providers_config,
                    language="fr-FR",
                    retry=RetryPolicy(max_attempts=1),
                )
            except Exception:  # noqa: BLE001 — validation of a mock config may reject; the capture is what matters
                pass

        assert captured["retry"] is not None
        assert captured["retry"].max_attempts == 1


@pytest.mark.parametrize(("configured", "served"), [(300, 60.0), (20, 20.0)])
def test_a_provider_back_is_asked_again_within_a_minute_by_a_request(
    test_config: Config, configured: int, served: float
) -> None:
    """Five minutes of the pipeline's wait kept every sheet on « not answering » after the provider was back."""
    thresholds = test_config.thresholds.model_copy(update={"circuit_breaker_cooldown": configured})
    config = test_config.model_copy(update={"thresholds": thresholds})
    settings = Settings(_env_file=None, tmdb_api_key="key", tvdb_api_key="key")  # type: ignore[call-arg]

    def waits(retry: RetryPolicy | None) -> float:
        """How long the TMDB circuit of a registry stays open."""
        registry = build_provider_registry(config, settings, event_bus=EventBus(), retry=retry)
        try:
            return registry.get("tmdb").circuit.cooldown_seconds
        finally:
            registry.close()

    assert waits(ONE_ATTEMPT) == served
    assert waits(None) == configured


class TestRequestScopeIsBounded:
    """A request's providers make one attempt: :data:`ONE_ATTEMPT`, which v1's ``web`` builds its context with."""

    def test_request_retry_is_a_single_attempt(self) -> None:
        """One attempt: the worst case is the sum of the two timeouts, not 4× each."""
        assert ONE_ATTEMPT.max_attempts == 1

    def test_slow_provider_is_called_once_not_four_times(self) -> None:
        """A dead provider costs ONE attempt per client — the bound, in attempts.

        Uses the real ``HttpTransport`` retry loop against a session that always
        raises a timeout, so the assertion is on the machinery that used to burn
        the minutes, with no real sleeping.
        """
        import requests

        from personalscraper.api._contracts import ApiError
        from personalscraper.api.transport._auth import NoAuth
        from personalscraper.api.transport._http import HttpTransport
        from personalscraper.api.transport._policy import TransportPolicy

        attempts = {"n": 0}

        def _always_timeout(*_args: object, **_kwargs: object) -> object:
            attempts["n"] += 1
            raise requests.Timeout("connected, never answered")

        policy = TransportPolicy(
            provider_name="fake",
            base_url="https://fake.example",
            auth=NoAuth(),
            timeout_seconds=1.0,
            retry=ONE_ATTEMPT,
        )
        transport = HttpTransport(policy, event_bus=MagicMock())
        transport._session.request = _always_timeout  # type: ignore[method-assign]

        with pytest.raises((ApiError, requests.RequestException)):
            transport.get("/anything")

        assert attempts["n"] == 1, f"bounded to one attempt; made {attempts['n']}"

    def test_default_policy_would_have_retried(self) -> None:
        """Control: the SAME transport with the pipeline default makes 4 attempts.

        This is what the request path used to pay, per provider, with backoff.
        """
        import requests

        from personalscraper.api._contracts import ApiError
        from personalscraper.api.transport._auth import NoAuth
        from personalscraper.api.transport._http import HttpTransport
        from personalscraper.api.transport._policy import TransportPolicy

        attempts = {"n": 0}

        def _always_timeout(*_args: object, **_kwargs: object) -> object:
            attempts["n"] += 1
            raise requests.Timeout("connected, never answered")

        policy = TransportPolicy(
            provider_name="fake",
            base_url="https://fake.example",
            auth=NoAuth(),
            timeout_seconds=1.0,
            retry=RetryPolicy(max_attempts=4, initial_wait=0.0, max_wait=0.0),
        )
        transport = HttpTransport(policy, event_bus=MagicMock())
        transport._session.request = _always_timeout  # type: ignore[method-assign]

        with pytest.raises((ApiError, requests.RequestException)):
            transport.get("/anything")

        assert attempts["n"] == 4
