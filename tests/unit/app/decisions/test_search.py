"""Unit tests for the decision search's v1 binding (row 99): both TV providers down is a failure, never « no match »."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import pytest

from personalscraper.acquire.catalogue import ProviderClients
from personalscraper.api.metadata._base import SearchResult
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


def _row(title: str, year: int, identifier: str, provider: str = "tvdb", aliases: tuple[str, ...] = ()) -> SearchResult:
    """One provider result.

    Args:
        title: Its title.
        year: Its year.
        identifier: Its id.
        provider: Whose it is.
        aliases: Its other titles.

    Returns:
        It.
    """
    return SearchResult(provider=provider, provider_id=identifier, title=title, year=year, aliases=list(aliases))


class _Catalogue:
    """A provider that keeps to the year asked, as TVDB and TMDB do."""

    def __init__(self, *rows: SearchResult) -> None:
        """Hold what it lists.

        Args:
            rows: Them.
        """
        self.rows = rows
        self.asked: list[int | None] = []

    def search_series(self, query: str, year: int | None) -> Sequence[Any]:
        """Search.

        Args:
            query: The title.
            year: The year.

        Returns:
            What it lists of that year, or of any.
        """
        del query
        self.asked.append(year)
        return [row for row in self.rows if year in (None, row.year)]

    search_tv = search_movie = search_series


@pytest.mark.parametrize("kind", ["tvshow", "movie"])
def test_a_wrong_year_in_the_folder_hides_no_candidate(kind: str) -> None:
    """A folder of 1985 whose show is of 1987 is offered it, its year said."""
    named = _row("Nicky Larson", 1987, "72877", aliases=("City Hunter",))
    listed: Any = _Catalogue(named, _row("City Hunters", 2006, "212611"))
    none: Any = _Catalogue()
    clients = ProviderClients(tvdb=listed, tmdb=listed if kind == "movie" else none)

    found = v1_candidate_search(_CONFIG, _SETTINGS, clients)(kind, "City Hunter", 1985)

    assert [(one.title, one.year) for one in found] == [("Nicky Larson", 1987), ("City Hunters", 2006)]


def test_a_namesake_of_the_folders_year_hides_not_the_one_called_so() -> None:
    """Something else of that year does not stand for the title asked: both are offered, each with its year."""
    listed: Any = _Catalogue(_row("The Making of a Hunter", 1985, "1"), _row("City Hunter", 1987, "2"))
    clients = ProviderClients(tvdb=listed, tmdb=_none())

    found = v1_candidate_search(_CONFIG, _SETTINGS, clients)("tvshow", "City Hunter", 1985)

    assert {(one.provider_id, one.year) for one in found} == {(1, 1985), (2, 1987)}


def _none() -> Any:
    """A provider that lists nothing.

    Returns:
        It.
    """
    return _Catalogue()


@pytest.mark.parametrize("kind", ["tvshow", "movie"])
def test_a_namesake_of_the_year_asked_hides_not_the_other_years(kind: str) -> None:
    """A folder filed as the wrong « Aftersun » bears its year: the right one is offered, after those of that year."""
    rows = _row("Aftersun", 2024, "3"), _row("Aftersun", 2022, "1"), _row("Aftersun", 2022, "2")
    listed: Any = _Catalogue(*rows)
    clients = ProviderClients(tvdb=listed, tmdb=listed if kind == "movie" else _none())

    found = v1_candidate_search(_CONFIG, _SETTINGS, clients)(kind, "Aftersun", 2022)

    assert {one.provider_id for one in found[:2]} == {1, 2}
    assert [(one.provider_id, one.year) for one in found[2:]] == [(3, 2024)]


def test_one_called_as_asked_is_offered_after_the_five_best() -> None:
    """« Primer » of 2019 is shown under films of 2004 whose title only holds the word, not cut with the rest."""
    others = [_row(f"Primer {word}", 2004, str(number)) for number, word in enumerate("abcdefgh", start=10)]
    listed: Any = _Catalogue(_row("Primer", 2004, "1"), *others, _row("Primer", 2019, "2"), _row("Primers", 2018, "3"))

    found = v1_candidate_search(_CONFIG, _SETTINGS, ProviderClients(tvdb=_none(), tmdb=listed))("movie", "Primer", 2004)

    assert (found[0].provider_id, found[-1].provider_id, len(found)) == (1, 2, 6)


def test_the_year_tvdb_writes_after_a_title_is_no_part_of_it() -> None:
    """« Chernobyl (2022) » is called « Chernobyl »: it is offered under five whose title only holds the word."""
    others = [_row(f"Chernobyl {word}", 2019, str(number)) for number, word in enumerate("abcdefgh", start=10)]
    listed: Any = _Catalogue(_row("Chernobyl", 2019, "1"), *others, _row("Chernobyl (2022)", 2022, "2"))

    found = v1_candidate_search(_CONFIG, _SETTINGS, ProviderClients(tvdb=listed, tmdb=_none()))(
        "tvshow", "Chernobyl", 2019
    )

    assert (found[0].provider_id, found[-1].provider_id, len(found)) == (1, 2, 6)


def test_the_namesakes_offered_are_ten_at_most() -> None:
    """A title many films bear stays a choice, not a list."""
    listed: Any = _Catalogue(*(_row("Heat", 1990 + number, str(number)) for number in range(1, 20)))

    found = v1_candidate_search(_CONFIG, _SETTINGS, ProviderClients(tvdb=_none(), tmdb=listed))("movie", "Heat", 1995)

    assert found[0].year == 1995
    assert len(found) == 10


def test_nothing_found_while_a_provider_is_silent_is_no_answer() -> None:
    """« The providers have nothing » is said only when each was heard."""
    down: Any = _Down()

    with pytest.raises(ProviderSearchError):
        v1_candidate_search(_CONFIG, _SETTINGS, ProviderClients(tvdb=down, tmdb=_none()))("tvshow", "Dark", 2017)


def test_the_other_years_not_read_leave_what_was_found() -> None:
    """The second question failing costs nothing of what the first one gave."""

    class _Once(_Catalogue):
        """Answers the first question alone."""

        def search_movie(self, query: str, year: int | None) -> Sequence[Any]:
            """Search, or fail when no year is asked.

            Args:
                query: The title.
                year: The year.

            Returns:
                What it lists.

            Raises:
                ConnectionError: No year is asked.
            """
            if year is None:
                raise ConnectionError("tmdb down")
            return super().search_series(query, year)

    once: Any = _Once(_row("Darkness", 2017, "1", provider="tmdb"))

    found = v1_candidate_search(_CONFIG, _SETTINGS, ProviderClients(tvdb=once, tmdb=once))("movie", "Dark", 2017)

    assert [one.provider_id for one in found] == [1]
