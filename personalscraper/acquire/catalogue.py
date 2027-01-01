"""THE aired catalogue: the one list of the episodes of a show, its store and its refresh (migrations 026, 062).

A provider-id-keyed record of the episodes a show has announced, with their air
dates and its production status, kept in ``acquire.db``. Every reader of the
provider writes it and everybody reads it: the follows, the engine, the media
sheets and « Incomplets » answer from the same rows.

The detection pass writes the shows that are followed or asked, each pass.
``personalscraper library-catalogue-refresh`` writes the shows of the index, under
the politeness rule (a continuing show once a week, an ended show once a month
and a thirtieth of them a run, a show whose attempt failed no sooner than a week later); a sheet opened on a
reading a month old asks it again behind itself (:func:`reread_show`), and
:func:`fill_missing_catalogue` fills, at filing, a show never fetched. All of them
write through :meth:`CatalogueStore.record_reading`, which never lets an empty or
shortened answer erase what is known. A show never fetched reads ``None`` from
:meth:`CatalogueStore.episodes` — « unknown », never « complete ».

Season 0 (specials) is stored and never counted as aired, nor listed by a follow.

Logging: ``personalscraper.logger.get_logger`` (NEVER ``structlog.get_logger``).
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Iterable, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from math import ceil
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, cast

from personalscraper._fs_utils import name_variants
from personalscraper.acquire._store_rows import _media_ref_from_json
from personalscraper.acquire.domain import follow_admits, has_aired, series_has_ended, undated_aired_by
from personalscraper.acquire.errors import AcquireCorruptError
from personalscraper.acquire.store import (
    _write_tx,
    open_acquire_db,
)
from personalscraper.api.metadata._base import EpisodeInfo, MediaDetails
from personalscraper.api.metadata.title_mode import TitleMode, title_mode
from personalscraper.core.identity import MediaRef
from personalscraper.core.sqlite import connect_read_only
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import FollowSubStore

log = get_logger("acquire.catalogue")

_MIGRATIONS_DIR = Path(__file__).parent / "migrations"

# A show is « ended » when the provider says so; anything else, and above all
# no status at all, is a show that may still announce episodes.

_CONTINUING_AFTER_S = 7 * 86400.0
#: How old an ended show's reading gets before it is read again: it may have come back.
ENDED_AFTER_S = 30 * 86400.0
#: Over how many runs of the daily refresh the ended shows are spread.
_ENDED_SHARE = 30
#: How long after a reading shorter than the stored one a second one must say the same before it is believed.
_SHORTER_READING_GRACE_S = 7 * 86_400
_PROVIDERS = ("tvdb", "tmdb")

# How long a read-only open waits on a writer, as the delete permit's read does.
_READ_TIMEOUT_S = 5.0

# What SQLite says of a file that is not a database (the writable open path matches the same).
_CORRUPT_SIGNALS = ("malformed", "file is not a database", "not a database")


#: How many days with no episode part two seasons (the operator, 2027-01-02): a show leaves the follows after them, and
#: an episode that follows them is its return.
SILENCE_DAYS = 30


@dataclass(frozen=True)
class ShowReturn:
    """A show whose episodes come back after a silence.

    Attributes:
        provider: The provider that announced it.
        provider_id: The show's id there.
        season: The season that comes back.
        airs_on: The day of its first episode.
    """

    provider: str
    provider_id: str
    season: int
    airs_on: date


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
        return has_aired(self.air_date or self.aired_by, today)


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


@dataclass(frozen=True)
class FollowedCatalogue:
    """What the catalogue says of one followed (or asked) show.

    Attributes:
        episodes: The episodes a follow lists, by season then number: aired and announced, the specials and the
            episodes with no date of a show not over left out (:func:`~personalscraper.acquire.domain.follow_admits`).
        undated_seasons: The seasons the provider lists an undated episode of, or no episode (row 706).
        status: The provider's raw production status of the show, or ``None``.
        fetched_at: Epoch seconds of the reading; ``None`` while the show was never read.
    """

    episodes: tuple[CatalogueEpisode, ...] = ()
    undated_seasons: frozenset[int] = frozenset()
    status: str | None = None
    fetched_at: float | None = None


def follow_keys(media_ref: MediaRef) -> list[tuple[str, str]]:
    """The keys a followed show may be catalogued under, its own numbering first.

    A show followed by its TVDB id is polled in TVDB's numbering, else in TMDB's (``acquire.airing``).

    Args:
        media_ref: The show's provider ids.

    Returns:
        ``(provider, id as text)`` per id it carries, TVDB before TMDB.
    """
    ids = (("tvdb", media_ref.tvdb_id), ("tmdb", media_ref.tmdb_id))
    return [(provider, str(value)) for provider, value in ids if value]


def joined_identity(ref: MediaRef, held: Sequence[tuple[str | None, MediaRef]]) -> MediaRef:
    """The ids a followed show goes by, those of the library's show sharing one of them added: ONE show, one key.

    A follow is polled under its TVDB id, else its TMDB id; the library reads a show under its canonical
    provider. Matched by a common id, never by a title. Nothing is added on a doubt: two library rows that
    disagree, an id the two sides give differently, or a library that does not number the show by TVDB (the
    follow would then leave the library's numbering instead of joining it).

    Args:
        ref: The follow's ids.
        held: The library's shows, each with its canonical provider and its ids.

    Returns:
        *ref*, widened with the library's ids, or as it was.
    """
    ids = (ref.tvdb_id, ref.tmdb_id, ref.imdb_id)
    found: list[set[object]] = [{one} if one is not None else set() for one in ids]
    matched = False
    for canonical, other in held:
        theirs = (other.tvdb_id, other.tmdb_id, other.imdb_id)
        if not any(mine is not None and mine == their for mine, their in zip(ids, theirs, strict=True)):
            continue
        if canonical != "tvdb" or other.tvdb_id is None:
            return ref
        matched = True
        for known, their in zip(found, theirs, strict=True):
            if their is not None:
                known.add(their)
    if not matched or any(len(known) > 1 for known in found):
        return ref
    tvdb, tmdb, imdb = (next(iter(known), None) for known in found)
    return replace(
        ref, tvdb_id=cast("int | None", tvdb), tmdb_id=cast("int | None", tmdb), imdb_id=cast("str | None", imdb)
    )


def learn_library_ids(follows: FollowSubStore, index_conn: sqlite3.Connection) -> int:
    """Write on each followed show the ids the library knows it by (:func:`joined_identity`); idempotent.

    Run by the application when the library may have learnt a show: at a filing and at each detection pass. A row
    is left alone when another row already holds one of the ids it would take: two follows of one show are not
    made into two follows of one key.

    Args:
        follows: The follows' store.
        index_conn: An open connection to ``library.db`` (read only).

    Returns:
        How many rows were completed.
    """
    held: list[tuple[str | None, MediaRef]] = []
    for canonical, raw in index_conn.execute(
        "SELECT canonical_provider, external_ids_json FROM media_item WHERE kind = 'show'"
    ):
        try:
            blob = json.loads(raw or "{}")
            ids = {name: (blob.get(name) or {}).get("series_id") for name in ("tvdb", "tmdb", "imdb")}
            if any(ids.values()):
                tvdb, tmdb = (int(str(ids[name])) if ids[name] else None for name in ("tvdb", "tmdb"))
                held.append((canonical, MediaRef(tvdb_id=tvdb, tmdb_id=tmdb, imdb_id=ids["imdb"] or None)))
        except (ValueError, AttributeError):
            continue  # a row whose ids cannot be read names no show
    # A removed follow is kept for its history alone: it is no second follow of the show.
    rows = [row for row in follows.list_all() if row.kind == "show" and row.id is not None and row.removed_at is None]
    learnt = 0
    for row in rows:
        ref = joined_identity(row.media_ref, held)
        if ref == row.media_ref:
            continue
        taken = any(
            other.id != row.id
            and (
                (ref.tvdb_id is not None and other.media_ref.tvdb_id == ref.tvdb_id)
                or (ref.tmdb_id is not None and other.media_ref.tmdb_id == ref.tmdb_id)
            )
            for other in rows
        )
        if taken:
            log.warning("acquire.catalogue.identity_held_twice", followed_id=row.id)
            continue
        follows.learn_ids(int(row.id or 0), ref)
        log.info("acquire.catalogue.identity_learnt", followed_id=row.id)
        learnt += 1
    return learnt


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
        self._write_tx: Callable[[sqlite3.Connection], AbstractContextManager[None]] = _write_tx

    @classmethod
    def over(cls, conn: sqlite3.Connection, db_path: Path = Path("acquire.db")) -> CatalogueStore:
        """Build a store on a connection already open and migrated (the acquire store's own).

        Its writes join a transaction the connection already holds.

        Args:
            conn: The open connection to ``acquire.db``; its owner closes it.
            db_path: Path of ``acquire.db``, named in errors only.

        Returns:
            The store.
        """
        store = cls(db_path)
        store._conn = conn
        return store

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
            self._conn = open_acquire_db(self._db_path)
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
        *,
        undated_seasons: Sequence[int] = (),
    ) -> None:
        """Replace a show's status and episodes in ONE transaction.

        Args:
            provider: ``"tvdb"`` or ``"tmdb"``.
            provider_id: The show's id at that provider.
            status: The provider's raw production status, or ``None``.
            episodes: Every announced episode; the previous rows are dropped.
            fetched_at: Unix time of this refresh.
            undated_seasons: The seasons listed with an episode of no date, or with none.

        Raises:
            sqlite3.IntegrityError: Two episodes share a (season, episode); the
                previous rows are left untouched.
        """
        conn = self._ensure_open()
        key = (provider, provider_id)
        with self._write_tx(conn):
            undated = sorted(set(undated_seasons))
            conn.execute("DELETE FROM catalogue_episode WHERE provider = ? AND provider_id = ?", key)
            conn.execute(
                "INSERT OR REPLACE INTO catalogue_show "
                "(provider, provider_id, status, fetched_at, last_attempt_at, failures, undated_seasons) "
                "VALUES (?, ?, ?, ?, ?, 0, ?)",
                (*key, status, fetched_at, fetched_at, json.dumps(undated)),
            )
            conn.executemany(
                "INSERT INTO catalogue_episode (provider, provider_id, season, episode, air_date, title) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                [
                    (*key, e.season, e.episode, e.air_date.isoformat() if e.air_date else None, e.title)
                    for e in episodes
                ],
            )

    def record_reading(
        self,
        provider: str,
        provider_id: str,
        status: str | None,
        episodes: Sequence[CatalogueEpisode],
        fetched_at: float,
        *,
        undated_seasons: Sequence[int] = (),
        specials_read: bool = True,
        today: date | None = None,
    ) -> bool:
        """Write what a provider just answered of a whole show: the one write every reader of the provider makes.

        A reading never takes away what is known: with no episode, or with fewer aired episodes than the stored
        one, the stored episodes stay as they are. A provider that truncates an answer raises nothing, and the
        engine opens asks from this list. A real correction is believed once a second reading, made at least
        :data:`_SHORTER_READING_GRACE_S` after the first, lacks none of the episodes it would erase but those
        the first one lacked; a whole answer in between cancels the first. A status the provider does not name
        never blanks a known one.

        Args:
            provider: ``"tvdb"`` or ``"tmdb"``.
            provider_id: The show's id at that provider.
            status: The provider's raw production status, or ``None``.
            episodes: Every episode it listed. The caller read the show whole.
            fetched_at: Unix time of the reading.
            undated_seasons: The seasons it lists with an episode of no date, or with none.
            specials_read: ``False`` for a reader that does not ask season 0: the stored specials stay.
            today: The day « aired » is judged against; ``fetched_at``'s when ``None``.

        Returns:
            ``True`` when the episodes were replaced, ``False`` when the stored ones were kept.
        """
        conn = self._ensure_open()
        key = (provider, provider_id)
        with self._write_tx(conn):
            row = conn.execute(
                "SELECT status, fetched_at, shorter_dropped, shorter_at FROM catalogue_show "
                "WHERE provider = ? AND provider_id = ?",
                key,
            ).fetchone()
            stored_status, stored_at, pending, pending_at = tuple(row) if row is not None else (None,) * 4
            said = status if status is not None else stored_status
            stored = self._stored(conn, key)
            listed = list(episodes)
            if not specials_read:
                listed += [one for one in stored if one.season < 1]
            if stored_at is not None and not self._believed(
                conn,
                key,
                with_aired_by(stored_status, stored),
                with_aired_by(said, listed),
                pending=(pending, pending_at),
                fetched_at=fetched_at,
                today=today or date.fromtimestamp(fetched_at),
            ):
                # The attempt is recorded, the reading's date left alone: ``due`` waits on the one, the other
                # still says how old the stored episodes are.
                conn.execute(
                    "UPDATE catalogue_show SET status = ?, last_attempt_at = ?, failures = 0 "
                    "WHERE provider = ? AND provider_id = ?",
                    (said, fetched_at, *key),
                )
                return False
            listed.sort(key=lambda one: (one.season, one.episode))
            self.replace_show(provider, provider_id, said, listed, fetched_at, undated_seasons=undated_seasons)
        return True

    @staticmethod
    def _believed(
        conn: sqlite3.Connection,
        key: tuple[str, str],
        stored: Sequence[CatalogueEpisode],
        read: Sequence[CatalogueEpisode],
        *,
        pending: tuple[str | None, float | None],
        fetched_at: float,
        today: date,
    ) -> bool:
        """Say whether a reading may replace the stored one, noting a shorter one that waits for a second.

        Only episodes aired by the reading's day are counted: an announced episode a provider withdraws or
        un-dates is a correction, and must not hold back the rest of the reading.

        Args:
            conn: The open connection, in the writing transaction.
            key: ``(provider, provider_id)``.
            stored: The stored episodes, their aired-by day said.
            read: The reading, its aired-by day said.
            pending: The aired episodes a waiting shorter reading lacked (JSON), and when it was made.
            fetched_at: Unix time of this reading.
            today: The day « aired » is judged against.

        Returns:
            ``False`` when the stored episodes must stay.
        """
        known = [one for one in stored if one.season >= 1]
        if known and not any(one.season >= 1 for one in read):
            log.warning("acquire.catalogue.empty_reading_kept", provider=key[0], provider_id=key[1])
            return False
        # A SHOW THAT RUNS AGAIN loses the undated episodes it was given while it was over: no truncation.
        undated = any(one.air_date is None and one.aired(today) for one in read if one.season >= 1)
        before = {
            (one.season, one.episode) for one in known if one.aired(today) and (undated or one.air_date is not None)
        }
        after = {(one.season, one.episode) for one in read if one.season >= 1 and one.aired(today)}
        if len(after) >= len(before):
            return True
        dropped = before - after
        waiting = {(season, episode) for season, episode in json.loads(pending[0] or "[]")}
        repeated = bool(waiting) and dropped <= waiting
        believed = repeated and fetched_at - (pending[1] or 0) >= _SHORTER_READING_GRACE_S
        if not repeated:
            conn.execute(
                "UPDATE catalogue_show SET shorter_dropped = ?, shorter_at = ? WHERE provider = ? AND provider_id = ?",
                (json.dumps(sorted(dropped)), fetched_at, *key),
            )
        log.warning(
            "acquire.catalogue.shorter_reading_taken" if believed else "acquire.catalogue.shorter_reading_kept",
            provider=key[0],
            provider_id=key[1],
            cached=len(before),
            read=len(after),
        )
        return believed

    def note_status(self, provider: str, provider_id: str, status: str | None) -> None:
        """Keep a show's production status from an answer that brings no episode list.

        Args:
            provider: ``"tvdb"`` or ``"tmdb"``.
            provider_id: The show's id at that provider.
            status: The provider's raw status; ``None`` writes nothing, never blanking a known one.
        """
        if status is None:
            return
        conn = self._ensure_open()
        with self._write_tx(conn):
            conn.execute(
                "INSERT INTO catalogue_show (provider, provider_id, status, fetched_at, last_attempt_at, failures) "
                "VALUES (?, ?, ?, NULL, 0, 0) "
                "ON CONFLICT (provider, provider_id) DO UPDATE SET status = excluded.status",
                (provider, provider_id, status),
            )

    def followed(self, followed_id: int, *, borrow: bool = False, today: date | None = None) -> FollowedCatalogue:
        """Read what the catalogue says of a followed or asked show.

        Args:
            followed_id: The follow's row.
            borrow: While the show's own numbering was never read, answer from its other id's: for a screen,
                never for the engine, which searches in the follow's numbering.
            today: The day an undated episode of a show that is over must have aired by; the machine's when
                ``None``.

        Returns:
            Its catalogue; empty for a follow that does not exist or whose show was never read.
        """
        conn = self._ensure_open()
        row = conn.execute("SELECT media_ref_json FROM followed_series WHERE id = ?", (followed_id,)).fetchone()
        if row is None:
            return FollowedCatalogue()
        keys = follow_keys(_media_ref_from_json(row[0]))
        if not keys:
            return FollowedCatalogue()
        shows = [self._show(conn, key) for key in (keys if borrow else keys[:1])]
        status = shows[0][0]
        read = next(((key, show) for key, show in zip(keys, shows, strict=False) if show[1] is not None), None)
        if read is None:
            return FollowedCatalogue(status=status)
        key, (said, fetched_at, undated) = read
        day = today or date.today()
        episodes = tuple(
            one
            for one in with_aired_by(said, self._stored(conn, key))
            if follow_admits(one.season, one.air_date, one.aired_by, day)
        )
        return FollowedCatalogue(episodes=episodes, undated_seasons=undated, status=said, fetched_at=fetched_at)

    @staticmethod
    def _show(conn: sqlite3.Connection, key: tuple[str, str]) -> tuple[str | None, float | None, frozenset[int]]:
        """Read one show's row.

        Args:
            conn: The open connection.
            key: ``(provider, provider_id)``.

        Returns:
            Its status, when it was read (``None``: never) and its undated seasons.
        """
        row = conn.execute(
            "SELECT status, fetched_at, undated_seasons FROM catalogue_show WHERE provider = ? AND provider_id = ?",
            key,
        ).fetchone()
        if row is None:
            return None, None, frozenset()
        return row[0], None if row[1] is None else float(row[1]), frozenset(json.loads(row[2]))

    @staticmethod
    def _stored(conn: sqlite3.Connection, key: tuple[str, str]) -> list[CatalogueEpisode]:
        """Read one show's stored episodes, as written.

        Args:
            conn: The open connection.
            key: ``(provider, provider_id)``.

        Returns:
            Them, by season then number.
        """
        rows = conn.execute(
            "SELECT season, episode, air_date, title FROM catalogue_episode "
            "WHERE provider = ? AND provider_id = ? ORDER BY season, episode",
            key,
        ).fetchall()
        return [CatalogueEpisode(int(r[0]), int(r[1]), air_date_of(r[2]), r[3]) for r in rows]

    def returning(self, today: date) -> list[ShowReturn]:
        """List the shows that come back: an episode announced, or aired this last month, after a month of none.

        ONLY WHAT IS NEW: an episode the library lacks has aired long ago, and is no return, whatever is missing.

        Args:
            today: The reference date.

        Returns:
            Each show once, the soonest first.
        """
        since = (today - timedelta(days=SILENCE_DAYS)).isoformat()
        rows = self._ensure_open().execute(
            "SELECT n.provider, n.provider_id, n.season, MIN(n.air_date), "
            "(SELECT MAX(b.air_date) FROM catalogue_episode b WHERE b.provider = n.provider "
            " AND b.provider_id = n.provider_id AND b.season > 0 AND b.air_date < ?) "
            "FROM catalogue_episode n WHERE n.season > 0 AND n.air_date >= ? GROUP BY n.provider, n.provider_id",
            (since, since),
        )
        back = [
            ShowReturn(provider, provider_id, season, date.fromisoformat(first))
            for provider, provider_id, season, first, before in rows
            if before and date.fromisoformat(first) - date.fromisoformat(before) >= timedelta(days=SILENCE_DAYS)
        ]
        return sorted(back, key=lambda one: (one.airs_on, one.provider, one.provider_id))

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
        with self._write_tx(conn):
            conn.execute(
                "INSERT INTO catalogue_show (provider, provider_id, status, fetched_at, last_attempt_at, failures) "
                "VALUES (?, ?, NULL, NULL, ?, 1) "
                "ON CONFLICT (provider, provider_id) DO UPDATE SET "
                "last_attempt_at = excluded.last_attempt_at, failures = failures + 1",
                (provider, provider_id, attempted_at),
            )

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
        return with_aired_by(fetched[1], CatalogueStore._stored(conn, key))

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
        doubt, not closure) and was fetched more than ``continuing_after_s`` ago. An
        ended show may come back: it is due again after :data:`ENDED_AFTER_S`, a
        thirtieth of the ended shows at most in one run. A
        show whose last attempt failed, or brought an answer that was not taken, waits ``continuing_after_s`` from that
        attempt, whatever it was.

        Args:
            now: Current unix time.
            continuing_after_s: Age after which a show is refreshed or retried.
            known: The ``(provider, provider_id)`` shows the library holds; those
                the store has never seen are due first.
            missing_only: Return only those never-seen shows: what a filing fills at once,
                leaving the stale and the failed to the daily refresh.

        Returns:
            Never-fetched known shows (in the order given), the run's share of the
            ended shows, then the other stored shows past their period, each stalest
            first, then the shows that failed, whose period has elapsed, last.
        """
        conn = self._ensure_open()
        rows = conn.execute(
            "SELECT s.provider, s.provider_id, s.status, s.fetched_at, s.last_attempt_at, s.failures, "
            "(SELECT COUNT(*) FROM catalogue_episode e "
            " WHERE e.provider = s.provider AND e.provider_id = s.provider_id) "
            "FROM catalogue_show s"
        ).fetchall()
        # A row holding a status alone was never fetched and never failed: as never seen.
        rows = [r for r in rows if r[3] is not None or r[5]]
        stored = {(r[0], r[1]) for r in rows}
        never = [k for k in dict.fromkeys(known) if k not in stored]
        if missing_only:
            return never
        stale: list[tuple[float, tuple[str, str]]] = []
        failing: list[tuple[float, tuple[str, str]]] = []
        ended: list[tuple[float, tuple[str, str]]] = []
        ended_shows = 0
        for provider, provider_id, status, fetched_at, last_attempt_at, failures, n_episodes in rows:
            key = (provider, provider_id)
            if failures:
                if now - last_attempt_at > continuing_after_s:
                    failing.append((last_attempt_at, key))
            elif last_attempt_at > fetched_at:
                # Its last answer was not taken: asked again after the period, whatever its status, and never
                # ahead of the others until then. A shorter reading is confirmed by that next one.
                if now - last_attempt_at >= continuing_after_s:
                    stale.append((last_attempt_at, key))
            elif series_has_ended(status) and n_episodes:
                ended_shows += 1
                if now - fetched_at > ENDED_AFTER_S:
                    ended.append((fetched_at, key))
            elif now - fetched_at > continuing_after_s:
                stale.append((fetched_at, key))
        # Before the running shows, so a long queue of those never starves them; bounded, so it stays short.
        share = sorted(ended)[: ceil(ended_shows / _ENDED_SHARE)]
        return never + [key for _, key in share + sorted(stale) + sorted(failing)]


def air_date_of(raw: str | None) -> date | None:
    """Parse a stored or provider ISO date; ``None`` for empty or malformed."""
    if not raw:
        return None
    try:
        # The stored shape first: ``strptime`` costs ten times as much, and every episode of every listed show comes by.
        if len(raw) == 10 and raw[4] == "-" and raw[7] == "-" and raw[5] != "W":
            return date.fromisoformat(raw)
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
            status, episodes, undated = _fetch_show(client, provider_id)
            store.record_reading(provider, provider_id, status, episodes, now, undated_seasons=undated)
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


def reread_show(store: CatalogueStore, client: TvCatalogueClient, provider: str, provider_id: str, now: float) -> None:
    """Read one show at its provider and record what it answers.

    Args:
        store: The catalogue store.
        client: The provider's client.
        provider: ``"tvdb"`` or ``"tmdb"``.
        provider_id: The show's id there.
        now: Current unix time.

    Raises:
        Exception: Whatever the provider or the store raises; nothing is then recorded.
    """
    status, episodes, undated = _fetch_show(client, provider_id)
    store.record_reading(provider, provider_id, status, episodes, now, undated_seasons=undated)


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
            status, episodes, undated = _fetch_show(client, provider_id)
            store.record_reading(provider, provider_id, status, episodes, now, undated_seasons=undated)
        except Exception as exc:  # noqa: BLE001 — fail-soft: a provider failure never fails the filing
            failed += 1
            log.warning("acquire.catalogue.fill_failed", provider=provider, provider_id=provider_id, error=str(exc))
            continue
        refreshed += 1
    return CatalogueRefreshReport(refreshed=refreshed, failed=failed, skipped=skipped, remaining=remaining)


def _fetch_show(client: TvCatalogueClient, provider_id: str) -> tuple[str | None, list[CatalogueEpisode], list[int]]:
    """Read a show's status and every episode, specials included.

    Args:
        client: The provider client.
        provider_id: The show's id at that provider.

    Returns:
        ``(status, episodes, undated seasons)``. Any provider error propagates: a show is replaced
        whole or not at all.
    """
    # The catalogue reads the show's status and seasons, never its title: a title the provider serves
    # corrupted does not stop this show's refresh (the scrape, strict, still refuses to file it).
    with title_mode(TitleMode.AS_SERVED):
        details = client.get_tv(provider_id)
    episodes: dict[tuple[int, int], CatalogueEpisode] = {}
    undated: set[int] = set()
    for season in sorted({s.season_number for s in details.seasons or []}):
        listed = client.get_episodes(provider_id, season)
        if season >= 1 and not listed:
            undated.add(season)
        for info in listed:
            one = CatalogueEpisode(season, info.episode_number, air_date_of(info.air_date), info.title or None)
            if season >= 1 and one.air_date is None:
                undated.add(season)
            kept = episodes.get((season, one.episode))
            if kept is None or (kept.air_date is None and one.air_date is not None):
                episodes[(season, one.episode)] = one
    return details.series_status, [episodes[k] for k in sorted(episodes)], sorted(undated)
