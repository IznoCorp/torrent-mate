"""A TMDB-supplied tvdb_id reaches the NFO only once TVDB confirms it serves that series.

TMDB's ``/tv/{id}/external_ids`` can keep a TVDB id long after TVDB retired it (Les Kassos
carried the dead 277455 while TVDB serves the show as 473631). The Q5=B external-ids pass
(``run_external_ids_pass``) is the one place that decides which non-canonical ids the NFO
carries; it asks the TVDB client's ``validate_id``. The real ``TVDBClient`` had no such method,
so the call died on an ``AttributeError`` and the pass dropped EVERY TMDB-supplied tvdb_id,
confirmed or not.

Every test drives the real ``TVDBClient`` over a fixture transport (the golden Breaking Bad
sample, tvdb 81189, first aired 2008, French translation overlay): no live call.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from personalscraper.api._contracts import ApiError, CircuitOpenError
from personalscraper.api.metadata.tvdb import TVDBClient
from personalscraper.scraper._xref import run_external_ids_pass

_SAMPLE = json.loads(Path("docs/reference/_samples/tvdb/series_extended.json").read_text(encoding="utf-8"))
_SERIES_ID = 81189
_TITLE = "Breaking Bad"
_YEAR = 2008
_NOT_FOUND = ApiError(provider="TVDB", http_status=404, message="Not Found")


def _client(
    *,
    translated_name: str = "",
    first_aired: str | None = "2008-01-20",
    served_id: int | None = _SERIES_ID,
    failure: BaseException | None = None,
    aliases: bool = True,
) -> TVDBClient:
    """A real TVDBClient over a transport that serves the sample series at ``/series/81189`` only.

    Args:
        translated_name: Name the ``fra`` translation endpoint returns (empty: no translation).
        first_aired: ``firstAired`` of the served series; ``None`` removes the field.
        served_id: ``id`` the served record carries; ``None`` removes the field.
        failure: Raised by every request instead of serving (outage, 5xx, breaker...).
        aliases: ``False`` removes the series' aliases.

    Returns:
        The client; any other path than ``/series/81189/...`` answers 404 like a retired id.
    """
    payload = copy.deepcopy(_SAMPLE)
    if first_aired is None:
        payload["data"].pop("firstAired")
    else:
        payload["data"]["firstAired"] = first_aired
    if not aliases:
        payload["data"]["aliases"] = []
    if served_id is None:
        payload["data"].pop("id")
    else:
        payload["data"]["id"] = served_id

    def get(path: str, params: Any = None) -> dict[str, Any]:
        if failure is not None:
            raise failure
        if path == f"/series/{_SERIES_ID}/extended":
            return payload
        if path == f"/series/{_SERIES_ID}/translations/fra":
            return {"status": "success", "data": {"name": translated_name, "overview": ""}}
        raise _NOT_FOUND

    transport = MagicMock()
    transport.get.side_effect = get
    client = TVDBClient.__new__(TVDBClient)
    client._api_key = "fake"  # type: ignore[attr-defined]
    client._tvdb_lang = "fra"  # type: ignore[attr-defined]
    client._language = "fr-FR"  # type: ignore[attr-defined]
    client._transport = transport  # type: ignore[attr-defined]
    return client


@pytest.mark.parametrize(
    ("serves", "tmdb_year", "expected_tvdb"),
    [
        pytest.param(True, 2008, "81189", id="tvdb-serves-the-series-so-the-id-is-written"),
        pytest.param(False, 2008, None, id="tvdb-answers-404-so-the-dead-id-is-left-out"),
        pytest.param(True, 1999, None, id="tvdb-serves-another-year-so-the-id-is-left-out"),
    ],
)
def test_tmdb_supplied_tvdb_id_is_written_only_when_tvdb_serves_that_series(
    serves: bool, tmdb_year: int, expected_tvdb: str | None
) -> None:
    """The pass keeps TMDB's tvdb_id when TVDB serves the series, and never invents or keeps another."""
    registry: Any = MagicMock()
    registry.get.side_effect = lambda family: _client(failure=None if serves else _NOT_FOUND)

    effective, _ = run_external_ids_pass(
        canonical_provider="tmdb",
        ids={"tvdb": "81189", "tmdb": "1396"},
        expected_title=_TITLE,
        expected_year=tmdb_year,
        registry=registry,
        imdb_client=None,
        rt_client=None,
        base_notation=None,
    )

    assert effective.get("tvdb") == expected_tvdb
    assert effective["tmdb"] == "1396"  # the canonical id is never touched


@pytest.mark.parametrize(
    ("provider_id", "title", "year", "client_kwargs", "confirmed"),
    [
        pytest.param("81189", _TITLE, 2008, {}, True, id="same-title-same-year"),
        # Year: at most one year apart, boundary on both sides.
        pytest.param("81189", _TITLE, 2009, {}, True, id="year-plus-1-accepted"),
        pytest.param("81189", _TITLE, 2007, {}, True, id="year-minus-1-accepted"),
        pytest.param("81189", _TITLE, 2010, {}, False, id="year-plus-2-refused"),
        pytest.param("81189", _TITLE, 2006, {}, False, id="year-minus-2-refused"),
        # Unknown years: the title decides.
        pytest.param("81189", _TITLE, None, {}, True, id="expected-year-none-title-ok"),
        pytest.param("81189", "Better Call Saul", None, {}, False, id="expected-year-none-title-wrong"),
        pytest.param("81189", _TITLE, 2008, {"first_aired": None}, True, id="tvdb-year-missing-title-ok"),
        pytest.param(
            "81189", "Better Call Saul", 2008, {"first_aired": None}, False, id="tvdb-year-missing-title-wrong"
        ),
        pytest.param("81189", _TITLE, None, {"first_aired": None}, True, id="both-years-unknown-title-ok"),
        pytest.param(
            "81189", "Better Call Saul", None, {"first_aired": None}, False, id="both-years-unknown-title-wrong"
        ),
        # Title: a served record of another show of the same year is refused; any TVDB title may match.
        pytest.param("81189", "Better Call Saul", 2008, {}, False, id="served-but-other-title-same-year"),
        pytest.param("81189", "", 2008, {}, False, id="empty-expected-title"),
        pytest.param("81189", "ruptura TOTAL", 2008, {}, True, id="title-matches-an-alias-case-and-accents-ignored"),
        pytest.param(
            "81189",
            "Le Chemin du Crime",
            2008,
            {"translated_name": "Le Chemin du Crime", "aliases": False},
            True,
            id="title-matches-the-fra-translation",
        ),
        pytest.param(
            "81189",
            _TITLE,
            2008,
            {"translated_name": "Le Chemin du Crime", "aliases": False},
            True,
            id="title-matches-the-default-name",
        ),
        # Identity of the record.
        pytest.param("99999", _TITLE, 2008, {}, False, id="requested-id-not-served-404"),
        pytest.param("81189", _TITLE, 2008, {"served_id": 12345}, False, id="served-record-carries-another-id"),
        pytest.param("81189", _TITLE, 2008, {"served_id": None}, True, id="served-record-without-id-field"),
        pytest.param("abc", _TITLE, 2008, {}, False, id="non-numeric-id"),
        pytest.param("", _TITLE, 2008, {}, False, id="empty-id"),
        pytest.param("81189", _TITLE, 2008, {"failure": _NOT_FOUND}, False, id="404-means-the-id-does-not-exist"),
    ],
)
def test_validate_id_confirms_only_the_served_series_under_its_title(
    provider_id: str, title: str, year: int | None, client_kwargs: dict[str, Any], confirmed: bool
) -> None:
    """``TVDBClient.validate_id`` answers True only for the very series, by title, within one year."""
    assert _client(**client_kwargs).validate_id(provider_id, title, year) is confirmed


@pytest.mark.parametrize(
    "failure",
    [
        pytest.param(ApiError(provider="TVDB", http_status=500, message="boom"), id="5xx"),
        pytest.param(ApiError(provider="TVDB", http_status=401, message="bad key"), id="auth"),
        pytest.param(CircuitOpenError("tvdb", 30.0), id="breaker-open"),
        pytest.param(TimeoutError("timed out"), id="timeout"),
    ],
)
def test_validate_id_does_not_decide_when_tvdb_is_unavailable(failure: BaseException) -> None:
    """An outage is no answer about the id: the failure propagates to the pass, which warns as before."""
    with pytest.raises(type(failure)):
        _client(failure=failure).validate_id("81189", _TITLE, _YEAR)


def test_the_pass_keeps_its_previous_behaviour_when_tvdb_is_unavailable(caplog: pytest.LogCaptureFixture) -> None:
    """During an outage the pass logs its ``xref_validate_id_failed`` warning and leaves the id out, as before."""
    registry: Any = MagicMock()
    registry.get.side_effect = lambda family: _client(failure=TimeoutError("timed out"))

    effective, _ = run_external_ids_pass(
        canonical_provider="tmdb",
        ids={"tvdb": "81189", "tmdb": "1396"},
        expected_title=_TITLE,
        expected_year=_YEAR,
        registry=registry,
        imdb_client=None,
        rt_client=None,
        base_notation=None,
    )

    assert "tvdb" not in effective
    assert "xref_validate_id_failed" in caplog.text
