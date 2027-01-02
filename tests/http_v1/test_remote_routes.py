"""The remote over the wire: each operation behind its right, off by default, and no Plex name in an answer."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import fields
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from personalscraper.app.accounts.rights import Right
from personalscraper.app.playback.events import RemoteMoved
from personalscraper.core.event_bus import Event
from personalscraper.http_v1.models.media import EpisodeModel, MediaSheet

_COMMAND = frozenset({Right.PLAYBACK_VIEW, Right.PLAYBACK_COMMAND, Right.PLAYBACK_STOP})
_ACTS = (
    ("/remote/devices/1/commands", {"verb": "pause", "expects": {}}),
    ("/remote/devices/1/play", {"medium": {"provider": "tmdb", "providerId": "42"}, "kind": "movie", "scope": "film"}),
    ("/remote/devices/1/queue", {"act": "shuffle", "expectsVersion": 1}),
    ("/remote/devices/2/continue", {"fromDevice": 1, "message": "bye"}),
    ("/playback/now/play-1/stop", {"message": "bye"}),
)


@pytest.mark.parametrize(("path", "body"), _ACTS)
def test_each_act_needs_its_right(v1_client: Callable[..., TestClient], path: str, body: dict[str, object]) -> None:
    """The module's right alone commands nothing; no session is unauthenticated."""
    assert v1_client(rights=frozenset({Right.PLAYBACK_VIEW})).post(path, json=body).status_code == 403
    assert v1_client(role=None).post(path, json=body).status_code == 401


@pytest.mark.parametrize(("path", "body"), _ACTS)
def test_with_the_remote_off_every_act_is_refused(
    v1_client: Callable[..., TestClient], path: str, body: dict[str, object]
) -> None:
    """Without a Plex, as with ``playback.remote`` false."""
    answer = v1_client(rights=_COMMAND).post(path, json=body)

    assert (answer.status_code, answer.json()["code"]) == (409, "remote.off")


def test_moving_a_playback_needs_the_stop_right_too(v1_client: Callable[..., TestClient]) -> None:
    """Command alone starts elsewhere and could not end the first one: refused whole."""
    client = v1_client(rights=frozenset({Right.PLAYBACK_COMMAND}))

    answer = client.post("/remote/devices/2/continue", json={"fromDevice": 1, "message": "bye"})

    assert (answer.status_code, answer.json()["code"]) == (403, "right.missing")


def test_with_the_remote_off_no_device_is_listed(v1_client: Callable[..., TestClient]) -> None:
    """The screens offer nothing."""
    client = v1_client(rights=_COMMAND)

    assert client.get("/remote/devices").json() == {"devices": [], "everReady": False}
    assert client.get("/remote/devices/1").json()["code"] == "remote.off"


def test_the_devices_need_the_command_right(v1_client: Callable[..., TestClient]) -> None:
    """The module's right alone shows no device."""
    assert v1_client(rights=frozenset({Right.PLAYBACK_VIEW})).get("/remote/devices").status_code == 403


_RESUME = "/remote/devices/1/resume?provider=tvdb&providerId=77&kind=show"
_STILL = "/media/tvdb/77/episodes/1/2/still"


@pytest.mark.parametrize(
    ("right", "resume", "still"),
    [(Right.PLAYBACK_VIEW, 403, 404), (Right.PLAYBACK_COMMAND, 409, 404), (Right.LIBRARY_READ, 403, 403)],
)
def test_resume_and_a_still_need_their_rights(
    v1_client: Callable[..., TestClient], right: Right, resume: int, still: int
) -> None:
    """The remote's button is the commander's; a picture is the reader's or the commander's."""
    client = v1_client(rights=frozenset({right}))

    assert (client.get(_RESUME).status_code, client.get(_STILL).status_code) == (resume, still)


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


def test_a_sheet_s_episodes_are_given_their_pictures() -> None:
    """With the remote on, a show sheet listing episodes is served: each row gains its picture's address."""
    sheet = MediaSheet.model_construct(episodes={1: [EpisodeModel(number=2, title="t")]})

    sheet.draw_stills("/api/v1/media/tvdb/77/episodes")

    assert sheet.episodes is not None
    assert [one.still for one in sheet.episodes[1]] == ["/api/v1/media/tvdb/77/episodes/1/2/still"]


@pytest.mark.parametrize(
    "path",
    [
        "/playback/now",
        "/playback/viewings",
        "/playback/viewings/choices",
        "/playback/viewings/1/poster",
        "/media/tvdb/77/viewings",
    ],
)
def test_the_remote_alone_reads_nothing_of_who_watches(v1_client: Callable[..., TestClient], path: str) -> None:
    """Who watches is ``playback.view``'s: commanding a television opens none of its reads."""
    assert v1_client(rights=frozenset({Right.PLAYBACK_COMMAND})).get(path).status_code == 403


def _properties(schema: object, schemas: dict[str, Any], seen: set[str]) -> set[str]:
    """Every property name a schema of the contract can carry, followed through its references."""
    if isinstance(schema, list):
        return set().union(*(_properties(one, schemas, seen) for one in schema))
    if not isinstance(schema, dict):
        return set()
    found = set(schema.get("properties", {}))
    reference = schema.get("$ref", "").rpartition("/")[2]
    if reference and reference not in seen:
        seen.add(reference)
        found |= _properties(schemas[reference], schemas, seen)
    return found.union(*(_properties(one, schemas, seen) for one in schema.values()))


def test_no_answer_to_the_remote_has_a_place_for_a_person() -> None:
    """Every operation of the remote, as the contract describes what it answers."""
    contract = json.loads((Path(__file__).parents[2] / "contract" / "openapi.json").read_text())
    answers = [
        operation["responses"]
        for path, operations in contract["paths"].items()
        if "/remote/" in path
        for operation in operations.values()
        if isinstance(operation, dict) and "responses" in operation
    ]
    carried = _properties(answers, contract["components"]["schemas"], set())

    assert len(answers) >= 6 and "playing" in carried
    assert not carried & {"person", "people", "account", "accountId", "profile", "username", "email", "avatar", "by"}


def test_the_remote_s_event_says_nothing_but_that_it_moved() -> None:
    """It reaches every commander's stream: it has no field of its own."""
    assert {one.name for one in fields(RemoteMoved)} == {one.name for one in fields(Event)}
