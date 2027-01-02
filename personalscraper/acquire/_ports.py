"""Port protocols for the acquire lobe.

RP5c established the minimal lifecycle seam (``close()``).  RP3 extends
``AcquireStore`` with the query/write surface for the five sub-stores,
exposed as attribute namespaces:

  * ``store.follow``     — ``followed_series`` writer + reader
  * ``store.wanted``     — ``wanted`` writer + reader (status transitions)
  * ``store.seed``       — ``seed_obligation`` writer + reader (deletion authority)
  * ``store.cross_seed`` — ``cross_seed_history`` + ``cross_seed_quota`` (watch-seed)
  * ``store.watch``      — ``watch_state`` KV store (watcher daemon state)
  * ``store.requesters`` — ``acquisition_requester`` writer + reader (who asked for a follow)
  * ``store.candidates`` — ``wanted_candidate`` writer + reader (a wanted row's ranked candidates)
  * ``store.grab_costs`` — ``grab_cost`` writer + reader (what each grab cost in ratio)
  * ``store.torrent_uploads`` — ``torrent_upload`` writer + reader (what each torrent sent)
  * ``store.suggestions`` — ``suggestion`` deck writer + paged reader (titles worth following)
  * ``store.synopses`` — ``library_synopsis`` writer (the library's synopses in the metadata language)

All five sub-stores share a single ``acquire.db`` connection.  Cross-process
single-writer is SQLite-native (WAL + ``BEGIN IMMEDIATE`` + ``busy_timeout``):
no flock is held for the store's lifetime, and reads are lock-free.  The
concrete store opens lazily (on first sub-store access).  See
:mod:`personalscraper.acquire.store` for the concrete implementation.

Import direction: this module imports only from ``personalscraper.acquire``
domain VOs + stdlib — never from triage packages (layering, RP5c D3).
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from contextlib import AbstractContextManager
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Protocol, runtime_checkable

if TYPE_CHECKING:
    from personalscraper.acquire._download_marks import DownloadMark
    from personalscraper.acquire._explore_store import _ExploreSubStore
    from personalscraper.acquire._provenance_store import ProvenanceRow
    from personalscraper.acquire._stall_watch import ReplacementWithheld, StallMark
    from personalscraper.acquire.catalogue import CatalogueStore
    from personalscraper.acquire.client_comparison import ComparisonHeld
    from personalscraper.acquire.desired import ProfileOverride
    from personalscraper.acquire.download_readings import DownloadReading
    from personalscraper.acquire.ratio_cost import GrabCost, TorrentUpload, UploadPoint, UploadReading
    from personalscraper.acquire.refusals import SearchRefusals

from personalscraper.acquire.domain import (
    CrossSeedOutcome,
    CrossSeedPair,
    CrossSeedPublication,
    CrossSeedPublicationAct,
    CrossSeedReason,
    CrossSeedStopCause,
    CrossSeedUploadIssue,
    CrossSeedVia,
    CrossSeedWrite,
    FollowCard,
    FollowedSeries,
    FollowKind,
    FollowRequester,
    FollowScope,
    ObligationRecord,
    ReleasedBy,
    SatisfiedBy,
    SearchClaim,
    SeasonReason,
    SeedObligation,
    SeedRuleName,
    SetAsideMark,
    SourceOutcomeRow,
    SuggestionRow,
    TrackerDay,
    TrackerDisabledReason,
    TrackerHealthRow,
    TrackerObservation,
    WantedCandidate,
    WantedItem,
    WantedKind,
    WantedStatus,
)
from personalscraper.core.carried import CarriedAnswer
from personalscraper.core.identity import MediaRef


@runtime_checkable
class FollowSubStore(Protocol):
    """Writer + reader for the ``followed_series`` table."""

    def add(self, series: FollowedSeries) -> int:
        """Persist a follow on its medium's row of its kind (learned ids merged), else insert it; return the rowid."""
        ...

    def learn_ids(self, followed_id: int, ref: MediaRef) -> None:
        """Add to a row the provider ids it lacks, unless another row already names exactly the widened set."""
        ...

    def get(self, followed_id: int) -> FollowedSeries | None:
        """Return the :class:`FollowedSeries` for *followed_id*, or ``None``."""
        ...

    def find_all_by_ref(self, media_ref: MediaRef, *, kind: FollowKind | None = None) -> list[FollowedSeries]:
        """Return every row holding one of *media_ref*'s ids, TVDB matches first, then TMDB, then IMDb.

        TVDB and TMDB ids match rows of the medium's kind only (with no *kind*, a
        ref holding a TVDB id is a show); IMDb ids match across kinds.
        """
        ...

    def find_all_by_refs(self, lookups: Sequence[tuple[MediaRef, FollowKind | None]]) -> list[list[FollowedSeries]]:
        """Answer many :meth:`find_all_by_ref` lookups at once: one list of rows per lookup, in the order asked."""
        ...

    def find_by_ref(self, media_ref: MediaRef, *, kind: FollowKind | None = None) -> FollowedSeries | None:
        """Return the follow of *media_ref*'s medium, or ``None``.

        The first row :meth:`find_all_by_ref` finds; on two or more (a
        duplicate) it logs ``acquire.follow.duplicate_id``.
        """
        ...

    def list_active(self) -> list[FollowedSeries]:
        """Return the active FOLLOWS (scope ``follow``, not removed), ordered by id."""
        ...

    def list_requests(self) -> list[FollowedSeries]:
        """Return the standing one-off request rows (scope ``request``, active, not removed), ordered by id."""
        ...

    def list_all(self) -> list[FollowedSeries]:
        """Return every ``followed_series`` row, any scope and state, ordered by id."""
        ...

    def end_request(self, followed_id: int, *, now: int) -> bool:
        """End a closed one-off request in one conditional statement; ``True`` when this call did it."""
        ...

    def refollow(self, followed_id: int) -> None:
        """Make an existing row a standing follow again (active, scope ``follow``, not removed)."""
        ...

    def set_active(self, followed_id: int, active: bool) -> None:
        """Set the ``active`` flag on a ``followed_series`` row."""
        ...

    def delete(self, followed_id: int) -> None:
        """REMOVE a follow (not a pause).

        Its queued wanted rows go; the follow goes with them when nothing else is left, else it is
        marked removed (a closed row keeps its follow).
        """
        ...

    def clear_quality_profile(self, followed_id: int) -> None:
        """Drop a follow's stored profile, so the follow goes by the general profile.

        Args:
            followed_id: Rowid of the ``followed_series`` row.
        """
        ...

    def set_replace_owned(self, followed_id: int) -> None:
        """Raise the §5 replacement authorisation of a film follow (``askReplacement``)."""
        ...

    def clear_replace_owned(self, followed_id: int) -> None:
        """Lower the §5 replacement authorisation: the replacement ended."""
        ...

    def end_replacements_of(self, hashes: Sequence[str]) -> list[int]:
        """Lower the authorisation of the follows whose want holds one of *hashes*; their ids."""
        ...

    def card(self, followed_id: int) -> FollowCard | None:
        """Return the card facts of one row (poster, show status, a film's release), or ``None``."""
        ...

    def set_release(self, followed_id: int, *, release_date: str | None, unreleased: bool, read_at: int) -> None:
        """Write what the provider just answered about a film's release."""
        ...

    def set_subtitles_accepted(self, followed_id: int, accepted: bool) -> bool:
        """Write whether this acquisition also takes a VOSTFR release; whether that changed."""
        ...

    def set_profile_override(self, followed_id: int, override: ProfileOverride) -> bool:
        """Write what this acquisition changes in the quality profile for itself; whether that changed."""
        ...

    def refused_by_profile(self, followed_id: int, *, picks: Collection[int] = ()) -> list[int]:
        """The rows a change of the acquisition's profile searches again; of those held for a pick, *picks* alone."""
        ...

    def search_refused_again(
        self, followed_id: int, wanted_id: int | None = None, *, picks: Collection[int] = ()
    ) -> list[int]:
        """Make the rows the acquisition's profile refused due again, once; which."""
        ...

    def merge_metadata(
        self,
        followed_id: int,
        *,
        poster_url: str | None,
        overview: str | None,
        year: int | None,
        title: str | None = None,
        original_title: str | None = None,
        original_language: str | None = None,
    ) -> None:
        """Merge the card metadata columns additively (``None`` never clears)."""
        ...

    def set_titles(self, followed_id: int, *, title: str, original_title: str) -> None:
        """Replace a follow's display title and original title together."""
        ...

    def mark_original_backfill_attempt(self, followed_id: int, *, at: int) -> None:
        """Stamp when the detect back-fill last tried to heal a follow's original title or language."""
        ...


@runtime_checkable
class WantedSubStore(Protocol):
    """Writer + reader for the ``wanted`` table."""

    def add(self, item: WantedItem) -> int:
        """Insert a :class:`WantedItem` row and return its rowid."""
        ...

    def get(self, wanted_id: int) -> WantedItem | None:
        """Return the :class:`WantedItem` for *wanted_id*, or ``None``."""
        ...

    def set_status(self, wanted_id: int, status: WantedStatus) -> None:
        """Transition the ``status`` column of a ``wanted`` row."""
        ...

    def set_status_from(self, wanted_id: int, status: WantedStatus, *, expected: WantedStatus) -> bool:
        """Transition a row's ``status`` only while it holds *expected*; return whether it wrote."""
        ...

    def list_at(self, *statuses: WantedStatus) -> list[WantedItem]:
        """Return the ``wanted`` rows holding any of *statuses*, read at one instant."""
        ...

    def list_pending(self) -> list[WantedItem]:
        """Return all ``wanted`` rows with ``status='pending'`` (partial-index path)."""
        ...

    def list_grabbed(self) -> list[WantedItem]:
        """Return all ``wanted`` rows with ``status='grabbed'`` (downloads read-model)."""
        ...

    def list_fallback_episodes(self) -> list[WantedItem]:
        """Return all ``wanted`` rows with ``status='fallback_episodes'``, ordered by id."""
        ...

    def list_searching(self) -> list[WantedItem]:
        """Return all ``wanted`` rows with ``status='searching'`` — NO age threshold.

        Reconciliation input: a row can hold a ``grabbed_hash`` while reading
        'searching' (§11(d) crash window), and that row is closable ONLY here.
        """
        ...

    def list_available(self) -> list[WantedItem]:
        """Return all ``wanted`` rows with ``status='available'`` — the grab pass queue."""
        ...

    def record_search_outcome(
        self,
        wanted_id: int,
        outcome: str,
        found: int | None,
        best: dict[str, object] | None = None,
        refusals: SearchRefusals | None = None,
    ) -> None:
        """Persist the verdict of the last search on *wanted_id*.

        Called at EVERY exit path of the search pass. ``found`` is ``None``
        when the search did NOT conclude (outage / dead swarm / open circuit):
        zero would falsely claim « I looked, there is nothing ». ``best`` is
        the top-ranked candidate's summary, always written (a chose-nothing
        pass clears it). ``refusals`` is what a concluded search found and
        which profile demand refused it (row 857), always written too.
        """
        ...

    def record_grab_failure(self, wanted_id: int, reason: str, at: int) -> None:
        """Persist the reason the LAST grab attempt failed (§8: rien en silence).

        Written on every non-success grab disposition; a successful
        ``mark_grabbed`` clears it.
        """
        ...

    def ids_with_grab_reason(self, reasons: Iterable[str]) -> frozenset[int]:
        """Return the ids of the rows whose LAST grab attempt left one of *reasons*.

        The read behind a hold: a row whose person-named release is gone (or whose grab failed)
        carries a hold reason until a person's new pick is grabbed.
        """
        ...

    def abandon_grabbed(self, followed_id: int, hashes: Collection[str]) -> list[WantedItem]:
        """Close ``abandoned`` the grabbed rows of a follow holding one of *hashes*; the torrents are left."""
        ...

    def abandon_set_aside(
        self, followed_id: int, season: int, episode: int | None, hashes: Collection[str]
    ) -> list[WantedItem]:
        """Close ``abandoned`` the rows of an episode (or a season) a person set aside; the rows closed."""
        ...

    def grab_reason(self, wanted_id: int) -> str | None:
        """Return the reason the row's LAST grab attempt left; ``None`` when it left none."""
        ...

    def grab_failure(self, wanted_id: int) -> str | None:
        """Return the reason a waiting row holds no torrent after a grab, until a search takes it again."""
        ...

    def claim_for_search(self, wanted_id: int, now: int) -> bool:
        """Atomically claim a pending item; return ``True`` iff this call won."""
        ...

    def refund_search_attempt(self, wanted_id: int) -> bool:
        """Give back the attempt a claim consumed when the search never concluded.

        ``claim_for_search`` increments ``attempts`` before the verdict is known, so a
        tracker outage would otherwise count as a concluded search. Clamped at zero.
        """
        ...

    def claim_for_grab(self, wanted_id: int, now: int) -> bool:
        """Atomically claim an ``available`` item; return ``True`` iff this call won.

        The grab pass's counterpart to :meth:`claim_for_search`: it matches
        ``status='available'`` only, so the two passes never steal each other's
        rows.
        """
        ...

    def release_cut_claims(
        self, claimed_since: int, *, followed_id: int | None, excluded_follows: Collection[int] = ()
    ) -> int:
        """Give back to ``pending`` the hashless rows a dead pass claimed since *claimed_since*."""
        ...

    def reclaim_stale_searching(self, wanted_id: int, older_than: int) -> bool:
        """Atomically recover a stale hash-less 'searching' row to 'pending'.

        Rowcount-gated exactly like :meth:`claim_for_search`: a row already
        re-claimed, already grabbed, or carrying a ``grabbed_hash`` (the
        §11(d) crash window) is NEVER reverted. Returns ``True`` iff this call
        recovered it.
        """
        ...

    def record_grab_intent(self, wanted_id: int, info_hash: str) -> bool:
        """Reserve the chosen hash on a 'searching' row BEFORE ``add()`` (D2).

        Guarded on ``status='searching' AND grabbed_hash IS NULL``; returns
        ``True`` iff this call reserved the row.
        """
        ...

    def confirm_grab_intent(self, wanted_id: int, info_hash: str) -> bool:
        """Promote an intent row to 'grabbed' once its torrent is confirmed (D2).

        Guarded on ``status='searching' AND grabbed_hash IS NOT NULL`` — the
        reconciliation's replay of a decision already taken, idempotent.
        """
        ...

    def clear_grab_intent(self, wanted_id: int) -> bool:
        """Release a reserved hash whose ``add()`` failed (D2).

        Guarded on ``status='searching' AND grabbed_hash IS NOT NULL`` so it can
        never disarm a confirmed grab; returns ``True`` iff it released one.
        """
        ...

    def hashes_in_flight(self) -> set[str]:
        """Return the lowercase hashes of every OPEN row carrying one (probe set)."""
        ...

    def list_by_grabbed_hashes(self, hashes: Iterable[str]) -> list[WantedItem]:
        """Return the rows of any status holding one of *hashes* (any letter case), oldest first."""
        ...

    def mark_grabbed(self, wanted_id: int, info_hash: str) -> bool:
        """Persist ``status='grabbed'`` + ``info_hash`` over a live row — the confirmation half of the claim (D2).

        Returns:
            Whether the row was written; ``False`` when it no longer holds the claim (or is gone).
        """
        ...

    def mark_done(self, wanted_id: int) -> bool:
        """Close ONE ``grabbed`` row confirmed in the library (reconciliation)."""
        ...

    def requeue_missing(self, wanted_id: int) -> bool:
        """Requeue an OPEN hash-carrying row whose torrent vanished (and is unowned).

        Guarded on ``grabbed_hash IS NOT NULL`` + the OPEN statuses, so the
        §11(d) crash window ('searching' + hash) is requeueable too.
        """
        ...

    def list_tried_hashes(self, wanted_id: int) -> tuple[str, ...]:
        """Return the info-hashes already grabbed-and-failed for this item (reswitch #342)."""
        ...

    def set_carried_grabbed_hash(self, wanted_id: int, info_hash: str) -> None:
        """Write the torrent a row just added by a carried write already held."""
        ...

    def append_tried_hash(self, wanted_id: int, info_hash: str, *, removed: bool = False) -> None:
        """Remember *info_hash* as a release already grabbed-and-failed, or *removed* (idempotent, lowercase)."""
        ...

    def tried_a_removed(self, wanted_id: int) -> bool:
        """Tell whether a torrent this item took was removed, rather than given up as failed."""
        ...

    def say_unreadable(self, wanted_id: int, now: int, *, every: int) -> bool:
        """Claim the log line of a row whose criteria cannot be read.

        Args:
            wanted_id: The ``wanted`` row.
            now: Epoch seconds of the pass.
            every: The shortest time between two lines, in seconds.

        Returns:
            True when the line is this pass's to write.
        """
        ...

    def set_criteria(self, wanted_id: int, criteria_json: str | None) -> None:
        """Write a row's search criteria, whole (a replacement's held copy, row 1012)."""
        ...

    def list_higher_after(self) -> list[WantedItem]:
        """Return the closed wants whose film is to be asked again above the copy they filed."""
        ...

    def requeue_for_reswitch(self, wanted_id: int, failed_hash: str, now: int) -> bool:
        """Atomically append *failed_hash* to tried_hashes AND requeue the row, clock reset (reswitch #342)."""
        ...

    def asked_at_of(self, wanted_id: int) -> int | None:
        """Say when a row whose cadence clock was restarted had been asked; ``None`` while none was."""
        ...

    def standing(self, wanted_id: int) -> dict[str, Any] | None:
        """Read what :meth:`requeue_for_reswitch` writes over of a row."""
        ...

    def stand_again(self, wanted_id: int, before: Mapping[str, Any], *, ended_too: bool = False) -> bool:
        """Undo a :meth:`requeue_for_reswitch`, unless the row took another release or closed since."""
        ...

    def resurrect(self, wanted_id: int, now: int) -> bool:
        """Re-open an ``abandoned`` row of an active follow's still-missing request (B.4)."""
        ...

    def list_stale_searching(self, older_than: int) -> list[WantedItem]:
        """Return ``wanted`` rows stuck in 'searching' older than the threshold."""
        ...

    def list_for_episode(self, followed_id: int, *, season: int, episode: int) -> list[WantedItem]:
        """Return every ``wanted`` row of one episode, any status, ordered by id."""
        ...

    def reading_once(self) -> AbstractContextManager[None]:
        """Read every follow's rows once, for an answer that asks them follow by follow and writes nothing."""
        ...

    def list_for_followed(self, followed_id: int, *, kind: WantedKind) -> list[WantedItem]:
        """Return EVERY ``wanted`` row of one follow (any status), ordered by id.

        Closed rows are included on purpose: the « which row governs » rule
        belongs to the shared selector, not to each caller's WHERE clause.
        """
        ...

    def abandon_untaken(self, followed_id: int) -> list[WantedItem]:
        """Close ``abandoned`` every waiting row of a follow that holds no torrent, and return them.

        Only ``pending`` and ``available`` rows with no ``grabbed_hash``: a row holding a torrent, or one a
        pass holds a claim on (``searching``), is left as it is. The episodes absorbed by a season no longer
        open are closed with them, and not returned: their season spoke for them.

        Args:
            followed_id: The follow's rowid.

        Returns:
            The rows closed, as they were before the close.
        """
        ...

    def abandon_untaken_of_removed(self) -> list[WantedItem]:
        """Do :meth:`abandon_untaken` for every removed follow that still holds such a row.

        Returns:
            The rows closed, as they were before the close.
        """
        ...

    def find(
        self,
        *,
        followed_id: int,
        kind: WantedKind,
        season: int | None,
        episode: int | None,
        statuses: tuple[str, ...] | None = None,
    ) -> WantedItem | None:
        """Return the first matching wanted row, or None (soft dedup guard).

        Uses NULL-safe comparison (``IS`` not ``=``) for ``season`` and
        ``episode`` so that a NULL episode in a future movie case does not
        accidentally match an episode row.

        Without ``statuses`` the lookup is status-agnostic and returns the
        OLDEST matching row; with ``statuses`` only rows in those statuses
        match — the way to find the LIVE row when an older terminal one
        shares the same coordinates.

        Args:
            followed_id: FK to ``followed_series`` row, or ``None``.
            kind: ``"movie"``, ``"episode"`` or ``"season"``.
            season: Season number, or ``None`` for movies.
            episode: Episode number, or ``None`` for movies.
            statuses: When given, restrict the match to these statuses.

        Returns:
            The first matching :class:`WantedItem` if found, else ``None``.
        """
        ...

    def absorb_episodes(
        self, season_wanted_id: int, episode_ids: tuple[int, ...], *, by_person: bool = False
    ) -> tuple[int, ...]:
        """Transition episode wanteds to ``absorbed``, linking them to the season row.

        Called when a season wanted absorbs its live episode siblings (R5). A row holding a
        torrent is only pointed; a row held for a person's choice is left alone unless
        ``by_person`` (the person's own season ask).

        Args:
            season_wanted_id: Rowid of the absorbing season ``wanted`` row.
            episode_ids: Rowids of the episode rows to absorb.
            by_person: ``True`` for a person's own season ask, which takes a held row too.

        Returns:
            The rowids actually transitioned to ``absorbed``.
        """
        ...

    def fallback_season(self, season_wanted_id: int) -> bool:
        """Transition a season row to ``fallback_episodes`` — the cutoff path (R6).

        Guarded on ``kind='season'`` and OPEN_WANTED_STATUSES.

        Args:
            season_wanted_id: Rowid of the season ``wanted`` row.

        Returns:
            ``True`` iff the row transitioned.
        """
        ...

    def reopen_season(
        self, season_wanted_id: int, tried: Collection[str], now: int, reason: SeasonReason | None = None
    ) -> bool:
        """Re-open a season split into its episodes, the packs it took remembered, its clock restarted.

        Args:
            season_wanted_id: Rowid of the season ``wanted`` row.
            tried: The info-hashes of every pack the season took, added to the row's own.
            now: Unix epoch seconds, the row's fresh ``enqueued_at``.
            reason: Why it is asked whole again, in place of the one it was first asked for.

        Returns:
            ``True`` iff the row transitioned (was ``fallback_episodes``).
        """
        ...

    def ask_by_person(self, wanted_ids: Collection[int]) -> None:
        """Make open requests a person's, whoever opened them, the engine's reason for them forgotten."""
        ...


@runtime_checkable
class SeedSubStore(Protocol):
    """Writer + reader for the ``seed_obligation`` table (deletion authority)."""

    def add(self, obligation: SeedObligation) -> int:
        """Insert a new :class:`SeedObligation`; returns the row id."""
        ...

    def add_if_absent(self, obligation: SeedObligation) -> int | None:
        """Insert *obligation* unless an active row carries its hash; the new row id, or ``None``."""
        ...

    def add_or_complete_cross_seed(self, obligation: SeedObligation) -> Literal["inserted", "completed", "held"]:
        """Insert a cross-seed's row, or set path and origin on the bare open row of (hash, tracker)."""
        ...

    def find_active_by_hash(self, info_hash: str) -> SeedObligation | None:
        """Return the first active obligation carrying *info_hash*, or ``None``."""
        ...

    def list_active_by_hash(self, info_hash: str) -> list[SeedObligation]:
        """Return every active obligation carrying *info_hash*, met or not, oldest first."""
        ...

    def find_released_by_hash(self, info_hash: str) -> SeedObligation | None:
        """Return the latest released obligation carrying *info_hash*, or ``None``."""
        ...

    def latest_dispatched_path(self, info_hash: str) -> str | None:
        """Return where the torrent's files went, from an active obligation or a released one."""
        ...

    def set_dispatched_path(self, info_hash: str, path: str) -> int:
        """Backfill ``dispatched_path`` on the active obligations for *info_hash*."""
        ...

    def untraced(self) -> list[SeedObligation]:
        """Return the unreleased rows no library folder is known for and nothing ties to a medium."""
        ...

    def find_active_under(self, path: Path) -> list[SeedObligation]:
        """Return all active obligations for *path* or any of its descendants.

        Matches obligations whose ``dispatched_path`` is either exactly *path*
        OR a descendant of *path* (boundary-safe LIKE with ESCAPE).
        Only returns obligations where ``released_at IS NULL``.
        """
        ...

    def list_unreleased(self) -> list[SeedObligation]:
        """Return every obligation not yet released, satisfied or not."""
        ...

    def list_records(self) -> list[ObligationRecord]:
        """Return every obligation with every fact it holds, newest first."""
        ...

    def mark_satisfied(self, obligation_id: int, satisfied_at: int, by: SatisfiedBy | None = None) -> int:
        """Set ``satisfied_at`` (and the rule met, when given) on an open obligation row; return the row count."""
        ...

    def adopt_rule(self, obligation_id: int, seed_rule: SeedRuleName, min_seed_time_s: int, min_ratio: float) -> bool:
        """Write a tracker's rule and floors on an open, unmet ``unknown`` row; ``True`` when written."""
        ...

    def mark_absent(self, obligation_id: int, seen_at: int) -> int:
        """Record the first sweep that did not find the torrent; return the row count."""
        ...

    def clear_absent(self, obligation_id: int) -> int:
        """Forget an absence (the torrent was seen again); return the row count."""
        ...

    def release(self, obligation_id: int, released_at: int, by: ReleasedBy) -> int:
        """Set ``released_at`` and why (``removedHere`` / ``goneFromClient``); return the row count."""
        ...

    def withdraw_unadded(self, info_hash: str) -> int:
        """Delete the open, never observed, unfiled rows of a torrent that never entered the client."""
        ...

    def mark_breach_seen(self, info_hash: str, tracker: str, seen_at: int) -> int:
        """Mark a breached obligation of that tracker as seen (it stays listed); return the row count."""
        ...

    def record_observed(self, obligation_id: int, ratio: float, seed_time_s: int, observed_at: int) -> int:
        """Keep the torrent's own ratio and seed time as the sweep last read them; return the row count."""
        ...

    def set_seeding_since(self, obligation_id: int, since: int) -> int:
        """Write the instant an open row's seeding is counted from; return the row count."""
        ...

    def clear_breach(self, obligation_id: int) -> None:
        """Withdraw a breach of an unreleased row: its torrent's files are back."""
        ...

    def mark_breached(self, obligation_id: int, breached_at: int) -> None:
        """Set ``breached_at`` on an obligation row."""
        ...

    def unrecorded_dispatches(self) -> list[tuple[str, str, int | None]]:
        """Return ``(info_hash, dispatch_path, grabbed_at)`` of each filed torrent no obligation row names."""
        ...

    def unrecorded_under(self, path: Path) -> list[str]:
        """Return the hashes of :meth:`unrecorded_dispatches` filed at *path* or below it."""
        ...

    def hashes_filed_under(self, path: Path) -> tuple[str, ...]:
        """Every hash provenance or an obligation row (released or not) files at *path* or below it."""
        ...

    def filed_paths(self) -> list[tuple[str, str]]:
        """Return ``(lower-case hash, path)`` of every filing provenance or an obligation row records."""
        ...

    def pathless_filed_under(self, path: Path) -> list[SeedObligation]:
        """Return the unreleased rows with no path whose torrent the provenance files at *path* or below it."""
        ...


@runtime_checkable
class WatchSubStore(Protocol):
    """Writer + reader for the ``watch_state`` key-value table."""

    def get_last_successful_run_at(self) -> float | None:
        """Return the persisted ``last_successful_run_at`` timestamp, or ``None``."""
        ...

    def set_last_successful_run_at(self, ts: float) -> None:
        """Persist the ``last_successful_run_at`` timestamp (upsert)."""
        ...

    def get_marks(self, prefix: str) -> dict[str, float]:
        """Return every reading mark stored under *prefix*, keyed by what follows it."""
        ...

    def set_marks(
        self, prefix: str, values: dict[str, float], *, delete: set[str] | frozenset[str] = frozenset()
    ) -> None:
        """Write and delete reading marks under *prefix* in one transaction."""
        ...


@runtime_checkable
class DownloadReadingsSubStore(Protocol):
    """Writer + reader for the ``download_reading`` table: what the watcher last read of the downloads."""

    def every(self) -> dict[str, DownloadReading]:
        """Return every reading, by lower-case hash."""
        ...

    def get(self, info_hash: str) -> DownloadReading | None:
        """Return the reading of *info_hash*, or ``None``."""
        ...

    def settle(self, readings: Iterable[DownloadReading], dropped: Collection[str] = ()) -> None:
        """Write a cycle's readings and drop those no row holds any more, in one transaction."""
        ...


@runtime_checkable
class StallWatchSubStore(Protocol):
    """Writer + reader for the ``stall_watch`` table: the reswitch's stall marks (row 647)."""

    def get(self, info_hash: str) -> StallMark | None:
        """Return the mark of *info_hash*, or ``None``."""
        ...

    def mark(self, info_hash: str, stalled_since: int, progress: float) -> None:
        """Write *info_hash*'s mark, replacing the one it had."""
        ...

    def clear(self, info_hash: str) -> None:
        """Delete *info_hash*'s mark (none is a no-op)."""
        ...

    def prune(self, kept_hashes: Iterable[str]) -> int:
        """Delete the marks whose hash is not in *kept_hashes*; return the count."""
        ...

    def restamp_all(self, stalled_since: int) -> None:
        """Date every mark *stalled_since*, its progress kept (row 717, R1)."""
        ...

    def read_pass(self) -> int | None:
        """Return when a reswitch pass last read the client connected, or ``None``."""
        ...

    def record_read_pass(self, at: int) -> None:
        """Record that a reswitch pass read the client connected at *at*."""
        ...

    def record_moved(self, at: int) -> None:
        """Record that the frequent reader saw the client move bytes."""
        ...

    def moved_at(self) -> int | None:
        """Return when bytes were last seen moving, or ``None``."""
        ...

    def record_asked(self, at: int) -> None:
        """Record that the frequent reader asked a pass."""
        ...

    def asked_at(self) -> int | None:
        """Return when the frequent reader last asked a pass, or ``None``."""
        ...

    def record_connection(self, at: int, up: bool, gap_s: int = ...) -> None:
        """Record one read of the client's network connection by its frequent reader (row 732)."""
        ...

    def connection_read_gap(self) -> int:
        """Return the longest time between two reads of one streak, as the reader's last read declared it."""
        ...

    def connection_streak(self) -> tuple[int, int | None] | None:
        """Return ``(last read, start of the connected streak)``, or ``None`` when no reader recorded one."""
        ...

    def settle_withheld(
        self,
        reason: str | None,
        standing: Mapping[str, float],
        dead: Collection[str],
        now: int,
        left: Mapping[str, str] | None = None,
    ) -> None:
        """Settle the downloads whose replacement is held back after a pass, in one transaction (row 954)."""
        ...

    def withheld(self, info_hashes: Collection[str]) -> dict[str, ReplacementWithheld]:
        """Read which of *info_hashes* the reswitch holds the replacement of back (row 954)."""
        ...


@runtime_checkable
class CrossSeedSubStore(Protocol):
    """Writer + reader for ``cross_seed_history``, ``cross_seed_quota`` and ``cross_seed_clock``."""

    def record_search(self, source_hash: str, tracker: str) -> None:
        """Record a cross-seed search attempt (upsert by source_hash+tracker)."""
        ...

    def carry_search(self, source_hash: str, tracker: str, searched_at: float) -> CarriedAnswer:
        """Write a search with its own date, never over one (a carried write)."""
        ...

    def was_searched_recently(self, source_hash: str, tracker: str, days: int) -> bool:
        """Return ``True`` if the pair was searched within *days*."""
        ...

    def last_searches(self) -> dict[str, float]:
        """Return when each source torrent was last searched, by lower-case info-hash."""
        ...

    def claim_search(self, max_per_day: int, delay_s: int, now: float) -> SearchClaim:
        """Claim one torrent's search against the daily quota and the delay, in one transaction."""
        ...

    def daily_searches_remaining(self, max_per_day: int) -> int:
        """Return remaining quota for today (max_per_day - today's count)."""
        ...


@runtime_checkable
class CrossSeedPairSubStore(Protocol):
    """Writer + reader for the cross-seed pair and exclusion tables (migrations 031 and 032)."""

    def get(self, source_hash: str, tracker: str) -> CrossSeedPair | None:
        """Return one pair, ``None`` when nothing was ever written of it."""
        ...

    def of_source(self, source_hash: str) -> list[CrossSeedPair]:
        """Return the stored pairs of one origin."""
        ...

    def of_tracker(self, tracker: str) -> list[CrossSeedPair]:
        """Return the stored pairs towards one tracker."""
        ...

    def by_entry(self, entry_hash: str) -> list[CrossSeedPair]:
        """Return the pairs whose cross-seed is this client entry."""
        ...

    def all(self) -> list[CrossSeedPair]:
        """Return every stored pair."""
        ...

    def begin_attempt(self, source_hash: str, tracker: str, attempt_hash: str, at: float) -> bool:
        """Claim an injection; ``False`` when the pair is active, or one is already open on it or on this hash."""
        ...

    def clear_attempt(self, source_hash: str, tracker: str) -> None:
        """Drop the open attempt of a pair that ends without an outcome."""
        ...

    def open_attempts(self) -> list[CrossSeedPair]:
        """Return the pairs holding an open attempt."""
        ...

    def write_outcome(
        self,
        source_hash: str,
        tracker: str,
        *,
        state: CrossSeedOutcome,
        at: float,
        reason: CrossSeedReason | None = None,
        candidate: str | None = None,
        via: CrossSeedVia | None = None,
        entry_hash: str | None = None,
        tracker_reason: str | None = None,
        upload_issue: CrossSeedUploadIssue | None = None,
        keep_claim: bool = False,
        failures: Collection[str] = (),
        adopted: bool = False,
    ) -> CrossSeedWrite:
        """Write what an attempt ended in, replacing the earlier row; false when *keep_claim* held back."""
        ...

    def stop(self, source_hash: str, tracker: str, cause: CrossSeedStopCause, at: float) -> bool:
        """Mark a running pair stopped; ``True`` when this call did it."""
        ...

    def mark_absent(self, source_hash: str, tracker: str, seen_at: float) -> bool:
        """Record a running pair's entry first seen missing; ``True`` when this call did it."""
        ...

    def clear_absent(self, source_hash: str, tracker: str) -> None:
        """Forget a pair's absence."""
        ...

    def exclude_pair(self, source_hash: str, tracker: str) -> None:
        """Exclude one pair from the engine's passes."""
        ...

    def exclude_title(self, keys: Sequence[str]) -> None:
        """Exclude a title, one row per key."""
        ...

    def undo_pair(self, source_hash: str, tracker: str) -> None:
        """Lift one pair's exclusion."""
        ...

    def undo_title(self, keys: Sequence[str]) -> None:
        """Lift every title exclusion any of the keys belongs to."""
        ...

    def is_excluded(self, source_hash: str, tracker: str, keys: Sequence[str]) -> bool:
        """Whether the pair, or its title by one of the keys, is excluded."""
        ...


@runtime_checkable
class PublicationSubStore(Protocol):
    """Writer + reader for the ``cross_seed_publication`` table (migrations 033 and 035)."""

    def get(self, source_hash: str, tracker: str) -> CrossSeedPublication | None:
        """Return the publication of one pair, ``None`` when it was never asked."""
        ...

    def all(self) -> list[CrossSeedPublication]:
        """Return every publication."""
        ...

    def by_hash(self, info_hash: str) -> list[CrossSeedPublication]:
        """Return the publications bearing this hash, built here or the tracker's own."""
        ...

    def open_ones(self) -> list[CrossSeedPublication]:
        """Return those ``prepared``, ``sending`` or ``unanswered``."""
        ...

    def unfinished(self) -> list[CrossSeedPublication]:
        """Return those ended whose pair still claims their hash."""
        ...

    def open_drafts(self, tracker: str | None = None) -> list[CrossSeedPublication]:
        """Return those ``draft`` or ``draft_missing``, of one tracker or of all."""
        ...

    def keeps_files(self, info_hash: str) -> bool:
        """Say whether the torrent is the origin or the entry of a publication that is out, or may be."""
        ...

    def waiting(self, followed_before: float) -> list[CrossSeedPublication]:
        """Return those ``sent``, ``unanswered`` or ``draft_missing`` not asked about since *followed_before*."""
        ...

    def prepare(
        self,
        source_hash: str,
        tracker: str,
        *,
        title: str | None,
        sheet_digest: str,
        asked_by: str,
        at: float,
        act: CrossSeedPublicationAct = "publication",
    ) -> bool:
        """Open a publication; ``False`` when the earlier one may be online or kept as a draft."""
        ...

    def built(self, source_hash: str, tracker: str, info_hash: str, *, title: str | None = None) -> bool:
        """Record the built torrent's hash on a ``prepared`` publication, and the name it is sent under."""
        ...

    def claim_sending(self, source_hash: str, tracker: str, at: float) -> bool:
        """Move ``prepared`` to ``sending``; ``True`` for the one caller that did it."""
        ...

    def site_hashed(self, source_hash: str, tracker: str, site_hash: str) -> bool:
        """Record the tracker's own hash on a ``sent`` or ``listed`` publication."""
        ...

    def answered_sent(
        self,
        source_hash: str,
        tracker: str,
        at: float,
        *,
        site_id: str | None = None,
        site_hash: str | None = None,
    ) -> bool:
        """Record that the tracker took it; ``True`` when this call did."""
        ...

    def answered_refused(self, source_hash: str, tracker: str, at: float) -> bool:
        """Record that it is known not to be online; ``True`` when this call did."""
        ...

    def unanswered(self, source_hash: str, tracker: str) -> bool:
        """Record that the sending got no answer; ``True`` when this call did."""
        ...

    def drafted(self, source_hash: str, tracker: str, *, draft_id: str | None) -> bool:
        """Record that the tracker keeps the draft; ``True`` when this call did."""
        ...

    def draft_missing(self, source_hash: str, tracker: str, at: float) -> bool:
        """Record that the draft was not found; ``True`` when this call did."""
        ...

    def draft_found(self, source_hash: str, tracker: str, *, draft_id: str | None) -> bool:
        """Record that the draft is in the list; ``True`` when it was a draft."""
        ...

    def listed(self, source_hash: str, tracker: str) -> bool:
        """Record that the tracker lists it; ``True`` when this call did."""
        ...

    def followed(self, source_hash: str, tracker: str, at: float) -> bool:
        """Date the last question asked about it; ``True`` when this call did."""
        ...


@runtime_checkable
class SetAsideSubStore(Protocol):
    """Writer + reader for the ``episode_set_aside`` table (migration 052)."""

    def mark(self, followed_id: int, season: int, episode: int | None, *, at: int, account_id: str | None) -> bool:
        """Set an episode (or a whole season) aside; ``True`` when this call wrote the mark."""
        ...

    def lift_season(self, followed_id: int, season: int) -> int:
        """Delete every mark of one season; how many were deleted."""
        ...

    def lift_episode(self, followed_id: int, season: int, episode: int) -> bool:
        """Delete one episode's own mark; ``True`` when one was deleted."""
        ...

    def holds(self, followed_id: int, season: int, episode: int | None) -> bool:
        """Whether the episode is set aside (its own mark or its season's); ``None`` asks about any mark."""
        ...

    def list_for(self, followed_id: int) -> list[SetAsideMark]:
        """The marks of one follow, by season then episode."""
        ...


@runtime_checkable
class LongWaitSubStore(Protocol):
    """Writer + reader for the ``long_wait_kept`` table (migration 072)."""

    def keep(self, followed_id: int, account_id: str, last_aired: date, *, at: int) -> None:
        """Keep a show for an account, over whatever it answered before."""
        ...

    def kept_by(self, account_id: str) -> dict[int, tuple[date, int]]:
        """Read, by follow, the air date an account kept it on and when."""
        ...

    def keepers(self, followed_id: int) -> dict[str, tuple[date, int]]:
        """Read, by account, the air date it kept a follow on and when."""
        ...


@runtime_checkable
class RequesterSubStore(Protocol):
    """Writer + reader for the ``acquisition_requester`` table (migration 027)."""

    def list_for(self, followed_id: int) -> list[FollowRequester]:
        """Return the requesters of one follow, the oldest ask first; a follow none of them follows is all of theirs."""
        ...

    def align_vias(self) -> int:
        """Write what ``list_for`` reads of a follow whose requesters all say « request »; how many were rewritten."""
        ...

    def upsert(self, requester: FollowRequester) -> None:
        """Insert a requester, or replace the row of its (follow, account) whole."""
        ...

    def delete(self, followed_id: int, account_id: str) -> bool:
        """Remove one account's ask for a follow; ``True`` when a row was removed."""
        ...

    def save_follow(
        self,
        followed_id: int,
        requesters: Sequence[FollowRequester],
        *,
        removed_at: int | None,
        min_resolution: int | None,
        active: bool,
        scope: FollowScope | None = None,
        left_ask: FollowRequester | None = None,
        or_general: bool = False,
    ) -> bool:
        """Write a follow's requesters, projection and scope in one transaction; return the prior ``active``."""
        ...

    def left_ask(self, followed_id: int) -> FollowRequester | None:
        """Return the ask the last requester of a removed follow left with, ``None`` when none is kept."""
        ...

    def follows_of(self, account_ids: Iterable[str], *, unpaused: bool = False) -> list[int]:
        """Return the follows any of the accounts asked for, ascending; *unpaused* drops the asks they paused."""
        ...


@runtime_checkable
class CandidateSubStore(Protocol):
    """Writer + reader for the ``wanted_candidate`` table (migration 027)."""

    def replace(self, wanted_id: int, rows: Sequence[WantedCandidate]) -> None:
        """Replace the whole candidate set of one wanted row, in one transaction."""
        ...

    def list_for(self, wanted_id: int) -> list[WantedCandidate]:
        """Return the candidate set of one wanted row, the best rank first."""
        ...

    def record_taken(
        self, wanted_id: int, info_hash: str, *, freeleech: bool | None, download_factor: float | None, read_at: int
    ) -> bool:
        """Keep what the grab's own search read of the release it took, dated of that reading."""
        ...


@runtime_checkable
class GrabCostSubStore(Protocol):
    """Writer + reader for the ``grab_cost`` table (migration 054)."""

    def record(self, grab: GrabCost) -> None:
        """Keep what a grab cost; a grab recorded twice keeps its first figures."""
        ...

    def by_hashes(self, info_hashes: Iterable[str]) -> dict[str, GrabCost]:
        """Read the last grab of each torrent asked, by lower-case hash; a hash no recorded grab took is absent."""
        ...

    def taken_since(self, start: int) -> list[GrabCost]:
        """Read the grabs taken from an instant on, oldest first."""
        ...

    def recorded_since(self) -> int | None:
        """Say when this store started to record what its grabs cost, ``None`` when nothing dates it."""
        ...


@runtime_checkable
class TorrentUploadSubStore(Protocol):
    """Writer + reader for the ``torrent_upload`` and ``torrent_upload_day`` tables (migration 054)."""

    def sample(self, readings: Sequence[UploadReading], now: int) -> None:
        """Add one pass's readings, one figure per torrent and Paris day, and drop what is past its age."""
        ...

    def all(self) -> list[tuple[TorrentUpload, list[UploadPoint]]]:
        """Read every torrent kept, with its daily figures, oldest first."""
        ...


@runtime_checkable
class ViewedSubStore(Protocol):
    """Writer + reader for the cards the titles watched bring (migration 071)."""

    def asked_at(self) -> dict[str, int]:
        """Return when each watched title was last asked."""
        ...

    def waiting(self) -> dict[str, int]:
        """Return the titles a refused source alone left unanswered, and when each was last tried."""
        ...

    def wait(self, seed_keys: Collection[str], now: int) -> None:
        """Note titles a refused source alone left unanswered."""
        ...

    def replace(self, seed_key: str, rows: Sequence[SuggestionRow], now: int) -> None:
        """Write what one watched title brings, over what it brought before."""
        ...

    def forget(self, seed_keys: Collection[str]) -> None:
        """Drop titles with what they brought."""
        ...

    def rows(self) -> list[SuggestionRow]:
        """Return every card, in the order written."""
        ...

    def undetailed(self) -> list[SuggestionRow]:
        """Return one card per title TMDB has not answered for."""
        ...

    def set_details(
        self, row_id: int, *, title: str, poster: str | None, external_ids: Mapping[str, str], details_at: int
    ) -> None:
        """Write what TMDB answered for one title."""
        ...


class SuggestionSubStore(Protocol):
    """Writer + reader for the ``suggestion`` deck (migration 028; ``details_at``, 045)."""

    def replace_deck(self, rows: Sequence[SuggestionRow], *, asked_seeds: Mapping[str, int] | None = None) -> None:
        """Replace the whole deck with *rows* and record *asked_seeds*' times, in one transaction."""
        ...

    def append(self, rows: Sequence[SuggestionRow]) -> None:
        """Add *rows* after those the deck holds, in one transaction."""
        ...

    def seen(self, account_id: str) -> dict[tuple[str, str, str], int]:
        """Return the round each title was shown to an account in, by ``(provider, provider_id, kind)``."""
        ...

    def mark_seen(self, account_id: str, keys: Sequence[tuple[str, str, str]]) -> None:
        """Mark titles shown to an account, in a round after every earlier one."""
        ...

    def forget_seen(self, account_id: str, keys: Sequence[tuple[str, str, str]]) -> None:
        """Forget that titles were shown to an account."""
        ...

    def remember_seeds(self, asked_seeds: Mapping[str, int]) -> None:
        """Record when seeds were answered for (``seed_key`` → unix time), the deck left as it is (row 924)."""
        ...

    def withdraw(self, seeds: Collection[str], gone: Collection[int], moved: Sequence[SuggestionRow]) -> None:
        """Forget *seeds*, remove the cards *gone*, write *moved* under their new seeds, in one transaction."""
        ...

    def seeds_asked_at(self) -> dict[str, int]:
        """Return when each seed was last asked (``seed_key`` → unix time); a seed never asked is absent."""
        ...

    def after(self, cursor: int | None, limit: int) -> list[SuggestionRow]:
        """Return at most *limit* rows with a key above *cursor* (``None`` = the head), in deck order."""
        ...

    def refreshed_at(self) -> int | None:
        """Return when the deck was last refreshed, ``None`` when it is empty."""
        ...

    def record_outcomes(self, rows: Sequence[SourceOutcomeRow]) -> None:
        """Write how the refresh's ask of each source ended (migration 044); a source not named keeps its row."""
        ...

    def outcomes(self) -> dict[str, SourceOutcomeRow]:
        """Return how the last refresh that asked each source ended; a source never asked is absent."""
        ...

    def card(self, provider: str, provider_id: str, kind: str) -> SuggestionRow | None:
        """The deck's row bearing this title's identity, ``None`` when it has none."""
        ...

    def undetailed(self) -> list[SuggestionRow]:
        """Return the rows TMDB has not answered for yet (``details_at`` NULL, migration 045), in deck order."""
        ...

    def set_details(
        self, row_id: int, *, title: str, poster: str | None, external_ids: Mapping[str, str], details_at: int
    ) -> None:
        """Write one card's title, poster and ids as TMDB answered them, and when."""
        ...

    def source(self) -> str | None:
        """Return the provider that fed the deck, ``None`` when it is empty."""
        ...


@runtime_checkable
class SynopsisSubStore(Protocol):
    """Writer + reader for the ``library_synopsis`` table (migration 055)."""

    def settled(self, language: str, *, empty_since: int) -> set[tuple[str, str, str]]:
        """Return the media, ``(kind, provider, id)``, with a text or none found since *empty_since*."""
        ...

    def record(
        self, kind: FollowKind, provider: str, provider_id: str, language: str, overview: str | None, read_at: int
    ) -> None:
        """Write what was answered for one medium; ``None`` when no provider holds a text in that language."""
        ...


@runtime_checkable
class TrackerObservationSubStore(Protocol):
    """Writer + reader for the tracker observation table (migration 029): an account's figures per reading."""

    def append(self, observation: TrackerObservation) -> None:
        """Record one reading; the same tracker at the same instant replaces the earlier one."""
        ...

    def latest(self, tracker: str) -> TrackerObservation | None:
        """Return the tracker's newest reading, ``None`` when it was never read."""
        ...

    def newest_before(self, tracker: str, observed_at: int) -> TrackerObservation | None:
        """Return the tracker's newest reading made at or before *observed_at*, ``None`` when there is none."""
        ...

    def readings_from(self, tracker: str, observed_at: int) -> list[TrackerObservation]:
        """Return the tracker's readings made at or after *observed_at*, oldest first."""
        ...

    def trackers(self) -> list[str]:
        """Return the names of the trackers that hold a reading, sorted."""
        ...

    def prune_before(self, observed_at: int) -> int:
        """Delete every tracker's readings made strictly before *observed_at*; return the row count."""
        ...

    def days(self, tracker: str, since: str) -> list[TrackerDay]:
        """Return the tracker's kept days from *since* (``YYYY-MM-DD``) on, oldest first."""
        ...

    def last_day(self, tracker: str) -> TrackerDay | None:
        """Return the tracker's newest kept day, ``None`` when none was kept."""
        ...

    def keep_days(self, days: Iterable[TrackerDay]) -> None:
        """Write the days, each replacing the row of its tracker and day."""
        ...


@runtime_checkable
class TrackerHealthSubStore(Protocol):
    """Writer + reader for the tracker health table (migration 029): the outcome of the calls into a tracker."""

    def get(self, tracker: str) -> TrackerHealthRow | None:
        """Return what was recorded of the tracker's health, ``None`` when nothing was."""
        ...

    def record_ok(self, tracker: str, at: int) -> None:
        """Record a call the tracker answered: reachable, the run of refusals ends."""
        ...

    def record_failure(self, tracker: str, at: int, kind: str, *, answered: bool) -> None:
        """Record a failed call: unreachable when unanswered, one more refusal when *kind* is ``"auth"``."""
        ...

    def record_stats_refusal(self, tracker: str, at: int, kind: str | None) -> None:
        """Record what the last account read came to: the kind it failed with, ``None`` when it gave figures."""
        ...

    def disable(self, tracker: str, reason: TrackerDisabledReason, message: str, at: int) -> bool:
        """Switch the tracker off for a failure; ``True`` when this call did it, ``False`` when already off."""
        ...

    def lift(self, tracker: str, at: int) -> bool:
        """Lift the switch-off; ``True`` when the tracker was disabled, ``False`` when there was nothing to lift."""
        ...

    def mark_alerted(self, tracker: str, at: int) -> None:
        """Date the ratio alert."""
        ...

    def clear_alerted(self, tracker: str, at: int) -> None:
        """Forget the ratio alert (the ratio recovered)."""
        ...


class RatioSubStore(Protocol):
    """Writer + reader for RWK's ``ratio_pass`` and ``ratio_take`` tables (migration 066)."""

    def save_pass(self, run_uid: str, started_at: int, body: str) -> None:
        """Write a pass, over its earlier state.

        Args:
            run_uid: The request it ran under.
            started_at: When it started, Unix epoch seconds.
            body: The pass, JSON.
        """
        ...

    def last_pass(self) -> str | None:
        """Read the latest pass.

        Returns:
            Its JSON body, ``None`` when none is kept.
        """
        ...

    def record_take(self, info_hash: str, tracker: str, taken_at: int) -> None:
        """Keep one take.

        Args:
            info_hash: The torrent's info-hash.
            tracker: Its tracker.
            taken_at: When, Unix epoch seconds.
        """
        ...

    def forget_take(self, info_hash: str) -> None:
        """Drop the take of a torrent the client refused.

        Args:
            info_hash: Its info-hash.
        """
        ...

    def taken_since(self, tracker: str, since: int) -> int:
        """Count the takes of a tracker since a moment.

        Args:
            tracker: The tracker.
            since: Unix epoch seconds.

        Returns:
            The count.
        """
        ...


@runtime_checkable
class AcquireStore(Protocol):
    """Full store contract for the acquisition lobe (RP3).

    Sub-stores are accessed via attribute namespaces.  Writes are serialized
    cross-process by SQLite itself (WAL + ``BEGIN IMMEDIATE`` + ``busy_timeout``);
    reads are lock-free.  The concrete store opens lazily on first access.

    The five sub-store namespaces are **read-only accessors** (the concrete
    store exposes them as ensure-open properties): callers read ``store.follow``
    but never assign it.
    """

    @property
    def compared(self) -> bool:
        """Whether a sweep read the torrent client against this very file."""
        ...

    @property
    def was_compared(self) -> bool:
        """Whether a sweep ever read the client against this store, or the one it is a copy of."""
        ...

    def mark_compared(self) -> None:
        """Record that the torrent client was read against this file."""
        ...

    @property
    def comparison_held(self) -> ComparisonHeld | None:
        """Why every deletion is refused until a sweep settles it; ``None`` when they are not."""
        ...

    def hold_comparison(self, held: ComparisonHeld) -> None:
        """Keep why a sweep could not compare the client with this file."""
        ...

    @property
    def follow(self) -> FollowSubStore:
        """``followed_series`` sub-store (opens the store on first access)."""
        ...

    @property
    def wanted(self) -> WantedSubStore:
        """``wanted`` sub-store (opens the store on first access)."""
        ...

    @property
    def seed(self) -> SeedSubStore:
        """``seed_obligation`` sub-store / deletion authority (opens on access)."""
        ...

    @property
    def cross_seed(self) -> CrossSeedSubStore:
        """``cross_seed_history`` + ``cross_seed_quota`` sub-store (opens on access)."""
        ...

    @property
    def cross_seed_pairs(self) -> CrossSeedPairSubStore:
        """Cross-seed pair and exclusion sub-store (opens on access)."""
        ...

    @property
    def publications(self) -> PublicationSubStore:
        """Cross-seed publication sub-store (opens on access)."""
        ...

    @property
    def watch(self) -> WatchSubStore:
        """``watch_state`` KV sub-store (opens on access)."""
        ...

    @property
    def stall_watch(self) -> StallWatchSubStore:
        """``stall_watch`` sub-store: the reswitch's stall marks (opens on access)."""
        ...

    @property
    def download_readings(self) -> DownloadReadingsSubStore:
        """``download_reading`` sub-store: what the watcher last read of the downloads (opens on access)."""
        ...

    @property
    def catalogue(self) -> CatalogueStore:
        """The one aired catalogue (opens on access)."""
        ...

    @property
    def provenance(self) -> ProvenanceSubStore:
        """``staging_provenance`` advisory registry sub-store (opens on access)."""
        ...

    @property
    def download_marks(self) -> DownloadMarksSubStore:
        """``download_marks`` advisory sub-store (opens on access)."""
        ...

    @property
    def requesters(self) -> RequesterSubStore:
        """``acquisition_requester`` sub-store (opens on access)."""
        ...

    @property
    def set_aside(self) -> SetAsideSubStore:
        """``episode_set_aside`` sub-store (opens on access)."""
        ...

    @property
    def long_waits(self) -> LongWaitSubStore:
        """``long_wait_kept`` sub-store (opens on access)."""
        ...

    @property
    def candidates(self) -> CandidateSubStore:
        """``wanted_candidate`` sub-store (opens on access)."""
        ...

    @property
    def grab_costs(self) -> GrabCostSubStore:
        """``grab_cost`` sub-store (opens on access)."""
        ...

    @property
    def torrent_uploads(self) -> TorrentUploadSubStore:
        """``torrent_upload`` sub-store (opens on access)."""
        ...

    @property
    def ratio(self) -> RatioSubStore:
        """``ratio_pass``/``ratio_take`` sub-store (opens on access)."""
        ...

    @property
    def synopses(self) -> SynopsisSubStore:
        """The library's synopses in the metadata language."""
        ...

    @property
    def explore(self) -> _ExploreSubStore:
        """``explore_kept`` sub-store: the exploration pages' last lists (opens on access)."""
        ...

    @property
    def viewed(self) -> ViewedSubStore:
        """The cards the titles watched bring."""
        ...

    @property
    def suggestions(self) -> SuggestionSubStore:
        """``suggestion`` deck sub-store (opens on access)."""
        ...

    @property
    def tracker_observations(self) -> TrackerObservationSubStore:
        """Tracker observation sub-store: an account's figures per reading (opens on access)."""
        ...

    @property
    def tracker_health(self) -> TrackerHealthSubStore:
        """Tracker health sub-store: the outcome of the calls into a tracker (opens on access)."""
        ...

    def transaction(self) -> AbstractContextManager[None]:
        """One unit of work: every write of the block in one ``BEGIN IMMEDIATE``, committed together."""
        ...

    def close(self) -> None:
        """Release all resources held by the store (fail-soft — never raises)."""
        ...


@runtime_checkable
class ProvenanceSubStore(Protocol):
    """Advisory writer + reader for the ``staging_provenance`` registry (F0).

    All writes are best-effort (never raise); reads are fail-soft (``None`` on
    error). ``upsert_grab`` opens a follow's journey; ``set_ingest`` records a torrent added by hand, which the
    reads of a journey leave out; the other setters are UPDATE-only no-ops when untracked.
    """

    def upsert_grab(
        self,
        info_hash: str,
        *,
        followed_id: int | None,
        media_ref: MediaRef | None,
        kind: str | None,
        grabbed_at: int,
        run_uid: str | None = None,
        season: int | None = None,
        episode: int | None = None,
        release_name: str | None = None,
    ) -> None:
        """Create/refresh the row for a follow-driven grab (the identity seed)."""
        ...

    def carry(self, row: ProvenanceRow) -> CarriedAnswer:
        """Write a journey with its own dates, never over one; it raises, unlike the other writes."""
        ...

    def set_ingest(self, info_hash: str, *, ingest_path: str, ingested_at: int, run_uid: str | None = None) -> None:
        """Record the staging folder at ingest, a torrent added by hand included."""
        ...

    def hashes_under(self, folder: str) -> list[str]:
        """Resolve a staging folder → the info-hashes of the OPEN rows it holds."""
        ...

    def release_filed_at(self, path: Path) -> str | None:
        """The name of the release last filed at *path* or below it; ``None`` when no grab named it."""
        ...

    def kinds_under(self, folder: str) -> frozenset[str]:
        """Return the grab kinds of the OPEN rows at or under *folder* (fail-soft: empty)."""
        ...

    def refs_under(self, folder: str) -> frozenset[MediaRef]:
        """Return the works the OPEN rows at or under *folder* are known to be (fail-soft: empty)."""
        ...

    def move_path(self, old_path: str, new_path: str) -> None:
        """Re-point the tracked SUBTREE at old_path onto new_path (a directory move)."""
        ...

    def record_part(self, old_path: str, new_path: str) -> None:
        """Record that the staged folder *new_path* took a part of *old_path*, which still holds the rest."""
        ...

    def loose_folders(self, info_hash: str) -> set[str]:
        """Return the library folders held for a torrent without it being known to be in them."""
        ...

    def file_loosely(self, info_hashes: list[str], dispatch_path: str) -> None:
        """Record that the filing at *dispatch_path* may hold files of these torrents, without it being known."""
        ...

    def knows(self, info_hash: str) -> bool:
        """Whether a torrent's journey is recorded, that of one added by hand included."""
        ...

    def ingest_path_of(self, info_hash: str) -> str | None:
        """Where the ingest put a torrent, one added by hand included; ``None`` when unknown."""
        ...

    def close_path(self, path: str) -> None:
        """Take the open rows of a removed folder out of every folder, their journeys kept."""
        ...

    def close_release(self, info_hash: str) -> None:
        """Take one release out of the folder it shares with others, its journey kept."""
        ...

    def move_release(self, info_hash: str, new_path: str) -> None:
        """Point one release at the folder its files went to, the others of the folder it shared left alone."""
        ...

    def set_scrape_run(self, staging_path: str, *, run_uid: str | None, scraped_at: int) -> None:
        """Stamp the scrape stage + run on everything *staging_path* holds, and re-point it (F3)."""
        ...

    def set_scraped_ref(self, staging_path: str, ref: MediaRef) -> None:
        """Record the medium a person said the open rows of *staging_path* hold, beside the one grabbed for."""
        ...

    def record_dispatch_by_path(
        self,
        staging_path: str,
        *,
        dispatch_path: str,
        dispatched_at: int,
        run_uid: str | None = None,
        hashes: list[str] | None = None,
    ) -> None:
        """Record the dispatch of every open row the folder at *staging_path* holds, or of *hashes* alone."""
        ...

    def set_resolution(
        self,
        staging_path: str,
        *,
        state: str,
        resolved_at: int,
        decision_id: int | None = None,
        trigger: str | None = None,
    ) -> None:
        """Project a decision verdict onto *staging_path* (path-keyed, advisory, F2)."""
        ...

    def by_hash(self, info_hash: str) -> ProvenanceRow | None:
        """Return the row for *info_hash*, or ``None`` (fail-soft)."""
        ...

    def by_path(self, path: str) -> ProvenanceRow | None:
        """Return the row whose ``current_path`` equals *path*, or ``None``."""
        ...

    def path_ref_index(self) -> dict[str, MediaRef]:
        """Snapshot ``{current_path: media_ref}`` for tracked, identified rows (#30)."""
        ...

    def list_stuck(self, older_than: int, exists_fn: Callable[[str], bool], limit: int = 500) -> list[ProvenanceRow]:
        """Return in-flight items stuck past *older_than* whose folder still exists (F4; fail-soft)."""
        ...

    def prune_stale(self, exists_fn: Callable[[str], bool], *, carried: frozenset[str] = frozenset()) -> int:
        """Delete rows whose ``current_path`` no longer exists, save those still owed or *carried* by a journey."""
        ...

    def prune_gone(self, held: frozenset[str], exists_fn: Callable[[str], bool], *, carried: frozenset[str]) -> int:
        """Delete the in-flight rows of torrents the client no longer holds, that nothing else carries."""
        ...


@runtime_checkable
class DownloadMarksSubStore(Protocol):
    """Reader + writer for the ``download_marks`` advisory table (O4/D7).

    One row per grabbed torrent info-hash, recording which download-progress
    transitions the reconcile sweep has already emitted (started / 25-50-75
    thresholds / completed) for exactly-once event semantics. Marks are
    persisted BEFORE the emit (emit-after-persist) and pruned when the hash no
    longer belongs to any OPEN wanted row.
    """

    def get(self, info_hash: str) -> DownloadMark | None:
        """Return the mark for *info_hash* (stored lowercase), or ``None``."""
        ...

    def upsert(
        self,
        info_hash: str,
        *,
        started: bool | None = None,
        threshold: int | None = None,
        completed: bool | None = None,
    ) -> None:
        """Insert or partially update a mark (only non-None keywords written)."""
        ...

    def try_mark_started(self, info_hash: str) -> bool:
        """Claim the Started emission; ``True`` iff THIS call won the transition."""
        ...

    def try_mark_completed(self, info_hash: str) -> bool:
        """Claim the Completed emission; ``True`` iff THIS call won the transition."""
        ...

    def try_advance_threshold(self, info_hash: str, threshold: int) -> bool:
        """Advance ``last_threshold`` forward-only; ``True`` iff THIS call advanced it."""
        ...

    def try_mark_gone(self, info_hash: str) -> bool:
        """Claim the ``TorrentRemoved`` emission; ``True`` iff THIS call won the transition."""
        ...

    def prune_stale(self, active_hashes: Iterable[str]) -> int:
        """Delete marks whose hash is not in *active_hashes*; return the count."""
        ...


__all__ = [
    "AcquireStore",
    "CandidateSubStore",
    "CrossSeedPairSubStore",
    "CrossSeedSubStore",
    "DownloadMarksSubStore",
    "FollowSubStore",
    "PublicationSubStore",
    "SeedSubStore",
    "SetAsideSubStore",
    "LongWaitSubStore",
    "DownloadReadingsSubStore",
    "StallWatchSubStore",
    "SuggestionSubStore",
    "SynopsisSubStore",
    "TrackerHealthSubStore",
    "GrabCostSubStore",
    "TorrentUploadSubStore",
    "TrackerObservationSubStore",
    "WantedSubStore",
    "WatchSubStore",
]
