"""Unit tests for the decision search's v1 binding (row 99): both TV providers down is a failure, never « no match »."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import pytest

from personalscraper.acquire.catalogue import ProviderClients
from personalscraper.app.decisions import search as search_module
from personalscraper.app.decisions.search import ProviderSearchError, search_candidates, v1_candidate_search
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings


class _Down:
    """A provider client whose every search raises."""

    def search_series(self, query: str, year: int | None) -> Sequence[Any]:
        """Fail.

        Args:
            query: The title.
            year: The year.

        Raises:
            ConnectionError: Always.
        """
        raise ConnectionError("tvdb down")

    def search_tv(self, query: str, year: int | None) -> Sequence[Any]:
        """Fail.

        Args:
            query: The title.
            year: The year.

        Raises:
            ConnectionError: Always.
        """
        raise ConnectionError("tmdb down")


@pytest.fixture
def both_down(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make both TV providers raise on every search.

    Args:
        monkeypatch: The test's patcher.
    """
    monkeypatch.setattr(search_module, "build_provider_clients", lambda config, settings: (_Down(), _Down()))


_CONFIG: Any = object()
_SETTINGS: Any = object()


def test_the_v1_search_of_a_show_with_both_providers_down_raises() -> None:
    """The binding enqueueForResolution uses tells « unreachable » from « no match »."""
    down: Any = _Down()
    search = v1_candidate_search(_CONFIG, _SETTINGS, ProviderClients(tvdb=down, tmdb=down))

    with pytest.raises(ProviderSearchError):
        search("tvshow", "Dark", 2017)


@pytest.mark.usefixtures("both_down")
def test_the_shared_search_keeps_its_degrade_to_empty_by_default() -> None:
    """v0's callers keep the empty answer they rely on: the flag is the v1 binding's alone."""
    config: Config = _CONFIG
    settings: Settings = _SETTINGS

    assert search_candidates(config, settings, "tvshow", "Dark", 2017) == []


def _context(*, unknown_provider: bool = False) -> Any:
    """Build an application context double whose registry hands out two provider clients.

    Args:
        unknown_provider: Make the registry refuse ``tvdb``, as one disabled in the overlay does.

    Returns:
        The context double.
    """
    from unittest.mock import MagicMock

    context = MagicMock()
    if unknown_provider:
        context.provider_registry.get.side_effect = [object(), KeyError("tvdb")]
    return context


def test_the_clients_request_scoped_acquire_store_is_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    """The context is built per request and only its provider clients leave: its ``acquire.db`` is closed, not leaked.

    Building the context reads ``tracker_health`` (K5), which opens ``acquire.db``; nothing here uses it afterwards.
    The provider registry stays open: the returned clients hold its sessions.

    Args:
        monkeypatch: The test's patcher.
    """
    context = _context()
    monkeypatch.setattr("personalscraper.app.composition.build_app_context", lambda config, settings: context)

    search_module.build_provider_clients(_CONFIG, _SETTINGS)

    context.acquire.close.assert_called_once_with()
    context.provider_registry.close.assert_not_called()


def test_the_acquire_store_is_closed_when_a_provider_is_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    """A provider the registry refuses is a ``ProviderSearchError``, and the acquire store is closed all the same.

    Args:
        monkeypatch: The test's patcher.
    """
    context = _context(unknown_provider=True)
    monkeypatch.setattr("personalscraper.app.composition.build_app_context", lambda config, settings: context)

    with pytest.raises(ProviderSearchError):
        search_module.build_provider_clients(_CONFIG, _SETTINGS)

    context.acquire.close.assert_called_once_with()
