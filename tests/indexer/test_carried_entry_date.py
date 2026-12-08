"""The carried write of a title's entry date: the date alone, moved back, never forward."""

from __future__ import annotations

from pathlib import Path

import pytest

from personalscraper.app.errors import AppRefusal, RefusalCode
from personalscraper.app.library.carried import carry_entry_date
from personalscraper.core.carried import CarriedAnswer
from personalscraper.core.identity import MediaRef
from tests.unit.app.library.world import FixtureIndex

#: The date the index's scan stamped, and the one v0 held, years before.
SCANNED = 1_800_000_000
ENTERED = 1_500_000_000


@pytest.fixture
def index(tmp_path: Path) -> FixtureIndex:
    """A migrated, invented index.

    Args:
        tmp_path: The test's temporary directory.

    Returns:
        The index.
    """
    return FixtureIndex(tmp_path / "library.db")


def _dates(index: FixtureIndex, item_id: int) -> tuple[int, int]:
    """A row's ``(date_created, date_modified)``.

    Args:
        index: The index.
        item_id: The row.

    Returns:
        The two dates.
    """
    row = index.conn.execute("SELECT date_created, date_modified FROM media_item WHERE id = ?", (item_id,)).fetchone()
    return (row[0], row[1])


def _folder(index: FixtureIndex, item_id: int, folder: str) -> None:
    """Record a row's media folder, as the scan does.

    Args:
        index: The index.
        item_id: The row.
        folder: The folder.
    """
    index.conn.execute(
        "INSERT INTO item_attribute(item_id, key, value) VALUES (?, 'dispatch_path', ?)", (item_id, folder)
    )


def _carry(index: FixtureIndex, **changes: object) -> CarriedAnswer:
    """Carry the invented film's entry date.

    Args:
        index: The index.
        **changes: Arguments replaced.

    Returns:
        The answer.
    """
    arguments: dict[str, object] = {
        "kind": "movie",
        "ref": MediaRef(tmdb_id=603),
        "folder": None,
        "entered_at": ENTERED,
    }
    arguments.update(changes)
    return carry_entry_date(index.path, **arguments)  # type: ignore[arg-type]


def test_a_carried_entry_date_replaces_the_scan_stamp_alone(index: FixtureIndex) -> None:
    """The title entered the library when v0 said; nothing else of the row moves."""
    item = index.item("Invented", tmdb="603", created=SCANNED)

    assert _carry(index) is CarriedAnswer.CARRIED
    assert _dates(index, item) == (ENTERED, 0)


def test_an_entry_date_carried_twice_is_already_there(index: FixtureIndex) -> None:
    """A second run writes nothing."""
    index.item("Invented", tmdb="603", created=SCANNED)
    _carry(index)

    assert _carry(index) is CarriedAnswer.ALREADY_THERE


def test_an_older_date_in_the_index_differs_and_is_left(index: FixtureIndex) -> None:
    """The date only moves back: a title known older keeps its date."""
    item = index.item("Invented", tmdb="603", created=ENTERED - 10)

    assert _carry(index) is CarriedAnswer.DIFFERS
    assert _dates(index, item)[0] == ENTERED - 10


def test_the_kind_keeps_a_show_from_taking_a_film_date(index: FixtureIndex) -> None:
    """TMDB numbers films and shows apart."""
    show = index.item("Same number", kind="show", tmdb="603", created=SCANNED)
    film = index.item("Invented", tmdb="603", created=SCANNED)

    _carry(index, kind="show")

    assert (_dates(index, show)[0], _dates(index, film)[0]) == (ENTERED, SCANNED)


def test_the_folder_names_a_title_no_id_finds(index: FixtureIndex) -> None:
    """The provider id first, then the folder."""
    item = index.item("Invented", imdb="tt0133093", created=SCANNED)
    _folder(index, item, "/d1/films/Invented (2020)")

    assert _carry(index, folder="/d1/films/Invented (2020)") is CarriedAnswer.CARRIED
    assert _dates(index, item)[0] == ENTERED


def test_the_folder_chooses_between_two_rows_of_one_id(index: FixtureIndex) -> None:
    """A duplicate is settled by the folder v0 named, never picked."""
    first = index.item("Invented", tmdb="603", created=SCANNED)
    second = index.item("Invented again", tmdb="603", created=SCANNED)
    _folder(index, second, "/d1/films/Invented again (2020)")

    with pytest.raises(AppRefusal) as refused:
        _carry(index)
    assert refused.value.code is RefusalCode.MEDIA_AMBIGUOUS

    assert _carry(index, folder="/d1/films/Invented again (2020)") is CarriedAnswer.CARRIED
    assert (_dates(index, first)[0], _dates(index, second)[0]) == (SCANNED, ENTERED)


def test_a_title_the_index_does_not_hold_is_refused(index: FixtureIndex) -> None:
    """The API answers an unknown medium ``media.not_found``."""
    with pytest.raises(AppRefusal) as refused:
        _carry(index)

    assert refused.value.code is RefusalCode.MEDIA_NOT_FOUND


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"ref": MediaRef(tmdb_id=0)}, "providerId"),
        ({"kind": "album"}, "kind"),
        ({"entered_at": 0}, "date"),
        ({"ref": None}, "providerId"),
    ],
)
def test_an_entry_date_the_api_would_refuse_is_refused(
    index: FixtureIndex, changes: dict[str, object], field: str
) -> None:
    """Each refusal carries the API's code, and nothing is written."""
    item = index.item("Invented", tmdb="603", created=SCANNED)

    with pytest.raises(AppRefusal) as refused:
        _carry(index, **changes)

    assert refused.value.code is RefusalCode.REQUEST_INVALID
    assert field in refused.value.params["fields"]
    assert _dates(index, item)[0] == SCANNED
