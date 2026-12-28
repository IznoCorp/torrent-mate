"""The acts that wait their turn, end to end: asked over the wire while something holds them, then run by the worker.

The services are the process's own over the synthetic config, its fixture index and its staging tree on ``tmp_path``.
What an act does at its turn is what the worker's body does (``act_body``), handed the same services: no process is
started. What the lane admits is proved in ``tests/unit/app/supervisor/test_acts_lane.py``.
"""

from __future__ import annotations

import errno
import os
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path
from typing import Any, ClassVar, cast

import pytest
from fastapi.testclient import TestClient

from personalscraper.acquire.domain import SeedObligation
from personalscraper.acquire.store import build_acquire_store
from personalscraper.app.accounts.actor import RoleKind
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.accounts.model import Role
from personalscraper.app.accounts.rights import Right
from personalscraper.app.acts import service as acts_module
from personalscraper.app.acts.service import HandActs
from personalscraper.app.composition import LazyProviders
from personalscraper.app.services import AppServices
from personalscraper.app.supervisor.act_end import ActEnd, ActResult
from personalscraper.app.supervisor.ids import RunUid
from personalscraper.app.supervisor.launcher import HELD_EXIT, kill_mark, mark_killed
from personalscraper.app.supervisor.model import (
    RequestState,
    RunKind,
    RunOptions,
    RunRequest,
    RunTrigger,
    TunnelAction,
    TunnelJob,
    WaitReason,
)
from personalscraper.app.supervisor.worker import FAILED_EXIT, act_body
from personalscraper.app.tunnels import staging as staging_module
from personalscraper.app.tunnels.blocks import removal_unfinished
from personalscraper.app.tunnels.model import BlockReason, Rung, Tunnel, TunnelId, TunnelState
from personalscraper.app.tunnels.read_model import CardReads, media_id_for
from personalscraper.app.tunnels.steps import TunnelRunContext, _take_along
from personalscraper.conf.models.api_config import TrackerEconomyConfig, TrackerProviderConfig
from personalscraper.conf.models.config import Config
from personalscraper.conf.staging import folder_name
from personalscraper.core.app_store import ensure_app_schema
from personalscraper.indexer import deletion as primitive
from personalscraper.indexer.destructive_journal import list_recent
from personalscraper.lock import library_folder_lock
from personalscraper.scraper.decision_writer import DecisionWriter
from tests.unit.app.library.world import FixtureIndex

#: The role ``v1_client(rights=...)`` made: a second account signs in on it.
LISTED_ROLE_ID = "role-listed"
_CONTROL = frozenset({Right.PIPELINE_CONTROL, Right.ACQUISITION_SEE_OTHERS})
_DELETE = frozenset({Right.LIBRARY_DELETE})
_FILM = {"provider": "tmdb", "providerId": "949"}


@pytest.fixture(autouse=True)
def _now(monkeypatch: pytest.MonkeyPatch) -> None:
    """A production instance, and an act tried at once waits for no folder.

    Args:
        monkeypatch: Pytest's monkeypatch fixture.
    """
    monkeypatch.delenv("PERSONALSCRAPER_WEB_ROLE", raising=False)
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "prod")
    monkeypatch.setattr(acts_module, "DIRECT_WAIT_S", 0.0)


def _services(client: TestClient) -> AppServices:
    """The services behind a client.

    Args:
        client: The client.

    Returns:
        Its application's services.
    """
    return client.app.state.services  # type: ignore[attr-defined,no-any-return]


def _delete(client: TestClient, *media: dict[str, str]) -> Any:
    """Ask a deletion.

    Args:
        client: The client.
        media: The media.

    Returns:
        The answered ``media``.
    """
    response = client.request("DELETE", "/library/items", json={"media": list(media)})
    assert response.status_code == 200, response.text
    return response.json()["media"]


def _acts(client: TestClient) -> list[dict[str, Any]]:
    """The acts as the interface reads them.

    Args:
        client: The client.

    Returns:
        Them.
    """
    acts: list[dict[str, Any]] = client.get("/acts").json()["acts"]
    return acts


def _run(client: TestClient, config: Config, uid: str) -> int:
    """Admit an act and run it as its worker does.

    Args:
        client: The client whose services do it.
        config: The configuration.
        uid: The act.

    Returns:
        The worker's exit code; an act that exits held is back in the queue.
    """
    services = _services(client)
    runs = services.app_store.runs
    request = runs.get(RunUid(uid))
    assert request is not None
    request.admit(os.getpid(), time.time())
    runs.save(request)

    @contextmanager
    def opener(_config: Config, _settings: Any) -> Iterator[HandActs]:
        """The services the web runs them with."""
        yield services.acts

    code = act_body(opener)(config, None, request, services.app_store)  # type: ignore[arg-type]
    request = runs.get(RunUid(uid))
    assert request is not None
    if code == HELD_EXIT:
        request.back_to_queue(WaitReason.ITEMS_HELD)
    else:
        end = ActEnd.of(request)
        assert end is not None
        request.settle(end.settlement, time.time())
    runs.save(request)
    return code


class _Shelf:
    """One film held in the fixture index, its folder on a faked mounted disk.

    Attributes:
        config: The configuration.
        root: The disk's media root.
        index: The fixture index.
        item: The film's index entry.
        folder: The film's folder.
    """

    def __init__(self, config: Config, root: Path) -> None:
        """Lay it.

        Args:
            config: The configuration; its ``library.db`` becomes the fixture index.
            root: The disk's media root.
        """
        self.config = config
        self.root = root
        library_db = Path(config.indexer.db_path)
        library_db.parent.mkdir(parents=True, exist_ok=True)
        self.index = FixtureIndex(library_db)
        self.index.mount(1, root)
        self.item = self.index.item("Heat", tmdb="949")
        self.index.movie_file(self.item, "films/Heat (1995)")
        self.folder = root / "films" / "Heat (1995)"
        self.folder.mkdir(parents=True)
        (self.folder / "movie.mkv").write_bytes(b"x")

    def held(self) -> AbstractContextManager[None]:
        """Hold the film's folder, as a dispatch filing into it does.

        Returns:
            The hold.
        """
        return library_folder_lock(self.folder, self.config.paths.data_dir, timeout=0)


@pytest.fixture
def shelf(test_config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Shelf]:
    """The film, ``acquire.db`` holding no seed obligation.

    Args:
        test_config: The synthetic config.
        tmp_path: Pytest's temporary directory.
        monkeypatch: Pytest's patcher, faking the mount points.

    Yields:
        It.
    """
    root = tmp_path / "Disk1" / "medias"
    mounts = {root.parent.resolve(), Path("/")}
    monkeypatch.setattr(os.path, "ismount", lambda path: Path(path) in mounts)
    store = build_acquire_store(test_config.acquire)
    try:
        store.seed.list_open()
    finally:
        store.close()
    laid = _Shelf(test_config, root)
    yield laid
    laid.index.conn.close()


class TestAQueuedDeletion:
    """``deleteLibraryItems`` while something holds the medium."""

    def test_it_waits_then_deletes_what_was_confirmed(
        self, v1_client: Callable[..., TestClient], test_config: Config, shelf: _Shelf
    ) -> None:
        """Never « busy »: queued, shown with why, then the folder goes at its turn and the end is said."""
        client = v1_client(rights=_DELETE)
        with shelf.held():
            [answer] = _delete(client, _FILM)

        assert (answer["outcome"], answer["reason"], answer["foldersDeleted"]) == ("queued", None, 0)
        assert shelf.folder.is_dir()
        [act] = _acts(client)
        assert (act["uid"], act["verb"], act["title"], act["ref"]) == (answer["act"], "delete_library", "Heat", _FILM)
        assert (act["state"], act["outcome"], act["cancellable"], act["mine"]) == ("queued", None, True, True)

        assert _run(client, test_config, act["uid"]) == 0

        assert not shelf.folder.exists()
        [ended] = _acts(client)
        assert (ended["state"], ended["outcome"], ended["reason"], ended["cancellable"]) == (
            "settled",
            "done",
            None,
            False,
        )

    def test_several_asks_are_one_act(self, v1_client: Callable[..., TestClient], shelf: _Shelf) -> None:
        """A second ask of the same deletion joins the first."""
        client = v1_client(rights=_DELETE)
        with shelf.held():
            [first] = _delete(client, _FILM)
            [second] = _delete(client, _FILM)

        assert first["act"] == second["act"]
        assert len(_acts(client)) == 1

    @pytest.mark.parametrize(
        "change",
        [
            "another_file",
            "a_subtitle",
            "another_video",
            "another_folder",
            "a_note",
            "a_picture",
            "an_edited_nfo",
            "same_name_and_size",
        ],
    )
    def test_what_changed_since_is_refused_and_nothing_goes(
        self, v1_client: Callable[..., TestClient], test_config: Config, shelf: _Shelf, change: str
    ) -> None:
        """A file, a video or a folder filed while it waited: refused at its turn, nothing deleted, and it is said."""
        (shelf.folder / "movie.nfo").write_text("<movie><plot>one</plot></movie>")
        for name in ("movie.nfo", "movie.mkv"):
            os.utime(shelf.folder / name, (1_000, 1_000))
        client = v1_client(rights=_DELETE)
        with shelf.held():
            [answer] = _delete(client, _FILM)
        if change == "a_note":
            (shelf.folder / "my notes.txt").write_text("written by hand")
        elif change == "a_picture":
            (shelf.folder / "photo of the premiere.jpg").write_bytes(b"1")
        elif change == "an_edited_nfo":
            (shelf.folder / "movie.nfo").write_text("<movie><plot>two</plot></movie>")
        elif change == "same_name_and_size":
            (shelf.folder / "movie.mkv").write_bytes(b"z")
        elif change == "another_file":
            (shelf.folder / "director notes.pdf").write_bytes(b"kept by hand")
        elif change == "a_subtitle":
            (shelf.folder / "movie.fr.srt").write_bytes(b"1")
        elif change == "another_video":
            (shelf.folder / "other cut.mkv").write_bytes(b"yy")
        else:
            other = shelf.root / "films" / "Heat (1995) 4K"
            other.mkdir()
            (other / "movie.mkv").write_bytes(b"zz")
            shelf.index.movie_file(shelf.item, "films/Heat (1995) 4K")

        assert _run(client, test_config, answer["act"]) == FAILED_EXIT

        assert (shelf.folder / "movie.mkv").is_file()
        [act] = _acts(client)
        assert (act["outcome"], act["reason"]) == ("refused", "library.folders_changed")

    @pytest.mark.parametrize("when", ["before it queues", "while it waits", "unreadable"])
    def test_what_the_preview_showed_is_what_a_queued_deletion_takes(
        self, v1_client: Callable[..., TestClient], test_config: Config, shelf: _Shelf, when: str
    ) -> None:
        """``state`` in the request: compared before the act is queued, and what is confirmed again at its turn."""
        client = v1_client(rights=_DELETE)
        if when == "unreadable":
            (shelf.folder / "extras").symlink_to(shelf.root, target_is_directory=True)
        shown = client.get("/library/deletion-preview", params={"media": ["tmdb:949"]})
        assert shown.status_code == 200, shown.text
        body = {"media": [{**_FILM, "state": shown.json()["media"][0]["state"]}]}
        if when == "before it queues":
            (shelf.folder / "late.mkv").write_bytes(b"yy")
        with shelf.held():
            answer = client.request("DELETE", "/library/items", json=body)

        if when != "while it waits":
            code = "library.folder_unreadable" if when == "unreadable" else "library.folders_changed"
            assert (answer.status_code, answer.json()["code"]) == (409, code)
            assert _acts(client) == []
            answer = client.request("DELETE", "/library/items", json=body)
            assert (answer.status_code, answer.json()["code"]) == (409, code)
        else:
            assert answer.status_code == 200, answer.text
            (shelf.folder / "late.mkv").write_bytes(b"yy")
            assert _run(client, test_config, answer.json()["media"][0]["act"]) == FAILED_EXIT
            assert _acts(client)[0]["reason"] == "library.folders_changed"

        assert (shelf.folder / "movie.mkv").is_file()

    def test_a_folder_that_cannot_be_compared_is_refused(
        self, v1_client: Callable[..., TestClient], test_config: Config, shelf: _Shelf, tmp_path: Path
    ) -> None:
        """A symlinked folder hides what is there, now as when it was asked: nothing goes."""
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        (shelf.folder / "extras").symlink_to(elsewhere, target_is_directory=True)
        client = v1_client(rights=_DELETE)
        with shelf.held():
            [answer] = _delete(client, _FILM)

        assert _run(client, test_config, answer["act"]) == FAILED_EXIT

        assert (shelf.folder / "movie.mkv").is_file()
        [act] = _acts(client)
        assert (act["outcome"], act["reason"]) == ("refused", "library.folder_unreadable")

    def test_a_seeding_owed_since_keeps_it(
        self,
        v1_client: Callable[..., TestClient],
        test_config: Config,
        shelf: _Shelf,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The seeding verdict is read again at its turn: owed by then, the medium is kept with its date."""
        economy = TrackerEconomyConfig(target_ratio=2.0, min_seed_time=86_400)
        monkeypatch.setitem(
            test_config.tracker.providers, "tracker-one", TrackerProviderConfig(enabled=True, economy=economy)
        )
        client = v1_client(rights=_DELETE)
        with shelf.held():
            [answer] = _delete(client, _FILM)
        added_at = int(time.time())
        store = build_acquire_store(test_config.acquire)
        try:
            store.seed.add(
                SeedObligation(
                    info_hash="obligation-one",
                    source_tracker="tracker-one",
                    min_seed_time_s=86_400,
                    min_ratio=1.0,
                    added_at=added_at,
                    dispatched_path=str(shelf.folder / "movie.mkv"),
                )
            )
        finally:
            store.close()

        assert _run(client, test_config, answer["act"]) == FAILED_EXIT

        assert (shelf.folder / "movie.mkv").is_file()
        [act] = _acts(client)
        assert (act["outcome"], act["reason"], act["owedUntil"]) == ("kept", "seed_owed", added_at + 86_400)

    def test_a_folder_half_gone_is_said(
        self,
        v1_client: Callable[..., TestClient],
        test_config: Config,
        shelf: _Shelf,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A removal that fails on the way keeps the medium, and says that part of its files went."""
        client = v1_client(rights=_DELETE)
        (shelf.folder / "movie.nfo").write_bytes(b"")
        with shelf.held():
            [answer] = _delete(client, _FILM)
        real_unlink = os.unlink

        gone: list[str] = []

        def first_unlink_alone(path: str | Path) -> None:
            """The first file goes, whichever the disk lists first; the next does not."""
            if gone:
                raise PermissionError(errno.EACCES, "Permission denied", str(path))
            gone.append(Path(path).name)
            real_unlink(path)

        monkeypatch.setattr(primitive.os, "unlink", first_unlink_alone)

        assert _run(client, test_config, answer["act"]) == FAILED_EXIT

        assert len(gone) == 1
        assert {one.name for one in shelf.folder.iterdir()} == {"movie.mkv", "movie.nfo"} - set(gone)
        [act] = _acts(client)
        assert (act["outcome"], act["reason"]) == ("kept", "failed")
        assert (act["foldersDeleted"], act["foldersPartlyDeleted"]) == (0, 1)

    def test_two_accounts_each_have_their_own_act(
        self, v1_client: Callable[..., TestClient], test_config: Config, shelf: _Shelf
    ) -> None:
        """The second account sees its request, learns its end, and keeps it when the first takes its own back."""
        first = v1_client(rights=_DELETE)
        second = v1_client(role=LISTED_ROLE_ID)
        with shelf.held():
            [asked_first] = _delete(first, _FILM)
            [asked_second] = _delete(second, _FILM)

        assert [(act["uid"], act["mine"], act["cancellable"]) for act in _acts(second)] == [
            (asked_second["act"], True, True)
        ]
        assert [act["uid"] for act in _acts(first)] == [asked_first["act"]] != [asked_second["act"]]
        assert first.delete(f"/acts/{asked_first['act']}").status_code == 200
        assert _run(second, test_config, asked_second["act"]) == 0

        assert not shelf.folder.exists()
        assert [act["outcome"] for act in _acts(second)] == ["done"]

    def test_the_second_of_two_accounts_finds_nothing_left_to_do(
        self, v1_client: Callable[..., TestClient], test_config: Config, shelf: _Shelf
    ) -> None:
        """Both turns come: the first deletes, the second ends done, saying so."""
        first = v1_client(rights=_DELETE)
        second = v1_client(role=LISTED_ROLE_ID)
        with shelf.held():
            [asked_first] = _delete(first, _FILM)
            [asked_second] = _delete(second, _FILM)

        assert _run(first, test_config, asked_first["act"]) == 0
        assert _run(second, test_config, asked_second["act"]) == 0

        assert [(act["outcome"], act["reason"]) for act in _acts(second)] == [("done", "media.not_found")]

    def test_held_again_at_its_turn_it_goes_back_to_the_queue(
        self, v1_client: Callable[..., TestClient], test_config: Config, shelf: _Shelf
    ) -> None:
        """A dispatch took the folder first: nothing is deleted, nothing says it began, and it waits again."""
        client = v1_client(rights=_DELETE)
        with shelf.held():
            [answer] = _delete(client, _FILM)
            assert _run(client, test_config, answer["act"]) == HELD_EXIT

        request = _services(client).app_store.runs.get(RunUid(answer["act"]))
        assert request is not None
        assert (request.state, request.outcome_json) == (RequestState.QUEUED, None)
        assert shelf.folder.is_dir()

    def test_gone_already_there_is_nothing_left_to_do(
        self, v1_client: Callable[..., TestClient], test_config: Config, shelf: _Shelf
    ) -> None:
        """Deleted meanwhile by another hand: the act ends done, saying so."""
        client = v1_client(rights=_DELETE)
        with shelf.held():
            [answer] = _delete(client, _FILM)
        _delete(client, _FILM)

        assert _run(client, test_config, answer["act"]) == 0
        [act] = _acts(client)
        assert (act["outcome"], act["reason"]) == ("done", "media.not_found")

    def test_an_account_that_lost_the_right_deletes_nothing(
        self, v1_client: Callable[..., TestClient], test_config: Config, shelf: _Shelf
    ) -> None:
        """The asker is judged as the account stands at its turn: its right taken, refused, nothing deleted."""
        client = v1_client(rights=_DELETE)
        with shelf.held():
            [answer] = _delete(client, _FILM)
        services = _services(client)
        request = services.app_store.runs.get(RunUid(answer["act"]))
        assert request is not None
        services.app_store.accounts.set_role(request.asked_by, "plex-guest", now=2.0)

        assert _run(client, test_config, answer["act"]) == FAILED_EXIT
        assert shelf.folder.is_dir()
        [act] = _acts(client)
        assert (act["outcome"], act["reason"]) == ("refused", "right.missing")


class TestTakingAnActBack:
    """``cancelQueuedAct``."""

    def test_an_act_that_waits_never_runs(self, v1_client: Callable[..., TestClient], shelf: _Shelf) -> None:
        """Taken back: listed no more, the folder stays, and a second cancel is told it no longer waits."""
        client = v1_client(rights=_DELETE)
        with shelf.held():
            [answer] = _delete(client, _FILM)

        assert client.delete(f"/acts/{answer['act']}").json() == {"ok": True}

        assert _acts(client) == []
        request = _services(client).app_store.runs.get(RunUid(answer["act"]))
        assert request is not None and request.state is RequestState.SETTLED
        again = client.delete(f"/acts/{answer['act']}")
        assert (again.status_code, again.json()["code"]) == (409, "act.started")
        assert shelf.folder.is_dir()

    def test_an_act_that_started_is_not_taken_back(self, v1_client: Callable[..., TestClient], shelf: _Shelf) -> None:
        """409 ``act.started``."""
        client = v1_client(rights=_DELETE)
        with shelf.held():
            [answer] = _delete(client, _FILM)
        runs = _services(client).app_store.runs
        request = runs.get(RunUid(answer["act"]))
        assert request is not None
        request.admit(os.getpid(), time.time())
        runs.save(request)

        refused = client.delete(f"/acts/{answer['act']}")
        assert (refused.status_code, refused.json()["code"]) == (409, "act.started")

    def test_another_accounts_act_is_unknown_to_it(self, v1_client: Callable[..., TestClient], shelf: _Shelf) -> None:
        """An account without ``system.view`` nor ``pipeline.control`` neither reads nor cancels another's."""
        client = v1_client(rights=_DELETE)
        with shelf.held():
            [answer] = _delete(client, _FILM)
        other = v1_client(role="requester")

        assert _acts(other) == []
        refused = other.delete(f"/acts/{answer['act']}")
        assert (refused.status_code, refused.json()["code"]) == (404, "act.unknown")
        assert len(_acts(client)) == 1

    def test_a_read_only_instance_cancels_nothing(self, v1_client: Callable[..., TestClient]) -> None:
        """Its server refuses the write."""
        client = v1_client(role="admin", ceiling=InstanceCeiling(forbidden=frozenset(), read_only=True))
        refused = client.delete("/acts/anything")
        assert (refused.status_code, refused.json()["code"]) == (403, "instance.read_only")


class _Carried:
    """A staged medium a running tunnel carries.

    Attributes:
        folder: The medium's folder.
        media_id: Its id.
        uid: The tunnel's admitted request.
        WHOLE: The ask that takes the whole folder, as its confirmation showed it.
    """

    WHOLE: ClassVar[dict[str, Any]] = {"videos": [{"name": "video.mkv", "sizeBytes": 1}], "journeyId": None}

    def __init__(self, client: TestClient, config: Config) -> None:
        """Lay it.

        Args:
            client: The client whose ``app.db`` holds the tunnel.
            config: The configuration.
        """
        entry = next(one for one in config.staging_dirs if one.file_type == "movie" and one.role is None)
        self.folder = config.paths.staging_dir / folder_name(entry) / "Dune (2021)"
        self.folder.mkdir(parents=True)
        (self.folder / "video.mkv").write_bytes(b"x")
        self.media_id = media_id_for(f"{folder_name(entry)}/Dune (2021)")
        tunnel = Tunnel(
            id=TunnelId("tunnel-1"), created_at=1000, updated_at=1000, info_hash="c" * 40, staging_path=str(self.folder)
        )
        tunnel.advance(Rung.SCRAPE, 1100)
        store = _services(client).app_store
        store.tunnels.save(tunnel)
        request = RunRequest.ask(
            RunKind.TUNNEL, RunTrigger.SYSTEM, TunnelJob(TunnelAction.START, "tunnel-1"), AccountId("account-1"), 1000.0
        )
        request.admit(os.getpid(), time.time())
        store.runs.insert(request)
        self.uid = request.uid

    def stops(self, client: TestClient, config: Config) -> None:
        """What the tunnel's worker does of its mark at its next step.

        Args:
            client: The client.
            config: The configuration.
        """
        store = _services(client).app_store
        assert kill_mark(config.paths.data_dir, self.uid).exists()
        tunnel = store.tunnels.get(TunnelId("tunnel-1"))
        request = store.runs.get(self.uid)
        assert tunnel is not None and request is not None
        tunnel.block(BlockReason.STEP_ERROR, {"error": "killed"}, 1200)
        store.tunnels.save(tunnel)
        request.settle(acts_module.Settlement.KILLED, time.time())
        store.runs.save(request)


@pytest.fixture
def staging(test_config: Config) -> Config:
    """The staging tree and ``app.db``, laid.

    Args:
        test_config: The synthetic config.

    Returns:
        It.
    """
    for entry in test_config.staging_dirs:
        (test_config.paths.staging_dir / folder_name(entry)).mkdir(parents=True, exist_ok=True)
    test_config.app_db_path.parent.mkdir(parents=True, exist_ok=True)
    ensure_app_schema(test_config.app_db_path)
    return test_config


class TestAStagedMediumItsTunnelCarries:
    """« Abandonner » and « Supprimer » while the medium's tunnel runs."""

    @pytest.mark.parametrize(("method", "suffix"), [("POST", "/discard"), ("DELETE", "")])
    def test_the_tunnel_stops_then_the_act_runs(
        self, v1_client: Callable[..., TestClient], staging: Config, method: str, suffix: str
    ) -> None:
        """202; the tunnel is asked to stop at its next step, and the act takes the medium then."""
        client = v1_client(rights=_CONTROL)
        carried = _Carried(client, staging)

        response = client.request(method, f"/staging/media/{carried.media_id}{suffix}", json=carried.WHOLE)

        assert response.status_code == 202
        assert carried.folder.is_dir()
        carried.stops(client, staging)
        assert _run(client, staging, response.json()["act"]) == 0
        assert not carried.folder.exists()

    @pytest.mark.parametrize(("method", "suffix"), [("POST", "/discard"), ("DELETE", "")])
    def test_behind_a_batch_run_it_waits(
        self, v1_client: Callable[..., TestClient], staging: Config, method: str, suffix: str
    ) -> None:
        """No tunnel carries it, the run may be copying it: 202, nothing moves; once the run ended the act runs."""
        client = v1_client(rights=_CONTROL)
        entry = next(one for one in staging.staging_dirs if one.file_type == "movie" and one.role is None)
        folder = staging.paths.staging_dir / folder_name(entry) / "Heat (1995)"
        folder.mkdir(parents=True)
        (folder / "video.mkv").write_bytes(b"x")
        store = _services(client).app_store
        batch = RunRequest.ask(RunKind.PIPELINE, RunTrigger.WEB, RunOptions(), AccountId("account-1"), 1000.0)
        batch.admit(os.getpid(), time.time())
        store.runs.insert(batch)
        media_id = media_id_for(f"{folder_name(entry)}/Heat (1995)")

        response = client.request(method, f"/staging/media/{media_id}{suffix}", json=_Carried.WHOLE)

        assert response.status_code == 202, response.text
        assert (folder / "video.mkv").is_file()
        batch.settle(acts_module.Settlement.SUCCESS, time.time())
        store.runs.save(batch)
        assert _run(client, staging, response.json()["act"]) == 0
        assert not folder.exists()

    def test_taken_back_before_the_stop_was_read_the_tunnel_never_knows(
        self, v1_client: Callable[..., TestClient], staging: Config
    ) -> None:
        """The mark is withdrawn: the tunnel goes on as it was."""
        client = v1_client(rights=_CONTROL)
        carried = _Carried(client, staging)
        act = client.post(f"/staging/media/{carried.media_id}/discard", json=carried.WHOLE).json()["act"]

        assert client.delete(f"/acts/{act}").status_code == 200

        assert not kill_mark(staging.paths.data_dir, carried.uid).exists()

    def test_taken_back_after_the_stop_the_tunnel_is_set_going(
        self, v1_client: Callable[..., TestClient], staging: Config
    ) -> None:
        """The act had stopped it: cancelling resumes it."""
        client = v1_client(rights=_CONTROL)
        carried = _Carried(client, staging)
        act = client.post(f"/staging/media/{carried.media_id}/discard", json=carried.WHOLE).json()["act"]
        carried.stops(client, staging)

        assert client.delete(f"/acts/{act}").status_code == 200

        tunnel = _services(client).app_store.tunnels.get(TunnelId("tunnel-1"))
        assert tunnel is not None and tunnel.state is not TunnelState.BLOCKED

    def test_a_stop_asked_by_hand_before_is_not_undone(
        self, v1_client: Callable[..., TestClient], staging: Config
    ) -> None:
        """The operator had stopped the tunnel himself: taking the act back leaves his stop in place."""
        client = v1_client(rights=_CONTROL)
        carried = _Carried(client, staging)
        mark_killed(staging.paths.data_dir, carried.uid)
        act = client.post(f"/staging/media/{carried.media_id}/discard", json=carried.WHOLE).json()["act"]

        assert client.delete(f"/acts/{act}").status_code == 200

        assert kill_mark(staging.paths.data_dir, carried.uid).exists()

    def test_a_video_arrived_since_refuses_the_deletion_and_resumes_the_tunnel(
        self, v1_client: Callable[..., TestClient], staging: Config
    ) -> None:
        """What destroys is compared with what was shown: nothing is deleted, and the tunnel goes on."""
        client = v1_client(rights=_CONTROL)
        carried = _Carried(client, staging)
        act = client.request("DELETE", f"/staging/media/{carried.media_id}", json=carried.WHOLE).json()["act"]
        carried.stops(client, staging)
        (carried.folder / "second.mkv").write_bytes(b"yy")

        assert _run(client, staging, act) == FAILED_EXIT

        assert (carried.folder / "video.mkv").is_file()
        [ended] = _acts(client)
        assert (ended["outcome"], ended["reason"]) == ("refused", "library.folders_changed")
        tunnel = _services(client).app_store.tunnels.get(TunnelId("tunnel-1"))
        assert tunnel is not None and tunnel.state is not TunnelState.BLOCKED

    def test_a_removal_that_failed_part_way_is_never_said_refused(
        self, v1_client: Callable[..., TestClient], staging: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Its video went before the disk refused the rest: « refused » would say that nothing was touched."""
        client = v1_client(rights=_CONTROL)
        carried = _Carried(client, staging)
        (carried.folder / "locked.txt").write_bytes(b"x")
        act = client.request("DELETE", f"/staging/media/{carried.media_id}", json=carried.WHOLE).json()["act"]
        carried.stops(client, staging)

        def fails_part_way(folder: Path) -> None:
            """The video goes, then the disk refuses the rest."""
            (folder / "video.mkv").unlink()
            raise PermissionError(errno.EACCES, "Permission denied", str(folder / "locked.txt"))

        monkeypatch.setattr(staging_module.shutil, "rmtree", fails_part_way)

        assert _run(client, staging, act) == FAILED_EXIT

        assert [one.name for one in carried.folder.iterdir()] == ["locked.txt"]
        [ended] = _acts(client)
        assert (ended["state"], ended["outcome"], ended["reason"]) == ("settled", "interrupted", "internal")

    @pytest.mark.parametrize("stop_read", [False, True])
    def test_one_of_two_acts_taken_back_leaves_the_stop_the_other_needs(
        self, v1_client: Callable[..., TestClient], staging: Config, stop_read: bool
    ) -> None:
        """The tunnel goes on once the last act that waits on it is taken back, never before."""
        client = v1_client(rights=_CONTROL)
        carried = _Carried(client, staging)
        discard = client.post(f"/staging/media/{carried.media_id}/discard", json=carried.WHOLE).json()["act"]
        delete = client.request("DELETE", f"/staging/media/{carried.media_id}", json=carried.WHOLE).json()["act"]
        mark = kill_mark(staging.paths.data_dir, carried.uid)
        tunnels = _services(client).app_store.tunnels
        if stop_read:
            carried.stops(client, staging)

        assert client.delete(f"/acts/{discard}").status_code == 200

        tunnel = tunnels.get(TunnelId("tunnel-1"))
        assert tunnel is not None
        assert (mark.exists(), tunnel.state is TunnelState.BLOCKED) == (True, stop_read)

        assert client.delete(f"/acts/{delete}").status_code == 200

        tunnel = tunnels.get(TunnelId("tunnel-1"))
        assert tunnel is not None and tunnel.state is not TunnelState.BLOCKED
        assert stop_read or not mark.exists()

    def test_an_act_queued_while_the_last_other_is_taken_back_keeps_its_stop(
        self, v1_client: Callable[..., TestClient], staging: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A deletion asked while « Abandonner » lets the tunnel go: the tunnel stops for it, and goes on after it."""
        client = v1_client(rights=_CONTROL)
        carried = _Carried(client, staging)
        discard = client.post(f"/staging/media/{carried.media_id}/discard", json=carried.WHOLE).json()["act"]
        mark = kill_mark(staging.paths.data_dir, carried.uid)
        acts = _services(client).acts
        waiting_on = acts._waiting_on
        answers: list[Any] = []
        asking = threading.Thread(
            target=lambda: answers.append(
                client.request("DELETE", f"/staging/media/{carried.media_id}", json=carried.WHOLE)
            ),
            daemon=True,
        )

        def asked_meanwhile(tunnel_id: str | None, *, but: RunUid | None = None) -> tuple[RunRequest, ...]:
            """The letting go found no other act: the deletion is asked before it withdraws the stop."""
            found = waiting_on(tunnel_id, but=but)
            if but is not None and asking.ident is None:
                asking.start()
                asking.join(1.0)
            return found

        monkeypatch.setattr(acts, "_waiting_on", asked_meanwhile)

        assert client.delete(f"/acts/{discard}").status_code == 200
        asking.join(30.0)

        [answer] = answers
        assert answer.status_code == 202
        assert mark.exists()
        assert client.delete(f"/acts/{answer.json()['act']}").status_code == 200
        assert not mark.exists()

    def test_an_act_refused_at_its_turn_no_longer_keeps_the_tunnel_stopped(
        self, v1_client: Callable[..., TestClient], staging: Config
    ) -> None:
        """The deletion is refused, its request not settled yet: the « Abandonner » taken back lets the tunnel go."""
        client = v1_client(rights=_CONTROL)
        carried = _Carried(client, staging)
        delete = client.request("DELETE", f"/staging/media/{carried.media_id}", json=carried.WHOLE).json()["act"]
        discard = client.post(f"/staging/media/{carried.media_id}/discard", json=carried.WHOLE).json()["act"]
        carried.stops(client, staging)
        (carried.folder / "second.mkv").write_bytes(b"yy")
        services = _services(client)
        request = services.app_store.runs.get(RunUid(delete))
        assert request is not None
        request.admit(os.getpid(), time.time())
        services.app_store.runs.save(request)
        assert services.acts.perform(request, lambda: None).result is ActResult.REFUSED

        assert client.delete(f"/acts/{discard}").status_code == 200

        tunnel = services.app_store.tunnels.get(TunnelId("tunnel-1"))
        assert tunnel is not None and tunnel.state is not TunnelState.BLOCKED


class _LeftFolder:
    """A show's folder two journeys were left on (« Laisser tel quel »).

    Attributes:
        folder: The folder.
        media_id: Its id.
        decision_id: Its dismissed decision.
        WHOLE: The ask that takes the whole folder, as its confirmation showed it.
    """

    JOURNEYS = ("episode-1", "episode-2")
    WHOLE: ClassVar[dict[str, Any]] = {
        "videos": [{"name": f"Silo.S01E0{episode}.mkv", "sizeBytes": episode} for episode in (1, 2)],
        "journeyId": None,
    }

    def __init__(self, client: TestClient, config: Config) -> None:
        """Lay it, each episode waiting on the show's identity, then leave it as it is.

        Args:
            client: The client whose services hold it.
            config: The configuration.
        """
        entry = next(one for one in config.staging_dirs if one.file_type == "tvshow" and one.role is None)
        self.folder = config.paths.staging_dir / folder_name(entry) / "Silo (2023)"
        self.media_id = media_id_for(f"{folder_name(entry)}/Silo (2023)")
        self.store = _services(client).app_store
        self.lay()
        for at, tunnel_id in enumerate(self.JOURNEYS):
            tunnel = Tunnel(
                id=TunnelId(tunnel_id), created_at=1000 + at, updated_at=1000, staging_path=str(self.folder)
            )
            tunnel.advance(Rung.SCRAPE, 1100)
            tunnel.block(BlockReason.IDENTITY_PENDING, {"trigger": "ambiguous"}, 1200)
            self.store.tunnels.save(tunnel)
        self.decision_id = DecisionWriter(config.app_db_path).upsert(
            self.folder, "tvshow", "Silo", 2023, "ambiguous", "[]", None
        )
        left = client.post(f"/staging/media/{self.media_id}/continue", json={"outcome": "left"})
        assert left.status_code == 200, left.text

    def lay(self) -> None:
        """Put the folder and its two episodes in the staging."""
        self.folder.mkdir(parents=True)
        for episode in (1, 2):
            (self.folder / f"Silo.S01E0{episode}.mkv").write_bytes(b"x" * episode)

    def states(self) -> list[TunnelState]:
        """Where the two journeys stand."""
        found = [self.store.tunnels.get(TunnelId(one)) for one in self.JOURNEYS]
        return [one.state for one in found if one is not None]

    def runs(self, tunnel_id: str) -> RunUid:
        """Admit a journey's request, as the supervisor does, its scrape begun."""
        [request] = self.store.runs.open_for_tunnel(tunnel_id)
        request.admit(os.getpid(), time.time())
        self.store.runs.save(request)
        tunnel = self.store.tunnels.get(TunnelId(tunnel_id))
        assert tunnel is not None
        tunnel.advance(Rung.SCRAPE, 1300)
        self.store.tunnels.save(tunnel)
        return request.uid


class TestAFolderLeftAsItIsUnderAnAct:
    """Two journeys of one folder are taken up while an act on it waits, or before it: one act, no journey lost."""

    def _batch(self, client: TestClient) -> RunRequest:
        """A batch run at work, which every act on the staging waits for."""
        batch = RunRequest.ask(RunKind.PIPELINE, RunTrigger.WEB, RunOptions(), AccountId("account-1"), 1000.0)
        batch.admit(os.getpid(), time.time())
        _services(client).app_store.runs.insert(batch)
        return batch

    @pytest.mark.parametrize(("method", "suffix"), [("POST", "/discard"), ("DELETE", "")])
    def test_taken_up_while_it_waits_the_act_runs_once_and_ends_both(
        self, v1_client: Callable[..., TestClient], staging: Config, method: str, suffix: str
    ) -> None:
        """The act asked again after the folder was taken up is the same one, and takes both journeys with it."""
        client = v1_client(rights=_CONTROL)
        left = _LeftFolder(client, staging)
        batch = self._batch(client)
        address = f"/staging/media/{left.media_id}{suffix}"
        act = client.request(method, address, json=left.WHOLE).json()["act"]

        assert client.post(f"/staging/media/{left.media_id}/continue").status_code == 200
        assert left.states() == [TunnelState.QUEUED, TunnelState.QUEUED]
        assert client.request(method, address, json=left.WHOLE).json()["act"] == act
        batch.settle(acts_module.Settlement.SUCCESS, time.time())
        left.store.runs.save(batch)

        assert _run(client, staging, act) == 0
        assert not left.folder.exists()
        assert left.states() == [TunnelState.DONE, TunnelState.DONE]
        assert [left.store.runs.open_for_tunnel(one) for one in left.JOURNEYS] == [(), ()]
        assert len(_acts(client)) == 1

    def test_taken_back_both_journeys_go_on(self, v1_client: Callable[..., TestClient], staging: Config) -> None:
        """The act never runs: each journey taken up meanwhile still has its request."""
        client = v1_client(rights=_CONTROL)
        left = _LeftFolder(client, staging)
        self._batch(client)
        act = client.post(f"/staging/media/{left.media_id}/discard", json=left.WHOLE).json()["act"]
        client.post(f"/staging/media/{left.media_id}/continue")

        assert client.delete(f"/acts/{act}").status_code == 200

        assert left.states() == [TunnelState.QUEUED, TunnelState.QUEUED]
        assert [len(left.store.runs.open_for_tunnel(one)) for one in left.JOURNEYS] == [1, 1]

    @pytest.mark.parametrize("ends", ["runs", "taken back"])
    def test_an_act_stops_whichever_journey_of_the_folder_runs(
        self, v1_client: Callable[..., TestClient], staging: Config, ends: str
    ) -> None:
        """The older runs, and would file the folder whole: it is stopped, then ended with the act or set going."""
        client = v1_client(rights=_CONTROL)
        left = _LeftFolder(client, staging)
        client.post(f"/staging/media/{left.media_id}/continue")
        uid = left.runs("episode-1")

        response = client.post(f"/staging/media/{left.media_id}/discard", json=left.WHOLE)

        assert response.status_code == 202, response.text
        assert left.folder.is_dir()
        assert left.states()[1] is TunnelState.QUEUED  # refused whole: the other was not ended before it
        assert kill_mark(staging.paths.data_dir, uid).exists()
        # What the worker does of its mark at its next step.
        tunnel, request = left.store.tunnels.get(TunnelId("episode-1")), left.store.runs.get(uid)
        assert tunnel is not None and request is not None
        tunnel.block(BlockReason.STEP_ERROR, {"error": "killed"}, 1400)
        left.store.tunnels.save(tunnel)
        request.settle(acts_module.Settlement.KILLED, time.time())
        left.store.runs.save(request)
        act = response.json()["act"]
        if ends == "runs":
            assert _run(client, staging, act) == 0
            assert left.states() == [TunnelState.DONE, TunnelState.DONE]
        else:
            assert client.delete(f"/acts/{act}").status_code == 200
            assert left.states() == [TunnelState.QUEUED, TunnelState.QUEUED]

    def test_discarded_then_staged_again_under_that_name_neither_journey_is_taken_up(
        self, v1_client: Callable[..., TestClient], staging: Config
    ) -> None:
        """The folder they were left on is gone: a later one of that name is another medium."""
        client = v1_client(rights=_CONTROL)
        left = _LeftFolder(client, staging)
        assert client.post(f"/staging/media/{left.media_id}/discard", json=left.WHOLE).status_code == 200
        left.lay()

        assert client.post(f"/staging/media/{left.media_id}/continue").status_code == 409

        found = [left.store.tunnels.get(TunnelId(one)) for one in left.JOURNEYS]
        assert [one is not None and one.folder_left_at is not None for one in found] == [True, True]

    @pytest.mark.parametrize(("method", "suffix"), [("POST", "/discard"), ("DELETE", "")])
    def test_the_act_follows_a_folder_left_that_another_journey_renamed(
        self, v1_client: Callable[..., TestClient], staging: Config, method: str, suffix: str
    ) -> None:
        """Said done, « media.not_found », while the folder stood under its new name, free to be filed."""
        client = v1_client(rights=_CONTROL)
        left = _LeftFolder(client, staging)
        batch = self._batch(client)
        act = client.request(method, f"/staging/media/{left.media_id}{suffix}", json=left.WHOLE).json()["act"]
        batch.settle(acts_module.Settlement.SUCCESS, time.time())
        left.store.runs.save(batch)
        third = self._third(left)
        renamed = left.folder.rename(left.folder.with_name("Silo, the show (2023)"))
        _take_along(third, Rung.SCRAPE, left.folder, renamed, cast(TunnelRunContext, _Tunnels(left.store.tunnels)))
        third.staging_path = str(renamed)
        left.store.tunnels.save(third)

        assert _run(client, staging, act) == 0

        assert not renamed.exists()
        ended = left.store.tunnels.get(third.id)
        assert ended is not None and ended.state is TunnelState.DONE

    def test_a_folder_that_is_only_elsewhere_is_not_said_gone(
        self, v1_client: Callable[..., TestClient], staging: Config
    ) -> None:
        """Renamed by nobody the act knows: refused, nothing done, never « done »."""
        client = v1_client(rights=_CONTROL)
        left = _LeftFolder(client, staging)
        batch = self._batch(client)
        act = client.post(f"/staging/media/{left.media_id}/discard", json=left.WHOLE).json()["act"]
        batch.settle(acts_module.Settlement.SUCCESS, time.time())
        left.store.runs.save(batch)
        moved = left.folder.rename(left.folder.with_name("Elsewhere (2023)"))

        assert _run(client, staging, act) == FAILED_EXIT

        assert moved.is_dir()
        [ended] = _acts(client)
        assert (ended["outcome"], ended["reason"]) == ("refused", "library.folders_changed")

    @pytest.mark.parametrize("read", [False, True])
    def test_a_journey_stopped_at_the_acts_turn_goes_on_when_the_act_is_taken_back(
        self, v1_client: Callable[..., TestClient], staging: Config, read: bool
    ) -> None:
        """It began to run after the act was queued: nothing had written that the act stopped it."""
        client = v1_client(rights=_CONTROL)
        left = _LeftFolder(client, staging)
        batch = self._batch(client)
        act = client.post(f"/staging/media/{left.media_id}/discard", json=left.WHOLE).json()["act"]
        client.post(f"/staging/media/{left.media_id}/continue")
        batch.settle(acts_module.Settlement.SUCCESS, time.time())
        left.store.runs.save(batch)
        uid = left.runs("episode-1")

        assert _run(client, staging, act) == HELD_EXIT
        assert kill_mark(staging.paths.data_dir, uid).exists()
        if read:
            tunnel, request = left.store.tunnels.get(TunnelId("episode-1")), left.store.runs.get(uid)
            assert tunnel is not None and request is not None
            tunnel.block(BlockReason.STEP_ERROR, {"error": "killed"}, 1400)
            left.store.tunnels.save(tunnel)
            request.settle(acts_module.Settlement.KILLED, time.time())
            left.store.runs.save(request)

        assert client.delete(f"/acts/{act}").status_code == 200

        assert left.states()[0] is (TunnelState.QUEUED if read else TunnelState.RUNNING)
        assert read or not kill_mark(staging.paths.data_dir, uid).exists()

    def test_the_folder_gone_every_journey_left_on_it_says_so_whichever_was_the_latest(
        self, v1_client: Callable[..., TestClient], staging: Config
    ) -> None:
        """A third journey, on its way, was the latest there: the two left before it came back on a later folder."""
        client = v1_client(rights=_CONTROL)
        left = _LeftFolder(client, staging)
        self._third(left)

        assert client.post(f"/staging/media/{left.media_id}/discard", json=left.WHOLE).status_code == 200

        found = [left.store.tunnels.get(TunnelId(one)) for one in left.JOURNEYS]
        assert [one is not None and one.folder_left_at is not None for one in found] == [True, True]

    def test_a_folder_reclassified_then_put_back_holds_every_journey_left_on_it(
        self, v1_client: Callable[..., TestClient], staging: Config
    ) -> None:
        """Both are away with their folder, never on another of that name, and both are back with it."""
        client = v1_client(rights=_CONTROL)
        left = _LeftFolder(client, staging)
        other = next(one for one in staging.staging_dirs if one.file_type == "other" and one.role is None)

        moved = client.post(f"/staging/media/{left.media_id}/reclassify", json={"destination": other.name})
        assert moved.status_code == 200, moved.text
        away = [left.store.tunnels.get(TunnelId(one)) for one in left.JOURNEYS]
        assert [one is not None and one.folder_taken_by is not None for one in away] == [True, True]

        back = client.delete(f"/staging/media/{moved.json()['mediaId']}/reclassify")
        assert back.status_code == 200, back.text
        home = [left.store.tunnels.get(TunnelId(one)) for one in left.JOURNEYS]
        assert [one is not None and one.holds_set_aside for one in home] == [True, True]

    def _third(self, left: _LeftFolder) -> Tunnel:
        """A third episode sorted into the folder since, waiting for its scrape."""
        third = Tunnel(id=TunnelId("episode-3"), created_at=1500, updated_at=1500, staging_path=str(left.folder))
        left.store.tunnels.save(third)
        return third

    def test_sent_to_identification_its_answer_reaches_both_journeys(
        self, v1_client: Callable[..., TestClient], staging: Config
    ) -> None:
        """The question asked again and answered: each journey goes on, and none is opened beside them."""
        client = v1_client(rights=_CONTROL)
        left = _LeftFolder(client, staging)

        sent = client.post(f"/staging/media/{left.media_id}/enqueue", json={})
        assert sent.status_code == 200, sent.text
        answered = client.post(
            f"/decisions/{left.decision_id}/resolve", json={"provider": "tvdb", "providerId": 371572}
        )

        assert answered.status_code == 200, answered.text
        assert [one.id for one in left.store.tunnels.listed()] == list(left.JOURNEYS)
        assert left.states() == [TunnelState.QUEUED, TunnelState.QUEUED]


def _with_rights(v1_client: Callable[..., TestClient], rights: frozenset[Right]) -> TestClient:
    """A second client, on a role of its own.

    Args:
        v1_client: The client factory.
        rights: What the role carries.

    Returns:
        It.
    """
    store = _services(v1_client(role=LISTED_ROLE_ID)).app_store
    store.roles.insert_role(Role(id="role-own", name="Own", kind=RoleKind.ORDINARY, rights=rights), now=1.0)
    return v1_client(role="role-own")


class TestOneEpisodeOfASharedFolder:
    """Two episodes left aside in one show folder: what is confirmed is exactly what goes."""

    @pytest.fixture
    def client(self, v1_client: Callable[..., TestClient]) -> TestClient:
        """A client of an account that pilots the pipeline."""
        return v1_client(rights=_CONTROL)

    @pytest.fixture
    def left(self, client: TestClient, staging: Config) -> _LeftFolder:
        """The folder, each journey named after its episode, with its companions."""
        left = _LeftFolder(client, staging)
        for at, one in enumerate(left.JOURNEYS, start=1):
            tunnel = left.store.tunnels.get(TunnelId(one))
            assert tunnel is not None
            tunnel.release_name = f"Silo.S01E0{at}.1080p.WEB-GRP"
            left.store.tunnels.save(tunnel)
        for name in ("Silo.S01E01.fr.srt", "Silo.S01E02.fr.srt", "Silo.S01E02-thumb.jpg", "tvshow.nfo", "poster.jpg"):
            (left.folder / name).write_bytes(b"x")
        return left

    @staticmethod
    def _names(folder: Path) -> list[str]:
        """The names of a folder's files."""
        return sorted(one.name for one in folder.rglob("*") if one.is_file())

    def _part(self, client: TestClient, left: _LeftFolder, journey_id: str) -> dict[str, Any]:
        """The ask that takes one journey's part, as the read shows it."""
        shown = client.get(f"/staging/media/{left.media_id}/copies").json()
        [part] = [one for one in shown["parts"] if one["journeyId"] == journey_id]
        return {"videos": part["videos"], "journeyId": journey_id}

    def test_the_read_names_the_show_every_video_and_each_journey_s_own(
        self, client: TestClient, left: _LeftFolder
    ) -> None:
        """The confirmation said « S01E02 » and one copy, of a folder that held two episodes."""
        shown = client.get(f"/staging/media/{left.media_id}/copies").json()

        assert (shown["label"], shown["videos"]) == ("Silo · S01E01, S01E02", left.WHOLE["videos"])
        assert [(one["journeyId"], one["label"], one["videos"], one["case"]) for one in shown["parts"]] == [
            ("episode-2", "Silo · S01E02", left.WHOLE["videos"][1:], "only_copy"),
            ("episode-1", "Silo · S01E01", left.WHOLE["videos"][:1], "only_copy"),
        ]

    @pytest.mark.parametrize(("method", "suffix"), [("POST", "/discard"), ("DELETE", "")])
    def test_the_card_names_everything_the_folder_holds(
        self, client: TestClient, left: _LeftFolder, method: str, suffix: str
    ) -> None:
        """One card for the folder: the show and its two episodes; once one went, the other's alone."""
        [card] = client.get("/staging/media").json()["stuck"]
        assert (card["title"], card["folderHolds"]) == ("Silo", ["S01E01", "S01E02"])

        ask = self._part(client, left, "episode-2")
        assert client.request(method, f"/staging/media/{left.media_id}{suffix}", json=ask).status_code == 200

        [card] = client.get("/staging/media").json()["stuck"]
        assert card["journeyId"] == "episode-1"
        assert "folderHolds" not in card

    def test_deleting_one_episode_takes_its_video_and_companions_and_nothing_else(
        self, client: TestClient, left: _LeftFolder, staging: Config
    ) -> None:
        """The other episode, the show's files and the other journey stay; each file gone is journaled."""
        ask = self._part(client, left, "episode-2")

        response = client.request("DELETE", f"/staging/media/{left.media_id}", json=ask)

        assert (response.status_code, response.json()) == (200, {"ok": True, "journaled": True})
        assert self._names(left.folder) == ["Silo.S01E01.fr.srt", "Silo.S01E01.mkv", "poster.jpg", "tvshow.nfo"]
        stayed, went = (left.store.tunnels.get(TunnelId(one)) for one in left.JOURNEYS)
        assert stayed is not None and stayed.holds_set_aside and stayed.staging_path == str(left.folder)
        assert went is not None and went.staging_path is None and went.folder_left_at is not None
        assert {Path(str(row["path"])).name for row in list_recent(staging.app_db_path)} == {
            "Silo.S01E02.mkv",
            "Silo.S01E02.fr.srt",
            "Silo.S01E02-thumb.jpg",
        }
        # THE OTHER GOES ON: the folder is its own now, and is taken up again.
        assert client.post(f"/staging/media/{left.media_id}/continue").status_code == 200
        assert left.states()[0] is TunnelState.QUEUED

    def test_quarantining_one_episode_moves_its_files_and_nothing_else(
        self, client: TestClient, left: _LeftFolder
    ) -> None:
        """« Abandonner » on one episode: its files are in the quarantine, laid out as they were."""
        ask = self._part(client, left, "episode-1")

        response = client.post(f"/staging/media/{left.media_id}/discard", json=ask)

        assert response.status_code == 200, response.text
        assert self._names(Path(response.json()["quarantine_path"])) == ["Silo.S01E01.fr.srt", "Silo.S01E01.mkv"]
        assert (Path(response.json()["quarantine_path"]) / left.folder.name / "Silo.S01E01.mkv").is_file()
        assert "Silo.S01E02.mkv" in self._names(left.folder) and "Silo.S01E01.mkv" not in self._names(left.folder)

    @pytest.mark.parametrize(("method", "suffix"), [("POST", "/discard"), ("DELETE", "")])
    @pytest.mark.parametrize("change", ["one more", "one less", "another in its place"])
    @pytest.mark.parametrize("waits", [False, True])
    def test_what_is_not_what_was_shown_is_refused(
        self, client: TestClient, left: _LeftFolder, method: str, suffix: str, change: str, waits: bool
    ) -> None:
        """Compared by the server, at once and before it queues: the screen's list was never sent before."""
        if waits:
            batch = RunRequest.ask(RunKind.PIPELINE, RunTrigger.WEB, RunOptions(), AccountId("account-1"), 1000.0)
            batch.admit(os.getpid(), time.time())
            left.store.runs.insert(batch)
        if change != "one less":
            (left.folder / "Silo.S01E03.mkv").write_bytes(b"x" * 2)
        if change != "one more":
            (left.folder / "Silo.S01E02.mkv").unlink()
        held = self._names(left.folder)

        response = client.request(method, f"/staging/media/{left.media_id}{suffix}", json=left.WHOLE)

        assert (response.status_code, response.json()["code"]) == (409, "library.folders_changed")
        assert self._names(left.folder) == held
        assert client.get("/acts").json()["acts"] == []

    @pytest.mark.parametrize(("method", "suffix"), [("POST", "/discard"), ("DELETE", "")])
    def test_a_removal_that_names_no_video_is_refused(
        self, client: TestClient, left: _LeftFolder, method: str, suffix: str
    ) -> None:
        """No body, or a folder said unreadable that is not: nothing goes."""
        address = f"/staging/media/{left.media_id}{suffix}"

        assert client.request(method, address).status_code == 400
        unread = client.request(method, address, json={"videos": None, "journeyId": None})

        assert (unread.status_code, unread.json()["code"]) == (409, "library.folders_changed")
        assert "Silo.S01E01.mkv" in self._names(left.folder)

    @pytest.mark.parametrize("change", ["one more", "one less"])
    @pytest.mark.parametrize(("method", "suffix"), [("POST", "/discard"), ("DELETE", "")])
    def test_a_video_gone_or_come_while_the_act_waited_refuses_it_at_its_turn(
        self, client: TestClient, left: _LeftFolder, staging: Config, method: str, suffix: str, change: str
    ) -> None:
        """One less passed, and a quarantine compared nothing at all."""
        batch = TestAFolderLeftAsItIsUnderAnAct()._batch(client)
        act = client.request(method, f"/staging/media/{left.media_id}{suffix}", json=left.WHOLE).json()["act"]
        batch.settle(acts_module.Settlement.SUCCESS, time.time())
        left.store.runs.save(batch)
        if change == "one more":
            (left.folder / "Silo.S01E03.mkv").write_bytes(b"xxx")
        else:
            (left.folder / "Silo.S01E02.mkv").unlink()
        held = self._names(left.folder)

        assert _run(client, staging, act) == FAILED_EXIT

        assert self._names(left.folder) == held
        [ended] = _acts(client)
        assert (ended["outcome"], ended["reason"]) == ("refused", "library.folders_changed")

    @pytest.mark.parametrize(("method", "suffix"), [("POST", "/discard"), ("DELETE", "")])
    def test_beside_a_journey_whose_episodes_are_not_known_no_part_goes_alone(
        self, client: TestClient, left: _LeftFolder, method: str, suffix: str
    ) -> None:
        """It may have brought any file of the folder: another's part would take it along."""
        ask = self._part(client, left, "episode-2")
        silent = left.store.tunnels.get(TunnelId("episode-1"))
        assert silent is not None
        silent.release_name = "Silo"
        left.store.tunnels.save(silent)
        held = self._names(left.folder)

        assert client.get(f"/staging/media/{left.media_id}/copies").json()["parts"] == []
        refused = client.request(method, f"/staging/media/{left.media_id}{suffix}", json=ask)

        assert (refused.status_code, refused.json()["code"]) == (409, "library.folders_changed")
        assert self._names(left.folder) == held

    @pytest.mark.parametrize(("method", "suffix"), [("POST", "/discard"), ("DELETE", "")])
    @pytest.mark.parametrize("change", ["one more", "one less"])
    @pytest.mark.parametrize("waits", [False, True])
    def test_a_part_that_changed_since_it_was_confirmed_is_refused(
        self, client: TestClient, left: _LeftFolder, staging: Config, method: str, suffix: str, change: str, waits: bool
    ) -> None:
        """Another file of the episode, or its video gone: at once, or at the act's turn, nothing goes."""
        ask = self._part(client, left, "episode-2")
        address = f"/staging/media/{left.media_id}{suffix}"
        batch = TestAFolderLeftAsItIsUnderAnAct()._batch(client) if waits else None
        act = client.request(method, address, json=ask).json()["act"] if waits else None
        if change == "one more":
            (left.folder / "Silo.S01E02.REPACK.mkv").write_bytes(b"xx")
        else:
            (left.folder / "Silo.S01E02.mkv").unlink()
        held = self._names(left.folder)

        if batch is None:
            refused = client.request(method, address, json=ask)
            assert (refused.status_code, refused.json()["code"]) == (409, "library.folders_changed")
        else:
            batch.settle(acts_module.Settlement.SUCCESS, time.time())
            left.store.runs.save(batch)
            assert _run(client, staging, act) == FAILED_EXIT
            assert (_acts(client)[0]["outcome"], _acts(client)[0]["reason"]) == ("refused", "library.folders_changed")

        assert self._names(left.folder) == held
        kept = [left.store.tunnels.get(TunnelId(one)) for one in left.JOURNEYS]
        assert [one is not None and one.holds_set_aside for one in kept] == [True, True]

    @pytest.mark.parametrize("fails_on", ["Silo.S01E02.mkv", "Silo.S01E02.fr.srt"])
    def test_a_part_whose_deletion_stops_part_way_is_still_its_journey_s_and_goes_when_asked_again(
        self, client: TestClient, left: _LeftFolder, monkeypatch: pytest.MonkeyPatch, fails_on: str
    ) -> None:
        """The journey was ended first: the rejected episode stayed, nobody's, for a neighbour to file."""
        torrent = left.store.tunnels.get(TunnelId("episode-2"))
        assert torrent is not None
        torrent.info_hash = "a" * 40
        left.store.tunnels.save(torrent)
        closed: list[str] = []
        monkeypatch.setattr(_services(client).tunnels.staged._grabs, "close_torrent", closed.append)
        ask = self._part(client, left, "episode-2")
        address = f"/staging/media/{left.media_id}"
        unlink = Path.unlink

        def refuses(path: Path, missing_ok: bool = False) -> None:
            """The disk refuses one of the files."""
            if path.name == fails_on:
                raise PermissionError(errno.EACCES, "Permission denied", str(path))
            unlink(path, missing_ok=missing_ok)

        with monkeypatch.context() as patched:
            patched.setattr(Path, "unlink", refuses)
            failed = client.request("DELETE", address, json=ask)

        assert failed.status_code >= 500, failed.text
        owner = left.store.tunnels.get(TunnelId("episode-2"))
        assert owner is not None and owner.staging_path == str(left.folder)
        assert (owner.state, removal_unfinished(owner) is not None) == (TunnelState.BLOCKED, True)
        assert "Silo.S01E02.mkv" in self._names(left.folder)
        assert closed == []

        again = self._part(client, left, "episode-2")
        assert again == ask
        assert client.request("DELETE", address, json=again).status_code == 200

        assert self._names(left.folder) == ["Silo.S01E01.fr.srt", "Silo.S01E01.mkv", "poster.jpg", "tvshow.nfo"]
        gone = left.store.tunnels.get(TunnelId("episode-2"))
        assert gone is not None and gone.staging_path is None and gone.state is TunnelState.DONE
        # Its torrent's wish is closed once it is gone, and no other's.
        assert closed == ["a" * 40]

    @pytest.mark.parametrize("goes_back", [True, False])
    def test_a_quarantine_that_fails_puts_its_files_back_or_journals_where_they_are(
        self,
        client: TestClient,
        left: _LeftFolder,
        staging: Config,
        monkeypatch: pytest.MonkeyPatch,
        goes_back: bool,
    ) -> None:
        """A file left in the quarantine with no line of the journal is one nobody finds."""
        ask = self._part(client, left, "episode-2")
        held = self._names(left.folder)
        rename = os.rename

        def refuses(source: Any, target: Any) -> None:
            """The video does not move; its companions, moved before it, come back or not."""
            back = Path(target).parent == left.folder
            if Path(source).name == "Silo.S01E02.mkv" or (back and not goes_back):
                raise PermissionError(errno.EACCES, "Permission denied", str(source))
            rename(source, target)

        monkeypatch.setattr(staging_module.os, "rename", refuses)
        failed = client.post(f"/staging/media/{left.media_id}/discard", json=ask)

        assert failed.status_code >= 500, failed.text
        lines = [str(row["detail"]) for row in list_recent(staging.app_db_path)]
        if goes_back:
            assert self._names(left.folder) == held
            assert lines == []
        else:
            astray = [line for line in lines if "not put back" in line]
            assert len(astray) == 2
            assert all(Path(line.split(" -> ")[1]).is_file() for line in astray)
        assert "Silo.S01E02.mkv" in self._names(left.folder)
        assert self._part(client, left, "episode-2") == ask

    @pytest.mark.parametrize(("method", "suffix"), [("POST", "/discard"), ("DELETE", "")])
    def test_a_staged_folder_that_is_a_link_loses_nothing_of_what_it_points_to(
        self, client: TestClient, left: _LeftFolder, tmp_path: Path, method: str, suffix: str
    ) -> None:
        """A part's removal went through it, out of the staging."""
        ask = self._part(client, left, "episode-2")
        library = left.folder.rename(tmp_path / "library copy")
        left.folder.symlink_to(library, target_is_directory=True)
        held = self._names(library)

        shown = client.get(f"/staging/media/{left.media_id}/copies").json()
        refused = client.request(method, f"/staging/media/{left.media_id}{suffix}", json=ask)

        assert (shown["videos"], shown["parts"]) == (None, [])
        assert (refused.status_code, refused.json()["code"]) == (409, "library.folders_changed")
        assert self._names(library) == held

    def test_an_unreadable_folder_offers_no_part_and_is_not_deleted(
        self, client: TestClient, left: _LeftFolder
    ) -> None:
        """What would go cannot be listed."""
        locked = left.folder / "Season 02"
        locked.mkdir()
        locked.chmod(0)
        try:
            shown = client.get(f"/staging/media/{left.media_id}/copies").json()
            refused = client.request(
                "DELETE", f"/staging/media/{left.media_id}", json={"videos": None, "journeyId": None}
            )
        finally:
            locked.chmod(0o755)

        assert (shown["videos"], shown["parts"]) == (None, [])
        assert (refused.status_code, refused.json()["code"]) == (409, "library.folders_changed")
        assert "Silo.S01E01.mkv" in self._names(left.folder)

    @pytest.mark.parametrize(("method", "suffix"), [("POST", "/discard"), ("DELETE", "")])
    def test_another_account_s_files_are_neither_named_nor_taken(
        self,
        v1_client: Callable[..., TestClient],
        staging: Config,
        left: _LeftFolder,
        monkeypatch: pytest.MonkeyPatch,
        method: str,
        suffix: str,
    ) -> None:
        """Without the right to see others': its own part, and that the folder holds more; never the whole folder."""
        monkeypatch.setattr(CardReads, "_readable", lambda _self, _actor, card: card.journey_id == "episode-2")
        client = _with_rights(v1_client, frozenset({Right.PIPELINE_CONTROL, Right.ACQUISITION_REQUEST}))
        address = f"/staging/media/{left.media_id}"

        shown = client.get(f"{address}/copies").json()

        assert (shown["label"], shown["videos"]) == ("Silo · S01E02", left.WHOLE["videos"][1:])
        assert [one["journeyId"] for one in shown["parts"]] == ["episode-2"]
        assert shown["holdsOthers"] is True
        held = self._names(left.folder)
        whole = client.request(method, f"{address}{suffix}", json=left.WHOLE)
        assert (whole.status_code, whole.json()["code"]) == (403, "right.missing")
        theirs = client.request(
            method, f"{address}{suffix}", json={"videos": left.WHOLE["videos"][:1], "journeyId": "episode-1"}
        )
        assert theirs.status_code == 404
        assert self._names(left.folder) == held

        own = client.request(method, f"{address}{suffix}", json={"videos": shown["videos"], "journeyId": "episode-2"})

        assert own.status_code == 200, own.text
        assert "Silo.S01E01.mkv" in self._names(left.folder) and "Silo.S01E02.mkv" not in self._names(left.folder)

    def test_one_episode_deleted_at_its_turn_names_it_and_lets_the_other_journey_go_on(
        self, client: TestClient, left: _LeftFolder, staging: Config
    ) -> None:
        """The other runs: it is stopped, the queue says which episode goes, then the other goes on."""
        client.post(f"/staging/media/{left.media_id}/continue")
        uid = left.runs("episode-1")
        ask = self._part(client, left, "episode-2")
        act = client.request("DELETE", f"/staging/media/{left.media_id}", json=ask).json()["act"]
        # The whole folder asked beside it is an act of its own: neither joins the other.
        whole = client.request("DELETE", f"/staging/media/{left.media_id}", json=left.WHOLE).json()["act"]
        assert whole != act and client.delete(f"/acts/{whole}").status_code == 200
        assert [one["title"] for one in _acts(client)] == ["Silo · S01E02"]
        assert kill_mark(staging.paths.data_dir, uid).exists()
        tunnel, request = left.store.tunnels.get(TunnelId("episode-1")), left.store.runs.get(uid)
        assert tunnel is not None and request is not None
        tunnel.block(BlockReason.STEP_ERROR, {"error": "killed"}, 1400)
        left.store.tunnels.save(tunnel)
        request.settle(acts_module.Settlement.KILLED, time.time())
        left.store.runs.save(request)

        assert _run(client, staging, act) == 0

        assert "Silo.S01E01.mkv" in self._names(left.folder) and "Silo.S01E02.mkv" not in self._names(left.folder)
        assert left.states() == [TunnelState.QUEUED, TunnelState.DONE]


class _Tunnels:
    """What a run's context gives the renaming: the tunnels."""

    def __init__(self, tunnels: object) -> None:
        """Hold them."""
        self.tunnels = tunnels


class _Down:
    """A metadata provider that does not answer."""

    def __getattr__(self, name: str) -> Callable[..., Any]:
        """Any of its operations.

        Args:
            name: The operation.

        Returns:
            One that fails.
        """

        def fails(*_args: Any, **_kwargs: Any) -> Any:
            """No answer."""
            raise ConnectionError("provider down")

        return fails


class TestAnUnsortedItemSentTwice:
    """« Envoyer à l'identification » asked by two accounts while a run holds the staging."""

    @pytest.fixture
    def asked(
        self, v1_client: Callable[..., TestClient], staging: Config, monkeypatch: pytest.MonkeyPatch
    ) -> tuple[TestClient, TestClient, str, str, Path]:
        """Both asks queued, the run ended.

        Args:
            v1_client: The client factory.
            staging: The staging tree.
            monkeypatch: Pytest's patcher.

        Returns:
            The two accounts' clients, their acts, and the item's folder.
        """
        monkeypatch.setattr(LazyProviders, "get", lambda self, provider: _Down())
        entry = next(one for one in staging.staging_dirs if one.file_type == "other" and one.role is None)
        folder = staging.paths.staging_dir / folder_name(entry) / "The.Wild.Robot.2024.1080p-GRP"
        folder.mkdir()
        (folder / "disc.iso").write_bytes(b"x")
        first, second = v1_client(rights=_CONTROL), v1_client(role=LISTED_ROLE_ID)
        runs = _services(first).app_store.runs
        run = RunRequest.ask(RunKind.PIPELINE, RunTrigger.WEB, RunOptions(), AccountId("account-a"), time.time() - 1)
        run.admit(os.getpid(), time.time())
        runs.insert(run)
        path = f"/staging/media/{media_id_for(f'{folder_name(entry)}/{folder.name}')}/enqueue"
        acts = [one.post(path, json={"mediaKind": "movie"}).json()["act"] for one in (first, second)]
        run.settle(acts_module.Settlement.SUCCESS, time.time())
        runs.save(run)
        return first, second, acts[0], acts[1], folder

    def test_the_second_finds_it_sent_and_is_not_said_refused(
        self, asked: tuple[TestClient, TestClient, str, str, Path], staging: Config
    ) -> None:
        """The first moved the item among the films: the second ends done, with nothing left to do."""
        first, second, act_one, act_two, folder = asked
        assert act_one != act_two
        assert _run(first, staging, act_one) == 0
        assert not folder.exists()

        assert _run(second, staging, act_two) == 0

        assert [(act["outcome"], act["reason"]) for act in _acts(second) if act["uid"] == act_two] == [
            ("done", "media.not_found")
        ]

    def test_an_item_gone_from_the_staging_is_still_refused(
        self, asked: tuple[TestClient, TestClient, str, str, Path], staging: Config
    ) -> None:
        """Nobody sent it: it was removed by hand, and the act says it did nothing."""
        first, _second, act_one, _act_two, folder = asked
        (folder / "disc.iso").unlink()
        folder.rmdir()

        assert _run(first, staging, act_one) == FAILED_EXIT

        assert [(act["outcome"], act["reason"]) for act in _acts(first) if act["uid"] == act_one] == [
            ("refused", "media.not_found")
        ]


def test_an_act_whose_worker_died_midway_is_said_interrupted(
    v1_client: Callable[..., TestClient], shelf: _Shelf
) -> None:
    """It recorded that it began and never how it ended: nobody is told it was done."""
    client = v1_client(rights=_DELETE)
    with shelf.held():
        [answer] = _delete(client, _FILM)
    runs = _services(client).app_store.runs
    request = runs.get(RunUid(answer["act"]))
    assert request is not None
    request.admit(os.getpid(), time.time())
    runs.save(request)
    assert runs.record_outcome(request.uid, ActEnd(ActResult.STARTED).to_json())
    request = runs.get(request.uid)
    assert request is not None
    request.settle(acts_module.Settlement.INTERRUPTED, time.time())
    runs.save(request)

    [act] = _acts(client)
    assert (act["state"], act["outcome"]) == ("settled", "interrupted")
