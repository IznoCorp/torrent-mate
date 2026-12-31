"""The ``staging`` routes (K4b P20): each verb's answer, its refusals and its right, over a real staging tree.

The services are the process's own (``build_app_services``) over the synthetic config, its staging tree,
its ``library.db`` (migrated: the deletion journal, the decisions) and its ``app.db`` (the tunnels) on
``tmp_path``; the provider search is the v1 binding, its clients faked at their build.
"""

from __future__ import annotations

import errno
import os
import shutil
import sqlite3
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import AbstractContextManager, closing, contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any, Final

import pytest
from fastapi.testclient import TestClient

from personalscraper.acquire.domain import FollowedSeries, SeedObligation, WantedItem
from personalscraper.acquire.store import build_acquire_store
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.accounts.rights import WRITE_RIGHTS, Right
from personalscraper.app.acts.service import ActHeld
from personalscraper.app.composition import LazyProviders
from personalscraper.app.services import AppServices
from personalscraper.app.supervisor.model import (
    RunKind,
    RunOptions,
    RunRequest,
    RunTrigger,
    Settlement,
    TunnelAction,
    TunnelJob,
)
from personalscraper.app.tunnels import facts as facts_module
from personalscraper.app.tunnels import staging as staging_module
from personalscraper.app.tunnels.blocks import DETAIL_STEP_REASON, step_reason_json
from personalscraper.app.tunnels.model import (
    BlockReason,
    ClosureReason,
    MediumFiled,
    Rung,
    Tunnel,
    TunnelId,
    TunnelState,
)
from personalscraper.app.tunnels.read_model import ended_holds, media_id_for
from personalscraper.conf.models.config import Config
from personalscraper.conf.sandbox_guard import SandboxGuardError
from personalscraper.conf.staging import folder_name
from personalscraper.core.app_store import ensure_app_schema
from personalscraper.core.identity import MediaRef
from personalscraper.indexer.destructive_journal import list_recent
from personalscraper.ingest.tracker import IngestTracker, tracker_file
from personalscraper.reports.reasons import StepReason, StepReasonCode
from personalscraper.scraper.decision_writer import DecisionWriter
from tests.conftest import LoggedEvents

_CONTROL = frozenset({Right.PIPELINE_CONTROL, Right.ACQUISITION_SEE_OTHERS})
_READER = frozenset({Right.ACQUISITION_SEE_OTHERS})
_HASH = "c" * 40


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


def _dir(config: Config, file_type: str | None, *, role: str | None = None) -> str:
    """The folder name of the staging directory of a file type (or of a role).

    Args:
        config: The config.
        file_type: The directory's file type.
        role: Its role, for the ingest's.

    Returns:
        Its folder name.
    """
    entry = next(one for one in config.staging_dirs if one.file_type == file_type and one.role == role)
    return folder_name(entry)


#: What the copies read says of the folder ``_folder`` lays, and the ask that takes it whole.
_VIDEOS: Final = [{"name": "video.mkv", "sizeBytes": 1}]
_SHOWN: Final = {"label": "Dune", "videos": _VIDEOS, "holdsOthers": False, "staying": None}
_WHOLE: Final[dict[str, Any]] = {"videos": _VIDEOS}


def _folder(config: Config, category: str, name: str) -> tuple[Path, str]:
    """Drop a medium's folder into the staging, one file in it.

    Args:
        config: The config.
        category: Its staging directory's folder name.
        name: Its folder name.

    Returns:
        The folder and its ``mediaId``.
    """
    folder = config.paths.staging_dir / category / name
    folder.mkdir(parents=True)
    (folder / "video.mkv").write_bytes(b"x")
    return folder, media_id_for(f"{category}/{name}")


def _services(client: TestClient) -> AppServices:
    """The services behind a client.

    Args:
        client: The client.

    Returns:
        Its application's services.
    """
    return client.app.state.services  # type: ignore[attr-defined,no-any-return]


def _tunnel_on(client: TestClient, folder: Path, state: TunnelState) -> Tunnel:
    """Store a tunnel carrying a folder: blocked on a step error, or running.

    Args:
        client: The client whose ``app.db`` holds it.
        folder: Its staging folder.
        state: ``BLOCKED`` or ``RUNNING``.

    Returns:
        The tunnel.
    """
    tunnel = Tunnel(
        id=TunnelId("tunnel-1"), created_at=1000, updated_at=1000, info_hash=_HASH, staging_path=str(folder)
    )
    tunnel.advance(Rung.SCRAPE, 1100)
    if state is TunnelState.BLOCKED:
        tunnel.block(BlockReason.STEP_ERROR, {"error": "boom"}, 1200)
    _services(client).app_store.tunnels.save(tunnel)
    return tunnel


def _set_aside_on(client: TestClient, folder: Path) -> Tunnel:
    """Store the tunnel of a folder a person left as it is (« Laisser tel quel »).

    Args:
        client: The client whose ``app.db`` holds it.
        folder: Its staging folder.

    Returns:
        The tunnel.
    """
    tunnel = Tunnel(
        id=TunnelId("tunnel-1"), created_at=1000, updated_at=1000, info_hash=_HASH, staging_path=str(folder)
    )
    tunnel.advance(Rung.SCRAPE, 1100)
    tunnel.block(BlockReason.IDENTITY_PENDING, {}, 1200)
    tunnel.done(1300)
    assert tunnel.holds_set_aside
    _services(client).app_store.tunnels.save(tunnel)
    return tunnel


def _client_holding(hashes: set[str]) -> Callable[[Any], AbstractContextManager[Any]]:
    """A stand-in for the process's shared torrent client: it holds the torrents of *hashes*.

    Args:
        hashes: The hashes it holds.

    Returns:
        ``shared_torrent_client``'s shape: the ``torrent`` section in, the client borrowed.
    """

    class _Client:
        """The client: it answers the torrents it holds."""

        def get_by_hashes(self, asked: set[str]) -> list[str]:
            """Answer the torrents asked that it holds.

            Args:
                asked: The hashes asked.

            Returns:
                One entry per hash held.
            """
            return sorted(asked & hashes)

    @contextmanager
    def borrow(torrent: Any) -> Iterator[_Client]:
        """Lend the client.

        Args:
            torrent: The ``torrent`` section.

        Yields:
            The client.
        """
        yield _Client()

    return borrow


def _problem(response: Any) -> tuple[int, str]:
    """A refusal's status and code.

    Args:
        response: The answer.

    Returns:
        ``(status, code)``.
    """
    return response.status_code, response.json()["code"]


class TestReadStaging:
    """``readStaging``: the three buckets, each card the contract's ``QueueCard``."""

    def test_a_folder_dropped_by_hand_moves_waiting_at_arrived(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """A folder no tunnel carries is a ``moving`` card with no journey yet, its rungs before « arrivé » skipped."""
        _folder(test_config, _dir(test_config, "movie"), "Dune (2021)")

        response = v1_client(rights=_READER).get("/staging/media")

        assert response.status_code == 200
        body = response.json()
        assert (body["stuck"], body["settled"]) == ([], [])
        [card] = body["moving"]
        assert (card["title"], card["kind"], card["journeyId"], card["droppedByHand"]) == (
            "Dune (2021)",
            "movie",
            None,
            True,
        )
        assert [(stage["rung"], stage["state"]) for stage in card["ladder"]][:5] == [
            ("requested", "skipped"),
            ("searched", "skipped"),
            ("grabbed", "skipped"),
            ("downloading", "skipped"),
            ("arrived", "waiting"),
        ]

    def test_a_blocked_tunnel_is_stuck_with_its_journey(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """A tunnel blocked before its filing is a ``stuck`` card keyed by its journey, its step error named."""
        client = v1_client(rights=_READER)
        folder, _ = _folder(test_config, _dir(test_config, "tvshow"), "Dark (2017)")
        _tunnel_on(client, folder, TunnelState.BLOCKED)

        body = client.get("/staging/media").json()

        [card] = body["stuck"]
        assert (card["journeyId"], card["kind"], body["moving"]) == ("tunnel-1", "show", [])
        assert card["requester"]["via"] == "qbittorrent"

    def test_a_step_error_at_the_plex_rung_is_listed(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """A tunnel blocked by a step error at its Plex check is a ``settled`` card, with no ``failedStep``.

        The contract's ``failedStep`` names the pipeline's steps, and ``plex`` is none of them: the
        card's ladder says the block, and the staging answers (never a 500 for one card).
        """
        client = v1_client(rights=_READER)
        folder, _ = _folder(test_config, _dir(test_config, "movie"), "Dune (2021)")
        tunnel = Tunnel(
            id=TunnelId("tunnel-1"), created_at=1000, updated_at=1000, info_hash=_HASH, staging_path=str(folder)
        )
        for at, rung in enumerate((Rung.SCRAPE, Rung.DISPATCH, Rung.PLEX), start=1100):
            tunnel.advance(rung, at)
        tunnel.block(BlockReason.STEP_ERROR, {"error": "boom"}, 1200)
        _services(client).app_store.tunnels.save(tunnel)

        response = client.get("/staging/media")

        assert response.status_code == 200
        [card] = response.json()["settled"]
        assert card["journeyId"] == "tunnel-1" and "failedStep" not in card

    def test_a_dispatch_step_error_serves_the_reason_its_step_gave(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """A tunnel a dispatch skip blocked carries the step's own reason on its card, read back from its block."""
        client = v1_client(rights=_READER)
        folder, _ = _folder(test_config, _dir(test_config, "movie"), "Dune (2021)")
        tunnel = Tunnel(
            id=TunnelId("tunnel-1"), created_at=1000, updated_at=1000, info_hash=_HASH, staging_path=str(folder)
        )
        tunnel.advance(Rung.DISPATCH, 1100)
        said = StepReason(StepReasonCode.DISPATCH_IDENTITY_UNVERIFIED, {"name": "Dune (2021)", "cause": "no_id"})
        tunnel.block(
            BlockReason.STEP_ERROR, {"error": "dispatch skipped", DETAIL_STEP_REASON: step_reason_json(said)}, 1200
        )
        _services(client).app_store.tunnels.save(tunnel)

        [card] = client.get("/staging/media").json()["stuck"]

        assert card["failedStep"] == "dispatch"
        assert card["failedReason"] == {
            "code": "step.dispatch.identity_unverified",
            "params": {"name": "Dune (2021)", "cause": "no_id"},
        }

    def test_a_superseded_folder_is_its_closed_tunnel_s_card_never_moving(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """A tunnel closed ``superseded``, its folder still staged: a ``stuck`` card, closure and winner served."""
        client = v1_client(rights=_READER)
        folder, _ = _folder(test_config, _dir(test_config, "movie"), "Dune (2021)")
        tunnel = Tunnel(
            id=TunnelId("tunnel-1"), created_at=1000, updated_at=1000, info_hash=_HASH, staging_path=str(folder)
        )
        tunnel.advance(Rung.DISPATCH, 1100)
        tunnel.close(ClosureReason.SUPERSEDED, "Dune.2021.2160p", 1200)
        _services(client).app_store.tunnels.save(tunnel)

        body = client.get("/staging/media").json()

        assert (body["moving"], body["settled"]) == ([], [])
        [card] = body["stuck"]
        assert (card["journeyId"], card["droppedByHand"]) == ("tunnel-1", False)
        assert card["closure"] == {"reason": "superseded", "at": 1200, "winner": "Dune.2021.2160p"}

    def test_a_tunnel_of_an_acquisition_names_it(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """The tunnel's wanted row is the card's ``acquisitionId``; a folder no tunnel links to one names none."""
        client = v1_client(rights=_READER)
        folder, _ = _folder(test_config, _dir(test_config, "movie"), "Dune (2021)")
        _folder(test_config, _dir(test_config, "movie"), "Alien (1979)")
        tunnel = Tunnel(
            id=TunnelId("tunnel-1"),
            created_at=1000,
            updated_at=1000,
            info_hash=_HASH,
            wanted_id=7,
            staging_path=str(folder),
        )
        tunnel.advance(Rung.SCRAPE, 1100)
        _services(client).app_store.tunnels.save(tunnel)

        moving = client.get("/staging/media").json()["moving"]

        assert sorted((card["title"], card["acquisitionId"]) for card in moving) == [
            ("Alien (1979)", None),
            ("Dune (2021)", "7"),
        ]

    def test_a_card_s_media_id_addresses_the_staging_verbs(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """The card names its staged medium (row 106): its ``mediaId`` is the key ``continueStagedMedia`` takes."""
        client = v1_client(rights=_CONTROL)
        folder, media_id = _folder(test_config, _dir(test_config, "movie"), "Dune (2021)")
        _tunnel_on(client, folder, TunnelState.BLOCKED)

        [card] = client.get("/staging/media").json()["stuck"]
        response = client.post(f"/staging/media/{card['mediaId']}/continue", json={"outcome": "left"})

        assert card["mediaId"] == media_id
        assert (response.status_code, response.json()) == (200, {"ok": True})

    @pytest.mark.parametrize("gone", [False, True], ids=["folder-staged", "folder-gone"])
    def test_a_tunnel_card_names_a_staged_medium_only_while_its_folder_is_there(
        self, v1_client: Callable[..., TestClient], test_config: Config, gone: bool
    ) -> None:
        """A tunnel whose folder left the staging (filed, or removed by hand) serves ``mediaId`` ``null``.

        Row 106: « nullable where no staged medium backs the card ». The tunnel's ``staging_path`` stays its
        last once the folder is gone; an id derived from it would answer ``media.not_found``, or a later
        folder of the same name.
        """
        client = v1_client(rights=_READER)
        folder, media_id = _folder(test_config, _dir(test_config, "movie"), "Dune (2021)")
        _tunnel_on(client, folder, TunnelState.BLOCKED)
        if gone:
            shutil.rmtree(folder)

        stuck = client.get("/staging/media").json()["stuck"]

        assert [card["mediaId"] for card in stuck] == [None if gone else media_id]

    def test_a_folder_nothing_says_is_a_medium_has_no_card(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """A folder of the ingest's or of the « other » directory, no acquisition behind it, is nobody's medium."""
        _folder(test_config, _dir(test_config, None, role="ingest"), "Release.2021")
        _folder(test_config, _dir(test_config, "other"), "Something")
        _folder(test_config, _dir(test_config, "movie"), "Dune (2021)")

        moving = v1_client(rights=_READER).get("/staging/media").json()["moving"]

        assert [card["title"] for card in moving] == ["Dune (2021)"]

    def test_without_an_acquisition_right_it_is_forbidden(self, v1_client: Callable[..., TestClient]) -> None:
        """A role holding neither ``acquisition.request`` nor ``acquisition.see.others``: 403 ``right.missing``."""
        response = v1_client(rights=frozenset({Right.LIBRARY_READ})).get("/staging/media")

        assert _problem(response) == (403, "right.missing")


class TestDestinationsAndCopies:
    """``readStagingDestinations`` and ``readStagedMediaCopies``."""

    def test_the_destinations_are_the_non_media_directories(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """Neither a film's, a show's nor the ingest's directory: the rest, in the configuration's order."""
        body = v1_client(rights=_READER).get("/staging/destinations").json()

        expected = [
            {"id": one.id, "name": one.name, "fileType": one.file_type}
            for one in test_config.staging_dirs
            if one.role is None and one.file_type not in ("movie", "tvshow")
        ]
        assert body == expected and expected

    def test_a_folder_no_tunnel_carries_is_unknown(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """No tunnel names its torrent: ``unknown``, treated as the only copy."""
        _, media_id = _folder(test_config, _dir(test_config, "movie"), "Dune (2021)")

        response = v1_client(rights=_READER).get(f"/staging/media/{media_id}/copies")

        assert (response.status_code, response.json()) == (200, {**_SHOWN, "case": "unknown", "journeys": []})

    @pytest.mark.parametrize(
        ("action", "held", "case"),
        [("copied", True, "keeps_files"), ("moved", True, "only_copy"), ("copied", False, "only_copy")],
        ids=["copied-held", "moved", "copied-gone"],
    )
    def test_the_tracker_and_the_client_say_the_copies(
        self,
        v1_client: Callable[..., TestClient],
        test_config: Config,
        monkeypatch: pytest.MonkeyPatch,
        action: str,
        held: bool,
        case: str,
    ) -> None:
        """Through the process's wiring: ingest's tracker under the data directory, the shared torrent client.

        Copied while the client holds the torrent: ``keeps_files``; moved, or the torrent gone: ``only_copy``.
        """
        monkeypatch.setattr(test_config.torrent, "active", "qbittorrent")
        monkeypatch.setattr(facts_module, "shared_torrent_client", _client_holding({_HASH} if held else set()))
        IngestTracker(tracker_file(test_config.paths.data_dir)).mark_ingested(_HASH, "Dune", action)
        client = v1_client(rights=_READER)
        folder, media_id = _folder(test_config, _dir(test_config, "movie"), "Dune (2021)")
        _tunnel_on(client, folder, TunnelState.BLOCKED)

        response = client.get(f"/staging/media/{media_id}/copies")

        assert (response.status_code, response.json()) == (200, {**_SHOWN, "case": case, "journeys": ["tunnel-1"]})

    def test_the_copies_of_a_medium_the_reader_has_no_card_of_are_not_found(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """An account that reads its own cards only learns nothing of another's folder, not even that it is there."""
        _, media_id = _folder(test_config, _dir(test_config, "movie"), "Dune (2021)")

        response = v1_client(rights=frozenset({Right.ACQUISITION_REQUEST})).get(f"/staging/media/{media_id}/copies")

        assert _problem(response) == (404, "media.not_found")

    def test_copies_of_an_unknown_id_is_not_found(self, v1_client: Callable[..., TestClient]) -> None:
        """No staged folder has the id: 404 ``media.not_found``."""
        assert _problem(v1_client(rights=_READER).get("/staging/media/0123456789abcdef/copies")) == (
            404,
            "media.not_found",
        )


class TestContinue:
    """``continueStagedMedia``: the tunnel resumed."""

    def test_continue_resumes_the_blocked_tunnel(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """200 ``ok``; the tunnel's block lifted, its start asked."""
        client = v1_client(rights=_CONTROL)
        folder, media_id = _folder(test_config, _dir(test_config, "movie"), "Dune (2021)")
        _tunnel_on(client, folder, TunnelState.BLOCKED)

        response = client.post(f"/staging/media/{media_id}/continue", json={"outcome": "left"})

        assert (response.status_code, response.json()) == (200, {"ok": True})
        resumed = _services(client).app_store.tunnels.get(TunnelId("tunnel-1"))
        assert resumed is not None and resumed.state is not TunnelState.BLOCKED

    @pytest.mark.parametrize(
        ("ask", "choice_logged"),
        [(None, False), ({"outcome": "left"}, False), ({"outcome": "resolved", "choice": "Dune: Part One"}, True)],
        ids=["no-body", "left", "resolved-with-choice"],
    )
    def test_every_outcome_resumes_from_the_stopped_rung(
        self,
        v1_client: Callable[..., TestClient],
        test_config: Config,
        logged_events: LoggedEvents,
        ask: dict[str, str] | None,
        choice_logged: bool,
    ) -> None:
        """No body, ``left``, ``resolved``: each resumes the tunnel, never a re-scrape; a picked title is logged.

        No verb applies a title to a staged medium yet: the ``choice`` is logged
        ``http_v1.staging.choice_not_applied``, never silently dropped.
        """
        client = v1_client(rights=_CONTROL)
        folder, media_id = _folder(test_config, _dir(test_config, "movie"), "Dune (2021)")
        _tunnel_on(client, folder, TunnelState.BLOCKED)

        with logged_events() as logs:
            response = client.post(f"/staging/media/{media_id}/continue", json=ask)

        assert (response.status_code, response.json()) == (200, {"ok": True})
        runs = _services(client).app_store.runs
        jobs = [request.tunnel_job for request in [*runs.queued(), *runs.running()] if request.kind is RunKind.TUNNEL]
        assert jobs == [TunnelJob(TunnelAction.RESUME, "tunnel-1")]
        noted = [one for one in logs if one["event"] == "http_v1.staging.choice_not_applied"]
        assert [(one["media_id"], one["outcome"]) for one in noted] == (
            [(media_id, "resolved")] if choice_logged else []
        )

    def test_a_folder_left_as_it_is_stays_so(self, v1_client: Callable[..., TestClient], test_config: Config) -> None:
        """« Laisser tel quel » dismisses the decision that waits, and no pass asks the question again.

        It resumed the tunnel: the scrape ran again and filed the same decision two seconds later
        (the play of 2026-12-27). The folder keeps its card, set aside, and the arrival watch opens no
        tunnel on it.
        """
        client = v1_client(rights=_CONTROL)
        folder, media_id = _folder(test_config, _dir(test_config, "movie"), "Dune (2021)")
        store = _services(client).app_store
        tunnel = Tunnel(id=TunnelId("tunnel-1"), created_at=1000, updated_at=1000, staging_path=str(folder))
        tunnel.advance(Rung.SCRAPE, 1100)
        tunnel.block(BlockReason.IDENTITY_PENDING, {"trigger": "ambiguous"}, 1200)
        store.tunnels.save(tunnel)
        writer = DecisionWriter(test_config.app_db_path)
        asked = {"media_kind": "movie", "extracted_title": "Dune", "extracted_year": 2021, "trigger": "ambiguous"}
        writer.upsert(staging_path=folder, candidates_json="[]", run_uid=None, **asked)

        response = client.post(f"/staging/media/{media_id}/continue", json={"outcome": "left"})
        writer.upsert(staging_path=folder, candidates_json="[]", run_uid="next-pass", **asked)

        assert (response.status_code, response.json()) == (200, {"ok": True})
        assert [*store.runs.queued(), *store.runs.running()] == []
        decisions = client.get("/decisions/").json()
        assert (decisions["pending"], [one["state"] for one in decisions["settled"]]) == ([], ["dismissed"])
        [card] = client.get("/acquisition/to-handle").json()["arrivals"]
        assert card["mediaId"] == media_id
        assert "aside" in {rung["state"] for rung in card["ladder"]}
        assert ended_holds(store.tunnels.listed(), test_config.paths.staging_dir).keys() == {media_id}

    def _left(self, client: TestClient, test_config: Config) -> tuple[Path, str]:
        """A folder no provider knows, left as it is by a person: its card is set aside, its tunnel ended."""
        folder, media_id = _folder(test_config, _dir(test_config, "movie"), "Dune (2021)")
        store = _services(client).app_store
        tunnel = Tunnel(
            id=TunnelId("tunnel-1"), created_at=1000, updated_at=1000, wanted_id=7, staging_path=str(folder)
        )
        tunnel.advance(Rung.SCRAPE, 1100)
        tunnel.block(BlockReason.IDENTITY_PENDING, {"trigger": "ambiguous"}, 1200)
        store.tunnels.save(tunnel)
        DecisionWriter(test_config.app_db_path).upsert(
            staging_path=folder,
            media_kind="movie",
            extracted_title="Dune",
            extracted_year=2021,
            trigger="ambiguous",
            candidates_json="[]",
            run_uid=None,
        )
        assert client.post(f"/staging/media/{media_id}/continue", json={"outcome": "left"}).status_code == 200
        return folder, media_id

    @pytest.mark.parametrize("act", ["continue", "requeue"])
    def test_a_folder_left_as_it_is_is_taken_up_again(
        self, v1_client: Callable[..., TestClient], test_config: Config, act: str
    ) -> None:
        """Its card promises it: the same tunnel is asked on from its scrape, its decision waiting again.

        It answered 409 ``staging.not_in_tunnel`` and ``journey.ended`` (the replay of 2026-12-28): only the
        deletion worked.
        """
        rights = _CONTROL | {Right.ACQUISITION_PILOT_ANY}
        client = v1_client(rights=rights)
        _, media_id = self._left(client, test_config)

        address = (
            f"/staging/media/{media_id}/continue" if act == "continue" else "/acquisition/journeys/tunnel-1/requeue"
        )
        response = client.post(address)

        assert response.status_code == (200 if act == "continue" else 202), response.json()
        store = _services(client).app_store
        tunnel = store.tunnels.get(TunnelId("tunnel-1"))
        assert tunnel is not None
        assert (tunnel.state, tunnel.wanted_id) == (TunnelState.QUEUED, 7)
        assert [request.tunnel_job for request in store.runs.queued()] == [TunnelJob(TunnelAction.RESUME, "tunnel-1")]
        assert [one["mediaId"] for one in client.get("/decisions/").json()["pending"]] == [media_id]

    def test_every_journey_of_a_folder_left_as_it_is_goes_on(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """Two journeys share the folder: « Continuer » sends both on, none is left ended nor waiting."""
        client = v1_client(rights=_CONTROL)
        folder, media_id = self._left(client, test_config)
        store = _services(client).app_store
        beside = Tunnel(id=TunnelId("tunnel-2"), created_at=1001, updated_at=1001, staging_path=str(folder))
        beside.advance(Rung.SCRAPE, 1100)
        beside.block(BlockReason.IDENTITY_PENDING, {"trigger": "ambiguous"}, 1200)
        beside.done(1300)
        store.tunnels.save(beside)

        assert client.post(f"/staging/media/{media_id}/continue").status_code == 200

        assert {tunnel.id: tunnel.state for tunnel in store.tunnels.listed()} == dict.fromkeys(
            ("tunnel-1", "tunnel-2"), TunnelState.QUEUED
        )
        assert len(store.runs.queued()) == 2

    def test_a_folder_left_as_it_is_is_associated_by_hand(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """The decision left, which the interface finds by the folder's ``mediaId``, takes the identity found."""
        client = v1_client(rights=_CONTROL)
        _, media_id = self._left(client, test_config)

        [left] = client.get("/decisions/").json()["settled"]
        assert (left["state"], left["mediaId"]) == ("dismissed", media_id)
        response = client.post(
            f"/decisions/{left['id']}/resolve",
            json={"provider": "tmdb", "providerId": 438631, "via": "search_override"},
        )

        assert response.status_code == 200, response.json()
        store = _services(client).app_store
        assert [request.tunnel_job for request in store.runs.queued()] == [TunnelJob(TunnelAction.RESUME, "tunnel-1")]
        [settled] = client.get("/decisions/").json()["settled"]
        assert (settled["state"], settled["choice"]["id"]) == ("resolved", 438631)

    def test_leaving_twice_leaves_it_so(self, v1_client: Callable[..., TestClient], test_config: Config) -> None:
        """« Laisser tel quel » on a folder already left changes nothing, and says so."""
        client = v1_client(rights=_CONTROL)
        _, media_id = self._left(client, test_config)

        response = client.post(f"/staging/media/{media_id}/continue", json={"outcome": "left"})

        assert (response.status_code, response.json()) == (200, {"ok": True})
        tunnel = _services(client).app_store.tunnels.get(TunnelId("tunnel-1"))
        assert tunnel is not None and tunnel.set_aside

    def test_a_folder_left_then_gone_is_not_taken_up(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """Its folder removed by hand, the journey has ended: 409 ``journey.ended``, nothing asked."""
        client = v1_client(rights=_CONTROL | {Right.ACQUISITION_PILOT_ANY})
        folder, _ = self._left(client, test_config)
        shutil.rmtree(folder)

        response = client.post("/acquisition/journeys/tunnel-1/requeue")

        assert _problem(response) == (409, "journey.ended")
        assert client.get("/decisions/").json()["pending"] == []

    def test_continue_of_a_folder_no_tunnel_carries_is_refused(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """Nothing to resume: 409 ``staging.not_in_tunnel``."""
        _, media_id = _folder(test_config, _dir(test_config, "movie"), "Dune (2021)")

        response = v1_client(rights=_CONTROL).post(f"/staging/media/{media_id}/continue")

        assert _problem(response) == (409, "staging.not_in_tunnel")

    def test_a_move_refused_on_a_filed_medium_is_its_own_refusal_never_the_lock(
        self, v1_client: Callable[..., TestClient], test_config: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Row 119: a tunnel move refused ``MediumFiled`` is 409 ``tunnel.medium_filed``, never ``library.locked``.

        ``MediumFiled`` is an ``IllegalMove`` that is not a lock: the medium left the staging, no worker
        holds it. It is matched before the generic ``IllegalMove`` arm.
        """
        client = v1_client(rights=_CONTROL)
        folder, media_id = _folder(test_config, _dir(test_config, "movie"), "Dune (2021)")
        _tunnel_on(client, folder, TunnelState.BLOCKED)

        def filed(*args: Any, **kwargs: Any) -> None:
            """Refuse the move: the tunnel filed its medium.

            Args:
                *args: The move's arguments.
                **kwargs: Its keywords.

            Raises:
                MediumFiled: Always.
            """
            raise MediumFiled("its medium is filed")

        monkeypatch.setattr(_services(client).tunnels.tunnels, "resume", filed)

        response = client.post(f"/staging/media/{media_id}/continue")

        assert _problem(response) == (409, "tunnel.medium_filed")

    def test_continue_of_an_unknown_id_is_not_found(self, v1_client: Callable[..., TestClient]) -> None:
        """No staged folder has the id: 404 ``media.not_found``."""
        response = v1_client(rights=_CONTROL).post("/staging/media/0123456789abcdef/continue")

        assert _problem(response) == (404, "media.not_found")

    def test_continue_without_pipeline_control_is_forbidden(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """A reader: 403 ``right.missing`` naming ``pipeline.control``."""
        _, media_id = _folder(test_config, _dir(test_config, "movie"), "Dune (2021)")

        response = v1_client(rights=_READER).post(f"/staging/media/{media_id}/continue")

        assert _problem(response) == (403, "right.missing")
        assert response.json()["params"] == {"rights": ["pipeline.control"]}


class TestDiscardAndDelete:
    """``discardStagedMedia`` (the quarantine) and ``deleteStagedMedia`` (the real deletion), journaled."""

    def test_discard_moves_to_the_quarantine_and_journals(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """200 with ``quarantine_path`` spelt as the contract spells it; the folder is there, the move journaled."""
        folder, media_id = _folder(test_config, _dir(test_config, "movie"), "Dune (2021)")

        response = v1_client(rights=_CONTROL).post(f"/staging/media/{media_id}/discard", json=_WHOLE)

        assert response.status_code == 200
        body = response.json()
        assert (body["ok"], body["journaled"]) == (True, True)
        assert not folder.exists() and (Path(body["quarantine_path"]) / "video.mkv").is_file()

    def test_discard_while_its_tunnel_runs_waits_its_turn(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """202: a worker carries the folder, nothing moves yet, and the act is in the queue (§ 6)."""
        client = v1_client(rights=_CONTROL)
        folder, media_id = _folder(test_config, _dir(test_config, "movie"), "Dune (2021)")
        _tunnel_on(client, folder, TunnelState.RUNNING)

        response = client.post(f"/staging/media/{media_id}/discard", json=_WHOLE)

        assert response.status_code == 202
        assert folder.is_dir()
        [act] = client.get("/acts").json()["acts"]
        assert (act["uid"], act["verb"], act["state"]) == (response.json()["act"], "discard_staged", "queued")
        assert (act["mediaId"], act["journeyId"], act["cancellable"]) == (media_id, "tunnel-1", True)

    @pytest.mark.parametrize("act", [("POST", "/discard"), ("DELETE", "")], ids=["discard", "delete"])
    def test_a_folder_gone_already_ends_the_journey_that_waited_on_it(
        self, v1_client: Callable[..., TestClient], test_config: Config, act: tuple[str, str]
    ) -> None:
        """Removed by hand since the card was drawn: said gone, and the card that offered it leaves."""
        client = v1_client(rights=_CONTROL)
        folder, media_id = _folder(test_config, _dir(test_config, "movie"), "Dune (2021)")
        tunnel = _tunnel_on(client, folder, TunnelState.BLOCKED)
        shutil.rmtree(folder)

        assert _problem(client.get(f"/staging/media/{media_id}/copies")) == (404, "staging.folder_gone")
        response = client.request(act[0], f"/staging/media/{media_id}{act[1]}", json=_WHOLE)

        assert _problem(response) == (404, "staging.folder_gone")
        kept = _services(client).app_store.tunnels.get(tunnel.id)
        assert kept is not None and kept.state is TunnelState.DONE

    @pytest.mark.parametrize("seen", [False, True], ids=["not seen yet", "seen gone by the supervisor"])
    def test_a_folder_a_person_left_as_it_is_and_gone_since_is_said_gone(
        self, v1_client: Callable[..., TestClient], test_config: Config, seen: bool
    ) -> None:
        """Its journey ended when it was left: gone is said all the same, never « renamed or filed since »."""
        client = v1_client(rights=_CONTROL)
        folder, media_id = _folder(test_config, _dir(test_config, "movie"), "Dune (2021)")
        tunnel = _set_aside_on(client, folder)
        shutil.rmtree(folder)
        store = _services(client).app_store
        if seen:
            tunnel.folder_left(1400)
            store.tunnels.save(tunnel)

        assert _problem(client.get(f"/staging/media/{media_id}/copies")) == (404, "staging.folder_gone")
        response = client.request("DELETE", f"/staging/media/{media_id}", json=_WHOLE)

        assert _problem(response) == (404, "staging.folder_gone")
        kept = store.tunnels.get(tunnel.id)
        assert kept is not None and (kept.state, kept.holds_set_aside) == (TunnelState.DONE, False)

    def test_a_folder_a_person_left_as_it_is_and_filed_elsewhere_since_is_not_said_gone(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """Reclassified by another page: it is on the disk, under another directory."""
        client = v1_client(rights=_CONTROL)
        folder, media_id = _folder(test_config, _dir(test_config, "movie"), "Dune (2021)")
        tunnel = _set_aside_on(client, folder)
        tunnel.folder_taken("medium", 1400)
        _services(client).app_store.tunnels.save(tunnel)
        folder.rename(folder.with_name("elsewhere"))

        response = client.request("DELETE", f"/staging/media/{media_id}", json=_WHOLE)

        assert _problem(response) == (404, "media.not_found")

    @pytest.mark.parametrize("why", ["runs", "cut short", "back", "of another"])
    def test_a_journey_that_may_have_its_folder_still_is_left(
        self, v1_client: Callable[..., TestClient], test_config: Config, why: str
    ) -> None:
        """A worker on it, a step cut short, a link in its place, another's request: not ended, and not said gone."""
        rights = frozenset({Right.PIPELINE_CONTROL}) if why == "of another" else _CONTROL
        client = v1_client(rights=rights)
        folder, media_id = _folder(test_config, _dir(test_config, "movie"), "Dune (2021)")
        tunnel = _tunnel_on(client, folder, TunnelState.RUNNING if why == "runs" else TunnelState.BLOCKED)
        store = _services(client).app_store
        if why == "cut short":
            tunnel.folder_mark = "mark"
            store.tunnels.save(tunnel)
        shutil.rmtree(folder)
        if why == "back":
            folder.symlink_to("/nowhere/at/all")

        response = client.post(f"/staging/media/{media_id}/discard", json=_WHOLE)

        assert _problem(response) == (404, "media.not_found")
        kept = store.tunnels.get(tunnel.id)
        assert kept is not None and kept.state is tunnel.state

    @pytest.mark.parametrize("act", [("POST", "/discard"), ("DELETE", "")], ids=["discard", "delete"])
    @pytest.mark.parametrize("why", ["not listed", "not entered", "missing", "not mounted"])
    def test_a_directory_that_cannot_be_read_says_nothing_of_its_folders(
        self,
        v1_client: Callable[..., TestClient],
        test_config: Config,
        monkeypatch: pytest.MonkeyPatch,
        request: pytest.FixtureRequest,
        act: tuple[str, str],
        why: str,
    ) -> None:
        """The folder is there still: its journey is left, nothing goes, and the refusal says what was not read."""
        client = v1_client(rights=_CONTROL)
        folder, media_id = _folder(test_config, _dir(test_config, "movie"), "Dune (2021)")
        tunnel = _tunnel_on(client, folder, TunnelState.BLOCKED)
        elsewhere = folder.parent.with_name("elsewhere")
        if why in ("not listed", "not entered"):
            folder.parent.chmod(0o300 if why == "not listed" else 0o600)
            request.addfinalizer(lambda: folder.parent.chmod(0o755))
        elif why == "missing":
            folder.parent.rename(elsewhere)
        else:
            folder.rename(elsewhere)
            monkeypatch.setattr("personalscraper.app.tunnels.staging.volume_of", lambda _path: "/Volumes/Gone")

        read = client.get(f"/staging/media/{media_id}/copies")
        response = client.request(act[0], f"/staging/media/{media_id}{act[1]}", json=_WHOLE)

        assert (_problem(read), _problem(response)) == ((503, "staging.unreadable"), (503, "staging.unreadable"))
        kept = _services(client).app_store.tunnels.get(tunnel.id)
        assert kept is not None and kept.state is TunnelState.BLOCKED
        if why in ("not listed", "not entered"):
            folder.parent.chmod(0o755)
            assert (folder / "video.mkv").is_file()

    def test_delete_journals_and_removes(self, v1_client: Callable[..., TestClient], test_config: Config) -> None:
        """200 ``journaled``; the folder is gone, the deletion in the journal."""
        folder, media_id = _folder(test_config, _dir(test_config, "movie"), "Dune (2021)")

        response = v1_client(rights=_CONTROL).request("DELETE", f"/staging/media/{media_id}", json=_WHOLE)

        assert (response.status_code, response.json()) == (200, {"ok": True, "journaled": True})
        assert not folder.exists()
        assert [row["path"] for row in list_recent(test_config.app_db_path)] == [str(folder)]

    def test_delete_is_refused_on_the_staging_role(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """The read-only instance (the staging clone): 403 ``instance.forbidden_write``, even to an Admin."""
        folder, media_id = _folder(test_config, _dir(test_config, "movie"), "Dune (2021)")
        ceiling = InstanceCeiling(forbidden=WRITE_RIGHTS, read_only=True)

        response = v1_client(role="admin", ceiling=ceiling).request("DELETE", f"/staging/media/{media_id}", json=_WHOLE)

        assert _problem(response) == (403, "instance.forbidden_write")
        assert (folder / "video.mkv").is_file()

    def test_delete_of_an_unknown_id_is_not_found(self, v1_client: Callable[..., TestClient]) -> None:
        """No staged folder has the id: 404 ``media.not_found``."""
        assert _problem(
            v1_client(rights=_CONTROL).request("DELETE", "/staging/media/0123456789abcdef", json=_WHOLE)
        ) == (
            404,
            "media.not_found",
        )


class TestReclassify:
    """``reclassifyStagedMedia`` and its inverse ``restoreReclassifiedMedia``."""

    def test_reclassify_then_restore_round_trip(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """Filed into the e-books, then put back where it came from."""
        client = v1_client(rights=_CONTROL)
        folder, media_id = _folder(test_config, _dir(test_config, "movie"), "Book")
        ebooks = next(one for one in test_config.staging_dirs if one.file_type == "ebook")

        filed = client.post(f"/staging/media/{media_id}/reclassify", json={"destination": ebooks.name})

        assert filed.status_code == 200
        assert (filed.json()["ok"], filed.json()["destination"]) == (True, ebooks.name)
        assert not folder.exists()
        restored = client.delete(f"/staging/media/{filed.json()['mediaId']}/reclassify")
        assert (restored.status_code, restored.json()) == (200, {"ok": True, "left": []})
        assert (folder / "video.mkv").is_file()

    def test_reclassify_answers_the_address_its_restore_takes(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """The answer names the medium's ``mediaId`` where it was filed: an opaque id the client cannot compose."""
        client = v1_client(rights=_CONTROL)
        _, media_id = _folder(test_config, _dir(test_config, "movie"), "Book")
        ebooks = next(one for one in test_config.staging_dirs if one.file_type == "ebook")

        filed = client.post(f"/staging/media/{media_id}/reclassify", json={"destination": ebooks.name})

        assert filed.json() == {
            "ok": True,
            "destination": ebooks.name,
            "mediaId": media_id_for(f"{folder_name(ebooks)}/Book"),
        }

    def test_an_unknown_destination_is_invalid(self, v1_client: Callable[..., TestClient], test_config: Config) -> None:
        """400 ``request.invalid`` naming ``destination``; nothing moved."""
        folder, media_id = _folder(test_config, _dir(test_config, "movie"), "Book")

        response = v1_client(rights=_CONTROL).post(f"/staging/media/{media_id}/reclassify", json={"destination": "x"})

        assert _problem(response) == (400, "request.invalid")
        assert response.json()["params"] == {"fields": ["destination"]}
        assert folder.is_dir()

    def test_a_taken_place_is_refused(self, v1_client: Callable[..., TestClient], test_config: Config) -> None:
        """A folder of that name already in the destination: 409 ``staging.place_taken``."""
        ebooks = next(one for one in test_config.staging_dirs if one.file_type == "ebook")
        _folder(test_config, folder_name(ebooks), "Book")
        _, media_id = _folder(test_config, _dir(test_config, "movie"), "Book")

        response = v1_client(rights=_CONTROL).post(
            f"/staging/media/{media_id}/reclassify", json={"destination": ebooks.name}
        )

        assert _problem(response) == (409, "staging.place_taken")

    def test_reclassify_under_a_running_tunnel_is_refused(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """A worker carries the folder: 409 ``staging.in_tunnel``, waiting would change nothing; nothing moves."""
        client = v1_client(rights=_CONTROL)
        folder, media_id = _folder(test_config, _dir(test_config, "movie"), "Book")
        _tunnel_on(client, folder, TunnelState.RUNNING)
        ebooks = next(one for one in test_config.staging_dirs if one.file_type == "ebook")

        response = client.post(f"/staging/media/{media_id}/reclassify", json={"destination": ebooks.name})

        assert _problem(response) == (409, "staging.in_tunnel")
        assert (folder / "video.mkv").is_file()

    @pytest.mark.parametrize("state", [TunnelState.BLOCKED, TunnelState.RUNNING], ids=["blocked", "running"])
    def test_restore_under_a_tunnel_on_the_new_place_is_refused(
        self, v1_client: Callable[..., TestClient], test_config: Config, state: TunnelState
    ) -> None:
        """A tunnel carries the folder where it was filed: refused under reclassify's codes; nothing moves."""
        client = v1_client(rights=_CONTROL)
        origin, media_id = _folder(test_config, _dir(test_config, "movie"), "Book")
        ebooks = next(one for one in test_config.staging_dirs if one.file_type == "ebook")
        client.post(f"/staging/media/{media_id}/reclassify", json={"destination": ebooks.name})
        target = test_config.paths.staging_dir / folder_name(ebooks) / "Book"
        _tunnel_on(client, target, state)

        response = client.delete(f"/staging/media/{media_id_for(f'{folder_name(ebooks)}/Book')}/reclassify")

        assert _problem(response) == (409, "staging.in_tunnel")
        assert (target / "video.mkv").is_file() and not origin.exists()

    def test_restore_of_a_medium_never_reclassified_is_refused(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """Nowhere to put it back: 409 ``staging.not_reclassified``."""
        _, media_id = _folder(test_config, _dir(test_config, "movie"), "Book")

        response = v1_client(rights=_CONTROL).delete(f"/staging/media/{media_id}/reclassify")

        assert _problem(response) == (409, "staging.not_reclassified")


#: The six writes, each ``(method, path under the medium, body)``.
_WRITES: Final = (
    ("POST", "/continue", None),
    ("POST", "/discard", _WHOLE),
    ("POST", "/enqueue", None),
    ("DELETE", "", _WHOLE),
    ("POST", "/reclassify", {"destination": "ebooks"}),
    ("DELETE", "/reclassify", None),
)

#: The three reads, each ``(path, whether it names a medium)``.
_READS: Final = (("/staging/media", False), ("/staging/destinations", False), ("/copies", True))


class TestRights:
    """Each verb's right, checked before it reaches the disk: a write needs ``pipeline.control``."""

    @pytest.mark.parametrize(("method", "suffix", "body"), _WRITES)
    def test_a_write_without_pipeline_control_is_forbidden(
        self,
        v1_client: Callable[..., TestClient],
        test_config: Config,
        method: str,
        suffix: str,
        body: dict[str, Any] | None,
    ) -> None:
        """A reader: 403 ``right.missing`` naming ``pipeline.control``; the folder intact."""
        folder, media_id = _folder(test_config, _dir(test_config, "movie"), "Dune (2021)")

        response = v1_client(rights=_READER).request(method, f"/staging/media/{media_id}{suffix}", json=body)

        assert _problem(response) == (403, "right.missing")
        assert response.json()["params"] == {"rights": ["pipeline.control"]}
        assert (folder / "video.mkv").is_file()

    @pytest.mark.parametrize(("method", "suffix", "body"), _WRITES)
    def test_a_write_on_the_staging_instance_is_forbidden(
        self,
        v1_client: Callable[..., TestClient],
        test_config: Config,
        method: str,
        suffix: str,
        body: dict[str, Any] | None,
    ) -> None:
        """The read-only instance (the staging clone): 403 ``instance.forbidden_write`` even to an Admin."""
        folder, media_id = _folder(test_config, _dir(test_config, "movie"), "Dune (2021)")
        ceiling = InstanceCeiling(forbidden=WRITE_RIGHTS, read_only=True)

        response = v1_client(role="admin", ceiling=ceiling).request(
            method, f"/staging/media/{media_id}{suffix}", json=body
        )

        assert _problem(response) == (403, "instance.forbidden_write")
        assert (folder / "video.mkv").is_file()

    @pytest.mark.parametrize(("path", "of_a_medium"), _READS)
    def test_a_read_without_an_acquisition_right_is_forbidden(
        self, v1_client: Callable[..., TestClient], test_config: Config, path: str, of_a_medium: bool
    ) -> None:
        """Neither ``acquisition.request`` nor ``acquisition.see.others``: 403 ``right.missing``."""
        _, media_id = _folder(test_config, _dir(test_config, "movie"), "Dune (2021)")
        address = f"/staging/media/{media_id}{path}" if of_a_medium else path

        response = v1_client(rights=frozenset({Right.LIBRARY_READ})).get(address)

        assert _problem(response) == (403, "right.missing")


class TestRefusalsOfTheDisk:
    """The refusals a verb meets on the disk and the journal, each under its own code; nothing destroyed."""

    def test_a_write_outside_the_sandbox_is_forbidden(
        self, v1_client: Callable[..., TestClient], test_config: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The sandbox's guard refuses the quarantine: 403 ``instance.forbidden_write``, the folder intact."""

        def outside(config: Config, *paths: Path) -> None:
            """Refuse every path, as a sandbox whose roots hold none of them does.

            Args:
                config: The config.
                *paths: The paths the verb would write.

            Raises:
                SandboxGuardError: Always.
            """
            raise SandboxGuardError("outside the sandbox's roots")

        monkeypatch.setattr(staging_module, "assert_all_within_sandbox", outside)
        folder, media_id = _folder(test_config, _dir(test_config, "movie"), "Dune (2021)")

        response = v1_client(rights=_CONTROL).post(f"/staging/media/{media_id}/discard", json=_WHOLE)

        assert _problem(response) == (403, "instance.forbidden_write")
        assert (folder / "video.mkv").is_file()

    def test_a_deletion_with_no_journal_is_unavailable(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """The journal's table gone: 503 ``library.unavailable``; nothing is destroyed without its trace."""
        folder, media_id = _folder(test_config, _dir(test_config, "movie"), "Dune (2021)")
        with sqlite3.connect(str(test_config.app_db_path)) as conn:
            conn.execute("DROP TABLE destructive_op")

        response = v1_client(rights=_CONTROL).request("DELETE", f"/staging/media/{media_id}", json=_WHOLE)

        assert _problem(response) == (503, "library.unavailable")
        assert (folder / "video.mkv").is_file()

    def test_a_move_the_disk_refuses_is_internal(
        self,
        v1_client: Callable[..., TestClient],
        test_config: Config,
        monkeypatch: pytest.MonkeyPatch,
        logged_events: LoggedEvents,
    ) -> None:
        """The rename refused (not across filesystems): 500 ``internal``, logged, the folder intact where it was."""
        folder, media_id = _folder(test_config, _dir(test_config, "movie"), "Dune (2021)")
        rename = os.rename

        def refused(source: Any, target: Any) -> None:
            """Refuse the folder's rename; let every other one through.

            Args:
                source: What is renamed.
                target: Its new name.

            Raises:
                PermissionError: For the staged folder.
            """
            if Path(source) == folder:
                raise PermissionError(errno.EACCES, "denied")
            rename(source, target)

        monkeypatch.setattr(staging_module.os, "rename", refused)
        client = v1_client(rights=_CONTROL)

        with logged_events() as logs:
            response = client.post(f"/staging/media/{media_id}/discard", json=_WHOLE)

        assert _problem(response) == (500, "internal")
        assert "app.tunnels.staging.move_failed" in [one["event"] for one in logs]
        assert (folder / "video.mkv").is_file()


class _Down:
    """Both TV providers' client, every search failing (and the film's, unused)."""

    def search_series(self, query: str, year: int | None) -> Sequence[Any]:
        """Fail.

        Args:
            query: The title.
            year: The year.

        Raises:
            ConnectionError: Always.
        """
        raise ConnectionError("tvdb down")

    def search_tv(self, query: str, year: int | None) -> Sequence[Any]:
        """Fail.

        Args:
            query: The title.
            year: The year.

        Raises:
            ConnectionError: Always.
        """
        raise ConnectionError("tmdb down")


class TestEnqueue:
    """``enqueueForResolution``: a pending decision filed, seeded by the v1 search binding."""

    def test_a_show_with_both_providers_down_is_filed_unseeded(
        self, v1_client: Callable[..., TestClient], test_config: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Row 99: both TV providers failing is « nobody answered », never a seeded empty deck."""
        monkeypatch.setattr(LazyProviders, "get", lambda self, provider: _Down())
        _, media_id = _folder(test_config, _dir(test_config, "tvshow"), "Dark (2017)")

        response = v1_client(rights=_CONTROL).post(f"/staging/media/{media_id}/enqueue")

        assert response.status_code == 200
        body = response.json()
        assert (body["mediaKind"], body["title"], body["candidatesCount"]) == ("tvshow", "Dark", 0)
        assert body["candidatesSeeded"] is False and body["decisionId"] is not None

    def test_a_terminal_item_is_not_enqueueable(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """An ingest folder: 409 ``staging.not_enqueueable``."""
        _, media_id = _folder(test_config, _dir(test_config, None, role="ingest"), "Release.2021")

        response = v1_client(rights=_CONTROL).post(f"/staging/media/{media_id}/enqueue")

        assert _problem(response) == (409, "staging.not_enqueueable")

    def test_an_unsorted_item_needs_its_kind(self, v1_client: Callable[..., TestClient], test_config: Config) -> None:
        """An ``other`` item with no kind named: 400 ``request.invalid`` naming ``mediaKind``."""
        _, media_id = _folder(test_config, _dir(test_config, "other"), "Something")

        response = v1_client(rights=_CONTROL).post(f"/staging/media/{media_id}/enqueue", json={})

        assert _problem(response) == (400, "request.invalid")
        assert response.json()["params"] == {"fields": ["mediaKind"]}

    def test_an_unsorted_item_waits_while_a_writer_is_admitted(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """Row 691: a run admitted holds the staging: 202, the act waits, the item stays."""
        folder, media_id = _folder(test_config, _dir(test_config, "other"), "The.Wild.Robot.2024.1080p-GRP")
        client = v1_client(rights=_CONTROL)
        request = RunRequest.ask(
            RunKind.PIPELINE, RunTrigger.WEB, RunOptions(), AccountId("account-a"), time.time() - 1
        )
        request.admit(os.getpid(), time.time())
        _services(client).app_store.runs.insert(request)

        response = client.post(f"/staging/media/{media_id}/enqueue", json={"mediaKind": "movie"})

        assert response.status_code == 202
        assert [one["verb"] for one in client.get("/acts").json()["acts"]] == ["enqueue_staged"]
        assert (folder / "video.mkv").is_file()

    def test_enqueue_of_an_unknown_id_is_not_found(self, v1_client: Callable[..., TestClient]) -> None:
        """No staged folder has the id: 404 ``media.not_found``."""
        response = v1_client(rights=_CONTROL).post("/staging/media/0123456789abcdef/enqueue")

        assert _problem(response) == (404, "media.not_found")


class TestTheAnswerAJourneyWaitsFor:
    """« Ce n'est pas un média » on the folder of a download no provider knows, over the real stores.

    It was refused every time: the journey that carried the folder was the one waiting for that very answer.
    """

    FOLDER = "Photo Editor 12"

    @pytest.fixture
    def client(self, v1_client: Callable[..., TestClient]) -> TestClient:
        """A client of an account that pilots the pipeline."""
        return v1_client(rights=_CONTROL)

    @pytest.fixture
    def wanted(self, test_config: Config) -> int:
        """The request the download answered, and what the torrent owes its tracker."""
        with closing(build_acquire_store(test_config.acquire)) as store:
            film = MediaRef(tmdb_id=949)
            followed = store.follow.add(FollowedSeries(media_ref=film, title="Heat", added_at=1, kind="movie"))
            wanted = store.wanted.add(
                WantedItem(media_ref=film, kind="movie", status="grabbed", enqueued_at=1, followed_id=followed)
            )
            store.wanted.set_carried_grabbed_hash(wanted, _HASH)
            store.seed.add(
                SeedObligation(info_hash=_HASH, source_tracker="c411", min_seed_time_s=1, min_ratio=1.0, added_at=1)
            )
            return wanted

    def _waiting(
        self, client: TestClient, config: Config, wanted: int, reason: BlockReason = BlockReason.IDENTITY_PENDING
    ) -> tuple[Path, str]:
        """Lay the download, its journey stopped on its scrape, the question asked.

        Args:
            client: The client.
            config: The configuration.
            wanted: The request it answers.
            reason: What it is stopped on.

        Returns:
            The folder and its ``mediaId``.
        """
        folder, media_id = _folder(config, _dir(config, "movie"), self.FOLDER)
        tunnel = Tunnel(
            id=TunnelId("tunnel-1"),
            created_at=1000,
            updated_at=1000,
            info_hash=_HASH,
            wanted_id=wanted,
            staging_path=str(folder),
        )
        tunnel.advance(Rung.SCRAPE, 1100)
        tunnel.block(reason, {"trigger": "no_match"}, 1200)
        _services(client).app_store.tunnels.save(tunnel)
        DecisionWriter(config.app_db_path).upsert(folder, "movie", self.FOLDER, None, "no_match", "[]", None)
        return folder, media_id

    def _say(self, client: TestClient, config: Config, media_id: str, *journeys: str) -> Any:
        """Answer that it is no medium: an application.

        Args:
            client: The client.
            config: The configuration.
            media_id: The medium.
            journeys: Every journey of its folder, said whole to be no medium; none for the only one it has.

        Returns:
            The answer.
        """
        apps = next(one for one in config.staging_dirs if one.file_type == "app")
        said = {"journeys": list(journeys)} if journeys else {}
        return client.post(f"/staging/media/{media_id}/reclassify", json={"destination": apps.name, **said})

    @staticmethod
    def _request(config: Config, wanted: int) -> tuple[str, str | None, tuple[str, ...], int]:
        """Where the request stands: its status, its release, those tried, and the obligations kept."""
        with closing(build_acquire_store(config.acquire)) as store:
            row = store.wanted.get(wanted)
            assert row is not None
            owed = store.seed.list_active_by_hash(_HASH)
            return row.status, row.grabbed_hash, store.wanted.list_tried_hashes(wanted), len(owed)

    @pytest.mark.parametrize("reason", [BlockReason.IDENTITY_PENDING, BlockReason.STEP_ERROR])
    def test_it_is_taken(self, client: TestClient, test_config: Config, wanted: int, reason: BlockReason) -> None:
        """The folder goes where it was told, the journey and its question end, another release is searched."""
        folder, media_id = self._waiting(client, test_config, wanted, reason)

        answered = self._say(client, test_config, media_id)

        assert answered.status_code == 200, answered.text
        away = test_config.paths.staging_dir / _dir(test_config, "app") / self.FOLDER
        assert (folder.exists(), (away / "video.mkv").is_file()) == (False, True)
        [ended] = _services(client).app_store.tunnels.listed()
        assert ended.state is TunnelState.DONE
        assert client.get("/decisions").json()["pending"] == []
        assert self._request(test_config, wanted) == ("pending", None, (_HASH,), 1)
        queue = client.get("/acquisition/to-handle").json()
        assert [card for card in (*queue["arrivals"], *queue["blocked"]) if card.get("journeyId") == "tunnel-1"] == []

    @pytest.mark.parametrize("stopped", [BlockReason.IDENTITY_PENDING, BlockReason.STEP_ERROR, None])
    def test_undone_everything_is_as_it_was(
        self, client: TestClient, test_config: Config, wanted: int, stopped: BlockReason | None
    ) -> None:
        """Whatever the journey waited for, its turn too: searched on, its request would take a second copy."""
        folder, media_id = self._waiting(client, test_config, wanted, stopped or BlockReason.STEP_ERROR)
        store = _services(client).app_store
        if stopped is None:
            job = TunnelJob(tunnel_id="tunnel-1", action=TunnelAction.RESUME)
            asked = RunRequest.ask(RunKind.TUNNEL, RunTrigger.WEB, job, AccountId("account-a"), time.time())
            [journey] = store.tunnels.listed()
            journey.resume(1300)
            store.tunnels.save(journey)
            store.runs.insert(asked)
        stood = self._standing(client, test_config, wanted)

        filed = self._say(client, test_config, media_id)
        assert filed.status_code == 200, filed.text
        assert self._request(test_config, wanted)[:2] == ("pending", None)
        assert client.delete(f"/staging/media/{filed.json()['mediaId']}/reclassify").status_code == 200

        assert (folder / "video.mkv").is_file()
        assert self._standing(client, test_config, wanted) == stood
        assert self._say(client, test_config, media_id).status_code == 200, "said again, it is taken again"
        assert self._request(test_config, wanted)[:2] == ("pending", None)

    def _standing(self, client: TestClient, config: Config, wanted: int) -> tuple[Any, ...]:
        """What an undo puts back: the journey, its queued requests, its question, and the request it answers."""
        [journey] = _services(client).app_store.tunnels.listed()
        waiting = [(one.uid, one.state) for one in _services(client).app_store.runs.open_for_tunnel(journey.id)]
        questions = [(one["folder"], one["title"]) for one in client.get("/decisions").json()["pending"]]
        with closing(build_acquire_store(config.acquire)) as store:
            asked, follows = store.wanted.get(wanted), [one.replace_owned for one in store.follow.list_all()]
        return replace(journey, updated_at=0), waiting, questions, asked, follows

    def test_undone_a_request_that_took_another_release_keeps_it(
        self, client: TestClient, test_config: Config, wanted: int
    ) -> None:
        """Its new download runs: it is not taken from it."""
        _, media_id = self._waiting(client, test_config, wanted)
        filed = self._say(client, test_config, media_id)
        with closing(build_acquire_store(test_config.acquire)) as store:
            assert store.wanted.mark_grabbed(wanted, "d" * 40)

        assert client.delete(f"/staging/media/{filed.json()['mediaId']}/reclassify").status_code == 200

        assert self._request(test_config, wanted)[:2] == ("grabbed", "d" * 40)

    def test_undone_a_film_asked_anew_since_is_asked_once(
        self, client: TestClient, test_config: Config, wanted: int
    ) -> None:
        """Its former request closed for a new one, which goes on: both open, the film would be taken twice."""
        _, media_id = self._waiting(client, test_config, wanted)
        with closing(build_acquire_store(test_config.acquire)) as store:
            [follow] = store.follow.list_all()
            assert follow.id is not None
            store.follow.set_replace_owned(follow.id)
        filed = self._say(client, test_config, media_id)
        with closing(build_acquire_store(test_config.acquire)) as store:
            row = store.wanted.get(wanted)
            assert row is not None
            store.wanted.set_status(wanted, "abandoned")
            anew = store.wanted.add(
                WantedItem(
                    media_ref=row.media_ref, kind="movie", status="pending", enqueued_at=2, followed_id=row.followed_id
                )
            )

        assert client.delete(f"/staging/media/{filed.json()['mediaId']}/reclassify").status_code == 200

        assert self._request(test_config, wanted)[0] == "abandoned"
        assert self._request(test_config, anew)[:2] == ("pending", None)

    def test_undone_while_it_is_searched_the_search_takes_nothing(
        self, client: TestClient, test_config: Config, wanted: int
    ) -> None:
        """The search under way finds its claim gone before it adds anything."""
        _, media_id = self._waiting(client, test_config, wanted)
        filed = self._say(client, test_config, media_id)
        with closing(build_acquire_store(test_config.acquire)) as store:
            assert store.wanted.claim_for_search(wanted, 2000)

        assert client.delete(f"/staging/media/{filed.json()['mediaId']}/reclassify").status_code == 200

        with closing(build_acquire_store(test_config.acquire)) as store:
            assert not store.wanted.record_grab_intent(wanted, "d" * 40)
        assert self._request(test_config, wanted)[:2] == ("grabbed", _HASH)

    def test_said_of_a_folder_left_as_it_is_its_request_searches_on(
        self, client: TestClient, test_config: Config, wanted: int
    ) -> None:
        """Its journey ended with « Laisser tel quel », its request held that release still: it is let go too."""
        _, media_id = self._waiting(client, test_config, wanted)
        assert client.post(f"/staging/media/{media_id}/continue", json={"outcome": "left"}).status_code == 200
        stood = self._standing(client, test_config, wanted)
        assert self._request(test_config, wanted)[:2] == ("grabbed", _HASH)

        filed = self._say(client, test_config, media_id)

        assert filed.status_code == 200, filed.text
        assert self._request(test_config, wanted) == ("pending", None, (_HASH,), 1)
        assert client.delete(f"/staging/media/{filed.json()['mediaId']}/reclassify").status_code == 200
        assert self._standing(client, test_config, wanted) == stood, "left as it is, it asks nothing"

    def test_its_undo_is_refused_to_who_does_not_see_the_request(
        self, v1_client: Callable[..., TestClient], test_config: Config, wanted: int
    ) -> None:
        """It changes the request and the question of another account, as the act does."""
        owner = v1_client(role="admin")
        folder, media_id = self._waiting(owner, test_config, wanted)
        filed = self._say(owner, test_config, media_id).json()["mediaId"]
        other = v1_client(rights=frozenset({Right.PIPELINE_CONTROL}))

        answered = other.delete(f"/staging/media/{filed}/reclassify")

        assert _problem(answered) == (403, "right.missing")
        assert not folder.exists()
        assert self._request(test_config, wanted)[:2] == ("pending", None)

    def test_every_journey_of_a_show_s_folder_ends_with_it(
        self, client: TestClient, test_config: Config, wanted: int
    ) -> None:
        """One waiting, one queued, one left as it is before: none is left climbing over a folder that is gone."""
        folder, media_id = self._waiting(client, test_config, wanted)
        store = _services(client).app_store
        queued = Tunnel(id=TunnelId("tunnel-2"), created_at=1001, updated_at=1001, staging_path=str(folder))
        left = Tunnel(id=TunnelId("tunnel-0"), created_at=999, updated_at=999, staging_path=str(folder))
        left.advance(Rung.SCRAPE, 1100)
        left.block(BlockReason.IDENTITY_PENDING, {}, 1200)
        left.done(1300)
        store.tunnels.save(queued)
        store.tunnels.save(left)

        filed = self._say(client, test_config, media_id, "tunnel-0", "tunnel-1", "tunnel-2")

        assert filed.status_code == 200, filed.text
        assert {one.state for one in store.tunnels.listed()} == {TunnelState.DONE}
        taken = {one.id: one.folder_taken_by is not None for one in store.tunnels.listed()}
        assert taken == {"tunnel-0": True, "tunnel-1": True, "tunnel-2": False}
        client.delete(f"/staging/media/{filed.json()['mediaId']}/reclassify")
        assert [one.folder_taken_by for one in store.tunnels.listed()] == [None, None, None]
        assert {one.id: one.state.value for one in store.tunnels.listed()} == {
            "tunnel-0": "done",
            "tunnel-1": "blocked",
            "tunnel-2": "queued",
        }

    def test_a_folder_that_does_not_move_keeps_its_journey(
        self, client: TestClient, test_config: Config, wanted: int, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The disk refuses the move: the card still asks its question, and the request its release."""
        folder, media_id = self._waiting(client, test_config, wanted)

        def refused(*_paths: object) -> None:
            """Refuse the rename."""
            raise PermissionError(errno.EACCES, "denied")

        monkeypatch.setattr(staging_module.os, "rename", refused)
        assert self._say(client, test_config, media_id).status_code >= 500

        [kept] = _services(client).app_store.tunnels.listed()
        assert (kept.state, kept.block_reason) == (TunnelState.BLOCKED, BlockReason.IDENTITY_PENDING)
        assert len(client.get("/decisions").json()["pending"]) == 1
        assert self._request(test_config, wanted) == ("grabbed", _HASH, (), 1)
        assert folder.is_dir()
        assert _services(client).app_store.tunnels.reclassifications() == []

    def test_a_copy_that_fails_part_way_keeps_its_journey(
        self, client: TestClient, test_config: Config, wanted: int, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Another disk took a part of it: the folder is whole where it was, so nothing says it was filed."""
        folder, media_id = self._waiting(client, test_config, wanted)
        stood = self._standing(client, test_config, wanted)

        def elsewhere(*_paths: object) -> None:
            """Refuse the rename: the target is on another disk."""
            raise OSError(errno.EXDEV, "cross-device")

        def part(_source: Path, target: Path, **_options: object) -> bool:
            """Copy a part, then fail."""
            (target / "part.mkv").write_bytes(b"x")
            raise OSError(errno.ENOSPC, "full")

        monkeypatch.setattr(staging_module.os, "rename", elsewhere)
        monkeypatch.setattr(staging_module, "copy_verified", part)
        assert self._say(client, test_config, media_id).status_code >= 500

        assert (test_config.paths.staging_dir / _dir(test_config, "app") / self.FOLDER).is_dir()
        assert self._standing(client, test_config, wanted) == stood
        assert folder.is_dir()
        assert _services(client).app_store.tunnels.reclassifications() == []

    def test_a_replacement_ends_with_its_release(self, client: TestClient, test_config: Config, wanted: int) -> None:
        """The film the library holds stays: nothing else is searched to replace it."""
        folder, media_id = self._waiting(client, test_config, wanted)
        with closing(build_acquire_store(test_config.acquire)) as store:
            [follow] = store.follow.list_all()
            assert follow.id is not None
            store.follow.set_replace_owned(follow.id)
            store.provenance.upsert_grab(
                _HASH, followed_id=follow.id, media_ref=follow.media_ref, kind="movie", grabbed_at=1
            )
            store.provenance.set_ingest(_HASH, ingest_path=str(folder), ingested_at=2)
        stood = self._standing(client, test_config, wanted)

        filed = self._say(client, test_config, media_id)

        assert filed.status_code == 200, filed.text
        with closing(build_acquire_store(test_config.acquire)) as store:
            assert [one.replace_owned for one in store.follow.list_all()] == [False]
            # The film held already closes a request that replaces nothing any more.
            assert store.wanted.mark_done(wanted)
        assert client.delete(f"/staging/media/{filed.json()['mediaId']}/reclassify").status_code == 200
        assert self._standing(client, test_config, wanted) == stood, "undone, it replaces it again"

    def test_a_run_at_work_makes_it_wait_and_its_undo(
        self, client: TestClient, test_config: Config, wanted: int
    ) -> None:
        """A legitimate act is never « busy » (§ 6): 202 at the tap, done once the run is over."""
        folder, media_id = self._waiting(client, test_config, wanted)
        away = test_config.paths.staging_dir / _dir(test_config, "app") / self.FOLDER
        stood = self._standing(client, test_config, wanted)
        batch = self._run_at_work(client)

        said = self._say(client, test_config, media_id)

        assert said.status_code == 202, said.text
        assert folder.is_dir()
        [waiting] = client.get("/acts").json()["acts"]
        assert (waiting["uid"], waiting["verb"], waiting["state"]) == (
            said.json()["act"],
            "reclassify_staged",
            "queued",
        )
        self._run_over(client, batch)
        assert self._its_turn(client, said) == "done"
        assert (folder.exists(), away.is_dir()) == (False, True)
        assert self._request(test_config, wanted) == ("pending", None, (_HASH,), 1)
        assert client.get("/decisions").json()["pending"] == []

        batch = self._run_at_work(client)
        undone = client.delete(
            f"/staging/media/{media_id_for(away.relative_to(test_config.paths.staging_dir).as_posix())}/reclassify"
        )
        assert undone.status_code == 202, undone.text
        assert away.is_dir()
        self._run_over(client, batch)
        assert self._its_turn(client, undone) == "done"
        assert self._standing(client, test_config, wanted) == stood

    def test_taken_at_the_tap_it_waits_for_a_journey_that_set_out_meanwhile(
        self, client: TestClient, test_config: Config, wanted: int
    ) -> None:
        """Said to be in file, it is not refused at its turn for a work that will end."""
        folder, media_id = self._waiting(client, test_config, wanted)
        batch = self._run_at_work(client)
        said = self._say(client, test_config, media_id)
        self._run_over(client, batch)
        store = _services(client).app_store
        [journey] = store.tunnels.listed()
        journey.resume(1300)
        journey.advance(Rung.SCRAPE, 1400)
        store.tunnels.save(journey)

        with pytest.raises(ActHeld):
            self._its_turn(client, said)

        assert folder.is_dir()

    def _run_at_work(self, client: TestClient) -> RunRequest:
        """Admit a batch run, which may be moving any folder.

        Args:
            client: The client.

        Returns:
            Its request.
        """
        batch = RunRequest.ask(RunKind.PIPELINE, RunTrigger.WEB, RunOptions(), AccountId("account-a"), time.time())
        batch.admit(os.getpid(), time.time())
        _services(client).app_store.runs.insert(batch)
        return batch

    def _run_over(self, client: TestClient, batch: RunRequest) -> None:
        """End a batch run.

        Args:
            client: The client.
            batch: Its request.
        """
        batch.settle(Settlement.SUCCESS, time.time())
        _services(client).app_store.runs.save(batch)

    def _its_turn(self, client: TestClient, answered: Any) -> str:
        """Do an act whose turn has come.

        Args:
            client: The client.
            answered: The 202 that named it.

        Returns:
            What became of it.
        """
        store = _services(client).app_store
        request = store.runs.get(answered.json()["act"])
        assert request is not None
        end = _services(client).acts.perform(request, lambda: None)
        request.admit(os.getpid(), time.time())
        store.runs.save(request)
        store.runs.record_outcome(request.uid, end.to_json())
        request.settle(end.settlement, time.time())
        store.runs.save(request)
        return end.result.value

    @pytest.mark.parametrize(
        ("method", "act", "body"),
        [
            ("POST", "/enqueue", {}),
            ("POST", "/continue", {}),
            ("POST", "/continue", {"outcome": "left"}),
            ("POST", "/discard", _WHOLE),
            ("DELETE", "", _WHOLE),
        ],
        ids=["identify", "continue", "leave", "abandon", "delete"],
    )
    def test_no_other_act_of_its_card_is_refused_for_the_journey_that_waits_for_it(
        self,
        client: TestClient,
        test_config: Config,
        wanted: int,
        monkeypatch: pytest.MonkeyPatch,
        method: str,
        act: str,
        body: dict[str, Any],
    ) -> None:
        """Each act the card offers answers the journey: none waits for its end."""
        monkeypatch.setattr(LazyProviders, "get", lambda self, provider: _Down())
        _, media_id = self._waiting(client, test_config, wanted)

        answered = client.request(method, f"/staging/media/{media_id}{act}", json=body)

        assert answered.status_code == 200, answered.text
