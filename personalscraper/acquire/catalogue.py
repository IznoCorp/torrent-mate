"""The library-wide aired catalogue: its store and its refresh (migration 026).

A provider-id-keyed record of the episodes a show has announced, with their air
dates, kept in ``acquire.db``. It answers « x of y aired episodes » for every
show of the library, not only the followed ones (``aired_episode`` is per follow).

``personalscraper library-catalogue-refresh`` writes it (and :func:`fill_missing_catalogue`
fills, at filing, a show the library holds that was never fetched): it reads the
shows of the index, asks the providers for what is due under the politeness rule
(a continuing show once a week, an ended show once, a show whose attempt failed
no sooner than a week later) and replaces a show's rows in one transaction. A show never fetched reads ``None`` from
:meth:`CatalogueStore.episodes` — « unknown », never « complete ».

Season 0 (specials) is stored and never counted as aired — the rule the follows
already apply when they poll (``acquire.airing``: ``season_number >= 1``).

Logging: ``personalscraper.logger.get_logger`` (NEVER ``structlog.get_logger``).
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from pathlib import Path
from typing import Protocol

from personalscraper._fs_utils import name_variants
from personalscraper.acquire.domain import series_has_ended, undated_aired_by
from personalscraper.acquire.errors import AcquireCorruptError, AcquireLockError, AcquireMigrationError
from personalscraper.acquire.store import _MIGRATION_LOCK_TIMEOUT_S, _OPEN_DB_ERROR_FACTORIES, refuse_if_quarantined
from personalscraper.api.metadata._base import EpisodeInfo, MediaDetails
from personalscraper.api.metadata.title_mode import TitleMode, title_mode
from personalscraper.core.sqlite import apply_migrations, connect_read_only, db_lock, open_db
from personalscraper.logger import get_logger

log = get_logger("acquire.catalogue")

_MIGRATIONS_DIR = Path(__file__).parent / "migrations"

# A show is « ended » when the provider says so; anything else, and above all
# no status at all, is a show that may still announce episodes.

_CONTINUING_AFTER_S = 7 * 86400.0
_PROVIDERS = ("tvdb", "tmdb")

# How long a read-only open waits on a writer, as the delete permit's read does.
_READ_TIMEOUT_S = 5.0

# What SQLite says of a file that is not a database (the writable open path matches the same).
_CORRUPT_SIGNALS = ("malformed", "file is not a database", "not a database")


@dataclass(frozen=True)
class CatalogueEpisode:
    """One announced episode of a catalogued show.

    Attributes:
        season: Season number (0 = specials).
        episode: Episode number within the season.
        air_date: The announced air date, or ``None`` when the provider gives none.
        title: The episode title, or ``None``.
        aired_by: For an episode without a date, the day by which it has aired
            (:func:`~personalscraper.acquire.domain.undated_aired_by`); ``None`` when nothing says it has.
    """

    season: int
    episode: int
    air_date: date | None
    title: str | None
    aired_by: date | None = None

    def aired(self, today: date) -> bool:
        """Say whether it has aired.

        Args:
            today: The reference date; an episode airing today has aired.

        Returns:
            Whether it has; ``False`` too when nothing says so.
        """
        day = self.air_date or self.aired_by
        return day is not None and day <= today


def with_aired_by(status: str | None, episodes: Iterable[CatalogueEpisode]) -> list[CatalogueEpisode]:
    """Say of a whole show's undated episodes that they have aired, where its status proves it.

    Every reader of a catalogue takes its episodes through here, so no count can forget them.

    Args:
        status: The show's raw production status, or ``None``.
        episodes: Every episode of the show.

    Returns:
        The same, in the same order.
    """
    listed = list(episodes)
    # The specials say nothing of the show's own end, as nowhere else.
    aired_by = undated_aired_by(status, (one.air_date for one in listed if one.season >= 1))
    if aired_by is None:
        return listed
    return [one if one.air_date is not None else replace(one, aired_by=aired_by) for one in listed]


class CatalogueReadOnlyError(RuntimeError):
    """Raised when a write path is asked of a :meth:`CatalogueStore.read_only` store."""


class CatalogueStore:
    """Reader and writer of the ``catalogue_show`` / ``catalogue_episode`` tables.

    The database is opened (and migrated under a brief lock) on first use, unless the
    store was built by :meth:`read_only`, which never creates, migrates nor writes it.
    """

    def __init__(self, db_path: Path, *, _read_only: bool = False) -> None:
        """Remember the database; nothing is opened yet.

        Args:
            db_path: Path of ``acquire.db``.
            _read_only: Set by :meth:`read_only` only.
        """
        self._db_path = db_path
        self._read_only = _read_only
        self._conn: sqlite3.Connection | None = None

    @classmethod
    def read_only(cls, db_path: Path) -> CatalogueStore:
        """Build a store that only reads ``acquire.db`` as it finds it (the web process's).

        An absent file, or one without the catalogue tables, reads as an empty catalogue
        (every show « never fetched »); absence is looked for again on each read, so a
        file the pipeline creates later is read. The write paths raise
        :class:`CatalogueReadOnlyError`.

        Args:
            db_path: Path of ``acquire.db``.

        Returns:
            The read-only store; nothing is opened yet.
        """
        return cls(db_path, _read_only=True)

    def _ensure_open(self) -> sqlite3.Connection:
        """Open and migrate the database once, then reuse the connection.

        Returns:
            The open connection.

        Raises:
            CatalogueReadOnlyError: On a read-only store, which never opens for writing.
            AcquireLockError: If the brief migration lock cannot be acquired.
            AcquireCorruptError: If ``acquire.db`` is malformed, or a quarantined copy lies beside it.
            AcquireMigrationError: If a pending migration fails to apply.
        """
        if self._read_only:
            raise CatalogueReadOnlyError("the catalogue store was opened read-only")
        if self._conn is None:
            self._db_path.parent.mkdir(parents=True, exist_ok=True)
            with db_lock(self._db_path, timeout=_MIGRATION_LOCK_TIMEOUT_S, error_factory=AcquireLockError):
                refuse_if_quarantined(self._db_path)
                conn = open_db(self._db_path, errors=_OPEN_DB_ERROR_FACTORIES)
                apply_migrations(conn, _MIGRATIONS_DIR, error_factory=AcquireMigrationError)
            self._conn = conn
        return self._conn

    def _reader(self) -> sqlite3.Connection | None:
        """Open ``acquire.db`` read-only once it exists.

        Returns:
            The read-only connection, or ``None`` while the file is absent.
        """
        if self._conn is None:
            if not self._db_path.is_file():
                return None
            # The v1 web serves its routes from a thread pool, so the cached connection must not be
            # bound to the thread that opened it (as open_db does for the writable path).
            conn = connect_read_only(self._db_path, timeout=_READ_TIMEOUT_S, check_same_thread=False)
            self._conn = conn
        return self._conn

    def close(self) -> None:
        """Close the connection if one is open."""
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def replace_show(
        self,
        provider: str,
        provider_id: str,
        status: str | None,
        episodes: Sequence[CatalogueEpisode],
        fetched_at: float,
    ) -> None:
        """Replace a show's status and episodes in ONE transaction.

        Args:
            provider: ``"tvdb"`` or ``"tmdb"``.
            provider_id: The show's id at that provider.
            status: The provider's raw production status, or ``None``.
            episodes: Every announced episode; the previous rows are dropped.
            fetched_at: Unix time of this refresh.

        Raises:
            sqlite3.IntegrityError: Two episodes share a (season, episode); the
                previous rows are left untouched.
        """
        conn = self._ensure_open()
        key = (provider, provider_id)
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute("DELETE FROM catalogue_episode WHERE provider = ? AND provider_id = ?", key)
            conn.execute(
                "INSERT OR REPLACE INTO catalogue_show "
                "(provider, provider_id, status, fetched_at, last_attempt_at, failures) VALUES (?, ?, ?, ?, ?, 0)",
                (*key, status, fetched_at, fetched_at),
            )
            conn.executemany(
                "INSERT INTO catalogue_episode (provider, provider_id, season, episode, air_date, title) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                [
                    (*key, e.season, e.episode, e.air_date.isoformat() if e.air_date else None, e.title)
                    for e in episodes
                ],
            )
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        conn.execute("COMMIT")

    def record_failure(self, provider: str, provider_id: str, attempted_at: float) -> None:
        """Record a failed attempt on a show, keeping any rows it already has.

        A show that has only ever failed gets a row with no ``fetched_at``: it
        still reads ``None`` from :meth:`episodes`.

        Args:
            provider: ``"tvdb"`` or ``"tmdb"``.
            provider_id: The show's id at that provider.
            attempted_at: Unix time of the failed attempt.
        """
        conn = self._ensure_open()
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute(
                "INSERT INTO catalogue_show (provider, provider_id, status, fetched_at, last_attempt_at, failures) "
                "VALUES (?, ?, NULL, NULL, ?, 1) "
                "ON CONFLICT (provider, provider_id) DO UPDATE SET "
                "last_attempt_at = excluded.last_attempt_at, failures = failures + 1",
                (provider, provider_id, attempted_at),
            )
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        conn.execute("COMMIT")

    def episodes(self, provider: str, provider_id: str) -> list[CatalogueEpisode] | None:
        """Read a show's catalogue.

        Args:
            provider: ``"tvdb"`` or ``"tmdb"``.
            provider_id: The show's id at that provider.

        Returns:
            The episodes ordered by season then episode, ``[]`` for a fetched show
            with none, and ``None`` when the show was never fetched.

        Raises:
            AcquireCorruptError: On a read-only store, if ``acquire.db`` is malformed (the
                file is left as found).
        """
        key = (provider, provider_id)
        if self._read_only:
            try:
                # The open reads the first page (a WAL store with no ``-shm`` is retried there), so a
                # malformed file is refused by it: it is read under the same translation as the query.
                conn = self._reader()
                if conn is None:
                    return None
                return self._read_episodes(conn, key)
            except sqlite3.DatabaseError as exc:
                if isinstance(exc, sqlite3.OperationalError) and "no such table" in str(exc):
                    return None  # a store older than migration 026 holds no catalogue
                if any(signal in str(exc) for signal in _CORRUPT_SIGNALS):
                    # Read-only never quarantines: nothing was moved, so the file is its own "quarantine" path.
                    raise AcquireCorruptError(self._db_path, self._db_path) from exc
                raise
        return self._read_episodes(self._ensure_open(), key)

    def fetched_at(self, provider: str, provider_id: str) -> float | None:
        """When a show's catalogue was last read at its provider.

        Args:
            provider: ``"tvdb"`` or ``"tmdb"``.
            provider_id: The show's id at that provider.

        Returns:
            Epoch seconds; ``None`` when it was never fetched, or when a read-only store holds no catalogue.
        """
        conn = self._reader() if self._read_only else self._ensure_open()
        if conn is None:
            return None
        row = conn.execute(
            "SELECT fetched_at FROM catalogue_show WHERE provider = ? AND provider_id = ?", (provider, provider_id)
        ).fetchone()
        return None if row is None or row[0] is None else float(row[0])

    @staticmethod
    def _read_episodes(conn: sqlite3.Connection, key: tuple[str, str]) -> list[CatalogueEpisode] | None:
        """Read one show's catalogue on an open connection.

        Args:
            conn: The open connection.
            key: ``(provider, provider_id)``.

        Returns:
            As :meth:`episodes`.
        """
        fetched = conn.execute(
            "SELECT fetched_at, status FROM catalogue_show WHERE provider = ? AND provider_id = ?", key
        ).fetchone()
        if fetched is None or fetched[0] is None:
            return None
        rows = conn.execute(
            "SELECT season, episode, air_date, title FROM catalogue_episode "
            "WHERE provider = ? AND provider_id = ? ORDER BY season, episode",
            key,
        ).fetchall()
        return with_aired_by(
            fetched[1], (CatalogueEpisode(int(r[0]), int(r[1]), air_date_of(r[2]), r[3]) for r in rows)
        )

    def due(
        self,
        now: float,
        *,
        continuing_after_s: float = _CONTINUING_AFTER_S,
        known: Iterable[tuple[str, str]] = (),
        missing_only: bool = False,
    ) -> list[tuple[str, str]]:
        """List the shows the politeness rule allows to refresh.

        A show is due when it was never fetched, or when it may still announce
        episodes (not ended, or ended with no episode stored: an empty answer is
        doubt, not closure) and was fetched more than ``continuing_after_s`` ago. A
        show whose last attempt failed waits ``continuing_after_s`` from that
        attempt, whatever it was.

        Args:
            now: Current unix time.
            continuing_after_s: Age after which a show is refreshed or retried.
            known: The ``(provider, provider_id)`` shows the library holds; those
                the store has never seen are due first.
            missing_only: Return only those never-seen shows: what a filing fills at once,
                leaving the stale and the failed to the daily refresh.

        Returns:
            Never-fetched known shows (in the order given), then stored shows
            past their period, stalest first, then the shows that failed, whose
            period has elapsed, last. An ended show with episodes is never due.
        """
        conn = self._ensure_open()
        rows = conn.execute(
            "SELECT s.provider, s.provider_id, s.status, s.fetched_at, s.last_attempt_at, s.failures, "
            "(SELECT COUNT(*) FROM catalogue_episode e "
            " WHERE e.provider = s.provider AND e.provider_id = s.provider_id) "
            "FROM catalogue_show s"
        ).fetchall()
        stored = {(r[0], r[1]) for r in rows}
        never = [k for k in dict.fromkeys(known) if k not in stored]
        if missing_only:
            return never
        stale: list[tuple[float, tuple[str, str]]] = []
        failing: list[tuple[float, tuple[str, str]]] = []
        for provider, provider_id, status, fetched_at, last_attempt_at, failures, n_episodes in rows:
            key = (provider, provider_id)
            if failures:
                if now - last_attempt_at > continuing_after_s:
                    failing.append((last_attempt_at, key))
            elif (not series_has_ended(status) or n_episodes == 0) and now - fetched_at > continuing_after_s:
                stale.append((fetched_at, key))
        return never + [key for _, key in sorted(stale)] + [key for _, key in sorted(failing)]


def air_date_of(raw: str | None) -> date | None:
    """Parse a stored or provider ISO date; ``None`` for empty or malformed."""
    if not raw:
        return None
    try:
        return datetime.strptime(raw, "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return None


class TvCatalogueClient(Protocol):
    """The two calls a provider client must answer to be catalogued."""

    def get_tv(self, provider_id: int | str) -> MediaDetails:
        """Return a show's details, its status and season list included."""
        ...

    def get_episodes(self, series_id: str | int, season: int) -> list[EpisodeInfo]:
        """Return the episodes of one season."""
        ...


class ProviderLookup(Protocol):
    """Where a reader finds a provider's client: :class:`ProviderClients`, or the application's registry."""

    def get(self, provider: str) -> TvCatalogueClient | None:
        """Return the client of ``provider`` (``"tvdb"`` / ``"tmdb"``), or ``None`` when it is unavailable."""
        ...


@dataclass(frozen=True)
class ProviderClients:
    """The provider clients a refresh may ask; ``None`` = provider unavailable."""

    tvdb: TvCatalogueClient | None
    tmdb: TvCatalogueClient | None

    def get(self, provider: str) -> TvCatalogueClient | None:
        """Return the client of ``provider`` (``"tvdb"`` / ``"tmdb"``), or ``None``."""
        return self.tvdb if provider == "tvdb" else self.tmdb if provider == "tmdb" else None


@dataclass(frozen=True)
class CatalogueRefreshReport:
    """What one refresh run did.

    Attributes:
        refreshed: Shows whose rows were replaced.
        failed: Shows whose provider call failed (their previous rows are kept and
            the attempt is recorded: they are not due again for a week).
        skipped: Due shows whose provider had no client; they make no provider call
            and take no ``max_shows`` slot.
        remaining: Due shows not attempted in this run because ``max_shows`` was
            reached; a show that failed here is in ``failed``, not in ``remaining``.
    """

    refreshed: int = 0
    failed: int = 0
    skipped: int = 0
    remaining: int = 0


def _filed_item_ids(index_conn: sqlite3.Connection, paths: Iterable[str]) -> set[int]:
    """The ids of the items whose folder is one of ``paths``, in any stored spelling.

    Args:
        index_conn: An open connection to ``library.db``.
        paths: Media folders, as a dispatch result names them.

    Returns:
        The matching ``media_item`` ids; empty when no path is given or the index holds no
        ``item_attribute`` table.
    """
    spellings = sorted({variant for path in paths for variant in name_variants(path)})
    if not spellings:
        return set()
    marks = ",".join("?" * len(spellings))
    try:
        # ``dispatch_path`` is the attribute the indexer keeps for an item's folder (``item_repo``).
        rows = index_conn.execute(
            f"SELECT item_id FROM item_attribute WHERE key = 'dispatch_path' AND value IN ({marks})",  # noqa: S608
            spellings,
        ).fetchall()
    except sqlite3.OperationalError:
        return set()
    return {int(r[0]) for r in rows}


def library_shows(index_conn: sqlite3.Connection, first: Iterable[str] = ()) -> list[tuple[str, str]]:
    """List the ``(provider, provider_id)`` key of every show of the index.

    The key is the show's canonical provider id; a show with no canonical
    provider falls back to TVDB, then TMDB (TVDB-first for TV).

    Args:
        index_conn: An open connection to ``library.db``.
        first: Media folders whose shows are listed first (the folders a dispatch just
            filed), in the order of the index; the others follow in index order.

    Returns:
        The distinct keys, in index order after the ``first`` shows. Shows with no usable
        id are left out.
    """
    keys: list[tuple[str, str]] = []
    prior = _filed_item_ids(index_conn, first)
    rows = index_conn.execute(
        "SELECT canonical_provider, external_ids_json, id FROM media_item WHERE kind = 'show' ORDER BY id"
    ).fetchall()
    rows.sort(key=lambda r: r[2] not in prior)
    for canonical, raw, _ in rows:
        try:
            ids = json.loads(raw or "{}")
        except json.JSONDecodeError:
            continue
        for provider in ([canonical] if canonical in _PROVIDERS else []) + list(_PROVIDERS):
            series_id = (ids.get(provider) or {}).get("series_id")
            if series_id:
                keys.append((provider, str(series_id)))
                break
    return list(dict.fromkeys(keys))


def refresh_catalogue(
    store: CatalogueStore,
    index_conn: sqlite3.Connection,
    provider_clients: ProviderClients,
    *,
    now: float,
    max_shows: int,
) -> CatalogueRefreshReport:
    """Refresh the catalogue of the shows that are due, at most ``max_shows``.

    A provider failure on one show keeps its previous rows, is recorded so the
    show waits its period instead of holding a slot on every run, and the run
    goes on, as does a show whose own data breaks a store constraint
    (``sqlite3.IntegrityError``). Any other store error is not the show's: it is
    raised, nothing is recorded, and the shows not yet refreshed stay due for the
    next run.

    Args:
        store: The catalogue store.
        index_conn: An open connection to ``library.db`` (read only).
        provider_clients: The provider clients.
        now: Current unix time (stamped as ``fetched_at``).
        max_shows: Upper bound of shows attempted in this run (each costs one
            ``get_tv`` and one ``get_episodes`` per season).

    Returns:
        The run's report.

    Raises:
        sqlite3.Error: The store failed for a reason the show's data does not cause, an
            ``IntegrityError`` apart (the shows done before keep their rows).
    """
    due = store.due(now, known=library_shows(index_conn))
    refreshed = failed = skipped = remaining = 0
    for provider, provider_id in due:
        client = provider_clients.get(provider)
        if client is None:
            # No provider call, so no ``--max`` slot: an unconfigured provider must not starve the others.
            skipped += 1
            continue
        if refreshed + failed >= max_shows:
            remaining += 1
            continue
        try:
            status, episodes = _fetch_show(client, provider_id)
            store.replace_show(provider, provider_id, status, episodes, now)
        except Exception as exc:  # noqa: BLE001 — fail-soft: one bad show must not stop the run
            # A store error the show's data does not cause (locked, I/O, full, malformed) is the store's fault,
            # not the show's: stamping the show as failed would make it wait its period for nothing, and the
            # next shows would only spend their provider calls to meet the same store. The run ends on it.
            # An IntegrityError IS the show's own data (a constraint its rows break): its failure, like a
            # provider's. Were it to end the run, a never-stored show, first in ``due``, would end every later
            # run on itself and starve the others.
            if isinstance(exc, sqlite3.Error) and not isinstance(exc, sqlite3.IntegrityError):
                raise
            failed += 1
            store.record_failure(provider, provider_id, now)
            log.warning("acquire.catalogue.refresh_failed", provider=provider, provider_id=provider_id, error=str(exc))
            continue
        refreshed += 1
    return CatalogueRefreshReport(refreshed=refreshed, failed=failed, skipped=skipped, remaining=remaining)


def fill_missing_catalogue(
    store: CatalogueStore,
    index_conn: sqlite3.Connection,
    provider_clients: ProviderClients,
    *,
    now: float,
    max_shows: int,
    filed: Sequence[str] = (),
) -> CatalogueRefreshReport:
    """Read and store the catalogue of the library shows the store has never seen, at most ``max_shows``.

    The filing's counterpart of :func:`refresh_catalogue`, which it shares its provider read
    and its write with. It takes only the never-seen shows, and a provider failure writes
    NOTHING: the show stays « never seen » and the daily refresh retries it first, instead of
    waiting the week that a recorded failure imposes.

    Args:
        store: The catalogue store.
        index_conn: An open connection to ``library.db`` (read only).
        provider_clients: The provider clients.
        now: Current unix time (stamped as ``fetched_at``).
        max_shows: Upper bound of shows attempted (each costs one ``get_tv`` and one
            ``get_episodes`` per season).
        filed: The media folders the dispatch just filed. Their shows come first, by the
            folder the index holds for each item, so the cap never leaves the show just
            filed behind other never-seen ones.

    Returns:
        The report: ``failed`` shows are those left to the daily refresh, ``remaining`` those
        beyond ``max_shows``.
    """
    missing = store.due(now, known=library_shows(index_conn, filed), missing_only=True)
    refreshed = failed = skipped = remaining = 0
    for provider, provider_id in missing:
        client = provider_clients.get(provider)
        if client is None:
            skipped += 1
            continue
        if refreshed + failed >= max_shows:
            remaining += 1
            continue
        try:
            status, episodes = _fetch_show(client, provider_id)
            store.replace_show(provider, provider_id, status, episodes, now)
        except Exception as exc:  # noqa: BLE001 — fail-soft: a provider failure never fails the filing
            failed += 1
            log.warning("acquire.catalogue.fill_failed", provider=provider, provider_id=provider_id, error=str(exc))
            continue
        refreshed += 1
    return CatalogueRefreshReport(refreshed=refreshed, failed=failed, skipped=skipped, remaining=remaining)


def _fetch_show(client: TvCatalogueClient, provider_id: str) -> tuple[str | None, list[CatalogueEpisode]]:
    """Read a show's status and every episode, specials included.

    Args:
        client: The provider client.
        provider_id: The show's id at that provider.

    Returns:
        ``(status, episodes)``. Any provider error propagates: a show is replaced
        whole or not at all.
    """
    # The catalogue reads the show's status and seasons, never its title: a title the provider serves
    # corrupted does not stop this show's refresh (the scrape, strict, still refuses to file it).
    with title_mode(TitleMode.AS_SERVED):
        details = client.get_tv(provider_id)
    episodes: dict[tuple[int, int], CatalogueEpisode] = {}
    for season in sorted({s.season_number for s in details.seasons or []}):
        for info in client.get_episodes(provider_id, season):
            episodes.setdefault(
                (season, info.episode_number),
                CatalogueEpisode(season, info.episode_number, air_date_of(info.air_date), info.title or None),
            )
    return details.series_status, [episodes[k] for k in sorted(episodes)]
