"""The episodes the catalogue does not know: listed, said right for good, or renamed as what they are, and undone.

Temporary folders, a temporary index, the real ``app.db`` and ``acquire.db`` in a temporary directory, a fake Plex.
"""

from __future__ import annotations

import os
import sqlite3
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path

import pytest

from personalscraper.acquire.catalogue import CatalogueStore
from personalscraper.acquire.store import build_acquire_store
from personalscraper.api.torrent._base import TorrentItem
from personalscraper.app.accounts.actor import RoleKind
from personalscraper.app.errors import AppConflict, AppForbidden, AppInternalError, AppNotFound, RefusalCode
from personalscraper.app.library import episode_moves
from personalscraper.app.library.episode_correction import (
    CorrectionBlock,
    CorrectionPreview,
    EpisodeCorrections,
    EpisodeTarget,
)
from personalscraper.app.library.off_catalogue import OffCatalogue
from personalscraper.app.store.off_catalogue_repository import AcceptedEpisode
from personalscraper.app.store.store import AppStore
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.filing_port import FiledRecords
from personalscraper.indexer.destructive_journal import AppDestructionJournal
from personalscraper.indexer.events import LibraryEpisodesCorrected
from personalscraper.indexer.library_view import LibraryIndex
from personalscraper.lock import library_folder_lock
from tests.unit.app.library.test_delete_media import Shelf, shelf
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
            for show in self.queue.read(self.shelf.actor)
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
    [show] = desk.queue.read(desk.shelf.actor)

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
    said = {AcceptedEpisode("tvdb", "501", 1, 12, 12)}

    assert desk.queue.accept(desk.shelf.actor, said, accepted=True) == 1
    assert desk.waiting() == []
    desk.shelf.index.conn.execute("UPDATE media_file SET id = 9000 WHERE id = ?", (orbit,))
    assert desk.waiting() == []

    assert desk.queue.accept(desk.shelf.actor, said, accepted=False) == 1
    assert desk.waiting() == [("Orbit", 1, 12, 12)]
    assert desk.said == [1, 1]


def test_only_what_waits_is_said_right(desk: Desk, orbit: int) -> None:
    """An episode nobody asks about is not written, and an answer about nothing is refused."""
    unknown = AcceptedEpisode("tvdb", "501", 1, 44, 44)
    waits = AcceptedEpisode("tvdb", "501", 1, 12, 12)

    assert desk.queue.accept(desk.shelf.actor, {unknown, waits}, accepted=True) == 1
    with pytest.raises(AppNotFound):
        desk.queue.accept(desk.shelf.actor, {unknown}, accepted=True)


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

    with library_folder_lock(desk.shelf.root / _SHOW, desk.shelf.data_dir):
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
    assert view.block is CorrectionBlock.FILE_CHANGED


def test_a_link_is_never_followed(desk: Desk, orbit: int) -> None:
    """A season that is a link leads to files that are not this disk's."""
    season = desk.shelf.root / _SHOW / "Saison 01"
    elsewhere = desk.shelf.data_dir / "elsewhere"
    os.rename(season, elsewhere)
    season.symlink_to(elsewhere)

    assert desk.preview(orbit, EpisodeTarget(1, 5, 5)).block is CorrectionBlock.UNREADABLE


def test_a_disk_that_is_not_mounted_is_said(desk: Desk, orbit: int) -> None:
    """The file is still listed, and its correction waits for the disk."""
    desk.shelf.index.conn.execute("UPDATE disk SET is_mounted = 0")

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
