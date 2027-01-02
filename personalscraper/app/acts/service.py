"""``HandActs``: an act asked by hand runs at once, or waits its turn; it is never answered « busy ».

Four families of acts meet a conflict while a run, a dispatch or a tunnel holds what they touch: deleting from the
library, renaming an episode of it, acting on a staged medium, abandoning a journey or answering its Plex match. Each
is tried first, as it always was. When only somebody at work is in its way, it joins the queue as a request of kind
``act`` (:class:`~personalscraper.app.supervisor.model.HandAct`) carrying WHAT WAS CONFIRMED, and its turn comes once
nothing holds it. Any other refusal is answered at once: waiting would change nothing.

AT ITS TURN AN ACT IS JUDGED AGAIN (:meth:`HandActs.perform`), as the account that asked it stands then: its rights,
the medium, its folders, what they hold, what they owe. Anything that is not what was confirmed refuses it, touches
nothing and says so. One that fails once begun is said interrupted, never refused: part of it may be done. Several
asks of one act on one medium by one account are one request; another account's is its own, seen, taken back and ended
for it: whichever comes second finds nothing left to do.

A STAGED MEDIUM ITS TUNNELS CARRY (the episodes of one show share its folder, and what is said here of one is
done to each): the ask stops that tunnel at its next step, or the medium would be filed into the
library while its « Abandonner » waited. The tunnel is set going again when the last act that waits on it is taken back
or refused. Queueing an act with the stop it needs, and letting a tunnel go, are each one transaction of the store: an
act queued while the last other one is taken back never loses its stop, nor leaves the tunnel stopped for good.
"""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.authorise import requires
from personalscraper.app.accounts.rights import Right
from personalscraper.app.acquisition.model import AcquisitionKey
from personalscraper.app.acts.corrections import CorrectionView, corrections_on_their_way
from personalscraper.app.errors import AppConflict, AppNotFound, AppRefusal, AppUnavailable, RefusalCode
from personalscraper.app.library.copies import is_video
from personalscraper.app.library.deleting import ConfirmedDeletion
from personalscraper.app.library.deletion import KeptReason, MediaDeletion, PlexOutcome
from personalscraper.app.library.episode_correction import EpisodeTarget
from personalscraper.app.library.identity import parse_media_ref, ref_key
from personalscraper.app.library.listing import open_reader
from personalscraper.app.supervisor.act_end import CUT_SHORT, ActEnd, ActResult
from personalscraper.app.supervisor.events import RunProgressed, RunSettled
from personalscraper.app.supervisor.ids import RunUid
from personalscraper.app.supervisor.launcher import kill_mark, mark_killed
from personalscraper.app.supervisor.model import (
    ANSWERS_PLEX,
    WAITS_FOR_THE_CHECK,
    ActVerb,
    HandAct,
    RequestState,
    RunKind,
    RunRequest,
    RunTrigger,
    Settlement,
    WaitReason,
)
from personalscraper.app.tunnels.model import BlockReason, TunnelId, TunnelState
from personalscraper.app.tunnels.plex_wait import judged
from personalscraper.app.tunnels.refusals import journey_answers, staged_answers
from personalscraper.app.tunnels.service import (
    JourneyNotFiled,
    JourneyRunning,
    PlexCorrectionRefused,
    TunnelNotFound,
)
from personalscraper.app.tunnels.staged_contents import Confirmed, StagedVideo
from personalscraper.core.identity import ItemId
from personalscraper.core.listed_absent import listed_absent
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.app.accounts.sessions import SessionService
    from personalscraper.app.library.deleting import LibraryDeletion
    from personalscraper.app.library.episode_correction import CorrectionDone, EpisodeCorrections
    from personalscraper.app.library.same_id import SameIdFolders
    from personalscraper.app.store.store import AppStore
    from personalscraper.app.supervisor.service import RunService
    from personalscraper.app.tunnels.decisions import DecisionService
    from personalscraper.app.tunnels.quarantine import GivenBack, Quarantine, QuarantinedEnd
    from personalscraper.app.tunnels.service import TunnelService
    from personalscraper.app.tunnels.staging import Deleted, Discarded, Enqueued, Reclassified, Restored, StagedMedia
    from personalscraper.core.event_bus import EventBus
    from personalscraper.core.identity import MediaRef
    from personalscraper.indexer.library_view import LibraryIndex

log = get_logger("app.acts")

#: How long a deletion tried at once waits for a folder something holds, before it takes its place in the queue.
DIRECT_WAIT_S: Final = 2.0

#: How long an ended act stays listed, so whoever asked it finds its outcome.
SETTLED_SHOWN_S: Final = 24 * 3600.0

#: How long a deletion cut short stays listed, while its medium is still in the library: it waits for a person.
CUT_SHORT_SHOWN_S: Final = 7 * 24 * 3600.0

#: How many acts a read lists at most: every open one first, then the latest ended.
MAX_LISTED: Final = 50

#: The refusals that only say somebody is at work: the act waits.
_HELD: Final = frozenset({RefusalCode.LIBRARY_LOCKED, RefusalCode.JOURNEY_RUNNING})

#: The acts that answer the journey on a staged folder by moving it: one at work on it is stopped, never an obstacle.
_MOVES_THE_FOLDER: Final = frozenset({ActVerb.RECLASSIFY_STAGED, ActVerb.RESTORE_RECLASSIFIED})

#: The acts a medium found no more does not end as done: what was asked did not come true by itself.
_NOT_DONE_WHEN_GONE: Final = frozenset(
    {
        ActVerb.ENQUEUE_STAGED,
        ActVerb.CORRECT_EPISODE,
        ActVerb.UNDO_CORRECTION,
        ActVerb.RETURN_QUARANTINED,
        ActVerb.RECLASSIFY_STAGED,
        ActVerb.RESTORE_RECLASSIFIED,
    }
)

#: The acts that may leave a journey they stopped its folder (another's files there, or some that could not go): it
#: goes on after.
_MAY_LEAVE_THE_FOLDER: Final = frozenset(
    {ActVerb.DISCARD_STAGED, ActVerb.DELETE_STAGED, ActVerb.RECLASSIFY_STAGED, ActVerb.RESTORE_RECLASSIFIED}
)

#: What the block of a tunnel stopped by hand names as its error (the worker's ``KILLED_ERROR``).
_STOPPED: Final = "killed"


class ActHeld(Exception):
    """Something still holds what the act touches: nothing was done, and it goes back to the queue."""


@dataclass(frozen=True)
class QueuedAct:
    """An act that waits its turn.

    Attributes:
        uid: Its request: what is read, or taken back.
        joined: Whether the account's same act already waited or ran.
    """

    uid: RunUid
    joined: bool


@dataclass(frozen=True)
class QueuedDeletion:
    """One medium whose deletion waits its turn.

    Attributes:
        ref: The medium, as the request named it.
        act: The act.
    """

    ref: MediaRef
    act: QueuedAct


@dataclass(frozen=True)
class NotTried:
    """An entry the request stopped before: nothing of it was touched.

    Attributes:
        code: What stopped the request.
    """

    code: RefusalCode


@dataclass(frozen=True)
class QuarantinedAnswer:
    """One entry of the quarantine whose deletion was asked.

    Attributes:
        entry: Its name there.
        end: What became of it, the act that waits, or what stopped the request before it.
    """

    entry: str
    end: QuarantinedEnd | QueuedAct | NotTried


@dataclass(frozen=True)
class ActView:
    """One act asked by hand, as a screen reads it.

    Attributes:
        request: The request.
        act: What was asked.
        wait_reason: Why it still waits, ``supervisor_absent`` when nobody is there to start it; ``None`` once started.
        end: What became of it; ``None`` until its worker says.
        cancellable: Whether the reader may take it back now.
        mine: Whether the reader asked it.
    """

    request: RunRequest
    act: HandAct
    wait_reason: WaitReason | None
    end: ActEnd | None
    cancellable: bool
    mine: bool

    @property
    def over(self) -> bool:
        """Whether it has ended for whoever asked it: settled, or its end said."""
        return self.request.state is RequestState.SETTLED or (self.end is not None and self.end.said)

    @property
    def ended_at(self) -> float:
        """When it ended, epoch seconds: once settled, else as its end says; 0 when neither does."""
        return self.request.settled_at or (0.0 if self.end is None else self.end.ended_at) or 0.0


class HandActs:
    """Runs the acts asked by hand, now or at their turn, and says what became of them."""

    def __init__(
        self,
        *,
        store: AppStore,
        runs: RunService,
        deletion: LibraryDeletion,
        same_id: SameIdFolders,
        corrections: EpisodeCorrections,
        tunnels: TunnelService,
        staged: StagedMedia,
        quarantine: Quarantine,
        decisions: DecisionService,
        sessions: SessionService,
        index: LibraryIndex,
        data_dir: Path,
        bus: EventBus,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Bind the acts to the services that do them.

        Args:
            store: The environment's ``app.db``: the queue and the tunnels.
            runs: The queue's one enqueue.
            deletion: The library's deletion.
            same_id: The folders of a medium held twice.
            corrections: The episode files renamed as what they are.
            tunnels: The tunnels' verbs.
            staged: The staged media's verbs.
            quarantine: The staging's quarantine.
            decisions: The questions asked of a staged folder, closed and asked again with its reclassification.
            sessions: Reads who asked an act, as the account stands at its turn.
            index: ``library.db``, read-only: what a folder being corrected is held as.
            data_dir: The pipeline data directory, where a tunnel's stop is marked.
            bus: The process's bus, where an act taken back is published.
            clock: The epoch clock.
        """
        self._store = store
        self._runs = runs
        self._deletion = deletion
        self._same_id = same_id
        self._corrections = corrections
        self._tunnels = tunnels
        self._staged = staged
        self._quarantine = quarantine
        self._decisions = decisions
        self._sessions = sessions
        self._index = index
        self._data_dir = data_dir
        self._bus = bus
        self._clock = clock
        self._unreadable: set[RunUid] = set()

    @requires("deleteLibraryItems")
    def delete_library(
        self,
        actor: Actor,
        refs: Sequence[MediaRef],
        *,
        known_folders: Mapping[tuple[str, str], int],
        seen: Mapping[tuple[str, str], str] | None = None,
    ) -> tuple[MediaDeletion | QueuedDeletion, ...]:
        """Delete media from the library, now or once nothing holds them.

        A medium that would be kept is answered at once, held or not: it waits for nothing. Each other medium of a
        request that must wait is an act of its own.

        Args:
            actor: Who deletes.
            refs: The media.
            known_folders: How many folders the request knows for a medium.
            seen: The state the request's asker was shown for a medium.

        Returns:
            Per medium, in request order: what was done, or the act that waits.

        Raises:
            AppRefusal: Any refusal of the deletion but ``library.locked``; nothing is deleted nor queued.
        """
        try:
            report = self._deletion.delete_media(
                actor, refs, known_folders=known_folders, seen=seen, wait_s=DIRECT_WAIT_S
            )
        except AppConflict as exc:
            if exc.code not in _HELD:
                raise
        else:
            return report.media
        answers: list[MediaDeletion | QueuedDeletion] = []
        for one in self._deletion.confirm(actor, refs, known_folders=known_folders, seen=seen):
            if isinstance(one, MediaDeletion):
                answers.append(one)
                continue
            provider, provider_id = ref_key(one.ref)
            act = HandAct(
                verb=ActVerb.DELETE_LIBRARY,
                target=str(one.item_id),
                title=one.title,
                confirmed={
                    "provider": provider,
                    "provider_id": provider_id,
                    "item_id": one.item_id,
                    "folders": list(one.folders),
                    "fingerprint": one.fingerprint,
                },
                paths=one.paths,
            )
            answers.append(QueuedDeletion(ref=one.ref, act=self._queue(actor, act)))
        return tuple(answers)

    @requires("keepLibraryFolder")
    def keep_folder(
        self, actor: Actor, provider: str, provider_id: str, kind: str, *, keep: str, seen: str
    ) -> MediaDeletion | QueuedAct:
        """Keep one folder of a medium several hold, now or once nothing holds the others.

        Args:
            actor: Who decides.
            provider: The medium's provider.
            provider_id: Its id there.
            kind: ``"movie"`` or ``"show"``.
            keep: The folder that stays.
            seen: The fingerprint the operator decided on, which the act's turn compares again.

        Returns:
            What was done, or the act that waits.

        Raises:
            AppRefusal: Any refusal of the act but ``library.locked``; nothing is deleted nor queued.
        """
        # SEVERAL VIDEOS TO PROVE take their turn: no request is held open for the reading of a whole show.
        if not self._same_id.proves_several(provider, provider_id, kind, keep=keep, seen=seen):
            try:
                return self._same_id.keep(
                    actor, provider, provider_id, kind, keep=keep, seen=seen, wait_s=DIRECT_WAIT_S
                )
            except AppConflict as exc:
                if exc.code not in _HELD:
                    raise
        going = self._same_id.going(provider, provider_id, kind, keep=keep, seen=seen)
        act = HandAct(
            verb=ActVerb.KEEP_FOLDER,
            target=f"{kind}:{provider}:{provider_id}",
            title=going.title,
            confirmed={"provider": provider, "provider_id": provider_id, "kind": kind, "keep": keep, "seen": seen},
            paths=going.paths,
        )
        return self._queue(actor, act)

    @requires("correctEpisode")
    def correct_episode(
        self, actor: Actor, file_id: int, target: EpisodeTarget, *, seen: str
    ) -> CorrectionDone | QueuedAct:
        """Rename an episode file as the episode it is, now or once nothing holds its folders.

        Args:
            actor: Who asks.
            file_id: The file.
            target: What it is.
            seen: The fingerprint of the preview confirmed, which the act's turn compares again.

        Returns:
            What was done, or the act that waits.

        Raises:
            AppRefusal: Any refusal of the act but ``library.locked``; nothing is renamed nor queued.
        """
        # A COPY BETWEEN TWO DISKS takes its turn: no request is held open for the length of one.
        if not self._corrections.copies(file_id, target, seen):
            try:
                return self._corrections.correct(actor, file_id, target, seen=seen, wait_s=DIRECT_WAIT_S)
            except AppConflict as exc:
                if exc.code not in _HELD:
                    raise
        going = self._corrections.going(file_id, target, seen)
        act = HandAct(
            verb=ActVerb.CORRECT_EPISODE,
            # Another number for the same file is another act: it is judged at its turn, never taken for this one.
            target=":".join(
                (f"{file_id}:{target.season}:{target.first}-{target.last}", *(target.show or ())),
            ),
            title=going.title,
            confirmed={
                "file_id": file_id,
                "season": target.season,
                "first": target.first,
                "last": target.last,
                "show": None if target.show is None else list(target.show),
                "seen": seen,
            },
            paths=going.paths,
        )
        return self._queue(actor, act)

    @requires("undoEpisodeCorrection")
    def undo_correction(self, actor: Actor, correction_id: int, *, seen: str) -> CorrectionDone | QueuedAct:
        """Put a corrected episode file back, now or once nothing holds its folders.

        Args:
            actor: Who asks.
            correction_id: The correction.
            seen: What the page showed of it, which the act's turn compares again.

        Returns:
            What was put back, or the act that waits.

        Raises:
            AppRefusal: Any refusal of the act but ``library.locked``; nothing is renamed nor queued.
        """
        if not self._corrections.undo_copies(correction_id, seen):
            try:
                return self._corrections.undo(actor, correction_id, seen=seen, wait_s=DIRECT_WAIT_S)
            except AppConflict as exc:
                if exc.code not in _HELD:
                    raise
        going = self._corrections.going_back(correction_id, seen)
        act = HandAct(
            verb=ActVerb.UNDO_CORRECTION,
            target=str(correction_id),
            title=going.title,
            confirmed={"correction_id": correction_id, "seen": seen},
            paths=going.paths,
        )
        return self._queue(actor, act)

    @requires("dismissEpisodeCorrection")
    def close_correction(self, actor: Actor, correction_id: int, *, seen: str) -> QueuedAct | None:
        """Close a correction whose undo will not go, now or once nothing writes the index.

        Args:
            actor: Who asks.
            correction_id: The correction.
            seen: What the page showed of it, which the act's turn compares again.

        Returns:
            ``None`` when it is closed, or the act that waits.

        Raises:
            AppRefusal: Any refusal of the act but ``library.locked``; it stands, and nothing is queued.
        """
        try:
            self._corrections.dismiss(actor, correction_id, seen=seen, wait_s=DIRECT_WAIT_S)
            return None
        except AppConflict as exc:
            if exc.code not in _HELD:
                raise
        going = self._corrections.going_closed(correction_id, seen)
        act = HandAct(
            verb=ActVerb.CLOSE_CORRECTION,
            target=str(correction_id),
            title=going.title,
            confirmed={"correction_id": correction_id, "seen": seen},
            paths=going.paths,
        )
        return self._queue(actor, act)

    @requires("discardStagedMedia")
    def discard_staged(
        self, actor: Actor, media_id: str, confirmed: Confirmed, journey_id: str | None = None
    ) -> Discarded | QueuedAct:
        """Move a staged medium into the quarantine, now or once its tunnels stopped.

        Args:
            actor: Who asks.
            media_id: The medium.
            confirmed: The videos it was confirmed on.
            journey_id: The journey whose card asked it, if any: it goes alone while others use the folder.

        Returns:
            Where it was put, or the act that waits.

        Raises:
            AppRefusal: Any refusal of the verb but ``library.locked``; nothing moved nor queued.
        """
        return self._staged_act(
            actor,
            ActVerb.DISCARD_STAGED,
            media_id,
            {"journey_id": journey_id, "journeys": None if confirmed.journeys is None else list(confirmed.journeys)},
            lambda: self._staged.discard(actor, media_id, confirmed, journey_id),
            confirmed,
        )

    @requires("deleteStagedMedia")
    def delete_staged(
        self, actor: Actor, media_id: str, confirmed: Confirmed, journey_id: str | None = None
    ) -> Deleted | QueuedAct:
        """Remove a staged medium from the disk, now or once its tunnels stopped.

        Args:
            actor: Who asks.
            media_id: The medium.
            confirmed: The videos it was confirmed on.
            journey_id: The journey whose card asked it, if any: it goes alone while others use the folder.

        Returns:
            Whether the journal holds the deletion, or the act that waits.

        Raises:
            AppRefusal: Any refusal of the verb but ``library.locked``; nothing removed nor queued.
        """
        return self._staged_act(
            actor,
            ActVerb.DELETE_STAGED,
            media_id,
            {"journey_id": journey_id, "journeys": None if confirmed.journeys is None else list(confirmed.journeys)},
            lambda: self._staged.delete(actor, media_id, confirmed, journey_id),
            confirmed,
        )

    @requires("deleteQuarantined")
    def delete_quarantined(self, actor: Actor, chosen: Sequence[tuple[str, str]]) -> tuple[QuarantinedAnswer, ...]:
        """Delete entries of the staging's quarantine, each now or once nothing holds the staging.

        A refusal met once an entry was answered stops there: the answers given stand, and this entry and the ones
        after it are said not tried.

        Args:
            actor: Who asks.
            chosen: Each entry's name, and the ``state`` it was shown in.

        Returns:
            Per entry, in request order: what became of it, the act that waits, or what stopped before it.

        Raises:
            AppRefusal: Any refusal of the verb but ``library.locked``, at the first entry: nothing was deleted.
            sqlite3.Error: ``app.db`` failed at the first entry: nothing was deleted.
        """
        answers: list[QuarantinedAnswer] = []
        asked = dict(chosen)
        with staged_answers():
            # ALL OF THEM BEFORE THE FIRST: a right missing for one is no reason to have deleted the others.
            self._quarantine.refuse_deletion(actor, list(asked))
        for entry_id, seen in asked.items():
            try:
                answers.append(QuarantinedAnswer(entry_id, self._delete_one_quarantined(actor, entry_id, seen)))
            except (AppRefusal, sqlite3.Error) as exc:
                if not answers:
                    raise
                refused = exc.code if isinstance(exc, AppRefusal) else None
                stopped = NotTried(refused or RefusalCode.LIBRARY_UNAVAILABLE)
                log.warning("app.acts.quarantine_stopped", answered=len(answers), code=stopped.code, error=str(exc))
                return (*answers, *(QuarantinedAnswer(name, stopped) for name in list(asked)[len(answers) :]))
        return tuple(answers)

    def _delete_one_quarantined(self, actor: Actor, entry_id: str, seen: str) -> QuarantinedEnd | QueuedAct:
        """Delete one entry of the quarantine, now or at its turn.

        Args:
            actor: Who asks.
            entry_id: Its name.
            seen: The ``state`` it was shown in.

        Returns:
            What became of it, or the act that waits.

        Raises:
            AppRefusal: Any refusal of the verb but ``library.locked``: nothing of it was touched.
        """
        try:
            with staged_answers():
                return self._quarantine.delete(actor, entry_id, seen=seen)
        except AppConflict as exc:
            if exc.code not in _HELD:
                raise
        act = HandAct(
            verb=ActVerb.DELETE_QUARANTINED,
            target=entry_id,
            title=self._quarantine.title_of(entry_id),
            confirmed={"entry": entry_id, "state": seen},
            paths=self._quarantined_paths(entry_id),
        )
        return self._queue(actor, act)

    def _quarantined_paths(self, entry_id: str) -> tuple[str, ...]:
        """What an act on an entry of the quarantine waits for.

        Args:
            entry_id: Its name.

        Returns:
            The paths, as the locks are keyed.
        """
        with staged_answers():
            return tuple(str(one) for one in self._quarantine.locks_of(entry_id))

    @requires("returnQuarantined")
    def return_quarantined(self, actor: Actor, entry_id: str, *, seen: str) -> GivenBack | QueuedAct:
        """Give a library folder back the files its correction moved out of it, now or once nothing holds them.

        Args:
            actor: Who asks.
            entry_id: The entry's name.
            seen: The ``state`` it was shown in, which the act's turn compares again.

        Returns:
            What became of each file, or the act that waits.

        Raises:
            AppRefusal: Any refusal of the verb but ``library.locked``; nothing moved nor queued.
        """
        try:
            with staged_answers():
                return self._quarantine.give_back(actor, entry_id, seen=seen)
        except AppConflict as exc:
            if exc.code not in _HELD:
                raise
        act = HandAct(
            verb=ActVerb.RETURN_QUARANTINED,
            target=entry_id,
            title=self._quarantine.title_of(entry_id),
            confirmed={"entry": entry_id, "state": seen},
            paths=self._quarantined_paths(entry_id),
        )
        return self._queue(actor, act)

    @requires("readQuarantine")
    def quarantined_waiting(self, actor: Actor, verb: ActVerb) -> frozenset[str]:
        """The entries of the quarantine an act is asked of and not over, whoever asked it.

        Args:
            actor: Who reads.
            verb: The act: a deletion, or a return.

        Returns:
            Their names: asking again would only join the act that waits.
        """
        del actor  # authorised by ``@requires``
        return frozenset(
            one.hand_act.target
            for one in self._store.runs.acts(self._clock())
            if one.hand_act.verb is verb and not _is_over(one)
        )

    @requires("enqueueForResolution")
    def enqueue_staged(self, actor: Actor, media_id: str, media_kind: str | None) -> Enqueued | QueuedAct:
        """File a decision for a staged medium, now or once nothing holds the staging.

        Args:
            actor: Who asks.
            media_id: The medium.
            media_kind: The kind an unsorted item is filed under.

        Returns:
            The decision filed, or the act that waits.

        Raises:
            AppRefusal: Any refusal of the verb but ``library.locked``; nothing moved nor queued.
        """
        return self._staged_act(
            actor,
            ActVerb.ENQUEUE_STAGED,
            media_id,
            {"media_kind": media_kind},
            lambda: self._staged.enqueue(actor, media_id, media_kind),
        )

    @requires("reclassifyStagedMedia")
    def reclassify_staged(
        self,
        actor: Actor,
        media_id: str,
        destination: str,
        journey_id: str | None = None,
        journeys: Sequence[str] | None = None,
    ) -> Reclassified | QueuedAct:
        """File a staged folder said to be no medium into another directory, now or once no writer is at work.

        Args:
            actor: Who asks.
            media_id: The medium.
            destination: The directory's label.
            journey_id: The journey said to be no medium, if one is named: it goes alone while others use the folder.
            journeys: Every journey of the folder, when it is said whole to be no medium.

        Returns:
            Where it is, or the act that waits.

        Raises:
            AppRefusal: Any refusal of the verb but ``library.locked``; nothing moved nor queued.
        """
        return self._staged_act(
            actor,
            ActVerb.RECLASSIFY_STAGED,
            media_id,
            {"destination": destination, "journey_id": journey_id, "journeys": journeys},
            lambda: self._staged.reclassify(
                actor, media_id, destination, self._decisions.dismiss_waiting_on, journey_id, journeys
            ),
        )

    def settle_cut_filings(self, system: Callable[[], Actor]) -> None:
        """End the filings « Ce n'est pas un média » cut short after their last file, and the undos cut short.

        Args:
            system: Gives the system's actor, asked only when there may be one to end.
        """
        if self._staged.cut_filings():
            self._staged.settle_cut_filings(system(), self._decisions.dismiss_waiting_on, self._decisions.ask_again)

    @requires("restoreReclassifiedMedia")
    def restore_reclassified(self, actor: Actor, media_id: str) -> Restored | QueuedAct:
        """Put a reclassified folder back where it came from, now or once no writer is at work.

        Args:
            actor: Who asks.
            media_id: The medium, where it was reclassified to.

        Returns:
            Where it is back, or the act that waits.

        Raises:
            AppRefusal: Any refusal of the verb but ``library.locked``; nothing moved nor queued.
        """
        return self._staged_act(
            actor,
            ActVerb.RESTORE_RECLASSIFIED,
            media_id,
            {},
            lambda: self._staged.restore(
                actor, media_id, self._decisions.ask_again, self._decisions.dismiss_waiting_on
            ),
        )

    @requires("abandonJourney")
    def abandon_journey(self, actor: Actor, journey_id: str) -> QueuedAct | None:
        """End a journey whose medium is filed, now or once its check stopped running.

        Args:
            actor: Who asks.
            journey_id: The journey: its tunnel's id.

        Returns:
            ``None`` when it ended, or the act that waits.

        Raises:
            AppRefusal: Any refusal of the verb but ``journey.running``; nothing is queued. A running journey whose
                medium is not filed is refused ``journey.not_filed``: its staged folder is what is abandoned.
        """
        tunnel_id = TunnelId(journey_id)
        with journey_answers():
            try:
                self._tunnels.abandon_filed(actor, tunnel_id)
                return None
            except JourneyRunning:
                tunnel = self._store.tunnels.get(tunnel_id)
                if tunnel is None:
                    raise TunnelNotFound(f"no tunnel {tunnel_id}") from None
                if tunnel.filed_path is None:
                    raise JourneyNotFiled(f"abandon of tunnel {tunnel_id} refused: its medium is not filed") from None
        act = HandAct(
            verb=ActVerb.ABANDON_JOURNEY,
            target=journey_id,
            title=Path(tunnel.filed_path).name,
            confirmed={"journey_id": journey_id},
            tunnel_id=journey_id,
        )
        return self._queue(actor, act)

    @requires("resolvePlexMatch")
    def answer_plex(
        self, actor: Actor, journey_id: str, correction: Sequence[AcquisitionKey] | None = None
    ) -> QueuedAct | None:
        """Answer the match Plex made of a filed medium, now or once the check of that match ended.

        Args:
            actor: Who answers.
            journey_id: The journey: its tunnel's id.
            correction: The identity held, by each of its provider ids in the order they are tried; ``None``
                confirms the match.

        Returns:
            ``None`` when it was answered, or the act that waits.

        Raises:
            AppRefusal: Any refusal of the verb but ``journey.running``; nothing is queued.
        """
        tunnel_id = TunnelId(journey_id)
        with journey_answers():
            try:
                self._answer_plex(actor, tunnel_id, correction)
                return None
            except JourneyRunning:
                tunnel = self._store.tunnels.get(tunnel_id)
                if tunnel is None:
                    raise TunnelNotFound(f"no tunnel {tunnel_id}") from None
        lifted = tunnel.lifted_match
        act = HandAct(
            verb=ActVerb.CONFIRM_PLEX if correction is None else ActVerb.CORRECT_PLEX,
            target=journey_id,
            title=tunnel.release_name or journey_id if tunnel.filed_path is None else Path(tunnel.filed_path).name,
            confirmed={
                "journey_id": journey_id,
                "match": None if lifted is None else judged(lifted.details),
                "identity": [key.wire for key in correction or ()],
            },
            tunnel_id=journey_id,
        )
        return self._queue(actor, act)

    def _answer_plex(
        self,
        actor: Actor,
        tunnel_id: TunnelId,
        correction: Sequence[AcquisitionKey] | None,
        shown: Mapping[str, Any] | None = None,
    ) -> None:
        """Confirm the match, or send the correction under the first key the tunnel holds.

        Args:
            actor: Who answers.
            tunnel_id: The tunnel.
            correction: The identity's keys, in order; ``None`` confirms.
            shown: The match a confirmation that waited was given on.

        Raises:
            PlexCorrectionRefused: ``identity_not_held`` when no key is the held one, else the cause Plex refused
                the correction for.
        """
        if correction is None:
            self._tunnels.resolve_plex(actor, tunnel_id, shown=shown)
            return
        refused: PlexCorrectionRefused | None = None
        for key in correction:
            try:
                self._tunnels.resolve_plex(actor, tunnel_id, correction=key)
                return
            except PlexCorrectionRefused as exc:
                if exc.reason != "identity_not_held":
                    raise
                refused = exc
        assert refused is not None  # a correction names one key at least
        raise refused

    @requires("readQueuedActs")
    def read(self, actor: Actor) -> tuple[ActView, ...]:
        """The acts that wait, run, or ended lately: the reader's own, or every one with ``system.view``.

        Args:
            actor: Who reads.

        Returns:
            The open ones, the oldest ask first, then the ended ones, the latest first.
        """
        sees_all = actor.holds(Right.SYSTEM_VIEW)
        supervised = self._supervised()
        views = [
            view
            for one in self._store.runs.acts(self._clock() - CUT_SHORT_SHOWN_S)
            if (sees_all or one.asked_by == actor.account_id)
            and one.settlement is not Settlement.ABANDONED
            and (view := self._listed(actor, one, supervised=supervised)) is not None
        ]
        # AN ACT WHOSE END IS SAID HAS ENDED, its request running on while Plex is told.
        still = [one for one in views if not one.over]
        ended = [one for one in views if one.over]
        ended.sort(key=lambda one: one.ended_at, reverse=True)
        return tuple([*still, *ended][:MAX_LISTED])

    def _listed(self, actor: Actor, request: RunRequest, *, supervised: bool) -> ActView | None:
        """One act as the list says it, if it still does.

        AN ACT THAT CANNOT BE READ NEVER HIDES THE OTHERS: it is listed by its verb and its title alone, logged once.

        Args:
            actor: Who reads.
            request: Its request.
            supervised: Whether a supervisor is there to start it.

        Returns:
            Its view; ``None`` when it is listed no more, or not even what was asked can be read.
        """
        try:
            return self._view(actor, request, supervised=supervised) if self._still_said(request) else None
        except Exception:  # whatever one act holds, the others are said
            if request.uid not in self._unreadable:
                self._unreadable.add(request.uid)
                log.warning("app.acts.unreadable", uid=request.uid, exc_info=True)
        settled = request.state is RequestState.SETTLED
        if settled and (request.settled_at or 0.0) < self._clock() - SETTLED_SHOWN_S:
            return None
        try:
            act = replace(request.hand_act, confirmed={})
        except (KeyError, TypeError, ValueError):
            return None
        return ActView(
            request=request,
            act=act,
            wait_reason=None,
            end=ActEnd(ActResult.INTERRUPTED) if settled else None,
            cancellable=False,
            mine=request.asked_by == actor.account_id,
        )

    def _still_said(self, request: RunRequest) -> bool:
        """Whether an act is still listed: a day after its end, and a deletion cut short while it is left to finish.

        Args:
            request: Its request.

        Returns:
            Whether it is.
        """
        end = ActEnd.of(request)
        # FILED AGAIN SINCE, it leaves nothing to finish: it is said as any other end.
        if end is None or end.code != CUT_SHORT or end.params["filedAgain"]:
            return request.settled_at is None or request.settled_at >= self._clock() - SETTLED_SHOWN_S
        look = end.params["look"]
        if any(not listed_absent(Path(folder), Path(root)) for folder, root in look["stay"]):
            return True
        said = request.hand_act.confirmed
        try:
            with open_reader(self._index) as reader:
                held = {int(row.item_id) for row in reader.holders(said["provider"], said["provider_id"], look["kind"])}
                copies = [copy for one in look["entries"] if one in held for copy in reader.item_copies(ItemId(one))]
        except AppUnavailable:
            return True  # the library cannot be read: what is left to do is not known done
        if request.hand_act.verb is ActVerb.KEEP_FOLDER:
            # THE FOLDER KEPT IS NOTHING LEFT TO DO: only those that were to go count.
            copies = [copy for copy in copies if f"{copy.disk_label}:{copy.folder}" in look["folders"]]
        videos = sum(is_video(file.name) for copy in copies for file in copy.files)
        # MORE THAN WERE LEFT: the medium was filed again since, and there is nothing to finish.
        return 0 < videos <= end.params["videosLeft"]

    def _supervised(self) -> bool:
        """Whether a supervisor is there to start what waits."""
        lease = self._store.lease.read()
        return lease is not None and lease.supervised(self._clock())

    @requires("readQueuedActs")
    def corrections(self, actor: Actor) -> tuple[CorrectionView, ...]:
        """The corrections of filed media that wait or run: the reader's own, or every one with ``system.view``.

        Args:
            actor: Who reads.

        Returns:
            Them, the oldest ask first.
        """
        return corrections_on_their_way(
            self._store,
            self._index,
            reader=actor.account_id,
            sees_all=actor.holds(Right.SYSTEM_VIEW),
            supervised=self._supervised(),
        )

    @requires("cancelQueuedAct")
    def cancel(self, actor: Actor, uid: str) -> None:
        """Take back an act that still waits: it never runs, and the tunnel it stopped goes on.

        Args:
            actor: Who cancels.
            uid: The act.

        Raises:
            AppNotFound: ``act.unknown``.
            AppConflict: ``act.started``.
        """
        with self._store.immediate():
            request = self._runs.cancel_act(actor, RunUid(uid))
            self._let_go(actor, request)
        self._bus.emit(RunSettled(uid=request.uid, kind=RunKind.ACT, settlement=Settlement.ABANDONED))

    def say_ended(self, request: RunRequest) -> None:
        """Publish that an act's end is recorded, its request still running: what is read of it moved.

        Args:
            request: Its request.
        """
        self._bus.emit(RunProgressed(uid=request.uid, kind=RunKind.ACT))

    def wait_for_plex(self) -> None:
        """Wait until Plex was told of what the acts deleted: the worker exits after it."""
        self._deletion.wait_for_plex()

    def perform(self, request: RunRequest, begin: Callable[[], None]) -> ActEnd:
        """Run an act whose turn has come, judged again on what is there now.

        Args:
            request: Its request.
            begin: Records that the act begins: from there it is never run a second time. Called right before
                anything may be touched.

        Returns:
            What became of it.

        Raises:
            ActHeld: Something still holds what it touches: nothing was done.
        """
        act = request.hand_act
        actor = self._sessions.asker(request.asked_by)
        if actor is None:
            self._relaunch_unasked(act)
            return ActEnd(ActResult.REFUSED, RefusalCode.RIGHT_MISSING.value)
        try:
            return self._perform_letting_go(actor, request, begin)
        except AppRefusal as exc:
            if exc.code is RefusalCode.STAGING_FOLDER_GONE:  # judged as any medium that is gone
                exc = AppNotFound("The folder left the staging.", code=RefusalCode.MEDIA_NOT_FOUND)
            if _is_held(act.verb, exc):
                self._stop_at_its_turn(actor, request)
                raise ActHeld from exc
            if (
                exc.code is RefusalCode.MEDIA_NOT_FOUND
                and act.verb is not ActVerb.ENQUEUE_STAGED
                and self._staged.elsewhere(act.confirmed.get("folder_id"))
            ):
                # It is in the staging still, under a name nobody confirmed: nothing is done, and it is not said done.
                exc = AppConflict(
                    "The medium was moved since it was confirmed.", code=RefusalCode.LIBRARY_FOLDERS_CHANGED
                )
            if exc.code is RefusalCode.MEDIA_NOT_FOUND and act.verb not in _NOT_DONE_WHEN_GONE:
                # What was to go is gone already, or left the staging by hand: there is nothing left to do.
                return ActEnd(ActResult.DONE, RefusalCode.MEDIA_NOT_FOUND.value)
            if exc.code is RefusalCode.LIBRARY_CORRECTION_GONE and act.verb is ActVerb.CLOSE_CORRECTION:
                # Closed or undone on another page meanwhile: nothing is left to close.
                return ActEnd(ActResult.DONE, RefusalCode.LIBRARY_CORRECTION_GONE.value)
            if (
                exc.code is RefusalCode.MEDIA_NOT_FOUND
                and act.verb is ActVerb.ENQUEUE_STAGED
                and self._staged.already_sent(act.confirmed["folder_id"])
            ):
                # Another ask sent it meanwhile, which moved it: this one has nothing left to do.
                return ActEnd(ActResult.DONE, RefusalCode.MEDIA_NOT_FOUND.value)
            if exc.code is RefusalCode.JOURNEY_ENDED and not self._closed_unanswered(act):
                return ActEnd(ActResult.DONE, RefusalCode.JOURNEY_ENDED.value)
            log.warning("app.acts.refused_at_its_turn", uid=request.uid, verb=act.verb, code=exc.code)
            code = exc.code or RefusalCode.INTERNAL
            # A BREAKDOWN REFUSED NOTHING: it comes once the act began, maybe after files went.
            result = ActResult.INTERRUPTED if code is RefusalCode.INTERNAL else ActResult.REFUSED
            # WHY A FILE CANNOT BE RENAMED IS NOT IN THE CODE: the reason goes with it, or the end would say nothing.
            block = exc.params.get("reason") if code is RefusalCode.LIBRARY_CORRECTION_REFUSED else None
            end = ActEnd(result, code.value, {} if block is None else {"correctionBlock": block})
            with self._store.immediate():
                # Recorded with the letting go: another act taken back from here on no longer counts on this one.
                self._store.runs.record_outcome(request.uid, end.to_json())
                self._let_go(actor, request)
            return end

    def _perform_journey(self, actor: Actor, act: HandAct, begin: Callable[[], None]) -> ActEnd:
        """Do an act on a journey whose medium is filed: end it, or answer its Plex match.

        Args:
            actor: Who asked it, as the account stands now.
            act: The act.
            begin: Records that it begins.

        Returns:
            Done.

        Raises:
            AppRefusal: The journey refuses it; nothing was touched.
        """
        said = act.confirmed
        tunnel_id = TunnelId(said["journey_id"])
        begin()
        with journey_answers():
            if act.verb is ActVerb.ABANDON_JOURNEY:
                self._tunnels.abandon_filed(actor, tunnel_id)
            else:
                correct = act.verb is ActVerb.CORRECT_PLEX
                keys = [AcquisitionKey.parse(key) for key in said["identity"]] if correct else None
                self._answer_plex(actor, tunnel_id, keys, said["match"])
        return ActEnd(ActResult.DONE)

    def _closed_unanswered(self, act: HandAct) -> bool:
        """Whether a Plex answer comes to a journey closed meanwhile: its match was never made, and is not said so.

        Args:
            act: The act.

        Returns:
            Whether it does.
        """
        if act.verb not in ANSWERS_PLEX or act.tunnel_id is None:
            return False
        tunnel = self._store.tunnels.get(TunnelId(act.tunnel_id))
        return tunnel is None or tunnel.state is not TunnelState.DONE

    def _perform_letting_go(self, actor: Actor, request: RunRequest, begin: Callable[[], None]) -> ActEnd:
        """Do one act, then set going the journeys it had stopped and did not end: their files stay in the folder.

        Args:
            actor: Who asked it.
            request: Its request.
            begin: Records that it begins.

        Returns:
            What became of it.
        """
        end = self._perform(actor, request.hand_act, begin)
        if request.hand_act.verb in _MAY_LEAVE_THE_FOLDER:
            with self._store.immediate():
                # Its end with the letting go: never an act said done whose neighbour stays stopped with nothing said.
                self._store.runs.record_outcome(request.uid, end.to_json())
                self._let_go(actor, request)
        return end

    def _perform(self, actor: Actor, act: HandAct, begin: Callable[[], None]) -> ActEnd:
        """Do one act, whatever refuses it raised.

        Args:
            actor: Who asked it, as the account stands now.
            act: The act.
            begin: Records that it begins.

        Returns:
            What became of it.

        Raises:
            AppRefusal: Whatever refuses it now; nothing was touched, save under ``internal``: it failed on the way.
        """
        said = act.confirmed
        if act.verb is ActVerb.DELETE_LIBRARY:
            confirmed = ConfirmedDeletion(
                ref=parse_media_ref(said["provider"], said["provider_id"]),
                item_id=said["item_id"],
                title=act.title,
                folders=tuple(said["folders"]),
                paths=act.paths,
                fingerprint=said["fingerprint"],
            )
            begin()
            return _end_of(self._deletion.delete_confirmed(actor, confirmed))
        if act.verb is ActVerb.KEEP_FOLDER:
            begin()
            return _end_of(
                self._same_id.keep(
                    actor,
                    said["provider"],
                    said["provider_id"],
                    said["kind"],
                    keep=said["keep"],
                    seen=said["seen"],
                    wait_s=0,
                )
            )
        if act.verb is ActVerb.CORRECT_EPISODE:
            begin()
            self._corrections.correct(
                actor,
                said["file_id"],
                EpisodeTarget(
                    said["season"], said["first"], said["last"], tuple(said["show"]) if said.get("show") else None
                ),
                seen=said["seen"],
                wait_s=0,
            )
            return ActEnd(ActResult.DONE)
        if act.verb is ActVerb.UNDO_CORRECTION:
            begin()
            self._corrections.undo(actor, said["correction_id"], seen=str(said.get("seen", "")), wait_s=0)
            return ActEnd(ActResult.DONE)
        if act.verb is ActVerb.CLOSE_CORRECTION:
            begin()
            self._corrections.dismiss(actor, said["correction_id"], seen=str(said.get("seen", "")), wait_s=0)
            return ActEnd(ActResult.DONE)
        if act.verb in WAITS_FOR_THE_CHECK:
            return self._perform_journey(actor, act, begin)
        if act.verb is ActVerb.DELETE_QUARANTINED:
            begin()
            with staged_answers():
                gone = self._quarantine.delete(actor, said["entry"], seen=said["state"])
            if gone.kept is not None:
                return ActEnd(ActResult.KEPT, gone.kept.value)
            return ActEnd(ActResult.DONE, None if gone.deleted else RefusalCode.MEDIA_NOT_FOUND.value)
        if act.verb is ActVerb.RETURN_QUARANTINED:
            from personalscraper.app.tunnels.quarantine import LeftKept  # noqa: PLC0415 — the staging loads here

            begin()
            with staged_answers():
                given = self._quarantine.give_back(actor, said["entry"], seen=said["state"])
            left = {why for _, why in given.kept}
            # A FILE THE DISK REFUSED IS THE ONE TO SAY, then one with no episode left: a sheet stays by design.
            order = (LeftKept.NOT_MOVED, LeftKept.EPISODE_GONE, LeftKept.EPISODE_UNSURE, LeftKept.NAMES_ANOTHER)
            why = next((one for one in order if one in left), None)
            return ActEnd(ActResult.DONE) if why is None else ActEnd(ActResult.KEPT, why.value)
        return self._perform_staged(actor, act, begin)

    def _perform_staged(self, actor: Actor, act: HandAct, begin: Callable[[], None]) -> ActEnd:
        """Do one act on a staged medium, found where its tunnel left it.

        Args:
            actor: Who asked it.
            act: The act.
            begin: Records that it begins.

        Returns:
            What became of it.

        Raises:
            AppRefusal: Whatever refuses it now; nothing was touched, save under ``internal``: it failed on the way.
        """
        said = act.confirmed
        tunnel_id = None if act.tunnel_id is None else TunnelId(act.tunnel_id)
        # A tunnel may have renamed the videos since: their sizes say whether they are those confirmed.
        confirmed = Confirmed(
            videos=None if said["videos"] is None else tuple(StagedVideo("", size) for size in said["videos"]),
            renamed=True,
            journeys=None if said.get("journeys") is None else tuple(said["journeys"]),
        )
        with staged_answers():
            media_id = self._staged.as_shown(said["media_id"], tunnel_id)
            begin()
            if act.verb is ActVerb.DISCARD_STAGED:
                self._staged.discard(actor, media_id, confirmed, said.get("journey_id"))
            elif act.verb is ActVerb.DELETE_STAGED:
                self._staged.delete(actor, media_id, confirmed, said.get("journey_id"))
            elif act.verb is ActVerb.RECLASSIFY_STAGED:
                self._staged.reclassify(
                    actor,
                    media_id,
                    said["destination"],
                    self._decisions.dismiss_waiting_on,
                    said.get("journey_id"),
                    said.get("journeys"),
                )
            elif act.verb is ActVerb.RESTORE_RECLASSIFIED:
                back = self._staged.restore(
                    actor, media_id, self._decisions.ask_again, self._decisions.dismiss_waiting_on
                )
                if back.left:
                    # The rest stays where it was filed, another file having its place.
                    return ActEnd(ActResult.KEPT, RefusalCode.STAGING_PLACE_TAKEN.value)
            else:
                enqueued = self._staged.enqueue(actor, media_id, said["media_kind"])
                return ActEnd(ActResult.DONE, params={"decisionId": enqueued.decision_id})
        return ActEnd(ActResult.DONE)

    def _staged_act[Answer](
        self,
        actor: Actor,
        verb: ActVerb,
        media_id: str,
        said: Mapping[str, Any],
        now: Callable[[], Answer],
        confirmed: Confirmed | None = None,
    ) -> Answer | QueuedAct:
        """Try a staged medium's verb, and queue it when only somebody at work is in its way.

        Args:
            actor: Who asks.
            verb: The act.
            media_id: The medium.
            said: What the verb needs beside the medium.
            now: Runs the verb at once.
            confirmed: What a removal was confirmed on, compared before it is queued and again at its turn.

        Returns:
            The verb's answer, or the act that waits.

        Raises:
            AppRefusal: Any other refusal of the verb.
        """
        try:
            with staged_answers():
                return now()
        except AppConflict as exc:
            if not _is_held(verb, exc):
                raise
        with staged_answers():
            shown = self._staged.shown(media_id, confirmed, said.get("journey_id"))
        carrier = shown.tunnel_id
        # ONE TRANSACTION, as the letting go: the act this one finds waiting cannot be taken back, nor the stop it
        # asked withdrawn, between what is read here and the act queued.
        with self._store.immediate():
            act = HandAct(
                verb=verb,
                # A tunnel renames the folder it carries: the medium is the tunnel's, whatever its folder is called.
                target=carrier or media_id,
                title=shown.title,
                confirmed={
                    **said,
                    "media_id": media_id,
                    "folder_id": shown.folder_id,
                    "videos": None if shown.videos is None else list(shown.videos),
                    # The tunnels an act asked by hand is what stops, this one or one that waits on them
                    # already: only those does taking the last of them back set going again.
                    "stopped": sorted(
                        self._would_stop(carrier).union(
                            *(one.hand_act.confirmed.get("stopped") or () for one in self._waiting_on(carrier))
                        )
                    ),
                },
                paths=(str(shown.folder),),
                tunnel_id=carrier,
            )
            queued = self._queue(actor, act)
            self._stop(actor, carrier)
        return queued

    def _queue(self, actor: Actor, act: HandAct) -> QueuedAct:
        """Put an act in the queue, or join the same one.

        Args:
            actor: Who asks.
            act: The act.

        Returns:
            The act that waits.
        """
        asked = self._runs.ask_act(actor, act)
        log.info("app.acts.queued", uid=asked.uid, verb=act.verb, joined=asked.joined, account_id=actor.account_id)
        return QueuedAct(uid=asked.uid, joined=asked.joined)

    def _running_uids(self, tunnel_id: str | None) -> tuple[RunUid, ...]:
        """The admitted requests of a tunnel.

        Args:
            tunnel_id: The tunnel, if any.

        Returns:
            Their uids.
        """
        return tuple(
            one.uid
            for one in ([] if tunnel_id is None else self._store.runs.open_for_tunnel(tunnel_id))
            if one.state is RequestState.RUNNING
        )

    def _sharing(self, tunnel_id: str | None) -> tuple[str, ...]:
        """The tunnels on their way with a staged folder: the one an act names, and those that share it.

        ANY OF THEM FILES THE FOLDER WHOLE: an act on it stops them all, and lets them all go.

        Args:
            tunnel_id: The tunnel, if any.

        Returns:
            Them; none without a tunnel.
        """
        return () if tunnel_id is None else self._staged.sharing(TunnelId(tunnel_id))

    def _waiting_on(self, tunnel_id: str | None, *, but: RunUid | None = None) -> tuple[RunRequest, ...]:
        """The open acts that need a tunnel stopped: those on the staged medium it carries, not judged yet.

        Args:
            tunnel_id: The tunnel, if any.
            but: An act left out.

        Returns:
            Their requests.
        """
        return tuple(
            one
            for sharing in self._sharing(tunnel_id)
            for one in self._store.runs.open_acts_on(sharing)
            if one.uid != but and one.hand_act.verb not in WAITS_FOR_THE_CHECK and not _is_judged(one)
        )

    def _would_stop(self, tunnel_id: str | None) -> frozenset[str]:
        """The tunnels of a staged folder that stopping now changes something for: running, not stopped already.

        Args:
            tunnel_id: The tunnel the act names, if any.

        Returns:
            Them.
        """
        return frozenset(
            sharing
            for sharing in self._sharing(tunnel_id)
            if any(not kill_mark(self._data_dir, uid).exists() for uid in self._running_uids(sharing))
        )

    def _stop(self, actor: Actor, tunnel_id: str | None) -> None:
        """Stop the running tunnels of a staged folder at their next step: the step under way ends whole.

        Args:
            actor: Whose act stops them: the stopped journey names it.
            tunnel_id: The tunnel the act names, if any.
        """
        for sharing in self._sharing(tunnel_id):
            for uid in self._running_uids(sharing):
                mark_killed(self._data_dir, uid, by=actor.name)
                log.info("app.acts.tunnel_stops_at_its_next_step", tunnel_id=sharing, uid=uid)

    def _stop_at_its_turn(self, actor: Actor, request: RunRequest) -> None:
        """Stop the tunnels that hold a staged act at its turn, and record them as its own stops.

        One that began to run since the act was queued was never written on it: taken back, the act left that
        tunnel stopped.

        Args:
            actor: Who asked the act.
            request: The act's request, running.
        """
        act = request.hand_act
        if act.verb in WAITS_FOR_THE_CHECK or act.tunnel_id is None:
            return
        with self._store.immediate():
            stops = self._would_stop(act.tunnel_id)
            if stops:
                stopped = sorted(stops.union(act.confirmed.get("stopped") or ()))
                request.stops_also(stopped)
                self._store.runs.save(request)
            self._stop(actor, act.tunnel_id)

    def _let_go(self, actor: Actor, request: RunRequest) -> None:
        """Set going again the tunnels an act had stopped: the act does not take their medium after all.

        ANOTHER ACT THAT WAITS ON IT KEEPS IT STOPPED, or the tunnel would file the medium before that one's turn:
        the last of them lets it go. Called inside the transaction that ends the act.

        Args:
            actor: Who took the act back, or asked the one refused.
            request: The act's request.
        """
        act = request.hand_act
        if act.tunnel_id is None or not act.confirmed.get("stopped"):
            return
        # EACH FOR ITSELF: the journey this act names may have left the folder an act on its neighbour still waits for.
        for tunnel_id in act.confirmed["stopped"]:
            if not self._waiting_on(tunnel_id, but=request.uid):
                self._set_going(actor, tunnel_id)

    def _set_going(self, actor: Actor, tunnel_id: str) -> None:
        """Set one stopped tunnel going again, whether it read its stop or not.

        Args:
            actor: Who took the act back, or asked the one refused.
            tunnel_id: The tunnel.
        """
        for uid in self._running_uids(tunnel_id):
            # A stop not read yet: the tunnel never knows of it.
            kill_mark(self._data_dir, uid).unlink(missing_ok=True)
        tunnel = self._store.tunnels.get(TunnelId(tunnel_id))
        if (
            tunnel is None
            or tunnel.state is not TunnelState.BLOCKED
            or tunnel.block_reason is not BlockReason.STEP_ERROR
            or tunnel.block_details.get("error") != _STOPPED
        ):
            return
        try:
            self._tunnels.resume(actor, tunnel.id, trigger=RunTrigger.WEB)
        except AppRefusal:
            # Who took it back may no longer pilot the pipeline: the tunnel waits in « À traiter », « Continuer » on it.
            log.warning("app.acts.tunnel_not_resumed", tunnel_id=tunnel.id, exc_info=True)

    def _relaunch_unasked(self, act: HandAct) -> None:
        """Say that the tunnel an act had stopped stays stopped: nobody is left to set it going.

        Args:
            act: The act of an account that is gone.
        """
        if act.confirmed.get("stopped"):
            log.warning("app.acts.tunnel_left_stopped", tunnel_id=act.tunnel_id, verb=act.verb)

    def _view(self, actor: Actor, request: RunRequest, *, supervised: bool) -> ActView:
        """One act as the reader sees it.

        Args:
            actor: Who reads.
            request: Its request.
            supervised: Whether a supervisor is there to start it.

        Returns:
            The view.
        """
        waits = request.state is RequestState.QUEUED
        reason = None
        if waits:
            reason = request.wait_reason if supervised else WaitReason.SUPERVISOR_ABSENT
        mine = request.asked_by == actor.account_id
        may = not actor.ceiling.read_only and (mine or actor.holds(Right.PIPELINE_CONTROL))
        return ActView(
            request=request,
            act=request.hand_act,
            wait_reason=reason,
            end=ActEnd.of(request),
            cancellable=waits and may,
            mine=mine,
        )


def _is_held(verb: ActVerb, refusal: AppRefusal) -> bool:
    """Whether a refusal only says somebody is at work on what an act touches: the act waits.

    Args:
        verb: The act.
        refusal: The refusal.

    Returns:
        Whether it does.
    """
    return refusal.code in _HELD or (verb in _MOVES_THE_FOLDER and refusal.code is RefusalCode.STAGING_IN_TUNNEL)


def _is_judged(request: RunRequest) -> bool:
    """Whether it is said what became of an act, its request not settled yet: it needs nothing any more.

    Args:
        request: Its request.

    Returns:
        Whether it is.
    """
    end = ActEnd.of(request)
    return end is not None and end.said


def _is_over(request: RunRequest) -> bool:
    """Whether an act has ended for whoever asked it: settled, or its end said.

    Args:
        request: Its request.

    Returns:
        Whether it has.
    """
    return request.state is RequestState.SETTLED or _is_judged(request)


def _end_of(deletion: MediaDeletion) -> ActEnd:
    """What became of a deletion, for its outcome.

    Args:
        deletion: What it did to its medium.

    Returns:
        ``done`` when the medium went, else ``kept`` and why, with what of it is gone all the same.
    """
    reason = deletion.kept_reason
    follows = {"plexFollows": True} if deletion.plex is PlexOutcome.FOLLOWING else {}
    if reason is None:
        return ActEnd(ActResult.DONE, params=follows)
    params: dict[str, Any] = {
        **follows,
        "foldersDeleted": deletion.folders_deleted,
        "foldersPartlyDeleted": deletion.folders_partial,
    }
    if reason is KeptReason.SEED_OWED and deletion.owed_until is not None:
        params["owedUntil"] = deletion.owed_until
    if reason is KeptReason.SEED_RULES_UNWRITTEN and deletion.rules_unwritten_tracker is not None:
        params["tracker"] = deletion.rules_unwritten_tracker
    return ActEnd(ActResult.KEPT, KeptReason(reason).value, params)


__all__ = ["ActHeld", "ActView", "HandActs", "QuarantinedAnswer", "QueuedAct", "QueuedDeletion"]
