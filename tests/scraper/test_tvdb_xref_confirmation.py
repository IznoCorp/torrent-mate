"""A TMDB-supplied tvdb_id reaches the NFO only once TVDB confirms it serves the series.

TMDB's ``/tv/{id}/external_ids`` can keep a TVDB id long after TVDB retired it (Les Kassos
carried the dead 277455 while TVDB serves the show as 473631). The Q5=B external-ids pass
(``run_external_ids_pass``) is the one place that decides which non-canonical ids the NFO
carries; it asks the TVDB client's ``validate_id``. The real ``TVDBClient`` had no such method,
so the call died on an ``AttributeError`` and the pass dropped EVERY TMDB-supplied tvdb_id,
confirmed or not. Here the real client is driven over a fixture transport: no live call.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from personalscraper.api._contracts import ApiError
from personalscraper.api.metadata.tvdb import TVDBClient
from personalscraper.scraper._xref import run_external_ids_pass

_SAMPLE = Path("docs/reference/_samples/tvdb/series_extended.json")  # Breaking Bad, 2008, tvdb 81189


def _tvdb_client(transport: MagicMock) -> TVDBClient:
    """Build a real TVDBClient on ``transport``, bypassing the deferred login."""
    client = TVDBClient.__new__(TVDBClient)
    client._api_key = "fake"  # type: ignore[attr-defined]
    client._tvdb_lang = "fra"  # type: ignore[attr-defined]
    client._language = "fr-FR"  # type: ignore[attr-defined]
    client._transport = transport  # type: ignore[attr-defined]
    return client


def _tvdb_transport(*, serves: bool) -> MagicMock:
    """A TVDB transport that serves the sample series, or answers 404 like a retired id."""
    transport = MagicMock()
    if serves:
        transport.get.return_value = json.loads(_SAMPLE.read_text(encoding="utf-8"))
    else:
        transport.get.side_effect = ApiError(provider="TVDB", http_status=404, message="Not Found")
    return transport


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
    registry.get.side_effect = lambda family: _tvdb_client(_tvdb_transport(serves=serves))

    effective, _ = run_external_ids_pass(
        canonical_provider="tmdb",
        ids={"tvdb": "81189", "tmdb": "1396"},
        expected_title="Breaking Bad",
        expected_year=tmdb_year,
        registry=registry,
        imdb_client=None,
        rt_client=None,
        base_notation=None,
    )

    assert effective.get("tvdb") == expected_tvdb
    assert effective["tmdb"] == "1396"  # the canonical id is never touched
