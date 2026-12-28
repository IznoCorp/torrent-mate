"""The episodes the catalogue does not know: listed with what is near them, and said right for good.

A temporary index, the real ``app.db`` and ``acquire.db`` in a temporary directory; no file of the disk is read.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path

import pytest

from personalscraper.acquire.catalogue import CatalogueStore, ProviderClients
from personalscraper.app.accounts.actor import RoleKind
from personalscraper.app.errors import AppConflict, AppForbidden, RefusalCode
from personalscraper.app.library.off_catalogue import OffCatalogue, ShownFile
from personalscraper.app.library.reads import LibraryReads
from personalscraper.app.library.sheets import MediaSheets
from personalscraper.app.store.off_catalogue_repository import AcceptedEpisode
from personalscraper.app.store.store import AppStore
from personalscraper.core.identity import MediaRef
from personalscraper.indexer.events import OffCatalogueAnswered
from personalscraper.indexer.library_view import LibraryIndex
from tests.unit.app.library.test_delete_media import Shelf, shelf
from tests.unit.app.library.world import FakeClient, catalogued

__all__ = ["shelf"]

_FOLDER = "series/Orbit (2020)/Saison 01"
_AIRED = date(2020, 1, 1)


@dataclass
class Desk:
    """What one test touches."""

    shelf: Shelf
    queue: OffCatalogue
    store: AppStore
    acquire_db: Path
    said: list[int] = field(default_factory=list)

    def file(self, item: int, season: int, first: int, name: str, *, last: int | None = None, folder: str) -> int:
        """Write one episode file in the index.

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
        return int(file_id)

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


@pytest.fixture
def desk(shelf: Shelf, tmp_path: Path) -> Iterator[Desk]:
    """The queue over the shelf.

    Args:
        shelf: The shelf.
        tmp_path: The temporary directory.

    Yields:
        The desk; its store is closed after the test.
    """
    store = AppStore(tmp_path / "app.db")
    queue = OffCatalogue(index=LibraryIndex(shelf.index.path), view=shelf.view, store=store, bus=shelf.bus)
    made = Desk(shelf, queue, store, tmp_path / "acquire.db")
    shelf.bus.subscribe(OffCatalogueAnswered, lambda event: made.said.append(event.files))
    yield made
    store.close()


@pytest.fixture
def orbit(desk: Desk) -> int:
    """« Orbit »: ten catalogued episodes of season 1, two specials, and episode 12 the catalogue does not know.

    Args:
        desk: The desk.

    Returns:
        The file of episode 12.
    """
    item = desk.shelf.index.item("Orbit", kind="show", year=2020, tvdb="501")
    catalogue = CatalogueStore(desk.acquire_db)
    catalogued(catalogue, "tvdb", "501", {0: [_AIRED] * 2, 1: [_AIRED] * 10})
    catalogue.close()
    desk.file(item, 1, 1, "S01E01 - S1E1.mkv", folder=_FOLDER)
    return desk.file(item, 1, 12, "S01E12 - Wrong.mkv", folder=_FOLDER)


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
    desk.file(item, 1, 10, "S01E10-E11 - Double.mkv", last=11, folder=_FOLDER)

    assert desk.waiting() == [("Orbit", 1, 10, 11), ("Orbit", 1, 12, 12)]


def test_the_queue_says_when_the_catalogue_was_read(desk: Desk, orbit: int) -> None:
    """An episode aired since is not unknown: the reader sees how old the comparison is."""
    with sqlite3.connect(desk.acquire_db) as conn:
        [fetched] = conn.execute("SELECT fetched_at FROM catalogue_show WHERE provider_id = '501'").fetchone()

    [show] = desk.queue.read(desk.shelf.actor).shows

    assert show.read_at == fetched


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
    desk.file(item, 1, 13, "S01E13 - Next.mkv", folder=_FOLDER)
    changed = (RefusalCode.LIBRARY_FOLDERS_CHANGED, None)
    next_one = ShownFile(AcceptedEpisode("tvdb", "501", 1, 13, 13), "S01E13 - Next.mkv", _shown().size_bytes)
    gone = ShownFile(AcceptedEpisode("tvdb", "501", 1, 44, 44), "S01E44.mkv", 1)

    def answered(*shown: ShownFile) -> tuple[RefusalCode | None, object]:
        """Say these files are right, which is refused."""
        return _refusal(lambda: desk.queue.accept(desk.shelf.actor, set(shown), accepted=True))

    assert answered(replace(_shown(), name="S01E12 - Never shown.mkv")) == changed
    assert answered(replace(_shown(), size_bytes=2)) == changed
    assert answered(_shown(), gone) == changed, "one of several waits no more: none is taken"
    twin = desk.file(item, 1, 14, "S01E12 - Twin.mkv", folder=_FOLDER)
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


def test_what_was_said_right_is_listed_and_so_is_how_many_are_not_compared(desk: Desk, orbit: int) -> None:
    """A show with no id, no catalogue read or an empty one is counted; an accepted file can be found again."""
    unfetched = desk.shelf.index.item("Unfetched", kind="show", tvdb="777")
    desk.file(unfetched, 9, 99, "S09E99 - A.mkv", folder="series/Unfetched/Saison 09")
    nameless = desk.shelf.index.item("Nameless", kind="show")
    desk.file(nameless, 1, 1, "S01E01 - A.mkv", folder="series/Nameless/Saison 01")
    empty = desk.shelf.index.item("Empty", kind="show", tvdb="778")
    desk.file(empty, 1, 1, "S01E01 - B.mkv", folder="series/Empty/Saison 01")
    catalogue = CatalogueStore(desk.acquire_db)
    catalogued(catalogue, "tvdb", "778", {})
    catalogue.close()
    desk.queue.accept(desk.shelf.actor, {_shown()}, accepted=True)

    queue = desk.queue.read(desk.shelf.actor)

    assert (queue.shows, queue.uncompared) == ((), 3)
    [show] = queue.accepted
    assert (show.title, [one.file.file_id for one in show.files]) == ("Orbit", [orbit])


def test_an_account_without_the_right_reads_and_answers_nothing(desk: Desk, orbit: int) -> None:
    """The queue and its answer ask ``library.rescrape``."""
    nobody = replace(desk.shelf.actor, role_kind=RoleKind.ORDINARY, role_rights=frozenset())

    with pytest.raises(AppForbidden):
        desk.queue.read(nobody)
    with pytest.raises(AppForbidden):
        desk.queue.accept(nobody, {_shown()}, accepted=True)


def test_a_show_of_two_index_rows_is_one_show_answered_and_taken_back(desk: Desk, orbit: int) -> None:
    """Two rows of one provider id: both files of the number are listed together, so an answer can name them all."""
    twin = desk.shelf.index.item("Orbit", kind="show", year=2020, tvdb="501")
    desk.file(twin, 1, 12, "S01E12 - Twin.mkv", folder="series/Orbit/Saison 01")
    [show] = desk.queue.read(desk.shelf.actor).shows
    shown = {_shown(), replace(_shown(), name="S01E12 - Twin.mkv")}
    assert {one.file.name for one in show.files} == {one.name for one in shown}

    assert desk.queue.accept(desk.shelf.actor, shown, accepted=True) == 2
    answered = desk.queue.read(desk.shelf.actor)
    assert (answered.shows, [len(one.files) for one in answered.accepted]) == ((), [2])
    assert desk.queue.accept(desk.shelf.actor, shown, accepted=False) == 2
    assert len(desk.queue.read(desk.shelf.actor).shows) == 1


def _season_facts(desk: Desk) -> list[tuple[int, tuple[int, ...], tuple[int, ...]]]:
    """What the show's page reads of its seasons.

    Args:
        desk: The desk.

    Returns:
        Each season's number, its numbers off the catalogue, and those said right.
    """
    sheets = MediaSheets(
        index=LibraryIndex(desk.shelf.index.path),
        view=desk.shelf.view,
        providers=ProviderClients(tvdb=FakeClient(), tmdb=FakeClient()),  # type: ignore[arg-type]
    )
    reads = LibraryReads(
        index=LibraryIndex(desk.shelf.index.path),
        view=desk.shelf.view,
        sheets=sheets,
        accepted=desk.store.off_catalogue.accepted,
    )
    facts = reads.read_seasons(desk.shelf.actor, MediaRef(tvdb_id=501))
    return [(one.number, one.off_catalogue, one.confirmed) for one in facts.seasons]


def test_a_season_no_longer_counts_the_files_said_right(desk: Desk, orbit: int) -> None:
    """« hors catalogue (n) » counts what waits for an answer; taking the answer back counts it again."""
    [item] = desk.shelf.index.conn.execute("SELECT id FROM media_item WHERE title = 'Orbit'").fetchone()
    desk.file(item, 1, 14, "S01E14 - Other.mkv", folder=_FOLDER)
    assert _season_facts(desk) == [(0, (), ()), (1, (12, 14), ())]

    desk.queue.accept(desk.shelf.actor, [_shown()], accepted=True)
    assert _season_facts(desk) == [(0, (), ()), (1, (14,), (12,))]

    desk.queue.accept(desk.shelf.actor, [_shown()], accepted=False)
    assert _season_facts(desk) == [(0, (), ()), (1, (12, 14), ())]


def test_a_number_another_file_still_bears_unanswered_is_counted(desk: Desk, orbit: int) -> None:
    """Episode 12 is said right, and a file of episodes 12 to 13 came: it waits, and both numbers are counted."""
    desk.queue.accept(desk.shelf.actor, [_shown()], accepted=True)
    [item] = desk.shelf.index.conn.execute("SELECT id FROM media_item WHERE title = 'Orbit'").fetchone()
    double = desk.file(item, 1, 13, "S01E12-E13 - Double.mkv", folder=_FOLDER)
    desk.shelf.index.conn.execute(
        "UPDATE media_release SET episode_end_id = episode_id, episode_id = (SELECT id FROM episode WHERE number = 12)"
        " WHERE id = (SELECT release_id FROM media_file WHERE id = ?)",
        (double,),
    )

    assert _season_facts(desk)[1] == (1, (12, 13), ())
