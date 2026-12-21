"""A TMDB id reaches the NFO of a TVDB-canonical show once TMDB confirms it serves that series.

The Q5=B external-ids pass (``run_external_ids_pass``) asks every non-canonical family's client
for ``validate_id``. For a TVDB-canonical show the TMDB id (the cross-reference TVDB supplied) is
one of those families, but the real ``TMDBClient`` had no ``validate_id``: the call died on an
``AttributeError``, the pass dropped the TMDB id, and the write then stored ``""`` in its place, so
the show NFO lost an id it had.

Every test drives the real ``TMDBClient`` over a fixture transport (the golden Breaking Bad
sample, tmdb 1396, first aired 2008): no live call.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from personalscraper.api._contracts import ApiError
from personalscraper.api.metadata.tmdb import TMDBClient
from personalscraper.scraper._xref import run_external_ids_pass

_SAMPLE = json.loads(Path("docs/reference/_samples/tmdb/tv_details.json").read_text(encoding="utf-8"))
_SERIES_ID = 1396
_TITLE = "Breaking Bad"
_YEAR = 2008
_NOT_FOUND = ApiError(provider="TMDB", http_status=404, message="The resource you requested could not be found.")


def _client(
    *,
    name: str = "Breaking Bad",
    original_name: str = "Breaking Bad",
    first_air_date: str | None = "2008-01-20",
    served_id: int = _SERIES_ID,
    aliases: tuple[str, ...] = (),
    failure: BaseException | None = None,
) -> TMDBClient:
    """A real TMDBClient over a transport that serves the sample series at ``/tv/1396`` only.

    Args:
        name: ``name`` of the served record (the client's language).
        original_name: ``original_name`` of the served record.
        first_air_date: ``first_air_date`` of the served record; ``None`` removes the field.
        served_id: ``id`` of the served record (TMDB always carries one).
        aliases: Titles listed in the record's ``alternative_titles``.
        failure: Raised by every request instead of serving (outage, 5xx, breaker...).

    Returns:
        The client; any other path than ``/tv/1396`` answers 404 like a retired id.
    """
    payload = copy.deepcopy(_SAMPLE)
    payload["name"] = name
    payload["original_name"] = original_name
    if first_air_date is None:
        payload.pop("first_air_date")
    else:
        payload["first_air_date"] = first_air_date
    payload["id"] = served_id
    payload["alternative_titles"] = {"results": [{"iso_3166_1": "FR", "title": t, "type": ""} for t in aliases]}

    def get(path: str, params: Any = None) -> dict[str, Any]:
        if failure is not None:
            raise failure
        if path == f"/tv/{_SERIES_ID}":
            return payload
        raise _NOT_FOUND

    transport = MagicMock()
    transport.get.side_effect = get
    return TMDBClient(transport=transport, language="fr-FR")


def _registry(tmdb: TMDBClient) -> Any:
    """A registry whose ``tmdb`` family is ``tmdb`` (the ``tvdb`` one is never asked here)."""
    registry: Any = MagicMock()
    registry.get.side_effect = lambda family: tmdb
    return registry


def _pass(tmdb: TMDBClient, *, year: int | None = _YEAR, title: str = _TITLE) -> dict[str, str]:
    """Run the pass for a TVDB-canonical show whose TMDB cross-reference is 1396."""
    effective, _ = run_external_ids_pass(
        canonical_provider="tvdb",
        ids={"tvdb": "81189", "tmdb": "1396"},
        expected_title=title,
        expected_year=year,
        registry=_registry(tmdb),
        imdb_client=None,
        rt_client=None,
        base_notation=None,
    )
    return effective


def test_a_tvdb_canonical_show_keeps_the_tmdb_id_tmdb_serves() -> None:
    """The regression: TMDB serves the series, so its id stays in the effective ids (it used to be dropped)."""
    effective = _pass(_client())

    assert effective == {"tvdb": "81189", "tmdb": "1396"}


@pytest.mark.parametrize(
    ("client_kwargs", "year", "title", "expected"),
    [
        pytest.param({}, 2008, _TITLE, True, id="same-title-same-year"),
        pytest.param({}, 2009, _TITLE, True, id="year-plus-1-accepted"),
        pytest.param({}, 2007, _TITLE, True, id="year-minus-1-accepted"),
        pytest.param({}, 2010, _TITLE, False, id="year-plus-2-refused"),
        pytest.param({}, 2006, _TITLE, False, id="year-minus-2-refused"),
        pytest.param({}, None, _TITLE, True, id="expected-year-none-title-decides-ok"),
        pytest.param({}, None, "Better Call Saul", False, id="expected-year-none-title-wrong"),
        pytest.param({"first_air_date": None}, 2008, _TITLE, True, id="tmdb-year-missing-title-ok"),
        pytest.param({"first_air_date": None}, 2008, "Better Call Saul", False, id="tmdb-year-missing-title-wrong"),
        pytest.param({}, 2008, "Better Call Saul", False, id="other-title-same-year"),
        pytest.param({}, 2008, "", False, id="empty-expected-title"),
        pytest.param({"served_id": 9999}, 2008, _TITLE, False, id="tmdb-redirects-to-another-record"),
        pytest.param(
            {"name": "Le Chemin du Crime", "original_name": "Breaking Bad"},
            2008,
            _TITLE,
            True,
            id="title-matches-the-original-name",
        ),
        pytest.param(
            {"name": "Le Chemin du Crime", "original_name": "Le Chemin du Crime", "aliases": ("Breaking Bad",)},
            2008,
            _TITLE,
            True,
            id="title-matches-an-alias",
        ),
        pytest.param(
            {"name": "BREAKING bad", "original_name": "Ruptura Total"},
            2008,
            "ruptura total",
            True,
            id="case-ignored",
        ),
    ],
)
def test_validate_id_confirms_only_the_series_the_scraper_expects(
    client_kwargs: dict[str, Any], year: int | None, title: str, expected: bool
) -> None:
    """``validate_id`` is True iff TMDB serves that very series under a matching title (and year when known)."""
    assert _client(**client_kwargs).validate_id("1396", title, year) is expected


def test_validate_id_refuses_an_id_tmdb_does_not_serve() -> None:
    """A 404 means « this id does not exist »: the answer is False, the pass drops the id."""
    assert _client().validate_id("424242", _TITLE, _YEAR) is False


def test_the_pass_drops_a_tmdb_id_tmdb_does_not_serve() -> None:
    """A retired TMDB cross-reference is left out of the effective ids (Q5=B), never invented."""
    effective, _ = run_external_ids_pass(
        canonical_provider="tvdb",
        ids={"tvdb": "81189", "tmdb": "424242"},
        expected_title=_TITLE,
        expected_year=_YEAR,
        registry=_registry(_client()),
        imdb_client=None,
        rt_client=None,
        base_notation=None,
    )

    assert effective == {"tvdb": "81189"}


@pytest.mark.parametrize("provider_id", ["", "abc", "12 34"])
def test_validate_id_refuses_a_non_numeric_id(provider_id: str) -> None:
    """A non-numeric id is not a TMDB id: False, and no request is made."""
    client = _client()

    assert client.validate_id(provider_id, _TITLE, _YEAR) is False
    client._transport.get.assert_not_called()  # type: ignore[attr-defined]


def test_validate_id_propagates_a_failure_that_is_not_an_answer() -> None:
    """An outage is neither a confirmation nor a refusal: the exception reaches the caller."""
    failure = ApiError(provider="TMDB", http_status=503, message="Service Unavailable")

    with pytest.raises(ApiError) as caught:
        _client(failure=failure).validate_id("1396", _TITLE, _YEAR)

    assert caught.value.http_status == 503


def test_the_pass_keeps_its_previous_behaviour_when_tmdb_is_unavailable(caplog: pytest.LogCaptureFixture) -> None:
    """During an outage the pass logs its ``xref_validate_id_failed`` warning and leaves the id out, as before."""
    effective = _pass(_client(failure=TimeoutError("timed out")))

    assert effective == {"tvdb": "81189"}
    assert "xref_validate_id_failed" in caplog.text


# ---------------------------------------------------------------------------
# The family: a client that cannot validate must not make the pass drop an id it never checked.
# ---------------------------------------------------------------------------


class _NoValidator:
    """A wired client of a family that does not answer ``validate_id`` (what ``TMDBClient`` was)."""


def test_a_client_that_cannot_validate_leaves_its_id_unvalidated_not_dropped() -> None:
    """No contract to confirm an id means it was never checked: it is kept like an unwired family's."""
    registry: Any = MagicMock()
    registry.get.side_effect = lambda family: _NoValidator()

    effective, _ = run_external_ids_pass(
        canonical_provider="tvdb",
        ids={"tvdb": "81189", "tmdb": "1396"},
        expected_title=_TITLE,
        expected_year=_YEAR,
        registry=registry,
        imdb_client=None,
        rt_client=None,
        base_notation=None,
    )

    assert effective == {"tvdb": "81189", "tmdb": "1396"}


# ---------------------------------------------------------------------------
# No write sets an id to the empty string.
# ---------------------------------------------------------------------------


def test_apply_effective_id_writes_the_confirmed_id() -> None:
    """A family the pass kept is written under its key."""
    from personalscraper.scraper._xref import apply_effective_id

    target: dict[str, Any] = {"id": 1396}

    apply_effective_id(target, "id", {"tmdb": "1396"}, "tmdb")

    assert target["id"] == "1396"


def test_apply_effective_id_marks_a_dropped_id_missing_not_blank() -> None:
    """A family the pass dropped is the project's « missing id » (``None``), never ``""``."""
    from personalscraper.scraper._xref import apply_effective_id

    target: dict[str, Any] = {"tvdb_id": 42}

    apply_effective_id(target, "tvdb_id", {"tmdb": "1396"}, "tvdb")

    assert target["tvdb_id"] is None
    assert target["tvdb_id"] != ""


def _service(mixin: type, tmdb: TMDBClient) -> Any:
    """A bare service of ``mixin`` carrying only what ``_apply_external_ids`` reads."""

    class _Service(mixin):  # type: ignore[misc, valid-type]
        _registry = _registry(tmdb)
        _imdb = None
        _rotten_tomatoes = None

    return _Service()


def test_the_tv_write_keeps_the_tmdb_id_of_a_tvdb_canonical_show() -> None:
    """End to end through the TV write: the NFO payload still carries TMDB's id (it used to become ``""``)."""
    from personalscraper.scraper._match_score import MatchResult
    from personalscraper.scraper.tv_service_write import TvServiceWriteMixin

    show_data: dict[str, Any] = {"id": 1396, "external_ids": {"tvdb_id": 81189}}
    match = MatchResult(api_id=81189, api_title=_TITLE, api_year=_YEAR, confidence=1.0, source="tvdb")

    _service(TvServiceWriteMixin, _client())._apply_external_ids(show_data, match, _YEAR)

    assert show_data["id"] == "1396"
    assert show_data["external_ids"]["tvdb_id"] == "81189"


def test_the_tv_write_never_stores_a_blank_id_for_a_dropped_one() -> None:
    """A TMDB id TMDB refuses is missing (``None``) in the payload, not ``""``."""
    from personalscraper.scraper._match_score import MatchResult
    from personalscraper.scraper.tv_service_write import TvServiceWriteMixin

    show_data: dict[str, Any] = {"id": 424242, "external_ids": {"tvdb_id": 81189}}
    match = MatchResult(api_id=81189, api_title=_TITLE, api_year=_YEAR, confidence=1.0, source="tvdb")

    _service(TvServiceWriteMixin, _client())._apply_external_ids(show_data, match, _YEAR)

    assert show_data["id"] is None


# ---------------------------------------------------------------------------
# The assembled Scraper runs the TV pass for a show, not the movie one.
# ---------------------------------------------------------------------------


def test_the_scraper_validates_the_tmdb_id_of_a_tvdb_canonical_show() -> None:
    """Through the real ``Scraper`` the TV write confirms TMDB's id with TMDB before the NFO carries it.

    ``MovieServiceMixin`` and ``TvServiceWriteMixin`` both defined ``_apply_external_ids``, and
    ``Scraper`` lists the movie mixin first: the TV write ran the movie pass (TMDB hard-wired
    canonical, no TVDB id), so a TVDB-canonical show's TMDB id was never asked of TMDB and a
    retired or wrong id went straight into ``tvshow.nfo``. The tests above drive the TV mixin
    alone, which hid it.
    """
    from personalscraper.scraper._match_score import MatchResult
    from personalscraper.scraper.orchestrator import Scraper

    tmdb = _client()
    show_data: dict[str, Any] = {"id": 424242, "external_ids": {"tvdb_id": 81189}}
    match = MatchResult(api_id=81189, api_title=_TITLE, api_year=_YEAR, confidence=1.0, source="tvdb")

    class _AssembledScraper(Scraper):
        _registry = _registry(tmdb)
        _imdb = None
        _rotten_tomatoes = None

        def __init__(self) -> None:
            """Skip the provider boot: only the attributes ``_apply_external_ids`` reads are set."""

    _AssembledScraper()._apply_external_ids(show_data, match, _YEAR)

    assert show_data["id"] is None
    assert show_data["external_ids"]["tvdb_id"] == "81189"
