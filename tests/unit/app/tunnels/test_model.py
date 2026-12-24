"""Unit tests for the tunnel's rules (K4b P3, DESIGN § 2.2, § 2.5).

Every legal move and each illegal one; ``resumes`` derived from each reason; ``resume`` of a
running tunnel raises; ``close`` keeps the winner.
"""

from __future__ import annotations

import pytest

from personalscraper.app.tunnels.model import (
    BlockReason,
    ClosureReason,
    IllegalMove,
    LiftedBlock,
    Resumes,
    Rung,
    RungEntry,
    RungState,
    Tunnel,
    TunnelId,
    TunnelState,
)

_EXTERNAL = {
    BlockReason.RATIO_BELOW_THRESHOLD,
    BlockReason.INSUFFICIENT_SPACE,
    BlockReason.CONTENT_MISSING,
    BlockReason.LIBRARY_FULL,
    BlockReason.TRACKER_UNREACHABLE,
    BlockReason.PROVIDER_UNREACHABLE,
    BlockReason.PLEX_UNREACHABLE,
    BlockReason.CLIENT_UNREACHABLE,
}
# A refused tracker key waits on his hand too: only a key he replaces lifts it (row 948).
_JUDGEMENT = {
    BlockReason.IDENTITY_PENDING,
    BlockReason.PLEX_MATCH,
    BlockReason.STEP_ERROR,
    BlockReason.TRACKER_KEY_REFUSED,
}


def _queued() -> Tunnel:
    """A tunnel just opened.

    Returns:
        The tunnel, queued, on no rung.
    """
    return Tunnel(id=TunnelId("t-1"), created_at=100, updated_at=100)


def _running(rung: Rung = Rung.INGEST, now: int = 110) -> Tunnel:
    """A tunnel running on *rung*.

    Args:
        rung: The rung it runs.
        now: When it entered it.

    Returns:
        The tunnel.
    """
    tunnel = _queued()
    tunnel.advance(rung, now)
    return tunnel


def _blocked(reason: BlockReason = BlockReason.INSUFFICIENT_SPACE) -> Tunnel:
    """A tunnel blocked on its sort rung.

    Args:
        reason: Why it is blocked.

    Returns:
        The tunnel.
    """
    tunnel = _running(Rung.SORT)
    tunnel.block(reason, {"size": 10}, 120)
    return tunnel


def _closed() -> Tunnel:
    """A tunnel closed while queued.

    Returns:
        The tunnel.
    """
    tunnel = _queued()
    tunnel.close(ClosureReason.TORRENT_REMOVED, None, 120)
    return tunnel


def _done() -> Tunnel:
    """A tunnel that reached its end.

    Returns:
        The tunnel.
    """
    tunnel = _running(Rung.PLEX)
    tunnel.done(130)
    return tunnel


class TestResumes:
    """``resumes`` is derived from the reason's class."""

    def test_the_twelve_codes_split_into_external_and_judgement(self) -> None:
        """The closed set is DESIGN § 2.5's eleven codes and row 948's refused tracker key."""
        assert set(BlockReason) == _EXTERNAL | _JUDGEMENT
        assert len(BlockReason) == 12

    @pytest.mark.parametrize("reason", sorted(_EXTERNAL))
    def test_an_external_cause_resumes_on_its_own(self, reason: BlockReason) -> None:
        """A cause a probe sees lift resumes ``auto``.

        Args:
            reason: An external cause.
        """
        assert reason.resumes is Resumes.AUTO
        assert _blocked(reason).resumes is Resumes.AUTO

    @pytest.mark.parametrize("reason", sorted(_JUDGEMENT))
    def test_a_judgement_waits_for_a_hand(self, reason: BlockReason) -> None:
        """A pending decision, a Plex match or a step's error resumes ``hand``.

        Args:
            reason: A judgement.
        """
        assert reason.resumes is Resumes.HAND
        assert _blocked(reason).resumes is Resumes.HAND


class TestLegalMoves:
    """Each move a tunnel may make, and what it leaves."""

    def test_a_queued_tunnel_advances_and_runs(self) -> None:
        """``advance`` from queued: running on the rung, one stay opened."""
        tunnel = _running(Rung.INGEST, 110)
        assert tunnel.state is TunnelState.RUNNING
        assert tunnel.rung is Rung.INGEST
        assert tunnel.updated_at == 110
        assert tunnel.rungs == [RungEntry(Rung.INGEST, RungState.RUNNING, 110)]

    def test_a_running_tunnel_advances_to_the_next_rung(self) -> None:
        """``advance`` while running: the stay left done, the next one opened."""
        tunnel = _running(Rung.INGEST, 110)
        tunnel.advance(Rung.SORT, 120)
        assert tunnel.rung is Rung.SORT
        assert tunnel.rungs == [
            RungEntry(Rung.INGEST, RungState.DONE, 110, 120),
            RungEntry(Rung.SORT, RungState.RUNNING, 120),
        ]

    def test_a_running_tunnel_blocks(self) -> None:
        """``block``: the reason, its ``resumes``, the time and the details kept; the stay left blocked."""
        tunnel = _running(Rung.INGEST, 110)
        tunnel.block(BlockReason.RATIO_BELOW_THRESHOLD, {"tracker": "c411", "threshold": 1.0}, 120)
        assert tunnel.state is TunnelState.BLOCKED
        assert tunnel.block_reason is BlockReason.RATIO_BELOW_THRESHOLD
        assert tunnel.resumes is Resumes.AUTO
        assert tunnel.blocked_since == 120
        assert tunnel.block_details == {"tracker": "c411", "threshold": 1.0}
        assert tunnel.failed_step is None
        assert tunnel.rungs == [RungEntry(Rung.INGEST, RungState.BLOCKED, 110, 120)]

    def test_a_step_error_names_the_failed_step(self) -> None:
        """``step_error`` names the rung whose step failed."""
        tunnel = _running(Rung.SCRAPE, 110)
        tunnel.block(BlockReason.STEP_ERROR, {}, 120)
        assert tunnel.failed_step is Rung.SCRAPE

    def test_a_blocked_tunnel_resumes_queued_on_its_rung(self) -> None:
        """``resume``: queued again on the same rung, the block moved to the lifted ones."""
        tunnel = _blocked(BlockReason.INSUFFICIENT_SPACE)
        tunnel.resume(150)
        assert tunnel.state is TunnelState.QUEUED
        assert tunnel.rung is Rung.SORT
        assert tunnel.block_reason is None
        assert tunnel.resumes is None
        assert tunnel.blocked_since is None
        assert tunnel.block_details == {}
        assert tunnel.updated_at == 150
        assert tunnel.blocks == [LiftedBlock(Rung.SORT, BlockReason.INSUFFICIENT_SPACE, {"size": 10}, 120, 150)]

    def test_a_resumed_tunnel_reenters_its_rung(self) -> None:
        """After a resume, the same rung is entered again: a new stay beside the blocked one."""
        tunnel = _blocked()
        tunnel.resume(150)
        tunnel.advance(Rung.SORT, 160)
        assert tunnel.rungs == [
            RungEntry(Rung.SORT, RungState.BLOCKED, 110, 120),
            RungEntry(Rung.SORT, RungState.RUNNING, 160),
        ]

    def test_an_open_stay_is_left_unfinished(self) -> None:
        """``leave_unfinished``: the open stay closed as it stood, running; the tunnel still on its rung."""
        tunnel = _running(Rung.VERIFY, 110)
        tunnel.leave_unfinished(130)
        assert tunnel.rungs == [RungEntry(Rung.VERIFY, RungState.RUNNING, 110, 130)]
        assert (tunnel.state, tunnel.rung) == (TunnelState.RUNNING, Rung.VERIFY)

    def test_a_blocked_tunnel_cannot_leave_a_stay_unfinished(self) -> None:
        """A blocked tunnel has no worker on it: the move is illegal."""
        with pytest.raises(IllegalMove, match="leave.*blocked"):
            _blocked().leave_unfinished(200)

    def test_a_stay_left_done_is_not_touched_by_leave_unfinished(self) -> None:
        """No open stay (the last one passed): nothing changes."""
        tunnel = _running(Rung.VERIFY, 110)
        tunnel.pass_rung(120)
        tunnel.leave_unfinished(130)
        assert tunnel.rungs == [RungEntry(Rung.VERIFY, RungState.DONE, 110, 120)]

    @pytest.mark.parametrize("build", [_queued, _running, _blocked], ids=["queued", "running", "blocked"])
    def test_a_tunnel_on_its_way_closes_and_keeps_the_winner(self, build: object) -> None:
        """``close`` from queued, running or blocked: the reason, the winner and the time kept.

        Args:
            build: Builds the tunnel in the state under test.
        """
        assert callable(build)
        tunnel: Tunnel = build()
        tunnel.close(ClosureReason.SUPERSEDED, "Film.2160p", 200)
        assert tunnel.state is TunnelState.CLOSED
        assert tunnel.closure_reason is ClosureReason.SUPERSEDED
        assert tunnel.closure_winner == "Film.2160p"
        assert tunnel.closed_at == 200
        assert tunnel.updated_at == 200
        assert all(entry.left_at is not None for entry in tunnel.rungs)

    def test_a_closed_tunnel_records_its_folder_gone(self) -> None:
        """``folder_left`` on a closed tunnel: the time kept, the closure untouched."""
        tunnel = _closed()
        tunnel.folder_left(200)
        assert (tunnel.folder_left_at, tunnel.updated_at) == (200, 200)
        assert (tunnel.state, tunnel.closure_reason, tunnel.closed_at) == (
            TunnelState.CLOSED,
            ClosureReason.TORRENT_REMOVED,
            120,
        )

    @pytest.mark.parametrize(
        "build", [_queued, _running, _blocked, _done], ids=["queued", "running", "blocked", "done"]
    )
    def test_only_a_closed_tunnel_records_its_folder_gone(self, build: object) -> None:
        """Any other state holds no folder past its end: the move is illegal.

        Args:
            build: Builds the tunnel in the state under test.
        """
        assert callable(build)
        tunnel: Tunnel = build()
        with pytest.raises(IllegalMove, match="folder_left"):
            tunnel.folder_left(200)

    def test_a_running_tunnel_is_done(self) -> None:
        """``done`` from running: the last stay left done."""
        tunnel = _running(Rung.PLEX, 110)
        tunnel.done(130)
        assert tunnel.state is TunnelState.DONE
        assert tunnel.updated_at == 130
        assert tunnel.rungs == [RungEntry(Rung.PLEX, RungState.DONE, 110, 130)]

    def test_a_queued_tunnel_filed_by_hand_is_done(self) -> None:
        """``done`` from queued (DESIGN § 2.6): no stay was open, none is added."""
        tunnel = _queued()
        tunnel.done(200)
        assert tunnel.state is TunnelState.DONE
        assert tunnel.updated_at == 200
        assert tunnel.rungs == []

    def test_a_blocked_tunnel_filed_by_hand_is_done_and_keeps_its_block(self) -> None:
        """``done`` from blocked (DESIGN § 2.6): the blocked stay as it stood, the block named."""
        tunnel = _blocked()
        tunnel.done(200)
        assert tunnel.state is TunnelState.DONE
        assert tunnel.updated_at == 200
        assert tunnel.rungs == [RungEntry(Rung.SORT, RungState.BLOCKED, 110, 120)]
        assert tunnel.block_reason is BlockReason.INSUFFICIENT_SPACE
        assert tunnel.blocked_since == 120


class TestIllegalMoves:
    """Every move a state does not allow raises :class:`IllegalMove` and changes nothing."""

    @pytest.mark.parametrize(
        ("build", "move"),
        [
            (_queued, lambda t: t.block(BlockReason.STEP_ERROR, {}, 200)),
            (_queued, lambda t: t.resume(200)),
            (_running, lambda t: t.resume(200)),
            (_blocked, lambda t: t.advance(Rung.CLEAN, 200)),
            (_blocked, lambda t: t.block(BlockReason.STEP_ERROR, {}, 200)),
            (_closed, lambda t: t.advance(Rung.INGEST, 200)),
            (_closed, lambda t: t.block(BlockReason.STEP_ERROR, {}, 200)),
            (_closed, lambda t: t.resume(200)),
            (_closed, lambda t: t.close(ClosureReason.FILES_ABSENT, None, 200)),
            (_closed, lambda t: t.done(200)),
            (_done, lambda t: t.advance(Rung.INGEST, 200)),
            (_done, lambda t: t.block(BlockReason.STEP_ERROR, {}, 200)),
            (_done, lambda t: t.resume(200)),
            (_done, lambda t: t.close(ClosureReason.FILES_ABSENT, None, 200)),
            (_done, lambda t: t.done(200)),
        ],
        ids=[
            "queued-block",
            "queued-resume",
            "running-resume",
            "blocked-advance",
            "blocked-block",
            "closed-advance",
            "closed-block",
            "closed-resume",
            "closed-close",
            "closed-done",
            "done-advance",
            "done-block",
            "done-resume",
            "done-close",
            "done-done",
        ],
    )
    def test_the_move_raises_and_leaves_the_tunnel_as_it_was(self, build: object, move: object) -> None:
        """An illegal move is a programming error: it raises, the tunnel untouched.

        Args:
            build: Builds the tunnel in the state under test.
            move: The illegal move.
        """
        assert callable(build)
        assert callable(move)
        tunnel: Tunnel = build()
        before = Tunnel(**{name: getattr(tunnel, name) for name in Tunnel.__slots__})  # type: ignore[arg-type]
        before.rungs = list(tunnel.rungs)
        before.blocks = list(tunnel.blocks)
        with pytest.raises(IllegalMove):
            move(tunnel)
        assert tunnel == before

    def test_resume_of_a_running_tunnel_names_its_state(self) -> None:
        """The error says which move and from which state."""
        with pytest.raises(IllegalMove, match="resume.*running"):
            _running().resume(200)


def _filed_on_dispatch(now: int = 110) -> Tunnel:
    """A tunnel running on its dispatch, its filing complete five seconds after it entered it.

    Args:
        now: When it entered the dispatch.

    Returns:
        The tunnel.
    """
    tunnel = _running(Rung.DISPATCH, now)
    tunnel.filing_complete("/disk1/movies/Dune (2021)", now + 5)
    return tunnel


class TestAFiledDispatch:
    """Once its filing is complete, a tunnel's dispatch is passed, never run again."""

    def test_a_stay_left_open_ends_done_at_the_filing(self) -> None:
        """Its worker stopped after the filing: the stay ends done when the medium was filed."""
        tunnel = _filed_on_dispatch()

        assert tunnel.pass_filed_dispatch(900)

        assert tunnel.rungs == [RungEntry(Rung.DISPATCH, RungState.DONE, 110, 115)]
        assert (tunnel.state, tunnel.updated_at) == (TunnelState.RUNNING, 900)

    def test_a_blocked_stay_since_lifted_ends_done_when_it_was_left(self) -> None:
        """A failure after the filing blocked it: the stay ends done, the block kept among the lifted ones."""
        tunnel = _filed_on_dispatch()
        tunnel.block(BlockReason.STEP_ERROR, {}, 120)
        tunnel.resume(300)

        assert tunnel.pass_filed_dispatch(900)

        assert tunnel.rungs == [RungEntry(Rung.DISPATCH, RungState.DONE, 110, 120)]
        assert [block.reason for block in tunnel.blocks] == [BlockReason.STEP_ERROR]
        assert tunnel.state is TunnelState.QUEUED

    @pytest.mark.parametrize("case", ["not_filed", "another_rung", "already_done", "ended"])
    def test_nothing_else_is_passed(self, case: str) -> None:
        """A dispatch not filed or already done, a later rung or an ended tunnel: nothing changes.

        Args:
            case: Which.
        """
        tunnel = _running(Rung.DISPATCH) if case == "not_filed" else _filed_on_dispatch()
        if case == "another_rung":
            tunnel.advance(Rung.PLEX, 200)
        if case in ("already_done", "ended"):
            tunnel.pass_rung(200)
        if case == "ended":
            tunnel.done(210)
        before = (list(tunnel.rungs), tunnel.state, tunnel.updated_at)

        assert not tunnel.pass_filed_dispatch(900)

        assert (tunnel.rungs, tunnel.state, tunnel.updated_at) == before

    def test_a_filing_is_only_recorded_on_a_running_tunnel(self) -> None:
        """A queued tunnel files nothing."""
        with pytest.raises(IllegalMove, match="filing_complete.*queued"):
            _queued().filing_complete("/disk1/movies/Dune (2021)", 200)


class TestUnresume:
    """``unresume``: the resolve's inverse puts the tunnel back under the block it lifted (ruling O-14 A)."""

    def test_a_resumed_tunnel_is_blocked_again_as_it_was(self) -> None:
        """Back blocked on its rung, by the same reason and since the same time, the lift forgotten."""
        tunnel = _running(Rung.SCRAPE)
        tunnel.block(BlockReason.IDENTITY_PENDING, {"trigger": "mid_band"}, 120)
        tunnel.resume(150)

        tunnel.unresume(160)

        assert (tunnel.state, tunnel.rung, tunnel.block_reason) == (
            TunnelState.BLOCKED,
            Rung.SCRAPE,
            BlockReason.IDENTITY_PENDING,
        )
        assert (tunnel.resumes, tunnel.blocked_since, tunnel.block_details) == (
            Resumes.HAND,
            120,
            {"trigger": "mid_band"},
        )
        assert tunnel.blocks == []
        assert tunnel.updated_at == 160

    def test_a_step_error_names_its_failed_step_again(self) -> None:
        """A ``step_error`` put back names the rung whose step failed."""
        tunnel = _running(Rung.SCRAPE)
        tunnel.block(BlockReason.STEP_ERROR, {}, 120)
        tunnel.resume(150)

        tunnel.unresume(160)

        assert tunnel.failed_step is Rung.SCRAPE

    def test_a_tunnel_that_reentered_its_rung_is_not_put_back(self) -> None:
        """Once the rung ran again, the resume is spent."""
        tunnel = _running(Rung.SCRAPE)
        tunnel.block(BlockReason.IDENTITY_PENDING, {}, 120)
        tunnel.resume(150)
        tunnel.advance(Rung.SCRAPE, 160)

        with pytest.raises(IllegalMove, match="unresume"):
            tunnel.unresume(170)

    def test_a_tunnel_never_resumed_is_not_put_back(self) -> None:
        """A queued tunnel no block was lifted from has nothing to undo."""
        with pytest.raises(IllegalMove, match="moved since its last resume"):
            _queued().unresume(170)


class TestTheDecisionMoves:
    """The moves a decision's correction and dismiss make (review r1 of the decisions, findings 1 and 7)."""

    def test_a_tunnel_past_its_scrape_is_rewound_onto_it(self) -> None:
        """``rewind_to_identity``: its block lifted, it waits on its scrape by hand."""
        tunnel = _running(Rung.DISPATCH)
        tunnel.block(BlockReason.LIBRARY_FULL, {}, 120)

        tunnel.rewind_to_identity(150)

        assert (tunnel.state, tunnel.rung, tunnel.block_reason, tunnel.resumes) == (
            TunnelState.BLOCKED,
            Rung.SCRAPE,
            BlockReason.IDENTITY_PENDING,
            Resumes.HAND,
        )
        assert tunnel.blocks[-1].reason is BlockReason.LIBRARY_FULL
        assert tunnel.rungs[-1] == RungEntry(Rung.SCRAPE, RungState.BLOCKED, 150, 150)

    def test_a_filed_tunnel_is_not_rewound(self) -> None:
        """Its medium left the staging: a tunnel of its own corrects it."""
        tunnel = _running(Rung.DISPATCH)
        tunnel.filing_complete("/disk/Films/Dune (2021)", 120)
        tunnel.wait(130)

        with pytest.raises(IllegalMove, match="filed"):
            tunnel.rewind_to_identity(150)

    def test_a_dismissed_identity_passes_the_scrape(self) -> None:
        """``pass_identity``: queued, the scrape's stay done, the block among the lifted ones."""
        tunnel = _running(Rung.SCRAPE)
        tunnel.block(BlockReason.IDENTITY_PENDING, {}, 120)

        tunnel.pass_identity(150)

        assert (tunnel.state, tunnel.rung, tunnel.block_reason) == (TunnelState.QUEUED, Rung.SCRAPE, None)
        assert tunnel.rungs[-1].state is RungState.DONE
        assert tunnel.blocks[-1].reason is BlockReason.IDENTITY_PENDING

    def test_only_a_tunnel_waiting_on_its_identity_passes_it(self) -> None:
        """Another block is no decision's to lift."""
        with pytest.raises(IllegalMove, match="identity"):
            _blocked().pass_identity(150)

    def test_a_done_filing_tunnel_checks_plex_again(self) -> None:
        """``recheck_plex``: queued on the Plex rung, the block it ended under lifted."""
        tunnel = _running(Rung.DISPATCH)
        tunnel.filing_complete("/disk/Films/Dune (2021)", 120)
        tunnel.advance(Rung.PLEX, 130)
        tunnel.block(BlockReason.PLEX_MATCH, {}, 140)
        tunnel.done(150)

        tunnel.recheck_plex(160)

        assert (tunnel.state, tunnel.rung, tunnel.block_reason) == (TunnelState.QUEUED, Rung.PLEX, None)
        assert tunnel.blocks[-1].reason is BlockReason.PLEX_MATCH
