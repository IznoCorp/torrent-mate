"""``build_app_context`` gives the acquisition context a film-year reader over its provider registry (row 851).

The reader is what lets the search of a film followed with no year read that year before it runs;
:mod:`tests.integration.acquire.test_film_year_gate` proves both orchestrators use it. This test
fails when the composition stops handing it over.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from personalscraper.api.tracker._ranking import RankingConfig
from personalscraper.app.composition import build_app_context
from personalscraper.conf.models.api_config import TrackerConfig
from personalscraper.core.identity import MediaRef


def test_the_acquisition_context_reads_a_film_year_from_the_provider_registry(tmp_path: Path) -> None:
    """The context's reader asks the registry's TMDB client for the film, by its own id."""
    config = MagicMock()
    config.thresholds.circuit_breaker_threshold = 5
    config.thresholds.circuit_breaker_cooldown = 300.0
    config.torrent.active = ""
    config.acquire.db_path = tmp_path / "acquire.db"
    config.tracker = TrackerConfig(providers={}, priority=[])
    config.ranking = RankingConfig()
    tmdb = MagicMock()
    tmdb.get_movie.return_value = SimpleNamespace(year=2031)
    registry = MagicMock()
    registry.get.side_effect = lambda name: tmdb if name == "tmdb" else None

    with (
        patch("personalscraper.api.metadata.registry.ProviderRegistry", return_value=registry),
        patch("personalscraper.api.transport._http.HttpTransport"),
    ):
        context = build_app_context(config, MagicMock())
    acquire = context.acquire
    assert acquire is not None
    try:
        assert acquire.film_year is not None
        assert acquire.film_year(MediaRef(tmdb_id=990030)) == 2031
        tmdb.get_movie.assert_called_once_with(990030)
    finally:
        acquire.close()
