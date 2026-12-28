"""The episodes the catalogue does not know: listed, said right for good, or renamed as what they are, and undone.

Temporary folders, a temporary index, the real ``app.db`` and ``acquire.db`` in a temporary directory, a fake Plex.
"""

from __future__ import annotations

import os
import sqlite3
import time
import unicodedata
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path, PurePosixPath
from typing import Any, NoReturn

import pytest

from personalscraper.acquire.catalogue import CatalogueStore
from personalscraper.acquire.store import build_acquire_store
from personalscraper.api.torrent._base import TorrentItem
from personalscraper.app.accounts.actor import RoleKind
from personalscraper.app.errors import AppConflict, AppForbidden, AppInternalError, AppNotFound, RefusalCode
from personalscraper.app.library import episode_moves
from personalscraper.app.library.episode_correction import (
    CorrectionBlock,
    CorrectionDone,
    CorrectionPreview,
    EpisodeCorrections,
    EpisodeTarget,
)
from personalscraper.app.library.off_catalogue import OffCatalogue, ShownFile
from personalscraper.app.store.off_catalogue_repository import AcceptedEpisode
from personalscraper.app.store.store import AppStore
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.filing_port import FiledRecords
from personalscraper.indexer.db import indexer_lock
from personalscraper.indexer.destructive_journal import AppDestructionJournal
from personalscraper.indexer.events import LibraryEpisodesCorrected
from personalscraper.indexer.library_view import LibraryIndex
from personalscraper.lock import library_folder_lock
from tests.unit.app.library.test_delete_media import Shelf, _sandboxed, shelf
from tests.unit.app.library.world import catalogued

__all__ = ["shelf"]

_SHOW = "series/Orbit (2020)"
_OTHER = "series/Harbour (2018)"
_AIRED = date(2020, 1, 1)
_NFO = (
    "<episodedetails><title>Wrong</title><season>1</season><episode>12</episode>"
    "<uniqueid type='tvdb'>999</uniqueid><plot>Of another episode</plot>"
    "<fileinfo><streamdetails><video><codec>hevc</codec></video></streamdetails></fileinfo></episodedetails>"
)


@dataclass
class Desk:
    """What one test touches."""

    shelf: Shelf
    queue: OffCatalogue
    corrections: EpisodeCorrections
    store: AppStore
    acquire_db: Path
    torrents: list[TorrentItem] = field(default_factory=list)
    client_down: bool = False
    said: list[int] = field(default_factory=list)

    def file(self, item: int, season: int, first: int, name: str, *, last: int | None = None, folder: str) -> int:
        """Write one episode file on the disk and in the index.

        Args:
            item: Its show.
            season: Its season.
            first: Its first number.
            name: Its name.
            last: Its last number, for a file of several.
            folder: Its directory below the disk's root.

        Returns:
            Its ``media_file.id``.
        """
        index = self.shelf.index
        index.episodes(item, season, [first], folder=folder)
        [file_id] = index.conn.execute("SELECT MAX(id) FROM media_file").fetchone()
        index.conn.execute("UPDATE media_file SET filename = ? WHERE id = ?", (name, file_id))
        if last is not None:
            [season_id] = index.conn.execute(
                "SELECT id FROM season WHERE item_id = ? AND number = ?", (item, season)
            ).fetchone()
            end = index.conn.execute(
                "INSERT INTO episode(season_id, number) VALUES (?, ?)", (season_id, last)
            ).lastrowid
            index.conn.execute(
                "UPDATE media_release SET episode_end_id = ? WHERE id ="
                " (SELECT release_id FROM media_file WHERE id = ?)",
                (end, file_id),
            )
        directory = self.shelf.root / folder
        directory.mkdir(parents=True, exist_ok=True)
        (directory / name).write_bytes(b"x")
        return int(file_id)

    def tree(self) -> set[str]:
        """Every file of the disk, below its root.

        Returns:
            Their paths.
        """
        return {str(one.relative_to(self.shelf.root)) for one in self.shelf.root.rglob("*") if one.is_file()}

    def indexed(self, file_id: int) -> tuple[str, str, int, int]:
        """Where the index says a file is, and what it says it holds.

        Args:
            file_id: The file.

        Returns:
            Its directory, its name, its season and its first number.
        """
        row = self.shelf.index.conn.execute(
            "SELECT p.rel_path, f.filename, s.number, e.number FROM media_file f JOIN path p ON p.id = f.path_id"
            " JOIN media_release r ON r.id = f.release_id JOIN episode e ON e.id = r.episode_id"
            " JOIN season s ON s.id = e.season_id WHERE f.id = ?",
            (file_id,),
        ).fetchone()
        return (str(row[0]), str(row[1]), int(row[2]), int(row[3]))

    def waiting(self) -> list[tuple[str, int, int, int]]:
        """The queue.

        Returns:
            Each file's show, season, first and last number.
        """
        return [
            (show.title, one.file.season, one.file.first, one.file.last)
            for show in self.queue.read(self.shelf.actor).shows
            for one in show.files
        ]

    def preview(self, file_id: int, target: EpisodeTarget) -> CorrectionPreview:
        """What a correction would do.

        Args:
            file_id: The file.
            target: What it is.

        Returns:
            The preview.
        """
        return self.corrections.preview(self.shelf.actor, file_id, target)


@pytest.fixture
def desk(shelf: Shelf, tmp_path: Path) -> Iterator[Desk]:
    """The queue and the corrections over the shelf.

    Args:
        shelf: The shelf.
        tmp_path: The temporary directory.

    Yields:
        The desk; its store is closed after the test.
    """
    store = AppStore(tmp_path / "app.db")
    acquire_db = tmp_path / "acquire.db"

    @contextmanager
    def records() -> Iterator[FiledRecords]:
        """The seeding records, as the composition opens them."""
        opened = build_acquire_store(AcquireConfig(db_path=acquire_db))
        try:
            yield opened.seed
        finally:
            opened.close()

    def torrents() -> Sequence[TorrentItem]:
        """The client's torrents, or its silence."""
        if made.client_down:
            raise ConnectionError("client down")
        return made.torrents

    index = LibraryIndex(shelf.index.path)
    queue = OffCatalogue(index=index, view=shelf.view, store=store, bus=shelf.bus)
    corrections = EpisodeCorrections(
        queue=queue,
        index=index,
        index_db=shelf.index.path,
        store=store,
        deletion=shelf.deletion,
        journal=AppDestructionJournal(tmp_path / "app.db"),
        records=records,
        torrents=torrents,
        bus=shelf.bus,
    )
    made = Desk(shelf, queue, corrections, store, acquire_db)
    shelf.bus.subscribe(LibraryEpisodesCorrected, lambda event: made.said.append(event.files))
    yield made
    store.close()


@pytest.fixture
def orbit(desk: Desk) -> int:
    """« Orbit »: ten catalogued episodes of season 1, two specials, and episode 12 the catalogue does not know.

    Args:
        desk: The desk.

    Returns:
        The file of episode 12, with a subtitle, a thumbnail and an NFO.
    """
    item = desk.shelf.index.item("Orbit", kind="show", year=2020, tvdb="501")
    desk.shelf.index.attribute(item, "dispatch_path", str(desk.shelf.root / _SHOW))
    catalogue = CatalogueStore(desk.acquire_db)
    catalogued(catalogue, "tvdb", "501", {0: [_AIRED] * 2, 1: [_AIRED] * 10})
    catalogue.close()
    desk.file(item, 1, 1, "S01E01 - S1E1.mkv", folder=f"{_SHOW}/Saison 01")
    file_id = desk.file(item, 1, 12, "S01E12 - Wrong.mkv", folder=f"{_SHOW}/Saison 01")
    season = desk.shelf.root / _SHOW / "Saison 01"
    (season / "S01E12 - Wrong.fr.srt").write_text("subtitle")
    (season / "S01E12 - Wrong-thumb.jpg").write_bytes(b"thumb")
    (season / "S01E12 - Wrong.nfo").write_text(_NFO, encoding="utf-8")
    return file_id


def _harbour(desk: Desk) -> int:
    """« Harbour », another show of the same disk, with three catalogued episodes and one file.

    Args:
        desk: The desk.

    Returns:
        Its row.
    """
    item = desk.shelf.index.item("Harbour", kind="show", year=2018, tvdb="502")
    desk.shelf.index.attribute(item, "dispatch_path", str(desk.shelf.root / _OTHER))
    catalogue = CatalogueStore(desk.acquire_db)
    catalogued(catalogue, "tvdb", "502", {2: [_AIRED] * 3})
    catalogue.close()
    desk.file(item, 2, 1, "S02E01 - S2E1.mkv", folder=f"{_OTHER}/Saison 02")
    return item


def _shown() -> ShownFile:
    """Episode 12 of « Orbit » as the queue shows it.

    Returns:
        Its numbers, its name and its size.
    """
    return ShownFile(AcceptedEpisode("tvdb", "501", 1, 12, 12), "S01E12 - Wrong.mkv", 1)


def _refusal(act: Callable[[], object]) -> tuple[RefusalCode | None, object]:
    """Run an act that is refused.

    Args:
        act: The act.

    Returns:
        The refusal's code and its reason.
    """
    with pytest.raises(AppConflict) as refused:
        act()
    return refused.value.code, refused.value.params.get("reason")


# --- the queue


def test_a_number_the_catalogue_lacks_waits_with_what_is_near_it(desk: Desk, orbit: int) -> None:
    """Episode 12 of a ten-episode season is listed; episode 1 is not; the nearest episodes are told."""
    [show] = desk.queue.read(desk.shelf.actor).shows

    [waiting] = show.files
    assert (waiting.file.file_id, waiting.file.name) == (orbit, "S01E12 - Wrong.mkv")
    assert [one.episode for one in waiting.nearby] == [8, 9, 10]
    assert [(one.season, one.episodes, one.last) for one in show.seasons] == [(0, 2, 2), (1, 10, 10)]


def test_a_show_whose_catalogue_was_never_fetched_has_nothing_to_answer(desk: Desk) -> None:
    """No catalogue, no comparison: nothing is said unknown."""
    item = desk.shelf.index.item("Unfetched", kind="show", tvdb="777")
    desk.file(item, 9, 99, "S09E99 - A.mkv", folder="series/Unfetched/Saison 09")

    assert desk.waiting() == []


def test_a_file_of_several_episodes_waits_when_one_of_them_is_unknown(desk: Desk, orbit: int) -> None:
    """« E10-E11 » of a ten-episode season: its last number is unknown."""
    [item] = desk.shelf.index.conn.execute("SELECT id FROM media_item WHERE title = 'Orbit'").fetchone()
    desk.file(item, 1, 10, "S01E10-E11 - Double.mkv", last=11, folder=f"{_SHOW}/Saison 01")

    assert desk.waiting() == [("Orbit", 1, 10, 11), ("Orbit", 1, 12, 12)]


def test_what_is_right_leaves_for_good_even_once_the_index_is_rebuilt(desk: Desk, orbit: int) -> None:
    """The answer is kept by the show's id and the numbers, never by the index row, and can be taken back."""
    said = {_shown()}

    assert desk.queue.accept(desk.shelf.actor, said, accepted=True) == 1
    assert desk.waiting() == []
    desk.shelf.index.conn.execute("UPDATE media_file SET id = 9000 WHERE id = ?", (orbit,))
    assert desk.waiting() == []

    assert desk.queue.accept(desk.shelf.actor, said, accepted=False) == 1
    assert desk.waiting() == [("Orbit", 1, 12, 12)]
    assert desk.said == [1, 1]


def test_only_what_was_shown_is_said_right(desk: Desk, orbit: int) -> None:
    """Another file under the number, one shown twice over, or one gone: the list changed, and nothing is written."""
    [item] = desk.shelf.index.conn.execute("SELECT id FROM media_item WHERE title = 'Orbit'").fetchone()
    desk.file(item, 1, 13, "S01E13 - Next.mkv", folder=f"{_SHOW}/Saison 01")
    changed = (RefusalCode.LIBRARY_FOLDERS_CHANGED, None)
    next_one = ShownFile(AcceptedEpisode("tvdb", "501", 1, 13, 13), "S01E13 - Next.mkv", _shown().size_bytes)
    gone = ShownFile(AcceptedEpisode("tvdb", "501", 1, 44, 44), "S01E44.mkv", 1)

    def answered(*shown: ShownFile) -> tuple[RefusalCode | None, object]:
        """Say these files are right, which is refused."""
        return _refusal(lambda: desk.queue.accept(desk.shelf.actor, set(shown), accepted=True))

    assert answered(replace(_shown(), name="S01E12 - Never shown.mkv")) == changed
    assert answered(replace(_shown(), size_bytes=2)) == changed
    assert answered(_shown(), gone) == changed, "one of several waits no more: none is taken"
    twin = desk.file(item, 1, 14, "S01E12 - Twin.mkv", folder=f"{_SHOW}/Saison 01")
    desk.shelf.index.conn.execute(
        "UPDATE media_release SET episode_id = (SELECT r.episode_id FROM media_release r JOIN media_file f"
        " ON f.release_id = r.id WHERE f.id = ?) WHERE id = (SELECT release_id FROM media_file WHERE id = ?)",
        (orbit, twin),
    )
    assert answered(_shown()) == changed, "a second file came under the number, and was not shown"
    desk.shelf.index.conn.execute("UPDATE media_file SET deleted_at = 1 WHERE id = ?", (twin,))
    assert desk.store.off_catalogue.accepted() == set()

    assert desk.queue.accept(desk.shelf.actor, {_shown(), next_one}, accepted=True) == 2
    assert desk.waiting() == []


# --- a correction


def test_another_number_renames_the_video_and_everything_of_its_own(desk: Desk, orbit: int) -> None:
    """The preview names every file, the act does that very thing, the index, the NFO and the journal follow."""
    preview = desk.preview(orbit, EpisodeTarget(1, 5, 5))

    assert preview.block is None and preview.episodes == ("S1E5",)
    assert preview.renames == (
        ("S01E12 - Wrong.mkv", "S01E05 - S1E5.mkv"),
        ("S01E12 - Wrong-thumb.jpg", "S01E05 - S1E5-thumb.jpg"),
        ("S01E12 - Wrong.fr.srt", "S01E05 - S1E5.fr.srt"),
        ("S01E12 - Wrong.nfo", "S01E05 - S1E5.nfo"),
    )
    before = desk.tree()
    assert "series/Orbit (2020)/Saison 01/S01E12 - Wrong.mkv" in before, "a preview touches nothing"

    done = desk.corrections.correct(desk.shelf.actor, orbit, EpisodeTarget(1, 5, 5), seen=preview.seen)

    season = f"{_SHOW}/Saison 01"
    assert (done.name, done.files) == ("S01E05 - S1E5.mkv", 4)
    assert desk.tree() == {f"{season}/S01E01 - S1E1.mkv", *(f"{season}/{after}" for _, after in preview.renames)}
    assert desk.indexed(orbit) == (season, "S01E05 - S1E5.mkv", 1, 5)
    assert desk.waiting() == []
    nfo = ET.parse(desk.shelf.root / season / "S01E05 - S1E5.nfo").getroot()
    assert [nfo.findtext(tag) for tag in ("title", "showtitle", "season", "episode")] == ["S1E5", "Orbit", "1", "5"]
    assert nfo.findtext("fileinfo/streamdetails/video/codec") == "hevc"
    assert nfo.find("uniqueid[@type='tvdb']") is None and "Of another episode" not in (nfo.findtext("plot") or "")
    ops = desk.shelf.journal()
    assert [op for op, _, _ in ops].count("move") == 5, "the intent, then each file"
    assert {actor for _, _, actor in ops} == {"web:owner"}
    assert ("refresh", str(desk.shelf.root / season)) in desk.shelf.plex.calls


def test_an_undo_puts_every_file_and_the_nfo_back(desk: Desk, orbit: int) -> None:
    """The names, the NFO's very text and the index are what they were; the file waits again."""
    before = desk.tree()
    target = EpisodeTarget(0, 2, 2)
    done = desk.corrections.correct(desk.shelf.actor, orbit, target, seen=desk.preview(orbit, target).seen)
    assert (desk.shelf.root / _SHOW / "Saison 00" / "S00E02 - S0E2.mkv").is_file()
    [view] = desk.corrections.lately(desk.shelf.actor)
    assert (view.before, view.after, view.whole, view.block) == ("S01E12 - Wrong.mkv", "S00E02 - S0E2.mkv", True, None)

    desk.corrections.undo(desk.shelf.actor, done.id)

    assert desk.tree() == before
    assert (desk.shelf.root / _SHOW / "Saison 01" / "S01E12 - Wrong.nfo").read_text(encoding="utf-8") == _NFO
    assert not (desk.shelf.root / _SHOW / "Saison 00").exists(), "the season it made is not left empty"
    assert desk.indexed(orbit) == (f"{_SHOW}/Saison 01", "S01E12 - Wrong.mkv", 1, 12)
    assert desk.waiting() == [("Orbit", 1, 12, 12)]
    assert desk.corrections.lately(desk.shelf.actor) == ()
    with pytest.raises(AppNotFound):
        desk.corrections.undo(desk.shelf.actor, done.id)


def test_another_show_takes_the_file_into_its_own_folder(desk: Desk, orbit: int) -> None:
    """The file enters the season the other show has, and is its episode in the index."""
    harbour = _harbour(desk)
    [found] = desk.queue.shows(desk.shelf.actor, orbit, "harb")
    assert (found.provider, found.provider_id) == ("tvdb", "502")
    target = EpisodeTarget(2, 3, 3, ("tvdb", "502"))

    preview = desk.preview(orbit, target)
    desk.corrections.correct(desk.shelf.actor, orbit, target, seen=preview.seen)

    assert (preview.title, preview.folder) == ("Harbour", f"{_OTHER}/Saison 02")
    assert (desk.shelf.root / _OTHER / "Saison 02" / "S02E03 - S2E3.fr.srt").is_file()
    assert desk.indexed(orbit) == (f"{_OTHER}/Saison 02", "S02E03 - S2E3.mkv", 2, 3)
    [owner] = desk.shelf.index.conn.execute(
        "SELECT s.item_id FROM media_file f JOIN media_release r ON r.id = f.release_id"
        " JOIN episode e ON e.id = r.episode_id JOIN season s ON s.id = e.season_id WHERE f.id = ?",
        (orbit,),
    ).fetchone()
    assert owner == harbour


def test_a_file_of_several_episodes_keeps_them_all(desk: Desk, orbit: int) -> None:
    """« E11-E12 » said to be « E03-E04 »: one name for both, one NFO root for each."""
    [item] = desk.shelf.index.conn.execute("SELECT id FROM media_item WHERE title = 'Orbit'").fetchone()
    double = desk.file(item, 1, 13, "S01E13-E14 - Double.mkv", last=14, folder=f"{_SHOW}/Saison 01")
    season = desk.shelf.root / _SHOW / "Saison 01"
    (season / "S01E13-E14 - Double.nfo").write_text(_NFO, encoding="utf-8")
    target = EpisodeTarget(1, 3, 4)

    desk.corrections.correct(desk.shelf.actor, double, target, seen=desk.preview(double, target).seen)

    text = (season / "S01E03-E04 - S1E3.nfo").read_text(encoding="utf-8")
    assert text.count("<episodedetails>") == 2 and "<episode>4</episode>" in text
    assert desk.waiting() == [("Orbit", 1, 12, 12)]


def test_a_companion_of_another_video_is_left_alone(desk: Desk, orbit: int) -> None:
    """« S01E12 - Wrong.bis.mkv » and its subtitle are not the companions of « S01E12 - Wrong.mkv »."""
    season = desk.shelf.root / _SHOW / "Saison 01"
    (season / "S01E12 - Wrong.bis.mkv").write_bytes(b"y")
    (season / "S01E12 - Wrong.bis.fr.srt").write_text("other")

    preview = desk.preview(orbit, EpisodeTarget(1, 5, 5))

    assert not any("bis" in before for before, _ in preview.renames)


def test_the_seeding_records_follow_the_file(desk: Desk, orbit: int) -> None:
    """What is recorded at the file's path is found at its new one, or a deletion would believe it owes nothing."""
    season = desk.shelf.root / _SHOW / "Saison 01"
    build_acquire_store(AcquireConfig(db_path=desk.acquire_db)).seed  # noqa: B018 — opens and migrates the store
    with sqlite3.connect(desk.acquire_db) as conn:
        conn.execute(
            "INSERT INTO seed_obligation (info_hash, source_tracker, min_seed_time_s, min_ratio, added_at,"
            " dispatched_path) VALUES ('ab', 't', 1, 1.0, 1, ?)",
            (str(season / "S01E12 - Wrong.mkv"),),
        )
    target = EpisodeTarget(1, 5, 5)

    desk.corrections.correct(desk.shelf.actor, orbit, target, seen=desk.preview(orbit, target).seen)

    with sqlite3.connect(desk.acquire_db) as conn:
        [path] = conn.execute("SELECT dispatched_path FROM seed_obligation").fetchone()
    assert path == str(season / "S01E05 - S1E5.mkv")


# --- what refuses it


def test_an_episode_the_catalogue_lacks_is_no_correction(desk: Desk, orbit: int) -> None:
    """The way out of a number the catalogue lacks is « it is right », never a name of our own."""
    assert desk.preview(orbit, EpisodeTarget(1, 11, 11)).block is CorrectionBlock.UNKNOWN_EPISODE


def test_an_episode_the_library_holds_is_never_taken(desk: Desk, orbit: int) -> None:
    """Held by the index, or by a file of the disk no scan has read yet: refused, and nothing moved."""
    before = desk.tree()

    assert desk.preview(orbit, EpisodeTarget(1, 1, 1)).block is CorrectionBlock.EPISODE_HELD
    (desk.shelf.root / _SHOW / "Saison 01" / "s01e07.mp4").write_bytes(b"new")
    assert desk.preview(orbit, EpisodeTarget(1, 7, 7)).block is CorrectionBlock.EPISODE_HELD
    assert desk.tree() == before | {f"{_SHOW}/Saison 01/s01e07.mp4"}


def test_a_name_somebody_bears_is_never_overwritten(desk: Desk, orbit: int) -> None:
    """A subtitle already under the new name, in another letter case, refuses the whole correction."""
    left = desk.shelf.root / _SHOW / "Saison 01" / "s01e05 - s1e5.FR.srt"
    left.write_text("somebody's")

    assert desk.preview(orbit, EpisodeTarget(1, 5, 5)).block is CorrectionBlock.NAME_TAKEN
    assert left.read_text() == "somebody's"


def test_a_name_taken_between_two_renames_puts_everything_back(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The names are looked for again right before each rename: what came meanwhile is kept, and so is the rest."""
    before = desk.tree()
    target = EpisodeTarget(1, 5, 5)
    seen = desk.preview(orbit, target).seen
    late = desk.shelf.root / _SHOW / "Saison 01" / "S01E05 - S1E5.nfo"
    real = os.rename
    renamed: list[str] = []

    def rename(old: Path, new: Path) -> None:
        """Rename, a stranger writing the last name after the first."""
        real(old, new)
        renamed.append(Path(new).name)
        if len(renamed) == 1:
            late.write_text("a stranger's")

    monkeypatch.setattr(episode_moves, "_renamex", None)
    monkeypatch.setattr(episode_moves.os, "rename", rename)

    refused = _refusal(lambda: desk.corrections.correct(desk.shelf.actor, orbit, target, seen=seen))

    assert refused == (RefusalCode.LIBRARY_CORRECTION_REFUSED, "name_taken")
    assert desk.tree() == before | {f"{_SHOW}/Saison 01/S01E05 - S1E5.nfo"}
    assert late.read_text() == "a stranger's"
    assert desk.corrections.lately(desk.shelf.actor) == ()
    assert desk.shelf.journal_details()[-1].startswith("failed: ")


def test_an_index_that_refuses_puts_everything_back(desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch) -> None:
    """The files, the NFO and the index say the same again, and the seeding records never moved."""
    before = desk.tree()
    target = EpisodeTarget(0, 1, 1)
    seen = desk.preview(orbit, target).seen

    def refuse(*_args: object) -> int:
        """An index that is locked for good."""
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr("personalscraper.app.library.episode_correction.follow_moves", refuse)

    refused = _refusal(lambda: desk.corrections.correct(desk.shelf.actor, orbit, target, seen=seen))

    assert refused == (RefusalCode.LIBRARY_CORRECTION_REFUSED, "failed")
    assert desk.tree() == before
    assert (desk.shelf.root / _SHOW / "Saison 01" / "S01E12 - Wrong.nfo").read_text(encoding="utf-8") == _NFO
    assert not (desk.shelf.root / _SHOW / "Saison 00").exists()


def test_what_could_not_be_put_back_is_said_and_its_undo_finishes(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A disk that fails for good in the middle: said broken, listed as stopped, and put back once it answers."""
    before = desk.tree()
    target = EpisodeTarget(1, 5, 5)
    seen = desk.preview(orbit, target).seen
    real = os.rename
    calls: list[int] = []

    def rename(old: Path, new: Path) -> None:
        """One rename, then a disk that refuses every other."""
        calls.append(1)
        if len(calls) > 1:
            raise OSError("I/O error")
        real(old, new)

    with monkeypatch.context() as broken:
        broken.setattr(episode_moves, "_renamex", None)
        broken.setattr(episode_moves.os, "rename", rename)
        with pytest.raises(AppInternalError):
            desk.corrections.correct(desk.shelf.actor, orbit, target, seen=seen)
    [stopped] = desk.corrections.lately(desk.shelf.actor)
    assert (stopped.whole, stopped.block) == (False, None)

    assert desk.corrections.undo(desk.shelf.actor, stopped.id).files == 1

    assert desk.tree() == before


def test_a_file_changed_since_the_preview_is_not_renamed(desk: Desk, orbit: int) -> None:
    """A companion that came after the names were shown: what was confirmed is no longer what would be done."""
    target = EpisodeTarget(1, 5, 5)
    seen = desk.preview(orbit, target).seen
    (desk.shelf.root / _SHOW / "Saison 01" / "S01E12 - Wrong.en.srt").write_text("new")

    refused = _refusal(lambda: desk.corrections.correct(desk.shelf.actor, orbit, target, seen=seen))

    assert refused == (RefusalCode.LIBRARY_FOLDERS_CHANGED, None)


def test_a_folder_somebody_holds_refuses_the_act(desk: Desk, orbit: int) -> None:
    """A dispatch into the show's folder: ``library.locked``, which the caller queues; nothing moved."""
    before = desk.tree()
    target = EpisodeTarget(1, 5, 5)
    seen = desk.preview(orbit, target).seen

    with library_folder_lock(desk.shelf.root / _SHOW, desk.shelf.data_dir, timeout=0):
        refused = _refusal(lambda: desk.corrections.correct(desk.shelf.actor, orbit, target, seen=seen, wait_s=0))

    assert refused[0] is RefusalCode.LIBRARY_LOCKED
    assert desk.tree() == before


def _torrent(content: str, *, save: str = "") -> TorrentItem:
    """A torrent of the client.

    Args:
        content: Where its content is.
        save: Its save directory.

    Returns:
        It.
    """
    return TorrentItem(
        hash="ab", name="x", size_bytes=1, progress=1.0, state="uploading", content_path=content, save_path=save
    )


def test_a_file_a_torrent_seeds_from_is_never_renamed(desk: Desk, orbit: int) -> None:
    """Its content over the file refuses, as one that does not say where, or a silent client; elsewhere it does not."""
    target = EpisodeTarget(1, 5, 5)
    show = desk.shelf.root / _SHOW
    desk.torrents = [_torrent("/downloads/elsewhere")]
    seen = desk.preview(orbit, target).seen
    assert seen

    desk.torrents = [_torrent(str(show))]
    assert desk.preview(orbit, target).block is CorrectionBlock.SEEDING
    refused = _refusal(lambda: desk.corrections.correct(desk.shelf.actor, orbit, target, seen=seen))
    assert refused == (RefusalCode.LIBRARY_CORRECTION_REFUSED, "seeding")

    desk.torrents = [_torrent("")]
    assert desk.preview(orbit, target).block is CorrectionBlock.SEEDING_UNKNOWN
    desk.torrents = [_torrent("", save="/downloads")]
    assert desk.preview(orbit, target).block is None
    desk.client_down = True
    assert desk.preview(orbit, target).block is CorrectionBlock.SEEDING_UNKNOWN
    assert (show / "Saison 01" / "S01E12 - Wrong.mkv").is_file()


def test_an_undo_refuses_what_changed_since(desk: Desk, orbit: int) -> None:
    """The old name taken, then the file replaced: each is said, and nothing is overwritten."""
    target = EpisodeTarget(1, 5, 5)
    done = desk.corrections.correct(desk.shelf.actor, orbit, target, seen=desk.preview(orbit, target).seen)
    season = desk.shelf.root / _SHOW / "Saison 01"
    (season / "S01E12 - Wrong.mkv").write_bytes(b"another")

    assert _refusal(lambda: desk.corrections.undo(desk.shelf.actor, done.id))[1] == "name_taken"
    assert (season / "S01E12 - Wrong.mkv").read_bytes() == b"another"

    (season / "S01E05 - S1E5.mkv").write_bytes(b"replaced since")
    [view] = desk.corrections.lately(desk.shelf.actor)
    assert view.block is CorrectionBlock.REPLACED


def test_a_link_is_never_followed(desk: Desk, orbit: int) -> None:
    """A season that is a link leads to files that are not this disk's."""
    season = desk.shelf.root / _SHOW / "Saison 01"
    elsewhere = desk.shelf.data_dir / "elsewhere"
    os.rename(season, elsewhere)
    season.symlink_to(elsewhere)

    assert desk.preview(orbit, EpisodeTarget(1, 5, 5)).block is CorrectionBlock.UNREADABLE


def test_a_disk_that_is_not_mounted_is_said(desk: Desk, orbit: int) -> None:
    """The file is still listed, and its correction waits for the disk."""
    desk.shelf.index.mount(1, None)

    assert desk.waiting() == [("Orbit", 1, 12, 12)]
    assert desk.preview(orbit, EpisodeTarget(1, 5, 5)).block is CorrectionBlock.DISK_UNREACHABLE


def test_a_row_long_gone_does_not_hold_the_new_name(desk: Desk, orbit: int) -> None:
    """The tombstone of a file deleted under the name to take leaves it to the file renamed."""
    [path_id] = desk.shelf.index.conn.execute("SELECT path_id FROM media_file WHERE id = ?", (orbit,)).fetchone()
    [release] = desk.shelf.index.conn.execute("SELECT MIN(release_id) FROM media_file").fetchone()
    desk.shelf.index._file(release, path_id, "S01E05 - S1E5.mkv", True)
    target = EpisodeTarget(1, 5, 5)

    desk.corrections.correct(desk.shelf.actor, orbit, target, seen=desk.preview(orbit, target).seen)

    assert desk.indexed(orbit)[1:] == ("S01E05 - S1E5.mkv", 1, 5)


def test_an_account_without_the_right_reads_and_renames_nothing(desk: Desk, orbit: int) -> None:
    """The queue, the preview and the acts ask ``library.rescrape``."""
    nobody = replace(desk.shelf.actor, role_kind=RoleKind.ORDINARY, role_rights=frozenset())

    with pytest.raises(AppForbidden):
        desk.queue.read(nobody)
    with pytest.raises(AppForbidden):
        desk.corrections.correct(nobody, orbit, EpisodeTarget(1, 5, 5), seen="")


# --- an act the process stopped in the middle of


class _Cut(BaseException):
    """The process is gone: nothing that would put anything back runs."""


def _cut(patch: pytest.MonkeyPatch, *, after: int) -> None:
    """Stop the process at a rename, as a kill or a power cut does.

    Args:
        patch: The patcher, undone when the process starts again.
        after: How many renames are done before.
    """
    real = os.rename
    calls: list[int] = []

    def rename(old: Path, new: Path) -> None:
        """Rename, until the cut."""
        if len(calls) == after:
            raise _Cut
        calls.append(1)
        real(old, new)

    patch.setattr(episode_moves, "_renamex", None)
    patch.setattr(episode_moves.os, "rename", rename)
    patch.setattr(episode_moves, "_put_back", _gone)


def _gone(*_args: object, **_named: object) -> NoReturn:
    """What a process that is gone does."""
    raise _Cut


def _corrected(desk: Desk, file_id: int) -> CorrectionDone:
    """Say the file is episode 5.

    Args:
        desk: The desk.
        file_id: The file.

    Returns:
        The correction.
    """
    target = EpisodeTarget(1, 5, 5)
    return desk.corrections.correct(desk.shelf.actor, file_id, target, seen=desk.preview(file_id, target).seen)


def _is_as_before(desk: Desk, file_id: int, before: set[str]) -> None:
    """Hold the disk, the NFO, the index and the queue to what they were before the correction.

    Args:
        desk: The desk.
        file_id: The file.
        before: The tree then.
    """
    assert desk.tree() == before
    assert (desk.shelf.root / _SHOW / "Saison 01" / "S01E12 - Wrong.nfo").read_text(encoding="utf-8") == _NFO
    assert desk.indexed(file_id) == (f"{_SHOW}/Saison 01", "S01E12 - Wrong.mkv", 1, 12)
    assert desk.waiting() == [("Orbit", 1, 12, 12)]
    assert desk.corrections.lately(desk.shelf.actor) == ()


@pytest.mark.parametrize("step", ["rename 0", "rename 1", "rename 2", "rename 3", "nfo", "index"])
def test_an_undo_cut_anywhere_is_taken_up_to_its_end(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    """Whatever was back already: listed as stopped, never as a file that changed, and finished by the next undo."""
    before = desk.tree()
    done = _corrected(desk, orbit)
    with monkeypatch.context() as cut:
        if step == "nfo":
            cut.setattr(episode_moves, "atomic_write_text", _gone)
        elif step == "index":
            cut.setattr("personalscraper.app.library.episode_correction.follow_moves", _gone)
        _cut(cut, after=int(step[-1]) if step.startswith("rename") else 9)
        with pytest.raises(_Cut):
            desk.corrections.undo(desk.shelf.actor, done.id)

    [stopped] = desk.corrections.lately(desk.shelf.actor)
    assert (stopped.whole, stopped.block) == (False, None)
    desk.corrections.undo(desk.shelf.actor, done.id)

    _is_as_before(desk, orbit, before)


def test_an_undo_the_disk_fails_is_listed_and_finished_once_it_answers(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two files back, then a disk that refuses everything, the way back included."""
    before = desk.tree()
    done = _corrected(desk, orbit)
    real = os.rename
    calls: list[int] = []

    def rename(old: Path, new: Path) -> None:
        """Two renames, then a disk that refuses every other."""
        calls.append(1)
        if len(calls) > 2:
            raise OSError("I/O error")
        real(old, new)

    with monkeypatch.context() as broken:
        broken.setattr(episode_moves, "_renamex", None)
        broken.setattr(episode_moves.os, "rename", rename)
        with pytest.raises(AppInternalError):
            desk.corrections.undo(desk.shelf.actor, done.id)
    [stopped] = desk.corrections.lately(desk.shelf.actor)
    assert (stopped.whole, stopped.block) == (False, None)

    desk.corrections.undo(desk.shelf.actor, done.id)

    _is_as_before(desk, orbit, before)


def test_an_undo_wholly_put_back_leaves_the_correction_whole(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The index refuses: every file is where the correction left it, which is whole again."""
    done = _corrected(desk, orbit)
    after = desk.tree()

    def refuse(*_args: object) -> int:
        """An index that is locked."""
        raise sqlite3.OperationalError("database is locked")

    with monkeypatch.context() as locked:
        locked.setattr("personalscraper.app.library.episode_correction.follow_moves", refuse)
        assert _refusal(lambda: desk.corrections.undo(desk.shelf.actor, done.id))[1] == "failed"

    assert desk.tree() == after
    [view] = desk.corrections.lately(desk.shelf.actor)
    assert (view.whole, view.block) == (True, None)


def _scanned(desk: Desk, orbit: int, *, size: int | None = None) -> None:
    """What a full scan writes of a correction cut after its first rename: a second row, the first one missed.

    Args:
        desk: The desk.
        orbit: The file's row.
        size: What the first row says of its size, when it is another file's.
    """
    conn = desk.shelf.index.conn
    stat = os.stat(desk.shelf.root / _SHOW / "Saison 01" / "S01E05 - S1E5.mkv")
    [item] = conn.execute("SELECT id FROM media_item WHERE title = 'Orbit'").fetchone()
    desk.shelf.index.episodes(item, 1, [5], folder=f"{_SHOW}/Saison 01")
    [made] = conn.execute("SELECT MAX(id) FROM media_file").fetchone()
    conn.execute(
        "UPDATE media_file SET filename = 'S01E05 - S1E5.mkv', size_bytes = ?, mtime_ns = ? WHERE id = ?",
        (stat.st_size, stat.st_mtime_ns, made),
    )
    conn.execute(
        "UPDATE media_file SET size_bytes = ?, mtime_ns = ?, miss_strikes = 1 WHERE id = ?",
        (stat.st_size if size is None else size, stat.st_mtime_ns, orbit),
    )


def test_a_correction_cut_then_scanned_is_undone(desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch) -> None:
    """The scan's second row for the very same file does not stand in the way: one row is left, at the old name."""
    before = desk.tree()
    target = EpisodeTarget(1, 5, 5)
    seen = desk.preview(orbit, target).seen
    with monkeypatch.context() as cut:
        _cut(cut, after=1)
        with pytest.raises(_Cut):
            desk.corrections.correct(desk.shelf.actor, orbit, target, seen=seen)
    assert desk.preview(orbit, target).block == "stopped", "it sends to the undo, never to a scan"
    _scanned(desk, orbit)
    [stopped] = desk.corrections.lately(desk.shelf.actor)

    desk.corrections.undo(desk.shelf.actor, stopped.id)

    _is_as_before(desk, orbit, before)
    rows = desk.shelf.index.conn.execute(
        "SELECT id, miss_strikes FROM media_file WHERE filename <> 'S01E01 - S1E1.mkv' AND deleted_at IS NULL"
    ).fetchall()
    assert [tuple(row) for row in rows] == [(orbit, 0)]


def test_the_row_of_another_file_is_never_taken_over(desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch) -> None:
    """A live row at the old name that is not this file's: refused, and its row stays."""
    target = EpisodeTarget(1, 5, 5)
    seen = desk.preview(orbit, target).seen
    with monkeypatch.context() as cut:
        _cut(cut, after=1)
        with pytest.raises(_Cut):
            desk.corrections.correct(desk.shelf.actor, orbit, target, seen=seen)
    _scanned(desk, orbit, size=77)
    after = desk.tree()
    [stopped] = desk.corrections.lately(desk.shelf.actor)

    assert _refusal(lambda: desk.corrections.undo(desk.shelf.actor, stopped.id))[1] == "failed"

    assert desk.tree() == after
    assert desk.indexed(orbit)[1] == "S01E12 - Wrong.mkv"


def test_a_stopped_correction_is_listed_whatever_its_age(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A whole one leaves the list after its thirty days; one stopped in the middle stays until it is undone."""
    done = _corrected(desk, orbit)
    monkeypatch.setattr(desk.corrections, "_clock", lambda: time.time() + 40 * 24 * 3600.0)
    assert desk.corrections.lately(desk.shelf.actor) == ()
    with monkeypatch.context() as cut:
        _cut(cut, after=1)
        with pytest.raises(_Cut):
            desk.corrections.undo(desk.shelf.actor, done.id)

    [stopped] = desk.corrections.lately(desk.shelf.actor)

    assert (stopped.id, stopped.whole) == (done.id, False)


# --- what an undo and a preview look at besides


def test_a_companion_that_came_since_follows_the_undo(desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch) -> None:
    """A subtitle fetched for the corrected file is still its own once it is back, a cut in the middle included."""
    before = desk.tree()
    done = _corrected(desk, orbit)
    season = desk.shelf.root / _SHOW / "Saison 01"
    (season / "S01E05 - S1E5.en.srt").write_text("english")

    with monkeypatch.context() as cut:
        _cut(cut, after=1)
        with pytest.raises(_Cut):
            desk.corrections.undo(desk.shelf.actor, done.id)
    desk.corrections.undo(desk.shelf.actor, done.id)

    _is_as_before(desk, orbit, before | {f"{_SHOW}/Saison 01/S01E12 - Wrong.en.srt"})


def test_an_undo_never_doubles_an_episode_that_came_since(desk: Desk, orbit: int) -> None:
    """The old number has a file of its own now, under another name: refused, and nothing moved."""
    done = _corrected(desk, orbit)
    (desk.shelf.root / _SHOW / "Saison 01" / "S01E12 - The real one.mkv").write_bytes(b"real")
    after = desk.tree()

    [view] = desk.corrections.lately(desk.shelf.actor)
    assert view.block is CorrectionBlock.EPISODE_HELD
    assert _refusal(lambda: desk.corrections.undo(desk.shelf.actor, done.id))[1] == "episode_held"
    assert desk.tree() == after


@pytest.mark.parametrize("exclusive", [True, False])
def test_a_name_born_after_the_last_look_is_not_overwritten(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch, exclusive: bool
) -> None:
    """The disk itself refuses the name where it can; elsewhere the look right before the rename does."""
    if exclusive and episode_moves._renamex is None:
        pytest.skip("this system has no exclusive rename")
    before = desk.tree()
    target = EpisodeTarget(1, 5, 5)
    seen = desk.preview(orbit, target).seen
    late = desk.shelf.root / _SHOW / "Saison 01" / "S01E05 - S1E5.mkv"
    looked = episode_moves.taken
    if not exclusive:
        monkeypatch.setattr(episode_moves, "_renamex", None)

    def look(place: Path, *, but: Path | None = None) -> bool:
        """Say the name is free, then lose the race; without the disk's refusal the look comes after the birth."""
        born = looked(place, but=but)
        late.write_bytes(b"born")
        return born if exclusive else looked(place, but=but)

    monkeypatch.setattr(episode_moves, "taken", look)

    refused = _refusal(lambda: desk.corrections.correct(desk.shelf.actor, orbit, target, seen=seen))

    assert refused[1] == "name_taken"
    assert late.read_bytes() == b"born"
    assert desk.tree() == before | {f"{_SHOW}/Saison 01/S01E05 - S1E5.mkv"}


def test_a_scan_of_the_library_holds_the_correction_back(desk: Desk, orbit: int) -> None:
    """The index has one writer: the act waits its turn rather than leave the scan a row of a name that is gone."""
    before = desk.tree()
    target = EpisodeTarget(1, 5, 5)
    seen = desk.preview(orbit, target).seen

    with indexer_lock(desk.shelf.index.path):
        refused = _refusal(lambda: desk.corrections.correct(desk.shelf.actor, orbit, target, seen=seen, wait_s=0))

    assert refused[0] is RefusalCode.LIBRARY_LOCKED
    assert desk.tree() == before
    assert desk.corrections.lately(desk.shelf.actor) == ()


def test_a_folder_that_names_another_show_is_left_alone(desk: Desk, orbit: int) -> None:
    """Its own NFO says it is not the show the index files it under: nothing is written into it."""
    _harbour(desk)
    (desk.shelf.root / _OTHER / "tvshow.nfo").write_text(
        "<tvshow><title>Lantern</title><uniqueid type='tvdb' default='true'>909</uniqueid></tvshow>"
    )

    assert desk.preview(orbit, EpisodeTarget(2, 3, 3, ("tvdb", "502"))).block == "other_medium"


def test_an_nfo_in_capitals_is_rewritten_too(desk: Desk, orbit: int) -> None:
    """« .NFO » is an NFO: left as it was, it would say the other episode."""
    season = desk.shelf.root / _SHOW / "Saison 01"
    os.rename(season / "S01E12 - Wrong.nfo", season / "moving")
    os.rename(season / "moving", season / "S01E12 - Wrong.NFO")

    assert desk.preview(orbit, EpisodeTarget(1, 5, 5)).rewrites_nfo
    done = _corrected(desk, orbit)
    assert "<episode>5</episode>" in (season / "S01E05 - S1E5.NFO").read_text(encoding="utf-8")

    desk.corrections.undo(desk.shelf.actor, done.id)
    assert (season / "S01E12 - Wrong.NFO").read_text(encoding="utf-8") == _NFO


def test_companions_under_another_name_go_with_their_episode(desk: Desk, orbit: int) -> None:
    """Named after the episode alone, or after its title: taken along, and put back under their own names."""
    season = desk.shelf.root / _SHOW / "Saison 01"
    (season / "S01E12.srt").write_text("plain")
    (season / "Orbit S01E12 Wrong.en.srt").write_text("english")
    (season / "S01E12 - Other.de.srt").write_text("of another title")
    (season / "S01E12.nfo").write_text(_NFO, encoding="utf-8")
    before = desk.tree()

    preview = desk.preview(orbit, EpisodeTarget(1, 5, 5))
    assert ("S01E12.srt", "S01E05 - S1E5.srt") in preview.renames
    assert ("Orbit S01E12 Wrong.en.srt", "S01E05 - S1E5.en.srt") in preview.renames
    assert preview.left == ("S01E12 - Other.de.srt", "S01E12.nfo"), "another title, or a second NFO: said, and stays"
    done = _corrected(desk, orbit)
    assert (season / "S01E12.nfo").is_file()
    desk.corrections.undo(desk.shelf.actor, done.id)

    _is_as_before(desk, orbit, before)


def test_a_companion_two_videos_may_claim_is_said_and_stays(desk: Desk, orbit: int) -> None:
    """Two videos of episode 12: whose « S01E12.srt » is cannot be told."""
    season = desk.shelf.root / _SHOW / "Saison 01"
    (season / "S01E12 - Other cut.mkv").write_bytes(b"cut")
    (season / "S01E12.srt").write_text("plain")

    preview = desk.preview(orbit, EpisodeTarget(1, 5, 5))

    assert preview.left == ("S01E12.srt",)
    assert "S01E12.srt" not in {before for before, _ in preview.renames}


@pytest.mark.parametrize("silent", [False, True])
def test_the_old_nfo_is_kept_until_it_is_seen_back(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch, silent: bool
) -> None:
    """A correction that fails, then an NFO that cannot be written back, or was not: its text is not dropped."""
    before = desk.tree()
    target = EpisodeTarget(1, 5, 5)
    seen = desk.preview(orbit, target).seen
    real = episode_moves.atomic_write_text

    def write(path: Path, text: str) -> None:
        """Write the new NFO; the old one is refused, or lost without a word."""
        if text != _NFO:
            real(path, text)
        elif not silent:
            raise OSError("I/O error")

    def refuse(*_args: object) -> int:
        """An index that is locked."""
        raise sqlite3.OperationalError("database is locked")

    with monkeypatch.context() as broken:
        broken.setattr(episode_moves, "atomic_write_text", write)
        broken.setattr("personalscraper.app.library.episode_correction.follow_moves", refuse)
        with pytest.raises(AppInternalError):
            desk.corrections.correct(desk.shelf.actor, orbit, target, seen=seen)
    [stopped] = desk.corrections.lately(desk.shelf.actor)

    desk.corrections.undo(desk.shelf.actor, stopped.id)

    _is_as_before(desk, orbit, before)


def test_a_name_the_disk_cannot_hold_is_refused_at_the_preview(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The limit is counted in bytes, the longest companion's tail included."""
    stem = "S01E05 - " + "é" * 120
    monkeypatch.setattr("personalscraper.app.library.episode_correction.episode_file_stem", lambda *_args: stem)

    assert desk.preview(orbit, EpisodeTarget(1, 5, 5)).block == "name_too_long"


def test_the_queue_says_when_the_catalogue_was_read(desk: Desk, orbit: int) -> None:
    """An episode aired since is not unknown: the reader sees how old the comparison is."""
    with sqlite3.connect(desk.acquire_db) as conn:
        [fetched] = conn.execute("SELECT fetched_at FROM catalogue_show WHERE provider_id = '501'").fetchone()

    [show] = desk.queue.read(desk.shelf.actor).shows

    assert show.read_at == fetched


# --- a disk that spells names its own way (HFS+ lists every name decomposed)

_ACCENTED = "Été à l'île"


def _decomposed(text: str) -> str:
    """The spelling HFS+ lists a name in.

    Args:
        text: The name.

    Returns:
        It, decomposed.
    """
    return unicodedata.normalize("NFD", text)


@pytest.fixture
def hfs(desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch) -> int:
    """The show on a disk that keeps names decomposed, and an accented title for episode 5.

    Args:
        desk: The desk.
        orbit: The file of episode 12.
        monkeypatch: The patcher.

    Returns:
        The file of episode 12.
    """
    probe = desk.shelf.data_dir / "é"
    probe.write_bytes(b"")
    if not (desk.shelf.data_dir / _decomposed("é")).exists():
        pytest.skip("this file system tells the two spellings of a name apart: no library disk does")
    with sqlite3.connect(desk.acquire_db) as conn:
        conn.execute("UPDATE catalogue_episode SET title = ? WHERE season = 1 AND episode = 5", (_ACCENTED,))
    real = os.rename

    def rename(old: Path, new: Path) -> None:
        """Rename, the new name kept decomposed."""
        real(old, Path(new).with_name(_decomposed(Path(new).name)))

    monkeypatch.setattr(episode_moves, "_renamex", None)
    monkeypatch.setattr(episode_moves.os, "rename", rename)
    return orbit


def test_the_undo_knows_the_video_the_disk_spells_its_own_way(desk: Desk, hfs: int) -> None:
    """Corrected to an accented title: it is no rival of itself, its companions are its own, and it is undone."""
    before = desk.tree()
    done = _corrected(desk, hfs)
    names = os.listdir(desk.shelf.root / _SHOW / "Saison 01")
    [listed] = [name for name in names if name.startswith("S01E05") and name.endswith(".mkv")]
    assert desk.indexed(hfs)[1] == listed, "a scan would take another spelling for another file"
    [view] = desk.corrections.lately(desk.shelf.actor)
    assert (view.whole, view.block) == (True, None)

    assert desk.corrections.undo(desk.shelf.actor, done.id).files == 4

    _is_as_before(desk, hfs, before)


@pytest.mark.parametrize("undoing", [False, True])
def test_an_act_cut_on_such_a_disk_is_taken_up(
    desk: Desk, hfs: int, monkeypatch: pytest.MonkeyPatch, undoing: bool
) -> None:
    """The correction, or its undo, stopped after two renames."""
    before = desk.tree()
    target = EpisodeTarget(1, 5, 5)
    if undoing:
        _corrected(desk, hfs)
    seen = "" if undoing else desk.preview(hfs, target).seen
    with monkeypatch.context() as cut:
        _cut(cut, after=2)
        with pytest.raises(_Cut):
            if undoing:
                desk.corrections.undo(desk.shelf.actor, desk.corrections.lately(desk.shelf.actor)[0].id)
            else:
                desk.corrections.correct(desk.shelf.actor, hfs, target, seen=seen)
    [stopped] = desk.corrections.lately(desk.shelf.actor)
    assert (stopped.whole, stopped.block) == (False, None)

    desk.corrections.undo(desk.shelf.actor, stopped.id)

    _is_as_before(desk, hfs, before)


def test_names_are_compared_in_one_spelling(tmp_path: Path) -> None:
    """A folder listed decomposed, asked composed: the video is itself, its companions its own, its name its own."""
    video = tmp_path / f"S01E05 - {_ACCENTED}.mkv"
    for tail in (".mkv", ".fr.srt"):
        (tmp_path / _decomposed(f"S01E05 - {_ACCENTED}{tail}")).write_bytes(b"x")
    (tmp_path / "S01E05.srt").write_bytes(b"x")

    found = episode_moves.companions_of(video)

    assert found == [_decomposed(f"S01E05 - {_ACCENTED}.fr.srt")]
    assert episode_moves.strays_of(video, [f"S01E05 - {_ACCENTED}.fr.srt"]) == ({"S01E05.srt": ".srt"}, [])
    assert not episode_moves.taken(video, but=video)
    assert episode_moves.taken(video, but=tmp_path / "S01E05.srt")
    places = [PurePosixPath(_decomposed(f"S01E05 - {_ACCENTED}.nfo"))]
    assert episode_moves.nfo_of(PurePosixPath(video.name), places) == places[0]


# --- the former NFO, whatever became of the new one


def test_an_nfo_under_another_name_says_again_what_it_said(desk: Desk, orbit: int) -> None:
    """« S01E12.nfo » is the episode's NFO: corrected with it, and its text put back by the undo."""
    season = desk.shelf.root / _SHOW / "Saison 01"
    os.rename(season / "S01E12 - Wrong.nfo", season / "S01E12.nfo")
    before = desk.tree()
    done = _corrected(desk, orbit)
    assert "<episode>5</episode>" in (season / "S01E05 - S1E5.nfo").read_text(encoding="utf-8")

    desk.corrections.undo(desk.shelf.actor, done.id)

    assert desk.tree() == before
    assert (season / "S01E12.nfo").read_text(encoding="utf-8") == _NFO


def test_an_nfo_gone_since_is_written_back(desk: Desk, orbit: int) -> None:
    """The corrected NFO was deleted: the undo writes the former one at its place."""
    before = desk.tree()
    done = _corrected(desk, orbit)
    (desk.shelf.root / _SHOW / "Saison 01" / "S01E05 - S1E5.nfo").unlink()

    desk.corrections.undo(desk.shelf.actor, done.id)

    _is_as_before(desk, orbit, before)


def test_an_nfo_written_back_is_taken_away_when_the_undo_fails(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The index refuses: everything is where the correction had it, without the NFO the undo had written."""
    done = _corrected(desk, orbit)
    season = desk.shelf.root / _SHOW / "Saison 01"
    (season / "S01E05 - S1E5.nfo").unlink()
    after = desk.tree()

    def refuse(*_args: object) -> int:
        """An index that is locked."""
        raise sqlite3.OperationalError("database is locked")

    with monkeypatch.context() as locked:
        locked.setattr("personalscraper.app.library.episode_correction.follow_moves", refuse)
        assert _refusal(lambda: desk.corrections.undo(desk.shelf.actor, done.id))[1] == "failed"
    assert desk.tree() == after

    (season / "S01E12 - Wrong.nfo").write_text("somebody's")
    assert _refusal(lambda: desk.corrections.undo(desk.shelf.actor, done.id))[1] == "name_taken"
    assert (season / "S01E12 - Wrong.nfo").read_text() == "somebody's"


# --- what a person finds again


def test_every_correction_of_the_thirty_days_keeps_its_undo(desk: Desk, orbit: int) -> None:
    """However many came after it, the first one is still listed, and can be undone."""
    done = _corrected(desk, orbit)
    first = desk.store.off_catalogue.correction(done.id)
    assert first is not None
    for _ in range(45):
        desk.store.off_catalogue.done(desk.store.off_catalogue.begin(first), time.time())

    listed = desk.corrections.lately(desk.shelf.actor)

    assert len(listed) == 46
    assert (listed[-1].id, listed[-1].block) == (done.id, None)


def test_a_corrected_file_leads_to_the_show_it_is_filed_under(desk: Desk, orbit: int) -> None:
    """Its show now, by the catalogue's own id."""
    _harbour(desk)
    target = EpisodeTarget(2, 3, 3, ("tvdb", "502"))
    desk.corrections.correct(desk.shelf.actor, orbit, target, seen=desk.preview(orbit, target).seen)

    [view] = desk.corrections.lately(desk.shelf.actor)

    assert (view.new_title, view.show) == ("Harbour", ("tvdb", "502"))


def test_what_was_said_right_is_listed_and_so_is_how_many_are_not_compared(desk: Desk, orbit: int) -> None:
    """A show with no catalogue read is counted, never passed over in silence; an accepted file can be found again."""
    unfetched = desk.shelf.index.item("Unfetched", kind="show", tvdb="777")
    desk.file(unfetched, 9, 99, "S09E99 - A.mkv", folder="series/Unfetched/Saison 09")
    desk.queue.accept(desk.shelf.actor, {_shown()}, accepted=True)

    queue = desk.queue.read(desk.shelf.actor)

    assert (queue.shows, queue.uncompared) == ((), 1)
    [show] = queue.accepted
    assert (show.title, [one.file.file_id for one in show.files]) == ("Orbit", [orbit])


# --- whose a file is


@pytest.mark.parametrize("suffix", ["divx", "ogm", "iso", "mk3d", "asf", "f4v", "rm", "mxf", "strm", "mkv.part", "txt"])
def test_only_a_known_kind_of_companion_goes_along(desk: Desk, orbit: int, suffix: str) -> None:
    """Another video of the number, whatever its extension, and a file of no known kind: named, and left alone."""
    season = desk.shelf.root / _SHOW / "Saison 01"
    other = f"S01E12 - True.{suffix}"
    (season / other).write_bytes(b"another video")

    preview = desk.preview(orbit, EpisodeTarget(1, 5, 5))
    assert other not in {before for before, _ in preview.renames}
    assert preview.left == (other,)
    _corrected(desk, orbit)

    assert (season / other).read_bytes() == b"another video"


@pytest.mark.parametrize("suffix", ["divx", "iso", "mkv.part"])
def test_a_video_of_the_very_name_under_any_extension_refuses(desk: Desk, orbit: int, suffix: str) -> None:
    """Whose the subtitles are cannot be told."""
    (desk.shelf.root / _SHOW / "Saison 01" / f"S01E12 - Wrong.{suffix}").write_bytes(b"another")

    assert desk.preview(orbit, EpisodeTarget(1, 5, 5)).block == "shared_name"


def test_a_file_of_no_known_kind_under_the_very_name_is_said(desk: Desk, orbit: int) -> None:
    """« .txt » is no companion: it stays, and the preview says so."""
    (desk.shelf.root / _SHOW / "Saison 01" / "S01E12 - Wrong.txt").write_text("notes")

    assert desk.preview(orbit, EpisodeTarget(1, 5, 5)).left == ("S01E12 - Wrong.txt",)


@pytest.mark.parametrize("name", ["S01E12-S01E13 - True.mkv", "S01E12E14 - True.mkv", "S01E11 & E13 - True.mkv"])
def test_a_video_whose_episodes_cannot_be_read_claims_its_number(desk: Desk, orbit: int, name: str) -> None:
    """It may be the one « S01E12.srt » goes with, and it may hold the episode a file is said to be."""
    season = desk.shelf.root / _SHOW / "Saison 01"
    (season / name).write_bytes(b"several")
    (season / "S01E12.srt").write_text("plain")

    assert desk.preview(orbit, EpisodeTarget(1, 5, 5)).left == ("S01E12.srt",)
    (season / name).rename(season / name.replace("E12", "E05").replace("E11", "E04"))
    assert desk.preview(orbit, EpisodeTarget(1, 5, 5)).block == "episode_held"


def test_a_video_of_an_extension_the_pipeline_ignores_holds_its_episode(desk: Desk, orbit: int) -> None:
    """« S01E05.iso » is episode 5, whether a scan reads it or not."""
    (desk.shelf.root / _SHOW / "Saison 01" / "S01E05 - Five.iso").write_bytes(b"disc")

    assert desk.preview(orbit, EpisodeTarget(1, 5, 5)).block == "episode_held"


def test_what_macos_writes_beside_a_file_is_no_video(desk: Desk, orbit: int) -> None:
    """« ._ » files hold attributes: they claim no subtitle, hold no episode, and are not renamed."""
    season = desk.shelf.root / _SHOW / "Saison 01"
    for name in ("._S01E12 - Wrong.mkv", "._S01E12 - True.mkv", "._S01E05 - S1E5.mkv", "._S01E12 - Wrong.fr.srt"):
        (season / name).write_bytes(b"attributes")
    (season / "S01E12.srt").write_text("plain")

    preview = desk.preview(orbit, EpisodeTarget(1, 5, 5))

    assert (preview.block, preview.left) == (None, ())
    assert ("S01E12.srt", "S01E05 - S1E5.srt") in preview.renames
    assert not any(before.startswith("._") for before, _ in preview.renames)


@pytest.mark.parametrize(
    ("nfo", "doubt"),
    [
        ("<tvshow><title>Lantern</title></tvshow>", ("other_title", "Lantern")),
        ("<tvshow><title>Lantern</title><uniqueid type='imdb'>tt1</uniqueid></tvshow>", ("other_title", "Lantern")),
        ("<tvshow><title>Lantern</title><uniqueid type='tvdb' default='true'>502</uniqueid></tvshow>", (None, None)),
        ("<tvshow><title>HARBOUR</title></tvshow>", (None, None)),
        ("<tvshow><title>Harb", ("unreadable", None)),
        (None, (None, None)),
    ],
)
def test_a_folder_whose_nfo_leaves_a_doubt_is_said_and_not_refused(
    desk: Desk, orbit: int, nfo: str | None, doubt: tuple[str | None, str | None]
) -> None:
    """Its NFO names another title and no id that decides, or cannot be read: the preview says so."""
    _harbour(desk)
    if nfo is not None:
        (desk.shelf.root / _OTHER / "tvshow.nfo").write_text(nfo)

    preview = desk.preview(orbit, EpisodeTarget(2, 3, 3, ("tvdb", "502")))

    assert (preview.block, (preview.folder_doubt, preview.folder_nfo_title)) == (None, doubt)


# --- a stopped act nothing can put back


def _stopped(desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch) -> int:
    """Stop a correction after its first rename, as a machine that goes down does.

    Args:
        desk: The desk.
        orbit: The file.
        monkeypatch: Pytest's patcher.

    Returns:
        The correction.
    """
    real = episode_moves._rename
    calls: list[int] = []

    def rename(source: Path, dest: Path) -> None:
        """One rename, then nothing works."""
        calls.append(1)
        if len(calls) > 1:
            raise OSError("I/O error")
        real(source, dest)

    with monkeypatch.context() as down:
        down.setattr(episode_moves, "_rename", rename)
        with pytest.raises(AppInternalError):
            _corrected(desk, orbit)
    [stopped] = desk.corrections.lately(desk.shelf.actor)
    return stopped.id


def test_a_stopped_act_whose_video_was_replaced_can_be_closed(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The undo refuses for ever: the person is told where each file is, closes it, and the name is free again."""
    stopped = _stopped(desk, orbit, monkeypatch)
    season = desk.shelf.root / _SHOW / "Saison 01"
    (season / "S01E05 - S1E5.mkv").unlink()
    (season / "S01E12 - Wrong.mkv").write_bytes(b"x")
    assert desk.preview(orbit, EpisodeTarget(1, 6, 6)).block == "stopped"
    (season / "S01E12 - Wrong.mkv").rename(season / "S01E05 - S1E5.mkv")
    os.utime(season / "S01E05 - S1E5.mkv", (1, 1))
    [view] = desk.corrections.lately(desk.shelf.actor)
    assert (view.whole, view.block) == (False, "replaced")
    folder = f"{_SHOW}/Saison 01"
    assert view.stays == (
        f"{folder}/S01E05 - S1E5.mkv",
        f"{folder}/S01E12 - Wrong-thumb.jpg",
        f"{folder}/S01E12 - Wrong.fr.srt",
        f"{folder}/S01E12 - Wrong.nfo",
    )
    before = desk.tree()

    desk.corrections.dismiss(desk.shelf.actor, stopped)

    assert (desk.tree(), desk.corrections.lately(desk.shelf.actor)) == (before, ())
    (season / "S01E05 - S1E5.mkv").rename(season / "S01E12 - Wrong.mkv")
    assert desk.preview(orbit, EpisodeTarget(1, 6, 6)).block is None
    with pytest.raises(AppNotFound):
        desk.corrections.dismiss(desk.shelf.actor, stopped)


def test_the_seeding_records_say_where_a_closed_act_left_the_files(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cut came before they followed: closing tells them, so that the protection names the file that is there."""
    old = desk.shelf.root / _SHOW / "Saison 01" / "S01E12 - Wrong.mkv"
    moved: list[tuple[Path, Path]] = []
    stopped = _stopped(desk, orbit, monkeypatch)

    @contextmanager
    def moving(_seed: object, was: Path, now: Path) -> Iterator[None]:
        """Note what is pointed elsewhere."""
        moved.append((was, now))
        yield

    monkeypatch.setattr("personalscraper.acquire.store._SeedSubStore.moving_filed", moving)
    desk.corrections.dismiss(desk.shelf.actor, stopped)

    assert moved == [(old, old.with_name("S01E05 - S1E5.mkv"))]


def test_a_whole_correction_or_one_under_way_is_not_closed(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A whole one has nothing to close; one whose files are being renamed holds the index's lock."""
    whole = _corrected(desk, orbit)
    assert _refusal(lambda: desk.corrections.dismiss(desk.shelf.actor, whole.id))[0] is (
        RefusalCode.LIBRARY_FOLDERS_CHANGED
    )
    desk.corrections.undo(desk.shelf.actor, whole.id)
    stopped = _stopped(desk, orbit, monkeypatch)
    with indexer_lock(desk.shelf.index.path):
        refused = _refusal(lambda: desk.corrections.dismiss(desk.shelf.actor, stopped, wait_s=0))
    assert refused[0] is RefusalCode.LIBRARY_LOCKED
    assert [one.id for one in desk.corrections.lately(desk.shelf.actor)] == [stopped]


# --- the protections, each held to refuse


@pytest.mark.parametrize("undoing", [False, True])
def test_a_folder_outside_the_sandbox_is_never_touched(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch, undoing: bool
) -> None:
    """A sandbox whose roots do not hold the folder: neither a correction nor its undo renames anything."""
    done = _corrected(desk, orbit) if undoing else None
    target = EpisodeTarget(1, 5, 5)
    seen = "" if undoing else desk.preview(orbit, target).seen
    before = desk.tree()
    _sandboxed(desk.shelf, monkeypatch, "staging")
    for marker in desk.shelf.root.glob(".*"):
        marker.unlink()

    refused = _refusal(
        lambda: (
            desk.corrections.correct(desk.shelf.actor, orbit, target, seen=seen)
            if done is None
            else desk.corrections.undo(desk.shelf.actor, done.id)
        )
    )

    assert refused == (RefusalCode.LIBRARY_CORRECTION_REFUSED, "outside_sandbox")
    assert desk.tree() == before


def test_a_corrected_file_a_torrent_seeds_from_is_not_put_back(desk: Desk, orbit: int) -> None:
    """The undo asks the client too: a torrent over the file, then a silent client, refuse it."""
    done = _corrected(desk, orbit)
    after = desk.tree()

    desk.torrents = [_torrent(str(desk.shelf.root / _SHOW / "Saison 01" / "S01E05 - S1E5.mkv"))]
    assert _refusal(lambda: desk.corrections.undo(desk.shelf.actor, done.id))[1] == "seeding"
    desk.client_down = True
    assert _refusal(lambda: desk.corrections.undo(desk.shelf.actor, done.id))[1] == "seeding_unknown"

    assert desk.tree() == after
    [view] = desk.corrections.lately(desk.shelf.actor)
    assert view.whole, "refused before anything: it is not said stopped"


def test_a_scan_of_the_library_holds_the_undo_back(desk: Desk, orbit: int) -> None:
    """The index has one writer at the undo too."""
    done = _corrected(desk, orbit)
    after = desk.tree()

    with indexer_lock(desk.shelf.index.path):
        refused = _refusal(lambda: desk.corrections.undo(desk.shelf.actor, done.id, wait_s=0))

    assert refused[0] is RefusalCode.LIBRARY_LOCKED
    assert desk.tree() == after


@pytest.mark.parametrize("undoing", [False, True])
def test_the_folder_of_the_other_show_is_held_too(desk: Desk, orbit: int, undoing: bool) -> None:
    """A dispatch into the show the file goes to, or comes back from, holds the act back."""
    _harbour(desk)
    target = EpisodeTarget(2, 3, 3, ("tvdb", "502"))
    seen = desk.preview(orbit, target).seen
    done = desk.corrections.correct(desk.shelf.actor, orbit, target, seen=seen) if undoing else None
    before = desk.tree()

    with library_folder_lock(desk.shelf.root / _OTHER, desk.shelf.data_dir, timeout=0):
        refused = _refusal(
            lambda: (
                desk.corrections.correct(desk.shelf.actor, orbit, target, seen=seen, wait_s=0)
                if done is None
                else desk.corrections.undo(desk.shelf.actor, done.id, wait_s=0)
            )
        )

    assert refused[0] is RefusalCode.LIBRARY_LOCKED
    assert desk.tree() == before


def test_what_was_confirmed_is_compared_again_once_the_folders_are_held(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A file written while the locks were awaited: the names shown are no longer what would be done."""
    target = EpisodeTarget(1, 5, 5)
    seen = desk.preview(orbit, target).seen
    late = desk.shelf.root / _SHOW / "Saison 01" / "S01E12 - Wrong.en.srt"
    hold = desk.shelf.deletion._hold

    def held(*args: Any, **named: Any) -> None:
        """Take the locks, a dispatch having filed a subtitle right before it gave them back."""
        late.write_text("filed meanwhile")
        hold(*args, **named)

    monkeypatch.setattr(desk.shelf.deletion, "_hold", held)
    refused = _refusal(lambda: desk.corrections.correct(desk.shelf.actor, orbit, target, seen=seen))

    assert refused == (RefusalCode.LIBRARY_FOLDERS_CHANGED, None)
    assert (desk.shelf.root / _SHOW / "Saison 01" / "S01E12 - Wrong.mkv").is_file()
