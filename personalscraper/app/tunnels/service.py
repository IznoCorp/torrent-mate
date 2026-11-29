"""``TunnelService``: start, resume, requeue, rescrape and abandon a tunnel (K4b DESIGN § 2.1, § 2.3).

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
abandoned; a join moves nothing and announces nothing.

Nothing here asks a tunnel on its own: the arrivals (P8) start them, the lift watch (P9) resumes
them, and with ``pipeline.tunnels.enabled`` false the supervisor admits none.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Final

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.authorise import requires
from personalscraper.app.accounts.rights import Right
from personalscraper.app.errors import AppForbidden, RefusalCode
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
from personalscraper.app.tunnels.events import TunnelDone, TunnelQueued, TunnelResumed, identity_of
from personalscraper.app.tunnels.model import BlockReason, IllegalMove, Resumes, Tunnel, TunnelId, TunnelState
from personalscraper.core.event_bus import EventBus
from personalscraper.logger import get_logger

__all__ = ["TunnelNotFound", "TunnelService"]

log = get_logger("app.tunnels.service")

#: The states a resume, a requeue or a rescrape answers with a join: the tunnel is already on its way.
_ON_ITS_WAY: Final = frozenset({TunnelState.QUEUED, TunnelState.RUNNING})


class TunnelNotFound(LookupError):
    """No tunnel has the id asked."""


class TunnelService:
    """Moves tunnels and asks their runs of the supervisor."""

    def __init__(
        self,
        *,
        store: AppStore,
        event_bus: EventBus,
        clock: Callable[[], float] = time.time,
        requesters: RequesterLookup | None = None,
    ) -> None:
        """Build the service; nothing is opened until the first call.

        Args:
            store: The environment's ``app.db`` (the tunnels and the queue).
            event_bus: Where the tunnels' moves are announced.
            clock: The epoch clock.
            requesters: Who asked for a follow, to judge whether a tunnel is the actor's own; ``None``
                knows nobody, so only ``acquisition.pilot.any`` relaunches a tunnel by hand.
        """
        self._store = store
        self._bus = event_bus
        self._clock = clock
        self._requesters = requesters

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
            if stored.state not in _ON_ITS_WAY:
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
            IllegalMove: The tunnel has ended (closed or done).
            AppForbidden: ``right.missing``, ``instance.forbidden_write`` or ``instance.read_only``.
        """
        return self._relaunch(actor, tunnel_id, TunnelAction.RESUME, trigger)

    @requires("runPipeline")
    def lift(self, actor: Actor, seen: Tunnel) -> RunAsked | None:
        """Resume a tunnel on the block the lift watch probed, and on no other (the lift watch's act).

        The watch reads the blocked tunnels, then probes, which can wait out a dead service's
        timeouts: meanwhile the tunnel may have been resumed by hand, run and blocked again. Under
        one transaction, the stored block is compared to the one seen — its cause, its time, still
        ``resumes`` auto — and the tunnel resumed only when they are the same block.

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
                and tunnel.resumes is Resumes.AUTO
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
            answer = self._ask(actor, seen.id, TunnelAction.RESUME, RunTrigger.SYSTEM)
        assert lifted is not None  # the block compared equal to the one seen, a cause of its own
        self._bus.emit(TunnelResumed(**identity_of(tunnel), reason=lifted))
        return answer

    @requires("requeueJourney")
    def requeue(self, actor: Actor, tunnel_id: TunnelId) -> RunAsked:
        """Relaunch a tunnel by hand, from the rung it stopped on.

        Args:
            actor: Who asks; the tunnel must be its own (a requester of its follow) or it holds
                ``acquisition.pilot.any``.
            tunnel_id: The tunnel.

        Returns:
            The request answering the ask.

        Raises:
            TunnelNotFound: No such tunnel.
            IllegalMove: The tunnel has ended.
            AppForbidden: ``right.missing`` (``acquisition.pilot.any`` for a tunnel not its own),
                before anything moves.
        """
        self._authorise_target(actor, tunnel_id)
        return self._relaunch(actor, tunnel_id, TunnelAction.RESUME, RunTrigger.WEB)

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
            IllegalMove: The tunnel has ended.
            AppForbidden: ``right.missing``, before anything moves.
        """
        self._authorise_target(actor, tunnel_id)
        return self._relaunch(actor, tunnel_id, TunnelAction.RESCRAPE, RunTrigger.WEB)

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
            IllegalMove: The tunnel runs (its worker is on it, or its request is admitted), or has ended.
            AppForbidden: ``right.missing``, ``instance.forbidden_write`` or ``instance.read_only``.
        """
        now = self._clock()
        with self._store.immediate():
            tunnel = self._read(tunnel_id)
            requests = self._store.runs.open_for_tunnel(tunnel_id)
            # A request admitted is a worker on its way to the tunnel, even before its first rung moves it.
            if tunnel.state is TunnelState.RUNNING or any(r.state is RequestState.RUNNING for r in requests):
                raise IllegalMove(f"abandon of tunnel {tunnel_id} refused: it is running")
            for request in requests:
                request.abandon(now)
                self._store.runs.save(request)
            tunnel.done(int(now))
            self._store.tunnels.save(tunnel)
        log.info("app.tunnels.abandoned", tunnel_id=tunnel_id, account_id=actor.account_id)
        self._bus.emit(TunnelDone(**identity_of(tunnel)))
        return tunnel

    def _relaunch(self, actor: Actor, tunnel_id: TunnelId, action: TunnelAction, trigger: RunTrigger) -> RunAsked:
        """Lift the tunnel's block, if it is blocked, and ask its run; join it when it is on its way.

        Args:
            actor: Who asks.
            tunnel_id: The tunnel.
            action: Resume or rescrape.
            trigger: What the ask comes from.

        Returns:
            The request answering the ask.

        Raises:
            TunnelNotFound: No such tunnel.
            IllegalMove: The tunnel has ended.
        """
        lifted: BlockReason | None = None
        with self._store.immediate():
            tunnel = self._read(tunnel_id)
            if tunnel.state not in _ON_ITS_WAY:
                lifted = tunnel.block_reason
                tunnel.resume(int(self._clock()))
                self._store.tunnels.save(tunnel)
            answer = self._ask(actor, tunnel_id, action, trigger)
        if lifted is not None:
            self._bus.emit(TunnelResumed(**identity_of(tunnel), reason=lifted))
        return answer

    def _ask(self, actor: Actor, tunnel_id: TunnelId, action: TunnelAction, trigger: RunTrigger) -> RunAsked:
        """Queue the tunnel's request, or answer with the one of that tunnel queued or running.

        A rescrape joins only a rescrape: over a start or a resume still queued it takes that
        request's place (its action becomes the rescrape); over one running, it is queued behind it,
        the tunnel's lock serialising the two. Runs inside the caller's transaction.

        Args:
            actor: Who asks.
            tunnel_id: The tunnel.
            action: What the request asks.
            trigger: What the ask comes from.

        Returns:
            The answer.
        """
        asked = RunRequest.ask(RunKind.TUNNEL, trigger, TunnelJob(action, tunnel_id), actor.account_id, self._clock())
        opened = self._store.runs.open_for_tunnel(tunnel_id)
        joinable = next((request for request in opened if asked.joins(request)), None)
        queued = next((request for request in opened if request.state is RequestState.QUEUED), None)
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
        raise AppForbidden(
            "The signed-in account may not act on this tunnel.",
            code=RefusalCode.RIGHT_MISSING,
            params={"rights": [Right.ACQUISITION_PILOT_ANY.value]},
        )
