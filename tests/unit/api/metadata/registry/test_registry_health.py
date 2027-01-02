"""A provider that answers badly is tried after the others, and comes back (issues #188, #189).

The calls are real calls through :class:`HttpTransport`, over a doubled session: nothing is contacted, and the
health score is fed by the transport's own breaker.
"""

from __future__ import annotations

import json
import threading
from typing import Any
from unittest.mock import MagicMock

import pytest
import requests

from personalscraper.api._contracts import ApiError
from personalscraper.api.metadata._contracts import (
    ArtworkProvider,
    EpisodeFetcher,
    MovieDetailsProvider,
    RecommendationProvider,
    Searchable,
    TvDetailsProvider,
)
from personalscraper.api.transport._auth import NoAuth
from personalscraper.api.transport._http import HttpTransport
from personalscraper.api.transport._policy import CircuitPolicy, RateLimitPolicy, RetryPolicy, TransportPolicy
from personalscraper.conf.models.providers import ProvidersConfig
from personalscraper.core.event_bus import EventBus

#: A breaker that never opens here: what moves a provider is its score alone.
_NEVER_OPENS = 1000


class _Provider:
    """A provider double holding a real transport whose session is doubled."""

    def __init__(self, name: str, *, threshold: int = _NEVER_OPENS) -> None:
        """Build the transport and make the session answer 200."""
        self.provider_name = name
        self.transport = HttpTransport(
            TransportPolicy(
                provider_name=name,
                base_url="https://provider.invalid",
                auth=NoAuth(),
                retry=RetryPolicy(max_attempts=1),
                circuit=CircuitPolicy(failure_threshold=threshold, cooldown_seconds=300.0),
                rate_limit=RateLimitPolicy(),
            ),
            event_bus=EventBus(),
        )
        self.session = MagicMock()
        self.transport._session = self.session
        self.answers(200)

    @property
    def circuit(self) -> Any:
        """The transport's breaker, as the real clients expose it."""
        return self.transport._circuit

    def answers(self, status: int) -> None:
        """Make every later call answer this status."""
        response = requests.Response()
        response.status_code = status
        response._content = json.dumps({}).encode()
        self.session.request.side_effect = None
        self.session.request.return_value = response

    def silent(self) -> None:
        """Make every later call get no answer."""
        self.session.request.side_effect = requests.ConnectionError("no answer")

    def call(self, times: int = 1) -> None:
        """Make real calls, whatever comes of them."""
        for _ in range(times):
            try:
                self.transport.get("/thing")
            except (ApiError, requests.RequestException):
                pass

    def close(self) -> None:
        """Nothing to release."""


_CHAINS = (Searchable, MovieDetailsProvider, TvDetailsProvider, EpisodeFetcher)


def _registry(build_registry: Any, *providers: _Provider) -> Any:
    """Build a registry whose every section lists the providers in the order given."""
    order = {p.provider_name: rank for rank, p in enumerate(providers, start=1)}
    config = ProvidersConfig(
        Searchable=order,
        MovieDetailsProvider=order,
        TvDetailsProvider=order,
        EpisodeFetcher=order,
        ArtworkProvider=order,
        RecommendationProvider=order,
    )
    return build_registry(fakes={p.provider_name: p for p in providers}, providers_config=config)


def _names(providers: list[Any]) -> list[str]:
    """Name them, in order."""
    return [p.provider_name for p in providers]


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Hold the monotonic clock; a test moves it by changing the one element."""
    now = [1000.0]
    monkeypatch.setattr("time.monotonic", lambda: now[0])
    return now


def test_a_failing_provider_goes_after_the_others_and_comes_back(build_registry: Any, clock: list[float]) -> None:
    """Made to fail, it is tried last; answering again, it takes its place back.

    Design: docs/reference/architecture.md#health-and-order
    Contract: a provider answering badly is tried after the others and takes its place back.
    """
    first, second = _Provider("first"), _Provider("second")
    registry = _registry(build_registry, first, second)

    first.answers(503)
    first.call(4)
    assert _names(registry.chain(Searchable)) == ["second", "first"]
    assert _names(registry.providers_for(ArtworkProvider)) == ["second", "first"]
    assert _names(registry.providers_for(RecommendationProvider)) == ["second", "first"]

    first.answers(200)
    first.call(4)
    assert _names(registry.chain(Searchable)) == ["first", "second"]
    assert _names(registry.providers_for(ArtworkProvider)) == ["first", "second"]


def test_failures_in_between_answers_count(build_registry: Any) -> None:
    """The breaker counts failures in a row and never sees a provider that fails most of the time; the score does."""
    first, second = _Provider("first", threshold=5), _Provider("second")
    registry = _registry(build_registry, first, second)

    for _ in range(3):
        first.silent()
        first.call(3)
        first.answers(200)
        first.call(1)

    assert _names(registry.chain(Searchable)) == ["second", "first"]


def test_a_demoted_provider_gets_its_place_back_when_its_failures_are_old(
    build_registry: Any, clock: list[float]
) -> None:
    """The others answer, so it may never be asked again: its failures age out and it is tried in its place."""
    first, second = _Provider("first"), _Provider("second")
    registry = _registry(build_registry, first, second)
    first.answers(500)
    first.call(4)
    assert _names(registry.chain(Searchable)) == ["second", "first"]

    clock[0] += 301.0

    assert _names(registry.chain(Searchable)) == ["first", "second"]


@pytest.mark.parametrize("status", [404, 400, 429])
def test_an_answer_that_is_no_outage_demotes_nobody(build_registry: Any, status: int) -> None:
    """« Not found » is an answer, and a rate limit says nothing of the provider's health."""
    first, second = _Provider("first"), _Provider("second")
    registry = _registry(build_registry, first, second)
    first.answers(status)
    first.call(8)

    assert _names(registry.chain(Searchable)) == ["first", "second"]


@pytest.mark.parametrize("status", [401, 403, 500])
def test_a_refused_key_and_a_server_error_are_bad_answers(build_registry: Any, status: int) -> None:
    """A provider that cannot serve goes after those that can."""
    first, second = _Provider("first"), _Provider("second")
    registry = _registry(build_registry, first, second)
    first.answers(status)
    first.call(4)

    assert _names(registry.chain(Searchable)) == ["second", "first"]


def test_a_few_failures_are_not_enough(build_registry: Any) -> None:
    """Three calls say too little to move anyone."""
    first, second = _Provider("first"), _Provider("second")
    registry = _registry(build_registry, first, second)
    first.answers(500)
    first.call(3)

    assert _names(registry.chain(Searchable)) == ["first", "second"]


@pytest.mark.parametrize(
    ("capability", "lead"),
    [(MovieDetailsProvider, "tmdb"), (TvDetailsProvider, "tvdb"), (EpisodeFetcher, "tvdb")],
)
def test_the_provider_that_names_a_medium_keeps_its_place(build_registry: Any, capability: type, lead: str) -> None:
    """TVDB first for shows, TMDB first for films, however badly they answer: no other id is written in theirs.

    Design: docs/reference/architecture.md#health-and-order
    Contract: the provider that names a medium of a chain is never moved behind another for its health.
    """
    named, other = _Provider(lead), _Provider("other")
    registry = _registry(build_registry, named, other)
    named.silent()
    named.call(8)

    assert _names(registry.chain(capability)) == [lead, "other"]
    assert _names(registry.chain(Searchable)) == ["other", lead]


def test_status_says_the_score(build_registry: Any) -> None:
    """The registry status carries the score, ``None`` before any call."""
    first, second = _Provider("first"), _Provider("second")
    registry = _registry(build_registry, first, second)
    first.answers(500)
    first.call(3)
    first.answers(200)
    first.call(1)

    status = registry.status()
    assert status["first"].health_score == 0.25
    assert status["second"].health_score is None


def test_reorder_swaps_a_whole_order(build_registry: Any) -> None:
    """The configured order of one capability is replaced, the others untouched."""
    first, second = _Provider("first"), _Provider("second")
    registry = _registry(build_registry, first, second)

    registry.reorder(Searchable, ["second", "first"])

    assert _names(registry.chain(Searchable)) == ["second", "first"]
    assert _names(registry.chain(TvDetailsProvider)) == ["first", "second"]


@pytest.mark.parametrize("names", [["first"], ["first", "first"], ["first", "second", "third"], []])
def test_reorder_refuses_what_is_no_reordering(build_registry: Any, names: list[str]) -> None:
    """A swap never loses, doubles or adds a provider."""
    registry = _registry(build_registry, _Provider("first"), _Provider("second"))

    with pytest.raises(ValueError):
        registry.reorder(Searchable, names)

    assert _names(registry.chain(Searchable)) == ["first", "second"]


def test_a_reader_never_sees_half_a_swap(build_registry: Any) -> None:
    """Chains read while the order is swapped are always one whole order or the other."""
    providers = [_Provider(f"p{i}") for i in range(6)]
    registry = _registry(build_registry, *providers)
    forward = [p.provider_name for p in providers]
    backward = forward[::-1]
    stop = threading.Event()
    seen: set[tuple[str, ...]] = set()

    def _read() -> None:
        """Read the chain until told to stop."""
        while not stop.is_set():
            seen.add(tuple(_names(registry.chain(Searchable))))

    reader = threading.Thread(target=_read)
    reader.start()
    try:
        for turn in range(2000):
            registry.reorder(Searchable, backward if turn % 2 == 0 else forward)
    finally:
        stop.set()
        reader.join()

    assert seen <= {tuple(forward), tuple(backward)}
