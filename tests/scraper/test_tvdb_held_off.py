"""A show scraped while TVDB is held off by its open circuit waits for it: it is never « unknown », nor a question.

The real registry and the real TVDB and TMDB clients, over a network that is stood in for: TVDB stays silent at its
sign-in, TMDB answers and does not hold the show.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests

from personalscraper.api.metadata.registry import ProviderRegistry
from personalscraper.api.metadata.registry._events import ProviderExhaustedEvent
from personalscraper.api.transport import CircuitPolicy, RetryPolicy
from personalscraper.conf.models.providers import ProvidersConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.naming_patterns import NamingPatterns
from personalscraper.reports.reasons import StepReasonCode
from personalscraper.scraper.orchestrator import Scraper
from personalscraper.scraper.tv_service_episodes import fetch_season_with_fallback, ordered_episode_providers
from tests._destruction_journal import RecordingJournal


class _Network:
    """Answers TMDB's requests with nothing found; stays silent for the hosts in :attr:`silent`.

    Attributes:
        silent: The hosts that do not answer.
        asked: The addresses asked, in order.
    """

    def __init__(self) -> None:
        """Start with TVDB silent."""
        self.silent = {"thetvdb"}
        self.asked: list[str] = []

    def request(self, _method: str, url: str, **_kw: object) -> requests.Response:
        """Answer one request.

        Args:
            _method: Its verb.
            url: Its address.
            **_kw: The rest.

        Returns:
            An empty page.

        Raises:
            requests.ReadTimeout: The host is silent.
        """
        self.asked.append(url)
        if any(host in url for host in self.silent):
            raise requests.ReadTimeout("silent")
        response = requests.Response()
        response.status_code = 200
        response.headers["content-type"] = "application/json"
        response._content = json.dumps({"page": 1, "results": [], "total_results": 0, "total_pages": 1}).encode()
        return response


@pytest.fixture
def network() -> Iterator[_Network]:
    """The network stood in for.

    Yields:
        It.
    """
    one = _Network()
    with patch.object(requests.Session, "request", lambda _session, method, url, **kw: one.request(method, url, **kw)):
        yield one


@pytest.fixture
def told() -> list[ProviderExhaustedEvent]:
    """The chains that ran out, which the journey reads to know what it waits for.

    Returns:
        The list, filled as the scrape goes.
    """
    return []


@pytest.fixture
def registry(network: _Network, told: list[ProviderExhaustedEvent]) -> ProviderRegistry:
    """The two real clients, a single try each.

    Args:
        network: The network.
        told: Where the chains that ran out are kept.

    Returns:
        The registry.
    """
    bus = EventBus()
    bus.subscribe(ProviderExhaustedEvent, told.append)
    chain = {"tvdb": 1, "tmdb": 2}
    settings = MagicMock(tmdb_api_key="a-key", tvdb_api_key="a-key")
    return ProviderRegistry(
        settings=settings,
        event_bus=bus,
        cb_policy=CircuitPolicy(),
        providers_config=ProvidersConfig(
            Searchable=chain, TvDetailsProvider=chain, EpisodeFetcher=chain, MovieDetailsProvider={"tmdb": 1}
        ),
        language="fr-FR",
        retry=RetryPolicy(max_attempts=1),
    )


def _scraped(registry: ProviderRegistry, staging: Path) -> tuple[StepReasonCode | None, str, str | None]:
    """Scrape one staged show.

    Args:
        registry: The registry.
        staging: Where the show is staged.

    Returns:
        The result's code, its action and the question it asks a person, if any.
    """
    folder = staging / "A Show Nobody Knows (2020)"
    (folder / "Saison 01").mkdir(parents=True, exist_ok=True)
    (folder / "Saison 01" / "S01E01.mkv").write_bytes(b"\x00")
    scraper = Scraper(
        MagicMock(), NamingPatterns(), event_bus=EventBus(), registry=registry, journal=RecordingJournal()
    )
    result = scraper.scrape_tvshow_folder(folder)
    return result.code, result.action, result.decision_trigger


def _hold_off(registry: ProviderRegistry, provider: str) -> None:
    """Ask a silent provider until its circuit opens.

    Args:
        registry: The registry.
        provider: Its name.
    """
    for _ in range(CircuitPolicy().failure_threshold):
        with pytest.raises(requests.ReadTimeout):
            registry.get(provider).get_tv("1")  # type: ignore[attr-defined]


def test_a_show_tmdb_does_not_hold_waits_for_a_tvdb_held_off(
    registry: ProviderRegistry, network: _Network, told: list[ProviderExhaustedEvent], tmp_path: Path
) -> None:
    """TVDB was not asked: nothing says the show is unknown, and nobody is asked for its identity."""
    _hold_off(registry, "tvdb")
    network.asked.clear()

    code, action, question = _scraped(registry, tmp_path)

    assert (code, action, question) == (StepReasonCode.SCRAPE_PROVIDERS_UNAVAILABLE, "error", None)
    assert not any("thetvdb" in url for url in network.asked)
    assert [(str(one.provider), one.reason) for one in told[-1].attempted] == [
        ("tvdb", "circuit_open"),
        ("tmdb", "empty_result"),
    ]


def test_a_show_waits_when_both_providers_are_held_off(
    registry: ProviderRegistry, network: _Network, told: list[ProviderExhaustedEvent], tmp_path: Path
) -> None:
    """Neither was asked: the chain says so, as for two that were asked and stayed silent."""
    network.silent.add("themoviedb")
    _hold_off(registry, "tvdb")
    _hold_off(registry, "tmdb")
    told.clear()

    code, action, question = _scraped(registry, tmp_path)

    assert (code, action, question) == (StepReasonCode.SCRAPE_PROVIDERS_UNAVAILABLE, "error", None)
    assert [[(str(one.provider), one.reason) for one in event.attempted] for event in told] == [
        [("tvdb", "circuit_open"), ("tmdb", "circuit_open")]
    ]


def test_a_season_of_a_tvdb_held_off_is_unread_never_empty(registry: ProviderRegistry) -> None:
    """The circuit opened after the match: the season has no episode read, which is not a season with none."""
    _hold_off(registry, "tvdb")
    unread: list[Exception] = []

    providers = ordered_episode_providers(registry, {}, 1, None, "Episode")
    episodes = fetch_season_with_fallback(1, providers, unread)

    assert (episodes, [type(one).__name__ for one in unread]) == ({}, ["CircuitOpenError"])
