"""Unit tests for :class:`DecisionService` — the decisions on the tunnel path (K4b P13b, DESIGN § 2.10).

The resolve writes the operator's choice and resumes the folder's tunnel, spawning nothing (the #287
runner is v0's); its inverse puts the decision and the tunnel back while the resumed scrape has not
begun (ruling O-14 A), and is refused ``decision.started`` after; « Corriger » on a filed medium opens
a new tunnel on its library folder, waiting on its scrape, which runs forced and in place (ruling O-11
A). Row 119: a tunnel blocked on its Plex check is never rescraped (its medium left the staging); its
medium is corrected through that new tunnel. Over a ``tmp_path`` ``app.db``, and a fake provider search.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager, nullcontext
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.acquisition.model import AcquisitionKey
from personalscraper.app.decisions.search import ProviderSearchError
from personalscraper.app.decisions.staged_medium import DecisionMedia, HeldIdentity
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.launcher import PAUSED_EXIT
from personalscraper.app.supervisor.model import (
    RequestState,
    RunKind,
    RunRequest,
    RunTrigger,
    TunnelAction,
    TunnelJob,
)
from personalscraper.app.supervisor.worker import tunnel_body
from personalscraper.app.tunnels.blocks import RungBlocked
from personalscraper.app.tunnels.decisions import (
    DecisionFolderTaken,
    DecisionMediumGone,
    DecisionNotPending,
    DecisionNotSettled,
    DecisionService,
    DecisionStarted,
)
from personalscraper.app.tunnels.events import DecisionsChanged
from personalscraper.app.tunnels.kernels import EngineKernels, RungRefused
from personalscraper.app.tunnels.model import (
    BlockReason,
    ClosureReason,
    FiledRelease,
    FilingUnit,
    IllegalMove,
    Rung,
    Tunnel,
    TunnelId,
    TunnelState,
)
from personalscraper.app.tunnels.service import MediumFiling, TunnelService
from personalscraper.app.tunnels.steps import RungKernels, TunnelRunContext, run_tunnel
from personalscraper.conf import ids as CID
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.disks import DiskConfig
from personalscraper.config import Settings
from personalscraper.core.app_store import ensure_app_schema
from personalscraper.core.event_bus import EventBus
from personalscraper.core.folder_renames import rename_folder
from personalscraper.core.identity import MediaRef
from personalscraper.core.run_history_port import RunErrorCode
from personalscraper.dispatch.media_index import IndexEntry, MediaIndex
from personalscraper.reports.reasons import StepReason, StepReasonCode
from personalscraper.scraper._match_score import MatchResult
from personalscraper.scraper.decision_candidate import DecisionCandidate
from personalscraper.scraper.decision_writer import DecisionWriter
from personalscraper.scraper.run import _write_decisions
from personalscraper.scraper.scraper import ScrapeResult
from personalscraper.verify.verifier import VerifyResult
from tests._destruction_journal import RecordingJournal
from tests.fixtures.config import CANONICAL_STAGING_DIRS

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
    """The ``app.db`` holding the decisions, migrated to the latest version (the store's own file).

    Args:
        tmp_path: The test's temporary directory.

    Returns:
        The store's path.
    """
    path = tmp_path / "app.db"
    ensure_app_schema(path)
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
def bus() -> EventBus:
    """The bus the decisions' service publishes on.

    Returns:
        It.
    """
    return EventBus()


@pytest.fixture
def service(
    db_path: Path, store: AppStore, tunnels: TunnelService, search: _Search, staging: Path, bus: EventBus
) -> DecisionService:
    """The decisions' service over the test's stores.

    Args:
        db_path: The library index.
        store: The store.
        tunnels: The tunnels' service.
        search: The fake search.
        staging: The staging root.
        bus: Where it publishes.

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
        bus=bus,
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


def _filed(
    store: AppStore,
    staged: Path,
    library: Path,
    *,
    plex_block: BlockReason | None = None,
    tunnel_id: str = "filed-1",
    info_hash: str = "b" * 40,
) -> Tunnel:
    """Store a tunnel that filed its medium into the library, done, or blocked on its Plex check.

    Args:
        store: The store.
        staged: The folder it held in the staging (its decision's folder).
        library: The library folder it filed into.
        plex_block: The Plex rung's block, if any; ``None`` for a tunnel done.
        tunnel_id: Its id.
        info_hash: Its torrent's hash (one per tunnel).

    Returns:
        The tunnel.
    """
    tunnel = Tunnel(
        id=TunnelId(tunnel_id),
        created_at=1000,
        updated_at=1000,
        info_hash=info_hash,
        wanted_id=4,
        followed_id=7,
        media_key="tmdb:27205",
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
        """The tunnel climbs on from its scrape; nothing is spawned."""
        folder = staging / "001-MOVIES" / "Inception 2010"
        decision_id = _pending(db_path, folder)
        _awaiting(store, folder)

        with patch("subprocess.Popen") as popen:
            answer = service.resolve(_SYSTEM, str(decision_id), "tmdb", 27205)

        popen.assert_not_called()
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
# a filed medium corrected by the choice alone
# ---------------------------------------------------------------------------


class TestCorrectAFiledMedium:
    """« Corriger » on a filed medium: the page writes nothing, the choice does it all, a refusal undoes it all."""

    @pytest.fixture
    def film(self, store: AppStore, db_path: Path, staging: Path, tmp_path: Path) -> tuple[int, Path]:
        """A film filed under the engine's own match, its Plex check waiting.

        Returns:
            Its decision and its library folder.
        """
        staged = staging / "001-MOVIES" / "Inception (2010)"
        library = tmp_path / "disk_a" / "Films" / "Inception (2010)"
        decision_id = DecisionWriter(db_path).record_engine_match(
            staged, "movie", "Inception", 2010, _CANDIDATES, "tmdb", 27205, None
        )
        assert decision_id is not None
        _filed(store, staged, library, plex_block=BlockReason.PLEX_MATCH)
        return decision_id, library

    def test_the_choice_alone_corrects_it(
        self, service: DecisionService, store: AppStore, db_path: Path, film: tuple[int, Path]
    ) -> None:
        """No reopen before it: one resolve opens the correction on the library folder and sends it to its scrape."""
        decision_id, library = film

        service.resolve(_SYSTEM, str(decision_id), "tmdb", 64956)

        row = _row(db_path, decision_id)
        assert (row["status"], row["staging_path"], row["settled_by"]) == ("resolved", str(library), "operator")
        assert json.loads(str(row["resolution_json"]))["provider_id"] == 64956
        assert _tunnel(store, "opened-1").state is TunnelState.QUEUED
        assert _requests(store, "opened-1") == [TunnelJob(TunnelAction.RESUME, TunnelId("opened-1"))]
        assert _tunnel(store, "filed-1").state is TunnelState.DONE

    def test_a_correction_its_scrape_refused_is_corrected_again(
        self, service: DecisionService, store: AppStore, db_path: Path, film: tuple[int, Path]
    ) -> None:
        """Another folder had the name: a second choice opens a correction of its own, and the first one ends."""
        decision_id, library = film
        service.resolve(_SYSTEM, str(decision_id), "tmdb", 64956)
        refused = _tunnel(store, "opened-1")
        for request in store.runs.open_for_tunnel(refused.id):
            request.abandon(2000.0)
            store.runs.save(request)
        refused.advance(Rung.SCRAPE, 2001)
        refused.block(BlockReason.STEP_ERROR, {"error": "taken"}, 2002)
        store.tunnels.save(refused)

        service.resolve(_SYSTEM, str(decision_id), "tmdb", 27205)

        again = _tunnel(store, "opened-2")
        assert (again.media_key, again.filed_path) == ("tmdb:27205", str(library))
        assert _tunnel(store, "opened-1").state is TunnelState.DONE
        assert json.loads(str(_row(db_path, decision_id)["resolution_json"]))["provider_id"] == 27205

    def test_a_choice_refused_gives_everything_back(
        self,
        service: DecisionService,
        store: AppStore,
        db_path: Path,
        film: tuple[int, Path],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The correction's journey is refused after the re-opening: the verdict and the Plex check are as before."""
        decision_id, _library = film
        before = {key: value for key, value in _row(db_path, decision_id).items() if key != "updated_at"}

        def refused(self: TunnelService, actor: Actor, tunnel_id: TunnelId) -> None:
            raise MediumFiling(tunnel_id)

        monkeypatch.setattr(TunnelService, "settle_identity", refused)
        with pytest.raises(MediumFiling):
            service.resolve(_SYSTEM, str(decision_id), "tmdb", 64956)

        after = {key: value for key, value in _row(db_path, decision_id).items() if key != "updated_at"}
        assert after == before
        assert _tunnel(store, "opened-1").state is TunnelState.DONE
        assert _tunnel(store, "filed-1").rung is Rung.PLEX
        assert _tunnel(store, "filed-1").state is TunnelState.QUEUED

    def test_a_filing_that_runs_refuses_the_choice(
        self, service: DecisionService, store: AppStore, db_path: Path, film: tuple[int, Path]
    ) -> None:
        """Its journey runs: refused ``decision.started``, nothing moved."""
        decision_id, _library = film
        running = _tunnel(store, "filed-1")
        running.resume(2000)
        running.advance(Rung.PLEX, 2001)
        store.tunnels.save(running)

        with pytest.raises(DecisionStarted):
            service.resolve(_SYSTEM, str(decision_id), "tmdb", 64956)

        assert _row(db_path, decision_id)["status"] == "resolved"
        assert json.loads(str(_row(db_path, decision_id)["resolution_json"]))["provider_id"] == 27205

    def test_left_as_it_is_keeps_its_verdict(
        self, service: DecisionService, store: AppStore, db_path: Path, film: tuple[int, Path]
    ) -> None:
        """Re-opened, then left « tel quel »: resolved again by the engine, so it can still be corrected."""
        decision_id, _library = film
        service.reopen(_SYSTEM, str(decision_id))

        assert service.dismiss(_SYSTEM, str(decision_id)) == "resolved"

        row = _row(db_path, decision_id)
        assert (row["status"], row["settled_by"]) == ("resolved", "engine")
        assert json.loads(str(row["resolution_json"]))["provider_id"] == 27205

    @pytest.mark.parametrize("left", ["pending", "dismissed"])
    def test_one_left_by_an_earlier_version_is_given_back(
        self, service: DecisionService, store: AppStore, db_path: Path, film: tuple[int, Path], left: str
    ) -> None:
        """Re-opened by the page and never answered, or dismissed: the watch cycle gives the verdict back."""
        decision_id, library = film
        service.reopen(_SYSTEM, str(decision_id))
        with closing(sqlite3.connect(db_path)) as conn, conn:
            conn.execute("UPDATE scrape_decision SET status = ?, created_at = 1 WHERE id = ?", (left, decision_id))

        assert service.end_left_corrections(_SYSTEM) == 1

        row = _row(db_path, decision_id)
        assert (row["status"], row["settled_by"], row["staging_path"]) == ("resolved", "engine", str(library))
        assert service.end_left_corrections(_SYSTEM) == 0
        if left == "pending":
            assert _tunnel(store, "opened-1").state is TunnelState.DONE

    def test_one_just_reopened_is_still_answered(
        self, service: DecisionService, db_path: Path, film: tuple[int, Path]
    ) -> None:
        """A page of the earlier version is open: its re-opening waits its ten minutes."""
        decision_id, _library = film
        service.reopen(_SYSTEM, str(decision_id))
        with closing(sqlite3.connect(db_path)) as conn, conn:
            conn.execute("UPDATE scrape_decision SET created_at = 1500 WHERE id = ?", (decision_id,))

        assert service.end_left_corrections(_SYSTEM) == 0
        assert _row(db_path, decision_id)["status"] == "pending"

    def test_a_staged_folder_left_as_it_is_is_no_correction(
        self, service: DecisionService, store: AppStore, db_path: Path, staging: Path
    ) -> None:
        """A folder of the staging, re-opened and dismissed: it stays set aside, whatever choice it kept."""
        folder = staging / "001-MOVIES" / "Inception 2010"
        folder.mkdir(parents=True)
        decision_id = _pending(db_path, folder)
        writer = DecisionWriter(db_path)
        writer.resolve(decision_id, "tmdb", 27205)
        writer.reopen(decision_id, _CANDIDATES)
        writer.dismiss(decision_id)

        assert service.end_left_corrections(_SYSTEM) == 0
        assert _row(db_path, decision_id)["status"] == "dismissed"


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
        assert correction.media_key == "tmdb:27205"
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

    def test_a_filed_medium_the_engine_identified_alone_is_corrected_too(
        self, service: DecisionService, store: AppStore, db_path: Path, staging: Path, tmp_path: Path
    ) -> None:
        """What a correction refused during the filing is sent to, once filed: the same tunnel on the library folder."""
        staged = staging / "001-MOVIES" / "Inception (2010)"
        library = tmp_path / "disk_a" / "Films" / "Inception (2010)"
        decision_id = DecisionWriter(db_path).record_engine_match(
            staged, "movie", "Inception", 2010, _CANDIDATES, "tmdb", 27205, None
        )
        _filed(store, staged, library)

        assert service.reopen(_SYSTEM, str(decision_id)).folder == str(library)
        service.resolve(_SYSTEM, str(decision_id), "tmdb", 64956)

        assert _requests(store, "opened-1") == [TunnelJob(TunnelAction.RESUME, TunnelId("opened-1"))]

    def test_a_staged_medium_is_reopened_where_it_is(
        self, service: DecisionService, store: AppStore, db_path: Path, staging: Path, search: _Search
    ) -> None:
        """Not filed: pending again on its folder, no tunnel opened; a failed search keeps its candidates."""
        folder = staging / "001-MOVIES" / "Inception 2010"
        folder.mkdir(parents=True)  # staged: a reopen needs a medium to carry the decision (decision.medium_gone)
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
        """The operator's resolve and dismiss, the engine's match (nobody picked it), a pending one."""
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
        assert by_id[engine].choice is not None and by_id[engine].choice.via == "auto_match"

    def test_a_medium_found_by_hand_is_named_by_its_own_title(
        self, service: DecisionService, db_path: Path, staging: Path
    ) -> None:
        """No candidate offered it: « Retenu » named the former title, read from the folder (D4)."""
        folder = staging / "Inception 2010"
        folder.mkdir(parents=True)
        decision_id = _pending(db_path, folder)

        service.resolve(_SYSTEM, str(decision_id), "tmdb", 334, via="search_override", title=" Magnolia ")

        [settled] = service.read(_SYSTEM).settled
        assert settled.choice is not None and settled.choice.title == "Magnolia"

        # It still names it once reopened (« retenu » among the fresh candidates) and settled by hand before titles.
        assert json.loads(str(_row(db_path, decision_id)["resolution_json"]))["title"] == "Magnolia"

    def test_a_choice_with_no_title_kept_is_named_by_its_id_never_by_the_folder(
        self, service: DecisionService, db_path: Path, staging: Path
    ) -> None:
        """A decision settled before the title was kept: its provider and its id are what is known of it."""
        decision_id = _pending(db_path, staging / "Inception 2010")
        DecisionWriter(db_path).resolve(decision_id, "tmdb", 334, via="search_override")

        [settled] = service.read(_SYSTEM).settled

        assert settled.choice is not None and settled.choice.title == "TMDB 334"

    def test_a_reopened_decision_marks_its_kept_choice(
        self, service: DecisionService, db_path: Path, staging: Path
    ) -> None:
        """Pending again, its earlier choice is the one it kept."""
        folder = staging / "Inception 2010"
        folder.mkdir()  # staged: a reopen needs a medium to carry the decision (decision.medium_gone)
        decision_id = _pending(db_path, folder)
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


@pytest.mark.parametrize("act", ["resolve", "reopen", "take_up"])
def test_a_folder_left_as_it_is_is_taken_up_by_its_own_tunnel_after_a_restart(
    service: DecisionService, store: AppStore, db_path: Path, staging: Path, search: _Search, act: str
) -> None:
    """« Laisser tel quel », the process restarted, then the folder answered: its first tunnel carries it on.

    A new tunnel would forget the request the folder was downloaded for; none could be sent on at all
    before (409 on both acts of its card, the replay of 2026-12-28).
    """
    folder = staging / "Inception 2010"
    folder.mkdir()
    _awaiting(store, folder)
    decision_id = _pending(db_path, folder)
    service.dismiss(_SYSTEM, str(decision_id))
    assert _tunnel(store, "tunnel-1").set_aside

    with closing(AppStore(db_path)) as reopened:
        restarted = DecisionService(
            db_path=db_path,
            store=reopened,
            tunnels=TunnelService(store=reopened, event_bus=EventBus(), clock=lambda: 3000.0),
            search=search,
            staging_root=staging,
            bus=EventBus(),
            clock=lambda: 3000.0,
        )
        if act == "resolve":
            restarted.resolve(_SYSTEM, str(decision_id), "tmdb", 27205, via="search_override")
        elif act == "reopen":
            restarted.reopen(_SYSTEM, str(decision_id))
        else:
            assert restarted.take_up_folder(folder)

    [tunnel] = store.tunnels.listed()
    if act == "resolve":
        assert (tunnel.state, _row(db_path, decision_id)["status"]) == (TunnelState.QUEUED, "resolved")
        assert _requests(store, "tunnel-1") == [TunnelJob(TunnelAction.RESUME, "tunnel-1")]
    else:
        assert (tunnel.state, tunnel.block_reason) == (TunnelState.BLOCKED, BlockReason.IDENTITY_PENDING)
        assert _row(db_path, decision_id)["status"] == "pending"


def test_a_dismissed_decision_whose_tunnel_went_on_is_not_resolved(
    service: DecisionService, store: AppStore, db_path: Path, staging: Path
) -> None:
    """Dismissed with an identity to keep, the folder went on with it: nothing is set aside, nothing to answer."""
    folder = staging / "Inception 2010"
    folder.mkdir()
    tunnel = _awaiting(store, folder)
    tunnel.media_key = "tmdb:27205"
    store.tunnels.save(tunnel)
    decision_id = _pending(db_path, folder)
    service.dismiss(_SYSTEM, str(decision_id))

    with pytest.raises(DecisionNotPending):
        service.resolve(_SYSTEM, str(decision_id), "tmdb", 27205)

    assert not service.take_up_folder(folder)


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


# ---------------------------------------------------------------------------
# the scrape kernel on the tunnel path
# ---------------------------------------------------------------------------


@pytest.fixture
def config(tmp_path: Path, db_path: Path, staging: Path) -> Config:
    """A config whose staging is the test's and whose ``app.db`` is the migrated one (``data_dir`` = *tmp_path*).

    Args:
        tmp_path: The test's temporary directory.
        db_path: The ``app.db`` holding the decisions.
        staging: The staging root.

    Returns:
        The config.
    """
    config = Config.model_validate(
        {
            "paths": {
                "torrent_complete_dir": str(tmp_path / "torrents"),
                "staging_dir": str(staging),
                "data_dir": str(tmp_path),
            },
            "disks": [{"id": "disk_a", "path": str(tmp_path / "disk_a"), "categories": ["movies"]}],
            "staging_dirs": [s.model_dump() for s in CANONICAL_STAGING_DIRS],
            "indexer": {"db_path": str(tmp_path / "library.db")},
        }
    )
    assert config.app_db_path == db_path
    return config


def _kernels(config: Config) -> EngineKernels:
    """The engine's kernels over *config*, a mock registry, no torrent client and no acquire lobe.

    Args:
        config: The test's config.

    Returns:
        The kernels.
    """
    return EngineKernels(
        config=config,
        settings=Settings(),
        event_bus=EventBus(),
        registry=MagicMock(),
        torrent_client=None,
        acquire=None,
        decisions=DecisionWriter(config.app_db_path),
        destruction=RecordingJournal(),  # the scrape requires a destructive journal (R-5)
    )


@contextmanager
def _scrape_context(*args: object, **kwargs: object) -> Iterator[MagicMock]:
    """Stand in for ``open_scrape_context``: no store, no provider.

    Args:
        *args: Ignored.
        **kwargs: Ignored.

    Yields:
        A scrape context.
    """
    yield MagicMock()


def _rename(path: Path, result: ScrapeResult) -> None:
    """Rename the folder as the real scrape does before it answers the new path.

    Args:
        path: The folder scraped.
        result: What the scrape answers.
    """
    if result.media_path != path:
        path.rename(result.media_path)


class _Scrapes:
    """The scrape steps the kernel calls, faked: each records its call and answers *result*.

    Attributes:
        automatic: The folders ``scrape_item`` was handed.
        forced: The ``scrape_item_forced`` calls: folder, kind, provider, id.
    """

    def __init__(self, monkeypatch: pytest.MonkeyPatch, result: ScrapeResult) -> None:
        """Install the fakes.

        Args:
            monkeypatch: The test's monkeypatch.
            result: What either step returns.
        """
        self.automatic: list[Path] = []
        self.forced: list[tuple[Path, str, str, int]] = []

        def scrape_item(path: Path, ctx: object) -> ScrapeResult:
            self.automatic.append(path)
            _rename(path, result)
            return result

        def scrape_item_forced(path: Path, kind: str, provider: str, provider_id: int, ctx: object) -> ScrapeResult:
            self.forced.append((path, kind, provider, provider_id))
            _rename(path, result)
            return result

        monkeypatch.setattr("personalscraper.scraper.run.open_scrape_context", _scrape_context)
        monkeypatch.setattr("personalscraper.scraper.run.scrape_item", scrape_item)
        monkeypatch.setattr("personalscraper.scraper.run.scrape_item_forced", scrape_item_forced)


def _staged(staging: Path, name: str = "Inception 2010") -> Path:
    """Stage one movie folder.

    Args:
        staging: The staging root.
        name: Its name.

    Returns:
        The folder.
    """
    folder = staging / "001-MOVIES" / name
    folder.mkdir(parents=True)
    return folder


def _rows(db_path: Path) -> list[dict[str, object]]:
    """Every decision row.

    Args:
        db_path: The library index.

    Returns:
        The rows, column name to value.
    """
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        return [dict(row) for row in conn.execute("SELECT * FROM scrape_decision ORDER BY id")]
    finally:
        conn.close()


_MATCH = MatchResult(api_id=27205, api_title="Inception", api_year=2010, confidence=0.97, source="tmdb")


class TestTheScrapeKernel:
    """The scrape rung on the tunnel path: a decision blocks it, an operator's choice forces it."""

    def test_a_scrape_that_files_a_decision_blocks_identity_pending(
        self, config: Config, staging: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The decision the scrape filed blocks the tunnel by hand, its trigger named."""
        folder = _staged(staging)
        _Scrapes(
            monkeypatch,
            ScrapeResult(
                media_path=folder, media_type="movie", action="queued_for_decision", decision_trigger="mid_band"
            ),
        )

        with pytest.raises(RungBlocked) as blocked:
            _kernels(config).scrape(Tunnel(id=TunnelId("t"), created_at=1, updated_at=1), folder)

        assert (blocked.value.reason, blocked.value.details) == (BlockReason.IDENTITY_PENDING, {"trigger": "mid_band"})

    def test_an_operator_s_choice_forces_the_scrape(
        self, config: Config, db_path: Path, staging: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A folder whose decision an operator resolved is scraped with the identity chosen, never matched."""
        folder = _staged(staging)
        decision_id = _pending(db_path, folder)
        DecisionWriter(db_path).resolve(decision_id, "tmdb", 64956)
        renamed = folder.with_name("Inception The Cobol Job (2010)")
        scrapes = _Scrapes(monkeypatch, ScrapeResult(media_path=renamed, media_type="movie", action="scraped"))

        assert _kernels(config).scrape(Tunnel(id=TunnelId("t"), created_at=1, updated_at=1), folder) == renamed

        assert (scrapes.automatic, scrapes.forced) == ([], [(folder, "movie", "tmdb", 64956)])
        row = _row(db_path, decision_id)
        assert (row["staging_path"], row["settled_by"]) == (str(renamed), "operator")

    def test_a_clean_match_on_the_tunnel_path_is_an_engine_row(
        self, config: Config, db_path: Path, staging: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The scrape's clean auto-match is recorded as a decision the engine settled, under the renamed folder."""
        folder = _staged(staging)
        renamed = folder.with_name("Inception (2010)")
        _Scrapes(monkeypatch, ScrapeResult(media_path=renamed, media_type="movie", action="scraped", match=_MATCH))

        _kernels(config).scrape(Tunnel(id=TunnelId("t"), created_at=1, updated_at=1), folder)

        [row] = _rows(db_path)
        assert (row["staging_path"], row["status"], row["settled_by"]) == (str(renamed), "resolved", "engine")
        assert json.loads(str(row["resolution_json"]))["provider_id"] == 27205
        assert json.loads(str(row["candidates_json"]))[0]["provider_id"] == 27205

    def test_a_clean_match_on_the_batch_path_writes_no_row(self, config: Config, db_path: Path, staging: Path) -> None:
        """The batch scrape writes only the decisions an operator must settle: no engine row (ruling O-3 A)."""
        folder = _staged(staging, "Inception (2010)")

        _write_decisions(
            [ScrapeResult(media_path=folder, media_type="movie", action="scraped", match=_MATCH)],
            config,
            False,
            DecisionWriter(db_path),
        )

        assert _rows(db_path) == []

    def test_a_filed_medium_with_no_choice_is_not_scraped(
        self, config: Config, staging: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A correction's tunnel scrapes its library folder only with the identity chosen."""
        library = tmp_path / "disk_a" / "movies" / "Inception (2010)"
        library.mkdir(parents=True)
        scrapes = _Scrapes(monkeypatch, ScrapeResult(media_path=library, media_type="movie", action="scraped"))
        tunnel = Tunnel(
            id=TunnelId("t"), created_at=1, updated_at=1, staging_path=str(library), filed_path=str(library)
        )

        with pytest.raises(RungBlocked) as blocked:
            _kernels(config).scrape(tunnel, library)

        assert blocked.value.reason is BlockReason.IDENTITY_PENDING
        assert (scrapes.automatic, scrapes.forced) == ([], [])

    def test_a_filed_medium_is_scraped_in_place_and_filed_where_it_was_renamed(
        self, config: Config, db_path: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The forced scrape in place moves the tunnel's filed folder, and the decision, with its rename."""
        library = tmp_path / "disk_a" / "movies" / "Inception (2010)"
        library.mkdir(parents=True)
        decision_id = _pending(db_path, library)
        DecisionWriter(db_path).resolve(decision_id, "tmdb", 64956)
        renamed = library.with_name("Inception The Cobol Job (2010)")
        scrapes = _Scrapes(monkeypatch, ScrapeResult(media_path=renamed, media_type="movie", action="scraped"))
        tunnel = Tunnel(
            id=TunnelId("t"), created_at=1, updated_at=1, staging_path=str(library), filed_path=str(library)
        )

        _kernels(config).scrape(tunnel, library)

        assert scrapes.forced == [(library, "movie", "tmdb", 64956)]
        assert tunnel.filed_path == str(renamed)
        assert _row(db_path, decision_id)["staging_path"] == str(renamed)

    def test_a_filed_medium_whose_new_name_is_taken_is_refused_by_name(
        self, config: Config, db_path: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Another library folder has the name: the refusal says which, and the tunnel keeps its folder."""
        library = tmp_path / "disk_a" / "movies" / "Inception (2010)"
        library.mkdir(parents=True)
        DecisionWriter(db_path).resolve(_pending(db_path, library), "tmdb", 64956)
        _Scrapes(
            monkeypatch,
            ScrapeResult(media_path=library, media_type="movie", error="taken", folder_taken="Heat (1995)"),
        )
        tunnel = Tunnel(
            id=TunnelId("t"), created_at=1, updated_at=1, staging_path=str(library), filed_path=str(library)
        )

        with pytest.raises(RungRefused) as refused:
            _kernels(config).scrape(tunnel, library)

        assert (refused.value.code, refused.value.params) == (
            RunErrorCode.LIBRARY_FOLDER_TAKEN,
            {"folder": "Heat (1995)"},
        )
        assert refused.value.step_reason == StepReason(
            StepReasonCode.SCRAPE_LIBRARY_FOLDER_TAKEN, {"folder": "Heat (1995)"}
        )
        assert tunnel.filed_path == str(library)

    @pytest.mark.parametrize(
        ("fields", "said"),
        [
            (
                {"code": StepReasonCode.SCRAPE_RENAME_FAILED, "error_class": "PermissionError"},
                StepReason(
                    StepReasonCode.SCRAPE_RENAME_FAILED, {"name": "Inception (2010)", "errorClass": "PermissionError"}
                ),
            ),
            (
                {
                    "code": StepReasonCode.SCRAPE_NFO_FAILED,
                    "refusal": StepReason(StepReasonCode.SCRAPE_NFO_FAILED, {"cause": "denied"}),
                },
                StepReason(StepReasonCode.SCRAPE_NFO_FAILED, {"cause": "denied"}),
            ),
            ({}, None),
        ],
    )
    def test_a_failed_scrape_keeps_the_cause_it_gave(
        self,
        fields: dict[str, Any],
        said: StepReason | None,
        config: Config,
        db_path: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Its card said « the step failed » whatever the scrape knew, and a relaunch said no more."""
        library = tmp_path / "disk_a" / "movies" / "Inception (2010)"
        library.mkdir(parents=True)
        DecisionWriter(db_path).resolve(_pending(db_path, library), "tmdb", 64956)
        _Scrapes(monkeypatch, ScrapeResult(media_path=library, media_type="movie", error="refused", **fields))
        tunnel = Tunnel(
            id=TunnelId("t"), created_at=1, updated_at=1, staging_path=str(library), filed_path=str(library)
        )

        with pytest.raises(RungRefused) as refused:
            _kernels(config).scrape(tunnel, library)

        assert refused.value.step_reason == said


# ---------------------------------------------------------------------------
# review r1 of torrent-mate#983: the order of the writes, every tunnel of a folder, the dismiss
# ---------------------------------------------------------------------------


def _past_scrape(
    store: AppStore,
    folder: Path,
    *,
    running: bool = False,
    tunnel_id: str = "tunnel-1",
    info_hash: str = "a" * 40,
    created_at: int = 1000,
) -> Tunnel:
    """Store a staged tunnel past its scrape: blocked ``library_full`` at its dispatch, or running it.

    Args:
        store: The store.
        folder: Its folder in the staging.
        running: Running its dispatch instead of blocked there.
        tunnel_id: Its id.
        info_hash: Its torrent's hash (one per tunnel).
        created_at: When it was opened.

    Returns:
        The tunnel.
    """
    tunnel = Tunnel(
        id=TunnelId(tunnel_id),
        created_at=created_at,
        updated_at=created_at,
        info_hash=info_hash,
        staging_path=str(folder),
    )
    tunnel.advance(Rung.SCRAPE, 1100)
    tunnel.pass_rung(1150)
    tunnel.advance(Rung.DISPATCH, 1200)
    if not running:
        tunnel.block(BlockReason.LIBRARY_FULL, {}, 1250)
    store.tunnels.save(tunnel)
    return tunnel


class TestAReopenHoldsAStagedTunnel:
    """Finding 1: « Corriger » of a medium still staged keeps its tunnel from filing the identity corrected."""

    def test_a_tunnel_past_its_scrape_waits_on_it_again_and_the_resolve_scrapes_with_the_choice(
        self, service: DecisionService, store: AppStore, db_path: Path, staging: Path
    ) -> None:
        """Blocked ``library_full`` at its dispatch: back on its scrape, then resumed there by the resolve."""
        folder = staging / "001-MOVIES" / "Inception (2010)"
        decision_id = _pending(db_path, folder)
        DecisionWriter(db_path).resolve(decision_id, "tmdb", 27205)
        _past_scrape(store, folder)

        service.reopen(_SYSTEM, str(decision_id))

        held = _tunnel(store, "tunnel-1")
        assert (held.state, held.rung, held.block_reason) == (
            TunnelState.BLOCKED,
            Rung.SCRAPE,
            BlockReason.IDENTITY_PENDING,
        )
        assert _requests(store, "tunnel-1") == []

        service.resolve(_SYSTEM, str(decision_id), "tmdb", 64956)

        resumed = _tunnel(store, "tunnel-1")
        assert (resumed.state, resumed.rung) == (TunnelState.QUEUED, Rung.SCRAPE)
        assert _requests(store, "tunnel-1") == [TunnelJob(TunnelAction.RESUME, TunnelId("tunnel-1"))]

    def test_a_tunnel_running_past_its_scrape_refuses_the_reopen(
        self, service: DecisionService, store: AppStore, db_path: Path, staging: Path
    ) -> None:
        """Its dispatch runs: refused ``decision.filing``, nothing written."""
        folder = staging / "001-MOVIES" / "Inception (2010)"
        decision_id = _pending(db_path, folder)
        DecisionWriter(db_path).resolve(decision_id, "tmdb", 27205)
        _past_scrape(store, folder, running=True)

        with pytest.raises(MediumFiling):
            service.reopen(_SYSTEM, str(decision_id))

        assert _row(db_path, decision_id)["status"] == "resolved"
        assert _tunnel(store, "tunnel-1").state is TunnelState.RUNNING

    @staticmethod
    def _asked(store: AppStore, tunnel_id: str, *, admitted: bool) -> None:
        """Store the request a tunnel climbs under: waiting again, as the pause leaves it, or admitted.

        Args:
            store: The store.
            tunnel_id: The tunnel.
            admitted: Whether a worker is on it.
        """
        request = RunRequest.ask(
            RunKind.TUNNEL,
            RunTrigger.WEB,
            TunnelJob(TunnelAction.START, TunnelId(tunnel_id)),
            AccountId("account-admin"),
            1000.0,
        )
        if admitted:
            request.admit(None, 1200.0)
        store.runs.insert(request)

    @pytest.mark.parametrize("admitted", [False, True], ids=["paused", "running"])
    def test_a_journey_the_pause_stopped_is_corrected_and_one_that_climbs_is_not(
        self, service: DecisionService, store: AppStore, db_path: Path, staging: Path, admitted: bool
    ) -> None:
        """Stopped before its next rung, it keeps the state of a run: its request waiting says no worker is on it."""
        folder = staging / "001-MOVIES" / "Inception (2010)"
        decision_id = _pending(db_path, folder)
        DecisionWriter(db_path).resolve(decision_id, "tmdb", 27205)
        tunnel = Tunnel(
            id=TunnelId("tunnel-1"), created_at=1000, updated_at=1000, info_hash="a" * 40, staging_path=str(folder)
        )
        tunnel.advance(Rung.SCRAPE, 1100)
        tunnel.pass_rung(1150)
        tunnel.advance(Rung.VERIFY, 1200)
        tunnel.pass_rung(1250)
        store.tunnels.save(tunnel)
        self._asked(store, "tunnel-1", admitted=admitted)

        if admitted:
            with pytest.raises(DecisionStarted):
                service.reopen(_SYSTEM, str(decision_id))
            assert _row(db_path, decision_id)["status"] == "resolved"
            return
        service.reopen(_SYSTEM, str(decision_id))

        held = _tunnel(store, "tunnel-1")
        assert (held.state, held.rung, held.block_reason) == (
            TunnelState.BLOCKED,
            Rung.SCRAPE,
            BlockReason.IDENTITY_PENDING,
        )
        assert _requests(store, "tunnel-1") == []
        service.resolve(_SYSTEM, str(decision_id), "tmdb", 64956)
        assert _requests(store, "tunnel-1") == [TunnelJob(TunnelAction.RESUME, TunnelId("tunnel-1"))]

    def test_a_filed_medium_whose_journey_the_pause_stopped_is_corrected(
        self, service: DecisionService, store: AppStore, db_path: Path, staging: Path, tmp_path: Path
    ) -> None:
        """Paused between its filing and its Plex check: the choice alone corrects it, and the journey ends."""
        staged = staging / "001-MOVIES" / "Inception (2010)"
        library = tmp_path / "disk_a" / "Films" / "Inception (2010)"
        decision_id = _pending(db_path, staged)
        DecisionWriter(db_path).resolve(decision_id, "tmdb", 27205)
        filed = Tunnel(
            id=TunnelId("filed-1"), created_at=1000, updated_at=1000, info_hash="b" * 40, staging_path=str(staged)
        )
        filed.advance(Rung.DISPATCH, 1100)
        filed.filing_complete(str(library), 1150)
        filed.pass_rung(1160)
        store.tunnels.save(filed)
        self._asked(store, "filed-1", admitted=False)

        service.resolve(_SYSTEM, str(decision_id), "tmdb", 64956)

        correction = _tunnel(store, "opened-1")
        assert (correction.state, correction.filed_path) == (TunnelState.QUEUED, str(library))
        assert json.loads(str(_row(db_path, decision_id)["resolution_json"]))["provider_id"] == 64956
        assert _tunnel(store, "filed-1").state is TunnelState.DONE
        assert _requests(store, "filed-1") == []


class TestAReopenWritesTheDecisionFirst:
    """Finding 2: the decision is written before any tunnel moves; a refusal leaves nothing behind."""

    def test_a_library_folder_another_decision_holds_is_refused_and_nothing_moves(
        self, service: DecisionService, store: AppStore, db_path: Path, staging: Path, tmp_path: Path
    ) -> None:
        """``UNIQUE(staging_path)``: refused ``decision.folder_taken``; the filing tunnel keeps its Plex check."""
        staged = staging / "001-MOVIES" / "Inception (2010)"
        library = tmp_path / "disk_a" / "Films" / "Inception (2010)"
        decision_id = _pending(db_path, staged)
        DecisionWriter(db_path).resolve(decision_id, "tmdb", 27205)
        DecisionWriter(db_path).upsert(library, "movie", "Inception", 2010, "mid_band", _CANDIDATES, "run-0")
        _filed(store, staged, library, plex_block=BlockReason.PLEX_MATCH)

        with pytest.raises(DecisionFolderTaken) as refused:
            service.reopen(_SYSTEM, str(decision_id))

        assert refused.value.code == "decision.folder_taken"
        filing = _tunnel(store, "filed-1")
        assert (filing.state, filing.block_reason) == (TunnelState.BLOCKED, BlockReason.PLEX_MATCH)
        assert store.tunnels.get(TunnelId("opened-1")) is None
        row = _row(db_path, decision_id)
        assert (row["status"], row["staging_path"]) == ("resolved", str(staged))

    def test_a_filing_tunnel_that_starts_meanwhile_gives_the_decision_back(
        self,
        service: DecisionService,
        tunnels: TunnelService,
        store: AppStore,
        db_path: Path,
        staging: Path,
        tmp_path: Path,
    ) -> None:
        """A concurrent resume runs the filing tunnel between the checks and the move: the row as it stood."""
        staged = staging / "001-MOVIES" / "Inception (2010)"
        library = tmp_path / "disk_a" / "Films" / "Inception (2010)"
        decision_id = _pending(db_path, staged)
        DecisionWriter(db_path).resolve(decision_id, "tmdb", 27205)
        before = _row(db_path, decision_id)
        _filed(store, staged, library, plex_block=BlockReason.PLEX_UNREACHABLE)
        original = tunnels.correct_in_place

        def concurrent(*args: object, **kwargs: object) -> Tunnel | None:
            filing = _tunnel(store, "filed-1")
            filing.resume(1400)
            filing.advance(Rung.PLEX, 1500)
            store.tunnels.save(filing)
            return original(*args, **kwargs)  # type: ignore[arg-type]

        with patch.object(tunnels, "correct_in_place", concurrent), pytest.raises(DecisionStarted):
            service.reopen(_SYSTEM, str(decision_id))

        after = _row(db_path, decision_id)
        for column in ("status", "staging_path", "candidates_json", "created_at", "resolved_at", "settled_by"):
            assert after[column] == before[column], column
        assert store.tunnels.get(TunnelId("opened-1")) is None


class TestAnUnresolveWritesTheDecisionFirst:
    """Finding 3: the decision is written before the tunnel is withheld; a refusal gives both back."""

    def test_a_refused_write_leaves_the_tunnel_where_it_was(
        self, service: DecisionService, store: AppStore, db_path: Path, staging: Path
    ) -> None:
        """A concurrent act settled the row otherwise: refused, the resumed tunnel still queued."""
        folder = staging / "001-MOVIES" / "Inception 2010"
        decision_id = _pending(db_path, folder)
        _awaiting(store, folder)
        service.resolve(_SYSTEM, str(decision_id), "tmdb", 27205)

        with patch.object(DecisionWriter, "unresolve", return_value=False), pytest.raises(DecisionNotSettled):
            service.unresolve(_SYSTEM, str(decision_id))

        assert _tunnel(store, "tunnel-1").state is TunnelState.QUEUED
        assert _requests(store, "tunnel-1") == [TunnelJob(TunnelAction.RESUME, TunnelId("tunnel-1"))]

    def test_a_scrape_begun_meanwhile_gives_the_resolve_back(
        self, service: DecisionService, tunnels: TunnelService, store: AppStore, db_path: Path, staging: Path
    ) -> None:
        """The tunnel's scrape began between the check and the move: the decision resolved again, as it was."""
        folder = staging / "001-MOVIES" / "Inception 2010"
        decision_id = _pending(db_path, folder)
        _awaiting(store, folder)
        service.resolve(_SYSTEM, str(decision_id), "tmdb", 27205, via="search_override")

        with patch.object(tunnels, "withhold_identity", return_value=False), pytest.raises(DecisionStarted):
            service.unresolve(_SYSTEM, str(decision_id))

        row = _row(db_path, decision_id)
        assert (row["status"], row["settled_by"]) == ("resolved", "operator")
        assert json.loads(str(row["resolution_json"])) == {
            "provider": "tmdb",
            "provider_id": 27205,
            "via": "search_override",
        }


def test_a_resolve_during_the_running_scrape_asks_a_rescrape(
    service: DecisionService, tunnels: TunnelService, store: AppStore, db_path: Path, staging: Path
) -> None:
    """Finding 4: the scrape running read the decision pending; a resume would join its request and be lost."""
    folder = staging / "001-MOVIES" / "Inception 2010"
    decision_id = _pending(db_path, folder)
    tunnels.start(
        _SYSTEM,
        Tunnel(id=TunnelId("tunnel-1"), created_at=1000, updated_at=1000, staging_path=str(folder)),
    )
    request = store.runs.open_for_tunnel(TunnelId("tunnel-1"))[0]
    request.admit(4242, 1050.0)
    store.runs.save(request)
    running = _tunnel(store, "tunnel-1")
    running.advance(Rung.SCRAPE, 1100)
    store.tunnels.save(running)

    answer = service.resolve(_SYSTEM, str(decision_id), "tmdb", 27205)

    assert answer is not None and not answer.joined
    assert [(r.state, r.tunnel_job) for r in store.runs.open_for_tunnel(TunnelId("tunnel-1"))] == [
        (RequestState.RUNNING, TunnelJob(TunnelAction.START, TunnelId("tunnel-1"))),
        (RequestState.QUEUED, TunnelJob(TunnelAction.RESCRAPE, TunnelId("tunnel-1"))),
    ]


@pytest.mark.parametrize("running", [True, False])
def test_a_resolve_on_a_scrape_already_done_asks_a_rescrape(
    service: DecisionService, tunnels: TunnelService, store: AppStore, db_path: Path, staging: Path, running: bool
) -> None:
    """Paused just past its scrape: a resume would climb on with the identity corrected (replay of 2026-12-28, D1)."""
    folder = staging / "001-MOVIES" / "Inception 2010"
    decision_id = _pending(db_path, folder)
    tunnel = Tunnel(id=TunnelId("tunnel-1"), created_at=1000, updated_at=1000, staging_path=str(folder))
    tunnels.start(_SYSTEM, tunnel)
    stored = _tunnel(store, "tunnel-1")
    stored.advance(Rung.SCRAPE, 1100)
    stored.pass_rung(1150)
    if not running:
        stored.state = TunnelState.QUEUED
    store.tunnels.save(stored)

    service.resolve(_SYSTEM, str(decision_id), "tmdb", 27205)

    assert _requests(store, "tunnel-1") == [TunnelJob(TunnelAction.RESCRAPE, TunnelId("tunnel-1"))]


def test_a_resolve_during_a_running_rescrape_asks_another(
    service: DecisionService, store: AppStore, db_path: Path, staging: Path
) -> None:
    """The rescrape running read its identity before the resolve: joined to it, the choice would be lost."""
    folder = staging / "001-MOVIES" / "Inception 2010"
    decision_id = _pending(db_path, folder)
    rescraping = _past_scrape(store, folder, running=True)
    rescraping.advance(Rung.VERIFY, 1300)
    store.tunnels.save(rescraping)
    rescrape = RunRequest.ask(
        RunKind.TUNNEL,
        RunTrigger.WEB,
        TunnelJob(TunnelAction.RESCRAPE, TunnelId("tunnel-1")),
        _SYSTEM.account_id,
        1000.0,
    )
    rescrape.admit(4242, 1050.0)
    store.runs.insert(rescrape)

    answer = service.resolve(_SYSTEM, str(decision_id), "tmdb", 27205)

    assert answer is not None and not answer.joined
    assert [(r.state, r.tunnel_job.action) for r in store.runs.open_for_tunnel(TunnelId("tunnel-1"))] == [
        (RequestState.RUNNING, TunnelAction.RESCRAPE),
        (RequestState.QUEUED, TunnelAction.RESCRAPE),
    ]


class TestEveryTunnelOfTheFolder:
    """Finding 5: the episodes of one show share its folder; each tunnel on it moves."""

    def test_the_resolve_and_its_inverse_move_both_episodes(
        self, service: DecisionService, store: AppStore, db_path: Path, staging: Path
    ) -> None:
        """Two episode tunnels blocked on the show folder's decision: both resumed, then both put back."""
        folder = staging / "002-TVSHOWS" / "The Show"
        decision_id = _pending(db_path, folder, kind="tvshow")
        for tunnel_id, info_hash in (("episode-1", "e" * 40), ("episode-2", "f" * 40)):
            episode = Tunnel(
                id=TunnelId(tunnel_id), created_at=1000, updated_at=1000, info_hash=info_hash, staging_path=str(folder)
            )
            episode.advance(Rung.SCRAPE, 1100)
            episode.block(BlockReason.IDENTITY_PENDING, {"trigger": "mid_band"}, 1200)
            store.tunnels.save(episode)

        service.resolve(_SYSTEM, str(decision_id), "tvdb", 81189)

        for tunnel_id in ("episode-1", "episode-2"):
            assert _tunnel(store, tunnel_id).state is TunnelState.QUEUED, tunnel_id
            assert _requests(store, tunnel_id) == [TunnelJob(TunnelAction.RESUME, TunnelId(tunnel_id))]

        service.unresolve(_SYSTEM, str(decision_id))

        for tunnel_id in ("episode-1", "episode-2"):
            back = _tunnel(store, tunnel_id)
            assert (back.state, back.block_reason) == (TunnelState.BLOCKED, BlockReason.IDENTITY_PENDING), tunnel_id


#: The show the folders left as they are hold, and its two episodes: the tunnel, its hash, its release, its want.
_LEFT_EPISODES = (
    ("episode-1", "e" * 40, "Silo.S01E01.1080p.WEB-ONE", 1),
    ("episode-2", "f" * 40, "Silo.S01E02.1080p.WEB-TWO", 2),
)


def _left_episodes(service: DecisionService, store: AppStore, db_path: Path, folder: Path) -> int:
    """Two journeys of one show waiting on its folder's decision, left as they are.

    Args:
        service: The decisions' service.
        store: The store.
        db_path: The library index.
        folder: The show's folder, created with both episodes.

    Returns:
        The dismissed decision's key.
    """
    (folder / "Season 01").mkdir(parents=True)
    decision_id = _pending(db_path, folder, kind="tvshow")
    for at, (tunnel_id, info_hash, release, wanted) in enumerate(_LEFT_EPISODES):
        (folder / "Season 01" / f"Silo.S01E0{wanted}.mkv").write_bytes(b"\x00" * 16)
        episode = Tunnel(
            id=TunnelId(tunnel_id),
            created_at=1000 + at,
            updated_at=1000,
            info_hash=info_hash,
            release_name=release,
            wanted_id=wanted,
            chosen_at=100 * wanted,
            staging_path=str(folder),
        )
        episode.advance(Rung.SCRAPE, 1100)
        episode.block(BlockReason.IDENTITY_PENDING, {"trigger": "ambiguous"}, 1200)
        store.tunnels.save(episode)
    service.dismiss(_SYSTEM, str(decision_id))
    assert all(_tunnel(store, tunnel_id).set_aside for tunnel_id, *_ in _LEFT_EPISODES)
    return decision_id


_SILO_NFO = '<tvshow><uniqueid type="tvdb" default="true">371572</uniqueid></tvshow>'


def _shows_on_disk(config: Config, tmp_path: Path) -> Config:
    """The config with one disk, there, that holds the shows and always has the room.

    Args:
        config: The config.
        tmp_path: The test's directory.

    Returns:
        It.
    """
    if shutil.which("rsync") is None:
        pytest.skip("rsync not available on this system")
    disk = tmp_path / "disk_a"
    config = config.model_copy(
        update={
            "disks": [DiskConfig(id="disk_a", path=disk, categories=[CID.TV_SHOWS])],
            "thresholds": config.thresholds.model_copy(
                update={"min_free_space_staging_gb": 0, "min_free_space_disk_gb": 0.0}
            ),
        }
    )
    (disk / config.category(CID.TV_SHOWS).folder_name).mkdir(parents=True)
    return config


def _run_to_the_library(store: AppStore, config: Config, monkeypatch: pytest.MonkeyPatch, *tunnel_ids: str) -> None:
    """Run journeys from their scrape to a real dispatch, the providers and the verification stood in for.

    Args:
        store: The store.
        config: The config.
        monkeypatch: Pytest's monkeypatch fixture.
        *tunnel_ids: The journeys, in the order they run.
    """

    def scrape(path: Path, *_: object) -> ScrapeResult:
        """Name the folder after the show and leave its NFO."""
        path = path.rename(path.with_name("Silo (2023)"))
        (path / "tvshow.nfo").write_text(_SILO_NFO)
        return ScrapeResult(media_path=path, media_type="tvshow", action="scraped")

    run = "personalscraper.scraper.run"
    monkeypatch.setattr(f"{run}.open_scrape_context", lambda *a, **k: nullcontext(MagicMock()))
    monkeypatch.setattr(f"{run}.scrape_item_forced", scrape)
    monkeypatch.setattr(f"{run}.scrape_item", scrape)
    monkeypatch.setattr(
        "personalscraper.verify.run.verify_one",
        lambda path, *a, **k: VerifyResult(media_path=path, media_type="tvshow", category=CID.TV_SHOWS, status="valid"),
    )
    engine = EngineKernels(
        config=config,
        settings=Settings(),
        event_bus=EventBus(),
        registry=MagicMock(),
        torrent_client=None,
        acquire=None,
        filings=store.tunnels,
        destruction=RecordingJournal(),
    )
    kernels = {
        rung: kernel for rung, kernel in engine.by_rung().items() if rung in (Rung.SCRAPE, Rung.VERIFY, Rung.DISPATCH)
    }
    for tunnel_id in tunnel_ids:
        run_tunnel(
            TunnelId(tunnel_id),
            TunnelRunContext(store.tunnels, kernels, config.paths.data_dir, EventBus(), writer_running=lambda: False),
        )


class TestEveryJourneyLeftIsTakenUp:
    """« Laisser tel quel » sets every journey of a show's folder aside: each act that answers it takes up each."""

    @pytest.mark.parametrize("act", ["resolve", "reopen", "take_up", "requeue"])
    def test_both_episodes_wait_or_go_on_again(
        self,
        service: DecisionService,
        tunnels: TunnelService,
        store: AppStore,
        db_path: Path,
        staging: Path,
        act: str,
    ) -> None:
        """The newest alone was taken up: the other stayed ended, set aside for ever."""
        folder = staging / "002-TVSHOWS" / "Silo (2023)"
        decision_id = _left_episodes(service, store, db_path, folder)

        if act == "resolve":
            service.resolve(_SYSTEM, str(decision_id), "tvdb", 371572)
        elif act == "reopen":
            service.reopen(_SYSTEM, str(decision_id))
        elif act == "take_up":
            assert service.take_up_folder(folder)
        else:
            tunnels.requeue(_SYSTEM, TunnelId("episode-1"), service.take_up)

        sent_on = act in ("resolve", "requeue")
        for tunnel_id, *_ in _LEFT_EPISODES:
            state = _tunnel(store, tunnel_id).state
            assert state is (TunnelState.QUEUED if sent_on else TunnelState.BLOCKED), tunnel_id
            asked = [TunnelJob(TunnelAction.RESUME, TunnelId(tunnel_id))] if sent_on else []
            assert _requests(store, tunnel_id) == asked, tunnel_id
        assert _row(db_path, decision_id)["status"] == ("resolved" if act == "resolve" else "pending")

    def test_a_journey_left_beside_one_sorted_in_since_is_taken_up_with_its_resolve(
        self, service: DecisionService, store: AppStore, db_path: Path, staging: Path
    ) -> None:
        """A third episode's scrape asked the question again: its answer reaches the two left before it."""
        folder = staging / "002-TVSHOWS" / "Silo (2023)"
        decision_id = _left_episodes(service, store, db_path, folder)
        DecisionWriter(db_path).reopen(decision_id, _CANDIDATES)
        third = _awaiting(store, folder, "episode-3")
        third.created_at = 1500
        store.tunnels.save(third)

        service.resolve(_SYSTEM, str(decision_id), "tvdb", 371572)

        assert {tunnel.id: tunnel.state for tunnel in store.tunnels.listed()} == dict.fromkeys(
            ("episode-1", "episode-2", "episode-3"), TunnelState.QUEUED
        )

    def test_a_journey_left_on_an_earlier_folder_of_that_name_stays_ended(
        self, service: DecisionService, store: AppStore, db_path: Path, staging: Path
    ) -> None:
        """Both left, the folder removed, the name staged again and left again: the new journey alone is taken up."""
        folder = staging / "002-TVSHOWS" / "Silo (2023)"
        decision_id = _left_episodes(service, store, db_path, folder)
        latest = _tunnel(store, "episode-2")
        latest.folder_left(1300)  # what the arrival watch records, on the latest of them
        store.tunnels.save(latest)
        DecisionWriter(db_path).reopen(decision_id, _CANDIDATES)
        again = _awaiting(store, folder, "again")
        again.created_at = 1500
        store.tunnels.save(again)
        service.dismiss(_SYSTEM, str(decision_id))

        service.resolve(_SYSTEM, str(decision_id), "tvdb", 371572)

        assert {tunnel.id: tunnel.state for tunnel in store.tunnels.listed()} == {
            "episode-1": TunnelState.DONE,
            "episode-2": TunnelState.DONE,
            "again": TunnelState.QUEUED,
        }

    def test_each_episode_is_filed_under_its_own_release_and_each_journey_ends_filed(
        self,
        service: DecisionService,
        store: AppStore,
        db_path: Path,
        config: Config,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Left, then associated by hand, then filed: E01 was recorded under E02's release, its journey set aside."""
        config = _shows_on_disk(config, tmp_path)
        folder = config.paths.staging_dir / "002-TVSHOWS" / "Silo S01"  # the scrape names it after the show
        decision_id = _left_episodes(service, store, db_path, folder)
        service.resolve(_SYSTEM, str(decision_id), "tvdb", 371572)

        _run_to_the_library(store, config, monkeypatch, "episode-2", "episode-1")

        filed = store.tunnels.filed_of(AcquisitionKey.of(MediaRef(tvdb_id=371572), "show").wire)
        assert {one.unit.episode: (one.tunnel_id, one.info_hash, one.release_name) for one in filed} == {
            wanted: (tunnel_id, info_hash, release) for tunnel_id, info_hash, release, wanted in _LEFT_EPISODES
        }
        for tunnel_id, *_ in _LEFT_EPISODES:
            ended = _tunnel(store, tunnel_id)
            assert (ended.state, ended.set_aside, ended.block_reason) == (TunnelState.DONE, False, None), tunnel_id

    def test_a_later_episode_filing_the_folder_judges_each_file_left_at_its_own_choice(
        self,
        service: DecisionService,
        store: AppStore,
        db_path: Path,
        config: Config,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Two left, a third sorted in with a clean scrape: no answer, no resolve, and it files the whole folder.

        Every file was recorded under the third's release, chosen last: the library's better E01, chosen between,
        was overwritten by the staged one, and the two journeys stayed set aside over a folder that was gone.
        """
        config = _shows_on_disk(config, tmp_path)
        folder = config.paths.staging_dir / "002-TVSHOWS" / "Silo S01"
        _left_episodes(service, store, db_path, folder)  # chosen at 100 and 200
        (folder / "Season 01" / "Silo.S01E03.mkv").write_bytes(b"\x00" * 16)
        third = Tunnel(
            id=TunnelId("episode-3"),
            created_at=1500,
            updated_at=1500,
            info_hash="9" * 40,
            release_name="Silo.S01E03.1080p.WEB-THREE",
            chosen_at=300,
            staging_path=str(folder),
        )
        store.tunnels.save(third)
        library = tmp_path / "disk_a" / config.category(CID.TV_SHOWS).folder_name / "Silo (2023)"
        (library / "Season 01").mkdir(parents=True)
        (library / "tvshow.nfo").write_text(_SILO_NFO)
        better = library / "Season 01" / "Silo.S01E01.mkv"
        better.write_bytes(b"the better copy in place")
        assert config.indexer.db_path is not None
        with closing(MediaIndex(config.indexer.db_path, event_bus=EventBus())) as index:
            index.add(
                IndexEntry(
                    name="Silo (2023)", disk="disk_a", category=CID.TV_SHOWS, path=str(library), media_type="tvshow"
                )
            )
        show = AcquisitionKey.of(MediaRef(tvdb_id=371572), "show").wire
        holder = TunnelId("in-place")
        store.tunnels.save(Tunnel(id=holder, created_at=1, updated_at=1, state=TunnelState.DONE))
        store.tunnels.record_filed(
            FiledRelease(
                FilingUnit(show, 1, 1), holder, "c" * 40, "Silo.S01E01.2160p-HELD", chosen_at=200, filed_at=210
            )
        )

        _run_to_the_library(store, config, monkeypatch, "episode-3")

        assert not folder.exists()
        assert better.read_bytes() == b"the better copy in place"
        filed = {
            one.unit.episode: (one.tunnel_id, one.release_name, one.chosen_at) for one in store.tunnels.filed_of(show)
        }
        assert filed == {
            1: ("in-place", "Silo.S01E01.2160p-HELD", 200),
            2: ("episode-2", "Silo.S01E02.1080p.WEB-TWO", 200),
            3: ("episode-3", "Silo.S01E03.1080p.WEB-THREE", 300),
        }
        outranked, placed = _tunnel(store, "episode-1"), _tunnel(store, "episode-2")
        assert (outranked.state, outranked.closure_reason, outranked.closure_winner) == (
            TunnelState.CLOSED,
            ClosureReason.SUPERSEDED,
            "Silo.S01E01.2160p-HELD",
        )
        assert (placed.state, placed.set_aside, placed.block_reason) == (TunnelState.DONE, False, None)


def test_a_reopen_of_a_folder_left_at_a_name_an_older_film_was_filed_from_stays_on_it(
    service: DecisionService, store: AppStore, db_path: Path, staging: Path, tmp_path: Path
) -> None:
    """The decision moved to the older film's library folder, and the journey taken up waited on none.

    The name was filed once, then staged again and left as it is: the medium to correct is the one staged.
    """
    folder = staging / "001-MOVIES" / "Inception 2010"
    folder.mkdir(parents=True)
    _filed(store, folder, tmp_path / "disk_a" / "films" / "Inception (2010)")
    decision_id = _pending(db_path, folder)
    left = _awaiting(store, folder)
    left.created_at = 1500
    store.tunnels.save(left)
    service.dismiss(_SYSTEM, str(decision_id))

    reopened = service.reopen(_SYSTEM, str(decision_id))

    assert (reopened.folder, _row(db_path, decision_id)["staging_path"]) == (str(folder), str(folder))
    assert store.tunnels.get(TunnelId("opened-1")) is None  # the older film is not corrected
    waiting = _tunnel(store, "tunnel-1")
    assert (waiting.state, waiting.block_reason) == (TunnelState.BLOCKED, BlockReason.IDENTITY_PENDING)
    service.resolve(_SYSTEM, str(decision_id), "tmdb", 27205)
    assert _requests(store, "tunnel-1") == [TunnelJob(TunnelAction.RESUME, "tunnel-1")]


class TestNoMediumNoAct:
    """Finding 6: a decision no tunnel and no staged folder carries is refused, never settled for nothing."""

    def test_a_resolve_is_refused_and_the_decision_waits(
        self, service: DecisionService, db_path: Path, staging: Path
    ) -> None:
        """The folder left the staging, no tunnel holds it: ``decision.medium_gone``, still pending."""
        decision_id = _pending(db_path, staging / "001-MOVIES" / "Gone (2010)")

        with pytest.raises(DecisionMediumGone) as refused:
            service.resolve(_SYSTEM, str(decision_id), "tmdb", 27205)

        assert refused.value.code == "decision.medium_gone"
        assert _row(db_path, decision_id)["status"] == "pending"

    def test_a_reopen_is_refused_and_the_decision_stays_settled(
        self, service: DecisionService, db_path: Path, staging: Path
    ) -> None:
        """A medium filed by the batch run, its staged folder gone, no tunnel: refused, still resolved."""
        decision_id = _pending(db_path, staging / "001-MOVIES" / "Gone (2010)")
        DecisionWriter(db_path).resolve(decision_id, "tmdb", 27205)

        with pytest.raises(DecisionMediumGone):
            service.reopen(_SYSTEM, str(decision_id))

        assert _row(db_path, decision_id)["status"] == "resolved"


class TestADismissKeepsTheAutomaticResult:
    """Finding 7 (ruled 2026-12-01): a dismiss keeps the identity the engine held; nothing is scraped again."""

    def test_a_staged_tunnel_goes_on_past_its_scrape(
        self, service: DecisionService, store: AppStore, db_path: Path, staging: Path
    ) -> None:
        """Its scrape passed: queued to run from the next rung, never the scrape again."""
        from personalscraper.app.tunnels.steps import _start_rung  # noqa: PLC0415 — the runner's own reading

        folder = staging / "001-MOVIES" / "Inception 2010"
        decision_id = _pending(db_path, folder)
        identified = _awaiting(store, folder)
        identified.media_key = "tmdb:27205"  # a scrape passed before: the engine's identity is in the folder
        store.tunnels.save(identified)

        service.dismiss(_SYSTEM, str(decision_id))

        tunnel = _tunnel(store, "tunnel-1")
        assert (tunnel.state, tunnel.block_reason) == (TunnelState.QUEUED, None)
        assert _requests(store, "tunnel-1") == [TunnelJob(TunnelAction.RESUME, TunnelId("tunnel-1"))]
        assert _start_rung(tunnel, TunnelAction.RESUME) is Rung.CLEANUP

    def test_a_correction_ends_and_the_filing_tunnel_checks_plex_again(
        self, service: DecisionService, store: AppStore, db_path: Path, staging: Path, tmp_path: Path
    ) -> None:
        """A filed medium's correction dismissed: it ends, the tunnel that filed the medium re-checks Plex."""
        staged = staging / "001-MOVIES" / "Inception (2010)"
        library = tmp_path / "disk_a" / "Films" / "Inception (2010)"
        decision_id = _pending(db_path, staged)
        DecisionWriter(db_path).resolve(decision_id, "tmdb", 27205)
        _filed(store, staged, library, plex_block=BlockReason.PLEX_MATCH)
        service.reopen(_SYSTEM, str(decision_id))

        service.dismiss(_SYSTEM, str(decision_id))

        assert _tunnel(store, "opened-1").state is TunnelState.DONE
        filing = _tunnel(store, "filed-1")
        assert (filing.state, filing.rung, filing.block_reason) == (TunnelState.QUEUED, Rung.PLEX, None)
        assert _requests(store, "filed-1") == [TunnelJob(TunnelAction.RESUME, TunnelId("filed-1"))]

    def test_a_staged_tunnel_the_engine_never_identified_ends_and_its_folder_stays(
        self, service: DecisionService, store: AppStore, db_path: Path, staging: Path
    ) -> None:
        """No identity to keep (no ``media_key``, no NFO): it never climbs to a verify that refuses it.

        Its first scrape filed the decision and wrote nothing. The tunnel ends, nothing asked; the
        folder stays in the staging, set aside, as « Laisser tel quel » says.
        Killed by: passing the scrape whatever the identity (``pass_identity`` + RESUME).
        """
        folder = staging / "001-MOVIES" / "Inception 2010"
        folder.mkdir(parents=True)
        decision_id = _pending(db_path, folder)
        _awaiting(store, folder)

        service.dismiss(_SYSTEM, str(decision_id))

        tunnel = _tunnel(store, "tunnel-1")
        assert tunnel.state is TunnelState.DONE
        assert tunnel.media_key is None
        assert _requests(store, "tunnel-1") == []
        assert folder.is_dir()
        assert _row(db_path, decision_id)["status"] == "dismissed"

    def test_a_tunnel_that_runs_refuses_the_dismiss(
        self, service: DecisionService, store: AppStore, db_path: Path, staging: Path
    ) -> None:
        """A tunnel on the folder runs: refused ``decision.started``, the decision still pending."""
        folder = staging / "001-MOVIES" / "Inception 2010"
        decision_id = _pending(db_path, folder)
        _past_scrape(store, folder, running=True)

        with pytest.raises(DecisionStarted):
            service.dismiss(_SYSTEM, str(decision_id))

        assert _row(db_path, decision_id)["status"] == "pending"


def test_a_verify_rename_moves_the_decision(
    config: Config, db_path: Path, staging: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Finding 6: a verify fix that renames the folder moves its decision with it, as the scrape's does."""
    folder = _staged(staging, "Inception (2010)")
    decision_id = _pending(db_path, folder)
    renamed = folder.with_name("Inception (2010) fixed")

    def _verify_one(path: Path, *args: object, **kwargs: object) -> MagicMock:
        """Say the rename, as the naming fix does the moment it is made."""
        rename_folder(path, renamed)
        return MagicMock(status="fixed", media_path=renamed, errors=[])

    monkeypatch.setattr("personalscraper.verify.run.verify_one", _verify_one)

    assert _kernels(config).verify(Tunnel(id=TunnelId("t"), created_at=1, updated_at=1), folder) == renamed

    assert _row(db_path, decision_id)["staging_path"] == str(renamed)


def test_an_in_place_correction_refreshes_the_index_on_its_folder(
    config: Config, db_path: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Finding 8: the library folder renamed in place is refreshed in the index, the new path and the old."""
    library = tmp_path / "disk_a" / "movies" / "Inception (2010)"
    library.mkdir(parents=True)
    decision_id = _pending(db_path, library)
    DecisionWriter(db_path).resolve(decision_id, "tmdb", 64956)
    renamed = library.with_name("Inception The Cobol Job (2010)")
    renamed.mkdir()
    _Scrapes(monkeypatch, ScrapeResult(media_path=renamed, media_type="movie", action="scraped"))
    refreshed: list[tuple[str, list[Path]]] = []
    monkeypatch.setattr(
        "personalscraper.dispatch.post_maintenance.run_scoped_refresh",
        lambda config, disk, paths, **kwargs: refreshed.append((disk, list(paths))),
    )
    tunnel = Tunnel(id=TunnelId("t"), created_at=1, updated_at=1, staging_path=str(library), filed_path=str(library))

    _kernels(config).scrape(tunnel, library)

    assert refreshed == [("disk_a", [renamed, library])]


class TestIdentifyAnew:
    """« This one is another medium »: a library folder awaits another identity, whoever filed it, or nobody."""

    def test_a_folder_no_tunnel_filed_waits_and_its_resolve_scrapes_it_in_place(
        self, service: DecisionService, store: AppStore, db_path: Path, tmp_path: Path
    ) -> None:
        """The folder's decision waits without the identity ruled out; the choice sends its tunnel on; asked twice, one.

        Killed by: writing the decision with no tunnel (the resolve then moves nothing), or a tunnel per ask.
        """
        library = tmp_path / "disk_a" / "movies" / "Inception (2010)"
        for _ in range(2):
            waits = service.identify_anew(_SYSTEM, library, "movie", "Inception", 2010, ("tmdb", "1"))
        tunnel = _tunnel(store, "opened-1")
        assert (tunnel.rung, tunnel.block_reason, tunnel.filed_path) == (
            Rung.SCRAPE,
            BlockReason.IDENTITY_PENDING,
            str(library),
        )
        assert store.tunnels.get(TunnelId("opened-2")) is None
        row = _row(db_path, waits.decision_id)
        assert (row["status"], row["staging_path"], row["media_kind"]) == ("pending", str(library), "movie")
        [offered] = json.loads(str(row["candidates_json"]))
        ruled_out = (offered["provider"], str(offered["provider_id"]))
        assert service.identify_anew(_SYSTEM, library, "movie", "Inception", 2010, ruled_out).candidates_count == 0

        service.resolve(_SYSTEM, str(waits.decision_id), "tmdb", 64956)

        assert _tunnel(store, "opened-1").state is TunnelState.QUEUED

    def test_the_folder_deleted_closes_the_question_at_once(
        self, service: DecisionService, store: AppStore, db_path: Path, tmp_path: Path
    ) -> None:
        """The decision is superseded and its tunnel closed; the question on a folder still there stays.

        Killed by: leaving both to the watch's next cycle, or closing what waits on another folder.
        """
        deleted = tmp_path / "disk_a" / "movies" / "Inception (2010)"
        kept = tmp_path / "disk_a" / "movies" / "Heat (1995)"
        kept.mkdir(parents=True)
        gone = service.identify_anew(_SYSTEM, deleted, "movie", "Inception", 2010, ("tmdb", "1"))
        stays = service.identify_anew(_SYSTEM, kept, "movie", "Heat", 1995, ("tmdb", "1"))

        service.library_folders_deleted([str(deleted), str(kept)])

        assert _row(db_path, gone.decision_id)["status"] == "superseded"
        assert _row(db_path, stays.decision_id)["status"] == "pending"
        closed = _tunnel(store, "opened-1")
        assert (closed.state, closed.closure_reason) == (TunnelState.CLOSED, ClosureReason.FILES_ABSENT)
        assert _tunnel(store, "opened-2").state is TunnelState.BLOCKED

    def test_a_filing_waiting_on_its_plex_check_closes_with_its_folder(
        self, service: DecisionService, store: AppStore, staging: Path, tmp_path: Path
    ) -> None:
        """Whatever opened the question: Plex's, on a medium a tunnel filed, closes too."""
        library = tmp_path / "disk_a" / "movies" / "Inception (2010)"
        _filed(store, staging / "001-MOVIES" / "Inception (2010)", library, plex_block=BlockReason.PLEX_MATCH)
        [filed] = store.tunnels.filed_into(str(library))

        service.library_folders_deleted([str(library)])

        assert _tunnel(store, filed.id).state is TunnelState.CLOSED

    def test_the_tunnel_that_filed_it_ends_and_one_that_runs_refuses(
        self, service: DecisionService, store: AppStore, staging: Path, tmp_path: Path
    ) -> None:
        """A filing waiting on Plex ends, its check carried by the correction; one that runs keeps the folder."""
        library = tmp_path / "disk_a" / "movies" / "Inception (2010)"
        _filed(store, staging / "001-MOVIES" / "Inception (2010)", library, plex_block=BlockReason.PLEX_MATCH)
        [filed] = store.tunnels.filed_into(str(library))

        service.identify_anew(_SYSTEM, library, "movie", "Inception", 2010, ("tmdb", "1"))

        assert _tunnel(store, filed.id).state is TunnelState.DONE
        running = tmp_path / "disk_a" / "movies" / "Heat (1995)"
        tunnel = Tunnel(
            id=TunnelId("runs"), created_at=1, updated_at=1, staging_path=str(running), filed_path=str(running)
        )
        tunnel.advance(Rung.SCRAPE, 1)
        tunnel.state = TunnelState.RUNNING
        store.tunnels.save(tunnel)
        with pytest.raises(DecisionStarted):
            service.identify_anew(_SYSTEM, running, "movie", "Heat", 1995, ("tmdb", "1"))


class TestAReopenOfAFolderStagedAgain:
    """Review r2 finding 1: a filed tunnel of the folder never makes a newer staged one a filed medium."""

    def test_the_staged_episode_waits_on_the_choice_and_the_resolve_resumes_it(
        self, service: DecisionService, store: AppStore, db_path: Path, staging: Path, tmp_path: Path
    ) -> None:
        """Episode 1 filed and done, episode 2 staged past its scrape: episode 2 is held, the decision stays staged.

        Killed by: taking the O-11 A branch on any filed tunnel of the path (the staged carrier not
        consulted).
        """
        folder = staging / "002-TVSHOWS" / "The Show"
        library = tmp_path / "disk_a" / "tvshows" / "The Show"
        decision_id = _pending(db_path, folder, kind="tvshow")
        DecisionWriter(db_path).resolve(decision_id, "tvdb", 81189)
        _filed(store, folder, library, tunnel_id="episode-1", info_hash="e" * 40)
        _past_scrape(store, folder, tunnel_id="episode-2", info_hash="f" * 40, created_at=1500)

        reopened = service.reopen(_SYSTEM, str(decision_id))

        assert reopened.folder == str(folder)
        assert _row(db_path, decision_id)["staging_path"] == str(folder)
        assert store.tunnels.get(TunnelId("opened-1")) is None  # the filed episode is not corrected
        held = _tunnel(store, "episode-2")
        assert (held.state, held.rung, held.block_reason) == (
            TunnelState.BLOCKED,
            Rung.SCRAPE,
            BlockReason.IDENTITY_PENDING,
        )

        service.resolve(_SYSTEM, str(decision_id), "tvdb", 99999)

        resumed = _tunnel(store, "episode-2")
        assert (resumed.state, resumed.rung) == (TunnelState.QUEUED, Rung.SCRAPE)
        assert _requests(store, "episode-2") == [TunnelJob(TunnelAction.RESUME, TunnelId("episode-2"))]
        assert _tunnel(store, "episode-1").state is TunnelState.DONE


class TestAReopenMovesEveryTunnelOfTheFolder:
    """Review r2 finding 3: « Corriger » acts on each tunnel of the folder, as resolve and unresolve do."""

    def test_every_tunnel_that_filed_into_the_library_folder_ends(
        self, service: DecisionService, store: AppStore, db_path: Path, staging: Path, tmp_path: Path
    ) -> None:
        """Two episodes filed into one show folder, both blocked on Plex: the correction ends both.

        Killed by: ``also_ending`` emptied (only the tunnel the correction starts from ends).
        """
        folder = staging / "002-TVSHOWS" / "The Show"
        library = tmp_path / "disk_a" / "tvshows" / "The Show"
        decision_id = _pending(db_path, folder, kind="tvshow")
        DecisionWriter(db_path).resolve(decision_id, "tvdb", 81189)
        for tunnel_id, info_hash in (("filed-1", "e" * 40), ("filed-2", "f" * 40)):
            _filed(store, folder, library, plex_block=BlockReason.PLEX_MATCH, tunnel_id=tunnel_id, info_hash=info_hash)

        service.reopen(_SYSTEM, str(decision_id))

        for tunnel_id in ("filed-1", "filed-2"):
            assert _tunnel(store, tunnel_id).state is TunnelState.DONE, tunnel_id
        assert _tunnel(store, "opened-1").block_reason is BlockReason.IDENTITY_PENDING

    def test_every_staged_tunnel_past_its_scrape_is_held(
        self, service: DecisionService, store: AppStore, db_path: Path, staging: Path
    ) -> None:
        """Two episodes staged past their scrape on one show folder: both wait on the corrected identity.

        Killed by: holding only the first tunnel of the folder.
        """
        folder = staging / "002-TVSHOWS" / "The Show"
        decision_id = _pending(db_path, folder, kind="tvshow")
        DecisionWriter(db_path).resolve(decision_id, "tvdb", 81189)
        _past_scrape(store, folder, tunnel_id="episode-1", info_hash="e" * 40, created_at=1000)
        _past_scrape(store, folder, tunnel_id="episode-2", info_hash="f" * 40, created_at=1500)

        service.reopen(_SYSTEM, str(decision_id))

        for tunnel_id in ("episode-1", "episode-2"):
            held = _tunnel(store, tunnel_id)
            assert (held.state, held.rung, held.block_reason) == (
                TunnelState.BLOCKED,
                Rung.SCRAPE,
                BlockReason.IDENTITY_PENDING,
            ), tunnel_id


def test_each_act_that_moves_a_decision_is_announced_and_a_refused_one_is_not(
    service: DecisionService, store: AppStore, db_path: Path, staging: Path, bus: EventBus
) -> None:
    """Resolve, unresolve, dismiss and reopen each publish ``DecisionsChanged``; a refusal publishes nothing."""
    folder = _staged(staging)
    decision_id = _pending(db_path, folder)
    gone = _pending(db_path, staging / "001-MOVIES" / "Gone (2010)")
    _awaiting(store, folder)
    changed: list[DecisionsChanged] = []
    bus.subscribe(DecisionsChanged, changed.append)

    service.resolve(_SYSTEM, str(decision_id), "tmdb", 27205)
    service.unresolve(_SYSTEM, str(decision_id))
    service.dismiss(_SYSTEM, str(decision_id))
    service.reopen(_SYSTEM, str(decision_id))
    with pytest.raises(DecisionMediumGone):
        service.resolve(_SYSTEM, str(gone), "tmdb", 27205)

    assert [one.decision_id for one in changed] == [str(decision_id)] * 4


#: The show the engine takes the folder for, and the one a person says it is: their TVDB id and folder.
_TAKEN_FOR = (371572, "Silo (2023)")
_CORRECTED = (81189, "Breaking Bad (2008)")
#: A third show, whose folder name nothing holds.
_FREE = (269613, "Fargo (2014)")
_FOLDER_NAMES = dict([_TAKEN_FOR, _CORRECTED, _FREE])


class _RunningFolder:
    """A show's folder whose tunnel runs through the worker's own body, down to a real dispatch.

    Attributes:
        during: What a person does while a rung runs, by rung; each is done once.
        library: The shows' folder of the library.
    """

    def __init__(
        self,
        service: DecisionService,
        tunnels: TunnelService,
        store: AppStore,
        config: Config,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Stage the folder and queue its tunnel, the providers and the verification stood in for.

        Args:
            service: The decisions' service.
            tunnels: The tunnels' service.
            store: The store.
            config: The config, its disk there.
            monkeypatch: Pytest's monkeypatch fixture.
        """
        self.during: dict[Rung, Callable[[], object]] = {}
        self.library = Path(config.disks[0].path) / config.category(CID.TV_SHOWS).folder_name
        self._service, self._store, self._config = service, store, config
        folder = config.paths.staging_dir / "002-TVSHOWS" / "Silo 2023"
        (folder / "Season 01").mkdir(parents=True)
        (folder / "Season 01" / "Silo.S01E01.mkv").write_bytes(b"\x00" * 16)
        run = "personalscraper.scraper.run"
        monkeypatch.setattr(f"{run}.open_scrape_context", lambda *a, **k: nullcontext(MagicMock()))
        monkeypatch.setattr(f"{run}.scrape_item", lambda path, *_: self._scrape(path, *_TAKEN_FOR))
        monkeypatch.setattr(
            f"{run}.scrape_item_forced",
            lambda path, _kind, _provider, provider_id, _ctx: self._scrape(
                path, provider_id, _FOLDER_NAMES[provider_id]
            ),
        )
        monkeypatch.setattr("personalscraper.verify.run.verify_one", self._verify)
        tunnels.start(
            _SYSTEM,
            Tunnel(
                id=TunnelId("tunnel-1"),
                created_at=1000,
                updated_at=1000,
                info_hash="e" * 40,
                release_name="Silo.S01E01.1080p.WEB-ONE",
                staging_path=str(folder),
            ),
        )

    def _act(self, rung: Rung) -> None:
        """Do what a person does during a rung, once.

        Args:
            rung: The rung.
        """
        act = self.during.pop(rung, None)
        if act is not None:
            act()

    def _scrape(self, path: Path, tvdb_id: int, name: str) -> ScrapeResult:
        """Name the folder after a show and leave its sheet.

        Args:
            path: The folder.
            tvdb_id: The show's id.
            name: Its folder's name.

        Returns:
            The scrape's result.
        """
        self._act(Rung.SCRAPE)
        if path.name != name and path.with_name(name).exists():  # as the renaming answers a library folder's name
            return ScrapeResult(
                media_path=path, media_type="tvshow", action="error", error=f"{name!r} is taken", folder_taken=name
            )
        path = path.rename(path.with_name(name))
        (path / "tvshow.nfo").write_text(_SILO_NFO.replace("371572", str(tvdb_id)))
        return ScrapeResult(media_path=path, media_type="tvshow", action="scraped")

    def _verify(self, path: Path, *_: object, **__: object) -> VerifyResult:
        """Pass the folder.

        Args:
            path: The folder.
            *_: Ignored.
            **__: Ignored.

        Returns:
            A valid result.
        """
        self._act(Rung.VERIFY)
        return VerifyResult(media_path=path, media_type="tvshow", category=CID.TV_SHOWS, status="valid")

    def ask(self) -> int:
        """Send the folder back to arbitration, as « Corriger » does on the engine's own identification.

        Returns:
            Its decision.
        """
        folder = _tunnel(self._store, "tunnel-1").staging_path
        assert folder is not None
        writer = DecisionWriter(self._config.app_db_path)
        decision_id = writer.upsert(folder, "tvshow", "Silo", 2023, "manual", _CANDIDATES, None, reopen=True)
        assert decision_id is not None
        return decision_id

    def correct(self) -> None:
        """Send it back and choose the other show."""
        self._service.resolve(_SYSTEM, str(self.ask()), "tvdb", _CORRECTED[0])

    def run(self, tunnel_id: str = "tunnel-1") -> list[int]:
        """Run a tunnel's queued requests through the worker's body, oldest first.

        Args:
            tunnel_id: The tunnel: the folder's own, or a correction of what it filed.

        Returns:
            Their exit codes.
        """

        @contextmanager
        def kernels(config: Config, settings: Settings) -> Iterator[RungKernels]:
            """Open the engine's kernels of the three rungs, its dispatch under what a person does then."""
            engine = EngineKernels(
                config=config,
                settings=settings,
                event_bus=EventBus(),
                registry=MagicMock(),
                torrent_client=None,
                acquire=None,
                filings=self._store.tunnels,
                decisions=DecisionWriter(config.app_db_path),
                destruction=RecordingJournal(),
            ).by_rung()

            def dispatch(tunnel: Tunnel, medium: Path | None) -> Path | None:
                self._act(Rung.DISPATCH)
                return engine[Rung.DISPATCH](tunnel, medium)

            yield {Rung.SCRAPE: engine[Rung.SCRAPE], Rung.VERIFY: engine[Rung.VERIFY], Rung.DISPATCH: dispatch}

        body = tunnel_body(kernels, lambda _config: nullcontext(EventBus()))
        codes = []
        for request in self._store.runs.open_for_tunnel(TunnelId(tunnel_id)):
            codes.append(body(self._config, Settings(_env_file=None), request, self._store))  # type: ignore[call-arg]
            if codes[-1] != PAUSED_EXIT:
                request.abandon(3000.0)
                self._store.runs.save(request)
        return codes

    def filed_names(self) -> list[str]:
        """List the library.

        Returns:
            The name of each show's folder.
        """
        return [one.name for one in self.library.iterdir()]

    def filed(self) -> dict[str, str]:
        """Read the library.

        Returns:
            Each show's folder and its sheet.
        """
        return {one.name: (one / "tvshow.nfo").read_text() for one in self.library.iterdir()}


#: What the library holds once the correction is what was filed.
_FILED_CORRECTED = {_CORRECTED[1]: _SILO_NFO.replace("371572", str(_CORRECTED[0]))}


class TestAnAcceptedCorrectionIsWhatIsFiled:
    """A run under way filed the former identity, and the rescrape queued behind it then did nothing."""

    @pytest.fixture
    def running(
        self,
        service: DecisionService,
        tunnels: TunnelService,
        store: AppStore,
        config: Config,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> _RunningFolder:
        """The folder, its tunnel queued.

        Args:
            service: The decisions' service.
            tunnels: The tunnels' service.
            store: The store.
            config: The config.
            tmp_path: The test's directory.
            monkeypatch: Pytest's monkeypatch fixture.

        Returns:
            It.
        """
        return _RunningFolder(service, tunnels, store, _shows_on_disk(config, tmp_path), monkeypatch)

    def test_a_correction_refused_for_a_name_taken_is_still_of_the_medium_filed_and_a_free_name_lands(
        self, running: _RunningFolder, service: DecisionService, store: AppStore, config: Config
    ) -> None:
        """Every key here is the one the engine's scrape wrote: a form made up in a test hid the medium (2026-12-29)."""
        decision_id = running.ask()
        service.resolve(_SYSTEM, str(decision_id), "tvdb", _TAKEN_FOR[0])
        running.run()
        library = running.library / _TAKEN_FOR[1]
        assert library.is_dir()
        (running.library / _CORRECTED[1]).mkdir()

        service.resolve(_SYSTEM, str(decision_id), "tvdb", _CORRECTED[0])
        running.run("opened-1")

        refused = _tunnel(store, "opened-1")
        assert (refused.state, refused.block_reason) == (TunnelState.BLOCKED, BlockReason.STEP_ERROR)
        assert "library_folder_taken" in str(refused.block_details)
        media = DecisionMedia(store.tunnels, MagicMock(), staging_root=config.paths.staging_dir)
        assert media.places([str(library)]).held_as == {str(library): HeldIdentity("tvdb", _TAKEN_FOR[0])}

        service.resolve(_SYSTEM, str(decision_id), "tvdb", _FREE[0])
        running.run("opened-2")

        assert sorted(running.filed_names()) == sorted([_CORRECTED[1], _FREE[1]])
        landed = str(running.library / _FREE[1])
        assert media.places([landed]).held_as == {}
        assert str(_tunnel(store, "opened-2").media_key) == f"tvdb:{_FREE[0]}"

    def test_nothing_corrected_files_what_the_engine_found(self, running: _RunningFolder) -> None:
        """The witness of the cases below."""
        running.run()

        assert running.filed() == {_TAKEN_FOR[1]: _SILO_NFO}

    @pytest.mark.parametrize("rung", [Rung.SCRAPE, Rung.VERIFY])
    def test_a_choice_made_while_it_runs_is_scraped_before_the_filing(
        self, running: _RunningFolder, rung: Rung
    ) -> None:
        """During the scrape, which read no choice, and during the verification that follows it."""
        running.during[rung] = running.correct

        running.run()

        assert running.filed() == _FILED_CORRECTED

    def test_a_choice_made_before_a_pause_survives_the_former_request_coming_back_first(
        self, running: _RunningFolder, config: Config
    ) -> None:
        """The request paused is ahead of the rescrape in the queue: it files the choice all the same."""
        pause = config.paths.data_dir / "pipeline.pause"

        def correct_and_pause() -> None:
            running.correct()
            pause.touch()

        running.during[Rung.VERIFY] = correct_and_pause
        assert running.run()[0] == PAUSED_EXIT
        assert running.filed() == {}
        pause.unlink()

        running.run()

        assert running.filed() == _FILED_CORRECTED

    @pytest.mark.parametrize("rung", [Rung.SCRAPE, Rung.VERIFY, Rung.DISPATCH])
    def test_a_folder_sent_back_while_it_runs_waits_for_the_choice(
        self, running: _RunningFolder, service: DecisionService, store: AppStore, rung: Rung
    ) -> None:
        """No choice yet: nothing is filed, the last look taken once the filing holds its locks."""
        asked: list[int] = []
        running.during[rung] = lambda: asked.append(running.ask())

        running.run()

        waiting = _tunnel(store, "tunnel-1")
        assert (waiting.rung, waiting.block_reason) == (Rung.SCRAPE, BlockReason.IDENTITY_PENDING)
        assert running.filed() == {}
        service.resolve(_SYSTEM, str(asked[0]), "tvdb", _CORRECTED[0])
        running.run()
        assert running.filed() == _FILED_CORRECTED

    def test_a_choice_made_once_the_filing_began_is_refused(
        self, running: _RunningFolder, service: DecisionService, db_path: Path
    ) -> None:
        """Neither taken nor dropped in silence: refused ``decision.filing``, the decision as it was."""
        refused: list[str] = []

        def choose() -> None:
            asked = running.ask()
            with pytest.raises(MediumFiling) as refusal:
                service.resolve(_SYSTEM, str(asked), "tvdb", _CORRECTED[0])
            refused.append(refusal.value.code)
            assert _row(db_path, asked)["status"] == "pending"

        running.during[Rung.DISPATCH] = choose

        running.run()

        assert refused == ["decision.filing"]
        assert running.filed() == {}
