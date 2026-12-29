"""Regression tests for BDD-backed NFO restore on re-ingested movies.

Sub-phase 12.9 — DEVIATION #12 (P2 mineur, BDD stale entries).
"""

from __future__ import annotations

import json
import logging
import sqlite3
import time
from pathlib import Path
from types import SimpleNamespace
from typing import get_args
from unittest.mock import MagicMock

import pytest

from personalscraper.indexer.db import apply_migrations
from personalscraper.indexer.repos import item_repo
from personalscraper.indexer.schema import NfoStatus
from personalscraper.scraper import _db_restore
from personalscraper.scraper._db_restore import (
    AmbiguousNfo,
    AmbiguousRow,
    CopyFailed,
    LibraryNfoMismatch,
    LibraryNfoNoId,
    LibraryNfoUnreadable,
    NoDb,
    NoDispatchPath,
    NoMatch,
    NoNfoAtDispatch,
    Restored,
    StagedNfoKept,
    _restore_from_db,
)

MIGRATIONS_DIR = Path(__file__).parent.parent.parent / "personalscraper" / "indexer" / "migrations"

#: The filed film's TMDB id, held by its row and its NFO alike (row 818: an NFO proves its row's identity).
_AGREEING_ID = "930001"
#: Every ``nfo_status`` the schema allows but ``valid`` (``NULL`` passes its CHECK).
_NON_VALID_STATUSES: tuple[str | None, ...] = ("missing", "invalid", None)
_AGREEING_NFO = f'<movie><title>Mikado</title><year>2024</year><uniqueid type="tmdb">{_AGREEING_ID}</uniqueid></movie>'


def _make_config(db_path: Path | None | str) -> SimpleNamespace:
    """Build a minimal config stub with only ``indexer.db_path`` populated."""
    idx = SimpleNamespace()
    idx.db_path = db_path
    cfg = SimpleNamespace()
    cfg.indexer = idx
    return cfg


def _seed_movie(
    conn: sqlite3.Connection,
    title: str,
    dispatch_path: str,
    year: int | None = 2024,
    tmdb_id: str | None = None,
) -> int:
    """Insert a media_item (movie) + item_attribute(dispatch_path) and return the item id."""
    now_s = int(time.time())
    external_ids = json.dumps({"tmdb": {"series_id": tmdb_id}} if tmdb_id else {})
    conn.execute(
        "INSERT INTO media_item (kind, title, title_sort, year, category_id, "
        "nfo_status, external_ids_json, date_created, date_modified) "
        "VALUES ('movie', ?, ?, ?, 'movies', 'valid', ?, ?, ?)",
        (title, title, year, external_ids, now_s, now_s),
    )
    item_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    conn.execute(
        "INSERT INTO item_attribute (item_id, key, value) VALUES (?, 'dispatch_path', ?)",
        (item_id, dispatch_path),
    )
    conn.commit()
    return item_id


class TestBddRestore:
    """Verification that BDD-backed NFO restore handles all edge cases."""

    def test_restore_skipped_when_no_config(self) -> None:
        """Config is None → restoration returns NoDb."""
        outcome = _restore_from_db(None, False, Path("/staging"), "Mikado", 2024)
        assert isinstance(outcome, NoDb)
        assert outcome.reason == "config_is_none"

    def test_restore_skipped_when_db_path_none(self) -> None:
        """config.indexer.db_path is None → restoration returns NoDb."""
        config = _make_config(None)
        outcome = _restore_from_db(config, False, Path("/staging"), "Mikado", 2024)
        assert isinstance(outcome, NoDb)
        assert outcome.reason == "db_path_is_none"

    def test_restore_skipped_when_db_path_not_path(self, caplog: pytest.LogCaptureFixture) -> None:
        """db_path is not a Path or str → defensive guard logs and returns NoDb."""
        idx = SimpleNamespace()
        idx.db_path = MagicMock()  # not a str or Path
        cfg = SimpleNamespace()
        cfg.indexer = idx

        with caplog.at_level(logging.INFO, logger="scraper"):
            outcome = _restore_from_db(cfg, False, Path("/staging"), "Mikado", 2024)
        assert isinstance(outcome, NoDb)
        assert outcome.reason == "db_path_not_path"
        assert any("movie_db_restore_skipped_db_path_not_path" in r.message for r in caplog.records)

    def test_restore_skipped_when_no_match(self, tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
        """DB has no row matching the title → restoration returns NoMatch with log."""
        db_path = tmp_path / "library.db"
        conn = sqlite3.connect(str(db_path))
        apply_migrations(conn, MIGRATIONS_DIR)
        conn.close()

        config = _make_config(db_path)

        with caplog.at_level(logging.INFO, logger="scraper"):
            outcome = _restore_from_db(config, False, Path("/staging"), "Unknown Movie", 2024)
        assert isinstance(outcome, NoMatch)
        assert outcome.title == "Unknown Movie"
        assert any("movie_db_restore_skipped_no_match" in r.message for r in caplog.records)

    def test_restore_skipped_when_dispatch_path_missing(self, tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
        """DB has match but dispatch_path doesn't exist on disk → returns NoDispatchPath."""
        db_path = tmp_path / "library.db"
        conn = sqlite3.connect(str(db_path))
        apply_migrations(conn, MIGRATIONS_DIR)
        item_id = _seed_movie(conn, "Mikado", "/nonexistent/dispatch/path")
        conn.close()

        config = _make_config(db_path)

        with caplog.at_level(logging.INFO, logger="scraper"):
            outcome = _restore_from_db(config, False, Path("/staging"), "Mikado", 2024)
        assert isinstance(outcome, NoDispatchPath)
        assert outcome.item_id == item_id
        assert any("movie_db_restore_skipped_dispatch_path_missing" in r.message for r in caplog.records)

    def test_restore_copies_nfo_and_artwork(self, tmp_path: Path) -> None:
        """Full restore: NFO + artwork copied from dispatch to staging."""
        dispatch_dir = tmp_path / "dispatched" / "Mikado (2024)"
        dispatch_dir.mkdir(parents=True)
        nfo_file = dispatch_dir / "Mikado (2024).nfo"
        nfo_file.write_text(_AGREEING_NFO)
        poster = dispatch_dir / "poster.jpg"
        poster.write_bytes(b"\xff\xd8\xff\xe0")
        fanart = dispatch_dir / "fanart.jpg"
        fanart.write_bytes(b"\xff\xd8\xff\xe1")
        landscape = dispatch_dir / "landscape.jpg"
        landscape.write_bytes(b"\xff\xd8\xff\xe2")

        staging_dir = tmp_path / "staging" / "Mikado (2024)"
        staging_dir.mkdir(parents=True)

        db_path = tmp_path / "library.db"
        conn = sqlite3.connect(str(db_path))
        apply_migrations(conn, MIGRATIONS_DIR)
        _seed_movie(conn, "Mikado", str(dispatch_dir), tmdb_id=_AGREEING_ID)
        conn.close()

        config = _make_config(db_path)

        outcome = _restore_from_db(config, False, staging_dir, "Mikado", 2024)
        assert isinstance(outcome, Restored)
        assert outcome.files_copied == 4  # NFO + 3 artwork files
        assert outcome.nfo_path == staging_dir / "Mikado (2024).nfo"

        staging_nfo = staging_dir / "Mikado (2024).nfo"
        assert staging_nfo.exists()
        assert staging_nfo.read_text() == _AGREEING_NFO

        assert (staging_dir / "poster.jpg").exists()
        assert (staging_dir / "fanart.jpg").exists()
        assert (staging_dir / "landscape.jpg").exists()

    def test_restore_dry_run_does_not_copy(self, tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
        """dry_run=True logs what would be copied but does not copy files."""
        dispatch_dir = tmp_path / "dispatched" / "Mikado (2024)"
        dispatch_dir.mkdir(parents=True)
        nfo_file = dispatch_dir / "Mikado (2024).nfo"
        nfo_file.write_text(_AGREEING_NFO)
        poster = dispatch_dir / "poster.jpg"
        poster.write_bytes(b"\xff\xd8\xff\xe0")

        staging_dir = tmp_path / "staging" / "Mikado (2024)"
        staging_dir.mkdir(parents=True)

        db_path = tmp_path / "library.db"
        conn = sqlite3.connect(str(db_path))
        apply_migrations(conn, MIGRATIONS_DIR)
        _seed_movie(conn, "Mikado", str(dispatch_dir), tmdb_id=_AGREEING_ID)
        conn.close()

        config = _make_config(db_path)

        with caplog.at_level(logging.INFO, logger="scraper"):
            outcome = _restore_from_db(config, True, staging_dir, "Mikado", 2024)
        assert isinstance(outcome, Restored)
        assert outcome.files_copied == 0  # dry-run copies nothing
        assert outcome.nfo_path == staging_dir / "Mikado (2024).nfo"

        assert not (staging_dir / "Mikado (2024).nfo").exists()
        assert not (staging_dir / "poster.jpg").exists()

        assert any("movie_db_restore_would_copy" in r.message for r in caplog.records)

    def test_restore_skipped_when_no_artwork_at_dispatch(self, tmp_path: Path) -> None:
        """Restore still succeeds when dispatch has NFO but no artwork files."""
        dispatch_dir = tmp_path / "dispatched" / "Mikado (2024)"
        dispatch_dir.mkdir(parents=True)
        nfo_file = dispatch_dir / "Mikado (2024).nfo"
        nfo_file.write_text(_AGREEING_NFO)

        staging_dir = tmp_path / "staging" / "Mikado (2024)"
        staging_dir.mkdir(parents=True)

        db_path = tmp_path / "library.db"
        conn = sqlite3.connect(str(db_path))
        apply_migrations(conn, MIGRATIONS_DIR)
        _seed_movie(conn, "Mikado", str(dispatch_dir), tmdb_id=_AGREEING_ID)
        conn.close()

        config = _make_config(db_path)

        outcome = _restore_from_db(config, False, staging_dir, "Mikado", 2024)
        assert isinstance(outcome, Restored)
        assert outcome.files_copied == 1  # NFO only
        assert outcome.nfo_path == staging_dir / "Mikado (2024).nfo"
        assert (staging_dir / "Mikado (2024).nfo").exists()

    def test_restore_with_str_db_path_succeeds(self, tmp_path: Path) -> None:
        """db_path passed as str (not Path) is converted and restore succeeds."""
        dispatch_dir = tmp_path / "dispatched" / "Mikado (2024)"
        dispatch_dir.mkdir(parents=True)
        nfo_file = dispatch_dir / "Mikado (2024).nfo"
        nfo_file.write_text(_AGREEING_NFO)

        staging_dir = tmp_path / "staging" / "Mikado (2024)"
        staging_dir.mkdir(parents=True)

        db_path = tmp_path / "library.db"
        conn = sqlite3.connect(str(db_path))
        apply_migrations(conn, MIGRATIONS_DIR)
        _seed_movie(conn, "Mikado", str(dispatch_dir), tmdb_id=_AGREEING_ID)
        conn.close()

        config = _make_config(str(db_path))  # str, not Path

        outcome = _restore_from_db(config, False, staging_dir, "Mikado", 2024)
        assert isinstance(outcome, Restored)
        assert outcome.files_copied == 1  # NFO only (no artwork)
        assert (staging_dir / "Mikado (2024).nfo").exists()

    def test_restore_partial_copy_rolls_back(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Partial copy is rolled back when artwork copy fails mid-way."""
        dispatch_dir = tmp_path / "dispatched" / "Mikado (2024)"
        dispatch_dir.mkdir(parents=True)
        nfo_file = dispatch_dir / "Mikado (2024).nfo"
        nfo_file.write_text(_AGREEING_NFO)
        (dispatch_dir / "poster.jpg").write_bytes(b"\xff\xd8\xff\xe0")
        (dispatch_dir / "fanart.jpg").write_bytes(b"\xff\xd8\xff\xe1")

        staging_dir = tmp_path / "staging" / "Mikado (2024)"
        staging_dir.mkdir(parents=True)

        db_path = tmp_path / "library.db"
        conn = sqlite3.connect(str(db_path))
        apply_migrations(conn, MIGRATIONS_DIR)
        _seed_movie(conn, "Mikado", str(dispatch_dir), tmdb_id=_AGREEING_ID)
        conn.close()

        def failing(*_: object, **__: object) -> None:
            """Refuse the first image, the NFO being copied."""
            raise OSError("Simulated disk full")

        monkeypatch.setattr(_db_restore, "place_image", failing)

        config = _make_config(db_path)

        with caplog.at_level(logging.WARNING, logger="scraper"):
            outcome = _restore_from_db(config, False, staging_dir, "Mikado", 2024)

        assert isinstance(outcome, CopyFailed)
        assert outcome.files_rolled_back == 1  # NFO was copied first
        assert "Simulated disk full" in outcome.error

        # NFO was copied first, so it must be rolled back
        nfo_dest = staging_dir / "Mikado (2024).nfo"
        assert not nfo_dest.exists(), "copied NFO should be rolled back"

        assert any("movie_db_restore_failed" in r.message for r in caplog.records)

    def test_a_staged_file_of_the_same_name_is_never_written_over_nor_rolled_back(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A staged artwork named like the library's is kept, also when the copy fails mid-way (row 835).

        The copy wrote over it, and the rollback of a failed copy then unlinked it: a staged original lost.
        """
        dispatch_dir = tmp_path / "dispatched" / "Mikado (2024)"
        dispatch_dir.mkdir(parents=True)
        (dispatch_dir / "Mikado (2024).nfo").write_text(_AGREEING_NFO)
        (dispatch_dir / "fanart.jpg").write_bytes(b"library fanart")
        (dispatch_dir / "poster.jpg").write_bytes(b"library poster")
        staging_dir = tmp_path / "staging" / "Mikado (2024)"
        staging_dir.mkdir(parents=True)
        (staging_dir / "fanart.jpg").write_bytes(b"staged original")
        db_path = tmp_path / "library.db"
        conn = sqlite3.connect(str(db_path))
        apply_migrations(conn, MIGRATIONS_DIR)
        _seed_movie(conn, "Mikado", str(dispatch_dir), tmdb_id=_AGREEING_ID)
        conn.close()

        def failing(place: Path, content: bytes, *, only_free: bool) -> None:
            """Refuse the poster, the one image the staged folder lacks."""
            assert place.name == "poster.jpg"
            raise OSError("Simulated disk full")

        monkeypatch.setattr(_db_restore, "place_image", failing)

        outcome = _restore_from_db(_make_config(db_path), False, staging_dir, "Mikado", 2024)

        assert isinstance(outcome, CopyFailed)
        assert (staging_dir / "fanart.jpg").read_bytes() == b"staged original"
        assert sorted(entry.name for entry in staging_dir.iterdir()) == ["fanart.jpg"]

    def test_an_image_that_comes_while_the_library_s_is_read_is_kept(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A slow disk gives the library's poster; a person's came in the staged folder meanwhile: it stays."""
        dispatch_dir = tmp_path / "dispatched" / "Mikado (2024)"
        dispatch_dir.mkdir(parents=True)
        (dispatch_dir / "Mikado (2024).nfo").write_text(_AGREEING_NFO)
        (dispatch_dir / "poster.jpg").write_bytes(b"library poster")
        staging_dir = tmp_path / "staging" / "Mikado (2024)"
        staging_dir.mkdir(parents=True)
        db_path = tmp_path / "library.db"
        conn = sqlite3.connect(str(db_path))
        apply_migrations(conn, MIGRATIONS_DIR)
        _seed_movie(conn, "Mikado", str(dispatch_dir), tmdb_id=_AGREEING_ID)
        conn.close()
        lexists = _db_restore.os.path.lexists

        def looked(path: Path) -> bool:
            """Have the person's come right after the restore saw the place free."""
            found = lexists(path)
            if Path(path) == staging_dir / "poster.jpg" and not found:
                Path(path).write_bytes(b"a person's")
            return found

        monkeypatch.setattr(_db_restore.os.path, "lexists", looked)

        _restore_from_db(_make_config(db_path), False, staging_dir, "Mikado", 2024)

        assert (staging_dir / "poster.jpg").read_bytes() == b"a person's"

    def test_a_staged_nfo_of_the_same_name_is_kept_and_nothing_is_restored(self, tmp_path: Path) -> None:
        """A staged NFO named like the library's is not replaced: the restore is refused, files untouched."""
        dispatch_dir = tmp_path / "dispatched" / "Mikado (2024)"
        dispatch_dir.mkdir(parents=True)
        (dispatch_dir / "Mikado (2024).nfo").write_text(_AGREEING_NFO)
        (dispatch_dir / "poster.jpg").write_bytes(b"library poster")
        staging_dir = tmp_path / "staging" / "Mikado (2024)"
        staging_dir.mkdir(parents=True)
        (staging_dir / "Mikado (2024).nfo").write_text("staged, written by hand")
        db_path = tmp_path / "library.db"
        conn = sqlite3.connect(str(db_path))
        apply_migrations(conn, MIGRATIONS_DIR)
        _seed_movie(conn, "Mikado", str(dispatch_dir), tmdb_id=_AGREEING_ID)
        conn.close()

        outcome = _restore_from_db(_make_config(db_path), False, staging_dir, "Mikado", 2024)

        assert isinstance(outcome, StagedNfoKept)
        assert (staging_dir / "Mikado (2024).nfo").read_text() == "staged, written by hand"
        assert sorted(entry.name for entry in staging_dir.iterdir()) == ["Mikado (2024).nfo"]

    def test_restore_returns_nomatch_for_unknown_movie(self, tmp_path: Path) -> None:
        """No DB match → NoMatch outcome (type enforces caller handling)."""
        db_path = tmp_path / "library.db"
        conn = sqlite3.connect(str(db_path))
        apply_migrations(conn, MIGRATIONS_DIR)
        conn.close()

        config = _make_config(db_path)

        outcome = _restore_from_db(config, False, Path("/staging"), "Unknown Movie", 2024)
        assert isinstance(outcome, NoMatch)
        assert outcome.title == "Unknown Movie"

    def test_restore_skipped_ambiguous_nfo(self, tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
        """Multiple NFO files at dispatch → AmbiguousNfo outcome."""
        dispatch_dir = tmp_path / "dispatched" / "Mikado (2024)"
        dispatch_dir.mkdir(parents=True)
        (dispatch_dir / "movie.nfo").write_text("<movie><title>Mikado</title></movie>")
        (dispatch_dir / "Mikado (2024).nfo").write_text("<movie><title>Mikado</title></movie>")

        staging_dir = tmp_path / "staging" / "Mikado (2024)"
        staging_dir.mkdir(parents=True)

        db_path = tmp_path / "library.db"
        conn = sqlite3.connect(str(db_path))
        apply_migrations(conn, MIGRATIONS_DIR)
        item_id = _seed_movie(conn, "Mikado", str(dispatch_dir))
        conn.close()

        config = _make_config(db_path)

        with caplog.at_level(logging.INFO, logger="scraper"):
            outcome = _restore_from_db(config, False, staging_dir, "Mikado", 2024)
        assert isinstance(outcome, AmbiguousNfo)
        assert outcome.item_id == item_id
        assert len(outcome.candidates) == 2
        assert any("movie_db_restore_skipped_ambiguous_nfo" in r.message for r in caplog.records)

    def test_restore_skipped_no_nfo_at_dispatch(self, tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
        """Dispatch dir exists but has no NFO files → NoNfoAtDispatch outcome."""
        dispatch_dir = tmp_path / "dispatched" / "Mikado (2024)"
        dispatch_dir.mkdir(parents=True)
        # No NFO file — only artwork
        (dispatch_dir / "poster.jpg").write_bytes(b"\xff\xd8\xff\xe0")

        staging_dir = tmp_path / "staging" / "Mikado (2024)"
        staging_dir.mkdir(parents=True)

        db_path = tmp_path / "library.db"
        conn = sqlite3.connect(str(db_path))
        apply_migrations(conn, MIGRATIONS_DIR)
        item_id = _seed_movie(conn, "Mikado", str(dispatch_dir))
        conn.close()

        config = _make_config(db_path)

        with caplog.at_level(logging.INFO, logger="scraper"):
            outcome = _restore_from_db(config, False, staging_dir, "Mikado", 2024)
        assert isinstance(outcome, NoNfoAtDispatch)
        assert outcome.item_id == item_id
        assert str(dispatch_dir) in outcome.dispatch_path
        assert any("movie_db_restore_skipped_no_nfo_at_dispatch" in r.message for r in caplog.records)


class TestRestoreIdentity:
    """Row 592: the restore matches the filed film by identity, never by the title alone."""

    @staticmethod
    def _filed(tmp_path: Path, year: int, tmdb_id: str | None) -> tuple[Path, Path]:
        """Seed one filed Mikado (an NFO naming its id, a poster) and return (db, dispatch dir)."""
        dispatch_dir = tmp_path / "dispatched" / f"Mikado ({year})"
        dispatch_dir.mkdir(parents=True)
        (dispatch_dir / f"Mikado ({year}).nfo").write_text(
            f'<movie><title>Mikado</title><year>{year}</year><uniqueid type="tmdb">{tmdb_id}</uniqueid></movie>'
        )
        (dispatch_dir / "poster.jpg").write_bytes(b"\xff\xd8\xff\xe0")
        db_path = tmp_path / "library.db"
        conn = sqlite3.connect(str(db_path))
        apply_migrations(conn, MIGRATIONS_DIR)
        _seed_movie(conn, "Mikado", str(dispatch_dir), year=year, tmdb_id=tmdb_id)
        conn.close()
        return db_path, dispatch_dir

    def test_namesake_of_another_year_is_not_restored(self, tmp_path: Path) -> None:
        """A staged Mikado (2024) with no id must not inherit the filed Mikado (2019)."""
        db_path, _ = self._filed(tmp_path, 2019, "111")
        staging_dir = tmp_path / "staging" / "Mikado (2024)"
        staging_dir.mkdir(parents=True)

        outcome = _restore_from_db(_make_config(db_path), False, staging_dir, "Mikado", 2024)

        assert isinstance(outcome, NoMatch)
        assert list(staging_dir.iterdir()) == []

    def test_namesake_with_another_provider_id_is_not_restored(self, tmp_path: Path) -> None:
        """Same title AND year, but the staged NFO names another TMDB id: no restore."""
        db_path, _ = self._filed(tmp_path, 2024, "111")
        staging_dir = tmp_path / "staging" / "Mikado (2024)"
        staging_dir.mkdir(parents=True)
        (staging_dir / "Mikado (2024).nfo").write_text('<movie><uniqueid type="tmdb">222</uniqueid></movie>')

        outcome = _restore_from_db(_make_config(db_path), False, staging_dir, "Mikado", 2024)

        assert isinstance(outcome, NoMatch)
        assert not (staging_dir / "poster.jpg").exists()
        assert "111" not in (staging_dir / "Mikado (2024).nfo").read_text()

    def test_same_provider_id_is_restored_whatever_the_title(self, tmp_path: Path) -> None:
        """The staged NFO naming the filed film's id restores it, even under another folder name."""
        db_path, _ = self._filed(tmp_path, 2019, "111")
        staging_dir = tmp_path / "staging" / "Mikado Remux"
        staging_dir.mkdir(parents=True)
        (staging_dir / "partial.nfo").write_text('<movie><uniqueid type="tmdb">111</uniqueid></movie>')

        outcome = _restore_from_db(_make_config(db_path), False, staging_dir, "Mikado Remux", None)

        assert isinstance(outcome, Restored)
        assert (staging_dir / "poster.jpg").exists()

    def test_no_id_and_no_year_is_not_restored(self, tmp_path: Path) -> None:
        """A staged folder with neither an id nor a year proves nothing: no restore."""
        db_path, _ = self._filed(tmp_path, 2019, "111")
        staging_dir = tmp_path / "staging" / "Mikado"
        staging_dir.mkdir(parents=True)

        outcome = _restore_from_db(_make_config(db_path), False, staging_dir, "Mikado", None)

        assert isinstance(outcome, NoMatch)

    @pytest.mark.parametrize("placeholder", ["0", "None"])
    def test_placeholder_provider_id_is_no_identity(self, tmp_path: Path, placeholder: str) -> None:
        """A leaked placeholder id in the staged NFO restores no film: the lookup falls to title AND year."""
        db_path, _ = self._filed(tmp_path, 2019, placeholder)
        staging_dir = tmp_path / "staging" / "Zulu (2024)"
        staging_dir.mkdir(parents=True)
        (staging_dir / "Zulu (2024).nfo").write_text(f'<movie><uniqueid type="tmdb">{placeholder}</uniqueid></movie>')

        outcome = _restore_from_db(_make_config(db_path), False, staging_dir, "Zulu", 2024)

        assert isinstance(outcome, NoMatch)
        assert not (staging_dir / "poster.jpg").exists()


def _tree(folder: Path) -> dict[str, bytes]:
    """Read every file under *folder*, keyed by its relative path (the byte-for-byte witness)."""
    return {str(p.relative_to(folder)): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


class TestRestoreReadsLibraryNfo:
    """Row 818: the filed NFO is read before it is copied, and one row alone may answer."""

    @staticmethod
    def _db(tmp_path: Path) -> tuple[Path, sqlite3.Connection]:
        """Create an empty ``library.db`` and return it with an open connection."""
        db_path = tmp_path / "library.db"
        conn = sqlite3.connect(str(db_path))
        apply_migrations(conn, MIGRATIONS_DIR)
        return db_path, conn

    @staticmethod
    def _filed(tmp_path: Path, name: str, nfo_text: str) -> Path:
        """Create a filed folder holding one NFO (*nfo_text*) and a poster."""
        dispatch_dir = tmp_path / "dispatched" / name
        dispatch_dir.mkdir(parents=True)
        (dispatch_dir / "Mikado.nfo").write_text(nfo_text)
        (dispatch_dir / "poster.jpg").write_bytes(b"\xff\xd8\xff\xe0filed")
        return dispatch_dir

    @staticmethod
    def _staged(tmp_path: Path, nfo_text: str | None = None) -> Path:
        """Create the staged folder: a release poster of its own (which a copy would overwrite), maybe an NFO."""
        staging_dir = tmp_path / "staging" / "Mikado (2024)"
        staging_dir.mkdir(parents=True)
        (staging_dir / "poster.jpg").write_bytes(b"release poster")
        if nfo_text is not None:
            (staging_dir / "Mikado (2024).nfo").write_text(nfo_text)
        return staging_dir

    def _refused(self, tmp_path: Path, staging_dir: Path, db_path: Path, dry_run: bool = False) -> object:
        """Run the restore and assert the staged tree is byte for byte what it was."""
        before = _tree(staging_dir)
        outcome = _restore_from_db(_make_config(db_path), dry_run, staging_dir, "Mikado", 2024)
        assert _tree(staging_dir) == before, "a refused restore must copy nothing into staging"
        return outcome

    def test_library_nfo_naming_another_id_is_refused(self, tmp_path: Path) -> None:
        """The filed NFO names TMDB 930002, its row 930001: another film, refused."""
        db_path, conn = self._db(tmp_path)
        folder = self._filed(tmp_path, "Mikado (2024)", '<movie><uniqueid type="tmdb">930002</uniqueid></movie>')
        item_id = _seed_movie(conn, "Mikado", str(folder), tmdb_id=_AGREEING_ID)
        conn.close()

        outcome = self._refused(tmp_path, self._staged(tmp_path), db_path)

        assert isinstance(outcome, LibraryNfoMismatch)
        assert outcome.item_id == item_id
        assert "930002" in outcome.reason and _AGREEING_ID in outcome.reason

    def test_library_nfo_sharing_no_provider_with_its_row_is_refused(self, tmp_path: Path) -> None:
        """The filed NFO names only an IMDB id, its row only a TMDB id: nothing proven, refused."""
        db_path, conn = self._db(tmp_path)
        folder = self._filed(tmp_path, "Mikado (2024)", '<movie><uniqueid type="imdb">tt0930001</uniqueid></movie>')
        _seed_movie(conn, "Mikado", str(folder), tmdb_id=_AGREEING_ID)
        conn.close()

        outcome = self._refused(tmp_path, self._staged(tmp_path), db_path)

        assert isinstance(outcome, LibraryNfoMismatch)
        assert outcome.reason == "no provider in common with the row"

    @pytest.mark.parametrize(
        "nfo_text",
        [
            "<movie><title>Mikado</title></movie>",
            '<movie><uniqueid type="tmdb">0</uniqueid></movie>',
        ],
        ids=["no-id", "placeholder-id"],
    )
    def test_library_nfo_with_no_id_is_refused(self, tmp_path: Path, nfo_text: str) -> None:
        """A filed NFO carrying no usable id (none, a placeholder) proves nothing: refused."""
        db_path, conn = self._db(tmp_path)
        folder = self._filed(tmp_path, "Mikado (2024)", nfo_text)
        _seed_movie(conn, "Mikado", str(folder), tmdb_id=_AGREEING_ID)
        conn.close()

        outcome = self._refused(tmp_path, self._staged(tmp_path), db_path)

        assert isinstance(outcome, LibraryNfoNoId)

    def test_unreadable_library_nfo_is_its_own_outcome(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """An I/O error reading the filed NFO is neither « no NFO » nor « no id »: its own refusal."""
        db_path, conn = self._db(tmp_path)
        folder = self._filed(tmp_path, "Mikado (2024)", _AGREEING_NFO)
        _seed_movie(conn, "Mikado", str(folder), tmdb_id=_AGREEING_ID)
        conn.close()
        real_read_bytes = Path.read_bytes

        def failing_read_bytes(path: Path) -> bytes:
            if path.parent == folder and path.suffix == ".nfo":
                raise PermissionError(13, "Permission denied")
            return real_read_bytes(path)

        monkeypatch.setattr(Path, "read_bytes", failing_read_bytes)
        staging_dir = self._staged(tmp_path)
        before = {p.name: real_read_bytes(p) for p in staging_dir.iterdir()}

        outcome = _restore_from_db(_make_config(db_path), False, staging_dir, "Mikado", 2024)

        assert isinstance(outcome, LibraryNfoUnreadable)
        assert "Permission denied" in outcome.error
        assert {p.name: real_read_bytes(p) for p in staging_dir.iterdir()} == before

    def test_unparsable_library_nfo_is_unreadable(self, tmp_path: Path) -> None:
        """A filed NFO that does not parse is unreadable, not « no id »: its parse error is the outcome."""
        db_path, conn = self._db(tmp_path)
        folder = self._filed(tmp_path, "Mikado (2024)", "<movie><title>Mikado</title")
        _seed_movie(conn, "Mikado", str(folder), tmdb_id=_AGREEING_ID)
        conn.close()

        outcome = self._refused(tmp_path, self._staged(tmp_path), db_path)

        assert isinstance(outcome, LibraryNfoUnreadable)
        assert outcome.nfo_path == str(folder / "Mikado.nfo")

    def test_ids_title_and_year_are_judged_on_one_read(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """The filed NFO is read once: its ids are not taken from a second read of a file that changed.

        The read returns an NFO naming the row's film by title and year but with no id; the file on
        disk now holds the agreeing NFO. Judged on the bytes it read, the restore finds no id.
        """
        db_path, conn = self._db(tmp_path)
        folder = self._filed(tmp_path, "Mikado (2024)", _AGREEING_NFO)
        _seed_movie(conn, "Mikado", str(folder), tmdb_id=_AGREEING_ID)
        conn.close()
        real_read_bytes = Path.read_bytes

        def first_read(path: Path) -> bytes:
            if path.parent == folder and path.suffix == ".nfo":
                return b"<movie><title>Mikado</title><year>2024</year></movie>"
            return real_read_bytes(path)

        monkeypatch.setattr(Path, "read_bytes", first_read)

        outcome = self._refused(tmp_path, self._staged(tmp_path), db_path)

        assert isinstance(outcome, LibraryNfoNoId)

    def test_two_rows_of_one_title_and_year_are_an_ambiguity(self, tmp_path: Path) -> None:
        """Two filed films of the staged title and year, the staged folder with no id: neither is restored."""
        db_path, conn = self._db(tmp_path)
        one = self._filed(tmp_path, "one", '<movie><uniqueid type="tmdb">930001</uniqueid></movie>')
        two = self._filed(tmp_path, "two", '<movie><uniqueid type="tmdb">930002</uniqueid></movie>')
        first = _seed_movie(conn, "Mikado", str(one), tmdb_id="930001")
        second = _seed_movie(conn, "Mikado", str(two), tmdb_id="930002")
        conn.close()

        outcome = self._refused(tmp_path, self._staged(tmp_path), db_path)

        assert isinstance(outcome, AmbiguousRow)
        assert outcome.basis == "title_year"
        assert set(outcome.item_ids) == {first, second}

    def test_two_rows_holding_the_staged_id_are_an_ambiguity(self, tmp_path: Path) -> None:
        """The staged NFO's id is held by two filed rows: neither is restored."""
        db_path, conn = self._db(tmp_path)
        one = self._filed(tmp_path, "one", _AGREEING_NFO)
        two = self._filed(tmp_path, "two", _AGREEING_NFO)
        _seed_movie(conn, "Mikado", str(one), year=2019, tmdb_id=_AGREEING_ID)
        _seed_movie(conn, "Mikado", str(two), year=2020, tmdb_id=_AGREEING_ID)
        conn.close()
        staging_dir = self._staged(tmp_path, nfo_text=f'<movie><uniqueid type="tmdb">{_AGREEING_ID}</uniqueid></movie>')

        outcome = self._refused(tmp_path, staging_dir, db_path)

        assert isinstance(outcome, AmbiguousRow)
        assert outcome.basis == "staged_id"

    @pytest.mark.parametrize(("provider", "value"), [("tmdb", "930001"), ("imdb", "tt0930001"), ("tvdb", "930001")])
    def test_library_nfo_id_held_by_another_row_is_an_ambiguity(
        self, tmp_path: Path, provider: str, value: str
    ) -> None:
        """The one matched row agrees with its NFO, but another filed film holds that id too: refused.

        Route A of row 818: the dispatch would find its target by that id and could pick the other film.
        Each provider family alone (NFO and both rows carry only that provider).
        """
        db_path, conn = self._db(tmp_path)
        nfo = f'<movie><title>Mikado</title><uniqueid type="{provider}">{value}</uniqueid></movie>'
        folder = self._filed(tmp_path, "Mikado (2024)", nfo)
        other = self._filed(tmp_path, "Zulu (1999)", nfo)
        item_id = _seed_movie(conn, "Mikado", str(folder))
        other_id = _seed_movie(conn, "Zulu", str(other), year=1999)
        conn.execute(
            "UPDATE media_item SET external_ids_json = ? WHERE id IN (?, ?)",
            (json.dumps({provider: {"series_id": value}}), item_id, other_id),
        )
        conn.commit()
        conn.close()

        outcome = self._refused(tmp_path, self._staged(tmp_path), db_path)

        assert isinstance(outcome, AmbiguousRow)
        assert outcome.basis == "library_nfo_id"
        assert outcome.item_ids == (item_id, other_id)

    def test_show_row_holding_the_same_number_does_not_block_a_film(self, tmp_path: Path) -> None:
        """A show row of the same title, year and TMDB number is another namespace: the film still restores.

        TMDB numbers movies and shows apart, so one number can name both; only movie rows count.
        """
        db_path, conn = self._db(tmp_path)
        folder = self._filed(tmp_path, "Mikado (2024)", _AGREEING_NFO)
        _seed_movie(conn, "Mikado", str(folder), tmdb_id=_AGREEING_ID)
        show_id = _seed_movie(conn, "Mikado", str(tmp_path / "show"), tmdb_id=_AGREEING_ID)
        conn.execute("UPDATE media_item SET kind = 'show', category_id = 'tv_shows' WHERE id = ?", (show_id,))
        conn.commit()
        conn.close()

        outcome = _restore_from_db(_make_config(db_path), False, self._staged(tmp_path), "Mikado", 2024)

        assert isinstance(outcome, Restored)

    @pytest.mark.parametrize("status", _NON_VALID_STATUSES)
    def test_library_nfo_id_held_by_a_non_valid_row_is_an_ambiguity(self, tmp_path: Path, status: str | None) -> None:
        """Another row holding the NFO's id is counted whatever its status: the dispatch's id lookup reads them all.

        Correction round 1 (the auditor, 2026-12-23) reverses the first round's « valid rows only »:
        ``item_repo.find_by_external_id`` filters no ``nfo_status``.
        """
        db_path, conn = self._db(tmp_path)
        folder = self._filed(tmp_path, "Mikado (2024)", _AGREEING_NFO)
        item_id = _seed_movie(conn, "Mikado", str(folder), tmdb_id=_AGREEING_ID)
        other_id = _seed_movie(conn, "Zulu", str(tmp_path / "gone"), year=1999, tmdb_id=_AGREEING_ID)
        conn.execute("UPDATE media_item SET nfo_status = ? WHERE id = ?", (status, other_id))
        conn.commit()
        conn.close()

        outcome = self._refused(tmp_path, self._staged(tmp_path), db_path)

        assert isinstance(outcome, AmbiguousRow)
        assert outcome.basis == "library_nfo_id"
        assert outcome.item_ids == (item_id, other_id)

    @pytest.mark.parametrize("status", _NON_VALID_STATUSES)
    def test_title_year_homonym_at_any_status_is_an_ambiguity(self, tmp_path: Path, status: str | None) -> None:
        """A second film of the staged title and year counts whatever its row's status."""
        db_path, conn = self._db(tmp_path)
        one = self._filed(tmp_path, "one", '<movie><uniqueid type="tmdb">930001</uniqueid></movie>')
        first = _seed_movie(conn, "Mikado", str(one), tmdb_id="930001")
        second = _seed_movie(conn, "Mikado", str(tmp_path / "two"), tmdb_id="930002")
        conn.execute("UPDATE media_item SET nfo_status = ? WHERE id = ?", (status, second))
        conn.commit()
        conn.close()

        outcome = self._refused(tmp_path, self._staged(tmp_path), db_path)

        assert isinstance(outcome, AmbiguousRow)
        assert outcome.basis == "title_year"
        assert set(outcome.item_ids) == {first, second}

    @pytest.mark.parametrize("status", _NON_VALID_STATUSES)
    def test_staged_id_held_by_a_row_at_any_status_is_an_ambiguity(self, tmp_path: Path, status: str | None) -> None:
        """A second row holding the staged id counts whatever its status."""
        db_path, conn = self._db(tmp_path)
        one = self._filed(tmp_path, "one", _AGREEING_NFO)
        _seed_movie(conn, "Mikado", str(one), year=2019, tmdb_id=_AGREEING_ID)
        second = _seed_movie(conn, "Mikado", str(tmp_path / "two"), year=2020, tmdb_id=_AGREEING_ID)
        conn.execute("UPDATE media_item SET nfo_status = ? WHERE id = ?", (status, second))
        conn.commit()
        conn.close()
        staging_dir = self._staged(tmp_path, nfo_text=f'<movie><uniqueid type="tmdb">{_AGREEING_ID}</uniqueid></movie>')

        outcome = self._refused(tmp_path, staging_dir, db_path)

        assert isinstance(outcome, AmbiguousRow)
        assert outcome.basis == "staged_id"

    @pytest.mark.parametrize("status", _NON_VALID_STATUSES)
    def test_single_row_not_valid_is_no_match(self, tmp_path: Path, status: str | None) -> None:
        """The row restored FROM must be valid: a lone non-valid row restores nothing (as before)."""
        db_path, conn = self._db(tmp_path)
        folder = self._filed(tmp_path, "Mikado (2024)", _AGREEING_NFO)
        item_id = _seed_movie(conn, "Mikado", str(folder), tmdb_id=_AGREEING_ID)
        conn.execute("UPDATE media_item SET nfo_status = ? WHERE id = ?", (status, item_id))
        conn.commit()
        conn.close()

        outcome = self._refused(tmp_path, self._staged(tmp_path), db_path)

        assert isinstance(outcome, NoMatch)

    def test_counted_statuses_are_every_status_the_schema_allows(self) -> None:
        """The parametrised non-valid statuses cover the schema: a new status fails here first."""
        assert set(_NON_VALID_STATUSES) | {"valid"} == {*get_args(NfoStatus), None}

    @pytest.mark.parametrize("status", [*_NON_VALID_STATUSES, "valid"])
    def test_restore_counts_every_row_the_dispatch_lookup_can_pick(self, tmp_path: Path, status: str | None) -> None:
        """Pins the two populations together: a row the dispatch's id lookup returns is one the restore counts.

        For each status the schema allows, the other row is the newest: ``find_by_external_id``
        (the dispatch's provider-id pass) returns it, and the restore refuses as ambiguous.
        """
        db_path, conn = self._db(tmp_path)
        folder = self._filed(tmp_path, "Mikado (2024)", _AGREEING_NFO)
        _seed_movie(conn, "Mikado", str(folder), tmdb_id=_AGREEING_ID)
        other_id = _seed_movie(conn, "Zulu", str(tmp_path / "gone"), year=1999, tmdb_id=_AGREEING_ID)
        conn.execute(
            "UPDATE media_item SET nfo_status = ?, date_modified = date_modified + 100 WHERE id = ?", (status, other_id)
        )
        conn.commit()
        picked = item_repo.find_by_external_id(conn, "tmdb", _AGREEING_ID, "movie")
        conn.close()
        assert picked is not None and picked[0].id == other_id, "the dispatch lookup must see the other row"

        outcome = self._refused(tmp_path, self._staged(tmp_path), db_path)

        assert isinstance(outcome, AmbiguousRow)
        assert other_id in outcome.item_ids

    @pytest.mark.parametrize(
        "nfo_year",
        [
            pytest.param(2023, id="other-year"),
            pytest.param(None, id="no-year"),
            pytest.param("2024-05-01", id="a-date"),
        ],
    )
    def test_library_nfo_year_not_the_staged_year_is_refused(self, tmp_path: Path, nfo_year: int | str | None) -> None:
        """The NFO's year is not its row's (or is absent): it does not name the staged film (v0 wave 4)."""
        year_tag = f"<year>{nfo_year}</year>" if nfo_year is not None else ""
        db_path, conn = self._db(tmp_path)
        nfo = f'<movie><title>Mikado</title>{year_tag}<uniqueid type="tmdb">{_AGREEING_ID}</uniqueid></movie>'
        folder = self._filed(tmp_path, "Mikado (2024)", nfo)
        _seed_movie(conn, "Mikado", str(folder), tmdb_id=_AGREEING_ID)
        conn.close()

        outcome = self._refused(tmp_path, self._staged(tmp_path), db_path)

        assert isinstance(outcome, LibraryNfoMismatch)
        assert outcome.reason.startswith("nfo_year")

    def test_library_nfo_year_not_the_row_year_is_refused_on_the_staged_id_basis(self, tmp_path: Path) -> None:
        """Found by the staged NFO's id, under a folder with no year: the filed NFO must name the ROW's year."""
        db_path, conn = self._db(tmp_path)
        nfo = f'<movie><title>Mikado</title><year>2018</year><uniqueid type="tmdb">{_AGREEING_ID}</uniqueid></movie>'
        folder = self._filed(tmp_path, "Mikado (2019)", nfo)
        _seed_movie(conn, "Mikado", str(folder), year=2019, tmdb_id=_AGREEING_ID)
        conn.close()
        staging_dir = tmp_path / "staging" / "Mikado Remux"
        staging_dir.mkdir(parents=True)
        (staging_dir / "partial.nfo").write_text(f'<movie><uniqueid type="tmdb">{_AGREEING_ID}</uniqueid></movie>')
        before = _tree(staging_dir)

        outcome = _restore_from_db(_make_config(db_path), False, staging_dir, "Mikado Remux", None)

        assert isinstance(outcome, LibraryNfoMismatch)
        assert outcome.reason == "nfo_year 2018 != row 2019"
        assert _tree(staging_dir) == before

    def test_row_with_no_year_is_refused(self, tmp_path: Path) -> None:
        """A row with no year proves no year: the filed NFO is refused whatever year it names."""
        db_path, conn = self._db(tmp_path)
        folder = self._filed(tmp_path, "Mikado", _AGREEING_NFO)
        _seed_movie(conn, "Mikado", str(folder), year=None, tmdb_id=_AGREEING_ID)
        conn.close()
        staging_dir = self._staged(tmp_path, nfo_text=f'<movie><uniqueid type="tmdb">{_AGREEING_ID}</uniqueid></movie>')

        outcome = self._refused(tmp_path, staging_dir, db_path)

        assert isinstance(outcome, LibraryNfoMismatch)
        assert outcome.reason == "nfo_year 2024 != row none"

    @pytest.mark.parametrize(
        ("nfo_titles", "reason"),
        [
            pytest.param("<title>Mikado 2</title>", "nfo_title Mikado 2 != row Mikado", id="sequel-same-year"),
            pytest.param("<title>Brask Harbor</title>", "nfo_title Brask Harbor != row Mikado", id="other-film"),
            pytest.param("", "nfo_title none != row Mikado", id="no-title"),
        ],
    )
    def test_library_nfo_title_not_the_row_title_is_refused(self, tmp_path: Path, nfo_titles: str, reason: str) -> None:
        """Row 929: the filed NFO must name its row's title by the sequel rule, the year alone is not enough."""
        db_path, conn = self._db(tmp_path)
        nfo = f'<movie>{nfo_titles}<year>2024</year><uniqueid type="tmdb">{_AGREEING_ID}</uniqueid></movie>'
        folder = self._filed(tmp_path, "Mikado (2024)", nfo)
        _seed_movie(conn, "Mikado", str(folder), tmdb_id=_AGREEING_ID)
        conn.close()

        outcome = self._refused(tmp_path, self._staged(tmp_path), db_path)

        assert isinstance(outcome, LibraryNfoMismatch)
        assert outcome.reason == reason

    @pytest.mark.parametrize(
        ("known", "restored"),
        [
            pytest.param(("Port-Brask", "Mikado"), True, id="translation"),
            pytest.param(("Port-Brask", "Mikado 2"), False, id="sequel"),
            pytest.param(TimeoutError("slow"), False, id="unread"),
        ],
    )
    def test_a_filed_nfo_in_another_language_is_its_rows_film(
        self, tmp_path: Path, known: tuple[str, ...] | Exception, restored: bool
    ) -> None:
        """Sheet and row hold one TMDB id under two titles: restored when TMDB knows the film by the row's."""
        db_path, conn = self._db(tmp_path)
        nfo = (
            f'<movie><title>Port-Brask</title><year>2024</year><uniqueid type="tmdb">{_AGREEING_ID}</uniqueid></movie>'
        )
        _seed_movie(conn, "Mikado", str(self._filed(tmp_path, "Mikado (2024)", nfo)), tmdb_id=_AGREEING_ID)
        conn.close()
        known_titles = MagicMock(side_effect=known if isinstance(known, Exception) else [known])

        outcome = _restore_from_db(
            _make_config(db_path), False, self._staged(tmp_path), "Mikado", 2024, known_titles=known_titles
        )

        known_titles.assert_called_once_with(int(_AGREEING_ID))
        assert isinstance(outcome, Restored if restored else LibraryNfoMismatch)

    @pytest.mark.parametrize(
        ("nfo_title", "row_title"),
        [
            pytest.param("Mikado (2024)", "Mikado", id="nfo-title-holds-the-year"),
            pytest.param("Mikado", "Mikado (2024)", id="row-title-holds-the-year"),
        ],
    )
    def test_the_compared_year_inside_a_title_is_left_out(self, tmp_path: Path, nfo_title: str, row_title: str) -> None:
        """The year compared apart, written inside either title, does not make another film."""
        db_path, conn = self._db(tmp_path)
        nfo = (
            f'<movie><title>{nfo_title}</title><year>2024</year><uniqueid type="tmdb">{_AGREEING_ID}</uniqueid></movie>'
        )
        folder = self._filed(tmp_path, "Mikado (2024)", nfo)
        _seed_movie(conn, row_title, str(folder), tmdb_id=_AGREEING_ID)
        conn.close()

        # The staged NFO carries the row's id, so the row is found whatever its title.
        staging_dir = self._staged(tmp_path, nfo_text=f'<movie><uniqueid type="tmdb">{_AGREEING_ID}</uniqueid></movie>')

        outcome = _restore_from_db(_make_config(db_path), False, staging_dir, "Mikado", 2024)

        assert isinstance(outcome, Restored)

    def test_a_year_like_word_that_is_not_the_compared_year_is_refused(self, tmp_path: Path) -> None:
        """« Mikado 2049 » of 2024 is not « Mikado » of 2024: only the compared year may be left out (row 861)."""
        db_path, conn = self._db(tmp_path)
        nfo = (
            f'<movie><title>Mikado 2049</title><year>2024</year><uniqueid type="tmdb">{_AGREEING_ID}</uniqueid></movie>'
        )
        folder = self._filed(tmp_path, "Mikado (2024)", nfo)
        _seed_movie(conn, "Mikado", str(folder), tmdb_id=_AGREEING_ID)
        conn.close()

        outcome = self._refused(tmp_path, self._staged(tmp_path), db_path)

        assert isinstance(outcome, LibraryNfoMismatch)
        assert outcome.reason == "nfo_title Mikado 2049 != row Mikado"

    def test_library_nfo_naming_its_row_by_the_original_title_is_restored(self, tmp_path: Path) -> None:
        """Control: a localised title whose original title is the row's, articles aside, still restores."""
        db_path, conn = self._db(tmp_path)
        nfo = (
            "<movie><title>Kelto Ridge</title><originaltitle>The Mikado</originaltitle><year>2024</year>"
            f'<uniqueid type="tmdb">{_AGREEING_ID}</uniqueid></movie>'
        )
        folder = self._filed(tmp_path, "Mikado (2024)", nfo)
        _seed_movie(conn, "Mikado", str(folder), tmdb_id=_AGREEING_ID)
        conn.close()

        outcome = _restore_from_db(_make_config(db_path), False, self._staged(tmp_path), "Mikado", 2024)

        assert isinstance(outcome, Restored)

    def test_refusal_holds_in_dry_run(self, tmp_path: Path) -> None:
        """A dry run reports the refusal, not a would-copy."""
        db_path, conn = self._db(tmp_path)
        folder = self._filed(tmp_path, "Mikado (2024)", '<movie><uniqueid type="tmdb">930002</uniqueid></movie>')
        _seed_movie(conn, "Mikado", str(folder), tmdb_id=_AGREEING_ID)
        conn.close()

        outcome = self._refused(tmp_path, self._staged(tmp_path), db_path, dry_run=True)

        assert isinstance(outcome, LibraryNfoMismatch)

    @pytest.mark.parametrize("external_ids_json", ["[]", '{"tmdb": "930001"}'])
    def test_row_with_unreadable_ids_is_refused(self, tmp_path: Path, external_ids_json: str) -> None:
        """A row whose ``external_ids_json`` names no readable id proves nothing about the NFO: refused."""
        db_path, conn = self._db(tmp_path)
        folder = self._filed(tmp_path, "Mikado (2024)", _AGREEING_NFO)
        item_id = _seed_movie(conn, "Mikado", str(folder), tmdb_id=_AGREEING_ID)
        conn.execute("UPDATE media_item SET external_ids_json = ? WHERE id = ?", (external_ids_json, item_id))
        conn.commit()
        conn.close()

        outcome = self._refused(tmp_path, self._staged(tmp_path), db_path)

        assert isinstance(outcome, LibraryNfoMismatch)
        assert outcome.reason == "no provider in common with the row"
