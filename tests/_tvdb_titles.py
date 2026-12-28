"""A real ``TVDBClient`` over a scripted transport, one of whose shows has a title no reader can file.

The readers (catalogue refresh, airing poll, read routes) and the scrapers ask the SAME client: the show
``UNREADABLE_ID`` is served with a default title that holds a double encoding beside clean accents (the
whole-string trip cannot repair it) and no French translation, so its title stays corrupted. The strict
getters refuse it; a reader that names the ``AS_SERVED`` mode reads it. Every name is invented.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

from personalscraper.api.metadata.tvdb import TVDBClient
from personalscraper.core._contracts import ApiError

_SAMPLE = Path(__file__).resolve().parent.parent / "docs" / "reference" / "_samples" / "tvdb" / "series_extended.json"

#: Three shows of one library; the middle one is the unreadable one.
READABLE_IDS = (101, 103)
UNREADABLE_ID = 102
SHOW_IDS = (101, UNREADABLE_ID, 103)


def _twice(text: str) -> str:
    """The fault itself: the UTF-8 bytes of *text* read as cp1252."""
    return text.encode("utf-8").decode("cp1252")


#: The unreadable show's title as the provider serves it: a clean accent beside a double-encoded one.
UNREADABLE_TITLE = "Caf\u00e9 " + _twice("rivi\u00e8re")
#: Its overview, served as mixed, and as the segment repair leaves it: an overview names no file.
UNREADABLE_OVERVIEW = "Le march\u00e9 " + _twice("pr\u00e8s") + " du port."
REPAIRED_OVERVIEW = "Le march\u00e9 pr\u00e8s du port."


def _answer(data: Any) -> dict[str, Any]:
    """A TVDB envelope around *data*."""
    return {"status": "success", "data": data}


def _series(series_id: int) -> dict[str, Any]:
    """The sample series answer renamed: one official season, continuing."""
    data = json.loads(_SAMPLE.read_text(encoding="utf-8"))["data"]
    data["id"] = series_id
    data["name"] = UNREADABLE_TITLE if series_id == UNREADABLE_ID else f"Show {series_id}"
    data["overview"] = UNREADABLE_OVERVIEW if series_id == UNREADABLE_ID else "A show."
    data["seasons"] = [season for season in data["seasons"] if season.get("number") == 1][:1]
    data["status"] = {"id": 1, "name": "Continuing", "recordType": "series", "keepUpdated": True}
    data["nameTranslations"] = []
    data["aliases"] = []
    return _answer(data)


def _episodes(series_id: int, season: int) -> dict[str, Any]:
    """One aired episode of *season*, the only one of the show."""
    episode = {"id": series_id * 100 + 1, "number": 1, "seasonNumber": season, "name": "Pilot", "aired": "2020-01-06"}
    return {**_answer({"episodes": [episode]}), "links": {"next": None}}


def _route(path: str, params: dict[str, object] | None = None) -> dict[str, Any]:
    """Answer one transport GET by its path, as the provider would.

    Args:
        path: The endpoint asked.
        params: Its query parameters.

    Returns:
        The answer's envelope.

    Raises:
        ApiError: A 404 for the unreadable show's French translation, and for any path not scripted.
    """
    parts = path.strip("/").split("/")
    if parts[0] == "series" and int(parts[1]) in SHOW_IDS:
        series_id = int(parts[1])
        if parts[2:] == ["extended"]:
            return _series(series_id)
        if parts[2:] == ["translations", "fra"] and series_id != UNREADABLE_ID:
            return _answer({"name": f"Show {series_id}", "language": "fra"})
        if parts[2:3] == ["episodes"]:
            return _episodes(series_id, int((params or {}).get("season", 1)))  # type: ignore[call-overload]
    raise ApiError(provider="tvdb", http_status=404, message=f"not found: {path}")


def scripted_tvdb_client() -> TVDBClient:
    """A TVDBClient asking French, its transport answering :data:`SHOW_IDS`, no bootstrap.

    Returns:
        The client.
    """
    client = TVDBClient.__new__(TVDBClient)
    client._api_key = "fake"  # type: ignore[attr-defined]
    client._tvdb_lang = "fra"  # type: ignore[attr-defined]
    client._language = "fr-FR"  # type: ignore[attr-defined]
    transport = MagicMock()
    transport.get.side_effect = _route
    client._transport = transport  # type: ignore[attr-defined]
    return client
