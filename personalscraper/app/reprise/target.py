"""v1's stores as the reprise finds them: read-only, never migrated, asked key by key.

A store v1 has not created yet holds nothing. The dry run writes nothing, so the lookups here are
what tells « carried » from « already there ».
"""

from __future__ import annotations

import json
import sqlite3
import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from personalscraper.app.accounts.account_repository import AccountRepository
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.errors import AppBadRequest
from personalscraper.app.library.identity import parse_media_ref
from personalscraper.app.reprise.source import read_json_object
from personalscraper.app.supervisor.lease_repository import LeaseRepository
from personalscraper.app.supervisor.model import Lane, Lease, RunRequest
from personalscraper.app.supervisor.queue_repository import QueueRepository
from personalscraper.conf.environment import StoreName, store_path
from personalscraper.conf.models.config import Config
from personalscraper.core.identity import MediaRef
from personalscraper.core.sqlite import connect_read_only
from personalscraper.indexer.ownership import is_owned, owned_episode_pairs
from personalscraper.ingest.tracker import tracker_file


@dataclass(frozen=True)
class StorePaths:
    """Where v1's stores are: its own, or the dry run's copies of them.

    Attributes:
        acquire_db: ``acquire.db``.
        library_db: ``library.db``.
        app_db: ``app.db``.
        tracker: The ingest tracker.
    """

    acquire_db: Path
    library_db: Path
    app_db: Path
    tracker: Path

    @classmethod
    def of(cls, config: Config) -> StorePaths:
        """v1's own.

        Args:
            config: v1's configuration.

        Returns:
            Them.
        """
        assert config.acquire.db_path is not None and config.indexer.db_path is not None  # resolved by the loader
        return cls(
            acquire_db=config.acquire.db_path,
            library_db=config.indexer.db_path,
            app_db=store_path(config.paths.data_dir, StoreName.APP),
            tracker=tracker_file(config.paths.data_dir),
        )


@dataclass(frozen=True)
class IndexTitle:
    """One title of v1's index.

    Attributes:
        item_id: Its rowid.
        kind: ``movie`` or ``show``.
        ids: Provider name to its id as text.
        date_created: When the index says it entered the library.
        folder: Its ``dispatch_path``, NFC, or ``None``.
    """

    item_id: int
    kind: str
    ids: dict[str, str]
    date_created: int
    folder: str | None


@dataclass(frozen=True)
class HeldFollow:
    """One follow v1 already holds.

    Attributes:
        followed_id: Its rowid.
        kind: ``show`` or ``movie``.
        ref: Its ids.
        values: What v0 would carry of it: title, status, date followed, year, quality profile,
            cadence, scope and removal date.
    """

    followed_id: int
    kind: str
    ref: MediaRef
    values: tuple[object, ...]


def read_ref(media_ref_json: str | None) -> tuple[MediaRef | None, bool]:
    """The ids of a stored reference, judged as v1's API judges them.

    Args:
        media_ref_json: ``{"tvdb_id", "tmdb_id", "imdb_id"}``.

    Returns:
        The reference holding the well-formed ids (``None`` when there is none), and whether an id
        it holds is one the API refuses.
    """
    try:
        data = json.loads(media_ref_json or "{}")
    except ValueError:
        return None, True
    if not isinstance(data, dict):
        return None, True
    ids: dict[str, Any] = {}
    refused = False
    for provider in ("tvdb", "tmdb", "imdb"):
        value = data.get(f"{provider}_id")
        if value is None:
            continue
        try:
            parsed = parse_media_ref(provider, str(value))
        except AppBadRequest:
            refused = True
            continue
        ids[f"{provider}_id"] = getattr(parsed, f"{provider}_id")
    return (MediaRef(**ids) if ids else None), refused


def tried_hashes(tried_hashes_json: object) -> frozenset[str]:
    """The releases a wanted row already tried.

    Args:
        tried_hashes_json: The column, ``NULL`` for none.

    Returns:
        Their hashes, in lower case; empty when none is readable.
    """
    try:
        return frozenset(str(one).lower() for one in json.loads(str(tried_hashes_json or "[]")))
    except (ValueError, TypeError):
        return frozenset()


def ref_keys(kind: str, ref: MediaRef) -> tuple[tuple[str, str, object], ...]:
    """The keys a follow is found by: TVDB and TMDB number films and shows apart, IMDb does not.

    Args:
        kind: ``show`` or ``movie``.
        ref: Its ids.

    Returns:
        One key per id held.
    """
    keys: list[tuple[str, str, object]] = []
    if ref.tvdb_id is not None:
        keys.append((kind, "tvdb", ref.tvdb_id))
    if ref.tmdb_id is not None:
        keys.append((kind, "tmdb", ref.tmdb_id))
    if ref.imdb_id is not None:
        keys.append(("", "imdb", ref.imdb_id))
    return tuple(keys)


def provider_ids(external_ids_json: str | None) -> dict[str, str]:
    """The provider ids of a ``media_item.external_ids_json``.

    Args:
        external_ids_json: The column.

    Returns:
        Provider name to its series id; empty when none, or not readable.
    """
    try:
        data = json.loads(external_ids_json or "{}")
        return {name: str(entry["series_id"]) for name, entry in data.items() if entry.get("series_id")}
    except (ValueError, AttributeError, TypeError):
        return {}


def folder_key(folder: str | None) -> str | None:
    """A folder as two indexes can be compared on it.

    Args:
        folder: A ``dispatch_path``.

    Returns:
        Its NFC form, or ``None``.
    """
    return unicodedata.normalize("NFC", folder) if folder else None


class V1Stores:
    """v1's three stores and ingest tracker, open read-only."""

    def __init__(
        self,
        *,
        acquire: sqlite3.Connection | None,
        library: sqlite3.Connection | None,
        app: sqlite3.Connection | None,
        ingested: dict[str, dict[str, object]],
    ) -> None:
        """Wrap what exists.

        Args:
            acquire: ``acquire.db``, or ``None`` when v1 has none yet.
            library: ``library.db``, or ``None``.
            app: ``app.db``, or ``None``.
            ingested: v1's ingest tracker, hash to entry.
        """
        self._acquire = acquire
        self._library = library
        self._app = app
        self.ingested = ingested

    def lease(self) -> Lease | None:
        """The supervisor's lease, as stored.

        Returns:
            The lease, or ``None``.
        """
        return LeaseRepository(self._app).read() if self._app is not None else None

    def running_tunnels(self) -> list[RunRequest]:
        """The tunnel requests being run, as stored.

        Returns:
            Them.
        """
        return QueueRepository(self._app).running(Lane.TUNNEL) if self._app is not None else []

    def running_pipeline(self) -> list[RunRequest]:
        """The pipeline-lane requests being run, as stored: the writers of the staging and the library.

        Returns:
            Them.
        """
        return QueueRepository(self._app).running(Lane.PIPELINE) if self._app is not None else []

    def owner_ids(self) -> list[AccountId]:
        """The accounts linked as the Plex server's owner.

        Returns:
            Their keys.
        """
        if self._app is None:
            return []
        return [link.account_id for link in AccountRepository(self._app).owner_links()]

    def link_counts(self) -> tuple[int, int]:
        """The index's live files, and how many are linked to a title.

        Returns:
            ``(live, linked)``.
        """
        if self._library is None:
            return 0, 0
        live, linked = self._library.execute(
            "SELECT COUNT(*), COUNT(release_id) FROM media_file WHERE deleted_at IS NULL"
        ).fetchone()
        return int(live), int(linked)

    def owns(self, ref: MediaRef, *, kind: str, season: int | None = None, episode: int | None = None) -> bool:
        """Whether v1's index holds a live file of a film or an episode.

        Args:
            ref: The medium's ids.
            kind: ``movie`` or ``episode``.
            season: Season number of an episode.
            episode: Episode number.

        Returns:
            The index's answer; an unreadable index raises rather than answering « no ».
        """
        assert self._library is not None  # the start refuses an empty index
        return is_owned(
            self._library,
            kind=kind,
            tvdb_id=ref.tvdb_id,
            tmdb_id=ref.tmdb_id,
            imdb_id=ref.imdb_id,
            season=season,
            episode=episode,
        )

    def owned_pairs(self, ref: MediaRef) -> set[tuple[int, int]]:
        """The episodes of a show v1's index holds.

        Args:
            ref: The show's ids.

        Returns:
            ``(season, episode)`` pairs.
        """
        assert self._library is not None  # the start refuses an empty index
        return owned_episode_pairs(self._library, tvdb_id=ref.tvdb_id, tmdb_id=ref.tmdb_id, imdb_id=ref.imdb_id)

    def follows(self) -> list[HeldFollow]:
        """Every follow v1 holds, removed ones included.

        Returns:
            Them, in rowid order.
        """
        if self._acquire is None:
            return []
        rows = self._acquire.execute(
            "SELECT id, media_ref_json, kind, title, active, added_at, year, quality_profile_json,"
            " cadence_json, scope, removed_at FROM followed_series ORDER BY id"
        )
        held: list[HeldFollow] = []
        for followed_id, ref_json, kind, title, active, *rest in rows:
            ref, _refused = read_ref(ref_json)
            if ref is not None:
                held.append(HeldFollow(followed_id, kind, ref, (title, bool(active), *rest)))
        return held

    def _one(self, sql: str, *params: object) -> tuple[object, ...] | None:
        """The first row of a query on ``acquire.db``.

        Args:
            sql: The query.
            *params: Its values.

        Returns:
            The row as a tuple, or ``None`` without a row or a store.
        """
        if self._acquire is None:
            return None
        row = self._acquire.execute(sql, params).fetchone()
        return None if row is None else tuple(row)

    def has_requester(self, followed_id: int, account_id: AccountId) -> bool:
        """Whether an account is recorded as asking for a follow.

        Args:
            followed_id: v1's follow.
            account_id: The account.

        Returns:
            Whether the row exists.
        """
        sql = "SELECT 1 FROM acquisition_requester WHERE followed_id = ? AND account_id = ?"
        return self._one(sql, followed_id, account_id) is not None

    def wanted(
        self, followed_id: int, kind: str, season: int | None, episode: int | None
    ) -> tuple[str, frozenset[str]] | None:
        """v1's wanted row at these coordinates.

        Args:
            followed_id: v1's follow.
            kind: The row's kind.
            season: Season number.
            episode: Episode number.

        Returns:
            The oldest such row's status and tried releases, or ``None``.
        """
        row = self._one(
            "SELECT status, tried_hashes_json FROM wanted"
            " WHERE followed_id = ? AND kind = ? AND season IS ? AND episode IS ? ORDER BY id LIMIT 1",
            followed_id,
            kind,
            season,
            episode,
        )
        return None if row is None else (str(row[0]), tried_hashes(row[1]))

    def obligation(self, info_hash: str, tracker: str) -> tuple[object, ...] | None:
        """v1's obligation of a torrent on a tracker.

        Args:
            info_hash: The torrent, in any letter case.
            tracker: The tracker.

        Returns:
            ``(min_seed_time_s, min_ratio, added_at, dispatched_path, satisfied_at, breached_at,
            released_at, absent_since)``, or ``None``.
        """
        return self._one(
            "SELECT min_seed_time_s, min_ratio, added_at, dispatched_path, satisfied_at, breached_at,"
            " released_at, absent_since FROM seed_obligation"
            " WHERE lower(info_hash) = ? AND source_tracker = ?",
            info_hash.lower(),
            tracker,
        )

    def searched_at(self, info_hash: str, tracker: str) -> float | None:
        """When v1's history says a torrent was searched on a tracker.

        Args:
            info_hash: The origin torrent, in any letter case.
            tracker: The tracker.

        Returns:
            The instant, or ``None``.
        """
        row = self._one(
            "SELECT searched_at FROM cross_seed_history WHERE lower(source_hash) = ? AND tracker = ?",
            info_hash.lower(),
            tracker,
        )
        return None if row is None else float(row[0])  # type: ignore[arg-type]

    def journey(self, info_hash: str) -> tuple[object, ...] | None:
        """v1's staging journey of a torrent.

        Args:
            info_hash: The torrent, in any letter case.

        Returns:
            ``(status, grabbed_at, ingest_path, current_path)``, or ``None``.
        """
        return self._one(
            "SELECT status, grabbed_at, ingest_path, current_path FROM staging_provenance WHERE lower(info_hash) = ?",
            info_hash.lower(),
        )

    def journal(self) -> dict[tuple[float, str, str], set[tuple[object, ...]]]:
        """Every line of v1's destructive journal.

        Returns:
            ``(date, operation, path)`` to the ``(actor, detail, run)`` held under it.
        """
        if self._app is None:
            return {}
        held: dict[tuple[float, str, str], set[tuple[object, ...]]] = {}
        for ts, op, path, actor, detail, run_uid in self._app.execute(
            "SELECT ts, op, path, actor, detail, run_uid FROM destructive_op"
        ):
            held.setdefault((float(ts), op, path), set()).add((actor, detail, run_uid))
        return held

    def titles(self) -> list[IndexTitle]:
        """The titles of v1's index.

        Returns:
            Them, in rowid order.
        """
        if self._library is None:
            return []
        rows = self._library.execute(
            "SELECT m.id, m.kind, m.external_ids_json, m.date_created, a.value FROM media_item m"
            " LEFT JOIN item_attribute a ON a.item_id = m.id AND a.key = 'dispatch_path' ORDER BY m.id"
        )
        return [
            IndexTitle(item_id, kind, provider_ids(ids), int(created), folder_key(folder))
            for item_id, kind, ids, created, folder in rows
        ]


def _read_only(path: Path) -> sqlite3.Connection | None:
    """Open a v1 store read-only, if v1 has it.

    Args:
        path: The store.

    Returns:
        The connection, or ``None`` when the file does not exist.
    """
    return connect_read_only(path, isolation_level=None) if path.is_file() else None


@contextmanager
def open_target(paths: StorePaths) -> Iterator[V1Stores]:
    """Hold v1's stores open, read-only.

    Args:
        paths: Where they are.

    Yields:
        The stores.

    Raises:
        sqlite3.Error: A store that exists cannot be read.
        RepriseRefused: v1's ingest tracker cannot be read.
    """
    connections: list[sqlite3.Connection | None] = []
    try:
        for path in (paths.acquire_db, paths.library_db, paths.app_db):
            connections.append(_read_only(path))
        tracker = paths.tracker
        # Not ``IngestTracker``: it creates the folder, and reads a broken file as empty.
        ingested = dict(read_json_object(tracker)) if tracker.is_file() else {}
        acquire, library, app = connections
        yield V1Stores(acquire=acquire, library=library, app=app, ingested=ingested)
    finally:
        for connection in connections:
            if connection is not None:
                connection.close()
