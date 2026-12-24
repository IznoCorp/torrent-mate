"""Row 818: ``scrape_movie``'s below-threshold path and the library restore it attempts.

below_threshold ⇒ restore attempt ⇒ a refused restore leaves the staged film its own decision
(action ``skipped_low_confidence``, trigger and candidates kept); a granted one is
``restored_from_db`` with no decision. Titles and ids are invented.
"""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.core.event_bus import EventBus
from personalscraper.indexer.db import apply_migrations
from personalscraper.naming_patterns import NamingPatterns
from personalscraper.scraper.confidence import MatchResult
from personalscraper.scraper.decision_candidate import DecisionCandidate
from personalscraper.scraper.scraper import Scraper
from tests._destruction_journal import RecordingJournal

_MIGRATIONS_DIR = Path(__file__).parent.parent.parent / "personalscraper" / "indexer" / "migrations"


@pytest.fixture(autouse=True)
def _patch_transport() -> object:
    """Mock HttpTransport so Scraper init / TVDB bootstrap stay offline."""
    mock_instance = MagicMock()
    mock_instance.__enter__.return_value = mock_instance
    mock_instance.post.return_value = {"data": {"token": "mock-jwt"}}
    mock_instance.get.return_value = {}
    with (
        patch("personalscraper.api.transport._http.HttpTransport", return_value=mock_instance),
        patch("personalscraper.api.metadata.tvdb.HttpTransport", return_value=mock_instance),
    ):
        yield


def _scraper(tmp_path: Path, mock_registry: MagicMock, filed_nfo_tmdb: str) -> Scraper:
    """Build a Scraper whose ``library.db`` holds one filed Mikado (2024), TMDB 940001.

    Args:
        tmp_path: Test directory.
        mock_registry: The shared registry mock.
        filed_nfo_tmdb: The TMDB id the filed folder's NFO names.

    Returns:
        The Scraper, its config pointing at that ``library.db``.
    """
    filed = tmp_path / "library" / "Mikado (2024)"
    filed.mkdir(parents=True)
    (filed / "Mikado.nfo").write_text(
        f'<movie><title>Mikado</title><year>2024</year><uniqueid type="tmdb">{filed_nfo_tmdb}</uniqueid></movie>'
    )
    (filed / "Mikado-poster.jpg").write_bytes(b"\xff\xd8\xff")
    db_path = tmp_path / "library.db"
    conn = sqlite3.connect(str(db_path))
    apply_migrations(conn, _MIGRATIONS_DIR)
    now = int(time.time())
    conn.execute(
        "INSERT INTO media_item (kind, title, title_sort, year, category_id, nfo_status, external_ids_json, "
        "date_created, date_modified) VALUES ('movie', 'Mikado', 'Mikado', 2024, 'movies', 'valid', "
        '\'{"tmdb": {"series_id": "940001"}}\', ?, ?)',
        (now, now),
    )
    conn.execute("INSERT INTO item_attribute (item_id, key, value) VALUES (1, 'dispatch_path', ?)", (str(filed),))
    conn.commit()
    conn.close()
    settings = MagicMock()
    settings.tmdb_api_key = "fake"
    settings.tvdb_api_key = "fake"
    with patch("personalscraper.api.metadata.tmdb.TMDBClient"):
        scraper = Scraper(
            settings, NamingPatterns(), event_bus=EventBus(), registry=mock_registry, journal=RecordingJournal()
        )
    scraper.config = SimpleNamespace(indexer=SimpleNamespace(db_path=db_path))  # type: ignore[assignment]
    return scraper


def _below_threshold() -> tuple[MatchResult, list[DecisionCandidate]]:
    """A single weak candidate: the decision trigger is ``below_threshold``."""
    match = MatchResult(api_id=940009, api_title="Mikado", api_year=2024, confidence=0.2, source="tmdb")
    return match, [DecisionCandidate(provider="tmdb", provider_id=940009, title="Mikado", year=2024, score=0.2)]


def test_refused_restore_keeps_the_staged_film_its_decision(tmp_path: Path, mock_registry: MagicMock) -> None:
    """The filed NFO names another id than its row: refused, the decision stays, staging untouched."""
    scraper = _scraper(tmp_path, mock_registry, filed_nfo_tmdb="940002")
    movie_dir = tmp_path / "staging" / "Mikado (2024)"
    movie_dir.mkdir(parents=True)
    (movie_dir / "Mikado.mkv").write_bytes(b"release")

    with patch.object(Scraper, "_match_movie_candidates", return_value=_below_threshold()):
        result = scraper.scrape_movie(movie_dir)

    assert result.action == "skipped_low_confidence"
    assert result.decision_trigger == "below_threshold"
    assert result.decision_candidates and result.decision_candidates[0].provider_id == 940009
    assert sorted(p.name for p in movie_dir.iterdir()) == ["Mikado.mkv"]


def test_agreeing_restore_is_restored_from_db_with_no_decision(tmp_path: Path, mock_registry: MagicMock) -> None:
    """The filed NFO agrees with its row: restored, the decision fields cleared (unchanged behaviour)."""
    scraper = _scraper(tmp_path, mock_registry, filed_nfo_tmdb="940001")
    movie_dir = tmp_path / "staging" / "Mikado (2024)"
    movie_dir.mkdir(parents=True)
    (movie_dir / "Mikado.mkv").write_bytes(b"release")

    with patch.object(Scraper, "_match_movie_candidates", return_value=_below_threshold()):
        result = scraper.scrape_movie(movie_dir)

    assert result.action == "restored_from_db"
    assert result.decision_trigger is None
    assert result.decision_candidates is None
    assert (movie_dir / "Mikado.nfo").exists()
