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
from unittest.mock import MagicMock

import pytest

from personalscraper.indexer.db import apply_migrations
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
    _restore_from_db,
)

MIGRATIONS_DIR = Path(__file__).parent.parent.parent / "personalscraper" / "indexer" / "migrations"

#: The filed film's TMDB id, held by its row and its NFO alike (row 818: an NFO proves its row's identity).
_AGREEING_ID = "930001"
_AGREEING_NFO = f'<movie><title>Mikado</title><uniqueid type="tmdb">{_AGREEING_ID}</uniqueid></movie>'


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
        import shutil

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

        # Fail only on the 2nd copy2 call (1st = NFO succeeds, 2nd = poster fails)
        real_copy2 = shutil.copy2
        call_count = [0]

        def failing_copy2(src: str, dst: str) -> str:
            call_count[0] += 1
            if call_count[0] == 2:
                raise OSError("Simulated disk full")
            return real_copy2(src, dst)

        monkeypatch.setattr(shutil, "copy2", failing_copy2)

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
            f'<movie><title>Mikado</title><uniqueid type="tmdb">{tmdb_id}</uniqueid></movie>'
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
            "<movie><title>Mikado</title",
        ],
        ids=["no-id", "placeholder-id", "unparsable"],
    )
    def test_library_nfo_with_no_id_is_refused(self, tmp_path: Path, nfo_text: str) -> None:
        """A filed NFO carrying no usable id (none, a placeholder, or no parse) proves nothing: refused."""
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

    def test_library_nfo_id_held_by_another_row_is_an_ambiguity(self, tmp_path: Path) -> None:
        """The one matched row agrees with its NFO, but another filed film holds that id too: refused.

        Route A of row 818: the dispatch would find its target by that id and could pick the other film.
        """
        db_path, conn = self._db(tmp_path)
        folder = self._filed(tmp_path, "Mikado (2024)", _AGREEING_NFO)
        other = self._filed(tmp_path, "Zulu (1999)", _AGREEING_NFO)
        item_id = _seed_movie(conn, "Mikado", str(folder), tmdb_id=_AGREEING_ID)
        other_id = _seed_movie(conn, "Zulu", str(other), year=1999, tmdb_id=_AGREEING_ID)
        conn.close()

        outcome = self._refused(tmp_path, self._staged(tmp_path), db_path)

        assert isinstance(outcome, AmbiguousRow)
        assert outcome.basis == "library_nfo_id"
        assert outcome.item_ids == (item_id, other_id)

    def test_library_nfo_id_held_by_a_non_valid_row_is_not_an_ambiguity(self, tmp_path: Path) -> None:
        """Only a VALID movie row holding the NFO's id makes it ambiguous (the auditor's rule, 2026-12-23)."""
        db_path, conn = self._db(tmp_path)
        folder = self._filed(tmp_path, "Mikado (2024)", _AGREEING_NFO)
        _seed_movie(conn, "Mikado", str(folder), tmdb_id=_AGREEING_ID)
        other_id = _seed_movie(conn, "Zulu", str(tmp_path / "gone"), year=1999, tmdb_id=_AGREEING_ID)
        conn.execute("UPDATE media_item SET nfo_status = 'missing' WHERE id = ?", (other_id,))
        conn.commit()
        conn.close()
        staging_dir = self._staged(tmp_path)

        outcome = _restore_from_db(_make_config(db_path), False, staging_dir, "Mikado", 2024)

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
