"""TMDB's reads behind the exploration pages: one title a row, its place in the person's list, and what is asked."""

from __future__ import annotations

from typing import Any

import pytest

from personalscraper.api._contracts import ApiError, MediaType
from personalscraper.api.metadata._tmdb_catalogue import person_credits
from personalscraper.api.metadata._tmdb_explore import TmdbExploreReads
from personalscraper.api.metadata._tmdb_parsers import parse_media_details
from tests.unit.api.metadata.test_tmdb_catalogue import _Transport


def _reads(answers: dict[str, Any]) -> tuple[TmdbExploreReads, _Transport]:
    """The reads over posed answers."""
    reads, transport = TmdbExploreReads(), _Transport(answers)
    reads._transport = transport  # type: ignore[assignment]
    reads._language = "fr-FR"
    return reads, transport


def _cast(tmdb_id: int, character: str = "Someone", **more: object) -> dict[str, Any]:
    """One acting credit of a film."""
    return {"id": tmdb_id, "media_type": "movie", "title": f"Film {tmdb_id}", "character": character, **more}


def test_a_title_is_listed_once_with_its_parts_joined_and_its_best_place() -> None:
    """Two parts in one film are one row; an appearance as oneself beside a real part leaves it among the parts."""
    credits = {"cast": [_cast(1, "Self"), _cast(1, "Anna"), _cast(1, "Anna"), _cast(2, order=40)]}
    first, second = person_credits(credits, "acting")
    assert (first.title.tmdb_id, first.roles, first.group) == (1, ("Self", "Anna"), "main")
    assert second.group == "minor"


@pytest.mark.parametrize(
    ("entry", "group"),
    [
        (_cast(1, "Herself (archive footage)"), "self"),
        (_cast(1, "Host", media_type="tv", genre_ids=[10764], name="A Show"), "self"),
        (_cast(1, "Narrator (voice)", genre_ids=[18]), "minor"),
        (_cast(1, "The Fox (voice)", genre_ids=[16]), "main"),
        (_cast(1, media_type="tv", name="A Show", episode_count=1), "minor"),
        (_cast(1, order=3), "main"),
    ],
)
def test_where_a_part_is_listed(entry: dict[str, Any], group: str) -> None:
    """Appearances, voices and small parts are set apart; a voice in animation is a real part."""
    (credit,) = person_credits({"cast": [entry]}, "acting")
    assert credit.group == group


def test_adult_titles_and_videos_are_left_out_and_a_job_reads_the_crew() -> None:
    """Neither is listed; directing is read from the crew's jobs."""
    credits = {
        "cast": [_cast(1, adult=True), _cast(2, video=True)],
        "crew": [
            {"id": 3, "media_type": "movie", "title": "Directed", "job": "Director"},
            {"id": 4, "media_type": "movie", "title": "Produced", "job": "Producer"},
        ],
    }
    assert person_credits(credits, "acting") == []
    assert [one.title.tmdb_id for one in person_credits(credits, "directing")] == [3]


def test_a_person_is_read_in_one_call() -> None:
    """Their record and every title come together; a job with no title is left out."""
    body = {
        "name": "Ann Invented",
        "known_for_department": "Acting",
        "birthday": "1980-01-01",
        "combined_credits": {"cast": [_cast(1)], "crew": []},
    }
    reads, transport = _reads({"/person/5": body})
    record = reads.person_record(5)
    assert (record.name, record.department, record.deathday, list(record.credits)) == (
        "Ann Invented",
        "Acting",
        None,
        ["acting"],
    )
    assert transport.asked == [("/person/5", {"language": "fr-FR", "append_to_response": "combined_credits"})]


def test_an_answer_that_is_no_person_is_a_failure() -> None:
    """Never a person with no title."""
    reads, _ = _reads({"/person/5": {"status_message": "?"}})
    with pytest.raises(ApiError):
        reads.person_record(5)


def test_a_company_page_asks_what_the_section_needs() -> None:
    """The known films of a studio: votes and length; a network's shows, by their own date, by network."""
    body = {"results": [{"id": 1, "title": "F"}, {"id": 2, "title": "V", "video": True}], "total_pages": 3}
    reads, transport = _reads({"/discover/movie": {**body, "total_results": 41}, "/discover/tv": _empty()})
    page = reads.company_page("studio", 420, MediaType.MOVIE, page=2, known_only=True, released_to="2027-01-01")
    assert ([one.tmdb_id for one in page.titles], page.page_count, page.total) == ([1], 3, 41)
    asked = transport.asked[0][1]
    assert (asked["with_companies"], asked["vote_count.gte"], asked["with_runtime.gte"]) == (420, 10, 60)
    assert (asked["primary_release_date.lte"], asked["sort_by"], asked["page"]) == (
        "2027-01-01",
        "primary_release_date.desc",
        2,
    )
    reads.company_page("network", 9, MediaType.TV, ascending=True, released_from="2027-01-02", year=2027)
    asked = transport.asked[1][1]
    assert (asked["with_networks"], asked["first_air_date.gte"], asked["sort_by"]) == (
        9,
        "2027-01-02",
        "first_air_date.asc",
    )
    assert asked["first_air_date_year"] == 2027
    assert "with_companies" not in asked


def _empty() -> dict[str, Any]:
    """A list with nothing in it."""
    return {"results": [], "total_pages": 0, "total_results": 0}


def test_a_company_s_record_names_its_owner() -> None:
    """The parent, when there is one."""
    body = {"name": "Small Studio", "origin_country": "BE", "parent_company": {"id": 2, "name": "Big"}}
    reads, _ = _reads({"/company/1": body})
    record = reads.company_record("studio", 1)
    assert (record.name, record.country, record.logo, record.parent_id, record.parent_name) == (
        "Small Studio",
        "BE",
        None,
        2,
        "Big",
    )


def test_a_sheet_s_answer_carries_the_ids_it_already_holds() -> None:
    """The people, studios and saga of a film, from the details TMDB answers."""
    details = parse_media_details(
        {
            "id": 10,
            "title": "F",
            "production_companies": [{"id": 420, "name": "A Studio", "logo_path": "/l.png"}],
            "belongs_to_collection": {"id": 9, "name": "A Saga"},
            "credits": {
                "crew": [{"id": 7, "name": "D", "job": "Director"}],
                "cast": [{"id": 8, "name": "A", "character": "C", "order": 0}],
            },
        },
        "movie",
    )
    assert [(one.id, one.name) for one in details.director_refs] == [(7, "D")]
    assert [member.person_id for member in details.cast] == [8]
    (studio,) = details.studios
    assert (studio.id, studio.image_url is not None) == (420, True)
    assert details.collection is not None and details.collection.id == 9
    assert details.networks == []


@pytest.mark.parametrize(
    ("media_type", "kept_out"),
    [(MediaType.MOVIE, "with_runtime.gte"), (MediaType.TV, "without_genres")],
)
def test_the_popular_page_asks_for_known_series_and_films(media_type: MediaType, kept_out: str) -> None:
    """Popularity first, votes enough, no adult title; a film's length, a show's programmes left out."""
    title = "name" if media_type == MediaType.TV else "title"
    reads, transport = _reads({f"/discover/{media_type}": {"results": [{"id": 7, title: "Invented"}]}})

    (one,) = reads.get_popular(media_type, 2)

    assert (one.provider, one.provider_id, one.title, one.media_type) == ("tmdb", "7", "Invented", media_type)
    _path, params = transport.asked[0]
    assert (params["sort_by"], params["page"], params["include_adult"]) == ("popularity.desc", 2, "false")
    assert params["vote_count.gte"] == 200 and kept_out in params


def test_a_saga_s_films_are_read_in_one_call() -> None:
    """Announced ones included; an adult title and one with no name are left out."""
    parts = [{"id": 1, "title": "One", "release_date": "2001-01-01"}, {"id": 2, "title": "Two", "release_date": ""}]
    left_out = [{"id": 3, "title": "Three", "adult": True}, {"id": 4, "title": ""}]
    reads, transport = _reads({"/collection/9": {"parts": [*parts, *left_out]}})
    assert [(one.tmdb_id, one.release_date) for one in reads.saga_films(9)] == [(1, "2001-01-01"), (2, None)]
    assert transport.asked == [("/collection/9", {"language": "fr-FR"})]


def test_an_answer_that_is_no_saga_is_a_failure() -> None:
    """Never an empty saga."""
    reads, _ = _reads({"/collection/9": {"id": 9}})
    with pytest.raises(ApiError):
        reads.saga_films(9)
