"""The ``decisions`` routes (K4b P19): each verb's answer, its refusals and its right, on the tunnel path.

The services are the process's own (``build_app_services``) over the synthetic config, its staging tree,
its ``library.db`` (migrated: the decisions) and its ``app.db`` (the tunnels) on ``tmp_path``; the
provider search is the v1 binding, its search replaced before the services are built. Product-intent
§ 6 (what waits on the operator), § 20 (a blocked tunnel resumes where it stopped), DOIT-4.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any, Final

import pytest
from _repo_paths import CONTRACT
from fastapi.testclient import TestClient

from personalscraper.app.accounts.rights import Right
from personalscraper.app.decisions import search as search_module
from personalscraper.app.services import AppServices
from personalscraper.app.tunnels.model import BlockReason, Rung, Tunnel, TunnelId, TunnelState
from personalscraper.app.tunnels.read_model import media_id_for
from personalscraper.conf.models.config import Config
from personalscraper.conf.staging import folder_name
from personalscraper.core.app_store import ensure_app_schema
from personalscraper.scraper.decision_candidate import DecisionCandidate
from personalscraper.scraper.decision_writer import DecisionWriter

_CONTROL: Final = frozenset({Right.PIPELINE_CONTROL, Right.ACQUISITION_SEE_OTHERS})
_READER: Final = frozenset({Right.ACQUISITION_SEE_OTHERS})

_CANDIDATES: Final = json.dumps(
    [
        {
            "provider": "tmdb",
            "provider_id": 438631,
            "title": "Dune",
            "year": 2021,
            "score": 0.7,
            "poster_url": "https://image.tmdb.org/t/p/w342/dune.jpg",
            "overview": "Paul Atreides.",
        },
        {"provider": "tmdb", "provider_id": 841, "title": "Dune", "year": 1984, "score": 0.6},
    ]
)

_FOUND: Final = [DecisionCandidate(provider="tmdb", provider_id=438631, title="Dune", year=2021, score=0.9)]


@pytest.fixture
def test_config(test_config: Config) -> Config:
    """The synthetic config, its staging directories created and its ``app.db`` migrated.

    Args:
        test_config: The synthetic config.

    Returns:
        The same config.
    """
    for entry in test_config.staging_dirs:
        (test_config.paths.staging_dir / folder_name(entry)).mkdir(parents=True, exist_ok=True)
    test_config.app_db_path.parent.mkdir(parents=True, exist_ok=True)
    ensure_app_schema(test_config.app_db_path)
    return test_config


@pytest.fixture
def searched(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str, int | None]]:
    """Replace the providers' candidate search, before the services bind it: it answers :data:`_FOUND`.

    Args:
        monkeypatch: The patcher.

    Returns:
        Each search made, ``(media_kind, title, year)``.
    """
    calls: list[tuple[str, str, int | None]] = []

    def search(
        config: Config, settings: Any, media_kind: str, title: str, year: int | None, **_: Any
    ) -> list[DecisionCandidate]:
        """Answer the same candidates.

        Args:
            config: The config.
            settings: The settings.
            media_kind: The kind.
            title: The title.
            year: The year.
            **_: The binding's flags.

        Returns:
            :data:`_FOUND`.
        """
        calls.append((media_kind, title, year))
        return list(_FOUND)

    monkeypatch.setattr(search_module, "search_candidates", search)
    return calls


def _services(client: TestClient) -> AppServices:
    """The services behind a client.

    Args:
        client: The client.

    Returns:
        Its application's services.
    """
    return client.app.state.services  # type: ignore[attr-defined,no-any-return]


def _movie_folder(config: Config, name: str = "Dune (2021)") -> tuple[Path, str]:
    """Drop a film's folder into the staging, one file in it.

    Args:
        config: The config.
        name: Its folder name.

    Returns:
        The folder and its ``mediaId``.
    """
    category = folder_name(next(one for one in config.staging_dirs if one.file_type == "movie"))
    folder = config.paths.staging_dir / category / name
    folder.mkdir(parents=True)
    (folder / "video.mkv").write_bytes(b"x")
    return folder, media_id_for(f"{category}/{name}")


def _pending(config: Config, folder: Path) -> int:
    """File a pending decision on a folder, as the scrape does.

    Args:
        config: The config whose ``app.db`` holds it.
        folder: The folder.

    Returns:
        Its id.
    """
    decision_id = DecisionWriter(config.app_db_path).upsert(
        folder, "movie", "Dune", 2021, "mid_band", _CANDIDATES, "run-1"
    )
    assert decision_id is not None
    return decision_id


def _resolved(config: Config, folder: Path) -> int:
    """File a decision on a folder and resolve it as the operator, on the first candidate.

    Args:
        config: The config whose ``app.db`` holds it.
        folder: The folder.

    Returns:
        Its id.
    """
    decision_id = _pending(config, folder)
    assert DecisionWriter(config.app_db_path).resolve(decision_id, "tmdb", 438631, via="pick")
    return decision_id


def _awaiting(client: TestClient, folder: Path) -> Tunnel:
    """Store a tunnel blocked on its scrape, awaiting its folder's decision.

    Args:
        client: The client whose ``app.db`` holds it.
        folder: Its staging folder.

    Returns:
        The tunnel.
    """
    tunnel = Tunnel(
        id=TunnelId("tunnel-1"), created_at=1000, updated_at=1000, info_hash="a" * 40, staging_path=str(folder)
    )
    tunnel.advance(Rung.SCRAPE, 1100)
    tunnel.block(BlockReason.IDENTITY_PENDING, {"trigger": "mid_band"}, 1200)
    _services(client).app_store.tunnels.save(tunnel)
    return tunnel


def _problem(response: Any) -> tuple[int, str]:
    """A refusal's status and code.

    Args:
        response: The answer.

    Returns:
        ``(status, code)``.
    """
    return response.status_code, response.json()["code"]


class TestReadDecisions:
    """``readDecisions``: both lists, each decision naming the staged medium its folder's card names."""

    def test_a_pending_decision_is_served_in_the_contract_s_shape(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """Its folder, kind, title, year, reason, epoch ``at`` and candidates; no ``kept`` on one never settled."""
        client = v1_client(rights=_CONTROL)
        folder, media_id = _movie_folder(test_config)
        _pending(test_config, folder)

        response = client.get("/decisions/")

        assert response.status_code == 200
        body = response.json()
        assert body["settled"] == []
        [pending] = body["pending"]
        assert (pending["folder"], pending["mediaId"], pending["kind"], pending["title"], pending["year"]) == (
            str(folder),
            media_id,
            "movie",
            "Dune",
            2021,
        )
        assert pending["reason"] == "mid_band"
        assert isinstance(pending["at"], (int, float))
        assert "kept" not in pending
        assert pending["candidates"] == [
            {
                "title": "Dune",
                "year": 2021,
                "provider": "tmdb",
                "id": 438631,
                "score": 0.7,
                "poster": "https://image.tmdb.org/t/p/w342/dune.jpg",
                "overview": "Paul Atreides.",
            },
            {
                "title": "Dune",
                "year": 1984,
                "provider": "tmdb",
                "id": 841,
                "score": 0.6,
                "poster": None,
                "withoutPoster": True,
            },
        ]

    def test_a_requester_reads_no_decision_on_a_medium_that_is_not_its_own(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """Without ``acquisition.see.others`` the decisions are scoped as the staging cards are.

        A requester account read every decision, with the folder's staging path and the candidates, whoever
        the medium was for (BUGS.md, old row 653): here two folders nobody asked for, the owner's, one pending
        and one settled.
        """
        client = v1_client(rights=frozenset({Right.ACQUISITION_REQUEST}))
        folder, _ = _movie_folder(test_config)
        _pending(test_config, folder)
        other, _ = _movie_folder(test_config, "Arrival (2016)")
        _resolved(test_config, other)

        response = client.get("/decisions/")

        assert response.status_code == 200
        assert response.json() == {"pending": [], "settled": []}
        assert str(folder) not in response.text

    def test_a_reader_of_everyone_s_still_reads_them_all(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """``acquisition.see.others`` reads every decision, a settled one whose folder left the staging too."""
        client = v1_client(rights=_READER)
        folder, _ = _movie_folder(test_config)
        _resolved(test_config, folder)
        shutil.rmtree(folder)

        assert [one["folder"] for one in client.get("/decisions/").json()["settled"]] == ["Dune (2021)"]

    def test_an_account_that_cannot_act_on_a_folder_reads_its_name_alone(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """No path of the machine without ``pipeline.control``: the folder is named, never located."""
        client = v1_client(rights=_READER)
        folder, _ = _movie_folder(test_config)
        _resolved(test_config, folder)
        other, _ = _movie_folder(test_config, "Arrival (2016)")
        _pending(test_config, other)

        response = client.get("/decisions/")

        assert [one["folder"] for one in response.json()["pending"]] == ["Arrival (2016)"]
        assert [one["folder"] for one in response.json()["settled"]] == ["Dune (2021)"]
        assert str(folder.parent) not in response.text

    def test_a_settled_decision_names_its_id_its_choice_and_who_settled_it(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """A resolve by the operator: ``state`` ``resolved``, ``settledBy`` ``operator``, the choice its candidate."""
        client = v1_client(rights=_READER)
        folder, _ = _movie_folder(test_config)
        decision_id = _resolved(test_config, folder)

        [settled] = client.get("/decisions/").json()["settled"]

        assert (settled["id"], settled["state"], settled["settledBy"], settled["kind"]) == (
            str(decision_id),
            "resolved",
            "operator",
            "movie",
        )
        assert settled["choice"] == {
            "title": "Dune",
            "provider": "tmdb",
            "id": 438631,
            "via": "pick",
            "poster": "https://image.tmdb.org/t/p/w342/dune.jpg",
        }

    @pytest.mark.parametrize("gone", [False, True], ids=["folder-staged", "folder-gone"])
    def test_a_decision_names_the_medium_its_folder_s_card_names(
        self, v1_client: Callable[..., TestClient], test_config: Config, gone: bool
    ) -> None:
        """PARITY (row 126): a decision's ``mediaId`` is its folder's staging card's; ``null`` once no card names it."""
        client = v1_client(rights=_READER)
        folder, _ = _movie_folder(test_config)
        _awaiting(client, folder)
        _pending(test_config, folder)
        if gone:
            shutil.rmtree(folder)

        [card] = client.get("/staging/media").json()["stuck"]
        [pending] = client.get("/decisions/").json()["pending"]

        assert pending["mediaId"] == card["mediaId"]
        assert (pending["mediaId"] is None) is gone

    def test_a_pending_decision_serves_the_id_its_verbs_are_addressed_by(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """Row 141: a pending decision serves its ``id``, the one it keeps once settled."""
        client = v1_client(rights=_CONTROL)
        folder, _ = _movie_folder(test_config)
        decision_id = _pending(test_config, folder)

        [pending] = client.get("/decisions/").json()["pending"]
        response = client.post(f"/decisions/{pending['id']}/resolve", json={"provider": "tmdb", "providerId": 438631})

        assert pending["id"] == str(decision_id)
        assert response.status_code == 200
        [settled] = client.get("/decisions/").json()["settled"]
        assert settled["id"] == pending["id"]

    def test_a_decision_names_the_journey_its_folder_s_card_serves(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """Row 141: a decision's ``journeyId`` is its folder's tunnel, the one its staging card serves."""
        client = v1_client(rights=_READER)
        folder, _ = _movie_folder(test_config)
        tunnel = _awaiting(client, folder)
        _pending(test_config, folder)

        [card] = client.get("/staging/media").json()["stuck"]
        [pending] = client.get("/decisions/").json()["pending"]

        assert pending["journeyId"] == card["journeyId"] == tunnel.id
        assert client.get(f"/acquisition/journeys/{pending['journeyId']}").status_code == 200

    def test_a_settled_decision_keeps_its_journey_once_its_folder_is_gone(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """Row 141: a medium no card serves any more still names the journey that carried its folder."""
        client = v1_client(rights=_READER)
        folder, _ = _movie_folder(test_config)
        tunnel = _awaiting(client, folder)
        _resolved(test_config, folder)
        shutil.rmtree(folder)

        [settled] = client.get("/decisions/").json()["settled"]

        assert (settled["mediaId"], settled["journeyId"]) == (None, tunnel.id)

    def test_a_decision_no_tunnel_carries_names_no_journey(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """Row 141: ``journeyId`` is ``null`` where no tunnel was opened on the folder."""
        folder, _ = _movie_folder(test_config)
        _pending(test_config, folder)

        [pending] = v1_client(rights=_READER).get("/decisions/").json()["pending"]

        assert pending["journeyId"] is None

    def test_without_an_acquisition_right_it_is_forbidden(self, v1_client: Callable[..., TestClient]) -> None:
        """A role holding neither ``acquisition.request`` nor ``acquisition.see.others``: 403 ``right.missing``."""
        response = v1_client(rights=frozenset({Right.LIBRARY_READ})).get("/decisions/")

        assert _problem(response) == (403, "right.missing")


class TestResolve:
    """``resolveDecision``: the choice written, the folder's tunnel resumed from its scrape."""

    def test_a_resolve_resumes_the_tunnel_waiting_on_it(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """200 ``{state: resolved}``; the tunnel leaves ``identity_pending`` and its run is asked."""
        client = v1_client(rights=_CONTROL)
        folder, _ = _movie_folder(test_config)
        tunnel = _awaiting(client, folder)
        decision_id = _pending(test_config, folder)

        response = client.post(f"/decisions/{decision_id}/resolve", json={"provider": "tmdb", "providerId": 438631})

        assert (response.status_code, response.json()) == (200, {"state": "resolved", "queued": True})
        store = _services(client).app_store
        resumed = store.tunnels.get(tunnel.id)
        assert resumed is not None and resumed.state is not TunnelState.BLOCKED
        assert store.runs.open_for_tunnel(tunnel.id) is not None
        [settled] = client.get("/decisions/").json()["settled"]
        assert (settled["id"], settled["choice"]["id"]) == (str(decision_id), 438631)

    @pytest.mark.parametrize(("sent", "settled_via"), [({}, "pick"), ({"via": "search_override"}, "search_override")])
    def test_a_resolve_records_the_route_its_candidate_was_reached_by(
        self, v1_client: Callable[..., TestClient], test_config: Config, sent: dict[str, str], settled_via: str
    ) -> None:
        """Row 141: ``via`` ``search_override`` for a candidate a search found; absent, ``pick``."""
        client = v1_client(rights=_CONTROL)
        folder, _ = _movie_folder(test_config)
        _awaiting(client, folder)
        decision_id = _pending(test_config, folder)

        response = client.post(
            f"/decisions/{decision_id}/resolve", json={"provider": "tmdb", "providerId": 438631, **sent}
        )

        assert response.status_code == 200
        [settled] = client.get("/decisions/").json()["settled"]
        assert settled["choice"]["via"] == settled_via

    @pytest.mark.parametrize(("sent", "said"), [({"title": "Magnolia"}, "Magnolia"), ({}, "TMDB 334")])
    def test_a_choice_no_candidate_holds_is_said_by_its_own_title(
        self, v1_client: Callable[..., TestClient], test_config: Config, sent: dict[str, str], said: str
    ) -> None:
        """The title sent names it, else its provider's id: never the title the folder had."""
        client = v1_client(rights=_CONTROL)
        folder, _ = _movie_folder(test_config)
        _awaiting(client, folder)
        decision_id = _pending(test_config, folder)

        response = client.post(
            f"/decisions/{decision_id}/resolve",
            json={"provider": "tmdb", "providerId": 334, "via": "search_override", **sent},
        )

        assert response.status_code == 200
        [settled] = client.get("/decisions/").json()["settled"]
        assert (settled["choice"]["title"], settled["choice"]["id"]) == (said, 334)

    def test_a_route_the_contract_does_not_name_is_an_invalid_request(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """400 ``request.invalid``, the decision still pending."""
        client = v1_client(rights=_CONTROL)
        folder, _ = _movie_folder(test_config)
        decision_id = _pending(test_config, folder)

        response = client.post(
            f"/decisions/{decision_id}/resolve", json={"provider": "tmdb", "providerId": 438631, "via": "guess"}
        )

        assert _problem(response) == (400, "request.invalid")
        assert len(client.get("/decisions/").json()["pending"]) == 1

    def test_a_settled_decision_is_not_resolved_again(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """409 ``decision.not_pending``."""
        folder, _ = _movie_folder(test_config)
        decision_id = _resolved(test_config, folder)

        response = v1_client(rights=_CONTROL).post(
            f"/decisions/{decision_id}/resolve", json={"provider": "tmdb", "providerId": 841}
        )

        assert _problem(response) == (409, "decision.not_pending")

    def test_a_film_named_by_tvdb_is_an_invalid_request(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """400 ``request.invalid``: a film is identified by TMDB."""
        folder, _ = _movie_folder(test_config)
        decision_id = _pending(test_config, folder)

        response = v1_client(rights=_CONTROL).post(
            f"/decisions/{decision_id}/resolve", json={"provider": "tvdb", "providerId": 1}
        )

        assert _problem(response) == (400, "request.invalid")

    def test_an_unknown_decision_is_an_invalid_request_naming_it(self, v1_client: Callable[..., TestClient]) -> None:
        """The operation declares no 404: 400 ``request.invalid`` naming ``decisionId``."""
        response = v1_client(rights=_CONTROL).post("/decisions/999/resolve", json={"provider": "tmdb", "providerId": 1})

        assert _problem(response) == (400, "request.invalid")
        assert response.json()["params"] == {"fields": ["decisionId"]}

    def test_without_pipeline_control_it_is_forbidden(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """A reader: 403 ``right.missing``, the decision still pending."""
        folder, _ = _movie_folder(test_config)
        decision_id = _pending(test_config, folder)
        client = v1_client(rights=_READER)

        response = client.post(f"/decisions/{decision_id}/resolve", json={"provider": "tmdb", "providerId": 438631})

        assert _problem(response) == (403, "right.missing")
        assert len(client.get("/decisions/").json()["pending"]) == 1


class TestDismiss:
    """``dismissDecision``: the folder left as it is."""

    def test_a_dismiss_settles_the_decision(self, v1_client: Callable[..., TestClient], test_config: Config) -> None:
        """200 ``{state: dismissed}``; the decision is settled, no choice."""
        client = v1_client(rights=_CONTROL)
        folder, _ = _movie_folder(test_config)
        decision_id = _pending(test_config, folder)

        response = client.post(f"/decisions/{decision_id}/dismiss")

        assert (response.status_code, response.json()) == (200, {"state": "dismissed"})
        [settled] = client.get("/decisions/").json()["settled"]
        assert (settled["state"], "choice" in settled) == ("dismissed", False)

    def test_a_settled_decision_is_not_dismissed(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """409 ``decision.not_pending``: the id a settled decision keeps is no pending one's (row 141)."""
        folder, _ = _movie_folder(test_config)
        decision_id = _resolved(test_config, folder)
        client = v1_client(rights=_CONTROL)

        response = client.post(f"/decisions/{decision_id}/dismiss")

        assert _problem(response) == (409, "decision.not_pending")
        [settled] = client.get("/decisions/").json()["settled"]
        assert settled["state"] == "resolved"

    def test_without_pipeline_control_it_is_forbidden(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """A reader: 403 ``right.missing``."""
        folder, _ = _movie_folder(test_config)
        decision_id = _pending(test_config, folder)

        response = v1_client(rights=_READER).post(f"/decisions/{decision_id}/dismiss")

        assert _problem(response) == (403, "right.missing")


class TestReopen:
    """``reopenDecision``: « Corriger », a settled decision pending again with fresh candidates."""

    def test_a_reopen_puts_the_decision_back_with_its_choice_kept(
        self,
        v1_client: Callable[..., TestClient],
        test_config: Config,
        searched: list[tuple[str, str, int | None]],
    ) -> None:
        """200 with its id, folder and candidate count; it reads pending again, its earlier choice ``kept``."""
        client = v1_client(rights=_CONTROL)
        folder, media_id = _movie_folder(test_config)
        decision_id = _resolved(test_config, folder)

        response = client.post(f"/decisions/{decision_id}/reopen")

        assert response.status_code == 200
        assert response.json() == {"decisionId": str(decision_id), "folder": str(folder), "candidatesCount": 1}
        assert searched == [("movie", "Dune", 2021)]
        body = client.get("/decisions/").json()
        assert body["settled"] == []
        [pending] = body["pending"]
        assert (pending["mediaId"], pending["kept"]["id"], [one["id"] for one in pending["candidates"]]) == (
            media_id,
            438631,
            [438631],
        )

    def test_a_pending_decision_is_not_reopened(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """409 ``decision.not_settled``."""
        folder, _ = _movie_folder(test_config)
        decision_id = _pending(test_config, folder)

        response = v1_client(rights=_CONTROL).post(f"/decisions/{decision_id}/reopen")

        assert _problem(response) == (409, "decision.not_settled")

    def test_an_unknown_decision_is_not_found(self, v1_client: Callable[..., TestClient]) -> None:
        """The operation declares a 404: ``decision.not_found``."""
        response = v1_client(rights=_CONTROL).post("/decisions/999/reopen")

        assert _problem(response) == (404, "decision.not_found")

    def test_without_pipeline_control_it_is_forbidden(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """A reader: 403 ``right.missing``."""
        folder, _ = _movie_folder(test_config)
        decision_id = _resolved(test_config, folder)

        response = v1_client(rights=_READER).post(f"/decisions/{decision_id}/reopen")

        assert _problem(response) == (403, "right.missing")


class TestUnresolve:
    """``unresolveDecision``: the resolve's inverse, while the resumed scrape has not begun (O-14 A)."""

    def test_an_unresolve_puts_the_decision_and_its_tunnel_back(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """200 ``{ok: true}``; the decision pending again, the tunnel back at ``identity_pending``."""
        client = v1_client(rights=_CONTROL)
        folder, _ = _movie_folder(test_config)
        tunnel = _awaiting(client, folder)
        decision_id = _pending(test_config, folder)
        client.post(f"/decisions/{decision_id}/resolve", json={"provider": "tmdb", "providerId": 438631})

        response = client.post(f"/decisions/{decision_id}/unresolve")

        assert (response.status_code, response.json()) == (200, {"ok": True})
        assert len(client.get("/decisions/").json()["pending"]) == 1
        back = _services(client).app_store.tunnels.get(tunnel.id)
        assert back is not None and back.block_reason is BlockReason.IDENTITY_PENDING

    def test_a_decision_no_resolve_settled_is_refused(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """A pending decision: 409 ``decision.not_settled``."""
        folder, _ = _movie_folder(test_config)
        decision_id = _pending(test_config, folder)

        response = v1_client(rights=_CONTROL).post(f"/decisions/{decision_id}/unresolve")

        assert _problem(response) == (409, "decision.not_settled")

    def test_an_unknown_decision_is_an_invalid_request_naming_it(self, v1_client: Callable[..., TestClient]) -> None:
        """The operation declares no 404: 400 ``request.invalid`` naming ``decisionId``."""
        response = v1_client(rights=_CONTROL).post("/decisions/not-a-decision/unresolve")

        assert _problem(response) == (400, "request.invalid")
        assert response.json()["params"] == {"fields": ["decisionId"]}


class TestSearch:
    """``searchForDecision``: the providers searched by hand for one decision."""

    def test_the_candidates_found_are_served_in_the_contract_s_shape(
        self,
        v1_client: Callable[..., TestClient],
        test_config: Config,
        searched: list[tuple[str, str, int | None]],
    ) -> None:
        """200, the scored candidates; the search under the query, the decision's kind, no year."""
        folder, _ = _movie_folder(test_config)
        decision_id = _pending(test_config, folder)

        response = v1_client(rights=_CONTROL).post(f"/decisions/{decision_id}/search", json={"query": "Dune Part"})

        assert response.status_code == 200
        assert response.json() == [
            {
                "title": "Dune",
                "year": 2021,
                "provider": "tmdb",
                "id": 438631,
                "score": 0.9,
                "poster": None,
                "withoutPoster": True,
            }
        ]
        assert searched == [("movie", "Dune Part", None)]

    def test_without_pipeline_control_it_is_forbidden(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """A reader: 403 ``right.missing``."""
        folder, _ = _movie_folder(test_config)
        decision_id = _pending(test_config, folder)

        response = v1_client(rights=_READER).post(f"/decisions/{decision_id}/search", json={"query": "Dune"})

        assert _problem(response) == (403, "right.missing")


class TestSearchSettled:
    """``searchForDecision`` on a settled decision: searched as any decision the store has (row 141)."""

    def test_a_settled_decision_is_searched(
        self,
        v1_client: Callable[..., TestClient],
        test_config: Config,
        searched: list[tuple[str, str, int | None]],
    ) -> None:
        """200, the candidates found: the mock answers it the same way."""
        folder, _ = _movie_folder(test_config)
        decision_id = _resolved(test_config, folder)

        response = v1_client(rights=_CONTROL).post(f"/decisions/{decision_id}/search", json={"query": "Dune"})

        assert response.status_code == 200
        assert [one["id"] for one in response.json()] == [438631]


class TestCandidateYear:
    """A candidate whose provider names no year (``DecisionCandidate.year`` is optional at the providers)."""

    def test_a_candidate_with_no_year_is_served_null_as_the_contract_declares(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """``year`` is served ``null``, and the contract declares it so: required, an integer or null."""
        folder, _ = _movie_folder(test_config)
        yearless = json.dumps([{"provider": "tmdb", "provider_id": 7, "title": "Dune", "score": 0.5}])
        DecisionWriter(test_config.app_db_path).upsert(folder, "movie", "Dune", None, "mid_band", yearless, "run-1")

        [pending] = v1_client(rights=_READER).get("/decisions/").json()["pending"]

        [candidate] = pending["candidates"]
        assert candidate["year"] is None
        schema = json.loads(CONTRACT.read_text(encoding="utf-8"))["components"]["schemas"]["DecisionCandidate"]
        assert "year" in schema["required"]
        assert schema["properties"]["year"]["type"] == ["integer", "null"]
