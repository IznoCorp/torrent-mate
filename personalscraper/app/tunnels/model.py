"""The tunnel and what it is made of (K4b, DESIGN § 2.2, § 2.5, § 2.6, § 2.8).

A tunnel is one RELEASE — a torrent, or a folder dropped in the staging by hand — carried from its
completion to its Plex match. Its id is opaque: the wire key of its journey and its closure (ruling
O-1 A). The closed sets here are the ones ``014_tunnels.sql`` CHECKs. Times are epoch seconds.

The rules live on :class:`Tunnel` (``advance``, ``leave_unfinished``, ``pass_rung``, ``block``, ``unresume``,
``rewind_to_identity``, ``pass_identity``, ``recheck_plex``, ``wait``, ``resume``, ``filing_complete``,
``pass_filed_dispatch``, ``close``, ``done``, ``folder_left``, ``folder_taken``, ``folder_returned``); a
move its state does not allow raises :class:`IllegalMove`, a programming error.
:class:`FilingPrecedence` says whether a release files over the one in place: the last chosen wins
(BK4). Bound to one incoming release
(:meth:`FilingPrecedence.for_release`), it is the port the dispatch is handed
(``dispatch._types.FilingPrecedencePort``).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Final, NewType, Protocol

from personalscraper.reports.reasons import StepReason

__all__ = [
    "AudioVerdict",
    "BlockDetails",
    "BlockReason",
    "ClosureReason",
    "EpisodeOwner",
    "FiledRelease",
    "FiledReleases",
    "FilingPrecedence",
    "FilingUnit",
    "IllegalMove",
    "LibraryCorrection",
    "LiftedBlock",
    "MediumFiled",
    "Reclassification",
    "ReleasePrecedence",
    "UnjudgedRelease",
    "ReplacedRelease",
    "TracksRead",
    "Resumes",
    "Rung",
    "RungEntry",
    "RungState",
    "Tunnel",
    "TunnelId",
    "TunnelKind",
    "TunnelState",
]

#: A tunnel's opaque id, the wire key of its journey and closure (O-1 A).
TunnelId = NewType("TunnelId", str)

#: What a block names beside its reason (BK1): the tracker and its threshold, the provider, a size.
type BlockDetails = dict[str, str | int | float | None]


class Rung(StrEnum):
    """The engine's steps a tunnel climbs, in the order it runs them."""

    INGEST = "ingest"
    SORT = "sort"
    CLEAN = "clean"
    SCRAPE = "scrape"
    CLEANUP = "cleanup"
    ENFORCE = "enforce"
    VERIFY = "verify"
    TRAILERS = "trailers"
    DISPATCH = "dispatch"
    PLEX = "plex"


class TunnelState(StrEnum):
    """Where a tunnel stands: waiting its turn, running, blocked, or ended one way or the other."""

    QUEUED = "queued"
    RUNNING = "running"
    BLOCKED = "blocked"
    CLOSED = "closed"
    DONE = "done"


#: The states of a journey still on its way: it holds its place, its folder and what it brings.
OPEN_STATES: Final = frozenset({TunnelState.QUEUED, TunnelState.RUNNING, TunnelState.BLOCKED})
#: Those of the open ones that nothing holds back.
MOVING_STATES: Final = frozenset({TunnelState.QUEUED, TunnelState.RUNNING})
#: The states a journey never leaves by itself: its medium filed, or its release gone.
ENDED_STATES: Final = frozenset({TunnelState.DONE, TunnelState.CLOSED})


class TunnelKind(StrEnum):
    """What a release carries, as the wanted row names it."""

    MOVIE = "movie"
    EPISODE = "episode"
    SEASON = "season"


class Resumes(StrEnum):
    """How a block ends: on its own once its cause lifts, or by a person's hand."""

    AUTO = "auto"
    HAND = "hand"


class BlockReason(StrEnum):
    """Why a tunnel is blocked (DESIGN § 2.5), the contract's ``JourneyStage.reason``.

    The first eight are external causes a probe can see lift; the last three wait on a judgement.
    """

    RATIO_BELOW_THRESHOLD = "ratio_below_threshold"
    INSUFFICIENT_SPACE = "insufficient_space"
    CONTENT_MISSING = "content_missing"
    LIBRARY_FULL = "library_full"
    TRACKER_UNREACHABLE = "tracker_unreachable"
    PROVIDER_UNREACHABLE = "provider_unreachable"
    PLEX_UNREACHABLE = "plex_unreachable"
    CLIENT_UNREACHABLE = "client_unreachable"
    IDENTITY_PENDING = "identity_pending"
    PLEX_MATCH = "plex_match"
    STEP_ERROR = "step_error"

    @property
    def resumes(self) -> Resumes:
        """How a block of this reason ends: an external cause on its own, a judgement by hand.

        Returns:
            ``auto`` for an external cause, ``hand`` for a judgement.
        """
        return Resumes.HAND if self in _JUDGEMENTS else Resumes.AUTO


#: The reasons that wait on a person's judgement (DESIGN § 2.5); every other one is external.
_JUDGEMENTS = frozenset({BlockReason.IDENTITY_PENDING, BlockReason.PLEX_MATCH, BlockReason.STEP_ERROR})


class ClosureReason(StrEnum):
    """Why a tunnel closed without filing (DESIGN § 2.6, § 2.8).

    ``kept_for_seeding`` and ``not_own`` are the triage's (``triage_skip_reason``): the torrent is kept for
    seeding only (``seed_only``, ``seed_pure``), or it is no longer this instance's (``not_own``). Its ingest
    skips it for good, so the tunnel closes instead of blocking on a step error nothing lifts.
    """

    TORRENT_REMOVED = "torrent_removed"
    FILES_ABSENT = "files_absent"
    SUPERSEDED = "superseded"
    KEPT_FOR_SEEDING = "kept_for_seeding"
    NOT_OWN = "not_own"


class RungState(StrEnum):
    """How a tunnel's stay on one rung went."""

    RUNNING = "running"
    DONE = "done"
    BLOCKED = "blocked"


@dataclass(frozen=True, slots=True)
class RungEntry:
    """One stay of a tunnel on one rung: the journey's times (SR4).

    Attributes:
        rung: The rung.
        state: How the stay went, or ``running`` while it lasts.
        entered_at: When the tunnel entered it.
        left_at: When it left it; ``None`` while it is there.
    """

    rung: Rung
    state: RungState
    entered_at: int
    left_at: int | None = None


@dataclass(frozen=True, slots=True)
class LiftedBlock:
    """A block the tunnel was resumed from (BK2's trace).

    Attributes:
        rung: The rung it was blocked on.
        reason: Why.
        details: What the block named beside its reason.
        blocked_at: When it was blocked.
        resumed_at: When it was resumed.
    """

    rung: Rung
    reason: BlockReason
    details: BlockDetails
    blocked_at: int
    resumed_at: int


class AudioVerdict(StrEnum):
    """Whether a release's files hold the audio their request accepts, read from the files themselves."""

    PRESENT = "present"
    ABSENT = "absent"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class TracksRead:
    """What the files of a release really hold, as they were read before the filing.

    Attributes:
        audio: The verdict on the audio asked; the worst of its videos'.
        accepted: The audio its request accepts (``VF``, ``VOSTFR``, ``VO``).
        found: The languages the videos of that verdict name.
        episodes: Those videos' episodes; empty for a film, and where the audio is present.
        announced_resolution: The resolution the release's name says, when the real one is lower; ``None`` else.
        real_resolution: That real one.
    """

    audio: AudioVerdict
    accepted: tuple[str, ...] = ()
    found: tuple[str, ...] = ()
    episodes: tuple[str, ...] = ()
    announced_resolution: str | None = None
    real_resolution: str | None = None

    @property
    def worth_saying(self) -> bool:
        """Whether the files differ from what was asked or announced, or do not say.

        Returns:
            Whether they do.
        """
        return self.audio is not AudioVerdict.PRESENT or self.real_resolution is not None


class IllegalMove(Exception):
    """A tunnel was asked a move its state does not allow: a programming error."""


class MediumFiled(IllegalMove):
    """A move that needs the staged medium was asked of a tunnel whose dispatch filed it (row 119).

    A rescrape climbs from the scrape, and the medium left the staging: the tunnel keeps its block
    (a Plex check's ``plex_match`` or ``plex_unreachable``), and its correction is a new tunnel on
    the library folder (O-11). An ``IllegalMove`` that is not a lock, which a route layer answers
    by its own type, never as the lock of a running tunnel.
    """


@dataclass(frozen=True, slots=True)
class LibraryCorrection:
    """A tunnel opened on a library folder to correct its medium there, as a list reads it.

    Attributes:
        folder: The library folder, by the name it has now.
        media_key: The key it carries: the medium chosen once its scrape passed, the former one before.
        unfinished: Whether its scrape has not passed: only the folder's own sheet then says what it holds.
        opened_at: When it was opened.
        release_name: The release that filed the medium, as its journey names it.
        chosen_at: That release's choice date.
    """

    folder: str
    media_key: str | None
    unfinished: bool
    opened_at: int
    release_name: str | None
    chosen_at: int | None


@dataclass(slots=True)
class Tunnel:
    """One release's way from its completion to its Plex match (DESIGN § 2.2).

    Attributes:
        id: The opaque id.
        created_at: When the tunnel was opened.
        updated_at: When it last moved.
        info_hash: Its torrent's hash; ``None`` for a folder dropped in the staging by hand.
        wanted_id: The acquisition's wanted row; ``None`` for a direct add.
        followed_id: The follow it belongs to, if any.
        media_key: K3's ``AcquisitionKey`` wire form; ``None`` until identified.
        kind: What the release carries; ``None`` until known.
        season: The season it carries, if any.
        episode: The episode it carries, if any.
        carried: Every ``(season, episode)`` its release carries, read from the names of its files when it
            was sorted; empty until then (and for a medium whose files name none).
        release_name: The release's name.
        chosen_at: The release's choice date (DESIGN § 2.8).
        staging_path: Its folder in the staging.
        filed_path: The media folder the dispatch filed it into, which its Plex check reads; set once
            the filing is complete, its dispatch then never run again.
        rung: The rung it is on; ``None`` before the first.
        state: Where it stands.
        block_reason: Why it is blocked, while it is.
        resumes: How that block ends.
        blocked_since: When it was blocked.
        block_details: What the block names beside its reason.
        failed_step: The step whose error blocked it (``step_error``).
        closure_reason: Why it closed.
        closed_at: When it closed.
        closure_winner: The release line in place when it closed ``superseded``.
        folder_left_at: When its folder was seen gone from the staging, once closed.
        folder_taken_by: The medium a reclassification took its held folder away with, once closed;
            ``None`` while the folder is at its name.
        folder_mark: What proves its staged folder on the disk while a step renames it
            (:mod:`~personalscraper.app.tunnels.folder_mark`); left behind by a step cut short.
        tracks_read: What its files really hold, read at its verification; ``None`` before.
        brought_files: What the disk knows its own videos by, read as it was sorted
            (:mod:`~personalscraper.app.tunnels.video_owners`); empty for one sorted before that was kept.
        lacks: What its last scrape could not put in place (an image, an episode's sheet), or put for want of better:
            it is no failure, the medium is filed all the same.
        plex_first_match: The match Plex itself gave its item, ``"<rating key> <guid>"``: another after it, that
            nothing here sent, is a person's. ``None`` until Plex shows one.
        rungs: Every stay on a rung, oldest first.
        blocks: Every block it was resumed from, oldest first.
    """

    id: TunnelId
    created_at: int
    updated_at: int
    info_hash: str | None = None
    wanted_id: int | None = None
    followed_id: int | None = None
    media_key: str | None = None
    kind: TunnelKind | None = None
    season: int | None = None
    episode: int | None = None
    carried: tuple[tuple[int, int], ...] = ()
    release_name: str | None = None
    chosen_at: int | None = None
    staging_path: str | None = None
    filed_path: str | None = None
    rung: Rung | None = None
    state: TunnelState = TunnelState.QUEUED
    block_reason: BlockReason | None = None
    resumes: Resumes | None = None
    blocked_since: int | None = None
    block_details: BlockDetails = field(default_factory=dict)
    failed_step: Rung | None = None
    closure_reason: ClosureReason | None = None
    closed_at: int | None = None
    closure_winner: str | None = None
    folder_left_at: int | None = None
    folder_taken_by: str | None = None
    folder_mark: str | None = None
    tracks_read: TracksRead | None = None
    brought_files: tuple[str, ...] = ()
    lacks: tuple[StepReason, ...] = ()
    plex_first_match: str | None = None
    rungs: list[RungEntry] = field(default_factory=list)
    blocks: list[LiftedBlock] = field(default_factory=list)

    @property
    def waiting(self) -> bool:
        """Whether it waits inside a rung: queued with its stay still open (the Plex check's wait).

        Returns:
            Whether it does.
        """
        return self.state is TunnelState.QUEUED and bool(self.rungs) and self.rungs[-1].left_at is None

    @property
    def without_trailer(self) -> bool:
        """Whether its trailers rung ended without the trailer: its last stay there was left, never done.

        Returns:
            Whether it did.
        """
        last = next((stay for stay in reversed(self.rungs) if stay.rung is Rung.TRAILERS), None)
        return last is not None and last.left_at is not None and last.state is RungState.RUNNING

    @property
    def filed(self) -> bool:
        """Whether its dispatch filed the medium, which left the staging: it is never filed again.

        Returns:
            Whether it did.
        """
        return self.filed_path is not None or self.rung is Rung.PLEX

    @property
    def corrects_filed(self) -> bool:
        """Whether it is scraping a filed medium's library folder again (« Corriger », ruling O-11 A).

        Returns:
            Whether it is: filed, on its way and at its scrape, where no other filed tunnel stands.
        """
        return self.state in OPEN_STATES and self.filed_path is not None and self.rung is Rung.SCRAPE

    @property
    def corrected_in_place(self) -> bool:
        """Whether it was opened on a filed medium's library folder, to correct it there.

        Returns:
            Whether it was, wherever it stands now.
        """
        return self.filed_path is not None and self.filed_path == self.staging_path

    @property
    def carries_staged_folder(self) -> bool:
        """Whether it carries the folder at ``staging_path``: on its way, its medium not filed yet.

        A filed tunnel keeps the path its medium left, which a new release may take.

        Returns:
            Whether it does.
        """
        return self.state in OPEN_STATES and not self.filed

    @property
    def set_aside(self) -> bool:
        """Whether a person left its folder as it is, unidentified (« Laisser tel quel »).

        Its decision was dismissed with no identity to keep: it ended standing on its scrape, nothing
        filed, and its folder stays in the staging until the person takes it up again.

        Returns:
            Whether it was.
        """
        return (
            self.state is TunnelState.DONE
            and self.filed_path is None
            and self.rung is Rung.SCRAPE
            and self.block_reason is BlockReason.IDENTITY_PENDING
        )

    @property
    def holds_set_aside(self) -> bool:
        """Whether it still holds the folder a person left as it is: neither gone nor moved away since.

        Returns:
            Whether it does.
        """
        return self.set_aside and self.folder_left_at is None and self.folder_taken_by is None

    @property
    def lifted_match(self) -> LiftedBlock | None:
        """The Plex match it was last lifted from, whose corrected or relaunched check this is.

        A ``plex_unreachable`` block lifted since changes nothing of it.

        Returns:
            The lifted ``plex_match`` block; ``None`` when the latest Plex-rung block lifted, Plex
            unreachable aside, is another or none.
        """
        lifted = next(
            (
                block
                for block in reversed(self.blocks)
                if block.rung is Rung.PLEX and block.reason is not BlockReason.PLEX_UNREACHABLE
            ),
            None,
        )
        return lifted if lifted is not None and lifted.reason is BlockReason.PLEX_MATCH else None

    @property
    def checks_match_again(self) -> bool:
        """Whether a Plex match somebody was shown is being checked again: an answer to it waits for the check's end.

        A check Plex does not answer is one still: it goes on by itself once Plex does.

        Returns:
            Whether it is.
        """
        under_way = self.state in MOVING_STATES or (
            self.state is TunnelState.BLOCKED and self.block_reason is BlockReason.PLEX_UNREACHABLE
        )
        return under_way and self.rung is Rung.PLEX and self.lifted_match is not None

    def _require(self, move: str, *allowed: TunnelState) -> None:
        """Refuse a move the tunnel's state does not allow.

        Args:
            move: The move's name, for the error.
            *allowed: The states it is allowed from.

        Raises:
            IllegalMove: The tunnel is in none of them.
        """
        if self.state not in allowed:
            raise IllegalMove(f"{move} of tunnel {self.id} refused: it is {self.state}")

    def _leave(self, state: RungState | None, now: int) -> None:
        """Leave the stay the tunnel is on, if it is on one.

        Args:
            state: How the stay went; ``None`` leaves it as it stood.
            now: When it was left.
        """
        if self.rungs and self.rungs[-1].left_at is None:
            last = self.rungs[-1]
            self.rungs[-1] = replace(last, state=state or last.state, left_at=now)

    def advance(self, rung: Rung, now: int) -> None:
        """Enter a rung: the stay on the previous one left done, the tunnel running.

        A tunnel waiting inside the rung it enters goes back into that same stay, so the stay's
        entry dates the wait.

        Args:
            rung: The rung entered (the same one again after a resume).
            now: When.

        Raises:
            IllegalMove: The tunnel is neither queued nor running.
        """
        self._require("advance", TunnelState.QUEUED, TunnelState.RUNNING)
        if not (self.waiting and self.rungs[-1].rung is rung):
            self._leave(RungState.DONE, now)
            self.rungs.append(RungEntry(rung, RungState.RUNNING, now))
        self.rung = rung
        self.state = TunnelState.RUNNING
        self.updated_at = now

    def leave_unfinished(self, now: int) -> None:
        """Close the stay a stopped worker left open, as it stood (running), never done.

        The rung runner calls it before it enters a rung again (its worker was killed inside the
        rung) or climbs back to the scrape (a rescrape over an open later rung): the journey's times
        then show a stay that never finished, not a rung done. A tunnel on no open stay is left alone.

        Args:
            now: When.

        Raises:
            IllegalMove: The tunnel is neither queued nor running.
        """
        self._require("leave", TunnelState.QUEUED, TunnelState.RUNNING)
        self._leave(None, now)

    def pass_rung(self, now: int) -> None:
        """Leave the rung the tunnel is on, done: it stays running, on that rung, until it enters the next.

        The rung runner persists the exit of each rung apart from the entry of the next, so a worker
        stopped between the two resumes at the next rung rather than running this one again.

        Args:
            now: When.

        Raises:
            IllegalMove: The tunnel is not running, or is on no open stay.
        """
        self._require("pass", TunnelState.RUNNING)
        if not self.rungs or self.rungs[-1].left_at is not None:
            raise IllegalMove(f"pass of tunnel {self.id} refused: it is on no rung")
        self._leave(RungState.DONE, now)
        self.updated_at = now

    def wait(self, now: int) -> None:
        """Leave the execution inside the rung: queued, the stay open until it is entered again.

        What the rung waits for is not here yet (Plex has not scanned the filed folder).

        Args:
            now: When.

        Raises:
            IllegalMove: The tunnel is not running, or is on no open stay.
        """
        self._require("wait", TunnelState.RUNNING)
        if not self.rungs or self.rungs[-1].left_at is not None:
            raise IllegalMove(f"wait of tunnel {self.id} refused: it is on no rung")
        self.state = TunnelState.QUEUED
        self.updated_at = now

    def block(self, reason: BlockReason, details: BlockDetails, now: int) -> None:
        """Block the tunnel on its rung: a block ends the execution (DESIGN § 2.2).

        ``resumes`` is derived from the reason; a ``step_error`` names its rung as the failed step.

        Args:
            reason: Why.
            details: What the block names beside its reason (BK1).
            now: When.

        Raises:
            IllegalMove: The tunnel is not running.
        """
        self._require("block", TunnelState.RUNNING)
        self._leave(RungState.BLOCKED, now)
        self.state = TunnelState.BLOCKED
        self.block_reason = reason
        self.resumes = reason.resumes
        self.blocked_since = now
        self.block_details = dict(details)
        self.failed_step = self.rung if reason is BlockReason.STEP_ERROR else None
        self.updated_at = now

    def block_at_rest(self, reason: BlockReason, details: BlockDetails, now: int) -> None:
        """Block the tunnel on the rung it stands on without running it: no stay is added to its journey.

        A block it was under is lifted into its past ones, and the folder a person left as it is taken up.

        Args:
            reason: Why.
            details: What the block names beside its reason.
            now: When.

        Raises:
            IllegalMove: The tunnel runs, or has ended and holds no folder set aside.
        """
        if self.holds_set_aside:
            self.take_up(now)
        if self.state is TunnelState.BLOCKED:
            self.resume(now)
        self._require("block_at_rest", TunnelState.QUEUED)
        if self.rung is None:
            self.advance(Rung.INGEST, now)
        self.state = TunnelState.RUNNING
        self.block(reason, details, now)

    def resume(self, now: int) -> None:
        """Lift the block: queued again on the same rung, the block kept among the lifted ones.

        Args:
            now: When.

        Raises:
            IllegalMove: The tunnel is not blocked.
        """
        self._require("resume", TunnelState.BLOCKED)
        if self.rung is None or self.block_reason is None or self.blocked_since is None:
            raise IllegalMove(f"resume of tunnel {self.id} refused: its block is incomplete")
        self.blocks.append(LiftedBlock(self.rung, self.block_reason, self.block_details, self.blocked_since, now))
        self.state = TunnelState.QUEUED
        self.block_reason = None
        self.resumes = None
        self.blocked_since = None
        self.block_details = {}
        self.failed_step = None
        self.updated_at = now

    def climb_back_to(self, rung: Rung, now: int) -> None:
        """Stand on an earlier rung again, to run it and the ones after it; a tunnel not past it stays where it is.

        One that left the rung done and entered no other stands on the rung before: the next execution would else
        take up at the one after.

        Args:
            rung: The rung.
            now: When.

        Raises:
            IllegalMove: The tunnel is not queued.
        """
        self._require("climb back", TunnelState.QUEUED)
        ladder = list(Rung)
        last = self.rungs[-1] if self.rungs else None
        left_done = last is not None and last.rung is rung is self.rung and last.state is RungState.DONE
        if self.rung is None or (ladder.index(self.rung) <= ladder.index(rung) and not left_done):
            return
        self.leave_unfinished(now)
        self.rung = ladder[ladder.index(rung) - 1] if left_done else rung
        self.updated_at = now

    def unresume(self, now: int) -> None:
        """Undo the last resume: back under the block it lifted, the lift forgotten (the resolve's inverse, O-14 A).

        Only while nothing of the tunnel ran since: queued on the rung it was resumed on, its stay
        there still the one the block left.

        Args:
            now: When.

        Raises:
            IllegalMove: The tunnel is not queued, or moved since its last resume (or never was).
        """
        self._require("unresume", TunnelState.QUEUED)
        lifted = self.blocks[-1] if self.blocks else None
        stay = self.rungs[-1] if self.rungs else None
        untouched = (
            lifted is not None
            and stay is not None
            and lifted.rung is self.rung
            and stay.rung is self.rung
            and stay.state is RungState.BLOCKED
            and stay.left_at == lifted.blocked_at
        )
        if not untouched:
            raise IllegalMove(f"unresume of tunnel {self.id} refused: it moved since its last resume")
        assert lifted is not None  # untouched holds a lifted block
        self.blocks.pop()
        self.state = TunnelState.BLOCKED
        self.block_reason = lifted.reason
        self.resumes = lifted.reason.resumes
        self.blocked_since = lifted.blocked_at
        self.block_details = dict(lifted.details)
        self.failed_step = self.rung if lifted.reason is BlockReason.STEP_ERROR else None
        self.updated_at = now

    def rewind_to_identity(self, now: int) -> None:
        """Take a tunnel past its scrape back under ``identity_pending`` on it: its decision re-opened (O-11 A).

        « Corriger » of a medium still staged: nothing may file it under the identity being corrected,
        so the tunnel waits on its scrape again, which the resolve resumes with the new choice. A block
        it was under is lifted (kept among the lifted ones); the stay it waited in is left as it stood.

        Args:
            now: When.

        Raises:
            IllegalMove: The tunnel ended, or its medium is filed.
        """
        # RUNNING is a journey the pause stopped: its caller knows that no worker is on it.
        self._require("rewind", TunnelState.QUEUED, TunnelState.BLOCKED, TunnelState.RUNNING)
        if self.filed:
            raise IllegalMove(f"rewind of tunnel {self.id} refused: its medium is filed")
        if self.state is TunnelState.BLOCKED:
            self.resume(now)
        self._leave(None, now)
        self.rungs.append(RungEntry(Rung.SCRAPE, RungState.BLOCKED, now, now))
        self.rung = Rung.SCRAPE
        self.state = TunnelState.BLOCKED
        self.block_reason = BlockReason.IDENTITY_PENDING
        self.resumes = BlockReason.IDENTITY_PENDING.resumes
        self.blocked_since = now
        self.block_details = {}
        self.failed_step = None
        self.updated_at = now

    def pass_identity(self, now: int) -> None:
        """Lift ``identity_pending`` with the scrape passed: its decision dismissed, the automatic result kept.

        The scrape's stay the block left is recorded done and the tunnel is queued on it, so its
        execution starts at the next rung: nothing is scraped again.

        Args:
            now: When.

        Raises:
            IllegalMove: The tunnel is not blocked ``identity_pending`` on its scrape.
        """
        self._require("pass_identity", TunnelState.BLOCKED)
        stay = self.rungs[-1] if self.rungs else None
        if self.rung is not Rung.SCRAPE or self.block_reason is not BlockReason.IDENTITY_PENDING or stay is None:
            raise IllegalMove(f"pass_identity of tunnel {self.id} refused: it does not wait on its identity")
        self.resume(now)
        self.rungs[-1] = replace(stay, state=RungState.DONE)

    def recheck_plex(self, now: int) -> None:
        """Give a filing tunnel its Plex check back: queued on the Plex rung again (ruling on a dismissed correction).

        The tunnel a « Corriger » ended carried the filed medium's Plex check; the correction
        dismissed, the check is the filing tunnel's again. A block it ended under is lifted.

        Args:
            now: When.

        Raises:
            IllegalMove: The tunnel is not done, or filed no medium.
        """
        self._require("recheck_plex", TunnelState.DONE)
        if self.filed_path is None:
            raise IllegalMove(f"recheck_plex of tunnel {self.id} refused: it filed no medium")
        if self.block_reason is not None and self.rung is not None and self.blocked_since is not None:
            # The block it ended under is lifted by the check given back, kept among the lifted ones.
            self.blocks.append(LiftedBlock(self.rung, self.block_reason, self.block_details, self.blocked_since, now))
        self.block_reason = None
        self.resumes = None
        self.blocked_since = None
        self.block_details = {}
        self.failed_step = None
        self.rung = Rung.PLEX
        self.state = TunnelState.QUEUED
        self.updated_at = now

    def filing_complete(self, folder: str, now: int) -> None:
        """Record the folder the dispatch filed the medium into, its filing complete.

        Args:
            folder: The media folder.
            now: When.

        Raises:
            IllegalMove: The tunnel is not running.
        """
        self._require("filing_complete", TunnelState.RUNNING)
        self.filed_path = folder
        self.updated_at = now

    def pass_filed_dispatch(self, now: int) -> bool:
        """Leave done the dispatch of a medium already filed, whose stay never ended so: it is not run again.

        Its worker was stopped in what runs after the filing (the stay open), or a failure there
        blocked it (the stay blocked, since lifted; the block stays among the lifted ones). The stay
        ends when it was left, else at the tunnel's last move: the filing itself.

        Args:
            now: When this is done.

        Returns:
            Whether a stay was passed; ``False`` for a tunnel not filed, on another rung, or whose
            dispatch is already done.

        Raises:
            IllegalMove: Such a tunnel is neither queued nor running.
        """
        if self.filed_path is None or self.rung is not Rung.DISPATCH or not self.rungs:
            return False
        last = self.rungs[-1]
        if last.rung is not Rung.DISPATCH or last.state is RungState.DONE:
            return False
        self._require("pass_filed_dispatch", TunnelState.QUEUED, TunnelState.RUNNING)
        left_at = self.updated_at if last.left_at is None else last.left_at
        self.rungs[-1] = replace(last, state=RungState.DONE, left_at=left_at)
        self.updated_at = now
        return True

    def close(self, reason: ClosureReason, winner: str | None, now: int) -> None:
        """Close a tunnel still on its way: its release vanished, or a newer choice holds its place.

        The stay it was on is left as it stood; a block it was under stays named on it.

        Args:
            reason: Why.
            winner: The release line in place (``superseded``); ``None`` otherwise.
            now: When.

        Raises:
            IllegalMove: The tunnel is already closed or done.
        """
        self._require("close", TunnelState.QUEUED, TunnelState.RUNNING, TunnelState.BLOCKED)
        self._leave(None, now)
        self.state = TunnelState.CLOSED
        self.closure_reason = reason
        self.closure_winner = winner
        self.closed_at = now
        self.updated_at = now

    @property
    def stranded(self) -> bool:
        """Whether an earlier version closed it over a library folder it had renamed, and lost by its former name.

        Returns:
            Whether it did: a correction closed on files said absent, whose folder's two paths differ.
        """
        return (
            self.closure_reason is ClosureReason.FILES_ABSENT
            and self.rung is Rung.SCRAPE
            and self.filed_path is not None
            and self.staging_path != self.filed_path
        )

    def take_up_stranded(self, now: int) -> None:
        """Take up again a correction closed over files that are there: back under the failure it had, on its folder.

        Args:
            now: When.

        Raises:
            IllegalMove: It is not one (:attr:`stranded`).
        """
        if not self.stranded:
            raise IllegalMove(f"take_up_stranded of tunnel {self.id} refused: it was closed over nothing it holds")
        failed = next((one for one in reversed(self.blocks) if one.reason is BlockReason.STEP_ERROR), None)
        self.staging_path = self.filed_path
        self.state = TunnelState.BLOCKED
        self.block_reason = BlockReason.STEP_ERROR
        self.resumes = BlockReason.STEP_ERROR.resumes
        self.blocked_since = now
        self.block_details = {} if failed is None else dict(failed.details)
        self.failed_step = Rung.SCRAPE
        self.closure_reason = self.closed_at = None
        self.updated_at = now

    def folder_left(self, now: int) -> None:
        """Record that an ended tunnel's folder is gone from the staging: it holds that folder no longer.

        Args:
            now: When it was seen gone.

        Raises:
            IllegalMove: The tunnel is neither closed nor left as it is by a person.
        """
        if not self.set_aside:
            self._require("folder_left", TunnelState.CLOSED)
        self.folder_left_at = now
        self.updated_at = now

    def folder_taken(self, medium: str, now: int) -> None:
        """Record that a reclassification took the folder an ended tunnel holds away from its name.

        Args:
            medium: The medium moved out of the name: the held folder's.
            now: When.

        Raises:
            IllegalMove: The tunnel is neither closed nor left as it is by a person.
        """
        if not self.set_aside:
            self._require("folder_taken", TunnelState.CLOSED)
        self.folder_taken_by = medium
        self.updated_at = now

    def folder_returned(self, now: int) -> None:
        """Record that no reclassification keeps the held folder away from its name any more.

        Args:
            now: When.

        Raises:
            IllegalMove: The tunnel is neither closed nor left as it is by a person.
        """
        if not self.set_aside:
            self._require("folder_returned", TunnelState.CLOSED)
        self.folder_taken_by = None
        self.updated_at = now

    def take_up(self, now: int) -> None:
        """Take up again a tunnel whose folder a person left as it is: back under the block it ended on.

        The inverse of its « Laisser tel quel »: it waits on its identity again, on its scrape, with the
        request it was opened for, and whatever answers a waiting tunnel answers it.

        Args:
            now: When.

        Raises:
            IllegalMove: No person left its folder as it is, or that folder is gone or was moved away.
        """
        if not self.holds_set_aside:
            raise IllegalMove(f"take_up of tunnel {self.id} refused: it holds no folder set aside")
        self.state = TunnelState.BLOCKED
        self.resumes = BlockReason.IDENTITY_PENDING.resumes
        self.updated_at = now

    def put_back(self, *, waiting_inside: bool, blocked: bool, now: int) -> None:
        """Give an ended tunnel back the wait it was ended in: the act that ended it was undone.

        Args:
            waiting_inside: Whether the stay it waited in was not left yet.
            blocked: Whether it was blocked, under the block it still names; else it waited its turn.
            now: When.

        Raises:
            IllegalMove: It has not ended, or it filed its medium.
        """
        self._require("put_back", TunnelState.DONE)
        if self.filed_path is not None:
            raise IllegalMove(f"put_back of tunnel {self.id} refused: it filed its medium")
        if waiting_inside and self.rungs:
            self.rungs[-1] = replace(self.rungs[-1], left_at=None)
        self.state = TunnelState.BLOCKED if blocked else TunnelState.QUEUED
        self.folder_taken_by = None
        self.folder_left_at = None
        self.updated_at = now

    def done(self, now: int) -> None:
        """End the tunnel: its last rung passed, or its medium found filed by hand (DESIGN § 2.6).

        A running tunnel leaves its stay done. A queued or blocked one passes nothing: a block it
        was under stays named on it, and the stay it waits in is left as it stood.

        Args:
            now: When.

        Raises:
            IllegalMove: The tunnel is already closed or done.
        """
        self._require("done", TunnelState.QUEUED, TunnelState.RUNNING, TunnelState.BLOCKED)
        self._leave(RungState.DONE if self.state is TunnelState.RUNNING else None, now)
        self.state = TunnelState.DONE
        self.updated_at = now


@dataclass(frozen=True, slots=True)
class FilingUnit:
    """What one filing places: a film, or one episode of a show (DESIGN § 2.8).

    Attributes:
        media_key: The medium's ``AcquisitionKey`` wire form.
        season: The episode's season; ``None`` for a film.
        episode: The episode; ``None`` for a film.
    """

    media_key: str
    season: int | None = None
    episode: int | None = None


@dataclass(frozen=True, slots=True)
class FiledRelease:
    """The release in place for one unit, written at each tunnel filing (ruling O-2 A).

    Attributes:
        unit: What was filed.
        tunnel_id: The tunnel that filed it.
        info_hash: Its torrent's hash; ``None`` for a folder dropped by hand.
        release_name: The release's name.
        chosen_at: The release's choice date.
        filed_at: When it was filed.
    """

    unit: FilingUnit
    tunnel_id: TunnelId
    info_hash: str | None
    release_name: str
    chosen_at: int
    filed_at: int


@dataclass(frozen=True, slots=True)
class Reclassification:
    """A staged medium moved into another staging directory by hand, so it can be put back (DESIGN § 2.12).

    Attributes:
        medium: The medium moved, the same on each of its moves: its ``mediaId`` changes with its path.
        media_id: The medium's ``mediaId`` where it was moved to.
        from_path: The folder it was moved from, absolute.
        to_path: The folder it was moved to, absolute.
        at: When it was moved.
        before_json: The journeys, requests and question the move ended, as they stood (``staging.Before``);
            ``None`` when it ended nothing.
    """

    medium: str
    media_id: str
    from_path: str
    to_path: str
    at: int
    before_json: str | None = None


@dataclass(frozen=True, slots=True)
class ReplacedRelease:
    """A record a later filing of its unit replaced, kept so a pack's « rangé » still names it.

    Attributes:
        release: The record as it stood while in place.
        replaced_at: The later filing's ``filed_at``: until then, ``release`` was in place.
    """

    release: FiledRelease
    replaced_at: int


class FiledReleases(Protocol):
    """Where the release in place per unit is read (``TunnelRepository``)."""

    def filed(self, unit: FilingUnit) -> FiledRelease | None:
        """Read the release in place for a unit.

        Args:
            unit: The film or episode.

        Returns:
            Its record, or ``None`` when no tunnel filed it.
        """
        ...


class FilingPrecedence:
    """The last chosen wins at filing (DESIGN § 2.8, BK4)."""

    def __init__(self, repository: FiledReleases) -> None:
        """Hold where the records are read.

        Args:
            repository: The records of what is in place.
        """
        self._repository = repository

    def files(self, unit: FilingUnit, incoming_chosen_at: int) -> bool:
        """Say whether an incoming release files over the one in place.

        Args:
            unit: The film or episode it would file.
            incoming_chosen_at: Its choice date.

        Returns:
            ``False`` when the release in place was chosen later; ``True`` when it was chosen
            earlier or at the same time (the later filing wins a tie), or nothing is recorded.
        """
        return self.newer_in_place(unit, incoming_chosen_at) is None

    def newer_in_place(self, unit: FilingUnit, incoming_chosen_at: int) -> FiledRelease | None:
        """Read the release in place for a unit when it was chosen later than the incoming one.

        Args:
            unit: The film or episode the incoming release would file.
            incoming_chosen_at: Its choice date.

        Returns:
            The release in place that keeps its place; ``None`` when the incoming one files.
        """
        in_place = self._repository.filed(unit)
        if in_place is None or in_place.chosen_at <= incoming_chosen_at:
            return None
        return in_place

    def for_release(self, media_key: str, chosen_at: int) -> ReleasePrecedence:
        """Bind the rule to one incoming release: what the dispatch is handed.

        Args:
            media_key: The incoming medium's ``AcquisitionKey`` wire form.
            chosen_at: The incoming release's choice date.

        Returns:
            The rule for that release.
        """
        return ReleasePrecedence(self, media_key, chosen_at)


@dataclass(frozen=True, slots=True)
class EpisodeOwner:
    """The tunnel whose release an episode of a shared show folder is judged and recorded with.

    Attributes:
        tunnel: The tunnel.
        chosen_at: Its release's choice date.
    """

    tunnel: Tunnel
    chosen_at: int


@dataclass(frozen=True, slots=True)
class UnjudgedRelease:
    """What a filing that no choice date or no known medium lets judge still knows: what each release brought.

    It files as the batch does, over whatever is in place and recording nothing. The names of the staged files
    could not say it instead: an episode the scrape placed bears its catalogue's name, no longer its release's.

    Attributes:
        brought_by: As :attr:`ReleasePrecedence.brought_by`.
    """

    brought_by: Mapping[str, frozenset[tuple[int, int]]]

    def held_by(self, season: int | None, episode: int | None) -> str | None:
        """Hold nothing back.

        Args:
            season: The episode's season; ``None`` for a film.
            episode: The episode; ``None`` for a film.

        Returns:
            ``None``.
        """
        return None

    def filed(self, result: object) -> None:
        """Record nothing.

        Args:
            result: The filed dispatch's result.
        """


@dataclass(frozen=True, slots=True)
class ReleasePrecedence:
    """The last chosen wins, for one incoming release: the dispatch asks it per unit it would file.

    Attributes:
        precedence: The rule over the records of what is in place.
        media_key: The incoming medium's ``AcquisitionKey`` wire form.
        chosen_at: The incoming release's choice date.
        on_filed: Records what the dispatch filed, called under the disk's lock (the tunnel
            kernel's); ``None`` records nothing.
        brought: The episodes of a show folder several tunnels share that a release name covers, each
            with the tunnel that owns it: the dispatch of the folder judges and records them under that
            release, not under the one that happens to file the whole folder.
        otherwise: Who owns an episode no release name covers: the oldest of the filing tunnel and the
            tunnels whose name covers no episode, so that episode never replaces a newer copy in
            place. ``None`` for a film.
        brought_by: What the releases the show holds unplaced brought, by release key: the filing tells by it
            which of them it takes nothing of.
    """

    precedence: FilingPrecedence
    media_key: str
    chosen_at: int
    on_filed: Callable[[object], None] | None = None
    brought: Mapping[tuple[int, int], EpisodeOwner] = field(default_factory=dict)
    otherwise: EpisodeOwner | None = None
    brought_by: Mapping[str, frozenset[tuple[int, int]]] = field(default_factory=dict)

    def owner_of(self, season: int | None, episode: int | None) -> EpisodeOwner | None:
        """Name the tunnel whose release owns an episode of a shared folder.

        Args:
            season: The episode's season; ``None`` for a film.
            episode: The episode; ``None`` for a film.

        Returns:
            The owner and the choice date the episode is judged with; ``None`` for a film, which
            is the filing tunnel's own.
        """
        return None if season is None or episode is None else self.brought.get((season, episode), self.otherwise)

    def held_by(self, season: int | None, episode: int | None) -> str | None:
        """Name the release a later choice holds a unit with.

        Args:
            season: The episode's season; ``None`` for a film.
            episode: The episode; ``None`` for a film.

        Returns:
            The release line in place when it was chosen later than this one; ``None`` when this
            release files over it, or nothing is recorded (« older than anything »).
        """
        owner = self.owner_of(season, episode)
        chosen_at = self.chosen_at if owner is None else owner.chosen_at
        in_place = self.precedence.newer_in_place(FilingUnit(self.media_key, season, episode), chosen_at)
        return None if in_place is None else in_place.release_name

    def filed(self, result: object) -> None:
        """Hand what the dispatch filed to :attr:`on_filed`, under the disk's lock.

        Args:
            result: The filed dispatch's result.
        """
        if self.on_filed is not None:
            self.on_filed(result)
