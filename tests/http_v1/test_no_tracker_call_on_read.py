"""Reading the follows never calls a tracker nor a provider (NE-DOIT-PAS-8).

A tracker ban deprives the operator of the tool: availability is read from persisted state, and a
read path that searched live would turn every page refresh into tracker traffic. The tracker
boundary is guarded at three layers, each raising when called: the ``TrackerRegistry`` entry points
(``search_all``, ``search_candidates``), every tracker client's ``search``, and the HTTP transport
beneath all providers (``requests.Session.send``).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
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
    "requests.Session.send",
)


def _guard_the_tracker_boundary(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make every tracker and provider boundary raise when called.

    Args:
        monkeypatch: The test's monkeypatch.
    """
    for path in _TRACKER_SEARCHES:

        def _refuse(*_args: object, _path: str = path, **_kwargs: object) -> object:
            raise AssertionError(f"a read called the tracker boundary {_path}")

        monkeypatch.setattr(path, _refuse)


def test_reading_follows_never_calls_a_tracker(v1_client: ClientFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    """``readFollows`` and ``readFollowCompleteness`` of a show and a film answer from the stores alone."""
    client = v1_client()
    for body in (SILO, HEAT):
        assert client.post("/acquisition/followed", json=body).status_code == 200
    _guard_the_tracker_boundary(monkeypatch)

    follows = client.get("/acquisition/followed")
    assert follows.status_code == 200, follows.text
    assert sorted(one["title"] for one in follows.json()) == ["Heat", "Silo"]
    for key in ("tvdb:403245", "tmdb:949"):
        completeness = client.get(f"/acquisition/followed/{key}/completeness")
        assert completeness.status_code == 200, completeness.text
