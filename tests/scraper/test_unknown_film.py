"""A film TMDB does not know waits for a person's choice; it is never a crash, and an outage is never « unknown ».

The chain of a film's details holds TMDB then TVDB. TVDB was asked to identify the film too, with an argument
its search does not have, so every unknown film ended as a crashed step (the play of 2026-12-27).
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from personalscraper.api._contracts import ApiError
from personalscraper.api.metadata.registry._errors import ProviderExhausted
from personalscraper.core.event_bus import EventBus
from personalscraper.naming_patterns import NamingPatterns
from personalscraper.scraper.run import is_enqueued
from personalscraper.scraper.scraper import Scraper
from tests._destruction_journal import RecordingJournal


@pytest.fixture
def scraper(mock_registry: MagicMock) -> Scraper:
    """A scraper over the real clients' signatures, TMDB then TVDB in the film chain."""
    return Scraper(
        MagicMock(), NamingPatterns(), event_bus=EventBus(), registry=mock_registry, journal=RecordingJournal()
    )


def _film(root: Path) -> Path:
    """An unknown film's staged folder."""
    folder = root / "Une chose sans nom (2019)"
    folder.mkdir()
    (folder / "Une chose sans nom.mkv").write_bytes(b"x")
    return folder


def test_a_film_unknown_to_tmdb_waits_for_a_choice(scraper: Scraper, mock_registry: MagicMock, tmp_path: Path) -> None:
    """No error, no candidate, a decision: « Chercher manuellement » is offered from it."""
    mock_registry.get("tmdb").search_movie.return_value = []

    result = scraper.scrape_movie(_film(tmp_path))

    assert (result.error, result.decision_trigger) == (None, "below_threshold")
    assert is_enqueued(result)
    mock_registry.get("tvdb").search_movie.assert_not_called()


def test_tmdb_out_of_reach_is_not_an_unknown_film(scraper: Scraper, mock_registry: MagicMock, tmp_path: Path) -> None:
    """Its circuit open takes it out of the chain, and its failure ends the scrape: neither is a decision."""
    folder = _film(tmp_path)
    mock_registry.get("tmdb").search_movie.side_effect = ApiError("tmdb", 503, "down")
    failed = scraper.scrape_movie(folder)

    mock_registry.chain.side_effect = lambda _capability: [mock_registry.get("tvdb")]
    held_off = scraper.scrape_movie(folder)

    for result in (failed, held_off):
        assert result.action == "error"
        assert not is_enqueued(result)
    exhausted = mock_registry.emit_provider_exhausted.call_args.kwargs
    assert [(one.provider, one.reason) for one in exhausted["attempted"]] == [("tmdb", "circuit_open")]


def test_the_exception_names_tmdb(scraper: Scraper, mock_registry: MagicMock) -> None:
    """The journey reads the outage off it, to try again by itself once TMDB answers."""
    mock_registry.chain.side_effect = lambda _capability: [mock_registry.get("tvdb")]

    with pytest.raises(ProviderExhausted):
        scraper._match_movie_candidates("Une chose sans nom", 2019, MagicMock())
