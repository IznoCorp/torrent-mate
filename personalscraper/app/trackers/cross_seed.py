"""The cross-seed's gestures: cut a pair, exclude it or its title, undo, search, a switch's stop (K6 DESIGN § 2.8).

A cut removes the cross-seed's own client entry, never its files: they are the origin's, which is never
touched. What follows the removal is « Retirer de qBittorrent »'s own code
(:mod:`personalscraper.app.trackers.removal`). Every cut excludes its pair, a title's too: an undo of the
title lifts the title, and the pair exclusions of the torrent it is asked from only.

An entry the engine adopted rather than injected may be the operator's own: stopping its pair, by a cut
or by a switch, neither removes it nor releases its obligation. Nor does it while another running pair
holds the entry: two origins with the same files share one.

Each write of an exclusion is published as ``CrossSeedExclusionChanged``, so another open screen reads it
again.

A hand search only queues the engine's check in the cross-seed lane: no tracker is called here.

A tracker's ``cross_seed`` switch turned off with ``stopRunningCrossSeeds`` stops its running pairs as a
cut does, cause ``switch``, with no exclusion: the switch back on makes them searchable. Only an entry
known to owe nothing more leaves that way: one whose obligation is still owed, or whose rules are not
written (unknown is never free), is kept seeding, its pair left running, and said: the stop answers each
entry kept with its why (:class:`KeptSeeding`), which the save serves.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Collection, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Literal

from personalscraper.acquire.cross_seed_reach import trackers_for_release
from personalscraper.acquire.entry_settlement import release_entry, release_obligations
from personalscraper.acquire.events import CrossSeedExclusionChanged
from personalscraper.acquire.obligations import judge
from personalscraper.acquire.standing import tracker_economies
from personalscraper.api.torrent import TORRENT_LISTING_ERRORS
from personalscraper.app.accounts.authorise import requires
from personalscraper.app.errors import AppBadRequest, AppConflict, RefusalCode
from personalscraper.app.supervisor.model import CrossSeedJob, RunTrigger
from personalscraper.app.trackers.entries import own_entries
from personalscraper.app.trackers.entry_tracker import EntryTracker
from personalscraper.app.trackers.pairs import held_by_another, switched_trackers
from personalscraper.app.trackers.removal import DownloadNotFound, client_unavailable
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.domain import CrossSeedPair, CrossSeedStopCause
    from personalscraper.acquire.title_ids import TitleIds
    from personalscraper.api.torrent._base import TorrentItem
    from personalscraper.app.accounts.actor import Actor
    from personalscraper.app.supervisor.service import RunService
    from personalscraper.app.trackers.pairs import CrossSeedPairView, PairsRead, TorrentCrossSeed
    from personalscraper.app.trackers.removal import _RemovableTorrentClient
    from personalscraper.app.trackers.service import RemovalSession
    from personalscraper.conf.models.config import Config
    from personalscraper.core.event_bus import EventBus

__all__ = ["CrossSeedService", "Cut", "Exclusion", "KeptSeeding", "SearchAsked"]

log = get_logger("app.trackers.cross_seed")


@dataclass(frozen=True)
class Cut:
    """What a cut did.

    Attributes:
        removed: The hashes of the client entries that left; none when the entry was already gone, or was
            adopted and stays, or another running pair holds it.
        released: The hashes whose running obligation was released.
    """

    removed: tuple[str, ...]
    released: tuple[str, ...]


@dataclass(frozen=True)
class KeptSeeding:
    """The cross-seeds a switch turned off with its running pairs kept seeding, by why.

    Attributes:
        owed: The lower-case hash of each entry whose seeding is still owed, each once.
        unknown: The lower-case hash of each entry of which nothing says it owes nothing more: its
            tracker's seeding rules are not written, or no obligation is recorded for it.
    """

    owed: tuple[str, ...] = ()
    unknown: tuple[str, ...] = ()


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
class SearchAsked:
    """A hand search as it was queued.

    Attributes:
        trackers: The pairs the search covers, in the configuration's order.
        starts_at: ``None`` when it may start now, else the next local midnight, when the day's quota
            opens again, Unix epoch seconds.
    """

    trackers: tuple[str, ...]
    starts_at: float | None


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
    """``cutCrossSeed``, the exclusions, ``searchCrossSeed`` and the stop ``updateConfigurationFile`` asks."""

    def __init__(
        self,
        *,
        config: Config,
        session: RemovalSession,
        open_store: Callable[[], AcquireStore],
        event_bus: EventBus,
        title_ids: Callable[[AcquireStore], TitleIds],
        pairs: PairsRead,
        switches: Callable[[], Config],
        runs: RunService,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Wire the gestures.

        Args:
            config: The loaded configuration: its trackers, and which entries of a shared client are ours.
            session: Borrows the download client for one gesture.
            open_store: Opens ``acquire.db`` for one gesture; the store is closed after it.
            event_bus: The bus the gestures' events are emitted on.
            title_ids: What names a torrent's title, over the gesture's open store.
            pairs: The one reading of the pairs, which a hand search is judged on.
            switches: The configuration with its cross-seed switches as the files say them now.
            runs: The run queue a hand search is asked in.
            clock: The wall clock, in epoch seconds.
        """
        self._config = config
        self._session = session
        self._open_store = open_store
        self._event_bus = event_bus
        self._title_ids = title_ids
        self._pairs = pairs
        self._switches = switches
        self._runs = runs
        self._clock = clock
        self._entry_tracker = EntryTracker(config)

    @requires("cutCrossSeed")
    def cut(self, actor: Actor, info_hash: str, tracker: str) -> Cut:
        """Cut one running cross-seed and exclude its pair.

        The entry is removed without its files, its obligation released and the pair stopped ``removed``.
        An entry already gone is cut all the same; an adopted one, or one another running pair holds,
        stays, and only the pair stops.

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
        self._publish_exclusion(origin.info_hash, tracker)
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
            self._refuse_copy(origin)
            if tracker is None:
                self._exclude_title(origin)
            else:
                pairs = origin.store.cross_seed_pairs
                if tracker not in self._config.tracker.providers and pairs.get(origin.info_hash, tracker) is None:
                    raise AppBadRequest("No tracker carries that name.", code=RefusalCode.REQUEST_INVALID)
                pairs.exclude_pair(origin.info_hash, tracker)
        self._publish_exclusion(origin.info_hash, tracker)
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
            self._refuse_copy(origin)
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
        self._publish_exclusion(origin.info_hash, tracker)
        log.info("app.trackers.cross_seed.undone", info_hash=origin.info_hash, tracker=tracker, actor=actor.account_id)
        return Exclusion(info_hash=origin.info_hash, tracker=tracker, excluded=excluded)

    @requires("searchCrossSeed")
    def search(self, actor: Actor, info_hash: str, tracker: str | None) -> SearchAsked:
        """Queue a cross-seed search asked by hand, on one pair or on every one that may be searched.

        With no tracker, the pairs not already asked are asked: in one search when none is, else one
        search each. A pair searched recently is asked all the same, and a spent quota only dates the
        start.

        Args:
            actor: Who asks; needs ``trackers.control``.
            info_hash: The origin's hash, in any letter case.
            tracker: One pair's tracker, ``None`` for every pair that may be searched.

        Returns:
            The pairs the search covers and when it may start.

        Raises:
            DownloadNotFound: ``download.not_found``, the client holds no such origin.
            AppBadRequest: ``request.invalid``, a tracker neither configured nor holding a pair of this origin.
            AppConflict: ``cross_seed.engine_off``; ``cross_seed.not_searchable``, the pair is excluded,
                active or held by a draft, the origin incomplete or the tracker off;
                ``cross_seed.duplicate``, a hand search of it already waits or runs. Nothing is then queued.
            AppUnavailable: ``download.client_unavailable``.
        """
        config = self._switches()
        with self._origin(info_hash) as origin:
            item = origin.entries[origin.info_hash]
            read = self._pairs.read(config, origin.store, [item]).get(origin.info_hash)
            if read is None:
                raise DownloadNotFound(origin.info_hash)
            if tracker is not None and tracker not in config.tracker.providers:
                if all(pair.tracker != tracker for pair in read.pairs):
                    raise AppBadRequest("No tracker carries that name.", code=RefusalCode.REQUEST_INVALID)
            if not config.cross_seed.enabled:
                raise AppConflict("The cross-seed engine is off.", code=RefusalCode.CROSS_SEED_ENGINE_OFF)
            searchable = [
                pair
                for pair in self._searchable(config, origin.store, item, read)
                if tracker is None or pair.tracker == tracker
            ]
            if not searchable:
                raise AppConflict("Nothing may be searched there.", code=RefusalCode.CROSS_SEED_NOT_SEARCHABLE)
            asking = tuple(pair.tracker for pair in searchable if not pair.searching)
            if not asking:
                raise AppConflict("That search already waits or runs.", code=RefusalCode.CROSS_SEED_DUPLICATE)
            remaining = origin.store.cross_seed.daily_searches_remaining(config.cross_seed.max_searches_per_day)
            starts_at = None if remaining else _next_local_midnight(self._clock())
            # A request naming no tracker is the engine's one search; it would search an asked pair again.
            jobs = (None,) if tracker is None and len(asking) == len(searchable) else asking
            for name in jobs:
                job = CrossSeedJob(origin.info_hash, name, by_hand=True)
                self._runs.ask_cross_seed(actor, job, trigger=RunTrigger.WEB)
        log.info(
            "app.trackers.cross_seed.search_asked",
            info_hash=origin.info_hash,
            trackers=list(asking),
            actor=actor.account_id,
        )
        return SearchAsked(trackers=asking, starts_at=starts_at)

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
    def stop_switched_off(self, actor: Actor, trackers: Collection[str]) -> KeptSeeding:
        """Stop every running pair of the trackers whose switch was just turned off, fail-soft.

        Each entry that owes nothing more is removed without its files, its obligation released and the
        pair stopped ``switch``, with no exclusion; an adopted entry stays, and only its pair stops. An
        entry two of those pairs hold leaves with the last of them. An entry whose obligation is still
        owed, or unknown (:meth:`_still_owes`), is kept seeding: its pair stays ``active``, which is true,
        and it is logged and returned. The switch is written by now, so nothing here refuses: a pair
        whose entry the client does not remove stays ``active`` too, and is logged.

        Args:
            actor: Who saves; needs ``configuration.write``.
            trackers: The trackers turned off.

        Returns:
            Each entry kept seeding, under why it was: it still owes, or it may.
        """
        kept: dict[str, list[str]] = {"owed": [], "unknown": []}
        try:
            with self._listed() as (client, entries), closing(self._open_store()) as store:
                for tracker in trackers:
                    for pair in store.cross_seed_pairs.of_tracker(tracker):
                        if pair.state != "active":
                            continue
                        try:
                            owes = self._still_owes(entries, store, pair)
                            if owes is not None and pair.entry_hash is not None:
                                # Removing it would end a seeding that is owed, or that nothing says is not.
                                log.warning(
                                    "app.trackers.cross_seed.switch_kept_seeding",
                                    info_hash=pair.source_hash,
                                    tracker=tracker,
                                    entry=pair.entry_hash,
                                    obligation=owes,
                                )
                                kept[owes].append(pair.entry_hash)
                                continue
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
        log.info(
            "app.trackers.cross_seed.switched_off",
            trackers=sorted(trackers),
            kept_owed=len(set(kept["owed"])),
            kept_unknown=len(set(kept["unknown"])),
            actor=actor.account_id,
        )
        return KeptSeeding(owed=tuple(dict.fromkeys(kept["owed"])), unknown=tuple(dict.fromkeys(kept["unknown"])))

    def _still_owes(
        self, entries: dict[str, TorrentItem], store: AcquireStore, pair: CrossSeedPair
    ) -> Literal["owed", "unknown"] | None:
        """Say whether the entry a switch would remove still owes its seeding, by the one judge.

        Read only for an entry the switch would end up removing (the engine's own, in the client): every
        running pair of it is then left as it is, the one another pair holds it with included. Free only
        on a known fact: the entry has unreleased obligation rows and
        the judge (``acquire.obligations.judge``, under today's rules, the wall clock on the binding seed
        floor included) holds every one of them met under written rules. A row whose rules are not
        written, and an entry with no row at all, are unknown: never free. A cross-seed's own row owes nothing.

        Args:
            entries: This instance's entries of the client, by lower-case hash.
            store: The open acquire store.
            pair: A running pair.

        Returns:
            ``"owed"``, ``"unknown"``, or ``None`` when the entry owes nothing more or would not be removed.
        """
        entry = None if pair.adopted else pair.entry_hash
        if entry is None or entry not in entries:
            return None
        economies = tracker_economies(self._config.tracker.providers)
        now = int(self._clock())
        rows = [row for row in store.seed.list_unreleased() if row.info_hash.lower() == entry]
        verdicts = [judge(row, economies, now=now) for row in rows if row.breached_at is None or row.cross_seed_of]
        if any(not verdict.unwritten and not verdict.met for verdict in verdicts):
            return "owed"
        if not verdicts or any(verdict.unwritten for verdict in verdicts):
            return "unknown"
        return None

    def _searchable(
        self, config: Config, store: AcquireStore, item: TorrentItem, read: TorrentCrossSeed
    ) -> list[CrossSeedPairView]:
        """Return the pairs of an origin a hand search may ask: those the engine's pass would search.

        Args:
            config: The configuration, its cross-seed switches as they are now.
            store: The open acquire store.
            item: The origin's entry.
            read: Its pairs, as they read.

        Returns:
            An empty list while the origin is incomplete; else the pairs neither active, excluded nor held
            by a draft whose tracker is switched on, takes the medium and is not held off by a failure.
        """
        if item.progress < 1.0:
            return []
        on = switched_trackers(config, self._entry_tracker.of(item)) & trackers_for_release(config.tracker, item.name)
        found = []
        for pair in read.pairs:
            if pair.tracker not in on or pair.state == "active" or pair.excluded or pair.drafted:
                continue
            health = store.tracker_health.get(pair.tracker)
            if health is None or health.disabled_reason is None:
                found.append(pair)
        return found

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

    def _refuse_copy(self, origin: _Origin) -> None:
        """Refuse a cross-seed's own entry, which is no origin: the pairs' read lists none for it.

        Args:
            origin: What the gesture was asked on.

        Raises:
            DownloadNotFound: ``download.not_found``, the entry is a cross-seed's.
        """
        item = origin.entries[origin.info_hash]
        if origin.info_hash not in self._pairs.read(self._config, origin.store, [item]):
            raise DownloadNotFound(origin.info_hash)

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
                if cut_one:
                    self._publish_exclusion(origin.info_hash, None)
                raise
            cut_one = True

    def _publish_exclusion(self, info_hash: str, tracker: str | None) -> None:
        """Publish that what the engine must leave alone changed.

        Args:
            info_hash: The origin's lower-case hash.
            tracker: The pair's tracker, ``None`` for the whole title.
        """
        self._event_bus.emit(CrossSeedExclusionChanged(info_hash=info_hash, tracker=tracker))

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

        An adopted entry, or one another running pair holds, is neither removed nor released.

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
        entry = None if pair.adopted else pair.entry_hash
        if entry is not None and held_by_another(pair, store.cross_seed_pairs.by_entry(entry)):
            entry = None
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
                economies=tracker_economies(self._config.tracker.providers),
            )
        elif entry is not None:
            # Already gone: nothing was removed here, so nothing is announced removed.
            released = release_obligations(
                entry,
                store=store,
                event_bus=self._event_bus,
                clock=self._clock,
                economies=tracker_economies(self._config.tracker.providers),
            )
        store.cross_seed_pairs.stop(pair.source_hash, pair.tracker, cause, self._clock())
        return Cut(removed=removed, released=(entry,) if entry is not None and released else ())


def _next_local_midnight(now: float) -> float:
    """Return when the next local calendar day starts: the daily quota is counted on that day.

    Args:
        now: Unix epoch seconds.

    Returns:
        Unix epoch seconds.
    """
    return datetime.combine(date.fromtimestamp(now) + timedelta(days=1), datetime.min.time()).timestamp()
