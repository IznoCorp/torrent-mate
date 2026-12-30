"""The correction of a filed medium whatever was recorded of it: what the routes read, ask and answer.

What moves, and what a kill leaves, is held in ``tests/unit/app/tunnels/test_correct_any_filed.py``.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.accounts.rights import Right
from personalscraper.app.library.folder_identity import (
    Corrected,
    FolderIdentities,
    FolderShown,
    FolderStanding,
    IdentityShown,
    IdentityTarget,
)
from personalscraper.app.services import AppServices
from personalscraper.app.supervisor.ids import RunUid
from personalscraper.app.supervisor.model import RunKind, RunOptions, RunRequest, RunTrigger, TunnelAction, TunnelJob
from personalscraper.app.tunnels.model import BlockReason, Rung, Tunnel, TunnelId
from personalscraper.app.tunnels.quarantine import Quarantine
from personalscraper.conf.models.config import Config
from personalscraper.core.app_store import ensure_app_schema
from personalscraper.core.identity import MediaRef
from personalscraper.former_files import FormerFile, FormerPart, GivenBack, LeftKept
from personalscraper.scraper.decision_candidate import DecisionCandidate
from tests.unit.app.library.world import FixtureIndex

_RIGHTS = frozenset({Right.PIPELINE_CONTROL})
_FOLDER = "/disk/films/Autumn Quarry (2018)"
_SHOWN = IdentityShown(
    kind="movie",
    title="Autumn Quarry",
    year=2018,
    folders=(
        FolderShown(
            path=Path(_FOLDER),
            disk="Disk1",
            files=(FormerFile("Autumn Quarry (2018).nfo", FormerPart.SHEET),),
            standing=None,
            state="a",
        ),
        FolderShown(
            path=Path("/away/Autumn Quarry"), disk="Disk2", files=(), standing=FolderStanding.DISK_AWAY, state=""
        ),
    ),
    seen="shown-state",
    candidates=(DecisionCandidate(provider="tmdb", provider_id=7, title="Winter Harbour", year=2021, score=0.5),),
    current=(("tmdb", 3),),
)


@pytest.fixture
def client(v1_client: Callable[..., TestClient], test_config: Config) -> TestClient:
    """An account that decides for the pipeline.

    Args:
        v1_client: What signs one in.
        test_config: The synthetic config.

    Returns:
        Its client.
    """
    test_config.app_db_path.parent.mkdir(parents=True, exist_ok=True)
    ensure_app_schema(test_config.app_db_path)
    test_config.paths.staging_dir.mkdir(parents=True, exist_ok=True)
    return v1_client(rights=_RIGHTS)


@pytest.mark.parametrize(
    ("query", "target", "search"),
    [
        ({"folder": _FOLDER, "search": "1"}, IdentityTarget(folder=_FOLDER), True),
        ({"decisionId": "7"}, IdentityTarget(decision="7"), False),
        (
            {"provider": "tmdb", "providerId": "42", "kind": "movie"},
            IdentityTarget(medium=(MediaRef(tmdb_id=42), "movie")),
            False,
        ),
    ],
)
def test_the_files_are_served_by_name_before_a_choice(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, query: dict[str, str], target: IdentityTarget, search: bool
) -> None:
    """A medium is named by its sheet, its folder or its decision; each folder says its files, or why it cannot be."""
    asked: list[Any] = []

    def read(_self: object, _actor: object, named: IdentityTarget, *, search: bool) -> IdentityShown:
        """Remember what was asked."""
        asked.append((named, search))
        return _SHOWN

    monkeypatch.setattr(FolderIdentities, "read", read)

    answer = client.get("/library/identity", params=query)

    assert answer.status_code == 200, answer.text
    assert asked == [(target, search)]
    served = answer.json()
    assert (served["kind"], served["title"], served["year"], served["seen"]) == (
        "movie",
        "Autumn Quarry",
        2018,
        "shown-state",
    )
    assert served["folders"] == [
        {
            "path": _FOLDER,
            "disk": "Disk1",
            "files": [{"name": "Autumn Quarry (2018).nfo", "part": "sheet"}],
            "standing": None,
        },
        {"path": "/away/Autumn Quarry", "disk": "Disk2", "files": [], "standing": "disk_away"},
    ]
    assert [(one["provider"], one["id"]) for one in served["candidates"]] == [("tmdb", 7)]
    assert served["current"] == [{"provider": "tmdb", "id": 3}]
    assert served["providersAnswered"] is True


def test_providers_that_did_not_answer_are_said(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """No candidate while nobody was heard is not « they have none »."""
    unheard = replace(_SHOWN, candidates=(), answered=False)
    monkeypatch.setattr(FolderIdentities, "read", lambda *_args, **_said: unheard)

    served = client.get("/library/identity", params={"folder": _FOLDER, "search": "1"}).json()

    assert (served["candidates"], served["providersAnswered"]) == ([], False)


def test_a_choice_carries_the_state_shown_and_says_how_many_folders_it_corrects(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One folder of two taken by something else meanwhile is told, never counted as corrected."""
    asked: list[Any] = []

    def correct(_self: object, _actor: object, *args: object, **said: object) -> Corrected:
        """Remember what was asked."""
        asked.append((args, said))
        return Corrected(1, 2, ())

    monkeypatch.setattr(FolderIdentities, "correct", correct)

    answer = client.post(
        "/library/identity",
        json={
            "ref": {"provider": "tvdb", "providerId": "9"},
            "kind": "show",
            "provider": "tmdb",
            "providerId": 7,
            "via": "search_override",
            "title": "Winter Harbour",
            "seen": "shown-state",
        },
    )

    assert answer.status_code == 200, answer.text
    assert answer.json() == {"corrected": 1, "folders": 2, "queued": False}
    assert asked == [
        (
            (IdentityTarget(medium=(MediaRef(tvdb_id=9), "show")), "tmdb", 7),
            {"via": "search_override", "title": "Winter Harbour", "seen": "shown-state"},
        )
    ]


def test_a_read_that_names_nothing_is_refused(client: TestClient) -> None:
    """No medium, no folder, no decision: refused in the contract's words, by the service itself."""
    answer = client.get("/library/identity")
    assert (answer.status_code, answer.json()["code"]) == (400, "request.invalid")


def test_what_was_kept_goes_back_and_what_stays_says_why(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """Each file back by its name, each kept with its reason; an unknown entry is not found."""
    absent = client.post("/staging/quarantine/return", json={"id": "nothing", "state": "x"})
    assert (absent.status_code, absent.json()["code"]) == (404, "media.not_found")
    # No library disk is there: one of a disk's own names is not said gone.
    away = client.post("/staging/quarantine/return", json={"id": "0123456789ab-Heat (1995)", "state": "x"})
    assert (away.status_code, away.json()["code"]) == (503, "staging.quarantine_unreadable")

    asked: list[Any] = []

    def give_back(_self: object, _actor: object, entry: str, *, seen: str) -> GivenBack:
        """Remember what was asked."""
        asked.append((entry, seen))
        return GivenBack(back=("poster.jpg",), kept=(("movie.nfo", LeftKept.NAMES_ANOTHER),))

    monkeypatch.setattr(Quarantine, "give_back", give_back)

    answer = client.post("/staging/quarantine/return", json={"id": "kept", "state": "seen"})

    assert answer.status_code == 200, answer.text
    assert asked == [("kept", "seen")]
    assert answer.json() == {
        "back": ["poster.jpg"],
        "kept": [{"name": "movie.nfo", "reason": "names_another"}],
        "act": None,
    }


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("GET", f"/library/identity?folder={_FOLDER}", None),
        ("POST", "/library/identity", {"folder": _FOLDER, "provider": "tmdb", "providerId": 7, "seen": "s"}),
        ("POST", "/staging/quarantine/return", {"id": "kept", "state": "s"}),
    ],
)
def test_an_account_that_does_not_decide_is_refused(
    v1_client: Callable[..., TestClient], method: str, path: str, body: dict[str, Any] | None
) -> None:
    """Without the pipeline's right, neither the read nor the acts answer."""
    answer = v1_client(rights=frozenset({Right.LIBRARY_READ})).request(method, path, json=body)
    assert answer.status_code == 403, answer.text


def _index(config: Config) -> FixtureIndex:
    """Write the index the services read.

    Args:
        config: The configuration.

    Returns:
        It, empty.
    """
    path = config.indexer.db_path
    assert path is not None
    path.parent.mkdir(parents=True, exist_ok=True)
    return FixtureIndex(path)


def _correction(services: AppServices, folder: str, uid_of: str, at: float, account: str) -> str:
    """Ask the scrape of a folder a person said what it is, as « Corriger » does.

    Args:
        services: The application's services.
        folder: The folder.
        uid_of: The journey's id.
        at: When it is asked.
        account: Who asks.

    Returns:
        The request's uid.
    """
    journey = Tunnel(id=TunnelId(uid_of), created_at=1, updated_at=1, staging_path=folder, filed_path=folder)
    journey.advance(Rung.SCRAPE, 1)
    journey.block(BlockReason.IDENTITY_PENDING, {}, 1)
    journey.resume(2)
    services.app_store.tunnels.save(journey)
    request = RunRequest.ask(
        RunKind.TUNNEL, RunTrigger.WEB, TunnelJob(TunnelAction.RESUME, uid_of), AccountId(account), at
    )
    services.app_store.runs.insert(request)
    return request.uid


@pytest.mark.parametrize("writer", [True, False], ids=["a run writes", "nothing writes"])
def test_a_choice_says_whether_it_waits_and_the_queue_lists_it_under_its_medium(
    v1_client: Callable[..., TestClient], test_config: Config, monkeypatch: pytest.MonkeyPatch, writer: bool
) -> None:
    """« Le scrape reprend » was said of a correction that waited behind a run, and no screen showed it waiting.

    Args:
        v1_client: What signs an account in.
        test_config: The synthetic config.
        monkeypatch: The test's monkeypatch.
        writer: Whether a run writes the library.
    """
    test_config.pipeline.tunnels.enabled = True
    index = _index(test_config)
    index.movie_file(index.item("Autumn Quarry", year=2018, tmdb="7"), "films/Autumn Quarry (2018)")
    client = v1_client(rights=_RIGHTS)
    services: AppServices = client.app.state.services  # type: ignore[attr-defined]
    now, store = time.time(), services.app_store
    assert store.lease.claim(os.getpid(), "host", now, 600.0, lambda _pid: True) is not None
    if writer:
        run = RunRequest.ask(RunKind.PIPELINE, RunTrigger.WEB, RunOptions(), AccountId("account-1"), now)
        run.admit(os.getpid(), now)
        store.runs.insert(run)
    held = _correction(services, "/d1/films/Autumn Quarry (2018)", "one", now, "account-1")
    nameless = _correction(services, "/d1/films/Home Video", "two", now + 1, "account-1")
    _correction(services, "/d1/films/Another's (2001)", "three", now + 2, "somebody")
    monkeypatch.setattr(FolderIdentities, "correct", lambda *_a, **_k: Corrected(1, 1, (RunUid(held),)))
    body = {"folder": _FOLDER, "provider": "tmdb", "providerId": 8, "via": "pick", "seen": "s"}

    answer = client.post("/library/identity", json=body)

    assert answer.json() == {"corrected": 1, "folders": 1, "queued": writer}
    listed = client.get("/acts").json()["acts"]
    assert [(one["uid"], one["title"], one["ref"], one["folder"]) for one in listed] == [
        (held, "Autumn Quarry", {"provider": "tmdb", "providerId": "7"}, "/d1/films/Autumn Quarry (2018)"),
        (nameless, "Home Video", None, "/d1/films/Home Video"),
    ]
    assert {(one["verb"], one["state"], one["cancellable"], one["mine"]) for one in listed} == {
        ("correct_identity", "queued", False, True)
    }


def test_a_correction_leaves_the_queue_once_its_folder_is_written(
    v1_client: Callable[..., TestClient], test_config: Config
) -> None:
    """Running, it is said so; past its scrape it waits for nothing of the library.

    Args:
        v1_client: What signs an account in.
        test_config: The synthetic config.
    """
    _index(test_config)
    client = v1_client(rights=_RIGHTS)
    services: AppServices = client.app.state.services  # type: ignore[attr-defined]
    uid = _correction(services, "/d1/films/Home Video", "one", time.time(), "account-1")
    request = services.app_store.runs.get(RunUid(uid))
    assert request is not None
    request.admit(os.getpid(), time.time())
    services.app_store.runs.save(request)
    assert [(one["state"], one["waitReason"]) for one in client.get("/acts").json()["acts"]] == [("running", None)]

    journey = services.app_store.tunnels.get(TunnelId("one"))
    assert journey is not None
    journey.advance(Rung.PLEX, 3)
    services.app_store.tunnels.save(journey)

    assert client.get("/acts").json()["acts"] == []
