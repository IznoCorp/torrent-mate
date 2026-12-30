"""A configuration that lists a recommender boots every registry the process builds (dev audit r874).

The suggestions deck is refilled from ``providers.RecommendationProvider``. Listing a recommender there must not
take down the full registry (the jobs, pipeline steps included, build it) nor the web's pruned one, and the
suggestions job must find it there.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from personalscraper.acquire.suggestions_refresh import SuggestionsRefreshReport
from personalscraper.api.metadata.registry import ProviderRegistry, RecommendationProvider
from personalscraper.app.composition import _build_library_registry, build_provider_registry
from personalscraper.app.jobs import suggestions
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus


def _listing_trakt(config: Config) -> Config:
    """Return *config* with Trakt listed as the recommender, beside the configured chains.

    Args:
        config: The suite's configuration.

    Returns:
        A copy whose ``providers.RecommendationProvider`` is ``{"trakt": 1}``.
    """
    providers = config.providers.model_copy(update={"RecommendationProvider": {"trakt": 1}})
    return config.model_copy(update={"providers": providers})


def _full_registry(config: Config) -> ProviderRegistry:
    """Build the full registry, as every job and pipeline step does.

    Args:
        config: The configuration.

    Returns:
        The registry.
    """
    return build_provider_registry(config, Settings(_env_file=None), event_bus=EventBus())  # type: ignore[call-arg]


@pytest.fixture
def _trakt_keyed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give Trakt a credential, so only the registry's shape is under test."""
    monkeypatch.setenv("TRAKT_CLIENT_ID", "dummy-for-tests")


@pytest.mark.usefixtures("_trakt_keyed")
def test_the_full_registry_boots_with_a_recommender_listed(test_config: Config) -> None:
    """The full registry (jobs, pipeline steps) builds and serves Trakt as the recommender."""
    registry = _full_registry(_listing_trakt(test_config))
    try:
        assert [p.provider_name for p in registry.providers_for(RecommendationProvider)] == ["trakt"]  # type: ignore[attr-defined]
    finally:
        registry.close()


@pytest.mark.usefixtures("_trakt_keyed")
def test_the_web_registry_boots_with_a_recommender_listed(test_config: Config) -> None:
    """The web's registry, pruned to TMDB and TVDB, builds too."""
    registry = _build_library_registry(_listing_trakt(test_config), Settings(_env_file=None), event_bus=EventBus())  # type: ignore[call-arg]
    registry.close()


@pytest.mark.usefixtures("_trakt_keyed")
def test_the_suggestions_job_asks_the_listed_recommender(
    test_config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The refresh job, over the full registry, hands the refresh exactly one recommender: Trakt."""
    config = _listing_trakt(test_config)
    config.acquire.db_path = tmp_path / "acquire.db"
    config.indexer.db_path = tmp_path / "library.db"
    asked: list[list[Any]] = []

    def refresh(_store: object, _held: object, providers: list[Any], **_kwargs: object) -> SuggestionsRefreshReport:
        asked.append(providers)
        return SuggestionsRefreshReport()

    monkeypatch.setattr(suggestions, "refresh_suggestions", refresh)

    @contextmanager
    def boundary(
        _config: object, _settings: object, *, build_torrent_client: bool = False, trial: bool = False
    ) -> Iterator[Any]:
        registry = _full_registry(config)
        try:
            yield SimpleNamespace(provider_registry=registry, event_bus=EventBus())
        finally:
            registry.close()

    index = MagicMock()
    index.reader.return_value = nullcontext(SimpleNamespace(live_items=lambda: []))
    warnings: list[str] = []

    result = suggestions.run(
        config,
        MagicMock(),
        event_bus=EventBus(),
        row=None,
        step_boundary=boundary,
        index_factory=lambda _path: index,
        on_warning=warnings.append,
    )

    assert result.code == 0
    assert [[p.provider_name for p in providers] for providers in asked] == [["trakt"]]
    assert warnings == []


@pytest.mark.usefixtures("_trakt_keyed")
def test_the_job_hands_both_sources_in_order_and_tmdb_to_read_the_cards(
    test_config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Trakt then TMDB listed (row 924): both reach the refresh in that order, and TMDB reads the cards (941, 942)."""
    monkeypatch.setenv("TMDB_API_KEY", "dummy-for-tests")
    providers = test_config.providers.model_copy(update={"RecommendationProvider": {"trakt": 1, "tmdb": 2}})
    config = test_config.model_copy(update={"providers": providers})
    config.acquire.db_path = tmp_path / "acquire.db"
    config.indexer.db_path = tmp_path / "library.db"
    asked: list[tuple[list[str], object, object]] = []

    def refresh(_store: object, _held: object, given: list[Any], **kwargs: object) -> SuggestionsRefreshReport:
        cards = kwargs.get("cards")
        names = [p.provider_name for p in given]
        asked.append((names, getattr(cards, "provider_name", None), kwargs.get("max_details")))
        return SuggestionsRefreshReport(details_remaining=3)

    monkeypatch.setattr(suggestions, "refresh_suggestions", refresh)

    @contextmanager
    def boundary(
        _config: object, _settings: object, *, build_torrent_client: bool = False, trial: bool = False
    ) -> Iterator[Any]:
        registry = _full_registry(config)
        try:
            yield SimpleNamespace(provider_registry=registry, event_bus=EventBus())
        finally:
            registry.close()

    index = MagicMock()
    index.reader.return_value = nullcontext(SimpleNamespace(live_items=lambda: []))

    result = suggestions.run(
        config,
        MagicMock(),
        event_bus=EventBus(),
        row=None,
        step_boundary=boundary,
        index_factory=lambda _path: index,
        max_details=7,
    )

    assert result.code == 0
    assert asked == [(["trakt", "tmdb"], "tmdb", 7)]
    assert result.counts["details_remaining"] == 3


def test_no_tmdb_in_the_registry_reads_no_card() -> None:
    """TMDB not built (no key): the cards keep the source's title, the job does not fail."""
    from personalscraper.api.metadata.registry import UnknownProviderError  # noqa: PLC0415

    registry = MagicMock()
    registry.get.side_effect = UnknownProviderError("tmdb")

    assert suggestions._card_reader(registry) is None


def test_a_tmdb_without_the_card_read_reads_no_card() -> None:
    """A registry entry named tmdb that cannot read a card is not taken for one."""
    registry = MagicMock()
    registry.get.return_value = SimpleNamespace(provider_name="tmdb")

    assert suggestions._card_reader(registry) is None
