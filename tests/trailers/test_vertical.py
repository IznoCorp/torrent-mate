"""``trailers remove-vertical``: the upright trailers leave their folder for the disk's kept place; a doubt keeps."""

from __future__ import annotations

import json
import sqlite3
import subprocess
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from typer.testing import CliRunner

from personalscraper import former_files
from personalscraper.app.owed.trailer import TRAILER
from personalscraper.app.store.owed_repository import OwedRow
from personalscraper.app.store.store import AppStore
from personalscraper.app.tunnels.quarantine import Quarantine
from personalscraper.app.tunnels.staging import LibraryJournal
from personalscraper.conf.sandbox_guard import SandboxGuardError
from personalscraper.core.dispatch_marks import KEPT_DIR
from personalscraper.former_files import kept_places
from personalscraper.http_v1.models.staging import QuarantinedModel
from personalscraper.indexer.destructive_journal import kept_of
from personalscraper.lock import acquire_tunnel_lock, library_folder_lock, release_tunnel_lock, tunnel_locks_dir_for
from personalscraper.owed import OwedKindId
from personalscraper.trailers import vertical
from personalscraper.trailers.vertical import Outcome, Shape, settle, shape_of
from personalscraper.written_files import WrittenFiles
from tests.unit.app.owed.conftest import DAY, NOW, Library, library  # noqa: F401 — the fixture

_PROBED = {"width": 608, "height": 1080, "sample_aspect_ratio": "1:1"}


def _ffprobe(monkeypatch: pytest.MonkeyPatch, *streams: dict[str, Any], code: int = 0) -> None:
    """Answer every probe with these video streams."""

    def run(command: list[str], **_options: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(command, code, json.dumps({"streams": list(streams)}), "")

    monkeypatch.setattr(vertical.subprocess, "run", run)


@pytest.mark.parametrize(
    ("streams", "shape"),
    [
        ([_PROBED], Shape.VERTICAL),
        ([{"width": 1920, "height": 1080}], Shape.UPRIGHT),
        ([{"width": 1080, "height": 1080}], Shape.UPRIGHT),
        # A phone's: coded wide, shown tall; and the other way round.
        ([{"width": 1920, "height": 1080, "side_data_list": [{"rotation": -90}]}], Shape.VERTICAL),
        ([{"width": 1080, "height": 1920, "side_data_list": [{"rotation": 90}]}], Shape.UPRIGHT),
        ([{"width": 1920, "height": 1080, "tags": {"rotate": "270"}}], Shape.VERTICAL),
        ([{**_PROBED, "side_data_list": [{"rotation": 180}]}], Shape.VERTICAL),
        ([{**_PROBED, "side_data_list": [{"rotation": 45}]}], Shape.UNKNOWN),
        # Pixels that are not square.
        ([{"width": 704, "height": 800, "sample_aspect_ratio": "16:11"}], Shape.UPRIGHT),
        # A cover picture is not the video.
        ([{"width": 600, "height": 900, "disposition": {"attached_pic": 1}}, _PROBED], Shape.VERTICAL),
        ([_PROBED, {"width": 1920, "height": 1080}], Shape.UNKNOWN),
        ([], Shape.UNKNOWN),
        ([{"width": 608}], Shape.UNKNOWN),
        ([{"width": 0, "height": 1080}], Shape.UNKNOWN),
    ],
)
def test_the_shape_is_the_one_shown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, streams: list[dict[str, Any]], shape: Shape
) -> None:
    """Rotation and pixel shape count; what cannot be told is unknown."""
    video = tmp_path / "v.mp4"
    video.write_bytes(b"v")
    _ffprobe(monkeypatch, *streams)
    assert shape_of(video) is shape


@pytest.mark.parametrize("how", ["failed", "no ffprobe", "timeout", "gone", "link"])
def test_a_probe_that_cannot_answer_is_unknown(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, how: str) -> None:
    """A refused, missing or slow ffprobe, a file that is gone and a link prove nothing."""
    video = tmp_path / "v.mp4"
    if how != "gone":
        video.write_bytes(b"v")
    _ffprobe(monkeypatch, _PROBED, code=1 if how == "failed" else 0)
    if how in ("no ffprobe", "timeout"):
        error = FileNotFoundError() if how == "no ffprobe" else subprocess.TimeoutExpired("ffprobe", 30)
        monkeypatch.setattr(vertical.subprocess, "run", MagicMock(side_effect=error))
    if how == "link":
        (tmp_path / "l.mp4").symlink_to(video)
        video = tmp_path / "l.mp4"
    assert shape_of(video) is Shape.UNKNOWN


def _file(library: Library, relative: str, width: int = 608, height: int = 1080) -> Path:  # noqa: F811
    """Put a video in the library and in its index, as tall as said."""
    path = library.root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"v")
    conn = library.index.conn
    folder = path.parent.relative_to(library.root).as_posix()
    conn.execute("INSERT OR IGNORE INTO path(disk_id, rel_path) VALUES (1, ?)", (folder,))
    (path_id,) = conn.execute("SELECT id FROM path WHERE disk_id = 1 AND rel_path = ?", (folder,)).fetchone()
    cursor = conn.execute(
        "INSERT INTO media_file (path_id, filename, size_bytes, mtime_ns, scan_generation, last_verified_at) "
        "VALUES (?, ?, 1, 0, 1, 0)",
        (path_id, path.name),
    )
    conn.execute(
        "INSERT INTO media_stream (file_id, idx, kind, width, height) VALUES (?, 0, 'video', ?, ?)",
        (cursor.lastrowid, width, height),
    )
    return path


@pytest.fixture
def films(library: Library, monkeypatch: pytest.MonkeyPatch) -> Library:  # noqa: F811
    """The library on a configured disk, its probes answered « vertical » and its mount taken as there."""
    disk = library.config.disks[0].model_copy(update={"path": library.root})
    found = replace(library, config=library.config.model_copy(update={"disks": [disk]}))
    _ffprobe(monkeypatch, _PROBED)
    monkeypatch.setattr("personalscraper.indexer.outbox._apply.is_mounted", lambda _path: True)
    return found


def _kept(library: Library) -> list[str]:  # noqa: F811
    """The names of the videos in the disk's kept places."""
    return sorted(path.name for path in (library.root / KEPT_DIR).rglob("*.mp4"))


def _live(library: Library) -> list[str]:  # noqa: F811
    """The names the index holds live."""
    rows = library.index.conn.execute("SELECT filename FROM media_file WHERE deleted_at IS NULL ORDER BY filename")
    return [name for (name,) in rows]


def _a_film(library: Library) -> tuple[Path, Path, Path]:  # noqa: F811
    """A film with a vertical trailer and a good one."""
    film = _file(library, "films/Lone Lamp (2001)/Lone Lamp (2001).mkv", 1920, 1080)
    tall = _file(library, "films/Lone Lamp (2001)/Lone Lamp (2001)-trailer.mp4")
    good = _file(library, "films/Lone Lamp (2001)/Lone Lamp (2001) - two-trailer.mp4", 1920, 1080)
    return film, tall, good


def test_a_dry_run_names_and_touches_nothing(films: Library) -> None:
    """Listed as it would go; no file, no kept place, no journal line.

    Design: docs/reference/trailers.md#trailers-remove-vertical
    Contract: A trial lists the vertical trailer and writes nothing.
    """
    _film, tall, _good = _a_film(films)
    assert settle(films.config, apply=False) == [(tall, Outcome.WOULD_REMOVE)]
    assert tall.exists()
    assert not (films.root / KEPT_DIR).exists()


def test_apply_keeps_the_vertical_one_aside_and_the_others_in_place(films: Library) -> None:
    """The vertical one leaves for the kept place, journaled and retired from the index; a sheet stays.

    Design: docs/reference/trailers.md#trailers-remove-vertical
    Contract: Only the vertical trailer leaves, to the kept place; the other files stay.
    """
    film, tall, good = _a_film(films)
    sheet = tall.parent / "Lone Lamp (2001).nfo"
    sheet.write_text("<movie/>")
    assert settle(films.config, apply=True) == [(tall, Outcome.REMOVED)]
    assert not tall.exists()
    assert good.exists() and film.exists() and sheet.exists()
    assert _kept(films) == [tall.name]
    assert tall.name not in _live(films)
    with closing(sqlite3.connect(films.config.app_db_path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM destructive_op WHERE path = ?", (str(tall),)).fetchone()[0]


def test_a_shows_and_a_seasons_leave_an_empty_trailers_folder(films: Library) -> None:
    """Both go; the folders that held them stay, which is what owes a season its trailer."""
    _file(films, "series/Tin Roof (2026)/Saison 01/S01E01.mkv", 1920, 1080)
    show = _file(films, "series/Tin Roof (2026)/Trailers/Tin Roof (2026).mp4")
    season = _file(films, "series/Tin Roof (2026)/Saison 01/Trailers/Tin Roof (2026) - Saison 01.mp4")
    assert settle(films.config, apply=True) == [(season, Outcome.REMOVED), (show, Outcome.REMOVED)]
    assert season.parent.is_dir() and show.parent.is_dir()


@pytest.mark.parametrize(
    ("streams", "outcome"),
    [([], Outcome.UNKNOWN), ([{"width": 16, "height": 9}], Outcome.UPRIGHT)],
)
def test_a_file_the_probe_does_not_confirm_stays(
    films: Library, monkeypatch: pytest.MonkeyPatch, streams: list[dict[str, int]], outcome: Outcome
) -> None:
    """The index's word is not enough."""
    _film, tall, _good = _a_film(films)
    _ffprobe(monkeypatch, *streams)
    assert settle(films.config, apply=True) == [(tall, outcome)]
    assert tall.exists()


def test_a_film_that_may_be_the_video_itself_stays(films: Library) -> None:
    """A lone « …-trailer » video that bears no film beside it is not proved a clip."""
    lone = _file(films, "films/Cold Ferry (1999)/Night Ferry-trailer.mp4")
    lone.write_bytes(b"v" * 10)
    assert settle(films.config, apply=True, clips=lambda _folder: frozenset()) == [(lone, Outcome.UNKNOWN)]
    assert lone.exists()


def test_a_folder_that_cannot_be_read_keeps_its_file(films: Library) -> None:
    """Unknown, never removed."""
    _film, tall, _good = _a_film(films)

    def unread(_folder: Path) -> frozenset[Path]:
        raise OSError

    assert settle(films.config, apply=True, clips=unread) == [(tall, Outcome.UNKNOWN)]
    assert tall.exists()


def test_a_file_on_no_configured_disk_stays(films: Library) -> None:
    """Nowhere to keep it."""
    _film, tall, _good = _a_film(films)
    other = films.config.model_copy(
        update={"disks": [films.config.disks[0].model_copy(update={"path": films.root / "x"})]}
    )
    assert settle(other, apply=True) == [(tall, Outcome.UNKNOWN)]
    assert tall.exists()


@pytest.mark.parametrize("held", ["writer", "tunnel", "folder"])
def test_a_folder_in_use_is_left(films: Library, monkeypatch: pytest.MonkeyPatch, held: str) -> None:
    """A writer, a journey or an act on the folder: nothing moves."""
    _film, tall, _good = _a_film(films)
    data = films.config.paths.data_dir
    if held == "writer":
        monkeypatch.setattr(vertical.hold, "excludes", lambda _writer: True)
    if held == "tunnel":
        claim = acquire_tunnel_lock(tall.parent, lambda: False, tunnel_locks_dir_for(data))
        assert claim is not None
        assert settle(films.config, apply=True) == [(tall, Outcome.BUSY)]
        release_tunnel_lock(claim)
    elif held == "folder":
        with library_folder_lock(tall.parent, data, timeout=0):
            assert settle(films.config, apply=True) == [(tall, Outcome.BUSY)]
    else:
        assert settle(films.config, apply=True) == [(tall, Outcome.BUSY)]
    assert tall.exists()


def test_a_sandbox_removes_nothing_outside_its_roots(films: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    """The guard is asked before anything moves."""
    _film, tall, _good = _a_film(films)
    monkeypatch.setattr(vertical, "assert_all_within_sandbox", MagicMock(side_effect=SandboxGuardError("no")))
    assert settle(films.config, apply=True) == [(tall, Outcome.OUTSIDE)]
    assert tall.exists()


def test_a_journal_that_does_not_answer_moves_nothing(films: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    """An act it cannot trace is not done."""
    _film, tall, _good = _a_film(films)
    monkeypatch.setattr("personalscraper.indexer.destructive_journal.AppDestructionJournal.reachable", lambda _s: False)
    assert settle(films.config, apply=True) == [(tall, Outcome.FAILED)]
    assert tall.exists()


def test_the_command_is_a_dry_run_until_apply(films: Library) -> None:
    """Exit 0 on a trial; ``--apply`` acts."""
    from personalscraper.trailers.cli import app

    _film, tall, _good = _a_film(films)
    context = MagicMock()
    context.config = films.config
    result = CliRunner().invoke(app, ["remove-vertical"], obj=context)
    assert result.exit_code == 0, result.output
    assert str(tall.name) in result.output.replace("\n", "")
    assert tall.exists()
    result = CliRunner().invoke(app, ["remove-vertical", "--apply"], obj=context)
    assert result.exit_code == 0, result.output
    assert not tall.exists()


def test_the_command_fails_when_one_could_not_go(films: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    """A folder in use is exit 1."""
    from personalscraper.trailers.cli import app

    _a_film(films)
    monkeypatch.setattr(vertical.hold, "excludes", lambda _writer: True)
    context = MagicMock()
    context.config = films.config
    assert CliRunner().invoke(app, ["remove-vertical", "--apply"], obj=context).exit_code == 1


def test_the_shape_is_read_again_under_the_locks(films: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    """A file replaced since it was listed stays."""
    _film, tall, _good = _a_film(films)
    shapes = iter([Shape.VERTICAL, Shape.UPRIGHT])
    monkeypatch.setattr(vertical, "shape_of", lambda _video: next(shapes))
    assert settle(films.config, apply=True) == [(tall, Outcome.UPRIGHT)]
    assert tall.exists()


def test_a_file_the_kept_place_does_not_take_is_said_failed(films: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    """Still there after the move: never said removed."""
    _film, tall, _good = _a_film(films)
    monkeypatch.setattr("personalscraper.former_files.may_be_ours", lambda _path: False)
    assert settle(films.config, apply=True) == [(tall, Outcome.FAILED)]
    assert tall.exists()


def test_the_index_is_told_and_a_busy_index_is_told_later(films: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    """The folder is owed a reading; a scan holding the index changes nothing to the removal."""
    _film, tall, _good = _a_film(films)
    told: list[list[Path]] = []
    monkeypatch.setattr(vertical, "owe_written", lambda _config, folders: told.append(list(folders)))
    monkeypatch.setattr(
        "personalscraper.dispatch.post_maintenance.drain_outbox",
        MagicMock(side_effect=sqlite3.OperationalError("database is locked")),
    )
    assert settle(films.config, apply=True) == [(tall, Outcome.REMOVED)]
    assert told == [[tall.parent]]


def test_what_left_can_be_given_back(films: Library) -> None:
    """The kept place is the one « Rendre au dossier » reads."""
    _film, tall, _good = _a_film(films)
    settle(films.config, apply=True)
    (place,), unread = kept_places([films.root], mounted=lambda _disk: True)
    assert not unread
    assert place.folder == tall.parent
    given = place.give_back(tall.parent, "movie", WrittenFiles(films.config.app_db_path), MagicMock())
    assert given.back == (tall.name,)
    assert tall.exists()


def test_the_journal_says_who_and_why(films: Library) -> None:
    """A command run by hand, for a vertical trailer: no scrape and no correction."""
    _film, tall, _good = _a_film(films)
    settle(films.config, apply=True)
    with closing(sqlite3.connect(films.config.app_db_path)) as conn:
        rows = conn.execute("SELECT op, actor, detail FROM destructive_op WHERE path = ?", (str(tall),)).fetchall()
    assert {actor for _, actor, _ in rows} == {"cli"}
    assert {kept_of(op, str(tall), detail) for op, _, detail in rows} == {("vertical-trailer", "Lone Lamp (2001)")}
    (place,), _unread = kept_places([films.root], mounted=lambda _disk: True)
    assert place.vertical_trailer is True


def test_a_move_that_fails_is_put_back_by_the_command_too(films: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    """The second file does not move: the first returns, under the command's name."""
    _film, tall, good = _a_film(films)
    second = _file(films, "films/Lone Lamp (2001)/Lone Lamp (2001) - three-trailer.mp4")
    real = former_files._move

    def refuse(source: Path, target: Path) -> None:
        if source == tall:
            raise OSError("refused")
        real(source, target)

    monkeypatch.setattr(former_files, "_move", refuse)
    assert dict(settle(films.config, apply=True)) == {tall: Outcome.FAILED, second: Outcome.FAILED}
    assert tall.exists() and second.exists() and good.exists()
    with closing(sqlite3.connect(films.config.app_db_path)) as conn:
        assert {actor for (actor,) in conn.execute("SELECT actor FROM destructive_op")} == {"cli"}


def test_the_quarantine_lists_it_as_a_vertical_trailer(films: Library) -> None:
    """The list the maintenance page reads says which of the two moved the files out."""
    _a_film(films)
    settle(films.config, apply=True)
    quarantine = Quarantine(
        config=films.config,
        store=films.store,
        journal=LibraryJournal(films.config.app_db_path),
        torrents=None,
        bus=films.bus,
        mounted=lambda _disk: True,
    )
    (entry,) = quarantine._read_kept()
    assert (entry.former, entry.vertical_trailer) == (True, True)
    body = QuarantinedModel.from_entry(entry, deletion_queued=False, return_queued=False)
    assert body.model_dump(by_alias=True)["verticalTrailer"] is True


def _give_back(films: Library, folder: Path, kind: str) -> tuple[str, ...]:
    """Give back what the one kept place holds; the files back, by the name they have now."""
    (place,), _unread = kept_places([films.root], mounted=lambda _disk: True)
    given = place.give_back(folder, kind, WrittenFiles(films.config.app_db_path), MagicMock())
    assert not given.kept
    return given.back


def _contents(folder: Path) -> dict[str, bytes]:
    """Every file below a folder, with what it holds."""
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


@pytest.mark.parametrize("written", [True, False])
@pytest.mark.parametrize(
    ("kind", "folder", "good", "tall"),
    [
        (
            "movie",
            "films/Lone Lamp (2001)",
            "Lone Lamp (2001)-trailer.mp4",
            "Lone Lamp (2001) - trailer #1 -trailer.mp4",
        ),
        ("tvshow", "series/Tin Roof (2026)", "Trailers/Tin Roof (2026).mp4", "Trailers/old.mp4"),
    ],
)
def test_a_give_back_leaves_the_good_trailer_that_never_left(
    films: Library, monkeypatch: pytest.MonkeyPatch, kind: str, folder: str, good: str, tall: str, written: bool
) -> None:
    """The vertical one returns under its own name; the one in place is neither removed nor moved.

    Design: docs/reference/trailers.md#trailers-remove-vertical
    Contract: Giving a vertical trailer back moves and removes no trailer in place.
    """
    medium = films.root / folder
    if kind == "movie":
        _file(films, f"{folder}/{medium.name}.mkv", 1920, 1080)
    kept = _file(films, f"{folder}/{good}", 1920, 1080)
    kept.write_bytes(b"good")
    _file(films, f"{folder}/{tall}")
    if written:
        AppStore(films.config.app_db_path).close()
        WrittenFiles(films.config.app_db_path).note(kept)
    settle(films.config, apply=True)
    before = _contents(medium)
    assert _give_back(films, medium, kind) == (tall,)
    assert _contents(medium) == {**before, tall: b"v"}


@pytest.mark.parametrize(
    ("kind", "folder", "name", "beside"),
    [
        ("movie", "films/Lone Lamp (2001)", "Lone Lamp (2001)-trailer.mp4", "Lone Lamp (2001) (1)-trailer.mp4"),
        ("tvshow", "series/Tin Roof (2026)", "Trailers/Tin Roof (2026).mp4", "Trailers/Tin Roof (2026) (1).mp4"),
    ],
)
def test_a_new_trailer_come_since_keeps_its_name(
    films: Library, kind: str, folder: str, name: str, beside: str
) -> None:
    """The one asked again took the name: the vertical one returns beside it."""
    medium = films.root / folder
    if kind == "movie":
        _file(films, f"{folder}/{medium.name}.mkv", 1920, 1080)
    tall = _file(films, f"{folder}/{name}")
    settle(films.config, apply=True)
    tall.write_bytes(b"new")
    WrittenFiles(films.config.app_db_path).note(tall)
    assert _give_back(films, medium, kind) == (beside,)
    assert (medium / name).read_bytes() == b"new"
    assert (medium / beside).read_bytes() == b"v"


def test_a_season_removed_after_the_shows_tries_ran_out_is_asked(films: Library) -> None:
    """A debt whose tries are spent is opened anew: a trailer has just been taken out."""
    item = films.index.item("Tin Roof", kind="show", tmdb="7")
    films.index.movie_file(item, "series/Tin Roof/Saison 01", name="S01E01.mkv")
    episode = films.root / "series/Tin Roof/Saison 01/S01E01.mkv"
    episode.parent.mkdir(parents=True)
    episode.write_bytes(b"e")
    _file(films, "series/Tin Roof/Saison 01/Trailers/Tin Roof - Saison 01.mp4")
    films.store.owed.save(OwedRow("tvshow:tmdb:7", OwedKindId.TRAILER, NOW, attempts=9, next_try=None))
    kind = films.kind(lacks=TRAILER.lacks)

    films.work(kind).run()
    assert films.asked == []

    settle(films.config, apply=True)
    films.now += 2 * DAY
    films.work(kind).run()
    assert films.asked == ["Tin Roof"]
