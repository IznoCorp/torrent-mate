"""What the sheet, the maintenance page and the health check read of what is owed."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.acquisition.follow_poster_asks import FOLLOW_POSTER
from personalscraper.app.jobs.health_check import check_media_owed, found_in_facts
from personalscraper.app.library.identity import Provider
from personalscraper.app.owed.kinds import KINDS
from personalscraper.app.owed.model import Cause
from personalscraper.app.owed.reads import DeletedMedium, OwedReads, OwedThing
from personalscraper.app.store.owed_repository import ClosedLane, OwedRow
from personalscraper.app.store.plex_gone_repository import PlexGoneRow
from personalscraper.indexer.destructive_journal import AppDestructionJournal
from personalscraper.indexer.library_view import IndexItem, LibraryIndex
from personalscraper.owed import OwedKindId

from .conftest import DAY, HOUR, Library

_ADMIN = Actor.system(InstanceCeiling(forbidden=frozenset(), read_only=False), account_id="owner", name="Owner")


def _failing(library: Library, **changes: object) -> OwedRow:
    """A trailer failing for two days.

    Args:
        library: The library.
        **changes: What differs.

    Returns:
        Its row.
    """
    since = library.now - 2 * DAY
    row = OwedRow(
        "movie:tmdb:1",
        "trailer",
        since,
        cause="failed",
        attempts=2,
        next_try=library.now + HOUR,
        failing_since=since,
    )
    return replace(row, **changes)  # type: ignore[arg-type]


def _item(library: Library, title: str, tmdb: str, age: float = 0.0) -> IndexItem:
    """File a film without its trailer.

    Args:
        library: The library.
        title: Its title.
        tmdb: Its id.
        age: How long ago, seconds.

    Returns:
        Its row of the index.
    """
    row, _folder = library.movie(title, tmdb, age=age)
    with LibraryIndex(library.index.path).reader() as reader:
        return next(one for one in reader.live_items() if one.item_id == row)


def test_a_medium_says_when_it_is_tried_again_the_closed_lane_included(library: Library) -> None:
    """Nothing is tried before the lane opens: the date said is that one."""
    film, other = _item(library, "Film", "1"), _item(library, "Other", "2")
    library.store.owed.save(_failing(library))
    before = library.reads().of(film, {"trailer"})
    library.store.owed.close_lane(ClosedLane("youtube", library.now, 1, library.now + 6 * HOUR))

    assert before == (OwedThing(OwedKindId.TRAILER, "failed", library.now + HOUR),)  # type: ignore[arg-type]
    assert library.reads().of(film, {"trailer"})[0].next_try_at == library.now + 6 * HOUR
    assert library.reads().of(film, None)[0].next_try_at == library.now + 6 * HOUR
    assert library.reads().of(other, None) == library.reads().of(other, set()) == ()


def test_what_came_by_another_way_is_no_longer_said_to_come(library: Library) -> None:
    """The row outlives the thing by up to a day: the folder is right."""
    film = _item(library, "Film", "1")
    library.store.owed.save(_failing(library))

    assert library.reads().of(film, set()) == ()


@pytest.mark.parametrize(
    ("age", "looked", "when"),
    [
        pytest.param(0.0, None, HOUR, id="just filed"),
        pytest.param(3 * HOUR, None, 0.0, id="filed three hours ago"),
        pytest.param(30 * DAY, 20 * HOUR, 4 * HOUR, id="filed long ago, before the next look"),
    ],
)
def test_a_medium_the_retry_does_not_know_yet_says_when_it_will_be_tried(
    library: Library, age: float, looked: float | None, when: float
) -> None:
    """In the hour after a filing the sheet said that no trailer exists, which nobody had answered."""
    film = _item(library, "Film", "1", age=age)
    if looked is not None:
        library.store.owed.looked("trailer", library.now - looked)

    assert library.reads().of(film, {"trailer"}) == (OwedThing(OwedKindId.TRAILER, None, library.now + when),)


def test_the_date_said_of_a_new_medium_is_the_one_its_first_pass_keeps(library: Library) -> None:
    """The sheet speaks before the retry does: both must say the same."""
    film = _item(library, "Film", "1", age=600.0)
    [said] = library.reads().of(film, {"trailer"})

    library.work().run()

    row = library.row("movie:tmdb:1")
    assert row is not None and row.next_try == said.next_try_at == library.now - 600.0 + HOUR


def test_media_filed_long_ago_say_their_turn_and_not_all_the_next_hour(library: Library) -> None:
    """Two a pass: the fifth waits two passes, and « within the hour » was said of every one."""
    for number in range(1, 6):
        library.movie(f"Old{number}", str(number), age=30 * DAY)
        library.store.owed.save(
            OwedRow(f"movie:tmdb:{number}", "trailer", library.now, backlog=True, next_try=library.now)
        )

    dates = [one.things[0].next_try_at for one in library.reads().read(_ADMIN)]

    assert dates == [library.now + wait * HOUR for wait in (0, 0, 1, 1, 2)]


def test_the_list_names_the_media_of_the_library_alone(library: Library) -> None:
    """By title; what a filing noted of a medium not filed yet is not in it."""
    library.movie("Zeta", "1")
    library.movie("Alpha", "2")
    library.store.owed.save(_failing(library))
    library.store.owed.save(_failing(library, medium="movie:tmdb:2", next_try=None))
    library.store.owed.save(_failing(library, medium="movie:tmdb:3"))

    found = library.reads().read(_ADMIN)

    assert [(one.item.title, one.things[0].next_try_at) for one in found] == [
        ("Alpha", None),
        ("Zeta", library.now + HOUR),
    ]


@pytest.mark.parametrize(
    ("changes", "alerts"),
    [
        pytest.param({}, True, id="failing for two days"),
        pytest.param({"failing_since": "just now"}, False, id="failing for an hour"),
        pytest.param({"cause": "none_found", "failing_since": None}, False, id="exists nowhere"),
        pytest.param({"cause": None, "failing_since": None, "attempts": 0}, False, id="backlog never tried"),
        pytest.param({"next_try": None}, False, id="tried no more"),
    ],
)
def test_what_fails_for_a_day_alerts_and_what_exists_nowhere_does_not(
    library: Library, changes: dict[str, object], alerts: bool
) -> None:
    """The alert ends by itself: what exists nowhere would ring for ever."""
    if changes.get("failing_since") == "just now":
        changes = {**changes, "failing_since": library.now - HOUR}
    library.store.owed.save(_failing(library, **changes))

    assert library.reads().overdue() == int(alerts)


def test_a_lane_refused_for_a_day_alerts(library: Library) -> None:
    """A refusal spends no try: it would otherwise never be told."""
    library.store.owed.save(_failing(library, cause=None, failing_since=None, attempts=0))
    library.store.owed.close_lane(ClosedLane("youtube", library.now - 2 * DAY, 5, library.now + DAY))

    assert library.reads().overdue() == 1


def test_the_health_check_counts_them_and_pushes_no_number(library: Library) -> None:
    """A number in the push would send it again each time one more fails or comes."""
    assert check_media_owed(library.config) == []
    library.store.owed.save(_failing(library, since=1.0, failing_since=1.0))
    library.store.owed.save(_failing(library, medium="movie:tmdb:2", since=1.0, failing_since=1.0))

    [anomaly] = check_media_owed(library.config)

    assert (anomaly.code, anomaly.params) == ("system.service_down.media_owed", {})  # type: ignore[attr-defined]
    assert found_in_facts([anomaly]) == {"count": 1, "media_owed": 2}


@pytest.mark.parametrize(("cause", "attempts", "alerts"), [("still_listed", 5, True), ("still_listed", 4, False)])
def test_a_deleted_medium_plex_keeps_for_a_day_alerts(
    library: Library, cause: str | None, attempts: int, alerts: bool
) -> None:
    """Told again five times over a day, Plex still lists it: nobody would have known."""
    library.store.plex_gone.save(PlexGoneRow(Path("/d1/films/Gone"), 1.0, cause, attempts, 2.0))

    found = check_media_owed(library.config)

    assert [one.code for one in found] == (["system.service_down.plex_gone"] if alerts else [])  # type: ignore[attr-defined]
    assert found_in_facts(found) == ({"count": 1, "plex_gone": 1} if alerts else {"count": 0})


def test_a_follows_missing_poster_kept_beside_is_neither_tried_nor_said_nor_lost(library: Library) -> None:
    """The follows remember theirs in the same table, for a medium the library may hold too."""
    _, folder = library.movie("Film", "1", age=2 * HOUR)
    follow = OwedRow(
        "movie:tmdb:1",
        FOLLOW_POSTER,
        library.now - 2 * DAY,
        cause="failed",
        attempts=2,
        next_try=library.now - HOUR,
        failing_since=library.now - 2 * DAY,
    )
    library.store.owed.save(follow)
    reads = OwedReads(
        store=library.store,
        index=LibraryIndex(library.index.path),
        config=library.config,
        kinds=KINDS,
        clock=lambda: library.now,
    )

    assert reads.read(_ADMIN) == ()
    assert reads.overdue() == 0

    library.work().run()

    assert (folder / "Film-trailer.mp4").exists()
    assert library.store.owed.rows() == [follow]


def _plex_keeps(library: Library, folder: Path) -> None:
    """Have Plex list a deleted medium for a day.

    Args:
        library: The library.
        folder: Where the medium was.
    """
    library.store.plex_gone.save(PlexGoneRow(folder, 1.0, "still_listed", 5, library.now + DAY))


def test_a_medium_filed_again_is_no_longer_said_deleted(library: Library) -> None:
    """Its row waits up to a day for Plex's next turn: the folder is back, and right (review of 2026-12-29).

    A medium whose folder is there again is neither listed nor counted among those Plex keeps.
    """
    _row, folder = library.movie("Film", "1")
    _plex_keeps(library, folder)
    _plex_keeps(library, folder.with_name("Gone"))

    assert [one.name for one in library.reads().still_in_plex(_ADMIN)] == ["Gone"]
    assert library.reads().kept_by_plex() == 1


@pytest.mark.parametrize(
    ("detail", "category", "medium"),
    [
        ("intent: web:owner: media tmdb/593", "movies", (Provider.TMDB, "593", "movie")),
        ("web:owner: media tvdb/259972", "tv_shows", (Provider.TVDB, "259972", "show")),
        ("a folder left behind", "movies", None),
        ("web:owner: media tmdb/593", None, None),
    ],
    ids=["film", "show", "no id", "no category"],
)
def test_a_deleted_medium_is_named_by_the_id_its_deletion_was_journaled_under(
    library: Library, detail: str, category: str | None, medium: tuple[Provider, str, str] | None
) -> None:
    """Its sheet opens by its provider's id; without one, or in no category of films or shows, no link."""
    kept = "elsewhere" if category is None else library.config.category(category).folder_name
    folder = library.root / kept / "Gone"
    _plex_keeps(library, folder)
    AppDestructionJournal(library.config.app_db_path).record_strict(
        op="delete", path=str(folder), actor="web:owner", detail=detail
    )

    [one] = library.reads().still_in_plex(_ADMIN)

    assert one.medium == (None if medium is None else DeletedMedium(*medium))


def test_the_time_told_is_the_one_of_the_pass_that_tries(library: Library) -> None:
    """A thing falls due at any minute, and is tried by the pass that runs next (2026-12-29)."""
    film = _item(library, "Film", "1")
    library.store.owed.save(_failing(library))
    library.store.plex_gone.save(PlexGoneRow(Path("/d1/films/Gone"), 1.0, "still_listed", 1, library.now + 60))
    reads = OwedReads(
        store=library.store,
        index=LibraryIndex(library.index.path),
        config=library.config,
        kinds=(library.kind(),),
        next_pass=lambda due: due + 68 * 60,
        clock=lambda: library.now,
    )

    assert reads.of(film, {"trailer"})[0].next_try_at == library.now + HOUR + 38 * 60
    assert reads.still_in_plex(_ADMIN)[0].next_try_at == library.now + 60 + 38 * 60


def test_a_poster_plex_does_not_take_is_listed_once_a_try_failed(library: Library) -> None:
    """The health check's alert leads to this list: what it counts is there."""
    _item(library, "Film", "1")
    row = OwedRow(
        "movie:tmdb:1", OwedKindId.POSTER_UNTOLD, library.now, next_try=library.now, failing_since=library.now
    )
    library.store.owed.save(row)
    assert library.reads().read(_ADMIN) == ()

    library.store.owed.save(replace(row, attempts=1, next_try=library.now + HOUR))
    (medium,) = library.reads().read(_ADMIN)
    assert medium.things == (OwedThing(OwedKindId.POSTER_UNTOLD, Cause.FAILED, library.now + HOUR),)

    library.store.owed.save(row)
    library.now += DAY + HOUR
    assert (len(library.reads().read(_ADMIN)), library.reads().overdue()) == (1, 1)
