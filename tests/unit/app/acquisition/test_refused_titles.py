"""``Refusals``: a title is refused under any id it is known by, and a namesake's refusal is not its own."""

from __future__ import annotations

from personalscraper.acquire.provider_title import ProviderTitle
from personalscraper.app.acquisition.refused_titles import Refusals

_BY_SLUG = ("trakt", "shameless", "show")


def _show(tmdb_id: int, **more: object) -> ProviderTitle:
    """A show of one name."""
    return ProviderTitle("show", tmdb_id, "Shameless", "2011-01-09", **more)  # type: ignore[arg-type]


def test_a_title_is_refused_under_the_ids_its_card_carried() -> None:
    """A card's own id is a slug of another writing: the TMDB id beside it names the film."""
    refused = Refusals([(("trakt", "another-name-2027", "movie"), ("tmdb", "1", "movie"))])
    assert refused.of(ProviderTitle("movie", 1, "Film 1", "2027-01-05")) == [("trakt", "another-name-2027", "movie")]
    assert refused.of(ProviderTitle("movie", 2, "Film 2", "2027-01-05")) == []


def test_a_film_is_refused_by_its_title_and_year_alone() -> None:
    """The slug without the year would be any film of that name."""
    film = ProviderTitle("movie", 2, "Été à Paris", "2027-01-05")  # french-ok: an accented title
    assert Refusals([(("trakt", "ete-a-paris-2027", "movie"),)]).of(film)
    assert Refusals([(("trakt", "ete-a-paris", "movie"),)]).of(film) == []


def test_a_namesake_of_a_refused_show_is_not_refused() -> None:
    """An id that differs settles it, whichever provider gave it; the one refused is."""
    by_tmdb = Refusals([(_BY_SLUG, ("tmdb", "1", "show"))])
    assert by_tmdb.of(_show(1)) == [_BY_SLUG]
    assert by_tmdb.of(_show(2)) == []
    by_tvdb = Refusals([(_BY_SLUG, ("tvdb", "100", "show"))])
    assert by_tvdb.of(_show(2, tvdb_id=100)) == [_BY_SLUG]
    assert by_tvdb.of(_show(2, tvdb_id=200)) == []


def test_a_show_is_refused_by_its_title_and_year_alone() -> None:
    """No id is known of the refusal: a slug that says no year is any show of that name."""
    dated = ("trakt", "shameless-2011", "show")
    assert Refusals([(dated,)]).of(_show(1)) == [dated]
    assert Refusals([(_BY_SLUG,)]).of(_show(1)) == []
