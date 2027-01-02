"""``TunnelService``: start, resume, requeue, rescrape, abandon and check a tunnel (K4b DESIGN § 2.1, § 2.3).

A closure is said until somebody it concerns marks it seen (BK5; one mark for everybody since 2026-12-30):
:meth:`TunnelService.dismiss_closure` records who and when, which the queue's cards read.

Each act moves the tunnel by its own rules (:class:`~personalscraper.app.tunnels.model.Tunnel`) and
asks its run in the supervisor's queue, in ONE ``BEGIN IMMEDIATE`` transaction: the tunnel and its
request are never seen apart. An ask for a tunnel already queued or running JOINS that request (the
only refusal § 6 allows is the duplicate, answered as a join): the request that runs it reads the
tunnel as the ask left it. A rescrape is a duplicate of a rescrape only: over a start or a resume it
is never lost in a join. A move the tunnel's state does not allow raises
:class:`~personalscraper.app.tunnels.model.IllegalMove`; an unknown tunnel :class:`TunnelNotFound` —
their wire answers are the route phases'.

Each move is announced once its transaction commits, never for a refused one (E4): ``TunnelQueued``
when a tunnel is opened, ``TunnelResumed`` when a block is lifted, ``TunnelDone`` when it is
abandoned or its Plex match confirmed; a join moves nothing and announces nothing.

The Plex match a tunnel waits on (DESIGN § 2.11) is answered by :meth:`TunnelService.resolve_plex`:
confirmed, the tunnel is done; corrected, Plex is re-matched with the held identity's one candidate —
over the network, outside any transaction — and the check asked again. Another identity than the held
one is refused: its check could never pass (a filed medium's new identity is another tunnel, O-11).
A folder Plex showed no item for has no match to confirm; its correction looks the item up again, and
:meth:`TunnelService.requeue` checks it again. A correction Plex cannot take raises
:class:`PlexCorrectionRefused`, the block kept. A tunnel waiting inside that check is asked again by
the lift watch (:meth:`TunnelService.recheck`). A filed tunnel is never rescraped: its medium left
the staging, and the rescrape is refused :class:`~personalscraper.app.tunnels.model.MediumFiled`, its
Plex block kept.

A decision settles a tunnel's scrape (DESIGN § 2.10): its resolve sends the tunnel on
(:meth:`TunnelService.settle_identity`), its inverse takes that back while the scrape has not begun
(:meth:`TunnelService.withhold_identity`, ruling O-14 A), and « Corriger » on a filed medium opens a
tunnel that scrapes its library folder in place (:meth:`TunnelService.correct_in_place`, ruling O-11 A).

Nothing here asks a tunnel on its own: the arrivals (P8) start them, the lift watch (P9) resumes
them, and with ``pipeline.tunnels.enabled`` false the supervisor admits none.
"""

from __future__ import annotations

import time
import unicodedata
from collections.abc import Callable, Collection, Mapping, Sequence
from contextlib import suppress
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Protocol

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.authorise import requires
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.accounts.rights import Right
from personalscraper.app.acquisition.model import AcquisitionKey
from personalscraper.app.errors import AppBadRequest, AppConflict, AppForbidden, RefusalCode
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.model import (
    RequestState,
    RunKind,
    RunRequest,
    RunTrigger,
    TunnelAction,
    TunnelJob,
)
from personalscraper.app.supervisor.service import ANSWERS, RequesterLookup, RunAsked
from personalscraper.app.tunnels.blocks import is_folder_lost, is_no_medium, stopped_on_archives, waits_for_its_size
from personalscraper.app.tunnels.closures import held_folder
from personalscraper.app.tunnels.events import (
    TunnelBlocked,
    TunnelClosed,
    TunnelClosureSeen,
    TunnelDone,
    TunnelQueued,
    TunnelResumed,
    identity_of,
)
from personalscraper.app.tunnels.model import (
    ENDED_STATES,
    MOVING_STATES,
    BlockReason,
    ClosureReason,
    IllegalMove,
    MediumFiled,
    Resumes,
    Rung,
    RungState,
    Tunnel,
    TunnelId,
    TunnelState,
)
from personalscraper.app.tunnels.plex import (
    CAUSE_NO_SECTION,
    CAUSE_NOT_FOUND,
    CAUSE_UNRECOGNISED,
    DETAIL_CAUSE,
    DETAIL_HELD_KEY,
    DETAIL_RATING_KEY,
    find_filed_item,
    held_keys,
)
from personalscraper.app.tunnels.plex_wait import DETAIL_MATCH_SENT, judged
from personalscraper.app.tunnels.real_audio import (
    AudioAnswer,
    answer_details,
    awaits_audio,
    may_keep,
    may_leave,
    may_look_again,
)
from personalscraper.app.tunnels.staged_contents import same_stop
from personalscraper.app.tunnels.typed_year import (
    FIRST_FILM_YEAR,
    awaits_year,
    correct_year,
    correctable_year,
    former_years,
    year_details,
)
from personalscraper.conf.environment import is_sandboxed
from personalscraper.conf.sandbox_guard import under_own_root
from personalscraper.core.event_bus import EventBus
from personalscraper.logger import get_logger
from personalscraper.verify.film_year import film_year

if TYPE_CHECKING:
    from personalscraper.api.plex import PlexClient

__all__ = [
    "AudioNotAwaited",
    "ClosureNotDue",
    "JourneyEnded",
    "JourneyFiled",
    "JourneyNotFiled",
    "JourneyRunning",
    "MediumFiling",
    "NotAtPlexMatch",
    "NothingToConfirm",
    "PlexCorrectionRefused",
    "PlexMatchChanged",
    "TunnelNotFound",
    "TunnelService",
    "YearNotAwaited",
    "climbs",
    "is_filing",
    "runs",
    "scrape_begun",
]

log = get_logger("app.tunnels.service")


#: The rungs in the order a tunnel climbs them.
_LADDER: Final = tuple(Rung)

#: The scrape's place on the ladder: the rung a decision settles.
_SCRAPE_AT: Final = _LADDER.index(Rung.SCRAPE)


def _resumed_untouched(tunnel: Tunnel) -> bool:
    """Say whether a queued tunnel can be put back under the block its last resume lifted.

    Args:
        tunnel: The tunnel, queued.

    Returns:
        Whether :meth:`~personalscraper.app.tunnels.model.Tunnel.unresume` takes it.
    """
    probe = replace(tunnel, rungs=list(tunnel.rungs), blocks=list(tunnel.blocks), block_details={})
    try:
        probe.unresume(tunnel.updated_at)
    except IllegalMove:
        return False
    return True


def runs(tunnel: Tunnel, requests: Sequence[RunRequest]) -> bool:
    """Say whether a tunnel runs: its state, or one of its open requests admitted.

    Args:
        tunnel: The tunnel.
        requests: Its open requests.

    Returns:
        Whether a worker is on it.
    """
    return tunnel.state is TunnelState.RUNNING or any(request.state is RequestState.RUNNING for request in requests)


def _not_to_act_on() -> AppForbidden:
    """The refusal of an act on a tunnel of a medium others asked for; it tells nothing of the tunnel.

    Returns:
        ``right.missing``, naming ``acquisition.pilot.any``.
    """
    return AppForbidden(
        "The signed-in account may not act on this tunnel.",
        code=RefusalCode.RIGHT_MISSING,
        params={"rights": [Right.ACQUISITION_PILOT_ANY.value]},
    )


def climbs(tunnel: Tunnel, requests: Sequence[RunRequest]) -> bool:
    """Say whether a worker is on a tunnel now.

    A journey the pause stopped before its next rung keeps the state of a run, its request back in the queue:
    :func:`runs` says it runs, and nothing of it moves until the request is admitted again.

    Args:
        tunnel: The tunnel.
        requests: Its open requests.

    Returns:
        Whether one is; a run with no request to tell is taken for one.
    """
    if any(request.state is RequestState.RUNNING for request in requests):
        return True
    return tunnel.state is TunnelState.RUNNING and not requests


def is_filing(tunnel: Tunnel) -> bool:
    """Say whether a tunnel is inside its dispatch, its medium not filed yet: no correction reaches it.

    The run looks at the folder's decision for the last time in there, before it copies. What is written
    after that look would be lost, and nothing says from outside whether it was taken.

    Args:
        tunnel: The tunnel.

    Returns:
        Whether it is.
    """
    return tunnel.state is TunnelState.RUNNING and tunnel.rung is Rung.DISPATCH and not tunnel.filed


def scrape_begun(tunnel: Tunnel, requests: Sequence[RunRequest]) -> bool:
    """Say whether a tunnel's scrape began since its decision's resolve (the window of O-14 A closed).

    Args:
        tunnel: The tunnel.
        requests: Its open requests.

    Returns:
        Whether it or its request runs, or it is past its scrape, or on its scrape and not queued there.
    """
    at = None if tunnel.rung is None else _LADDER.index(tunnel.rung)
    return (
        runs(tunnel, requests)
        or (at is not None and at > _SCRAPE_AT)
        or (at == _SCRAPE_AT and tunnel.state is not TunnelState.QUEUED)
    )


def _past_scrape(tunnel: Tunnel) -> bool:
    """Say whether a tunnel passed its scrape: on a later rung, or on the scrape with its stay left done.

    Args:
        tunnel: The tunnel.

    Returns:
        Whether its scrape is behind it.
    """
    if tunnel.rung is None:
        return False
    at = _LADDER.index(tunnel.rung)
    last = tunnel.rungs[-1] if tunnel.rungs else None
    left_done = last is not None and last.rung is Rung.SCRAPE and last.state is RungState.DONE
    return at > _SCRAPE_AT or (at == _SCRAPE_AT and left_done)


class MediumFiling(AppConflict):
    """The medium is being filed: a correction would reach neither the staging nor the library."""

    def __init__(self, tunnel_id: TunnelId) -> None:
        """Name it.

        Args:
            tunnel_id: The tunnel filing it.
        """
        super().__init__(f"tunnel {tunnel_id} is filing its medium", code=RefusalCode.DECISION_FILING)


class TunnelNotFound(LookupError):
    """No tunnel has the id asked."""


class JourneyEnded(IllegalMove):
    """The tunnel has ended, closed or done: no act moves it again."""


class JourneyFiled(MediumFiled):
    """A rescrape of a tunnel whose medium is filed: it left the staging (the model's :class:`MediumFiled`)."""


class JourneyRunning(IllegalMove):
    """An abandon of a tunnel a worker is on: its worker, or its request admitted."""


class YearNotAwaited(IllegalMove):
    """A year typed for a tunnel that waits on none: another cause blocks it, or it is on its way."""


class AudioNotAwaited(IllegalMove):
    """An answer about the audio of a tunnel that asks nothing of it, or a choice its question does not offer."""


class JourneyNotFiled(IllegalMove):
    """An abandon of a filed journey asked of a tunnel whose medium is still in the staging."""


class NotAtPlexMatch(IllegalMove):
    """An answer to a Plex match the tunnel does not wait on."""


class PlexMatchChanged(IllegalMove):
    """A confirmation, at its turn, of a match that is no longer the one it was given on."""


class NothingToConfirm(IllegalMove):
    """A confirmation of a folder Plex showed no item for: there is no match to confirm."""


class ClosureNotDue(IllegalMove):
    """A closure marked seen on a tunnel that is not closed."""


class PlexCorrectionRefused(AppConflict):
    """Plex cannot take a correction: nothing was applied, the tunnel stays blocked on its match.

    A 409 whose code is the cause's own: ``plex_correction.<reason>``.

    Attributes:
        reason: ``identity_not_held`` (another identity than the one held), ``no_match`` (Plex holds
            no item to correct), ``plex_unreachable``, ``no_candidate``, ``ambiguous`` (the identity
            resolves to several) or ``match_refused``.
    """

    def __init__(self, reason: str) -> None:
        """Hold why.

        Args:
            reason: Why.
        """
        super().__init__(f"Plex correction refused: {reason}", code=RefusalCode(f"plex_correction.{reason}"))
        self.reason = reason


class ReleasesAgain(Protocol):
    """The requests a release given up leaves waiting; :class:`~personalscraper.app.tunnels.facts.AcquireRequests`."""

    def seek_another(self, wanted_id: int, info_hash: str) -> bool:
        """Put a request back to the search, the release it holds excluded.

        Args:
            wanted_id: The request.
            info_hash: The release given up.

        Returns:
            Whether it is searched again.
        """
        ...

    def standing(self, wanted_id: int, info_hash: str) -> dict[str, Any] | None:
        """Read how a request holds a release about to be given up.

        Args:
            wanted_id: The request.
            info_hash: The release.

        Returns:
            Plain values; ``None`` when it does not hold it.
        """
        ...

    def stand_again(self, wanted_id: int, before: Mapping[str, Any]) -> bool:
        """Put a request back as it stood before its release was given up.

        Args:
            wanted_id: The request.
            before: What :meth:`standing` read.

        Returns:
            Whether it holds that release again.
        """
        ...


class TunnelService:
    """Moves tunnels and asks their runs of the supervisor."""

    def __init__(
        self,
        *,
        store: AppStore,
        event_bus: EventBus,
        clock: Callable[[], float] = time.time,
        requesters: RequesterLookup | None = None,
        plex: PlexClient | None = None,
        requests: ReleasesAgain | None = None,
    ) -> None:
        """Build the service; nothing is opened until the first call.

        Args:
            store: The environment's ``app.db`` (the tunnels and the queue).
            event_bus: Where the tunnels' moves are announced.
            clock: The epoch clock.
            requesters: Who asked for a follow, to judge whether a tunnel is the actor's own; ``None``
                knows nobody, so only ``acquisition.pilot.any`` relaunches a tunnel by hand.
            plex: The Plex server a correction is sent to; ``None`` without a ``PLEX_TOKEN``, where
                every correction is refused.
            requests: Puts back to the search the request of a release given up; ``None`` puts none back.
        """
        self._requests = requests
        self._store = store
        self._bus = event_bus
        self._clock = clock
        self._requesters = requesters
        self._plex = plex

    @requires("runPipeline")
    def start(self, actor: Actor, tunnel: Tunnel, *, trigger: RunTrigger = RunTrigger.SYSTEM) -> RunAsked:
        """Open a tunnel and ask its run; a tunnel already stored is only asked again (a join, if on its way).

        Args:
            actor: Who asks: the arrivals, as the system.
            tunnel: The new tunnel, queued.
            trigger: What the ask comes from.

        Returns:
            The request answering the ask.

        Raises:
            IllegalMove: The tunnel stored under that id has ended.
            AppForbidden: ``right.missing``, ``instance.forbidden_write`` or ``instance.read_only``.
        """
        with self._store.immediate():
            stored = self._store.tunnels.get(tunnel.id)
            opened = stored is None
            if stored is None:
                self._store.tunnels.save(tunnel)
                stored = tunnel
            if stored.state not in MOVING_STATES:
                raise IllegalMove(f"start of tunnel {tunnel.id} refused: it is {stored.state}")
            answer = self._ask(actor, stored.id, TunnelAction.START, trigger)
        if opened:
            self._bus.emit(TunnelQueued(**identity_of(stored)))
        return answer

    @requires("runPipeline")
    def resume(self, actor: Actor, tunnel_id: TunnelId, *, trigger: RunTrigger = RunTrigger.SYSTEM) -> RunAsked:
        """Lift a tunnel's block and ask it to climb on from its rung (the lift watch's act, and the resolve's).

        Args:
            actor: Who asks.
            tunnel_id: The tunnel.
            trigger: What the ask comes from.

        Returns:
            The request answering the ask; a join when the tunnel is already queued or running.

        Raises:
            TunnelNotFound: No such tunnel.
            JourneyEnded: The tunnel has ended (closed or done).
            AppForbidden: ``right.missing``, ``instance.forbidden_write`` or ``instance.read_only``.
        """
        return self._relaunch(actor, tunnel_id, TunnelAction.RESUME, trigger)

    @requires("runPipeline")
    def lift(self, actor: Actor, seen: Tunnel) -> RunAsked | None:
        """Resume a tunnel on the block the lift watch probed, and on no other (the lift watch's act).

        The watch reads the blocked tunnels, then probes, which can wait out a dead service's
        timeouts: meanwhile the tunnel may have been resumed by hand, run and blocked again. Under
        one transaction, the stored block is compared to the one seen — its cause, its time, still
        ``resumes`` auto, or waiting for a video to be whole — and the tunnel resumed only when they are the same block.

        Args:
            actor: Who asks: the lift watch, as the system.
            seen: The tunnel as the watch read it before its probes.

        Returns:
            The request answering the ask; ``None`` when the tunnel no longer holds that block
            (nothing is resumed nor asked).

        Raises:
            TunnelNotFound: No such tunnel.
            AppForbidden: ``right.missing``, ``instance.forbidden_write`` or ``instance.read_only``.
        """
        with self._store.immediate():
            tunnel = self._read(seen.id)
            same = (
                tunnel.state is TunnelState.BLOCKED
                and tunnel.block_reason is seen.block_reason
                and tunnel.blocked_since == seen.blocked_since
                and (tunnel.resumes is Resumes.AUTO or waits_for_its_size(tunnel))
            )
            if not same:
                log.info(
                    "app.tunnels.lift_stale",
                    tunnel_id=seen.id,
                    probed=seen.block_reason,
                    held=tunnel.block_reason,
                    state=tunnel.state,
                )
                return None
            lifted = tunnel.block_reason
            tunnel.resume(int(self._clock()))
            self._store.tunnels.save(tunnel)
            answer = self._ask(actor, seen.id, TunnelAction.RESUME, RunTrigger.SYSTEM, behind_running=True)
        assert lifted is not None  # the block compared equal to the one seen, a cause of its own
        self._bus.emit(TunnelResumed(**identity_of(tunnel), reason=lifted))
        return answer

    @requires("requeueJourney")
    def requeue(self, actor: Actor, tunnel_id: TunnelId, take_up: Callable[[Tunnel], bool] | None = None) -> RunAsked:
        """Relaunch a tunnel by hand, from the rung it stopped on.

        One whose folder a person left as it is (« Laisser tel quel ») is taken up again first: its
        card offers the act, and it is no ended journey until the folder leaves the staging.

        Args:
            actor: Who asks; the tunnel must be its own (a requester of its follow) or it holds
                ``acquisition.pilot.any``.
            tunnel_id: The tunnel.
            take_up: Takes up a folder set aside, its decision with it (``DecisionService.take_up``).

        Returns:
            The request answering the ask.

        Raises:
            TunnelNotFound: No such tunnel.
            JourneyEnded: The tunnel has ended.
            AppForbidden: ``right.missing`` (``acquisition.pilot.any`` for a tunnel not its own),
                before anything moves.
        """
        self._authorise_target(actor, tunnel_id)
        tunnel = self._read(tunnel_id)
        taken_up = tunnel.set_aside and take_up is not None and take_up(tunnel)
        stopped_alike = self._stopped_alike(actor, tunnel)
        answer = self._relaunch(actor, tunnel_id, TunnelAction.RESUME, RunTrigger.WEB)
        for other in self.waiting_beside(tunnel) if taken_up else stopped_alike:
            self._relaunch(actor, other, TunnelAction.RESUME, RunTrigger.WEB)
        return answer

    @requires("setJourneyYear")
    def set_year(self, actor: Actor, tunnel_id: TunnelId, year: int) -> RunAsked:
        """Keep the year a person typed for a film no source dates, and send the film on from its verification.

        Typed again while the film is in the staging and no worker is on it, it corrects the one typed before.

        Args:
            actor: Who asks; as for :meth:`requeue`.
            tunnel_id: The tunnel.
            year: The film's year.

        Returns:
            The request answering the ask.

        Raises:
            TunnelNotFound: No such tunnel.
            JourneyEnded: The tunnel has ended.
            YearNotAwaited: It waits on no year, and none typed can be corrected: this one would be dropped in
                silence.
            AppBadRequest: ``request.invalid`` naming ``year``, before the first film or after next year.
            AppForbidden: ``right.missing`` for a tunnel not its own, before anything moves.
        """
        self._authorise_target(actor, tunnel_id)
        if not FIRST_FILM_YEAR <= year <= datetime.fromtimestamp(self._clock(), UTC).year + 1:
            raise AppBadRequest(
                "No film is of that year.", code=RefusalCode.REQUEST_INVALID, params={"fields": ["year"]}
            )
        tunnel = self._read(tunnel_id)
        if correctable_year(tunnel) is not None:
            return self._correct_year(actor, tunnel, year)
        stopped_alike = self._stopped_alike(actor, tunnel)
        answer = self._keep_year(actor, tunnel_id, year)
        for other in stopped_alike:  # another release of the film, on the same folder: one card asked for them all
            with suppress(JourneyEnded, YearNotAwaited):  # it moved meanwhile: it waits on this year no more
                self._keep_year(actor, other, year)
        return answer

    @requires("answerJourneyAudio")
    def answer_audio(self, actor: Actor, tunnel_id: TunnelId, answer: AudioAnswer) -> RunAsked:
        """Keep a person's answer about files without the audio asked, and send the journey on.

        Its verification does what is answered, under the medium's lock: the files go on, or they are set aside and the
        request goes back to the search without this release, a search of it asked at once in the actor's name; or the
        broken episodes of a pack alone are set aside, and its others go on.

        Args:
            actor: Who asks; as for :meth:`requeue`.
            tunnel_id: The tunnel.
            answer: What is answered.

        Returns:
            The request answering the ask.

        Raises:
            TunnelNotFound: No such tunnel.
            JourneyEnded: The tunnel has ended.
            AudioNotAwaited: It waits on no such answer, or its question does not offer that one.
            AppForbidden: ``right.missing`` for a tunnel not its own, before anything moves.
        """
        self._authorise_target(actor, tunnel_id)
        with self._store.immediate():
            tunnel = self._read(tunnel_id)
            if tunnel.state in ENDED_STATES:
                raise JourneyEnded(f"audio of tunnel {tunnel_id} refused: it is {tunnel.state}")
            offered = {
                AudioAnswer.KEEP: may_keep,
                AudioAnswer.REPLACE: may_look_again,
                AudioAnswer.LEAVE: may_leave,
            }
            if not awaits_audio(tunnel) or not offered[answer](tunnel):
                raise AudioNotAwaited(f"audio of tunnel {tunnel_id} refused: it waits on no such answer")
            # KEPT IN THE BLOCK THE RESUME LIFTS: the trace of the answer beside the question.
            tunnel.block_details = {**tunnel.block_details, **answer_details(answer, str(actor.account_id))}
            tunnel.resume(int(self._clock()))
            self._store.tunnels.save(tunnel)
            asked = self._ask(actor, tunnel_id, TunnelAction.RESUME, RunTrigger.WEB, behind_running=True)
        self._bus.emit(TunnelResumed(**identity_of(tunnel), reason=BlockReason.STEP_ERROR))
        return asked

    def _correct_year(self, actor: Actor, tunnel: Tunnel, year: int) -> RunAsked:
        """Correct the year typed for a film, on every release of its folder the actor may act on, and verify it again.

        Args:
            actor: Who asks, authorised.
            tunnel: The tunnel its card stands for.
            year: The right year, checked.

        Returns:
            The request answering the ask.

        Raises:
            YearNotAwaited: A worker is on one of them, or a source has dated the film since: nothing changed.
        """
        folder = tunnel.staging_path
        if folder is None:
            raise YearNotAwaited(f"year of tunnel {tunnel.id} not corrected: it is in no folder")
        said = film_year(Path(folder))
        with self._store.immediate():
            carried = [one for one in self._store.tunnels.on_staging_path(folder) if one.carries_staged_folder]
            dated = [one for one in carried if correctable_year(one) is not None]
            typed = {str(one) for each in dated for one in (correctable_year(each), *former_years(each))}
            # ANOTHER'S JOURNEY IS LEFT AS IT STANDS, as when the year is first typed.
            dated = [one for one in dated if one.id == tunnel.id or self._may_act_on(actor, one.id)]
            running = any(
                one.state is TunnelState.RUNNING
                or any(ask.state is RequestState.RUNNING for ask in self._store.runs.open_for_tunnel(one.id))
                for one in carried
            )
            if running or tunnel.id not in {one.id for one in dated} or (said and said not in typed):
                raise YearNotAwaited(f"year of tunnel {tunnel.id} not corrected: a worker or a source has it")
            lifted = [one for one in dated if one.state is TunnelState.BLOCKED]
            answers: dict[TunnelId, RunAsked] = {}
            for one in dated:
                correct_year(one, year, int(self._clock()))
                self._store.tunnels.save(one)
                answers[one.id] = self._ask(actor, one.id, TunnelAction.RESUME, RunTrigger.WEB)
        for one in lifted:
            self._bus.emit(TunnelResumed(**identity_of(one), reason=one.blocks[-1].reason))
        return answers[tunnel.id]

    def _keep_year(self, actor: Actor, tunnel_id: TunnelId, year: int) -> RunAsked:
        """Keep the year typed in a tunnel's block, and lift it.

        Args:
            actor: Who asks, authorised.
            tunnel_id: The tunnel.
            year: The film's year, checked.

        Returns:
            The request answering the ask.

        Raises:
            TunnelNotFound: No such tunnel.
            JourneyEnded: The tunnel has ended.
            YearNotAwaited: It waits on no year: the one typed would be dropped in silence.
        """
        with self._store.immediate():
            tunnel = self._read(tunnel_id)
            if tunnel.state in ENDED_STATES:
                raise JourneyEnded(f"year of tunnel {tunnel_id} refused: it is {tunnel.state}")
            if not awaits_year(tunnel):
                raise YearNotAwaited(f"year of tunnel {tunnel_id} refused: it waits on none")
            # KEPT IN THE BLOCK THE RESUME LIFTS: the trace of the answer beside the question.
            tunnel.block_details = {**tunnel.block_details, **year_details(tunnel, year)}
            tunnel.resume(int(self._clock()))
            self._store.tunnels.save(tunnel)
            answer = self._ask(actor, tunnel_id, TunnelAction.RESUME, RunTrigger.WEB, behind_running=True)
        self._bus.emit(TunnelResumed(**identity_of(tunnel), reason=BlockReason.STEP_ERROR))
        return answer

    def _stopped_alike(self, actor: Actor, tunnel: Tunnel) -> list[TunnelId]:
        """The other tunnels one card says with this one (:func:`same_stop`), which its answer sends on too.

        Args:
            actor: Who answers; one it may not act on is left as it stands.
            tunnel: The tunnel answered.

        Returns:
            Them, newest first.
        """
        if tunnel.staging_path is None:
            return []
        alike: list[TunnelId] = []
        for other in self._store.tunnels.on_staging_path(tunnel.staging_path):
            if other.id == tunnel.id or not same_stop(tunnel, other):
                continue
            if self._may_act_on(actor, other.id):
                alike.append(other.id)
        return alike

    def _may_act_on(self, actor: Actor, tunnel_id: TunnelId) -> bool:
        """Whether an actor may pilot a tunnel (:meth:`_authorise_target`).

        Args:
            actor: Who acts.
            tunnel_id: The tunnel.

        Returns:
            Whether it may.
        """
        try:
            self._authorise_target(actor, tunnel_id)
        except AppForbidden:
            return False
        return True

    def waiting_beside(self, tunnel: Tunnel) -> list[TunnelId]:
        """The tunnels that share a folder just taken up again, each waiting on the same identity.

        The episodes of one show share its folder: the one sent on may file it whole, and another left
        waiting would wait on an identity nobody is asked for any more. Sent on behind it, each finds its
        episode filed under its own release, or the question asked again.

        Args:
            tunnel: The tunnel sent on first.

        Returns:
            The others, newest first.
        """
        if tunnel.staging_path is None:
            return []
        return [
            other.id
            for other in self._store.tunnels.on_staging_path(tunnel.staging_path)
            if other.id != tunnel.id
            and other.state is TunnelState.BLOCKED
            and other.block_reason is BlockReason.IDENTITY_PENDING
            and not other.filed
        ]

    def take_up(self, tunnel_id: TunnelId) -> bool:
        """Put a tunnel whose folder was left as it is back under the identity it waited on.

        Args:
            tunnel_id: The tunnel.

        Returns:
            Whether it waits again; ``False`` when it holds no folder set aside (nothing moved).

        Raises:
            TunnelNotFound: No such tunnel.
        """
        with self._store.immediate():
            tunnel = self._read(tunnel_id)
            try:
                tunnel.take_up(int(self._clock()))
            except IllegalMove:
                return False
            self._store.tunnels.save(tunnel)
        log.info("app.tunnels.taken_up", tunnel_id=tunnel_id)
        self._bus.emit(TunnelBlocked(**identity_of(tunnel), reason=BlockReason.IDENTITY_PENDING, resumes=Resumes.HAND))
        return True

    @requires("rescrapeJourney")
    def rescrape(self, actor: Actor, tunnel_id: TunnelId) -> RunAsked:
        """Relaunch a tunnel by hand, back from its scrape.

        Args:
            actor: Who asks; as for :meth:`requeue`.
            tunnel_id: The tunnel.

        Returns:
            The request answering the ask.

        Raises:
            TunnelNotFound: No such tunnel.
            JourneyEnded: The tunnel has ended.
            JourneyFiled: The tunnel filed its medium (blocked on its Plex check or waiting in it): it keeps
                its state, and its correction is a new tunnel on the library folder (O-11).
            AppForbidden: ``right.missing``, before anything moves.
        """
        self._authorise_target(actor, tunnel_id)
        stopped_alike = self._stopped_alike(actor, self._read(tunnel_id))
        answer = self._relaunch(actor, tunnel_id, TunnelAction.RESCRAPE, RunTrigger.WEB)
        for other in stopped_alike:  # behind the scrape, which is the folder's: each climbs on from where it stopped
            self._relaunch(actor, other, TunnelAction.RESUME, RunTrigger.WEB)
        return answer

    @requires("discardStagedMedia")
    def abandon(self, actor: Actor, tunnel_id: TunnelId) -> Tunnel:
        """End a tunnel that does not run: it leaves the queue with no closure, its queued request given up.

        The move of its folder into the quarantine is the staged medium's verb (P15), which ends the
        tunnel through this one.

        Args:
            actor: Who asks.
            tunnel_id: The tunnel.

        Returns:
            The tunnel, done.

        Raises:
            TunnelNotFound: No such tunnel.
            JourneyRunning: Its worker is on it, or its request is admitted.
            IllegalMove: The tunnel has ended.
            AppForbidden: ``right.missing``, ``instance.forbidden_write`` or ``instance.read_only``.
        """
        return self._end(actor, tunnel_id, filed_only=False)

    @requires("abandonJourney")
    def abandon_filed(self, actor: Actor, tunnel_id: TunnelId) -> Tunnel:
        """End a tunnel whose medium is filed, not found, no medium or not copied yet: nothing on disk moves (DOIT-7).

        The journey verb of a card Plex shows no item for, of one whose folder nothing proves since a step was cut
        short (it has no folder to set aside), of one that carries neither a film nor a show, which stays where it is,
        and of one held before its copy, whose torrent stays in the client. Its card leaves « À traiter ». A medium
        still in the staging is refused: it is abandoned by its folder (:meth:`abandon`, through
        ``discardStagedMedia``), which quarantines it. The other journeys that lost the same folder end with it: one
        card said them all.

        Args:
            actor: Who asks.
            tunnel_id: The tunnel.

        Returns:
            The tunnel, done.

        Raises:
            TunnelNotFound: No such tunnel.
            JourneyEnded: The tunnel has ended.
            JourneyRunning: Its worker is on it, or its request is admitted.
            JourneyNotFiled: Its medium is in the staging, or still to be copied there.
            AppForbidden: ``right.missing``, ``instance.forbidden_write`` or ``instance.read_only``.
        """
        seen = self._store.tunnels.get(tunnel_id)
        beside = (
            []
            if seen is None or not is_folder_lost(seen)
            else self._store.tunnels.on_staging_path(seen.staging_path or "")
        )
        ended = self._end(actor, tunnel_id, filed_only=True)
        for other in beside:
            if other.id != tunnel_id and is_folder_lost(other):
                with suppress(JourneyEnded, JourneyRunning, JourneyNotFiled):  # it moved meanwhile: it is not lost
                    self._end(actor, other.id, filed_only=True)
        return ended

    def _end(self, actor: Actor, tunnel_id: TunnelId, *, filed_only: bool) -> Tunnel:
        """End a tunnel that does not run, its open requests given up, and announce it done.

        THE ACQUISITION IT ANSWERED GOES ON, the release given up excluded: its medium will not be filed, and nothing
        else would search it for as long as the torrent stays in the client.

        Args:
            actor: Who asks.
            tunnel_id: The tunnel.
            filed_only: Refuse a tunnel whose medium is in the staging (the journey's abandon).

        Returns:
            The tunnel, done.

        Raises:
            TunnelNotFound: No such tunnel.
            JourneyEnded: ``filed_only``, and the tunnel has ended.
            JourneyRunning: Its worker is on it, or its request is admitted.
            JourneyNotFiled: ``filed_only``, and its medium is in the staging, or still to be copied there.
            IllegalMove: The tunnel has ended.
        """
        now = self._clock()
        with self._store.immediate():
            tunnel = self._read(tunnel_id)
            if filed_only and tunnel.state in ENDED_STATES:
                raise JourneyEnded(f"abandon of tunnel {tunnel_id} refused: it is {tunnel.state}")
            requests = self._store.runs.open_for_tunnel(tunnel_id)
            # A request admitted is a worker on its way to the tunnel, even before its first rung moves it.
            if runs(tunnel, requests):
                raise JourneyRunning(f"abandon of tunnel {tunnel_id} refused: it is running")
            # Held before its copy, it has nothing in the staging either: its torrent stays as it is.
            nothing_staged = is_folder_lost(tunnel) or is_no_medium(tunnel) or waits_for_its_size(tunnel)
            if filed_only and not (tunnel.filed or nothing_staged):
                raise JourneyNotFiled(f"abandon of tunnel {tunnel_id} refused: its medium is not filed")
            for request in requests:
                request.abandon(now)
                self._store.runs.save(request)
            self._seek_another(tunnel, or_refuse=filed_only)
            tunnel.done(int(now))
            self._store.tunnels.save(tunnel)
        log.info("app.tunnels.abandoned", tunnel_id=tunnel_id, account_id=actor.account_id)
        self._bus.emit(TunnelDone(**identity_of(tunnel)))
        return tunnel

    def _seek_another(self, tunnel: Tunnel, *, or_refuse: bool) -> None:
        """Put the acquisition of a release about to be given up back to the search.

        Args:
            tunnel: The tunnel; one that filed its medium owes nothing.
            or_refuse: Let a store that cannot be written stop the abandon; ``False`` once the folder is moved
                already, where the failure is logged and the tunnel ends.
        """
        if self._requests is None or tunnel.filed or tunnel.wanted_id is None or tunnel.info_hash is None:
            return
        try:
            again = self._requests.seek_another(tunnel.wanted_id, tunnel.info_hash)
        except Exception:
            if or_refuse:
                raise
            log.error("app.tunnels.request_not_searched_again", tunnel_id=tunnel.id, exc_info=True)
            return
        log.info("app.tunnels.request_after_abandon", tunnel_id=tunnel.id, wanted_id=tunnel.wanted_id, again=again)

    def give_up_release(self, tunnel: Tunnel) -> None:
        """Put the acquisition of a release a person had left as it is back to the search: its folder is gone.

        Args:
            tunnel: The tunnel, ended; its row does not change.
        """
        self._seek_another(tunnel, or_refuse=False)

    def requests_of(self, tunnels: Sequence[Tunnel]) -> list[tuple[int, dict[str, Any]]]:
        """Read how the acquisitions of releases about to be given up stand, for :meth:`stand_again`.

        Args:
            tunnels: The tunnels that brought them.

        Returns:
            Per acquisition that holds its release, its row and how it stands.
        """
        if self._requests is None:
            return []
        found: dict[int, dict[str, Any]] = {}
        for one in tunnels:
            if one.filed or one.wanted_id is None or one.info_hash is None or one.wanted_id in found:
                continue
            before = self._requests.standing(one.wanted_id, one.info_hash)
            if before is not None:
                found[one.wanted_id] = before
        return list(found.items())

    def stand_again(self, before: Sequence[tuple[int, dict[str, Any]]]) -> None:
        """Put acquisitions back as they stood before their release was given up: the act was undone.

        Searched on, each would take a second copy of what waits in the staging. A store that cannot be written is
        logged: the folder is back whatever it says.

        Args:
            before: What :meth:`requests_of` read.
        """
        if self._requests is None:
            return
        for wanted_id, stood in before:
            try:
                back = self._requests.stand_again(wanted_id, stood)
            except Exception:
                log.error("app.tunnels.request_not_put_back", wanted_id=wanted_id, exc_info=True)
                continue
            log.info("app.tunnels.request_after_undo", wanted_id=wanted_id, back=back)

    @requires("dismissClosure")
    def dismiss_closure(self, actor: Actor, tunnel_id: TunnelId, asked_by: Collection[AccountId]) -> None:
        """Mark a tunnel's closure seen, for everybody: its card is served to no account's list to handle any more.

        ONE MARK FOR ALL (operator, 2026-12-30): what one person settled is no longer another's to settle. Two people
        at once: the second finds it done, and the first stays who did it.

        Args:
            actor: Who saw it.
            tunnel_id: The closed tunnel.
            asked_by: Who its card says asked for the medium, the owner for one nobody asked.

        Raises:
            TunnelNotFound: No such tunnel.
            AppForbidden: ``instance.read_only``; or ``right.missing`` (``acquisition.pilot.any``) for an account
                that neither asked for the medium nor pilots every acquisition: it reads the card, and settles nothing.
            ClosureNotDue: The tunnel is not closed: there is no closure to see.
        """
        with self._store.immediate():
            tunnel = self._read(tunnel_id)
            if not actor.is_requester(asked_by):
                raise _not_to_act_on()
            if tunnel.state is not TunnelState.CLOSED:
                raise ClosureNotDue(f"dismiss_closure of tunnel {tunnel_id} refused: it is {tunnel.state}")
            marked = self._store.tunnels.mark_seen(tunnel_id, actor.account_id, now=int(self._clock()))
        if not marked:
            return
        log.info("app.tunnels.closure_seen", tunnel_id=tunnel_id, account_id=actor.account_id)
        self._bus.emit(TunnelClosureSeen(**identity_of(tunnel)))

    @requires("runPipeline")
    def recheck(self, actor: Actor, seen: Tunnel) -> RunAsked | None:
        """Ask the run of a tunnel waiting inside its Plex check (the lift watch's act).

        Args:
            actor: Who asks: the lift watch, as the system.
            seen: The tunnel as the watch read it.

        Returns:
            The new request; ``None`` when the tunnel waits no longer, or a request of it is open
            (the worker that left it waiting may not have settled yet: the next cycle asks).

        Raises:
            TunnelNotFound: No such tunnel.
            AppForbidden: ``right.missing``, ``instance.forbidden_write`` or ``instance.read_only``.
        """
        with self._store.immediate():
            tunnel = self._read(seen.id)
            if not tunnel.waiting or self._store.runs.open_for_tunnel(seen.id):
                return None
            return self._ask(actor, seen.id, TunnelAction.RESUME, RunTrigger.SYSTEM)

    @requires("resolvePlexMatch")
    def resolve_plex(
        self,
        actor: Actor,
        tunnel_id: TunnelId,
        *,
        correction: AcquisitionKey | None = None,
        shown: Mapping[str, Any] | None = None,
    ) -> RunAsked | None:
        """Answer the Plex match a tunnel is blocked on: confirm it, or correct it (DESIGN § 2.11).

        Args:
            actor: Who answers.
            tunnel_id: The tunnel, blocked ``plex_match``.
            correction: The identity held, by any of its provider ids, which Plex is re-matched with;
                ``None`` confirms Plex's match as the medium.
            shown: The match a confirmation that waited its turn was given on (:func:`judged`); ``None`` when it
                answers at once.

        Returns:
            ``None`` for a confirmation (the tunnel is done, nothing to run); the request of the
            check run again for a correction.

        Raises:
            TunnelNotFound: No such tunnel.
            JourneyEnded: The tunnel has ended.
            NotAtPlexMatch: The tunnel is not blocked on a Plex match.
            JourneyRunning: The match is being checked again: the answer waits for the check's end.
            PlexMatchChanged: Plex shows another match than the one *shown*: nobody judged it.
            NothingToConfirm: A confirmation of a folder Plex showed no item for, or recognised as nothing.
            PlexCorrectionRefused: Plex cannot take the correction; the block is kept.
            AppForbidden: ``right.missing``, ``instance.forbidden_write`` or ``instance.read_only``.
        """
        if correction is None:
            self._confirm_plex(actor, tunnel_id, shown)
            return None
        self._send_match(self._plex_blocked(tunnel_id), correction)
        with self._store.immediate():
            tunnel = self._plex_blocked(tunnel_id)
            tunnel.block_details = {**tunnel.block_details, DETAIL_MATCH_SENT: 1}
            # THE LATER CHOICE: the match the card showed is not kept from it, however slow Plex is to show it.
            tunnel.plex_first_match = None
            tunnel.resume(int(self._clock()))
            self._store.tunnels.save(tunnel)
            answer = self._ask(actor, tunnel_id, TunnelAction.RESUME, RunTrigger.WEB, behind_running=True)
        self._bus.emit(TunnelResumed(**identity_of(tunnel), reason=BlockReason.PLEX_MATCH))
        return answer

    @requires("resolveDecision")
    def settle_identity(self, actor: Actor, tunnel_id: TunnelId) -> RunAsked | None:
        """Send on a tunnel whose medium's decision was just resolved: the resolve's resume (DESIGN § 2.10).

        Blocked on its scrape (``identity_pending``, a step error), its block is lifted and its run
        asked from the scrape, which reads the identity resolved; past its scrape (or paused on it done,
        before the next rung), its medium still staged, a rescrape is asked (a corrected identity scraped
        again); running its scrape, which read the decision before the resolve, a rescrape is asked too.
        Neither rescrape joins a running request; the run itself reads the choice before it files
        (``steps._climb``), and the rescrape is for one that stops before that. Queued, or running before
        its scrape, the ask joins its request. A tunnel blocked before its scrape keeps its own block (its
        scrape will read the resolve when it comes), and one that ended, or past its scrape with its medium
        filed (a filed medium is corrected by a tunnel of its own, O-11 A), is not moved.

        Args:
            actor: Who resolved.
            tunnel_id: The tunnel carrying the decision's folder.

        Returns:
            The request answering the ask; ``None`` when the tunnel is not moved.

        Raises:
            TunnelNotFound: No such tunnel.
            MediumFiling: It is filing the medium.
            AppForbidden: ``right.missing``, ``instance.forbidden_write`` or ``instance.read_only``.
        """
        lifted: BlockReason | None = None
        with self._store.immediate():
            tunnel = self._read(tunnel_id)
            if is_filing(tunnel):
                raise MediumFiling(tunnel_id)
            at = None if tunnel.rung is None else _LADDER.index(tunnel.rung)
            past = at is not None and at > _SCRAPE_AT
            before = at is not None and at < _SCRAPE_AT
            if (
                tunnel.state in ENDED_STATES
                or (past and tunnel.filed)
                or (tunnel.state is TunnelState.BLOCKED and before)
            ):
                log.info("app.tunnels.identity_not_moved", tunnel_id=tunnel_id, state=tunnel.state, rung=tunnel.rung)
                return None
            if tunnel.state is TunnelState.BLOCKED:
                lifted = tunnel.block_reason
                tunnel.resume(int(self._clock()))
                self._store.tunnels.save(tunnel)
            # A scrape running now read the decision before the resolve: a resume would join its request
            # and be lost, so a rescrape is asked, which a running request never absorbs. So is it for a
            # tunnel paused on its scrape done: a resume would climb on with the identity corrected.
            scraping = tunnel.state is TunnelState.RUNNING and at == _SCRAPE_AT
            again = not tunnel.filed and (scraping or _past_scrape(tunnel))
            action = TunnelAction.RESCRAPE if again else TunnelAction.RESUME
            behind = again or lifted is not None
            answer = self._ask(actor, tunnel_id, action, RunTrigger.WEB, behind_running=behind)
        if lifted is not None:
            self._bus.emit(TunnelResumed(**identity_of(tunnel), reason=lifted))
        return answer

    @requires("unresolveDecision")
    def withhold_identity(self, actor: Actor, tunnel_id: TunnelId) -> bool:
        """Take back the resolve's resume while the tunnel has not begun its scrape (O-14 A).

        A tunnel queued on its scrape by the resume, nothing of it run since, goes back under the block
        it was lifted from (``identity_pending``), its queued request given up. One queued before its
        scrape, or that never entered a rung, is left as it is: its scrape will find the decision
        pending again. Once its scrape began — the tunnel or its request running, the tunnel blocked on
        its scrape again or past it — nothing is moved.

        Args:
            actor: Who undoes the resolve.
            tunnel_id: The tunnel carrying the decision's folder.

        Returns:
            ``True`` when its scrape has not begun (the tunnel put back, if it was resumed); ``False``
            when it began, nothing moved.

        Raises:
            TunnelNotFound: No such tunnel.
            AppForbidden: ``right.missing``, ``instance.forbidden_write`` or ``instance.read_only``.
        """
        now = self._clock()
        with self._store.immediate():
            tunnel = self._read(tunnel_id)
            requests = self._store.runs.open_for_tunnel(tunnel_id)
            at = None if tunnel.rung is None else _LADDER.index(tunnel.rung)
            if scrape_begun(tunnel, requests):
                return False
            put_back = at == _SCRAPE_AT and _resumed_untouched(tunnel)
            if put_back:
                for request in requests:
                    request.abandon(now)
                    self._store.runs.save(request)
                tunnel.unresume(int(now))
                self._store.tunnels.save(tunnel)
        if put_back:
            log.info("app.tunnels.identity_withheld", tunnel_id=tunnel_id, account_id=actor.account_id)
            assert tunnel.block_reason is not None and tunnel.resumes is not None  # restored by unresume
            self._bus.emit(TunnelBlocked(**identity_of(tunnel), reason=tunnel.block_reason, resumes=tunnel.resumes))
        return True

    @requires("reopenDecision")
    def hold_for_correction(self, actor: Actor, tunnel_id: TunnelId) -> bool:
        """Hold a tunnel whose staged medium's decision is re-opened, so nothing files the identity corrected (O-11 A).

        On its scrape or past it, its queued requests are given up and it waits on its scrape again
        (``identity_pending``), which the resolve resumes with the new choice; one the pause stopped does
        too. Before its scrape, or blocked on it, it is left as it is.

        Args:
            actor: Who corrects.
            tunnel_id: The tunnel carrying the decision's staged folder.

        Returns:
            ``True`` when it is held (or needs no holding); ``False`` when a worker is on it (nothing moved).

        Raises:
            TunnelNotFound: No such tunnel.
            AppForbidden: ``right.missing``, ``instance.forbidden_write`` or ``instance.read_only``.
        """
        now = self._clock()
        with self._store.immediate():
            tunnel = self._read(tunnel_id)
            requests = self._store.runs.open_for_tunnel(tunnel_id)
            if climbs(tunnel, requests):
                return False
            on_scrape = tunnel.rung is Rung.SCRAPE and tunnel.state is not TunnelState.BLOCKED
            rewound = tunnel.state not in ENDED_STATES and not tunnel.filed and (on_scrape or _past_scrape(tunnel))
            if rewound:
                for request in requests:
                    request.abandon(now)
                    self._store.runs.save(request)
                tunnel.rewind_to_identity(int(now))
                self._store.tunnels.save(tunnel)
        if rewound:
            log.info("app.tunnels.held_for_correction", tunnel_id=tunnel_id, account_id=actor.account_id)
            self._bus.emit(
                TunnelBlocked(**identity_of(tunnel), reason=BlockReason.IDENTITY_PENDING, resumes=Resumes.HAND)
            )
        return True

    @requires("dismissDecision")
    def keep_identity(self, actor: Actor, tunnel_id: TunnelId) -> RunAsked | None:
        """Send on a tunnel whose decision was dismissed: the automatic result kept, nothing scraped again.

        A staged tunnel waiting on its identity passes its scrape and is asked on from the next rung
        when an earlier scrape left the engine's identity (``media_key``, its NFO in the folder). One the
        engine never identified has nothing to keep: its scrape wrote no NFO, which the verify would
        refuse, so it ends and its folder stays in the staging, set aside. A correction's tunnel (a
        filed medium's, O-11 A) ends, and the tunnel that filed the medium is given its Plex check back.
        Any other tunnel is left as it is.

        Args:
            actor: Who dismissed.
            tunnel_id: The tunnel carrying the decision's folder.

        Returns:
            The request answering the ask; ``None`` when nothing is asked.

        Raises:
            TunnelNotFound: No such tunnel.
            AppForbidden: ``right.missing``, ``instance.forbidden_write`` or ``instance.read_only``.
        """
        now = self._clock()
        ended: Tunnel | None = None
        rechecked: Tunnel | None = None
        recheck_lifts: BlockReason | None = None
        with self._store.immediate():
            tunnel = self._read(tunnel_id)
            waits = (
                tunnel.state is TunnelState.BLOCKED
                and tunnel.rung is Rung.SCRAPE
                and tunnel.block_reason is BlockReason.IDENTITY_PENDING
            )
            if not waits:
                return None
            answer: RunAsked | None = None
            if tunnel.filed_path is None and tunnel.media_key is not None:
                tunnel.pass_identity(int(now))
                self._store.tunnels.save(tunnel)
                answer = self._ask(actor, tunnel_id, TunnelAction.RESUME, RunTrigger.WEB, behind_running=True)
            else:
                for request in self._store.runs.open_for_tunnel(tunnel_id):
                    request.abandon(now)
                    self._store.runs.save(request)
                tunnel.done(int(now))
                self._store.tunnels.save(tunnel)
                ended = tunnel
            if tunnel.filed_path is not None:
                filing = next(
                    (
                        other
                        for other in self._store.tunnels.filed_into(tunnel.filed_path)
                        if other.id != tunnel_id and other.state is TunnelState.DONE
                    ),
                    None,
                )
                if filing is not None:
                    recheck_lifts = filing.block_reason
                    filing.recheck_plex(int(now))
                    self._store.tunnels.save(filing)
                    rechecked = filing
                    answer = self._ask(actor, filing.id, TunnelAction.RESUME, RunTrigger.WEB, behind_running=True)
        log.info(
            "app.tunnels.identity_kept",
            tunnel_id=tunnel_id,
            ended=ended is not None,
            plex_rechecked_by=None if rechecked is None else rechecked.id,
            account_id=actor.account_id,
        )
        if ended is not None:
            self._bus.emit(TunnelDone(**identity_of(ended)))
        else:
            self._bus.emit(TunnelResumed(**identity_of(tunnel), reason=BlockReason.IDENTITY_PENDING))
        if rechecked is not None and recheck_lifts is not None:
            self._bus.emit(TunnelResumed(**identity_of(rechecked), reason=recheck_lifts))
        elif rechecked is not None:
            self._bus.emit(TunnelQueued(**identity_of(rechecked)))
        return answer

    @requires("reopenDecision")
    def correct_in_place(
        self, actor: Actor, filed_id: TunnelId, new_id: TunnelId, *, also_ending: tuple[TunnelId, ...] = ()
    ) -> Tunnel | None:
        """Open the tunnel that corrects a filed medium on its library folder (ruling O-11 A).

        The new tunnel carries the filed medium's identity and release, its folder the library folder
        both as its medium and as its filing: it waits on its scrape (``identity_pending``) for the
        operator's choice, then scrapes the folder in place with it, and Plex is refreshed and checked
        again. The tunnel that filed the medium, if still on its rungs (its Plex check blocked or
        waiting), ends: the correction carries its check from now on.

        Args:
            actor: Who corrects.
            filed_id: The tunnel that filed the medium.
            new_id: The new tunnel's id.
            also_ending: The other tunnels that filed into the same folder (the episodes of one show):
                those still on their rungs end too, the correction carrying their check.

        Returns:
            The new tunnel, blocked on its scrape; ``None`` when a worker is on one of the filing tunnels
            (nothing moved).

        Raises:
            TunnelNotFound: No such tunnel.
            IllegalMove: The tunnel filed no medium.
            AppForbidden: ``right.missing``, ``instance.forbidden_write`` or ``instance.read_only``.
        """
        now = self._clock()
        with self._store.immediate():
            filed = self._read(filed_id)
            if filed.filed_path is None:
                raise IllegalMove(f"correction of tunnel {filed_id} refused: it filed no medium")
            filing = [filed, *(self._read(other) for other in also_ending if other != filed_id)]
            open_requests = {tunnel.id: self._store.runs.open_for_tunnel(tunnel.id) for tunnel in filing}
            if any(climbs(tunnel, open_requests[tunnel.id]) for tunnel in filing):
                return None
            ended = [tunnel for tunnel in filing if tunnel.state not in ENDED_STATES]
            for tunnel in ended:
                for request in open_requests[tunnel.id]:
                    request.abandon(now)
                    self._store.runs.save(request)
                if tunnel.state is TunnelState.RUNNING:  # a wait in Plex's check is not a check passed
                    tunnel.leave_unfinished(int(now))
                tunnel.done(int(now))
                self._store.tunnels.save(tunnel)
            correction = Tunnel(
                id=new_id,
                created_at=int(now),
                updated_at=int(now),
                wanted_id=filed.wanted_id,
                followed_id=filed.followed_id,
                media_key=filed.media_key,
                kind=filed.kind,
                season=filed.season,
                episode=filed.episode,
                release_name=filed.release_name,
                chosen_at=filed.chosen_at,
                staging_path=filed.filed_path,
                filed_path=filed.filed_path,
                # A correction cut short left the folder under a name no record has: its proof goes on with it.
                folder_mark=filed.folder_mark,
            )
            correction.advance(Rung.SCRAPE, int(now))
            correction.block(BlockReason.IDENTITY_PENDING, {}, int(now))
            self._store.tunnels.save(correction)
        log.info(
            "app.tunnels.correction_opened",
            tunnel_id=new_id,
            filed_by=filed_id,
            folder=filed.filed_path,
            account_id=actor.account_id,
        )
        for tunnel in ended:
            self._bus.emit(TunnelDone(**identity_of(tunnel)))
        self._bus.emit(TunnelQueued(**identity_of(correction)))
        self._bus.emit(
            TunnelBlocked(**identity_of(correction), reason=BlockReason.IDENTITY_PENDING, resumes=Resumes.HAND)
        )
        return correction

    @requires("reidentifyLibraryFolder")
    def correct_library_folder(self, actor: Actor, folder: str, new_id: TunnelId) -> Tunnel | None:
        """Open the tunnel that gives a library folder another identity, whoever filed it, or no tunnel at all.

        :meth:`correct_in_place` starts from the tunnel that filed the medium; a folder the library held before the
        tunnels, or found twice under one id, has none to name. The tunnel is the same: on the folder both as its
        medium and as its filing, waiting on its scrape for the operator's choice. It carries no identity: the one
        the folder had is the one it does not have. Every tunnel that filed into the folder and is still on its
        rungs ends, as there. A folder already waiting so answers the tunnel that waits.

        Args:
            actor: Who corrects.
            folder: The library folder.
            new_id: The new tunnel's id.

        Returns:
            The tunnel, blocked on its scrape; ``None`` when a tunnel of the folder runs (nothing moved).

        Raises:
            AppForbidden: ``instance.forbidden_write`` or ``instance.read_only``.
        """
        now = self._clock()
        with self._store.immediate():
            found = {one.id: one for one in self._store.tunnels.filed_into(folder)}
            found |= {one.id: one for one in self._store.tunnels.on_staging_path(folder)}
            open_ones = [one for one in found.values() if one.state not in ENDED_STATES]
            open_requests = {one.id: self._store.runs.open_for_tunnel(one.id) for one in open_ones}
            if any(runs(one, open_requests[one.id]) for one in open_ones):
                return None
            waiting = next(
                (
                    one
                    for one in open_ones
                    if one.staging_path == folder and one.block_reason is BlockReason.IDENTITY_PENDING
                ),
                None,
            )
            if waiting is not None:
                return waiting
            for tunnel in open_ones:
                for request in open_requests[tunnel.id]:
                    request.abandon(now)
                    self._store.runs.save(request)
                tunnel.done(int(now))
                self._store.tunnels.save(tunnel)
            correction = Tunnel(
                id=new_id,
                created_at=int(now),
                updated_at=int(now),
                release_name=Path(folder).name,
                staging_path=folder,
                filed_path=folder,
            )
            correction.advance(Rung.SCRAPE, int(now))
            correction.block(BlockReason.IDENTITY_PENDING, {}, int(now))
            self._store.tunnels.save(correction)
        log.info("app.tunnels.correction_opened", tunnel_id=new_id, folder=folder, account_id=actor.account_id)
        for tunnel in open_ones:
            self._bus.emit(TunnelDone(**identity_of(tunnel)))
        self._bus.emit(TunnelQueued(**identity_of(correction)))
        self._bus.emit(
            TunnelBlocked(**identity_of(correction), reason=BlockReason.IDENTITY_PENDING, resumes=Resumes.HAND)
        )
        return correction

    @requires("runPipeline")
    def ask_left_behind(self, actor: Actor) -> int:
        """Ask again the run of the tunnels still on their way that nothing would ever run (``left_unasked``).

        Args:
            actor: The system.

        Returns:
            How many were asked; none when the store does not answer, which is logged: the next look tries again.

        Raises:
            AppForbidden: ``instance.forbidden_write`` or ``instance.read_only``.
        """
        try:
            with self._store.immediate():
                left = self._store.tunnels.left_unasked()
                for tunnel in left:
                    self._ask(actor, tunnel.id, TunnelAction.RESUME, RunTrigger.SYSTEM)
        except Exception:  # a housekeeping look never stops the supervisor's loop
            log.exception("app.tunnels.left_behind_failed")
            return 0
        if left:
            log.warning("app.tunnels.left_behind_asked", tunnel_ids=[tunnel.id for tunnel in left])
        return len(left)

    @requires("runPipeline")
    def take_up_stranded_corrections(self, actor: Actor) -> int:
        """Take up again the corrections an earlier version closed over a library folder it had renamed.

        The film was out of the library and no act reached it. The journey waits again under the failure it had, on
        the folder as it is named now: « Relancer » and « Corriger » both finish it. Nothing on the disk moves here.

        Left closed: a folder that is not there, one whose former name is there too (two folders: which is the
        medium's is not known), and one a later journey was opened on or filed into.

        Args:
            actor: The system.

        Returns:
            How many wait again; none when the store does not answer, which is logged: the next look tries again.

        Raises:
            AppForbidden: ``instance.forbidden_write`` or ``instance.read_only``.
        """
        taken: list[Tunnel] = []
        try:
            with self._store.immediate():
                for tunnel in self._store.tunnels.stranded_corrections():
                    if not self._is_stranded(tunnel):
                        continue
                    tunnel.take_up_stranded(int(self._clock()))
                    self._store.tunnels.save(tunnel)
                    taken.append(tunnel)
        except Exception:  # a housekeeping look never stops the supervisor's loop
            log.exception("app.tunnels.stranded_corrections_failed")
            return 0
        for tunnel in taken:
            log.info(
                "app.tunnels.stranded_correction_taken_up",
                tunnel_id=tunnel.id,
                folder=tunnel.filed_path,
                account_id=actor.account_id,
            )
            self._bus.emit(
                TunnelBlocked(
                    **identity_of(tunnel), reason=BlockReason.STEP_ERROR, resumes=BlockReason.STEP_ERROR.resumes
                )
            )
        return len(taken)

    def _is_stranded(self, tunnel: Tunnel) -> bool:
        """Whether a correction closed as lost has its folder, and nothing since took it.

        Args:
            tunnel: The correction (``Tunnel.stranded``).

        Returns:
            Whether it does; ``False`` where the disk does not say, which is logged: the next look asks again.
        """
        folder, former = tunnel.filed_path or "", tunnel.staging_path
        try:
            if not Path(folder).is_dir() or (former is not None and Path(former).exists()):
                return False
        except OSError as exc:
            log.warning("app.tunnels.stranded_folder_unread", tunnel_id=tunnel.id, folder=folder, error=str(exc))
            return False
        on_it = [*self._store.tunnels.filed_into(folder), *self._store.tunnels.on_staging_path(folder)]
        return not any(one.id != tunnel.id and one.created_at >= tunnel.created_at for one in on_it)

    def library_folder_deleted(self, folder: str) -> int:
        """Close the tunnels blocked on a library folder that was deleted.

        Whoever opened them: a correction asked by hand, a filing whose Plex check asks which medium it is or waits
        for a Plex that does not answer. The lift watch reads the same on its next cycle
        (``VanishedTunnels.folder_gone``); a deletion says it at once, so its author finds no
        question about what he deleted.

        Args:
            folder: The folder, as the index spells it.

        Returns:
            How many were closed; ``0`` while the folder is still there.
        """
        if Path(folder).exists():
            return 0
        now = self._clock()
        closed: list[Tunnel] = []
        # The disk may spell an accent apart from its letter where the journey does not.
        forms = {folder, *(unicodedata.normalize(form, folder) for form in ("NFC", "NFD"))}
        with self._store.immediate():
            found: dict[TunnelId, Tunnel] = {}
            for form in forms:
                found |= {one.id: one for one in self._store.tunnels.filed_into(form)}
                found |= {one.id: one for one in self._store.tunnels.on_staging_path(form)}
            for tunnel in found.values():
                requests = self._store.runs.open_for_tunnel(tunnel.id)
                if held_folder(tunnel) not in forms or runs(tunnel, requests):
                    continue
                for request in requests:
                    request.abandon(now)
                    self._store.runs.save(request)
                tunnel.close(ClosureReason.FILES_ABSENT, None, int(now))
                self._store.tunnels.save(tunnel)
                closed.append(tunnel)
        for tunnel in closed:
            log.info("app.tunnels.library_folder_deleted", tunnel_id=tunnel.id, folder=folder)
            self._bus.emit(TunnelClosed(**identity_of(tunnel), reason=ClosureReason.FILES_ABSENT))
        return len(closed)

    def _confirm_plex(self, actor: Actor, tunnel_id: TunnelId, shown: Mapping[str, Any] | None) -> None:
        """End a tunnel whose Plex match is the medium: its check passed by the operator's word.

        Args:
            actor: Who confirms.
            tunnel_id: The tunnel.
            shown: The match it was given on, when it waited its turn.

        Raises:
            TunnelNotFound: No such tunnel.
            JourneyEnded: The tunnel has ended.
            NotAtPlexMatch: The tunnel is not blocked on a Plex match.
            JourneyRunning: The match is being checked again.
            PlexMatchChanged: It is another match than the one *shown*.
            NothingToConfirm: Plex matched nothing.
        """
        now = int(self._clock())
        with self._store.immediate():
            tunnel = self._plex_blocked(tunnel_id)
            if shown is not None and judged(tunnel.block_details) != dict(shown):
                raise PlexMatchChanged(f"confirmation of tunnel {tunnel_id} refused: Plex shows another match")
            if tunnel.block_details.get(DETAIL_CAUSE) in (CAUSE_NOT_FOUND, CAUSE_NO_SECTION, CAUSE_UNRECOGNISED):
                raise NothingToConfirm(f"confirmation of tunnel {tunnel_id} refused: Plex showed no match to confirm")
            tunnel.resume(now)
            tunnel.advance(Rung.PLEX, now)
            tunnel.done(now)
            self._store.tunnels.save(tunnel)
        log.info("app.tunnels.plex_confirmed", tunnel_id=tunnel_id, account_id=actor.account_id)
        self._bus.emit(TunnelResumed(**identity_of(tunnel), reason=BlockReason.PLEX_MATCH))
        self._bus.emit(TunnelDone(**identity_of(tunnel)))

    def _send_match(self, tunnel: Tunnel, correction: AcquisitionKey) -> None:
        """Re-match the blocked tunnel's Plex item with the one candidate of the identity held.

        Args:
            tunnel: The tunnel, blocked ``plex_match``.
            correction: The identity.

        Raises:
            PlexCorrectionRefused: Another identity than the held one (before Plex is asked), no
                item to correct (in a sandbox, none under its own roots: it shares prod's Plex
                server), Plex unreachable, not exactly one candidate (``candidates[0]`` is never
                taken on faith), or the match refused.
        """
        self._require_held(tunnel, correction)
        if is_sandboxed() and (tunnel.filed_path is None or not under_own_root(Path(tunnel.filed_path))):
            log.warning("app.tunnels.plex_correction_outside_sandbox", tunnel_id=tunnel.id)
            raise PlexCorrectionRefused("no_match")
        if self._plex is None:
            raise PlexCorrectionRefused("plex_unreachable")
        rating_key = self._item_to_correct(self._plex, tunnel)
        hint = f"{correction.provider.value}-{correction.provider_id}"
        answered, candidates = self._plex.matches(rating_key, hint)
        if not answered and self._plex.lists_item(rating_key) is False:
            # PLEX ANSWERED: a scan put another item in its place since the block was read. Its folder still names it.
            log.info("app.tunnels.plex_item_replaced", tunnel_id=tunnel.id, rating_key=rating_key)
            rating_key = self._item_of_folder(self._plex, tunnel)
            answered, candidates = self._plex.matches(rating_key, hint)
        if not answered:
            raise PlexCorrectionRefused("plex_unreachable")
        if len(candidates) != 1:
            raise PlexCorrectionRefused("ambiguous" if candidates else "no_candidate")
        if not self._plex.match(rating_key, candidates[0]):
            raise PlexCorrectionRefused("match_refused")
        log.info("app.tunnels.plex_corrected", tunnel_id=tunnel.id, rating_key=rating_key, identity=correction.wire)

    def _require_held(self, tunnel: Tunnel, correction: AcquisitionKey) -> None:
        """Refuse a correction that names another medium than the one held.

        Args:
            tunnel: The tunnel, blocked ``plex_match``.
            correction: The identity.

        Raises:
            PlexCorrectionRefused: ``identity_not_held``: neither the key the block holds nor one
                the filed folder's NFO names.
        """
        if correction.wire == tunnel.block_details.get(DETAIL_HELD_KEY):
            return
        if tunnel.filed_path is not None and correction.wire in held_keys(Path(tunnel.filed_path)):
            return
        raise PlexCorrectionRefused("identity_not_held")

    def _item_to_correct(self, plex: PlexClient, tunnel: Tunnel) -> str:
        """The Plex item a correction re-matches: the block's, else the filed folder's as found now.

        Args:
            plex: The Plex client.
            tunnel: The tunnel, blocked ``plex_match``.

        Returns:
            Its rating key.

        Raises:
            PlexCorrectionRefused: Plex does not answer, or still shows no item for the folder.
        """
        rating_key = tunnel.block_details.get(DETAIL_RATING_KEY)
        if isinstance(rating_key, str):
            return rating_key
        return self._item_of_folder(plex, tunnel)

    def _item_of_folder(self, plex: PlexClient, tunnel: Tunnel) -> str:
        """The Plex item of the filed folder, as Plex shows it now.

        Args:
            plex: The Plex client.
            tunnel: The tunnel, blocked ``plex_match``.

        Returns:
            Its rating key.

        Raises:
            PlexCorrectionRefused: Plex does not answer, or shows no item for the folder.
        """
        if tunnel.filed_path is None:
            raise PlexCorrectionRefused("no_match")
        answered, found = find_filed_item(plex, Path(tunnel.filed_path))
        if not answered:
            raise PlexCorrectionRefused("plex_unreachable")
        if found is None:
            raise PlexCorrectionRefused("no_match")
        return found

    def _plex_blocked(self, tunnel_id: TunnelId) -> Tunnel:
        """Read a tunnel that must be blocked on its Plex match.

        Args:
            tunnel_id: The tunnel.

        Returns:
            The tunnel.

        Raises:
            TunnelNotFound: No such tunnel.
            JourneyEnded: It has ended.
            JourneyRunning: The match it was blocked on is being checked again.
            NotAtPlexMatch: It is not blocked on a Plex match.
        """
        tunnel = self._read(tunnel_id)
        if tunnel.state in ENDED_STATES:
            raise JourneyEnded(f"Plex answer to tunnel {tunnel_id} refused: it is {tunnel.state}")
        if tunnel.checks_match_again:
            raise JourneyRunning(f"Plex answer to tunnel {tunnel_id} waits: its match is being checked again")
        if tunnel.state is not TunnelState.BLOCKED or tunnel.block_reason is not BlockReason.PLEX_MATCH:
            raise NotAtPlexMatch(f"Plex answer to tunnel {tunnel_id} refused: it waits on no Plex match")
        return tunnel

    def _relaunch(self, actor: Actor, tunnel_id: TunnelId, action: TunnelAction, trigger: RunTrigger) -> RunAsked:
        """Lift the tunnel's block, if it is blocked, and ask its run; join it when it is on its way.

        One its verification refused for archives starts again from its clean, which extracts them.

        Args:
            actor: Who asks.
            tunnel_id: The tunnel.
            action: Resume or rescrape.
            trigger: What the ask comes from.

        Returns:
            The request answering the ask.

        Raises:
            TunnelNotFound: No such tunnel.
            JourneyEnded: The tunnel has ended.
            JourneyFiled: A rescrape of a tunnel that filed its medium (Plex's block is kept).
        """
        lifted: BlockReason | None = None
        stopped = False
        with self._store.immediate():
            tunnel = self._read(tunnel_id)
            if tunnel.state in ENDED_STATES:
                raise JourneyEnded(f"{action} of tunnel {tunnel_id} refused: it is {tunnel.state}")
            if action is TunnelAction.RESCRAPE and tunnel.filed:
                raise JourneyFiled(f"rescrape of tunnel {tunnel_id} refused: its medium is filed")
            if tunnel.state not in MOVING_STATES:
                stopped = True
                lifted, on_archives, now = tunnel.block_reason, stopped_on_archives(tunnel), int(self._clock())
                tunnel.resume(now)
                if on_archives:  # verified again alone, they would stop it again
                    tunnel.climb_back_to(Rung.CLEAN, now)
                self._store.tunnels.save(tunnel)
            answer = self._ask(actor, tunnel_id, action, trigger, behind_running=stopped)
        if lifted is not None:
            self._bus.emit(TunnelResumed(**identity_of(tunnel), reason=lifted))
        return answer

    def _ask(
        self,
        actor: Actor,
        tunnel_id: TunnelId,
        action: TunnelAction,
        trigger: RunTrigger,
        *,
        behind_running: bool = False,
    ) -> RunAsked:
        """Queue the tunnel's request, or answer with the one of that tunnel queued or running.

        A rescrape joins only a rescrape: over a start or a resume still queued it takes that
        request's place (its action becomes the rescrape); over one running, it is queued behind it,
        the tunnel's lock serialising the two. Runs inside the caller's transaction.

        Args:
            actor: Who asks.
            tunnel_id: The tunnel.
            action: What the request asks.
            trigger: What the ask comes from.
            behind_running: Never join a running request, not even the same ask: what it runs was read
                before this ask (an identity resolved since), or its worker already stopped the tunnel this
                ask sends on again, and only closes: joined, the ask would settle with it and nothing would run.

        Returns:
            The answer.
        """
        asked = RunRequest.ask(RunKind.TUNNEL, trigger, TunnelJob(action, tunnel_id), actor.account_id, self._clock())
        opened = self._store.runs.open_for_tunnel(tunnel_id)
        queued = next((request for request in opened if request.state is RequestState.QUEUED), None)
        running = () if behind_running else (one for one in opened if one.state is RequestState.RUNNING)
        # The one still to run first: the running one may be a worker that only closes.
        joinable = next((one for one in (queued, *running) if one is not None and asked.joins(one)), None)
        event = "app.tunnels.asked"
        if joinable is not None:
            answer = RunAsked(uid=joinable.uid, state=ANSWERS[joinable.state], joined=True)
            event = "app.tunnels.joined"
        elif action is TunnelAction.RESCRAPE and queued is not None:
            # A start or a resume not admitted yet: it runs as the rescrape, the tunnel's one request.
            queued.rescrape_instead()
            self._store.runs.save(queued)
            answer = RunAsked(uid=queued.uid, state="queued", joined=True)
            event = "app.tunnels.turned_rescrape"
        else:
            self._store.runs.insert(asked)
            answer = RunAsked(uid=asked.uid, state="queued", joined=False)
        log.info(
            event,
            uid=answer.uid,
            tunnel_id=tunnel_id,
            action=action,
            trigger=trigger,
        )
        return answer

    def _read(self, tunnel_id: TunnelId) -> Tunnel:
        """Read a tunnel that must exist.

        Args:
            tunnel_id: The tunnel.

        Returns:
            The tunnel.

        Raises:
            TunnelNotFound: No such tunnel.
        """
        tunnel = self._store.tunnels.get(tunnel_id)
        if tunnel is None:
            raise TunnelNotFound(f"no tunnel {tunnel_id}")
        return tunnel

    def _authorise_target(self, actor: Actor, tunnel_id: TunnelId) -> None:
        """Refuse a relaunch of a tunnel that is not the actor's own.

        Args:
            actor: Who asks.
            tunnel_id: The tunnel.

        Raises:
            AppForbidden: ``right.missing`` (``acquisition.pilot.any``) for a tunnel of a follow the actor
                is no requester of, of no follow, or that does not exist — the refusal tells nothing of it.
        """
        if actor.holds(Right.ACQUISITION_PILOT_ANY):
            return
        tunnel = self._store.tunnels.get(tunnel_id)
        followed_id = None if tunnel is None else tunnel.followed_id
        if followed_id is not None and self._requesters is not None:
            if actor.is_requester(self._requesters.requesters_of(followed_id)):
                return
        raise _not_to_act_on()
