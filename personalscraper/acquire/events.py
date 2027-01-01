"""Acquisition event catalog (RP4).

Defines the 10 typed events emitted by the acquisition lobe. All classes are
frozen kw_only dataclasses over :class:`~personalscraper.core.event_bus.Event`.
Payload fields mirror the already-persisted
:mod:`personalscraper.acquire.domain` value objects so shapes are determined
by shipped data, not speculation (DESIGN §3).

Import direction: imports ``core.event_bus``, ``core.identity``, and stdlib
only — no ``indexer``, ``scraper``, or triage imports (acquire/ layering rule).

Producers arrive in waves 4–5 (Follow D1–D3, Ratio C1, Seed-Safety O2,
Watcher). RP4 defines the shapes; events stay unused until then.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from personalscraper.acquire.domain import BreachCause, CrossSeedPairState, CrossSeedReason, TrackerDisabledReason
from personalscraper.core.event_bus import Event
from personalscraper.core.identity import MediaRef


@dataclass(frozen=True, kw_only=True)
class RatioPassChanged(Event):
    """RWK's pass moved on: it started, a candidate was judged or taken, or it ended.

    Attributes:
        run_uid: The request whose results moved.
    """

    run_uid: str


@dataclass(frozen=True, kw_only=True)
class SeriesFollowed(Event):
    """A TV series or movie was added to the follow list.

    Emitted by Follow D1 when the user subscribes to a series.

    Attributes:
        media_ref: Provider-ID key (tvdb_id primary).
        title: Human-readable title for logging/display.
    """

    media_ref: MediaRef
    title: str


@dataclass(frozen=True, kw_only=True)
class SeriesUnfollowed(Event):
    """A TV series or movie was removed from the follow list.

    Emitted by Follow D1 when the user unsubscribes from a series, and when the follow of a show that is over
    ends by itself, once held whole and shown by Plex (``app/tunnels/show_ending.py``).

    Attributes:
        media_ref: Provider-ID key (tvdb_id primary).
    """

    media_ref: MediaRef


@dataclass(frozen=True, kw_only=True)
class AcquisitionChanged(Event):
    """A standing follow or request was changed: its pause, its quality floor, who asks for it, or its search ended.

    Emitted once the write is committed, never for a write that changed nothing. A follow made or
    left is ``SeriesFollowed`` / ``SeriesUnfollowed``. A search pass emits one per season or film searched, once it
    is done with all of it: a search that found nothing changes what the queue says and publishes nothing else.

    Attributes:
        media_ref: Provider-ID key of the medium.
    """

    media_ref: MediaRef


@dataclass(frozen=True, kw_only=True)
class SuggestionsChanged(Event):
    """What an account is proposed changed: it rejected a title or took it back, or its follow rules moved.

    Attributes:
        account_ids: The accounts whose proposals changed; the stream delivers it to them alone.
    """

    account_ids: tuple[str, ...]


@dataclass(frozen=True, kw_only=True)
class BrokenObligationSeen(Event):
    """A broken seed obligation was marked seen: the tracker's page no longer counts it new.

    Attributes:
        info_hash: The torrent the obligation was owed on.
        source_tracker: The tracker it is owed to.
    """

    info_hash: str
    source_tracker: str


@dataclass(frozen=True, kw_only=True)
class FilmAcquired(Event):
    """A followed FILM is now in the library — auto-removed from the follows.

    §5 closure (product-intent): once fetched and acquired (pipeline
    finished), the film is removed from the follows automatically. Emitted by
    the detect reconciliation when a movie follow's ownership check flips to
    owned: the live wanted rows are closed (``done``) and the follow is
    deactivated. The event is the operator-visible trace ("Film X acquired —
    removed from the follows").

    Attributes:
        media_ref: Provider-ID key of the acquired film.
        title: Human-readable film title (for the feed/toast).
        followed_id: The deactivated ``followed_series`` rowid.
    """

    media_ref: MediaRef
    title: str
    followed_id: int


@dataclass(frozen=True, kw_only=True)
class WantedEnqueued(Event):
    """A specific episode or movie was added to the wanted queue.

    Emitted by Follow D2 when a new episode/movie is queued for acquisition.

    Attributes:
        media_ref: Provider-ID key (tvdb_id primary).
        kind: ``"movie"`` or ``"episode"``.
        season: Season number (episodes only; ``None`` for movies).
        episode: Episode number (episodes only; ``None`` for movies).
        trigger: What put the row in the queue, as written on it (SR5):
            ``"manual"`` (a person's ask), ``"automatic"`` (an engine writer),
            or ``None`` (unknown).
    """

    media_ref: MediaRef
    kind: Literal["movie", "episode", "season"]
    season: int | None
    episode: int | None
    trigger: Literal["manual", "automatic"] | None = None


@dataclass(frozen=True, kw_only=True)
class WantedAbandoned(Event):
    """A wanted item was abandoned (e.g. cutoff reached, no source found).

    Emitted by Follow D2 when an item leaves the queue without being grabbed.

    Attributes:
        media_ref: Provider-ID key (tvdb_id primary).
        reason: Human-readable abandonment reason.
    """

    media_ref: MediaRef
    reason: str


@dataclass(frozen=True, kw_only=True)
class SeasonAbsorbedEpisodes(Event):
    """A season wanted absorbed its season's live episode wanteds (R5).

    Emitted when detection or the conversion path absorbs episode rows
    into a season wanted — the episode rows transition to ``absorbed``
    and the season wanted governs their acquisition.

    Attributes:
        season_wanted_id: Rowid of the absorbing season ``wanted`` row.
        media_ref: Provider-ID key of the parent series.
        season: Season number.
        absorbed_ids: Rowids of the episode rows that were absorbed.
    """

    season_wanted_id: int
    media_ref: MediaRef
    season: int
    absorbed_ids: tuple[int, ...]


@dataclass(frozen=True, kw_only=True)
class SeasonEscalatedAfterEpisodeFailures(Event):
    """A season pack was enqueued because the per-episode route provably failed (D1).

    Distinct from :class:`SeasonAbsorbedEpisodes`, which says WHAT happened but not
    WHY. The operator UI needs the reason to state, in plain French, that the
    episodes do not exist separately and the whole-season pack is being taken
    instead (product-intent §2 — every state carries a clear label).

    Emitted only on the starvation path: an episode row that concluded a
    ``not_found`` search at least twice, on a fully-aired season, for which a
    covering season pack was then found. The calendar/ownership detection path
    (R4) emits :class:`WantedEnqueued` + :class:`SeasonAbsorbedEpisodes` alone.

    Attributes:
        season_wanted_id: Rowid of the season ``wanted`` row that now carries the work.
        media_ref: Provider-ID key of the parent series.
        season: Season number that was escalated.
        trigger_outcome: The episode verdict that armed the escalation —
            ``'no_candidates'``, ``'no_matching_episode'`` or ``'all_filtered'``.
        starved_episode_ids: Rowids of the episode rows whose repeated concluded
            failure motivated the escalation.
    """

    season_wanted_id: int
    media_ref: MediaRef
    season: int
    trigger_outcome: str
    starved_episode_ids: tuple[int, ...]


@dataclass(frozen=True, kw_only=True)
class SeasonFellBackToEpisodes(Event):
    """A season wanted fell back to per-episode retry (R6).

    Emitted when a season wanted reaches its cutoff — the season row
    transitions to ``fallback_episodes`` and the missing episodes are
    re-enqueued individually.

    Attributes:
        season_wanted_id: Rowid of the season ``wanted`` row.
        media_ref: Provider-ID key of the parent series.
        season: Season number.
        reenqueued_count: Number of missing episodes re-enqueued.
    """

    season_wanted_id: int
    media_ref: MediaRef
    season: int
    reenqueued_count: int


@dataclass(frozen=True, kw_only=True)
class GrabSucceeded(Event):
    """A torrent was successfully grabbed from a tracker.

    Emitted by RP5b (Follow D3 + Ratio C1) after a successful grab POST.

    Attributes:
        media_ref: Provider-ID key; ``None`` when the grab is unbound to a
            specific media item (e.g. manual grab or freeleech sweep).
        info_hash: Torrent info-hash (hex string).
        source_tracker: Tracker name (e.g. ``"c411"``).
        category: Category ID string (``None`` if unknown at grab time).
        tags: Ordered tuple of tracker-assigned tags.
    """

    media_ref: MediaRef | None
    info_hash: str
    source_tracker: str
    category: str | None
    tags: tuple[str, ...]


@dataclass(frozen=True, kw_only=True)
class GrabFailed(Event):
    """A torrent grab attempt failed.

    Emitted by RP5b on any grab failure (network, parse, no results, etc.).

    Attributes:
        media_ref: Provider-ID key; ``None`` when unbound to a specific item.
        source_tracker: Tracker name; ``None`` when failure is pre-selection.
        reason: Human-readable failure reason, free text kept for v0.
        code: The failure's stable code (E9): the orchestrator's machine reason
            (``no_candidates``, ``circuit_open``, …); ``None`` from an emitter that names none.
    """

    media_ref: MediaRef | None
    source_tracker: str | None
    reason: str
    code: str | None = None


@dataclass(frozen=True, kw_only=True)
class GrabReswitched(Event):
    """A grabbed release was declared dead-stalled and switched for another.

    Emitted by :func:`personalscraper.acquire._reswitch.reswitch_stalled` when a
    grabbed torrent is classified ``STALLED_DEAD`` (dead swarm / broken payload /
    stuck past the deadline): the dead torrent is removed from the client, the
    item is requeued with the failed hash remembered (so the next search excludes
    it), and the next grab picks a DIFFERENT release. Never a silent state — the
    operator sees WHY an "acquisition in progress" item went back to searching
    (product-intent §2 / method section).

    Attributes:
        media_ref: Provider-ID key of the item being reswitched.
        old_hash: The dead release's info-hash (now recorded in ``tried_hashes``).
        reason: Why it was declared dead — a short machine-stable token
            (``dead_swarm`` / ``broken`` / ``deadline``).
    """

    media_ref: MediaRef
    old_hash: str
    reason: str


@dataclass(frozen=True, kw_only=True)
class SeedObligationRecorded(Event):
    """A seed obligation was created, or given the path its media was dispatched to.

    Emitted once a new ``SeedObligation`` row is written: at grab, at dispatch
    (before the move), and for a grab recovered from the crash window; and once a
    dispatch writes a new ``dispatched_path`` on a row that stands. A cross-seed's
    row is announced by ``CrossSeedInjected``.

    Attributes:
        info_hash: Torrent info-hash (hex string).
        source_tracker: Tracker name (e.g. ``"c411"``).
        min_seed_time_s: Minimum seed time in seconds (snapshot from economy config); 0 for a row
            whose rule is ``unknown`` (its tracker declares no economy, row 1015): nothing meets that
            row, and the 0 is no duration owed — no push nor sentence renders it.
        dispatched_path: Absolute path of the dispatched media; ``None`` until move.
    """

    info_hash: str
    source_tracker: str
    min_seed_time_s: int
    dispatched_path: str | None


@dataclass(frozen=True, kw_only=True)
class SeedObligationBreached(Event):
    """A seed obligation was broken: its torrent stopped seeding while the seeding was known owed.

    Emitted once ``breached_at`` is written, by the two writers of it: the operator's « Retirer de qBittorrent
    » (``acquire.entry_settlement``) and the sweep that confirms a torrent gone, or its files gone while the
    client still holds it (``acquire.obligations``), each on
    :func:`~personalscraper.acquire.obligations.owed_now`. A dispatch never emits it: a filing that would
    break an owed seeding waits.

    Attributes:
        info_hash: Torrent info-hash (hex string).
        source_tracker: Tracker name (e.g. ``"c411"``).
        dispatched_path: Absolute path of the dispatched media; ``None`` if unset.
        cause: Why the seeding stopped: ``"removedHere"``, the torrent was removed through the application;
            ``"goneFromClient"``, it left the client outside it; ``"filesGone"``, its files left the disk, the
            client still holding it. A deadline that passes breaks nothing.
    """

    info_hash: str
    source_tracker: str
    dispatched_path: str | None
    cause: BreachCause


@dataclass(frozen=True, kw_only=True)
class LostSeedMoved(Event):
    """What is known of the files of a torrent whose loss broke its obligation changed.

    Emitted by the obligation sweep (``acquire.obligations``) after the write, for a row
    :class:`SeedObligationBreached` announced for lost files: an open screen keeps no card, badge or breach the
    store no longer holds.

    Attributes:
        info_hash: Torrent info-hash (hex string).
        source_tracker: Tracker name (e.g. ``"c411"``).
        files: ``"back"``: on the disk again, the client seeds nothing yet; ``"gone"``: absent again;
            ``"seeding"``: seeded again, the breach is withdrawn and the obligation runs.
    """

    info_hash: str
    source_tracker: str
    files: Literal["gone", "back", "seeding"]


@dataclass(frozen=True, kw_only=True)
class SeedObligationSatisfied(Event):
    """A seed obligation was satisfied (seeding completed successfully).

    Emitted by the obligation sweep (``acquire.obligations``) after it writes
    ``satisfied_at`` — the client reports the seed-time floor or the ratio
    reached. Told by FCM and in-app messages on the torrent (operator ruling
    O6).

    Attributes:
        info_hash: Torrent info-hash (hex string).
        source_tracker: Tracker name (e.g. ``"c411"``).
        satisfied_by: The arm that was met, ``"seedTime"`` or ``"ratio"``; ``None`` for an emitter
            that does not say.
    """

    info_hash: str
    source_tracker: str
    satisfied_by: str | None = None


@dataclass(frozen=True, kw_only=True)
class SeedObligationReleased(Event):
    """A seed obligation was released: its torrent is gone from the client.

    Emitted by the obligation sweep (``acquire.obligations``) after it writes
    ``released_at`` — the torrent stayed absent for the confirmation delay, so
    nothing seeds any more (« released », never « breached »). Told by FCM and
    in-app messages (operator ruling O6).

    Attributes:
        info_hash: Torrent info-hash (hex string).
        source_tracker: Tracker name (e.g. ``"c411"``).
        released_by: Why it ended, ``"removedHere"`` or ``"goneFromClient"``; ``None`` for an emitter
            that does not say.
        breached: Whether it was still owed: :class:`SeedObligationBreached` was announced with it, and a person is
            told of that alone.
        cross_seed: Whether it was a cross-seed's row, which owed nothing: nobody is told.
    """

    info_hash: str
    source_tracker: str
    released_by: str | None = None
    breached: bool = False
    cross_seed: bool = False


@dataclass(frozen=True, kw_only=True)
class PreprodPurgeCompleted(Event):
    """The preprod's nightly purge ran.

    Emitted once per run by ``acquire.preprod_purge.purge_preprod_downloads``, after
    its last decision, on the preprod's own stream. A dry run emits it too, counting
    what it would have purged.

    Attributes:
        purged: Torrents deleted (or, in a dry run, that would have been).
        kept: Torrents in scope that were kept, whatever the reason.
        dry_run: ``True`` when nothing was deleted, marked or journaled.
    """

    purged: int
    kept: int
    dry_run: bool


@dataclass(frozen=True, kw_only=True)
class RatioMeasured(Event):
    """A tracker ratio measurement was recorded.

    Emitted by the account-statistics poll (``app/trackers/stats_poll.py``) for each tracker whose
    finite ratio it read.

    Attributes:
        tracker: Tracker identifier string (e.g. ``"c411"``).
        observed_ratio: Latest measured upload/download ratio.
        target_ratio: The tracker's ``economy.target_ratio``; the default alert threshold for a
            tracker with no economy block.
    """

    tracker: str
    observed_ratio: float
    target_ratio: float


@dataclass(frozen=True, kw_only=True)
class RatioAlertRaised(Event):
    """A tracker's ratio crossed under its alert threshold (K5 DESIGN § 2.7, O-4 A).

    Emitted once per crossing by ``app/trackers/alert.py``; it is re-armed once the ratio is back at
    the threshold plus 0.05. Pushed to the accounts that see the trackers.

    Attributes:
        tracker: The tracker's configured name.
        ratio: The ratio the tracker published (C411's: its client's quotient of its totals), under *threshold*.
        threshold: The tracker's alert threshold.
    """

    tracker: str
    ratio: float
    threshold: float


@dataclass(frozen=True, kw_only=True)
class TrackerAuthFailed(Event):
    """A tracker rejected a grab or a search with an auth error (HTTP 401/403).

    Emitted by the acquisition orchestrator's ``except TrackerAuthError``
    branch when a ``.torrent`` download fails because the tracker credential
    (apikey/passkey/token) is broken, and by the search pass — once per pass —
    when every queried tracker refused its credential. The item stays queued
    (only the operator drops a request); this event is the operator-routable
    signal that the credential needs fixing.

    Attributes:
        tracker: Provider wire name the grab targeted (``top.provider``,
            lowercase), or ``"all"`` when every tracker refused a search.
        http_status: The rejecting HTTP status (401 or 403), or ``None`` at
            search time: the tracker registry keeps the failure's taxon, not
            its status.
        media_ref: The desired item that could not be grabbed or searched.
    """

    tracker: str
    http_status: int | None = None
    media_ref: MediaRef


@dataclass(frozen=True, kw_only=True)
class TrackerDisabled(Event):
    """The engine switched a tracker off for a failure (K5 DESIGN § 2.4, E7).

    Emitted once by ``TrackerHealth.disable_if_persistent`` when a tracker's identifier was refused on two
    passes at least ten minutes apart, or when it stayed unreachable for an hour. Nothing is written into
    the operator's overlay: the state lives in ``acquire.db`` ``tracker_health``.

    Attributes:
        tracker: The tracker's configured name (e.g. ``"c411"``).
        reason: ``"identifierRefused"`` (waits for the operator) or ``"unreachable"`` (lifts itself).
        since: Unix epoch seconds of the switch-off.
    """

    tracker: str
    reason: TrackerDisabledReason
    since: int


@dataclass(frozen=True, kw_only=True)
class TrackerReenabled(Event):
    """A tracker the engine had switched off is served again (K5 DESIGN § 2.4, E7).

    Emitted when an ``unreachable`` switch-off lifts on the tracker's next answer, or when the operator's
    switch lifts an ``identifierRefused`` one after a fresh probe passed.

    Attributes:
        tracker: The tracker's configured name.
    """

    tracker: str


@dataclass(frozen=True, kw_only=True)
class WatcherRunTriggered(Event):
    """Emitted when the Watcher daemon triggers a pipeline run.

    Emitted by ``personalscraper run --trigger-reason <reason>`` before
    ``PipelineStarted``. The reason is set by the watcher loop.

    Attributes:
        reason: Why the run was triggered — ``"completion"``,
            ``"safety_net"``, or ``"manual"`` (watch-now sentinel).
    """

    reason: str


@dataclass(frozen=True, kw_only=True)
class CrossSeedInjected(Event):
    """Emitted when a cross-seed torrent is successfully injected + verified.

    Emitted by :class:`~personalscraper.acquire.cross_seed.CrossSeedService`
    after the obligation record is persisted (emit-after-persist convention).

    Attributes:
        info_hash: The info-hash of the injected torrent.
        tracker: The tracker the cross-seed runs on (the target).
        source_tracker: The same value, under the name v0's readers know.
        source_hash: The info-hash of the original (source) torrent.
        save_path: Absolute path to the data directory used as save path.
    """

    info_hash: str
    tracker: str
    source_tracker: str
    source_hash: str
    save_path: str


@dataclass(frozen=True, kw_only=True)
class CrossSeedSearched(Event):
    """Emitted once per (origin torrent, tracker) pair a cross-seed pass searched.

    Emitted by :class:`~personalscraper.acquire.cross_seed.CrossSeedService` after the pair's row and the
    search history are written, whoever asked.

    Attributes:
        info_hash: The info-hash of the ORIGIN torrent.
        tracker: The tracker searched.
        state: What the pair now reads: ``"active"``, ``"error"``, ``"noMatch"``, or ``"stopped"`` when
            it was excluded while its candidate was checked.
        entered_failure: The failure's code when this search put the pair in failure and it was not in one
            before; ``None`` otherwise, a mismatch included.
        origin_tracker: The tracker the origin torrent runs on, ``None`` when nothing says it.
    """

    info_hash: str
    tracker: str
    state: CrossSeedPairState
    entered_failure: CrossSeedReason | None = None
    origin_tracker: str | None = None


@dataclass(frozen=True, kw_only=True)
class CrossSeedExclusionChanged(Event):
    """What the engine must leave alone was changed by hand: a cut, an exclusion or its undo.

    Emitted by :class:`~personalscraper.app.trackers.cross_seed.CrossSeedService` once the write is
    committed, never for a refused gesture that left the exclusions as they were.

    Attributes:
        info_hash: The info-hash of the ORIGIN torrent the gesture was asked on.
        tracker: The pair's tracker, ``None`` for the whole title.
    """

    info_hash: str
    tracker: str | None


@dataclass(frozen=True, kw_only=True)
class CrossSeedDraftChanged(Event):
    """A draft kept on a tracker was saved, went missing, was found again or was deleted.

    Emitted by :class:`~personalscraper.acquire.publication.PublicationService` after the publication's
    row is written. A draft is neither injected for good nor rejected, so neither of those two events
    would be true of it; a draft the person published is :class:`CrossSeedInjected`, a refused or
    stopped one :class:`CrossSeedRejected`.

    Attributes:
        info_hash: The info-hash of the ORIGIN torrent.
        tracker: The tracker keeping the draft.
        status: ``"draft"`` (saved, or found again), ``"draft_missing"`` or ``"deleted"``.
    """

    info_hash: str
    tracker: str
    status: Literal["draft", "draft_missing", "deleted"]


@dataclass(frozen=True, kw_only=True)
class CrossSeedRejected(Event):
    """Emitted when a cross-seed candidate is rejected before injection.

    Emitted by :class:`~personalscraper.acquire.cross_seed.CrossSeedService`
    at each rejection point — fetch failure, magnet, parse error, structural
    mismatch, or recheck failure. Also by
    :class:`~personalscraper.acquire.publication.PublicationService` for a
    publication that failed, ``info_hash`` then being the torrent it built.

    Attributes:
        info_hash: The info-hash of the CANDIDATE ``.torrent`` (not the
            source). When the candidate carries no hash, this is
            ``<provider>:<tracker_id>`` or ``"unknown"``, never a URL.
        tracker: The tracker the candidate was fetched from.
        reason: Closed-set rejection reason:
            ``"fetch_failed"``
                Transport/auth/circuit error during candidate download.
            ``"magnet_not_supported"``
                Candidate resolved to a magnet link (no ``.torrent`` bytes).
            ``"parse_failed"``
                Candidate ``.torrent`` bytes failed bencode parsing.
            ``"inject_failed"``
                Injection failed — the candidate's info-hash could not be
                computed (:class:`ValueError` from bencode) or the torrent
                client rejected the injection (:class:`ApiError`).
            ``"self_candidate"``
                Candidate ``info_hash`` equals the source ``info_hash``
                (same-release cross-post, or origin-unresolvable loop).
            ``"piece_length_mismatch"``
                ``structural_match``: ``piece_length`` differs.
            ``"file_list_mismatch"``
                ``structural_match``: file count or name/size list differs.
            ``"root_name_mismatch"``
                ``structural_match``: ``info.name`` differs.
            ``"v2_hybrid"``
                ``structural_match``: candidate is v2/hybrid (non-v1).
            ``"obligation_write_failed"``
                Seed obligation persist failed — injection deleted.
            ``"verify_timeout"``
                Recheck verification deadline passed with the check not over.
            ``"recheck_failed"``
                The recheck finished with progress < 1.0.
            ``"creation_failed"``
                A publication stopped before anything was sent.
            ``"publish_failed"``
                The tracker did not take a publication, or never answered.
        source_hash: The info-hash of the source torrent that triggered the
            cross-seed attempt.
        publication: On a publication's or a draft's failure, when it was prepared: it names the
            publication, which a later pass may announce again. ``None`` on a search's candidate, and
            on a publication the tracker took, which is online.
        origin_tracker: With *publication*, the tracker the source torrent runs on, ``None`` when
            nothing says it.
    """

    info_hash: str
    tracker: str
    reason: str
    source_hash: str
    publication: float | None = None
    origin_tracker: str | None = None


@dataclass(frozen=True, kw_only=True)
class DownloadStarted(Event):
    """A wanted item's torrent was first observed downloading in the client.

    Emitted by the reconcile sweep (O4) when a hash-carrying OPEN wanted row
    is first observed in the torrent client with ``progress < 1.0``. Fires at
    most once per info-hash — the ``download_marks`` table persists the mark
    BEFORE the emit (exactly-once, emit-after-persist convention).

    Attributes:
        info_hash: Torrent info-hash (hex string).
        title: Human-readable title of the wanted item (for the feed/toast).
        provider: Tracker wire name the release was grabbed from
            (e.g. ``"c411"``, lowercase), snapshot from the wanted row.
        kind: Wanted kind — ``"movie"``, ``"episode"`` or ``"season"``.
    """

    info_hash: str
    title: str
    provider: str
    kind: str


@dataclass(frozen=True, kw_only=True)
class DownloadProgressed(Event):
    """A downloading torrent crossed a 25/50/75 % progress threshold.

    Emitted by the reconcile sweep (O4) when the observed progress crosses a
    milestone. Only the HIGHEST threshold crossed per reconcile pass fires
    (D8 anti-spam): a 0 → 0.60 jump emits ONE event with ``threshold_pct=50``,
    never two. Progress regressions (e.g. a qBittorrent recheck dropping
    0.80 → 0.20) never re-emit lower thresholds — the persisted
    ``last_threshold`` mark only moves forward.

    Attributes:
        info_hash: Torrent info-hash (hex string).
        title: Human-readable title of the wanted item (for the feed/toast).
        progress: Observed completion ratio at emission time (``0.0``–``1.0``).
        threshold_pct: The milestone crossed — ``25``, ``50`` or ``75``.
    """

    info_hash: str
    title: str
    progress: float
    threshold_pct: int


@dataclass(frozen=True, kw_only=True)
class DownloadCompleted(Event):
    """A wanted item's torrent was first observed fully downloaded.

    Emitted by the reconcile sweep (O4) on the first observation with
    ``progress >= 1.0``. A torrent already complete on its first sighting
    emits ONLY this event — no synthetic ``DownloadStarted`` /
    ``DownloadProgressed`` backfill (events are observations, not history).

    Attributes:
        info_hash: Torrent info-hash (hex string).
        title: Human-readable title of the wanted item (for the feed/toast).
        provider: Tracker wire name the release was grabbed from
            (e.g. ``"c411"``, lowercase), snapshot from the wanted row.
        kind: Wanted kind — ``"movie"``, ``"episode"`` or ``"season"``.
    """

    info_hash: str
    title: str
    provider: str
    kind: str


@dataclass(frozen=True, kw_only=True)
class TorrentRemoved(Event):
    """A torrent left the download client, so its row leaves the live views (K5 E6).

    Emitted by ``DownloadRemoval`` for each entry it removes (``by = "removedHere"``) and by the
    reconcile pass that sees a hash gone from the client (``by = "goneFromClient"``). It says nothing
    of the seed obligation: the removal releases it itself, the sweep releases it after its
    confirmation delay.

    Attributes:
        info_hash: Torrent info-hash (hex string).
        tracker: The configured tracker the entry ran on, or ``None`` when none is known.
        by: Who ended it, ``"removedHere"`` (an application gesture) or ``"goneFromClient"``
            (an outside removal, seen by a poll).
    """

    info_hash: str
    tracker: str | None
    by: str


@dataclass(frozen=True)
class DownloadRate:
    """One torrent's current rates, an entry of :class:`DownloadRates`.

    Attributes:
        info_hash: Torrent info-hash (hex string).
        download_rate: Current download rate in bytes per second; ``0`` when the torrent is not
            downloading, or when the client does not serve the figure.
        upload_rate: Current upload rate in bytes per second; ``0`` when the torrent is not
            uploading, or when the client does not serve the figure.
    """

    info_hash: str
    download_rate: int
    upload_rate: int


@dataclass(frozen=True, kw_only=True)
class DownloadRates(Event):
    """The torrents moving bytes at one watcher poll, batched (K5 E10, DESIGN O-16 A).

    Emitted by the supervisor's watcher cycle from the listings its poll already made: no client
    call is added for it. It carries only the entries with a non-zero rate: the first poll that
    sees none says so with no entry, then an idle client is silent. One event per poll, never one per torrent.

    Attributes:
        entries: The torrents with a non-zero download or upload rate, in the client's order.
    """

    entries: tuple[DownloadRate, ...]


@dataclass(frozen=True, kw_only=True)
class DownloadsMoved(Event):
    """What the queue says of the downloads under way changed at one reading, batched.

    A whole percent gained, a pause, a download that stands still or moves again, one removed from the client, the
    client falling silent or answering again, a torrent the client did not hold, whoever added it. It names no torrent:
    the reads it refreshes say what their reader may see.

    Attributes:
        coming: Whether WHAT COMES changed too: a torrent read as removed, or back in the client. The figures of a show
            (held, on its way, missing) are read again then, and not at each percent.
    """

    coming: bool = False


__all__ = [
    "CrossSeedDraftChanged",
    "CrossSeedExclusionChanged",
    "CrossSeedInjected",
    "CrossSeedRejected",
    "CrossSeedSearched",
    "DownloadCompleted",
    "DownloadProgressed",
    "DownloadRate",
    "DownloadRates",
    "DownloadStarted",
    "DownloadsMoved",
    "FilmAcquired",
    "GrabFailed",
    "GrabSucceeded",
    "LostSeedMoved",
    "PreprodPurgeCompleted",
    "RatioAlertRaised",
    "RatioMeasured",
    "RatioPassChanged",
    "SeasonAbsorbedEpisodes",
    "SeasonEscalatedAfterEpisodeFailures",
    "SeasonFellBackToEpisodes",
    "SeedObligationBreached",
    "SeedObligationRecorded",
    "SeedObligationSatisfied",
    "SeriesFollowed",
    "SeriesUnfollowed",
    "TorrentRemoved",
    "TrackerAuthFailed",
    "TrackerDisabled",
    "TrackerReenabled",
    "WantedAbandoned",
    "WantedEnqueued",
    "WatcherRunTriggered",
]
