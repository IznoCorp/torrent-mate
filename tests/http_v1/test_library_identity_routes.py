"""The correction of a filed medium whatever was recorded of it: what the routes read, ask and answer.

What moves, and what a kill leaves, is held in ``tests/unit/app/tunnels/test_correct_any_filed.py``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from personalscraper.app.accounts.rights import Right
from personalscraper.app.library.folder_identity import (
    FolderIdentities,
    FolderShown,
    FolderStanding,
    IdentityShown,
    IdentityTarget,
)
from personalscraper.app.tunnels.quarantine import Quarantine
from personalscraper.conf.models.config import Config
from personalscraper.core.app_store import ensure_app_schema
from personalscraper.core.identity import MediaRef
from personalscraper.former_files import FormerFile, FormerPart, GivenBack, LeftKept
from personalscraper.scraper.decision_candidate import DecisionCandidate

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

    def correct(_self: object, _actor: object, *args: object, **said: object) -> tuple[int, int]:
        """Remember what was asked."""
        asked.append((args, said))
        return 1, 2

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
    assert answer.json() == {"corrected": 1, "folders": 2}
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
