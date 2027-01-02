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

from personalscraper.api._contracts import ApiError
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
    """Answers TMDB's requests with :attr:`shows`; stays silent for the hosts in :attr:`silent`.

    Attributes:
        silent: The hosts that do not answer.
        shows: What TMDB finds, whatever the title.
        asked: The addresses asked, in order.
    """

    def __init__(self) -> None:
        """Start with TVDB silent."""
        self.silent = {"thetvdb"}
        self.shows: list[dict[str, object]] = []
        self.asked: list[str] = []

    def request(self, _method: str, url: str, **_kw: object) -> requests.Response:
        """Answer one request.

        Args:
            _method: Its verb.
            url: Its address.
            **_kw: The rest.

        Returns:
            A page.

        Raises:
            requests.ReadTimeout: The host is silent.
        """
        self.asked.append(url)
        if any(host in url for host in self.silent):
            raise requests.ReadTimeout("silent")
        response = requests.Response()
        response.status_code = 200
        response.headers["content-type"] = "application/json"
        found = self.shows if "/search/tv" in url else []
        page = {"page": 1, "results": found, "total_results": len(found), "total_pages": 1}
        response._content = json.dumps(page).encode()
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


def _show(provider_id: int, name: str, year: int = 2020) -> dict[str, object]:
    """One show as TMDB's search gives it.

    Args:
        provider_id: Its id.
        name: Its title.
        year: The year it began.

    Returns:
        It.
    """
    return {"id": provider_id, "name": name, "original_name": name, "first_air_date": f"{year}-01-01"}


def _scraped(
    registry: ProviderRegistry, staging: Path, followed: frozenset[tuple[str, int]] = frozenset()
) -> tuple[StepReasonCode | None, str, str | None]:
    """Scrape one staged show.

    Args:
        registry: The registry.
        staging: Where the show is staged.
        followed: The shows a person follows.

    Returns:
        The result's code, its action and the question it asks a person, if any.
    """
    folder = staging / "A Show Nobody Knows (2020)"
    (folder / "Saison 01").mkdir(parents=True, exist_ok=True)
    (folder / "Saison 01" / "S01E01.mkv").write_bytes(b"\x00")
    scraper = Scraper(
        MagicMock(), NamingPatterns(), event_bus=EventBus(), registry=registry, journal=RecordingJournal()
    )
    scraper._followed_ids = {"tvshow": followed}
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
    unread: list[tuple[str, Exception]] = []

    providers = ordered_episode_providers(registry, {}, 1, None, "Episode")
    episodes = fetch_season_with_fallback(1, providers, unread)

    assert (episodes, [(name, type(one).__name__) for name, one in unread]) == ({}, [("tvdb", "CircuitOpenError")])


@pytest.mark.parametrize("silent_first", [True, False])
def test_of_two_failures_of_a_season_the_silent_one_is_told(silent_first: bool) -> None:
    """An answered error beside a silence: what is waited for is the provider that did not answer."""

    def refused(_season: int) -> list[tuple[int, dict[str, object]]]:
        """Answer an error."""
        raise ApiError(provider="tvdb", http_status=503, message="no")

    def silent(_season: int) -> list[tuple[int, dict[str, object]]]:
        """Answer nothing."""
        raise requests.ReadTimeout("silent")

    providers = [("tvdb", refused), ("tmdb", silent)]
    unread: list[tuple[str, Exception]] = []

    fetch_season_with_fallback(1, providers[::-1] if silent_first else providers, unread)

    assert [name for name, _ in unread] == ["tmdb"]


_TITLE = "A Show Nobody Knows"
_DOUBTS = {
    "one weak title": [_show(1, "A Show Nobody Has Ever Known Before", 2003)],
    "two namesakes": [_show(1, _TITLE), _show(2, _TITLE)],
}


@pytest.mark.parametrize("held_off", [True, False], ids=["circuit open", "timeout"])
@pytest.mark.parametrize("doubt", _DOUBTS)
def test_a_doubt_of_tmdb_waits_for_a_silent_tvdb(
    registry: ProviderRegistry,
    network: _Network,
    told: list[ProviderExhaustedEvent],
    tmp_path: Path,
    doubt: str,
    held_off: bool,
) -> None:
    """TVDB, asked first, could have settled it: nobody is asked while it is silent, and the journey waits for it."""
    network.shows = _DOUBTS[doubt]
    if held_off:
        _hold_off(registry, "tvdb")
    told.clear()

    code, action, question = _scraped(registry, tmp_path)

    assert (code, action, question) == (StepReasonCode.SCRAPE_PROVIDERS_UNAVAILABLE, "error", None)
    silent = ("circuit_open", None) if held_off else ("network", "ReadTimeout")
    assert [[(str(one.provider), one.reason, one.detail) for one in event.attempted] for event in told] == [
        [("tvdb", *silent), ("tmdb", "empty_result", None)]
    ]


@pytest.mark.parametrize(
    ("shows", "followed"),
    [([_show(1, _TITLE)], frozenset()), (_DOUBTS["two namesakes"], frozenset({("tmdb", 2)}))],
    ids=["a certain match", "a followed namesake"],
)
def test_what_settles_without_tvdb_goes_on(
    registry: ProviderRegistry,
    network: _Network,
    tmp_path: Path,
    shows: list[dict[str, object]],
    followed: frozenset[tuple[str, int]],
) -> None:
    """TMDB certain, or a person having named the show: the scrape asks for its sheet, and waits for nobody."""
    network.shows = shows
    _hold_off(registry, "tvdb")
    network.asked.clear()

    code, _, question = _scraped(registry, tmp_path, followed)

    assert (code is StepReasonCode.SCRAPE_PROVIDERS_UNAVAILABLE, question) == (False, None)
    wanted = 2 if followed else 1
    assert any(f"/tv/{wanted}" in url for url in network.asked)


@pytest.mark.parametrize("held_off", [True, False], ids=["circuit open", "timeout"])
@pytest.mark.parametrize("kind", ["show", "film"])
def test_an_identity_already_known_waits_for_its_silent_provider(
    registry: ProviderRegistry,
    network: _Network,
    told: list[ProviderExhaustedEvent],
    tmp_path: Path,
    kind: str,
    held_off: bool,
) -> None:
    """A followed show, a film a person named: its sheet unread for lack of an answer was a refusal to relaunch."""
    provider = "tvdb" if kind == "show" else "tmdb"
    network.silent = {"thetvdb", "themoviedb"}
    if held_off:
        _hold_off(registry, provider)
    told.clear()
    folder = tmp_path / "A Medium (2020)"
    folder.mkdir()
    scraper = Scraper(
        MagicMock(), NamingPatterns(), event_bus=EventBus(), registry=registry, journal=RecordingJournal()
    )

    with patch("personalscraper.scraper.tv_service_write.assert_all_within_sandbox"):
        if kind == "show":
            scraper._follow_tvdb_resolver = lambda _folder: 77
            result = scraper.scrape_tvshow_folder(folder)
        else:
            result = scraper.scrape_movie_forced(folder, 77)

    assert (result.code, result.action) == (StepReasonCode.SCRAPE_PROVIDERS_UNAVAILABLE, "error")
    assert [(str(one.provider), one.reason) for one in told[-1].attempted] == [
        (provider, "circuit_open" if held_off else "network")
    ]
