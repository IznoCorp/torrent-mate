"""Regression tests for BDD-backed NFO restore on re-ingested movies.

Sub-phase 12.9 — DEVIATION #12 (P2 mineur, BDD stale entries).
"""

from __future__ import annotations

import logging
import sqlite3
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from personalscraper.indexer.db import apply_migrations
from personalscraper.scraper._db_restore import (
    AmbiguousNfo,
    CopyFailed,
    LibraryNfoRefused,
    NoDb,
    NoDispatchPath,
    NoMatch,
    NoNfoAtDispatch,
    Restored,
    _restore_from_db,
)

MIGRATIONS_DIR = Path(__file__).parent.parent.parent / "personalscraper" / "indexer" / "migrations"


def _make_config(db_path: Path | None | str) -> SimpleNamespace:
    """Build a minimal config stub with only ``indexer.db_path`` populated."""
    idx = SimpleNamespace()
    idx.db_path = db_path
    cfg = SimpleNamespace()
    cfg.indexer = idx
    return cfg


_MIKADO_NFO = (
    '<movie><title>Mikado</title><year>2024</year><uniqueid type="tmdb" default="true">910001</uniqueid></movie>'
)


def _seed_movie(
    conn: sqlite3.Connection,
    title: str,
    dispatch_path: str,
    year: int | None = 2024,
    external_ids_json: str = '{"tmdb": {"series_id": "910001"}}',
    nfo_status: str | None = "valid",
    kind: str = "movie",
    modified: int | None = None,
) -> int:
    """Insert a media_item + item_attribute(dispatch_path) and return the item id.

    Args:
        conn: ``library.db`` connection (schema applied).
        title: The row's title.
        dispatch_path: The row's ``dispatch_path`` attribute.
        year: The row's year.
        external_ids_json: The row's provider ids, as a library scan stores them.
        nfo_status: The row's ``nfo_status``.
        kind: ``movie`` or ``show``.
        modified: ``date_modified`` (epoch seconds), now when ``None``.

    Returns:
        The inserted row's id.
    """
    now_s = modified if modified is not None else int(time.time())
    conn.execute(
        "INSERT INTO media_item (kind, title, title_sort, year, category_id, "
        "nfo_status, external_ids_json, date_created, date_modified) "
        "VALUES (?, ?, ?, ?, 'movies', ?, ?, ?, ?)",
        (kind, title, title, year, nfo_status, external_ids_json, now_s, now_s),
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
        nfo_file.write_text(_MIKADO_NFO)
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
        _seed_movie(conn, "Mikado", str(dispatch_dir))
        conn.close()

        config = _make_config(db_path)

        outcome = _restore_from_db(config, False, staging_dir, "Mikado", 2024)
        assert isinstance(outcome, Restored)
        assert outcome.files_copied == 4  # NFO + 3 artwork files
        assert outcome.nfo_path == staging_dir / "Mikado (2024).nfo"

        staging_nfo = staging_dir / "Mikado (2024).nfo"
        assert staging_nfo.exists()
        assert staging_nfo.read_text() == _MIKADO_NFO

        assert (staging_dir / "poster.jpg").exists()
        assert (staging_dir / "fanart.jpg").exists()
        assert (staging_dir / "landscape.jpg").exists()

    def test_restore_dry_run_does_not_copy(self, tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
        """dry_run=True logs what would be copied but does not copy files."""
        dispatch_dir = tmp_path / "dispatched" / "Mikado (2024)"
        dispatch_dir.mkdir(parents=True)
        nfo_file = dispatch_dir / "Mikado (2024).nfo"
        nfo_file.write_text(_MIKADO_NFO)
        poster = dispatch_dir / "poster.jpg"
        poster.write_bytes(b"\xff\xd8\xff\xe0")

        staging_dir = tmp_path / "staging" / "Mikado (2024)"
        staging_dir.mkdir(parents=True)

        db_path = tmp_path / "library.db"
        conn = sqlite3.connect(str(db_path))
        apply_migrations(conn, MIGRATIONS_DIR)
        _seed_movie(conn, "Mikado", str(dispatch_dir))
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
        nfo_file.write_text(_MIKADO_NFO)

        staging_dir = tmp_path / "staging" / "Mikado (2024)"
        staging_dir.mkdir(parents=True)

        db_path = tmp_path / "library.db"
        conn = sqlite3.connect(str(db_path))
        apply_migrations(conn, MIGRATIONS_DIR)
        _seed_movie(conn, "Mikado", str(dispatch_dir))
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
        nfo_file.write_text(_MIKADO_NFO)

        staging_dir = tmp_path / "staging" / "Mikado (2024)"
        staging_dir.mkdir(parents=True)

        db_path = tmp_path / "library.db"
        conn = sqlite3.connect(str(db_path))
        apply_migrations(conn, MIGRATIONS_DIR)
        _seed_movie(conn, "Mikado", str(dispatch_dir))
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
        nfo_file.write_text(_MIKADO_NFO)
        (dispatch_dir / "poster.jpg").write_bytes(b"\xff\xd8\xff\xe0")
        (dispatch_dir / "fanart.jpg").write_bytes(b"\xff\xd8\xff\xe1")

        staging_dir = tmp_path / "staging" / "Mikado (2024)"
        staging_dir.mkdir(parents=True)

        db_path = tmp_path / "library.db"
        conn = sqlite3.connect(str(db_path))
        apply_migrations(conn, MIGRATIONS_DIR)
        _seed_movie(conn, "Mikado", str(dispatch_dir))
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


def _nfo(year: int | None = 2024, **ids: str) -> str:
    """Build a library movie NFO naming ``ids`` (``tmdb="910001"``) and ``year``.

    Args:
        year: The ``<year>`` written, none when ``None``.
        **ids: Provider name to id, each written as a ``<uniqueid>``.

    Returns:
        The NFO text.
    """
    year_tag = f"<year>{year}</year>" if year is not None else ""
    uids = "".join(f'<uniqueid type="{p}">{v}</uniqueid>' for p, v in ids.items())
    return f"<movie><title>Mikado</title>{year_tag}{uids}</movie>"


def _filed_case(
    tmp_path: Path, nfo_text: str, external_ids_json: str = '{"tmdb": {"series_id": "910001"}}'
) -> tuple[Any, Path, Path, sqlite3.Connection]:
    """Seed one filed Mikado (2024) whose single NFO is ``nfo_text``, and an empty staged Mikado (2024).

    Args:
        tmp_path: Test directory.
        nfo_text: The filed folder's NFO.
        external_ids_json: The filed row's ids.

    Returns:
        ``(config, staged folder, filed folder, open library.db connection)``; the caller seeds more
        rows if it needs them, then closes the connection.
    """
    filed = tmp_path / "library" / "Mikado (2024)"
    filed.mkdir(parents=True)
    (filed / "Mikado.nfo").write_text(nfo_text)
    (filed / "poster.jpg").write_bytes(b"\xff\xd8\xff")
    staged = tmp_path / "staging" / "Mikado (2024)"
    staged.mkdir(parents=True)
    (staged / "Mikado.mkv").write_bytes(b"release")
    db_path = tmp_path / "library.db"
    conn = sqlite3.connect(str(db_path))
    apply_migrations(conn, MIGRATIONS_DIR)
    _seed_movie(conn, "Mikado", str(filed), external_ids_json=external_ids_json)
    return _make_config(db_path), staged, filed, conn


def _staged_names(staged: Path) -> list[str]:
    """List the staged folder's file names, sorted."""
    return sorted(p.name for p in staged.iterdir())


class TestRestoreReadsLibraryNfo:
    """Row 818 (v0): the restore copies a filed NFO only once it is read and names the staged film.

    The dispatch finds its target by the restored NFO's ids and REPLACES that folder, so the
    restore matches title AND year, and refuses an NFO that does not prove its row's film.
    """

    def test_namesake_of_another_year_is_not_restored_from(self, tmp_path: Path) -> None:
        """Two filed films of one title, 2011 and 2015 (newest): a staged 2011 takes the 2011 NFO only."""
        db_path = tmp_path / "library.db"
        conn = sqlite3.connect(str(db_path))
        apply_migrations(conn, MIGRATIONS_DIR)
        for year, tmdb, modified in ((2011, "910011", 1_700_000_000), (2015, "910015", 1_700_000_100)):
            filed = tmp_path / "library" / f"Mikado ({year})"
            filed.mkdir(parents=True)
            (filed / "Mikado.nfo").write_text(_nfo(year, tmdb=tmdb))
            _seed_movie(
                conn,
                "Mikado",
                str(filed),
                year=year,
                external_ids_json=f'{{"tmdb": {{"series_id": "{tmdb}"}}}}',
                modified=modified,
            )
        conn.close()
        staged = tmp_path / "staging" / "Mikado (2011)"
        staged.mkdir(parents=True)

        config: Any = _make_config(db_path)
        outcome = _restore_from_db(config, False, staged, "Mikado", 2011)

        assert isinstance(outcome, Restored)
        assert "910011" in (staged / "Mikado.nfo").read_text()

    def test_staged_year_with_no_filed_row_of_that_year_is_no_match(self, tmp_path: Path) -> None:
        """A staged 2019 film is not restored from the filed 2024 namesake."""
        config, staged, _, conn = _filed_case(tmp_path, _nfo(tmdb="910001"))
        conn.close()

        outcome = _restore_from_db(config, False, staged, "Mikado", 2019)

        assert isinstance(outcome, NoMatch)
        assert _staged_names(staged) == ["Mikado.mkv"]

    def test_staged_film_with_no_year_is_no_match(self, tmp_path: Path) -> None:
        """No year in the staged name: the title alone proves nothing, nothing is restored."""
        config, staged, _, conn = _filed_case(tmp_path, _nfo(tmdb="910001"))
        conn.close()

        outcome = _restore_from_db(config, False, staged, "Mikado", None)

        assert isinstance(outcome, NoMatch)
        assert _staged_names(staged) == ["Mikado.mkv"]

    def test_agreeing_library_nfo_is_restored(self, tmp_path: Path) -> None:
        """Control: the NFO names its row's id and the staged year, no other row holds it: restored."""
        config, staged, _, conn = _filed_case(tmp_path, _nfo(tmdb="910001"))
        conn.close()

        outcome = _restore_from_db(config, False, staged, "Mikado", 2024)

        assert isinstance(outcome, Restored)
        assert _staged_names(staged) == ["Mikado.mkv", "Mikado.nfo", "poster.jpg"]

    def test_unreadable_library_nfo_is_refused(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """An I/O error on the filed NFO is a refusal of its own, never a copy."""
        config, staged, filed, conn = _filed_case(tmp_path, _nfo(tmdb="910001"))
        conn.close()
        real_read_bytes = Path.read_bytes

        def failing_read_bytes(self: Path) -> bytes:
            if self == filed / "Mikado.nfo":
                raise OSError("Simulated I/O error")
            return real_read_bytes(self)

        monkeypatch.setattr(Path, "read_bytes", failing_read_bytes)

        outcome = _restore_from_db(config, False, staged, "Mikado", 2024)

        assert isinstance(outcome, LibraryNfoRefused)
        assert outcome.reason == "unreadable"
        assert _staged_names(staged) == ["Mikado.mkv"]

    @pytest.mark.parametrize(
        "nfo_text",
        [
            pytest.param("<movie><title>Mikado</title><year>2024</year></movie>", id="no-id"),
            pytest.param(_nfo(tmdb="0"), id="placeholder-id"),
            pytest.param("<movie><title>Mikado", id="unparsable"),
        ],
    )
    def test_library_nfo_with_no_id_is_refused(self, tmp_path: Path, nfo_text: str) -> None:
        """An NFO with no usable id proves no identity: refused, nothing copied."""
        config, staged, _, conn = _filed_case(tmp_path, nfo_text)
        conn.close()

        outcome = _restore_from_db(config, False, staged, "Mikado", 2024)

        assert isinstance(outcome, LibraryNfoRefused)
        assert outcome.reason == "no_id"
        assert _staged_names(staged) == ["Mikado.mkv"]

    def test_library_nfo_naming_another_id_than_its_row_is_refused(self, tmp_path: Path) -> None:
        """The NFO names TMDB 910002, its row 910001: it names another film."""
        config, staged, _, conn = _filed_case(tmp_path, _nfo(tmdb="910002"))
        conn.close()

        outcome = _restore_from_db(config, False, staged, "Mikado", 2024)

        assert isinstance(outcome, LibraryNfoRefused)
        assert outcome.reason == "id_mismatch"
        assert _staged_names(staged) == ["Mikado.mkv"]

    @pytest.mark.parametrize(
        "external_ids_json",
        [
            pytest.param('{"imdb": {"series_id": "tt0910001"}}', id="other-provider"),
            pytest.param("{}", id="empty"),
            pytest.param("[]", id="not-an-object"),
        ],
    )
    def test_library_nfo_sharing_no_provider_with_its_row_is_refused(
        self, tmp_path: Path, external_ids_json: str
    ) -> None:
        """The NFO and its row have no provider in common: nothing proves they are one film."""
        config, staged, _, conn = _filed_case(tmp_path, _nfo(tmdb="910001"), external_ids_json)
        conn.close()

        outcome = _restore_from_db(config, False, staged, "Mikado", 2024)

        assert isinstance(outcome, LibraryNfoRefused)
        assert outcome.reason == "no_shared_provider"
        assert _staged_names(staged) == ["Mikado.mkv"]

    @pytest.mark.parametrize("nfo_year", [pytest.param(2023, id="other-year"), pytest.param(None, id="no-year")])
    def test_library_nfo_year_not_the_staged_year_is_refused(self, tmp_path: Path, nfo_year: int | None) -> None:
        """The NFO's year is not the staged film's (or is absent): it does not name the staged film."""
        config, staged, _, conn = _filed_case(tmp_path, _nfo(nfo_year, tmdb="910001"))
        conn.close()

        outcome = _restore_from_db(config, False, staged, "Mikado", 2024)

        assert isinstance(outcome, LibraryNfoRefused)
        assert outcome.reason == "nfo_year"
        assert _staged_names(staged) == ["Mikado.mkv"]

    @pytest.mark.parametrize("other_status", ["valid", "missing", "invalid", None])
    def test_library_nfo_id_held_by_another_movie_row_is_refused(
        self, tmp_path: Path, other_status: str | None
    ) -> None:
        """Another movie row holds the NFO's id, whatever its NFO status: the dispatch could pick either."""
        config, staged, _, conn = _filed_case(tmp_path, _nfo(tmdb="910001"))
        _seed_movie(
            conn, "Brask Harbor", str(tmp_path / "library" / "Brask Harbor (1999)"), year=1999, nfo_status=other_status
        )
        conn.close()

        outcome = _restore_from_db(config, False, staged, "Mikado", 2024)

        assert isinstance(outcome, LibraryNfoRefused)
        assert outcome.reason == "id_held_by_another_row"
        assert _staged_names(staged) == ["Mikado.mkv"]

    @pytest.mark.parametrize(
        ("provider", "value"),
        [("tmdb", "910001"), ("imdb", "tt0910001"), ("tvdb", "910001")],
    )
    def test_each_provider_held_by_another_movie_row_is_refused(
        self, tmp_path: Path, provider: str, value: str
    ) -> None:
        """The held-by-another-row check reads every provider the NFO names, not TMDB alone."""
        ids_json = f'{{"{provider}": {{"series_id": "{value}"}}}}'
        config, staged, _, conn = _filed_case(tmp_path, _nfo(2024, **{provider: value}), ids_json)
        _seed_movie(
            conn,
            "Brask Harbor",
            str(tmp_path / "library" / "Brask Harbor (1999)"),
            year=1999,
            external_ids_json=ids_json,
        )
        conn.close()

        outcome = _restore_from_db(config, False, staged, "Mikado", 2024)

        assert isinstance(outcome, LibraryNfoRefused)
        assert outcome.reason == "id_held_by_another_row"

    def test_show_row_holding_the_same_number_does_not_block_a_film(self, tmp_path: Path) -> None:
        """TMDB numbers films and shows apart, and the dispatch looks up its own kind: a show row is no rival."""
        config, staged, _, conn = _filed_case(tmp_path, _nfo(tmdb="910001"))
        _seed_movie(conn, "Mikado", str(tmp_path / "library" / "Mikado show"), kind="show")
        conn.close()

        outcome = _restore_from_db(config, False, staged, "Mikado", 2024)

        assert isinstance(outcome, Restored)

    def test_refusal_holds_in_dry_run(self, tmp_path: Path) -> None:
        """The dry run previews the refusal, not a restore."""
        config, staged, _, conn = _filed_case(tmp_path, _nfo(tmdb="910002"))
        conn.close()

        outcome = _restore_from_db(config, True, staged, "Mikado", 2024)

        assert isinstance(outcome, LibraryNfoRefused)
        assert outcome.reason == "id_mismatch"
