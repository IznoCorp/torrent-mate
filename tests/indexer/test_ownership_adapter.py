"""Unit tests for IndexerOwnershipChecker: port conformance + lazy + fail-soft.

NON-VACUOUS discipline:
- isinstance check: IndexerOwnershipChecker satisfies the OwnershipChecker
  runtime-checkable Protocol.
- lazy: constructing the checker opens NO connection (no boot I/O / no lock) —
  the regression-prevention invariant. The connection opens on the first
  ``owns`` call.
- read-only / lock-free: the lazily-opened connection rejects writes
  (``PRAGMA query_only=ON``), proving it can never take a writer lock.
- live file: ``owns`` delegates correctly to ``is_owned`` (seeded library.db).
- fail-soft (LOAD-BEARING): a missing/broken db OR any predicate exception →
  ``False``, no raise — the caller (a future grab loop) must never crash.

The fixtures seed provider IDs through ``media_item.external_ids_json``
(migration 005 dropped the flat tvdb_id/tmdb_id/imdb_id columns), mirroring
``tests/indexer/test_ownership_predicate.py``.
"""

from __future__ import annotations

import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import pytest

from personalscraper.core.identity import MediaRef
from personalscraper.core.ownership import OwnershipChecker
from personalscraper.indexer.db import apply_migrations
from personalscraper.indexer.ownership import HeldShow, IndexerOwnershipChecker

MIGRATIONS_DIR = Path(__file__).parent.parent.parent / "personalscraper" / "indexer" / "migrations"

NOW = int(time.time())


def _external_ids_json(*, tvdb_id: int | None = None) -> str:
    """Build an external_ids_json payload mirroring migration 005's shape."""
    payload: dict[str, dict[str, str | None]] = {}
    if tvdb_id is not None:
        payload["tvdb"] = {"series_id": str(tvdb_id), "episode_id": None}
    return json.dumps(payload)


def _seed_library_db(db_path: Path, *, tvdb_id: int = 9001) -> None:
    """Create a library.db at db_path with one owned movie (live file)."""
    conn = sqlite3.connect(str(db_path), isolation_level=None, check_same_thread=False)
    conn.execute("PRAGMA foreign_keys=ON")
    apply_migrations(conn, MIGRATIONS_DIR)
    # disk CHECK: mount_path must be NOT NULL when is_mounted=1.
    conn.execute(
        "INSERT INTO disk(uuid, label, mount_path, is_mounted) VALUES ('u1','D1','/Volumes/D1',1)",
    )
    conn.execute("INSERT INTO path(disk_id, rel_path) VALUES (1,'001-MOVIES/Test')")
    conn.execute(
        "INSERT INTO media_item(kind,title,title_sort,year,category_id,external_ids_json,date_created,date_modified)"
        " VALUES ('movie','Test','Test',2020,'movies',?,?,?)",
        (_external_ids_json(tvdb_id=tvdb_id), NOW, NOW),
    )
    conn.execute("INSERT INTO media_release(item_id) VALUES (1)")
    conn.execute(
        "INSERT INTO media_file(release_id,path_id,filename,size_bytes,mtime_ns,"
        "oshash,scan_generation,last_verified_at)"
        " VALUES (1,1,'t.mkv',1000000000,?,?,1,?)",
        (NOW * 10**9, "abcd1234abcd1234", NOW),
    )
    conn.close()


def test_implements_protocol(tmp_path: Path) -> None:
    """IndexerOwnershipChecker satisfies the OwnershipChecker runtime Protocol."""
    checker = IndexerOwnershipChecker(tmp_path / "library.db")
    assert isinstance(checker, OwnershipChecker)


def test_construction_opens_no_connection(tmp_path: Path) -> None:
    """LAZINESS: constructing the checker opens NO connection (no boot I/O).

    Mirrors the acquire-store regression fix: the composition root must not
    open library.db (and thus must not take any lock) at boot, so unrelated
    commands are never serialised.
    """
    db_path = tmp_path / "library.db"
    _seed_library_db(db_path)
    checker = IndexerOwnershipChecker(db_path)
    assert checker._conn is None  # never opened at construction


def test_owns_live_movie_returns_true(tmp_path: Path) -> None:
    """owns() returns True when a live file exists for the matched tvdb_id."""
    db_path = tmp_path / "library.db"
    _seed_library_db(db_path, tvdb_id=9001)
    checker = IndexerOwnershipChecker(db_path)
    ref = MediaRef(tvdb_id=9001)
    assert checker.owns(ref, kind="movie") is True
    assert checker._conn is not None  # opened lazily on first owns()
    checker.close()


def test_owns_unknown_movie_returns_false(tmp_path: Path) -> None:
    """owns() returns False when no item matches the given tvdb_id."""
    db_path = tmp_path / "library.db"
    _seed_library_db(db_path, tvdb_id=9001)
    checker = IndexerOwnershipChecker(db_path)
    ref = MediaRef(tvdb_id=9999)
    assert checker.owns(ref, kind="movie") is False
    checker.close()


def test_lazy_connection_is_read_only(tmp_path: Path) -> None:
    """LOCK-FREE: the lazily-opened connection rejects writes (query_only=ON).

    Proves the connection can never take a writer lock — a write attempt on it
    raises ``sqlite3.OperationalError`` ("attempt to write a readonly database").
    """
    db_path = tmp_path / "library.db"
    _seed_library_db(db_path)
    checker = IndexerOwnershipChecker(db_path)
    checker.owns(MediaRef(tvdb_id=9001), kind="movie")  # force lazy open
    assert checker._conn is not None
    with pytest.raises(sqlite3.OperationalError):
        checker._conn.execute("INSERT INTO path(disk_id, rel_path) VALUES (1,'x')")
    checker.close()


def test_fail_soft_missing_db_returns_false(tmp_path: Path) -> None:
    """LOAD-BEARING: a missing/unopenable library.db → False, no raise.

    A directory path is unopenable by sqlite3, so _ensure_open raises — owns()
    must swallow it and return False silently.
    """
    broken = tmp_path  # a directory, not a valid sqlite file
    checker = IndexerOwnershipChecker(broken)
    result = checker.owns(MediaRef(tvdb_id=9001), kind="movie")
    assert result is False


def test_fail_soft_closed_checker_returns_false(tmp_path: Path) -> None:
    """LOAD-BEARING: owns() on a closed checker → False, no raise.

    _ensure_open raises RuntimeError once closed; owns() must swallow it.
    """
    db_path = tmp_path / "library.db"
    _seed_library_db(db_path)
    checker = IndexerOwnershipChecker(db_path)
    checker.owns(MediaRef(tvdb_id=9001), kind="movie")  # open then close
    checker.close()
    result = checker.owns(MediaRef(tvdb_id=9001), kind="movie")
    assert result is False


def test_fail_soft_does_not_raise_on_any_exception(tmp_path: Path) -> None:
    """LOAD-BEARING: any Exception from is_owned → False, never propagates."""
    db_path = tmp_path / "library.db"
    _seed_library_db(db_path)
    checker = IndexerOwnershipChecker(db_path)
    ref = MediaRef(tvdb_id=9001)

    with patch("personalscraper.indexer.ownership.is_owned", side_effect=RuntimeError("boom")):
        result = checker.owns(ref, kind="movie")

    assert result is False
    checker.close()


def test_close_is_idempotent(tmp_path: Path) -> None:
    """close() is safe to call twice and on a never-opened checker."""
    checker = IndexerOwnershipChecker(tmp_path / "library.db")
    checker.close()  # never opened — pure no-op
    checker.close()  # double close — no-op


def test_close_releases_connection(tmp_path: Path) -> None:
    """close() releases the underlying sqlite3.Connection handle.

    After close(), the captured connection must raise
    ``sqlite3.ProgrammingError`` on any execute attempt — proving the handle
    is genuinely released (a no-op close would let the conn remain usable).
    """
    db_path = tmp_path / "library.db"
    _seed_library_db(db_path)
    checker = IndexerOwnershipChecker(db_path)

    # Force lazy open.
    assert checker.owns(MediaRef(tvdb_id=9001), kind="movie") is True
    conn = checker._conn
    assert conn is not None

    checker.close()

    with pytest.raises(sqlite3.ProgrammingError, match="Cannot operate on a closed database"):
        conn.execute("SELECT 1")


class TestLiveTitles:
    """Every title held, read at once, and what is not known of the library said beside it."""

    def test_it_names_each_title_held_and_says_the_library_was_never_scanned_whole(self, tmp_path: Path) -> None:
        """What a library not scanned to its end names is held; nothing tells of the rest."""
        _seed_library_db(tmp_path / "library.db")
        checker = IndexerOwnershipChecker(tmp_path / "library.db")
        read = checker.live_titles()
        assert checker.why_unknown() == "never_scanned"
        checker.close()
        assert read.holds("movie", MediaRef(tvdb_id=9001))
        assert not read.holds("show", MediaRef(tvdb_id=9001))
        assert not read.holds("movie", MediaRef(tvdb_id=9002))
        assert read.unknown == "never_scanned"

    def test_a_title_is_held_under_each_id_the_library_knows(self, tmp_path: Path) -> None:
        """A film under its TMDB id alone, and under its IMDb id alone."""
        _seed_library_db(tmp_path / "library.db")
        for provider, one, ref in (("tmdb", "603", MediaRef(tmdb_id=603)), ("imdb", "tt42", MediaRef(imdb_id="tt42"))):
            with closing(sqlite3.connect(tmp_path / "library.db")) as conn, conn:
                known = json.dumps({provider: {"series_id": one, "episode_id": None}})
                conn.execute("UPDATE media_item SET external_ids_json = ?", (known,))
            checker = IndexerOwnershipChecker(tmp_path / "library.db")
            read = checker.live_titles()
            checker.close()
            assert read.ids == {("movie", provider, one)}
            assert read.holds("movie", ref)
            assert not read.holds("movie", MediaRef(tvdb_id=9001))

    def test_a_show_is_held_by_one_of_its_episodes(self, tmp_path: Path) -> None:
        """Its file is an episode's; gone, the show is no longer held."""
        _seed_library_db(tmp_path / "library.db")
        with closing(sqlite3.connect(tmp_path / "library.db")) as conn, conn:
            conn.execute("UPDATE media_item SET kind = 'show'")
            conn.execute("INSERT INTO season(item_id, number) VALUES (1, 1)")
            conn.execute("INSERT INTO episode(season_id, number) VALUES (1, 1)")
            conn.execute("UPDATE media_release SET item_id = NULL, episode_id = 1")
        for gone, held in ((None, True), (1, False)):
            with closing(sqlite3.connect(tmp_path / "library.db")) as conn, conn:
                conn.execute("UPDATE media_file SET deleted_at = ?", (gone,))
            checker = IndexerOwnershipChecker(tmp_path / "library.db")
            read = checker.live_titles()
            checker.close()
            assert read.holds("show", MediaRef(tvdb_id=9001)) is held
            assert not read.holds("movie", MediaRef(tvdb_id=9001))

    def test_a_film_whose_file_is_gone_is_not_held(self, tmp_path: Path) -> None:
        """Nor one whose folder holds a picture alone."""
        _seed_library_db(tmp_path / "library.db")
        conn = sqlite3.connect(tmp_path / "library.db")
        for change in ("deleted_at = 1", "deleted_at = NULL, filename = 'poster.jpg'"):
            with conn:
                conn.execute(f"UPDATE media_file SET {change}")
            checker = IndexerOwnershipChecker(tmp_path / "library.db")
            assert checker.live_titles().ids == frozenset()
            checker.close()
        conn.close()

    def test_a_library_scanned_whole_is_known(self, tmp_path: Path) -> None:
        """A full scan run to its end on every disk."""
        _seed_library_db(tmp_path / "library.db")
        with patch.object(IndexerOwnershipChecker, "_require_known"):
            assert IndexerOwnershipChecker(tmp_path / "library.db").live_titles().unknown is None

    def test_a_missing_or_broken_index_is_said_and_never_created(self, tmp_path: Path) -> None:
        """Whatever the checker's mode."""
        missing = tmp_path / "absent.db"
        assert IndexerOwnershipChecker(missing).live_titles().unknown == "index_missing"
        assert not missing.exists()
        broken = tmp_path / "broken.db"
        broken.write_bytes(b"not a database, at all, by any means" * 40)
        assert IndexerOwnershipChecker(broken).live_titles().unknown == "unreadable"


class TestShowsOfAYear:
    """The shows held that began in one year, by their names, for a show no id tells."""

    @staticmethod
    def _of(tmp_path: Path, year: int, **change: object) -> list[HeldShow]:
        """Make the seeded title a show with one episode, change its rows, and read a year."""
        _seed_library_db(tmp_path / "library.db")
        with closing(sqlite3.connect(tmp_path / "library.db")) as conn, conn:
            conn.execute("UPDATE media_item SET kind = 'show', original_title = 'Essai'")
            conn.execute("INSERT INTO season(item_id, number) VALUES (1, 1)")
            conn.execute("INSERT INTO episode(season_id, number) VALUES (1, 1)")
            conn.execute("UPDATE media_release SET item_id = NULL, episode_id = 1")
            conn.execute("UPDATE media_file SET deleted_at = ?", (change.get("deleted_at"),))
        checker = IndexerOwnershipChecker(tmp_path / "library.db")
        try:
            return checker.shows_of(year)
        finally:
            checker.close()

    def test_a_show_with_a_live_episode_is_named(self, tmp_path: Path) -> None:
        """Both its titles, and the provider whose id it has."""
        assert self._of(tmp_path, 2020) == [HeldShow(("Test", "Essai"), frozenset({"tvdb"}))]

    def test_another_year_or_no_file_names_nothing(self, tmp_path: Path) -> None:
        """A show whose files are gone is not held."""
        for name in ("a", "b"):
            (tmp_path / name).mkdir()
        assert self._of(tmp_path / "a", 2021) == []
        assert self._of(tmp_path / "b", 2020, deleted_at=1) == []

    def test_a_broken_index_names_nothing(self, tmp_path: Path) -> None:
        """Nothing is certain then."""
        (tmp_path / "library.db").write_bytes(b"no index")
        assert IndexerOwnershipChecker(tmp_path / "library.db").shows_of(2020) == []


class TestHoldsShow:
    """A show is held as soon as its folder holds a live file: the sheet's own rule, for the add screen too."""

    @staticmethod
    def _seed(db: Path, *, size: int = 1_000_000, deleted_at: int | None = None) -> None:
        """Make the seeded title a show whose one file belongs to no episode."""
        _seed_library_db(db)
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute("UPDATE media_item SET kind = 'show'")
            conn.execute("UPDATE media_file SET size_bytes = ?, deleted_at = ?", (size, deleted_at))

    @pytest.mark.parametrize("size", [1_000_000, 0])
    def test_a_video_no_episode_holds_or_an_empty_one_is_enough(self, tmp_path: Path, size: int) -> None:
        """« La quatrième dimension » (1959) on dev, 2026-12-30: one unnumbered video, one of 0 bytes."""
        db = tmp_path / "library.db"
        self._seed(db, size=size)
        with closing(IndexerOwnershipChecker(db)) as checker:
            assert checker.owned_pairs(MediaRef(tvdb_id=9001)) == set()
            assert checker.holds_show(MediaRef(tvdb_id=9001)) is True
            assert checker.shows_of(2020) == [HeldShow(("Test",), frozenset({"tvdb"}))]
            assert checker.live_titles().ids == {("show", "tvdb", "9001")}

    def test_neither_a_gone_show_nor_another_id_nor_a_film_is_held(self, tmp_path: Path) -> None:
        """A film may carry the show's number: it is not the show."""
        gone, film = tmp_path / "gone.db", tmp_path / "film.db"
        self._seed(gone, deleted_at=1)
        _seed_library_db(film)
        with closing(IndexerOwnershipChecker(gone)) as checker:
            assert checker.holds_show(MediaRef(tvdb_id=9001)) is False
            assert checker.live_titles().ids == frozenset()
        with closing(IndexerOwnershipChecker(film)) as checker:
            assert checker.holds_show(MediaRef(tvdb_id=9001)) is False
            assert checker.holds_show(MediaRef(tvdb_id=1)) is False

    def test_a_broken_index_holds_nothing(self, tmp_path: Path) -> None:
        """Fail-soft, as every other read of the checker."""
        (tmp_path / "library.db").write_bytes(b"no index")
        assert IndexerOwnershipChecker(tmp_path / "library.db").holds_show(MediaRef(tvdb_id=9001)) is False
