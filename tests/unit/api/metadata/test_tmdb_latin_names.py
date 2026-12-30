"""The people TMDB names in another script than Latin: their English name, asked for them alone (2026-12-30).

TMDB answers a person's native name when it holds none in French: 251 names of 57 films of the library, « 于仁泰 » for
the Ronny Yu whose English answer it holds.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

import pytest

from personalscraper.api._contracts import ApiError
from personalscraper.api.metadata.tmdb import TMDBClient


class _Transport:
    """TMDB, answering by language."""

    def __init__(self, french: dict[str, Any], english: dict[str, Any] | ApiError) -> None:
        """Pose the answers.

        Args:
            french: What it answers in French.
            english: What it answers in English, or how it fails.
        """
        self._answers = {"fr-FR": french, "en-US": english}
        self.asked: list[tuple[str, str]] = []

    def get(self, path: str, *, params: dict[str, Any]) -> dict[str, Any]:
        """Answer a call.

        Args:
            path: Its path.
            params: Its parameters.

        Returns:
            The body posed for its language.

        Raises:
            ApiError: The test posed one.
        """
        self.asked.append((path, params["language"]))
        answer = self._answers[params["language"]]
        if isinstance(answer, ApiError):
            raise answer
        return deepcopy(answer)


def _film(lead: str, director: str) -> dict[str, Any]:
    """A film's answer.

    Args:
        lead: Its lead's name.
        director: Its director's.

    Returns:
        The body.
    """
    cast = [{"id": 1, "name": lead, "character": "Hua Mulan"}, {"id": 2, "name": "Éric Ékwé", "character": "X"}]
    crew = [{"id": 3, "name": director, "job": "Director"}, {"id": 4, "name": "山田", "job": "Producer"}]
    return {"id": 9, "title": "F", "credits": {"cast": cast, "crew": crew}}


def test_a_name_in_another_script_takes_its_english_spelling() -> None:
    """The same person's, one more call; the others, their roles and their order stay."""
    transport = _Transport(_film("刘亦菲", "于仁泰"), _film("Liu Yifei", "Ronny Yu"))

    details = TMDBClient(transport).get_movie(9)  # type: ignore[arg-type]

    assert [(one.name, one.role) for one in details.cast] == [("Liu Yifei", "Hua Mulan"), ("Éric Ékwé", "X")]
    assert details.directors == ["Ronny Yu"]
    assert transport.asked == [("/movie/9", "fr-FR"), ("/movie/9", "en-US")]


def test_a_show_s_creators_and_cast_take_theirs() -> None:
    """« Goblin » : TMDB names one of its two creators in Korean."""

    def show(actor: str, creator: str) -> dict[str, Any]:
        cast = [{"id": 5, "name": actor, "roles": [{"character": "Y"}]}]
        return {"id": 8, "name": "S", "first_air_date": "", "created_by": [{"id": 6, "name": creator}]} | {
            "aggregate_credits": {"cast": cast}
        }

    transport = _Transport(show("김성겸", "김은숙"), show("Kim Seong-gyeom", "Kim Eun-sook"))

    details = TMDBClient(transport).get_tv(8)  # type: ignore[arg-type]

    assert ([one.name for one in details.cast], details.creators) == (["Kim Seong-gyeom"], ["Kim Eun-sook"])


def test_a_film_whose_people_are_all_readable_costs_one_call() -> None:
    """A producer no sheet names does not count."""
    transport = _Transport(_film("Liu Yifei", "Ronny Yu"), {})

    TMDBClient(transport).get_movie(9)  # type: ignore[arg-type]

    assert transport.asked == [("/movie/9", "fr-FR")]


@pytest.mark.parametrize(
    "english",
    [_film("刘亦菲", "Ronny Yu") | {"credits": {}}, ApiError(provider="tmdb", http_status=503, message="down")],
    ids=["no spelling", "outage"],
)
def test_the_native_name_stands_when_english_gives_none(english: dict[str, Any] | ApiError) -> None:
    """The sheet answers all the same."""
    transport = _Transport(_film("刘亦菲", "于仁泰"), english)

    details = TMDBClient(transport).get_movie(9)  # type: ignore[arg-type]

    assert (details.cast[0].name, details.directors) == ("刘亦菲", ["于仁泰"])
