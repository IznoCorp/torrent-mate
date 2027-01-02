"""Concrete ``AcquireStore`` over ``core/sqlite``: 6 sub-stores, lock-free reads.

One ``acquire.db`` file shared by six sub-store method namespaces
(``store.follow.*``, ``store.wanted.*``, ``store.seed.*``,
``store.cross_seed.*``, ``store.watch.*``) over a single connection — matching
the indexer pattern where one DB file backs many logical writers (no
3-file/3-lock split).

Concurrency model (CORRECTED — see DESIGN §6.3):
    Cross-process single-writer is provided by **SQLite itself** — WAL mode +
    an explicit ``BEGIN IMMEDIATE`` on every write (:func:`_write_tx`) +
    ``busy_timeout=5000`` (in the canonical PRAGMA set).  This is exactly the
    model used by the indexer outbox publisher and the Phase-5 lock-free seed-
    obligation writer.  The store does **NOT** hold a lifetime flock.

    The core ``db_lock`` (flock) is taken **only briefly** around
    a whole opening (open, checks, migrations), which runs once per process and
    database file (:func:`~personalscraper.core.sqlite.open_checked`); later openings
    take no lock at all.  It is released immediately.  It is a **strict leaf**: never held
    across an FS operation or a qBit HTTP call, never acquired with
    ``timeout=0``, never held for the store's lifetime.  The total lock order is
    ``indexer_lock > acquire.db.lock > app.db.lock`` (``app.db.lock`` is a
    leaf, see ``app/store/store.py``); the ``acquire.db.lock`` is now only the
    brief migration lock.

    **Reads are lock-free** (WAL).  No lock anywhere on the read path — this is
    a hard requirement of the Phase-4/5 fail-open delete-permit reader, which
    must never block on or contend for the writer lock.

Lazy open:
    :func:`build_acquire_store` returns an inert handle — it opens nothing (no
    ``mkdir``, no connection, no lock, no migration).  The connection opens on
    the **first sub-store access** via :meth:`ConcreteAcquireStore._ensure_open`.
    Commands that never touch acquire state (e.g. the read-only JSON CLI
    commands, the library-index cron) open nothing and take no lock — so the
    shared composition root does NOT serialize unrelated commands.  Open and
    migration errors (``AcquireCorruptError`` / ``AcquireMigrationError`` /
    ``AcquireLockError``) therefore surface at **first access**, not at boot;
    this is intentional and fail-open-friendly (the future delete-permit treats
    store-unavailable as ALLOW).

Connection: opened by :func:`personalscraper.core.sqlite.open_checked`, which uses
``isolation_level=None`` (autocommit).  Writes are wrapped in explicit
``BEGIN IMMEDIATE`` / ``COMMIT`` / ``ROLLBACK`` (indexer convention) so a failed
write does not leave a half-applied transaction.  ``conn.row_factory`` is set to
:class:`sqlite3.Row` lazily before SELECTs so row mappers can index by column
name.

``close()`` is **fail-soft**: if a connection was opened it is closed without
raising; it is idempotent (double-close is safe) and a pure no-op when the store
was never opened, honoring ``AcquireContext.close()``'s no-suppress contract.

Logging: ``personalscraper.logger.get_logger`` (NEVER ``structlog.get_logger``);
event names ``acquire.store.*``.  Imports: ``core/``, ``conf/`` + stdlib only.
"""

from __future__ import annotations

import os
import sqlite3
import time
from collections.abc import Collection, Generator, Sequence
from contextlib import contextmanager
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from personalscraper.acquire._candidate_store import _CandidateSubStore
from personalscraper.acquire._cross_seed_pair_store import _CrossSeedPairSubStore
from personalscraper.acquire._cross_seed_store import _CrossSeedSubStore
from personalscraper.acquire._download_marks import DownloadMarksStore
from personalscraper.acquire._explore_store import _ExploreSubStore
from personalscraper.acquire._long_wait_store import _LongWaitSubStore
from personalscraper.acquire._provenance_store import ProvenanceRow, _ProvenanceSubStore
from personalscraper.acquire._publication_store import _PublicationSubStore
from personalscraper.acquire._ratio_store import _GrabCostSubStore, _RatioSubStore, _TorrentUploadSubStore
from personalscraper.acquire._requester_store import _RequesterSubStore
from personalscraper.acquire._set_aside_store import _SetAsideSubStore
from personalscraper.acquire._stall_watch import _StallWatchSubStore
from personalscraper.acquire._store_rows import (
    _media_ref_from_json,
    _media_ref_to_json,
    _row_to_followed,
    _row_to_obligation_record,
    _row_to_seed,
    decode_tried_hashes,
)
from personalscraper.acquire._suggestion_store import _SuggestionSubStore
from personalscraper.acquire._synopsis_store import _SynopsisSubStore
from personalscraper.acquire._tracker_store import _TrackerHealthSubStore, _TrackerObservationSubStore
from personalscraper.acquire._viewed_store import _ViewedSubStore
from personalscraper.acquire._wanted_store import _WantedSubStore
from personalscraper.acquire._watch_store import _WatchSubStore
from personalscraper.acquire.client_comparison import (
    ComparisonHeld,
    hold_comparison,
    is_compared,
    mark_compared,
    read_held,
    was_compared,
)
from personalscraper.acquire.desired import (
    SUBTITLES_ACCEPTED,
    ProfileOverride,
    accepts_subtitles,
    quality_profile_from_json,
    quality_profile_to_json,
)
from personalscraper.acquire.domain import (
    CHOSEN_RELEASE_OFF_PROFILE,
    HOLD_REASONS,
    OPEN_WANTED_STATUSES,
    FollowCard,
    FollowedSeries,
    FollowKind,
    ObligationRecord,
    ReleasedBy,
    SatisfiedBy,
    SeedObligation,
    SeedRuleName,
)
from personalscraper.acquire.download_readings import _DownloadReadingsSubStore
from personalscraper.acquire.errors import (
    AcquireCorruptError,
    AcquireLockError,
    AcquireMigrationError,
)
from personalscraper.acquire.refusals import PROFILE_CAUSES, SearchRefusals
from personalscraper.acquire.unplaced_obligations import TorrentTraces, may_be_filed_in
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.identity import MediaRef
from personalscraper.core.path_forms import is_same_or_under, path_key, rebased
from personalscraper.core.sqlite import connect_read_only, open_checked
from personalscraper.core.sqlite._open import OpenDbErrorFactories
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire.catalogue import CatalogueStore

log = get_logger("acquire.store")

_MIGRATIONS_DIR = Path(__file__).parent / "migrations"

# Generous timeout for the BRIEF open+migrate lock.  apply_migrations is
# idempotent (a no-op once user_version is current), so the steady-state path
# holds this lock for microseconds; the timeout only matters on a genuine first-
# boot race where two processes try to create the schema at once.  It is NOT
# timeout=0: that was the lifetime-lock regression and is wrong for a migration
# lock that several short-lived processes can legitimately contend for.
_MIGRATION_LOCK_TIMEOUT_S = 10.0

# Factory bundle so the core (event-free) open_db raises the rich, attribute-
# bearing AcquireCorruptError through the acquire open path.  Only `corrupt` is
# wired: the other failure shapes (invalid-path / disk-full / fk-orphans) are
# already prevented upstream (AcquireConfig WAL-safety validator; no FKs that an
# external writer could orphan on a fresh acquire.db) and keep their bare core
# markers, which still subclass the same hierarchy.
_OPEN_DB_ERROR_FACTORIES = OpenDbErrorFactories(corrupt=AcquireCorruptError)


def quarantine_files(db_path: Path) -> list[Path]:
    """List the quarantined copies of *db_path* lying beside it, read from the directory alone.

    ``open_db`` renames a corrupt store to ``<name>.corrupt-<unix_ts>``. While one stays, the store is a
    standing unknown: an empty store opened in its place would hold none of the seed obligations.

    The folder is listed explicitly: a glob swallows a listing failure and answers « none », and a
    folder that cannot be listed cannot tell whether a quarantine file lies in it.

    Args:
        db_path: Path of ``acquire.db``.

    Returns:
        The quarantine files, sorted by name; empty when there is none, or no folder at all.

    Raises:
        OSError: The folder exists but cannot be listed; whether a quarantine file lies in it is unknown.
    """
    try:
        names = os.listdir(db_path.parent)
    except FileNotFoundError:
        return []
    prefix = f"{db_path.name}.corrupt-"
    return sorted(db_path.parent / name for name in names if name.startswith(prefix))


def refuse_if_quarantined(db_path: Path) -> None:
    """Refuse to open *db_path* while a quarantined copy lies beside it (row 696).

    Args:
        db_path: Path of ``acquire.db``.

    Raises:
        AcquireCorruptError: A quarantine file of *db_path* exists, or its folder cannot be listed;
            nothing is created or opened.
    """
    try:
        quarantined = quarantine_files(db_path)
    except OSError as exc:
        raise AcquireCorruptError(db_path, db_path.parent, listing_error=exc) from exc
    if quarantined:
        raise AcquireCorruptError(db_path, quarantined[0])


def open_acquire_db(db_path: Path) -> sqlite3.Connection:
    """Open ``acquire.db``: checked and migrated once per process and file, refused while quarantined.

    Args:
        db_path: Path of ``acquire.db``.

    Returns:
        The connection; the caller closes it.

    Raises:
        AcquireLockError: If the brief migration lock of a whole opening cannot be acquired.
        AcquireCorruptError: If ``acquire.db`` is malformed, or a quarantined copy lies beside it.
        AcquireMigrationError: If a pending migration fails to apply.
    """
    return open_checked(
        db_path,
        migrations_dir=_MIGRATIONS_DIR,
        lock_timeout=_MIGRATION_LOCK_TIMEOUT_S,
        lock_error=AcquireLockError,
        errors=_OPEN_DB_ERROR_FACTORIES,
        migration_error=AcquireMigrationError,
        guard=partial(refuse_if_quarantined, db_path),
    )


# ---------------------------------------------------------------------------
# Write transaction helper
# ---------------------------------------------------------------------------


#: The savepoint a write joining an open transaction runs under (SQLite stacks equal names).
_NESTED_WRITE = "acquire_nested_write"


@contextmanager
def _write_tx(conn: sqlite3.Connection) -> Generator[None, None, None]:
    """Run a write transaction with explicit BEGIN IMMEDIATE / COMMIT / ROLLBACK.

    The connection is opened in autocommit mode (``isolation_level=None``), so
    an explicit ``BEGIN IMMEDIATE`` is required to take the writer lock for the
    duration of the mutation.  On any exception the transaction is rolled back
    and the exception re-raised.

    Inside a transaction already open on the connection (a unit of work,
    :meth:`ConcreteAcquireStore.transaction`), the write JOINS it as a savepoint:
    its own failure undoes only its statements, and nothing commits before the
    outer transaction does.

    Args:
        conn: The shared :class:`sqlite3.Connection` to ``acquire.db``.

    Yields:
        ``None`` — the transaction is open for the duration of the ``with``
        block.

    Raises:
        Exception: Whatever the wrapped write raises (after rollback).
    """
    if conn.in_transaction:
        conn.execute(f"SAVEPOINT {_NESTED_WRITE}")
        try:
            yield
        except BaseException:
            conn.execute(f"ROLLBACK TO {_NESTED_WRITE}")
            conn.execute(f"RELEASE {_NESTED_WRITE}")
            raise
        conn.execute(f"RELEASE {_NESTED_WRITE}")
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")


# ---------------------------------------------------------------------------
# Follow identity: the ids a follow learns, and the duplicates it reports
# ---------------------------------------------------------------------------


def _learned[T: (int, str)](held: T | None, offered: T | None, held_elsewhere: set[T | None]) -> T | None:
    """Return one provider slot of a follow after an add offered it an id.

    Args:
        held: The id the follow holds in this slot, or ``None``.
        offered: The id the add carries in this slot, or ``None``.
        held_elsewhere: The ids the other rows of the same medium hold in this slot.

    Returns:
        *held* when the follow holds an id (never overwritten), when nothing is offered,
        or when another row already holds the offered id; else the offered id.
    """
    if held is not None or offered is None or offered in held_elsewhere:
        return held
    return offered


def _widened_ref(held: MediaRef, offered: MediaRef, others: list[MediaRef]) -> MediaRef | None:
    """Return *held* widened with the ids of *offered* it lacks, or ``None`` when it learns none.

    The separation of ids: a slot the follow fills is never overwritten, and an id that
    another row of the same medium and kind (*others*, a duplicate) already holds is not
    copied: a duplicate already shares an id with the follow, so copying its other ids would
    make the two rows the same whole JSON, and the merge would learn what it is meant to
    keep apart. Every id learned is held by no duplicate.

    Args:
        held: The ids of the row merged into.
        offered: The ids of the follow being added.
        others: The ids of the other rows of its kind holding one of *offered*'s ids.

    Returns:
        The widened ref, or ``None`` when *held* already says all it can learn.
    """
    widened = MediaRef(
        tvdb_id=_learned(held.tvdb_id, offered.tvdb_id, {other.tvdb_id for other in others}),
        tmdb_id=_learned(held.tmdb_id, offered.tmdb_id, {other.tmdb_id for other in others}),
        imdb_id=_learned(held.imdb_id, offered.imdb_id, {other.imdb_id for other in others}),
    )
    return None if widened == held else widened


def _log_duplicate_id(media_ref: MediaRef, rowids: list[int | None]) -> None:
    """Report that two or more follow rows hold one of *media_ref*'s ids.

    The rows are a medium written twice: before ``add`` merged learned ids, or as a film
    and a show sharing an IMDb id, which ``add`` keeps apart (``acquire.follow.kind_conflict``).
    A lookup given neither a kind nor a TVDB id matches a TMDB id in both kinds, so it may
    also gather a film and a show that only share that number. They are reported, never
    folded here: they are measured first, and what becomes of them is the operator's
    decision. ``acquisition-follow-duplicates`` lists the shared ids.

    Args:
        media_ref: The ids looked up.
        rowids: The rows holding them, in the lookup's order.
    """
    log.warning(
        "acquire.follow.duplicate_id",
        tvdb_id=media_ref.tvdb_id,
        tmdb_id=media_ref.tmdb_id,
        imdb_id=media_ref.imdb_id,
        rowids=rowids,
    )


def _log_id_conflicts(target: FollowedSeries, offered: MediaRef) -> None:
    """Report each slot where the row merged into holds another id than the one offered.

    The held id is kept (never overwritten); the offered one is not written. Two media
    sharing one id, or a TVDB/TMDB mapping that changed, would otherwise vanish in silence.

    Args:
        target: The row merged into.
        offered: The ids of the follow being added.
    """
    held = target.media_ref
    for provider, held_id, offered_id in (
        ("tvdb", held.tvdb_id, offered.tvdb_id),
        ("tmdb", held.tmdb_id, offered.tmdb_id),
        ("imdb", held.imdb_id, offered.imdb_id),
    ):
        if held_id is not None and offered_id is not None and held_id != offered_id:
            log.warning(
                "acquire.follow.id_conflict",
                rowid=target.id,
                provider=provider,
                held=held_id,
                offered=offered_id,
            )


def _log_kind_conflict(rowid: int | None, held_kind: str, offered_kind: FollowKind) -> None:
    """Report a row of another kind in the way of the follow being added.

    Two ways. IMDb numbers films and shows together, so the follow's IMDb id may find a
    row of the other kind: an add never merges into it, which would rewrite a film as a
    show, and goes on within its own kind. Or the row holds exactly the ids the follow's
    row would learn: the unique index admits one row per JSON, so they stay unlearned.
    One case still takes the row over: when no row of the follow's kind is found and the
    row holds the follow's very ids, the insert's ``ON CONFLICT`` backstop gives it the
    offered kind, as before this merge existed.

    Args:
        rowid: The row of the other kind.
        held_kind: Its kind.
        offered_kind: The kind of the follow being added.
    """
    log.warning(
        "acquire.follow.kind_conflict",
        rowid=rowid,
        held_kind=held_kind,
        offered_kind=offered_kind,
    )


#: Lookups one :meth:`_FollowSubStore.find_all_by_refs` statement carries: five bound values each,
#: so a chunk stays far under SQLite's variable limit whatever the build's default.
_LOOKUP_CHUNK = 100


# ---------------------------------------------------------------------------
# Sub-stores (method namespaces over the shared connection)
# ---------------------------------------------------------------------------


class _FollowSubStore:
    """Writer + reader for the ``followed_series`` table."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        """Initialise with the shared connection.

        Args:
            conn: Shared :class:`sqlite3.Connection` to ``acquire.db``.
        """
        self._conn = conn

    def add(self, series: FollowedSeries) -> int:
        """Persist a :class:`FollowedSeries` on the row of its medium and return that rowid.

        The medium is looked up first by any of its provider ids, within its kind
        (:meth:`find_all_by_ref`). An add never merges into a row of another kind,
        which its IMDb id may find (IMDb numbers both kinds together): such a row is
        logged as ``acquire.follow.kind_conflict`` and the add goes on within its own
        kind. The first row of its kind found is the follow: the ids it lacks are
        merged into its ``media_ref_json`` (widened, never narrowed, a held id never
        overwritten, a clash logged as ``acquire.follow.id_conflict``), and it is
        reactivated and refreshed. The row is made a standing follow (``scope = 'follow'``,
        ``removed_at`` cleared): adding a medium a one-off request or a removed row holds is
        how it becomes a follow, on the same row. So the same show stored ``{tvdb: X}`` and
        later followed from its TMDB card as ``{tvdb: X, tmdb: Y}`` stays ONE row, which the
        whole-JSON unique index (migration 004, dropped by 037) never caught. Two or more rows
        of its kind found are a duplicate written before this merge existed: the first is the
        follow, the duplicate is logged, and it learns only the ids no other row of its kind
        holds; nothing is folded.

        No row of its kind found inserts a new row, ``RETURNING id`` reading its rowid. No
        index makes the whole text of the ids unique: a film and a show may hold the same
        text, each found by its own kind.

        The lookup and the write share one ``BEGIN IMMEDIATE``: a second
        concurrent add serialises behind the first, then finds its row and merges
        into it — one row, no ``IntegrityError`` leaking to the caller.

        Args:
            series: The :class:`FollowedSeries` to persist.

        Returns:
            The rowid of the row holding the follow (the found row, or the freshly
            inserted one).
        """
        with _write_tx(self._conn):
            found = self.find_all_by_ref(series.media_ref, kind=series.kind)
            for follow in found:
                if follow.kind != series.kind:
                    _log_kind_conflict(follow.id, follow.kind, series.kind)
            target = next((follow for follow in found if follow.kind == series.kind), None)
            if target is not None:
                return self._merge_into(target, found, series)
            row = self._conn.execute(
                """
                INSERT INTO followed_series
                  (media_ref_json, title, active,
                   quality_profile_json, cadence_json, added_at, kind, year, replace_owned,
                   original_title, original_language)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                RETURNING id
                """,
                (
                    _media_ref_to_json(series.media_ref),
                    series.title,
                    1 if series.active else 0,
                    series.quality_profile_json,
                    series.cadence_json,
                    series.added_at,
                    series.kind,
                    series.year,
                    1 if series.replace_owned else 0,
                    series.original_title,
                    series.original_language,
                ),
            ).fetchone()
        assert row is not None  # RETURNING always yields the affected row
        return int(row[0])

    def _merge_into(self, target: FollowedSeries, found: list[FollowedSeries], series: FollowedSeries) -> int:
        """Merge *series* into *target*, the first row of its kind found (inside :meth:`add`'s transaction).

        The row keeps its kind: *target* is of the series' kind, so the merge never
        rewrites a film as a show. Only the other rows of that kind are its duplicates:
        a row of the other kind numbers its TVDB and TMDB ids apart, so it neither counts
        as one nor keeps *target* from learning an id.

        Args:
            target: The row merged into, of the series' kind.
            found: Every row holding one of the series' ids, in the lookup's order,
                *target* among them.
            series: The follow being added.

        Returns:
            The rowid of the row merged into.
        """
        same_kind = [follow for follow in found if follow.kind == target.kind]
        others = [follow for follow in same_kind if follow is not target]
        assert target.id is not None  # read from the table, so it carries its rowid
        if others:
            _log_duplicate_id(series.media_ref, [follow.id for follow in same_kind])
        _log_id_conflicts(target, series.media_ref)
        widened = _widened_ref(target.media_ref, series.media_ref, [other.media_ref for other in others])
        widened_json = _media_ref_to_json(widened) if widened is not None else None
        if widened_json is not None:
            # A row of the other kind is never among `others`, yet it may hold exactly the widened
            # ids: the follow would then be that row's twin, and the two kinds would be told apart
            # by nothing but their kind. Learning them is skipped, as before the index went (K3).
            clash = self._conn.execute(
                "SELECT id, kind FROM followed_series WHERE media_ref_json = ? AND id != ?",
                (widened_json, target.id),
            ).fetchone()
            if clash is not None:
                if int(clash[0]) not in {follow.id for follow in found}:  # else logged by `add`
                    _log_kind_conflict(int(clash[0]), str(clash[1]), series.kind)
                widened_json = None
        self._conn.execute(
            """
            UPDATE followed_series SET
              -- NULL keeps the stored JSON byte for byte when no id was learned.
              media_ref_json = COALESCE(?, media_ref_json),
              active = 1,
              scope = 'follow',
              -- A removed row that comes back is followed from the date of this add, not of its first.
              added_at = CASE WHEN removed_at IS NULL THEN added_at ELSE ? END,
              removed_at = NULL,
              -- A row that stands holds no ask of the removal it comes back from (migration 048).
              left_ask_json = NULL,
              title = ?,
              replace_owned = MAX(replace_owned, ?),
              original_title = COALESCE(?, original_title),
              original_language = COALESCE(?, original_language)
            WHERE id = ?
            """,
            (
                widened_json,
                series.added_at,
                series.title,
                1 if series.replace_owned else 0,
                series.original_title,
                series.original_language,
                target.id,
            ),
        )
        return target.id

    def learn_ids(self, followed_id: int, ref: MediaRef) -> None:
        """Add to a row the provider ids it lacks, unless another standing row already names exactly the widened set.

        Args:
            followed_id: Rowid of the ``followed_series`` row.
            ref: Ids of the same medium.
        """
        row = self.get(followed_id)
        widened = None if row is None else _widened_ref(row.media_ref, ref, [])
        if widened is None:
            return
        with _write_tx(self._conn):
            self._conn.execute(
                "UPDATE followed_series SET media_ref_json = ? WHERE id = ? AND NOT EXISTS "
                "(SELECT 1 FROM followed_series WHERE media_ref_json = ? AND id != ? AND removed_at IS NULL)",
                (_media_ref_to_json(widened), followed_id, _media_ref_to_json(widened), followed_id),
            )

    def get(self, followed_id: int) -> FollowedSeries | None:
        """Return the :class:`FollowedSeries` for *followed_id*, or ``None``.

        Args:
            followed_id: Rowid of the ``followed_series`` row.

        Returns:
            The :class:`FollowedSeries` if present, else ``None``.
        """
        self._conn.row_factory = sqlite3.Row
        row = self._conn.execute(
            """
            SELECT id, media_ref_json, title, active,
                   quality_profile_json, cadence_json, added_at, kind, year, replace_owned,
                   original_title, original_language, scope, removed_at
            FROM followed_series WHERE id = ?
            """,
            (followed_id,),
        ).fetchone()
        return _row_to_followed(row) if row is not None else None

    def find_all_by_ref(self, media_ref: MediaRef, *, kind: FollowKind | None = None) -> list[FollowedSeries]:
        """Return every row holding one of *media_ref*'s provider ids, by the id it matches.

        Each id the ref carries is tried by ``json_extract`` on ``media_ref_json``, active
        and inactive rows alike: a lookup ``{tvdb: A, tmdb: Y}`` finds a row stored
        ``{tmdb: Y}`` though its TVDB id misses. Rows matched by the TVDB id come first,
        then the TMDB id, then the IMDb id, each oldest first: the first row is the one
        the lookup by the first id present always answered, and the fall-through only
        speaks when that lookup found nothing.

        TVDB and TMDB number films and shows apart, so their ids match only rows of the
        medium's kind. With *kind* ``None``, a ref holding a TVDB id is taken for a show
        (TVDB is the shows' provider) for its TVDB and TMDB ids alike: a film row holding
        a TVDB id is found by a lookup given ``kind="movie"``. A ref holding none matches
        a TMDB id whatever the row's kind, as the lookup always did. IMDb
        numbers both kinds together: its id matches across kinds. An id the ref does not
        carry is bound as ``NULL``, and ``= NULL`` matches nothing.

        Args:
            media_ref: The provider ids to look up.
            kind: The medium's kind, when the caller knows it.

        Returns:
            The matching rows (``id`` populated); empty when none holds any of the ids. Two
            or more rows are one medium written twice (a duplicate).
        """
        numbered_kind = kind if kind is not None else ("show" if media_ref.tvdb_id is not None else None)
        self._conn.row_factory = sqlite3.Row
        rows = self._conn.execute(
            """
            SELECT * FROM (
                SELECT id, media_ref_json, title, active,
                       quality_profile_json, cadence_json, added_at, kind, replace_owned,
                       original_title, original_language, scope, removed_at,
                       CASE
                         WHEN json_extract(media_ref_json, '$.tvdb_id') = :tvdb
                              AND (:kind IS NULL OR kind = :kind) THEN 0
                         WHEN json_extract(media_ref_json, '$.tmdb_id') = :tmdb
                              AND (:kind IS NULL OR kind = :kind) THEN 1
                         WHEN json_extract(media_ref_json, '$.imdb_id') = :imdb THEN 2
                       END AS match_rank
                FROM followed_series
            )
            WHERE match_rank IS NOT NULL
            ORDER BY match_rank, id
            """,
            {
                "tvdb": media_ref.tvdb_id,
                "tmdb": media_ref.tmdb_id,
                "imdb": media_ref.imdb_id,
                "kind": numbered_kind,
            },
        ).fetchall()
        return [_row_to_followed(r) for r in rows]

    def find_all_by_refs(self, lookups: Sequence[tuple[MediaRef, FollowKind | None]]) -> list[list[FollowedSeries]]:
        """Answer many :meth:`find_all_by_ref` lookups with one query per :data:`_LOOKUP_CHUNK`.

        A page of search results is flagged ``followed`` from this: a query per result is the
        cost it replaces. Each lookup gets what the single lookup gives it, by the same rule
        (TVDB, then TMDB, then IMDb matches, each oldest first; the kind restricting the TVDB
        and TMDB ids), in its own slot, so the answer lines up with the ask.

        Args:
            lookups: ``(media_ref, kind)`` pairs, as :meth:`find_all_by_ref` takes them.

        Returns:
            One list of rows per lookup, in the order asked; ``[]`` for a medium no row holds.
        """
        answers: list[list[FollowedSeries]] = []
        for start in range(0, len(lookups), _LOOKUP_CHUNK):
            answers.extend(self._find_chunk(lookups[start : start + _LOOKUP_CHUNK]))
        return answers

    def _find_chunk(self, lookups: Sequence[tuple[MediaRef, FollowKind | None]]) -> list[list[FollowedSeries]]:
        """Answer one chunk of lookups with a single statement.

        Args:
            lookups: At most :data:`_LOOKUP_CHUNK` ``(media_ref, kind)`` pairs.

        Returns:
            One list of rows per lookup, in the order asked.
        """
        answers: list[list[FollowedSeries]] = [[] for _ in lookups]
        if not lookups:
            return answers
        values: list[object] = []
        for number, (media_ref, kind) in enumerate(lookups):
            numbered_kind = kind if kind is not None else ("show" if media_ref.tvdb_id is not None else None)
            values.extend((number, media_ref.tvdb_id, media_ref.tmdb_id, media_ref.imdb_id, numbered_kind))
        placeholders = ", ".join("(?, ?, ?, ?, ?)" for _ in lookups)
        self._conn.row_factory = sqlite3.Row
        rows = self._conn.execute(
            f"""
            WITH asked(n, tvdb, tmdb, imdb, kind) AS (VALUES {placeholders})
            SELECT * FROM (
                SELECT asked.n AS n, f.id, f.media_ref_json, f.title, f.active,
                       f.quality_profile_json, f.cadence_json, f.added_at, f.kind, f.replace_owned,
                       f.original_title, f.original_language, f.scope, f.removed_at,
                       CASE
                         WHEN json_extract(f.media_ref_json, '$.tvdb_id') = asked.tvdb
                              AND (asked.kind IS NULL OR f.kind = asked.kind) THEN 0
                         WHEN json_extract(f.media_ref_json, '$.tmdb_id') = asked.tmdb
                              AND (asked.kind IS NULL OR f.kind = asked.kind) THEN 1
                         WHEN json_extract(f.media_ref_json, '$.imdb_id') = asked.imdb THEN 2
                       END AS match_rank
                FROM asked CROSS JOIN followed_series AS f
            )
            WHERE match_rank IS NOT NULL
            ORDER BY n, match_rank, id
            """,  # noqa: S608 — only the placeholder groups are interpolated; every value is bound
            values,
        ).fetchall()
        for row in rows:
            answers[row["n"]].append(_row_to_followed(row))
        return answers

    def find_by_ref(self, media_ref: MediaRef, *, kind: FollowKind | None = None) -> FollowedSeries | None:
        """Return the follow of *media_ref*'s medium, or ``None``.

        The first row :meth:`find_all_by_ref` finds: the oldest row matched by the
        highest-priority id. Two or more rows are a duplicate, logged as
        ``acquire.follow.duplicate_id`` (the ids and the rowids). Used by the follow
        CLI and v0's create route to enforce the idempotent-add / reactivate logic.

        Args:
            media_ref: Provider-ID key to look up.
            kind: The medium's kind, when the caller knows it (see
                :meth:`find_all_by_ref`).

        Returns:
            The :class:`FollowedSeries` (with ``id`` populated) if found, else
            ``None``.
        """
        found = self.find_all_by_ref(media_ref, kind=kind)
        if not found:
            return None
        if len(found) > 1:
            _log_duplicate_id(media_ref, [follow.id for follow in found])
        return found[0]

    def list_active(self) -> list[FollowedSeries]:
        """Return the active FOLLOWS, ordered by id.

        A follow is a ``scope = 'follow'`` row that is neither inactive nor removed. A
        one-off request row (``scope = 'request'``, DESIGN O-2 A) is not a follow: detect,
        the airing poll and ``follow list`` all read this and never see one. The projection
        writes ``active = 0`` for a removed row, and ``removed_at IS NULL`` holds the same
        line for a writer that forgot it. Requests are read by :meth:`list_requests`.

        Returns:
            A list of :class:`FollowedSeries` where ``active=True``, of scope ``follow``
            and not removed, possibly empty.
        """
        self._conn.row_factory = sqlite3.Row
        rows = self._conn.execute(
            """
            SELECT id, media_ref_json, title, active,
                   quality_profile_json, cadence_json, added_at, kind, replace_owned,
                   original_title, original_language, original_backfill_attempted_at, scope, removed_at
            FROM followed_series
            WHERE active = 1 AND scope = 'follow' AND removed_at IS NULL
            ORDER BY id
            """
        ).fetchall()
        return [_row_to_followed(r) for r in rows]

    def list_requests(self) -> list[FollowedSeries]:
        """Return the standing one-off request rows, ordered by id.

        A request is a ``scope = 'request'`` row that is active and not removed. Detect
        reads it to keep its catalogue fresh, and enqueues nothing for it: the request's own
        wanted rows (its season, or the episodes it lacks) are its whole work.

        Returns:
            A list of :class:`FollowedSeries` of scope ``request``, possibly empty.
        """
        self._conn.row_factory = sqlite3.Row
        rows = self._conn.execute(
            """
            SELECT id, media_ref_json, title, active,
                   quality_profile_json, cadence_json, added_at, kind, replace_owned,
                   original_title, original_language, original_backfill_attempted_at, scope, removed_at
            FROM followed_series
            WHERE active = 1 AND scope = 'request' AND removed_at IS NULL
            ORDER BY id
            """
        ).fetchall()
        return [_row_to_followed(r) for r in rows]

    def list_all(self) -> list[FollowedSeries]:
        """Return every ``followed_series`` row (any scope, active, inactive or removed), ordered by id.

        Used by ``follow list --all`` and by the title maps, which want a title by id
        whatever the row is.

        Returns:
            A list of all :class:`FollowedSeries`, possibly empty.
        """
        self._conn.row_factory = sqlite3.Row
        rows = self._conn.execute(
            """
            SELECT id, media_ref_json, title, active,
                   quality_profile_json, cadence_json, added_at, kind, replace_owned,
                   original_title, original_language, scope, removed_at
            FROM followed_series
            ORDER BY id
            """
        ).fetchall()
        return [_row_to_followed(r) for r in rows]

    def end_request(self, followed_id: int, *, now: int) -> bool:
        """End a one-off request whose every row is closed, deciding and writing in ONE statement.

        The request is marked removed and inactive only if, at the instant of the write, it
        is a standing request (scope ``request``, not removed), none of its wanted rows is
        open (:data:`~personalscraper.acquire.domain.OPEN_WANTED_STATUSES`) and it holds at
        least one row, of any kind: a season mostly held is asked by its episodes
        alone. The conditions live inside the ``UPDATE``, so a row opened
        or inserted by a concurrent pass between a caller's read and this write keeps the
        request standing: the check and the write cannot be separated.

        Args:
            followed_id: Rowid of the ``followed_series`` row.
            now: Unix epoch seconds of the removal.

        Returns:
            ``True`` when this call ended the request, ``False`` when a condition did not hold.
        """
        open_statuses = sorted(OPEN_WANTED_STATUSES)
        placeholders = ", ".join("?" for _ in open_statuses)
        with _write_tx(self._conn):
            cursor = self._conn.execute(
                f"""
                UPDATE followed_series SET removed_at = ?, active = 0, left_ask_json = NULL
                WHERE id = ? AND scope = 'request' AND removed_at IS NULL
                  AND NOT EXISTS (
                    SELECT 1 FROM wanted
                    WHERE wanted.followed_id = followed_series.id AND wanted.status IN ({placeholders})
                  )
                  AND EXISTS (
                    SELECT 1 FROM wanted
                    WHERE wanted.followed_id = followed_series.id
                  )
                """,  # noqa: S608 — the placeholders are literal '?' marks, every value is bound
                (now, followed_id, *open_statuses),
            )
        return cursor.rowcount > 0

    def refollow(self, followed_id: int) -> None:
        """Make an existing row a standing follow again: active, scope ``follow``, not removed.

        The row keeps its id, its wanted rows and its history. Used by ``follow add`` on a
        medium whose row is inactive, a one-off request or removed. The ask a removal kept
        (``left_ask_json``) goes: a standing row holds none. A removed row is followed from now
        (``added_at``): what was filed under its first follow is not what this one asks. What the ended ask
        had set of its quality (its floor, the VOSTFR exception, the override) goes with it, as on the web.

        Args:
            followed_id: Rowid of the ``followed_series`` row.
        """
        with _write_tx(self._conn):
            row = self._conn.execute(
                "SELECT quality_profile_json, removed_at FROM followed_series WHERE id = ?", (followed_id,)
            ).fetchone()
            if row is not None and row["removed_at"] is not None and row["quality_profile_json"] is not None:
                ended = quality_profile_from_json(row["quality_profile_json"])
                anew = replace(ended, min_resolution=None, required_audio=frozenset(), override=ProfileOverride())
                self._conn.execute(
                    "UPDATE followed_series SET quality_profile_json = ? WHERE id = ?",
                    (quality_profile_to_json(anew), followed_id),
                )
            self._conn.execute(
                "UPDATE followed_series SET active = 1, scope = 'follow', removed_at = NULL, left_ask_json = NULL, "
                "added_at = CASE WHEN removed_at IS NULL THEN added_at ELSE ? END WHERE id = ?",
                (int(time.time()), followed_id),
            )

    def set_active(self, followed_id: int, active: bool) -> None:
        """Set the ``active`` flag on a ``followed_series`` row.

        Used for both soft unfollow (``active=False``) and refollow
        (``active=True``).  Runs inside a single ``_write_tx`` BEGIN IMMEDIATE
        so concurrent callers serialize correctly.

        Args:
            followed_id: Rowid of the ``followed_series`` row.
            active: ``True`` to refollow; ``False`` to soft-unfollow.
        """
        with _write_tx(self._conn):
            self._conn.execute(
                "UPDATE followed_series SET active = ? WHERE id = ?",
                (1 if active else 0, followed_id),
            )

    def clear_quality_profile(self, followed_id: int) -> None:
        """Drop a follow's stored profile, so the permissive default stands in its place.

        Args:
            followed_id: Rowid of the ``followed_series`` row.
        """
        with _write_tx(self._conn):
            self._conn.execute("UPDATE followed_series SET quality_profile_json = NULL WHERE id = ?", (followed_id,))

    def set_replace_owned(self, followed_id: int) -> None:
        """Raise the §5 replacement authorisation of a film follow (``askReplacement``, row 1012).

        The flag lives exactly as long as the replacement: it is lowered by each of its ends
        (:meth:`clear_replace_owned`, :meth:`end_replacements_of`), never at the enqueue.

        Args:
            followed_id: Rowid of the ``followed_series`` row.
        """
        with _write_tx(self._conn):
            self._conn.execute(
                "UPDATE followed_series SET replace_owned = 1 WHERE id = ?",
                (followed_id,),
            )

    def clear_replace_owned(self, followed_id: int) -> None:
        """Lower the §5 replacement authorisation: the replacement ended (row 1012).

        Called inside the transaction of the end itself: the new copy landed (the sweep), or the
        person abandoned a want that holds no torrent (``deleteFollow``). Left raised, every later
        detect would ask the film again, which is a loop, not a replacement.

        Args:
            followed_id: Rowid of the ``followed_series`` row.
        """
        with _write_tx(self._conn):
            self._conn.execute(
                "UPDATE followed_series SET replace_owned = 0 WHERE id = ?",
                (followed_id,),
            )

    def end_replacements_of(self, hashes: Sequence[str]) -> list[int]:
        """Lower the replacement authorisation of the follows whose OPEN want holds one of *hashes* (row 1012).

        The torrent of a replacement removed from the client, or its staged medium abandoned: the
        replacement ends with it. The replacement's want is the follow's open one, and it alone is
        read: a closed row of the same follow keeps the hash of the release it once took (the copy in
        place, when this follow acquired it; a want given up), and removing THAT torrent ends nothing.
        Only a film follow carries the flag; one raised on any other follow (``REPLACE_FLAG_ORPHAN``)
        is lowered alike, lowering ends nothing that runs. Written inside the caller's transaction
        when one is open.

        Args:
            hashes: The info hashes, any letter case.

        Returns:
            The follows whose flag this call lowered.
        """
        wanted = sorted({one.lower() for one in hashes if one})
        if not wanted:
            return []
        marks = ", ".join("?" for _ in wanted)
        open_statuses = tuple(sorted(OPEN_WANTED_STATUSES))
        with _write_tx(self._conn):
            rows = self._conn.execute(
                f"""
                SELECT DISTINCT f.id FROM followed_series AS f
                JOIN wanted AS w ON w.followed_id = f.id
                WHERE f.replace_owned = 1 AND lower(w.grabbed_hash) IN ({marks})
                  AND w.status IN ({", ".join("?" for _ in open_statuses)})
                """,  # noqa: S608 — placeholders only
                (*wanted, *open_statuses),
            ).fetchall()
            ids = [int(row[0]) for row in rows]
            if ids:
                self._conn.execute(
                    f"UPDATE followed_series SET replace_owned = 0 WHERE id IN ({', '.join('?' for _ in ids)})",  # noqa: S608
                    ids,
                )
        return ids

    def delete(self, followed_id: int) -> None:
        """REMOVE a follow: everything still queued for it goes, and the follow with it when nothing else is left.

        Distinct from :meth:`set_active` (« mettre en pause »), which the API
        used to call for BOTH verbs: « Retirer le suivi » and « Mettre en
        pause » wrote the same row, so a removal the operator asked for never
        happened (their report, 2026-08-08).

        Open ``wanted`` rows go with it, or the search pass would keep working for
        a follow that no longer exists. Rows that already reached the client
        (``grabbed``/``done``/…) are KEPT — their acquisition is real and its
        provenance must stay readable — and a ``wanted`` row always belongs to a
        follow (``followed_id`` is NOT NULL since 038): so a follow still holding
        such a row is not deleted but marked removed (``removed_at`` set,
        ``active = 0``), which every list of the
        follows already leaves out. A follow holding no row at all is deleted
        outright, its requesters with it.

        Args:
            followed_id: Rowid of the ``followed_series`` row.
        """
        with _write_tx(self._conn):
            self._conn.execute(
                "DELETE FROM wanted WHERE followed_id = ? AND status IN ('pending', 'searching', 'available')",
                (followed_id,),
            )
            if self._conn.execute("SELECT 1 FROM wanted WHERE followed_id = ? LIMIT 1", (followed_id,)).fetchone():
                # A closed row keeps its follow: removed, not deleted (the first stamp is kept). A row
                # this call removes keeps no ask (none is left here); one already removed keeps the ask
                # its own removal kept, which « Annuler » still hands back.
                self._conn.execute(
                    "UPDATE followed_series SET removed_at = COALESCE(removed_at, ?), active = 0, "
                    "left_ask_json = CASE WHEN removed_at IS NULL THEN NULL ELSE left_ask_json END WHERE id = ?",
                    (int(time.time()), followed_id),
                )
            else:
                self._conn.execute("DELETE FROM followed_series WHERE id = ?", (followed_id,))

    def set_titles(self, followed_id: int, *, title: str, original_title: str) -> None:
        """Replace a follow's display title and original title together.

        The one writer that may REPLACE a non-empty title (``merge_metadata``
        only fills an empty one): the detect heal of a TVDB-only show stored
        under its original-language name moves that name to ``original_title``
        and gives the row its configured-language title, in one transaction so
        the original name is never lost between two writes.

        Args:
            followed_id: Rowid of the ``followed_series`` row.
            title: The display title (the configured-language name).
            original_title: The original-language title.
        """
        with _write_tx(self._conn):
            self._conn.execute(
                "UPDATE followed_series SET title = ?, original_title = ? WHERE id = ?",
                (title, original_title, followed_id),
            )

    def card(self, followed_id: int) -> FollowCard | None:
        """Return the card facts of one row: its poster and its show's production status.

        Args:
            followed_id: Rowid of the ``followed_series`` row.

        Returns:
            The facts, or ``None`` when the row does not exist.
        """
        row = self._conn.execute(
            "SELECT poster_url, release_date, release_unreleased, release_read_at FROM followed_series WHERE id = ?",
            (followed_id,),
        ).fetchone()
        if row is None:
            return None
        from personalscraper.acquire.catalogue import CatalogueStore  # noqa: PLC0415 — it imports this module

        return FollowCard(
            poster_url=row[0],
            series_status=CatalogueStore.over(self._conn).status_of(followed_id),
            release_date=row[1],
            unreleased=bool(row[2]),
            release_read_at=row[3],
        )

    def set_release(self, followed_id: int, *, release_date: str | None, unreleased: bool, read_at: int) -> None:
        """Write what the provider just answered about a film's release (row 813).

        The whole answer replaces what was kept: a date the provider withdrew is no longer said, and a
        film it now calls released stops reading « annoncé ».

        Args:
            followed_id: Rowid of the ``followed_series`` row.
            release_date: The release date, ISO-8601, or ``None`` when the provider names none.
            unreleased: Whether the provider says the film is not released yet.
            read_at: Unix epoch seconds of the answer.
        """
        with _write_tx(self._conn):
            self._conn.execute(
                "UPDATE followed_series SET release_date = ?, release_unreleased = ?, release_read_at = ? WHERE id = ?",
                (release_date, int(unreleased), read_at, followed_id),
            )

    def set_subtitles_accepted(self, followed_id: int, accepted: bool) -> bool:
        """Write whether this acquisition also takes a release in the original version subtitled in French.

        The exception is the ``required_audio`` of the follow's own quality profile, which the search, the
        automatic grab and the release picker already read in place of the overlay's accepted audio. What the
        profile had refused is made due again by :meth:`search_refused_again`, the caller's to ask.

        Args:
            followed_id: Rowid of the ``followed_series`` row.
            accepted: ``True`` accepts VF then VOSTFR for this acquisition; ``False`` goes back to the overlay's.

        Returns:
            Whether the acquisition's accepted audio changed.
        """
        with _write_tx(self._conn):
            row = self._conn.execute(
                "SELECT quality_profile_json FROM followed_series WHERE id = ?", (followed_id,)
            ).fetchone()
            if row is None:
                return False
            if accepts_subtitles(row["quality_profile_json"]) is accepted:
                return False
            before = quality_profile_from_json(row["quality_profile_json"])
            audio = SUBTITLES_ACCEPTED if accepted else frozenset[str]()
            self._conn.execute(
                "UPDATE followed_series SET quality_profile_json = ? WHERE id = ?",
                (quality_profile_to_json(replace(before, required_audio=audio)), followed_id),
            )
            return True

    def set_profile_override(self, followed_id: int, override: ProfileOverride) -> bool:
        """Write what this acquisition changes in the quality profile, for itself alone.

        The profile's other keys (the floor in force, the VOSTFR exception) are kept.

        Args:
            followed_id: Rowid of the ``followed_series`` row.
            override: The whole override; the empty one goes back to the profile.

        Returns:
            Whether the acquisition's override changed.
        """
        with _write_tx(self._conn):
            row = self._conn.execute(
                "SELECT quality_profile_json FROM followed_series WHERE id = ?", (followed_id,)
            ).fetchone()
            if row is None:
                return False
            before = quality_profile_from_json(row["quality_profile_json"])
            if before.override == override:
                return False
            self._conn.execute(
                "UPDATE followed_series SET quality_profile_json = ? WHERE id = ?",
                (quality_profile_to_json(replace(before, override=override)), followed_id),
            )
            return True

    def refused_by_profile(self, followed_id: int, *, picks: Collection[int] = ()) -> list[int]:
        """The requests the acquisition's profile stands in the way of: those a change of it searches again.

        A waiting row holding no release whose last search was refused by a demand of the profile
        (:data:`~personalscraper.acquire.refusals.PROFILE_CAUSES`), and, among *picks*, a row held because the profile
        refused the release a person picked. A row held for another reason of a pick waits for the person, whatever the
        profile; one refused for anything else (nothing on the trackers, a cost limit, a dead swarm) is not
        lifted by the change; one with no verdict is due already.

        Args:
            followed_id: Rowid of the ``followed_series`` row.
            picks: The held rows whoever changes the profile may let go: those it picked a release for.

        Returns:
            Their rowids, oldest first.
        """
        rows = self._conn.execute(
            "SELECT id, status, last_search_at, last_search_outcome, last_search_refusals_json, last_grab_reason "
            "FROM wanted WHERE followed_id = ? AND status IN ('pending', 'available') AND grabbed_hash IS NULL "
            "ORDER BY id",
            (followed_id,),
        ).fetchall()
        refused: list[int] = []
        for row in rows:
            if row["last_grab_reason"] == CHOSEN_RELEASE_OFF_PROFILE and int(row["id"]) in picks:
                refused.append(int(row["id"]))
                continue
            if row["status"] != "pending" or row["last_grab_reason"] in HOLD_REASONS:
                continue
            stored = SearchRefusals.from_json(row["last_search_refusals_json"])
            # A verdict written before the refusals were stored names no cause: « all_filtered » is the profile's.
            if (stored is None and row["last_search_outcome"] == "all_filtered") or (
                stored is not None and not PROFILE_CAUSES.isdisjoint(stored.causes)
            ):
                refused.append(int(row["id"]))
        return refused

    def search_refused_again(
        self, followed_id: int, wanted_id: int | None = None, *, picks: Collection[int] = ()
    ) -> list[int]:
        """Make the requests the acquisition's profile refused due again, once.

        Each row of :meth:`refused_by_profile` loses its verdict, its clock and the releases kept beside it: they
        answered another profile. One held for a pick the profile refused is held no more, and waits on a search.
        Every other row keeps its clock. A row already cleared has nothing left to lose, so a second change asks
        nothing more of it.

        Args:
            followed_id: Rowid of the ``followed_series`` row.
            wanted_id: The one row to look at; ``None`` for every row of the follow.
            picks: The rows held for a pick it lets go (:meth:`refused_by_profile`).

        Returns:
            The rows due again.
        """
        with _write_tx(self._conn):
            refused = [one for one in self.refused_by_profile(followed_id, picks=picks) if wanted_id in (None, one)]
            for row_id in refused:
                self._conn.execute("DELETE FROM wanted_candidate WHERE wanted_id = ?", (row_id,))
                self._conn.execute(
                    "UPDATE wanted SET status = 'pending', last_search_at = NULL, last_search_outcome = NULL, "
                    "last_search_found = NULL, last_search_refusals_json = NULL, "
                    "last_grab_at = CASE WHEN last_grab_reason = ? THEN NULL ELSE last_grab_at END, "
                    "last_grab_reason = CASE WHEN last_grab_reason = ? THEN NULL ELSE last_grab_reason END "
                    "WHERE id = ?",
                    (CHOSEN_RELEASE_OFF_PROFILE, CHOSEN_RELEASE_OFF_PROFILE, row_id),
                )
            return refused

    def mark_original_backfill_attempt(self, followed_id: int, *, at: int) -> None:
        """Stamp the moment the detect back-fill tried to heal a follow's original title or language.

        Written for every attempt, answered or failed, so the back-fill can take the rows it has
        not tried, then the longest-untried, and a row that fails for good cannot hold the places
        of those behind it. It touches no other column.

        Args:
            followed_id: Rowid of the ``followed_series`` row.
            at: Unix epoch seconds of the attempt.
        """
        with _write_tx(self._conn):
            self._conn.execute(
                "UPDATE followed_series SET original_backfill_attempted_at = ? WHERE id = ?",
                (at, followed_id),
            )

    def merge_metadata(
        self,
        followed_id: int,
        *,
        poster_url: str | None,
        overview: str | None,
        year: int | None,
        title: str | None = None,
        original_title: str | None = None,
        original_language: str | None = None,
    ) -> None:
        """Merge the OBJ3 card metadata columns of a followed series (additive).

        Persists the ``poster_url`` / ``overview`` / ``year`` resolved for a
        follow — from the add-by-search candidate and/or the server-side
        provider enrichment (acq-states §7). ``None`` means « not known right
        now », NEVER « clear »: each column is written through ``COALESCE(?,
        col)`` so a provider outage cannot erase a value a previous add path
        already stored. Runs inside a single ``_write_tx`` BEGIN IMMEDIATE so
        the web route never opens its own connection — single-writer discipline
        (ACQUIRE-09).

        Args:
            followed_id: Rowid of the ``followed_series`` row.
            poster_url: Poster URL, or ``None`` to leave the stored one intact.
            overview: Overview/synopsis text, or ``None`` to leave it intact.
            year: Release/first-air year, or ``None`` to leave it intact.
            title: Provider title, written ONLY over an empty one. A follow
                created before the title was resolved (the add-by-ID form)
                sits there nameless — blank in the list and in its own sheet —
                and the backfill is what repairs it. A row that already has a
                name keeps it: the operator may have chosen it.
            original_title: The provider's original-language title (#435), or
                ``None`` to leave the stored one intact (COALESCE, like the
                card fields — an add path that does not know it must never
                erase a healed value).
            original_language: The medium's original language, two letters or
                ``und`` (row 857), or ``None`` to leave the stored one intact.
        """
        with _write_tx(self._conn):
            self._conn.execute(
                "UPDATE followed_series SET poster_url = COALESCE(?, poster_url), "
                "overview = COALESCE(?, overview), year = COALESCE(?, year), "
                "title = CASE WHEN trim(COALESCE(title, '')) = '' THEN COALESCE(?, title) ELSE title END, "
                "original_title = COALESCE(?, original_title), "
                "original_language = COALESCE(?, original_language) "
                "WHERE id = ?",
                (poster_url, overview, year, title, original_title, original_language, followed_id),
            )


def _ref_said(blob: str | None) -> MediaRef | None:
    """Read the provider ids a row records.

    Args:
        blob: The column.

    Returns:
        Them; ``None`` when there are none, or they cannot be read.
    """
    try:
        return _media_ref_from_json(blob) if blob else None
    except (ValueError, TypeError, KeyError):
        return None


def _traces(info_hash: str, journey: sqlite3.Row | None, grab: sqlite3.Row | None) -> TorrentTraces:
    """Gather what is recorded of a torrent no library folder is known for.

    Args:
        info_hash: The torrent, in lower case.
        journey: Its provenance's row, if any.
        grab: The row of the acquisition that grabbed it, if any.

    Returns:
        Its traces; a blob that cannot be read says nothing.
    """
    said = None if journey is None else _ref_said(journey["scraped_ref_json"])
    grabbed = [_ref_said(source["media_ref_json"]) for source in (journey, grab) if source is not None]
    refs = (said, next((ref for ref in grabbed if ref is not None), None))
    staged = [] if journey is None else [journey["ingest_path"], journey["current_path"]]
    named = [*(Path(one).name for one in staged if one), None if journey is None else journey["release_name"]]
    return TorrentTraces(
        info_hash=info_hash,
        refs=tuple(dict.fromkeys(ref for ref in refs if ref is not None)),
        kind=(journey["kind"] if journey is not None else None) or (grab["kind"] if grab is not None else None),
        names=tuple(dict.fromkeys(one for one in (*named, None if grab is None else grab["title"]) if one)),
        status=None if journey is None else journey["status"],
        recorded=journey is not None,
        staged_at=None if journey is None else journey["current_path"],
        corrected=journey is not None and bool(journey["scraped_ref_json"]),
    )


class _SeedSubStore:
    """Writer + reader for the ``seed_obligation`` table (deletion authority)."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        """Initialise with the shared connection.

        Args:
            conn: Shared :class:`sqlite3.Connection` to ``acquire.db``.
        """
        self._conn = conn

    def add(self, obligation: SeedObligation) -> int:
        """Insert a :class:`SeedObligation` row and return its rowid.

        Args:
            obligation: The :class:`SeedObligation` to persist.

        Returns:
            The rowid of the newly inserted row.
        """
        with _write_tx(self._conn):
            cur = self._conn.execute(
                """
                INSERT INTO seed_obligation
                  (info_hash, source_tracker, dispatched_path,
                   min_seed_time_s, min_ratio, added_at,
                   satisfied_at, breached_at, released_at, absent_since, cross_seed_of, seed_rule)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    obligation.info_hash,
                    obligation.source_tracker,
                    obligation.dispatched_path,
                    obligation.min_seed_time_s,
                    obligation.min_ratio,
                    obligation.added_at,
                    obligation.satisfied_at,
                    obligation.breached_at,
                    obligation.released_at,
                    obligation.absent_since,
                    obligation.cross_seed_of,
                    obligation.seed_rule,
                ),
            )
            row_id = cur.lastrowid
        assert row_id is not None  # INSERT always sets lastrowid
        return row_id

    def add_if_absent(self, obligation: SeedObligation) -> int | None:
        """Insert *obligation* unless an active row already carries its hash, in one write transaction.

        The back-fill's two writers (the sweep, the dispatch) run in different processes: the check
        and the insert hold the writer lock together (``BEGIN IMMEDIATE``), so two of them never
        leave two active rows for one hash (row 873). The schema has no constraint that would.

        Args:
            obligation: The :class:`SeedObligation` to persist.

        Returns:
            The new row's id, or ``None`` when an active row already stood for the hash.
        """
        with _write_tx(self._conn):
            standing = self._conn.execute(
                "SELECT 1 FROM seed_obligation WHERE lower(info_hash) = lower(?) AND released_at IS NULL LIMIT 1",
                (obligation.info_hash,),
            ).fetchone()
            if standing is not None:
                return None
            return self.add(obligation)

    def add_or_complete_cross_seed(self, obligation: SeedObligation) -> Literal["inserted", "completed", "held"]:
        """Write a cross-seed's obligation, or complete the bare row another writer left, in one write transaction.

        The sweep's back-fill may record a cross-seed entry between its verify and this write (row 873): its
        row (or a grab-time row not yet filed) names neither the shared files nor the origin. Under the
        writer lock (``BEGIN IMMEDIATE``) the unreleased rows of (hash, tracker) are read: none, the row is
        inserted; one with neither ``dispatched_path`` nor ``cross_seed_of``, those two alone are set from
        *obligation* (its start, floors and rule stay); any other, nothing is written, and a row filed under
        another path than *obligation*'s is warned about. A row naming no tracker (the back-fill's absent
        row) is never matched: the cross-seed gets its own row beside it.

        Args:
            obligation: The cross-seed's :class:`SeedObligation`, its path set; its ``cross_seed_of`` too, unless
                the entry was not injected by the engine and owes as any download.

        Returns:
            ``"inserted"``, ``"completed"`` or ``"held"`` (an open row already names its path or origin).
        """
        with _write_tx(self._conn):
            rows = self._conn.execute(
                "SELECT id, dispatched_path, cross_seed_of FROM seed_obligation "
                "WHERE lower(info_hash) = lower(?) AND source_tracker = ? AND released_at IS NULL ORDER BY id",
                (obligation.info_hash, obligation.source_tracker),
            ).fetchall()
            if not rows:
                self.add(obligation)
                return "inserted"
            bare = next((r[0] for r in rows if r[1] is None and r[2] is None), None)
            if bare is None:
                filed = next((r[1] for r in rows if r[1] is not None and r[1] != obligation.dispatched_path), None)
                if filed is not None:
                    log.warning(
                        "acquire.store.cross_seed_row_filed_elsewhere",
                        info_hash=obligation.info_hash,
                        row_path=filed,
                        cross_seed_path=obligation.dispatched_path,
                    )
                return "held"
            self._conn.execute(
                "UPDATE seed_obligation SET dispatched_path = ?, cross_seed_of = ? WHERE id = ?",
                (obligation.dispatched_path, obligation.cross_seed_of, bare),
            )
            return "completed"

    def find_active_by_hash(self, info_hash: str) -> SeedObligation | None:
        """Return the first active obligation carrying *info_hash*, or ``None``.

        Active = ``released_at IS NULL`` (mirrors :meth:`find_active_under`).
        Used by the grab-time writer's dedup guard and by the dispatch-time
        correlation to backfill ``dispatched_path`` instead of duplicating.

        Args:
            info_hash: Torrent info-hash (hex string).

        Returns:
            The active :class:`SeedObligation`, or ``None``.
        """
        self._conn.row_factory = sqlite3.Row
        row = self._conn.execute(
            """
            SELECT id, info_hash, source_tracker, dispatched_path,
                   min_seed_time_s, min_ratio, added_at,
                   satisfied_at, breached_at, released_at, absent_since, seed_rule,
                   satisfied_by, observed_ratio, observed_seed_time_s, observed_at, seeding_since, cross_seed_of
            FROM seed_obligation
            WHERE info_hash = ? AND released_at IS NULL
            LIMIT 1
            """,
            (info_hash,),
        ).fetchone()
        return _row_to_seed(row) if row is not None else None

    def list_active_by_hash(self, info_hash: str) -> list[SeedObligation]:
        """Return every active obligation carrying *info_hash*, met or not, oldest first.

        Which of them is met is not the store's to say (row 960): a row stamped met under a floor looser
        than its tracker's rule today is owed again, and only ``acquire.obligations.judge`` reads that.
        One unmet row is enough for the files to be owed, whatever the other rows of the hash say
        ([d95a32] point 8).

        Args:
            info_hash: Torrent info-hash (hex string).

        Returns:
            The active :class:`SeedObligation` rows, oldest id first.
        """
        self._conn.row_factory = sqlite3.Row
        rows = self._conn.execute(
            """
            SELECT id, info_hash, source_tracker, dispatched_path,
                   min_seed_time_s, min_ratio, added_at,
                   satisfied_at, breached_at, released_at, absent_since, seed_rule,
                   satisfied_by, observed_ratio, observed_seed_time_s, observed_at, seeding_since, cross_seed_of
            FROM seed_obligation
            WHERE info_hash = ? AND released_at IS NULL
            ORDER BY id
            """,
            (info_hash,),
        ).fetchall()
        return [_row_to_seed(row) for row in rows]

    def find_released_by_hash(self, info_hash: str) -> SeedObligation | None:
        """Return the latest released obligation carrying *info_hash*, or ``None``.

        A released obligation is over: ingest's copy-or-move reads it as « nothing owed »
        (audit A1), where no row at all is unknown.

        Args:
            info_hash: Torrent info-hash (hex string).

        Returns:
            The released :class:`SeedObligation`, or ``None``.
        """
        self._conn.row_factory = sqlite3.Row
        row = self._conn.execute(
            """
            SELECT id, info_hash, source_tracker, dispatched_path,
                   min_seed_time_s, min_ratio, added_at,
                   satisfied_at, breached_at, released_at, absent_since, seed_rule,
                   satisfied_by, observed_ratio, observed_seed_time_s, observed_at, seeding_since, cross_seed_of
            FROM seed_obligation
            WHERE info_hash = ? AND released_at IS NOT NULL
            ORDER BY released_at DESC, id DESC
            LIMIT 1
            """,
            (info_hash,),
        ).fetchone()
        return _row_to_seed(row) if row is not None else None

    def latest_dispatched_path(self, info_hash: str) -> str | None:
        """Return where the torrent's files went, whether its obligation is still active or released.

        What a message about a released obligation names the medium by: the active reads skip the row
        the message is about. An active row is preferred to a released one, then the newest.

        Args:
            info_hash: Torrent info-hash (hex string), in any letter case.

        Returns:
            The ``dispatched_path``, or ``None`` when no obligation of that hash holds one.
        """
        row = self._conn.execute(
            """
            SELECT dispatched_path
            FROM seed_obligation
            WHERE lower(info_hash) = ? AND dispatched_path IS NOT NULL
            ORDER BY released_at IS NOT NULL, added_at DESC
            LIMIT 1
            """,
            (info_hash.lower(),),
        ).fetchone()
        return str(row[0]) if row is not None else None

    def set_dispatched_path(self, info_hash: str, path: str) -> int:
        """Backfill ``dispatched_path`` on the active obligations for *info_hash*.

        Grab-time obligations are written with ``dispatched_path = NULL`` (the
        media is not on disk yet); the dispatch-time correlation calls this to
        attach the destination so path-based HnR protection engages.

        The hash is matched whatever its letter case, as :meth:`find_active_by_hash` reads it (row 922): a
        row stored in another case than the one asked stayed path-less, and the permit, finding nothing
        owed under the filed folder, let it go.

        Args:
            info_hash: Torrent info-hash (hex string), in any letter case.
            path: Absolute dispatched destination path.

        Returns:
            Number of rows updated.
        """
        with _write_tx(self._conn):
            cur = self._conn.execute(
                "UPDATE seed_obligation SET dispatched_path = ? "
                "WHERE lower(info_hash) = lower(?) AND released_at IS NULL",
                (path, info_hash),
            )
            return cur.rowcount

    @contextmanager
    def moving_filed(self, old: Path, new: Path) -> Generator[None, None, None]:
        """Point what is filed at *old*, or below it, at *new*, committed only if the block ends.

        The caller renames the library folder inside the block. Both records the deletion permit finds a folder
        by move: the obligations' ``dispatched_path``, released ones too, the provenance's ``dispatch_path``
        (a path-less obligation, or a torrent whose state is recorded nowhere, is found by it), and the loose
        filings'.

        Args:
            old: The library folder before its rename, in any spelling.
            new: The folder after it.

        Yields:
            Nothing; the write transaction is open.

        Raises:
            sqlite3.Error: The store cannot be read or written: nothing moved.
        """
        with _write_tx(self._conn):
            for table, key, column in (
                ("seed_obligation", "id", "dispatched_path"),
                ("staging_provenance", "info_hash", "dispatch_path"),
                ("loose_filing", "rowid", "dispatch_path"),
            ):
                rows = self._conn.execute(
                    f"SELECT {key}, {column} FROM {table} WHERE {column} IS NOT NULL"  # noqa: S608 — fixed names
                ).fetchall()
                moved = [(there, row[0]) for row in rows if (there := rebased(row[1], old, new)) is not None]
                self._conn.executemany(
                    f"UPDATE {table} SET {column} = ? WHERE {key} = ?",  # noqa: S608 — fixed names
                    moved,
                )
            yield

    @contextmanager
    def renaming_filed(self, old: Path, new: Path) -> Generator[None, None, None]:
        """:meth:`moving_filed`, for a folder renamed in the block: a process killed at any instant leaves it owed for.

        The rename is on the disk before the records are committed. Killed between the two, the folder bore a name no
        record knew, and could be deleted while its torrent still owed its seeding. So its new name is written first,
        as one that MAY hold those torrents (``loose_filing``): whichever name it is left with, the permit refuses it.

        Args:
            old: The library folder before its rename, in any spelling.
            new: The folder after it.

        Yields:
            Nothing; the write transaction is open.

        Raises:
            sqlite3.Error: The store cannot be read or written: nothing moved.
        """
        announced = self._announce_filed(old, new)
        try:
            with self.moving_filed(old, new):
                self._conn.executemany("DELETE FROM loose_filing WHERE rowid = ?", announced)
                yield
        except BaseException:
            # Refused once renamed, the folder still bears the new name here: the doubt stays with it.
            if announced and not os.path.lexists(new):
                try:
                    with _write_tx(self._conn):
                        self._conn.executemany("DELETE FROM loose_filing WHERE rowid = ?", announced)
                except sqlite3.Error:  # a doubt too many keeps, and frees nothing
                    log.warning("acquire.seed.announced_name_kept", folder=str(new), exc_info=True)
            raise

    def _announce_filed(self, old: Path, new: Path) -> list[tuple[int]]:
        """Write that a folder about to be renamed may be found by its new name, committed before it is.

        Args:
            old: The folder before its rename.
            new: The folder after it.

        Returns:
            The rows written, one by torrent and path not said there already; none for a change of case alone, which
            the permit reads as one name.
        """
        if path_key(old) == path_key(new):
            return []
        with _write_tx(self._conn):
            loose = self._conn.execute(
                "SELECT lower(info_hash), dispatch_path FROM loose_filing WHERE dispatch_path IS NOT NULL"
            ).fetchall()
            said = {(row[0], row[1]) for row in loose}
            coming = {
                (info_hash, there)
                for info_hash, filed in (*self.filed_paths(), *said)
                if (there := rebased(filed, old, new)) is not None
            }
            written: list[tuple[int]] = []
            for one in sorted(coming - said):
                row = self._conn.execute(
                    "INSERT INTO loose_filing (info_hash, dispatch_path) VALUES (?, ?) RETURNING rowid", one
                ).fetchone()
                written.append((row[0],))
            return written

    @contextmanager
    def carrying_filed(self, video: Path, new: Path) -> Generator[None, None, None]:
        """Keep a video that leaves its show protected where it goes, committed only if the block ends.

        Which torrent brought a file of a show's folder is written nowhere: every torrent whose records hold the
        folder or the season the video is in, or whose unknown filing may, is filed loosely at the video's new
        place too (``loose_filing``), so that the permit refuses that place, and any folder above it, as long as it
        refused this one. A record naming the file itself is not left behind: :meth:`moving_filed` takes it along.
        Nothing filed above the video is removed: the folder it leaves may hold other files of the same torrent.

        Args:
            video: The video, where it is, on its disk.
            new: Where it goes.

        Yields:
            Nothing; the write transaction is open.

        Raises:
            sqlite3.Error: The store cannot be read or written: nothing moved.
            OSError: A sheet of the folder cannot be read.
        """
        with _write_tx(self._conn):
            loose = self._conn.execute(
                "SELECT lower(info_hash), dispatch_path FROM loose_filing WHERE dispatch_path IS NOT NULL"
            ).fetchall()
            claiming = {
                info_hash
                for info_hash, filed in (*self.filed_paths(), *((row[0], row[1]) for row in loose))
                if is_same_or_under(video, filed)
            }
            claiming |= {
                traces.info_hash
                for _row, traces in self.unplaced()
                if not traces.elsewhere and traces.identified and may_be_filed_in(video, traces)
            }
            for info_hash in sorted(claiming):
                self._conn.execute(
                    "INSERT INTO loose_filing (info_hash, dispatch_path) SELECT ?, ? WHERE NOT EXISTS"
                    " (SELECT 1 FROM loose_filing WHERE lower(info_hash) = ? AND dispatch_path = ?)",
                    (info_hash, str(new), info_hash, str(new)),
                )
            yield

    def refile(self, info_hash: str, old: Path, new: Path) -> None:
        """Name the folder a torrent's only video went to where the records named the one it left.

        Exactly that folder, and only that torrent's records: the caller knows the torrent brought this video and no
        other.

        Args:
            info_hash: The torrent.
            old: The folder the records name.
            new: The one they are to name.

        Raises:
            sqlite3.Error: The store cannot be read or written.
        """
        with _write_tx(self._conn):
            for table, key, column in (
                ("seed_obligation", "id", "dispatched_path"),
                ("staging_provenance", "rowid", "dispatch_path"),
            ):
                rows = self._conn.execute(
                    f"SELECT {key}, {column} FROM {table}"  # noqa: S608 — fixed names
                    f" WHERE lower(info_hash) = lower(?) AND {column} IS NOT NULL",
                    (info_hash,),
                ).fetchall()
                self._conn.executemany(
                    f"UPDATE {table} SET {column} = ? WHERE {key} = ?",  # noqa: S608 — fixed names
                    [(str(new), row[0]) for row in rows if path_key(row[1]) == path_key(old)],
                )

    def unrecorded_dispatches(self) -> list[tuple[str, str, int | None]]:
        """Return the dispatched torrents the provenance knows and no obligation row names, in any state.

        A torrent filed into the library whose seeding was never recorded (its tracker's rules or the
        grab-time write missing, row 873): what it owes is unknown, and unknown is never free.

        Returns:
            ``(info_hash, dispatch_path, grabbed_at)`` for each, ordered by hash; a torrent whose files may be in
            several folders (``loose_filing``) has a row for each, the one its journey names last.
        """
        rows = self._conn.execute(
            """
            SELECT p.info_hash, p.dispatch_path, p.grabbed_at
            FROM (
                SELECT info_hash, dispatch_path, coalesce(grabbed_at, ingested_at) AS grabbed_at, 1 AS certain
                FROM staging_provenance
                UNION ALL SELECT info_hash, dispatch_path, NULL, 0 FROM loose_filing
            ) AS p
            WHERE p.dispatch_path IS NOT NULL
              -- NOT IN over an uncorrelated list: SQLite builds it once (no index on the hash), where a
              -- correlated NOT EXISTS scanned every obligation for each provenance row (row 873). Safe because
              -- seed_obligation.info_hash is NOT NULL: one NULL in the list would make NOT IN keep nothing.
              AND lower(p.info_hash) NOT IN (SELECT lower(s.info_hash) FROM seed_obligation AS s)
            ORDER BY p.info_hash, p.certain
            """
        ).fetchall()
        return [(row[0], row[1], row[2]) for row in rows]

    def unrecorded_under(self, path: Path) -> list[str]:
        """Return the hashes of :meth:`unrecorded_dispatches` filed at *path* or below it.

        The same match as :meth:`find_active_under` (row 879): whole components, both sides in the one
        guard spelling, nothing asked of the disk.

        Args:
            path: Absolute path about to be deleted.

        Returns:
            The info hashes, ordered.
        """
        return [
            info_hash for info_hash, filed, _grabbed in self.unrecorded_dispatches() if is_same_or_under(filed, path)
        ]

    def hashes_filed_under(self, path: Path) -> tuple[str, ...]:
        """Return every hash the library holds filed at *path* or below it: provenance filings and obligation rows.

        The held copy's releases a replacement must never pick again (row 1012): a provenance row whose
        ``dispatch_path`` lies there, and an obligation row whose ``dispatched_path`` lies there, released
        or not. Matched by :func:`~personalscraper.core.path_forms.is_same_or_under` (row 879).

        Args:
            path: The held film's library folder.

        Returns:
            The lower-case hashes, ordered; empty for a copy no record names (a film dropped by hand).
        """
        return tuple(sorted({info_hash for info_hash, filed in self.filed_paths() if is_same_or_under(filed, path)}))

    def filed_paths(self) -> list[tuple[str, str]]:
        """Return where every torrent was filed: provenance filings and obligation rows, released or not.

        Returns:
            ``(lower-case hash, path)`` for each record; a torrent may have several.
        """
        filings = self._conn.execute(
            "SELECT lower(info_hash), dispatch_path FROM staging_provenance WHERE dispatch_path IS NOT NULL"
        ).fetchall()
        rows = self._conn.execute(
            "SELECT lower(info_hash), dispatched_path FROM seed_obligation WHERE dispatched_path IS NOT NULL"
        ).fetchall()
        return [(row[0], row[1]) for row in (*filings, *rows)]

    def pathless_filed_under(self, path: Path) -> list[SeedObligation]:
        """Return the unreleased rows with no path whose torrent the provenance files at *path* or below it.

        Such a row names its torrent, so :meth:`unrecorded_dispatches` does not list it, and it names no
        path, so :meth:`find_active_under` does not either (row 934, DA-4). Two uncorrelated reads, each
        built once, matched by the lower-cased hash (a row stored in another letter case, row 922); the
        filing matched by :func:`~personalscraper.core.path_forms.is_same_or_under`'s rule (row 879), nothing
        asked of the disk.

        Args:
            path: Absolute path about to be deleted.

        Returns:
            The rows, oldest id first; whether each is met is the permit's question.
        """
        filings = self._conn.execute(
            """
            SELECT lower(p.info_hash), p.dispatch_path
            FROM staging_provenance AS p
            WHERE p.dispatch_path IS NOT NULL
              AND lower(p.info_hash) IN (
                  SELECT lower(s.info_hash) FROM seed_obligation AS s
                  WHERE s.dispatched_path IS NULL AND s.released_at IS NULL
              )
            """
        ).fetchall()
        # is_same_or_under's rule with the asked side spelt once: a normalised key has no trailing nor doubled
        # separator, so whole components reduce to the key itself or its prefix plus one separator. Asked of
        # every filing of a path-less row, it keeps the worst case (2 000 x 2 000) in a few milliseconds.
        root = path_key(path)
        below = root.rstrip("/") + "/"
        filed_here = {
            info_hash for info_hash, filed in filings if (key := path_key(filed)) == root or key.startswith(below)
        }
        if not filed_here:
            return []
        self._conn.row_factory = sqlite3.Row
        rows = self._conn.execute(
            """
            SELECT id, info_hash, source_tracker, dispatched_path,
                   min_seed_time_s, min_ratio, added_at,
                   satisfied_at, breached_at, released_at, absent_since, seed_rule,
                   satisfied_by, observed_ratio, observed_seed_time_s, observed_at, seeding_since, cross_seed_of
            FROM seed_obligation
            WHERE dispatched_path IS NULL
              AND released_at IS NULL
            ORDER BY id
            """
        ).fetchall()
        return [_row_to_seed(r) for r in rows if r["info_hash"].lower() in filed_here]

    def loosely_filed_at(self, path: Path) -> list[SeedObligation]:
        """Return the unreleased rows of the torrents that may have files in *path*, without it being known.

        A filing that did not know whose files it took, or that took a folder a merge had moved a part of a torrent
        into (``loose_filing``). Matched above and below: what the folder holds of the torrent is not known.

        Args:
            path: Absolute path about to be deleted.

        Returns:
            The rows, oldest id first; whether each is met is the permit's question.
        """
        filings = self._conn.execute(
            "SELECT lower(info_hash), dispatch_path FROM loose_filing WHERE dispatch_path IS NOT NULL"
        ).fetchall()
        here = {one for one, filed in filings if is_same_or_under(filed, path) or is_same_or_under(str(path), filed)}
        return [row for row in self.list_unreleased() if row.info_hash.lower() in here] if here else []

    def untraced(self) -> list[SeedObligation]:
        """Return the unreleased rows no library folder is known for and nothing ties to a medium.

        Neither the ingest nor an acquisition recorded their torrent. A cross-seed's is left out: it seeds the files
        of the torrent it was made from, and never enters the staging.

        Returns:
            The rows, oldest id first.
        """
        crossed = {
            row[0]
            for row in self._conn.execute(
                "SELECT lower(info_hash) FROM seed_obligation WHERE cross_seed_of IS NOT NULL"
                " UNION SELECT lower(entry_hash) FROM cross_seed_pair"
            )
        }
        return [
            row
            for row, traces in self.unplaced()
            if not traces.recorded and not traces.identified and traces.info_hash not in crossed
        ]

    def unplaced(self) -> list[tuple[SeedObligation, TorrentTraces]]:
        """Return the unreleased rows no library folder is known for, each with what is recorded of its torrent.

        Neither the row nor its torrent's provenance names a folder: :meth:`find_active_under` and
        :meth:`pathless_filed_under` find such a row under no path. What the provenance lacks, the acquisition that
        grabbed the torrent says.

        Returns:
            The rows, oldest id first, with their traces.
        """
        self._conn.row_factory = sqlite3.Row
        rows = self._conn.execute(
            """
            SELECT id, info_hash, source_tracker, dispatched_path,
                   min_seed_time_s, min_ratio, added_at,
                   satisfied_at, breached_at, released_at, absent_since, seed_rule,
                   satisfied_by, observed_ratio, observed_seed_time_s, observed_at, seeding_since, cross_seed_of
            FROM seed_obligation
            WHERE dispatched_path IS NULL AND released_at IS NULL
            ORDER BY id
            """
        ).fetchall()
        if not rows:
            return []
        journeys = {
            row["key"]: row
            for row in self._conn.execute(
                "SELECT lower(info_hash) AS key, media_ref_json, scraped_ref_json, kind, status, release_name,"
                " ingest_path, current_path, dispatch_path FROM staging_provenance"
            )
        }
        grabs = {
            row["key"]: row
            for row in self._conn.execute(
                "SELECT lower(w.grabbed_hash) AS key, w.media_ref_json, w.kind, f.title FROM wanted AS w"
                " LEFT JOIN followed_series AS f ON f.id = w.followed_id WHERE w.grabbed_hash IS NOT NULL"
            )
        }
        found: list[tuple[SeedObligation, TorrentTraces]] = []
        for row in rows:
            info_hash = row["info_hash"].lower()
            journey, grab = journeys.get(info_hash), grabs.get(info_hash)
            if journey is None or journey["dispatch_path"] is None:
                found.append((_row_to_seed(row), _traces(info_hash, journey, grab)))
        return found

    def find_active_under(self, path: Path) -> list[SeedObligation]:
        """Return all active obligations for *path* or any of its descendants.

        Matches obligations whose ``dispatched_path`` is either exactly *path*
        OR a descendant of *path*, by whole components
        (:func:`~personalscraper.core.path_forms.is_same_or_under`), so that ``/a/b`` matches
        ``/a/b/x`` but NOT ``/a/bc`` or ``/a/b-other``. Both sides are spelt through the one guard
        spelling (row 879): an HFS+ disk lists an accented folder decomposed while the dispatch wrote it
        composed, and a byte comparison found nothing under the folder and let it go. The comparison is
        made here, over the unreleased rows, and not in SQL, which knows no Unicode form; nothing stored
        is rewritten. Only returns obligations where ``released_at IS NULL`` (still active).

        Args:
            path: Absolute path to match against ``dispatched_path``.

        Returns:
            A list of :class:`SeedObligation` (possibly empty).
        """
        self._conn.row_factory = sqlite3.Row
        rows = self._conn.execute(
            """
            SELECT id, info_hash, source_tracker, dispatched_path,
                   min_seed_time_s, min_ratio, added_at,
                   satisfied_at, breached_at, released_at, absent_since, seed_rule,
                   satisfied_by, observed_ratio, observed_seed_time_s, observed_at, seeding_since, cross_seed_of
            FROM seed_obligation
            WHERE dispatched_path IS NOT NULL
              AND released_at IS NULL
            ORDER BY id
            """
        ).fetchall()
        return [_row_to_seed(r) for r in rows if is_same_or_under(r["dispatched_path"], path)]

    def list_unreleased(self) -> list[SeedObligation]:
        """Return every obligation whose ``released_at`` is still NULL, met or not.

        The sweep reads this one: an obligation already satisfied is released
        when its torrent leaves the client, so it must stay in the sweep's view.

        Returns:
            The unreleased :class:`SeedObligation` rows, oldest id first.
        """
        self._conn.row_factory = sqlite3.Row
        rows = self._conn.execute(
            """
            SELECT id, info_hash, source_tracker, dispatched_path,
                   min_seed_time_s, min_ratio, added_at,
                   satisfied_at, breached_at, released_at, absent_since, seed_rule,
                   satisfied_by, observed_ratio, observed_seed_time_s, observed_at, seeding_since, cross_seed_of
            FROM seed_obligation
            WHERE released_at IS NULL
            ORDER BY id
            """
        ).fetchall()
        return [_row_to_seed(r) for r in rows]

    def list_records(self) -> list[ObligationRecord]:
        """Return every obligation with every fact it holds, newest first.

        Released, met and breached rows are all in it: the obligations read model lists them all.

        Returns:
            The :class:`ObligationRecord` rows by ``added_at`` descending (then id descending).
        """
        self._conn.row_factory = sqlite3.Row
        rows = self._conn.execute(
            """
            SELECT id, info_hash, source_tracker, dispatched_path,
                   min_seed_time_s, min_ratio, added_at,
                   satisfied_at, breached_at, released_at, absent_since, seed_rule,
                   satisfied_by, observed_ratio, observed_seed_time_s, observed_at, seeding_since,
                   cross_seed_of, released_by, breach_seen_at
            FROM seed_obligation
            ORDER BY added_at DESC, id DESC
            """
        ).fetchall()
        return [_row_to_obligation_record(r) for r in rows]

    def mark_satisfied(self, obligation_id: int, satisfied_at: int, by: SatisfiedBy | None = None) -> int:
        """Set ``satisfied_at`` (and why) on an open ``seed_obligation`` row.

        Guarded so a satisfied, released or broken row is never stamped: the first judgement stands, and a row is
        never both broken and met.

        Args:
            obligation_id: Rowid of the obligation.
            satisfied_at: Unix epoch seconds.
            by: The rule that was met, ``"seedTime"`` or ``"ratio"``; ``None`` for a caller that does not
                say (the sweep, until it does).

        Returns:
            The number of rows updated (0 when the row was already closed).

        Raises:
            sqlite3.IntegrityError: If *by* is not a code the table accepts.
        """
        with _write_tx(self._conn):
            cur = self._conn.execute(
                "UPDATE seed_obligation SET satisfied_at = ?, satisfied_by = ? "
                "WHERE id = ? AND satisfied_at IS NULL AND released_at IS NULL AND breached_at IS NULL",
                (satisfied_at, by, obligation_id),
            )
            return cur.rowcount

    def adopt_rule(self, obligation_id: int, seed_rule: SeedRuleName, min_seed_time_s: int, min_ratio: float) -> bool:
        """Write a tracker's rule and floors on an ``unknown`` row, once its rules are written (migration 041).

        Guarded so only an open, unmet ``unknown`` row is rewritten: a row's rule and floors, once
        known, are never rewritten.

        Args:
            obligation_id: Rowid of the obligation.
            seed_rule: The rule the tracker's economy now says.
            min_seed_time_s: The tracker's seed-time floor.
            min_ratio: The tracker's per-torrent ratio floor.

        Returns:
            ``True`` when the row was rewritten by this call.
        """
        with _write_tx(self._conn):
            cur = self._conn.execute(
                "UPDATE seed_obligation SET seed_rule = ?, min_seed_time_s = ?, min_ratio = ? "
                "WHERE id = ? AND seed_rule = 'unknown' AND satisfied_at IS NULL AND released_at IS NULL",
                (seed_rule, min_seed_time_s, min_ratio, obligation_id),
            )
            return cur.rowcount == 1

    def mark_absent(self, obligation_id: int, seen_at: int) -> int:
        """Record the first pass that did not find the torrent in the client.

        Args:
            obligation_id: Rowid of the obligation.
            seen_at: Unix epoch seconds of that pass.

        Returns:
            The number of rows updated (0 when already marked absent or released).
        """
        with _write_tx(self._conn):
            cur = self._conn.execute(
                "UPDATE seed_obligation SET absent_since = ? "
                "WHERE id = ? AND absent_since IS NULL AND released_at IS NULL",
                (seen_at, obligation_id),
            )
            return cur.rowcount

    def clear_absent(self, obligation_id: int) -> int:
        """Forget an absence: the torrent was seen again.

        Args:
            obligation_id: Rowid of the obligation.

        Returns:
            The number of rows updated (0 when it was not marked absent).
        """
        with _write_tx(self._conn):
            cur = self._conn.execute(
                "UPDATE seed_obligation SET absent_since = NULL WHERE id = ? AND absent_since IS NOT NULL",
                (obligation_id,),
            )
            return cur.rowcount

    def release(self, obligation_id: int, released_at: int, by: ReleasedBy) -> int:
        """Set ``released_at`` and why: the first release stands.

        Args:
            obligation_id: Rowid of the obligation.
            released_at: Unix epoch seconds.
            by: ``"removedHere"`` (an application gesture released it at the gesture) or
                ``"goneFromClient"`` (the sweep saw the torrent gone).

        Returns:
            The number of rows updated (0 when already released).

        Raises:
            sqlite3.IntegrityError: If *by* is not a code the table accepts.
        """
        with _write_tx(self._conn):
            cur = self._conn.execute(
                "UPDATE seed_obligation SET released_at = ?, released_by = ? WHERE id = ? AND released_at IS NULL",
                (released_at, by, obligation_id),
            )
            return cur.rowcount

    def withdraw_unadded(self, info_hash: str) -> int:
        """Delete the open rows of a torrent that never entered the client.

        :func:`personalscraper.acquire.grab_obligation.withdraw` alone calls this, on a row it marked. The
        clauses are the last guard: a row a sweep read figures of (a met one always was), one filed, broken or
        of a cross-seed stays whatever the caller believes.

        Args:
            info_hash: The torrent's info-hash, in any letter case.

        Returns:
            The number of rows deleted.
        """
        with _write_tx(self._conn):
            cur = self._conn.execute(
                "DELETE FROM seed_obligation WHERE lower(info_hash) = lower(?) AND released_at IS NULL "
                "AND breached_at IS NULL AND observed_at IS NULL "
                "AND dispatched_path IS NULL AND cross_seed_of IS NULL",
                (info_hash,),
            )
            return cur.rowcount

    def mark_breach_seen(self, info_hash: str, tracker: str, seen_at: int) -> int:
        """Mark a broken obligation as seen by the operator; the row stays, only the badge leaves.

        Only a breached obligation of that tracker is marked, and only the first time: the operator saw
        it once.

        Args:
            info_hash: The torrent's hash.
            tracker: The obligation's source tracker.
            seen_at: Unix epoch seconds.

        Returns:
            The number of rows updated (0 when none is breached or it was already seen).
        """
        with _write_tx(self._conn):
            cur = self._conn.execute(
                "UPDATE seed_obligation SET breach_seen_at = ? "
                "WHERE info_hash = ? AND source_tracker = ? AND breached_at IS NOT NULL AND breach_seen_at IS NULL",
                (seen_at, info_hash, tracker),
            )
            return cur.rowcount

    def record_observed(self, obligation_id: int, ratio: float, seed_time_s: int, observed_at: int) -> int:
        """Keep the torrent's own figures as the sweep last read them (O-12), over the previous read.

        A released obligation keeps its last figures: nothing seeds any more.

        Args:
            obligation_id: Rowid of the obligation.
            ratio: The torrent's ratio, as the client reports it.
            seed_time_s: The torrent's seeding time in seconds, as the client reports it.
            observed_at: Unix epoch seconds of the read.

        Returns:
            The number of rows updated (0 when the row is released).
        """
        with _write_tx(self._conn):
            cur = self._conn.execute(
                "UPDATE seed_obligation SET observed_ratio = ?, observed_seed_time_s = ?, observed_at = ? "
                "WHERE id = ? AND released_at IS NULL",
                (ratio, seed_time_s, observed_at, obligation_id),
            )
            return cur.rowcount

    def set_seeding_since(self, obligation_id: int, since: int) -> int:
        """Write the instant an open row's seeding is counted from (migration 050): its one deadline's origin.

        Args:
            obligation_id: Rowid of the obligation.
            since: Unix epoch seconds: the reading's instant minus the seed time read.

        Returns:
            The number of rows updated (0 when the row is released).
        """
        with _write_tx(self._conn):
            cur = self._conn.execute(
                "UPDATE seed_obligation SET seeding_since = ? WHERE id = ? AND released_at IS NULL",
                (since, obligation_id),
            )
            return cur.rowcount

    def clear_breach(self, obligation_id: int) -> None:
        """Withdraw a breach: the torrent's files are back, its obligation runs again.

        Args:
            obligation_id: Rowid of the obligation.
        """
        with _write_tx(self._conn):
            self._conn.execute(
                "UPDATE seed_obligation SET breached_at = NULL, breach_seen_at = NULL "
                "WHERE id = ? AND released_at IS NULL",
                (obligation_id,),
            )

    def mark_breached(self, obligation_id: int, breached_at: int) -> None:
        """Set ``breached_at`` on a ``seed_obligation`` row.

        Args:
            obligation_id: Rowid of the obligation.
            breached_at: Unix epoch seconds.
        """
        with _write_tx(self._conn):
            self._conn.execute(
                "UPDATE seed_obligation SET breached_at = ? WHERE id = ?",
                (breached_at, obligation_id),
            )


# ---------------------------------------------------------------------------
# Concrete store
# ---------------------------------------------------------------------------


class ConcreteAcquireStore:
    """Concrete implementation of the :class:`AcquireStore` protocol.

    Lazy + lock-free-on-the-read-path.  Construction opens nothing: the
    connection is opened (and migrations applied under a brief leaf lock) on the
    first sub-store access.  Cross-process single-writer is SQLite-native (WAL +
    ``BEGIN IMMEDIATE`` + ``busy_timeout``); no flock is held for the
    store's lifetime.

    The six sub-stores are exposed as properties (``follow`` / ``wanted`` /
    ``seed`` / ``ratio`` / ``cross_seed`` / ``watch``) that ensure-open on
    first touch and return a sub-store bound to the shared connection.

    Attributes:
        follow: ``followed_series`` sub-store (lazy).
        wanted: ``wanted`` sub-store (lazy).
        seed: ``seed_obligation`` sub-store (deletion authority, lazy).
        cross_seed: ``cross_seed_history`` + ``cross_seed_quota`` sub-store (lazy).
        cross_seed_pairs: ``cross_seed_pair`` + ``cross_seed_exclusion`` sub-store (lazy).
        publications: ``cross_seed_publication`` sub-store (what was asked to be published, lazy).
        watch: ``watch_state`` KV sub-store (watcher daemon state, lazy).
        stall_watch: ``stall_watch`` sub-store (the reswitch's stall marks, lazy).
        download_readings: ``download_reading`` sub-store (the watcher's readings, lazy).
        download_marks: ``download_marks`` advisory sub-store (O4/D7, lazy).
        requesters: ``acquisition_requester`` sub-store (who asked for a follow, lazy).
        candidates: ``wanted_candidate`` sub-store (a wanted row's ranked candidates, lazy).
        grab_costs: ``grab_cost`` sub-store (what each grab cost in ratio, lazy).
        torrent_uploads: ``torrent_upload`` sub-store (what each torrent sent, day by day, lazy).
        suggestions: ``suggestion`` sub-store (the deck of titles worth following, lazy).
        explore: ``explore_kept`` sub-store (the exploration pages' last lists, lazy).
        synopses: ``library_synopsis`` sub-store (the library's synopses in the metadata language, lazy).
        tracker_observations: ``tracker_observation`` sub-store (an account's figures per reading, lazy).
        tracker_health: ``tracker_health`` sub-store (the outcome of the calls into a tracker, lazy).
    """

    def __init__(self, db_path: Path, *, _read_only: bool = False) -> None:
        """Initialise an INERT handle for ``db_path`` (no I/O).

        No directory is created, no connection is opened, no lock is taken and
        no migration is run until the first sub-store access.

        Args:
            db_path: Path to ``acquire.db`` (resolved by the config layer).
            _read_only: Set by :meth:`read_only` only.
        """
        self._db_path = db_path
        self._read_only = _read_only
        self._conn: sqlite3.Connection | None = None
        self._closed = False
        self._follow: _FollowSubStore | None = None
        self._wanted: _WantedSubStore | None = None
        self._catalogue: CatalogueStore | None = None
        self._seed: _SeedSubStore | None = None
        self._cross_seed: _CrossSeedSubStore | None = None
        self._cross_seed_pairs: _CrossSeedPairSubStore | None = None
        self._publications: _PublicationSubStore | None = None
        self._watch: _WatchSubStore | None = None
        self._stall_watch: _StallWatchSubStore | None = None
        self._download_readings: _DownloadReadingsSubStore | None = None
        self._provenance: _ProvenanceSubStore | None = None
        self._download_marks: DownloadMarksStore | None = None
        self._requesters: _RequesterSubStore | None = None
        self._set_aside: _SetAsideSubStore | None = None
        self._long_waits: _LongWaitSubStore | None = None
        self._candidates: _CandidateSubStore | None = None
        self._grab_costs: _GrabCostSubStore | None = None
        self._torrent_uploads: _TorrentUploadSubStore | None = None
        self._ratio: _RatioSubStore | None = None
        self._suggestions: _SuggestionSubStore | None = None
        self._viewed: _ViewedSubStore | None = None
        self._explore: _ExploreSubStore | None = None
        self._synopses: _SynopsisSubStore | None = None
        self._tracker_observations: _TrackerObservationSubStore | None = None
        self._tracker_health: _TrackerHealthSubStore | None = None

    @classmethod
    def read_only(cls, db_path: Path) -> ConcreteAcquireStore:
        """Build a store that reads ``acquire.db`` as it finds it: it never creates, locks, migrates nor writes it.

        An absent file, or a schema older than what is read, raises ``sqlite3.Error`` at the first access or read.

        Args:
            db_path: Path to ``acquire.db``.

        Returns:
            The read-only store; nothing is opened yet.
        """
        return cls(db_path, _read_only=True)

    def _ensure_open(self) -> sqlite3.Connection:
        """Open the connection on first access (:func:`open_acquire_db`).

        After this, ``self._conn`` stays open with no held lock; subsequent calls return it directly.

        Returns:
            The open :class:`sqlite3.Connection` to ``acquire.db``.

        Raises:
            RuntimeError: If the store has already been closed.
            AcquireLockError: If the brief migration lock cannot be acquired
                within :data:`_MIGRATION_LOCK_TIMEOUT_S`.
            AcquireCorruptError: If ``acquire.db`` is malformed, or a quarantined copy lies beside it.
            AcquireMigrationError: If a pending migration fails to apply.
            sqlite3.Error: If a read-only store cannot open the file as it stands.
        """
        if self._closed:
            raise RuntimeError("AcquireStore is closed")
        if self._conn is not None:
            return self._conn
        if self._read_only:
            self._conn = connect_read_only(self._db_path)
            return self._conn

        # The brief lock, the checks and the migration run once per process and file; the quarantine is
        # looked for at every opening.
        conn = open_acquire_db(self._db_path)

        self._conn = conn
        log.info("acquire.store.opened", db_path=str(self._db_path))
        return conn

    @property
    def db_path(self) -> Path:
        """The ``acquire.db`` file, which what is held beside it is named after."""
        return self._db_path

    @property
    def compared(self) -> bool:
        """Whether a sweep read the torrent client against this very file (:mod:`.client_comparison`)."""
        return is_compared(self._ensure_open(), self._db_path)

    @property
    def was_compared(self) -> bool:
        """Whether a sweep ever read the client against this store, or the one it is a copy of."""
        return was_compared(self._ensure_open())

    def mark_compared(self) -> None:
        """Record that the torrent client was read against this file."""
        mark_compared(self._ensure_open(), self._db_path)

    @property
    def comparison_held(self) -> ComparisonHeld | None:
        """Why every deletion is refused until a sweep settles it; ``None`` when they are not."""
        return read_held(self._ensure_open(), self._db_path)

    def hold_comparison(self, held: ComparisonHeld) -> None:
        """Keep why a sweep could not compare the client with this file."""
        hold_comparison(self._ensure_open(), held)

    @property
    def follow(self) -> _FollowSubStore:
        """``followed_series`` sub-store (ensures the store is open)."""
        conn = self._ensure_open()
        if self._follow is None:
            self._follow = _FollowSubStore(conn)
        return self._follow

    @property
    def wanted(self) -> _WantedSubStore:
        """``wanted`` sub-store (ensures the store is open)."""
        if self._wanted is None:
            self._wanted = _WantedSubStore(self._ensure_open(), _write_tx)
        return self._wanted

    @property
    def catalogue(self) -> CatalogueStore:
        """The aired catalogue, on this store's connection (ensures the store is open)."""
        from personalscraper.acquire.catalogue import CatalogueStore  # noqa: PLC0415 — it imports this module

        if self._catalogue is None:
            self._catalogue = CatalogueStore.over(self._ensure_open(), db_path=self._db_path)
        return self._catalogue

    @property
    def seed(self) -> _SeedSubStore:
        """``seed_obligation`` sub-store (deletion authority; ensures open)."""
        conn = self._ensure_open()
        if self._seed is None:
            self._seed = _SeedSubStore(conn)
        return self._seed

    @property
    def cross_seed(self) -> _CrossSeedSubStore:
        """``cross_seed_history`` + ``cross_seed_quota`` sub-store (ensures open)."""
        conn = self._ensure_open()
        if self._cross_seed is None:
            self._cross_seed = _CrossSeedSubStore(conn, _write_tx)
        return self._cross_seed

    @property
    def cross_seed_pairs(self) -> _CrossSeedPairSubStore:
        """``cross_seed_pair`` + ``cross_seed_exclusion`` sub-store (ensures open)."""
        if self._cross_seed_pairs is None:
            self._cross_seed_pairs = _CrossSeedPairSubStore(self._ensure_open(), _write_tx)
        return self._cross_seed_pairs

    @property
    def publications(self) -> _PublicationSubStore:
        """``cross_seed_publication`` sub-store (ensures open)."""
        if self._publications is None:
            self._publications = _PublicationSubStore(self._ensure_open(), _write_tx)
        return self._publications

    @property
    def watch(self) -> _WatchSubStore:
        """``watch_state`` KV sub-store (ensures open)."""
        if self._watch is None:
            self._watch = _WatchSubStore(self._ensure_open(), _write_tx)
        return self._watch

    @property
    def stall_watch(self) -> _StallWatchSubStore:
        """``stall_watch`` sub-store: the reswitch's stall marks (ensures open)."""
        if self._stall_watch is None:
            self._stall_watch = _StallWatchSubStore(self._ensure_open(), _write_tx)
        return self._stall_watch

    @property
    def download_readings(self) -> _DownloadReadingsSubStore:
        """``download_reading`` sub-store: what the watcher last read of the downloads (ensures open)."""
        if self._download_readings is None:
            self._download_readings = _DownloadReadingsSubStore(self._ensure_open(), _write_tx)
        return self._download_readings

    @property
    def provenance(self) -> _ProvenanceSubStore:
        """``staging_provenance`` advisory registry sub-store (ensures open)."""
        if self._provenance is None:
            self._provenance = _ProvenanceSubStore(self._ensure_open(), _write_tx)
        return self._provenance

    @property
    def download_marks(self) -> DownloadMarksStore:
        """``download_marks`` advisory sub-store (ensures the store is open)."""
        conn = self._ensure_open()
        if self._download_marks is None:
            self._download_marks = DownloadMarksStore(conn)
        return self._download_marks

    @property
    def requesters(self) -> _RequesterSubStore:
        """``acquisition_requester`` sub-store: who asked for a follow (ensures open)."""
        if self._requesters is None:
            self._requesters = _RequesterSubStore(self._ensure_open(), _write_tx)
        return self._requesters

    @property
    def set_aside(self) -> _SetAsideSubStore:
        """``episode_set_aside`` sub-store: the episodes a person stopped waiting for (ensures open)."""
        if self._set_aside is None:
            self._set_aside = _SetAsideSubStore(self._ensure_open(), _write_tx)
        return self._set_aside

    @property
    def long_waits(self) -> _LongWaitSubStore:
        """``long_wait_kept`` sub-store: the shows kept although nothing comes of them (ensures open)."""
        if self._long_waits is None:
            self._long_waits = _LongWaitSubStore(self._ensure_open(), _write_tx)
        return self._long_waits

    @property
    def candidates(self) -> _CandidateSubStore:
        """``wanted_candidate`` sub-store: a wanted row's ranked candidates (ensures open)."""
        if self._candidates is None:
            self._candidates = _CandidateSubStore(self._ensure_open(), _write_tx)
        return self._candidates

    @property
    def grab_costs(self) -> _GrabCostSubStore:
        """``grab_cost`` sub-store: what each grab of this environment cost in ratio (ensures open)."""
        if self._grab_costs is None:
            self._grab_costs = _GrabCostSubStore(self._ensure_open(), _write_tx)
        return self._grab_costs

    @property
    def ratio(self) -> _RatioSubStore:
        """``ratio_pass``/``ratio_take`` sub-store: RWK's passes and takes (ensures open)."""
        if self._ratio is None:
            self._ratio = _RatioSubStore(self._ensure_open(), _write_tx)
        return self._ratio

    @property
    def torrent_uploads(self) -> _TorrentUploadSubStore:
        """``torrent_upload`` sub-store: what each torrent sent, day by day (ensures open)."""
        if self._torrent_uploads is None:
            self._torrent_uploads = _TorrentUploadSubStore(self._ensure_open(), _write_tx)
        return self._torrent_uploads

    @property
    def suggestions(self) -> _SuggestionSubStore:
        """``suggestion`` sub-store: the deck of titles worth following (ensures open)."""
        if self._suggestions is None:
            self._suggestions = _SuggestionSubStore(self._ensure_open(), _write_tx)
        return self._suggestions

    @property
    def viewed(self) -> _ViewedSubStore:
        """``viewed_suggestion`` sub-store: the cards the titles watched bring (ensures open)."""
        if self._viewed is None:
            self._viewed = _ViewedSubStore(self._ensure_open(), _write_tx)
        return self._viewed

    @property
    def explore(self) -> _ExploreSubStore:
        """``explore_kept`` sub-store: the lists the exploration pages last read (ensures open)."""
        if self._explore is None:
            self._explore = _ExploreSubStore(self._ensure_open(), _write_tx)
        return self._explore

    @property
    def synopses(self) -> _SynopsisSubStore:
        """``library_synopsis`` sub-store: the library's synopses in the metadata language (ensures open)."""
        if self._synopses is None:
            self._synopses = _SynopsisSubStore(self._ensure_open(), _write_tx)
        return self._synopses

    @property
    def tracker_observations(self) -> _TrackerObservationSubStore:
        """``tracker_observation`` sub-store: an account's figures, one row per reading (ensures open)."""
        if self._tracker_observations is None:
            self._tracker_observations = _TrackerObservationSubStore(self._ensure_open(), _write_tx)
        return self._tracker_observations

    @property
    def tracker_health(self) -> _TrackerHealthSubStore:
        """``tracker_health`` sub-store: the outcome of the calls into a tracker (ensures open)."""
        if self._tracker_health is None:
            self._tracker_health = _TrackerHealthSubStore(self._ensure_open(), _write_tx)
        return self._tracker_health

    @contextmanager
    def transaction(self) -> Generator[None, None, None]:
        """One unit of work: every write of the block in ONE ``BEGIN IMMEDIATE``, committed together.

        The writer lock is taken at the start, so what the block reads stays what it writes
        over: a load and a save inside it are serialised against every other writer, in any
        process (WAL + ``busy_timeout``). Each sub-store write joins it as a savepoint; an
        exception leaving the block rolls everything back.

        Yields:
            ``None`` while the transaction is open.

        Raises:
            Exception: Whatever the block raises (after rollback).
        """
        with _write_tx(self._ensure_open()):
            yield

    def close(self) -> None:
        """Close the connection if one was opened (fail-soft, idempotent).

        Never raises (honors ``AcquireContext.close()``'s no-suppress contract):
        a connection-close error is swallowed and logged.  Double-close is a
        no-op, and close-without-open (the store was never accessed) is a pure
        no-op — there is no lifetime lock to release.
        """
        if self._closed:
            return
        self._closed = True
        if self._conn is None:
            # Never opened — nothing to release.
            return
        try:
            self._conn.close()
        except Exception as exc:  # noqa: BLE001 — fail-soft close contract
            log.warning("acquire.store.close_conn_failed", error=str(exc))
        if self._read_only:
            return
        log.info("acquire.store.closed", db_path=str(self._db_path))


def build_acquire_store(config: AcquireConfig) -> ConcreteAcquireStore:
    """Build an INERT :class:`ConcreteAcquireStore` handle (no I/O at build).

    Building opens nothing: no directory is created, no connection is opened, no
    lock is taken and no migration runs.  The connection opens lazily on the
    first sub-store access (:meth:`ConcreteAcquireStore._ensure_open`), at which
    point open/migration errors (``AcquireLockError`` / ``AcquireCorruptError`` /
    ``AcquireMigrationError``) may surface.  This keeps the shared composition
    root from serializing unrelated commands and is fail-open-friendly for the
    deletion path.

    Args:
        config: :class:`AcquireConfig` with a resolved ``db_path``.

    Returns:
        An inert :class:`ConcreteAcquireStore`; opens on first use.

    Raises:
        ValueError: If ``config.db_path`` is ``None`` (must be resolved by
            ``Config._resolve_derived_paths`` before this call).
    """
    if config.db_path is None:
        raise ValueError("AcquireConfig.db_path must be resolved before calling build_acquire_store")
    return ConcreteAcquireStore(config.db_path)


# Public alias so ``isinstance(store, AcquireStore)`` reads naturally at call
# sites that import the protocol name from this module.
AcquireStore = ConcreteAcquireStore

__all__ = [
    "AcquireCorruptError",
    "AcquireLockError",
    "AcquireMigrationError",
    "AcquireStore",
    "ConcreteAcquireStore",
    "ProvenanceRow",
    "build_acquire_store",
    "decode_tried_hashes",
]
