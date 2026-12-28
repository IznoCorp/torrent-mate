"""Tests for personalscraper.indexer.scanner._modes._item_stage_types — scan-stage dataclasses."""

from personalscraper.indexer.scanner._modes._item_stage_types import (
    NfoStatus,
)


class TestNfoStatus:
    """Tests for NfoStatus invariant enforcement."""

    def test_present_and_valid(self) -> None:
        """Valid NFO with IDs should store all fields."""
        nfo = NfoStatus(present=True, valid=True, tmdb_id="12345", imdb_id="tt999")
        assert nfo.present is True
        assert nfo.valid is True
        assert nfo.tmdb_id == "12345"
        assert nfo.imdb_id == "tt999"

    def test_absent_forces_invalid_and_no_ids(self) -> None:
        """Absent NFO must force valid=False and clear IDs."""
        nfo = NfoStatus(present=False, valid=True, tmdb_id="12345", imdb_id="tt999")
        assert nfo.present is False
        assert nfo.valid is False
        assert nfo.tmdb_id is None
        assert nfo.imdb_id is None

    def test_present_but_invalid(self) -> None:
        """Present but invalid NFO (corrupt XML) should clear IDs."""
        nfo = NfoStatus(present=True, valid=False, tmdb_id=None, imdb_id=None)
        assert nfo.present is True
        assert nfo.valid is False
