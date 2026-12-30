"""One film, one poster: every screen draws its folder's file, the one Plex shows, once the folder holds one.

The library's tile once drew that file and the torrent card the follow's address: two posters for one film. Both then
drew the follow's, which was not the one Plex shows. The follow's stands in while no folder holds a file.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from personalscraper.acquire.follow_posters import poster_for, read_follow_posters
from personalscraper.app.library.poster import poster_of_medium
from personalscraper.app.library.reads import LibraryEntry
from personalscraper.app.trackers.downloads import HeldPoster
from personalscraper.http_v1.contract import V1_PREFIX
from personalscraper.http_v1.models.downloads import _poster as card_poster
from personalscraper.http_v1.models.library import _poster as tile_poster

#: An invented film: its provider number, and the two posters it has.
_TMDB = 990101
_FRENCH = "https://image.tmdb.org/t/p/w780/french-poster.jpg"
_FOLDER = f"/api/v1/media/tmdb/{_TMDB}/poster?kind=movie"


def _acquire_db(tmp_path: Path, rows: list[tuple[dict[str, object], str, str | None]]) -> Path:
    """Build an ``acquire.db`` holding only the follows' columns the read asks.

    Args:
        tmp_path: Where the file is made.
        rows: ``(media_ref, kind, poster_url)`` per follow, in id order.

    Returns:
        The file.
    """
    db_path = tmp_path / "acquire with space.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE followed_series (id INTEGER PRIMARY KEY, media_ref_json TEXT, kind TEXT, poster_url TEXT)"
    )
    conn.executemany(
        "INSERT INTO followed_series (media_ref_json, kind, poster_url) VALUES (?, ?, ?)",
        [(json.dumps(ref), kind, poster) for ref, kind, poster in rows],
    )
    conn.commit()
    conn.close()
    return db_path


def _entry(language_poster: str | None, local_poster: bool = True) -> LibraryEntry:
    """A library entry of the film, its folder holding a poster file or not."""
    return LibraryEntry(
        title="Invented Film",
        year=2031,
        kind="movie",
        category_id="movies",
        overview=None,
        ids={"tmdb": _TMDB},
        poster_url="https://image.tmdb.org/t/p/w780/nfo-first-thumb.jpg",
        local_poster=local_poster,
        language_poster_url=language_poster,
    )


def test_the_tile_draws_the_folder_file_before_the_follow_poster() -> None:
    """A film whose folder holds a file is drawn with it, whatever address its follow kept."""
    assert tile_poster(_entry(_FRENCH)) == _FOLDER


def test_the_tile_falls_back_to_the_follow_poster() -> None:
    """A film whose folder holds no file is drawn with its follow's poster."""
    assert tile_poster(_entry(_FRENCH, local_poster=False)) == _FRENCH


def test_the_folder_file_is_asked_where_the_interface_serves_it() -> None:
    """The address the application writes is under the interface's own prefix."""
    assert _FOLDER.startswith(f"{V1_PREFIX}/media/")


def test_the_sheet_and_the_tile_share_the_derivation() -> None:
    """The one derivation: the folder's file, then the follow's poster, then the provider URL."""
    ids = {"tmdb": _TMDB}
    assert poster_of_medium("movie", ids, True, "https://provider/poster.jpg", _FRENCH) == _FOLDER
    assert poster_of_medium("movie", ids, False, "https://provider/poster.jpg", _FRENCH) == _FRENCH
    assert poster_of_medium("movie", ids, True, "https://provider/poster.jpg", None) == _FOLDER
    assert poster_of_medium("movie", ids, False, "https://provider/poster.jpg", None) == "https://provider/poster.jpg"


class _Entry:
    """A download as the card's poster reads it."""

    def __init__(self, poster: str | None, held: HeldPoster | None) -> None:
        """Hold the two fields.

        Args:
            poster: The follow's poster.
            held: What the library holds to draw the medium with.
        """
        self.poster = poster
        self.held_poster = held


def test_a_card_without_a_follow_poster_draws_what_the_tile_draws() -> None:
    """A torrent with no poster of its read draws its medium as the library's tile does."""
    held = HeldPoster(
        kind="movie", ids={"tmdb": _TMDB}, folder_poster=True, provider_url=None, language_poster_url=None
    )

    assert card_poster(_Entry(None, held)) == tile_poster(_entry(None)) == _FOLDER  # type: ignore[arg-type]
    assert card_poster(_Entry(_FOLDER, held)) == tile_poster(_entry(_FRENCH)) == _FOLDER  # type: ignore[arg-type]
    assert card_poster(_Entry(None, None)) is None  # type: ignore[arg-type]


def test_the_follow_posters_are_read_by_each_id_of_the_medium(tmp_path: Path) -> None:
    """Each follow's poster is found by any id of its medium, removed follows included, the latest winning."""
    db_path = _acquire_db(
        tmp_path,
        [
            ({"tvdb_id": None, "tmdb_id": _TMDB, "imdb_id": None}, "movie", "https://image.tmdb.org/old.jpg"),
            ({"tvdb_id": 7001, "tmdb_id": 7002, "imdb_id": "tt7003"}, "show", "https://artworks.thetvdb.com/show.jpg"),
            ({"tvdb_id": None, "tmdb_id": _TMDB, "imdb_id": None}, "movie", _FRENCH),
            ({"tvdb_id": None, "tmdb_id": 7100, "imdb_id": None}, "movie", None),
        ],
    )

    posters = read_follow_posters(db_path)

    assert poster_for(posters, "movie", {"tmdb": _TMDB}) == _FRENCH
    assert poster_for(posters, "show", {"imdb": "tt7003"}) == "https://artworks.thetvdb.com/show.jpg"
    # A film and a show can share a number: the show's poster is never the film's.
    assert poster_for(posters, "movie", {"tmdb": 7002}) is None
    assert poster_for(posters, "movie", {"tmdb": 7100}) is None


def test_an_unreadable_store_answers_no_poster(tmp_path: Path) -> None:
    """A store that is absent answers nothing: every screen then draws the folder's file."""
    assert read_follow_posters(tmp_path / "absent.db") == {}


def test_only_an_https_poster_is_handed_to_a_browser() -> None:
    """A stored address that is not ``https`` is never served."""
    assert poster_for({("movie", "tmdb", "1"): "http://image.tmdb.org/plain.jpg"}, "movie", {"tmdb": 1}) is None
