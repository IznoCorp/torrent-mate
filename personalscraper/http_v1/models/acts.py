"""The ``acts`` bodies: an act asked by hand that waits its turn, and what became of it."""

from __future__ import annotations

from typing import Annotated, Final, Literal, get_args

from pydantic import Field, WithJsonSchema

from personalscraper.app.acts.corrections import CorrectionView
from personalscraper.app.acts.service import ActView, QueuedAct
from personalscraper.app.errors import RefusalCode
from personalscraper.app.supervisor.act_end import ActEnd, ActResult
from personalscraper.app.supervisor.model import ActVerb, RequestState, WaitReason
from personalscraper.http_v1.contract import ContractModel
from personalscraper.http_v1.models.library import MediaRefModel
from personalscraper.http_v1.models.off_catalogue import BlockOrNone

_Epoch = Annotated[float, Field(description="epoch seconds")]
_Outcome = Literal["done", "kept", "refused", "interrupted"]

#: The contract lists ``null`` among these two enums' members; a generated ``anyOf`` would not.
_OutcomeOrNone = Annotated[
    _Outcome | None,
    WithJsonSchema({"type": ["string", "null"], "enum": [*get_args(_Outcome), None]}),
]
_WaitReasonOrNone = Annotated[
    WaitReason | None,
    WithJsonSchema({"type": ["string", "null"], "enum": [*(reason.value for reason in WaitReason), None]}),
]
#: What a line of the list was asked: an act, or a filed medium's correction, which its journey does.
_CORRECTION: Final = "correct_identity"
_Verb = Annotated[
    ActVerb | Literal["correct_identity"],
    WithJsonSchema({"type": "string", "enum": [*(verb.value for verb in ActVerb), _CORRECTION]}),
]


class ActQueued(ContractModel):
    """The 202 of an act something holds: it waits its turn.

    Attributes:
        act: The act, as ``readQueuedActs`` lists it and ``cancelQueuedAct`` takes it back.
    """

    act: str

    @classmethod
    def of(cls, queued: QueuedAct) -> ActQueued:
        """Map a queued act.

        Args:
            queued: The service's answer.

        Returns:
            The body.
        """
        return cls(act=queued.uid)


class QueuedActModel(ContractModel):
    """One act asked by hand that waited its turn.

    Attributes:
        uid: What names it.
        verb: What was asked; ``correct_identity`` is « Corriger » or « Identifier » on a library folder, which leaves
            the list once done: its journey says how it ended.
        title: The medium.
        state: ``queued`` while it waits, ``running``, then ``settled``.
        asked_at: When it was asked.
        settled_at: When it ended; ``None`` before.
        wait_reason: Why it still waits; ``None`` once started, and until the supervisor said it.
        outcome: What became of it: ``done``; ``kept``, the medium was not deleted; ``refused``, it was no longer what
            was confirmed, nothing was touched; ``interrupted``, it began and its end is not known, or it failed on
            the way. ``None`` before.
        reason: Why it was kept (a ``LibraryDeletion`` reason) or refused (a refusal's code); on ``interrupted``,
            ``internal`` when it failed on the way, ``library.deletion_cut_short`` for a deletion whose process
            stopped with something of what was to go still there, ``library.deletion_unproven`` for one whose process
            stopped before it said its end, when the journal and the disks do not both show it whole; on ``done``, a
            code when there was nothing left to do. ``None`` otherwise.
        correction_block: On ``library.correction_refused``, why the file cannot be renamed, as its preview says it.
        owed_until: On ``seed_owed``, when the seeding is met.
        tracker: On ``seed_rules_unwritten``, the tracker.
        folders_deleted: On ``kept``, how many of its folders went all the same.
        folders_partly_deleted: On ``kept``, how many of its folders are still there with part of their files gone.
        videos_left: On ``library.deletion_cut_short``, how many of the videos that were to go are still there, none
            when only ``folders_left`` are; ``None`` otherwise.
        videos_before: On the same, how many there were.
        folders_left: On the same, the folders that stay with files the application does not delete, each named
            ``<disk>:<category>/<media folder>``; empty otherwise.
        folder_kept: On the same, for a ``keep_folder``, the folder kept, named so; ``None`` otherwise.
        filed_again: On the same, whether files came in those folders since: deleting them again would take them too.
        plex_follows: Whether folders went that Plex is told of apart, after the act ended.
        ref: The library medium it acts on; ``None`` for any other act.
        folder: The library folder a ``correct_identity`` writes in; ``None`` for any other act.
        entry: The entry of the quarantine it deletes or gives back; ``None`` for any other act.
        media_id: The staged medium it acts on, as it was when asked; ``None`` for any other act.
        journey_id: The journey it ends, or that carries its staged medium; ``None`` when none does.
        decision_id: The decision an ``enqueue_staged`` filed.
        cancellable: Whether the reader may take it back now.
        mine: Whether the reader asked it.
    """

    uid: str
    verb: _Verb
    title: str
    state: RequestState
    asked_at: _Epoch
    settled_at: _Epoch | None
    wait_reason: _WaitReasonOrNone
    outcome: _OutcomeOrNone
    reason: str | None
    correction_block: BlockOrNone
    owed_until: _Epoch | None
    tracker: str | None
    folders_deleted: int
    folders_partly_deleted: int
    videos_left: int | None
    videos_before: int | None
    folders_left: list[str]
    folder_kept: str | None
    filed_again: bool
    plex_follows: bool
    ref: MediaRefModel | None
    folder: str | None
    entry: str | None
    media_id: str | None
    journey_id: str | None
    decision_id: str | None
    cancellable: bool
    mine: bool

    @classmethod
    def from_view(cls, view: ActView) -> QueuedActModel:
        """Map one act.

        Args:
            view: The service's view.

        Returns:
            The body.
        """
        request, act = view.request, view.act
        said = act.confirmed
        # ITS END SAID, it is over: its request runs on only to tell Plex.
        settled = request.state is RequestState.SETTLED or (view.end is not None and view.end.said)
        end = view.end if settled else None
        params = {} if end is None else end.params
        provider, provider_id = said.get("provider"), said.get("provider_id")
        ref = None
        if provider is not None and provider_id is not None:
            ref = MediaRefModel(provider=provider, provider_id=provider_id)
        reason = None if end is None else end.code
        if settled and end is None:
            # A worker that ended before it could say anything did nothing: its failure is the server's.
            reason = RefusalCode.INTERNAL.value
        return cls(
            uid=request.uid,
            verb=act.verb,
            title=act.title,
            state=RequestState.SETTLED if settled else request.state,
            asked_at=request.asked_at,
            settled_at=(end.ended_at if end is not None else None) or request.settled_at,
            wait_reason=view.wait_reason,
            outcome=_outcome(end) if settled else None,
            reason=reason,
            correction_block=params.get("correctionBlock"),
            owed_until=params.get("owedUntil"),
            tracker=params.get("tracker"),
            folders_deleted=params.get("foldersDeleted", 0),
            folders_partly_deleted=params.get("foldersPartlyDeleted", 0),
            videos_left=params.get("videosLeft"),
            videos_before=params.get("videosBefore"),
            folders_left=params.get("foldersLeft", []),
            folder_kept=params.get("folderKept"),
            filed_again=params.get("filedAgain", False),
            plex_follows=params.get("plexFollows", False),
            ref=ref,
            folder=None,
            entry=said.get("entry"),
            media_id=said.get("media_id"),
            journey_id=act.tunnel_id,
            decision_id=params.get("decisionId"),
            cancellable=view.cancellable,
            mine=view.mine,
        )

    @classmethod
    def from_correction(cls, view: CorrectionView) -> QueuedActModel:
        """Map one correction of a filed medium that waits or runs.

        Args:
            view: The service's view.

        Returns:
            The body: it is taken back from its medium's page, never from the list.
        """
        return cls(
            uid=view.uid,
            verb=_CORRECTION,
            title=view.title,
            state=RequestState.RUNNING if view.running else RequestState.QUEUED,
            asked_at=view.asked_at,
            settled_at=None,
            wait_reason=view.wait_reason,
            outcome=None,
            reason=None,
            correction_block=None,
            owed_until=None,
            tracker=None,
            folders_deleted=0,
            folders_partly_deleted=0,
            videos_left=None,
            videos_before=None,
            folders_left=[],
            folder_kept=None,
            filed_again=False,
            plex_follows=False,
            ref=None if view.ref is None else MediaRefModel(provider=view.ref[0], provider_id=view.ref[1]),
            folder=view.folder,
            entry=None,
            media_id=None,
            journey_id=None,
            decision_id=None,
            cancellable=False,
            mine=view.mine,
        )


def _outcome(end: ActEnd | None) -> _Outcome:
    """What became of a settled act.

    Args:
        end: What its worker said last; ``None`` when it said nothing.

    Returns:
        The outcome: an act that began and never said how it ended is interrupted, as is one that failed on the way.
    """
    if end is None or end.result is ActResult.REFUSED:
        return "refused"
    if end.result in (ActResult.STARTED, ActResult.INTERRUPTED):
        return "interrupted"
    return "done" if end.result is ActResult.DONE else "kept"


class QueuedActs(ContractModel):
    """``readQueuedActs``'s answer.

    Attributes:
        acts: The acts that wait or run, the oldest ask first, then those ended in the last day, the latest first.
    """

    acts: list[QueuedActModel]

    @classmethod
    def of(cls, acts: list[QueuedActModel]) -> QueuedActs:
        """List them in the order they are read.

        Args:
            acts: The acts, those ended already in their order.

        Returns:
            The body.
        """
        still = [one for one in acts if one.state is not RequestState.SETTLED]
        ended = [one for one in acts if one.state is RequestState.SETTLED]
        return cls(acts=[*sorted(still, key=lambda one: one.asked_at), *ended])
