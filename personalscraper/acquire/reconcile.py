"""Wanted ↔ library ↔ torrent-client reconciliation (P0-B.3).

The missing §5 link: a ``grabbed`` wanted row used to freeze forever — nothing
ever compared it back to the library (is the episode/movie actually THERE?)
or to the torrent client (is the torrent even still around?). This module is
the single reconciliation pass, pure over the acquire ports:

- ``grabbed``/``pending``/``searching`` + the library owns the work → ``done``
  (an owned work must never be searched or re-fetched — covers the
  resurrected-then-indexed shape);
- a SEASON row whose pack reached the library incomplete → ``fallback_episodes``
  + the missing episodes queued individually (R6, see below);
- ``grabbed`` + torrent vanished + NOT owned     → back to ``pending``
  (the grab never landed; cadence/cutoff pacing takes over again). « Vanished »
  is CONFIRMED: absent from a reading of the client, and from a later one the
  confirmation delay past the first (row 705). One reading lacking the torrent
  only marks it (``watch_state`` key ``absent_since:<hash>``) and acts on nothing;
- ``grabbed`` + torrent still present            → left alone (downloading /
  seeding — the pipeline will land it, then the next pass closes it).

With the tunnels on (K4b P10, DESIGN § 2.6), the caller hands the tunnels
(:class:`VanishedReleases`) and a vanished torrent first closes its tunnel
(``torrent_removed``); the removed hash is then remembered as tried and the row
requeued, so the next search seeks another release (ruling O-5 A). A tunnel that
still carries the medium (staged, or its execution running) keeps the row in
flight, and a vanished torrent whose work the library owns ends its tunnel
``done``. A torrent still held whose tunnel closed ``files_absent`` (its files
gone from a volume still mounted) is tried and requeued the same way. Handed
nothing, the sweep is today's.

Season rows (``kind == "season"``) go through the SAME sweep. Their ownership
answer cannot come from the per-file ``ownership.owns`` port (it has no
season-level notion), so it is derived from the aired catalog instead: a season
row is « owned » iff its follow's cached catalog lists at least one aired
episode for that season AND every one of them is owned. Any blind spot — no
``followed_id``, an unreadable or empty catalog, an ownership lookup that raised
— answers « no answer », so the row falls through to the hash paths (vanished →
requeue, intent → confirm, else in flight) rather than being mis-closed.
Skipping season rows wholesale was the original bug: a ``grabbed`` season could
never close ``done``, a vanished season torrent was never requeued, and a
crash-window ``searching`` season was never confirmed.

Closing on FULL ownership alone left a second hole, and it took four days of
« en vol » on media already shelved to find it. A season is a bet on one release
carrying the whole thing; when that release lands and turns out incomplete — the
« Les Groos » S01 pack carried 12 of the 13 episodes TVDB declares aired — the
bet is over and lost, but the row was frozen: never fully owned, so never
closed; its torrent still seeding, so never requeued; and walked by neither
pass, so never aged out by a cutoff. The missing episode was wanted by nobody.
So a season row whose journey reached ``dispatched``/``reconciled`` while
episodes are still missing now takes the R6 exit — ``fallback_episodes``, with
exactly the missing episodes re-queued individually
(:func:`~personalscraper.acquire._season_fallback.fall_back_to_episodes`, shared
with the cutoff trigger). The journey status is the signal, never the torrent's
progress: a complete download still has ingest, sort, scrape and dispatch ahead
of it.

Download events (O4, seed-caps D6-D9): the same sweep is the single truthful
observation point for download progress, so it also emits ``DownloadStarted``
/ ``DownloadProgressed`` / ``DownloadCompleted`` for every open hash-carrying
row present in the client. Exactly-once semantics come from the advisory
``download_marks`` table: the mark is persisted BEFORE the emit
(emit-after-persist — a crash between persist and emit loses that emit rather
than duplicating it), and marks are pruned when the hash leaves the open set.

Import direction: acquire/ downward only — ownership arrives through the
``core.ownership.OwnershipChecker`` port (never the indexer implementation),
client state as a ``{hash: TorrentItem}`` mapping gathered by the caller.
Called from the ``follow detect`` and ``grab`` CLIs (commands/ composition
layer), and its counts land in their observable run rows
(``steps_json.counts``).
"""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from personalscraper.acquire._provenance_store import LANDED_JOURNEY_STATUSES
from personalscraper.acquire._season_fallback import fall_back_to_episodes
from personalscraper.acquire.domain import TORRENT_GONE, aired_of_season
from personalscraper.acquire.events import DownloadCompleted, DownloadProgressed, DownloadStarted, TorrentRemoved
from personalscraper.acquire.grab_obligation import confirm, unconfirmed, withdraw
from personalscraper.acquire.obligations import DEFAULT_CONFIRM_ABSENT_AFTER_S
from personalscraper.acquire.ratio_cost import GrabCost, RatioCost
from personalscraper.core.ownership import (
    OWNERSHIP_UNKNOWN,
    OwnershipUnknown,
    TellsAwaitingIndex,
    TellsUnknown,
    reason_of,
)
from personalscraper.episode_names import episodes_said
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from collections.abc import Callable

    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.domain import WantedItem
    from personalscraper.api.torrent._base import TorrentItem
    from personalscraper.core.event_bus import EventBus
    from personalscraper.core.ownership import OwnershipChecker

log = get_logger("acquire.reconcile")

#: How long a video linked to nothing, owed by no filing, is waited for after the filing before the row is judged.
INDEX_DOUBT_S = 86_400

#: ``watch_state`` namespace of the absence marks: the first sweep that read a hash absent from the client.
#: One reading lacking a torrent is no removal (a client restarting answers before its torrents are loaded):
#: the row is acted on only when a later reading, the confirmation delay past the first, lacks it too — the
#: obligation sweep's own rule and delay (row 705, the port of production's hotfix ad01bfab7).
ABSENT_SINCE = "absent_since:"

# D8 — DownloadProgressed fires on these crossings only, highest-first so a
# single pass emits at most ONE Progressed (a 0 → 0.60 jump emits 50, never
# 25 then 50).
_PROGRESS_THRESHOLDS: tuple[int, ...] = (75, 50, 25)

# What _resolve_provider answers when no obligation names the tracker.
_UNKNOWN_PROVIDER = "unknown"


def _list_open_rows(store: AcquireStore) -> list[WantedItem]:
    """Return every OPEN wanted row (grabbed / searching / available / pending).

    The four statuses of ``OPEN_WANTED_STATUSES``, fetched through the
    per-status listers — the single row set both the reconciliation sweep and
    the download-event emission pass walk.

    Args:
        store: The acquire store.

    Returns:
        The open rows, grabbed first (sweep-order is not semantic).
    """
    return [
        *store.wanted.list_grabbed(),
        *store.wanted.list_searching(),
        *store.wanted.list_available(),
        *store.wanted.list_pending(),
    ]


def _end_finished_requests(store: AcquireStore, *, now: int) -> int:
    """Remove every one-off request whose rows are all closed (DESIGN § 2.7).

    A request (``scope = 'request'``, O-2 A) lives for its season: it ends when nothing of it is
    open any more (``done``, ``abandoned`` or ``fallback_episodes``): its season row and the
    episodes a fallback re-queued, or the episodes alone of a season mostly held. A request with
    no row at all is never ended: the ask writes its rows in the same transaction as the request,
    so none means nothing was asked yet, and ending it on that silence would end it before it
    began. The row, its wanted rows and its history stay (``removed_at``, inactive).

    The conditions are checked by :meth:`end_request` inside its own write, never from a
    snapshot read here: a row a concurrent pass opens meanwhile keeps the request standing.

    Args:
        store: The acquire store.
        now: Unix epoch seconds stamped as ``removed_at``.

    Returns:
        How many requests this pass removed.
    """
    ended = 0
    for request in store.follow.list_requests():
        if request.id is None:
            continue
        try:
            if store.follow.end_request(request.id, now=now):
                ended += 1
                log.info("acquire.reconcile.request_ended", followed_id=request.id, title=request.title)
        except Exception as exc:  # noqa: BLE001 — fail-soft per row: the next sweep ends it
            log.warning("acquire.reconcile.request_end_failed", followed_id=request.id, error=str(exc))
    return ended


@dataclass(frozen=True)
class SeasonOwnership:
    """What the library can say about one season of one follow.

    Attributes:
        aired: How many episodes the follow's cached catalog lists for the
            season. Zero when the catalog is silent — and a zero here is what
            makes ``missing`` meaningless, never a statement about the season.
        missing: The aired episodes the library does not have, in order;
            ``()`` when the season is complete; ``None`` when no answer could be
            derived at all.
    """

    aired: int
    missing: tuple[int, ...] | None

    @property
    def mostly_held(self) -> bool | None:
        """Whether the library has more than half of the season, past which its gaps are asked episode by episode.

        Returns:
            ``None`` when no answer could be derived.
        """
        return None if self.missing is None else self.aired - len(self.missing) > self.aired / 2


def season_ownership(
    store: AcquireStore,
    ownership: OwnershipChecker,
    row: WantedItem,
) -> SeasonOwnership:
    """Answer ownership for a SEASON wanted row from the aired catalog.

    The per-file ownership port has no season-level answer, so a season's
    ownership is derived episode by episode from the follow's cached aired
    catalog. THREE answers, and the distinction between the last two is what
    makes the landed-incomplete fallback safe:

    - ``None`` — **no answer**. A missing ``followed_id`` or an unreadable or
      empty catalog: the caller knows nothing and must neither close the row nor
      declare its season finished. (An ownership lookup that raises is no answer
      either, and it propagates: the sweep leaves the row exactly as it is.)
    - ``()`` — every aired episode of the season is owned.
    - a non-empty tuple — the aired episodes the library does NOT have, in
      order. Reading « not fully owned » was enough while the only decision was
      close-or-not; naming WHICH episodes are missing is what lets a landed
      pack re-queue exactly its gaps instead of the whole season.

    A single un-owned episode used to short-circuit the walk. It no longer can:
    the caller needs the complete gap list, so every aired episode is asked.
    The cost is one ownership lookup per episode of one season, on a pass that
    already does one per open row.

    The COUNT of aired episodes travels with the answer because the caller needs
    to tell « the pack was one episode short » from « the library answered
    nothing for the whole season ». An index that cannot answer raises
    ``OwnershipUnknown`` (the sweep then leaves the row alone); a readable one
    that holds none of the season is the case this count tells apart.

    Args:
        store: The acquire store (``aired`` catalog-cache sub-store).
        ownership: The library ownership port (raises ``OwnershipUnknown`` on an unreadable index).
        row: The ``kind == "season"`` wanted row.

    Returns:
        The season's aired count and its missing episodes — ``missing`` is
        ``None`` on any blind spot, empty when the season is complete.
    """
    if row.season is None:
        return SeasonOwnership(aired=0, missing=None)
    try:
        aired = store.catalogue.followed(row.followed_id).episodes
    except Exception as exc:  # noqa: BLE001 — fail-soft: no catalog is no answer
        log.warning("acquire.reconcile.season_catalog_error", wanted_id=row.id, error=str(exc))
        return SeasonOwnership(aired=0, missing=None)
    # The AIRED episodes (row 706): the cache holds the announced ones too, and an episode not yet aired is
    # no gap of a pack: read as missing, it sent a whole season back to episodes not searchable yet.
    episodes = sorted({int(r.episode) for r in aired_of_season(aired, row.season)})
    if not episodes:
        return SeasonOwnership(aired=0, missing=None)
    missing: list[int] = []
    for episode in episodes:
        # A raise (``OwnershipUnknown``) is no answer at all: it leaves for the sweep, which skips the row.
        if not ownership.owns(row.media_ref, kind="episode", season=row.season, episode=episode):
            missing.append(episode)
    return SeasonOwnership(aired=len(episodes), missing=tuple(missing))


def missing_of_season(
    store: AcquireStore, ownership: OwnershipChecker | None, row: WantedItem
) -> tuple[int, ...] | None:
    """Name the aired episodes of a season the library does not hold.

    Args:
        store: The acquire store.
        ownership: What the library holds; ``None`` when the caller has no reader of it.
        row: The season's request.

    Returns:
        Their numbers; ``None`` when the library or the aired catalogue has no answer, which stands for the whole
        aired season.
    """
    if ownership is None:
        return None
    try:
        # A screen's checker says « not owned » of a library it cannot read: no gap, and the engine's says so.
        if isinstance(ownership, TellsUnknown) and (why := ownership.why_unknown()) is not None:
            raise OwnershipUnknown(why)
        return season_ownership(store, ownership, row).missing
    except OwnershipUnknown as exc:
        log.warning("acquire.reconcile.season_library_unread", wanted_id=row.id, reason=reason_of(exc))
        return None


def _journey_reached_the_library(store: AcquireStore, row_hash: str) -> bool:
    """Answer whether this grab's journey actually got shelved (fail-soft ``False``).

    The one signal that ends a season's bet on a single pack. « The torrent is
    complete » is NOT that signal — a finished download still has ingest, sort,
    scrape and dispatch ahead of it, and dispatch alone runs ~50 min — so
    reading progress would declare a season finished while the pipeline is
    mid-way through shelving it, and re-queue episodes the next step is about
    to deliver. The provenance journey reaching ``dispatched`` / ``reconciled``
    is the pipeline SAYING it shelved this hash; it is also the same signal the
    stalled-grab surface reads, so the two cannot disagree about what landed.

    Absence of a journey answers ``False``: an untracked grab (manual, or one
    predating the provenance spine) is missing knowledge, never a licence to
    declare a season over.

    Args:
        store: The acquire store (``provenance`` sub-store).
        row_hash: Lowercase info-hash of the grabbed release.

    Returns:
        ``True`` iff a provenance row exists for the hash and its status is
        terminal-successful.
    """
    try:
        journey = store.provenance.by_hash(row_hash)
    except Exception as exc:  # noqa: BLE001 — fail-soft: advisory read
        log.warning("acquire.reconcile.journey_lookup_failed", info_hash=row_hash, error=str(exc))
        return False
    return journey is not None and journey.status in LANDED_JOURNEY_STATUSES


def _index_doubt(store: AcquireStore, ownership: OwnershipChecker, row_hash: str, now: int) -> tuple[bool, list[str]]:
    """Whether « not owned » can be said of a grab filed in a folder, and what the disk alone holds there.

    The journey says « filed » from before the copy, and the files have no episode until the relink that follows
    the scan. Between the two, « not owned » says nothing: a season held in part read as a pack come up short, and
    its new episodes as missing.

    THE DOUBT IS BOUNDED. A filing still owed, or an absent disk, is waited for however long: ``library-doctor`` and
    the health check say them. A video linked to nothing that no filing owes is waited for a day after the filing;
    past it the row is judged, each such video counted as held by its name, so nothing on the disk is sought again.

    Args:
        store: The acquire store (``provenance`` sub-store).
        ownership: The library's ownership port; one that cannot tell answers no doubt.
        row_hash: Lowercase info-hash of the grabbed release.
        now: The sweep's clock.

    Returns:
        Whether to leave the row as it is (a check that failed too), and the names of the videos to count as held.
    """
    if not isinstance(ownership, TellsAwaitingIndex):
        return False, []
    journey = store.provenance.by_hash(row_hash)
    if journey is None or journey.status not in LANDED_JOURNEY_STATUSES or not journey.dispatch_path:
        return False, []
    folder = Path(journey.dispatch_path)
    try:
        if ownership.filing_owed(folder):
            return True, []
        unlinked = ownership.unlinked_videos(folder)
    except Exception as exc:  # noqa: BLE001 — no answer is a doubt: the row waits for the next sweep
        log.warning("acquire.reconcile.index_unread", info_hash=row_hash, error=str(exc))
        return True, []
    if unlinked and now - (journey.dispatched_at or now) < INDEX_DOUBT_S:
        return True, []
    return False, unlinked


def _counting_disk(row: WantedItem, season: SeasonOwnership, names: list[str]) -> tuple[bool, SeasonOwnership]:
    """Judge a row the library does not own with the videos the disk alone holds counted as held.

    Args:
        row: The wanted row.
        season: What the library says of the season.
        names: The videos linked to nothing in the folder it was filed in.

    Returns:
        Whether the work is held, and the season with the episodes a name says taken off what misses.
    """
    said = {pair for name in names for pair in episodes_said(name)}
    if row.kind == "movie":
        return True, season
    if row.kind == "episode":
        return (row.season, row.episode) in said, season
    if season.missing is None:
        return False, season
    missing = tuple(episode for episode in season.missing if (row.season, episode) not in said)
    return not missing, SeasonOwnership(aired=season.aired, missing=missing)


def _resolve_provider(store: AcquireStore, row_hash: str) -> str:
    """Resolve the tracker a grabbed release came from (truthful, fail-soft).

    The wanted row carries no tracker field; the seed obligation recorded at
    grab time (keyed on the info-hash, tracker read from the torrent's own
    tag) is the tracker of record. Answers ``"unknown"`` when no active
    obligation exists (manual grab, or a crash before the obligation write) —
    an honest miss, never an invented name.

    Args:
        store: The acquire store (``seed`` sub-store).
        row_hash: Lowercase info-hash of the grabbed release.

    Returns:
        The recorded tracker wire name, or ``"unknown"``.
    """
    try:
        obligation = store.seed.find_active_by_hash(row_hash)
    except Exception as exc:  # noqa: BLE001 — fail-soft: advisory read
        log.warning("acquire.reconcile.provider_lookup_failed", info_hash=row_hash, error=str(exc))
        return _UNKNOWN_PROVIDER
    return obligation.source_tracker if obligation is not None else _UNKNOWN_PROVIDER


def _claim_gone(store: AcquireStore, row_hash: str) -> bool:
    """Claim the ``TorrentRemoved`` emission of a hash, fail-soft.

    Args:
        store: The acquire store (``download_marks`` sub-store).
        row_hash: Lowercase info-hash of the torrent seen gone.

    Returns:
        ``True`` only when THIS call won the claim; ``False`` when the hash was already announced, or
        when the mark could not be written (no mark, no event: an advisory emit is never duplicated).
    """
    try:
        return store.download_marks.try_mark_gone(row_hash)
    except Exception as exc:  # noqa: BLE001 — fail-soft: advisory mark
        log.warning("acquire.reconcile.gone_mark_failed", info_hash=row_hash, error=str(exc))
        return False


def _emit_for_row(
    store: AcquireStore,
    row: WantedItem,
    row_hash: str,
    item: TorrentItem,
    title_by_id: dict[int, str],
    event_bus: EventBus,
) -> None:
    """Emit the download transitions not yet recorded for one row (D6-D9).

    Reads the row's :class:`~personalscraper.acquire._download_marks.DownloadMark`,
    compares the observed :attr:`TorrentItem.progress` against it and, for each
    transition not yet emitted, CLAIMS the transition through the store's
    guarded ``try_*`` writers (rowcount discipline) and emits only when the
    claim landed. The claim persists the mark FIRST (emit-after-persist —
    exactly-once across passes, D7) AND arbitrates concurrency: two passes
    that both read « no mark » race on the same guarded UPDATE, and only the
    winner emits.

    - ``progress >= 1.0`` and not yet completed → ``DownloadCompleted`` only.
      An already-complete first sighting gets NO synthetic Started/Progressed
      backfill (events are observations, not history).
    - A completed mark is FINAL: a qBittorrent recheck can drop the observed
      progress below 1.0 while the row is still open — no Started/Progressed
      is ever emitted after the Completed.
    - Otherwise: ``DownloadStarted`` if not yet started, then at most ONE
      ``DownloadProgressed`` for the highest 25/50/75 crossing above the
      persisted ``last_threshold`` (D8). Progress regressions (qBittorrent
      recheck) never re-emit lower thresholds — the mark only moves forward.

    Args:
        store: The acquire store (``download_marks`` + ``seed`` sub-stores).
        row: The open hash-carrying wanted row.
        row_hash: Lowercase info-hash of the row's grabbed release.
        item: The torrent client's live state for that hash.
        title_by_id: ``{followed_id: title}`` snapshot for the feed title.
        event_bus: The bus the download events fire on.
    """
    marks = store.download_marks
    mark = marks.get(row_hash)
    started = mark.started_emitted if mark is not None else False
    last_threshold = mark.last_threshold if mark is not None else 0
    completed = mark.completed_emitted if mark is not None else False

    # Feed title: the follow's title, else the client's own display name when
    # it holds none — a real observation, never an invented label.
    title = title_by_id.get(row.followed_id, "")
    if not title:
        title = item.name
    provider = _resolve_provider(store, row_hash)

    # Each transition below is CLAIMED through a guarded write (INSERT OR
    # IGNORE + UPDATE ... WHERE <not yet done>, rowcount == 1) — the ``not
    # started`` / ``not completed`` reads are only fast-paths; the guard is
    # what makes two concurrent passes that both read « no mark » emit ONCE.
    if item.progress >= 1.0:
        if not completed and marks.try_mark_completed(row_hash):
            event_bus.emit(DownloadCompleted(info_hash=row_hash, title=title, provider=provider, kind=row.kind))
            log.info("acquire.reconcile.download_completed", wanted_id=row.id, info_hash=row_hash)
        return

    # A completed mark is FINAL. A qBittorrent recheck routinely drops the
    # observed progress back below 1.0 while the row is still open, and the
    # completed branch never advances ``last_threshold`` — without this guard
    # the sweep emitted phantom Started/Progressed AFTER the Completed (up to
    # one per remaining threshold). Completion is the last word (D7).
    if completed:
        return

    if not started and marks.try_mark_started(row_hash):
        event_bus.emit(DownloadStarted(info_hash=row_hash, title=title, provider=provider, kind=row.kind))
        log.info("acquire.reconcile.download_started", wanted_id=row.id, info_hash=row_hash)

    crossed = next(
        (t for t in _PROGRESS_THRESHOLDS if item.progress * 100.0 >= t and t > last_threshold),
        None,
    )
    if crossed is not None and marks.try_advance_threshold(row_hash, crossed):
        event_bus.emit(
            DownloadProgressed(info_hash=row_hash, title=title, progress=item.progress, threshold_pct=crossed)
        )
        log.info(
            "acquire.reconcile.download_progressed",
            wanted_id=row.id,
            info_hash=row_hash,
            threshold_pct=crossed,
        )


def _emit_download_events(
    store: AcquireStore,
    client_items: dict[str, TorrentItem],
    event_bus: EventBus,
) -> None:
    """Emit download events for every open hash-carrying row seen in the client.

    Runs AFTER the reconciliation sweep, over a fresh fetch of the open rows —
    a row the sweep just closed (owned) or requeued (hash cleared) is out of
    the set, so no event ever fires for a row that already left the open set.
    Fail-soft per row: one bad row (marks write, provider lookup, a raising
    subscriber) never aborts the others (DESIGN §4 — the event is skipped this
    pass, the persisted mark bounds the retry).

    Args:
        store: The acquire store.
        client_items: ``{lowercase info-hash: TorrentItem}`` from the caller.
        event_bus: The bus the download events fire on.
    """
    targets: list[tuple[WantedItem, str]] = []
    for row in _list_open_rows(store):
        row_hash = (row.grabbed_hash or "").lower()
        if row_hash and row_hash in client_items:
            targets.append((row, row_hash))
    if not targets:
        return

    try:
        title_by_id = {f.id: f.title for f in store.follow.list_all() if f.id is not None}
    except Exception as exc:  # noqa: BLE001 — fail-soft: titles degrade to the client name
        log.warning("acquire.reconcile.download_titles_unavailable", error=str(exc))
        title_by_id = {}

    for row, row_hash in targets:
        try:
            _emit_for_row(store, row, row_hash, client_items[row_hash], title_by_id, event_bus)
        except Exception as exc:  # noqa: BLE001 — fail-soft: one bad row never aborts the sweep
            log.warning(
                "acquire.reconcile.download_events_failed",
                wanted_id=row.id,
                info_hash=row_hash,
                error=str(exc),
            )


def _ownership_of(store: AcquireStore, ownership: OwnershipChecker, row: WantedItem) -> tuple[bool, SeasonOwnership]:
    """Whether the library owns a wanted row's work, by its provider ids.

    Per-file ownership has no season-level answer, so a season row's ownership
    is derived from the aired catalog: non-empty for the season AND every aired
    episode owned. A blind spot of the catalog (no followed_id, empty/unreadable
    catalog) reads not owned and the row falls through to the hash paths — a
    season is never mis-closed, nor declared finished, on missing knowledge. A
    lookup that raised (``OwnershipUnknown``) is no answer at all: it propagates
    and the row is left as it is.

    Args:
        store: The acquire store (a season's aired catalog).
        ownership: The library's ownership port.
        row: The wanted row.

    Returns:
        Whether the work is owned, and what the library says of the season (no
        answer for a row that is no season).

    Raises:
        Exception: Whatever the port raises (``OwnershipUnknown`` from an unreadable library):
            the library gave no answer, and the caller must leave the row as it is.
    """
    if row.kind == "season":
        of_season = season_ownership(store, ownership, row)
        return of_season.missing == (), of_season
    owned = ownership.owns(row.media_ref, kind=row.kind, season=row.season, episode=row.episode)
    if owned and row.kind == "movie" and replacing(store, row.followed_id):
        # A replacement asked (row 1012): the copy held is the one to replace, so the film reads owned only once
        # THIS want's own release reached the library — never on the old copy, which would close the want at once.
        owned = _journey_reached_the_library(store, (row.grabbed_hash or "").lower())
    return owned, SeasonOwnership(aired=0, missing=None)


def replacing(store: AcquireStore, followed_id: int) -> bool:
    """Whether a follow carries a replacement asked and not yet ended (``replace_owned``, row 1012).

    Args:
        store: The acquire store.
        followed_id: The follow's rowid.

    Returns:
        True when its flag is raised.

    Raises:
        Exception: Whatever the store raises: the caller's ownership read gives no answer then.
    """
    follow = store.follow.get(followed_id)
    return follow is not None and follow.replace_owned


def release_landed(store: AcquireStore, info_hash: str | None) -> bool:
    """Whether the release a want holds reached the library: the signal :func:`owned_for` closes a replacement on.

    A replacement's ask reads it of the film's open want (row 1012): a want whose own release is already
    filed is no want to run a replacement on, since the predicate would read it landed at once.

    Args:
        store: The acquire store.
        info_hash: The want's ``grabbed_hash``, any letter case; ``None`` for a want holding none.

    Returns:
        True when the hash's journey is filed; ``False`` for no hash, no journey, or a read that failed.
    """
    return bool(info_hash) and _journey_reached_the_library(store, (info_hash or "").lower())


def owned_for(store: AcquireStore, ownership: OwnershipChecker, row: WantedItem) -> bool:
    """THE one predicate « the library owns what this wanted row asks for » (row 1012).

    Owned by provider ids, as the sweep decides it — and, for a film under a replacement, only once the
    want's own release reached the library (its journey ``dispatched``/``reconciled``): the copy held is
    what the replacement replaces, not what it asked for. Every place that closes a want or reads a card
    on ownership reads it: detect, the sweep, the tunnels' ingest on a torrent gone, the vanished-torrent
    closure, and the read models (« Suivis », the queue's buckets).

    Args:
        store: The acquire store.
        ownership: The library's ownership port.
        row: The wanted row (or the one detect would write).

    Returns:
        Whether the work is owned.

    Raises:
        Exception: Whatever the port raises (``OwnershipUnknown``): the caller must leave the tunnel as it
            is, a medium the library could not read is neither owned nor gone.
    """
    return _ownership_of(store, ownership, row)[0]


class VanishedReleases(Protocol):
    """The tunnels a vanished torrent closes (K4b P10): ``VanishedTunnels``, handed with the tunnels on."""

    def torrent_removed(self, info_hash: str, *, owned: bool) -> bool:
        """Close the tunnel of a torrent gone from the client, or end it when the library owns its medium.

        Args:
            info_hash: The torrent's lowercase hash.
            owned: Whether the library owns the work: the tunnel ends with no closure.

        Returns:
            Whether a tunnel still carries the release: the row is left to it.
        """
        ...

    def files_absent(self, info_hash: str) -> bool:
        """Say whether a torrent the client still holds lost its files: its tunnel closed ``files_absent``.

        Args:
            info_hash: The torrent's lowercase hash.

        Returns:
            Whether its tunnel, none other on its way, closed ``files_absent``: the row seeks another
            release.
        """
        ...


@dataclass(frozen=True)
class ReconcileSummary:
    """Counts of one reconciliation pass (feeds the run row / CLI output).

    Attributes:
        checked: How many ``grabbed`` rows were examined.
        closed_owned: Rows closed ``done`` because the library owns the work.
        requeued_missing: Rows requeued ``pending`` because the torrent
            vanished from the client and the work is not owned, or, with the
            tunnels on, its tunnel closed ``files_absent``.
        still_in_flight: Rows left ``grabbed`` (torrent still known to the
            client, work not owned yet — download/seed in progress — or, with
            the tunnels on, its torrent gone and a tunnel still carrying it).
        fell_back_to_episodes: Season rows closed ``fallback_episodes`` because
            their pack REACHED the library without carrying every aired
            episode — the season attempt is over, the remainder is queued
            episode by episode.
        ended_requests: One-off requests removed because their season wanted row and every
            row of theirs had closed (DESIGN § 2.7).
        closed_movie_followed_ids: ``followed_id`` of every ``kind == "movie"``
            row this pass ACTUALLY transitioned to ``done`` (mark_done returned
            ``True``). The D2-A retirement rule — a followed film leaves the
            follow list once its media lands — reads this to retire the follow
            and emit ``FilmAcquired``. Populated only for movie rows carrying a
            ``followed_id``; empty for episode rows (a series continues). Kept as
            a plain tuple so ``reconcile_wanted`` stays pure over the ports (no
            bus, no follow mutation): the caller owns the retirement + emission.
        unknown: Open rows left exactly as they were because the library could not say whether it owns
            their medium (``OwnershipUnknown``): none closed, none requeued, none confirmed.
        unknown_reason: Why the library could not answer (``OwnershipUnknown.reason``), the first met.
        failed: The sweep itself raised (set by the caller that caught it): it reconciled nothing.
    """

    checked: int = 0
    closed_owned: int = 0
    requeued_missing: int = 0
    confirmed_grabbed: int = 0
    still_in_flight: int = 0
    fell_back_to_episodes: int = 0
    closed_movie_followed_ids: tuple[int, ...] = ()
    ended_requests: int = 0
    unknown: int = 0
    unknown_reason: str = ""
    failed: bool = False

    @property
    def blind(self) -> bool:
        """Whether the sweep could not read the library: the pass that follows must open and grab nothing."""
        return self.failed or self.unknown > 0

    @property
    def blind_reason(self) -> str:
        """Why the sweep was blind: the library's own reason, else ``reconcile_failed``; empty when it was not."""
        return self.unknown_reason or ("reconcile_failed" if self.failed else "")


def _vanished_from(row_hash: str, client_hashes: set[str] | None, foreign: frozenset[str] | set[str]) -> bool:
    """Whether a row's torrent is known to have left the client.

    Args:
        row_hash: The row's lowercase hash; empty when it holds none.
        client_hashes: The hashes the client holds, ``None`` on a blind spot.
        foreign: The hashes held in another instance's category.

    Returns:
        ``True`` only when the client was read and holds the hash nowhere.
    """
    return bool(row_hash) and client_hashes is not None and row_hash not in client_hashes and row_hash not in foreign


def _ask_tunnels(vanished: VanishedReleases, row: WantedItem, row_hash: str, *, owned: bool) -> bool | None:
    """Hand a vanished torrent to the tunnels, fail-soft.

    Args:
        vanished: The tunnels.
        row: The wanted row.
        row_hash: Its torrent's lowercase hash.
        owned: Whether the library owns the work.

    Returns:
        Whether a tunnel still carries the release; ``None`` when the tunnels could not answer.
    """
    try:
        return vanished.torrent_removed(row_hash, owned=owned)
    except Exception as exc:  # noqa: BLE001 — fail-soft: never decide on a blind spot
        log.warning("acquire.reconcile.tunnel_unanswered", wanted_id=row.id, info_hash=row_hash, error=str(exc))
        return None


def _record_recovered_cost(store: AcquireStore, row: WantedItem, item: TorrentItem, now: int) -> None:
    """Keep the ratio cost of a grab whose own record was lost in the add→confirm crash window.

    What the tracker counted was read by the grab that crashed and is gone: the cost is UNKNOWN, and the
    period's total says one grab is, instead of missing it. The tracker is the stored candidate's of this
    hash; a tracker that publishes no hash (digitalcore) leaves none to match, and the seed obligation, read
    from the torrent itself, names it. Best-effort: a failure leaves the sweep as it is.

    A torrent the client added before the row was claimed was already there: the crashed grab downloaded
    nothing, and nothing is recorded.

    Args:
        store: The acquire store, the recovered grab's obligation already written.
        row: The recovered wanted row, as it stood when the grab crashed.
        item: Its torrent, as the client lists it.
        now: Unix epoch seconds of the sweep.
    """
    info_hash = item.hash.lower()
    claimed_at = row.last_search_at
    if item.added_on is not None and claimed_at is not None and item.added_on.timestamp() < claimed_at:
        return
    try:
        candidates = [] if row.id is None else store.candidates.list_for(row.id)
        named = (one.provider for one in candidates if (one.info_hash or "").lower() == info_hash)
        tracker = next(named, None) or _resolve_provider(store, info_hash)
        if tracker == _UNKNOWN_PROVIDER:
            log.warning("acquire.reconcile.grab_cost_not_kept", wanted_id=row.id, info_hash=info_hash)
            return
        store.grab_costs.record(GrabCost(info_hash, now, tracker, RatioCost(item.size_bytes, None)))
    except sqlite3.Error:
        log.warning("acquire.reconcile.grab_cost_failed", wanted_id=row.id, info_hash=info_hash, exc_info=True)


def _files_absent(vanished: VanishedReleases, row: WantedItem, row_hash: str) -> bool:
    """Ask the tunnels whether a held torrent's files are gone, fail-soft.

    Args:
        vanished: The tunnels.
        row: The wanted row.
        row_hash: Its torrent's lowercase hash.

    Returns:
        Whether its tunnel closed ``files_absent``; ``False`` when the tunnels could not answer.
    """
    try:
        return vanished.files_absent(row_hash) is True
    except Exception as exc:  # noqa: BLE001 — fail-soft: never decide on a blind spot
        log.warning("acquire.reconcile.tunnel_unanswered", wanted_id=row.id, info_hash=row_hash, error=str(exc))
        return False


def reconcile_wanted(
    store: AcquireStore,
    ownership: OwnershipChecker,
    client_items: dict[str, TorrentItem] | None,
    *,
    event_bus: EventBus,
    record_obligation: Callable[[str], bool] | None = None,
    foreign: frozenset[str] | set[str] = frozenset(),
    vanished: VanishedReleases | None = None,
) -> ReconcileSummary:
    """Reconcile every ``grabbed`` wanted row against library + client truth.

    Idempotent: every transition is guarded on the current status in SQL, so a
    concurrent pass (web-triggered detect vs cron grab) can never double-apply.
    Fail-soft per row — one bad row never aborts the sweep. When the caller
    provides the client's live items, the pass also emits the download
    lifecycle events (Started / Progressed / Completed) with exactly-once
    marks (O4/D6-D9 — see :func:`_emit_for_row`).

    Args:
        store: The acquire store (single-writer discipline via its sub-stores).
        ownership: The library ownership port (provider-ID keyed, live files
            only). A lookup that raises (``OwnershipUnknown``: the index cannot
            be read) leaves its row untouched and counts in ``unknown``.
        client_items: ``{lowercase info-hash: TorrentItem}`` for every torrent
            currently known to the client, or ``None`` when the client is
            unavailable — the vanished-torrent requeue, the intent confirmation
            AND the download-event emission are then all skipped (fail-soft:
            never decide on a blind spot). The landed-incomplete season exit is
            deliberately NOT among them: it decides on the provenance journey and
            on ownership, never on the client, so it fires on the three callers
            that pass ``None`` (``detect``, ``search``, the post-dispatch
            subscriber) — which is where it needs to fire, since the sweep that
            follows a dispatch is exactly the one with no client to hand.
            Callers must build this mapping from
            ``store.wanted.hashes_in_flight()``, not from the grabbed rows
            alone: a pre-add intent hash sits on a 'searching' row and an
            unasked hash would read as « vanished ».
        event_bus: The bus the download events fire on (REQUIRED — project
            contract: every emission site takes the bus explicitly).
        record_obligation: Optional writer invoked with the info-hash of a grab
            confirmed out of the add→confirm crash window, so the seed obligation the
            grab-time writer never got to record lands now
            (``DeleteAuthority.record_grab_obligation``). Fail-soft — it returns
            a bool and never raises into the sweep.
        foreign: Lowercase hashes the client holds OUTSIDE this instance's scope
            (``lookup_scoped``'s second result). Such a hash is not « vanished »:
            its row stays in flight with its hash, never requeued nor confirmed,
            exactly as the obligation sweep leaves a foreign hash alone.
        vanished: The tunnels, handed with ``pipeline.tunnels.enabled``; ``None``
            (the default) keeps today's path. A torrent gone from the client
            closes its tunnel first (or ends it, the work owned); unless a tunnel
            still carries it, its hash is then remembered as tried before the
            requeue. A torrent still held whose tunnel closed ``files_absent`` is
            tried and requeued too. Fail-soft: tunnels that cannot answer leave
            the row as it is this pass.

    Returns:
        The :class:`ReconcileSummary` counts.
    """
    # Every existing presence check below runs on the derived hash set — the
    # mapping's values only feed the download-event emission pass.
    client_hashes = set(client_items) if client_items is not None else None

    checked = closed = requeued = confirmed = in_flight = fell_back = unknown = 0
    unknown_detail = ""
    # ONE clock for the whole sweep: every episode re-queued by this pass shares
    # an ``enqueued_at``, so their cadence stays comparable row to row.
    now = int(time.time())
    closed_movie_followed_ids: list[int] = []
    # The absence marks: None when there is no client reading, or when the marks cannot be read (no reading
    # either: nothing is acted on for a vanished torrent this pass).
    absent_since: dict[str, float] | None = None
    # The obligations written for an add the client was never seen to hold.
    unadded: dict[str, float] = {}
    if client_hashes is not None:
        try:
            absent_since = store.watch.get_marks(ABSENT_SINCE)
            unadded = unconfirmed(store)
        except Exception as exc:  # noqa: BLE001 — an unreadable mark is no second reading: act on nothing
            log.warning("acquire.reconcile.absence_marks_unreadable", error=str(exc))
    still_absent: dict[str, float] = {}
    # EVERY open status (OPEN_WANTED_STATUSES), because ownership — the file is
    # ON DISK — outranks whatever the queue thinks, whichever state the row is in:
    #
    #   * 'searching' — a row can hold a ``grabbed_hash`` while still reading
    #     'searching' (the §11(d) crash window between ``mark_grabbed`` and the
    #     next status write). ``reclaim_stale_searching`` deliberately refuses to
    #     revert that row (re-grabbing an already-added torrent would be worse),
    #     which leaves THIS sweep as the only thing that can close or requeue it.
    #   * 'available' — an owned row marked « À récupérer » is a standing order to
    #     re-download media the library already has. Skipping this status left
    #     exactly that order in place.
    #   * season rows walk the sweep too — their ownership answer comes from the
    #     aired catalog (see _season_fully_owned), and the hash paths below apply
    #     to them unchanged (vanished → requeue, intent → confirm, else in flight).
    for row in _list_open_rows(store):
        if row.id is None:  # pragma: no cover — SELECT always carries the id
            continue
        checked += 1
        try:
            owned, season_ownership = _ownership_of(store, ownership, row)
        except Exception as exc:  # noqa: BLE001 — the library answered nothing: this row stays exactly as it is
            unknown += 1
            unknown_detail = unknown_detail or reason_of(exc)
            log.warning(
                "acquire.reconcile.ownership_unknown",
                wanted_id=row.id,
                reason=OWNERSHIP_UNKNOWN,
                detail=reason_of(exc),
                error=str(exc),
            )
            continue

        # Filed, and its files not all linked yet: « not owned » is no answer, so no exit below is taken (no
        # fallback, no requeue of a torrent gone). Judged again by the next sweep: the one that ends the filing,
        # the supervisor's retry of a filing still owed, or the search's, detect's and grab's own.
        if not owned and row.grabbed_hash:
            waits, on_disk = _index_doubt(store, ownership, row.grabbed_hash.lower(), now)
            if waits:
                log.info("acquire.reconcile.awaits_index", wanted_id=row.id, info_hash=row.grabbed_hash.lower())
                in_flight += 1
                continue
            if on_disk:
                owned, season_ownership = _counting_disk(row, season_ownership, on_disk)
                log.warning("acquire.reconcile.judged_on_unlinked_videos", wanted_id=row.id, videos=on_disk, held=owned)

        if owned:
            row_hash = (row.grabbed_hash or "").lower()
            if vanished is not None and _vanished_from(row_hash, client_hashes, foreign):
                # Filed by hand elsewhere, its torrent gone: the tunnel ends with no closure.
                _ask_tunnels(vanished, row, row_hash, owned=True)
            # The want and its replacement end together (row 1012): a landed replacement lowers its flag in the
            # transaction that closes the want, never apart from it.
            with store.transaction():
                done = store.wanted.mark_done(row.id)
                if done and row.kind == "movie" and replacing(store, row.followed_id):
                    store.follow.clear_replace_owned(row.followed_id)
            if done:
                closed += 1
                # D2-A — a followed FILM whose media just landed is retired by
                # the caller (subscriber / detect CLI). Surface only rows this
                # pass ACTUALLY transitioned (mark_done returned True) so a
                # second, idempotent pass never re-emits FilmAcquired.
                if row.kind == "movie":
                    closed_movie_followed_ids.append(row.followed_id)
                log.info(
                    "acquire.reconcile.closed_owned",
                    wanted_id=row.id,
                    kind=row.kind,
                    season=row.season,
                    episode=row.episode,
                )
            continue

        row_hash = (row.grabbed_hash or "").lower()
        if not row_hash:
            # An unowned row that never carried a grab simply stays queued — the
            # vanished-torrent logic below only applies to rows holding a hash.
            # Keyed on the HASH, not on ``status == 'grabbed'``: the hash is what
            # says « a torrent was added for this row », and it outlives the
            # status (crash window, legacy rows).
            continue

        # A season pack that REACHED the library without carrying every aired
        # episode has given everything it will ever give. Its row has no other
        # exit: a grabbed row is walked by neither pass, so it holds no cutoff
        # and no cadence, and the only two hash paths below need the torrent to
        # have vanished. « Les Groos » S01 sat here for four days reading
        # « en vol » with its twelve episodes already on the disk, while the
        # thirteenth was never searched for by anything.
        #
        # BEFORE the vanished-torrent requeue on purpose: once the pack is
        # shelved, sending the season back to 'pending' would go looking for
        # ANOTHER whole-season release to obtain the one episode missing.
        #
        # AFTER nothing else, and three conditions guard it, each paid for:
        #
        #  * NOT a 'searching' row. That status with a hash is the §11(d) crash
        #    window, and the confirmation below records the seed obligation the
        #    interrupted grab never wrote. Falling back here would make the row
        #    terminal and drop its hash out of ``hashes_in_flight()``, so this
        #    sweep would never record it. The row is confirmed on this pass and
        #    falls back on the next one: a pass of delay, not a lost exit. (The
        #    owned path above closes such a row ``done`` with no confirmation; the
        #    obligation sweep's back-fill then writes the row of a completed held
        #    torrent that has none, ``obligation_backfill.py``, and the delete
        #    permit vetoes a filed torrent with no row, ``delete_authority.py``
        #    ``_unrecorded_or_allow``: nothing owed is freed meanwhile.)
        #  * The season is PARTIALLY owned, never emptily. Zero owned under a
        #    journey that says « shelved » does not describe a pack that came up
        #    short; it describes a library nobody can read. That distinction
        #    cannot come from the ownership port — the production adapter catches
        #    every error and answers ``False`` — so it is made here, on the shape
        #    of the answer. Without it a locked ``library.db`` re-queues a whole
        #    season and the grab pass re-downloads media already on the disk.
        #  * The journey REACHED the library (see _journey_reached_the_library).
        missing_episodes = season_ownership.missing
        if (
            row.kind == "season"
            and row.status != "searching"
            and missing_episodes
            and len(missing_episodes) < season_ownership.aired
            and _journey_reached_the_library(store, row_hash)
        ):
            fallback = fall_back_to_episodes(
                store,
                row,
                now=now,
                event_bus=event_bus,
                episodes=missing_episodes,
            )
            fell_back += 1 if fallback.claimed else 0
            log.info(
                "acquire.reconcile.season_landed_incomplete",
                wanted_id=row.id,
                season=row.season,
                info_hash=row_hash,
                missing=list(missing_episodes),
                reenqueued=fallback.reenqueued,
                claimed=fallback.claimed,
            )
            continue

        if client_hashes is not None and row_hash in foreign:
            in_flight += 1
            continue

        if client_hashes is not None and row_hash not in client_hashes:
            first_absent = absent_since.get(row_hash) if absent_since is not None else None
            if first_absent is None or now - first_absent < DEFAULT_CONFIRM_ABSENT_AFTER_S:
                # Absent once is marked, never acted on (row 705): no TorrentRemoved, no tunnel closed, no hash
                # tried, no requeue — in flight until a later reading, the delay past the first, confirms it.
                if absent_since is not None:
                    still_absent[row_hash] = first_absent if first_absent is not None else now
                log.info(
                    "acquire.reconcile.absent_unconfirmed",
                    wanted_id=row.id,
                    info_hash=row_hash,
                    absent_since=first_absent if first_absent is not None else now,
                    marks_read=absent_since is not None,
                )
                in_flight += 1
                continue
            # E6: the poll that sees the torrent gone says so, once per hash: the mark is claimed before the
            # emit, so a season pack's rows (one hash), a tunnel that keeps the row on its hash through the
            # next passes, and an application removal that already said it ``removedHere`` all stay silent.
            # Not for a 'searching' row: its hash is an intent whose add may never have reached the client,
            # so nothing left it. The obligation is released by the sweep, after its confirmation.
            if row.status != "searching" and _claim_gone(store, row_hash):
                provider = _resolve_provider(store, row_hash)
                event_bus.emit(
                    TorrentRemoved(
                        info_hash=row_hash,
                        tracker=None if provider == _UNKNOWN_PROVIDER else provider,
                        by="goneFromClient",
                    )
                )
            if vanished is not None:
                # O-5 A: the tunnel closes first, then the release is tried and another one sought.
                carried = _ask_tunnels(vanished, row, row_hash, owned=False)
                if carried is not False:
                    # The row keeps its hash: so does its mark, or the next pass would start the clock again.
                    still_absent[row_hash] = first_absent
                    in_flight += 1
                    continue
                # A 'searching' row's hash is an intent whose add may never have reached the client.
                if row.status != "searching":
                    store.wanted.append_tried_hash(row.id, row_hash, removed=True)
            if store.wanted.requeue_missing(row.id):
                requeued += 1
                if row.status == "searching" and row_hash in unadded:
                    # The add never landed (a crash before it): what was written for it goes with the intent.
                    withdraw(store, row_hash, unadded[row_hash])
                if row.status != "searching":
                    # Its card goes back to « recherchée »: it says why, never a download that vanished in silence.
                    store.wanted.record_grab_failure(row.id, TORRENT_GONE, now)
                log.warning(
                    "acquire.reconcile.requeued_missing",
                    wanted_id=row.id,
                    info_hash=row_hash,
                )
            continue

        # D2 — the row holds an INTENT (hash written before ``add()``) and the
        # torrent really is in the client: the add landed and only the status
        # write was lost. Confirm it as a REPLAY of the decision already taken,
        # then record the seed obligation the grab-time writer never reached.
        # Nothing here re-decides anything: an unconfirmed row would stay
        # 'searching' forever (``reclaim_stale_searching`` refuses a
        # hash-carrying row) with an unprotected torrent seeding on the side.
        if client_hashes is not None and row.status == "searching":
            if store.wanted.confirm_grab_intent(row.id, row_hash):
                confirmed += 1
                if row_hash in unadded:
                    confirm(store, row_hash)  # the client lists it: its obligation is one like any other
                log.info(
                    "acquire.reconcile.confirmed_grabbed",
                    wanted_id=row.id,
                    info_hash=row_hash,
                )
                if record_obligation is not None:
                    try:
                        record_obligation(row_hash)
                    except Exception as exc:  # noqa: BLE001 — fail-soft: advisory write
                        log.warning(
                            "acquire.reconcile.obligation_failed",
                            wanted_id=row.id,
                            info_hash=row_hash,
                            error=str(exc),
                        )
                # After the obligation, which names the tracker of a release no stored candidate matches.
                if client_items is not None:
                    _record_recovered_cost(store, row, client_items[row_hash], now)
            continue

        # O-5 A for files gone while the torrent seeds on (DESIGN § 2.6): its tunnel closed
        # ``files_absent``, so nothing will file this release; it is tried and another one sought.
        # Its hash cleared, the next pass leaves the row to the search.
        if vanished is not None and client_hashes is not None and _files_absent(vanished, row, row_hash):
            store.wanted.append_tried_hash(row.id, row_hash, removed=True)
            if store.wanted.requeue_missing(row.id):
                requeued += 1
                store.wanted.record_grab_failure(row.id, TORRENT_GONE, now)
                log.warning("acquire.reconcile.requeued_files_absent", wanted_id=row.id, info_hash=row_hash)
            continue

        in_flight += 1

    if absent_since is not None:
        try:
            store.watch.set_marks(ABSENT_SINCE, still_absent, delete=set(absent_since) - set(still_absent))
        except Exception as exc:  # noqa: BLE001 — a mark not written only delays a later confirmation
            log.warning("acquire.reconcile.absence_marks_unwritable", error=str(exc))

    # O4/D6 — the emission pass runs over a FRESH fetch of the open rows, so a
    # row the sweep just closed or requeued never fires an event. Skipped
    # entirely on a client blind spot (client_items is None): no observation,
    # no event.
    if client_items is not None:
        _emit_download_events(store, client_items, event_bus)

    # D7 — a mark lives only as long as its hash belongs to an OPEN wanted
    # row; the SAME sweep that closes/requeues a row prunes its mark. Advisory:
    # a prune failure never aborts the sweep.
    try:
        store.download_marks.prune_stale(store.wanted.hashes_in_flight())
    except Exception as exc:  # noqa: BLE001 — fail-soft: advisory prune
        log.warning("acquire.reconcile.marks_prune_failed", error=str(exc))

    # A one-off request ends with its season: judged AFTER the sweep above, so the pass that
    # closes the season row ends the request in the same breath.
    ended_requests = _end_finished_requests(store, now=now)

    summary = ReconcileSummary(
        checked=checked,
        closed_owned=closed,
        requeued_missing=requeued,
        confirmed_grabbed=confirmed,
        still_in_flight=in_flight,
        fell_back_to_episodes=fell_back,
        closed_movie_followed_ids=tuple(closed_movie_followed_ids),
        ended_requests=ended_requests,
        unknown=unknown,
        unknown_reason=unknown_detail,
    )
    log.info(
        "acquire.reconcile.complete",
        checked=summary.checked,
        closed_owned=summary.closed_owned,
        requeued_missing=summary.requeued_missing,
        confirmed_grabbed=summary.confirmed_grabbed,
        still_in_flight=summary.still_in_flight,
        fell_back_to_episodes=summary.fell_back_to_episodes,
    )
    return summary


__all__ = ["ReconcileSummary", "VanishedReleases", "owned_for", "reconcile_wanted", "release_landed", "replacing"]
