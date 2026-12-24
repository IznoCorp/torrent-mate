"""P2.4 regression: the crash-recovery orphan sweep runs ONCE per pipeline run.

Before consolidation the sweep ran twice in a full run (boot's
``_recover_from_previous_run`` AND the dispatch/ingest steps' own cleanups). The
single-owner sweep must run at exactly one defined point per run — pipeline boot
— with the ingest and dispatch steps passing ``recover_orphans=False``.

Safe: ``tmp_path`` only, no network. ``crash_recovery.sweep_orphans`` is patched
with a call counter, so boot never touches the real filesystem.
"""

from __future__ import annotations

import dataclasses
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest

from personalscraper.api.metadata.registry import ProviderRegistry
from personalscraper.core.app_context import AppContext
from personalscraper.core.event_bus import EventBus
from personalscraper.models import StepReport
from personalscraper.pipeline import Pipeline
from personalscraper.pipeline_protocol import StepContext
from personalscraper.pipeline_steps import DispatchStep, IngestStep
from personalscraper.reports.reasons import StepReason, StepReasonCode
from tests.fixtures.config import CANONICAL_STAGING_DIRS

_NINE_STEP_NAMES = (
    "ingest",
    "sort",
    "clean",
    "scrape",
    "cleanup",
    "enforce",
    "verify",
    "trailers",
    "dispatch",
)


class _NoOpStep:
    """PipelineStep stub returning a clean :class:`StepReport`."""

    def __init__(self, name: str) -> None:
        self.name = name

    def __call__(self, ctx: StepContext) -> StepReport | tuple[StepReport, list[Path]]:
        if self.name == "verify":
            # No verified items → dispatch is skipped by its ``skip_when``.
            return StepReport(name=self.name, success_count=0), []
        return StepReport(name=self.name, success_count=0)


def _noop_app(tmp_path: Path) -> AppContext:
    """Build an AppContext over a MagicMock config with a real staging root."""
    config = MagicMock()
    config.disks = []
    config.staging_dirs = CANONICAL_STAGING_DIRS
    config.paths.staging_dir = tmp_path
    config.paths.data_dir = Path(tempfile.mkdtemp())
    return AppContext(
        config=config,
        settings=MagicMock(),
        event_bus=EventBus(),
        provider_registry=MagicMock(spec=ProviderRegistry),
    )


def _step_ctx() -> StepContext:
    """Build a minimal StepContext for driving a single step adapter."""
    return StepContext(
        app=MagicMock(),
        run_id=uuid4(),
        dry_run=False,
        interactive=False,
        verbose=False,
        upstream={},
        extras={},
    )


class TestSweepOncePerRun:
    """The single-owner sweep fires exactly once in a full pipeline run."""

    def test_full_run_sweeps_orphans_exactly_once(self, tmp_path: Path, monkeypatch) -> None:
        """A full ``Pipeline.run`` invokes ``sweep_orphans`` once — at boot."""
        calls: list[object] = []

        def _counting_sweep(roots, *, dry_run, **_kw):
            calls.append(roots)
            return 0

        # Boot imports sweep_orphans lazily from crash_recovery at call time.
        monkeypatch.setattr(
            "personalscraper.dispatch.crash_recovery.sweep_orphans",
            _counting_sweep,
        )

        pipeline = Pipeline(_noop_app(tmp_path))
        registry = {name: _NoOpStep(name) for name in _NINE_STEP_NAMES}

        with (
            patch("personalscraper.pipeline.ensure_staging_tree"),
            patch.object(Pipeline, "_check_temp_empty_gate"),
            patch("personalscraper.pipeline.apply_step_overrides", return_value=registry),
        ):
            pipeline.run(dry_run=False)

        # Exactly one sweep per run — no double-execution.
        assert len(calls) == 1


class TestMergeBackupLeftIsSaid:
    """v0 never-lose, wave 3 (row 645): a merge backup the boot sweep leaves is said in the run's report."""

    def test_a_backup_left_at_boot_is_a_dispatch_warning_of_the_run(self, tmp_path: Path, monkeypatch) -> None:
        """The boot sweep hands back the backup it kept; the run's dispatch report names it."""
        backup = tmp_path / "Disk" / "tv" / "Show (2024)" / ".merge_backup"

        def _sweep_finding_a_backup(roots, *, dry_run, left=None, **_kw):
            if left is not None:
                left.append(backup)
            return 0

        monkeypatch.setattr("personalscraper.dispatch.crash_recovery.sweep_orphans", _sweep_finding_a_backup)

        pipeline = Pipeline(_noop_app(tmp_path))
        registry = {name: _NoOpStep(name) for name in _NINE_STEP_NAMES}

        with (
            patch("personalscraper.pipeline.ensure_staging_tree"),
            patch.object(Pipeline, "_check_temp_empty_gate"),
            patch("personalscraper.pipeline.apply_step_overrides", return_value=registry),
        ):
            report = pipeline.run(dry_run=False)

        assert StepReason(StepReasonCode.DISPATCH_MERGE_BACKUP_LEFT, {"path": str(backup)}) in (
            report.steps["dispatch"].reasons
        )


class TestStepsDeferToBoot:
    """The ingest and dispatch steps pass ``recover_orphans=False`` in a run."""

    def test_dispatch_step_defers_orphan_recovery(self) -> None:
        """DispatchStep calls run_dispatch with recover_orphans=False."""
        captured: dict[str, object] = {}

        def _spy_run_dispatch(*_a, **kw):
            captured.update(kw)
            return StepReport(name="dispatch"), []

        with (
            patch("personalscraper.dispatch.run.run_dispatch", _spy_run_dispatch),
            patch("personalscraper.pipeline_steps.resolve_dispatch_authority", return_value={}),
            patch("personalscraper.dispatch.post_maintenance.maybe_run_post_dispatch_maintenance"),
        ):
            DispatchStep()(_step_ctx())

        assert captured.get("recover_orphans") is False

    def test_ingest_step_defers_orphan_recovery(self) -> None:
        """IngestStep calls run_ingest with recover_orphans=False."""
        captured: dict[str, object] = {}

        def _spy_run_ingest(*_a, **kw):
            captured.update(kw)
            return StepReport(name="ingest")

        with patch("personalscraper.ingest.ingest.run_ingest", _spy_run_ingest):
            IngestStep()(_step_ctx())

        assert captured.get("recover_orphans") is False


class TestRecoverFlagGatesSweep:
    """``recover_orphans=False`` short-circuits before any sweep is issued."""

    def test_dispatch_adapter_no_sweep_when_flag_false(self, tmp_path: Path, monkeypatch) -> None:
        """_sweep_dispatch_orphans(recover_orphans=False) never calls sweep_orphans."""
        from personalscraper.dispatch import run as run_mod

        calls: list[object] = []
        monkeypatch.setattr(run_mod, "sweep_orphans", lambda *a, **k: calls.append(a) or 0)

        result = run_mod._sweep_dispatch_orphans(MagicMock(disks=[]), tmp_path, dry_run=False, recover_orphans=False)

        assert result == 0
        assert calls == []

    def test_ingest_adapter_no_sweep_when_flag_false(self, tmp_path: Path) -> None:
        """_sweep_ingest_orphans(recover_orphans=False) is a pure no-op."""
        from personalscraper.ingest.ingest import _sweep_ingest_orphans

        orphan = tmp_path / ".ingest_tmp_X"
        orphan.mkdir()

        result = _sweep_ingest_orphans(tmp_path, dry_run=False, recover_orphans=False)

        assert result == 0
        assert orphan.exists()


class TestSweepJournalWiring:
    """Each sweep entry point hands the sweep the destructive journal, so its removals are journaled (row 645)."""

    def test_boot_recovery_gives_the_sweep_the_app_journal(self, tmp_path: Path, monkeypatch) -> None:
        """``_recover_from_previous_run`` passes ``AppContext.destruction`` to the sweep."""
        captured: dict[str, object] = {}

        def _spy_sweep(roots, *, dry_run, **kw):
            captured.update(kw)
            return 0

        monkeypatch.setattr("personalscraper.dispatch.crash_recovery.sweep_orphans", _spy_sweep)
        journal = MagicMock()
        app = dataclasses.replace(_noop_app(tmp_path), destruction=journal)

        with (
            patch("personalscraper.pipeline.find_ingest_dir"),
            patch("personalscraper.pipeline.staging_path", return_value=tmp_path),
        ):
            Pipeline(app)._recover_from_previous_run(lockout_path=tmp_path / "lockout")

        assert captured["destruction"] is journal

    def test_standalone_dispatch_sweep_forwards_its_journal(self, tmp_path: Path, monkeypatch) -> None:
        """``_sweep_dispatch_orphans`` passes the journal it is given to the sweep."""
        from personalscraper.dispatch import run as run_mod

        captured: dict[str, object] = {}
        monkeypatch.setattr(run_mod, "sweep_orphans", lambda *a, **k: captured.update(k) or 0)
        journal = MagicMock()

        run_mod._sweep_dispatch_orphans(
            MagicMock(disks=[]), tmp_path, dry_run=False, recover_orphans=True, destruction=journal
        )

        assert captured["destruction"] is journal

    def test_run_dispatch_forwards_its_journal_to_the_sweep(self, tmp_path: Path, monkeypatch) -> None:
        """``run_dispatch`` passes its ``destruction`` to its orphan sweep."""
        from personalscraper.dispatch import run as run_mod

        captured: dict[str, object] = {}

        class _Stop(Exception):
            """Ends the dispatch once the sweep was called."""

        def _spy(*_a, **kw):
            captured.update(kw)
            raise _Stop

        monkeypatch.setattr(run_mod, "_sweep_dispatch_orphans", _spy)
        journal = MagicMock()
        config = MagicMock()
        config.indexer.db_path = tmp_path / "library.db"

        with pytest.raises(_Stop):
            run_mod.run_dispatch(MagicMock(), config, event_bus=EventBus(), destruction=journal)

        assert captured["destruction"] is journal
