"""What a release carries beside its video is not filed with the film; what a person put there is.

Seen on dev: the release's ``cover.jpg`` filed beside the film was the poster Plex showed. The clean removed samples
alone, and the later steps remove only what the application wrote. Each test goes through the real ingest, the clean and
a real ``app.db``, under ``tmp_path``.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from personalscraper import brought_files
from personalscraper.brought_files import BroughtFiles
from personalscraper.conf.models.config import Config
from personalscraper.core.app_store import connect_for_write
from personalscraper.core.event_bus import EventBus
from personalscraper.ingest.ingest import IngestContext, _uncovered_by, ingest_one
from personalscraper.ingest.outcome import OutcomeKind
from personalscraper.ingest.tracker import IngestTracker
from personalscraper.models import StepReport
from personalscraper.process.run import clean_item, cleanup_item, run_clean
from personalscraper.reports.reasons import StepReasonCode
from personalscraper.written_files import WrittenFiles
from tests._destruction_journal import RecordingJournal
from tests.fixtures.config import CANONICAL_STAGING_DIRS

NAME = "Movie.Alpha.2024.1080p.BluRay.x264-GROUP"
SHEET = "<movie><title>Movie Alpha</title><uniqueid type='tmdb'>603</uniqueid></movie>"
#: What the release holds and the medium keeps.
KEPT = {
    f"{NAME}.mkv": b"feature",
    f"{NAME}.fr.srt": b"line",
    f"{NAME}.ac3": b"track",
    "Subs/2_French.srt": b"other line",
    "Subs/2_French.idx": b"index",
    "Featurettes/Making of.mkv": b"extra",
    "BDMV/index.bdmv": b"menu",
}
#: What it holds beside, at any depth and under any name.
JUNK = {
    f"{NAME}.nfo": b"General / Matroska",
    "readme.txt": b"hello",
    "Site.url": b"[InternetShortcut]",
    "cover.jpg": b"a release's cover",
    "movie alpha-poster.jpg": b"a release's poster",
    ".plexmatch": b"tmdbid: 1",
    "Screens/01.png": b"one",
    "Screens/deep/02.PNG": b"two",
    "Featurettes/folder.jpg": b"three",
    "unknown.xyz": b"four",
}


@pytest.fixture
def config(tmp_path: Path) -> Config:
    """A config whose roots and ``app.db`` are under ``tmp_path``.

    Args:
        tmp_path: The test's directory.

    Returns:
        The config.
    """
    made = Config.model_validate(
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
    made.app_db_path.parent.mkdir(parents=True, exist_ok=True)
    connect_for_write(made.app_db_path).close()
    return made


def _write(root: Path, files: dict[str, bytes]) -> None:
    """Write files below a folder.

    Args:
        root: The folder.
        files: Each file's path below it, and its content.
    """
    for name, content in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(content)


def _held(folder: Path) -> dict[str, bytes]:
    """Read a folder's files.

    Args:
        folder: The folder.

    Returns:
        Each file's path below it, and its content.
    """
    return {path.relative_to(folder).as_posix(): path.read_bytes() for path in folder.rglob("*") if path.is_file()}


def _staged(config: Config, files: dict[str, bytes]) -> tuple[Path, Path]:
    """Ingest a release that seeds, then sort it.

    Args:
        config: The test's config.
        files: What the release holds.

    Returns:
        The seeding folder, and the staged one.
    """
    source = config.paths.torrent_complete_dir / NAME
    _write(source, files)
    torrent = MagicMock(ratio=2.0, tags=[])
    torrent.name, torrent.hash = NAME, "a" * 40
    client = MagicMock()
    client.get_content_path.return_value = source
    client.is_seeding.return_value = True
    ingest_dir = config.paths.staging_dir / "097-TEMP"
    ingest_dir.mkdir(parents=True)
    outcome = ingest_one(
        torrent,
        IngestContext(
            config=config,
            client=client,
            tracker=IngestTracker(config.paths.data_dir / "ingested_torrents.json"),
            event_bus=EventBus(),
            scope=None,
            ingest_dir=ingest_dir,
            staging_dir=config.paths.staging_dir,
        ),
    )
    assert outcome.kind is OutcomeKind.TRANSFERRED
    folder = config.paths.staging_dir / "001-MOVIES" / NAME
    folder.parent.mkdir()
    (ingest_dir / NAME).rename(folder)
    return source, folder


def _clean(config: Config, folder: Path, journal: RecordingJournal, *, batch: bool = False) -> tuple[StepReport, Path]:
    """Clean the staged film, by a journey's kernel or by the batch step.

    Args:
        config: The test's config.
        folder: The staged folder.
        journal: The destructive journal.
        batch: Whether the batch step does it.

    Returns:
        The report, and the folder afterwards.
    """
    if not batch:
        cleaned = clean_item(folder, config, event_bus=EventBus(), journal=journal)
        return cleaned.report, cleaned.folder
    report = run_clean(MagicMock(), config, event_bus=EventBus(), journal=journal)
    return report, next(path for path in folder.parent.iterdir() if path.is_dir())


@pytest.mark.parametrize("batch", [False, True])
def test_what_is_filed_is_the_medium_and_nothing_else(config: Config, batch: bool) -> None:
    """The release's files go, each journaled; the medium's stay; the seeding files are not touched.

    Design: docs/reference/pipeline-internals.md#what-a-release-carries-beside-its-video
    Contract: What is filed is a list of what is kept; the rest of a release goes at the clean, each file
    journaled, from the staged copy alone.
    """
    source, folder = _staged(config, KEPT | JUNK)
    journal = RecordingJournal()

    report, cleaned = _clean(config, folder, journal, batch=batch)
    cleanup_item(cleaned, config=config, event_bus=EventBus(), journal=journal)

    assert _held(cleaned) == KEPT
    assert not (cleaned / "Screens").exists()
    assert _held(source) == KEPT | JUNK
    said = [reason.params for reason in report.reasons if reason.code is StepReasonCode.CLEAN_LEFT_OUT]
    assert said == [{"name": NAME, "count": len(JUNK)}]
    assert report.error_count == 0
    removed = {Path(str(row["path"])).relative_to(folder).as_posix() for row in journal.rows if row["actor"] == "clean"}
    assert removed == set(JUNK)


def test_a_persons_files_stay_and_are_said(config: Config) -> None:
    """A poster or a sheet put in the staged folder is no release's: kept, and said when it names no medium.

    Design: docs/reference/pipeline-internals.md#what-a-release-carries-beside-its-video
    Contract: A file no release is recorded to have brought is never removed, and is said.
    """
    _source, folder = _staged(config, KEPT | JUNK)
    own = {"poster.jpg": b"mine", "Movie Alpha.nfo": SHEET.encode(), "notes.txt": b"my notes"}
    _write(folder, own)

    report, cleaned = _clean(config, folder, RecordingJournal())

    assert _held(cleaned) == KEPT | own
    kept = [reason.params["path"] for reason in report.reasons if reason.code is StepReasonCode.CLEAN_UNKNOWN_KEPT]
    assert kept == [f"001-MOVIES/{NAME}/notes.txt", f"001-MOVIES/{NAME}/poster.jpg"]


def test_a_releases_sheet_naming_its_medium_stays(config: Config) -> None:
    """An identification is never destroyed, whoever wrote it."""
    _source, folder = _staged(config, KEPT | {"release.nfo": SHEET.encode()})

    _report, cleaned = _clean(config, folder, RecordingJournal())

    assert (cleaned / "release.nfo").exists()


def test_a_notable_unknown_file_stays_and_is_said(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """A big file of an unknown kind may be a video the application does not know: kept, and said."""
    monkeypatch.setattr(brought_files, "NOTABLE_BYTES", 100)
    _source, folder = _staged(config, KEPT | {"film.divx": b"v" * 100})

    report, cleaned = _clean(config, folder, RecordingJournal())

    assert (cleaned / "film.divx").exists()
    assert [r.params for r in report.reasons if r.code is StepReasonCode.CLEAN_UNKNOWN_KEPT] == [
        {"path": f"001-MOVIES/{NAME}/film.divx"}
    ]


def test_an_image_the_application_wrote_stays(config: Config) -> None:
    """A release may hold the very poster the scrape wrote: a second clean does not take ours away."""
    _source, folder = _staged(config, KEPT | {"cover.jpg": b"the poster"})
    report, cleaned = _clean(config, folder, RecordingJournal())
    ours = cleaned / "Movie Alpha-poster.jpg"
    _write(cleaned, {"Movie Alpha.nfo": SHEET.encode(), ours.name: b"the poster"})
    WrittenFiles(config.app_db_path).note(ours)

    report, cleaned = _clean(config, cleaned, RecordingJournal())

    assert ours.exists()
    assert not any(reason.code is StepReasonCode.CLEAN_UNKNOWN_KEPT for reason in report.reasons)


def test_nothing_goes_when_the_journal_does_not_answer(config: Config) -> None:
    """A removal that cannot be traced is not done, and the clean fails for it."""
    _source, folder = _staged(config, KEPT | {"cover.jpg": b"cover"})

    report, cleaned = _clean(config, folder, RecordingJournal(reachable=False))

    assert (cleaned / "cover.jpg").exists()
    assert report.error_count == 1
    assert any(reason.code is StepReasonCode.CLEAN_LEAVE_OUT_FAILED for reason in report.reasons)


def test_a_dry_run_removes_nothing(config: Config) -> None:
    """The preview says what would go."""
    _source, folder = _staged(config, KEPT | JUNK)

    report = clean_item(folder, config, dry_run=True, event_bus=EventBus(), journal=RecordingJournal()).report

    assert _held(folder) == KEPT | JUNK
    assert any(reason.code is StepReasonCode.CLEAN_WOULD_LEAVE_OUT for reason in report.reasons)


def test_what_an_archive_holds_beside_its_video_goes_too(config: Config) -> None:
    """The files of a release's archive are the release's."""

    class _Rar:
        """One archive holding the video and a cover."""

        def __init__(self, path: str) -> None:
            """Hold the archive's path."""
            self.path = path

        def __enter__(self) -> _Rar:
            """Open."""
            return self

        def __exit__(self, *exc: object) -> None:
            """Close."""

        def infolist(self) -> list[object]:
            """No link."""
            return []

        def volumelist(self) -> list[str]:
            """The archive alone."""
            return [self.path]

        def extractall(self, path: str) -> None:
            """Write what it holds."""
            _write(Path(path), {"film.mkv": b"video", "Screens/01.jpg": b"screen", "cover.jpg": b"cover"})

    _source, folder = _staged(config, {"film.rar": b"archive"})
    with patch("rarfile.RarFile", _Rar):
        _report, cleaned = _clean(config, folder, RecordingJournal())

    assert _held(cleaned) == {"film.mkv": b"video"}


def test_a_left_source_is_covered_without_what_was_left_out(config: Config) -> None:
    """A source a move left behind goes once the medium is filed: the files left out on purpose hold nothing back."""
    source, folder = _staged(config, KEPT | JUNK)
    _report, filed = _clean(config, folder, RecordingJournal())
    brought = BroughtFiles(config.app_db_path)

    assert _uncovered_by(source, filed, brought) is None
    _write(source, {"notes.txt": b"never brought"})
    assert _uncovered_by(source, filed, brought) == "notes.txt"


def test_a_source_of_left_out_files_alone_is_not_covered(config: Config, tmp_path: Path) -> None:
    """With no file of the medium to compare, nothing proves the source is filed."""
    _staged(config, KEPT | {"cover.jpg": b"cover"})
    source = tmp_path / "left"
    _write(source, {"cover.jpg": b"cover"})

    assert _uncovered_by(source, tmp_path, BroughtFiles(config.app_db_path)) == "."


def test_a_download_without_a_video_records_nothing(config: Config, tmp_path: Path) -> None:
    """A book or an application is not read whole: nothing of it is ever left out."""
    _write(tmp_path / "book", {"book.epub": b"book", "cover.jpg": b"cover"})

    BroughtFiles(config.app_db_path).note(tmp_path / "book")

    assert not BroughtFiles(config.app_db_path).left_out(tmp_path / "book" / "cover.jpg")
