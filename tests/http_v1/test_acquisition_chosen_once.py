"""One release for one ask, whoever picks first; and an acquisition an account may not see is told to nobody else.

The composed services over the synthetic config, as in ``test_acquisition_run_routes``: the two accounts sign in
through real sessions, and share one application database and one acquisition store.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from typing import Any

import pytest
from fastapi.testclient import TestClient

from personalscraper.acquire.domain import WantedCandidate, WantedItem
from personalscraper.app.accounts.rights import Right
from personalscraper.app.acquisition.releases import release_handle
from personalscraper.app.acquisition.seasons import IndexedShows
from personalscraper.app.supervisor.model import Lane, RunRequest, Settlement
from personalscraper.app.supervisor.service import RunService
from personalscraper.conf.models.config import Config
from personalscraper.core.identity import MediaRef
from personalscraper.core.run_history_port import RunErrorCode
from personalscraper.pipeline_history import PipelineRunWriter

ClientFactory = Callable[..., TestClient]

SILO: dict[str, Any] = {"title": "Silo", "kind": "show", "year": 2023, "provider": "tvdb", "providerId": 403245}
FILM: dict[str, Any] = {"title": "Sicario", "kind": "movie", "year": 2015, "provider": "tmdb", "providerId": 273481}
SILO_KEY = "tvdb:403245"
FILM_KEY = "tmdb:273481"
#: What a member may do to its own acquisitions; it sees nobody else's.
MEMBER = frozenset(
    {
        Right.LIBRARY_READ,
        Right.ACQUISITION_REQUEST,
        Right.ACQUISITION_FOLLOW,
        Right.ACQUISITION_PILOT_OWN,
        Right.ACQUISITION_QUALITY_OWN,
        Right.ACQUISITION_PAUSE_OWN,
        Right.ACQUISITION_REASSIGN,
    }
)
SEEING = MEMBER | {Right.ACQUISITION_SEE_OTHERS}
FIRST, SECOND = "Silo.S01E01.1080p-AAA", "Silo.S01E01.720p-BBB"


def _services(client: TestClient) -> Any:
    """The services a client's application runs on.

    Args:
        client: A client.

    Returns:
        The ``AppServices``.
    """
    return client.app.state.services  # type: ignore[attr-defined]


def _picks(client: TestClient) -> list[RunRequest]:
    """The picks of a release waiting to run.

    Args:
        client: A client.

    Returns:
        Them, oldest first.
    """
    return [one for one in _services(client).app_store.runs.queued(Lane.ACQUISITION) if one.picked_row is not None]


def _offer(client: TestClient) -> list[str]:
    """Store the two releases found for one episode of the one follow.

    Args:
        client: A client of the services holding the follow.

    Returns:
        The handle of each.
    """
    with closing(_services(client).acquisition.triggers._open_store()) as store:
        (row,) = store.follow.find_all_by_ref(MediaRef(tvdb_id=403245), kind="show")
        wanted_id = store.wanted.add(
            WantedItem(
                media_ref=row.media_ref,
                kind="episode",
                status="available",
                enqueued_at=1_700_000_000,
                followed_id=row.id,
                season=1,
                episode=1,
            )
        )
        found = [
            WantedCandidate(
                rank=rank,
                provider="c411",
                title=title,
                info_hash=str(rank) * 40,
                size_bytes=1,
                seeders=1,
                resolution=None,
                source=None,
                language=None,
                score=1,
                season=1,
                episode=1,
                searched_at=1,
            )
            for rank, title in enumerate((FIRST, SECOND), 1)
        ]
        store.candidates.replace(wanted_id, found)
    return [release_handle(wanted_id, one) for one in found]


@pytest.fixture
def two(v1_client: ClientFactory) -> tuple[TestClient, TestClient, list[str]]:
    """Two accounts that follow one show, and the releases found for it.

    Args:
        v1_client: The client factory.

    Returns:
        A client of each, and the handles.
    """
    ada, bea = v1_client(), v1_client()
    for client in (ada, bea):
        assert client.post("/acquisition/followed", json=SILO).status_code in (200, 201)
    return ada, bea, _offer(ada)


def _pick(client: TestClient, release: str) -> Any:
    """Pick a release for the show.

    Args:
        client: Who picks.
        release: The release's handle.

    Returns:
        The response.
    """
    return client.post(f"/acquisition/followed/{SILO_KEY}/grab", json={"releaseId": release})


@pytest.mark.parametrize("same", [False, True], ids=["two releases", "the same release"])
def test_two_accounts_picking_at_the_same_instant(
    two: tuple[TestClient, TestClient, list[str]], monkeypatch: pytest.MonkeyPatch, same: bool
) -> None:
    """Both found the row free: one is accepted, the other told that a release was just chosen, and not by whom."""
    ada, bea, (first, second) = two
    together, asked = threading.Barrier(2, timeout=10), RunService.ask_acquisition

    def ask(self: RunService, *args: Any, **kwargs: Any) -> Any:
        """Ask once both picks have been read and found takeable."""
        together.wait()
        return asked(self, *args, **kwargs)

    monkeypatch.setattr(RunService, "ask_acquisition", ask)
    with ThreadPoolExecutor(2) as pool:
        answers = list(pool.map(_pick, (ada, bea), (first, first if same else second)))

    assert sorted(one.status_code for one in answers) == [202, 409]
    (refused,) = (one.json() for one in answers if one.status_code == 409)
    assert (refused["code"], refused["params"]) == (
        "acquisition.release_chosen",
        {"followedId": SILO_KEY, "title": "Silo"},
    )
    assert len(_picks(ada)) == 1


def test_the_same_account_picking_the_same_release_twice_asks_once(
    two: tuple[TestClient, TestClient, list[str]],
) -> None:
    """A second tap is the same pick, whether the first still waits or runs already."""
    ada, _, (first, _) = two
    uid = _pick(ada, first).json()["runUid"]

    assert _pick(ada, first).json()["runUid"] == uid
    store = _services(ada).app_store
    (request,) = _picks(ada)
    request.admit(None, 1.0)
    with store.immediate():
        store.runs.save(request)

    assert (_pick(ada, first).json()["runUid"], _picks(ada)) == (uid, [])


@pytest.mark.parametrize("code", [RunErrorCode.RELEASE_ALREADY_CHOSEN, None])
def test_a_pick_that_took_nothing_says_why_to_who_picked(
    two: tuple[TestClient, TestClient, list[str]], test_config: Config, code: RunErrorCode | None
) -> None:
    """The status, which any account reads, says why the settled run took nothing; nothing before, nor of a success."""
    ada, _, (first, _) = two
    uid = _pick(ada, first).json()["runUid"]
    store = _services(ada).app_store

    def said() -> tuple[str | None, str | None]:
        """Where the run stands, and why it took nothing."""
        body = ada.get("/acquisition/status", params={"runUid": uid}).json()
        return body["runState"], body["runError"]

    assert said() == ("queued", None)
    (request,) = _picks(ada)
    request.admit(None, 1.0)
    request.settle(Settlement.SUCCESS if code is None else Settlement.ERROR, 2.0)
    with store.immediate():
        store.runs.save(request)
    PipelineRunWriter(test_config.app_db_path).insert_settled(
        uid,
        trigger="web",
        started_at=1.0,
        ended_at=2.0,
        outcome="success" if code is None else "error",
        steps=[],
        command="grab",
        options_json="{}",
        error_code=code,
    )

    assert said() == ("settled", None if code is None else code.value)


#: Every act on one acquisition: the method, what follows its key, the body, and the medium followed.
_ACTS: dict[str, tuple[str, str, Any]] = {
    "deleteFollow": ("DELETE", "followed/{key}", None),
    "deleteFollow, its request": ("DELETE", "followed/{key}?requestOnly=1", None),
    "keepFollow": ("POST", "followed/{key}/keep", None),
    "updateFollow": ("PATCH", "followed/{key}", {"status": "disabled"}),
    "setAcquisitionProfile, floor": ("PUT", "followed/{key}/profile", {"floor": "720p"}),
    "setAcquisitionProfile, sources": ("PUT", "followed/{key}/profile", {"override": {"sources": ["BluRay"]}}),
    "setAcquisitionPause": ("PUT", "followed/{key}/pause", {"paused": True}),
    "setEpisodeAside": ("POST", "followed/{key}/seasons/1/set-aside", {"episode": 1}),
    "resumeSeason": ("DELETE", "followed/{key}/seasons/1/set-aside", None),
    "searchForFollow": ("POST", "followed/{key}/search", None),
    "grabForFollow": ("POST", "followed/{key}/grab", None),
    "grabForFollow, a release": ("POST", "followed/{key}/grab", {"releaseId": "nothing"}),
    "grabSeasonForFollow": ("POST", "follows/{key}/seasons/1/grab", None),
    "readFollowCompleteness": ("GET", "followed/{key}/completeness", None),
}


def _act(client: TestClient, act: str, key: str) -> Any:
    """Make one act.

    Args:
        client: Who acts.
        act: Its name in :data:`_ACTS`.
        key: The acquisition.

    Returns:
        The response.
    """
    method, path, body = _ACTS[act]
    return client.request(method, f"/acquisition/{path.format(key=key)}", json=body)


def _reassign(client: TestClient, key: str) -> Any:
    """Hand over an acquisition from an account that did not ask for it.

    Args:
        client: Who acts.
        key: The acquisition.

    Returns:
        The response.
    """
    body = {"kind": "follow", "acquisition": key, "from": "nobody", "to": "account-1"}
    return client.post("/acquisition/requesters/reassign", json=body)


@pytest.mark.parametrize("medium", [SILO, FILM], ids=["show", "film"])
@pytest.mark.parametrize("act", [*_ACTS, "reassignRequester"])
def test_an_act_on_what_the_account_may_not_see_answers_as_on_nothing(
    v1_client: ClientFactory, monkeypatch: pytest.MonkeyPatch, act: str, medium: dict[str, Any]
) -> None:
    """The same status, code and words as for a key nothing stands under: that somebody asked for it is not told."""
    monkeypatch.setattr(IndexedShows, "held_show", lambda *_: None)
    owner, stranger = v1_client(), v1_client(rights=MEMBER)

    def answer() -> tuple[int, Any]:
        """What the stranger is answered."""
        key = SILO_KEY if medium is SILO else FILM_KEY
        response = _reassign(stranger, key) if act == "reassignRequester" else _act(stranger, act, key)
        return response.status_code, response.json()

    of_nothing = answer()
    assert owner.post("/acquisition/followed", json=medium).status_code in (200, 201)

    assert (of_nothing[0], of_nothing[1]["code"]) == (404, "acquisition.not_found")
    assert answer() == of_nothing


@pytest.mark.parametrize("act", [one for one in _ACTS if one != "readFollowCompleteness"])
def test_an_account_that_sees_it_is_told_it_is_not_its_own(v1_client: ClientFactory, act: str) -> None:
    """« Voir les acquisitions des autres » without acting on them: 403, as before."""
    owner, stranger = v1_client(), v1_client(rights=SEEING)
    assert owner.post("/acquisition/followed", json=SILO).status_code in (200, 201)

    response = _act(stranger, act, SILO_KEY)

    assert (response.status_code, response.json()["code"]) == (403, "acquisition.not_requester")
