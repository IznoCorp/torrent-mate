"""The environment's ``app`` store: ``app.db``, ``app-dev.db`` or ``app-staging.db``.

One more SQLite file beside ``library`` and ``acquire`` (Q2/Q13: three stores by owner,
one file per environment by suffix). It holds the application layer's own state: the
push subscriptions, and the accounts with their roles, Plex links and sessions — a push
subscription belongs to an account, and goes with it — the first answers of the v1
writes sent with an idempotency key, and the suggestions each account rejected; and where
each scheduled job stands, what the watch saw of each service and dependency, and what each
process loaded when it started. Each aggregate is reached through its own repository over the
one connection and its lock; :meth:`AppStore.immediate` makes calls across them one transaction.

Concurrency model: the same as ``acquire/store.py``. WAL plus ``busy_timeout`` in the
canonical PRAGMA set; the core ``db_lock`` is taken only briefly around the whole opening
(:func:`~personalscraper.core.sqlite.open_checked`, once per process and file) and released
at once. It is a strict leaf, never held across another lock, so the lock order is
``tunnel lock > disk lock > library folder lock > indexer_lock > acquire.db.lock > app.db.lock``
(the tunnel, disk and library folder locks are ``lock.py``'s).

Lazy open: :func:`build_app_store` returns an inert handle (no directory, no connection,
no lock, no migration); the file opens on the first access to a repository or to
:meth:`AppStore.immediate`. That first access may come from several threads of the web's
threadpool at once: a thread lock makes exactly one of them open the connection.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Final

from personalscraper.app.accounts.access_repository import AccessRepository
from personalscraper.app.accounts.account_repository import AccountRepository
from personalscraper.app.accounts.notice_repository import NoticeRepository, PreferenceRepository
from personalscraper.app.accounts.pin_repository import PlexPinRepository
from personalscraper.app.accounts.role_repository import RoleRepository
from personalscraper.app.accounts.session_repository import SessionRepository
from personalscraper.app.acquisition.rejection_repository import SuggestionRejectionRepository
from personalscraper.app.acquisition.watchlist_repository import PlexWatchlistRepository
from personalscraper.app.history.printed_text import PrintedText
from personalscraper.app.idempotency.repository import IdempotencyRepository
from personalscraper.app.playback.repository import PlaybackRepository
from personalscraper.app.store.begun_deletion_repository import BegunDeletionRepository
from personalscraper.app.store.boot_repository import BootRepository
from personalscraper.app.store.component_repository import ComponentRepository
from personalscraper.app.store.correction_repository import CorrectionRepository
from personalscraper.app.store.errors import AppMigrationError
from personalscraper.app.store.filing_board import FilingRepository
from personalscraper.app.store.off_catalogue_repository import OffCatalogueRepository
from personalscraper.app.store.owed_repository import OwedRepository
from personalscraper.app.store.plex_gone_repository import PlexGoneRepository
from personalscraper.app.store.schedule_repository import ScheduleRepository
from personalscraper.app.store.setting_repository import SettingRepository
from personalscraper.app.supervisor.lease_repository import LeaseRepository
from personalscraper.app.supervisor.queue_repository import QueueRepository
from personalscraper.app.tunnels.repository import TunnelRepository
from personalscraper.core.app_store import APP_MIGRATIONS_DIR
from personalscraper.core.sqlite import open_checked, safe_rollback
from personalscraper.logger import get_logger
from personalscraper.push.store import SqlitePushSubscriptionStore

if TYPE_CHECKING:
    from personalscraper.conf.models.config import Config

log = get_logger("app.store")

_MIGRATIONS_DIR: Final = APP_MIGRATIONS_DIR

# Generous timeout for the BRIEF open+migrate lock (never 0: several short-lived
# processes can legitimately contend for it on a first boot).
_MIGRATION_LOCK_TIMEOUT_S: Final = 10.0


class AppStore:
    """The environment's ``app.db``: inert until first use; opened by ``open_checked``."""

    def __init__(self, db_path: Path) -> None:
        """Build an inert handle; nothing is opened.

        Args:
            db_path: The ``app`` store file of the environment.
        """
        self._db_path = db_path
        self._conn: sqlite3.Connection | None = None
        self._push: SqlitePushSubscriptionStore | None = None
        self._roles: RoleRepository | None = None
        self._accounts: AccountRepository | None = None
        self._sessions: SessionRepository | None = None
        self._assistant_accesses: AccessRepository | None = None
        self._pins: PlexPinRepository | None = None
        self._settings: SettingRepository | None = None
        self._playback: PlaybackRepository | None = None
        self._runs: QueueRepository | None = None
        self._lease: LeaseRepository | None = None
        self._notices: NoticeRepository | None = None
        self._preferences: PreferenceRepository | None = None
        self._idempotency: IdempotencyRepository | None = None
        self._suggestion_rejections: SuggestionRejectionRepository | None = None
        self._plex_watchlist: PlexWatchlistRepository | None = None
        self._tunnels: TunnelRepository | None = None
        self._schedules: ScheduleRepository | None = None
        self._printed_text: PrintedText | None = None
        self._components: ComponentRepository | None = None
        self._boots: BootRepository | None = None
        self._filings: FilingRepository | None = None
        self._off_catalogue: OffCatalogueRepository | None = None
        self._corrections: CorrectionRepository | None = None
        self._owed: OwedRepository | None = None
        self._plex_gone: PlexGoneRepository | None = None
        self._begun_deletions: BegunDeletionRepository | None = None
        self._closed = False
        # ``db_lock`` serialises open + migrate across processes only; this one serialises
        # the threads of one process, so concurrent first accesses open a single connection.
        self._open_lock = threading.Lock()
        # Python's sqlite3 does not make concurrent use of one connection safe: the
        # repositories over it hold this one lock around every use.
        self._conn_lock = threading.RLock()
        #: Whether an :meth:`immediate` is open; read and written under ``_conn_lock``.
        self._writing = False

    def _ensure_open(self) -> sqlite3.Connection:
        """Open the connection and migrate the schema on first access.

        Returns:
            The open connection to the ``app`` store.

        Raises:
            RuntimeError: If the store has already been closed.
            AppMigrationError: If a pending migration fails to apply.
        """
        if self._closed:
            raise RuntimeError("AppStore is closed")
        conn = self._conn
        if conn is not None:
            return conn
        with self._open_lock:
            if self._closed:
                raise RuntimeError("AppStore is closed")
            if self._conn is not None:
                return self._conn

            conn = open_checked(
                self._db_path,
                migrations_dir=_MIGRATIONS_DIR,
                lock_timeout=_MIGRATION_LOCK_TIMEOUT_S,
                migration_error=AppMigrationError,
            )

            self._conn = conn
            log.debug("app.store.opened", db_path=str(self._db_path))
            return conn

    @contextmanager
    def immediate(self) -> Iterator[None]:
        """Run the calls inside as one transaction holding the writer lock.

        One opened inside another is part of it: what it wrote is undone alone when it raises, and nothing is
        committed before the outer one ends.

        Yields:
            Nothing; every write inside commits on exit, or none does.

        Raises:
            BaseException: Whatever the block raised, after the rollback; a refused
                ``COMMIT`` is rolled back too, so the writer lock is never kept.
        """
        conn = self._ensure_open()
        # The lock spans the whole transaction: no other thread's statement may land
        # inside it on the shared connection; this thread's calls re-enter it.
        with self._conn_lock:
            if self._writing:
                with self._savepoint(conn):
                    yield
                return
            conn.execute("BEGIN IMMEDIATE")
            self._writing = True
            try:
                yield
            except BaseException:
                self._writing = False
                # SQLite may already have ended the transaction (SQLITE_FULL, IOERR): a bare
                # ROLLBACK would then raise and hide the block's own error.
                safe_rollback(conn)
                raise
            self._writing = False
            try:
                conn.execute("COMMIT")
            except BaseException:
                safe_rollback(conn)
                raise

    @contextmanager
    def _savepoint(self, conn: sqlite3.Connection) -> Iterator[None]:
        """Run the calls inside as one step of the open transaction.

        Args:
            conn: The connection, its transaction open.

        Yields:
            Nothing.

        Raises:
            BaseException: Whatever the block raised, once what it wrote is undone.
        """
        conn.execute("SAVEPOINT nested")
        try:
            yield
        except BaseException:
            # SQLite may already have ended the whole transaction: then there is nothing left to undo.
            if conn.in_transaction:
                conn.execute("ROLLBACK TO nested")
                conn.execute("RELEASE nested")
            raise
        conn.execute("RELEASE nested")

    @contextmanager
    def snapshot(self) -> Iterator[None]:
        """Run the reads inside as one consistent view, without the writer lock.

        A deferred transaction: WAL fixes its snapshot at the first read, so every read inside sees
        the base as of that instant, while a writer (the supervisor's every-2-seconds writes) is
        neither waited for nor held up.

        Yields:
            Nothing; the transaction is ended on exit and nothing is written.

        Raises:
            BaseException: Whatever the block raised, after the transaction is ended.
        """
        conn = self._ensure_open()
        with self._conn_lock:
            conn.execute("BEGIN")
            try:
                yield
            finally:
                safe_rollback(conn)

    @property
    def push(self) -> SqlitePushSubscriptionStore:
        """The push subscriptions (opens, and migrates, the store on first access).

        Returns:
            The push subscription store over this store's connection.
        """
        conn = self._ensure_open()
        if self._push is None:
            self._push = SqlitePushSubscriptionStore(conn, lock=self._conn_lock)
        return self._push

    @property
    def roles(self) -> RoleRepository:
        """The roles' rows (opens, and migrates, the store on first access).

        Returns:
            The role repository over this store's connection.
        """
        conn = self._ensure_open()
        if self._roles is None:
            self._roles = RoleRepository(conn, lock=self._conn_lock)
        return self._roles

    @property
    def accounts(self) -> AccountRepository:
        """The accounts' rows (opens, and migrates, the store on first access).

        Returns:
            The account repository over this store's connection.
        """
        conn = self._ensure_open()
        if self._accounts is None:
            self._accounts = AccountRepository(conn, lock=self._conn_lock)
        return self._accounts

    @property
    def sessions(self) -> SessionRepository:
        """The sessions' rows (opens, and migrates, the store on first access).

        Returns:
            The session repository over this store's connection.
        """
        conn = self._ensure_open()
        if self._sessions is None:
            self._sessions = SessionRepository(conn, lock=self._conn_lock)
        return self._sessions

    @property
    def assistant_accesses(self) -> AccessRepository:
        """The assistants' accesses (opens, and migrates, the store on first access).

        Returns:
            The access repository over this store's connection.
        """
        conn = self._ensure_open()
        if self._assistant_accesses is None:
            self._assistant_accesses = AccessRepository(conn, lock=self._conn_lock)
        return self._assistant_accesses

    @property
    def pins(self) -> PlexPinRepository:
        """The Plex sign-in PINs' rows (opens, and migrates, the store on first access).

        Returns:
            The Plex PIN repository over this store's connection.
        """
        conn = self._ensure_open()
        if self._pins is None:
            self._pins = PlexPinRepository(conn, lock=self._conn_lock)
        return self._pins

    @property
    def settings(self) -> SettingRepository:
        """The application settings (opens, and migrates, the store on first access).

        Returns:
            The setting repository over this store's connection.
        """
        conn = self._ensure_open()
        if self._settings is None:
            self._settings = SettingRepository(conn, lock=self._conn_lock)
        return self._settings

    @property
    def playback(self) -> PlaybackRepository:
        """What plays and what was watched (opens, and migrates, the store on first access).

        Returns:
            The playback repository over this store's connection.
        """
        conn = self._ensure_open()
        if self._playback is None:
            self._playback = PlaybackRepository(conn, lock=self._conn_lock)
        return self._playback

    @property
    def runs(self) -> QueueRepository:
        """The queue of asked runs (opens, and migrates, the store on first access).

        Returns:
            The queue repository over this store's connection.
        """
        conn = self._ensure_open()
        if self._runs is None:
            self._runs = QueueRepository(conn, lock=self._conn_lock)
        return self._runs

    @property
    def lease(self) -> LeaseRepository:
        """The supervisor's lease (opens, and migrates, the store on first access).

        Returns:
            The lease repository over this store's connection.
        """
        conn = self._ensure_open()
        if self._lease is None:
            self._lease = LeaseRepository(conn, lock=self._conn_lock)
        return self._lease

    @property
    def notices(self) -> NoticeRepository:
        """The accounts' in-app notices (opens, and migrates, the store on first access).

        Returns:
            The notice repository over this store's connection.
        """
        conn = self._ensure_open()
        if self._notices is None:
            self._notices = NoticeRepository(conn, lock=self._conn_lock)
        return self._notices

    @property
    def preferences(self) -> PreferenceRepository:
        """The accounts' push switches (opens, and migrates, the store on first access).

        Returns:
            The preference repository over this store's connection.
        """
        conn = self._ensure_open()
        if self._preferences is None:
            self._preferences = PreferenceRepository(conn, lock=self._conn_lock)
        return self._preferences

    @property
    def idempotency(self) -> IdempotencyRepository:
        """The writes' idempotency records (opens, and migrates, the store on first access).

        Returns:
            The idempotency repository over this store's connection.
        """
        conn = self._ensure_open()
        if self._idempotency is None:
            self._idempotency = IdempotencyRepository(conn, lock=self._conn_lock)
        return self._idempotency

    @property
    def suggestion_rejections(self) -> SuggestionRejectionRepository:
        """The suggestions each account rejected (opens, and migrates, the store on first access).

        Returns:
            The rejection repository over this store's connection.
        """
        conn = self._ensure_open()
        if self._suggestion_rejections is None:
            self._suggestion_rejections = SuggestionRejectionRepository(conn, lock=self._conn_lock)
        return self._suggestion_rejections

    @property
    def plex_watchlist(self) -> PlexWatchlistRepository:
        """Each account's Plex watchlist as last read (opens, and migrates, the store on first access).

        Returns:
            The watchlist repository over this store's connection.
        """
        conn = self._ensure_open()
        if self._plex_watchlist is None:
            self._plex_watchlist = PlexWatchlistRepository(conn, lock=self._conn_lock)
        return self._plex_watchlist

    @property
    def tunnels(self) -> TunnelRepository:
        """The tunnels and their filed releases (opens, and migrates, the store on first access).

        Returns:
            The tunnel repository over this store's connection.
        """
        conn = self._ensure_open()
        if self._tunnels is None:
            self._tunnels = TunnelRepository(conn, lock=self._conn_lock)
        return self._tunnels

    @property
    def schedules(self) -> ScheduleRepository:
        """Where each scheduled job stands (opens, and migrates, the store on first access).

        Returns:
            The schedule repository over this store's connection.
        """
        conn = self._ensure_open()
        if self._schedules is None:
            self._schedules = ScheduleRepository(conn, lock=self._conn_lock)
        return self._schedules

    @property
    def printed_text(self) -> PrintedText:
        """What the passes printed (opens, and migrates, the store on first access).

        Returns:
            The texts over this store's connection.
        """
        conn = self._ensure_open()
        if self._printed_text is None:
            self._printed_text = PrintedText(conn, lock=self._conn_lock)
        return self._printed_text

    @property
    def components(self) -> ComponentRepository:
        """What the watch saw of each component (opens, and migrates, the store on first access).

        Returns:
            The component repository over this store's connection.
        """
        conn = self._ensure_open()
        if self._components is None:
            self._components = ComponentRepository(conn, lock=self._conn_lock)
        return self._components

    @property
    def boots(self) -> BootRepository:
        """What each process loaded when it started (opens, and migrates, the store on first access).

        Returns:
            The boot repository over this store's connection.
        """
        conn = self._ensure_open()
        if self._boots is None:
            self._boots = BootRepository(conn, lock=self._conn_lock)
        return self._boots

    @property
    def filings(self) -> FilingRepository:
        """Where each filing in progress stands (opens, and migrates, the store on first access).

        Returns:
            The filing repository over this store's connection.
        """
        conn = self._ensure_open()
        if self._filings is None:
            self._filings = FilingRepository(conn, lock=self._conn_lock)
        return self._filings

    @property
    def off_catalogue(self) -> OffCatalogueRepository:
        """What was answered of the episodes off the catalogue (opens, and migrates, the store on first access).

        Returns:
            The repository over this store's connection.
        """
        conn = self._ensure_open()
        if self._off_catalogue is None:
            self._off_catalogue = OffCatalogueRepository(conn, lock=self._conn_lock)
        return self._off_catalogue

    @property
    def corrections(self) -> CorrectionRepository:
        """The episode files renamed as the episode they are (opens, and migrates, the store on first access).

        Returns:
            The repository over this store's connection.
        """
        conn = self._ensure_open()
        if self._corrections is None:
            self._corrections = CorrectionRepository(conn, lock=self._conn_lock)
        return self._corrections

    @property
    def owed(self) -> OwedRepository:
        """What each filed medium still misses (opens, and migrates, the store on first access).

        Returns:
            The repository over this store's connection.
        """
        conn = self._ensure_open()
        if self._owed is None:
            self._owed = OwedRepository(conn, lock=self._conn_lock)
        return self._owed

    @property
    def plex_gone(self) -> PlexGoneRepository:
        """What left the disks and Plex may still list (opens, and migrates, the store on first access).

        Returns:
            The repository over this store's connection.
        """
        conn = self._ensure_open()
        if self._plex_gone is None:
            self._plex_gone = PlexGoneRepository(conn, lock=self._conn_lock)
        return self._plex_gone

    @property
    def begun_deletions(self) -> BegunDeletionRepository:
        """The deletions of the library begun and not ended (opens, and migrates, the store on first access).

        Returns:
            The repository over this store's connection.
        """
        conn = self._ensure_open()
        if self._begun_deletions is None:
            self._begun_deletions = BegunDeletionRepository(conn, lock=self._conn_lock)
        return self._begun_deletions

    def close(self) -> None:
        """Close the connection if it was opened, once no thread uses it any more; idempotent and fail-soft.

        A connection closed under another thread's statement crashes the interpreter: at a server's stop, a session
        may still be read for an event being sent.
        """
        # Under the open lock: a first access still opening finishes first, and its
        # connection is the one closed here, never one left behind.
        with self._open_lock:
            self._closed = True
            self._push = None
            self._roles = None
            self._accounts = None
            self._sessions = None
            self._pins = None
            self._settings = None
            self._playback = None
            self._runs = None
            self._lease = None
            self._notices = None
            self._preferences = None
            self._idempotency = None
            self._suggestion_rejections = None
            self._tunnels = None
            self._schedules = None
            self._printed_text = None
            self._components = None
            self._boots = None
            self._filings = None
            self._off_catalogue = None
            self._corrections = None
            self._owed = None
            self._plex_gone = None
            self._begun_deletions = None
            conn, self._conn = self._conn, None
        if conn is None:
            return
        # The open lock is given back first: a thread holding this one may be asking for it, to be told the store is
        # closed.
        with self._conn_lock:
            try:
                conn.close()
            except Exception as exc:  # noqa: BLE001 — fail-soft close contract
                log.warning("app.store.close_conn_failed", error=str(exc))
        log.debug("app.store.closed", db_path=str(self._db_path))


def build_app_store(config: Config) -> AppStore:
    """Build an INERT :class:`AppStore` at the environment's ``app`` store path.

    Args:
        config: The typed configuration; ``paths.data_dir`` and ``PERSONALSCRAPER_ENV``
            name the file.

    Returns:
        An inert :class:`AppStore`; opens nothing until first use.
    """
    return AppStore(config.app_db_path)
