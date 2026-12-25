"""Concrete DeletePermit + SeedObligationRecorder over acquire/store (RP3).

Deletion-time resolver: joins on seed_obligation.dispatched_path (exact
match + descendants via :meth:`_SeedSubStore.find_active_under`).  Does NOT
use torrent-client content_path — those two trees never overlap after ingest
(DESIGN §7.2).

Contract: no obligation → ALLOW; VETO only on a positively-known unmet
obligation; no store, or any lookup error (store unreadable, lock-timeout, a
check that raises) RAISES :class:`ObligationsUnreadable`, which every deleter
refuses on (row 662, auditor ruling Q1). A store that could not be opened is
refused for the rest of the authority's run (row 698). :class:`StrictDeletePermit` makes the same decision
for the library's deletion from the interface over its own read-only connection,
and raises as well when ``acquire.db`` is absent (operator ruling R1).

Logging: personalscraper.logger.get_logger (NOT structlog.get_logger).
"""

from __future__ import annotations

import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final, Protocol

from personalscraper.acquire.domain import SeedObligation
from personalscraper.acquire.events import SeedObligationBreached, SeedObligationRecorded
from personalscraper.acquire.obligation_backfill import UNRESOLVED_TRACKER, held_row
from personalscraper.acquire.obligations import binding_rule, judge, rules_unwritten, written_rule
from personalscraper.acquire.store import _SeedSubStore, quarantine_files
from personalscraper.api.torrent._base import lookup_scoped, scoped
from personalscraper.core.delete_permit import (
    ALLOW,
    ObligationState,
    ObligationsUnreadable,
    PermitDecision,
    _Allow,
    veto,
)
from personalscraper.core.event_bus import current_run_uid
from personalscraper.core.path_forms import exists_in_any_form, is_same_or_under
from personalscraper.core.sqlite import connect_read_only
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from datetime import datetime

    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.entry_tracker import EntryTracker
    from personalscraper.acquire.store import ConcreteAcquireStore
    from personalscraper.api.torrent._base import TorrentItem
    from personalscraper.api.torrent._contracts import TorrentLister, TorrentStateInspector
    from personalscraper.conf.models.api_config import ClientScope, TrackerEconomyConfig
    from personalscraper.core.event_bus import Event, EventBus

    class _ReadOnlyTorrentClient(TorrentLister, TorrentStateInspector, Protocol):
        """Read-only torrent client: lists completed torrents + inspects seeding state.

        ``record_dispatch`` only needs to enumerate completed torrents
        (:meth:`TorrentLister.get_completed`) and inspect their seeding state
        (:meth:`TorrentStateInspector.is_seeding`). Both ``QBitClient`` and
        ``TransmissionClient`` compose these two capabilities, so this
        intersection expresses the exact requirement without coupling to a
        concrete client.
        """


log = get_logger("acquire.delete_authority")

#: Filing a replacement owes no seeding of the copy held: the permit allows (row 1012).
SEED_DUTY_NONE: Final = "none"
#: Seeding is owed and the torrent seeds its own files elsewhere: the filing breaks nothing.
SEED_DUTY_ELSEWHERE: Final = "seedsElsewhere"
#: Seeding is owed and the torrent's content is under the folder: the filing stamps the breach.
SEED_DUTY_BREAKS: Final = "breaks"
#: Seeding is owed and the client does not answer: whether the filing breaks it cannot be known.
SEED_DUTY_UNKNOWN: Final = "unknown"


@dataclass(frozen=True)
class ReplacementSeedDuty:
    """What filing a replacement over a held film does to its torrent's seeding (row 1012).

    Attributes:
        duty: :data:`SEED_DUTY_NONE`, :data:`SEED_DUTY_ELSEWHERE`, :data:`SEED_DUTY_BREAKS` or
            :data:`SEED_DUTY_UNKNOWN`.
        owed_until: When the seeding owed is met, epoch seconds; ``None`` when nothing is owed or no instant
            can be named.
    """

    duty: str
    owed_until: int | None


@dataclass(frozen=True)
class FilesReading:
    """What is known of the seed a torrent's files owe, and what it was read from.

    Attributes:
        state: OWED, FREE or UNKNOWN (:class:`~personalscraper.core.delete_permit.ObligationState`).
        obligation: The obligation row the state was read from (unreleased, or released), or ``None``.
        shared: ``True`` when a running cross-seed or an open publication keeps the files.
        unreadable: ``True`` when the state is UNKNOWN because the store is absent or a lookup failed.
    """

    state: ObligationState
    obligation: SeedObligation | None = None
    shared: bool = False
    unreadable: bool = False


def obligation_state(
    store: AcquireStore | None,
    info_hash: str,
    *,
    added_on: datetime | None,
    rule_unknown: bool,
    economies: Mapping[str, TrackerEconomyConfig] | None,
) -> FilesReading:
    """Read what is known of the seed *info_hash*'s files owe: THE one predicate (audit A1).

    Ingest's copy-or-move, the sandbox purge and the reswitch all decide on it. FREE only on a
    positively known fact: every unreleased obligation row of the torrent is met under its binding rule
    (:func:`~personalscraper.acquire.obligations.judge`, row 960), or its obligation
    was released in this torrent's life, and no running cross-seed (the torrent its origin or its
    entry) nor open publication keeps its files. OWED: any unmet obligation row ([d95a32] point 8),
    a running cross-seed, an open publication. Everything else is UNKNOWN — no row (a tracker whose
    economy block is not written records none, operator ruling O-3 B; a failed grab-time write
    leaves none), a row released before the torrent was added (an earlier life of the same hash,
    [d95a32] point 5), a released row with no add time to tell the life by, an absent store, a
    lookup that failed. The economy model cannot declare « nothing owed » today, so a tracker's
    configuration never frees a torrent with no row. The tracker arm (rows 832, 647): a torrent whose
    tracker declares no economy block is UNKNOWN where its row alone would read FREE (a cross-seed's
    row met on its 0/0.0 floors, a row met before its tracker's economy was removed) — its rules are
    not written, so nothing is known to be owed or not. The row's own tracker is read too
    (:func:`~personalscraper.acquire.obligations.rules_unwritten`): a torrent whose tag was lost and
    whose announce host names no configured tracker still has a row naming its tracker.

    Args:
        store: The acquire store, or ``None`` when there is none.
        info_hash: The torrent's info hash, as the caller's store rows carry it.
        added_on: When the client added the torrent, ``None`` when it does not say.
        rule_unknown: Whether the torrent's tracker declares no economy
            (:meth:`~personalscraper.acquire.entry_tracker.EntryTracker.rule_unknown`). Required: no
            reader decides on a default.
        economies: Each tracker's economy now, for the row's arm; ``None`` reads no row arm (the
            reswitch only, untouched here: its reading stays today's, A2/A3 open).

    Returns:
        The reading; its ``obligation`` is the row it was read from.
    """
    if store is None:
        return FilesReading(ObligationState.UNKNOWN, unreadable=True)
    try:
        # « Met » is the one judge's (row 960): a stamp written under a looser rule than today's is owed
        # again unless the sweep's fresh reading meets the stricter one.
        rows = store.seed.list_active_by_hash(info_hash)
        verdicts = [(row, judge(row, economies)) for row in rows]
        unmet: SeedObligation | None = next((row for row, verdict in verdicts if not verdict.met), None)
        # Every row is judged, as ``_decide`` does: one row whose rules are unwritten makes the torrent
        # UNKNOWN whichever row the store would list first.
        unwritten = next((row for row, verdict in verdicts if verdict.unwritten), None)
        active: SeedObligation | None = unmet or unwritten or store.seed.find_active_by_hash(info_hash)
    except Exception as exc:  # noqa: BLE001 — unknown is answered, never raised: every reader keeps on it
        log.warning("acquire.delete_authority.obligation_unreadable", info_hash=info_hash, error=str(exc))
        return FilesReading(ObligationState.UNKNOWN, unreadable=True)
    try:
        pairs = store.cross_seed_pairs
        shared = any(pair.state == "active" for pair in (*pairs.of_source(info_hash), *pairs.by_entry(info_hash)))
        shared = shared or store.publications.keeps_files(info_hash)
        obligation = active if active is not None else store.seed.find_released_by_hash(info_hash)
    except Exception as exc:  # noqa: BLE001 — as above
        log.warning("acquire.delete_authority.obligation_unreadable", info_hash=info_hash, error=str(exc))
        if unmet is not None:
            # Owed whatever else the store could not say, but a reader that deletes on OWED alone must
            # see that « shared » could not be read.
            return FilesReading(ObligationState.OWED, obligation=unmet, unreadable=True)
        return FilesReading(ObligationState.UNKNOWN, obligation=active, unreadable=True)
    if unmet is not None:
        # An unmet obligation is owed, and the files a running cross-seed or an open publication keeps are
        # shared as well: the two facts are independent.
        return FilesReading(ObligationState.OWED, obligation=unmet, shared=shared)
    if shared:
        return FilesReading(ObligationState.OWED, obligation=obligation, shared=True)
    if obligation is None:
        return FilesReading(ObligationState.UNKNOWN)
    if active is None and not _released_in_this_life(obligation, added_on):
        return FilesReading(ObligationState.UNKNOWN, obligation=obligation)
    if rule_unknown or (economies is not None and rules_unwritten(obligation, economies)):
        return FilesReading(ObligationState.UNKNOWN, obligation=obligation)
    return FilesReading(ObligationState.FREE, obligation=obligation)


def _released_in_this_life(obligation: SeedObligation, added_on: datetime | None) -> bool:
    """Say whether a released obligation was released after the torrent in the client was added.

    A hash re-added after its row was released is a new seed: the old release says nothing of it.

    Args:
        obligation: The released row.
        added_on: When the client added the torrent, ``None`` when it does not say (the life cannot
            be told, so the row frees nothing).

    Returns:
        ``True`` when the release is known to belong to this torrent's life.
    """
    if added_on is None or obligation.released_at is None:
        return False
    return obligation.released_at >= added_on.timestamp()


class DeleteAuthority:
    """Implements DeletePermit and SeedObligationRecorder over the acquire store.

    Injected into dispatch/run.py and maintenance/disk_cleaner.py at the
    composition root. Never imported by those modules directly.

    Attributes:
        _store: The ConcreteAcquireStore (or None if store is absent).
        _torrent_client: A read-only torrent client (TorrentLister +
            TorrentStateInspector), or None — used by record_dispatch to
            correlate the staging source to a live seeding torrent.
        _economy: Mapping of tracker name → TrackerEconomyConfig used to
            resolve the source tracker from the torrent's tags and snapshot
            the min_seed_time / min_ratio into the obligation, or None.
        _event_bus: The bus an obligation created, or breached, is announced on.
        _unreadable: Why the store could not be opened, once a consult met that, or None.
    """

    def __init__(
        self,
        store: ConcreteAcquireStore | None,
        torrent_client: _ReadOnlyTorrentClient | None = None,
        economy: dict[str, TrackerEconomyConfig] | None = None,
        scope: ClientScope | None = None,
        *,
        event_bus: EventBus,
        entry_tracker: EntryTracker | None = None,
    ) -> None:
        """Initialise with the acquire store, torrent client, and economy map.

        Args:
            store: The ConcreteAcquireStore, or None when there is none: every
                deletion consult then raises :class:`ObligationsUnreadable`.
            torrent_client: A read-only torrent client (TorrentLister +
                TorrentStateInspector) for dispatch-time correlation, or None.
            economy: Tracker-name → TrackerEconomyConfig map for resolving the
                source tracker from a torrent's tags, or None.
            scope: The instance's scope in a shared client — ``record_dispatch``
                then correlates only the torrents of its category; ``None`` =
                the whole client.
            event_bus: The bus ``SeedObligationRecorded`` and ``SeedObligationBreached`` are emitted on.
            entry_tracker: The resolver of a torrent's tracker, for the tracker arm of
                :meth:`obligation_state`; ``None`` cannot read that arm, so :meth:`obligation_state`
                never answers FREE (a met or released row reads UNKNOWN: the ingest copies).
        """
        self._store = store
        self._entry_tracker = entry_tracker
        self._torrent_client = torrent_client
        self._economy = economy
        self._scope = scope
        self._event_bus = event_bus
        # Why the store could not be opened, once a consult met that: every later consult of the
        # run refuses on it, since a second open finds the corrupt file quarantined and creates
        # an empty database that holds no obligation (row 698).
        self._unreadable: str | None = None

    def obligation_state(self, torrent: TorrentItem) -> ObligationState:
        """Return what is known of the seed *torrent*'s files owe (:func:`obligation_state`).

        Implements :class:`~personalscraper.core.delete_permit.SeedObligationChecker` for ingest's
        copy-or-move: only FREE moves a torrent that is not seeding.

        Args:
            torrent: The completed torrent.

        Returns:
            OWED, FREE or UNKNOWN.
        """
        # Built with no resolver, the tracker arm cannot be read: what the row alone would free is
        # UNKNOWN (copied), never FREE.
        rule_unknown = self._entry_tracker is None or self._entry_tracker.rule_unknown(torrent)
        return obligation_state(
            self._store,
            torrent.hash,
            added_on=torrent.added_on,
            rule_unknown=rule_unknown,
            economies=self._economies_now(),
        ).state

    def _economies_now(self) -> Mapping[str, TrackerEconomyConfig]:
        """The economy map the row's arm of « unknown » reads; none held reads every row unknown.

        Returns:
            The map this authority was built with, or an empty one (no tracker's rules are known).
        """
        return self._economy if self._economy is not None else {}

    def may_delete(self, path: Path) -> PermitDecision:
        """Consult persisted seed obligations before permitting a deletion.

        Uses :meth:`_SeedSubStore.find_active_under` to match the deletion
        path AND its descendants (DESIGN §7.2): when disk_cleaner deletes a
        directory D and an obligation's dispatched_path is D/file.mkv, the
        resolver finds that obligation.  The LIKE is boundary-safe so D does
        NOT match D-other or Dx.

        Any error anywhere in the lookup — the store query OR the
        per-obligation seed-time / path-exists checks (a pathological
        ``dispatched_path`` raising ENAMETOOLONG/EACCES on ``Path.exists()``) —
        raises :class:`ObligationsUnreadable`: unknown is refused, never allowed
        (row 662, auditor ruling Q1).  VETO only when a positively-known unmet obligation
        exists AND the dispatched_path still exists on disk (path-exists guard
        makes stale obligations inert).  A row the sweep marked met (``satisfied_at``) is met; an
        unjudged one falls back to the wall-clock seed-time floor (K5 O-13).
        No store refuses, and once the store could not be opened every later consult
        of this authority refuses as well (row 698).

        Args:
            path: Absolute path about to be deleted.

        Returns:
            ALLOW if permitted, veto(reason) if a live unmet obligation exists.

        Raises:
            ObligationsUnreadable: There is no store, or the lookup failed, or the store
                could not be opened earlier in the run; what the path's seeding owes is unknown.
        """
        if self._store is None:
            log.warning("acquire.delete_authority.no_store", path=str(path))
            raise ObligationsUnreadable("seed obligations unreadable: no acquisition store")
        if self._unreadable is not None:
            raise ObligationsUnreadable(self._unreadable)
        try:
            self._store.seed  # noqa: B018 — opens the store, the one step a retry could get wrong
        except Exception as exc:
            self._unreadable = f"seed obligations unreadable: {type(exc).__name__}: {exc}"
            log.warning("acquire.delete_authority.lookup_failed", path=str(path), error=str(exc))
            raise ObligationsUnreadable(self._unreadable) from exc

        # The guard spans the ENTIRE lookup: find_active_under AND the per-obligation
        # seed-time / path-exists checks (F1). Path.exists() re-raises an OSError whose
        # errno is not benign (ENAMETOOLONG on a >255-byte path, EACCES on an unreadable
        # parent): whatever fails, the deleter is handed one typed unknown, which it refuses.
        try:
            return self._evaluate_obligations(path)
        except Exception as exc:
            log.warning(
                "acquire.delete_authority.lookup_failed",
                path=str(path),
                error=str(exc),
            )
            raise ObligationsUnreadable(f"seed obligations unreadable: {type(exc).__name__}: {exc}") from exc

    def _evaluate_obligations(self, path: Path) -> PermitDecision:
        """Return the permit decision for *path* (raises propagate to the guard).

        Extracted from :meth:`may_delete` so its ``try/except`` wraps
        BOTH the store lookup and the per-obligation loop (find_active_under +
        seed-time + path-exists). The VETO/ALLOW logic is :func:`_decide`'s.

        Args:
            path: Absolute path about to be deleted.

        Returns:
            ALLOW if permitted, veto(reason) if a live unmet obligation exists.
        """
        assert self._store is not None  # guarded by the caller
        return _decide(self._store.seed, path, self._economies_now())

    def record_dispatch(
        self,
        *,
        staging_source: Path,
        dispatched_dest: Path,
    ) -> list[Event]:
        """Correlate the staging source to a live seeding torrent and persist an obligation.

        DESIGN §7.2 dispatch-time obligation writer:

        - Calls :meth:`TorrentLister.get_completed` **once** (cached locally),
          fail-soft: any exception is logged and swallowed (never raised).
        - Correlates by **basename + size**: ``item.name == staging_source.name``
          AND ``item.size_bytes`` equals the staging size. For a FILE that is
          ``staging_source.stat().st_size``; for a DIRECTORY (dispatch passes a
          directory) it is the RECURSIVE content size — see :meth:`_staging_size`
          (C1: a directory's bare inode size never matches a multi-GB torrent).
          Zero matches → MISS ``no-live-torrent``; more than one → MISS
          ``name+size-ambiguous`` (never guessed).
        - The matched item must be seeding (``client.is_seeding(item)`` — a
          CLIENT method taking the item, per :class:`TorrentStateInspector`);
          otherwise MISS ``not-seeding``.
        - Resolves the source tracker by intersecting ``item.tags`` with the
          configured ``economy`` keys (RP1 tag convention). No tag maps to a
          configured economy → MISS ``tracker-unresolved`` (no global default
          is invented — an honest MISS is correct per the coverage envelope).
        - HIT: writes a :class:`SeedObligation` with ``info_hash=item.hash``,
          the resolved tracker, the economy's ``min_seed_time`` / ``min_ratio``,
          and ``dispatched_path=str(dispatched_dest)``. This is
          **write-before-move**: the caller invokes this BEFORE the FS move, so
          ``dispatched_dest`` does not yet exist — that is fine, the path is
          merely recorded. The store write is **fail-soft** (errors swallowed +
          logged ``acquire.record_dispatch.write_failed``).

        Every outcome is logged: ``acquire.record_dispatch.hit`` (info_hash,
        dest, tracker) or ``acquire.record_dispatch.miss`` (reason, dest) — the
        §7.2 HIT/MISS observability.

        Args:
            staging_source: Absolute path of the file in the staging area.
            dispatched_dest: Absolute path of the destination after dispatch
                (does not yet exist at call time).

        Returns:
            Always an empty list. Wanted-row closure + followed-film retirement
            (D2-A) moved to the post-dispatch reconcile subscriber (ACQUIRE-02);
            this recorder only persists the seed obligation. The ``list[Event]``
            return type is kept so the dispatch template's emit loop is
            byte-identical (it iterates an empty list).
        """
        # Provenance (advisory / #30 / F0 completeness): record the dispatch of the
        # folder currently at staging_source → its final destination. Best-effort
        # (the sub-store swallows any error) + no-op for an untracked (manual/direct)
        # item. Done BEFORE the client guard: provenance needs only the store, so a
        # dispatch with no torrent client still completes the journey record.
        if self._store is not None:
            # The hashes are read BEFORE the dispatch closes their rows: a closed row is no longer open.
            held_hashes = self._store.provenance.hashes_under(str(staging_source))
            self._store.provenance.record_dispatch_by_path(
                str(staging_source),
                dispatch_path=str(dispatched_dest),
                dispatched_at=int(time.time()),
                run_uid=current_run_uid(),  # F3: the dispatching run (None outside a run)
            )
            self._backfill_held_obligations(held_hashes, dispatched_dest)

        if self._store is None or self._torrent_client is None:
            log.debug(
                "acquire.record_dispatch.noop",
                reason="no-store" if self._store is None else "no-client",
                dispatched_dest=str(dispatched_dest),
            )
            return []

        # Single cached get_completed() — fail-soft on any client error.
        try:
            completed = scoped(self._torrent_client.get_completed(), self._scope)
        except Exception as exc:  # noqa: BLE001 — fail-soft: never interrupt the caller
            log.warning(
                "acquire.record_dispatch.miss",
                reason="client-error",
                error=str(exc),
                dispatched_dest=str(dispatched_dest),
            )
            return []

        basename = staging_source.name
        try:
            size = self._staging_size(staging_source)
        except OSError as exc:
            # staging_source missing, or an rglob/stat error while walking a
            # directory tree — an honest MISS is correct rather than a guess.
            log.warning(
                "acquire.record_dispatch.miss",
                reason="stat-error",
                error=str(exc),
                dispatched_dest=str(dispatched_dest),
            )
            return []

        # The whole correlation body below (match comprehension, is_seeding()
        # client call, tracker resolution, obligation construction + write) is
        # fail-soft per the §9 fail-open / §7.2 best-effort contract: a flaky
        # client (is_seeding raising) or any unexpected error must NOT propagate
        # into the dispatch FS path (write-before-move → would abort the move).
        # Any unexpected exception → MISS reason="unexpected-error", never raised.
        try:
            return self._correlate_and_record(
                completed=completed,
                basename=basename,
                size=size,
                dispatched_dest=dispatched_dest,
            )
        except Exception as exc:  # noqa: BLE001 — fail-soft correlation window
            log.warning(
                "acquire.record_dispatch.miss",
                reason="unexpected-error",
                error=str(exc),
                dispatched_dest=str(dispatched_dest),
            )
            return []

    def _backfill_held_obligations(self, info_hashes: list[str], dispatched_dest: Path) -> None:
        """Give the standing obligation of every torrent the dispatched folder held its filed path.

        The name+size correlation of :meth:`_correlate_and_record` only matches a folder that is
        still the torrent's own. A processed one — a show folder merging several season packs,
        renamed and cleaned — matches no torrent, so its grab-time obligations (path-less) would
        stay path-less, and the library delete, finding nothing owed under the filed folder, would
        let it go. The provenance spine knows which torrents the folder held (``info_hash`` is the
        key that does not move), so each of their standing obligations takes the filed folder.

        Fail-soft like the rest of the recorder: a store error is logged and swallowed. A hash with
        no standing obligation whose torrent the client holds gets one (:meth:`_record_held`, row 873).

        Args:
            info_hashes: The info-hashes the staging folder held, read before the dispatch closed them.
            dispatched_dest: Where the folder was filed.
        """
        assert self._store is not None
        for info_hash in info_hashes:
            try:
                standing = self._store.seed.find_active_by_hash(info_hash)
                if standing is None:
                    # Row 873: a held torrent no writer recorded gets its row here, with the filed path.
                    self._record_held(info_hash, dispatched_dest)
                    continue
                if standing.dispatched_path == str(dispatched_dest):
                    continue
                self._store.seed.set_dispatched_path(info_hash, str(dispatched_dest))
            except Exception as exc:  # noqa: BLE001 — fail-soft store write
                log.warning(
                    "acquire.record_dispatch.write_failed",
                    error=str(exc),
                    info_hash=info_hash,
                    dispatched_dest=str(dispatched_dest),
                )
                continue
            self._announce_recorded(info_hash, standing.source_tracker, standing.min_seed_time_s, str(dispatched_dest))

    def _record_held(self, info_hash: str, dispatched_dest: Path) -> None:
        """Write the obligation of a held torrent no writer recorded, with the folder it is filed into.

        The same row the sweep's back-fill writes (:func:`~personalscraper.acquire.obligation_backfill.held_row`):
        a torrent gone from the client, or held in another instance's category, gets none, and neither
        does one whose tracker or ``added_on`` is unknown (the provenance keeps its folder then). A row
        released in this torrent's life stands for it: nothing is written.

        Args:
            info_hash: The torrent's info hash, from the provenance.
            dispatched_dest: Where its folder is filed.

        Raises:
            Exception: Any client or store error, logged by the caller, which goes on.
        """
        assert self._store is not None
        if self._torrent_client is None or self._entry_tracker is None:
            return
        items, _foreign = lookup_scoped(self._torrent_client, {info_hash.lower()}, self._scope)
        item = next((t for t in items if t.hash.lower() == info_hash.lower()), None)
        if item is None:
            return
        released = self._store.seed.find_released_by_hash(item.hash)
        if released is not None and _released_in_this_life(released, item.added_on):
            return
        row = held_row(
            item,
            tracker_of=self._entry_tracker.of,
            economies=self._economies_now(),
            dispatched_path=str(dispatched_dest),
        )
        if row is None or self._store.seed.add_if_absent(row) is None:
            return
        self._announce_recorded(item.hash, row.source_tracker, row.min_seed_time_s, str(dispatched_dest))

    @staticmethod
    def _staging_size(staging_source: Path) -> int:
        """Return the byte size used to correlate *staging_source* to a torrent.

        For a regular file this is ``stat().st_size``.  For a directory it is
        the RECURSIVE content size — the sum of every contained file's size —
        because ``dispatch_movie`` / ``dispatch_tvshow`` pass a DIRECTORY as the
        staging source: its bare inode size (~KB) would never match a torrent's
        multi-GB ``size_bytes``, so every directory dispatch MISSed and no
        obligation was ever written (C1).  Stdlib-only (``rglob``) — acquire/
        must not import dispatch/_transfer.

        NOTE: processed / renamed media (sample-stripped, RAR-extracted,
        renamed) may still MISS because the staging tree's total size diverges
        from the torrent's reported size — that is an honest, fail-open MISS;
        full torrent↔media linkage arrives with acquisition (RP5b).  This fix
        makes the verbatim-folder-torrent case work, not every media case.

        Args:
            staging_source: The staging file or directory.

        Returns:
            The byte size to compare against ``item.size_bytes``.

        Raises:
            OSError: If ``stat`` on the source (or any walked file) fails — the
                caller turns this into a fail-soft MISS reason="stat-error".
        """
        if staging_source.is_dir():
            return sum(f.stat().st_size for f in staging_source.rglob("*") if f.is_file())
        return staging_source.stat().st_size

    def _correlate_and_record(
        self,
        *,
        completed: list[TorrentItem],
        basename: str,
        size: int,
        dispatched_dest: Path,
    ) -> list[Event]:
        """Correlate the staging source to a seeding torrent and write the obligation.

        Extracted so the whole window (match, ``is_seeding`` client call,
        tracker resolution, obligation construction + store write) sits inside a
        single fail-soft guard in :meth:`record_dispatch`.  Emits the normal
        §7.2 MISS reasons for the deterministic branches and the HIT on success.

        Wanted-row closure + followed-film retirement (D2-A) do NOT run here:
        that reconciliation left the delete-permit (ACQUIRE-02) for an explicit
        post-dispatch reconcile subscriber
        (:class:`~personalscraper.subscribers.dispatch_reconcile.PostDispatchReconcileSubscriber`),
        which closes owned rows via the canonical ownership pass over the
        freshly-enriched library. This method now records ONLY the seed
        obligation.

        Args:
            completed: The cached list of completed torrents.
            basename: ``staging_source.name`` to correlate on.
            size: The (recursive) staging size to correlate on.
            dispatched_dest: The destination path recorded on the obligation.

        Returns:
            Always an empty list — an obligation created is announced here, once
            written, whether or not the move then lands. The
            ``list[Event]`` return is kept so the dispatch template's emit loop
            is byte-identical (it iterates an empty list).
        """
        # ``self._store`` is non-None here (guarded by the record_dispatch
        # pre-checks); assert for the type checker.
        assert self._store is not None
        assert self._torrent_client is not None

        matches = [t for t in completed if t.name == basename and t.size_bytes == size]

        if not matches:
            log.debug(
                "acquire.record_dispatch.miss",
                reason="no-live-torrent",
                basename=basename,
                size=size,
                dispatched_dest=str(dispatched_dest),
            )
            return []

        if len(matches) > 1:
            log.warning(
                "acquire.record_dispatch.miss",
                reason="name+size-ambiguous",
                basename=basename,
                match_count=len(matches),
                dispatched_dest=str(dispatched_dest),
            )
            return []

        item = matches[0]

        if not self._torrent_client.is_seeding(item):
            log.debug(
                "acquire.record_dispatch.miss",
                reason="not-seeding",
                info_hash=item.hash,
                dispatched_dest=str(dispatched_dest),
            )
            return []

        resolved = self._resolve_tracker(item)
        if resolved is None:
            log.info(
                "acquire.record_dispatch.miss",
                reason="tracker-unresolved",
                info_hash=item.hash,
                tags=list(item.tags),
                dispatched_dest=str(dispatched_dest),
            )
            return []

        tracker_name, economy = resolved

        # Write-before-move, fail-soft: a write error must never interrupt the
        # dispatch (a lost obligation degrades to fail-open at deletion time).
        # When the grab-time writer already recorded this hash (2026-07-15 —
        # obligations are created at grab, path-less), BACKFILL its
        # dispatched_path instead of inserting a duplicate.
        try:
            standing = self._store.seed.find_active_by_hash(item.hash)
            fresh = SeedObligation(
                info_hash=item.hash,
                source_tracker=tracker_name,
                min_seed_time_s=economy.min_seed_time,
                min_ratio=economy.min_ratio,
                added_at=int(time.time()),
                dispatched_path=str(dispatched_dest),
                seed_rule=written_rule(economy),
            )
            # Row 873: the sweep's back-fill may record the hash between the read and the write: the
            # insert checks again under the writer lock, and a row found then takes the filed path.
            if standing is not None or self._store.seed.add_if_absent(fresh) is None:
                self._store.seed.set_dispatched_path(item.hash, str(dispatched_dest))
        except Exception as exc:  # noqa: BLE001 — fail-soft store write
            log.warning(
                "acquire.record_dispatch.write_failed",
                error=str(exc),
                info_hash=item.hash,
                dispatched_dest=str(dispatched_dest),
            )
            return []

        if standing is None:
            self._announce_recorded(item.hash, tracker_name, economy.min_seed_time, str(dispatched_dest))
        elif standing.dispatched_path != str(dispatched_dest):
            self._announce_recorded(item.hash, standing.source_tracker, standing.min_seed_time_s, str(dispatched_dest))
        log.info(
            "acquire.record_dispatch.hit",
            info_hash=item.hash,
            tracker=tracker_name,
            dispatched_dest=str(dispatched_dest),
        )
        return []

    def record_grab_obligation(self, info_hash: str) -> bool:
        """Record the seed obligation of a grab recovered from the crash window (D2).

        The grab-time writer in ``AcquisitionService`` never ran (the process
        died between ``add()`` and ``mark_grabbed``), so the torrent is seeding
        with nothing protecting it from the deletion authority. The
        reconciliation calls this once it has confirmed the torrent is really in
        the client.

        The ``wanted`` row carries no tracker column, so the tracker is resolved
        the same way :meth:`record_dispatch` does it — from the torrent's own
        tags intersected with the configured economy map (the acquisition flow
        tags every torrent with its source tracker). An unresolvable tracker is
        an honest MISS: no obligation is invented with made-up floors.

        Fail-soft throughout: a client error, a missing store or a store write
        failure returns ``False`` and never interrupts the sweep. Under a scope a
        hash held in another instance's category is not ours: it is skipped with a
        log line and gets no obligation.

        Args:
            info_hash: Info-hash of the recovered torrent.

        Returns:
            ``True`` iff an obligation was written by this call (``False`` when
            one already existed, the tracker was unresolvable, or anything
            failed).
        """
        if self._store is None or self._torrent_client is None or not info_hash:
            return False
        try:
            if self._store.seed.find_active_by_hash(info_hash) is not None:
                return False  # idempotent: the obligation is already there
            items, _foreign = lookup_scoped(self._torrent_client, {info_hash.lower()}, self._scope)
            item = next((t for t in items if t.hash.lower() == info_hash.lower()), None)
            if item is None:
                log.debug("acquire.record_grab_obligation.no_live_torrent", info_hash=info_hash)
                return False
            resolved = self._resolve_tracker(item)
            if resolved is None:
                log.info(
                    "acquire.record_grab_obligation.miss",
                    reason="tracker-unresolved",
                    info_hash=info_hash,
                    tags=list(item.tags),
                )
                return False
            tracker_name, economy = resolved
            written = self._store.seed.add_if_absent(
                SeedObligation(
                    info_hash=item.hash,
                    source_tracker=tracker_name,
                    min_seed_time_s=economy.min_seed_time,
                    min_ratio=economy.min_ratio,
                    added_at=int(time.time()),
                    dispatched_path=None,
                    seed_rule=written_rule(economy),
                )
            )
            if written is None:
                return False  # another writer recorded it since the read (row 873): one row per hash
        except Exception as exc:  # noqa: BLE001 — fail-soft: the sweep must survive
            log.warning("acquire.record_grab_obligation.failed", info_hash=info_hash, error=str(exc))
            return False
        self._announce_recorded(item.hash, tracker_name, economy.min_seed_time, None)
        log.info("acquire.record_grab_obligation.recorded", info_hash=info_hash, tracker=tracker_name)
        return True

    def _announce_recorded(
        self, info_hash: str, source_tracker: str, min_seed_time_s: int, dispatched_path: str | None
    ) -> None:
        """Announce an obligation just written.

        Args:
            info_hash: The torrent's info-hash.
            source_tracker: Its tracker.
            min_seed_time_s: The seed time it owes, in seconds.
            dispatched_path: Where its media was filed; ``None`` before a move.
        """
        self._event_bus.emit(
            SeedObligationRecorded(
                info_hash=info_hash,
                source_tracker=source_tracker,
                min_seed_time_s=min_seed_time_s,
                dispatched_path=dispatched_path,
            )
        )

    def _resolve_tracker(self, item: TorrentItem) -> tuple[str, TrackerEconomyConfig] | None:
        """Resolve the source tracker for *item* from its tags and the economy map.

        The RP1 acquisition flow tags each torrent with its source tracker.
        Manually-added torrents usually carry no such tag, so a MISS here is
        the honest TODAY outcome (no global default is invented). The first
        tag that names a configured economy tracker wins.

        Args:
            item: The matched, seeding torrent.

        Returns:
            A ``(tracker_name, economy)`` pair if a tag maps to a configured
            economy, else ``None``.
        """
        if not self._economy:
            return None
        for tag in item.tags:
            economy = self._economy.get(tag)
            if economy is not None:
                return tag, economy
        return None

    def mark_breach(self, path: Path, destroyed: Sequence[Path] | None = None) -> None:
        """Mark as breached the obligations under *path* the filing really breaks (DESIGN §7.3), and announce each.

        Called by the dispatch flow when the "real media wins" rule deletes a
        live payload before its seed obligation is met. A row is stamped only when
        both hold (row 1013, auditor ruling on row 985): the one judge holds it
        owed at this instant (:func:`_owed`, the veto's own reading), and the
        client answered and its torrent's files are broken by the filing
        (:meth:`_broken_by`). A met row beside it, a torrent seeding its own files
        elsewhere (the library is a copy), a season the merge does not touch, and
        anything while the client cannot answer are left as they are: a stamped
        row is a done act, no longer owed, so a false stamp would free a torrent
        that still owes its seeding. Delegates to
        :meth:`_SeedSubStore.mark_breached_rows_under` (boundary-safe descendant
        match), then emits one ``SeedObligationBreached`` per row it marked
        (emit-after-persist; none when a re-run marks nothing). **Fail-soft**: a
        missing store is a silent no-op and any store write or judgement error is
        swallowed + logged, marking and announcing nothing — the caller is never
        interrupted.

        Args:
            path: The library folder the filing supersedes; its active obligations are considered.
            destroyed: The paths the filing deletes or replaces under *path* (a film's folder, a merge's
                overwritten or purged episodes); ``None`` is *path* whole.
        """
        if self._store is None:
            log.debug("acquire.mark_breach.noop", reason="no-store", path=str(path))
            return
        broken = self._broken_by(path, (path,) if destroyed is None else tuple(destroyed))
        if broken is None:
            return
        economies = self._economies_now()
        now = int(time.time())
        try:
            # A row is breached only when its torrent's files are broken AND the one judge holds it owed now (row
            # 1013): a met row owed nothing, and a row whose rules are not written is owed (unknown is never free).
            marked = self._store.seed.mark_breached_rows_under(
                path,
                now,
                owed=lambda obligation: obligation.info_hash.lower() in broken and _owed(obligation, economies, now),
            )
        except Exception as exc:  # noqa: BLE001 — fail-soft store write
            log.warning("acquire.mark_breach.failed", path=str(path), error=str(exc))
            return
        log.info("acquire.mark_breach.done", path=str(path), count=len(marked))
        for obligation in marked:
            self._event_bus.emit(
                SeedObligationBreached(
                    info_hash=obligation.info_hash,
                    source_tracker=obligation.source_tracker,
                    dispatched_path=obligation.dispatched_path,
                )
            )

    def replacement_seed_duty(self, folder: Path) -> ReplacementSeedDuty | None:
        """Say what filing a replacement over a held film's *folder* will do to its seeding (row 1012).

        Read from the very functions the filing calls, never a second judgement: the permit
        (:meth:`may_delete`, over :func:`_owed`), then the breach's own reading (:meth:`_broken_by` over
        the folder whole, a film's replace destroying it, and the rows :meth:`mark_breach` would stamp).
        The filing stamps nothing exactly when the answer is not ``breaks``.

        Args:
            folder: The held film's library folder.

        Returns:
            ``none`` when the permit allows, or when every owed torrent is unlisted or another instance's
            (the replacement breaks nothing); ``unknown`` when the client cannot answer (the filing stamps
            nothing then); ``breaks`` when an owed row's hash is one the filing breaks (it stamps it);
            ``seedsElsewhere`` when an owed torrent is listed and its content lies elsewhere. ``None`` when
            the obligations cannot be read (the filing does not replace then).
        """
        try:
            decision = self.may_delete(folder)
        except ObligationsUnreadable as exc:
            log.warning("acquire.replacement_seed_duty.unreadable", path=str(folder), error=str(exc))
            return None
        if isinstance(decision, _Allow):
            return ReplacementSeedDuty(SEED_DUTY_NONE, None)
        owed_until = decision.owed_until
        assert self._store is not None  # may_delete raised otherwise
        broken = self._broken_by(folder, (folder,))
        if broken is None:
            return ReplacementSeedDuty(SEED_DUTY_UNKNOWN, owed_until)
        economies = self._economies_now()
        now = int(time.time())
        try:
            # The rows mark_breach judges: active, not stamped yet, held owed by the one judge (row 1013).
            owed = {
                row.info_hash.lower()
                for row in self._store.seed.find_active_under(folder)
                if row.breached_at is None and _owed(row, economies, now)
            }
            if owed & broken:
                return ReplacementSeedDuty(SEED_DUTY_BREAKS, owed_until)
            listed = self._listed(owed)
        except Exception as exc:  # noqa: BLE001 — mark_breach stamps nothing when its judgement raises
            log.warning("acquire.replacement_seed_duty.judge_failed", path=str(folder), error=str(exc))
            return ReplacementSeedDuty(SEED_DUTY_UNKNOWN, owed_until)
        if listed is None:
            return ReplacementSeedDuty(SEED_DUTY_UNKNOWN, owed_until)
        return ReplacementSeedDuty(SEED_DUTY_ELSEWHERE if listed else SEED_DUTY_NONE, owed_until)

    def _listed(self, hashes: set[str]) -> frozenset[str] | None:
        """Return the hashes among *hashes* the client lists as this instance's, as :meth:`_broken_by` reads them.

        Args:
            hashes: The lower-case info hashes.

        Returns:
            The listed ones; ``None`` when the client cannot answer.
        """
        if not hashes:
            return frozenset()
        if self._torrent_client is None:
            return None
        try:
            items, _foreign = lookup_scoped(self._torrent_client, hashes, self._scope)
        except Exception as exc:  # noqa: BLE001 — unknown, as the breach reads it
            log.warning("acquire.replacement_seed_duty.client_unanswered", error=str(exc))
            return None
        return frozenset(item.hash.lower() for item in items if item.hash.lower() in hashes)

    def _broken_by(self, path: Path, destroyed: tuple[Path, ...]) -> frozenset[str] | None:
        """Return the hashes under *path* whose torrent's files the filing breaks, as the client answers (row 1013).

        The client must answer. A torrent it lists (in error or not) is broken only when its content path
        lies inside a destroyed path, or holds one (a season folder whose episode is overwritten): the
        library is a copy while seeding is owed (the ingest copies a torrent that is not free, row 884),
        so a torrent whose content is elsewhere keeps seeding its own files. A torrent it lists nowhere is
        never stamped: the filing breaks nothing of a torrent that is not there, and one reading is no
        proof it is gone (a client restarting answers before its torrents are loaded, the reason the sweep
        waits ``confirm_absent_after_s``); it is logged ``acquire.mark_breach.torrent_unlisted``. A torrent
        held by another instance, or listed with no content path, is not known broken.

        Args:
            path: The library folder the filing supersedes.
            destroyed: The paths the filing deletes or replaces under it.

        Returns:
            The lower-case info hashes whose rows may be stamped; ``None`` when the client cannot answer
            (no client, a listing or store read that raised): unknown is never a breach, nothing is stamped.
        """
        assert self._store is not None  # guarded by the caller
        if self._torrent_client is None:
            log.warning("acquire.mark_breach.client_unanswered", path=str(path), reason="no-client")
            return None
        try:
            hashes = {row.info_hash.lower() for row in self._store.seed.find_active_under(path)}
        except Exception as exc:  # noqa: BLE001 — unknown is never a breach: nothing is stamped
            log.warning("acquire.mark_breach.client_unanswered", path=str(path), reason="store-error", error=str(exc))
            return None
        if not hashes:
            return frozenset()
        try:
            items, foreign = lookup_scoped(self._torrent_client, hashes, self._scope)
        except Exception as exc:  # noqa: BLE001 — unknown is never a breach: nothing is stamped
            log.warning("acquire.mark_breach.client_unanswered", path=str(path), reason="client-error", error=str(exc))
            return None
        listed = {item.hash.lower(): item for item in items if item.hash.lower() in hashes}
        broken: set[str] = set()
        for info_hash, item in sorted(listed.items()):
            if not item.content_path:
                log.info("acquire.mark_breach.content_unknown", path=str(path), info_hash=info_hash)
            elif any(
                is_same_or_under(item.content_path, gone) or is_same_or_under(gone, item.content_path)
                for gone in destroyed
            ):
                broken.add(info_hash)
            else:
                log.info("acquire.supersede.copy_replaced", path=str(path), info_hash=info_hash)
        for info_hash in sorted(hashes - listed.keys() - foreign):
            log.warning("acquire.mark_breach.torrent_unlisted", path=str(path), info_hash=info_hash)
        return frozenset(broken)


def _owed(obligation: SeedObligation, economies: Mapping[str, TrackerEconomyConfig], now: int) -> bool:
    """Say whether *obligation* is still owed at *now*: the permit's reading of THE one judge (row 960).

    A row whose tracker's rules are not written (a cross-seed's, whose dispatched_path is the seeded
    payload itself; one written before 041 or met before its economy was removed) is met by nothing:
    it keeps its files, whatever the sweep or the wall clock say — unknown is never free (operator
    ruling O-3 B). Else the sweep's stamp holds only under a rule no looser than today's, a stale
    reading keeps the row owed, and a row the sweep has not judged yet falls back to the wall clock on
    the binding seed floor (K5 O-13). The veto (:func:`_decide`) and the breach it leads to
    (:meth:`DeleteAuthority.mark_breach`, row 1013) read the same answer.

    Args:
        obligation: The row.
        economies: Each tracker's economy now (``acquire.standing.tracker_economies``).
        now: Unix epoch seconds for the wall-clock arm.

    Returns:
        ``True`` when the row is unmet or its rules are not written.
    """
    verdict = judge(obligation, economies, now=now)
    return verdict.unwritten or not verdict.met


def _decide(seed: _SeedSubStore, path: Path, economies: Mapping[str, TrackerEconomyConfig]) -> PermitDecision:
    """Decide whether *path* may go, from the active obligations under it (raises on any lookup error).

    The rows judged are the active ones under *path* and the unreleased path-less ones whose torrent the
    provenance files under *path* (row 934): a path-less unmet row speaks as any unmet row. VETO only when
    a positively-known unmet obligation exists AND its dispatched_path, when it names one, still exists on
    disk (the path-exists guard makes stale obligations inert). « Met » is
    :func:`~personalscraper.acquire.obligations.judge`'s, under the stricter of the row's written rule and
    its tracker's today (row 960): the sweep's stamp holds only under a rule no looser than today's, else
    the sweep's fresh reading must meet the binding rule (a stale one keeps the row owed); a row the sweep
    has not judged yet falls back to the wall-clock binding seed floor (K5 O-13). A row whose rules are not written
    (:func:`~personalscraper.acquire.obligations.rules_unwritten`: its rule reads ``unknown``
    through the one resolver, a NULL row of a tracker with no economy included, or its tracker
    declares no economy now) is unmet whatever its floors and ``satisfied_at``: it vetoes with no
    ``owed_until``. The veto names
    the first unmet obligation and carries, as ``owed_until``, the latest moment
    any of them is met (``added_at`` + its binding seed floor). With no known debt, a torrent filed under
    *path* whose seeding state is recorded nowhere vetoes with ``state_unrecorded`` (row 873,
    :func:`_unrecorded_or_allow`), whatever other rows lie there.

    Args:
        seed: The ``seed_obligation`` sub-store to read.
        path: Absolute path about to be deleted.
        economies: Each tracker's economy now (``acquire.standing.tracker_economies``).

    Returns:
        ALLOW if permitted, veto(reason) if a live unmet obligation exists or a filed torrent's
        seeding state is not recorded.
    """
    # A row with no path names no folder, but the provenance files its torrent here: it is judged as any
    # row (row 934, DA-4). The two lists are disjoint, one needs a path and the other has none.
    obligations = [*seed.find_active_under(path), *seed.pathless_filed_under(path)]
    now = int(time.time())
    unmet: list[SeedObligation] = []

    for obligation in obligations:
        # Path-exists guard: a stale obligation (crash before move,
        # dispatched_path for a file that was never created) is inert. Asked in any Unicode spelling
        # (row 879): a disk that keeps the other form's bytes still holds the folder.
        dp = obligation.dispatched_path
        if dp is not None and not exists_in_any_form(dp):
            log.debug(
                "acquire.delete_authority.stale_obligation_inert",
                path=str(path),
                info_hash=obligation.info_hash,
            )
            continue

        if _owed(obligation, economies, now):
            unmet.append(obligation)

    # Row 873: the back-fill's absent row names no tracker (its torrent gone before any was read): its
    # state is unrecorded, which speaks only after every known debt.
    unrecorded = [one.info_hash for one in unmet if one.source_tracker == UNRESOLVED_TRACKER]
    unmet = [one for one in unmet if one.source_tracker != UNRESOLVED_TRACKER]
    if not unmet:
        return _unrecorded_or_allow(seed, path, unrecorded)

    # Positively-known unmet obligation → VETO.
    unknown = [one for one in unmet if rules_unwritten(one, economies)]
    if unknown:
        first = unknown[0]
        log.warning(
            "acquire.delete_authority.veto_rules_not_written",
            path=str(path),
            info_hash=first.info_hash,
            source_tracker=first.source_tracker,
        )
        # Owed until its tracker's rules are written: no instant can be named.
        return veto(
            f"seeding rules not written: tracker={first.source_tracker} info_hash={first.info_hash[:8]}...",
            owed_until=None,
            rules_unwritten_tracker=first.source_tracker,
        )
    # The seed floor owed is the binding one: today's where it is stricter than the written (row 960).
    owed_s = {id(one): binding_rule(one, economies).binding.min_seed_time_s for one in unmet}
    first = unmet[0]
    seed_time_elapsed = now - first.added_at
    reason = (
        f"seeding obligation not met: tracker={first.source_tracker} "
        f"info_hash={first.info_hash[:8]}... "
        f"elapsed={seed_time_elapsed}s < required={owed_s[id(first)]}s"
    )
    log.warning(
        "acquire.delete_authority.veto",
        path=str(path),
        info_hash=first.info_hash,
        source_tracker=first.source_tracker,
        seed_time_elapsed=seed_time_elapsed,
        min_seed_time_s=owed_s[id(first)],
    )
    return veto(reason, owed_until=max(one.added_at + owed_s[id(one)] for one in unmet))


def _unrecorded_or_allow(seed: _SeedSubStore, path: Path, unrecorded: list[str]) -> PermitDecision:
    """Veto *path* when a torrent filed there has no recorded seeding state, else allow it (row 873).

    Asked before every ALLOW :func:`_decide` returns, whatever rows lie under *path* (met, inert, or
    none): a torrent filed there whose seeding no row records is unknown, and unknown is never free
    (operator ruling O-3 B). Read through the same match as the rows (row 879); a read error
    propagates, so every deleter refuses.

    Args:
        seed: The ``seed_obligation`` sub-store to read.
        path: Absolute path about to be deleted.
        unrecorded: The hashes of the active rows under *path* that name no tracker.

    Returns:
        A veto carrying ``state_unrecorded``, or ALLOW when every torrent filed there is recorded.
    """
    hashes = unrecorded or seed.unrecorded_under(path)
    if not hashes:
        return ALLOW
    log.warning("acquire.delete_authority.veto_state_unrecorded", path=str(path), info_hash=hashes[0])
    return veto(f"seeding state not recorded: info_hash={hashes[0][:8]}...", owed_until=None, state_unrecorded=True)


#: How long a read of ``acquire.db`` waits for a writer's lock before it is unreadable.
_READ_TIMEOUT_S: Final[float] = 5.0


class StrictDeletePermit:
    """The library deletion's permit: the seed obligations read, or the deletion refused (operator ruling R1).

    The same decision as :class:`DeleteAuthority` (:func:`_decide`), and the same refusal
    of what cannot be read (row 662, auditor ruling Q1), since a medium still owed to a
    tracker cannot be told apart; it also refuses an absent ``acquire.db``, which the
    pipeline's authority would create. ``acquire.db`` is opened READ-ONLY for each
    decision and closed after it: the web process never creates it, never migrates it,
    never quarantines it, and holds no connection between two decisions.
    """

    def __init__(self, db_path: Path, *, economies: Mapping[str, TrackerEconomyConfig]) -> None:
        """Hold the path of ``acquire.db`` and the trackers' economies; nothing is opened yet.

        Args:
            db_path: Path of ``acquire.db`` (resolved by the config layer).
            economies: Each tracker's economy now (``acquire.standing.tracker_economies``): a row of
                a tracker absent from it vetoes (:func:`_decide`).
        """
        self._db_path = db_path
        self._economies = economies

    def may_delete(self, path: Path) -> PermitDecision:
        """Consult the persisted seed obligations, refusing to answer when they cannot be read.

        Args:
            path: Absolute path about to be deleted.

        Returns:
            ALLOW if permitted, veto(reason, owed_until=…) if a live unmet obligation exists.

        Raises:
            ObligationsUnreadable: ``acquire.db`` is absent, quarantined, in a folder that cannot be
                listed, corrupt, locked past :data:`_READ_TIMEOUT_S`, of a schema the read does not
                know, or any lookup failed.
        """
        if not self._db_path.is_file():
            log.warning("acquire.delete_authority.store_absent", path=str(path))
            raise ObligationsUnreadable("acquire.db is absent")
        try:
            quarantined = quarantine_files(self._db_path)
        except OSError as exc:
            # A folder that cannot be listed cannot tell whether a quarantine lies in it (row 696, a1 #1).
            log.warning("acquire.delete_authority.store_folder_unlistable", path=str(path), error=str(exc))
            raise ObligationsUnreadable(f"the folder of acquire.db cannot be listed: {type(exc).__name__}") from exc
        if quarantined:
            # The store beside a quarantine is an empty one opened in its place: it holds none of the
            # obligations, so it is no answer (row 696).
            log.warning("acquire.delete_authority.store_quarantined", path=str(path))
            raise ObligationsUnreadable("acquire.db is quarantined")
        try:
            with closing(connect_read_only(self._db_path, timeout=_READ_TIMEOUT_S)) as conn:
                return _decide(_SeedSubStore(conn), path, self._economies)
        except Exception as exc:
            log.warning(
                "acquire.delete_authority.store_unreadable",
                path=str(path),
                error=type(exc).__name__,
                detail=str(exc),
            )
            raise ObligationsUnreadable(f"acquire.db cannot be read: {type(exc).__name__}") from exc


def build_delete_authority(
    store: ConcreteAcquireStore | None,
    torrent_client: _ReadOnlyTorrentClient | None = None,
    economy: dict[str, TrackerEconomyConfig] | None = None,
    scope: ClientScope | None = None,
    *,
    event_bus: EventBus,
    entry_tracker: EntryTracker | None = None,
) -> DeleteAuthority:
    """Build a DeleteAuthority over the given store, torrent client, and economy map.

    Args:
        store: The ConcreteAcquireStore, or None: every deletion consult then raises.
        torrent_client: A read-only torrent client (TorrentLister +
            TorrentStateInspector) for dispatch-time correlation, or None.
        economy: Tracker-name → TrackerEconomyConfig map, or None.
        scope: The instance's scope in a shared client, or None for the whole client.
        event_bus: The bus a breach is announced on.
        entry_tracker: The resolver of a torrent's tracker (the tracker arm of ``obligation_state``).

    Returns:
        A DeleteAuthority ready for injection into dispatch/maintenance.
    """
    return DeleteAuthority(
        store=store,
        torrent_client=torrent_client,
        economy=economy,
        scope=scope,
        event_bus=event_bus,
        entry_tracker=entry_tracker,
    )


__all__ = [
    "SEED_DUTY_BREAKS",
    "SEED_DUTY_ELSEWHERE",
    "SEED_DUTY_NONE",
    "SEED_DUTY_UNKNOWN",
    "DeleteAuthority",
    "FilesReading",
    "ReplacementSeedDuty",
    "StrictDeletePermit",
    "build_delete_authority",
    "obligation_state",
]
