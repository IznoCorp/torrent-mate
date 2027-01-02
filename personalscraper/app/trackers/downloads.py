"""``readDownloads``: one row per client entry, with DESIGN § 2.5's fields (T3).

The client is listed once. Each entry's medium comes from the acquisition that grabbed it, else its
tunnel, else the library folder it was filed in, else its name; its tracker from its tag, else its
announce host. A finished torrent the ingest leaves says why, by the ingest's own predicate
(``classify_deferrals``) and the floor the tunnel applies (the global ``ingest.min_ratio``). An origin
carries its cross-seed tracker by tracker
(:class:`~personalscraper.app.trackers.pairs.PairsRead`); a cross-seed's own entry carries none, and
takes its medium from its pair's origin, whose files it shares. An entry built here to be published
says so from its publication, not its pair (K7 DESIGN § 2.10). The quota is served from the
configuration and ``cross_seed_quota``.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import AbstractContextManager, closing, nullcontext
from dataclasses import dataclass
from enum import StrEnum
from functools import lru_cache
from typing import TYPE_CHECKING, Final, Literal, Protocol

from personalscraper.acquire.obligations import Verdict, deadline_of, judge
from personalscraper.acquire.ratio_cost import GrabCost, RatioCost
from personalscraper.acquire.standing import tracker_economies
from personalscraper.api.torrent import TorrentErrorCode, is_ratio
from personalscraper.app.trackers.corrected import CorrectedMedia, CorrectedMediaRead
from personalscraper.app.trackers.entries import ClientSession, read_client
from personalscraper.app.trackers.entry_tracker import EntryTracker
from personalscraper.app.trackers.media import (
    asked_title,
    follow_title,
    held_instead,
    ids_of,
    ids_of_keys,
    journey_medium,
    library_poster,
    library_title,
    taken_instead,
    wanted_by_hash,
)
from personalscraper.app.trackers.one_reading import journeys_once, read_once
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire._stall_watch import ReplacementWithheld
    from personalscraper.acquire.domain import SeedObligation, WantedItem
    from personalscraper.api.torrent._base import TorrentItem
    from personalscraper.app.trackers.pairs import PairsRead, TorrentCrossSeed
    from personalscraper.app.tunnels.model import FiledRelease, Tunnel, TunnelId
    from personalscraper.conf.models.api_config import TrackerEconomyConfig
    from personalscraper.conf.models.config import Config
    from personalscraper.core.identity import MediaRef
    from personalscraper.indexer.library_view import IndexItem

__all__ = [
    "CrossSeedQuota",
    "Download",
    "DeadlineState",
    "DownloadDeferral",
    "DownloadState",
    "Downloads",
    "DownloadsRead",
    "TorrentErrorCode",
]

log = get_logger("app.trackers.downloads")

#: The kinds a download carries (the contract's ``Download.kind``).
type DownloadKind = Literal["movie", "episode", "season"]

#: Where an entry comes from (the contract's ``Download.provenance``).
type Provenance = Literal["downloaded", "crossSeed", "seedOnly", "ratio", "published", "draft"]

#: What an entry's deadline is (the contract's ``Download.deadlineState``): dated; owed with no
#: obligation recorded yet; a tracker's seeding rules not written, or not known (no configured
#: tracker to read them from); met; broken; released; owed but the client reports no seed time;
#: nothing owed, a cross-seed's. Unknown is never free: only ``met``, ``released`` and
#: ``nothingOwed`` read as nothing owed.
type DeadlineState = Literal[
    "dated",
    "owedUndated",
    "rulesUnwritten",
    "rulesUnknown",
    "met",
    "breached",
    "released",
    "seedTimeUnknown",
    "nothingOwed",
]


class DownloadState(StrEnum):
    """The client's state, in the backend's own tokens (the contract's ``Download.state``)."""

    DOWNLOADING = "downloading"
    STALLED = "stalled"
    SEEDING = "seeding"
    PAUSED = "paused"
    QUEUED = "queued"
    IN_CLIENT = "in_client"
    MISSING = "missing"
    ERRORED = "errored"


#: Raw client states (lower-cased) → :class:`DownloadState`; v0's table
#: (``web/acquisition/downloads.py``), duplicated: v1 never imports ``web/``.
_STATES: Final = {
    "downloading": DownloadState.DOWNLOADING,
    "forceddl": DownloadState.DOWNLOADING,
    "metadl": DownloadState.DOWNLOADING,
    "checkingdl": DownloadState.DOWNLOADING,
    "download": DownloadState.DOWNLOADING,
    "download pending": DownloadState.QUEUED,
    "stalleddl": DownloadState.STALLED,
    "uploading": DownloadState.SEEDING,
    "stalledup": DownloadState.SEEDING,
    "forcedup": DownloadState.SEEDING,
    "queuedup": DownloadState.SEEDING,
    "checkingup": DownloadState.SEEDING,
    "seeding": DownloadState.SEEDING,
    "seed_pending": DownloadState.SEEDING,
    "seed pending": DownloadState.SEEDING,
    "pauseddl": DownloadState.PAUSED,
    "pausedup": DownloadState.PAUSED,
    "paused": DownloadState.PAUSED,
    "stopped": DownloadState.PAUSED,
    "queueddl": DownloadState.QUEUED,
    "queued": DownloadState.QUEUED,
    "check pending": DownloadState.QUEUED,
}

#: The raw client states (lower-cased) of a torrent whose seed time runs: neither paused, queued nor being checked.
_SEEDING_STATES: Final = frozenset({"uploading", "stalledup", "forcedup", "seeding"})


@dataclass(frozen=True)
class DownloadDeferral:
    """Why a finished torrent is not taken in yet (the contract's ``DownloadDeferral``).

    Attributes:
        reason: ``ratio_below_threshold``, ``content_missing`` or ``insufficient_space``.
        tracker: For the ratio, the tracker whose own floor it is under. Always ``None`` since no
            tracker's floor defers the ingest (rows 826, 832); kept because the contract serves it.
        minimum_ratio: For the ratio, that tracker's own floor; always ``None`` for the same reason
            (the contract serves a tracker's own floor here, never the global one).
    """

    reason: str
    tracker: str | None
    minimum_ratio: float | None


@dataclass(frozen=True)
class HeldPoster:
    """What the library holds to draw a medium with: the sources its tile draws from.

    Attributes:
        kind: ``"movie"`` or ``"show"``.
        ids: The ids of the library row holding it.
        folder_poster: Whether its library folder holds a poster file.
        provider_url: The provider poster URL its NFO names, or ``None``.
        language_poster_url: The poster a follow of it holds, or ``None``.
    """

    kind: Literal["movie", "show"]
    ids: Mapping[str, int | str]
    folder_poster: bool
    provider_url: str | None
    language_poster_url: str | None


@dataclass(frozen=True)
class Download:
    """One client entry (the contract's ``Download``).

    Attributes:
        info_hash: The entry's hash, lower-case.
        name: The torrent's name.
        title: The medium's title, else the name.
        kind: Film, episode or season pack.
        season: The season, ``None`` for a film.
        episode: The episode, ``None`` for a film or a pack.
        state: The client's state.
        progress: ``0.0`` to ``1.0``.
        size_bytes: The size.
        eta_seconds: Time left, ``None`` when none runs.
        error_code: Why the client refuses it, as a closed code, ``None`` when it does not.
        ids: The medium's provider ids, ``None`` when unidentified.
        tracker: The tracker it runs on, ``None`` when it runs on none of the configured ones.
        provenance: ``"published"``, built here and taken by its tracker; ``"draft"``, the same while
            the tracker only keeps it as a draft; ``"seedOnly"``, grabbed here then kept for seeding only (its
            triage tag, no cross-seed pair naming it): it will not be filed; ``"ratio"``, kept by RWK for the ratio
            alone; else ``"downloaded"`` or ``"crossSeed"``.
        ratio: The entry's own ratio, the client's.
        deadline: When its obligation is met by seed time, ``None`` when none is owed or it is met.
        deadline_state: What the deadline is (:data:`DeadlineState`): ``dated`` only when
            ``deadline`` is the whole of what is owed, so a missing date never reads as nothing owed.
        rules_tracker: For ``rulesUnwritten``, the tracker whose seeding rules are not written,
            which may not be the entry's own; ``None`` for every other state.
        deferral: Why the finished torrent is not taken in, ``None`` when nothing defers it.
        added_at: When the client added it.
        swarm_seeds: Complete sources, ``None`` when unknown.
        swarm_leechers: Incomplete peers, ``None`` when unknown.
        downloaded_bytes: Received, ``None`` when unknown.
        uploaded_bytes: Sent, ``None`` when unknown.
        download_rate: Bytes per second, ``None`` when unknown.
        upload_rate: Bytes per second, ``None`` when unknown.
        poster: The medium's poster, ``None`` when none is held.
        held_poster: What the library holds to draw the medium with, read only when its follow holds no
            poster: the same sources the library's tile draws from; ``None`` when the library does not hold it.
        folder: The staging folder the engine holds for it, ``None`` when none.
        cross_seed: The origin's cross-seed, tracker by tracker; ``None`` on a cross-seed's own entry.
        replacement_withheld: Why the reswitch holds back the replacement of this download judged dead, and since
            when (row 954); ``None`` unless the download is incomplete and not beyond the progress it was held back
            at, its grab still exists, and the last pass held it back.
        freeleech: What its tracker stated of the release when the grab that took it searched again, just
            before adding it: ``True`` free, ``False`` not stated free; ``None`` when the tracker did not
            say, no grab of this instance took this entry, or the grab kept no reading of its own.
        ratio_cost: What taking it added to the account's counted download, fixed at the grab; its factor is
            ``None``, the cost unknown, when the tracker did not say or the grab precedes the recording
            (migration 054). ``None`` when no grab of this instance took this entry, a cross-seed's included.
        asked_for: What it was grabbed for, when it holds another medium (``title`` names what it holds);
            ``None`` when nothing contradicts it.
    """

    info_hash: str
    name: str
    title: str
    kind: DownloadKind
    season: int | None
    episode: int | None
    state: DownloadState
    progress: float
    size_bytes: int
    eta_seconds: int | None
    error_code: TorrentErrorCode | None
    ids: MediaRef | None
    tracker: str | None
    provenance: Provenance
    ratio: float
    deadline: int | None
    deadline_state: DeadlineState
    rules_tracker: str | None
    deferral: DownloadDeferral | None
    added_at: float | None
    swarm_seeds: int | None
    swarm_leechers: int | None
    downloaded_bytes: int | None
    uploaded_bytes: int | None
    download_rate: int | None
    upload_rate: int | None
    poster: str | None
    folder: str | None
    cross_seed: TorrentCrossSeed | None = None
    replacement_withheld: ReplacementWithheld | None = None
    freeleech: bool | None = None
    ratio_cost: RatioCost | None = None
    held_poster: HeldPoster | None = None
    asked_for: str | None = None


@dataclass(frozen=True)
class CrossSeedQuota:
    """The engine's bounds on a cross-seed search (the contract's ``CrossSeedQuota``).

    Attributes:
        used: Searches spent today.
        per_day: ``cross_seed.max_searches_per_day``.
        delay_seconds: ``cross_seed.min_delay_between_searches_s``.
    """

    used: int
    per_day: int
    delay_seconds: int


@dataclass(frozen=True)
class Downloads:
    """Every entry the download client holds (the contract's ``Downloads``).

    Attributes:
        client_available: Whether the client answered.
        downloads: One per entry, none folded.
        cross_seed_quota: The search bounds.
        client_off: Whether nobody asked it to answer: the active client is switched off or none is
            active, which is not an outage. Never true while the client answered.
    """

    client_available: bool
    downloads: tuple[Download, ...]
    cross_seed_quota: CrossSeedQuota
    client_off: bool = False


class _TunnelsByHash(Protocol):
    """The slice of the tunnel repository the read needs."""

    def by_hash(self, info_hash: str) -> Tunnel | None:
        """Return a torrent's tunnel, or ``None``."""
        ...

    def by_hashes(self, hashes: Iterable[str]) -> dict[str, Tunnel]:
        """Return the tunnel of each torrent of a list that has one."""
        ...

    def filed_by(self, tunnel_id: TunnelId) -> list[FiledRelease]:
        """Return the records in place that carry a tunnel."""
        ...


@dataclass(frozen=True)
class _Medium:
    """What the engine knows of the medium an entry carries.

    Attributes:
        title: The medium's title, else the torrent's name.
        kind: Film, episode or season pack.
        season: The season, if any.
        episode: The episode, if any.
        ids: The provider ids, if identified.
        poster: The follow card's poster, if any.
        folder: The staging folder held for it, if any.
        held_poster: What the library holds to draw it with, read when the follow card has no poster.
        asked_for: What it was grabbed for, when it holds another medium.
    """

    title: str
    kind: DownloadKind
    season: int | None
    episode: int | None
    ids: MediaRef | None
    poster: str | None
    folder: str | None
    held_poster: HeldPoster | None = None
    asked_for: str | None = None


@dataclass(frozen=True)
class _Owed:
    """What the obligations say of the client's entries, read once per listing.

    Attributes:
        unreleased: The unreleased obligations by lower-case hash.
        released: The lower-case hashes that have released obligations.
        economies: Each tracker's economy now (``acquire.standing.tracker_economies``).
    """

    unreleased: dict[str, list[SeedObligation]]
    released: frozenset[str]
    economies: Mapping[str, TrackerEconomyConfig]


class DownloadsRead:
    """The download client's entries, each with what the engine knows of it."""

    def __init__(
        self,
        config: Config,
        open_store: Callable[[], AcquireStore],
        tunnels: _TunnelsByHash,
        session: ClientSession,
        *,
        pairs: PairsRead,
        switches: Callable[[], Config],
        clock: Callable[[], float] = time.time,
        held_posters: Callable[
            [], AbstractContextManager[Callable[[MediaRef, Literal["movie", "show"]], HeldPoster | None]]
        ]
        | None = None,
        corrected: CorrectedMediaRead | None = None,
        media_in: Callable[[Iterable[str]], Mapping[str, IndexItem]] | None = None,
    ) -> None:
        """Wire the read.

        Args:
            config: The loaded configuration.
            open_store: Opens ``acquire.db`` for one read; the store is closed after it.
            tunnels: The tunnels, read by torrent hash.
            session: Borrows the download client for one listing.
            pairs: Reads the origins' cross-seed.
            switches: The configuration with its cross-seed switches as they are now.
            clock: Unix epoch seconds now.
            held_posters: Opens, for one reading, what reads what the library holds to draw a medium with;
                ``None`` reads nothing.
            corrected: Reads which torrents hold another medium than their request's; ``None`` reads nothing.
            media_in: Reads which medium each library folder holds; ``None`` reads nothing.
        """
        self._media_in = media_in
        self._corrected = corrected
        self._held_posters = held_posters
        self._config = config
        self._open_store = open_store
        self._tunnels = tunnels
        self._session = session
        self._pairs = pairs
        self._switches = switches
        self._clock = clock
        self._entry_tracker = EntryTracker(config)

    def read(self) -> Downloads:
        """Read every entry of the client.

        Returns:
            The entries, ``client_available`` false and none when no client answers (``client_off``
            true when none was to); the quota is served either way.
        """
        client = read_client(self._config.torrent, self._session)
        posters = nullcontext() if self._held_posters is None else self._held_posters()
        with closing(self._open_store()) as store, posters as held_poster:
            quota = self._quota(store)
            if client is None:
                client_off = self._config.torrent.client_off()
                return Downloads(client_available=False, downloads=(), cross_seed_quota=quota, client_off=client_off)
            store = read_once(store, [item.hash for item in client.entries])
            journeys = journeys_once(self._tunnels, [item.hash for item in client.entries])
            deferrals = self._deferrals(client.entries)
            wanted = wanted_by_hash(store, [item.hash for item in client.entries])
            held = {item.hash.lower(): item for item in client.entries}
            origins = self._pairs.origins(store)
            owed: dict[str, list[SeedObligation]] = {}
            released: set[str] = set()
            filed_in: dict[str, set[str]] = {}
            for record in store.seed.list_records():
                obligation = record.obligation
                filed_in.setdefault(obligation.info_hash.lower(), set()).add(obligation.dispatched_path or "")
                if obligation.released_at is None:
                    owed.setdefault(obligation.info_hash.lower(), []).append(obligation)
                else:
                    released.add(obligation.info_hash.lower())
            cross_seed = self._pairs.read(self._switches(), store, client.entries, journeys)
            marks = _publication_marks(store)
            # An entry the cross-seed read leaves out for its tag alone (no pair names it), which an acquisition
            # grabbed itself: a download kept for seeding (``seed mark``), never a cross-seed (row 866).
            for info_hash in held:
                if info_hash not in cross_seed and info_hash not in origins and info_hash in wanted:
                    marks.setdefault(info_hash, "seedOnly")
            # Kept for the ratio alone, whatever else names it.
            marks.update({info_hash: "ratio" for info_hash, item in held.items() if is_ratio(item)})
            # Only a download whose grab still exists is read, and it is served only while it stands still: neither
            # finished nor beyond the progress it was held back at (row 954).
            held_back = store.stall_watch.withheld([hash_ for hash_, row in wanted.items() if row.status == "grabbed"])
            economies = tracker_economies(self._config.tracker.providers)
            costs = store.grab_costs.by_hashes(held)
            corrected = CorrectedMedia() if self._corrected is None else self._corrected.read(store, held)
            filed = self._filed({hash_: filed_in[hash_] for hash_ in held if hash_ in filed_in and hash_ not in wanted})
            rows = tuple(
                self._download(
                    store,
                    journeys,
                    item,
                    source,
                    wanted.get(source.hash.lower()),
                    _Owed(owed, frozenset(released), economies),
                    deferrals,
                    cross_seed,
                    marks,
                    held_back,
                    costs,
                    corrected,
                    filed.get(source.hash.lower()),
                    copy=item.hash.lower() in origins,
                    held_poster=held_poster,
                )
                for item in client.entries
                # A copy whose origin left the client is read as what it holds itself.
                for source in (held.get(origins.get(item.hash.lower(), ""), item),)
            )
        return Downloads(client_available=True, downloads=rows, cross_seed_quota=quota)

    def _quota(self, store: AcquireStore) -> CrossSeedQuota:
        """Read today's cross-seed search count against the configured bounds.

        Args:
            store: The open store.

        Returns:
            The quota; ``used`` never above ``per_day``.
        """
        config = self._config.cross_seed
        remaining = store.cross_seed.daily_searches_remaining(config.max_searches_per_day)
        return CrossSeedQuota(
            used=config.max_searches_per_day - remaining,
            per_day=config.max_searches_per_day,
            delay_seconds=config.min_delay_between_searches_s,
        )

    def _download(
        self,
        store: AcquireStore,
        journeys: _TunnelsByHash,
        item: TorrentItem,
        source: TorrentItem,
        wanted: WantedItem | None,
        owed: _Owed,
        deferrals: dict[str, DownloadDeferral],
        cross_seed: dict[str, TorrentCrossSeed],
        marks: dict[str, Provenance],
        held_back: dict[str, ReplacementWithheld],
        costs: dict[str, GrabCost],
        corrected: CorrectedMedia,
        filed: IndexItem | None,
        *,
        copy: bool = False,
        held_poster: Callable[[MediaRef, Literal["movie", "show"]], HeldPoster | None] | None = None,
    ) -> Download:
        """Build one entry's row.

        Args:
            store: The open store.
            journeys: The journeys of the listed torrents.
            item: The client's entry.
            source: The entry whose medium it carries: itself, or a copy's origin.
            wanted: The acquisition that grabbed *source*, if any.
            owed: The obligations: the unreleased ones by hash, the released hashes, the economies.
            deferrals: The deferrals by hash.
            cross_seed: Each origin's cross-seed by hash; a hash absent is a cross-seed's own entry.
            marks: The entries a publication names, by hash.
            held_back: The grabbed downloads the last reswitch pass held the replacement of back, by hash.
            costs: What each recorded grab cost in ratio, by hash.
            corrected: The torrents whose folder holds another medium since.
            filed: The medium of the library folder *source* was filed in, if one is known.
            copy: Whether a cross-seed pair names the entry as its copy.
            held_poster: Reads what the library holds to draw a medium with, if anything does.

        Returns:
            The row.
        """
        info_hash = item.hash.lower()
        medium = self._medium(store, journeys, source, wanted, corrected, filed, held_poster)
        tracker = self._entry_tracker.of(item)
        obligations = owed.unreleased.get(info_hash, [])
        deadline_state, rules_tracker = self._deadline_state(
            item, tracker, obligations, released=info_hash in owed.released, economies=owed.economies
        )
        withheld = held_back.get(info_hash)
        freeleech = None if copy else self._freeleech(store, info_hash, wanted)
        return Download(
            info_hash=info_hash,
            name=item.name,
            title=medium.title,
            kind=medium.kind,
            season=medium.season,
            episode=medium.episode,
            state=DownloadState.ERRORED
            if item.error_code is not None
            else _STATES.get(item.state.strip().lower(), DownloadState.IN_CLIENT),
            progress=item.progress,
            size_bytes=item.size_bytes,
            eta_seconds=item.eta_seconds,
            error_code=item.error_code,
            ids=medium.ids,
            tracker=tracker,
            provenance=marks.get(info_hash)
            or self._provenance(
                store, info_hash, origin=info_hash in cross_seed, copy=copy, grabbed=wanted is not None
            ),
            ratio=item.ratio,
            deadline=self._deadline(item, obligations, owed.economies),
            deadline_state=deadline_state,
            rules_tracker=rules_tracker,
            deferral=deferrals.get(info_hash),
            added_at=None if item.added_on is None else item.added_on.timestamp(),
            swarm_seeds=item.swarm_seeds,
            swarm_leechers=item.swarm_leechers,
            downloaded_bytes=item.downloaded_bytes,
            uploaded_bytes=item.uploaded_bytes,
            download_rate=item.download_speed,
            upload_rate=item.upload_speed,
            poster=medium.poster,
            asked_for=medium.asked_for,
            held_poster=medium.held_poster,
            folder=medium.folder,
            cross_seed=cross_seed.get(info_hash),
            replacement_withheld=withheld if withheld is not None and withheld.stands_at(item.progress) else None,
            freeleech=freeleech,
            ratio_cost=self._ratio_cost(item, costs.get(info_hash), freeleech, grabbed=wanted is not None and not copy),
        )

    @staticmethod
    def _ratio_cost(
        item: TorrentItem, recorded: GrabCost | None, freeleech: bool | None, *, grabbed: bool
    ) -> RatioCost | None:
        """Say what taking an entry cost in ratio.

        Args:
            item: The client's entry.
            recorded: The cost its grab recorded, ``None`` when none did.
            freeleech: What the tracker stated at the grab (:meth:`_freeleech`), which a grab older than the
                recording may hold.
            grabbed: Whether an acquisition of this instance took it.

        Returns:
            The recorded cost; for a grab that recorded none, nil when it is known freeleech and unknown
            otherwise; ``None`` for an entry no grab of this instance took.
        """
        if recorded is not None:
            return recorded.cost
        return RatioCost(item.size_bytes, 0.0 if freeleech else None) if grabbed else None

    @staticmethod
    def _freeleech(store: AcquireStore, info_hash: str, wanted: WantedItem | None) -> bool | None:
        """Read what the tracker stated of the release an acquisition took, as the GRAB's own search read it.

        The grab searches again before it adds the torrent and keeps that reading on the candidate it took,
        dated of the grab (:meth:`~personalscraper.acquire._candidate_store.CandidateStore.record_taken`).
        A candidate still dated before the grab's claim (``last_search_at``, stamped when the grab takes
        the row) carries the SEARCH pass's reading: a freeleech window may have closed or opened since, so
        it is no fact of the grab and nothing is said of it.

        Args:
            store: The open store.
            info_hash: The entry's hash, lower-case.
            wanted: The acquisition that grabbed the entry, if any.

        Returns:
            ``True`` free, ``False`` not stated free (counted, in whole or in part); ``None`` when no
            acquisition grabbed this hash, the stored set holds no candidate of this hash, the grab did not
            keep its own reading of it, or the tracker did not say.
        """
        if wanted is None or wanted.id is None or (wanted.grabbed_hash or "").lower() != info_hash:
            return None
        claimed_at = wanted.last_search_at
        if claimed_at is None:
            return None
        for candidate in store.candidates.list_for(wanted.id):
            if (candidate.info_hash or "").lower() == info_hash:
                return candidate.freeleech if candidate.searched_at >= claimed_at else None
        return None

    @staticmethod
    def _provenance(store: AcquireStore, info_hash: str, *, origin: bool, copy: bool, grabbed: bool) -> Provenance:
        """Say where an entry no publication names comes from.

        An origin is downloaded and a pair's copy is a cross-seed. An entry that is neither carries the
        cross-seed tag, which a grab kept for seeding carries too (the tag is what the ingest reads to leave
        an entry alone): it is a cross-seed only when no grab of this application brought it, so a grabbed
        torrent never reads « cross-seed of a torrent already there ».

        Args:
            store: The open store.
            info_hash: The entry's lower-case hash.
            origin: Whether the entry is an origin (it has a cross-seed block of its own).
            copy: Whether a cross-seed pair names it as its copy.
            grabbed: Whether a wanted row names it as its grab.

        Returns:
            ``downloaded`` or ``crossSeed``.
        """
        if origin:
            return "downloaded"
        if copy:
            return "crossSeed"
        if grabbed:
            return "downloaded"
        record = store.provenance.by_hash(info_hash)
        return "downloaded" if record is not None and record.grabbed_at is not None else "crossSeed"

    def _filed(self, filed_in: Mapping[str, set[str]]) -> dict[str, IndexItem]:
        """Read the medium of the library folder each torrent was filed in, as its seeding records say it.

        Args:
            filed_in: The folder of each of a torrent's records, by lower-case hash; ``""`` for one that says none.

        Returns:
            The medium by hash. A torrent whose records do not all say one folder has none: it was filed as several
            media, or part of it is known by nothing.
        """
        folders = {hash_: next(iter(said)) for hash_, said in filed_in.items() if len(said) == 1 and "" not in said}
        media = self._media_in(set(folders.values())) if self._media_in is not None and folders else {}
        return {hash_: media[folder] for hash_, folder in folders.items() if folder in media}

    def _medium(
        self,
        store: AcquireStore,
        journeys: _TunnelsByHash,
        item: TorrentItem,
        wanted: WantedItem | None,
        corrected: CorrectedMedia,
        filed: IndexItem | None,
        held_poster: Callable[[MediaRef, Literal["movie", "show"]], HeldPoster | None] | None,
    ) -> _Medium:
        """Name the medium an entry carries: its wanted row's, else its journey's, its folder's, or its name's.

        Args:
            store: The open store.
            journeys: The journeys of the listed torrents.
            item: The client's entry.
            wanted: The acquisition that grabbed it, if any.
            corrected: The torrents whose folder holds another medium since.
            filed: The medium of the library folder it was filed in, if one is known.
            held_poster: Reads what the library holds to draw a medium with, if anything does.

        Returns:
            What is known of it.
        """
        tunnel = journeys.by_hash(item.hash.lower())
        since = corrected.key_of(item.hash, tunnel)
        identified = (
            self._corrected.identified(store, wanted, tunnel) if self._corrected is not None and since is None else None
        )
        if identified is not None and wanted is not None:
            # IDENTIFIED OTHERWISE THAN ASKED, filed or not: named and drawn as En cours does, and it leads there.
            return _Medium(
                title=identified.title or item.name,
                kind=wanted.kind,
                season=wanted.season,
                episode=wanted.episode,
                ids=ids_of_keys(identified.keys),
                poster=identified.poster,
                folder=_folder_of(store, item.hash.lower(), tunnel),
                asked_for=asked_title(store, wanted.followed_id),
            )
        if since is None and (other := taken_instead(store, wanted)) is not None:
            # NAMED BY WHAT IT HOLDS, with neither the ids nor the poster of the film it was asked for.
            return _Medium(
                title=other,
                kind="movie",
                season=None,
                episode=None,
                ids=None,
                poster=None,
                folder=_folder_of(store, item.hash.lower(), tunnel),
                asked_for=asked_title(store, wanted.followed_id if wanted is not None else None),
            )
        # ITS FOLDER CORRECTED SINCE, it is what the library holds there, no longer what its journey filed.
        since = held_instead(store, wanted, since)
        asked_id = wanted.followed_id if wanted is not None else tunnel.followed_id if tunnel is not None else None
        followed_id = asked_id if since is None else None
        card = store.follow.card(followed_id) if followed_id is not None else None
        kind: DownloadKind
        season: int | None
        episode: int | None
        ids: MediaRef | None
        named: str | None = None
        if wanted is not None:
            kind, season, episode = wanted.kind, wanted.season, wanted.episode
            ids = wanted.media_ref if since is None else ids_of(since)
        elif tunnel is not None and tunnel.kind is not None:
            kind, season, episode = tunnel.kind.value, tunnel.season, tunnel.episode
            ids = ids_of(since or tunnel.media_key)
        else:
            kind, season, episode = _kind_of_name(item.name)
            ids = ids_of(since or tunnel.media_key) if tunnel is not None else None
            # A FILM'S FOLDER AND A NAME THAT NUMBERS A SEASON contradict each other: nothing is said.
            if ids is None and filed is not None and (filed.kind == "show" or kind == "movie"):
                ids, named = filed.media_ref(), filed.title
                kind = "season" if filed.kind == "show" and kind == "movie" else kind
        # NOTHING GRABBED IT: its own journey names it, as what is owed on it and its notifications do.
        own = None
        if since is None and wanted is None:
            own = journey_medium(store, tunnel, self._tunnels.filed_by)
        if own is not None:
            ids = ids or own.ids
        medium_kind: Literal["movie", "show"] = "movie" if kind == "movie" else "show"
        title = (
            (follow_title(store, followed_id) if since is None else library_title(since, medium_kind))
            or (None if own is None else own.title)
            or named
            or item.name
        )
        asked = asked_title(store, wanted.followed_id) if wanted is not None and since is not None else None
        poster = library_poster(ids, medium_kind) or (None if card is None else card.poster_url)
        # NO POSTER ON ITS FOLLOW: the card draws what the library's tile of the same medium draws, so one
        # film is never drawn with a poster on one screen and none, or another, on the other.
        held = held_poster(ids, medium_kind) if poster is None and ids is not None and held_poster is not None else None
        return _Medium(
            title=title,
            kind=kind,
            season=season,
            episode=episode,
            ids=ids,
            poster=poster,
            folder=_folder_of(store, item.hash.lower(), tunnel),
            asked_for=asked if asked != title else None,
            held_poster=held,
        )

    def _deadline(
        self, item: TorrentItem, obligations: Sequence[SeedObligation], economies: Mapping[str, TrackerEconomyConfig]
    ) -> int | None:
        """Say when the entry's obligation is met by seed time.

        The date is the row's one deadline (``acquire.obligations.deadline_of``): the instant its seeding is
        counted from, written once by the first sweep that read the torrent seeding, plus the seed time
        owed. It was computed again from each sweep's reading of the client's seed counter, which an idle
        torrent does not run with the wall clock: a date said known, to the minute, moved at each hourly
        sweep (preprod reading, 2026-12-26). A row no sweep read seeding has nothing stored to date it:
        it is dated from the end of its download, or by the live estimate while that one runs.

        Args:
            item: The client's entry.
            obligations: Its unreleased obligations.
            economies: Each tracker's economy now: a row owes the binding seed time (``acquire.obligations.judge``,
                row 960), the stricter of its written floor and today's.

        Returns:
            The latest of the unmet rows' dates; ``None`` when none is unmet or the client reports no seed
            time.
        """
        seeded = item.seeding_time_s
        judged = zip(obligations, _verdicts(obligations, economies), strict=True)
        unmet = [(row, verdict) for row, verdict in judged if row.breached_at is None and not verdict.met]
        if seeded is None or not unmet:
            return None
        now = int(self._clock())
        ended_at = item.completion_on if item.state.lower() in _SEEDING_STATES else None
        return max(
            _met_by_time_at(row, verdict.rule.binding.min_seed_time_s, seeded, now, ended_at=ended_at)
            for row, verdict in unmet
        )

    def _deadline_state(
        self,
        item: TorrentItem,
        tracker: str | None,
        obligations: Sequence[SeedObligation],
        *,
        released: bool,
        economies: Mapping[str, TrackerEconomyConfig],
    ) -> tuple[DeadlineState, str | None]:
        """Say what the entry's deadline is, so a missing date never reads as nothing owed.

        Unknown is never free: an entry with no obligation row at all still owes its tracker's
        rules, and an open row whose rules are not written (``acquire.obligations.rules_unwritten``)
        is said even beside a dated one — a date would read as the end of what is owed — and whatever
        stamp it carries: the judge says such a row's stamp as it is and leaves each reader to keep on
        ``unwritten``, so a stamped one is unknown here, never « met ».

        Args:
            item: The client's entry.
            tracker: The configured tracker it runs on, ``None`` when none.
            obligations: Its unreleased obligations.
            released: Whether it has released obligations (the only ones it has when *obligations*
                is empty).
            economies: Each tracker's economy now.

        Returns:
            The state, ``dated`` only when :meth:`_deadline`'s date is the whole of what is owed;
            and for ``rulesUnwritten`` the tracker whose rules are not written, else ``None``.
        """
        providers = self._config.tracker.providers
        if not obligations:
            if released:
                return "released", None
            if tracker is None:
                return "rulesUnknown", None
            return ("owedUndated", None) if tracker in economies else ("rulesUnwritten", tracker)
        judged = list(zip(obligations, _verdicts(obligations, economies), strict=True))
        if all(verdict.nothing_owed for _row, verdict in judged):
            return "nothingOwed", None
        judged = [(row, verdict) for row, verdict in judged if not verdict.nothing_owed]
        # An open row whose rules are not written is unmet whatever its stamp says: nothing is known to meet it.
        unmet = [
            (row, verdict)
            for row, verdict in judged
            if row.breached_at is None and (verdict.unwritten or not verdict.met)
        ]
        if not unmet:
            return ("met" if any(verdict.met for _row, verdict in judged) else "breached"), None
        unwritten = [row.source_tracker for row, verdict in unmet if verdict.unwritten]
        if unwritten:
            # The tracker whose rules are missing is the row's, which need not be the entry's own.
            named = [name for name in unwritten if name in providers]
            return ("rulesUnwritten", named[0]) if named else ("rulesUnknown", None)
        return ("seedTimeUnknown" if item.seeding_time_s is None else "dated"), None

    def _deferrals(self, entries: Sequence[TorrentItem]) -> dict[str, DownloadDeferral]:
        """Classify the finished entries the ingest leaves for later.

        The ingest never takes an entry already ingested or one its triage skips (a cross-seed),
        so neither waits on anything. The ratio floor is the global ``ingest.min_ratio`` alone (rows
        826, 832): no tracker has a floor of its own, so a ratio deferral names neither a tracker nor
        a tracker's minimum (the contract serves only a tracker's own floor there). A staging layout
        that cannot be resolved defers nothing, as the watcher's poll does.

        Args:
            entries: This instance's entries.

        Returns:
            Lower-case hash → its deferral.
        """
        from personalscraper.api.torrent import triage_skip_reason  # noqa: PLC0415
        from personalscraper.ingest.deferral import classify_deferrals, deferral_probe_dirs  # noqa: PLC0415
        from personalscraper.ingest.tracker import TRACKER_FILE_NAME, IngestTracker  # noqa: PLC0415

        completed = [item for item in entries if item.progress >= 1.0]
        if not completed:
            return {}
        try:
            dirs = deferral_probe_dirs(self._config)
        except Exception:  # a staging layout that cannot be resolved must not fail the read
            log.warning("app.trackers.downloads.deferral_dirs_unavailable", exc_info=True)
            return {}
        ingested = frozenset(IngestTracker(tracker_path=self._config.paths.data_dir / TRACKER_FILE_NAME).load())
        scope = self._config.torrent.active_scope()
        skipped = frozenset(item.hash for item in completed if triage_skip_reason(item, scope) is not None)
        found: dict[str, DownloadDeferral] = {}
        for item in completed:
            reason = classify_deferrals(
                [item],
                min_ratio=self._config.ingest.min_ratio,
                ingest_dir=dirs[-1],
                min_free_gb=self._config.thresholds.min_free_space_staging_gb,
                staging_probe_dirs=dirs,
                exclude_hashes=ingested | skipped,
            ).get(item.hash)
            if reason is None:
                continue
            found[item.hash.lower()] = DownloadDeferral(reason=reason, tracker=None, minimum_ratio=None)
        return found


def _publication_marks(store: AcquireStore) -> dict[str, Provenance]:
    """Mark the torrents the publications name, by the hash built here or the tracker's own.

    One the tracker is not known to have taken, unanswered or refused, marks nothing.

    Args:
        store: The open store.

    Returns:
        Lower-case hash → ``"published"`` or ``"draft"``; two origins holding the same files build
        one torrent, which is published as soon as one of them is.
    """
    marks: dict[str, Provenance] = {}
    for row in store.publications.all():
        mark: Provenance
        if row.state in ("sent", "listed"):
            mark = "published"
        elif row.state in ("draft", "draft_missing"):
            mark = "draft"
        else:
            continue
        for held in (row.info_hash, row.site_hash):
            if held is not None and marks.get(held) != "published":
                marks[held] = mark
    return marks


@lru_cache(maxsize=8192)
def _kind_of_name(name: str) -> tuple[DownloadKind, int | None, int | None]:
    """Read from a torrent's name what it carries.

    Args:
        name: The torrent's name.

    Returns:
        ``(kind, season, episode)``: an episode when one season and one episode are numbered, a
        season pack when only a season is (of no one season when several are), else a film.
    """
    from guessit import guessit  # noqa: PLC0415 — local import keeps module load light

    try:
        guessed = guessit(name)
    except Exception:  # noqa: BLE001 — guessit's failures are many; an unreadable name numbers nothing
        return "movie", None, None
    season = guessed.get("season")
    episode = guessed.get("episode")
    if isinstance(season, list):
        return "season", None, None
    if not isinstance(season, int):
        return "movie", None, None
    if isinstance(episode, int):
        return "episode", season, episode
    return "season", season, None


def _folder_of(store: AcquireStore, info_hash: str, tunnel: Tunnel | None) -> str | None:
    """Find the staging folder the engine holds for a torrent.

    Args:
        store: The open store.
        info_hash: The torrent's hash.
        tunnel: Its tunnel, if any.

    Returns:
        The folder the tunnel carries while its medium is not filed, else the folder its grab's
        record is in while it is not dispatched; ``None`` otherwise.
    """
    if tunnel is not None and not tunnel.filed and tunnel.folder_left_at is None and tunnel.folder_taken_by is None:
        if tunnel.staging_path is not None:
            return tunnel.staging_path
    row = store.provenance.by_hash(info_hash)
    return row.current_path if row is not None and row.dispatched_at is None else None


def _met_by_time_at(row: SeedObligation, owed_s: int, seeded: int, now: int, *, ended_at: int | None = None) -> int:
    """Date one unmet row: when its seed time is reached.

    The client's seed counter stands still while nobody asks for the torrent: ``now`` plus what it leaves owed
    moved later at each read (replay of 2027-01-01). Between two sweeps the date is read off instants that do not move.

    Args:
        row: The obligation.
        owed_s: The binding seed time it owes.
        seeded: The client's live seed time for its torrent.
        now: The read's instant.
        ended_at: When its download ended, for a torrent seeding now; ``None`` otherwise.

    Returns:
        The first of these that is not past:

        * the row's one deadline (``acquire.obligations.deadline_of``) when a sweep read the torrent seeding:
          ``seeding_since``, stored once, plus the seed time owed, the date the deletion's dialog and its
          refusal say too;
        * before that sweep, the end of a download made for this row plus the seed time owed: no seeding
          counts before it;
        * the last sweep's reading plus what it left owed, once the stored date has passed unmet (the torrent
          did not seed without a break; the next sweep writes the date again).

        Else ``now`` plus what the live figure leaves owed: a download in progress, a paused torrent, one the
        client already held.
    """
    live = now + max(0, owed_s - seeded)
    if row.absent_since is not None:
        return live
    if row.seeding_since is None:
        ended = None if ended_at is None or ended_at < row.added_at else ended_at + owed_s
        return live if ended is None or ended < now else ended
    stored = deadline_of(row, owed_s)
    if stored is not None and (stored >= now or live <= now):
        return stored
    if row.observed_at is None or row.observed_seed_time_s is None:
        return live
    read = row.observed_at + owed_s - row.observed_seed_time_s
    return live if read < now else read


def _verdicts(obligations: Sequence[SeedObligation], economies: Mapping[str, TrackerEconomyConfig]) -> list[Verdict]:
    """Judge an entry's unreleased rows: THE one judgement (``acquire.obligations.judge``, row 960).

    Args:
        obligations: Its unreleased obligations.
        economies: Each tracker's economy now.

    Returns:
        One verdict per row, in order; a breached row's stamp stands as it is (a done act).
    """
    return [judge(row, economies) for row in obligations]
