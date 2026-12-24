"""A 404 on a film's own TMDB id is « no such film », not an outage (row 861, item 2).

``tmdb_film_year`` read every exception as « TMDB could not be read », so a film
removed from TMDB answered ``search_api_error`` for ever and was never searched
again. A 404 now reads « no year »: the search runs under the word-for-word title
rule. A 503, an open circuit and a 401 stay « not read »: the film is not searched.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from personalscraper.acquire.film_year import FilmYearUnresolved, tmdb_film_year
from personalscraper.core._contracts import ApiError, CircuitOpenError
from personalscraper.core.identity import MediaRef

FILM = MediaRef(tmdb_id=990041)


def _registry(failure: Exception | None, year: int | None = None) -> MagicMock:
    """A metadata registry whose TMDB client raises *failure*, or answers *year*.

    Args:
        failure: What ``get_movie`` raises, or ``None``.
        year: The year answered when nothing is raised.

    Returns:
        The registry.
    """
    tmdb = MagicMock()
    if failure is not None:
        tmdb.get_movie.side_effect = failure
    else:
        tmdb.get_movie.return_value = SimpleNamespace(year=year)
    registry = MagicMock()
    registry.get.side_effect = lambda name: tmdb if name == "tmdb" else None
    return registry


def test_a_404_reads_no_year() -> None:
    """TMDB has no such film: ``None``, and the search runs without a year."""
    failure = ApiError(provider="tmdb", http_status=404, message="The resource you requested could not be found.")
    assert tmdb_film_year(_registry(failure))(FILM) is None


@pytest.mark.parametrize(
    "failure",
    [
        ApiError(provider="tmdb", http_status=503, message="unavailable"),
        ApiError(provider="tmdb", http_status=401, message="invalid key"),
        CircuitOpenError("tmdb", 60.0),
    ],
    ids=["503", "401", "circuit-open"],
)
def test_an_outage_is_still_not_read(failure: Exception) -> None:
    """A 503, a refused key and an open circuit are not answers: the film is not searched."""
    with pytest.raises(FilmYearUnresolved):
        tmdb_film_year(_registry(failure))(FILM)
