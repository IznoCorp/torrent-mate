"""Smaller places that took two media for one by their title (the operator, 2027-01-01). Invented titles."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from unittest.mock import MagicMock

from personalscraper.api.metadata.imdb import IMDbClient
from personalscraper.app.library.explore_marks import _may_be_held, _name
from personalscraper.app.reprise.plan import Titles, folder_key
from personalscraper.app.reprise.target import IndexTitle
from personalscraper.insights.analytics import analyze
from personalscraper.scraper.search_ranking import _correlated
from personalscraper.trailers._state_model import make_state_key
from tests.indexer.test_merge_items import MOVIE_PATH, _file, _item, _make_conn


def test_a_third_film_of_another_id_does_not_stop_a_merge() -> None:
    """A namesake of the same year, another id, is another film: it holds nothing back."""
    from personalscraper.indexer.merge_items import merge_duplicate_items

    conn: sqlite3.Connection = _make_conn()
    keeper = _item(conn, "Amber Tide", "movie", MOVIE_PATH, created=100, ids='{"tmdb": {"series_id": "11"}}')
    conn.execute("UPDATE media_item SET year = NULL WHERE id = ?", (keeper,))
    _item(conn, "Amber Tide (2020)", "movie", MOVIE_PATH, created=200, ids='{"tmdb": {"series_id": "11"}}')
    _item(conn, "Amber Tide", "movie", "/elsewhere", created=50, ids='{"tmdb": {"series_id": "99"}}')

    report = merge_duplicate_items(conn, dry_run=False)

    assert report.merged == 1
    assert report.skipped == []


def test_a_film_a_year_apart_may_be_held() -> None:
    """Two catalogues date one premiere on either side of a new year: unknown, never « not held »."""
    title = MagicMock(kind="movie", title="Amber Tide", original_title="Amber Tide", year=2001)

    assert _may_be_held(title, {("movie", _name("Amber Tide")): [2002]})
    assert not _may_be_held(title, {("movie", _name("Amber Tide")): [1975]})


def test_a_tvdb_row_naming_another_tmdb_id_is_not_joined_by_its_name() -> None:
    """TVDB says which TMDB show it is: a namesake under another id is not it."""
    tvdb = MagicMock(provider_id="1", external_ids={"tmdb": "500"}, media_type="tv", year=2001, aliases=())
    tmdb = MagicMock(provider_id="999", external_ids={}, media_type="tv", year=2001, aliases=())
    for row in (tvdb, tmdb):
        row.title = row.original_title = row.display_title = "Amber Tide"

    assert _correlated([tvdb], [tmdb]) == {}


def test_imdb_titles_compare_without_accents_or_punctuation() -> None:
    """The id is the same film whatever the hyphen or the accent."""
    backend = MagicMock()
    backend.get_details.return_value = MagicMock(title="Amber-Tide: Ete", year=2001)
    client = IMDbClient.__new__(IMDbClient)
    client._backend = backend

    assert client.validate_id(
        "tt1", "Amber Tide \N{LATIN SMALL LETTER E WITH ACUTE}t\N{LATIN SMALL LETTER E WITH ACUTE}", 2001
    )
    assert not client.validate_id("tt1", "Cold Harbour", 2001)


def test_two_shows_of_one_title_are_two_trailer_entries() -> None:
    """A TVDB id, an IMDb id or the folder tells them apart; the title does not."""
    one = make_state_key("tv", {"tvdb": 1}, "Amber Tide", None, path=Path("/m/Amber Tide"))
    other = make_state_key("tv", {"tvdb": 2}, "Amber Tide", None, path=Path("/m/Amber Tide 2"))
    assert one != other

    assert make_state_key("movie", {"imdb": "tt1"}, "Amber Tide", 2001).startswith("movie:imdb:")
    assert make_state_key("movie", {}, "Amber Tide", None, path=Path("/a/Amber Tide")) != make_state_key(
        "movie", {}, "Amber Tide", None, path=Path("/b/Amber Tide")
    )


def test_a_folder_another_film_of_its_name_took_is_not_the_old_title() -> None:
    """A v0 title keeps nothing on a folder that now holds another id."""
    held = IndexTitle(1, "movie", {"tmdb": "22"}, 1, folder_key("/m/Amber Tide"))
    row = {"kind": "movie", "folder": "/m/Amber Tide", "external_ids_json": '{"tmdb": {"series_id": "11"}}'}

    assert Titles([held]).find(row) == (None, False)


def test_the_largest_list_keeps_two_media_of_one_title_apart() -> None:
    """Two films called alike are two lines, each with its own size."""
    conn = _make_conn()
    for created, size in ((1, 10), (2, 20)):
        item = _item(conn, "Amber Tide", "movie", f"/m/{created}", created=created)
        release = conn.execute("INSERT INTO media_release (item_id) VALUES (?)", (item,)).lastrowid
        _file(conn, int(release or 0), f"{created}.mkv")
        conn.execute("UPDATE media_file SET size_bytes = ? WHERE release_id = ?", (size, release))

    assert [name for name, _size in analyze(conn).top_largest] == ["Amber Tide", "Amber Tide"]
