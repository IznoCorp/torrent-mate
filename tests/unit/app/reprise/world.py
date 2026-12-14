"""Invented stores for the reprise's tests: v0's at its own schema numbers, v1's at head.

Every medium, hash and path is made up. v0's stores are built by the migration scripts up to the
numbers production's v0 is at (``acquire.db`` 24, ``library.db`` 16), so their tables are v0's.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
from pathlib import Path
from typing import Any

from personalscraper.app.accounts.model import Account, PlexLink
from personalscraper.app.store.store import build_app_store
from personalscraper.conf.models.config import Config
from personalscraper.core.sqlite import apply_migrations
from personalscraper.indexer.migrations import MIGRATIONS_DIR as LIBRARY_MIGRATIONS
from tests._store_chains import ACQUIRE_CHAIN

#: v0's library chain, frozen as the production v0 left it (001 to 018): the library baseline of v1 replaced it
#: (k9 P17a), and the reprise still reads stores made by it.
V0_LIBRARY_MIGRATIONS = Path(__file__).resolve().parent / "v0_library_migrations"

#: v0's acquire chain (001 to 037), kept as a fixture: v1's own store is one baseline script (k9 P17b), and the
#: reprise still reads a v0 store made by the chain.
ACQUIRE_MIGRATIONS = ACQUIRE_CHAIN

#: When v0's rows were written, and when v1's index was scanned: later, as a scan stamps the present.
V0_TIME = 1_700_000_000
V1_SCAN_TIME = 1_790_000_000

#: The account linked as the Plex server's owner.
OWNER_ID = "account-owner"

#: A tracker the code has a client for, and one it no longer knows (invented).
KNOWN_TRACKER = "c411"
REMOVED_TRACKER = "gonetracker"


def media_ref(tvdb: int | None = None, tmdb: int | None = None, imdb: str | None = None) -> str:
    """The ``media_ref_json`` of acquire.db.

    Args:
        tvdb: TVDB id.
        tmdb: TMDB id.
        imdb: IMDb id.

    Returns:
        The JSON text.
    """
    return json.dumps({"tvdb_id": tvdb, "tmdb_id": tmdb, "imdb_id": imdb})


def external_ids(tvdb: int | None = None, tmdb: int | None = None, imdb: str | None = None) -> str:
    """The ``external_ids_json`` of library.db.

    Args:
        tvdb: TVDB id.
        tmdb: TMDB id.
        imdb: IMDb id.

    Returns:
        The JSON text.
    """
    pairs = {"tvdb": tvdb, "tmdb": tmdb, "imdb": imdb}
    return json.dumps(
        {name: {"series_id": str(value), "episode_id": None} for name, value in pairs.items() if value is not None}
    )


def _migrate_to(db_path: Path, scripts: Path, upto: int, work: Path) -> None:
    """Create a store at schema *upto* with the project's own migration scripts.

    Args:
        db_path: The store to create.
        scripts: The project's migration folder.
        upto: The last script applied.
        work: A folder for the copy of the scripts.
    """
    chosen = work / f"{db_path.stem}-{upto}"
    chosen.mkdir(parents=True, exist_ok=True)
    for script in scripts.glob("*.sql"):
        if int(script.name.split("_", 1)[0]) <= upto:
            shutil.copy(script, chosen / script.name)
    conn = sqlite3.connect(db_path, isolation_level=None)
    try:
        apply_migrations(conn, chosen)
    finally:
        conn.close()


def _insert(db_path: Path, table: str, values: dict[str, Any]) -> int:
    """Insert one row and return its rowid.

    Args:
        db_path: The store.
        table: The table.
        values: Column to value.

    Returns:
        The new rowid.
    """
    columns = ", ".join(f'"{name}"' for name in values)
    marks = ", ".join("?" for _ in values)
    conn = sqlite3.connect(db_path, isolation_level=None)
    try:
        cursor = conn.execute(f"INSERT INTO {table} ({columns}) VALUES ({marks})", tuple(values.values()))  # noqa: S608
        assert cursor.lastrowid is not None
        return cursor.lastrowid
    finally:
        conn.close()


class V0:
    """v0's data folder: its two stores and its ingest tracker."""

    def __init__(self, root: Path, *, acquire_schema: int = 24, library_schema: int = 16) -> None:
        """Create the three files, empty.

        Args:
            root: The folder to create.
            acquire_schema: The schema of ``acquire.db``.
            library_schema: The schema of ``library.db``.
        """
        self.root = root
        root.mkdir(parents=True)
        self.acquire = root / "acquire.db"
        self.library = root / "library.db"
        self.tracker = root / "ingested_torrents.json"
        _migrate_to(self.acquire, ACQUIRE_MIGRATIONS, acquire_schema, root.parent / "scripts")
        _migrate_to(self.library, V0_LIBRARY_MIGRATIONS, library_schema, root.parent / "scripts")
        self.tracker.write_text("{}", encoding="utf-8")

    def follow(
        self, title: str, ref: str, *, kind: str = "show", active: int = 1, added_at: int = V0_TIME, **columns: Any
    ) -> int:
        """Add a follow.

        Args:
            title: Its title.
            ref: Its ``media_ref_json``.
            kind: ``show`` or ``movie``.
            active: Its status.
            added_at: When it was followed.
            **columns: Other columns of the row.

        Returns:
            Its rowid.
        """
        return _insert(
            self.acquire,
            "followed_series",
            {"title": title, "media_ref_json": ref, "kind": kind, "active": active, "added_at": added_at, **columns},
        )

    def wanted(
        self,
        followed_id: int | None,
        ref: str,
        *,
        status: str,
        kind: str = "episode",
        season: int | None = 1,
        episode: int | None = 1,
        tried: list[str] | None = None,
        **columns: Any,
    ) -> int:
        """Add a wanted row.

        Args:
            followed_id: Its follow.
            ref: Its ``media_ref_json``.
            status: Its status.
            kind: ``episode``, ``season`` or ``movie``.
            season: Season number.
            episode: Episode number.
            tried: The releases already tried.
            **columns: Other columns of the row.

        Returns:
            Its rowid.
        """
        return _insert(
            self.acquire,
            "wanted",
            {
                "followed_id": followed_id,
                "media_ref_json": ref,
                "kind": kind,
                "season": season,
                "episode": episode,
                "status": status,
                "enqueued_at": V0_TIME,
                "tried_hashes_json": None if tried is None else json.dumps(tried),
                **columns,
            },
        )

    def aired(self, followed_id: int, season: int, episode: int) -> None:
        """Add an episode to the aired cache.

        Args:
            followed_id: The follow.
            season: Season number.
            episode: Episode number.
        """
        _insert(
            self.acquire,
            "aired_episode",
            {
                "followed_id": followed_id,
                "season": season,
                "episode": episode,
                "air_date": "2023-01-01",
                "updated_at": V0_TIME,
            },
        )

    def obligation(
        self,
        info_hash: str,
        tracker: str = KNOWN_TRACKER,
        *,
        added_at: int = V0_TIME,
        min_seed_time_s: int = 259200,
        min_ratio: float = 1.0,
        released_at: int | None = None,
        **columns: Any,
    ) -> int:
        """Add a seed obligation.

        Args:
            info_hash: The torrent.
            tracker: Its tracker.
            added_at: When it was added.
            min_seed_time_s: Its seed time floor.
            min_ratio: Its ratio floor.
            released_at: When it was released, ``None`` while it is owed.
            **columns: Other columns of the row.

        Returns:
            Its rowid.
        """
        return _insert(
            self.acquire,
            "seed_obligation",
            {
                "info_hash": info_hash,
                "source_tracker": tracker,
                "min_seed_time_s": min_seed_time_s,
                "min_ratio": min_ratio,
                "added_at": added_at,
                "released_at": released_at,
                **columns,
            },
        )

    def ratio_state(self, tracker: str = KNOWN_TRACKER) -> None:
        """Add a ratio state.

        Args:
            tracker: Its tracker.
        """
        _insert(self.acquire, "ratio_state", {"tracker_name": tracker, "updated_at": V0_TIME})

    def cross_seed(self, info_hash: str, tracker: str) -> None:
        """Add a line of the cross-seed history.

        Args:
            info_hash: The origin torrent.
            tracker: The tracker searched.
        """
        _insert(
            self.acquire,
            "cross_seed_history",
            {"source_hash": info_hash, "tracker": tracker, "searched_at": float(V0_TIME)},
        )

    def journey(
        self,
        info_hash: str,
        *,
        status: str | None,
        dispatched_at: int | None = None,
        dispatch_path: str | None = None,
        **columns: Any,
    ) -> None:
        """Add a staging journey.

        Args:
            info_hash: The torrent.
            status: How far it went.
            dispatched_at: When it was filed, if it was.
            dispatch_path: Where it was filed, if it was.
            **columns: Other columns of the row.
        """
        _insert(
            self.acquire,
            "staging_provenance",
            {
                "info_hash": info_hash,
                "status": status,
                "grabbed_at": V0_TIME,
                "kind": "movie",
                "dispatched_at": dispatched_at,
                "dispatch_path": dispatch_path,
                **columns,
            },
        )

    def journal(self, path: str, *, ts: float = float(V0_TIME)) -> None:
        """Add a line of the destructive journal.

        Args:
            path: What was destroyed.
            ts: When.
        """
        _insert(
            self.library,
            "destructive_op",
            {"ts": ts, "op": "delete", "path": path, "actor": "disk-clean", "detail": "invented"},
        )

    def title(
        self,
        title: str,
        ids: str,
        *,
        kind: str = "movie",
        date_created: int = V0_TIME,
        folder: str | None = None,
    ) -> None:
        """Add a title of the index.

        Args:
            title: Its title.
            ids: Its ``external_ids_json``.
            kind: ``movie`` or ``show``.
            date_created: When it entered the library.
            folder: Its ``dispatch_path``.
        """
        item_id = _insert(
            self.library,
            "media_item",
            {
                "kind": kind,
                "title": title,
                "title_sort": title,
                "year": 2020,
                "category_id": "movies",
                "external_ids_json": ids,
                "date_created": date_created,
                "date_modified": date_created,
            },
        )
        if folder is not None:
            _insert(self.library, "item_attribute", {"item_id": item_id, "key": "dispatch_path", "value": folder})

    def run_and_decision(self) -> None:
        """Add one run and one settled decision."""
        _insert(
            self.library,
            "pipeline_run",
            {"run_uid": "run-1", "trigger": "cli", "started_at": float(V0_TIME)},
        )
        _insert(
            self.library,
            "scrape_decision",
            {
                "staging_path": "/invented/staging/film",
                "media_kind": "movie",
                "extracted_title": "Film",
                "trigger": "ambiguous",
                "candidates_json": "[]",
                "status": "resolved",
                "created_at": float(V0_TIME),
                "updated_at": float(V0_TIME),
            },
        )

    def ingested(self, **entries: Any) -> None:
        """Write the ingest tracker.

        Args:
            **entries: Torrent hash to its entry.
        """
        self.tracker.write_text(json.dumps(entries), encoding="utf-8")


class V1Index:
    """v1's ``library.db`` at head, every file linked to its release."""

    def __init__(self, config: Config) -> None:
        """Create the store with one disk and one folder.

        Args:
            config: The configuration naming it.
        """
        assert config.indexer.db_path is not None
        self.db = config.indexer.db_path
        self.db.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db, isolation_level=None)
        try:
            apply_migrations(conn, LIBRARY_MIGRATIONS)
        finally:
            conn.close()
        disk = _insert(self.db, "disk", {"uuid": "disk-1", "label": "Disk", "mount_path": "/invented", "is_mounted": 1})
        self._path = _insert(self.db, "path", {"disk_id": disk, "rel_path": "media"})
        self._files = 0

    def _item(self, title: str, ids: str, kind: str, folder: str | None) -> int:
        """Add a title.

        Args:
            title: Its title.
            ids: Its ``external_ids_json``.
            kind: ``movie`` or ``show``.
            folder: Its ``dispatch_path``.

        Returns:
            Its rowid.
        """
        item_id = _insert(
            self.db,
            "media_item",
            {
                "kind": kind,
                "title": title,
                "title_sort": title,
                "year": 2020,
                "category_id": "movies",
                "external_ids_json": ids,
                "date_created": V1_SCAN_TIME,
                "date_modified": V1_SCAN_TIME,
            },
        )
        if folder is not None:
            _insert(self.db, "item_attribute", {"item_id": item_id, "key": "dispatch_path", "value": folder})
        return item_id

    def file(self, release_id: int | None) -> None:
        """Add a live file, linked to *release_id* or not at all.

        Args:
            release_id: Its release, ``None`` for an unlinked file.
        """
        self._files += 1
        _insert(
            self.db,
            "media_file",
            {
                "release_id": release_id,
                "path_id": self._path,
                "filename": f"file-{self._files}.mkv",
                "size_bytes": 1,
                "mtime_ns": 1,
                "oshash": f"{self._files:016x}",
                "scan_generation": 1,
                "last_verified_at": V1_SCAN_TIME,
            },
        )

    def movie(self, title: str, ids: str, *, folder: str | None = None) -> None:
        """Add a film the library holds.

        Args:
            title: Its title.
            ids: Its ``external_ids_json``.
            folder: Its ``dispatch_path``.
        """
        item_id = self._item(title, ids, "movie", folder)
        self.file(_insert(self.db, "media_release", {"item_id": item_id}))

    def show(self, title: str, ids: str, *, owned: dict[int, list[int]]) -> None:
        """Add a show and the episodes the library holds.

        Args:
            title: Its title.
            ids: Its ``external_ids_json``.
            owned: Season number to the episode numbers held.
        """
        item_id = self._item(title, ids, "show", None)
        for season, episodes in owned.items():
            season_id = _insert(self.db, "season", {"item_id": item_id, "number": season})
            for number in episodes:
                episode_id = _insert(self.db, "episode", {"season_id": season_id, "number": number})
                self.file(_insert(self.db, "media_release", {"episode_id": episode_id}))


def mark_environment(config: Config, name: str = "prod") -> None:
    """Name the environment of v1's data folder, as is done by hand before the day.

    Args:
        config: The configuration naming the folder.
        name: The environment.
    """
    config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    (config.paths.data_dir / ".tm-environment").write_text(name, encoding="utf-8")


def link_owner(config: Config, account_id: str = OWNER_ID, *, plex_id: int = 1) -> None:
    """Create an account linked as the Plex server's owner, in v1's ``app.db``.

    Args:
        config: The configuration naming the store.
        account_id: The account.
        plex_id: Its Plex id.
    """
    store = build_app_store(config)
    try:
        store.accounts.insert_account(
            Account(
                id=account_id,
                name=account_id,
                email=f"{account_id}@example.org",
                avatar="",
                role_id="admin",
                password_hash=None,
                created_at=1.0,
                updated_at=1.0,
            )
        )
        store.accounts.upsert_plex_link(
            PlexLink(
                account_id=account_id,
                plex_id=plex_id,
                plex_uuid=f"uuid-{plex_id}",
                plex_username=account_id,
                server_access="owner",
                token_ciphertext=None,
                token_stored_at=None,
                linked_at=1.0,
                last_sign_in_at=None,
            )
        )
    finally:
        store.close()
