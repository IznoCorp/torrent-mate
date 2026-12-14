"""Tests for personalscraper.pipeline — sequential exhaustive orchestrator."""

import os
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.api.metadata.registry import ProviderRegistry
from personalscraper.core.app_context import AppContext
from personalscraper.core.event_bus import EventBus
from personalscraper.models import PipelineReport, StepReport
from personalscraper.pipeline import Pipeline
from personalscraper.reports.reasons import StepReason, StepReasonCode


@pytest.fixture
def pipeline_app(pipeline_config, pipeline_settings):
    """Build an :class:`AppContext` from the existing config/settings mocks."""
    return AppContext(
        config=pipeline_config,
        settings=pipeline_settings,
        event_bus=EventBus(),
        provider_registry=MagicMock(spec=ProviderRegistry),
    )


@pytest.fixture
def pipeline_settings(tmp_path):
    """Provide a mock Settings for pipeline tests.

    V15 P6.5: ingest_dir is a method (not a property), staging_dir is
    supplied via Config.paths in production. The mock supports both
    patterns used in pipeline code.
    """
    s = MagicMock()
    s.staging_dir = tmp_path
    ingest_dir_path = tmp_path / "097-TEMP"
    ingest_dir_path.mkdir()
    s.ingest_dir.side_effect = lambda staging_dir: staging_dir / "097-TEMP"
    s.movies_dir_name = "001-MOVIES"
    s.tvshows_dir_name = "002-TVSHOWS"
    return s


@pytest.fixture
def pipeline_config(tmp_path):
    """Provide a mock Config for pipeline tests.

    Sets ``config.trailers.enabled = False`` so that the trailers step is
    never executed against a MagicMock string path.  Without this guard,
    ``state.py`` calls ``state_file.with_suffix(".lock")`` on the MagicMock
    repr string, which creates a literal ``<MagicMock …> .lock`` file in cwd.
    """
    config = MagicMock()
    config.paths.staging_dir = tmp_path
    config.paths.data_dir = tmp_path / ".data"
    config.disks = []
    # Defence against MagicMock-string filesystem leaks (finding 10.5/C1).
    config.trailers.enabled = False
    return config


class TestRunStep:
    """Tests for Pipeline._run_step method."""

    def test_normal_step_report(self, pipeline_app):
        """Normal step function returning StepReport."""
        pipeline = Pipeline(pipeline_app)
        report = PipelineReport(started_at=MagicMock())
        sr = StepReport(name="test", success_count=3)

        result = pipeline._run_step("test", lambda: sr, report)

        assert result is None
        assert report.steps["test"].success_count == 3

    def test_tuple_return_extracts_extra(self, pipeline_app):
        """Step returning (StepReport, extra_data) extracts both."""
        pipeline = Pipeline(pipeline_app)
        report = PipelineReport(started_at=MagicMock())
        sr = StepReport(name="verify", success_count=5)
        extra_data = [{"path": "/some/path"}]

        result = pipeline._run_step("verify", lambda: (sr, extra_data), report)

        assert result == extra_data
        assert report.steps["verify"].success_count == 5

    def test_exception_creates_error_report(self, pipeline_app):
        """Fatal exception creates StepReport with error details."""
        pipeline = Pipeline(pipeline_app)
        report = PipelineReport(started_at=MagicMock())

        def failing_step():
            raise RuntimeError("disk full")

        result = pipeline._run_step("ingest", failing_step, report)

        assert result is None
        assert report.steps["ingest"].error_count == 1
        assert report.steps["ingest"].reasons == [StepReason(StepReasonCode.CRASHED, {"errorClass": "RuntimeError"})]
        assert report.steps["ingest"].details == []


class TestPipelineRun:
    """Tests for Pipeline.run orchestration."""

    @patch("personalscraper.sorter.run.run_sort")
    @patch("personalscraper.ingest.ingest.run_ingest")
    def test_runs_all_phases_in_order(
        self,
        mock_ingest,
        mock_sort,
        pipeline_app,
    ):
        """Pipeline executes ingest→sort→gate→process→enforce→verify→dispatch."""
        mock_ingest.return_value = StepReport(name="ingest", success_count=2)
        mock_sort.return_value = StepReport(name="sort", success_count=2)

        with (
            patch("personalscraper.sorter.run.assert_temp_empty", return_value=[]),
            patch("personalscraper.scraper.run.run_scrape", return_value=StepReport(name="scrape")),
            patch("personalscraper.enforce.run.run_enforce", return_value=StepReport(name="enforce")),
            patch("personalscraper.verify.run.run_verify") as mock_verify,
            patch(
                "personalscraper.trailers.step.run_trailers",
                return_value=StepReport(name="trailers", status="skipped"),
            ),
            patch("personalscraper.dispatch.run.run_dispatch") as mock_dispatch,
        ):
            mock_verify.return_value = (
                StepReport(name="verify", success_count=2),
                [MagicMock()],  # dispatchable items
            )
            mock_dispatch.return_value = StepReport(name="dispatch", success_count=2)

            pipeline = Pipeline(pipeline_app)
            report = pipeline.run()

        assert len(report.steps) == 9
        assert list(report.steps.keys()) == [
            "ingest",
            "sort",
            "clean",
            "scrape",
            "cleanup",
            "enforce",
            "verify",
            "trailers",
            "dispatch",
        ]

    @patch("personalscraper.sorter.run.run_sort")
    @patch("personalscraper.ingest.ingest.run_ingest")
    def test_dispatch_skipped_when_no_verified(
        self,
        mock_ingest,
        mock_sort,
        pipeline_app,
    ):
        """Dispatch is skipped when verify returns no dispatchable items."""
        mock_ingest.return_value = StepReport(name="ingest")
        mock_sort.return_value = StepReport(name="sort")

        with (
            patch("personalscraper.sorter.run.assert_temp_empty", return_value=[]),
            patch("personalscraper.scraper.run.run_scrape", return_value=StepReport(name="scrape")),
            patch("personalscraper.verify.run.run_verify") as mock_verify,
            # Defence-in-depth stub — prevents the real orchestrator from
            # running against MagicMock strings even if trailers.enabled
            # somehow becomes truthy again (finding 10.5/C1).
            patch(
                "personalscraper.trailers.step.run_trailers",
                return_value=StepReport(name="trailers", status="skipped"),
            ),
        ):
            mock_verify.return_value = (
                StepReport(name="verify", error_count=3),
                [],  # no dispatchable items
            )

            pipeline = Pipeline(pipeline_app)
            report = pipeline.run()

        assert report.steps["dispatch"].skip_count == 1
        assert report.steps["dispatch"].reasons == [StepReason(StepReasonCode.SKIPPED)]
        assert report.steps["dispatch"].details == []

    @patch("personalscraper.sorter.run.run_sort")
    @patch("personalscraper.ingest.ingest.run_ingest")
    def test_dispatch_skipped_when_verify_crashes(
        self,
        mock_ingest,
        mock_sort,
        pipeline_app,
    ):
        """Dispatch is skipped when verify step crashes (returns None)."""
        mock_ingest.return_value = StepReport(name="ingest")
        mock_sort.return_value = StepReport(name="sort")

        with (
            patch("personalscraper.sorter.run.assert_temp_empty", return_value=[]),
            patch("personalscraper.scraper.run.run_scrape", return_value=StepReport(name="scrape")),
            patch("personalscraper.verify.run.run_verify", side_effect=RuntimeError("boom")),
            # Defence-in-depth stub (finding 10.5/C1).
            patch(
                "personalscraper.trailers.step.run_trailers",
                return_value=StepReport(name="trailers", status="skipped"),
            ),
        ):
            pipeline = Pipeline(pipeline_app)
            report = pipeline.run()

        # verify has error, dispatch is skipped
        assert report.steps["verify"].error_count == 1
        assert report.steps["dispatch"].skip_count == 1

    @patch("personalscraper.sorter.run.run_sort")
    @patch("personalscraper.ingest.ingest.run_ingest")
    def test_gate_warning_does_not_block(
        self,
        mock_ingest,
        mock_sort,
        pipeline_app,
    ):
        """Gate 097-TEMP not empty logs warning but pipeline continues."""
        mock_ingest.return_value = StepReport(name="ingest")
        mock_sort.return_value = StepReport(name="sort")

        with (
            patch("personalscraper.sorter.run.assert_temp_empty", return_value=["leftover.mkv"]),
            patch("personalscraper.scraper.run.run_scrape", return_value=StepReport(name="scrape")),
            patch("personalscraper.verify.run.run_verify") as mock_verify,
            # Defence-in-depth stub (finding 10.5/C1).
            patch(
                "personalscraper.trailers.step.run_trailers",
                return_value=StepReport(name="trailers", status="skipped"),
            ),
        ):
            mock_verify.return_value = (StepReport(name="verify"), [])

            pipeline = Pipeline(pipeline_app)
            report = pipeline.run()

        # Pipeline continued despite gate warning
        assert "verify" in report.steps
        assert "dispatch" in report.steps


class TestCrashRecovery:
    """Tests for _recover_from_previous_run cleanup."""

    def _make_config(self, staging_dir: Path) -> MagicMock:
        """Build a minimal Config mock for crash recovery tests.

        Includes a staging_dirs entry with role='ingest' (097-TEMP) so that
        find_ingest_dir() resolves correctly in _recover_from_previous_run.

        Args:
            staging_dir: Root staging directory for the test.

        Returns:
            A MagicMock Config with paths and staging_dirs configured.
        """
        config = MagicMock()
        config.paths.staging_dir = staging_dir
        config.paths.data_dir = staging_dir / ".data"
        config.disks = []
        # Provide a real ingest staging entry so find_ingest_dir() resolves.
        ingest_entry = MagicMock()
        ingest_entry.id = 97
        ingest_entry.name = "temp"
        ingest_entry.role = "ingest"
        config.staging_dirs = [ingest_entry]
        return config

    def test_expired_lockout_cleaned(self, tmp_path: Path) -> None:
        """Expired qBit lockout file (>1h) should be removed at startup."""
        lockout = tmp_path / ".cache" / "personalscraper" / "qbit_auth_lockout"
        lockout.parent.mkdir(parents=True)
        lockout.write_text("login_failed")
        # Set mtime to 2 hours ago
        old_time = time.time() - 7200
        os.utime(lockout, (old_time, old_time))

        (tmp_path / "097-TEMP").mkdir()
        settings = MagicMock()

        pipeline = Pipeline(
            AppContext(
                config=self._make_config(tmp_path),
                settings=settings,
                event_bus=EventBus(),
                provider_registry=MagicMock(spec=ProviderRegistry),
            )
        )
        pipeline._recover_from_previous_run(lockout_path=lockout)

        assert not lockout.exists()

    def test_non_expired_lockout_kept(self, tmp_path: Path) -> None:
        """Recent lockout file (<1h) should NOT be removed."""
        lockout = tmp_path / ".cache" / "personalscraper" / "qbit_auth_lockout"
        lockout.parent.mkdir(parents=True)
        lockout.write_text("login_failed")

        (tmp_path / "097-TEMP").mkdir()
        settings = MagicMock()

        pipeline = Pipeline(
            AppContext(
                config=self._make_config(tmp_path),
                settings=settings,
                event_bus=EventBus(),
                provider_registry=MagicMock(spec=ProviderRegistry),
            )
        )
        pipeline._recover_from_previous_run(lockout_path=lockout)

        assert lockout.exists()

    def test_default_lockout_path_follows_the_environment(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Without ``lockout_path``, staging sweeps its own stale lockout and leaves the prod file."""
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.setenv("PERSONALSCRAPER_ENV", "staging")
        cache = tmp_path / ".cache" / "personalscraper"
        cache.mkdir(parents=True)
        staging_lockout = cache / "qbit_auth_lockout-staging"
        prod_lockout = cache / "qbit_auth_lockout"
        old_time = time.time() - 7200
        for lockout in (staging_lockout, prod_lockout):
            lockout.write_text("login_failed")
            os.utime(lockout, (old_time, old_time))

        (tmp_path / "097-TEMP").mkdir()
        pipeline = Pipeline(
            AppContext(
                config=self._make_config(tmp_path),
                settings=MagicMock(),
                event_bus=EventBus(),
                provider_registry=MagicMock(spec=ProviderRegistry),
            )
        )
        pipeline._recover_from_previous_run()

        assert not staging_lockout.exists()
        assert prod_lockout.exists()

    def test_orphan_tmp_dispatch_cleaned(self, tmp_path: Path) -> None:
        """Orphan _tmp_dispatch_* dirs on storage disks should be removed."""
        # Simulate a storage disk with an orphan
        disk_path = tmp_path / "Disk1" / "medias"
        category = disk_path / "films"
        orphan = category / "_tmp_dispatch_Movie (2025)"
        orphan.mkdir(parents=True)
        (orphan / "file.mkv").write_bytes(b"\x00" * 100)

        disk_config = MagicMock()
        disk_config.path = disk_path

        (tmp_path / "097-TEMP").mkdir()
        settings = MagicMock()

        config = self._make_config(tmp_path)
        config.disks = [disk_config]  # inject disk with orphan directly
        pipeline = Pipeline(
            AppContext(
                config=config,
                settings=settings,
                event_bus=EventBus(),
                provider_registry=MagicMock(spec=ProviderRegistry),
            )
        )
        pipeline._recover_from_previous_run(lockout_path=tmp_path / "nonexistent_lockout")

        assert not orphan.exists()

    def test_stage_of_a_staged_medium_survives_boot_recovery(self, tmp_path: Path) -> None:
        """A ``.tmp_dispatch_*`` stage whose medium is still staged is kept; any other is swept.

        Regression (row 408, review 1): a supervisor restart leaves a half-copied stage and its
        tunnel requeued; the boot sweep of the next full run deleted the stage before the tunnel's
        dispatch could resume it. The medium still being in staging is what says a dispatch will
        come back for it (a queued or running tunnel, or the run's own dispatch step).
        """
        disk_path = tmp_path / "Disk1" / "medias"
        resumable = disk_path / ".tmp_dispatch_6_movies_Movie (2025)"
        gone = disk_path / ".tmp_dispatch_6_movies_Gone (2020)"
        for stage in (resumable, gone):
            stage.mkdir(parents=True)
            (stage / "file.mkv").write_bytes(b"\x00" * 100)
        staged = tmp_path / "movies" / "Movie (2025)"
        staged.mkdir(parents=True)
        (tmp_path / "097-TEMP").mkdir()

        disk_config = MagicMock()
        disk_config.path = disk_path
        config = self._make_config(tmp_path)
        config.disks = [disk_config]
        pipeline = Pipeline(
            AppContext(
                config=config,
                settings=MagicMock(),
                event_bus=EventBus(),
                provider_registry=MagicMock(spec=ProviderRegistry),
            )
        )
        cleaned = pipeline._recover_from_previous_run(lockout_path=tmp_path / "nonexistent_lockout")

        assert (resumable / "file.mkv").exists()
        assert not gone.exists()
        assert cleaned == 1

    def test_orphan_ingest_tmp_cleaned(self, tmp_path: Path) -> None:
        """Orphan .ingest_tmp_* dirs in staging should be removed."""
        ingest_dir = tmp_path / "097-TEMP"
        ingest_dir.mkdir()
        orphan = ingest_dir / ".ingest_tmp_Movie"
        orphan.mkdir()
        (orphan / "file.mkv").write_bytes(b"\x00" * 100)

        settings = MagicMock()

        pipeline = Pipeline(
            AppContext(
                config=self._make_config(tmp_path),
                settings=settings,
                event_bus=EventBus(),
                provider_registry=MagicMock(spec=ProviderRegistry),
            )
        )
        pipeline._recover_from_previous_run(lockout_path=tmp_path / "nonexistent_lockout")

        assert not orphan.exists()

    def test_oserror_during_orphan_rmtree_logged(self, tmp_path: Path) -> None:
        """OSError during orphan rmtree is caught and logged, not raised."""
        disk_path = tmp_path / "Disk1" / "medias"
        category = disk_path / "films"
        orphan = category / "_tmp_dispatch_Broken"
        orphan.mkdir(parents=True)

        disk_config = MagicMock()
        disk_config.path = disk_path

        (tmp_path / "097-TEMP").mkdir()

        config = self._make_config(tmp_path)
        config.disks = [disk_config]
        pipeline = Pipeline(
            AppContext(
                config=config,
                settings=MagicMock(),
                event_bus=EventBus(),
                provider_registry=MagicMock(spec=ProviderRegistry),
            )
        )

        with patch("shutil.rmtree", side_effect=OSError("device busy")):
            cleaned = pipeline._recover_from_previous_run(lockout_path=tmp_path / "nonexistent_lockout")

        # Orphan not cleaned (rmtree failed), but no exception raised.
        assert orphan.exists()
        assert cleaned >= 0

    def test_oserror_during_disk_scan_logged(self, tmp_path: Path) -> None:
        """OSError during disk path iterdir is caught and logged."""
        disk_path = tmp_path / "Disk1" / "medias"
        disk_path.mkdir(parents=True)

        disk_config = MagicMock()
        disk_config.path = disk_path

        (tmp_path / "097-TEMP").mkdir()

        config = self._make_config(tmp_path)
        config.disks = [disk_config]
        pipeline = Pipeline(
            AppContext(
                config=config,
                settings=MagicMock(),
                event_bus=EventBus(),
                provider_registry=MagicMock(spec=ProviderRegistry),
            )
        )

        with patch("pathlib.Path.iterdir", side_effect=OSError("io error")):
            cleaned = pipeline._recover_from_previous_run(lockout_path=tmp_path / "nonexistent_lockout")

        assert cleaned >= 0

    def test_ingest_dir_does_not_exist_is_noop(self, tmp_path: Path) -> None:
        """When ingest dir does not exist, crash recovery skips ingest cleanup."""
        (tmp_path / "097-TEMP").mkdir()
        # No orphan files, ingest dir absent → total cleaned = 0.
        settings = MagicMock()
        pipeline = Pipeline(
            AppContext(
                config=self._make_config(tmp_path),
                settings=settings,
                event_bus=EventBus(),
                provider_registry=MagicMock(spec=ProviderRegistry),
            )
        )
        cleaned = pipeline._recover_from_previous_run(lockout_path=tmp_path / "nonexistent_lockout")
        assert cleaned == 0

    def test_oserror_during_lockout_cleanup_logged(self, tmp_path: Path) -> None:
        """OSError during lockout file delete is caught and logged."""
        lockout = tmp_path / ".cache" / "personalscraper" / "qbit_auth_lockout"
        lockout.parent.mkdir(parents=True)
        lockout.write_text("login_failed")
        old_time = time.time() - 7200
        os.utime(lockout, (old_time, old_time))

        (tmp_path / "097-TEMP").mkdir()

        pipeline = Pipeline(
            AppContext(
                config=self._make_config(tmp_path),
                settings=MagicMock(),
                event_bus=EventBus(),
                provider_registry=MagicMock(spec=ProviderRegistry),
            )
        )

        with patch.object(Path, "unlink", side_effect=OSError("read-only")):
            cleaned = pipeline._recover_from_previous_run(lockout_path=lockout)

        assert cleaned >= 0
