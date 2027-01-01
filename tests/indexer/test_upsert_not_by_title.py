"""A row is never updated for another medium because they bear one title (the operator, 2027-01-01). Invented titles."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from personalscraper.indexer.db import apply_migrations
from personalscraper.indexer.repos import item_repo
from personalscraper.indexer.schema import MediaItemRow
from tests.indexer.test_upsert_media_item_dedup import _make_item

MIGRATIONS_DIR = Path(__file__).parent.parent.parent / "personalscraper" / "indexer" / "migrations"


@pytest.fixture()
def conn() -> sqlite3.Connection:
    """An index in memory."""
    c = sqlite3.connect(":memory:", isolation_level=None)
    apply_migrations(c, MIGRATIONS_DIR)
    return c


def _row(title: str, year: int | None, ids: str, kind: str = "movie") -> MediaItemRow:
    """A row of *kind* with its ids."""
    return _make_item(title=title, year=year, kind=kind, external_ids_json=ids)


_TMDB = '{"tmdb": {"series_id": "11"}}'
_TVDB = '{"tvdb": {"series_id": "22"}}'


def test_a_year_less_row_takes_no_dated_namesake(conn: sqlite3.Connection) -> None:
    """A folder saying no year, of another provider, is not the dated film of its title."""
    held = item_repo.upsert(conn, _row("Amber Tide", 2001, _TMDB))

    assert item_repo.upsert(conn, _row("Amber Tide", None, _TVDB)) != held


def test_a_dated_row_takes_no_year_less_namesake(conn: sqlite3.Connection) -> None:
    """Nor the other way: the year-less row of one title is not known to be it."""
    held = item_repo.upsert(conn, _row("Amber Tide", None, _TMDB))

    assert item_repo.upsert(conn, _row("Amber Tide", 2001, _TVDB)) != held


def test_an_idless_year_less_row_takes_no_namesake(conn: sqlite3.Connection) -> None:
    """Without an id nor a year nor a folder of its own, a title names nothing."""
    item_repo.upsert(conn, _row("Amber Tide", 2001, _TMDB))

    with pytest.raises(item_repo.MissingProviderIdError):
        item_repo.upsert(conn, _row("Amber Tide", None, "{}"))


def test_two_namesakes_of_one_year_are_not_guessed(conn: sqlite3.Connection) -> None:
    """Two rows agree in title and year: a third record is neither."""
    first = item_repo.upsert(conn, _row("Amber Tide", 2001, _TMDB))
    second = item_repo.upsert(conn, _row("Amber Tide", 2001, '{"tmdb": {"series_id": "33"}}'))

    assert item_repo.upsert(conn, _row("Amber Tide", 2001, _TVDB)) not in (first, second)


def test_title_year_and_kind_alone_to_agree_are_one(conn: sqlite3.Connection) -> None:
    """Two catalogues, one title and year, one candidate: one medium."""
    held = item_repo.upsert(conn, _row("Amber Tide", 2001, _TMDB))

    assert item_repo.upsert(conn, _row("Amber Tide", 2001, _TVDB)) == held
