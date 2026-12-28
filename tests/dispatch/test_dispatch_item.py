"""Unit tests for the shared dispatch-item template (plan phase-02 P2.2).

These exercise :func:`personalscraper.dispatch._item._dispatch_item` in
isolation, with *fake* transfer strategies so the template's own scaffold
logic is the unit under test (not rsync). The template is driven through a real
:class:`Dispatcher` over a real :class:`EventBus` (events flow through the bus,
per the required-param rule) with tmp_path-simulated staging + storage disks and
a DB-backed :class:`MediaIndex`.

Coverage:

- **Journal-on-destruction (F1)** — a supersede whose transfer reports
  ``destroyed=True`` appends exactly ONE destructive ``overwrite`` row (op,
  path, actor, detail all driven by the spec); a ``destroyed=False`` add-only
  supersede appends NONE.
- **Identity-guard veto short-circuits** — a spec ``identity_guard`` returning a
  reason skips the item without calling the transfer or journaling anything.
- **``existing_action`` passthrough** — the spec's action label (``replaced`` /
  ``merged``) and ``journal_op`` are reported verbatim.
- **New-media path** — no existing copy routes through ``_move_new`` (never the
  spec ``transfer_fn``) and journals nothing.
- **Failure path** — a failed transfer reports ``error`` and journals nothing.
- **Permit consult** — a VETO marks a breach but the supersede still proceeds;
  a raising permit is fail-open (no breach, transfer proceeds).
- **Acquired-events emit** — events returned by ``record_dispatch`` flow onto
  the bus once the transfer succeeds.
- **Merge-impact classifier** — the ``_classify_merge_impact`` helper separates a
  genuine episode supersede (``"overwrite"``) from a pure metadata/artwork
  regeneration (``"metadata-refresh"``) and from a pure add (``"add-only"``),
  including on the PRODUCTION folder shape where show-level sidecars
  (``tvshow.nfo``, ``poster.jpg``, …) are always shared with the destination.
"""

from __future__ import annotations

import shutil
import sqlite3
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import pytest

from personalscraper.conf import ids as CID
from personalscraper.conf import sandbox_guard
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.disks import DiskConfig
from personalscraper.config import Settings
from personalscraper.core.delete_permit import ALLOW, FilingBreak, ObligationsUnreadable, PermitDecision, veto
from personalscraper.core.event_bus import Event, EventBus
from personalscraper.dispatch import _item
from personalscraper.dispatch._item import (
    DispatchSpec,
    TransferOutcome,
    _classify_merge_impact,
    _dispatch_item,
    _dispatch_item_holding,
    _merge_impact,
    canonical_name_from_destination,
)
from personalscraper.dispatch._movie import dispatch_movie
from personalscraper.dispatch._tv import dispatch_tvshow
from personalscraper.dispatch._types import DispatchResult
from personalscraper.dispatch.disk_scanner import DiskStatus
from personalscraper.dispatch.dispatcher import Dispatcher
from personalscraper.dispatch.events import ItemDispatched
from personalscraper.dispatch.filing_progress import FilingProgress, FilingState, reporting_filings
from personalscraper.dispatch.filing_signal import FilingStopped, stoppable_before_the_copy
from personalscraper.dispatch.media_index import IndexEntry, MediaIndex
from personalscraper.dispatch.run import dispatch_one
from personalscraper.indexer.destructive_journal import (
    FAILED_PREFIX,
    INTENT_PREFIX,
    NOTHING_DESTROYED_PREFIX,
    OP_METADATA_REFRESH,
    OP_OVERWRITE,
    AppDestructionJournal,
    RewrittenKind,
    list_recent,
    read_page,
)
from personalscraper.lock import dispatch_disk_lock, library_folder_lock
from personalscraper.pipeline_events import ItemProgressed
from personalscraper.reports.reasons import StepReason, StepReasonCode
from personalscraper.verify.verifier import VerifyResult
from tests._provider_ids import seed_entry
from tests.conftest import LoggedEvents

_GB = 1024**3


# ---------------------------------------------------------------------------
# Infrastructure fixtures (mirror the local set in test_dispatch_characterization).
# ---------------------------------------------------------------------------


@pytest.fixture()
def _rsync_available() -> None:
    """Skip when rsync is absent — the Dispatcher requires it at construction."""
    import shutil

    if shutil.which("rsync") is None:
        pytest.skip("rsync not available on this system")


@pytest.fixture()
def char_disks(tmp_path: Path) -> list[Path]:
    """Build four fake disk roots (``Disk1``…``Disk4``) under tmp_path.

    Args:
        tmp_path: Pytest temporary directory (unique per test).

    Returns:
        List of four existing directory paths used as storage disk roots.
    """
    disks: list[Path] = []
    for i in range(1, 5):
        d = tmp_path / f"Disk{i}"
        d.mkdir(parents=True, exist_ok=True)
        disks.append(d)
    return disks


@pytest.fixture()
def char_config(test_config: Config, char_disks: list[Path]) -> Config:
    """Compose a validated Config wired to the fixture disks for dispatch.

    MOVIES is accepted on disk1/disk2/disk3 so new-media disk-choice among
    multiple eligible disks is exercisable; TV_SHOWS stays on disk1.
    ``indexer.db_path`` is pinned under ``paths.data_dir`` so the dispatcher,
    the journal, and the assertions share one SQLite file. Disk thresholds are
    zeroed so tiny fixture items are never gated on free space.

    Args:
        test_config: Synthetic Config fixture (tests/fixtures/config.py).
        char_disks: Four fake disk root paths.

    Returns:
        Validated Config with disks pointing at ``char_disks`` and a pinned
        indexer DB path.
    """
    new_disks = [
        DiskConfig(id="disk1", path=char_disks[0], categories=[CID.MOVIES, CID.TV_SHOWS]),
        DiskConfig(id="disk2", path=char_disks[1], categories=[CID.MOVIES, CID.ANIME, CID.MOVIES_ANIMATION]),
        DiskConfig(
            id="disk3",
            path=char_disks[2],
            categories=[CID.MOVIES, CID.MOVIES_DOCUMENTARY, CID.TV_SHOWS_ANIMATION],
        ),
        DiskConfig(
            id="disk4",
            path=char_disks[3],
            categories=[CID.TV_SHOWS_DOCUMENTARY, CID.AUDIOBOOKS, CID.STANDUP, CID.THEATER, CID.TV_PROGRAMS],
        ),
    ]
    new_indexer = test_config.indexer.model_copy(update={"db_path": test_config.paths.data_dir / "library.db"})
    new_thresholds = test_config.thresholds.model_copy(
        update={"min_free_space_staging_gb": 0, "min_free_space_disk_gb": 0.0}
    )
    config = test_config.model_copy(update={"disks": new_disks, "indexer": new_indexer, "thresholds": new_thresholds})
    config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    return config


@pytest.fixture()
def char_db_path(char_config: Config) -> Path:
    """Return the resolved (non-None) indexer DB path pinned by ``char_config``."""
    db_path = char_config.indexer.db_path
    assert db_path is not None, "char_config must pin indexer.db_path"
    return db_path


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_media_dir(parent: Path, name: str, files: dict[str, bytes]) -> Path:
    """Create ``parent/name`` and populate it with ``files`` (relative → bytes)."""
    media_dir = parent / name
    media_dir.mkdir(parents=True, exist_ok=True)
    for rel, data in files.items():
        target = media_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return media_dir


def _seed_index(db_path: Path, entry: IndexEntry) -> None:
    """Seed the DB-backed MediaIndex with a single existing-media entry."""
    index = MediaIndex(db_path, event_bus=EventBus())
    try:
        seed_entry(index, entry)
    finally:
        index.close()


def _patch_disk_usage(monkeypatch: pytest.MonkeyPatch, free_by_path: dict[str, int]) -> None:
    """Force distinct per-disk free-space so the most-free selection is deterministic."""
    import shutil

    real_disk_usage = shutil.disk_usage

    def _fake(path: Any) -> Any:
        path_str = str(path)
        for disk_path, free_bytes in free_by_path.items():
            if path_str == disk_path or path_str.startswith(disk_path + "/"):

                class _Usage:
                    total = 1000 * _GB
                    free = free_bytes
                    used = total - free

                return _Usage()
        return real_disk_usage(path)

    monkeypatch.setattr("personalscraper.dispatch.disk_scanner.shutil.disk_usage", _fake)


class _FakeTransfer:
    """A recording fake transfer strategy with a canned :class:`TransferOutcome`.

    Records every ``(source, dest, capability)`` it is called with so a test can
    assert whether — and with what — the template invoked the transfer.
    """

    def __init__(
        self,
        *,
        success: bool,
        destroyed: bool,
        metadata_refreshed: bool = False,
        rewritten: frozenset[RewrittenKind] = frozenset(),
    ) -> None:
        """Store the canned outcome.

        Args:
            success: The ``success`` field of the returned outcome.
            destroyed: The ``destroyed`` field of the returned outcome.
            metadata_refreshed: The ``metadata_refreshed`` field of the outcome.
            rewritten: The ``rewritten`` field of the outcome.
        """
        self._rewritten = rewritten
        self._success = success
        self._destroyed = destroyed
        self._metadata_refreshed = metadata_refreshed
        self.calls: list[tuple[Path, Path, object]] = []

    def __call__(self, source: Path, dest: Path, capability: object) -> TransferOutcome:
        """Record the call and return the canned outcome."""
        self.calls.append((source, dest, capability))
        return TransferOutcome(
            success=self._success,
            destroyed=self._destroyed,
            metadata_refreshed=self._metadata_refreshed,
            rewritten=self._rewritten,
        )


def _spec(
    *,
    existing_action: Literal["replaced", "merged"] = "replaced",
    media_type: str = "movie",
    transfer_fn: object,
    identity_guard: object = None,
    journal_op: str = OP_OVERWRITE,
    bus_source: str = "dispatch.test",
) -> DispatchSpec:
    """Build a DispatchSpec with test-controlled hooks.

    Args:
        existing_action: The supersede action label reported by the template.
        media_type: ``"movie"`` / ``"tvshow"`` threaded to resolve + index.
        transfer_fn: The (usually fake) transfer strategy.
        identity_guard: Optional §7 guard; ``None`` for no guard.
        journal_op: The op recorded on a destruction.
        bus_source: The ItemDispatched source label.

    Returns:
        A DispatchSpec ready to pass to :func:`_dispatch_item`.
    """
    return DispatchSpec(
        media_type=media_type,
        existing_action=existing_action,
        transfer_fn=transfer_fn,  # type: ignore[arg-type]
        identity_guard=identity_guard,  # type: ignore[arg-type]
        canonical_name_rule=canonical_name_from_destination,
        journal_op=journal_op,
        journal_detail=lambda src: f"TEST destruction — « {src.name} »",
        bus_source=bus_source,
        metadata_journal_detail=lambda src: f"TEST métadonnées — « {src.name} »",
    )


def _journal_rows(db_path: Path, dest: Path, op: str) -> list[dict[str, object]]:
    """Return journal rows of kind ``op`` recorded for ``dest``."""
    return [r for r in list_recent(db_path) if r["op"] == op and str(r["path"]) == str(dest)]


def _overwrite_rows(db_path: Path, dest: Path) -> list[dict[str, object]]:
    """Return the ``overwrite`` rows journaled for ``dest`` but the intent written before the transfer (row 645, 1b)."""
    return [r for r in _journal_rows(db_path, dest, OP_OVERWRITE) if not str(r["detail"]).startswith(INTENT_PREFIX)]


def _row_kinds(db_path: Path, dest: Path, op: str) -> list[str]:
    """Name each row journaled for ``dest`` under ``op`` by its detail's prefix, newest first.

    Returns:
        ``"intent"``, ``"failed"``, ``"nothing destroyed"`` or ``"act"`` per row.
    """
    kinds = {INTENT_PREFIX: "intent", FAILED_PREFIX: "failed", NOTHING_DESTROYED_PREFIX: "nothing destroyed"}
    return [
        next((kind for prefix, kind in kinds.items() if str(r["detail"]).startswith(prefix)), "act")
        for r in _journal_rows(db_path, dest, op)
    ]


def _served_overwrites(db_path: Path, dest: Path) -> list[str]:
    """Return the paths of the ``overwrite`` lines the served journal shows for ``dest``."""
    return [r.path for r in read_page(db_path, limit=100, offset=0)[1] if r.op == OP_OVERWRITE and r.path == str(dest)]


def _seed_existing_movie(char_config: Config, char_db_path: Path, char_disks: list[Path], name: str) -> Path:
    """Create + index an on-disk movie so the resolver routes to supersede.

    Args:
        char_config: Dispatch-wired Config fixture.
        char_db_path: Shared indexer DB path.
        char_disks: Fake disk roots.
        name: Movie folder basename.

    Returns:
        The existing on-disk folder path (destination of the supersede).
    """
    movies_folder = char_config.category(CID.MOVIES).folder_name
    existing = _make_media_dir(char_disks[0] / movies_folder, name, {"old.mkv": b"x" * 16})
    _seed_index(
        char_db_path,
        IndexEntry(name=name, disk="disk1", category=CID.MOVIES, path=str(existing), media_type="movie"),
    )
    return existing


# ---------------------------------------------------------------------------
# Journal-on-destruction (F1)
# ---------------------------------------------------------------------------


def test_supersede_destroyed_journals_exactly_one_row(
    char_config: Config,
    char_db_path: Path,
    char_disks: list[Path],
    tmp_path: Path,
    _rsync_available: None,
) -> None:
    """A supersede reporting ``destroyed=True`` journals exactly one overwrite row.

    The fake transfer succeeds and reports destruction; the template must call
    the transfer once with ``(src, dest, cap)``, report the spec's
    ``existing_action``, journal ONE ``overwrite`` row (op/actor/detail from the
    spec), and emit an ItemDispatched with the spec's ``bus_source``.
    """
    name = "Dune (2021)"
    existing = _seed_existing_movie(char_config, char_db_path, char_disks, name)
    source = _make_media_dir(tmp_path / "staging_src", name, {"new.mkv": b"y" * 4096})

    transfer = _FakeTransfer(success=True, destroyed=True)
    spec = _spec(existing_action="replaced", transfer_fn=transfer, bus_source="dispatch.movie")

    events: list[Event] = []
    bus = EventBus()
    bus.subscribe(Event, events.append)
    index = MediaIndex(char_db_path, event_bus=EventBus())
    dispatcher = Dispatcher(
        char_config, Settings(), index, event_bus=bus, destruction=AppDestructionJournal(char_config.app_db_path)
    )
    try:
        result = _dispatch_item(dispatcher, source, CID.MOVIES, spec)
    finally:
        index.close()

    assert result.action == "replaced"
    assert result.disk == "disk1"
    assert result.destination == existing
    # Transfer invoked exactly once with the staging src and the on-disk dest.
    assert len(transfer.calls) == 1
    assert transfer.calls[0][0] == source
    assert transfer.calls[0][1] == existing

    rows = _overwrite_rows(char_config.app_db_path, existing)
    assert len(rows) == 1, f"exactly one overwrite row expected; got {list_recent(char_config.app_db_path)}"
    assert rows[0]["actor"] == "dispatch"
    assert rows[0]["op"] == OP_OVERWRITE
    assert name in str(rows[0]["detail"])  # spec.journal_detail(src) was used
    # Row 645 (1b): the act's row closes the intent written before the transfer.
    all_rows = _journal_rows(char_config.app_db_path, existing, OP_OVERWRITE)
    assert [str(r["detail"]).startswith(INTENT_PREFIX) for r in all_rows] == [False, True]  # newest first

    dispatched = [e for e in events if isinstance(e, ItemDispatched)]
    assert len(dispatched) == 1
    assert dispatched[0].source == "dispatch.movie"
    assert dispatched[0].action == "replaced"


def test_supersede_add_only_never_journals(
    char_config: Config,
    char_db_path: Path,
    char_disks: list[Path],
    tmp_path: Path,
    _rsync_available: None,
) -> None:
    """A supersede reporting ``destroyed=False`` (add-only) journals nothing.

    Same wiring as the destruction case, but the fake transfer reports no
    destruction — the template must run the transfer and report the action yet
    append ZERO journal rows (the trace is for destructions only, §7 / F1).
    """
    name = "Fallout (2024)"
    existing = _seed_existing_movie(char_config, char_db_path, char_disks, name)
    source = _make_media_dir(tmp_path / "staging_src", name, {"new.mkv": b"y" * 4096})

    transfer = _FakeTransfer(success=True, destroyed=False)
    spec = _spec(existing_action="replaced", transfer_fn=transfer)

    index = MediaIndex(char_db_path, event_bus=EventBus())
    dispatcher = Dispatcher(
        char_config, Settings(), index, event_bus=EventBus(), destruction=AppDestructionJournal(char_config.app_db_path)
    )
    try:
        result = _dispatch_item(dispatcher, source, CID.MOVIES, spec)
    finally:
        index.close()

    assert result.action == "replaced"
    assert len(transfer.calls) == 1  # the transfer still ran
    # Row 645 (1b): the intent written before the transfer is closed as « nothing destroyed », and served as no line.
    assert _row_kinds(char_config.app_db_path, existing, OP_OVERWRITE) == ["nothing destroyed", "intent"]
    assert _served_overwrites(char_config.app_db_path, existing) == []
    assert _journal_rows(char_config.app_db_path, existing, OP_METADATA_REFRESH) == []


def test_supersede_metadata_refresh_journals_non_destructive_row(
    char_config: Config,
    char_db_path: Path,
    char_disks: list[Path],
    tmp_path: Path,
    _rsync_available: None,
) -> None:
    """A metadata-only supersede journals ONE ``metadata-refresh`` row, never an overwrite.

    Regression for the false « épisode(s) écrasé(s) » rows: regenerating
    ``tvshow.nfo`` / artwork is traced, but as a non-destructive op — the
    ``overwrite`` kind stays reserved for genuine content destruction.
    """
    name = "Andor (2022)"
    existing = _seed_existing_movie(char_config, char_db_path, char_disks, name)
    source = _make_media_dir(tmp_path / "staging_src", name, {"new.mkv": b"y" * 4096})

    transfer = _FakeTransfer(success=True, destroyed=False, metadata_refreshed=True, rewritten=frozenset({"nfo"}))
    spec = _spec(existing_action="merged", transfer_fn=transfer)

    index = MediaIndex(char_db_path, event_bus=EventBus())
    dispatcher = Dispatcher(
        char_config, Settings(), index, event_bus=EventBus(), destruction=AppDestructionJournal(char_config.app_db_path)
    )
    try:
        _dispatch_item(dispatcher, source, CID.MOVIES, spec)
    finally:
        index.close()

    assert _journal_rows(char_config.app_db_path, existing, OP_OVERWRITE) == [], (
        "a metadata refresh is NOT an overwrite"
    )
    rows = _journal_rows(char_config.app_db_path, existing, OP_METADATA_REFRESH)
    assert len(rows) == 1, f"exactly one metadata-refresh row expected; got {list_recent(char_config.app_db_path)}"
    assert rows[0]["actor"] == "dispatch"
    assert name in str(rows[0]["detail"])
    _total, [entry] = read_page(char_config.app_db_path, limit=5, offset=0)
    assert entry.rewritten == ("nfo",)


# ---------------------------------------------------------------------------
# Identity-guard veto short-circuits
# ---------------------------------------------------------------------------


def test_identity_guard_veto_short_circuits(
    char_config: Config,
    char_db_path: Path,
    char_disks: list[Path],
    tmp_path: Path,
    _rsync_available: None,
) -> None:
    """A §7 identity-guard veto skips the item: no transfer, no journal, no emit."""
    name = "Ferrari (2023)"
    existing = _seed_existing_movie(char_config, char_db_path, char_disks, name)
    source = _make_media_dir(tmp_path / "staging_src", name, {"new.mkv": b"y" * 4096})

    transfer = _FakeTransfer(success=True, destroyed=True)
    block_reason = "Remplacement bloqué : autre média (§7)."
    spec = _spec(existing_action="replaced", transfer_fn=transfer, identity_guard=lambda s, t: block_reason)

    events: list[Event] = []
    bus = EventBus()
    bus.subscribe(Event, events.append)
    index = MediaIndex(char_db_path, event_bus=EventBus())
    dispatcher = Dispatcher(
        char_config, Settings(), index, event_bus=bus, destruction=AppDestructionJournal(char_config.app_db_path)
    )
    try:
        result = _dispatch_item(dispatcher, source, CID.MOVIES, spec)
    finally:
        index.close()

    assert result.action == "skipped"
    assert result.reason == block_reason
    assert transfer.calls == []  # transfer never invoked
    assert _journal_rows(char_config.app_db_path, existing, OP_OVERWRITE) == []
    assert [e for e in events if isinstance(e, ItemDispatched)] == []
    # Source is untouched (nothing consumed the staging folder).
    assert source.exists()


# ---------------------------------------------------------------------------
# existing_action + journal_op passthrough (TV "merged")
# ---------------------------------------------------------------------------


def test_existing_action_and_journal_op_passthrough_for_merge(
    char_config: Config,
    char_db_path: Path,
    char_disks: list[Path],
    tmp_path: Path,
    _rsync_available: None,
) -> None:
    """A ``merged`` spec reports ``merged`` and journals with the spec's op.

    Uses a TV-show spec (``existing_action="merged"``, ``media_type="tvshow"``)
    with a fake destroying transfer to prove the template threads the family
    label and journal op through verbatim (no movie-specific hardcoding).
    """
    name = "Fallout (2024)"
    tv_folder = char_config.category(CID.TV_SHOWS).folder_name
    existing = _make_media_dir(char_disks[0] / tv_folder, name, {"Saison 01/episode1.mkv": b"x" * 16})
    _seed_index(
        char_db_path,
        IndexEntry(name=name, disk="disk1", category=CID.TV_SHOWS, path=str(existing), media_type="tvshow"),
    )
    source = _make_media_dir(tmp_path / "staging_src", name, {"Saison 01/episode1.mkv": b"y" * 4096})

    transfer = _FakeTransfer(success=True, destroyed=True)
    spec = _spec(
        existing_action="merged",
        media_type="tvshow",
        transfer_fn=transfer,
        bus_source="dispatch.tv",
    )

    events: list[Event] = []
    bus = EventBus()
    bus.subscribe(Event, events.append)
    index = MediaIndex(char_db_path, event_bus=EventBus())
    dispatcher = Dispatcher(
        char_config, Settings(), index, event_bus=bus, destruction=AppDestructionJournal(char_config.app_db_path)
    )
    try:
        result = _dispatch_item(dispatcher, source, CID.TV_SHOWS, spec)
    finally:
        index.close()

    assert result.action == "merged"
    rows = _overwrite_rows(char_config.app_db_path, existing)
    assert len(rows) == 1
    assert rows[0]["op"] == OP_OVERWRITE
    dispatched = [e for e in events if isinstance(e, ItemDispatched)]
    assert len(dispatched) == 1
    assert dispatched[0].action == "merged"
    assert dispatched[0].source == "dispatch.tv"


# ---------------------------------------------------------------------------
# New-media path (never uses spec.transfer_fn; never journals)
# ---------------------------------------------------------------------------


def test_new_media_moves_via_move_new_and_never_journals(
    char_config: Config,
    char_db_path: Path,
    char_disks: list[Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    _rsync_available: None,
) -> None:
    """New media routes through ``_move_new`` (not ``transfer_fn``) and journals nothing.

    ``_move_new`` is faked (returns True without touching files) so the test is
    hermetic; the spec's ``transfer_fn`` must NOT be called on the new-media
    branch, no destructive row is journaled, and an ItemDispatched ``moved``
    event lands with the spec's ``bus_source``. Disk free space is forced so the
    most-free disk (disk2) is deterministic.
    """
    _patch_disk_usage(
        monkeypatch,
        {
            str(char_disks[0]): 100 * _GB,
            str(char_disks[1]): 500 * _GB,
            str(char_disks[2]): 200 * _GB,
            str(char_disks[3]): 50 * _GB,
        },
    )
    name = "Oppenheimer (2023)"
    source = _make_media_dir(tmp_path / "staging_src", name, {"movie.mkv": b"\x00" * 4096})

    move_calls: list[tuple[Path, Path]] = []

    transfer = _FakeTransfer(success=True, destroyed=True)
    spec = _spec(existing_action="replaced", transfer_fn=transfer, bus_source="dispatch.movie")

    events: list[Event] = []
    bus = EventBus()
    bus.subscribe(Event, events.append)
    index = MediaIndex(char_db_path, event_bus=EventBus())
    dispatcher = Dispatcher(
        char_config, Settings(), index, event_bus=bus, destruction=AppDestructionJournal(char_config.app_db_path)
    )

    def _fake_move_new(src: Path, dst: Path, capability: object = None) -> bool:
        move_calls.append((src, dst))
        return True

    monkeypatch.setattr(dispatcher, "_move_new", _fake_move_new)

    try:
        result = _dispatch_item(dispatcher, source, CID.MOVIES, spec)
    finally:
        index.close()

    assert result.action == "moved"
    assert result.disk == "disk2"
    assert len(move_calls) == 1
    assert transfer.calls == []  # new-media path never uses the supersede transfer
    # No destruction journaled on a new placement (any op, any path).
    assert [r for r in list_recent(char_config.app_db_path) if r["op"] == "overwrite"] == []
    dispatched = [e for e in events if isinstance(e, ItemDispatched)]
    assert len(dispatched) == 1
    assert dispatched[0].action == "moved"
    assert dispatched[0].source == "dispatch.movie"


# ---------------------------------------------------------------------------
# Sandbox guard wiring (driven under ``staging``)
# ---------------------------------------------------------------------------


def test_existing_copy_outside_every_preprod_root_is_refused_under_staging(
    char_config: Config,
    char_db_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    _rsync_available: None,
) -> None:
    """Under staging a supersede whose existing copy sits outside every root is refused.

    The template must end the item as an error naming the sandbox guard before
    the transfer, leaving source and destination untouched.
    """
    name = "Dune (2021)"
    existing = _make_media_dir(tmp_path / "prod-media" / "Films", name, {"old.mkv": b"x" * 16})
    _seed_index(
        char_db_path,
        IndexEntry(name=name, disk="disk1", category=CID.MOVIES, path=str(existing), media_type="movie"),
    )
    source = _make_media_dir(tmp_path / "staging_src", name, {"new.mkv": b"y" * 4096})
    transfer = _FakeTransfer(success=True, destroyed=True)
    spec = _spec(existing_action="replaced", transfer_fn=transfer, bus_source="dispatch.movie")

    index = MediaIndex(char_db_path, event_bus=EventBus())
    dispatcher = Dispatcher(
        char_config, Settings(), index, event_bus=EventBus(), destruction=AppDestructionJournal(char_config.app_db_path)
    )
    monkeypatch.setattr(sandbox_guard, "is_mounted", lambda path: True)
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "staging")
    try:
        result = _dispatch_item(dispatcher, source, CID.MOVIES, spec)
    finally:
        index.close()

    assert result.action == "error"
    assert "Sandbox guard" in result.reason
    assert result.destination == existing
    assert transfer.calls == []
    assert [p.name for p in source.iterdir()] == ["new.mkv"]
    assert [p.name for p in existing.iterdir()] == ["old.mkv"]
    assert _journal_rows(char_config.app_db_path, existing, OP_OVERWRITE) == []


def test_new_media_on_an_unmarked_disk_is_refused_under_staging(
    char_config: Config,
    char_db_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    _rsync_available: None,
) -> None:
    """Under staging a new-media move onto a disk root with no marker is refused.

    Nothing is moved: ``_move_new`` and the spec transfer are never called and
    the source stays where it was.
    """
    name = "Oppenheimer (2023)"
    source = _make_media_dir(tmp_path / "staging_src", name, {"movie.mkv": b"\x00" * 4096})
    transfer = _FakeTransfer(success=True, destroyed=True)
    spec = _spec(existing_action="replaced", transfer_fn=transfer, bus_source="dispatch.movie")

    index = MediaIndex(char_db_path, event_bus=EventBus())
    dispatcher = Dispatcher(
        char_config, Settings(), index, event_bus=EventBus(), destruction=AppDestructionJournal(char_config.app_db_path)
    )
    move_calls: list[tuple[Path, Path]] = []

    def _fake_move_new(src: Path, dst: Path, capability: object = None) -> bool:
        move_calls.append((src, dst))
        return True

    monkeypatch.setattr(dispatcher, "_move_new", _fake_move_new)
    monkeypatch.setattr(sandbox_guard, "is_mounted", lambda path: True)
    # The disk scanner's own marker check would hide the disks and end the item as
    # "no disk"; report them usable so the template's destination guard is what judges.
    monkeypatch.setattr(
        "personalscraper.dispatch._item.get_disk_status",
        lambda disk: DiskStatus(config=disk, free_space_gb=100.0, is_mounted=True),
    )
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "staging")
    try:
        result = _dispatch_item(dispatcher, source, CID.MOVIES, spec)
    finally:
        index.close()

    assert result.action == "error"
    assert "Sandbox guard" in result.reason
    assert result.destination is not None
    assert not result.destination.exists()
    assert move_calls == []
    assert transfer.calls == []
    assert [p.name for p in source.iterdir()] == ["movie.mkv"]


# ---------------------------------------------------------------------------
# Failure path
# ---------------------------------------------------------------------------


def test_failed_transfer_reports_error_and_never_journals(
    char_config: Config,
    char_db_path: Path,
    char_disks: list[Path],
    tmp_path: Path,
    _rsync_available: None,
) -> None:
    """A failed transfer reports ``error``, journals nothing, and emits nothing."""
    name = "Dune (2021)"
    existing = _seed_existing_movie(char_config, char_db_path, char_disks, name)
    source = _make_media_dir(tmp_path / "staging_src", name, {"new.mkv": b"y" * 4096})

    transfer = _FakeTransfer(success=False, destroyed=False)
    spec = _spec(existing_action="replaced", transfer_fn=transfer)

    events: list[Event] = []
    bus = EventBus()
    bus.subscribe(Event, events.append)
    index = MediaIndex(char_db_path, event_bus=EventBus())
    dispatcher = Dispatcher(
        char_config, Settings(), index, event_bus=bus, destruction=AppDestructionJournal(char_config.app_db_path)
    )
    try:
        result = _dispatch_item(dispatcher, source, CID.MOVIES, spec)
    finally:
        index.close()

    assert result.action == "error"
    assert len(transfer.calls) == 1
    assert _served_overwrites(char_config.app_db_path, existing) == []
    # Row 645 (1b): the intent written before the transfer is closed as failed.
    all_rows = _journal_rows(char_config.app_db_path, existing, OP_OVERWRITE)
    assert [str(r["detail"]).split(": ", 1)[0] for r in all_rows] == ["failed", "intent"]  # newest first
    assert [e for e in events if isinstance(e, ItemDispatched)] == []


def test_supersede_writes_its_intent_row_before_the_transfer(
    char_config: Config,
    char_db_path: Path,
    char_disks: list[Path],
    tmp_path: Path,
    _rsync_available: None,
) -> None:
    """The journal holds an intent row BEFORE the destructive transfer runs, closed after (row 645, 1b).

    The row was written only after the destruction: a stop mid-transfer left no trace at all.
    """
    name = "Dune (2021)"
    existing = _seed_existing_movie(char_config, char_db_path, char_disks, name)
    source = _make_media_dir(tmp_path / "staging_src", name, {"new.mkv": b"y" * 4096})
    seen_during_transfer: list[list[dict[str, object]]] = []

    def transfer(src: Path, dest: Path, capability: object) -> TransferOutcome:
        seen_during_transfer.append(_journal_rows(char_config.app_db_path, existing, OP_OVERWRITE))
        return TransferOutcome(success=True, destroyed=True)

    spec = _spec(existing_action="replaced", transfer_fn=transfer)
    index = MediaIndex(char_db_path, event_bus=EventBus())
    dispatcher = Dispatcher(
        char_config, Settings(), index, event_bus=EventBus(), destruction=AppDestructionJournal(char_config.app_db_path)
    )
    try:
        result = _dispatch_item(dispatcher, source, CID.MOVIES, spec)
    finally:
        index.close()

    assert result.action == "replaced"
    assert len(seen_during_transfer) == 1
    intents = seen_during_transfer[0]
    assert len(intents) == 1
    assert str(intents[0]["detail"]).startswith("intent: ")
    assert len(_overwrite_rows(char_config.app_db_path, existing)) == 1  # the closing row


def test_failed_supersede_closes_its_intent_row_as_failed(
    char_config: Config,
    char_db_path: Path,
    char_disks: list[Path],
    tmp_path: Path,
    _rsync_available: None,
) -> None:
    """A failed transfer closes the intent row with a ``failed:`` row, so no intent is left open (row 645, 1b)."""
    name = "Dune (2021)"
    existing = _seed_existing_movie(char_config, char_db_path, char_disks, name)
    source = _make_media_dir(tmp_path / "staging_src", name, {"new.mkv": b"y" * 4096})
    spec = _spec(existing_action="replaced", transfer_fn=_FakeTransfer(success=False, destroyed=False))
    index = MediaIndex(char_db_path, event_bus=EventBus())
    dispatcher = Dispatcher(
        char_config, Settings(), index, event_bus=EventBus(), destruction=AppDestructionJournal(char_config.app_db_path)
    )
    try:
        result = _dispatch_item(dispatcher, source, CID.MOVIES, spec)
    finally:
        index.close()

    assert result.action == "error"
    details = [str(r["detail"]) for r in reversed(_journal_rows(char_config.app_db_path, existing, OP_OVERWRITE))]
    assert [d.split(": ", 1)[0] for d in details] == ["intent", "failed"]


# ---------------------------------------------------------------------------
# Permit consult (shared scaffold)
# ---------------------------------------------------------------------------


class _RecordingPermit:
    """A permit returning a canned decision and recording what a filing asks it."""

    def __init__(self, decision: PermitDecision, *, seeds_from_library: bool = False) -> None:
        self._decision = decision
        self._seeds_from_library = seeds_from_library
        self.asked: list[tuple[Path, tuple[Path, ...] | None]] = []

    def may_delete(self, path: Path) -> PermitDecision:
        """Return the canned decision."""
        return self._decision

    def record_dispatch(self, *, staging_source: Path, dispatched_dest: Path) -> list[Event]:
        """No-op recorder — announces nothing."""
        return []

    def filing_break(self, path: Path, destroyed: Sequence[Path] | None = None) -> FilingBreak:
        """Record the question and answer whether the owed torrent seeds from the library's own files."""
        self.asked.append((path, None if destroyed is None else tuple(destroyed)))
        return FilingBreak.OWED if self._seeds_from_library else FilingBreak.NONE


class _RaisingPermit(_RecordingPermit):
    """A permit whose ``may_delete`` raises — exercises the fail-open branch."""

    def may_delete(self, path: Path) -> PermitDecision:
        """Raise to simulate an unreadable permit store."""
        raise RuntimeError("permit store unreadable")


class _UnreadablePermit(_RecordingPermit):
    """A permit that says it cannot read the seed obligations (the typed unknown)."""

    def may_delete(self, path: Path) -> PermitDecision:
        """Raise the typed unknown every real permit raises on an unreadable store."""
        raise ObligationsUnreadable("acquire.db is quarantined")


def test_unreadable_obligations_keep_the_folder_in_place(
    char_config: Config,
    char_db_path: Path,
    char_disks: list[Path],
    tmp_path: Path,
    _rsync_available: None,
) -> None:
    """The typed unknown skips the supersede: no transfer, no breach, the staged medium stays (row 696).

    Design: docs/reference/storage.md#acquire-store-quarantine
    Contract: A permit raising ObligationsUnreadable keeps the folder in place, with the reason
    ``step.dispatch.seed_obligations_unknown``.
    """
    name = "Dune (2021)"
    _seed_existing_movie(char_config, char_db_path, char_disks, name)
    source = _make_media_dir(tmp_path / "staging_src", name, {"new.mkv": b"y" * 4096})

    permit = _UnreadablePermit(ALLOW)
    transfer = _FakeTransfer(success=True, destroyed=True)
    spec = _spec(existing_action="replaced", transfer_fn=transfer)

    index = MediaIndex(char_db_path, event_bus=EventBus())
    dispatcher = Dispatcher(
        char_config,
        Settings(),
        index,
        event_bus=EventBus(),
        permit=permit,
        recorder=permit,
        destruction=AppDestructionJournal(char_config.app_db_path),
    )
    try:
        result = _dispatch_item(dispatcher, source, CID.MOVIES, spec)
    finally:
        index.close()

    assert result.action == "skipped"
    assert result.step_reason == StepReason(StepReasonCode.DISPATCH_SEED_OBLIGATIONS_UNKNOWN, {"name": name})
    assert transfer.calls == []
    assert source.is_dir()


def test_a_veto_over_the_files_the_owed_torrent_seeds_from_keeps_the_folder_in_place(
    char_config: Config,
    char_db_path: Path,
    char_disks: list[Path],
    tmp_path: Path,
    _rsync_available: None,
) -> None:
    """The replace would destroy the files an owed torrent seeds: it waits, nothing destroyed nor stamped.

    Contract: a veto whose torrent seeds from the folder skips the supersede with the reason
    ``step.dispatch.seed_owed``: no transfer, no breach, no journal row, the staged medium stays.
    """
    name = "Dune (2021)"
    existing = _seed_existing_movie(char_config, char_db_path, char_disks, name)
    source = _make_media_dir(tmp_path / "staging_src", name, {"new.mkv": b"y" * 4096})

    permit = _RecordingPermit(veto("live seed obligation unmet"), seeds_from_library=True)
    transfer = _FakeTransfer(success=True, destroyed=True)
    spec = _spec(existing_action="replaced", transfer_fn=transfer)

    index = MediaIndex(char_db_path, event_bus=EventBus())
    dispatcher = Dispatcher(
        char_config,
        Settings(),
        index,
        event_bus=EventBus(),
        permit=permit,
        recorder=permit,
        destruction=AppDestructionJournal(char_config.app_db_path),
    )
    try:
        result = _dispatch_item(dispatcher, source, CID.MOVIES, spec)
    finally:
        index.close()

    assert result.action == "skipped"
    assert result.step_reason == StepReason(StepReasonCode.DISPATCH_SEED_OWED, {"name": name})
    assert permit.asked == [(existing, (existing,))]  # a film's replace destroys its whole folder (row 1013)
    assert transfer.calls == []
    assert _overwrite_rows(char_config.app_db_path, existing) == []
    assert source.is_dir() and existing.is_dir()


def test_a_veto_over_a_torrent_seeding_its_own_copy_supersedes_and_stamps_nothing(
    char_config: Config,
    char_db_path: Path,
    char_disks: list[Path],
    tmp_path: Path,
    _rsync_available: None,
) -> None:
    """A VETO whose torrent seeds elsewhere: the library is a copy, the supersede runs, no breach."""
    name = "Dune (2021)"
    existing = _seed_existing_movie(char_config, char_db_path, char_disks, name)
    source = _make_media_dir(tmp_path / "staging_src", name, {"new.mkv": b"y" * 4096})

    permit = _RecordingPermit(veto("live seed obligation unmet"))
    transfer = _FakeTransfer(success=True, destroyed=True)
    spec = _spec(existing_action="replaced", transfer_fn=transfer)

    index = MediaIndex(char_db_path, event_bus=EventBus())
    dispatcher = Dispatcher(
        char_config,
        Settings(),
        index,
        event_bus=EventBus(),
        permit=permit,
        recorder=permit,
        destruction=AppDestructionJournal(char_config.app_db_path),
    )
    try:
        result = _dispatch_item(dispatcher, source, CID.MOVIES, spec)
    finally:
        index.close()

    assert result.action == "replaced"
    assert permit.asked == [(existing, (existing,))]  # a film's replace destroys its whole folder (row 1013)
    assert len(transfer.calls) == 1  # supersede proceeded
    assert len(_overwrite_rows(char_config.app_db_path, existing)) == 1


def test_permit_error_is_fail_open_no_breach(
    char_config: Config,
    char_db_path: Path,
    char_disks: list[Path],
    tmp_path: Path,
    _rsync_available: None,
) -> None:
    """A raising permit is treated as ALLOW: supersede proceeds, no breach marked."""
    name = "Dune (2021)"
    _seed_existing_movie(char_config, char_db_path, char_disks, name)
    source = _make_media_dir(tmp_path / "staging_src", name, {"new.mkv": b"y" * 4096})

    permit = _RaisingPermit(ALLOW)
    transfer = _FakeTransfer(success=True, destroyed=True)
    spec = _spec(existing_action="replaced", transfer_fn=transfer)

    index = MediaIndex(char_db_path, event_bus=EventBus())
    dispatcher = Dispatcher(
        char_config,
        Settings(),
        index,
        event_bus=EventBus(),
        permit=permit,
        recorder=permit,
        destruction=AppDestructionJournal(char_config.app_db_path),
    )
    try:
        result = _dispatch_item(dispatcher, source, CID.MOVIES, spec)
    finally:
        index.close()

    assert result.action == "replaced"
    assert len(transfer.calls) == 1


# ---------------------------------------------------------------------------
# Acquired-events emit
# ---------------------------------------------------------------------------


@dataclass(frozen=True, kw_only=True)
class _AcquiredMarker(Event):
    """A sentinel event a fake recorder returns for the template to emit."""

    tag: str = "acquired"


class _AnnouncingRecorder:
    """A no-veto recorder that returns one sentinel event from record_dispatch."""

    def may_delete(self, path: Path) -> PermitDecision:
        """Always permit."""
        return ALLOW

    def record_dispatch(self, *, staging_source: Path, dispatched_dest: Path) -> list[Event]:
        """Return a single sentinel event to be emitted once the move succeeds."""
        return [_AcquiredMarker()]

    def filing_break(self, path: Path, destroyed: Sequence[Path] | None = None) -> FilingBreak:
        """Know of no seed a filing would break."""
        return FilingBreak.NONE


def test_acquired_events_from_recorder_flow_onto_the_bus(
    char_config: Config,
    char_db_path: Path,
    char_disks: list[Path],
    tmp_path: Path,
    _rsync_available: None,
) -> None:
    """Events returned by ``record_dispatch`` are emitted once the supersede succeeds."""
    name = "Dune (2021)"
    _seed_existing_movie(char_config, char_db_path, char_disks, name)
    source = _make_media_dir(tmp_path / "staging_src", name, {"new.mkv": b"y" * 4096})

    recorder = _AnnouncingRecorder()
    transfer = _FakeTransfer(success=True, destroyed=True)
    spec = _spec(existing_action="replaced", transfer_fn=transfer)

    events: list[Event] = []
    bus = EventBus()
    bus.subscribe(Event, events.append)
    index = MediaIndex(char_db_path, event_bus=EventBus())
    dispatcher = Dispatcher(
        char_config,
        Settings(),
        index,
        event_bus=bus,
        recorder=recorder,
        destruction=AppDestructionJournal(char_config.app_db_path),
    )
    try:
        _dispatch_item(dispatcher, source, CID.MOVIES, spec)
    finally:
        index.close()

    assert any(isinstance(e, _AcquiredMarker) for e in events), "record_dispatch events must be emitted on success"


# ---------------------------------------------------------------------------
# Merge-impact classifier (_classify_merge_impact)
# ---------------------------------------------------------------------------

#: Show-level sidecars the scraper regenerates on EVERY pass. A destination that
#: has already been scraped always carries them, so every real merge shares
#: these paths with its source — the shape the bare fixtures below omit.
_SHOW_SIDECARS = {
    "tvshow.nfo": b"<tvshow/>",
    "poster.jpg": b"poster-bytes",
    "landscape.jpg": b"landscape-bytes",
    "season01-poster.jpg": b"season-poster-bytes",
}


def _make_scraped_show(parent: Path, name: str, files: dict[str, bytes]) -> Path:
    """Create a show dir in the PRODUCTION shape: ``files`` plus the sidecars."""
    return _make_media_dir(parent, name, {**_SHOW_SIDECARS, **files})


def test_merge_impact_same_filename_overwrite_is_destruction(tmp_path: Path) -> None:
    """Same relative path present on disk → the merge overwrites it (destruction)."""
    source = _make_media_dir(tmp_path / "src", "Show", {"Saison 01/S01E01 - Pilot.mkv": b"y" * 8})
    dest = _make_media_dir(tmp_path / "dst", "Show", {"Saison 01/S01E01 - Pilot.mkv": b"x" * 8})
    assert _classify_merge_impact(source, dest) == "overwrite"


def test_merge_impact_rescrape_rename_is_destruction(tmp_path: Path) -> None:
    """Same (season, episode) key under a different filename → purge destroys it."""
    source = _make_media_dir(tmp_path / "src", "Show", {"Saison 01/S04E06 - NEW.mkv": b"y" * 8})
    dest = _make_media_dir(tmp_path / "dst", "Show", {"Saison 01/S04E06 - OLD.mkv": b"x" * 8})
    assert _classify_merge_impact(source, dest) == "overwrite"


def test_merge_impact_add_only_is_not_destruction(tmp_path: Path) -> None:
    """Distinct episodes, no shared path or key → add-only, nothing to journal."""
    source = _make_media_dir(tmp_path / "src", "Show", {"Saison 01/S04E07 - NEW.mkv": b"y" * 8})
    dest = _make_media_dir(tmp_path / "dst", "Show", {"Saison 01/S04E06 - OLD.mkv": b"x" * 8})
    assert _classify_merge_impact(source, dest) == "add-only"


def test_merge_impact_lists_exactly_the_files_the_merge_destroys(tmp_path: Path) -> None:
    """Row 1013: the overwritten video (no episode key) and the purged rename are named; the rest is not."""
    source = _make_media_dir(
        tmp_path / "src",
        "Show",
        {"Extras/Making of.mkv": b"y", "Saison 01/S04E06 - NEW.mkv": b"y", "Saison 02/S02E01.mkv": b"y"},
    )
    dest = _make_media_dir(
        tmp_path / "dst",
        "Show",
        {"Extras/Making of.mkv": b"x", "Saison 01/S04E06 - OLD.mkv": b"x", "Saison 01/S04E07.mkv": b"x"},
    )

    destroyed, rewritten = _merge_impact(source, dest)

    assert sorted(destroyed) == sorted([dest / "Extras" / "Making of.mkv", dest / "Saison 01" / "S04E06 - OLD.mkv"])
    assert rewritten == frozenset()


def test_a_merge_reports_the_sidecars_it_wrote_over_and_no_other(tmp_path: Path) -> None:
    """The journal names what was written: an artwork the library did not hold is an addition, not a rewrite."""
    source = _make_media_dir(
        tmp_path / "src",
        "Show",
        {"tvshow.nfo": b"y", "poster.jpg": b"y", "Trailers/Show-trailer.mp4": b"y", "Saison 01/S01E02.mkv": b"y"},
    )
    dest = _make_media_dir(tmp_path / "dst", "Show", {"tvshow.nfo": b"x", "Trailers/Show-trailer.mp4": b"x"})

    assert _merge_impact(source, dest) == ([], frozenset({"nfo", "trailer"}))


def test_merge_impact_missing_dest_is_not_destruction(tmp_path: Path) -> None:
    """A destination that does not exist yet cannot be superseded."""
    source = _make_media_dir(tmp_path / "src", "Show", {"Saison 01/S01E01 - Pilot.mkv": b"y" * 8})
    dest = tmp_path / "dst" / "Show"  # never created
    assert _classify_merge_impact(source, dest) == "add-only"


# --- Regression: the weekly-episode merge must NOT read as an overwrite ------
#
# Journal rows observed 2026-07-24 → 2026-08-05 (President Curtis, Furious,
# Ted Lasso, …) claimed « épisode(s) écrasé(s) » on merges that only ADDED a new
# weekly episode. The predicate walked EVERY source file and fired on the first
# shared path — always a regenerated show-level sidecar, never an episode.


def test_merge_impact_add_only_with_shared_sidecars_is_metadata_refresh(tmp_path: Path) -> None:
    """Production shape: new episode + regenerated sidecars → metadata-refresh, NOT overwrite.

    Mirrors the President Curtis (2026) dispatch of 2026-08-04 03:44: S01E01
    already on disk and untouched, S01E02 added, ``tvshow.nfo`` / posters
    rewritten. No episode was superseded, so no ``overwrite`` may be journaled.
    """
    source = _make_scraped_show(
        tmp_path / "src",
        "President Curtis (2026)",
        {"Saison 01/S01E02 - Triangle.mkv": b"b" * 8, "Saison 01/S01E02 - Triangle.nfo": b"b"},
    )
    dest = _make_scraped_show(
        tmp_path / "dst",
        "President Curtis (2026)",
        {"Saison 01/S01E01 - Pilot.mkv": b"a" * 8, "Saison 01/S01E01 - Pilot.nfo": b"a"},
    )
    assert _classify_merge_impact(source, dest) == "metadata-refresh"


def test_merge_impact_episode_overwrite_wins_over_shared_sidecars(tmp_path: Path) -> None:
    """A genuine episode supersede still classifies as overwrite despite the sidecars.

    The sidecars are shared here too — the metadata signal must never mask a
    real episode destruction.
    """
    source = _make_scraped_show(tmp_path / "src", "Show (2020)", {"Saison 01/S01E01 - Pilot.mkv": b"y" * 8})
    dest = _make_scraped_show(tmp_path / "dst", "Show (2020)", {"Saison 01/S01E01 - Pilot.mkv": b"x" * 8})
    assert _classify_merge_impact(source, dest) == "overwrite"


def test_merge_impact_episode_sidecar_rewrite_alone_is_metadata_refresh(tmp_path: Path) -> None:
    """Rewriting an episode's own .nfo/-thumb while keeping the video is a refresh."""
    source = _make_scraped_show(
        tmp_path / "src",
        "Show (2020)",
        {"Saison 01/S01E01 - Pilot.nfo": b"new", "Saison 01/S01E01 - Pilot-thumb.jpg": b"new"},
    )
    dest = _make_scraped_show(
        tmp_path / "dst",
        "Show (2020)",
        {
            "Saison 01/S01E01 - Pilot.mkv": b"x" * 8,
            "Saison 01/S01E01 - Pilot.nfo": b"old",
            "Saison 01/S01E01 - Pilot-thumb.jpg": b"old",
        },
    )
    assert _classify_merge_impact(source, dest) == "metadata-refresh"


def test_merge_impact_trailer_rewrite_is_metadata_refresh(tmp_path: Path) -> None:
    """A re-downloaded trailer is an auxiliary asset, not a superseded episode.

    Found in prod on « Top Chef Le Concours Parallèle (2026) » (2026-08-06): the
    staging folder carried `Trailers/<show>.mp4` alongside a genuinely NEW
    episode, and the destination already had that trailer. A trailer is a video
    by extension, so the first fix still called the merge an ``overwrite`` — the
    journal would have claimed « épisode(s) écrasé(s) » with no episode touched.
    """
    source = _make_scraped_show(
        tmp_path / "src",
        "Top Chef (2026)",
        {
            "Saison 17/S17E10 - Episode 10.mkv": b"new" * 8,
            "Trailers/Top Chef (2026).mp4": b"trailer-new",
        },
    )
    dest = _make_scraped_show(
        tmp_path / "dst",
        "Top Chef (2026)",
        {
            "Saison 17/S17E09 - Episode 9.mkv": b"old" * 8,
            "Trailers/Top Chef (2026).mp4": b"trailer-old",
        },
    )
    assert _classify_merge_impact(source, dest) == "metadata-refresh"


def test_merge_impact_season_trailer_rewrite_is_metadata_refresh(tmp_path: Path) -> None:
    """The per-season trailer folder (``Saison NN/Trailers/``) counts the same."""
    source = _make_scraped_show(
        tmp_path / "src",
        "Show (2020)",
        {"Saison 01/Trailers/Show (2020) - Saison 01.mp4": b"new"},
    )
    dest = _make_scraped_show(
        tmp_path / "dst",
        "Show (2020)",
        {
            "Saison 01/S01E01 - Pilot.mkv": b"x" * 8,
            "Saison 01/Trailers/Show (2020) - Saison 01.mp4": b"old",
        },
    )
    assert _classify_merge_impact(source, dest) == "metadata-refresh"


def test_merge_impact_episode_overwrite_wins_over_shared_trailer(tmp_path: Path) -> None:
    """A shared trailer must never mask a genuine episode supersede."""
    source = _make_scraped_show(
        tmp_path / "src",
        "Show (2020)",
        {
            "Saison 01/S01E01 - Pilot.mkv": b"y" * 8,
            "Trailers/Show (2020).mp4": b"trailer-new",
        },
    )
    dest = _make_scraped_show(
        tmp_path / "dst",
        "Show (2020)",
        {
            "Saison 01/S01E01 - Pilot.mkv": b"x" * 8,
            "Trailers/Show (2020).mp4": b"trailer-old",
        },
    )
    assert _classify_merge_impact(source, dest) == "overwrite"


def test_tv_spec_wires_the_metadata_refresh_detail() -> None:
    """The TV spec must wire a metadata detail, else the refresh is journaled nowhere.

    Guards the wiring itself: dropping ``metadata_journal_detail`` would silently
    return the panel to a blank on every add-only merge, and the operator would
    have no trace of the sidecar rewrite at all.
    """
    from personalscraper.dispatch._tv import _TV_SPEC

    assert _TV_SPEC.metadata_journal_detail is not None
    detail = _TV_SPEC.metadata_journal_detail(Path("/staging/President Curtis (2026)"))
    assert "President Curtis (2026)" in detail
    # The wording must state plainly that nothing was overwritten — the whole
    # point of splitting this kind out of `overwrite`.
    assert "aucun épisode écrasé" in detail


# ---------------------------------------------------------------------------
# The per-disk dispatch lock (K4b P6): taken only when the caller hands it
# ---------------------------------------------------------------------------


def _disk_is_held(data_dir: Path, disk_id: str) -> bool:
    """Probe, without waiting, whether the dispatch lock of *disk_id* is held.

    Args:
        data_dir: The pipeline data directory the lock lives under.
        disk_id: The disk whose lock is probed.

    Returns:
        ``True`` when another holder has the lock, ``False`` when it is free.
    """
    from personalscraper.core.sqlite import SqliteLockError, db_lock

    disk_dir = data_dir / "locks" / "disk"
    disk_dir.mkdir(parents=True, exist_ok=True)
    try:
        with db_lock(disk_dir / disk_id, timeout=0):
            return False
    except SqliteLockError:
        return True


class _ProbingTransfer(_FakeTransfer):
    """A fake supersede that records whether the destination disk's lock is held while it runs."""

    def __init__(self, data_dir: Path, disk_id: str) -> None:
        """Prepare a successful, non-destructive supersede that probes *disk_id*.

        Args:
            data_dir: The pipeline data directory.
            disk_id: The disk whose lock is probed.
        """
        super().__init__(success=True, destroyed=False)
        self._data_dir = data_dir
        self._disk_id = disk_id
        self.held: list[bool] = []
        self.lock_dir_existed: list[bool] = []

    def __call__(self, source: Path, dest: Path, capability: object) -> TransferOutcome:
        """Note whether the lock directory exists, probe the lock, then return the canned outcome."""
        self.lock_dir_existed.append((self._data_dir / "locks" / "disk").exists())
        self.held.append(_disk_is_held(self._data_dir, self._disk_id))
        return super().__call__(source, dest, capability)


def _probe_the_index_write(
    monkeypatch: pytest.MonkeyPatch, dispatcher: Dispatcher, data_dir: Path, disk_ids: tuple[str, ...]
) -> dict[str, bool]:
    """Record, from inside the index write-through, whether each disk's lock is held.

    The index write comes after the transfer, so a lock held around the transfer only
    reads free here.

    Args:
        monkeypatch: The test's monkeypatch.
        dispatcher: The dispatcher whose ``index.add`` is wrapped.
        data_dir: The pipeline data directory.
        disk_ids: The disks probed.

    Returns:
        The probes, filled by disk id when the index write runs.
    """
    held: dict[str, bool] = {}
    real_add = dispatcher.index.add

    def _probing_add(entry: IndexEntry) -> None:
        held.update({disk_id: _disk_is_held(data_dir, disk_id) for disk_id in disk_ids})
        real_add(entry)

    monkeypatch.setattr(dispatcher.index, "add", _probing_add)
    return held


@pytest.mark.parametrize("disk_lock", [True, False])
def test_a_supersede_holds_its_disk_lock_only_when_handed_it(
    char_config: Config,
    char_db_path: Path,
    char_disks: list[Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    _rsync_available: None,
    disk_lock: bool,
) -> None:
    """With ``disk_lock=True`` the supersede and its index write run under its disk's lock; by default no lock."""
    name = "Dune (2021)"
    _seed_existing_movie(char_config, char_db_path, char_disks, name)
    source = _make_media_dir(tmp_path / "staging_src", name, {"new.mkv": b"y" * 4096})
    data_dir = char_config.paths.data_dir
    transfer = _ProbingTransfer(data_dir, "disk1")
    spec = _spec(existing_action="replaced", transfer_fn=transfer)

    index = MediaIndex(char_db_path, event_bus=EventBus())
    dispatcher = Dispatcher(
        char_config, Settings(), index, event_bus=EventBus(), destruction=AppDestructionJournal(char_config.app_db_path)
    )
    held_at_index_write = _probe_the_index_write(monkeypatch, dispatcher, data_dir, ("disk1",))
    try:
        if disk_lock:
            result = _dispatch_item(dispatcher, source, CID.MOVIES, spec, disk_lock=True)
        else:
            # The batch's call, unchanged: no keyword, so no lock and no lock directory.
            result = _dispatch_item(dispatcher, source, CID.MOVIES, spec)
    finally:
        index.close()

    assert result.action == "replaced"
    assert transfer.held == [disk_lock]
    assert transfer.lock_dir_existed == [disk_lock]
    assert held_at_index_write == {"disk1": disk_lock}
    assert _disk_is_held(data_dir, "disk1") is False


@pytest.mark.parametrize("in_place", [True, False])
def test_a_stop_asked_while_it_waited_for_its_disk_files_nothing(
    char_config: Config,
    char_db_path: Path,
    char_disks: list[Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    _rsync_available: None,
    in_place: bool,
) -> None:
    """The stop is read once the disk is held: the library's copy is not superseded, a new medium is not moved."""
    name = "Dune (2021)"
    if in_place:
        _seed_existing_movie(char_config, char_db_path, char_disks, name)
    source = _make_media_dir(tmp_path / "staging_src", name, {"new.mkv": b"y" * 4096})
    data_dir = char_config.paths.data_dir
    transfer = _ProbingTransfer(data_dir, "disk1")
    moved: list[Path] = []

    def move_new(src: Path, _dest: Path, capability: object = None) -> bool:
        moved.append(src)
        return True

    def asked() -> bool:
        return any(_disk_is_held(data_dir, disk.id) for disk in char_config.disks)

    index = MediaIndex(char_db_path, event_bus=EventBus())
    dispatcher = Dispatcher(
        char_config, Settings(), index, event_bus=EventBus(), destruction=AppDestructionJournal(char_config.app_db_path)
    )
    monkeypatch.setattr(dispatcher, "_move_new", move_new)
    spec = _spec(existing_action="replaced", transfer_fn=transfer)
    try:
        with stoppable_before_the_copy(asked), pytest.raises(FilingStopped):
            _dispatch_item(dispatcher, source, CID.MOVIES, spec, disk_lock=True)
    finally:
        index.close()

    assert (transfer.held, moved) == ([], [])
    assert (source / "new.mkv").is_file()
    assert not asked()


def test_a_new_media_move_holds_the_picked_disk_lock(
    char_config: Config,
    char_db_path: Path,
    char_disks: list[Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    _rsync_available: None,
) -> None:
    """New media is moved and indexed under the lock of the disk the resolver picked, and of no other."""
    _patch_disk_usage(
        monkeypatch,
        {
            str(char_disks[0]): 100 * _GB,
            str(char_disks[1]): 500 * _GB,
            str(char_disks[2]): 200 * _GB,
            str(char_disks[3]): 50 * _GB,
        },
    )
    source = _make_media_dir(tmp_path / "staging_src", "Oppenheimer (2023)", {"movie.mkv": b"\x00" * 4096})
    data_dir = char_config.paths.data_dir
    spec = _spec(existing_action="replaced", transfer_fn=_FakeTransfer(success=True, destroyed=False))
    index = MediaIndex(char_db_path, event_bus=EventBus())
    dispatcher = Dispatcher(
        char_config, Settings(), index, event_bus=EventBus(), destruction=AppDestructionJournal(char_config.app_db_path)
    )
    held: dict[str, bool] = {}

    def _probing_move_new(src: Path, dst: Path, capability: object = None) -> bool:
        held["disk2"] = _disk_is_held(data_dir, "disk2")
        held["disk1"] = _disk_is_held(data_dir, "disk1")
        return True

    monkeypatch.setattr(dispatcher, "_move_new", _probing_move_new)
    held_at_index_write = _probe_the_index_write(monkeypatch, dispatcher, data_dir, ("disk2", "disk1"))
    try:
        result = _dispatch_item(dispatcher, source, CID.MOVIES, spec, disk_lock=True)
    finally:
        index.close()

    assert result.action == "moved"
    assert result.disk == "disk2"
    assert held == {"disk2": True, "disk1": False}
    assert held_at_index_write == {"disk2": True, "disk1": False}


def _patch_disk_filled_while_waiting(
    monkeypatch: pytest.MonkeyPatch, data_dir: Path, disk_path: Path, disk_id: str
) -> None:
    """Report *disk_id* ample until its dispatch lock is held, then full.

    Another tunnel filed onto the disk while this one waited for its lock: the free space
    read before the lock no longer holds once the lock is taken.

    Args:
        monkeypatch: The test's monkeypatch.
        data_dir: The pipeline data directory the lock lives under.
        disk_path: The disk's root.
        disk_id: The disk's id.
    """
    import shutil

    real_disk_usage = shutil.disk_usage

    def _fake(path: Any) -> Any:
        path_str = str(path)
        if path_str == str(disk_path) or path_str.startswith(str(disk_path) + "/"):
            free_bytes = 0 if _disk_is_held(data_dir, disk_id) else 500 * _GB

            class _Usage:
                total = 1000 * _GB
                free = free_bytes
                used = total - free

            return _Usage()
        return real_disk_usage(path)

    monkeypatch.setattr("personalscraper.dispatch.disk_scanner.shutil.disk_usage", _fake)


@pytest.mark.parametrize("disk_lock", [True, False])
def test_a_supersede_rereads_its_disk_free_space_under_the_lock(
    char_config: Config,
    char_db_path: Path,
    char_disks: list[Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    _rsync_available: None,
    disk_lock: bool,
) -> None:
    """A disk filled while the supersede waited for its lock skips the supersede; the batch reads once."""
    name = "Dune (2021)"
    _seed_existing_movie(char_config, char_db_path, char_disks, name)
    source = _make_media_dir(tmp_path / "staging_src", name, {"new.mkv": b"y" * 4096})
    data_dir = char_config.paths.data_dir
    _patch_disk_filled_while_waiting(monkeypatch, data_dir, char_disks[0], "disk1")
    transfer = _FakeTransfer(success=True, destroyed=False)
    spec = _spec(existing_action="replaced", transfer_fn=transfer)

    index = MediaIndex(char_db_path, event_bus=EventBus())
    dispatcher = Dispatcher(
        char_config, Settings(), index, event_bus=EventBus(), destruction=AppDestructionJournal(char_config.app_db_path)
    )
    try:
        result = _dispatch_item(dispatcher, source, CID.MOVIES, spec, disk_lock=disk_lock)
    finally:
        index.close()

    if disk_lock:
        assert result.action == "skipped"
        assert result.reason == "Disk disk1 full, cannot replace"
        assert transfer.calls == []
    else:
        assert result.action == "replaced"


@pytest.mark.parametrize("disk_lock", [True, False])
def test_a_new_media_move_rereads_the_picked_disk_free_space_under_the_lock(
    char_config: Config,
    char_db_path: Path,
    char_disks: list[Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    _rsync_available: None,
    disk_lock: bool,
) -> None:
    """New media whose picked disk filled while it waited for the lock is skipped; the batch reads once."""
    _patch_disk_usage(monkeypatch, {str(d): 1 * _GB for d in char_disks[1:]})
    _patch_disk_filled_while_waiting(monkeypatch, char_config.paths.data_dir, char_disks[0], "disk1")
    source = _make_media_dir(tmp_path / "staging_src", "Oppenheimer (2023)", {"movie.mkv": b"\x00" * 4096})
    spec = _spec(existing_action="replaced", transfer_fn=_FakeTransfer(success=True, destroyed=False))
    index = MediaIndex(char_db_path, event_bus=EventBus())
    dispatcher = Dispatcher(
        char_config, Settings(), index, event_bus=EventBus(), destruction=AppDestructionJournal(char_config.app_db_path)
    )
    moved: list[Path] = []

    def _recording_move_new(src: Path, dst: Path, capability: object = None) -> bool:
        moved.append(dst)
        return True

    monkeypatch.setattr(dispatcher, "_move_new", _recording_move_new)
    try:
        result = _dispatch_item(dispatcher, source, CID.MOVIES, spec, disk_lock=disk_lock)
    finally:
        index.close()

    assert result.disk == "disk1"
    if disk_lock:
        assert result.action == "skipped"
        assert result.reason == "Disk disk1 full, cannot move"
        assert moved == []
    else:
        assert result.action == "moved"


# ---------------------------------------------------------------------------
# dispatch_one — the dispatch step on one verified medium (a tunnel's dispatch rung)
# ---------------------------------------------------------------------------


def test_dispatch_one_files_the_medium_under_its_disk_lock_with_its_events(
    char_config: Config,
    char_db_path: Path,
    char_disks: list[Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    _rsync_available: None,
) -> None:
    """New media goes to the most-free disk under that disk's lock; its started and terminal events go out."""
    _patch_disk_usage(
        monkeypatch,
        {str(char_disks[0]): 100 * _GB, str(char_disks[1]): 500 * _GB, str(char_disks[2]): 200 * _GB},
    )
    source = _make_media_dir(tmp_path / "staging_src", "Oppenheimer (2023)", {"movie.mkv": b"\x00" * 4096})
    data_dir = char_config.paths.data_dir
    held: list[bool] = []

    def _probing_move_new(self: Dispatcher, src: Path, dst: Path, capability: object = None) -> bool:
        held.append(_disk_is_held(data_dir, "disk2"))
        return True

    monkeypatch.setattr(Dispatcher, "_move_new", _probing_move_new)
    bus = EventBus()
    progress: list[ItemProgressed] = []
    bus.subscribe(ItemProgressed, progress.append)
    verified = VerifyResult(media_path=source, media_type="movie", category=CID.MOVIES, status="valid")

    result = dispatch_one(
        verified,
        Settings(),
        char_config,
        event_bus=bus,
        disk_lock=True,
        destruction=AppDestructionJournal(char_config.app_db_path),
    )

    assert result.action == "moved"
    assert result.disk == "disk2"
    assert held == [True]
    assert [(e.item, e.status) for e in progress] == [(source.name, "started"), (source.name, "moved")]
    assert _disk_is_held(data_dir, "disk2") is False


class _Board:
    """A board that keeps every report.

    Attributes:
        written: The reports, oldest first.
        wrote: Set once the first one is kept.
    """

    def __init__(self) -> None:
        """Hold nothing."""
        self.written: list[FilingProgress] = []
        self.wrote = threading.Event()

    def write(self, progress: FilingProgress) -> None:
        """Keep a report."""
        self.written.append(progress)
        self.wrote.set()

    def clear(self) -> None:
        """Forget nothing: the test reads them all."""


def test_a_film_says_its_disk_before_its_copy_and_waits_its_turn_there(
    char_config: Config,
    char_db_path: Path,
    char_disks: list[Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    _rsync_available: None,
) -> None:
    """The disk held by another filing: the film reads waiting with its destination known, then copies and finishes."""
    _patch_disk_usage(
        monkeypatch,
        {str(char_disks[0]): 100 * _GB, str(char_disks[1]): 500 * _GB, str(char_disks[2]): 200 * _GB},
    )
    size = 2 * 1024**2
    source = _make_media_dir(tmp_path / "staging_src", "Oppenheimer (2023)", {"movie.mkv": bytes(size)})
    verified = VerifyResult(media_path=source, media_type="movie", category=CID.MOVIES, status="valid")
    board = _Board()
    results: list[DispatchResult] = []

    def _file() -> None:
        with reporting_filings(board):
            results.append(dispatch_one(verified, Settings(), char_config, event_bus=EventBus(), disk_lock=True))

    filing = threading.Thread(target=_file)
    with dispatch_disk_lock("disk2", char_config.paths.data_dir):
        filing.start()
        assert board.wrote.wait(20)
        ((waiting,)) = board.written
    filing.join(60)

    assert [one.action for one in results] == ["moved"]
    assert (waiting.state, waiting.disk, waiting.bytes_done, waiting.bytes_total) == (
        FilingState.WAITING,
        "disk2",
        0,
        size,
    )
    assert (char_disks[1] / waiting.folder).is_dir()
    assert [one.state for one in board.written[1:]] == [FilingState.COPYING, FilingState.FINISHING]


def test_two_films_that_reach_one_disk_together_say_which_one_waits(
    char_config: Config,
    char_db_path: Path,
    char_disks: list[Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    _rsync_available: None,
) -> None:
    """Both find the disk free, then both ask for it: the one that does not get it says it waits, then copies."""
    _patch_disk_usage(
        monkeypatch,
        {str(char_disks[0]): 100 * _GB, str(char_disks[1]): 500 * _GB, str(char_disks[2]): 200 * _GB},
    )
    together = threading.Barrier(2)
    real = _item.dispatch_disk_lock

    def _lock_together(*args: Any, **kwargs: Any) -> Any:
        together.wait(20)
        return real(*args, **kwargs)

    monkeypatch.setattr(_item, "dispatch_disk_lock", _lock_together)
    boards = {"Oppenheimer (2023)": _Board(), "Barbie (2023)": _Board()}
    actions: list[str] = []

    def _file(name: str) -> None:
        source = _make_media_dir(tmp_path / "staging_src", name, {"movie.mkv": bytes(1024**2)})
        verified = VerifyResult(media_path=source, media_type="movie", category=CID.MOVIES, status="valid")
        with reporting_filings(boards[name]):
            result = dispatch_one(verified, Settings(), char_config, event_bus=EventBus(), disk_lock=True)
        actions.append(result.action)

    filings = [threading.Thread(target=_file, args=(name,)) for name in boards]
    for filing in filings:
        filing.start()
    for filing in filings:
        filing.join(60)

    assert actions == ["moved", "moved"]
    said = sorted([one.state.value for one in board.written] for board in boards.values())
    assert said == [["copying", "finishing"], ["waiting", "copying", "finishing"]]


def test_dispatch_one_skips_a_medium_with_no_category(
    char_config: Config, char_db_path: Path, tmp_path: Path, _rsync_available: None
) -> None:
    """A verified medium the classifier gave no category is skipped, as the batch skips it."""
    source = _make_media_dir(tmp_path / "staging_src", "Oppenheimer (2023)", {"movie.mkv": b"\x00" * 4096})
    verified = VerifyResult(media_path=source, media_type="movie", category=None, status="valid")

    result = dispatch_one(verified, Settings(), char_config, event_bus=EventBus(), disk_lock=True)

    assert result.action == "skipped"
    assert result.reason == "No category assigned"
    assert source.is_dir()


@pytest.mark.parametrize("after_step", ["_drain_dispatch_outbox", "_enrich_after_dispatch"])
def test_dispatch_one_keeps_its_filing_when_a_step_after_it_raises(
    after_step: str,
    char_config: Config,
    char_db_path: Path,
    char_disks: list[Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    _rsync_available: None,
) -> None:
    """The medium is filed: the outbox drain or the enrich raising after it is logged, the filing returned."""
    _patch_disk_usage(
        monkeypatch,
        {str(char_disks[0]): 100 * _GB, str(char_disks[1]): 500 * _GB, str(char_disks[2]): 200 * _GB},
    )
    source = _make_media_dir(tmp_path / "staging_src", "Oppenheimer (2023)", {"movie.mkv": b"\x00" * 4096})
    monkeypatch.setattr(Dispatcher, "_move_new", lambda self, src, dst, capability=None: True)

    def _raises(*args: object, **kwargs: object) -> None:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(f"personalscraper.dispatch.run.{after_step}", _raises)
    verified = VerifyResult(media_path=source, media_type="movie", category=CID.MOVIES, status="valid")

    result = dispatch_one(verified, Settings(), char_config, event_bus=EventBus(), disk_lock=True)

    assert result.action == "moved"


# ---------------------------------------------------------------------------
# The room a skip for lack of space needed (K4b P9: a tunnel blocks ``library_full`` on it)
# ---------------------------------------------------------------------------


def test_new_media_with_no_disk_to_take_it_names_the_room_it_needed(
    char_config: Config,
    char_db_path: Path,
    char_disks: list[Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every disk full: the skip names the item's size and the room any disk of its category needs."""
    _patch_disk_usage(monkeypatch, {str(d): 0 for d in char_disks})
    source = _make_media_dir(tmp_path / "staging_src", "Oppenheimer (2023)", {"movie.mkv": b"\x00" * 4096})
    index = MediaIndex(char_db_path, event_bus=EventBus())
    dispatcher = Dispatcher(
        char_config, Settings(), index, event_bus=EventBus(), destruction=AppDestructionJournal(char_config.app_db_path)
    )
    try:
        result = _dispatch_item(
            dispatcher, source, CID.MOVIES, _spec(transfer_fn=_FakeTransfer(success=True, destroyed=False))
        )
    finally:
        index.close()

    assert result.action == "skipped"
    assert result.item_size_gb == pytest.approx(4096 / _GB)
    assert result.needed_gb == pytest.approx(4096 / _GB * 1.5)
    assert result.needed_disk is None


def test_a_supersede_onto_a_full_disk_names_that_disk_and_the_room_it_needed(
    char_config: Config,
    char_db_path: Path,
    char_disks: list[Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The copy in place sits on a full disk: the skip names that disk, the only one it may file on."""
    name = "Dune (2021)"
    _seed_existing_movie(char_config, char_db_path, char_disks, name)
    _patch_disk_usage(monkeypatch, {str(char_disks[0]): 0})
    source = _make_media_dir(tmp_path / "staging_src", name, {"new.mkv": b"y" * 4096})
    index = MediaIndex(char_db_path, event_bus=EventBus())
    dispatcher = Dispatcher(
        char_config, Settings(), index, event_bus=EventBus(), destruction=AppDestructionJournal(char_config.app_db_path)
    )
    try:
        result = _dispatch_item(
            dispatcher, source, CID.MOVIES, _spec(transfer_fn=_FakeTransfer(success=True, destroyed=False))
        )
    finally:
        index.close()

    assert result.action == "skipped"
    assert result.needed_gb == pytest.approx(4096 / _GB * 1.5)
    assert result.needed_disk == "disk1"


def test_a_filed_medium_names_no_room_needed(
    char_config: Config,
    char_db_path: Path,
    char_disks: list[Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A medium filed needed nothing it lacked: the batch's results are as they always were."""
    _patch_disk_usage(monkeypatch, {str(d): 500 * _GB for d in char_disks})
    source = _make_media_dir(tmp_path / "staging_src", "Oppenheimer (2023)", {"movie.mkv": b"\x00" * 4096})
    index = MediaIndex(char_db_path, event_bus=EventBus())
    dispatcher = Dispatcher(
        char_config, Settings(), index, event_bus=EventBus(), destruction=AppDestructionJournal(char_config.app_db_path)
    )
    monkeypatch.setattr(dispatcher, "_move_new", lambda src, dst, capability=None: True)
    try:
        result = _dispatch_item(
            dispatcher, source, CID.MOVIES, _spec(transfer_fn=_FakeTransfer(success=True, destroyed=False))
        )
    finally:
        index.close()

    assert result.action == "moved"
    assert result.needed_gb is None
    assert result.needed_disk is None


def _with_disk_floor(config: Config, floor_gb: float) -> Config:
    """The same config with a free-space floor on the library disks.

    Args:
        config: The config.
        floor_gb: ``thresholds.min_free_space_disk_gb``.

    Returns:
        The config with that floor.
    """
    thresholds = config.thresholds.model_copy(update={"min_free_space_disk_gb": floor_gb})
    return config.model_copy(update={"thresholds": thresholds})


def test_the_room_needed_is_the_disk_floor_when_it_is_above_the_items_margin(
    char_config: Config,
    char_db_path: Path,
    char_disks: list[Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A 50 GB floor over a tiny item: the room the skip names is the floor, as the disk picker reads it."""
    config = _with_disk_floor(char_config, 50.0)
    _patch_disk_usage(monkeypatch, {str(d): 0 for d in char_disks})
    source = _make_media_dir(tmp_path / "staging_src", "Oppenheimer (2023)", {"movie.mkv": b"\x00" * 4096})
    index = MediaIndex(char_db_path, event_bus=EventBus())
    dispatcher = Dispatcher(config, Settings(), index, event_bus=EventBus())
    try:
        result = _dispatch_item(
            dispatcher, source, CID.MOVIES, _spec(transfer_fn=_FakeTransfer(success=True, destroyed=False))
        )
    finally:
        index.close()

    assert result.action == "skipped"
    assert result.needed_gb == pytest.approx(50.0)
    assert result.needed_disk is None


def test_a_supersedes_room_needed_is_the_disk_floor_when_it_is_above_the_items_margin(
    char_config: Config,
    char_db_path: Path,
    char_disks: list[Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A 50 GB floor, the copy in place on a full disk: the skip names the floor and that disk."""
    config = _with_disk_floor(char_config, 50.0)
    name = "Dune (2021)"
    _seed_existing_movie(config, char_db_path, char_disks, name)
    _patch_disk_usage(monkeypatch, {str(char_disks[0]): 0})
    source = _make_media_dir(tmp_path / "staging_src", name, {"new.mkv": b"y" * 4096})
    index = MediaIndex(char_db_path, event_bus=EventBus())
    dispatcher = Dispatcher(config, Settings(), index, event_bus=EventBus())
    try:
        result = _dispatch_item(
            dispatcher, source, CID.MOVIES, _spec(transfer_fn=_FakeTransfer(success=True, destroyed=False))
        )
    finally:
        index.close()

    assert result.action == "skipped"
    assert result.needed_gb == pytest.approx(50.0)
    assert result.needed_disk == "disk1"


def _room_gone_under_the_lock(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Make the disk's room read again under its lock come back empty (another filing took it).

    Args:
        monkeypatch: The test's monkeypatch.

    Returns:
        The disks the re-read was asked about.
    """
    reread: list[str] = []

    def _free_now(dispatcher: object, disk_id: str) -> float:
        reread.append(disk_id)
        return 0.0

    monkeypatch.setattr("personalscraper.dispatch._item._free_space_gb_now", _free_now)
    return reread


def test_new_media_whose_room_went_under_the_disk_lock_names_the_room_it_needed(
    char_config: Config,
    char_db_path: Path,
    char_disks: list[Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Room at the pick, none once the disk's lock is held: the skip names the pick's threshold, any disk."""
    config = _with_disk_floor(char_config, 50.0)
    _patch_disk_usage(monkeypatch, {str(d): 500 * _GB for d in char_disks})
    reread = _room_gone_under_the_lock(monkeypatch)
    source = _make_media_dir(tmp_path / "staging_src", "Oppenheimer (2023)", {"movie.mkv": b"\x00" * 4096})
    index = MediaIndex(char_db_path, event_bus=EventBus())
    dispatcher = Dispatcher(config, Settings(), index, event_bus=EventBus())
    held: list[str] = []
    try:
        result = _dispatch_item_holding(
            dispatcher,
            source,
            CID.MOVIES,
            _spec(transfer_fn=_FakeTransfer(success=True, destroyed=False)),
            lambda disk_id, _on_wait: held.append(disk_id),
        )
    finally:
        index.close()

    assert held == reread != []
    assert result.action == "skipped"
    assert result.item_size_gb == pytest.approx(4096 / _GB)
    assert result.needed_gb == pytest.approx(50.0)
    assert result.needed_disk is None


def test_a_supersede_whose_room_went_under_the_disk_lock_names_its_disk(
    char_config: Config,
    char_db_path: Path,
    char_disks: list[Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Room at the gate, none once the copy's disk is locked: the skip names that disk and its threshold."""
    config = _with_disk_floor(char_config, 50.0)
    name = "Dune (2021)"
    _seed_existing_movie(config, char_db_path, char_disks, name)
    _patch_disk_usage(monkeypatch, {str(d): 500 * _GB for d in char_disks})
    reread = _room_gone_under_the_lock(monkeypatch)
    source = _make_media_dir(tmp_path / "staging_src", name, {"new.mkv": b"y" * 4096})
    index = MediaIndex(char_db_path, event_bus=EventBus())
    dispatcher = Dispatcher(config, Settings(), index, event_bus=EventBus())
    held: list[str] = []
    try:
        result = _dispatch_item_holding(
            dispatcher,
            source,
            CID.MOVIES,
            _spec(transfer_fn=_FakeTransfer(success=True, destroyed=False)),
            lambda disk_id, _on_wait: held.append(disk_id),
        )
    finally:
        index.close()

    assert held == reread == ["disk1"]
    assert result.action == "skipped"
    assert result.needed_gb == pytest.approx(50.0)
    assert result.needed_disk == "disk1"


# ---------------------------------------------------------------------------
# The library folder lock: a tunnel's dispatch holds its destination folder, the batch's holds none
# ---------------------------------------------------------------------------


def _folder_is_held(data_dir: Path, folder: Path) -> bool:
    """Probe, without waiting, whether the library folder lock of *folder* is held.

    Args:
        data_dir: The pipeline data directory the lock lives under.
        folder: The library folder probed.

    Returns:
        ``True`` when another holder has the lock, ``False`` when it is free.
    """
    from personalscraper.core.sqlite import SqliteLockError

    try:
        with library_folder_lock(folder, data_dir, timeout=0):
            return False
    except SqliteLockError:
        return True


class _FolderProbingTransfer(_FakeTransfer):
    """A fake supersede that records whether its destination folder and its disk are locked while it runs."""

    def __init__(self, data_dir: Path) -> None:
        """Prepare a successful, non-destructive supersede.

        Args:
            data_dir: The pipeline data directory.
        """
        super().__init__(success=True, destroyed=False)
        self._data_dir = data_dir
        self.folder_held: list[bool] = []
        self.disk_held: list[bool] = []
        self.lock_dir_existed: list[bool] = []

    def __call__(self, source: Path, dest: Path, capability: object) -> TransferOutcome:
        """Note whether the folder locks' directory exists, probe the folder lock and the disk's, then return."""
        self.lock_dir_existed.append((self._data_dir / "locks" / "library").exists())
        self.folder_held.append(_folder_is_held(self._data_dir, dest))
        self.disk_held.append(_disk_is_held(self._data_dir, "disk1"))
        return super().__call__(source, dest, capability)


@pytest.mark.parametrize("disk_lock", [True, False])
def test_a_supersede_holds_its_folder_lock_only_when_handed_the_locks(
    char_config: Config,
    char_db_path: Path,
    char_disks: list[Path],
    tmp_path: Path,
    _rsync_available: None,
    disk_lock: bool,
) -> None:
    """A tunnel's supersede runs under its destination folder's lock, inside its disk's; the batch's takes none."""
    name = "Dune (2021)"
    existing = _seed_existing_movie(char_config, char_db_path, char_disks, name)
    source = _make_media_dir(tmp_path / "staging_src", name, {"new.mkv": b"y" * 4096})
    data_dir = char_config.paths.data_dir
    transfer = _FolderProbingTransfer(data_dir)
    spec = _spec(existing_action="replaced", transfer_fn=transfer)
    index = MediaIndex(char_db_path, event_bus=EventBus())
    dispatcher = Dispatcher(char_config, Settings(), index, event_bus=EventBus())
    try:
        result = _dispatch_item(dispatcher, source, CID.MOVIES, spec, disk_lock=disk_lock)
    finally:
        index.close()

    assert result.action == "replaced"
    assert transfer.folder_held == [disk_lock]
    assert transfer.disk_held == [disk_lock]
    assert transfer.lock_dir_existed == [disk_lock]
    assert _folder_is_held(data_dir, existing) is False


def test_a_new_media_move_holds_the_lock_of_the_folder_it_creates(
    char_config: Config,
    char_db_path: Path,
    char_disks: list[Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    _rsync_available: None,
) -> None:
    """New media is moved under the lock of its destination folder, and of no other folder."""
    _patch_disk_usage(monkeypatch, {str(disk): 500 * _GB for disk in char_disks})
    source = _make_media_dir(tmp_path / "staging_src", "Oppenheimer (2023)", {"movie.mkv": b"\x00" * 4096})
    data_dir = char_config.paths.data_dir
    spec = _spec(existing_action="replaced", transfer_fn=_FakeTransfer(success=True, destroyed=False))
    index = MediaIndex(char_db_path, event_bus=EventBus())
    dispatcher = Dispatcher(char_config, Settings(), index, event_bus=EventBus())
    held: dict[str, bool] = {}

    def _probing_move_new(src: Path, dst: Path, capability: object = None) -> bool:
        held["destination"] = _folder_is_held(data_dir, dst)
        held["sibling"] = _folder_is_held(data_dir, dst.with_name("Another (2020)"))
        return True

    monkeypatch.setattr(dispatcher, "_move_new", _probing_move_new)
    try:
        result = _dispatch_item(dispatcher, source, CID.MOVIES, spec, disk_lock=True)
    finally:
        index.close()

    assert result.action == "moved"
    assert held == {"destination": True, "sibling": False}


def test_a_tunnels_dispatch_onto_a_held_folder_waits_then_files(
    char_config: Config,
    char_db_path: Path,
    char_disks: list[Path],
    tmp_path: Path,
    _rsync_available: None,
    logged_events: LoggedEvents,
) -> None:
    """A deletion holds the folder: the dispatch waits, its disk lock held, transfers nothing, then files at its end."""
    name = "Dune (2021)"
    existing = _seed_existing_movie(char_config, char_db_path, char_disks, name)
    source = _make_media_dir(tmp_path / "staging_src", name, {"new.mkv": b"y" * 4096})
    data_dir = char_config.paths.data_dir
    transfer = _FakeTransfer(success=True, destroyed=False)
    spec = _spec(existing_action="replaced", transfer_fn=transfer)
    results: list[DispatchResult] = []

    def _tunnel() -> None:
        index = MediaIndex(char_db_path, event_bus=EventBus())
        try:
            dispatcher = Dispatcher(char_config, Settings(), index, event_bus=EventBus())
            results.append(_dispatch_item(dispatcher, source, CID.MOVIES, spec, disk_lock=True))
        finally:
            index.close()

    tunnel = threading.Thread(target=_tunnel, daemon=True)
    with logged_events() as events:
        with library_folder_lock(existing, data_dir, timeout=0):
            tunnel.start()
            tunnel.join(0.5)
            assert tunnel.is_alive()
            assert results == []
            assert transfer.calls == []
            # The folder is waited for inside the disk lock (disk lock > library folder lock).
            assert _disk_is_held(data_dir, "disk1")
        tunnel.join(10)

    assert not tunnel.is_alive()
    assert [r.action for r in results] == ["replaced"]
    assert len(transfer.calls) == 1
    names = [e["event"] for e in events]
    assert "dispatch.library_folder_lock_waiting" in names
    assert names.index("dispatch.library_folder_lock_waiting") < names.index("dispatch.library_folder_locked")


def test_a_tunnels_dispatch_is_not_held_by_another_folder(
    char_config: Config,
    char_db_path: Path,
    char_disks: list[Path],
    tmp_path: Path,
    _rsync_available: None,
) -> None:
    """A deletion holding another medium's folder does not delay the filing."""
    name = "Dune (2021)"
    _seed_existing_movie(char_config, char_db_path, char_disks, name)
    other = char_disks[0] / char_config.category(CID.MOVIES).folder_name / "Arrival (2016)"
    source = _make_media_dir(tmp_path / "staging_src", name, {"new.mkv": b"y" * 4096})
    data_dir = char_config.paths.data_dir
    spec = _spec(existing_action="replaced", transfer_fn=_FakeTransfer(success=True, destroyed=False))
    index = MediaIndex(char_db_path, event_bus=EventBus())
    dispatcher = Dispatcher(char_config, Settings(), index, event_bus=EventBus())
    try:
        with library_folder_lock(other, data_dir, timeout=0):
            result = _dispatch_item(dispatcher, source, CID.MOVIES, spec, disk_lock=True)
    finally:
        index.close()

    assert result.action == "replaced"


def test_a_folder_corrected_while_the_dispatch_waits_for_it_is_not_replaced(
    char_config: Config,
    char_db_path: Path,
    char_disks: list[Path],
    tmp_path: Path,
    _rsync_available: None,
) -> None:
    """The guard passed, then the folder's lock was waited for and its NFO corrected meanwhile: nothing is replaced.

    Killed by: asking the identity guard once, before the wait.
    """
    name = "Dune (2021)"
    existing = _seed_existing_movie(char_config, char_db_path, char_disks, name)
    source = _make_media_dir(tmp_path / "staging_src", name, {"new.mkv": b"y" * 4096})
    data_dir = char_config.paths.data_dir
    transfer = _FakeTransfer(success=True, destroyed=True)
    asked: list[bool] = []

    def guard(_staged: Path, _in_place: Path) -> str | None:
        """Pass while the folder is not held, refuse once it is: its NFO was corrected during the wait."""
        asked.append(_folder_is_held(data_dir, existing))
        return "another film" if asked[-1] else None

    spec = _spec(existing_action="replaced", transfer_fn=transfer, identity_guard=guard)
    index = MediaIndex(char_db_path, event_bus=EventBus())
    dispatcher = Dispatcher(char_config, Settings(), index, event_bus=EventBus())
    try:
        result = _dispatch_item(dispatcher, source, CID.MOVIES, spec, disk_lock=True)
    finally:
        index.close()

    assert asked == [False, True]
    assert (result.action, transfer.calls) == ("skipped", [])
    assert existing.is_dir()


@pytest.mark.parametrize("category_too", [False, True])
@pytest.mark.parametrize("kind", ["movie", "tvshow"])
def test_a_folder_deleted_while_the_dispatch_waits_for_it_is_filed_as_new(
    char_config: Config,
    char_db_path: Path,
    char_disks: list[Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    _rsync_available: None,
    kind: str,
    category_too: bool,
) -> None:
    """A deletion held the folder and took it, the category folder it emptied included: the staged medium is filed.

    Killed by: asking the identity guard about a folder that is gone, which it reads as one it cannot tell.
    """
    film = kind == "movie"
    category = CID.MOVIES if film else CID.TV_SHOWS
    name = "Dune (2021)"
    nfo = "Dune.nfo" if film else "tvshow.nfo"
    ids = b'<x><uniqueid type="tmdb">438631</uniqueid></x>'
    video = "new.mkv" if film else "Saison 01/S01E02 - New.mkv"
    existing = _make_media_dir(char_disks[0] / char_config.category(category).folder_name, name, {nfo: ids})
    _seed_index(
        char_db_path,
        IndexEntry(name=name, disk="disk1", category=category, path=str(existing), media_type=kind),
    )
    source = _make_media_dir(tmp_path / "staging_src", name, {nfo: ids, video: b"y" * 4096})

    def after_a_deletion(folder: Path, *args: Any, **named: Any) -> Any:
        """The folder's lock, given once the deletion that held it is over."""
        shutil.rmtree(existing.parent if category_too else existing)
        return library_folder_lock(folder, *args, **named)

    monkeypatch.setattr("personalscraper.dispatch._item.library_folder_lock", after_a_deletion)
    seen: list[ItemDispatched] = []
    bus = EventBus()
    bus.subscribe(ItemDispatched, seen.append)
    index = MediaIndex(char_db_path, event_bus=bus)
    dispatcher = Dispatcher(char_config, Settings(), index, event_bus=bus)
    file_it = dispatch_movie if film else dispatch_tvshow
    try:
        result = file_it(dispatcher, source, category, disk_lock=True)
    finally:
        index.close()

    assert (result.action, result.step_reason) == ("moved", None)
    assert (existing / video).is_file()
    assert not source.exists()
    assert [(one.action, one.adds_media) for one in seen] == [("moved", True)]
