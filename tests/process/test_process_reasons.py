"""Every text the clean and cleanup steps write comes with its code, one test per code."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.conf.models.config import Config
from personalscraper.conf.models.disks import DiskConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.models import StepReport
from personalscraper.process.cleanup import cleanup_empty_dirs
from personalscraper.process.extract import extract_release_archives, strip_sample_artifacts
from personalscraper.process.reclean import reclean_folder, reclean_folders
from personalscraper.process.run import clean_item, run_clean, run_cleanup, run_process
from personalscraper.reports.reasons import StepReason, StepReasonCode
from personalscraper.sorter.cleaner import NameCleaner
from tests._destruction_journal import RecordingJournal
from tests._provider_ids import same_identity
from tests.fixtures.config import CANONICAL_STAGING_DIRS

_RELEASE = "Movie.Alpha.2024.1080p.BluRay.x264-GROUP"
_CLEAN = "Movie Alpha (2024)"


@pytest.fixture
def config(tmp_path: Path) -> Config:
    """A config with its staging and one disk under ``tmp_path``.

    Args:
        tmp_path: The test's directory.

    Returns:
        The config.
    """
    return Config.model_validate(
        {
            "paths": {
                "torrent_complete_dir": str(tmp_path / "torrents"),
                "staging_dir": str(tmp_path / "staging"),
                "data_dir": str(tmp_path / ".data"),
            },
            "disks": [{"id": "disk_a", "path": str(tmp_path / "disk_a"), "categories": ["movies"]}],
            "staging_dirs": [s.model_dump() for s in CANONICAL_STAGING_DIRS],
        }
    )


@pytest.fixture
def movies(config: Config) -> Path:
    """The staging's movie category directory.

    Args:
        config: The test's config.

    Returns:
        The directory.
    """
    directory = config.paths.staging_dir / "001-MOVIES"
    directory.mkdir(parents=True)
    return directory


@pytest.fixture
def disk_category(tmp_path: Path) -> Path:
    """A category directory on the disk, holding the release under its old name.

    Args:
        tmp_path: The test's directory.

    Returns:
        The disk's category directory.
    """
    category = tmp_path / "disk_a" / "films"
    (category / _RELEASE).mkdir(parents=True)
    return category


def _fake_rar(*, video: bool = True, error: Exception | None = None) -> type:
    """A stand-in for ``rarfile.RarFile``, so no test needs a real archive.

    Args:
        video: Whether extracting leaves a video beside the archive.
        error: Raised by the extraction, when given.

    Returns:
        The class to patch in.
    """

    class _Rar:
        """One archive: no symlink member, no volume to remove."""

        def __init__(self, path: str) -> None:
            """Hold nothing: the path is not read."""

        def __enter__(self) -> _Rar:
            """Open."""
            return self

        def __exit__(self, *exc: object) -> None:
            """Close."""

        def infolist(self) -> list[object]:
            """No member."""
            return []

        def volumelist(self) -> list[str]:
            """No volume."""
            return []

        def extractall(self, path: str) -> None:
            """Write the video, or raise."""
            if error is not None:
                raise error
            if video:
                (Path(path) / "movie.mkv").write_bytes(b"\x00")

    return _Rar


def _archive(movies: Path) -> None:
    """Stage one release holding an archive.

    Args:
        movies: The movie category directory.
    """
    (movies / _CLEAN).mkdir()
    (movies / _CLEAN / "release.rar").write_bytes(b"\x00")


@pytest.mark.parametrize("kernel", ["run_clean", "clean_item"])
def test_a_sample_that_cannot_be_removed_is_counted_and_named(config: Config, movies: Path, kernel: str) -> None:
    """A ``Sample/`` folder and a loose clip that stay are errors of the step, each with its code."""
    folder = movies / _CLEAN
    (folder / "Sample").mkdir(parents=True)
    (folder / "movie-sample.mkv").write_bytes(b"\x00")

    refusal = PermissionError("secret")
    with patch("shutil.rmtree", side_effect=refusal), patch.object(Path, "unlink", side_effect=refusal):
        if kernel == "run_clean":
            report = run_clean(MagicMock(), config, event_bus=EventBus(), journal=RecordingJournal())
        else:
            report = clean_item(folder, config, event_bus=EventBus(), journal=RecordingJournal()).report

    assert report.error_count == 2
    assert report.warnings == []
    assert report.reasons == [
        StepReason(
            StepReasonCode.CLEAN_SAMPLE_STRIP_FAILED,
            {"path": f"001-MOVIES/{_CLEAN}/{name}", "errorClass": "PermissionError"},
        )
        for name in ("Sample", "movie-sample.mkv")
    ]


@pytest.mark.parametrize(
    ("fake", "dry_run", "reason"),
    [
        (_fake_rar(), False, StepReason(StepReasonCode.CLEAN_EXTRACTED, {"name": "release.rar"})),
        (_fake_rar(), True, StepReason(StepReasonCode.CLEAN_WOULD_EXTRACT, {"name": "release.rar"})),
        (
            _fake_rar(error=PermissionError("secret")),
            False,
            StepReason(StepReasonCode.CLEAN_EXTRACT_FAILED, {"name": "release.rar", "errorClass": "PermissionError"}),
        ),
        (_fake_rar(video=False), False, StepReason(StepReasonCode.CLEAN_EXTRACT_NO_VIDEO, {"name": "release.rar"})),
    ],
)
def test_an_extraction_gives_its_code(movies: Path, fake: type, dry_run: bool, reason: StepReason) -> None:
    """Each end of an archive's extraction, the exception named by its class."""
    _archive(movies)

    with patch("rarfile.RarFile", fake):
        report = extract_release_archives(movies, dry_run=dry_run, journal=RecordingJournal())

    assert report.reasons == [reason]


@pytest.mark.parametrize(
    ("dry_run", "code"),
    [(False, StepReasonCode.CLEAN_SAMPLE_STRIPPED), (True, StepReasonCode.CLEAN_WOULD_STRIP_SAMPLE)],
)
def test_a_sample_is_named_inside_the_staging(
    config: Config, movies: Path, dry_run: bool, code: StepReasonCode
) -> None:
    """A sample directory and a loose sample clip, each by its path under the staging root."""
    (movies / _CLEAN / "Sample").mkdir(parents=True)
    (movies / _CLEAN / "movie-sample.mkv").write_bytes(b"\x00")

    report = strip_sample_artifacts(
        movies, dry_run=dry_run, staging_dir=config.paths.staging_dir, journal=RecordingJournal()
    )

    assert report.reasons == [
        StepReason(code, {"path": f"001-MOVIES/{_CLEAN}/Sample"}),
        StepReason(code, {"path": f"001-MOVIES/{_CLEAN}/movie-sample.mkv"}),
    ]


@pytest.mark.parametrize(
    ("dry_run", "code", "propagated"),
    [
        (False, StepReasonCode.CLEAN_RENAMED, StepReasonCode.CLEAN_RENAME_PROPAGATED),
        (True, StepReasonCode.CLEAN_WOULD_RENAME, StepReasonCode.CLEAN_WOULD_PROPAGATE_RENAME),
    ],
)
def test_a_reclean_and_its_propagation_give_their_codes(
    config: Config,
    movies: Path,
    disk_category: Path,
    dry_run: bool,
    code: StepReasonCode,
    propagated: StepReasonCode,
) -> None:
    """The staging rename, then the disks that follow it, by their ids."""
    (movies / _RELEASE).mkdir()

    with patch("personalscraper.process.reclean.is_mounted", return_value=True):
        report = reclean_folders(movies, dry_run=dry_run, config=config, journal=RecordingJournal(), media_type="movie")

    assert report.reasons == [
        StepReason(code, {"name": _RELEASE, "newName": _CLEAN}),
        StepReason(propagated, {"disks": ["disk_a"]}),
    ]
    assert report.details == []


def test_a_disk_holding_the_new_name_is_a_refused_rename(config: Config, movies: Path, disk_category: Path) -> None:
    """The disk is left as it was: no propagation is claimed."""
    (movies / _RELEASE).mkdir()
    (disk_category / _CLEAN).mkdir()

    with patch("personalscraper.process.reclean.is_mounted", return_value=True):
        report = reclean_folders(movies, config=config, journal=RecordingJournal(), media_type="movie")

    assert report.reasons[1:] == [
        StepReason(StepReasonCode.CLEAN_RENAME_FAILED, {"name": _RELEASE, "errorClass": "FileExistsError"}),
    ]


def test_a_failed_disk_rename_gives_the_exception_s_class_only(
    tmp_path: Path, config: Config, movies: Path, disk_category: Path
) -> None:
    """One disk follows, the other fails: both are said, never the exception's message."""
    config.disks.append(DiskConfig(id="disk_b", path=tmp_path / "disk_b", categories=["movies"]))
    (tmp_path / "disk_b" / "films" / _RELEASE).mkdir(parents=True)
    (movies / _RELEASE).mkdir()
    rename = Path.rename

    def _rename(path: Path, target: Path) -> Path:
        """Fail on the second disk alone."""
        if "disk_b" in path.parts:
            raise PermissionError("secret")
        return rename(path, target)

    with (
        patch("personalscraper.process.reclean.is_mounted", return_value=True),
        patch("pathlib.Path.rename", _rename),
    ):
        report = reclean_folders(movies, config=config, journal=RecordingJournal(), media_type="movie")

    assert report.reasons[1:] == [
        StepReason(StepReasonCode.CLEAN_RENAME_PROPAGATED, {"disks": ["disk_a"]}),
        StepReason(StepReasonCode.CLEAN_RENAME_FAILED, {"name": _RELEASE, "errorClass": "PermissionError"}),
    ]


@pytest.mark.parametrize(
    ("failed", "reasons"),
    [
        (0, [StepReason(StepReasonCode.CLEAN_MERGED, {"name": _RELEASE, "newName": _CLEAN, "count": 3})]),
        (
            2,
            [
                StepReason(StepReasonCode.CLEAN_MERGED, {"name": _RELEASE, "newName": _CLEAN, "count": 3}),
                StepReason(StepReasonCode.CLEAN_MERGE_INCOMPLETE, {"name": _RELEASE, "count": 2}),
            ],
        ),
    ],
)
def test_a_merge_gives_its_counts(movies: Path, failed: int, reasons: list[StepReason]) -> None:
    """The moved items, and those the merge could not move."""
    (movies / _RELEASE).mkdir()
    (movies / _CLEAN).mkdir()
    same_identity("movie", movies / _RELEASE, movies / _CLEAN)  # row 660: a merge needs a proven identity

    with patch("personalscraper.scraper.scraper._merge_dirs", return_value=(3, failed)):
        report = reclean_folder(movies / _RELEASE, NameCleaner(), journal=RecordingJournal(), media_type="movie").report

    assert report.reasons == reasons


@pytest.mark.parametrize("error", [PermissionError("secret"), RuntimeError("secret")])
def test_a_failed_rename_gives_the_exception_s_class(movies: Path, error: Exception) -> None:
    """Both handlers, the filesystem's and the unexpected one."""
    (movies / _RELEASE).mkdir()

    with patch("pathlib.Path.rename", side_effect=error):
        report = reclean_folder(movies / _RELEASE, NameCleaner(), journal=RecordingJournal(), media_type="movie").report

    assert report.reasons == [
        StepReason(StepReasonCode.CLEAN_RENAME_FAILED, {"name": _RELEASE, "errorClass": type(error).__name__}),
    ]


def test_the_batch_clean_merges_every_report_s_reasons(config: Config, movies: Path) -> None:
    """Extraction, sample strip, reclean and dedup all reach the step's report."""
    _archive(movies)
    (movies / _CLEAN / "Sample").mkdir()
    (movies / "Movie.Beta.2023.1080p.BluRay.x264-GROUP").mkdir()

    with (
        patch("rarfile.RarFile", _fake_rar()),
        patch("personalscraper.process.dedup.dedup_folders", side_effect=[(1, 2), (0, 0)]),
    ):
        report = run_clean(MagicMock(), config, event_bus=EventBus(), journal=RecordingJournal())

    assert report.reasons == [
        StepReason(StepReasonCode.CLEAN_EXTRACTED, {"name": "release.rar"}),
        StepReason(StepReasonCode.CLEAN_SAMPLE_STRIPPED, {"path": f"001-MOVIES/{_CLEAN}/Sample"}),
        StepReason(
            StepReasonCode.CLEAN_RENAMED,
            {"name": "Movie.Beta.2023.1080p.BluRay.x264-GROUP", "newName": "Movie Beta (2023)"},
        ),
        StepReason(StepReasonCode.CLEAN_DEDUPLICATED, {"name": "001-MOVIES", "count": 1}),
        StepReason(StepReasonCode.CLEAN_DEDUP_FAILED, {"name": "001-MOVIES", "count": 2}),
    ]


def test_one_medium_s_clean_merges_every_report_s_reasons(config: Config, movies: Path) -> None:
    """A tunnel's clean carries the same codes as the batch's."""
    folder = movies / _RELEASE
    (folder / "Sample").mkdir(parents=True)
    (folder / "release.rar").write_bytes(b"\x00")

    with patch("rarfile.RarFile", _fake_rar()):
        report = clean_item(folder, config, event_bus=EventBus(), journal=RecordingJournal()).report

    assert [reason.code for reason in report.reasons] == [
        StepReasonCode.CLEAN_EXTRACTED,
        StepReasonCode.CLEAN_SAMPLE_STRIPPED,
        StepReasonCode.CLEAN_RENAMED,
    ]


@pytest.mark.parametrize(
    ("dry_run", "code"),
    [(False, StepReasonCode.CLEANUP_REMOVED), (True, StepReasonCode.CLEANUP_WOULD_REMOVE)],
)
def test_the_batch_cleanup_merges_its_reasons(
    config: Config, movies: Path, dry_run: bool, code: StepReasonCode
) -> None:
    """A removed directory is named by its path under the staging root."""
    (movies / "Empty").mkdir()

    report = run_cleanup(MagicMock(), config, dry_run=dry_run, event_bus=EventBus(), journal=RecordingJournal())

    assert report.reasons == [StepReason(code, {"path": "001-MOVIES/Empty"})]


def test_a_failed_removal_gives_the_exception_s_class(movies: Path) -> None:
    """The directory it could not remove, never the exception's message."""
    (movies / "Empty").mkdir()

    with patch("pathlib.Path.rmdir", side_effect=PermissionError("secret")):
        report = cleanup_empty_dirs(movies, journal=RecordingJournal())

    assert report.reasons == [
        StepReason(StepReasonCode.CLEANUP_REMOVE_FAILED, {"path": "001-MOVIES/Empty", "errorClass": "PermissionError"}),
    ]


@pytest.mark.parametrize(
    ("target", "index"),
    [
        ("personalscraper.process.run.run_clean", 0),
        ("personalscraper.scraper.run.run_scrape", 1),
        ("personalscraper.process.run.run_cleanup", 2),
    ],
)
def test_a_crashed_sub_step_says_so(config: Config, target: str, index: int) -> None:
    """``run_process`` gives the crash its code, with the exception's class."""
    stubs = ["personalscraper.process.run.run_clean", "personalscraper.process.run.run_cleanup"]
    stubs.append("personalscraper.scraper.run.run_scrape")
    patches = [patch(name, return_value=StepReport(name="stub")) for name in stubs if name != target]
    patches.append(patch(target, side_effect=RuntimeError("secret")))

    for patcher in patches:
        patcher.start()
    try:
        reports = run_process(
            MagicMock(), config, event_bus=EventBus(), registry=MagicMock(), journal=RecordingJournal()
        )
    finally:
        patch.stopall()

    assert reports[index].reasons == [StepReason(StepReasonCode.CRASHED, {"errorClass": "RuntimeError"})]
