"""Unit tests for :class:`TunnelService` — start, resume, requeue, rescrape, abandon (K4b P7, DESIGN § 2.3).

Each act moves the tunnel and asks its run in one transaction; an ask for a tunnel already queued or
running joins that request (the only « refusal » § 6 allows, answered as a join). Over a
``tmp_path`` ``app.db`` and the test's clock.
"""

from __future__ import annotations

from collections.abc import Collection, Iterator
from dataclasses import replace
from pathlib import Path

import pytest

from personalscraper.app.accounts.actor import Actor, RoleKind
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId, RoleId
from personalscraper.app.accounts.rights import Right
from personalscraper.app.errors import AppForbidden
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.model import (
    RequestState,
    RunKind,
    RunTrigger,
    Settlement,
    TunnelAction,
    TunnelJob,
)
from personalscraper.app.tunnels.blocks import DETAIL_STEP_REASON, step_reason_json
from personalscraper.app.tunnels.model import BlockReason, IllegalMove, Rung, Tunnel, TunnelId, TunnelState
from personalscraper.app.tunnels.service import TunnelNotFound, TunnelService
from personalscraper.app.tunnels.typed_year import typed_year, year_details
from personalscraper.core.event_bus import EventBus
from personalscraper.reports.reasons import StepReason, StepReasonCode

_SYSTEM = Actor.system(
    InstanceCeiling(forbidden=frozenset(), read_only=False), account_id=AccountId("account-admin"), name="admin"
)


class _Requesters:
    """Who asked for each follow."""

    def __init__(self, by_follow: dict[int, Collection[str]]) -> None:
        """Hold the table.

        Args:
            by_follow: The requesters of each follow.
        """
        self._by_follow = by_follow

    def requesters_of(self, followed_id: int) -> Collection[str]:
        """The accounts that asked for a follow.

        Args:
            followed_id: The follow.

        Returns:
            Its requesters.
        """
        return self._by_follow.get(followed_id, ())


def _pilot(account: str, *rights: Right) -> Actor:
    """A signed-in account holding *rights*.

    Args:
        account: Its id.
        *rights: What it holds.

    Returns:
        The actor.
    """
    return Actor(
        account_id=AccountId(account),
        name=account,
        role_id=RoleId("household"),
        role_kind=RoleKind.ORDINARY,
        role_rights=frozenset(rights),
        ceiling=InstanceCeiling(forbidden=frozenset(), read_only=False),
    )


@pytest.fixture
def store(tmp_path: Path) -> Iterator[AppStore]:
    """A fresh ``app.db`` on ``tmp_path``.

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The store.
    """
    app_store = AppStore(tmp_path / "app.db")
    try:
        yield app_store
    finally:
        app_store.close()


@pytest.fixture
def service(store: AppStore) -> TunnelService:
    """The service over the store; follow 7 was asked by ``account-own``.

    Args:
        store: The store.

    Returns:
        The service, its clock fixed at epoch 2000.
    """
    return TunnelService(
        store=store, event_bus=EventBus(), clock=lambda: 2000.0, requesters=_Requesters({7: ["account-own"]})
    )


def _tunnel(tunnel_id: str = "tunnel-1", *, followed_id: int | None = 7) -> Tunnel:
    """A new tunnel, queued, as an arrival opens it.

    Args:
        tunnel_id: Its id.
        followed_id: The follow it belongs to.

    Returns:
        The tunnel.
    """
    return Tunnel(id=TunnelId(tunnel_id), created_at=1000, updated_at=1000, info_hash="a" * 40, followed_id=followed_id)


def _blocked(store: AppStore, rung: Rung = Rung.SCRAPE) -> Tunnel:
    """Store a tunnel blocked ``step_error`` on *rung*.

    Args:
        store: The store.
        rung: Where it is blocked.

    Returns:
        The tunnel.
    """
    tunnel = _tunnel()
    tunnel.advance(rung, 1100)
    tunnel.block(BlockReason.STEP_ERROR, {"error": "boom"}, 1200)
    store.tunnels.save(tunnel)
    return tunnel


def _jobs(store: AppStore) -> list[tuple[RequestState, TunnelJob]]:
    """Every tunnel request in the queue, with its job.

    Args:
        store: The store.

    Returns:
        ``(state, job)`` per request, queued then running.
    """
    requests = [*store.runs.queued(), *store.runs.running()]
    return [(request.state, request.tunnel_job) for request in requests if request.kind is RunKind.TUNNEL]


class TestStart:
    """An arrival opens its tunnel and asks its run."""

    def test_start_saves_the_tunnel_and_asks_its_run(self, service: TunnelService, store: AppStore) -> None:
        """The tunnel is stored queued; one tunnel request is queued for it, asked by the system."""
        asked = service.start(_SYSTEM, _tunnel())

        assert not asked.joined
        stored = store.tunnels.get(TunnelId("tunnel-1"))
        assert stored is not None and stored.state is TunnelState.QUEUED
        request = store.runs.get(asked.uid)
        assert request is not None
        assert (request.kind, request.trigger) == (RunKind.TUNNEL, RunTrigger.SYSTEM)
        assert request.tunnel_job == TunnelJob(TunnelAction.START, "tunnel-1")

    def test_a_second_start_of_the_same_tunnel_joins_it(self, service: TunnelService, store: AppStore) -> None:
        """Two asks for one tunnel are one request."""
        first = service.start(_SYSTEM, _tunnel())
        second = service.start(_SYSTEM, _tunnel())

        assert second.joined and second.uid == first.uid
        assert len(_jobs(store)) == 1

    def test_an_ask_joins_a_running_request_of_its_tunnel(self, service: TunnelService, store: AppStore) -> None:
        """A tunnel's request already running answers the next ask for it: no second request."""
        first = service.start(_SYSTEM, _tunnel())
        request = store.runs.get(first.uid)
        assert request is not None
        request.admit(4000, 2000.0)
        store.runs.save(request)

        again = service.resume(_SYSTEM, TunnelId("tunnel-1"))

        assert again.joined and again.uid == first.uid
        assert again.state == "running"


class TestResume:
    """A blocked tunnel is resumed: queued again on its rung, its run asked."""

    def test_resume_of_a_blocked_tunnel_queues_it_and_asks_a_resume(
        self, service: TunnelService, store: AppStore
    ) -> None:
        """Blocked on scrape: resumed, the tunnel is queued on scrape, its block kept among the lifted ones."""
        _blocked(store)

        asked = service.resume(_SYSTEM, TunnelId("tunnel-1"))

        tunnel = store.tunnels.get(TunnelId("tunnel-1"))
        assert tunnel is not None
        assert (tunnel.state, tunnel.rung) == (TunnelState.QUEUED, Rung.SCRAPE)
        assert [block.reason for block in tunnel.blocks] == [BlockReason.STEP_ERROR]
        assert not asked.joined
        assert _jobs(store) == [(RequestState.QUEUED, TunnelJob(TunnelAction.RESUME, "tunnel-1"))]

    def test_resume_of_a_queued_tunnel_joins_its_request(self, service: TunnelService, store: AppStore) -> None:
        """A resume asked of a tunnel already queued joins it: nothing moves, no second request."""
        first = service.start(_SYSTEM, _tunnel())

        again = service.resume(_SYSTEM, TunnelId("tunnel-1"))

        assert again.joined and again.uid == first.uid
        assert len(_jobs(store)) == 1

    def test_resume_of_an_ended_tunnel_is_refused(self, service: TunnelService, store: AppStore) -> None:
        """A tunnel done has nothing left to run: the move is illegal, nothing is asked."""
        tunnel = _tunnel()
        tunnel.done(1500)
        store.tunnels.save(tunnel)

        with pytest.raises(IllegalMove):
            service.resume(_SYSTEM, TunnelId("tunnel-1"))
        assert _jobs(store) == []

    def test_an_unknown_tunnel_is_not_found(self, service: TunnelService) -> None:
        """No such tunnel: ``TunnelNotFound``."""
        with pytest.raises(TunnelNotFound):
            service.resume(_SYSTEM, TunnelId("nobody"))


class TestRequeueAndRescrape:
    """A person relaunches a tunnel error, from its rung or back from its scrape."""

    def test_requeue_resumes_the_tunnel_by_hand(self, service: TunnelService, store: AppStore) -> None:
        """A requester of the follow relaunches its tunnel: queued, a resume asked."""
        _blocked(store)

        service.requeue(_pilot("account-own", Right.ACQUISITION_PILOT_OWN), TunnelId("tunnel-1"))

        assert _jobs(store) == [(RequestState.QUEUED, TunnelJob(TunnelAction.RESUME, "tunnel-1"))]

    def test_rescrape_asks_a_rescrape(self, service: TunnelService, store: AppStore) -> None:
        """A rescrape resumes the tunnel and asks its run back from the scrape."""
        _blocked(store, Rung.VERIFY)

        service.rescrape(_pilot("account-own", Right.ACQUISITION_PILOT_OWN), TunnelId("tunnel-1"))

        assert _jobs(store) == [(RequestState.QUEUED, TunnelJob(TunnelAction.RESCRAPE, "tunnel-1"))]

    def test_a_pilot_of_someone_else_s_follow_is_refused(self, service: TunnelService, store: AppStore) -> None:
        """``acquisition.pilot.own`` on a follow the account did not ask for: refused, nothing moves."""
        _blocked(store)

        with pytest.raises(AppForbidden):
            service.requeue(_pilot("account-other", Right.ACQUISITION_PILOT_OWN), TunnelId("tunnel-1"))

        tunnel = store.tunnels.get(TunnelId("tunnel-1"))
        assert tunnel is not None and tunnel.state is TunnelState.BLOCKED
        assert _jobs(store) == []

    def test_pilot_any_relaunches_any_tunnel(self, service: TunnelService, store: AppStore) -> None:
        """``acquisition.pilot.any`` relaunches a tunnel of a follow it did not ask for."""
        _blocked(store)

        service.requeue(_pilot("account-other", Right.ACQUISITION_PILOT_ANY), TunnelId("tunnel-1"))

        assert len(_jobs(store)) == 1


class TestAbandon:
    """« Abandonner »: the tunnel ends, its queued run given up."""

    def test_abandon_ends_the_tunnel_and_gives_up_its_queued_run(self, service: TunnelService, store: AppStore) -> None:
        """A queued tunnel abandoned: done, and its queued request settled ``abandoned``."""
        asked = service.start(_SYSTEM, _tunnel())

        service.abandon(_SYSTEM, TunnelId("tunnel-1"))

        tunnel = store.tunnels.get(TunnelId("tunnel-1"))
        assert tunnel is not None and tunnel.state is TunnelState.DONE
        request = store.runs.get(asked.uid)
        assert request is not None
        assert (request.state, request.settlement) == (RequestState.SETTLED, Settlement.ABANDONED)

    def test_a_running_tunnel_cannot_be_abandoned(self, service: TunnelService, store: AppStore) -> None:
        """A tunnel whose worker runs is not abandoned under it: the move is refused."""
        tunnel = _tunnel()
        tunnel.advance(Rung.SORT, 1100)
        store.tunnels.save(tunnel)

        with pytest.raises(IllegalMove):
            service.abandon(_SYSTEM, TunnelId("tunnel-1"))

    def test_abandon_in_the_admission_window_is_an_illegal_move(self, service: TunnelService, store: AppStore) -> None:
        """Its request admitted, its worker not on a rung yet (the tunnel still queued): refused ``IllegalMove``."""
        asked = service.start(_SYSTEM, _tunnel())
        request = store.runs.get(asked.uid)
        assert request is not None
        request.admit(4000, 2000.0)
        store.runs.save(request)

        with pytest.raises(IllegalMove, match="running"):
            service.abandon(_SYSTEM, TunnelId("tunnel-1"))

        tunnel = store.tunnels.get(TunnelId("tunnel-1"))
        assert tunnel is not None and tunnel.state is TunnelState.QUEUED
        assert _state_of(store, asked.uid) is RequestState.RUNNING


def _state_of(store: AppStore, uid: str) -> RequestState:
    """Read a request's state.

    Args:
        store: The store.
        uid: The request.

    Returns:
        Its state.
    """
    request = store.runs.get(uid)  # type: ignore[arg-type] — a uid read back from an answer
    assert request is not None
    return request.state


def _admit(store: AppStore, uid: str) -> None:
    """Admit a queued request, as the supervisor does.

    Args:
        store: The store.
        uid: The request.
    """
    request = store.runs.get(uid)  # type: ignore[arg-type] — a uid read back from an answer
    assert request is not None
    request.admit(4000, 2000.0)
    store.runs.save(request)


class TestARescrapeOverAnOpenRequest:
    """A rescrape is not a duplicate of a start or a resume: it is never lost in a join (DESIGN § 2.3)."""

    def test_a_rescrape_over_a_queued_resume_turns_it_into_a_rescrape(
        self, service: TunnelService, store: AppStore
    ) -> None:
        """The queued request is the one that runs: its action becomes the rescrape, no second request."""
        _blocked(store, Rung.VERIFY)
        resumed = service.resume(_SYSTEM, TunnelId("tunnel-1"))

        asked = service.rescrape(_pilot("account-own", Right.ACQUISITION_PILOT_OWN), TunnelId("tunnel-1"))

        assert asked.uid == resumed.uid
        assert _jobs(store) == [(RequestState.QUEUED, TunnelJob(TunnelAction.RESCRAPE, "tunnel-1"))]

    def test_a_rescrape_over_a_running_start_queues_a_rescrape(self, service: TunnelService, store: AppStore) -> None:
        """The running request may be past the scrape: a rescrape of its own is queued behind it."""
        started = service.start(_SYSTEM, _tunnel())
        _admit(store, started.uid)

        asked = service.rescrape(_pilot("account-own", Right.ACQUISITION_PILOT_OWN), TunnelId("tunnel-1"))

        assert not asked.joined and asked.uid != started.uid
        assert _jobs(store) == [
            (RequestState.QUEUED, TunnelJob(TunnelAction.RESCRAPE, "tunnel-1")),
            (RequestState.RUNNING, TunnelJob(TunnelAction.START, "tunnel-1")),
        ]

    def test_a_second_rescrape_joins_the_queued_one(self, service: TunnelService, store: AppStore) -> None:
        """Behind a running start, two rescrapes asked are one queued rescrape."""
        started = service.start(_SYSTEM, _tunnel())
        _admit(store, started.uid)
        pilot = _pilot("account-own", Right.ACQUISITION_PILOT_OWN)
        first = service.rescrape(pilot, TunnelId("tunnel-1"))

        second = service.rescrape(pilot, TunnelId("tunnel-1"))

        assert second.joined and second.uid == first.uid
        assert len(_jobs(store)) == 2

    def test_a_resume_over_a_queued_rescrape_joins_it(self, service: TunnelService, store: AppStore) -> None:
        """A rescrape climbs from the scrape on: it covers a resume asked after it."""
        _blocked(store, Rung.VERIFY)
        rescraped = service.rescrape(_pilot("account-own", Right.ACQUISITION_PILOT_OWN), TunnelId("tunnel-1"))

        again = service.resume(_SYSTEM, TunnelId("tunnel-1"))

        assert again.joined and again.uid == rescraped.uid
        assert _jobs(store) == [(RequestState.QUEUED, TunnelJob(TunnelAction.RESCRAPE, "tunnel-1"))]


class TestARelaunchWhileTheWorkerThatBlockedCloses:
    """The block shows about two seconds before its request settles: a relaunch then is a run of its own."""

    def test_it_is_queued_behind_and_a_second_tap_joins_it(self, service: TunnelService, store: AppStore) -> None:
        """Joined to the request that is ending, it would settle with it and nothing would run."""
        ended = service.start(_SYSTEM, _tunnel())
        _admit(store, ended.uid)
        _blocked(store, Rung.DISPATCH)
        pilot = _pilot("account-own", Right.ACQUISITION_PILOT_OWN)

        asked = service.requeue(pilot, TunnelId("tunnel-1"))
        again = service.requeue(pilot, TunnelId("tunnel-1"))

        assert not asked.joined and asked.uid != ended.uid
        assert again.joined and again.uid == asked.uid
        assert [state for state, _ in _jobs(store)] == [RequestState.QUEUED, RequestState.RUNNING]

    def test_a_year_typed_then_runs_too(self, service: TunnelService, store: AppStore) -> None:
        """The other answers that lift a block follow the same rule."""
        ended = service.start(_SYSTEM, _tunnel())
        _admit(store, ended.uid)
        tunnel = _blocked(store, Rung.VERIFY)
        reason = StepReason(StepReasonCode.VERIFY_BLOCKED, {"name": "X", "checks": [], "missing": "year"})
        tunnel.block_details = {**tunnel.block_details, DETAIL_STEP_REASON: step_reason_json(reason)}
        store.tunnels.save(tunnel)

        asked = service.set_year(_pilot("account-own", Right.ACQUISITION_PILOT_OWN), TunnelId("tunnel-1"), 1950)

        assert not asked.joined and _state_of(store, asked.uid) is RequestState.QUEUED


def test_a_year_is_corrected_on_no_journey_of_another(store: AppStore, service: TunnelService) -> None:
    """Two requesters' releases on one folder: the one who may pilot its own only moves its own."""
    for name, followed_id, letter in (("own", 7, "a"), ("another", 8, "b")):
        tunnel = replace(_tunnel(name, followed_id=followed_id), info_hash=letter * 40, staging_path="/s/X (2091)")
        tunnel.advance(Rung.VERIFY, 1100)
        tunnel.block(BlockReason.STEP_ERROR, {"error": "no year"}, 1200)
        tunnel.block_details = {**tunnel.block_details, **year_details(tunnel, 2091)}
        tunnel.resume(1300)
        tunnel.advance(Rung.DISPATCH, 1400)
        tunnel.block(BlockReason.STEP_ERROR, {"error": "refused"}, 1500)
        store.tunnels.save(tunnel)

    service.set_year(_pilot("account-own", Right.ACQUISITION_PILOT_OWN), TunnelId("own"), 1950)

    own, another = store.tunnels.get(TunnelId("own")), store.tunnels.get(TunnelId("another"))
    assert own is not None and another is not None
    assert (own.state, typed_year(own)) == (TunnelState.QUEUED, 1950)
    assert (another.state, another.rung, typed_year(another)) == (TunnelState.BLOCKED, Rung.DISPATCH, 2091)
    assert store.runs.open_for_tunnel(TunnelId("another")) == ()
