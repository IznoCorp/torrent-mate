"""Unit tests for :class:`DecisionService` — the decisions on the tunnel path (K4b P13b, DESIGN § 2.10).

The resolve writes the operator's choice and resumes the folder's tunnel, spawning nothing (the #287
runner is v0's); its inverse puts the decision and the tunnel back while the resumed scrape has not
begun (ruling O-14 A), and is refused ``decision.started`` after; « Corriger » on a filed medium opens
a new tunnel on its library folder, waiting on its scrape, which runs forced and in place (ruling O-11
A). Row 119: a tunnel blocked on its Plex check is never rescraped (its medium left the staging); its
medium is corrected through that new tunnel. Over a ``tmp_path`` ``app.db``, a migrated ``library.db``
and a fake provider search.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import patch

import pytest

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.decisions.search import ProviderSearchError
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.model import RequestState, TunnelAction, TunnelJob
from personalscraper.app.tunnels.decisions import (
    DecisionNotPending,
    DecisionNotSettled,
    DecisionService,
    DecisionStarted,
)
from personalscraper.app.tunnels.model import BlockReason, IllegalMove, Rung, Tunnel, TunnelId, TunnelState
from personalscraper.app.tunnels.service import TunnelService
from personalscraper.core.event_bus import EventBus
from personalscraper.indexer.db import apply_migrations, open_db
from personalscraper.indexer.migrations import MIGRATIONS_DIR
from personalscraper.scraper.decision_candidate import DecisionCandidate
from personalscraper.scraper.decision_writer import DecisionWriter

_SYSTEM = Actor.system(
    InstanceCeiling(forbidden=frozenset(), read_only=False), account_id=AccountId("account-admin"), name="admin"
)

_CANDIDATES = json.dumps(
    [
        {"provider": "tmdb", "provider_id": 27205, "title": "Inception", "year": 2010, "score": 0.7},
        {"provider": "tmdb", "provider_id": 64956, "title": "Inception: The Cobol Job", "year": 2010, "score": 0.6},
    ]
)

_FRESH = [DecisionCandidate(provider="tmdb", provider_id=27205, title="Inception", year=2010, score=0.9)]


class _Search:
    """A provider search that answers the same candidates, or fails."""

    def __init__(self) -> None:
        """Answer :data:`_FRESH`; record each search."""
        self.calls: list[tuple[str, str, int | None]] = []
        self.fails = False

    def __call__(self, media_kind: str, title: str, year: int | None) -> list[DecisionCandidate]:
        """Search.

        Args:
            media_kind: The kind.
            title: The title.
            year: The year.

        Returns:
            The candidates.

        Raises:
            ProviderSearchError: When told to fail.
        """
        self.calls.append((media_kind, title, year))
        if self.fails:
            raise ProviderSearchError("down")
        return list(_FRESH)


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
def db_path(tmp_path: Path) -> Path:
    """A library index migrated to the latest version.

    Args:
        tmp_path: The test's temporary directory.

    Returns:
        The index's path.
    """
    path = tmp_path / "lib.db"
    conn = open_db(path, event_bus=EventBus())
    apply_migrations(conn, MIGRATIONS_DIR)
    conn.close()
    return path


@pytest.fixture
def staging(tmp_path: Path) -> Path:
    """The staging root.

    Args:
        tmp_path: The test's temporary directory.

    Returns:
        ``<tmp>/staging``, created.
    """
    root = tmp_path / "staging"
    root.mkdir()
    return root


@pytest.fixture
def tunnels(store: AppStore) -> TunnelService:
    """The tunnels' service, its clock fixed at epoch 2000.

    Args:
        store: The store.

    Returns:
        The service.
    """
    return TunnelService(store=store, event_bus=EventBus(), clock=lambda: 2000.0)


@pytest.fixture
def search() -> _Search:
    """The fake provider search.

    Returns:
        It.
    """
    return _Search()


@pytest.fixture
def service(db_path: Path, store: AppStore, tunnels: TunnelService, search: _Search, staging: Path) -> DecisionService:
    """The decisions' service over the test's stores.

    Args:
        db_path: The library index.
        store: The store.
        tunnels: The tunnels' service.
        search: The fake search.
        staging: The staging root.

    Returns:
        The service; the tunnels it opens are named ``opened-<n>``.
    """
    counter = iter(range(1, 100))
    return DecisionService(
        db_path=db_path,
        store=store,
        tunnels=tunnels,
        search=search,
        staging_root=staging,
        clock=lambda: 2000.0,
        new_id=lambda: TunnelId(f"opened-{next(counter)}"),
    )


def _pending(db_path: Path, folder: Path, kind: str = "movie") -> int:
    """File a pending decision for a folder, as the scrape does.

    Args:
        db_path: The library index.
        folder: The folder.
        kind: ``movie`` or ``tvshow``.

    Returns:
        Its id.
    """
    decision_id = DecisionWriter(db_path).upsert(folder, kind, "Inception", 2010, "mid_band", _CANDIDATES, "run-1")
    assert decision_id is not None
    return decision_id


def _row(db_path: Path, decision_id: int) -> dict[str, object]:
    """Read one decision row.

    Args:
        db_path: The library index.
        decision_id: Its key.

    Returns:
        The row, column name to value.
    """
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute("SELECT * FROM scrape_decision WHERE id = ?", (decision_id,)).fetchone()
    finally:
        conn.close()
    assert row is not None
    return dict(row)


def _awaiting(store: AppStore, folder: Path, tunnel_id: str = "tunnel-1") -> Tunnel:
    """Store a tunnel blocked on its scrape, awaiting its folder's decision.

    Args:
        store: The store.
        folder: Its folder in the staging.
        tunnel_id: Its id.

    Returns:
        The tunnel.
    """
    tunnel = Tunnel(
        id=TunnelId(tunnel_id), created_at=1000, updated_at=1000, info_hash="a" * 40, staging_path=str(folder)
    )
    tunnel.advance(Rung.SCRAPE, 1100)
    tunnel.block(BlockReason.IDENTITY_PENDING, {"trigger": "mid_band"}, 1200)
    store.tunnels.save(tunnel)
    return tunnel


def _filed(store: AppStore, staged: Path, library: Path, *, plex_block: BlockReason | None = None) -> Tunnel:
    """Store a tunnel that filed its medium into the library, done, or blocked on its Plex check.

    Args:
        store: The store.
        staged: The folder it held in the staging (its decision's folder).
        library: The library folder it filed into.
        plex_block: The Plex rung's block, if any; ``None`` for a tunnel done.

    Returns:
        The tunnel.
    """
    tunnel = Tunnel(
        id=TunnelId("filed-1"),
        created_at=1000,
        updated_at=1000,
        info_hash="b" * 40,
        wanted_id=4,
        followed_id=7,
        media_key="movie:tmdb:27205",
        release_name="Inception.2010.1080p",
        chosen_at=900,
        staging_path=str(staged),
    )
    tunnel.advance(Rung.DISPATCH, 1100)
    tunnel.filing_complete(str(library), 1150)
    tunnel.advance(Rung.PLEX, 1200)
    if plex_block is None:
        tunnel.done(1300)
    else:
        tunnel.block(plex_block, {}, 1300)
    store.tunnels.save(tunnel)
    return tunnel


def _requests(store: AppStore, tunnel_id: str) -> list[TunnelJob]:
    """The jobs of a tunnel's open requests.

    Args:
        store: The store.
        tunnel_id: The tunnel.

    Returns:
        Their jobs.
    """
    return [request.tunnel_job for request in store.runs.open_for_tunnel(TunnelId(tunnel_id))]


def _tunnel(store: AppStore, tunnel_id: str) -> Tunnel:
    """Read a tunnel back.

    Args:
        store: The store.
        tunnel_id: It.

    Returns:
        The tunnel.
    """
    tunnel = store.tunnels.get(TunnelId(tunnel_id))
    assert tunnel is not None
    return tunnel


# ---------------------------------------------------------------------------
# resolve
# ---------------------------------------------------------------------------


class TestResolve:
    """The resolve writes the operator's choice, then resumes the folder's tunnel."""

    def test_the_resolve_resumes_the_tunnel_and_spawns_nothing(
        self, service: DecisionService, store: AppStore, db_path: Path, staging: Path
    ) -> None:
        """The tunnel climbs on from its scrape; the #287 runner, its reservation and its spawn are never called."""
        folder = staging / "001-MOVIES" / "Inception 2010"
        decision_id = _pending(db_path, folder)
        _awaiting(store, folder)

        with (
            patch("subprocess.Popen") as popen,
            patch("personalscraper.app.decisions.reserve._reserve_decision_run") as reserve,
            patch("personalscraper.app.decisions.runner.main") as runner,
        ):
            answer = service.resolve(_SYSTEM, str(decision_id), "tmdb", 27205)

        popen.assert_not_called()
        reserve.assert_not_called()
        runner.assert_not_called()
        assert answer is not None and not answer.joined
        tunnel = _tunnel(store, "tunnel-1")
        assert tunnel.state is TunnelState.QUEUED
        assert tunnel.rung is Rung.SCRAPE
        assert _requests(store, "tunnel-1") == [TunnelJob(TunnelAction.RESUME, TunnelId("tunnel-1"))]
        row = _row(db_path, decision_id)
        assert row["status"] == "resolved"
        assert row["settled_by"] == "operator"
        assert json.loads(str(row["resolution_json"])) == {"provider": "tmdb", "provider_id": 27205, "via": "pick"}

    def test_a_folder_no_tunnel_carries_gets_one(
        self, service: DecisionService, store: AppStore, db_path: Path, staging: Path
    ) -> None:
        """A staged folder with no tunnel: one is opened on it and asked to start."""
        folder = staging / "001-MOVIES" / "Inception 2010"
        folder.mkdir(parents=True)
        decision_id = _pending(db_path, folder)

        answer = service.resolve(_SYSTEM, str(decision_id), "tmdb", 27205)

        assert answer is not None
        opened = _tunnel(store, "opened-1")
        assert opened.staging_path == str(folder)
        assert _requests(store, "opened-1") == [TunnelJob(TunnelAction.START, TunnelId("opened-1"))]

    def test_a_settled_decision_is_not_resolved_again(
        self, service: DecisionService, db_path: Path, staging: Path
    ) -> None:
        """Only a pending decision is resolved."""
        decision_id = _pending(db_path, staging / "Inception 2010")
        DecisionWriter(db_path).dismiss(decision_id)

        with pytest.raises(DecisionNotPending):
            service.resolve(_SYSTEM, str(decision_id), "tmdb", 27205)


# ---------------------------------------------------------------------------
# unresolve (O-14 A)
# ---------------------------------------------------------------------------


class TestUnresolve:
    """The resolve's inverse, until the resumed tunnel begins its scrape."""

    def test_before_the_scrape_the_decision_and_the_tunnel_wait_again(
        self, service: DecisionService, store: AppStore, db_path: Path, staging: Path
    ) -> None:
        """Pending again, the tunnel back to ``identity_pending`` on its scrape, its resume given up."""
        folder = staging / "001-MOVIES" / "Inception 2010"
        decision_id = _pending(db_path, folder)
        _awaiting(store, folder)
        service.resolve(_SYSTEM, str(decision_id), "tmdb", 27205)

        service.unresolve(_SYSTEM, str(decision_id))

        row = _row(db_path, decision_id)
        assert row["status"] == "pending"
        assert row["resolution_json"] is None
        assert row["settled_by"] is None
        tunnel = _tunnel(store, "tunnel-1")
        assert tunnel.state is TunnelState.BLOCKED
        assert tunnel.block_reason is BlockReason.IDENTITY_PENDING
        assert tunnel.rung is Rung.SCRAPE
        assert tunnel.blocks == []  # the lift is forgotten: the resolve is undone
        assert _requests(store, "tunnel-1") == []

    def test_after_the_scrape_began_it_is_refused(
        self, service: DecisionService, store: AppStore, db_path: Path, staging: Path
    ) -> None:
        """The resumed tunnel entered its scrape: refused ``decision.started``, nothing moved."""
        folder = staging / "001-MOVIES" / "Inception 2010"
        decision_id = _pending(db_path, folder)
        _awaiting(store, folder)
        service.resolve(_SYSTEM, str(decision_id), "tmdb", 27205)
        tunnel = _tunnel(store, "tunnel-1")
        tunnel.advance(Rung.SCRAPE, 2100)  # the worker began the scrape
        store.tunnels.save(tunnel)

        with pytest.raises(DecisionStarted) as refused:
            service.unresolve(_SYSTEM, str(decision_id))

        assert refused.value.code == "decision.started"
        assert refused.value.status == 409
        assert _row(db_path, decision_id)["status"] == "resolved"
        assert _tunnel(store, "tunnel-1").state is TunnelState.RUNNING

    def test_a_request_admitted_counts_as_begun(
        self, service: DecisionService, store: AppStore, db_path: Path, staging: Path
    ) -> None:
        """A worker on its way to the tunnel: its scrape is about to begin, refused."""
        folder = staging / "001-MOVIES" / "Inception 2010"
        decision_id = _pending(db_path, folder)
        _awaiting(store, folder)
        service.resolve(_SYSTEM, str(decision_id), "tmdb", 27205)
        request = store.runs.open_for_tunnel(TunnelId("tunnel-1"))[0]
        request.admit(4242, 2050.0)
        store.runs.save(request)

        with pytest.raises(DecisionStarted):
            service.unresolve(_SYSTEM, str(decision_id))

        assert _row(db_path, decision_id)["status"] == "resolved"

    def test_the_engine_s_match_is_no_resolve_to_undo(
        self, service: DecisionService, db_path: Path, staging: Path
    ) -> None:
        """A decision the engine settled was resolved by no one's hand: refused ``decision.not_settled``."""
        decision_id = DecisionWriter(db_path).record_engine_match(
            staging / "Inception 2010", "movie", "Inception", 2010, _CANDIDATES, "tmdb", 27205, None
        )
        assert decision_id is not None

        with pytest.raises(DecisionNotSettled):
            service.unresolve(_SYSTEM, str(decision_id))


# ---------------------------------------------------------------------------
# reopen (O-11 A) and row 119
# ---------------------------------------------------------------------------


class TestReopen:
    """« Corriger »: pending again with fresh candidates, a filed medium corrected in place."""

    def test_a_filed_medium_opens_a_new_tunnel_on_its_library_folder(
        self, service: DecisionService, store: AppStore, db_path: Path, staging: Path, tmp_path: Path
    ) -> None:
        """A new tunnel on the library folder, on its scrape, waiting for the choice; the decision moves there."""
        staged = staging / "001-MOVIES" / "Inception (2010)"
        library = tmp_path / "disk_a" / "Films" / "Inception (2010)"
        decision_id = _pending(db_path, staged)
        DecisionWriter(db_path).resolve(decision_id, "tmdb", 27205)
        _filed(store, staged, library)

        reopened = service.reopen(_SYSTEM, str(decision_id))

        assert reopened.folder == str(library)
        assert reopened.candidates_count == 1
        correction = _tunnel(store, "opened-1")
        assert correction.rung is Rung.SCRAPE
        assert correction.state is TunnelState.BLOCKED
        assert correction.block_reason is BlockReason.IDENTITY_PENDING
        assert correction.staging_path == str(library)
        assert correction.filed_path == str(library)
        assert correction.filed  # its scrape runs in place: no rung of the staging
        assert correction.media_key == "movie:tmdb:27205"
        assert correction.wanted_id == 4
        row = _row(db_path, decision_id)
        assert row["status"] == "pending"
        assert row["staging_path"] == str(library)
        assert json.loads(str(row["resolution_json"]))["provider_id"] == 27205  # the choice kept

    def test_the_correction_s_resolve_resumes_it_from_its_scrape(
        self, service: DecisionService, store: AppStore, db_path: Path, staging: Path, tmp_path: Path
    ) -> None:
        """The operator's choice sends the correction on, from its scrape: forced, in place."""
        staged = staging / "001-MOVIES" / "Inception (2010)"
        library = tmp_path / "disk_a" / "Films" / "Inception (2010)"
        decision_id = _pending(db_path, staged)
        DecisionWriter(db_path).resolve(decision_id, "tmdb", 27205)
        _filed(store, staged, library)
        service.reopen(_SYSTEM, str(decision_id))

        service.resolve(_SYSTEM, str(decision_id), "tmdb", 64956)

        correction = _tunnel(store, "opened-1")
        assert correction.state is TunnelState.QUEUED
        assert correction.rung is Rung.SCRAPE
        assert _requests(store, "opened-1") == [TunnelJob(TunnelAction.RESUME, TunnelId("opened-1"))]

    def test_a_staged_medium_is_reopened_where_it_is(
        self, service: DecisionService, store: AppStore, db_path: Path, staging: Path, search: _Search
    ) -> None:
        """Not filed: pending again on its folder, no tunnel opened; a failed search keeps its candidates."""
        folder = staging / "001-MOVIES" / "Inception 2010"
        decision_id = _pending(db_path, folder)
        DecisionWriter(db_path).resolve(decision_id, "tmdb", 27205)
        search.fails = True

        reopened = service.reopen(_SYSTEM, str(decision_id))

        assert reopened.folder == str(folder)
        assert reopened.candidates_count == 2
        assert store.tunnels.get(TunnelId("opened-1")) is None
        assert _row(db_path, decision_id)["status"] == "pending"

    def test_a_pending_decision_is_not_reopened(self, service: DecisionService, db_path: Path, staging: Path) -> None:
        """Only a settled decision is corrected."""
        decision_id = _pending(db_path, staging / "Inception 2010")

        with pytest.raises(DecisionNotSettled):
            service.reopen(_SYSTEM, str(decision_id))

    @pytest.mark.parametrize("reason", [BlockReason.PLEX_MATCH, BlockReason.PLEX_UNREACHABLE])
    def test_row_119_a_tunnel_blocked_on_its_plex_check_is_corrected_by_a_new_tunnel(
        self,
        service: DecisionService,
        tunnels: TunnelService,
        store: AppStore,
        db_path: Path,
        staging: Path,
        tmp_path: Path,
        reason: BlockReason,
    ) -> None:
        """Never rescraped (its medium left the staging, its Plex block kept); « Corriger » opens its correction.

        Args:
            service: The decisions' service.
            tunnels: The tunnels' service.
            store: The store.
            db_path: The library index.
            staging: The staging root.
            tmp_path: The test's temporary directory.
            reason: The Plex rung's block.
        """
        staged = staging / "001-MOVIES" / "Inception (2010)"
        library = tmp_path / "disk_a" / "Films" / "Inception (2010)"
        decision_id = _pending(db_path, staged)
        DecisionWriter(db_path).resolve(decision_id, "tmdb", 27205)
        _filed(store, staged, library, plex_block=reason)

        with pytest.raises(IllegalMove, match="filed"):
            tunnels.rescrape(_SYSTEM, TunnelId("filed-1"))
        blocked = _tunnel(store, "filed-1")
        assert blocked.state is TunnelState.BLOCKED
        assert blocked.block_reason is reason
        assert _requests(store, "filed-1") == []

        service.reopen(_SYSTEM, str(decision_id))

        assert _tunnel(store, "filed-1").state is TunnelState.DONE  # its check passes to the correction
        correction = _tunnel(store, "opened-1")
        assert correction.filed_path == str(library)
        assert correction.block_reason is BlockReason.IDENTITY_PENDING

    def test_a_filing_tunnel_that_runs_refuses_the_correction(
        self, service: DecisionService, store: AppStore, db_path: Path, staging: Path, tmp_path: Path
    ) -> None:
        """The tunnel that filed the medium runs its Plex check: refused ``decision.started``, nothing moved."""
        staged = staging / "001-MOVIES" / "Inception (2010)"
        library = tmp_path / "disk_a" / "Films" / "Inception (2010)"
        decision_id = _pending(db_path, staged)
        DecisionWriter(db_path).resolve(decision_id, "tmdb", 27205)
        filed = _filed(store, staged, library, plex_block=BlockReason.PLEX_UNREACHABLE)
        filed.resume(1400)
        filed.advance(Rung.PLEX, 1500)
        store.tunnels.save(filed)

        with pytest.raises(DecisionStarted):
            service.reopen(_SYSTEM, str(decision_id))

        assert _row(db_path, decision_id)["status"] == "resolved"
        assert store.tunnels.get(TunnelId("opened-1")) is None


# ---------------------------------------------------------------------------
# read, dismiss, search
# ---------------------------------------------------------------------------


class TestRead:
    """Both lists, who settled each, the kept choice of a re-opened decision."""

    def test_the_lists_say_who_settled_each(self, service: DecisionService, db_path: Path, staging: Path) -> None:
        """The operator's resolve and dismiss, the engine's match (its route answered ``pick``), a pending one."""
        writer = DecisionWriter(db_path)
        resolved = _pending(db_path, staging / "A")
        writer.resolve(resolved, "tmdb", 27205)
        dismissed = _pending(db_path, staging / "B", kind="tvshow")
        writer.dismiss(dismissed)
        engine = writer.record_engine_match(staging / "C", "movie", "C", None, _CANDIDATES, "tmdb", 64956, None)
        pending = _pending(db_path, staging / "D")

        read = service.read(_SYSTEM)

        assert [decision.id for decision in read.pending] == [pending]
        by_id = {decision.id: decision for decision in read.settled}
        assert by_id[resolved].settled_by == "operator"
        assert by_id[resolved].choice is not None and by_id[resolved].choice.title == "Inception"
        assert by_id[dismissed].settled_by == "operator"
        assert by_id[dismissed].kind == "show"
        assert by_id[dismissed].choice is None
        assert engine is not None
        assert by_id[engine].settled_by == "engine"
        assert by_id[engine].choice is not None and by_id[engine].choice.via == "pick"

    def test_a_reopened_decision_marks_its_kept_choice(
        self, service: DecisionService, db_path: Path, staging: Path
    ) -> None:
        """Pending again, its earlier choice is the one it kept."""
        decision_id = _pending(db_path, staging / "Inception 2010")
        DecisionWriter(db_path).resolve(decision_id, "tmdb", 27205)
        service.reopen(_SYSTEM, str(decision_id))

        pending = service.read(_SYSTEM).pending

        assert pending[0].kept is not None
        assert (pending[0].kept.provider, pending[0].kept.provider_id) == ("tmdb", 27205)


def test_a_dismiss_is_the_operator_s(service: DecisionService, db_path: Path, staging: Path) -> None:
    """The folder left as it is: dismissed, settled by the operator."""
    decision_id = _pending(db_path, staging / "Inception 2010")

    service.dismiss(_SYSTEM, str(decision_id))

    row = _row(db_path, decision_id)
    assert (row["status"], row["settled_by"]) == ("dismissed", "operator")


def test_a_search_asks_the_providers_by_the_decision_s_kind(
    service: DecisionService, db_path: Path, staging: Path, search: _Search
) -> None:
    """The query searched under the decision's kind."""
    decision_id = _pending(db_path, staging / "Show", kind="tvshow")

    found = service.search(_SYSTEM, str(decision_id), "The Show")

    assert found == _FRESH
    assert search.calls == [("tvshow", "The Show", None)]


def test_an_unknown_decision_is_not_found(service: DecisionService) -> None:
    """An id no decision has."""
    with pytest.raises(Exception) as refused:
        service.dismiss(_SYSTEM, "999")

    assert getattr(refused.value, "code", None) == "decision.not_found"


def test_a_running_request_left_by_the_resolve_is_never_given_up(
    service: DecisionService, store: AppStore, db_path: Path, staging: Path
) -> None:
    """The refused inverse leaves the running request as it stands."""
    folder = staging / "001-MOVIES" / "Inception 2010"
    decision_id = _pending(db_path, folder)
    _awaiting(store, folder)
    service.resolve(_SYSTEM, str(decision_id), "tmdb", 27205)
    request = store.runs.open_for_tunnel(TunnelId("tunnel-1"))[0]
    request.admit(4242, 2050.0)
    store.runs.save(request)

    with pytest.raises(DecisionStarted):
        service.unresolve(_SYSTEM, str(decision_id))

    assert [r.state for r in store.runs.open_for_tunnel(TunnelId("tunnel-1"))] == [RequestState.RUNNING]
