"""TMDB's catalogue read by criterion: what is asked, what is kept, and that a failure is never an empty answer."""

from __future__ import annotations

from typing import Any

import pytest

from personalscraper.api._contracts import ApiError, MediaType
from personalscraper.api.metadata._tmdb_catalogue import NamedSubject, TmdbCatalogueReads


class _Transport:
    """Answers each path from what the test poses, and records what was asked."""

    def __init__(self, answers: dict[str, Any]) -> None:
        """Pose the answers.

        Args:
            answers: The body per path; a list is one body per page; an exception is raised.
        """
        self.answers = answers
        self.asked: list[tuple[str, dict[str, Any]]] = []

    def get(self, path: str, params: dict[str, Any]) -> Any:
        """Answer one call.

        Args:
            path: The endpoint.
            params: Its parameters.

        Returns:
            The body posed.

        Raises:
            ApiError: The test posed one.
        """
        self.asked.append((path, params))
        answer = self.answers[path]
        if isinstance(answer, ApiError):
            raise answer
        return answer[params["page"] - 1] if isinstance(answer, list) else answer


def _reads(answers: dict[str, Any]) -> tuple[TmdbCatalogueReads, _Transport]:
    """Build the reads over posed answers.

    Args:
        answers: The body per path.

    Returns:
        The reads and their transport.
    """
    reads, transport = TmdbCatalogueReads(), _Transport(answers)
    reads._transport = transport  # type: ignore[assignment]
    reads._language = "fr-FR"
    return reads, transport


def _film(tmdb_id: int, title: str = "A Film", **more: object) -> dict[str, object]:
    """One raw film.

    Args:
        tmdb_id: Its id.
        title: Its title.
        **more: Other fields.

    Returns:
        The item.
    """
    return {"id": tmdb_id, "title": title, "original_title": title, "release_date": "2020-01-02", **more}


def test_a_studio_is_read_page_by_page_until_the_bound() -> None:
    """The pages stop at the bound, and the total is the provider's, not what was read."""
    pages = [{"results": [_film(n)], "total_pages": 9, "total_results": 171} for n in (1, 2, 3)]
    reads, transport = _reads({"/discover/movie": pages})
    found = reads.studio_titles(41077, MediaType.MOVIE, released_to="2026-12-28", max_pages=2)
    assert [one.tmdb_id for one in found.titles] == [1, 2]
    assert found.total == 171
    assert [asked[1]["page"] for asked in transport.asked] == [1, 2]
    assert transport.asked[0][1]["with_companies"] == 41077
    assert transport.asked[0][1]["primary_release_date.lte"] == "2026-12-28"


def test_a_studio_s_shows_are_dated_by_their_first_airing() -> None:
    """The shows' endpoint names its date and its title otherwise."""
    body = {"results": [{"id": 7, "name": "A Show", "first_air_date": ""}], "total_pages": 1, "total_results": 1}
    reads, transport = _reads({"/discover/tv": [body]})
    (show,) = reads.studio_titles(1, MediaType.TV, released_from="2026-01-01", max_pages=3).titles
    assert (show.title, show.release_date, show.media_type) == ("A Show", None, MediaType.TV)
    assert transport.asked[0][1]["first_air_date.gte"] == "2026-01-01"
    assert len(transport.asked) == 1


def test_a_director_s_films_are_the_ones_directed_once_each() -> None:
    """A film written by the person is not directed by it, and one credited twice is one film."""
    crew = [
        {**_film(1), "job": "Director"},
        {**_film(1), "job": "Director"},
        {**_film(2), "job": "Writer"},
        {**_film(3, adult=True), "job": "Director"},
    ]
    reads, _ = _reads({"/person/525/movie_credits": {"crew": crew, "cast": [_film(4)]}})
    assert [one.tmdb_id for one in reads.directed_films(525).titles] == [1]


def test_an_imdb_id_names_a_film_or_a_show_or_nothing_yet() -> None:
    """An id TMDB does not know yet is an empty answer, not a failure."""
    reads, transport = _reads(
        {
            "/find/tt0133093": {"movie_results": [_film(603, "The Matrix")], "tv_results": []},
            "/find/tt9999999": {"movie_results": [], "tv_results": []},
        }
    )
    assert [one.tmdb_id for one in reads.titles_by_imdb("tt0133093").titles] == [603]
    assert reads.titles_by_imdb("tt9999999").titles == ()
    assert transport.asked[0][1]["external_source"] == "imdb_id"


def test_a_show_s_record_gives_its_other_ids_and_its_episodes() -> None:
    """One call gives both."""
    body = {"number_of_episodes": 62, "external_ids": {"tvdb_id": 81189, "imdb_id": "tt0903747"}}
    reads, transport = _reads({"/tv/1396": body})
    facts = reads.show_facts(1396)
    assert (facts.external_ids["tvdb"], facts.external_ids["imdb"], facts.episodes) == ("81189", "tt0903747", 62)
    assert len(transport.asked) == 1


def test_the_people_known_for_directing_come_first() -> None:
    """A namesake who acts is still offered, after."""
    people = [
        {"id": 1, "name": "Same Name", "known_for_department": "Acting", "known_for": [{"title": "One"}]},
        {
            "id": 2,
            "name": "Same Name",
            "known_for_department": "Directing",
            "known_for": [{"title": "Two"}, {"name": "Three"}, {"title": "Four"}],
        },
    ]
    reads, _ = _reads({"/search/person": {"results": people}})
    assert reads.find_directors("same") == [
        NamedSubject(2, "Same Name", "Two · Three"),
        NamedSubject(1, "Same Name", "One"),
    ]


def test_a_failure_is_raised_never_read_as_nothing() -> None:
    """An outage read as « no title » would tell a person their rule matches nothing."""
    reads, _ = _reads({"/collection/10": ApiError(provider="tmdb", http_status=503, message="down")})
    with pytest.raises(ApiError):
        reads.collection_films(10)


def test_a_list_read_to_its_end_counts_what_was_kept() -> None:
    """An entry with no title is not a title left unread: « one read of two » would be false."""
    body = {"results": [_film(1), {"id": 2, "title": ""}], "total_pages": 1, "total_results": 2}
    reads, _ = _reads({"/discover/movie": body})
    assert reads.studio_titles(9, MediaType.MOVIE).total == 1


def test_a_film_s_record_is_read_in_one_call() -> None:
    """The ids the library or a refusal may know it by, and its date as it stands."""
    ids = {"imdb_id": "tt0133093", "tvdb_id": None}
    reads, transport = _reads({"/movie/603": {"id": 603, "release_date": "1999-03-31", "external_ids": ids}})
    facts = reads.film_facts(603)
    assert (facts.external_ids, facts.release_date) == ({"imdb": "tt0133093"}, "1999-03-31")
    assert len(transport.asked) == 1


def test_a_film_whose_date_was_withdrawn_has_none() -> None:
    """TMDB empties the field."""
    reads, _ = _reads({"/movie/603": {"id": 603, "release_date": ""}})
    assert (reads.film_facts(603).external_ids, reads.film_facts(603).release_date) == ({}, None)


@pytest.mark.parametrize(
    "broken",
    [
        {"total_pages": 3, "total_results": 50},
        {"results": None, "total_pages": 3, "total_results": 50},
        {"results": [], "total_results": 50},
        {"results": [_film(2)], "total_pages": "3", "total_results": 50},
    ],
)
def test_a_page_that_cannot_be_read_is_a_failure_never_the_end(broken: dict[str, Any]) -> None:
    """Taken for the end, the titles after it would be missing with nothing said."""
    first = {"results": [_film(1)], "total_pages": 3, "total_results": 50}
    reads, _ = _reads({"/discover/movie": [first, broken, first]})
    with pytest.raises(ApiError):
        reads.studio_titles(1, MediaType.MOVIE, max_pages=3)


def test_an_empty_page_before_the_last_is_not_the_end() -> None:
    """The next one is read, and what the provider counts still says that some is missing."""
    pages = [
        {"results": [_film(1)], "total_pages": 3, "total_results": 50},
        {"results": [], "total_pages": 3, "total_results": 50},
        {"results": [_film(3)], "total_pages": 3, "total_results": 50},
    ]
    reads, _ = _reads({"/discover/movie": pages})
    found = reads.studio_titles(1, MediaType.MOVIE, max_pages=5)
    assert ([one.tmdb_id for one in found.titles], found.total) == ([1, 3], 50)


def test_no_title_at_all_is_an_answer() -> None:
    """TMDB counts no page, or one, when it finds nothing."""
    for pages in (0, 1):
        reads, _ = _reads({"/search/movie": {"results": [], "total_pages": pages, "total_results": 0}})
        assert reads.named_titles("nothing", MediaType.MOVIE, max_pages=3).total == 0
