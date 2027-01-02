"""PlexRemote's reads over the wire: each behind its right, and no Plex identifier in any answer."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from personalscraper.app.accounts.rights import Right
from personalscraper.app.playback.model import Circle

_READS = (
    "/playback/now",
    "/playback/viewings",
    "/playback/viewings/choices",
    "/media/tmdb/42/viewings?kind=movie",
    "/playback/viewings/1/poster",
)


def _seed(client: TestClient) -> None:
    """One person's viewing, ended and playing: account 1 is linked to plex.tv id 1."""
    store = client.app.state.services.app_store  # type: ignore[attr-defined]
    now = time.time()
    person = store.playback.put_person(770001, plex_id=1, name="Reader", circle=Circle.HOME, now=now)
    device = store.playback.put_device("machine-secret-1", seen_at=now, name="Living room", platform="tvOS")
    row = {
        "person_id": person,
        "device_id": device,
        "kind": "movie",
        "provider": "tmdb",
        "provider_id": "42",
        "title": "A film",
        "rating_key": "880055",
        "duration_s": 6000,
    }
    store.playback.add_viewing({**row, "source": "plex", "ended_at": now - 100, "finished": True})
    playing = store.playback.add_viewing({**row, "source": "heard", "started_at": now - 60, "finished": False})
    store.playback.put_now(
        session_key="990099",
        viewing_id=playing,
        session_id="session-secret",
        state="playing",
        position_ms=60_000,
        position_at=now,
        kbps=8000,
        reason=None,
        play_id="play-1",
    )
    store.settings.set_setting("playback.heard_at", str(now))
    store.settings.set_setting("playback.plex", "heard")


@pytest.mark.parametrize("path", _READS)
def test_each_read_needs_the_module_s_right(v1_client: Callable[..., TestClient], path: str) -> None:
    """Without it, refused; without a session, unauthenticated."""
    assert v1_client(rights=frozenset({Right.LIBRARY_READ})).get(path).status_code == 403
    assert v1_client(role=None).get(path).status_code == 401


@pytest.mark.parametrize("role", ["household", "plex-guest", "requester", "local-guest"])
def test_no_default_role_but_the_admin_s_sees_who_watches_what(v1_client: Callable[..., TestClient], role: str) -> None:
    """The operator, 2027-01-01: every read of who watches what is the Admin's alone by default."""
    client = v1_client(role=role, server_access="shared")

    assert [client.get(path).status_code for path in _READS] == [403] * len(_READS)


def test_the_admin_sees_who_watches_what(v1_client: Callable[..., TestClient]) -> None:
    """The Admin bypasses the list."""
    client = v1_client(role="admin", server_access="owner")

    assert [client.get(path).status_code for path in _READS[:4]] == [200] * 4


def test_the_remote_s_right_reads_none_of_it(v1_client: Callable[..., TestClient]) -> None:
    """Commanding is not seeing."""
    client = v1_client(rights=frozenset({Right.PLAYBACK_COMMAND}))

    assert [client.get(path).status_code for path in _READS] == [403] * len(_READS)


def test_the_reads_answer_the_reader_s_own_without_any_plex_identifier(
    v1_client: Callable[..., TestClient],
) -> None:
    """The shapes the interface is built on."""
    client = v1_client(rights=frozenset({Right.PLAYBACK_VIEW}), server_access="shared")
    _seed(client)

    now, history, choices, medium = (client.get(path).json() for path in _READS[:4])

    [playback] = now["playbacks"]
    assert now["plex"] == "heard"
    assert (playback["playId"], playback["durationMs"], playback["commandable"], playback["stoppable"]) == (
        "play-1",
        6_000_000,
        False,
        False,
    )
    assert playback["person"]["me"] is True
    assert playback["device"] == {"id": 1, "name": "Living room", "kind": "television"}
    assert playback["played"]["medium"] == {"provider": "tmdb", "providerId": "42"}
    assert (history["total"], [one["finished"] for one in history["viewings"]]) == (2, [False, True])
    assert [person["name"] for person in choices["people"]] == ["Reader"]
    assert medium["people"][0]["playing"] is True
    said = json.dumps([now, history, choices, medium])
    for secret in ("machine-secret-1", "session-secret", "990099", "880055", "770001"):
        assert secret not in said


def test_the_history_is_filtered_and_paged(v1_client: Callable[..., TestClient]) -> None:
    """The filters of the address."""
    client = v1_client(rights=frozenset({Right.PLAYBACK_VIEW}), server_access="shared")
    _seed(client)

    assert client.get("/playback/viewings?q=film&limit=1").json()["total"] == 2
    assert client.get("/playback/viewings?q=absent").json()["total"] == 0
    assert client.get("/playback/viewings?kind=episode").json()["total"] == 0
    assert client.get("/playback/viewings?person=999").json()["total"] == 0
    assert client.get("/playback/viewings?to=1").json()["total"] == 0
    assert client.get("/playback/viewings?limit=201").status_code == 400
    assert client.get("/playback/viewings/999/poster").status_code == 404


def test_the_viewings_are_asked_by_a_medium_and_a_show_says_its_total(
    v1_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A medium is a provider, an id and a kind, all three; « n of N » has its N from the library's seasons."""
    client = v1_client(role="admin", server_access="owner")
    _seed(client)
    asked = "/playback/viewings?provider=tmdb&providerId=42&kind=movie"

    assert client.get(asked).json()["total"] == 2
    assert client.get(asked.replace("42", "43")).json()["total"] == 0
    for partial in ("provider=tmdb&kind=movie", "providerId=42&kind=movie", "provider=tmdb&providerId=42"):
        assert client.get(f"/playback/viewings?{partial}").status_code == 400

    library = client.app.state.services.library  # type: ignore[attr-defined]
    monkeypatch.setattr(library, "read_seasons", lambda *_: SimpleNamespace(tally=SimpleNamespace(aired=27)))
    person = client.app.state.services.app_store.playback.people()[0].id  # type: ignore[attr-defined]
    client.app.state.services.app_store.playback.add_viewing(  # type: ignore[attr-defined]
        {
            "person_id": person,
            "source": "plex",
            "kind": "episode",
            "provider": "tvdb",
            "provider_id": "7",
            "season": 1,
            "episode": 1,
            "ended_at": time.time(),
            "finished": True,
        }
    )
    assert client.get("/media/tvdb/7/viewings?kind=show").json()["episodes"] == 27
    assert client.get("/media/tmdb/42/viewings?kind=movie").json().get("episodes") is None
