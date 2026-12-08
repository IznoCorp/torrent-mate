"""The cross-seed's gestures: cut a pair, exclude it or its title, undo, a switch's stop (K6 DESIGN § 2.8).

A cut removes the cross-seed's own client entry, never its files: they are the origin's, which is never
touched. What follows the removal is « Retirer de qBittorrent »'s own code
(:mod:`personalscraper.app.trackers.removal`). Every cut excludes its pair, a title's too: an undo of the
title lifts the title, and the pair exclusions of the torrent it is asked from only.

A tracker's ``cross_seed`` switch turned off with ``stopRunningCrossSeeds`` stops its running pairs as a
cut does, cause ``switch``, with no exclusion: the switch back on makes them searchable.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Collection, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

from personalscraper.api.torrent import TORRENT_LISTING_ERRORS
from personalscraper.app.accounts.authorise import requires
from personalscraper.app.errors import AppBadRequest, AppConflict, RefusalCode
from personalscraper.app.trackers.entries import own_entries
from personalscraper.app.trackers.entry_tracker import EntryTracker
from personalscraper.app.trackers.removal import (
    DownloadNotFound,
    client_unavailable,
    release_entry,
    release_obligations,
)
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.domain import CrossSeedPair, CrossSeedStopCause
    from personalscraper.acquire.title_ids import TitleIds
    from personalscraper.api.torrent._base import TorrentItem
    from personalscraper.app.accounts.actor import Actor
    from personalscraper.app.trackers.removal import _RemovableTorrentClient
    from personalscraper.app.trackers.service import RemovalSession
    from personalscraper.conf.models.config import Config
    from personalscraper.core.event_bus import EventBus

__all__ = ["CrossSeedService", "Cut", "Exclusion"]

log = get_logger("app.trackers.cross_seed")


@dataclass(frozen=True)
class Cut:
    """What a cut did.

    Attributes:
        removed: The hashes of the client entries that left; none when the entry was already gone.
        released: The hashes whose running obligation was released.
    """

    removed: tuple[str, ...]
    released: tuple[str, ...]


@dataclass(frozen=True)
class Exclusion:
    """An exclusion as it reads after a gesture.

    Attributes:
        info_hash: The origin's hash.
        tracker: The pair's tracker, ``None`` for the whole title.
        excluded: Whether it is now excluded.
    """

    info_hash: str
    tracker: str | None
    excluded: bool


@dataclass(frozen=True)
class _Origin:
    """The origin a gesture is asked on, with what the gesture reads and writes.

    Attributes:
        info_hash: The origin's lower-case hash.
        client: The download client.
        entries: This instance's entries of the client, by lower-case hash.
        store: The open acquire store.
    """

    info_hash: str
    client: _RemovableTorrentClient
    entries: dict[str, TorrentItem]
    store: AcquireStore


class CrossSeedService:
    """``cutCrossSeed``, the two exclusions, and ``updateConfigurationFile``'s stop of the running pairs."""

    def __init__(
        self,
        *,
        config: Config,
        session: RemovalSession,
        open_store: Callable[[], AcquireStore],
        event_bus: EventBus,
        title_ids: Callable[[AcquireStore], TitleIds],
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Wire the gestures.

        Args:
            config: The loaded configuration: its trackers, and which entries of a shared client are ours.
            session: Borrows the download client for one gesture.
            open_store: Opens ``acquire.db`` for one gesture; the store is closed after it.
            event_bus: The bus a cut's events are emitted on.
            title_ids: What names a torrent's title, over the gesture's open store.
            clock: The wall clock, in epoch seconds.
        """
        self._config = config
        self._session = session
        self._open_store = open_store
        self._event_bus = event_bus
        self._title_ids = title_ids
        self._clock = clock
        self._entry_tracker = EntryTracker(config)

    @requires("cutCrossSeed")
    def cut(self, actor: Actor, info_hash: str, tracker: str) -> Cut:
        """Cut one running cross-seed and exclude its pair.

        The entry is removed without its files, its obligation released and the pair stopped ``removed``.
        An entry already gone is cut all the same.

        Args:
            actor: Who asks; needs ``trackers.control``.
            info_hash: The origin's hash, in any letter case.
            tracker: The other tracker the pair names.

        Returns:
            What left and what was released.

        Raises:
            DownloadNotFound: ``download.not_found``, the client holds no such origin.
            AppConflict: ``cross_seed.not_running``, the pair does not run.
            AppUnavailable: ``download.client_unavailable``; the exclusion is then as it was.
        """
        with self._origin(info_hash) as origin:
            pairs = origin.store.cross_seed_pairs
            pair = pairs.get(origin.info_hash, tracker)
            if pair is None or pair.state != "active":
                raise AppConflict("That cross-seed does not run.", code=RefusalCode.CROSS_SEED_NOT_RUNNING)
            cut = self._cut_pair(origin, pair)
        log.info("app.trackers.cross_seed.cut", info_hash=origin.info_hash, tracker=tracker, actor=actor.account_id)
        return cut

    @requires("writeCrossSeedExclusion")
    def exclude(self, actor: Actor, info_hash: str, tracker: str | None) -> Exclusion:
        """Exclude one pair, or the whole title, from the engine's passes.

        With a tracker, only the exclusion is written: a running cross-seed goes on. With none, the
        title's keys are written, then every running pair of this origin is cut. A client failure before
        any pair is cut puts the title back as it was; after one, the title stays excluded.

        Args:
            actor: Who asks; needs ``trackers.control``.
            info_hash: The origin's hash, in any letter case.
            tracker: One pair's tracker, ``None`` for the whole title.

        Returns:
            The exclusion as it now reads.

        Raises:
            DownloadNotFound: ``download.not_found``, the client holds no such origin.
            AppBadRequest: ``request.invalid``, a tracker neither configured nor holding a pair of this origin.
            AppUnavailable: ``download.client_unavailable``.
        """
        with self._origin(info_hash) as origin:
            if tracker is None:
                self._exclude_title(origin)
            else:
                pairs = origin.store.cross_seed_pairs
                if tracker not in self._config.tracker.providers and pairs.get(origin.info_hash, tracker) is None:
                    raise AppBadRequest("No tracker carries that name.", code=RefusalCode.REQUEST_INVALID)
                pairs.exclude_pair(origin.info_hash, tracker)
        log.info(
            "app.trackers.cross_seed.excluded", info_hash=origin.info_hash, tracker=tracker, actor=actor.account_id
        )
        return Exclusion(info_hash=origin.info_hash, tracker=tracker, excluded=True)

    @requires("undoCrossSeedExclusion")
    def undo(self, actor: Actor, info_hash: str, tracker: str | None) -> Exclusion:
        """Lift an exclusion; no pair's state moves.

        With none for a tracker, the title is lifted and so is every pair exclusion of this origin.

        Args:
            actor: Who asks; needs ``trackers.control``.
            info_hash: The origin's hash, in any letter case.
            tracker: One pair's tracker, ``None`` for the whole title.

        Returns:
            The exclusion as it now reads: a pair under an excluded title stays excluded.

        Raises:
            DownloadNotFound: ``download.not_found``, the client holds no such origin.
            AppUnavailable: ``download.client_unavailable``.
        """
        with self._origin(info_hash) as origin:
            pairs = origin.store.cross_seed_pairs
            keys = self._title_ids(origin.store).keys_of(origin.info_hash)
            if tracker is None:
                pairs.undo_title(keys)
                stored = (pair.tracker for pair in pairs.of_source(origin.info_hash))
                for name in {*self._config.tracker.providers, *stored}:
                    pairs.undo_pair(origin.info_hash, name)
                excluded = False
            else:
                pairs.undo_pair(origin.info_hash, tracker)
                excluded = pairs.is_excluded(origin.info_hash, tracker, keys)
        log.info("app.trackers.cross_seed.undone", info_hash=origin.info_hash, tracker=tracker, actor=actor.account_id)
        return Exclusion(info_hash=origin.info_hash, tracker=tracker, excluded=excluded)

    @requires("updateConfigurationFile")
    def read_client(self, actor: Actor) -> None:
        """Read the download client before a switch is turned off with its running pairs.

        Args:
            actor: Who saves; needs ``configuration.write``.

        Raises:
            AppUnavailable: ``download.client_unavailable``; nothing is then to be written.
        """
        with self._listed():
            pass

    @requires("updateConfigurationFile")
    def stop_switched_off(self, actor: Actor, trackers: Collection[str]) -> None:
        """Stop every running pair of the trackers whose switch was just turned off, fail-soft.

        Each entry is removed without its files, its obligation released and the pair stopped ``switch``,
        with no exclusion. The switch is written by now, so nothing here refuses: a pair whose entry the
        client does not remove stays ``active``, which is true, and is logged.

        Args:
            actor: Who saves; needs ``configuration.write``.
            trackers: The trackers turned off.
        """
        try:
            with self._listed() as (client, entries), closing(self._open_store()) as store:
                for tracker in trackers:
                    for pair in store.cross_seed_pairs.of_tracker(tracker):
                        if pair.state != "active":
                            continue
                        try:
                            self._stop_pair(client, entries, store, pair, "switch")
                        except Exception as exc:  # noqa: BLE001 — fail-soft: one pair never keeps the others
                            # The type only: a connection error's text carries the client's URL.
                            log.error(
                                "app.trackers.cross_seed.switch_stop_failed",
                                info_hash=pair.source_hash,
                                tracker=tracker,
                                error=type(exc).__name__,
                            )
        except Exception as exc:  # noqa: BLE001 — fail-soft: the switch is written
            log.error("app.trackers.cross_seed.switch_stop_failed", trackers=sorted(trackers), error=type(exc).__name__)
        log.info("app.trackers.cross_seed.switched_off", trackers=sorted(trackers), actor=actor.account_id)

    @contextmanager
    def _listed(self) -> Iterator[tuple[_RemovableTorrentClient, dict[str, TorrentItem]]]:
        """Borrow the client and list this instance's entries.

        Yields:
            The client, and its entries by lower-case hash.

        Raises:
            AppUnavailable: ``download.client_unavailable``, no client is configured or it fails, here or in
                the block.
        """
        try:
            with self._session() as client:
                if client is None:
                    raise client_unavailable()
                listed = client.get_by_hashes(client.get_all_hashes())
                yield client, {item.hash.lower(): item for item in own_entries(listed, self._config.torrent)}
        except TORRENT_LISTING_ERRORS as exc:
            # The type only: a connection error's text carries the client's URL.
            log.warning("app.trackers.cross_seed.client_unavailable", error=type(exc).__name__)
            raise client_unavailable() from None

    @contextmanager
    def _origin(self, info_hash: str) -> Iterator[_Origin]:
        """Borrow the client, find the origin in it and open the store, for one gesture.

        Args:
            info_hash: The origin's hash, in any letter case.

        Yields:
            The origin.

        Raises:
            DownloadNotFound: ``download.not_found``, no entry of this instance holds that hash.
            AppUnavailable: ``download.client_unavailable``, no client is configured or it fails, here or in
                the gesture.
        """
        wanted = info_hash.lower()
        with self._listed() as (client, entries):
            if wanted not in entries:
                raise DownloadNotFound(wanted)
            with closing(self._open_store()) as store:
                yield _Origin(info_hash=wanted, client=client, entries=entries, store=store)

    def _exclude_title(self, origin: _Origin) -> None:
        """Exclude the origin's title, then cut every running pair of the origin.

        Args:
            origin: The origin.

        Raises:
            ApiError: Or another of ``TORRENT_LISTING_ERRORS``, when the client refuses a removal.
        """
        pairs = origin.store.cross_seed_pairs
        keys = self._title_ids(origin.store).keys_of(origin.info_hash)
        excluded_before = pairs.is_excluded(origin.info_hash, "", keys)
        pairs.exclude_title(keys)
        cut_one = False
        for pair in pairs.of_source(origin.info_hash):
            if pair.state != "active":
                continue
            try:
                self._cut_pair(origin, pair)
            except TORRENT_LISTING_ERRORS:
                # Once a cross-seed has left, lifting the title would let the engine put it back.
                if not (cut_one or excluded_before):
                    pairs.undo_title(keys)
                raise
            cut_one = True

    def _cut_pair(self, origin: _Origin, pair: CrossSeedPair) -> Cut:
        """Exclude a running pair, remove its entry without its files and stop the pair.

        The exclusion is written first, so a pass starting now does not put the cross-seed back.

        Args:
            origin: The pair's origin.
            pair: A running pair of it.

        Returns:
            What left and what was released.

        Raises:
            ApiError: Or another of ``TORRENT_LISTING_ERRORS``, when the client refuses the removal; nothing
                is then released nor stopped, and the pair's exclusion is as it was.
        """
        pairs = origin.store.cross_seed_pairs
        excluded_before = pairs.is_excluded(pair.source_hash, pair.tracker, ())
        pairs.exclude_pair(pair.source_hash, pair.tracker)
        try:
            return self._stop_pair(origin.client, origin.entries, origin.store, pair, "removed")
        except TORRENT_LISTING_ERRORS:
            if not excluded_before:
                pairs.undo_pair(pair.source_hash, pair.tracker)
            raise

    def _stop_pair(
        self,
        client: _RemovableTorrentClient,
        entries: dict[str, TorrentItem],
        store: AcquireStore,
        pair: CrossSeedPair,
        cause: CrossSeedStopCause,
    ) -> Cut:
        """Remove a running pair's entry without its files, release it and stop the pair.

        Args:
            client: The download client.
            entries: This instance's entries of the client, by lower-case hash.
            store: The open acquire store.
            pair: A running pair.
            cause: Why it stops.

        Returns:
            What left and what was released.

        Raises:
            ApiError: Or another of ``TORRENT_LISTING_ERRORS``, when the client refuses the removal; nothing
                is then released nor stopped.
        """
        entry = pair.entry_hash
        item = entries.get(entry) if entry is not None else None
        removed: tuple[str, ...] = ()
        released: list[str] = []
        if entry is not None and item is not None:
            client.delete(item.hash, delete_files=False)
            removed = (entry,)
            released = release_entry(
                entry,
                self._entry_tracker.of(item),
                store=store,
                event_bus=self._event_bus,
                clock=self._clock,
                cause=cause,
            )
        elif entry is not None:
            # Already gone: nothing was removed here, so nothing is announced removed.
            released = release_obligations(entry, store=store, event_bus=self._event_bus, clock=self._clock)
        store.cross_seed_pairs.stop(pair.source_hash, pair.tracker, cause, self._clock())
        return Cut(removed=removed, released=(entry,) if entry is not None and released else ())
