"""« Retirer de qBittorrent »: remove a client entry and its siblings (K5 DESIGN § 2.6, E6).

The operator's own gesture on a torrent's entry. A cross-seed is the same files under another entry, so
the entries the client lists with the same files under the asked entry's ``content_path`` leave together.
A shared path alone proves nothing (a multi-file torrent with no root folder has its save folder, or the
client's temp folder while it downloads, for content path), so when the lists are unknown it leaves alone. The
files stay, and the answer says why, when they sit under a configured library disk (O-14 A), when an
entry that stays in the client (of this instance or another) holds any of them, or, in a sandbox, when
they are outside its own marked roots. In a shared client only this instance's entries are removed, and
« another entry holds these files » is read on the WHOLE client, the other instances' entries included.
The files' deletion is journaled before the call (the intent), then closed by the act's own row, or by an
``unknown:`` row when the client raised. Each obligation of the entries that left is released
``removedHere`` at the gesture; one known owed (the entry completed its download, and its own ratio and
seed time miss the rule) is stamped broken first and announced; one whose rules are not written stays
unknown, one already met stays met, and a download never completed owes nothing: none is stamped. The
answer names the trackers whose obligation was still running. A cross-seed pair whose entry left is
stopped ``removed``, without an exclusion.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final, Literal, Protocol

from personalscraper.acquire.download_readings import DownloadReading
from personalscraper.acquire.entry_settlement import release_entry
from personalscraper.acquire.file_footprint import FileFootprints, folded, is_rootless, overlaps
from personalscraper.acquire.obligations import leaving_of
from personalscraper.acquire.reconcile import ABSENT_SINCE
from personalscraper.acquire.standing import tracker_economies
from personalscraper.api.torrent import TORRENT_LISTING_ERRORS, list_whole
from personalscraper.app.errors import AppNotFound, AppUnavailable, RefusalCode
from personalscraper.app.trackers.entries import own_entries
from personalscraper.app.trackers.entry_tracker import EntryTracker
from personalscraper.conf.environment import EnvironmentSettingError, current_environment, is_sandboxed
from personalscraper.conf.sandbox_guard import SandboxGuardError, assert_within_sandbox, sandbox_roots
from personalscraper.indexer.destructive_journal import DOWNLOAD_DETAIL, INTENT_PREFIX, OP_DELETE, UNKNOWN_PREFIX
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.api.torrent._base import TorrentItem
    from personalscraper.api.torrent._contracts import TorrentController, TorrentLister
    from personalscraper.conf.models.config import Config
    from personalscraper.core.destruction_port import DestructionPort
    from personalscraper.core.event_bus import EventBus

    class _RemovableTorrentClient(TorrentLister, TorrentController, Protocol):
        """The client capabilities the removal needs: list the entries, delete one."""


log = get_logger("app.trackers.removal")

#: Why files were kept although deletion was asked: under a library disk (O-14 A), held by an entry that
#: stays in the client, or outside a sandbox's own marked roots.
type KeptBecause = Literal["library", "shared", "outsideSandbox"]

#: The order the reasons are said in.
_REASONS: Final[tuple[KeptBecause, ...]] = ("library", "shared", "outsideSandbox")


class DownloadNotFound(AppNotFound):
    """The hash is not an entry of the download client (``download.not_found``)."""

    def __init__(self, info_hash: str) -> None:
        """Name the hash asked.

        Args:
            info_hash: The hash that no entry of the client carries.
        """
        super().__init__(
            f"The download client holds no entry with the hash {info_hash}.", code=RefusalCode.DOWNLOAD_NOT_FOUND
        )


@dataclass(frozen=True)
class Removal:
    """What a removal did.

    Attributes:
        removed: The hashes of the entries that left the client, the asked entry's and its siblings'.
        released_on: The trackers whose running obligation the removal released, each once.
        files_kept: The hashes of the entries whose files were NOT deleted although deletion was asked.
            Empty when deletion was not asked.
        files_kept_because: Every reason the files were kept, each once, in :data:`_REASONS`' order;
            empty exactly when ``files_kept`` is.
    """

    removed: tuple[str, ...]
    released_on: tuple[str, ...]
    files_kept: tuple[str, ...]
    files_kept_because: tuple[KeptBecause, ...] = ()


def client_unavailable() -> AppUnavailable:
    """Build the refusal of what no download client can carry out.

    Returns:
        ``download.client_unavailable``.
    """
    return AppUnavailable("The download client did not answer.", code=RefusalCode.DOWNLOAD_CLIENT_UNAVAILABLE)


class DownloadRemoval:
    """Removes a client entry and its siblings, keeping every file under a library disk.

    Attributes:
        _client: The download client, listed and deleted from.
        _store: The acquire store whose running obligations are released and cross-seed pairs stopped.
        _event_bus: The bus ``TorrentRemoved`` is emitted on.
        _journal: The destructive journal that records the files that went.
        _clock: The wall clock, in epoch seconds.
        _torrent: The ``torrent`` section: which entries of a shared client are this instance's.
        _library_roots: The configured disks' resolved, composed, case-folded paths.
        _guard_usable: ``False`` when the disk list is empty or holds a path that is not absolute: every
            entry's files are then kept.
        _entry_tracker: Resolves the tracker an entry runs on.
        _footprints: The entries' footprints, their files asked of the client once per removal.
    """

    def __init__(
        self,
        config: Config,
        client: _RemovableTorrentClient,
        store: AcquireStore,
        event_bus: EventBus,
        *,
        journal: DestructionPort,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Wire the removal.

        Args:
            config: The loaded configuration; its disks are the library guard, its trackers name the entries.
            client: The download client.
            store: The acquire store.
            event_bus: The bus ``TorrentRemoved`` is emitted on.
            journal: The destructive journal, given by the composition root, that records the files that went.
            clock: The wall clock, in epoch seconds.
        """
        self._client = client
        self._store = store
        self._event_bus = event_bus
        self._journal = journal
        self._clock = clock
        self._config = config
        self._torrent = config.torrent
        self._library_roots = tuple(folded(disk.path) for disk in config.disks)
        # A guard with no disk to compare to, or with a disk that is no absolute path (it would resolve
        # against the working directory), proves nothing: it fails CLOSED and keeps every file.
        self._guard_usable = bool(config.disks) and all(
            str(disk.path) not in ("", ".") and disk.path.is_absolute() for disk in config.disks
        )
        if not self._guard_usable:
            log.error("app.trackers.removal.guard_unusable", disks=len(config.disks))
        self._entry_tracker = EntryTracker(config)
        self._footprints = FileFootprints(client)

    def remove(self, info_hash: str, delete_files: bool, actor: str) -> Removal:
        """Remove the entry and its siblings from the client.

        Steps (DESIGN § 2.6): the siblings are every entry of this instance with the same rooted
        ``content_path`` that the client lists with the same files; the files stay for each reason of
        :meth:`_kept_because`; the client deletes each sibling, the shared files once and with the asked
        entry, last; the files' deletion is journaled before the call, and closed after it;
        each obligation of an entry that left is released ``removedHere``, stamped broken first when it was
        still owed, and each pair it was the cross-seed of is stopped; ``TorrentRemoved`` is emitted for each
        entry. A client failure once a sibling has left
        ends the loop: the answer names what left, the asked entry absent from ``removed``.

        Args:
            info_hash: The asked entry's hash, in any letter case.
            delete_files: Whether the entries' files leave the disk with them.
            actor: Who asked, recorded in the destructive journal.

        Returns:
            The entries that left, the trackers released, the entries whose files were kept.

        Raises:
            DownloadNotFound: When the client holds no entry of this instance with that hash.
            ApiError: Or another of ``TORRENT_LISTING_ERRORS``, when the client fails before any entry left.
        """
        wanted = info_hash.lower()
        self._footprints = FileFootprints(self._client)
        # The WHOLE client: a scoped client's own listing leaves the other instances' entries out, and one of
        # them on the same files must keep them. Only this instance's entries are found and removed.
        listed = list_whole(self._client)
        entries = {item.hash.lower(): item for item in own_entries(listed, self._torrent)}
        asked = entries.get(wanted)
        if asked is None:
            raise DownloadNotFound(wanted)

        # A rootless entry's content path is its save folder, which unrelated torrents share: it has no
        # sibling by path. Neither is a rootless entry anyone else's sibling. And a shared content path
        # alone proves nothing: a rootless torrent still downloading has the client's temp folder for
        # content path. A sibling lists the same files; unsure, the asked entry leaves alone.
        siblings = (
            []
            if asked.content_path is None or is_rootless(asked)
            else [
                item
                for hash_, item in entries.items()
                if hash_ != wanted
                and item.content_path == asked.content_path
                and not is_rootless(item)
                and self._footprints.same_files(asked, item)
            ]
        )
        # The asked entry goes last: it carries the shared files, so a failure before it leaves every
        # entry still pointing at files that exist.
        ordered = [*siblings, asked]

        # Decided once for the shared files: the siblings are the same files, so whatever keeps them for
        # one keeps them for all, and the answer says so for all.
        because = self._kept_because(asked, ordered, listed) if delete_files else ()
        files_kept = [item.hash.lower() for item in ordered] if because else []
        # The last entry (the asked one) carries the files, once.
        carrier = ordered[-1] if delete_files and not because else None

        removed: list[str] = []
        released_on: list[str] = []
        for item in ordered:
            item_hash = item.hash.lower()
            gone = item.content_path or Path(item.save_path)
            detail = f"{DOWNLOAD_DETAIL}{item.name}"
            if item is carrier:
                # The intent BEFORE the call: a stop while the client deletes leaves the trace of an act begun.
                self._journal.record(op=OP_DELETE, path=gone, actor=actor, detail=f"{INTENT_PREFIX}{detail}")
            try:
                self._client.delete(item.hash, delete_files=item is carrier)
            except TORRENT_LISTING_ERRORS as exc:
                if item is carrier:
                    # The client may have acted before it raised: what was destroyed is not known.
                    self._journal.record(op=OP_DELETE, path=gone, actor=actor, detail=f"{UNKNOWN_PREFIX}{detail}")
                if not removed:
                    raise
                # Siblings have left: the answer names them, the asked entry absent from it, rather than a
                # refusal that hides what was done. The type only: a connection error's text carries the URL.
                log.error(
                    "app.trackers.removal.partial", info_hash=wanted, removed=len(removed), error=type(exc).__name__
                )
                break
            removed.append(item_hash)
            if item is carrier:
                self._journal.record(op=OP_DELETE, path=gone, actor=actor, detail=detail)
            released_on.extend(
                release_entry(
                    item_hash,
                    self._entry_tracker.of(item),
                    store=self._store,
                    event_bus=self._event_bus,
                    clock=self._clock,
                    economies=tracker_economies(self._config.tracker.providers),
                    # The operator's removal ends a seeding still owed: the row says it was broken, judged
                    # on what the client said of the entry before it left.
                    breach_owed=True,
                    leaving=leaving_of(item),
                )
            )
            self._end_replacement(item_hash)
            if item.progress < 1.0:
                self._read_removed(item_hash, item.progress)

        kept = [hash_ for hash_ in files_kept if hash_ in removed]
        log.info(
            "app.trackers.removal.removed",
            info_hash=wanted,
            removed=len(removed),
            files_kept=len(kept),
            kept_because=list(because),
            released_on=sorted(set(released_on)),
        )
        return Removal(
            removed=tuple(removed),
            released_on=tuple(dict.fromkeys(released_on)),
            files_kept=tuple(kept),
            files_kept_because=because if kept else (),
        )

    def _read_removed(self, info_hash: str, progress: float) -> None:
        """Write that a download removed here, short of its end, is no longer in the client, fail-soft.

        The watcher proves a removal by two answers a minute apart; this one needs no proof, and until then every
        screen said the download still ran. The request itself is left as it is: the engine searches it again by
        itself once its reconciliation confirms the removal.

        Args:
            info_hash: The removed entry's lower-case hash.
            progress: How far it was, ``0.0`` to ``1.0``.
        """
        now = int(self._clock())
        try:
            self._store.download_readings.settle(
                [DownloadReading(info_hash, progress=progress, answered_at=now, missed_at=now, removed_at=now)]
            )
            # The first of the reconciliation's two readings: the watcher, which sees no change, would not write it.
            self._store.watch.set_marks(ABSENT_SINCE, {info_hash: float(now)})
        except Exception as exc:  # noqa: BLE001 — fail-soft: the removal is done
            log.error("app.trackers.removal.reading_failed", info_hash=info_hash, error=type(exc).__name__)

    def _end_replacement(self, info_hash: str) -> None:
        """End the replacement whose film want holds a removed entry, fail-soft (row 1012).

        The torrent the replacement was fetching left the client by the operator's gesture: the replacement
        ends with it, in one statement after the settlement (the client's delete has no acquire transaction).
        A reswitch of a dead grab is no end: it settles through the same release, never through this.

        Args:
            info_hash: The removed entry's lower-case hash.
        """
        try:
            ended = self._store.follow.end_replacements_of([info_hash])
        except Exception as exc:  # noqa: BLE001 — fail-soft: the removal is done
            log.error("app.trackers.removal.replacement_end_failed", info_hash=info_hash, error=type(exc).__name__)
            return
        if ended:
            log.info("app.trackers.removal.replacement_ended", info_hash=info_hash, followed_ids=ended)

    def _kept_because(
        self, asked: TorrentItem, ordered: Sequence[TorrentItem], listed: Sequence[TorrentItem]
    ) -> tuple[KeptBecause, ...]:
        """Name every reason the leaving entries' files must stay.

        Args:
            asked: The asked entry, whose files are the ones deletion would take.
            ordered: Every entry leaving.
            listed: Every entry the client holds, whoever's.

        Returns:
            The reasons, each once, in :data:`_REASONS`' order; empty when the files may go.
        """
        reasons: set[KeptBecause] = set()
        if any(self._under_library(item) for item in ordered):
            reasons.add("library")
        if self._footprints.held_elsewhere(asked, (item.hash.lower() for item in ordered), listed):
            reasons.add("shared")
        if self._outside_sandbox(asked):
            reasons.add("outsideSandbox")
        return tuple(reason for reason in _REASONS if reason in reasons)

    def _outside_sandbox(self, item: TorrentItem) -> bool:
        """Say whether, in a sandbox, *item*'s files are outside its own marked roots (a no-op in prod).

        As the preprod purge's guard: under a marked, mounted root, and not a root itself. An unknown
        environment or location fails closed.

        Args:
            item: The entry whose files deletion would take.

        Returns:
            ``True`` when the files must stay.
        """
        try:
            env = current_environment()
            if not is_sandboxed(env):
                return False
            location = item.content_path or (Path(item.save_path) if item.save_path else None)
            if location is None:
                raise SandboxGuardError("no location known")
            assert_within_sandbox(self._config, location, env)
            real = Path(os.path.realpath(location))
            if any(real == Path(os.path.realpath(root)) for root in sandbox_roots(self._config)):
                raise SandboxGuardError(f"{location} is a sandbox root itself")
        except (EnvironmentSettingError, SandboxGuardError, OSError) as exc:
            log.warning("app.trackers.removal.outside_sandbox", info_hash=item.hash, reason=str(exc))
            return True
        return False

    def _under_library(self, item: TorrentItem) -> bool:
        """Say whether deleting *item*'s files could touch a library disk.

        The guard keeps the files whenever it cannot prove they sit outside the library: a content path or
        a save directory that is a library root, below one or above one, no location known, or no usable
        disk list.

        Args:
            item: A client entry.

        Returns:
            ``True`` when its files must be kept.
        """
        if not self._guard_usable:
            return True
        locations = [item.content_path] if item.content_path is not None else []
        if item.save_path:
            locations.append(Path(item.save_path))
        if not locations:
            return True
        return any(overlaps(location, root) for location in locations for root in self._library_roots)
