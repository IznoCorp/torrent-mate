"""What a release carries beside its video is not filed with the film; what a person put there is.

Seen on dev: the release's ``cover.jpg`` filed beside the film was the poster Plex showed. The clean removed samples
alone, and the later steps remove only what the application wrote. Each test goes through the real ingest, the clean and
a real ``app.db``, under ``tmp_path``.
"""

from __future__ import annotations

import ast
import re
import shutil
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from personalscraper import brought_files
from personalscraper.brought_files import LEFT_OUT_EXTENSIONS, BroughtFiles, sort_out
from personalscraper.conf.models.config import Config
from personalscraper.core.app_store import connect_for_write
from personalscraper.core.event_bus import EventBus
from personalscraper.core.sqlite.errors import SqliteSchemaNewerError
from personalscraper.ingest.ingest import IngestContext, _uncovered_by, ingest_one
from personalscraper.ingest.outcome import OutcomeKind
from personalscraper.ingest.tracker import IngestTracker
from personalscraper.models import StepReport
from personalscraper.nfo_utils import extract_nfo_metadata, is_nfo_complete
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
    "BDMV/META/DL/cover.jpg": b"the disc's own image",
}
#: What it holds beside, at any depth and under any name.
JUNK = {
    f"{NAME}.nfo": b"General / Matroska",
    "readme.txt": b"hello",
    "Site.url": b"[InternetShortcut]",
    "cover.jpg": b"a release's cover",
    "movie alpha-poster.jpg": b"a release's poster",
    "Screens/01.png": b"one",
    "Screens/deep/02.PNG": b"two",
    "Featurettes/folder.jpg": b"three",
    "film.sfv": b"film.mkv 00000000",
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
    """A kind nobody listed stays, and so does a listed one that weighs too much: both are said."""
    monkeypatch.setattr(brought_files, "NOTABLE_BYTES", 100)
    big = {"screen.png": b"p" * 100}
    _source, folder = _staged(config, KEPT | big | {"film.divx": b"v"})

    report, cleaned = _clean(config, folder, RecordingJournal())

    assert _held(cleaned) == KEPT | big | {"film.divx": b"v"}
    assert [r.params for r in report.reasons if r.code is StepReasonCode.CLEAN_UNKNOWN_KEPT] == [
        {"path": f"001-MOVIES/{NAME}/film.divx"},
        {"path": f"001-MOVIES/{NAME}/screen.png"},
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
    """A removal that cannot be traced is not done: the file stays, is said, and the film goes on."""
    _source, folder = _staged(config, KEPT | {"cover.jpg": b"cover"})

    report, cleaned = _clean(config, folder, RecordingJournal(reachable=False))

    assert (cleaned / "cover.jpg").exists()
    assert report.error_count == 0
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


def test_a_source_of_left_out_files_alone_is_not_covered(config: Config) -> None:
    """With no file of the medium to compare, nothing proves the source is filed."""
    source, folder = _staged(config, KEPT | {"cover.jpg": b"cover"})
    for name in KEPT:
        (source / name).unlink()

    assert _uncovered_by(source, folder, BroughtFiles(config.app_db_path)) == "."


def test_a_left_source_lacking_a_filed_file_is_not_covered(config: Config) -> None:
    """The files left out never stand for one of the medium: each of the others needs its copy."""
    source, folder = _staged(config, KEPT | JUNK)
    _report, filed = _clean(config, folder, RecordingJournal())
    (filed / "Subs/2_French.idx").unlink()

    assert _uncovered_by(source, filed, BroughtFiles(config.app_db_path)) == "Subs/2_French.idx"


def test_a_download_without_a_video_records_nothing(config: Config, tmp_path: Path) -> None:
    """A book or an application is not read whole: nothing of it is ever left out."""
    book = tmp_path / "book"
    _write(book, {"book.epub": b"book", "cover.jpg": b"cover"})

    BroughtFiles(config.app_db_path).note(book)

    assert not BroughtFiles(config.app_db_path).landed(book)(book / "cover.jpg")


@pytest.mark.parametrize(
    "stays",
    [
        pytest.param({"VIDEO_TS.IFO": b"i", "VTS_01_0.BUP": b"b", "VTS_01_1.VOB": b"v", "a.jpg": b"j"}, id="flat-dvd"),
        pytest.param({"DISC1/VTS_01_1.vob": b"v", "DISC1/VTS_01_0.ifo": b"i", "DISC1/menu.png": b"m"}, id="dvd-below"),
        pytest.param({"film.r99": b"a", "film.s00": b"b", "film.s01": b"c", "film.001": b"d"}, id="late-volumes"),
        pytest.param({"film.mks": b"m", "film.eac3": b"e", "film.thd": b"t"}, id="tracks"),
        pytest.param({"empty.txt": b"", "empty.jpg": b""}, id="empty"),
        pytest.param({"tvshow.nfo.former": b"<tvshow/>"}, id="sheet-aside"),
        pytest.param({"lines.txt": b"{1}{25}Hello\r\n{30}{50}World"}, id="text-subtitle"),
        pytest.param({"subs.xml": b"<Graphic>0001.PNG</Graphic>", "0001.png": b"p"}, id="named-by-a-kept-file"),
    ],
)
def test_what_may_be_part_of_the_medium_stays(config: Config, stays: dict[str, bytes]) -> None:
    """A disc's menus, late volumes, tracks, an empty file, what a kept file names: none is left out."""
    _source, folder = _staged(config, {"film.mkv": b"video"} | stays)

    report, cleaned = _clean(config, folder, RecordingJournal())

    assert _held(cleaned) == {"film.mkv": b"video"} | stays
    assert not any(reason.code is StepReasonCode.CLEAN_LEFT_OUT for reason in report.reasons)


@pytest.mark.parametrize(
    "sheet",
    [
        pytest.param(SHEET.encode() + b"\nhttps://www.themoviedb.org/movie/603", id="address-after-the-sheet"),
        pytest.param(b"<movie><title>A & B</title><uniqueid type='tmdb'>603</uniqueid></movie>", id="bare-ampersand"),
        pytest.param(b"<movie><id>tt0133093</id></movie>", id="old-id"),
        pytest.param(b"IMDb......: https://www.imdb.com/title/tt0133093/", id="address-in-a-text"),
        pytest.param(
            '<?xml version="1.0" encoding="shift_jis"?><movie>\u6620<uniqueid>603</uniqueid></movie>'.encode(
                "shift_jis"
            ),
            id="encoding-the-parser-refuses",
        ),
        pytest.param(b'<?xml version="1.0" encoding="klingon"?><movie/>', id="unknown-encoding"),
        pytest.param("General".encode("utf-16"), id="utf-16"),
        pytest.param(b"<movie><title>Cut", id="truncated"),
    ],
)
def test_a_sheet_that_may_identify_the_medium_stays(config: Config, sheet: bytes) -> None:
    """Whatever its form, an NFO that names a provider, or that cannot be cleared of it, stays."""
    _source, folder = _staged(config, {"film.mkv": b"video", "film.nfo": sheet, "cover.jpg": b"cover"})

    _report, cleaned = _clean(config, folder, RecordingJournal())

    assert _held(cleaned) == {"film.mkv": b"video", "film.nfo": sheet}


def test_an_unreadable_sheet_stays_with_what_it_may_name(config: Config) -> None:
    """A sheet that cannot be read may identify the medium and name an image: both stay, and the failure is said."""
    _source, folder = _staged(config, {"film.mkv": b"video", "a.nfo": b"General", "cover.jpg": b"cover"})
    (folder / "a.nfo").chmod(0)

    report, cleaned = _clean(config, folder, RecordingJournal())
    (cleaned / "a.nfo").chmod(0o600)

    assert _held(cleaned) == {"film.mkv": b"video", "a.nfo": b"General", "cover.jpg": b"cover"}
    assert any(reason.code is StepReasonCode.CLEAN_LEAVE_OUT_FAILED for reason in report.reasons)
    assert report.error_count == 0


@pytest.mark.parametrize("error", [ValueError("odd"), LookupError("encoding"), RecursionError(), OSError("disk")])
def test_no_exception_stops_the_folder_nor_the_batch(
    config: Config, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    """Whatever judging one file raises, it stays and is said, and the next film is cleaned."""
    _source, folder = _staged(config, {"film.mkv": b"video", "bad.jpg": b"bad", "cover.jpg": b"cover"})
    other = folder.parent / "Zeta.2023.1080p.WEB.x264-GROUP"
    _write(other, {"zeta.mkv": b"video", "cover.jpg": b"other cover"})
    BroughtFiles(config.app_db_path).note(other)
    real = brought_files._may_be_left_out

    def judge(path: Path, discs: frozenset[Path]) -> bool:
        if path.name == "bad.jpg":
            raise error
        return real(path, discs)

    monkeypatch.setattr(brought_files, "_may_be_left_out", judge)

    report = run_clean(MagicMock(), config, event_bus=EventBus(), journal=RecordingJournal())

    names = sorted(path.name for path in folder.parent.rglob("*") if path.is_file())
    assert names == ["bad.jpg", "film.mkv", "zeta.mkv"]
    failed = [reason.params for reason in report.reasons if reason.code is StepReasonCode.CLEAN_LEAVE_OUT_FAILED]
    assert failed == [{"path": f"001-MOVIES/{NAME}/bad.jpg", "errorClass": type(error).__name__}]


@pytest.mark.parametrize("move", [False, True], ids=["copied", "moved"])
def test_a_persons_copy_of_the_releases_cover_stays(config: Config, move: bool) -> None:
    """The proof is the file the release brought, at its place: not its content under a name a person chose."""
    _source, folder = _staged(config, {"film.mkv": b"video", "cover.jpg": b"cover"})
    if move:
        (folder / "cover.jpg").rename(folder / "poster.jpg")
    else:
        shutil.copy2(folder / "cover.jpg", folder / "poster.jpg")

    _report, cleaned = _clean(config, folder, RecordingJournal())

    assert _held(cleaned) == {"film.mkv": b"video", "poster.jpg": b"cover"}


def test_a_file_put_back_at_the_same_place_stays(config: Config) -> None:
    """The same content at the same place, but another file: a person put it there."""
    _source, folder = _staged(config, {"film.mkv": b"video", "cover.jpg": b"cover"})
    kept = folder.parent.parent / "aside.jpg"
    shutil.copy(folder / "cover.jpg", kept)
    (folder / "cover.jpg").unlink()
    shutil.copy(kept, folder / "cover.jpg")

    _report, cleaned = _clean(config, folder, RecordingJournal())

    assert (cleaned / "cover.jpg").exists()


def test_a_shows_release_is_known_inside_its_folder(config: Config) -> None:
    """The sort puts a show's release inside the show's folder: its files are still the release's."""
    _source, folder = _staged(config, {"Show.S01E01.mkv": b"video", "Screens/1.png": b"one"})
    show = config.paths.staging_dir / "002-TVSHOWS" / "Show"
    show.mkdir(parents=True)
    folder.rename(show / NAME)

    _clean(config, show, RecordingJournal())

    assert _held(show) == {f"{NAME}/Show.S01E01.mkv": b"video"}


@pytest.mark.parametrize(
    "error", [SqliteSchemaNewerError("newer", db_path="app.db", found=99, known=41), RuntimeError("odd")]
)
def test_a_record_that_fails_never_undoes_the_ingest(
    config: Config, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    """The transfer is done: whatever the record raises, the ingest ends, and the files stay with the film."""

    def refuse(_path: Path) -> object:
        raise error

    with monkeypatch.context() as patched:
        patched.setattr(brought_files, "connect_for_write", refuse)
        _source, folder = _staged(config, KEPT | {"cover.jpg": b"cover"})

    _report, cleaned = _clean(config, folder, RecordingJournal())

    assert (cleaned / "cover.jpg").exists()


def _declared_extensions() -> set[str]:
    """Every file extension the code base names in a set, a tuple or a map of kinds.

    Returns:
        Them, without their dot, in lower case.
    """
    root = Path(brought_files.__file__).parent
    found: set[str] = set()
    for module in root.rglob("*.py"):
        for node in ast.walk(ast.parse(module.read_text(encoding="utf-8"))):
            if not isinstance(node, (ast.Assign, ast.AnnAssign)) or node.value is None:
                continue
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names = [target.id for target in targets if isinstance(target, ast.Name)]
            if any(word in name for name in names for word in ("EXTENSION", "SUFFIXES", "OTHER_MEDIA", "NO_VIDEO")):
                values = [one.value for one in ast.walk(node.value) if isinstance(one, ast.Constant)]
                found |= {one.lstrip(".").lower() for one in values if isinstance(one, str)}
    return {one for one in found if one.isalnum() and len(one) <= 7}


def test_no_kind_a_medium_is_made_of_is_ever_left_out(config: Config) -> None:
    """Every kind the code base knows stays, but the closed list; so does a release's name taken for a file's."""
    declared = _declared_extensions()
    assert {"mkv", "srt", "mks", "eac3", "rar", "ifo", "edl", "iso"} <= declared
    kinds = declared - LEFT_OUT_EXTENSIONS
    volumes = {f"{letter}{number:02d}" for letter in "rstuvwxyz" for number in (0, 50, 99)}
    corpus = Path(__file__).parent.parent / "sorter" / "test_cleaner_keeps_title_words.py"
    releases = set(re.findall(r'"([^"/\n]+\.[^"/\n ]+)"', corpus.read_text(encoding="utf-8")))
    assert len(releases) > 10
    files = {f"film.{kind}": kind.encode() for kind in kinds | volumes | {"xyz", "divx"}}
    files |= {name: name.encode() for name in releases}
    folder = config.paths.staging_dir / "001-MOVIES" / NAME
    _write(folder, files)

    assert sort_out(folder, lambda _path: True).left_out == []


def test_the_list_of_what_may_go_is_closed() -> None:
    """A kind enters the list by a decision: it holds no media, no archive, no disc, and nothing but these."""
    assert LEFT_OUT_EXTENSIONS == frozenset(
        "txt url website html htm lnk desktop md5 sfv diz jpg jpeg png gif bmp webp nfo".split()
    )


def test_a_sheet_in_an_encoding_the_parser_refuses_is_incomplete(tmp_path: Path) -> None:
    """Kept with its film, it is read by the steps that follow: it is no identity, and stops none of them."""
    sheet = tmp_path / "film.nfo"
    sheet.write_bytes(b'<?xml version="1.0" encoding="shift_jis"?><movie/>')

    assert is_nfo_complete(sheet) is False
    assert extract_nfo_metadata(sheet)["tmdb_id"] is None
