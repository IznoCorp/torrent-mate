"""A follow-driven scrape refreshes its folder's decision (row 534, D15).

The decision row is keyed by the staging path (``UNIQUE``), so a second copy of a medium filed
through the same folder meets the first copy's row. A scrape a follow forces (the film's id comes
from the grab's provenance) matched nothing, so it left no match to record and the sheet's
identification block kept reading the earlier copy's row. These tests drive the real forced scrape
and the real writer over a migrated ``app.db``.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.core.app_store import ensure_app_schema
from personalscraper.core.event_bus import EventBus
from personalscraper.naming_patterns import NamingPatterns
from personalscraper.scraper.decision_writer import DecisionWriter
from personalscraper.scraper.orchestrator import Scraper
from personalscraper.scraper.run import record_engine_decision
from tests._destruction_journal import RecordingJournal

_EARLIER = 1_700_000_000.0

_NOSFERATU: dict[str, Any] = {
    "id": 653,
    "title": "Nosferatu",
    "original_title": "Nosferatu, eine Symphonie des Grauens",
    "overview": "A vampire.",
    "vote_average": 7.6,
    "vote_count": 3000,
    "genres": [{"name": "Horror"}],
    "release_date": "1922-03-04",
    "credits": {"cast": [], "crew": []},
    "images": {"posters": [], "backdrops": []},
    "external_ids": {"imdb_id": "tt0013442"},
    "release_dates": {"results": []},
    "production_countries": [],
    "production_companies": [],
}


@pytest.fixture
def scraper(mock_registry: Any) -> Scraper:
    """A registry-backed Scraper with no config (classification is skipped)."""
    settings = MagicMock()
    settings.tmdb_api_key = "fake-key"
    settings.tvdb_api_key = "fake-key"
    with patch("personalscraper.api.metadata.tmdb.TMDBClient"):
        return Scraper(
            settings, NamingPatterns(), event_bus=EventBus(), registry=mock_registry, journal=RecordingJournal()
        )


def _decision(db_path: Path, staging_path: Path) -> sqlite3.Row:
    """Read the decision row of a staging folder.

    Args:
        db_path: The ``app.db``.
        staging_path: The folder.

    Returns:
        Its row.
    """
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute("SELECT * FROM scrape_decision WHERE staging_path = ?", (str(staging_path),)).fetchone()
    finally:
        conn.close()
    assert row is not None
    return row


def test_a_follow_forced_scrape_settles_the_folders_decision_again(scraper: Scraper, tmp_path: Path) -> None:
    """The engine's earlier row for the folder is refreshed by the scrape the follow forced."""
    db_path = tmp_path / "app.db"
    ensure_app_schema(db_path)
    writer = DecisionWriter(db_path)
    folder = tmp_path / "staging" / "Nosferatu (1922)"
    folder.mkdir(parents=True)
    (folder / "Nosferatu (1922).mkv").write_bytes(b"\x00")
    candidates = json.dumps([{"provider": "tmdb", "provider_id": 653, "title": "Nosferatu", "score": 1.0}])
    writer.record_engine_match(folder, "movie", "Nosferatu", 1922, candidates, "tmdb", 653, "earlier-run")
    conn = sqlite3.connect(str(db_path))
    conn.execute("UPDATE scrape_decision SET created_at = ?, updated_at = ?, resolved_at = ?", (_EARLIER,) * 3)
    conn.commit()
    conn.close()

    with (
        patch.object(scraper._registry.get("tmdb"), "get_movie", return_value=_NOSFERATU),
        patch("personalscraper.scraper.scraper.extract_stream_info", return_value=None),
        patch.object(scraper._artwork, "download_movie_artwork", return_value=[]),
    ):
        result = scraper.scrape_movie_forced(folder, 653)
    record_engine_decision(folder, result, writer)

    row = _decision(db_path, folder)
    assert row["settled_by"] == "engine"
    assert json.loads(row["resolution_json"])["provider_id"] == 653
    assert row["resolved_at"] > _EARLIER, "the decision still reads the earlier copy's date"
