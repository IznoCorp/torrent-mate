"""Reading the follows never searches a tracker (NE-DOIT-PAS-8).

A tracker ban deprives the operator of the tool: availability is read from persisted state, and a
read path that searched live would turn every page refresh into tracker traffic. Every tracker search
entry point is guarded: the ``TrackerRegistry`` entry points (``search_all``, ``search_candidates``)
and each tracker client's ``search``.

A guard records its call before it raises: v1's reads run provider work in fail-soft blocks that
swallow any exception, so the test asserts on the recorded calls, never on a raise reaching it.

The providers' HTTP transport answers a connection error for the whole test, so no real TMDB or TVDB
call leaves it; v1 resolves a missing poster on read, which fails soft offline.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
import requests
from fastapi.testclient import TestClient

ClientFactory = Callable[..., TestClient]

SILO: dict[str, Any] = {"title": "Silo", "kind": "show", "year": 2023, "provider": "tvdb", "providerId": 403245}
HEAT: dict[str, Any] = {"title": "Heat", "kind": "movie", "year": 1995, "provider": "tmdb", "providerId": 949}
_TRACKER_SEARCHES = (
    "personalscraper.api.tracker._registry.TrackerRegistry.search_all",
    "personalscraper.api.tracker._registry.TrackerRegistry.search_candidates",
    "personalscraper.api.tracker.torznab.TorznabClient.search",
    "personalscraper.api.tracker.digitalcore.DigitalCoreClient.search",
    "personalscraper.api.tracker.v3x.V3xClient.search",
)


def _offline(*_args: object, **_kwargs: object) -> object:
    """Stand in for the HTTP transport: no request leaves the test.

    Raises:
        requests.ConnectionError: Always.
    """
    raise requests.ConnectionError("offline test")


def _guard_the_tracker_searches(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Make every tracker search record its call, then raise.

    Args:
        monkeypatch: The test's monkeypatch.

    Returns:
        The list each guarded call appends its path to.
    """
    calls: list[str] = []
    for path in _TRACKER_SEARCHES:

        def _refuse(*_args: object, _path: str = path, **_kwargs: object) -> object:
            calls.append(_path)
            raise AssertionError(f"a read called the tracker search {_path}")

        monkeypatch.setattr(path, _refuse)
    return calls


def test_reading_follows_never_calls_a_tracker(v1_client: ClientFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    """``readFollows`` and ``readFollowCompleteness`` of a show and a film search no tracker."""
    monkeypatch.setattr("requests.Session.send", _offline)
    client = v1_client()
    for body in (SILO, HEAT):
        assert client.post("/acquisition/followed", json=body).status_code == 200
    calls = _guard_the_tracker_searches(monkeypatch)

    follows = client.get("/acquisition/followed")
    assert follows.status_code == 200, follows.text
    assert sorted(one["title"] for one in follows.json()) == ["Heat", "Silo"]
    for key in ("tvdb:403245", "tmdb:949"):
        completeness = client.get(f"/acquisition/followed/{key}/completeness")
        assert completeness.status_code == 200, completeness.text

    assert calls == []
