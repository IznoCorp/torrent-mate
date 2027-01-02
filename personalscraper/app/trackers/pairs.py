"""An origin torrent's cross-seed, tracker by tracker (K6 DESIGN § 2.7).

:class:`PairsRead` is the one reading of the pairs: ``readDownloads``, ``readTrackers`` and
``readMediaCrossSeed`` all take theirs from it, so a count and the rows it counts cannot differ (§ 13).
It reads ``acquire.db``, the tunnels and the queue; it calls no tracker and no client.

``active``, ``stopped``, ``error`` and ``noMatch`` are the stored row's. A pair with no row is
``trackerWithout`` when its tracker takes no medium of that kind, else ``notSearched``. What a
publication of the pair became is read from the publication's own row, which outlives the pair's
(K7 DESIGN § 2.10).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import cache
from typing import TYPE_CHECKING, Final, Literal, Protocol

from personalscraper.acquire.cross_seed_reach import trackers_for_release
from personalscraper.acquire.title_ids import AcquireTitleIds
from personalscraper.api.torrent import is_ratio
from personalscraper.api.tracker import DraftKeeper
from personalscraper.app.supervisor.model import CrossSeedAct
from personalscraper.app.trackers.corrected import CorrectedMedia, CorrectedMediaRead
from personalscraper.app.trackers.entries import is_cross_seed
from personalscraper.app.trackers.entry_tracker import TRACKER_BASE_URLS, EntryTracker
from personalscraper.app.trackers.one_reading import journeys_once, read_once
from personalscraper.app.trackers.title_ids import TunnelTitleIds

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.domain import (
        CrossSeedPair,
        CrossSeedPublication,
        CrossSeedPublicationState,
        CrossSeedReason,
        CrossSeedStopCause,
        CrossSeedUploadIssue,
        CrossSeedVia,
    )
    from personalscraper.api.torrent._base import TorrentItem
    from personalscraper.api.tracker._publish import TorrentPublisher
    from personalscraper.app.supervisor.model import CrossSeedJob
    from personalscraper.app.tunnels.model import Tunnel
    from personalscraper.conf.models.config import Config

__all__ = [
    "CROSS_SEED_FAILURES",
    "CrossSeedPairView",
    "PairsRead",
    "PublicationView",
    "TorrentCrossSeed",
    "draft_pages",
    "held_by_another",
]

#: The six words a pair reads (the contract's ``CrossSeedPair.state``).
type PairWord = Literal["active", "stopped", "trackerWithout", "error", "noMatch", "notSearched"]

#: The reasons that are a failure, the attempt or the engine not finishing: every other one is a mismatch.
#: Seven of a search, and the two of an upload.
CROSS_SEED_FAILURES: Final[frozenset[str]] = frozenset(
    {
        "fetch_failed",
        "verify_timeout",
        "recheck_failed",
        "magnet_not_supported",
        "parse_failed",
        "inject_failed",
        "obligation_write_failed",
        "creation_failed",
        "publish_failed",
    }
)


#: What the contract calls a publication, from its stored state; a state not named here reads none:
#: nothing was sent, or it is known not to be online.
type PublicationStatus = Literal["pending", "listed", "unanswered", "draft", "draft_missing"]
_STATUSES: Final[Mapping[CrossSeedPublicationState, PublicationStatus]] = {
    "sent": "pending",
    "listed": "listed",
    "unanswered": "unanswered",
    "draft": "draft",
    "draft_missing": "draft_missing",
}

#: The acts that send a pair's torrent to its tracker.
_UPLOADS: Final = frozenset({CrossSeedAct.UPLOAD, CrossSeedAct.DRAFT})


@dataclass(frozen=True)
class PublicationView:
    """A publication that may be online, or its draft (the contract's ``CrossSeedPublication``).

    Attributes:
        status: Where it stands.
        sent_at: When the request left; ``None`` while a draft, and on ``draft_missing`` when the
            draft was first not found.
        draft_at: When the draft was sent; ``None`` for a publication never drafted.
        draft_url: The draft's page on the tracker; ``None`` for a publication never drafted.
        discardable: Whether the draft's identifier is recorded, which ``discardCrossSeedDraft`` deletes by;
            a draft the list found by its title alone has none (K7 DESIGN § 2.13), and ``False`` for a
            publication never drafted.
        corrected_since: Whether the medium was corrected after the publication or its draft was written: its page
            may describe the former one, and only its person can put it right on the site.
    """

    status: PublicationStatus
    sent_at: float | None = None
    draft_at: float | None = None
    draft_url: str | None = None
    discardable: bool = False
    corrected_since: bool = False


@dataclass(frozen=True)
class CrossSeedPairView:
    """One origin torrent on one other tracker, as it is read (the contract's ``CrossSeedPair``).

    Attributes:
        tracker: The other tracker.
        state: Where the pair stands.
        reason: On ``error``, the last attempt's code.
        candidate: On ``active`` and ``error``, the candidate's release name.
        via: On ``active`` and ``error``, how the pair got its candidate.
        tracker_reason: On ``publish_failed``, the tracker's own words on the refusal.
        upload_issue: On ``error``, why TorrentMate sent nothing.
        publication: The publication that may be online, or its draft.
        wait_reason: On ``notSearched``, what it waits on.
        at: When an ``active``, ``error`` or ``noMatch`` state was taken, Unix epoch seconds.
        stopped_at: On ``stopped``, when it stopped.
        stop_cause: On ``stopped``, why.
        entry_hash: On ``active``, the cross-seed's own client entry.
        adopted: On ``active``, the entry is the operator's own torrent, which no stop removes.
        entry_shared: On ``active``, another running pair holds the entry, which then outlives this one.
        excluded: Whether the pair, or its title, is excluded from the engine's passes.
        searching: Whether a search asked by hand is queued or running for it.
        uploading: Whether a publication or a draft is.
    """

    tracker: str
    state: PairWord
    reason: CrossSeedReason | None = None
    candidate: str | None = None
    via: CrossSeedVia | None = None
    tracker_reason: str | None = None
    upload_issue: CrossSeedUploadIssue | None = None
    publication: PublicationView | None = None
    wait_reason: Literal["downloading", "quota"] | None = None
    at: float | None = None
    stopped_at: float | None = None
    stop_cause: CrossSeedStopCause | None = None
    entry_hash: str | None = None
    adopted: bool = False
    entry_shared: bool = False
    excluded: bool = False
    searching: bool = False
    uploading: bool = False

    @property
    def drafted(self) -> bool:
        """Whether its tracker keeps its torrent as a draft, or may still: neither searched nor uploaded then."""
        return self.publication is not None and self.publication.status in ("draft", "draft_missing")


@dataclass(frozen=True)
class TorrentCrossSeed:
    """An origin's cross-seed (the contract's ``TorrentCrossSeed``).

    Attributes:
        pairs: One per other tracker, in the configuration's order.
        title_excluded: Whether the whole title is excluded.
    """

    pairs: tuple[CrossSeedPairView, ...]
    title_excluded: bool


class _TunnelsByHash(Protocol):
    """The slice of the tunnel repository the title keys need."""

    def by_hash(self, info_hash: str) -> Tunnel | None:
        """Return a torrent's tunnel, or ``None``."""
        ...

    def by_hashes(self, hashes: Iterable[str]) -> dict[str, Tunnel]:
        """Return the tunnel of each torrent of a list that has one."""
        ...


class PairsRead:
    """Reads the pairs of the client's origin torrents."""

    def __init__(
        self,
        tunnels: _TunnelsByHash,
        asked: Callable[[], Iterable[CrossSeedJob]],
        *,
        draft_url: Callable[[str, str | None], str | None] = lambda _tracker, _draft_id: None,
        corrected: CorrectedMediaRead | None = None,
    ) -> None:
        """Wire the read.

        Args:
            tunnels: The tunnels, whose ids name a title too.
            asked: The cross-seed requests still queued or running.
            draft_url: The page of a draft on its tracker, given the tracker and the draft's id;
                ``None`` for a tracker that keeps no draft.
            corrected: Reads the torrents whose folder was corrected since; ``None`` knows of none.
        """
        self._tunnels = tunnels
        self._asked = asked
        self._draft_url = draft_url
        self._corrected = corrected

    def origins(self, store: AcquireStore) -> dict[str, str]:
        """Say whose copy each cross-seed entry a pair names is.

        Args:
            store: The open acquire store.

        Returns:
            Each running or attempted entry's lower-case hash → its origin's.
        """
        return {held: pair.source_hash for pair in store.cross_seed_pairs.all() for held in _entries_of(pair)}

    def read(
        self,
        config: Config,
        store: AcquireStore,
        entries: Sequence[TorrentItem],
        journeys: _TunnelsByHash | None = None,
    ) -> dict[str, TorrentCrossSeed]:
        """Read the cross-seed of every origin among some client entries.

        An entry is a cross-seed's own, so no origin, when a pair names it or when it carries the
        instance's cross-seed tag. A torrent kept for the ratio (RWK) is none either: its files are
        never searched elsewhere.

        Args:
            config: The configuration, its cross-seed switches as they are now.
            store: The open acquire store.
            entries: Entries of the client.
            journeys: Their journeys, where the caller read them together; ``None`` reads them.

        Returns:
            Each origin's lower-case hash → its cross-seed.
        """
        stored: dict[str, dict[str, CrossSeedPair]] = {}
        named: set[str] = set()
        holders: dict[str | None, list[CrossSeedPair]] = {}
        for pair in store.cross_seed_pairs.all():
            stored.setdefault(pair.source_hash, {})[pair.tracker] = pair
            named.update(_entries_of(pair))
            holders.setdefault(pair.entry_hash, []).append(pair)
        asked: dict[str, set[str | None]] = {}
        uploads: set[tuple[str, str | None]] = set()
        for job in self._asked():
            if job.act in _UPLOADS:
                uploads.add((job.info_hash.lower(), job.tracker))
            elif job.act is CrossSeedAct.SEARCH and job.by_hand:
                asked.setdefault(job.info_hash.lower(), set()).add(job.tracker)
        publications = {(row.source_hash, row.tracker): row for row in store.publications.all()}
        scope = config.torrent.active_scope()
        entry_tracker = EntryTracker(config)
        hashes = [item.hash for item in entries]
        corrected = CorrectedMedia() if self._corrected is None else self._corrected.read(store, hashes)
        known = AcquireTitleIds(read_once(store, hashes))
        titles = TunnelTitleIds(known, journeys or journeys_once(self._tunnels, hashes), lambda _hash: corrected)
        spent = store.cross_seed.daily_searches_remaining(config.cross_seed.max_searches_per_day) == 0

        found: dict[str, TorrentCrossSeed] = {}
        for item in entries:
            info_hash = item.hash.lower()
            if info_hash in named or is_ratio(item) or is_cross_seed(item, scope):
                continue
            origin = entry_tracker.of(item)
            rows = stored.get(info_hash, {})
            switched = switched_trackers(config, origin)
            # A stored row keeps its tracker listed, so switching one off erases neither « stoppé » nor « actif ».
            listed = [name for name in config.tracker.providers if name in switched or name in rows]
            listed += sorted(set(rows) - set(listed))
            keys = titles.keys_of(info_hash)
            # The name is parsed only when a pair has nothing stored to say: the read is polled.
            unknown = any(name not in rows or rows[name].state is None for name in listed)
            reached = trackers_for_release(config.tracker, item.name) if unknown else frozenset()
            wait: Literal["downloading", "quota"] | None = None
            if item.progress < 1.0:
                wait = "downloading"
            elif spent:
                wait = "quota"
            by_hand = asked.get(info_hash, set())
            pairs = []
            for name in listed:
                excluded = store.cross_seed_pairs.is_excluded(info_hash, name, keys)
                view = _view(name, rows.get(name), takes=name in reached, wait=wait, excluded=excluded, holders=holders)
                view = replace(view, publication=self._publication(publications.get((info_hash, name)), corrected))
                # A request naming no tracker asks those a pass could search.
                searching = name in by_hand or (
                    None in by_hand
                    and name in switched
                    and not excluded
                    and not view.drafted
                    and view.state not in ("active", "trackerWithout")
                )
                pairs.append(replace(view, searching=searching, uploading=(info_hash, name) in uploads))
            found[info_hash] = TorrentCrossSeed(
                pairs=tuple(pairs),
                # No pair is excluded under an empty tracker name, so this asks the title alone.
                title_excluded=store.cross_seed_pairs.is_excluded(info_hash, "", keys),
            )
        return found

    def _publication(self, row: CrossSeedPublication | None, corrected: CorrectedMedia) -> PublicationView | None:
        """Say what a pair's publication reads.

        Args:
            row: The stored publication, if any.
            corrected: The torrents whose folder was corrected since.

        Returns:
            Its view; ``None`` when nothing of it may be on the tracker.
        """
        if row is None or (status := _STATUSES.get(row.state)) is None:
            return None
        # Its tunnel is read only where something was corrected: the list is polled.
        correction = (
            None
            if corrected.empty
            else corrected.correction_of(row.source_hash, self._tunnels.by_hash(row.source_hash))
        )
        return PublicationView(
            status=status,
            sent_at=row.sent_at,
            draft_at=row.draft_at,
            draft_url=None if row.draft_at is None else self._draft_url(row.tracker, row.draft_id),
            discardable=row.draft_at is not None and row.draft_id is not None,
            corrected_since=correction is not None and correction.opened_at >= int(row.prepared_at),
        )


def draft_pages(publishers: Callable[[], Mapping[str, TorrentPublisher]]) -> Callable[[str, str | None], str | None]:
    """Name a draft's page by the publisher that keeps its tracker's drafts.

    Args:
        publishers: Builds the publisher of each tracker; asked once, at the first page named.

    Returns:
        The page of a draft, given its tracker and id; ``None`` for a tracker that keeps no draft.
    """
    built = cache(publishers)

    def page(tracker: str, draft_id: str | None) -> str | None:
        """Name one draft's page.

        Args:
            tracker: The tracker keeping it.
            draft_id: Its id there, ``None`` when the tracker never gave one.

        Returns:
            The page, or ``None``.
        """
        publisher = built().get(tracker)
        return publisher.draft_url(draft_id) if isinstance(publisher, DraftKeeper) else None

    return page


def _entries_of(pair: CrossSeedPair) -> list[str]:
    """Return the client entries a pair names: its running one, and the one being injected.

    Args:
        pair: A stored pair.

    Returns:
        Their lower-case hashes.
    """
    return [held.lower() for held in (pair.entry_hash, pair.attempt_hash) if held is not None]


def held_by_another(pair: CrossSeedPair, holders: Iterable[CrossSeedPair]) -> bool:
    """Whether another running pair holds a pair's entry: two origins with the same files share one.

    Args:
        pair: A pair.
        holders: The stored pairs naming its entry.

    Returns:
        ``True`` when one of them, not *pair* itself, runs.
    """
    own = (pair.source_hash, pair.tracker)
    return any(one.state == "active" and (one.source_hash, one.tracker) != own for one in holders)


def switched_trackers(config: Config, origin: str | None) -> set[str]:
    """Return the trackers an origin's cross-seed is switched on for.

    Args:
        config: The configuration, its cross-seed switches as they are now.
        origin: The origin torrent's own tracker, ``None`` when unknown.

    Returns:
        Every other tracker with a client, enabled and switched on.
    """
    return {
        name
        for name, provider in config.tracker.providers.items()
        if name in TRACKER_BASE_URLS and name != origin and provider.enabled and provider.cross_seed
    }


def _view(
    tracker: str,
    row: CrossSeedPair | None,
    *,
    takes: bool,
    wait: Literal["downloading", "quota"] | None,
    excluded: bool,
    holders: Mapping[str | None, Sequence[CrossSeedPair]],
) -> CrossSeedPairView:
    """Say what one pair reads.

    Args:
        tracker: The pair's tracker.
        row: Its stored row, if any.
        takes: Whether the tracker takes a medium of the origin's kind.
        wait: What a pair never searched waits on.
        excluded: Whether it is excluded.
        holders: Every stored pair, by the entry it names.

    Returns:
        The pair; each field only on the states the contract gives it.
    """
    # A row with no state is a first attempt still in progress: nothing was found yet.
    if row is None or row.state is None:
        if not takes:
            return CrossSeedPairView(tracker=tracker, state="trackerWithout", excluded=excluded)
        return CrossSeedPairView(tracker=tracker, state="notSearched", wait_reason=wait, excluded=excluded)
    if row.state == "stopped":
        return CrossSeedPairView(
            tracker=tracker, state="stopped", stopped_at=row.stopped_at, stop_cause=row.stop_cause, excluded=excluded
        )
    found = row.state in ("active", "error")
    return CrossSeedPairView(
        tracker=tracker,
        state=row.state,
        reason=row.reason if row.state == "error" else None,
        candidate=row.candidate if found else None,
        via=row.via if found else None,
        tracker_reason=row.tracker_reason if row.state == "error" and row.reason == "publish_failed" else None,
        upload_issue=row.upload_issue if row.state == "error" else None,
        at=row.at,
        entry_hash=row.entry_hash if row.state == "active" else None,
        adopted=row.state == "active" and row.adopted,
        entry_shared=row.state == "active"
        and row.entry_hash is not None
        and held_by_another(row, holders.get(row.entry_hash, ())),
        excluded=excluded,
    )
