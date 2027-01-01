"""The remote over the wire: each operation behind its right, off by default, and no Plex name in an answer."""

from __future__ import annotations

from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient

from personalscraper.app.accounts.rights import Right

_COMMAND = frozenset({Right.PLAYBACK_VIEW, Right.PLAYBACK_COMMAND, Right.PLAYBACK_STOP})
_ACTS = (
    ("/remote/devices/1/commands", {"verb": "pause", "expects": {}}),
    ("/remote/devices/1/play", {"medium": {"provider": "tmdb", "providerId": "42"}, "kind": "movie", "scope": "film"}),
    ("/remote/devices/1/queue", {"act": "shuffle", "expectsVersion": 1}),
    ("/playback/now/play-1/stop", {"message": "bye"}),
)


@pytest.mark.parametrize(("path", "body"), _ACTS)
def test_each_act_needs_its_right(v1_client: Callable[..., TestClient], path: str, body: dict[str, object]) -> None:
    """The module's right alone commands nothing; no session is unauthenticated."""
    assert v1_client(rights=frozenset({Right.PLAYBACK_VIEW})).post(path, json=body).status_code == 403
    assert v1_client(role=None).post(path, json=body).status_code == 401


@pytest.mark.parametrize(("path", "body"), _ACTS)
def test_with_the_remote_off_by_default_every_act_is_refused(
    v1_client: Callable[..., TestClient], path: str, body: dict[str, object]
) -> None:
    """``playback.remote`` is false until the trial has passed."""
    answer = v1_client(rights=_COMMAND).post(path, json=body)

    assert (answer.status_code, answer.json()["code"]) == (409, "remote.off")


def test_with_the_remote_off_no_device_is_listed(v1_client: Callable[..., TestClient]) -> None:
    """The screens offer nothing."""
    client = v1_client(rights=_COMMAND)

    assert client.get("/remote/devices").json() == {"devices": []}
    assert client.get("/remote/devices/1").json()["code"] == "remote.off"


def test_the_devices_need_the_command_right(v1_client: Callable[..., TestClient]) -> None:
    """The module's right alone shows no device."""
    assert v1_client(rights=frozenset({Right.PLAYBACK_VIEW})).get("/remote/devices").status_code == 403


@pytest.mark.parametrize(
    ("role", "status"), [("admin", 200), ("household", 200), ("plex-guest", 403), ("local-guest", 403)]
)
def test_the_remote_is_the_household_s_and_the_admin_s_by_default(
    v1_client: Callable[..., TestClient], role: str, status: int
) -> None:
    """No guest commands a television."""
    assert v1_client(role=role, server_access="shared").get("/remote/devices").status_code == status


def test_the_account_says_whether_the_remote_is_on(v1_client: Callable[..., TestClient]) -> None:
    """The entry « Lecture » is drawn for the remote's right only once it is switched on."""
    assert v1_client().get("/auth/me").json()["remoteOn"] is False
