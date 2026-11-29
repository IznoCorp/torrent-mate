"""Unit tests for the decision search's v1 binding (row 99): both TV providers down is a failure, never « no match »."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import pytest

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


@pytest.mark.usefixtures("both_down")
def test_the_v1_search_of_a_show_with_both_providers_down_raises() -> None:
    """The binding enqueueForResolution uses tells « unreachable » from « no match »."""
    search = v1_candidate_search(_CONFIG, _SETTINGS)

    with pytest.raises(ProviderSearchError):
        search("tvshow", "Dark", 2017)


@pytest.mark.usefixtures("both_down")
def test_the_shared_search_keeps_its_degrade_to_empty_by_default() -> None:
    """v0's callers keep the empty answer they rely on: the flag is the v1 binding's alone."""
    config: Config = _CONFIG
    settings: Settings = _SETTINGS

    assert search_candidates(config, settings, "tvshow", "Dark", 2017) == []
