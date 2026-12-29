"""One pass over what the filed media miss: what is found, tried, spaced, kept, forgotten; the locks and the lane."""

from __future__ import annotations

import unicodedata
from pathlib import Path
from typing import Any

import pytest

from personalscraper.app.owed import work
from personalscraper.app.owed.model import Attempt, Outcome
from personalscraper.app.store.owed_repository import OwedRow
from personalscraper.app.store.store import AppStore
from personalscraper.lock import acquire_tunnel_lock, library_folder_lock, tunnel_locks_dir_for
from personalscraper.owed import OwedKindId, note_owed
from tests._images import jpeg

from .conftest import DAY, HOUR, Library

_FAILED = Attempt(Outcome.FAILED, "HTTP 403")


def test_a_film_filed_without_its_trailer_has_it_an_hour_later(library: Library) -> None:
    """Nothing tried again what a filing missed.

    Design: docs/reference/trailers.md#after-the-filing
    Contract: Nothing tried again what a filing missed.
    """
    _, folder = library.movie("New", "1")

    library.work().run()
    assert library.asked == []
    library.now += HOUR
    counts = library.work().run()

    assert (folder / "New-trailer.mp4").exists()
    assert library.row("movie:tmdb:1") is None
    assert library.plex == ["New"]
    assert counts == {"found": 0, "tried": 1, "obtained": 1, "still_owed": 0}


def test_a_failure_is_tried_along_the_ladder_across_restarts_and_then_no_more(library: Library) -> None:
    """The dates are the store's: a new process goes on where the last one was."""
    library.movie("Hard", "1", age=30 * DAY)
    library.answers["Hard"] = _FAILED

    seen = []
    for _ in range(4):
        library.work().run()
        row = library.row("movie:tmdb:1")
        assert row is not None
        seen.append((row.attempts, row.next_try and row.next_try - library.now))
        library.store.close()
        library.store = AppStore(library.config.app_db_path)
        library.now += 12 * HOUR

    assert seen == [(1, 3 * HOUR), (2, 12 * HOUR), (3, None), (3, None)]
    assert len(library.asked) == 3


def test_nothing_found_anywhere_is_asked_later_than_a_failure(library: Library) -> None:
    """What exists nowhere has its own ladder, and is no failure."""
    library.movie("Obscure", "1", age=30 * DAY)
    library.answers["Obscure"] = Attempt(Outcome.NOTHING)

    library.work().run()

    row = library.row("movie:tmdb:1")
    assert row is not None
    assert (row.cause, row.next_try, row.failing_since) == ("none_found", library.now + 8 * DAY, None)


def test_a_refusal_closes_the_lane_for_all_and_spends_no_try(library: Library) -> None:
    """A bot refusal is the machine's: each medium that met it lost one of its tries."""
    for number in range(3):
        library.movie(f"Film{number}", str(number), age=30 * DAY)
        library.answers[f"Film{number}"] = Attempt(Outcome.REFUSED, "sign in to confirm")

    waits = []
    for _ in range(3):
        library.work().run()
        lane = library.store.owed.lanes()["youtube"]
        waits.append(lane.closed_until - library.now)
        library.now = lane.closed_until - 1
        library.work().run()
        library.now += 1

    assert waits == [HOUR, 3 * HOUR, 6 * HOUR]
    assert len(library.asked) == 3
    assert {row.attempts for row in library.store.owed.rows()} == {0}

    library.answers.clear()
    library.work().run()
    assert library.store.owed.lanes() == {}


def test_one_medium_always_refused_never_holds_the_others_up(library: Library) -> None:
    """Tried first at each opening, it closed the lane again before any other was asked."""
    library.movie("Refused", "1")
    library.answers["Refused"] = Attempt(Outcome.REFUSED, "sign in to confirm your age")
    library.work().run()  # found, and due an hour later
    library.movie("Older", "3", age=40 * DAY)
    library.store.owed.save(OwedRow(medium="movie:tmdb:3", kind="trailer", since=library.now, backlog=True, next_try=0))
    library.now += 2 * HOUR
    library.work().run()
    lane = library.store.owed.lanes()["youtube"]
    library.now = lane.closed_until + 1
    library.asked.clear()

    library.work().run()

    assert library.asked == ["Older", "Refused"]


def test_a_refusal_waits_as_long_as_its_source_says(library: Library) -> None:
    """The download keeps a pause of its own: asked sooner, it would answer nothing."""
    library.movie("Film", "1", age=30 * DAY)
    library.answers["Film"] = Attempt(Outcome.REFUSED, until=library.now + 5 * HOUR)

    library.work().run()

    assert library.store.owed.lanes()["youtube"].closed_until == library.now + 5 * HOUR


def test_an_outage_is_a_wait_and_not_a_try(library: Library) -> None:
    """A search that does not answer says nothing of the trailer."""
    library.movie("Film", "1", age=30 * DAY)
    library.answers["Film"] = Attempt(Outcome.UNANSWERED, "TMDB 503")

    library.work().run()

    row = library.row("movie:tmdb:1")
    assert row is not None
    assert (row.attempts, row.next_try, row.failing_since) == (0, library.now + HOUR, library.now)


@pytest.mark.parametrize("outcome", [Outcome.UNANSWERED, Outcome.BLOCKED, Outcome.FAILED])
def test_a_try_that_did_not_come_keeps_what_stopped_it(library: Library, outcome: Outcome) -> None:
    """A silent source and a full disk were both kept as a failure of the download."""
    library.movie("Film", "1", age=30 * DAY)
    library.answers["Film"] = Attempt(outcome, "why")

    library.work().run()

    row = library.row("movie:tmdb:1")
    assert row is not None and row.cause == outcome.value


def test_the_old_media_are_caught_up_slowly_behind_the_new_ones(library: Library) -> None:
    """Two old ones a pass, the medium just filed first, a wait between two tries."""
    for number in range(5):
        library.movie(f"Old{number}", str(number + 1), age=30 * DAY)
    library.movie("New", "9")
    library.work().run()
    assert library.asked == ["Old0", "Old1"]

    library.now += HOUR
    library.work().run()

    assert library.asked[2:] == ["New", "Old2", "Old3"]
    assert library.slept == [30.0, 30.0, 30.0]


def test_a_renamed_folder_keeps_its_row_and_a_deleted_or_corrected_medium_loses_it(library: Library) -> None:
    """The row is the medium's, not the folder's."""
    renamed, folder = library.movie("Renamed", "1", age=30 * DAY)
    deleted, _ = library.movie("Deleted", "2", age=30 * DAY)
    corrected, _ = library.movie("Corrected", "3", age=30 * DAY)
    library.answers = dict.fromkeys(("Renamed", "Deleted", "Corrected", "Better"), _FAILED)
    for _ in range(2):
        library.work().run()
    assert {row.attempts for row in library.store.owed.rows()} == {1}

    folder.rename(folder.with_name("Better"))
    library.index.conn.execute("UPDATE path SET rel_path = 'films/Better' WHERE rel_path = 'films/Renamed'")
    library.index.conn.execute("UPDATE media_file SET deleted_at = 1 WHERE filename LIKE ?", (f"{deleted}-%",))
    library.index.conn.execute(
        "UPDATE media_item SET external_ids_json = replace(external_ids_json, '3', '4') WHERE id = ?", (corrected,)
    )
    library.now += 8 * DAY
    library.work().run()

    rows = {row.medium: row.attempts for row in library.store.owed.rows()}
    assert set(rows) == {"movie:tmdb:1", "movie:tmdb:4"}
    assert rows["movie:tmdb:1"] == 2
    assert renamed


def test_an_index_that_lists_nothing_forgets_nothing(library: Library) -> None:
    """An index being rebuilt is no proof that the library is empty."""
    library.store.owed.save(OwedRow("movie:tmdb:1", "trailer", library.now - 30 * DAY, next_try=library.now))

    library.work().run()

    assert library.row("movie:tmdb:1") is not None


def test_an_unmounted_disk_forgets_nothing_and_tries_nothing(library: Library) -> None:
    """A disk away is not a medium deleted."""
    library.movie("Film", "1", age=30 * DAY)
    library.answers["Film"] = _FAILED
    library.work().run()
    library.index.mount(1, None)
    library.now += 2 * DAY

    library.work().run()

    assert len(library.asked) == 1
    assert library.row("movie:tmdb:1") is not None


@pytest.mark.parametrize("held", ["writer", "folder", "tunnel"])
def test_never_beside_a_filing_a_correction_or_a_deletion(library: Library, held: str) -> None:
    """The folder in use is left alone, no try is spent, and the next pass does it."""
    _, folder = library.movie("Film", "1", age=30 * DAY)
    data = Path(library.config.paths.data_dir)

    if held == "writer":
        library.writer = True
        library.work().run()
        library.writer = False
    elif held == "folder":
        with library_folder_lock(folder, data, timeout=0):
            library.work().run()
    else:
        lock = acquire_tunnel_lock(folder, lambda: False, tunnel_locks_dir_for(data))
        assert lock is not None
        library.work().run()
        lock.unlink()
    assert library.asked == []

    library.work().run()
    assert library.asked == ["Film"]


def test_the_folder_is_held_during_the_try_and_free_after(library: Library) -> None:
    """A deletion that comes meanwhile waits for the end of the download."""
    from personalscraper.lock import is_library_folder_held, is_tunnel_lock_held

    _, folder = library.movie("Film", "1", age=30 * DAY)
    data = Path(library.config.paths.data_dir)
    seen: list[bool] = []

    def held() -> bool:
        return is_library_folder_held(folder, data) and is_tunnel_lock_held(folder, tunnel_locks_dir_for(data))

    def obtain(_context: object, _medium: object) -> Attempt:
        seen.append(held())
        raise RuntimeError("the download broke")

    library.work(library.kind(obtain=obtain)).run()

    assert seen == [True]
    assert not held()
    row = library.row("movie:tmdb:1")
    assert row is not None
    assert (row.attempts, row.detail) == (1, "RuntimeError: the download broke")


def test_a_folder_whose_sheet_names_another_medium_gets_nothing_of_the_former(library: Library) -> None:
    """Corrected since the index read it: the former medium's trailer must not land there."""
    _, folder = library.movie("Film", "1", age=30 * DAY)
    library.name(folder, "2")

    library.work().run()

    assert library.asked == []


def test_a_trailer_put_there_meanwhile_is_left_as_it_is(library: Library) -> None:
    """What is there is never written over, nor asked for."""
    _, folder = library.movie("Film", "1", age=30 * DAY)
    library.answers["Film"] = _FAILED
    library.work().run()
    (folder / "Film-trailer.mp4").write_bytes(b"mine")
    library.now += 3 * HOUR

    library.work().run()

    assert (folder / "Film-trailer.mp4").read_bytes() == b"mine"
    assert len(library.asked) == 1
    assert library.row("movie:tmdb:1") is None


def test_what_a_filing_notes_is_tried_once_its_medium_is_filed(library: Library) -> None:
    """Noted before the medium is in the library, dropped a week later if it never is."""
    app_db = library.config.app_db_path
    library.store.owed.lanes()  # opens and migrates the store, as the application does before it files
    note_owed(app_db, "movie:tmdb:1", OwedKindId.EPISODE_TITLES, "unread")
    note_owed(app_db, "movie:tmdb:2", OwedKindId.EPISODE_TITLES, "unread")
    library.now = max(row.since for row in library.store.owed.rows())
    kind = library.kind(id=OwedKindId.EPISODE_TITLES, lacks=None)
    library.movie("Other", "9")
    library.work(kind).run()
    assert library.asked == []

    library.movie("Film", "1")
    library.work(kind).run()
    assert library.asked == ["Film"]

    library.now += 8 * DAY
    library.work(kind).run()
    assert library.store.owed.rows() == []


def test_a_kind_the_configuration_does_not_want_does_nothing(library: Library) -> None:
    """Trailers off: none is looked for."""
    library.movie("Film", "1", age=30 * DAY)

    library.work(library.kind(enabled=lambda _config: False)).run()

    assert library.asked == []
    assert library.store.owed.rows() == []


def _accented(library: Library, number: int, *, age: float = 30 * DAY) -> Path:
    """File a film whose poster Plex cannot find: its name has an accent."""
    title = unicodedata.normalize("NFD", f"Caf\u00e9 {number}")
    _, folder = library.movie(title, str(number), age=age)
    (folder / f"{title}-poster.jpg").write_bytes(jpeg(40 + number))
    (folder / f"{title}-trailer.mp4").write_bytes(b"trailer")
    return folder


def test_the_filed_films_whose_poster_plex_cannot_find_are_given_one_it_can(library: Library) -> None:
    """Every film with an accent filed until now showed Plex's own poster, and nothing repaired it."""
    folders = [_accented(library, number) for number in range(1, 26)]

    counts = [library.work().run().get("posters_for_plex", 0) for _ in range(3)]

    assert counts == [20, 5, 0], "a few a pass, the look going on at the next one"
    assert [(one / "poster.jpg").read_bytes() for one in folders] == [jpeg(40 + number) for number in range(1, 26)]
    assert sorted(library.plex) == sorted(one.name for one in folders)
    assert len(library.slept) == 25


def test_the_whole_library_s_posters_are_looked_at_once_a_day(library: Library) -> None:
    """The look costs a listing a film: a poster that comes back is seen the day after, one just filed at once."""
    library.work().run()
    old = _accented(library, 1)
    new = _accented(library, 2, age=0.0)

    library.now += HOUR
    library.work().run()
    assert [(one / "poster.jpg").exists() for one in (old, new)] == [False, True]

    library.now += DAY
    library.work().run()
    assert (old / "poster.jpg").exists()


def test_a_film_at_work_or_corrected_since_keeps_its_folder(library: Library) -> None:
    """Nothing is written beside a filing, and the pass comes back for it; nor in a folder that names another film."""
    held, other = _accented(library, 1), _accented(library, 2)
    library.name(other, "99")

    with library_folder_lock(held, library.config.paths.data_dir, timeout=0):
        library.work().run()
    assert not list(library.root.glob("films/*/poster.jpg"))

    library.now += HOUR
    library.work().run()
    assert [(one / "poster.jpg").exists() for one in (held, other)] == [True, False]


def test_a_poster_the_disk_refuses_stops_no_other(library: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    """A full disk, or a poster that came meanwhile, is the matter of one film."""
    refused, given = _accented(library, 1), _accented(library, 2)
    write = work.give_found_poster

    def refuse(folder: Path, **holding: Any) -> Path | None:
        """Refuse one folder."""
        if folder == refused:
            raise OSError(28, "No space left on device")
        return write(folder, **holding)

    monkeypatch.setattr(work, "give_found_poster", refuse)

    assert library.work().run()["posters_for_plex"] == 1
    assert (given / "poster.jpg").exists()


def test_no_poster_is_named_while_plex_does_not_answer(library: Library) -> None:
    """Named then, it would never be told: the folder shows nothing missing any more."""
    folder = _accented(library, 1)
    library.plex_answers = False
    assert "posters_for_plex" not in library.work().run()
    assert not (folder / "poster.jpg").exists()

    library.now += HOUR
    library.plex_answers = True
    assert library.work().run()["posters_for_plex"] == 1
    assert library.plex == [folder.name]
