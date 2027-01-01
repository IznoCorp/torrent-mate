"""A film's own record at TMDB: what is asked, what is kept, and that a failure is never an empty answer."""

from __future__ import annotations

from typing import Any

import pytest

from personalscraper.api._contracts import ApiError
from personalscraper.api.metadata._tmdb_catalogue import TmdbCatalogueReads


class _Transport:
    """Answers each path from what the test poses, and records what was asked."""

    def __init__(self, answers: dict[str, Any]) -> None:
        """Pose the answers.

        Args:
            answers: The body per path; an exception is raised.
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
        return answer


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


def test_a_failure_is_raised_never_read_as_nothing() -> None:
    """An outage read as « no fact » would be kept as the film's."""
    reads, _ = _reads({"/movie/603": ApiError(provider="tmdb", http_status=503, message="down")})
    with pytest.raises(ApiError):
        reads.film_facts(603)
