"""« Retirer de qBittorrent »: remove a client entry and its siblings (K5 DESIGN § 2.6, E6).

The operator's own gesture on a torrent's entry. A cross-seed is the same files under another entry, so
the entries the client lists with the same files under the asked entry's ``content_path`` leave together.
A shared path alone proves nothing (a multi-file torrent with no root folder has its save folder, or the
client's temp folder while it downloads, for content path), so when the lists are unknown it leaves alone. The
files stay, and the answer says why, when they sit under a configured library disk (O-14 A), when an
entry that stays in the client (of this instance or another) holds any of them, or, in a sandbox, when
they are outside its own marked roots. In a shared client only this instance's entries are removed.
Each obligation of the entries that left is released ``removedHere`` at the gesture, never breached; the
answer names the trackers whose obligation was still running. A cross-seed pair whose entry left is
stopped ``removed``, without an exclusion.
"""

from __future__ import annotations

import os
import time
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final, Literal, Protocol

from personalscraper.acquire.events import SeedObligationReleased, TorrentRemoved
from personalscraper.api.torrent import TORRENT_LISTING_ERRORS
from personalscraper.app.errors import AppNotFound, AppUnavailable, RefusalCode
from personalscraper.app.trackers.entries import own_entries
from personalscraper.app.trackers.entry_tracker import EntryTracker
from personalscraper.conf.environment import EnvironmentSettingError, current_environment, is_sandboxed
from personalscraper.conf.sandbox_guard import SandboxGuardError, assert_within_sandbox, sandbox_roots
from personalscraper.indexer.destructive_journal import OP_DELETE, record_destruction
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.domain import CrossSeedStopCause
    from personalscraper.api.torrent._base import TorrentItem
    from personalscraper.api.torrent._contracts import TorrentController, TorrentLister
    from personalscraper.conf.models.config import Config
    from personalscraper.core.event_bus import EventBus

    class _RemovableTorrentClient(TorrentLister, TorrentController, Protocol):
        """The client capabilities the removal needs: list the entries, delete one."""


log = get_logger("app.trackers.removal")

#: The reason the released obligations and the emitted events carry.
_REMOVED_HERE: Final = "removedHere"

#: Why files were kept although deletion was asked: under a library disk (O-14 A), held by an entry that
#: stays in the client, or outside a sandbox's own marked roots.
type KeptBecause = Literal["library", "shared", "outsideSandbox"]

#: The order the reasons are said in.
_REASONS: Final[tuple[KeptBecause, ...]] = ("library", "shared", "outsideSandbox")

#: A footprint no location bounds: it overlaps every other.
_ANYWHERE: Final = ("/",)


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


def _folded(path: Path) -> str:
    """Return *path* made comparable to a library root: resolved, Unicode-composed and case-folded.

    The filesystem is case-insensitive, macOS and NTFS reach one accented folder under a composed (NFC)
    or a decomposed (NFD) name, and a guard errs towards keeping files: two paths that differ only by
    letter case or by Unicode form are the same path here.

    Args:
        path: A path, existing or not.

    Returns:
        Its resolved text, composed and case-folded.
    """
    composed = unicodedata.normalize("NFC", str(path.resolve()))
    return unicodedata.normalize("NFC", composed.casefold())


def _is_inside(inner: str, outer: str) -> bool:
    """Say whether the folded path *inner* is *outer* or sits below it.

    Args:
        inner: A folded path.
        outer: A folded path.

    Returns:
        ``True`` when *inner* is *outer* or a descendant of it.
    """
    return inner == outer or inner.startswith(outer.rstrip("/") + "/")


def _overlaps(path: Path, root: str) -> bool:
    """Say whether deleting *path* could touch the library disk *root*.

    It does when the path is the root or below it (library media), and when the root is below the path
    (a folder that holds a disk).

    Args:
        path: The path to place.
        root: A folded library root.

    Returns:
        ``True`` when either contains the other.
    """
    folded = _folded(path)
    return _is_inside(folded, root) or _is_inside(root, folded)


def _overlap(one: Sequence[str], other: Sequence[str]) -> bool:
    """Say whether two footprints share a path: one of either is the other's, inside it, or above it.

    Args:
        one: Folded paths.
        other: Folded paths.

    Returns:
        ``True`` when deleting the one could touch the other.
    """
    return any(_is_inside(a, b) or _is_inside(b, a) for a in one for b in other)


def _is_rootless(item: TorrentItem) -> bool:
    """Say whether a torrent's content path is its save folder (a multi-file torrent with no root folder).

    Args:
        item: A client entry.

    Returns:
        ``True`` when the content path, folded, is the save path.
    """
    return (
        item.content_path is not None
        and bool(item.save_path)
        and _folded(item.content_path) == _folded(Path(item.save_path))
    )


def client_unavailable() -> AppUnavailable:
    """Build the refusal of what no download client can carry out.

    Returns:
        ``download.client_unavailable``.
    """
    return AppUnavailable("The download client did not answer.", code=RefusalCode.DOWNLOAD_CLIENT_UNAVAILABLE)


def release_entry(
    info_hash: str,
    tracker: str | None,
    *,
    store: AcquireStore,
    event_bus: EventBus,
    clock: Callable[[], float],
    cause: CrossSeedStopCause = "removed",
) -> list[str]:
    """Settle what follows an entry the application has just removed from the client, fail-soft.

    Its obligations are released ``removedHere``, the pairs it was the cross-seed of are stopped *cause*,
    its hash is marked gone and ``TorrentRemoved`` is emitted.

    Args:
        info_hash: The removed entry's lower-case hash.
        tracker: The tracker the entry ran on, ``None`` when unknown.
        store: The acquire store.
        event_bus: The bus the events are emitted on.
        clock: The wall clock, in epoch seconds.
        cause: Why the pairs stop.

    Returns:
        The tracker of each running obligation released (:func:`release_obligations`).
    """
    released = release_obligations(info_hash, store=store, event_bus=event_bus, clock=clock)
    _stop_pairs(info_hash, cause, store=store, clock=clock)
    # The mark is claimed so the reconcile pass that later sees this hash gone does not announce
    # it a second time, as « goneFromClient », for a removal the application made.
    _claim_gone(info_hash, store=store)
    event_bus.emit(TorrentRemoved(info_hash=info_hash, tracker=tracker, by=_REMOVED_HERE))
    return released


def _stop_pairs(info_hash: str, cause: CrossSeedStopCause, *, store: AcquireStore, clock: Callable[[], float]) -> None:
    """Stop the running pairs whose cross-seed was the removed entry, fail-soft.

    Nothing is excluded here: removing a torrent is no refusal of a tracker.

    Args:
        info_hash: The removed entry's lower-case hash.
        cause: Why they stop.
        store: The acquire store.
        clock: The wall clock, in epoch seconds.
    """
    try:
        for pair in store.cross_seed_pairs.by_entry(info_hash):
            store.cross_seed_pairs.stop(pair.source_hash, pair.tracker, cause, clock())
    except Exception as exc:  # noqa: BLE001 — fail-soft: the removal is done
        log.error("app.trackers.removal.pair_stop_failed", info_hash=info_hash, error=str(exc))


def _claim_gone(info_hash: str, *, store: AcquireStore) -> None:
    """Mark a removed hash as announced gone, fail-soft: the removal itself is done.

    Args:
        info_hash: The removed entry's lower-case hash.
        store: The acquire store.
    """
    try:
        store.download_marks.try_mark_gone(info_hash)
    except Exception as exc:  # noqa: BLE001 — fail-soft: an advisory mark never undoes a removal
        log.warning("app.trackers.removal.gone_mark_failed", info_hash=info_hash, error=str(exc))


def release_obligations(
    info_hash: str, *, store: AcquireStore, event_bus: EventBus, clock: Callable[[], float]
) -> list[str]:
    """Release the obligations of one removed entry, fail-soft.

    The entry has left: a store fault is logged, and the sweep releases ``goneFromClient`` what this
    could not.

    Args:
        info_hash: The removed entry's lower-case hash.
        store: The acquire store.
        event_bus: The bus ``SeedObligationReleased`` is emitted on.
        clock: The wall clock, in epoch seconds.

    Returns:
        The tracker of each obligation this call released while it was still running (neither met nor
        broken). Each one released is announced by ``SeedObligationReleased`` once stored; an
        obligation already released stays so and is not announced.
    """
    try:
        return _release_unsafe(info_hash, store=store, event_bus=event_bus, clock=clock)
    except Exception as exc:  # noqa: BLE001 — fail-soft: the removal is done; the sweep is the fallback
        log.error("app.trackers.removal.release_failed", info_hash=info_hash, error=str(exc))
        return []


def _release_unsafe(
    info_hash: str, *, store: AcquireStore, event_bus: EventBus, clock: Callable[[], float]
) -> list[str]:
    """Release the obligations of one removed entry, letting a store fault through.

    Args:
        info_hash: The removed entry's lower-case hash.
        store: The acquire store.
        event_bus: The bus ``SeedObligationReleased`` is emitted on.
        clock: The wall clock, in epoch seconds.

    Returns:
        The trackers of the running obligations released.
    """
    now = int(clock())
    released: list[str] = []
    for obligation in store.seed.list_unreleased():
        if obligation.info_hash.lower() != info_hash or obligation.id is None:
            continue
        if store.seed.release(obligation.id, now, _REMOVED_HERE):
            if obligation.satisfied_at is None and obligation.breached_at is None:
                released.append(obligation.source_tracker)
            # After the write: the push says « released » only of an obligation that is.
            event_bus.emit(
                SeedObligationReleased(
                    info_hash=info_hash, source_tracker=obligation.source_tracker, released_by=_REMOVED_HERE
                )
            )
    return released


class DownloadRemoval:
    """Removes a client entry and its siblings, keeping every file under a library disk.

    Attributes:
        _client: The download client, listed and deleted from.
        _store: The acquire store whose running obligations are released and cross-seed pairs stopped.
        _event_bus: The bus ``TorrentRemoved`` is emitted on.
        _journal_db: The environment's ``app.db``, whose destructive journal records the files that went.
        _clock: The wall clock, in epoch seconds.
        _torrent: The ``torrent`` section: which entries of a shared client are this instance's.
        _library_roots: The configured disks' resolved, composed, case-folded paths.
        _guard_usable: ``False`` when the disk list is empty or holds a path that is not absolute: every
            entry's files are then kept.
        _entry_tracker: Resolves the tracker an entry runs on.
        _listings: The files the client listed for each entry, asked once per removal.
    """

    def __init__(
        self,
        config: Config,
        client: _RemovableTorrentClient,
        store: AcquireStore,
        event_bus: EventBus,
        *,
        journal_db: Path,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Wire the removal.

        Args:
            config: The loaded configuration; its disks are the library guard, its trackers name the entries.
            client: The download client.
            store: The acquire store.
            event_bus: The bus ``TorrentRemoved`` is emitted on.
            journal_db: Absolute path of ``app.db``, whose destructive journal records the deletions.
            clock: The wall clock, in epoch seconds.
        """
        self._client = client
        self._store = store
        self._event_bus = event_bus
        self._journal_db = journal_db
        self._clock = clock
        self._config = config
        self._torrent = config.torrent
        self._library_roots = tuple(_folded(disk.path) for disk in config.disks)
        # A guard with no disk to compare to, or with a disk that is no absolute path (it would resolve
        # against the working directory), proves nothing: it fails CLOSED and keeps every file.
        self._guard_usable = bool(config.disks) and all(
            str(disk.path) not in ("", ".") and disk.path.is_absolute() for disk in config.disks
        )
        if not self._guard_usable:
            log.error("app.trackers.removal.guard_unusable", disks=len(config.disks))
        self._entry_tracker = EntryTracker(config)
        self._listings: dict[str, tuple[tuple[str, int], ...]] = {}

    def remove(self, info_hash: str, delete_files: bool, actor: str) -> Removal:
        """Remove the entry and its siblings from the client.

        Steps (DESIGN § 2.6): the siblings are every entry of this instance with the same rooted
        ``content_path`` that the client lists with the same files; the files stay for each reason of
        :meth:`_kept_because`; the client deletes each sibling, the shared files once and with the asked
        entry, last; the files that went are journaled;
        each obligation of an entry that left is released ``removedHere`` and each pair it was the cross-seed
        of is stopped; ``TorrentRemoved`` is emitted for each entry. A client failure once a sibling has left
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
        self._listings = {}
        listed = self._client.get_by_hashes(self._client.get_all_hashes())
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
            if asked.content_path is None or _is_rootless(asked)
            else [
                item
                for hash_, item in entries.items()
                if hash_ != wanted
                and item.content_path == asked.content_path
                and not _is_rootless(item)
                and self._same_files(asked, item)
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
            try:
                self._client.delete(item.hash, delete_files=item is carrier)
            except TORRENT_LISTING_ERRORS as exc:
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
                record_destruction(
                    self._journal_db,
                    op=OP_DELETE,
                    path=item.content_path or Path(item.save_path),
                    actor=actor,
                    detail=f"Removed from the download client with its files: {item.name}",
                )
            released_on.extend(
                release_entry(
                    item_hash,
                    self._entry_tracker.of(item),
                    store=self._store,
                    event_bus=self._event_bus,
                    clock=self._clock,
                )
            )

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
        leaving = {item.hash.lower() for item in ordered}
        footprint = self._footprint(asked)
        # The client lists a rootless entry's files only when its folder could touch ours: one call each.
        if any(
            _overlap(footprint, self._footprint(item, listing=False)) and _overlap(footprint, self._footprint(item))
            for item in listed
            if item.hash.lower() not in leaving
        ):
            reasons.add("shared")
        if self._outside_sandbox(asked):
            reasons.add("outsideSandbox")
        return tuple(reason for reason in _REASONS if reason in reasons)

    def _footprint(self, item: TorrentItem, *, listing: bool = True) -> tuple[str, ...]:
        """Return the folded paths deleting *item*'s files would touch.

        A rooted entry's content path; a rootless one's own files, listed by the client when it can, else
        its whole save folder; an entry with no known location, everywhere. Unsure is wide: wider keeps.

        Args:
            item: A client entry.
            listing: ``False`` takes a rootless entry's whole folder without asking the client its files.

        Returns:
            Folded paths.
        """
        if item.content_path is None:
            return (_folded(Path(item.save_path)),) if item.save_path else _ANYWHERE
        if not _is_rootless(item):
            return (_folded(item.content_path),)
        folder = Path(item.save_path)
        names = self._files_of(item.hash) if listing else []
        if not names:
            return (_folded(folder),)
        return tuple(_folded(folder / name) for name in names)

    def _same_files(self, one: TorrentItem, other: TorrentItem) -> bool:
        """Say whether the client lists the same files, of the same sizes, for two entries.

        Args:
            one: A client entry.
            other: Another.

        Returns:
            ``True`` only when both lists are known, non-empty and equal.
        """
        listed = self._listing(one.hash)
        return bool(listed) and listed == self._listing(other.hash)

    def _files_of(self, info_hash: str) -> list[str]:
        """List an entry's files, relative to its save folder, when the client can say them.

        Args:
            info_hash: The entry's hash.

        Returns:
            The relative paths; empty when the client lists no files or does not answer.
        """
        return [name for name, _size in self._listing(info_hash)]

    def _listing(self, info_hash: str) -> tuple[tuple[str, int], ...]:
        """Ask the client an entry's files once per removal, through its ``list_files`` when it has one.

        Args:
            info_hash: The entry's hash.

        Returns:
            Its ``(relative path, size)`` pairs, sorted; empty when the client lists no files or does not
            answer.
        """
        key = info_hash.lower()
        if key not in self._listings:
            self._listings[key] = self._ask_files(info_hash)
        return self._listings[key]

    def _ask_files(self, info_hash: str) -> tuple[tuple[str, int], ...]:
        """Ask the client an entry's files.

        Args:
            info_hash: The entry's hash.

        Returns:
            The sorted ``(relative path, size)`` pairs; empty when the client lists none or does not answer.
        """
        list_files = getattr(self._client, "list_files", None)
        if list_files is None:
            return ()
        try:
            return tuple(sorted((str(name), int(size)) for name, size in list_files(info_hash)))
        except Exception as exc:  # noqa: BLE001 — fail-safe: an unlisted entry is judged as unknown
            log.warning("app.trackers.removal.files_unlisted", info_hash=info_hash, error=type(exc).__name__)
            return ()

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
        return any(_overlaps(location, root) for location in locations for root in self._library_roots)
