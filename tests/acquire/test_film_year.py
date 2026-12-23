"""``tmdb_film_year``: a film's year read from TMDB, a failure never read as « no year » (row 851)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from personalscraper.acquire.film_year import FilmYearUnresolved, tmdb_film_year
from personalscraper.core._contracts import ApiError, CircuitOpenError
from personalscraper.core.identity import MediaRef

FILM = MediaRef(tmdb_id=990040)


def _registry(tmdb: object) -> MagicMock:
    """A metadata registry serving *tmdb* under ``tmdb``."""
    registry = MagicMock()
    registry.get.side_effect = lambda name: tmdb if name == "tmdb" else None
    return registry


def _tmdb(*, year: object = None, fail: Exception | None = None) -> MagicMock:
    """A TMDB client answering a film of *year*, or raising *fail*."""
    tmdb = MagicMock()
    if fail is not None:
        tmdb.get_movie.side_effect = fail
    else:
        tmdb.get_movie.return_value = SimpleNamespace(year=year)
    return tmdb


class TestTmdbFilmYear:
    """The reader answers the year, ``None`` for no year, and raises for a failed read."""

    def test_the_year_is_read_by_the_film_s_own_id(self) -> None:
        """TMDB's year is returned, asked with the film's TMDB id."""
        tmdb = _tmdb(year=2031)
        assert tmdb_film_year(_registry(tmdb))(FILM) == 2031
        tmdb.get_movie.assert_called_once_with(990040)

    def test_no_year_from_tmdb_is_none(self) -> None:
        """A film TMDB dates nowhere reads ``None``: the search runs under the word-for-word rule."""
        assert tmdb_film_year(_registry(_tmdb(year=None)))(FILM) is None

    def test_a_film_with_no_tmdb_id_asks_nothing(self) -> None:
        """No TMDB id: nothing to read the year by, ``None`` and no call."""
        tmdb = _tmdb(year=2031)
        assert tmdb_film_year(_registry(tmdb))(MediaRef(imdb_id="tt9900400")) is None
        tmdb.get_movie.assert_not_called()

    @pytest.mark.parametrize(
        "failure",
        [
            ApiError(provider="tmdb", http_status=503, message="unavailable"),
            CircuitOpenError("tmdb", 60.0),
        ],
        ids=["api-error", "circuit-open"],
    )
    def test_a_failed_read_raises(self, failure: Exception) -> None:
        """A failed call, an open circuit included, is « not read », never « no year »."""
        with pytest.raises(FilmYearUnresolved):
            tmdb_film_year(_registry(_tmdb(fail=failure)))(FILM)

    def test_no_tmdb_in_the_registry_raises(self) -> None:
        """A registry with no TMDB cannot read the year: the film is not searched."""
        registry = MagicMock()
        registry.get.side_effect = KeyError("tmdb")
        with pytest.raises(FilmYearUnresolved):
            tmdb_film_year(registry)(FILM)
