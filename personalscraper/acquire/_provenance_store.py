"""Provenance sub-store — the advisory staging registry (feature ``provenance``, F0).

Records the journey of a **follow-driven** acquisition through the pipeline
(grab → ingest → sort/rename → scrape → dispatch) so the scrape can resolve
identity DETERMINISTICALLY (#30) instead of re-inferring it from the renamed
folder. Keyed on the torrent info-hash (one hash = one staging folder, even for a
season-pack that spans many ``wanted`` rows).

ADVISORY OVERLAY — the filesystem stays the source of truth:

- **Every write is best-effort**: an error is logged and swallowed, NEVER raised
  to a pipeline step (a provenance write must never fail a grab/ingest/dispatch).
- **:meth:`_ProvenanceSubStore.upsert_grab` creates a follow's journey**, for a grab made for a
  ``wanted`` item with a known identity. A **manual/direct torrent** (added straight into the client, or grabbed
  without a follow) has no such journey: the ingest writes it a row marked ``by_hand``, which the path-keyed
  writes carry along so the filing knows whose files it takes, and which the reads of a journey
  (:meth:`by_hash`, :meth:`by_path`, :meth:`list_stuck`) leave out. Every other method is UPDATE-only.
- **Reads are fail-soft**: any error → ``None`` (the caller falls back to the #29
  inference, then free match).
"""

from __future__ import annotations

import sqlite3
import unicodedata
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from personalscraper.acquire._store_rows import _media_ref_from_json, _media_ref_to_json
from personalscraper.core.carried import CarriedAnswer
from personalscraper.core.identity import MediaRef
from personalscraper.core.path_forms import is_same_or_under
from personalscraper.logger import get_logger

log = get_logger(__name__)


def _path_key_forms(path: str) -> tuple[str, str]:
    """Return the (NFC, NFD) unicode forms of *path* for normalization-robust matching.

    ``current_path`` is persisted un-normalized — whatever ``str(Path)`` the pipeline
    produced (NFD from ``iterdir`` on macOS for a decomposable name, NFC elsewhere) —
    while a cross-store caller may hold the OTHER form (a decision's ``staging_path`` is
    NFC-normalized by ``DecisionWriter``; a scrape's ``media_path`` is raw NFD). Matching
    a path-keyed write against BOTH forms makes it hit regardless of the stored
    normalization. For an ASCII path the two forms are identical, so this never changes
    the behaviour of the (ASCII) paths that shipped in F0.
    """
    return unicodedata.normalize("NFC", path), unicodedata.normalize("NFD", path)


#: Statuses that close a journey. A terminal row is an AUDIT RECORD: no later staging move,
#: scrape or dispatch of the same folder may rewrite it (a subsequent run legitimately
#: recreates the very same show folder for a NEW episode).
_TERMINAL_STATUSES = ("dispatched", "reconciled")

#: The SAME fact, spelled for readers outside this module: these journeys reached the
#: library. Three consumers now answer a question with it and they MUST agree — this
#: module's write guard, the stalled-grab detector (a landed grab is not a stall) and the
#: reconciliation sweep (a landed season pack has given everything it will give). Held
#: once because a private copy in each is a drift waiting to happen: the day one of them
#: gained a status the others would keep deciding on the old vocabulary, silently.
LANDED_JOURNEY_STATUSES = frozenset(_TERMINAL_STATUSES)


def _path_parts(path: str) -> tuple[str, ...]:
    """Split *path* into NFC-normalized components for containment tests.

    Comparing whole strings would make ``American Dad 2`` look like a child of
    ``American Dad``; comparing components cannot. Normalising to NFC makes the test
    immune to the macOS NFD/NFC split that already forced ``_path_key_forms`` to exist.
    """
    return PurePosixPath(unicodedata.normalize("NFC", path)).parts


def _is_within(candidate: str, root: str) -> bool:
    """Return True when *candidate* IS *root* or lives underneath it.

    The relation the pipeline actually has between a dispatched folder and the items it
    holds: ``sort`` nests a TV release under its show folder
    (``002-TVSHOWS/{show}/{release}``), and the dispatch works on the SHOW folder. An
    equality test — what the spine used until 0.80.0 — sees no relation at all there,
    which is precisely how 47 episode journeys were lost.
    """
    root_parts = _path_parts(root)
    return _path_parts(candidate)[: len(root_parts)] == root_parts


#: Default idle horizon before an in-flight item is considered stuck (2 h): long enough that a
#: normally-cadenced pipeline would have advanced it.
STUCK_IDLE_SECONDS = 7200


@dataclass(frozen=True)
class ProvenanceRow:
    """One acquisition's provenance record (a row of ``staging_provenance``)."""

    info_hash: str
    followed_id: int | None
    media_ref: MediaRef | None
    kind: str | None
    ingest_path: str | None
    current_path: str | None
    scraped_ref: MediaRef | None
    dispatch_path: str | None
    grabbed_at: int | None
    ingested_at: int | None
    scraped_at: int | None
    dispatched_at: int | None
    status: str | None
    # Resolution-state projection (F2, decisions-spine) — an ADVISORY mirror of the
    # scrape-arbiter decision lifecycle. ``resolution_state`` is None when no decision
    # was ever raised (a confident scrape). ``decision_id`` back-links (cross-DB, no FK)
    # to ``scrape_decision.id`` so the UI can deep-link to the resolution deck.
    resolution_state: str | None = None
    decision_id: int | None = None
    resolution_trigger: str | None = None
    resolution_at: int | None = None
    # Pipeline-run linkage (F3, run-linkage) — the run that advanced this acquisition at
    # each stage (hex ``pipeline_run.run_uid``, cross-DB back-link, no FK). Each is None
    # until that stage runs under a resolvable run (a grab via qBittorrent-direct or a
    # stage with no run stays NULL).
    grab_run_uid: str | None = None
    ingest_run_uid: str | None = None
    scrape_run_uid: str | None = None
    # Grab-time release title (021) — the journey's name before any path exists.
    release_name: str | None = None
    dispatch_run_uid: str | None = None
    # Rebuild marker (§14.3). Non-None when this journey was RECONSTRUCTED from the
    # surviving databases rather than written by the pipeline as it happened. On such a
    # row a NULL stage timestamp means « unknown », NOT « stage never reached »: a
    # dispatched media went through ingest/sort/scrape by definition (§14.2), the
    # reconstruction simply cannot date those steps. Every journey the pipeline wrote
    # itself carries None here.
    reconstructed_at: int | None = None

    @property
    def folder_ref(self) -> MediaRef | None:
        """Which medium the row's folder holds: THE answer, for whoever scrapes the folder again.

        Returns:
            What a person said it is, else what its torrent was grabbed for; ``None`` when neither is known.
        """
        return self.scraped_ref or self.media_ref

    # Identité AFFICHABLE du parcours (017). ``media_ref`` ne porte que l'œuvre (l'id de
    # série) : sans saison/épisode, quatre acquisitions de la même série sont quatre
    # cartes identiques à l'écran — ce que l'opérateur lit comme des doublons. NULL pour
    # un film, et pour un parcours dont l'épisode n'a jamais été connu.
    season: int | None = None
    episode: int | None = None
    #: Étapes dont l'instant a été CALCULÉ et non observé (« ingested,scraped »), ou None
    #: quand tout ce que la ligne porte a été mesuré. C'est ce qui permet d'afficher une
    #: date approchée en le DISANT, plutôt que de faire passer une interpolation pour une
    #: mesure — la seule chose qui distingue une estimation d'un mensonge.
    estimated_stages: str | None = None


def _row_to_provenance(row: sqlite3.Row) -> ProvenanceRow:
    """Decode a ``staging_provenance`` row into a :class:`ProvenanceRow` VO."""
    media_json = row["media_ref_json"]
    scraped_json = row["scraped_ref_json"]
    keys = row.keys()
    return ProvenanceRow(
        info_hash=row["info_hash"],
        followed_id=row["followed_id"],
        media_ref=_media_ref_from_json(media_json) if media_json else None,
        kind=row["kind"],
        ingest_path=row["ingest_path"],
        current_path=row["current_path"],
        scraped_ref=_media_ref_from_json(scraped_json) if scraped_json else None,
        dispatch_path=row["dispatch_path"],
        grabbed_at=row["grabbed_at"],
        ingested_at=row["ingested_at"],
        scraped_at=row["scraped_at"],
        dispatched_at=row["dispatched_at"],
        status=row["status"],
        # F2 columns — tolerate a pre-011 row shape (defensive: a SELECT * against an
        # un-migrated table would omit these; default to None rather than KeyError).
        resolution_state=row["resolution_state"] if "resolution_state" in keys else None,
        decision_id=row["decision_id"] if "decision_id" in keys else None,
        resolution_trigger=row["resolution_trigger"] if "resolution_trigger" in keys else None,
        resolution_at=row["resolution_at"] if "resolution_at" in keys else None,
        # F3 run linkage — tolerate a pre-012 row shape (defensive against a SELECT *
        # against an un-migrated table).
        grab_run_uid=row["grab_run_uid"] if "grab_run_uid" in keys else None,
        ingest_run_uid=row["ingest_run_uid"] if "ingest_run_uid" in keys else None,
        scrape_run_uid=row["scrape_run_uid"] if "scrape_run_uid" in keys else None,
        dispatch_run_uid=row["dispatch_run_uid"] if "dispatch_run_uid" in keys else None,
        # Rebuild marker (016) — tolerate a pre-016 row shape, like the F2/F3 columns.
        reconstructed_at=row["reconstructed_at"] if "reconstructed_at" in keys else None,
        # Identité affichable (017) — tolère une forme de ligne antérieure.
        season=row["season"] if "season" in keys else None,
        episode=row["episode"] if "episode" in keys else None,
        estimated_stages=row["estimated_stages"] if "estimated_stages" in keys else None,
        # Grab-time release title (021) — tolerate a pre-021 row shape.
        release_name=row["release_name"] if "release_name" in keys else None,
    )


class _ProvenanceSubStore:
    """Advisory writer + reader for ``staging_provenance`` (all writes best-effort)."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        write_tx: Callable[[sqlite3.Connection], AbstractContextManager[None]],
    ) -> None:
        """Initialise with the shared connection and the write-transaction factory.

        Args:
            conn: The shared ``acquire.db`` connection.
            write_tx: The ``_write_tx`` context-manager factory (BEGIN IMMEDIATE).
        """
        self._conn = conn
        self._write_tx = write_tx

    # -- writes (best-effort: an error NEVER escapes to the pipeline step) -------

    def _safe_write(self, sql: str, params: tuple[object, ...]) -> None:
        """Run one write in its own transaction, swallowing any error (advisory).

        Swallowed, but **not silent**. This is where cause A hid for four days: a
        ``kind='season'`` refused by the table's CHECK was reported at ``warning`` — the
        level the pipeline uses for expected, benign degradations — and drowned among
        them, so every season acquisition vanished from the spine unnoticed. A write the
        database REFUSES is a defect, so it is logged at ``error`` with the failing
        statement's target table and the constraint that refused it. The write itself
        stays advisory: no exception ever reaches the grab/ingest/scrape/dispatch step.
        """
        try:
            with self._write_tx(self._conn):
                self._conn.execute(sql, params)
        except Exception as exc:  # advisory: a provenance write never fails a step
            log.error(  # the traceback is carried by exc_info, not by log.exception's level
                "acquire.provenance.write_failed",
                error=str(exc),
                error_type=type(exc).__name__,
                operation=sql.split(maxsplit=1)[0].upper(),
                exc_info=True,
            )

    def upsert_grab(
        self,
        info_hash: str,
        *,
        followed_id: int | None,
        media_ref: MediaRef | None,
        kind: str | None,
        grabbed_at: int,
        run_uid: str | None = None,
        season: int | None = None,
        episode: int | None = None,
        release_name: str | None = None,
    ) -> None:
        """Create/refresh the row for a FOLLOW-DRIVEN grab (the identity seed).

        Called exclusively when a grab carries a wanted-derived identity: the row is a follow's journey,
        even over one the ingest wrote for the same torrent added by hand. ``run_uid`` (F3) is the grab command's own
        ``pipeline_run.run_uid`` (hex) — None when grab runs with no run row.
        ``release_name`` (021) is the chosen candidate's title — the journey's
        displayable name during the grab→ingest window, when no path exists yet.
        """
        self._safe_write(
            """
            INSERT INTO staging_provenance
              (info_hash, followed_id, media_ref_json, kind, grabbed_at, status, grab_run_uid,
               season, episode, release_name)
            VALUES (?, ?, ?, ?, ?, 'grabbed', ?, ?, ?, ?)
            ON CONFLICT(info_hash) DO UPDATE SET
              followed_id    = excluded.followed_id,
              media_ref_json = excluded.media_ref_json,
              kind           = excluded.kind,
              grabbed_at     = excluded.grabbed_at,
              status         = 'grabbed',
              grab_run_uid   = excluded.grab_run_uid,
              season         = excluded.season,
              episode        = excluded.episode,
              release_name   = excluded.release_name,
              by_hand        = 0
            """,
            (
                info_hash.lower(),
                followed_id,
                _media_ref_to_json(media_ref) if media_ref is not None else None,
                kind,
                grabbed_at,
                run_uid,
                season,
                episode,
                release_name,
            ),
        )

    def carry(self, row: ProvenanceRow) -> CarriedAnswer:
        """Write a journey with its own dates, never over one (a carried write).

        Unlike the other writes this one is NOT best-effort: the reprise must know what it wrote, so
        an error is raised. Only the facts of a journey still on its way are written: its identity,
        its follow, its paths and the dates of the stages it reached.

        Args:
            row: The journey; its hash is stored in lower case.

        Returns:
            ``carried``; ``already there`` when the hash holds the same facts; ``differs`` when it
            holds others, which are left.
        """
        facts: dict[str, object] = {
            "followed_id": row.followed_id,
            "media_ref_json": None if row.media_ref is None else _media_ref_to_json(row.media_ref),
            "kind": row.kind,
            "ingest_path": row.ingest_path,
            "current_path": row.current_path,
            "scraped_ref_json": None if row.scraped_ref is None else _media_ref_to_json(row.scraped_ref),
            "grabbed_at": row.grabbed_at,
            "ingested_at": row.ingested_at,
            "scraped_at": row.scraped_at,
            "status": row.status,
            "release_name": row.release_name,
            "reconstructed_at": row.reconstructed_at,
            "season": row.season,
            "episode": row.episode,
            "estimated_stages": row.estimated_stages,
        }
        columns = ", ".join(facts)
        info_hash = row.info_hash.lower()
        with self._write_tx(self._conn):
            held = self._conn.execute(
                f"SELECT {columns} FROM staging_provenance WHERE info_hash = ?",  # noqa: S608 — fixed names
                (info_hash,),
            ).fetchone()
            if held is not None:
                same = tuple(held) == tuple(facts.values())
                return CarriedAnswer.ALREADY_THERE if same else CarriedAnswer.DIFFERS
            marks = ", ".join("?" for _ in facts)
            self._conn.execute(
                f"INSERT INTO staging_provenance (info_hash, {columns}) VALUES (?, {marks})",  # noqa: S608
                (info_hash, *facts.values()),
            )
        return CarriedAnswer.CARRIED

    def set_ingest(self, info_hash: str, *, ingest_path: str, ingested_at: int, run_uid: str | None = None) -> None:
        """Record the staging folder at ingest, a torrent no follow grabbed included.

        Without a row for that one, its filing named no torrent and its seeding obligation held no library folder.

        ``run_uid`` (F3) is the ingesting run's ``pipeline_run.run_uid`` (hex), or None.
        """
        self._safe_write(
            "INSERT INTO staging_provenance"
            " (info_hash, ingest_path, current_path, ingested_at, status, ingest_run_uid, by_hand)"
            " VALUES (?, ?, ?, ?, 'ingested', ?, 1) ON CONFLICT(info_hash) DO UPDATE SET"
            " ingest_path = excluded.ingest_path, current_path = excluded.current_path,"
            " ingested_at = excluded.ingested_at, status = 'ingested', ingest_run_uid = excluded.ingest_run_uid",
            (info_hash.lower(), ingest_path, ingest_path, ingested_at, run_uid),
        )

    # -- path-keyed writes (pipeline steps work on folders, not hashes) ---------

    def hashes_under(self, folder: str) -> list[str]:
        """Resolve a staging folder → the ``info_hash`` of every OPEN row it holds.

        The one place a path is turned into the spine's stable key. A row qualifies when
        its ``current_path`` **is** *folder* or lives **underneath** it, and its journey is
        not already terminal. Fail-soft: an empty list on any error (the caller then writes
        nothing, exactly as an unmatched UPDATE did before).

        Containment — not equality — is the relation the pipeline actually has: ``sort``
        nests a TV release under its show folder and the later stages act on the SHOW
        folder. It also means a stage that FORGOT to re-point a row still gets that row's
        journey closed, instead of leaving it to be pruned as an orphan.

        Args:
            folder: The staging folder a pipeline stage is acting on.

        Returns:
            The lowercase info-hashes to write, ordered by hash for a stable write order.
        """
        try:
            self._conn.row_factory = sqlite3.Row
            rows = self._conn.execute(
                "SELECT info_hash, current_path FROM staging_provenance "
                "WHERE current_path IS NOT NULL AND (status IS NULL OR status NOT IN (?, ?))",
                _TERMINAL_STATUSES,
            ).fetchall()
        except Exception as exc:  # noqa: BLE001 — fail-soft: a read error resolves to no hashes
            log.warning("acquire.provenance.resolve_failed", error=str(exc))
            return []
        return sorted(r["info_hash"] for r in rows if _is_within(r["current_path"], folder))

    def kinds_under(self, folder: str) -> frozenset[str]:
        """Return the grab ``kind`` of every OPEN row at or under *folder*.

        The sort's read: a follow-driven grab already knows whether it fetched a movie or
        an episode/season, so the sort files the item by that kind rather than by the
        name heuristics, which mistook « The Holy Boy » (2025) for a season pack.
        Containment and openness exactly as :meth:`hashes_under`. Fail-soft: an empty set
        on any error (the sort then types the item by its name, as before).

        Args:
            folder: The staging item (file or folder) the sort is about to file.

        Returns:
            The distinct non-NULL kinds (``movie`` / ``episode`` / ``season``); empty
            when the item is untracked.
        """
        try:
            self._conn.row_factory = sqlite3.Row
            rows = self._conn.execute(
                "SELECT kind, current_path FROM staging_provenance "
                "WHERE current_path IS NOT NULL AND kind IS NOT NULL "
                "AND (status IS NULL OR status NOT IN (?, ?))",
                _TERMINAL_STATUSES,
            ).fetchall()
        except Exception as exc:  # noqa: BLE001 — fail-soft: a read error yields no kind
            log.warning("acquire.provenance.kinds_failed", error=str(exc))
            return frozenset()
        return frozenset(r["kind"] for r in rows if _is_within(r["current_path"], folder))

    def refs_under(self, folder: str) -> frozenset[MediaRef]:
        """Return the works the OPEN rows at or under *folder* are known to be (:attr:`ProvenanceRow.folder_ref`).

        Containment and openness exactly as :meth:`hashes_under`. Fail-soft: an empty set on any error.

        Args:
            folder: A staged item, or the staged folder of a medium.

        Returns:
            Their distinct ids; empty when none is known.
        """
        try:
            self._conn.row_factory = sqlite3.Row
            rows = self._conn.execute(
                "SELECT * FROM staging_provenance WHERE current_path IS NOT NULL "
                "AND (status IS NULL OR status NOT IN (?, ?))",
                _TERMINAL_STATUSES,
            ).fetchall()
            held = [_row_to_provenance(row) for row in rows if _is_within(row["current_path"], folder)]
        except Exception as exc:  # noqa: BLE001 — fail-soft: a read error yields no id
            log.warning("acquire.provenance.refs_failed", error=str(exc))
            return frozenset()
        return frozenset(ref for one in held if (ref := one.folder_ref) is not None)

    def _write_by_hashes(self, set_clause: str, params: tuple[object, ...], hashes: list[str]) -> None:
        """Run one hash-keyed UPDATE over *hashes* (a no-op on an empty list).

        Args:
            set_clause: The ``SET`` body (without the keyword), with ``?`` placeholders.
            params: Bind values for *set_clause*, in order.
            hashes: The target info-hashes — the STABLE key every spine write uses.
        """
        if not hashes:
            return
        placeholders = ", ".join("?" * len(hashes))
        self._safe_write(
            f"UPDATE staging_provenance SET {set_clause} WHERE info_hash IN ({placeholders})",  # noqa: S608
            (*params, *hashes),
        )

    def release_filed_at(self, path: Path) -> str | None:
        """The name of the release last filed at *path* or below it.

        Args:
            path: A library folder.

        Returns:
            Its grab-time name; ``None`` when nothing recorded was filed there, or when the last filing is of a
            torrent no grab named (an older filing's name says nothing of the copy in place).
        """
        try:
            rows = self._conn.execute(
                "SELECT release_name, dispatch_path FROM staging_provenance "
                "WHERE dispatch_path IS NOT NULL ORDER BY dispatched_at DESC"
            ).fetchall()
        except Exception as exc:  # noqa: BLE001 — fail-soft: a read error names no release
            log.warning("acquire.provenance.release_unread", error=str(exc))
            return None
        return next((name or None for name, filed in rows if is_same_or_under(filed, path)), None)

    def move_path(self, old_path: str, new_path: str) -> None:
        """Re-point the tracked SUBTREE at *old_path* onto *new_path* (sort/rename).

        A directory move, not a string swap: every open row whose ``current_path`` is
        *old_path* **or lives under it** now lives at *new_path*. The collapse of a nested
        row onto the new root is not an approximation — by the time the scrape reports the
        rename it has already flattened the release folders into ``Saison NN/`` and deleted
        them, so the renamed media folder IS the item's live location. Writing anything
        else would be inventing a path that no longer exists.

        Resolves by path, writes by ``info_hash``. UPDATE-only — a no-op when the moved
        folder holds no tracked item.
        """
        self._write_by_hashes("current_path = ?", (new_path,), self.hashes_under(old_path))
        self._write_parts("staged_path = ?", (new_path,), self._parts_under(old_path))

    def record_part(self, old_path: str, new_path: str) -> None:
        """Record that *new_path* took a part of the staged folder at *old_path*, which still holds the rest.

        The rows stay on the folder that is left. Which files of which torrent went is not known, so every torrent
        of the folder may have some in the other: its filing is held for all of them.

        Args:
            old_path: The folder, still there.
            new_path: The staged folder that took the rest.
        """
        hashes = {*self.hashes_under(old_path), *(info_hash for _row, info_hash in self._parts_under(old_path))}
        for info_hash in sorted(hashes):
            self._safe_write(
                "INSERT INTO loose_filing (info_hash, staged_path) SELECT ?, ? WHERE NOT EXISTS"
                " (SELECT 1 FROM loose_filing WHERE info_hash = ? AND staged_path = ?)",
                (info_hash, new_path, info_hash, new_path),
            )

    def file_loosely(self, info_hashes: list[str], dispatch_path: str) -> None:
        """Record that a filing may hold files of these torrents, without it being known.

        Args:
            info_hashes: The torrents, in lower case.
            dispatch_path: The library folder.
        """
        for info_hash in info_hashes:
            self._safe_write(
                "INSERT INTO loose_filing (info_hash, dispatch_path) SELECT ?, ? WHERE NOT EXISTS"
                " (SELECT 1 FROM loose_filing WHERE info_hash = ? AND dispatch_path = ?)",
                (info_hash, dispatch_path, info_hash, dispatch_path),
            )

    def loose_folders(self, info_hash: str) -> set[str]:
        """Read the library folders held for a torrent without it being known to be in them.

        Args:
            info_hash: The torrent, in lower case.

        Returns:
            Them.

        Raises:
            sqlite3.Error: The store cannot be read.
        """
        rows = self._conn.execute(
            "SELECT dispatch_path FROM loose_filing WHERE info_hash = ? AND dispatch_path IS NOT NULL", (info_hash,)
        ).fetchall()
        return {row[0] for row in rows}

    def _parts_under(self, folder: str) -> list[tuple[int, str]]:
        """Read the staged parts at or under a folder; empty on any error, logged.

        Args:
            folder: The staged folder.

        Returns:
            Each part's row and its torrent.
        """
        try:
            rows = self._conn.execute(
                "SELECT rowid, info_hash, staged_path FROM loose_filing WHERE staged_path IS NOT NULL"
            ).fetchall()
        except Exception as exc:  # noqa: BLE001 — fail-soft, as hashes_under
            log.warning("acquire.provenance.parts_unread", error=str(exc))
            return []
        return [(row[0], row[1]) for row in rows if _is_within(row[2], folder)]

    def _write_parts(self, set_clause: str, params: tuple[object, ...], parts: list[tuple[int, str]]) -> None:
        """Write staged parts by their row.

        Args:
            set_clause: The ``SET`` body, with ``?`` placeholders.
            params: Its values, in order.
            parts: The parts (:meth:`_parts_under`).
        """
        for row, _info_hash in parts:
            self._safe_write(f"UPDATE loose_filing SET {set_clause} WHERE rowid = ?", (*params, row))  # noqa: S608

    def close_path(self, path: str) -> None:
        """Take the tracked SUBTREE at a removed folder out of every folder.

        Every open row whose ``current_path`` is *path* or lives under it keeps its journey (its
        stages, dates and status) with no ``current_path``: no later folder of that name is taken
        for it. The status stays: the closed statuses both say « reached the library », which a
        removed item did not. :meth:`prune_stale` leaves such a row in place.

        Resolves by path, writes by ``info_hash``. UPDATE-only — a no-op when the folder holds no
        tracked item.

        Args:
            path: Where the removed folder was.
        """
        self._write_by_hashes("current_path = NULL", (), self.hashes_under(path))
        for row, _info_hash in self._parts_under(path):
            self._safe_write("DELETE FROM loose_filing WHERE rowid = ?", (row,))

    def close_release(self, info_hash: str) -> None:
        """Take one release out of the folder it shares with others, its files gone from there.

        Its row keeps its journey, as :meth:`close_path` leaves one: the others of the folder are not touched.

        Args:
            info_hash: The release's torrent.
        """
        self._write_by_hashes("current_path = NULL", (), [info_hash])

    def move_release(self, info_hash: str, new_path: str) -> None:
        """Point one release at the folder its files went to, the others of the folder it shared left alone.

        Args:
            info_hash: The release's torrent.
            new_path: Where its files are now.
        """
        self._write_by_hashes("current_path = ?", (new_path,), [info_hash])

    def record_dispatch_by_path(
        self,
        staging_path: str,
        *,
        dispatch_path: str,
        dispatched_at: int,
        run_uid: str | None = None,
        hashes: list[str] | None = None,
    ) -> None:
        """Record the dispatch of everything the folder at *staging_path* holds.

        Dispatching ``002-TVSHOWS/American Dad! (2005)`` dispatches every season pack merged
        into it, so every open row that folder contains is closed — each by its own
        ``info_hash``, the key that does not move. ``run_uid`` (F3) is the dispatching run's
        ``pipeline_run.run_uid`` (hex), or None. ``hashes`` names the rows the filing took, when it left
        others in the staging; None for all. No-op when the folder holds nothing tracked.
        """
        self._write_by_hashes(
            "dispatch_path = ?, dispatched_at = ?, status = 'dispatched', dispatch_run_uid = ?",
            (dispatch_path, dispatched_at, run_uid),
            self.hashes_under(staging_path) if hashes is None else hashes,
        )
        self._write_parts("staged_path = NULL, dispatch_path = ?", (dispatch_path,), self._parts_under(staging_path))

    def set_scrape_run(self, staging_path: str, *, run_uid: str | None, scraped_at: int) -> None:
        """Record the scrape STAGE for the folder at *staging_path* (F3, UPDATE-only).

        Advances every open row that folder holds to ``status='scraped'`` + ``scraped_at``
        (so the journey stepper lights up the « Scrapé » stage), stamps ``scrape_run_uid``
        (None outside a run), **and re-points ``current_path`` onto the scraped folder**.

        That last part is what keeps the registry truthful when NO rename happened — a
        release sorted under an ALREADY-canonical show folder is flattened into
        ``Saison NN/`` without any ``move_path`` call, so without this the row would keep
        pointing at a directory the scrape just deleted and ``prune_stale`` would erase the
        journey before the dispatch could close it.

        Called once per CONFIDENTLY-scraped item; an ambiguous item awaiting resolution is
        NOT marked scraped. No-op when untracked. Advisory: never raises.
        """
        self._write_by_hashes(
            "current_path = ?, scraped_at = ?, status = 'scraped', scrape_run_uid = ?",
            (staging_path, scraped_at, run_uid),
            self.hashes_under(staging_path),
        )

    def set_scraped_ref(self, staging_path: str, ref: MediaRef) -> None:
        """Record which medium the folder at *staging_path* holds, when a person said so.

        Beside ``media_ref``, never over it: that one names what the torrents were grabbed for.

        Args:
            staging_path: The staged folder.
            ref: The medium's ids.
        """
        self._write_by_hashes("scraped_ref_json = ?", (_media_ref_to_json(ref),), self.hashes_under(staging_path))

    def set_resolution(
        self,
        staging_path: str,
        *,
        state: str,
        resolved_at: int,
        decision_id: int | None = None,
        trigger: str | None = None,
    ) -> None:
        """Project the decision lifecycle onto the tracked folder (F2, advisory).

        Keyed on ``current_path`` (the live staging folder) so the decisions flow —
        which knows the folder, not the info-hash — mirrors its verdict onto the spine
        without a hash lookup. UPDATE-only: a **no-op when the folder is untracked** (a
        manual/direct item has no spine row → its decision lives only in ``scrape_decision``,
        ACC-06 preserved). Best-effort: an error is logged and swallowed, never raised to
        the enqueue/resolve/dismiss caller.

        Args:
            staging_path: The live staging folder (matches ``current_path``).
            state: ``'awaiting'`` | ``'resolved'`` | ``'dismissed'``.
            resolved_at: Epoch of this resolution-state transition.
            decision_id: The ``scrape_decision.id`` back-link (deep-link target), or None.
            trigger: The decision trigger (``below_threshold``/``mid_band``/``ambiguous``).
        """
        nfc, nfd = _path_key_forms(staging_path)
        self._safe_write(
            "UPDATE staging_provenance SET resolution_state = ?, decision_id = ?, "
            "resolution_trigger = ?, resolution_at = ? WHERE current_path IN (?, ?)",
            (state, decision_id, trigger, resolved_at, nfc, nfd),
        )

    # -- reads (fail-soft: None on any error) -----------------------------------

    def by_hash(self, info_hash: str) -> ProvenanceRow | None:
        """Return the journey a follow opened for *info_hash*, or ``None`` (fail-soft)."""
        return self._read_one("WHERE by_hand = 0 AND info_hash = ?", (info_hash.lower(),))

    def knows(self, info_hash: str) -> bool:
        """Whether a torrent's journey is recorded, that of one added by hand included.

        Args:
            info_hash: The torrent.

        Returns:
            Whether it is; a folder that may hold its files (``loose_filing``) is no journey: others may too.

        Raises:
            sqlite3.Error: The store cannot be read: that is not « nothing recorded ».
        """
        found = self._conn.execute(
            "SELECT 1 FROM staging_provenance WHERE lower(info_hash) = ? LIMIT 1", (info_hash.lower(),)
        ).fetchone()
        return found is not None

    def ingest_path_of(self, info_hash: str) -> str | None:
        """Return where a torrent was ingested, a torrent added by hand included.

        Args:
            info_hash: The torrent.

        Returns:
            The folder the ingest gave it; ``None`` when it is not known (fail-soft).
        """
        row = self._read_one("WHERE info_hash = ?", (info_hash.lower(),))
        return None if row is None else row.ingest_path

    def by_path(self, path: str) -> ProvenanceRow | None:
        """Return the row whose ``current_path`` equals *path*, or ``None``.

        The #30 scrape consumer's join: a staging folder → its provenance seed.
        Matches both unicode forms so a caller holding the NFC path still finds a
        row stored under its NFD form (and vice-versa).
        """
        nfc, nfd = _path_key_forms(path)
        return self._read_one("WHERE by_hand = 0 AND current_path IN (?, ?)", (nfc, nfd))

    def path_ref_index(self) -> dict[str, MediaRef]:
        """Snapshot ``{current_path: folder_ref}`` for every tracked, identified row (:attr:`ProvenanceRow.folder_ref`).

        The scrape consumer (#30) reads this ONCE at scrape-step start (mirroring
        the #29 grabbed-snapshot) and resolves each folder in-memory. Fail-soft:
        an empty dict on any error (the caller then falls back to #29 → free match).
        """
        out: dict[str, MediaRef] = {}
        try:
            self._conn.row_factory = sqlite3.Row
            for raw in self._conn.execute("SELECT * FROM staging_provenance WHERE current_path IS NOT NULL"):
                row = _row_to_provenance(raw)
                if row.current_path is not None and row.folder_ref is not None:
                    out[row.current_path] = row.folder_ref
        except Exception as exc:  # noqa: BLE001 — fail-soft: a read error yields the empty snapshot
            log.warning("acquire.provenance.index_failed", error=str(exc))
        return out

    def _read_one(self, where: str, params: tuple[object, ...]) -> ProvenanceRow | None:
        """Fetch one row for *where*/*params*, fail-soft (``None`` on any error)."""
        try:
            self._conn.row_factory = sqlite3.Row
            row = self._conn.execute(
                f"SELECT * FROM staging_provenance {where}",
                params,  # fixed literals
            ).fetchone()
            return _row_to_provenance(row) if row is not None else None
        except Exception as exc:  # noqa: BLE001 — fail-soft: a read error is a miss, never a crash
            log.warning("acquire.provenance.read_failed", error=str(exc))
            return None

    def list_stuck(self, older_than: int, exists_fn: Callable[[str], bool], limit: int = 500) -> list[ProvenanceRow]:
        """Return in-flight items stuck past *older_than* whose folder still exists (F4, fail-soft).

        The substrate for targeted re-actions: an in-flight row (grabbed/ingested/scraped)
        whose latest stage is older than *older_than* and whose ``current_path`` still exists
        on disk (checked via *exists_fn*, FS = truth). Oldest first. Empty list on any error.
        """
        try:
            self._conn.row_factory = sqlite3.Row
            rows = self._conn.execute(
                "SELECT * FROM staging_provenance "
                "WHERE by_hand = 0 AND status IN ('grabbed', 'ingested', 'scraped') AND current_path IS NOT NULL "
                "AND COALESCE(scraped_at, ingested_at, grabbed_at) < ? "
                "ORDER BY COALESCE(scraped_at, ingested_at, grabbed_at) ASC LIMIT ?",
                (older_than, limit),
            ).fetchall()
            out = [_row_to_provenance(r) for r in rows]
            return [r for r in out if r.current_path is not None and exists_fn(r.current_path)]
        except Exception as exc:  # noqa: BLE001 — fail-soft: a read error yields the empty list
            log.warning("acquire.provenance.list_stuck_failed", error=str(exc))
            return []

    def prune_gone(self, held: frozenset[str], exists_fn: Callable[[str], bool], *, carried: frozenset[str]) -> int:
        """Delete the in-flight rows of torrents the client no longer holds: nothing would ever close them.

        A dead download switched for another release, or a torrent removed after its journey stopped, leaves a
        row « grabbed » or « scraped » for ever. It is kept while anything still carries it: the client, a request,
        a live journey, an open seeding obligation, or a folder that is there. Best-effort (0 on error).

        Args:
            held: The lower-case hashes of EVERY torrent of the client, read whole.
            exists_fn: Predicate ``path -> bool``.
            carried: The lower-case hashes the live journeys carry.

        Returns:
            The count of rows deleted (0 on any error).
        """
        # A client holding nothing may be one still loading: no absence is read from it.
        if not held:
            return 0
        try:
            self._conn.row_factory = sqlite3.Row
            rows = self._conn.execute(
                "SELECT info_hash, current_path FROM staging_provenance "
                "WHERE by_hand = 0 AND status IN ('grabbed', 'ingested', 'scraped') AND lower(info_hash) NOT IN"
                " (SELECT lower(grabbed_hash) FROM wanted WHERE grabbed_hash IS NOT NULL) AND lower(info_hash) NOT IN"
                " (SELECT lower(info_hash) FROM seed_obligation WHERE released_at IS NULL)"
            ).fetchall()
            gone = [
                r["info_hash"]
                for r in rows
                if r["info_hash"].lower() not in held | carried
                and (r["current_path"] is None or not exists_fn(r["current_path"]))
            ]
            for info_hash in gone:
                self._safe_write("DELETE FROM staging_provenance WHERE info_hash = ?", (info_hash,))
            return len(gone)
        except Exception as exc:  # noqa: BLE001 — advisory prune never crashes a caller
            log.warning("acquire.provenance.prune_failed", error=str(exc))
            return 0

    def prune_stale(self, exists_fn: Callable[[str], bool], *, carried: frozenset[str] = frozenset()) -> int:
        """Prune ORPHANED in-flight rows whose ``current_path`` no longer exists.

        FS = truth: a mid-pipeline row whose staging folder vanished (a failed /
        abandoned item) is dropped — the FS is NEVER mutated to match the DB, only
        the DB is pruned. ``dispatched`` rows are KEPT: their ``current_path`` is
        legitimately gone (the media moved to disk), and the completed journey is
        an audit record the provenance view (F1) reads. Best-effort (0 on error).

        A folder gone from its recorded path may only have been renamed. The row of a torrent that still has an open
        seeding obligation is KEPT: it is what ties the obligation to its medium, and the deletion permit reads it.
        So is that of a torrent a live journey carries.

        Args:
            exists_fn: Predicate ``path -> bool`` (typically ``os.path.exists``).
            carried: The lower-case info hashes the live journeys carry.

        Returns:
            The count of rows pruned (0 on any error).
        """
        try:
            self._conn.row_factory = sqlite3.Row
            rows = self._conn.execute(
                "SELECT info_hash, current_path FROM staging_provenance "
                "WHERE current_path IS NOT NULL AND status != 'dispatched' AND lower(info_hash) NOT IN"
                " (SELECT lower(info_hash) FROM seed_obligation WHERE released_at IS NULL)"
            ).fetchall()
            stale = [
                r["info_hash"]
                for r in rows
                if r["info_hash"].lower() not in carried and not exists_fn(r["current_path"])
            ]
            for info_hash in stale:
                self._safe_write("DELETE FROM staging_provenance WHERE info_hash = ?", (info_hash,))
            return len(stale)
        except Exception as exc:  # noqa: BLE001 — advisory prune never crashes a caller
            log.warning("acquire.provenance.prune_failed", error=str(exc))
            return 0
