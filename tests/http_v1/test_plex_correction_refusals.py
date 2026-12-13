"""A refused Plex correction is a 409 ``Problem`` naming its cause by a code of its own.

The journey route that serves the correction is not built yet: a probe route raises the service's
refusal on the real sub-application, whose handlers answer it.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient

from personalscraper.app.tunnels.service import PlexCorrectionRefused


@pytest.mark.parametrize(
    ("reason", "code"),
    [
        ("no_match", "plex_correction.no_match"),
        ("plex_unreachable", "plex_correction.plex_unreachable"),
        ("identity_not_held", "plex_correction.identity_not_held"),
        ("ambiguous", "plex_correction.ambiguous"),
        ("no_candidate", "plex_correction.no_candidate"),
        ("match_refused", "plex_correction.match_refused"),
    ],
)
def test_a_refused_correction_is_409_with_its_causes_code(
    make_v1_app: Callable[..., FastAPI], reason: str, code: str
) -> None:
    """Each cause is answered 409 with its own code, never a defect and never another cause's."""
    router = APIRouter()

    @router.get("/refused")
    def _refused() -> None:
        """Raise the correction's refusal."""
        raise PlexCorrectionRefused(reason)

    app = make_v1_app()
    app.include_router(router)
    response = TestClient(app, raise_server_exceptions=False).get("/refused")

    assert response.status_code == 409, response.text
    body = response.json()
    assert (body["status"], body["code"]) == (409, code)
    assert body["title"]
