"""The trackers' acts for a signed-in actor (K5 DESIGN § 2.1; § 18, DOIT-13, NE-DOIT-PAS-1).

Each method authorises its actor against its operation, then asks the read models or the removal
under it; none calls a tracker.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from contextlib import AbstractContextManager, closing
from typing import TYPE_CHECKING

from personalscraper.acquire.events import BrokenObligationSeen
from personalscraper.api.torrent import TORRENT_LISTING_ERRORS
from personalscraper.app.accounts.authorise import requires
from personalscraper.app.errors import AppNotFound, AppUnavailable, RefusalCode
from personalscraper.app.trackers.media_cross_seed import MediaCrossSeedSheet
from personalscraper.app.trackers.removal import DownloadRemoval, client_unavailable
from personalscraper.app.tunnels.shared_reading import SharedReading
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.app.accounts.actor import Actor
    from personalscraper.app.library.identity import MediaKind
    from personalscraper.app.trackers.downloads import Downloads, DownloadsRead
    from personalscraper.app.trackers.ledger import LedgerRead, TrackerLedger
    from personalscraper.app.trackers.media_cross_seed import MediaCrossSeedRead
    from personalscraper.app.trackers.model import BrokenObligation, Tracker
    from personalscraper.app.trackers.obligations import Obligation, ObligationsRead
    from personalscraper.app.trackers.removal import Removal, _RemovableTorrentClient
    from personalscraper.app.trackers.roster import TrackerRoster
    from personalscraper.conf.models.config import Config
    from personalscraper.core.destruction_port import DestructionPort
    from personalscraper.core.event_bus import EventBus
    from personalscraper.core.identity import MediaRef

    #: Borrows the download client for a removal; yields ``None`` when none is configured.
    type RemovalSession = Callable[[], AbstractContextManager[_RemovableTorrentClient | None]]

__all__ = ["DownloadService", "TrackerService"]

log = get_logger("app.trackers.service")


class TrackerService:
    """``readTrackers``, ``readTrackerLedger`` and ``markBrokenObligationSeen``."""

    def __init__(
        self,
        roster: TrackerRoster,
        ledger: LedgerRead,
        *,
        bus: EventBus,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Wire the acts.

        Args:
            roster: Reads the configured trackers and marks their broken obligations.
            ledger: Reads what a tracker's account moves day by day.
            bus: The process's bus, where an obligation newly marked seen is published.
            clock: Unix epoch seconds now, which dates a seen mark and a ledger.
        """
        self._roster = roster
        self._ledger = ledger
        self._bus = bus
        self._clock = clock

    @requires("readTrackers")
    def read(self, actor: Actor) -> tuple[Tracker, ...]:
        """Read every configured tracker.

        Args:
            actor: Who asks; needs ``trackers.view``.

        Returns:
            The trackers, in the configuration's order.
        """
        return self._roster.read()

    @requires("readTrackerLedger")
    def read_ledger(self, actor: Actor, tracker: str) -> TrackerLedger:
        """Read what a tracker's account moves day by day, and its room before each threshold.

        Args:
            actor: Who asks; needs ``trackers.view``.
            tracker: The tracker's configured name.

        Returns:
            The ledger, over the last :data:`~personalscraper.app.trackers.ledger.LEDGER_DAYS` days.

        Raises:
            AppNotFound: ``tracker.not_found``, the configuration names no such tracker.
        """
        ledger = self._ledger.read(tracker, self._clock())
        if ledger is None:
            raise AppNotFound("The configuration names no such tracker.", code=RefusalCode.TRACKER_NOT_FOUND)
        return ledger

    @requires("markBrokenObligationSeen")
    def mark_broken_obligation_seen(self, actor: Actor, tracker: str, info_hash: str) -> BrokenObligation:
        """Mark one broken obligation of a tracker seen.

        Args:
            actor: Who asks; needs ``trackers.control``.
            tracker: The tracker's configured name.
            info_hash: The torrent the obligation was owed on.

        Returns:
            The broken obligation as it now reads, marked seen.

        Raises:
            AppNotFound: ``tracker.broken_obligation_not_found``.
        """
        found = self._roster.mark_seen(tracker, info_hash, int(self._clock()))
        if found is None:
            raise AppNotFound(
                "That tracker has no broken obligation on that torrent.",
                code=RefusalCode.TRACKER_BROKEN_OBLIGATION_NOT_FOUND,
            )
        broken, marked = found
        if marked:
            self._bus.emit(BrokenObligationSeen(info_hash=broken.info_hash, source_tracker=tracker))
        return broken


class DownloadService:
    """``readDownloads``, ``readObligations``, ``readMediaCrossSeed`` and ``removeDownload``."""

    def __init__(
        self,
        downloads: DownloadsRead,
        obligations: ObligationsRead,
        media_cross_seed: MediaCrossSeedRead,
        *,
        config: Config,
        session: RemovalSession,
        open_store: Callable[[], AcquireStore],
        event_bus: EventBus,
        journal: DestructionPort,
    ) -> None:
        """Wire the acts.

        Args:
            downloads: Reads the client's entries.
            obligations: Reads the seed obligations.
            media_cross_seed: Reads the cross-seed of a medium's torrents.
            config: The loaded configuration, which the removal guards the library by.
            session: Borrows the download client for one removal.
            open_store: Opens ``acquire.db`` for one removal; the store is closed after it.
            event_bus: The bus the removal's events are emitted on.
            journal: The destructive journal, given by the composition root, that records the files that went.
        """
        self._downloads = downloads
        self._listing: SharedReading[Downloads] = SharedReading()
        self._obligations = obligations
        self._media_cross_seed = media_cross_seed
        self._config = config
        self._session = session
        self._open_store = open_store
        self._event_bus = event_bus
        self._journal = journal

    @requires("readDownloads")
    def read(self, actor: Actor) -> Downloads:
        """Read every entry of the download client.

        Args:
            actor: Who asks; needs ``trackers.view``.

        Returns:
            The entries, ``client_available`` false and none when no client answers.
        """
        # ONE KEY FOR EVERY ACCOUNT: the listing takes none, and each one's right is checked before it joins. A
        # listing that came to depend on the reader would key on what it depends on.
        return self._listing.read(None, self._downloads.read)

    @requires("readObligations")
    def read_obligations(self, actor: Actor) -> tuple[Obligation, ...]:
        """Read every seed obligation.

        Args:
            actor: Who asks; needs ``trackers.view``.

        Returns:
            The obligations, newest first.
        """
        return self._obligations.read()

    @requires("readMediaCrossSeed")
    def read_media_cross_seed(self, actor: Actor, ref: MediaRef, kind: MediaKind | None = None) -> MediaCrossSeedSheet:
        """Read the cross-seed of a medium's torrents.

        Args:
            actor: Who asks; needs ``trackers.view``.
            ref: The medium, by the id it is asked with.
            kind: ``"movie"`` or ``"show"`` when the caller knows it: a torrent known to carry the other
                kind of medium under that id is not this medium's.

        Returns:
            Its origin torrents in the client with their pairs, empty when it has none; no torrent and
            ``client_off`` true when the active client is switched off or none is configured.

        Raises:
            AppUnavailable: ``download.client_unavailable``, the enabled client does not answer.
        """
        origins = self._media_cross_seed.read(ref, kind)
        if origins is None:
            if self._config.torrent.client_off():
                return MediaCrossSeedSheet((), client_off=True)
            raise client_unavailable()
        return MediaCrossSeedSheet(origins)

    @requires("removeDownload")
    def remove(self, actor: Actor, info_hash: str, delete_files: bool) -> Removal:
        """Remove an entry and its siblings from the download client.

        Args:
            actor: Who asks; needs ``trackers.control``.
            info_hash: The entry's hash.
            delete_files: Whether the files leave the disk with it.

        Returns:
            What the removal did.

        Raises:
            DownloadNotFound: ``download.not_found``, no entry of this instance holds that hash.
            AppUnavailable: ``download.client_unavailable``, no client is configured or it does not answer;
                ``library.obligations_unreadable``, no sweep has read the client against this store yet.
        """
        try:
            with self._session() as client:
                if client is None:
                    raise client_unavailable()
                with closing(self._open_store()) as store:
                    if not store.compared:
                        # Put back from a backup: the confirmation could not say what this torrent still owes.
                        raise AppUnavailable(
                            "The store was not read against the download client since it was put here.",
                            code=RefusalCode.LIBRARY_OBLIGATIONS_UNREADABLE,
                        )
                    removal = DownloadRemoval(self._config, client, store, self._event_bus, journal=self._journal)
                    return removal.remove(info_hash, delete_files, f"web:{actor.account_id}")
        except TORRENT_LISTING_ERRORS as exc:
            # The type only: a connection error's text carries the client's URL.
            log.warning("app.trackers.service.client_unavailable", error=type(exc).__name__)
            raise client_unavailable() from None
