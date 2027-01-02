"""The acts that wait their turn, end to end: asked over the wire while something holds them, then run by the worker.

The services are the process's own over the synthetic config, its fixture index and its staging tree on ``tmp_path``.
What an act does at its turn is what the worker's body does (``act_body``), handed the same services: no process is
started. What the lane admits is proved in ``tests/unit/app/supervisor/test_acts_lane.py``.
"""

from __future__ import annotations

import dataclasses
import errno
import os
import shutil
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
from personalscraper.app.accounts.ids import AccountId, RoleId
from personalscraper.app.accounts.model import Role
from personalscraper.app.accounts.rights import Right
from personalscraper.app.acts import service as acts_module
from personalscraper.app.acts.service import HandActs
from personalscraper.app.composition import LazyProviders
from personalscraper.app.library import kept_video
from personalscraper.app.services import AppServices
from personalscraper.app.supervisor.act_end import ActEnd, ActResult
from personalscraper.app.supervisor.events import RunProgressed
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
from personalscraper.app.tunnels.model import BlockReason, ClosureReason, Rung, Tunnel, TunnelId, TunnelState
from personalscraper.app.tunnels.read_model import CardReads, CardRequester, RequesterVia, media_id_for
from personalscraper.app.tunnels.service import TunnelService
from personalscraper.app.tunnels.steps import TunnelRunContext, _take_along
from personalscraper.conf.models.api_config import TrackerEconomyConfig, TrackerProviderConfig
from personalscraper.conf.models.config import Config
from personalscraper.conf.staging import folder_name
from personalscraper.core.app_store import ensure_app_schema
from personalscraper.indexer import deletion as primitive
from personalscraper.lock import library_folder_lock
from personalscraper.scraper.decision_writer import DecisionWriter
from tests._fake_lengths import BROKEN, video
from tests.unit.app.library.test_delete_media import as_read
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
        store.seed.list_unreleased()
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

    def test_its_end_is_said_before_plex_is_told(
        self, v1_client: Callable[..., TestClient], test_config: Config, shelf: _Shelf
    ) -> None:
        """The folder gone, the act has ended: Plex's scan, long during a copy, is said to follow."""
        client = v1_client(rights=_DELETE)
        while_plex_is_told: list[dict[str, Any]] = []

        class _Plex:
            """A Plex server that looks at the acts while it is asked."""

            def section_for(self, _path: Path) -> None:
                """Read the acts once the worker said the end, as the interface does meanwhile."""
                until = time.monotonic() + 5
                while time.monotonic() < until and not while_plex_is_told:
                    while_plex_is_told.extend(one for one in _acts(client) if one["state"] == "settled")

        _services(client).deletion._plex = _Plex()  # type: ignore[assignment]
        heard: list[RunKind] = []
        _services(client).event_bus.subscribe(RunProgressed, lambda event: heard.append(event.kind))
        with shelf.held():
            [answer] = _delete(client, _FILM)

        assert _run(client, test_config, answer["act"]) == 0

        [ended] = while_plex_is_told
        assert (ended["outcome"], ended["plexFollows"], ended["cancellable"]) == ("done", True, False)
        assert ended["settledAt"] is not None
        assert heard == [RunKind.ACT]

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

    WHOLE: ClassVar[dict[str, Any]] = {"videos": [{"name": "video.mkv", "sizeBytes": 1}]}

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


class TestAFolderFiledOutOfTheMediaUnderATunnel:
    """« Ce n'est pas un média » and its undo while a tunnel carries the folder: they wait, never « busy »."""

    @staticmethod
    def _ebooks(config: Config) -> tuple[str, Path]:
        """The directory a folder is filed into: its label and its path."""
        entry = next(one for one in config.staging_dirs if one.file_type == "ebook")
        return entry.name, config.paths.staging_dir / folder_name(entry)

    def _filed(self, client: TestClient, config: Config) -> tuple[Path, Path, str]:
        """File a folder no tunnel carries: where it was, where it is, and its id there."""
        entry = next(one for one in config.staging_dirs if one.file_type == "movie" and one.role is None)
        origin = config.paths.staging_dir / folder_name(entry) / "Book"
        origin.mkdir(parents=True)
        (origin / "video.mkv").write_bytes(b"x")
        label, home = self._ebooks(config)
        media_id = media_id_for(f"{folder_name(entry)}/Book")
        answer = client.post(f"/staging/media/{media_id}/reclassify", json={"destination": label})
        assert answer.status_code == 200, answer.text
        return origin, home / "Book", media_id_for(f"{home.name}/Book")

    @staticmethod
    def _carried_there(client: TestClient, folder: Path, state: TunnelState) -> RunUid | None:
        """Put a tunnel on a folder, its request admitted when it runs."""
        store = _services(client).app_store
        tunnel = Tunnel(id=TunnelId("tunnel-there"), created_at=2000, updated_at=2000, staging_path=str(folder))
        tunnel.advance(Rung.SCRAPE, 2100)
        if state is TunnelState.BLOCKED:
            tunnel.block(BlockReason.STEP_ERROR, {"error": "boom"}, 2200)
        store.tunnels.save(tunnel)
        if state is TunnelState.BLOCKED:
            return None
        job = TunnelJob(TunnelAction.START, "tunnel-there")
        request = RunRequest.ask(RunKind.TUNNEL, RunTrigger.SYSTEM, job, AccountId("account-1"), 2000.0)
        request.admit(os.getpid(), time.time())
        store.runs.insert(request)
        return request.uid

    def test_the_tunnel_stops_then_the_folder_is_filed(
        self, v1_client: Callable[..., TestClient], staging: Config
    ) -> None:
        """202; the tunnel stops at its next step, the folder is filed and the journey ends with it."""
        client = v1_client(rights=_CONTROL)
        carried = _Carried(client, staging)
        label, home = self._ebooks(staging)

        response = client.post(f"/staging/media/{carried.media_id}/reclassify", json={"destination": label})

        assert response.status_code == 202, response.text
        assert carried.folder.is_dir()
        [waiting] = _acts(client)
        assert (waiting["verb"], waiting["state"], waiting["cancellable"]) == ("reclassify_staged", "queued", True)
        carried.stops(client, staging)
        assert _run(client, staging, response.json()["act"]) == 0
        assert (home / "Dune (2021)" / "video.mkv").is_file() and not carried.folder.exists()
        tunnel = _services(client).app_store.tunnels.get(TunnelId("tunnel-1"))
        assert tunnel is not None and tunnel.state is TunnelState.DONE

    @pytest.mark.parametrize("act", ["reclassify", "restore"])
    @pytest.mark.parametrize("why", ["right.missing", "staging.place_taken"])
    def test_what_would_refuse_it_anyway_is_said_at_once_and_stops_nobody(
        self, v1_client: Callable[..., TestClient], staging: Config, act: str, why: str
    ) -> None:
        """Waiting would change nothing: refused now, the journey at work on the folder never told to stop."""
        client = v1_client(rights=_CONTROL)
        label, home = self._ebooks(staging)
        if act == "restore":
            origin, filed, media_id = self._filed(client, staging)
            uid = self._carried_there(client, filed, TunnelState.RUNNING)
            taken = origin
        else:
            carried = _Carried(client, staging)
            media_id, uid, taken = carried.media_id, carried.uid, home / "Dune (2021)"
        assert uid is not None
        if why == "staging.place_taken":
            taken.mkdir(parents=True)
        else:
            client = _with_rights(v1_client, frozenset({Right.PIPELINE_CONTROL}))

        address = f"/staging/media/{media_id}/reclassify"
        response = client.delete(address) if act == "restore" else client.post(address, json={"destination": label})

        assert (response.status_code, response.json()["code"]) == (403 if why == "right.missing" else 409, why)
        assert not kill_mark(staging.paths.data_dir, uid).exists()
        assert _acts(client) == []

    def test_taken_back_the_folder_stays_and_the_tunnel_goes_on(
        self, v1_client: Callable[..., TestClient], staging: Config
    ) -> None:
        """Nothing moved, and the journey the act had stopped is set going."""
        client = v1_client(rights=_CONTROL)
        carried = _Carried(client, staging)
        label, _ = self._ebooks(staging)
        act = client.post(f"/staging/media/{carried.media_id}/reclassify", json={"destination": label}).json()["act"]
        carried.stops(client, staging)

        assert client.delete(f"/acts/{act}").status_code == 200

        assert (carried.folder / "video.mkv").is_file()
        tunnel = _services(client).app_store.tunnels.get(TunnelId("tunnel-1"))
        assert tunnel is not None and tunnel.state is not TunnelState.BLOCKED

    def test_filed_into_the_library_meanwhile_it_says_why_it_no_longer_applies(
        self, v1_client: Callable[..., TestClient], staging: Config
    ) -> None:
        """The tunnel filed the medium before its stop was read: refused as filed, never said done."""
        client = v1_client(rights=_CONTROL)
        carried = _Carried(client, staging)
        label, home = self._ebooks(staging)
        act = client.post(f"/staging/media/{carried.media_id}/reclassify", json={"destination": label}).json()["act"]
        store = _services(client).app_store
        tunnel, request = store.tunnels.get(TunnelId("tunnel-1")), store.runs.get(carried.uid)
        assert tunnel is not None and request is not None
        shutil.rmtree(carried.folder)
        tunnel.advance(Rung.DISPATCH, 1200)
        tunnel.filing_complete("/d1/films/Dune (2021)", 1210)
        tunnel.done(1220)
        store.tunnels.save(tunnel)
        request.settle(acts_module.Settlement.SUCCESS, time.time())
        store.runs.save(request)

        assert _run(client, staging, act) == FAILED_EXIT

        [ended] = _acts(client)
        assert (ended["outcome"], ended["reason"]) == ("refused", "tunnel.medium_filed")
        assert not (home / "Dune (2021)").exists()

    def test_a_restore_ends_the_journey_that_waits_on_the_folder(
        self, v1_client: Callable[..., TestClient], staging: Config
    ) -> None:
        """Nobody is at work on it: the folder goes back at once, and the journey opened there ends with its place."""
        client = v1_client(rights=_CONTROL)
        origin, filed, media_id = self._filed(client, staging)
        self._carried_there(client, filed, TunnelState.BLOCKED)

        response = client.delete(f"/staging/media/{media_id}/reclassify")

        assert response.status_code == 200, response.text
        assert (origin / "video.mkv").is_file() and not filed.exists()
        tunnel = _services(client).app_store.tunnels.get(TunnelId("tunnel-there"))
        assert tunnel is not None and tunnel.state is TunnelState.DONE

    def test_a_restore_waits_for_the_journey_at_work_on_the_folder(
        self, v1_client: Callable[..., TestClient], staging: Config
    ) -> None:
        """202; the tunnel stops at its next step, then the folder goes back where it was."""
        client = v1_client(rights=_CONTROL)
        origin, filed, media_id = self._filed(client, staging)
        uid = self._carried_there(client, filed, TunnelState.RUNNING)
        assert uid is not None

        response = client.delete(f"/staging/media/{media_id}/reclassify")

        assert response.status_code == 202, response.text
        assert filed.is_dir() and not origin.exists()
        store = _services(client).app_store
        assert kill_mark(staging.paths.data_dir, uid).exists()
        tunnel, request = store.tunnels.get(TunnelId("tunnel-there")), store.runs.get(uid)
        assert tunnel is not None and request is not None
        tunnel.block(BlockReason.STEP_ERROR, {"error": "killed"}, 2300)
        store.tunnels.save(tunnel)
        request.settle(acts_module.Settlement.KILLED, time.time())
        store.runs.save(request)
        assert _run(client, staging, response.json()["act"]) == 0
        assert (origin / "video.mkv").is_file() and not filed.exists()

    def test_a_restore_the_disk_refuses_leaves_its_journey_as_it_stood(
        self, v1_client: Callable[..., TestClient], staging: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The move failed: the folder is where it was filed, and the journey waits on it as it did."""
        client = v1_client(rights=_CONTROL)
        origin, filed, media_id = self._filed(client, staging)
        self._carried_there(client, filed, TunnelState.BLOCKED)

        def refused(*_args: Any) -> None:
            """The disk refuses."""
            raise PermissionError(errno.EACCES, "Permission denied")

        monkeypatch.setattr(staging_module.os, "rename", refused)

        response = client.delete(f"/staging/media/{media_id}/reclassify")

        assert response.status_code == 500
        assert (filed / "video.mkv").is_file() and not origin.exists()
        tunnel = _services(client).app_store.tunnels.get(TunnelId("tunnel-there"))
        assert tunnel is not None
        assert (tunnel.state, tunnel.block_details) == (TunnelState.BLOCKED, {"error": "boom"})


class TestAPlexAnswerWhileTheMatchIsCheckedAgain:
    """« Confirmer » and « Corriger » on a match whose check another ask started again: they wait for its end."""

    _SEEN: ClassVar[dict[str, Any]] = {
        "cause": "guid_mismatch",
        "held_key": "tmdb:603",
        "rating_key": "42",
        "match_title": "Other",
        "match_year": 2003,
        "match_key": "tmdb:604",
    }

    def _checked_again(self, client: TestClient, *, running: bool = True) -> Tunnel:
        """A filed journey whose Plex match was asked, lifted since: its check runs, or waits for its next look."""
        store = _services(client).app_store
        tunnel = Tunnel(id=TunnelId("tunnel-plex"), created_at=1000, updated_at=1000, media_key="tmdb:603")
        tunnel.advance(Rung.DISPATCH, 1050)
        tunnel.filing_complete("/d1/films/The Matrix (1999)", 1060)
        tunnel.advance(Rung.PLEX, 1100)
        tunnel.block(BlockReason.PLEX_MATCH, self._SEEN, 1200)
        tunnel.resume(1300)
        tunnel.advance(Rung.PLEX, 1310)
        if not running:
            tunnel.wait(1320)
        store.tunnels.save(tunnel)
        return tunnel

    def _ends(self, client: TestClient, move: Callable[[Tunnel], None]) -> None:
        """What the check's worker writes at its end."""
        store = _services(client).app_store
        tunnel = store.tunnels.get(TunnelId("tunnel-plex"))
        assert tunnel is not None
        move(tunnel)
        store.tunnels.save(tunnel)

    def _confirm(self, client: TestClient) -> Any:
        """Ask « Confirmer »."""
        return client.post("/acquisition/journeys/tunnel-plex/plex-match", json={"outcome": "confirm"})

    @pytest.mark.parametrize("running", [True, False], ids=["the check runs", "the check waits for its next look"])
    def test_it_waits_then_confirms_the_match_it_was_asked_on(
        self, v1_client: Callable[..., TestClient], staging: Config, running: bool
    ) -> None:
        """202; the check stops on the same match, and the act ends the journey."""
        client = v1_client(rights=_CONTROL)
        self._checked_again(client, running=running)

        response = self._confirm(client)

        assert response.status_code == 202, response.text
        [waiting] = _acts(client)
        assert (waiting["verb"], waiting["title"]) == ("confirm_plex", "The Matrix (1999)")
        assert (waiting["journeyId"], waiting["cancellable"]) == ("tunnel-plex", True)
        if not running:
            self._ends(client, lambda one: one.advance(Rung.PLEX, 1400))
        self._ends(client, lambda one: one.block(BlockReason.PLEX_MATCH, self._SEEN, 1410))
        assert _run(client, staging, response.json()["act"]) == 0
        tunnel = _services(client).app_store.tunnels.get(TunnelId("tunnel-plex"))
        assert tunnel is not None and tunnel.state is TunnelState.DONE
        [ended] = _acts(client)
        assert (ended["outcome"], ended["reason"]) == ("done", None)

    def test_a_check_still_on_its_way_at_its_turn_keeps_it_queued(
        self, v1_client: Callable[..., TestClient], staging: Config
    ) -> None:
        """Nothing is answered over a check: the act goes back to the queue."""
        client = v1_client(rights=_CONTROL)
        self._checked_again(client)
        act = self._confirm(client).json()["act"]

        assert _run(client, staging, act) == HELD_EXIT

        tunnel = _services(client).app_store.tunnels.get(TunnelId("tunnel-plex"))
        assert tunnel is not None and tunnel.state is TunnelState.RUNNING

    def test_the_match_already_made_it_says_there_was_nothing_left(
        self, v1_client: Callable[..., TestClient], staging: Config
    ) -> None:
        """The check passed by itself: done, and why nothing was left to do."""
        client = v1_client(rights=_CONTROL)
        self._checked_again(client)
        act = self._confirm(client).json()["act"]
        self._ends(client, lambda one: one.done(1400))

        assert _run(client, staging, act) == 0

        [ended] = _acts(client)
        assert (ended["outcome"], ended["reason"]) == ("done", "journey.ended")

    def test_another_match_than_the_one_shown_is_not_confirmed(
        self, v1_client: Callable[..., TestClient], staging: Config
    ) -> None:
        """Plex holds a third medium now, which nobody judged: refused, and the match still to answer."""
        client = v1_client(rights=_CONTROL)
        self._checked_again(client)
        act = self._confirm(client).json()["act"]
        other = {**self._SEEN, "match_title": "Third", "match_key": "tmdb:605"}
        self._ends(client, lambda one: one.block(BlockReason.PLEX_MATCH, other, 1410))

        assert _run(client, staging, act) == FAILED_EXIT

        [ended] = _acts(client)
        assert (ended["outcome"], ended["reason"]) == ("refused", "journey.plex_match_changed")
        tunnel = _services(client).app_store.tunnels.get(TunnelId("tunnel-plex"))
        assert tunnel is not None and tunnel.block_reason is BlockReason.PLEX_MATCH

    def test_a_correction_waits_then_is_sent_with_the_identity_it_named(
        self, v1_client: Callable[..., TestClient], staging: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Its own act, sent to Plex once the check stopped."""
        client = v1_client(rights=_CONTROL)
        self._checked_again(client)
        sent: list[str] = []
        monkeypatch.setattr(TunnelService, "_send_match", lambda _self, _tunnel, key: sent.append(key.wire))
        body = {"outcome": "correct", "identity": {"title": "The Matrix", "ids": {"tmdb": 603}}}

        response = client.post("/acquisition/journeys/tunnel-plex/plex-match", json=body)

        assert response.status_code == 202, response.text
        assert [one["verb"] for one in _acts(client)] == ["correct_plex"]
        assert sent == []
        self._ends(client, lambda one: one.block(BlockReason.PLEX_MATCH, self._SEEN, 1410))
        assert _run(client, staging, response.json()["act"]) == 0
        assert sent == ["tmdb:603"]

    def test_taken_back_it_never_answers(self, v1_client: Callable[..., TestClient], staging: Config) -> None:
        """The check goes on, never stopped by an answer that waits for it."""
        client = v1_client(rights=_CONTROL)
        self._checked_again(client)
        act = self._confirm(client).json()["act"]

        assert client.delete(f"/acts/{act}").status_code == 200

        tunnel = _services(client).app_store.tunnels.get(TunnelId("tunnel-plex"))
        assert tunnel is not None and tunnel.state is TunnelState.RUNNING

    def test_a_first_check_shows_no_match_to_answer(
        self, v1_client: Callable[..., TestClient], staging: Config
    ) -> None:
        """No match was ever shown: refused, for there is nothing to wait for."""
        client = v1_client(rights=_CONTROL)
        tunnel = Tunnel(id=TunnelId("tunnel-plex"), created_at=1000, updated_at=1000, media_key="tmdb:603")
        tunnel.advance(Rung.PLEX, 1100)
        _services(client).app_store.tunnels.save(tunnel)

        response = self._confirm(client)

        assert (response.status_code, response.json()["code"]) == (409, "journey.not_at_plex")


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
                id=TunnelId(tunnel_id),
                created_at=1000 + at,
                updated_at=1000,
                release_name=f"Silo.S01E0{at + 1}.1080p.WEB-GRP",
                staging_path=str(self.folder),
            )
            tunnel.advance(Rung.SCRAPE, 1100)
            tunnel.block(BlockReason.IDENTITY_PENDING, {"trigger": "ambiguous"}, 1200)
            self.store.tunnels.save(tunnel)
        self.decision_id = DecisionWriter(config.app_db_path).upsert(
            self.folder, "tvshow", "Silo", 2023, "ambiguous", "[]", None
        )
        left = client.post(f"/staging/media/{self.media_id}/continue", json={"outcome": "left"})
        assert left.status_code == 200, left.text

    def own(self, episode: int) -> dict[str, Any]:
        """The ask that takes one episode's files alone, as its own card's confirmation showed them."""
        return {"videos": [self.WHOLE["videos"][episode - 1]], "journeyId": self.JOURNEYS[episode - 1]}

    def names(self) -> list[str]:
        """The videos it holds."""
        return sorted(one.name for one in self.folder.glob("*.mkv"))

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
    def test_taken_up_while_it_waits_the_act_runs_once_and_the_other_goes_on(
        self, v1_client: Callable[..., TestClient], staging: Config, method: str, suffix: str
    ) -> None:
        """The act asked again after the folder was taken up is the same one, and takes its own journey alone."""
        client = v1_client(rights=_CONTROL)
        left = _LeftFolder(client, staging)
        batch = self._batch(client)
        address = f"/staging/media/{left.media_id}{suffix}"
        act = client.request(method, address, json=left.own(2)).json()["act"]

        assert client.post(f"/staging/media/{left.media_id}/continue").status_code == 200
        assert left.states() == [TunnelState.QUEUED, TunnelState.QUEUED]
        assert client.request(method, address, json=left.own(2)).json()["act"] == act
        batch.settle(acts_module.Settlement.SUCCESS, time.time())
        left.store.runs.save(batch)

        assert _run(client, staging, act) == 0
        assert left.names() == ["Silo.S01E01.mkv"]
        assert left.states() == [TunnelState.QUEUED, TunnelState.DONE]
        assert [len(left.store.runs.open_for_tunnel(one)) for one in left.JOURNEYS] == [1, 0]
        assert len(_acts(client)) == 1

    def test_taken_back_both_journeys_go_on(self, v1_client: Callable[..., TestClient], staging: Config) -> None:
        """The act never runs: each journey taken up meanwhile still has its request."""
        client = v1_client(rights=_CONTROL)
        left = _LeftFolder(client, staging)
        self._batch(client)
        act = client.post(f"/staging/media/{left.media_id}/discard", json=left.own(2)).json()["act"]
        client.post(f"/staging/media/{left.media_id}/continue")

        assert client.delete(f"/acts/{act}").status_code == 200

        assert left.states() == [TunnelState.QUEUED, TunnelState.QUEUED]
        assert [len(left.store.runs.open_for_tunnel(one)) for one in left.JOURNEYS] == [1, 1]

    @pytest.mark.parametrize("ends", ["runs", "taken back"])
    def test_an_act_stops_whichever_journey_of_the_folder_runs(
        self, v1_client: Callable[..., TestClient], staging: Config, ends: str
    ) -> None:
        """The older runs, and would file the folder whole: it is stopped, then set going once the act is over."""
        client = v1_client(rights=_CONTROL)
        left = _LeftFolder(client, staging)
        client.post(f"/staging/media/{left.media_id}/continue")
        uid = left.runs("episode-1")

        response = client.post(f"/staging/media/{left.media_id}/discard", json=left.own(2))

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
            assert left.states() == [TunnelState.QUEUED, TunnelState.DONE]
        else:
            assert client.delete(f"/acts/{act}").status_code == 200
            assert left.states() == [TunnelState.QUEUED, TunnelState.QUEUED]

    def test_discarded_then_staged_again_under_that_name_neither_journey_is_taken_up(
        self, v1_client: Callable[..., TestClient], staging: Config
    ) -> None:
        """The folder they were left on is gone: a later one of that name is another medium."""
        client = v1_client(rights=_CONTROL)
        left = _LeftFolder(client, staging)
        for episode in (2, 1):
            answer = client.post(f"/staging/media/{left.media_id}/discard", json=left.own(episode))
            assert answer.status_code == 200, answer.text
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
        act = client.request(method, f"/staging/media/{left.media_id}{suffix}", json=left.own(2)).json()["act"]
        batch.settle(acts_module.Settlement.SUCCESS, time.time())
        left.store.runs.save(batch)
        third = self._third(left)
        renamed = left.folder.rename(left.folder.with_name("Silo, the show (2023)"))
        _take_along(Rung.SCRAPE, left.folder, renamed, cast(TunnelRunContext, _Tunnels(left.store.tunnels)))
        third.staging_path = str(renamed)
        left.store.tunnels.save(third)

        assert _run(client, staging, act) == 0

        assert [one.name for one in renamed.iterdir()] == ["Silo.S01E01.mkv"]
        assert left.states()[1] is TunnelState.DONE
        other = left.store.tunnels.get(third.id)
        assert other is not None and other.state is not TunnelState.DONE

    def test_a_folder_that_is_only_elsewhere_is_not_said_gone(
        self, v1_client: Callable[..., TestClient], staging: Config
    ) -> None:
        """Renamed by nobody the act knows: refused, nothing done, never « done »."""
        client = v1_client(rights=_CONTROL)
        left = _LeftFolder(client, staging)
        batch = self._batch(client)
        act = client.post(f"/staging/media/{left.media_id}/discard", json=left.own(2)).json()["act"]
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
        act = client.post(f"/staging/media/{left.media_id}/discard", json=left.own(2)).json()["act"]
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

        for ask in ({"videos": [], "journeyId": "episode-3"}, left.own(2), left.own(1)):
            answer = client.post(f"/staging/media/{left.media_id}/discard", json=ask)
            assert answer.status_code == 200, answer.text

        found = [left.store.tunnels.get(TunnelId(one)) for one in left.JOURNEYS]
        assert [one is not None and one.folder_left_at is not None for one in found] == [True, True]

    def test_a_folder_reclassified_then_put_back_holds_every_journey_left_on_it(
        self, v1_client: Callable[..., TestClient], staging: Config
    ) -> None:
        """Both are away with their folder, never on another of that name, and both are back with it."""
        client = v1_client(rights=_CONTROL)
        left = _LeftFolder(client, staging)
        other = next(one for one in staging.staging_dirs if one.file_type == "other" and one.role is None)

        moved = client.post(
            f"/staging/media/{left.media_id}/reclassify", json={"destination": other.name, "journeys": left.JOURNEYS}
        )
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
        third.release_name = "Silo.S01E03.1080p.WEB-GRP"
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


class TestAFolderSeveralJourneysShare:
    """Two episodes left aside in one show folder: what is confirmed is exactly what goes."""

    @pytest.fixture
    def client(self, v1_client: Callable[..., TestClient]) -> TestClient:
        """A client of an account that pilots the pipeline."""
        return v1_client(rights=_CONTROL)

    @pytest.fixture
    def left(self, client: TestClient, staging: Config) -> _LeftFolder:
        """The folder, with its companions."""
        left = _LeftFolder(client, staging)
        for name in ("Silo.S01E01.fr.srt", "Silo.S01E02.fr.srt", "Silo.S01E02-thumb.jpg", "tvshow.nfo", "poster.jpg"):
            (left.folder / name).write_bytes(b"x")
        return left

    @staticmethod
    def _names(folder: Path) -> list[str]:
        """The names of a folder's files."""
        return sorted(one.name for one in folder.rglob("*") if one.is_file())

    def test_the_card_and_the_read_name_the_show_and_every_video(self, client: TestClient, left: _LeftFolder) -> None:
        """The confirmation said « S01E02 » and one copy, of a folder that held two episodes."""
        [card] = client.get("/staging/media").json()["stuck"]
        shown = client.get(f"/staging/media/{left.media_id}/copies").json()

        assert (card["title"], card["folderHolds"]) == ("Silo", ["S01E01", "S01E02"])
        assert shown == {
            "label": "Silo · S01E01, S01E02",
            "case": "only_copy",
            "videos": left.WHOLE["videos"],
            "holdsOthers": False,
            "staying": None,
            "journeys": ["episode-2", "episode-1"],
        }

    @pytest.mark.parametrize(("method", "suffix"), [("POST", "/discard"), ("DELETE", "")])
    def test_the_queued_act_names_what_goes_and_ends_its_journey(
        self, client: TestClient, left: _LeftFolder, staging: Config, method: str, suffix: str
    ) -> None:
        """What was confirmed goes at its turn, under the name it was confirmed under."""
        batch = TestAFolderLeftAsItIsUnderAnAct()._batch(client)
        client.post(f"/staging/media/{left.media_id}/continue")
        act = client.request(method, f"/staging/media/{left.media_id}{suffix}", json=left.own(2)).json()["act"]
        assert [one["title"] for one in _acts(client)] == ["Silo · S01E02"]
        batch.settle(acts_module.Settlement.SUCCESS, time.time())
        left.store.runs.save(batch)

        assert _run(client, staging, act) == 0

        assert left.names() == ["Silo.S01E01.mkv"]
        assert left.states() == [TunnelState.QUEUED, TunnelState.DONE]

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
            (left.folder / "Silo.S01E02.v2.mkv").write_bytes(b"x" * 2)
        if change != "one more":
            (left.folder / "Silo.S01E02.mkv").unlink()
        held = self._names(left.folder)

        response = client.request(method, f"/staging/media/{left.media_id}{suffix}", json=left.own(2))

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
        unread = client.request(method, address, json={"videos": None})

        assert (unread.status_code, unread.json()["code"]) == (409, "library.folders_changed")
        assert "Silo.S01E01.mkv" in self._names(left.folder)

    @pytest.mark.parametrize("change", ["one more", "one less"])
    @pytest.mark.parametrize(("method", "suffix"), [("POST", "/discard"), ("DELETE", "")])
    def test_a_video_gone_or_come_while_the_act_waited_refuses_it_at_its_turn(
        self, client: TestClient, left: _LeftFolder, staging: Config, method: str, suffix: str, change: str
    ) -> None:
        """One less passed, and a quarantine compared nothing at all."""
        batch = TestAFolderLeftAsItIsUnderAnAct()._batch(client)
        act = client.request(method, f"/staging/media/{left.media_id}{suffix}", json=left.own(2)).json()["act"]
        batch.settle(acts_module.Settlement.SUCCESS, time.time())
        left.store.runs.save(batch)
        if change == "one more":
            (left.folder / "Silo.S01E02.v2.mkv").write_bytes(b"xxx")
        else:
            (left.folder / "Silo.S01E02.mkv").unlink()
        held = self._names(left.folder)

        assert _run(client, staging, act) == FAILED_EXIT

        assert self._names(left.folder) == held
        [ended] = _acts(client)
        assert (ended["outcome"], ended["reason"]) == ("refused", "library.folders_changed")

    @pytest.mark.parametrize(("method", "suffix"), [("POST", "/discard"), ("DELETE", "")])
    def test_a_staged_folder_that_is_a_link_loses_nothing_of_what_it_points_to(
        self, client: TestClient, left: _LeftFolder, tmp_path: Path, method: str, suffix: str
    ) -> None:
        """Neither of them goes through it, out of the staging: not even confirmed as a folder that cannot be read."""
        library = left.folder.rename(tmp_path / "library copy")
        left.folder.symlink_to(library, target_is_directory=True)
        held = self._names(library)

        shown = client.get(f"/staging/media/{left.media_id}/copies").json()
        refused = client.request(method, f"/staging/media/{left.media_id}{suffix}", json={"videos": None})

        assert shown["videos"] is None
        assert left.folder.is_symlink()
        assert (refused.status_code, refused.json()["code"]) == (409, "library.folders_changed")
        assert self._names(library) == held

    def test_an_unreadable_folder_is_not_deleted(self, client: TestClient, left: _LeftFolder) -> None:
        """What would go cannot be listed."""
        locked = left.folder / "Season 02"
        locked.mkdir()
        locked.chmod(0)
        try:
            shown = client.get(f"/staging/media/{left.media_id}/copies").json()
            refused = client.request("DELETE", f"/staging/media/{left.media_id}", json={"videos": None})
        finally:
            locked.chmod(0o755)

        assert shown["videos"] is None
        assert (refused.status_code, refused.json()["code"]) == (409, "library.folders_changed")
        assert "Silo.S01E01.mkv" in self._names(left.folder)

    @pytest.fixture
    def shared(self, left: _LeftFolder) -> _LeftFolder:
        """The folder, its first journey over, where one stopped before its filing also left an added torrent's file."""
        over = left.store.tunnels.get(TunnelId("episode-1"))
        assert over is not None
        over.folder_left(500)
        left.store.tunnels.save(over)
        left.store.tunnels.save(
            Tunnel(
                id=TunnelId("stopped"),
                created_at=500,
                updated_at=500,
                info_hash="e" * 40,
                release_name="Silo.S01E02",
                staging_path=str(left.folder),
                state=TunnelState.CLOSED,
                closure_reason=ClosureReason.SUPERSEDED,
                closure_winner="Silo.S01E02.REPACK",
                closed_at=600,
            )
        )
        return left

    @pytest.mark.parametrize(("method", "suffix"), [("POST", "/discard"), ("DELETE", "")])
    def test_a_folder_holding_another_account_s_files_is_not_removed_nor_named(
        self,
        v1_client: Callable[..., TestClient],
        shared: _LeftFolder,
        monkeypatch: pytest.MonkeyPatch,
        method: str,
        suffix: str,
    ) -> None:
        """Without the right to see others': told that the folder holds more, and no name nor size of it."""
        client = _with_rights(v1_client, frozenset({Right.PIPELINE_CONTROL, Right.ACQUISITION_REQUEST}))
        self._asked_by_me(client, monkeypatch)
        address = f"/staging/media/{shared.media_id}"

        shown = client.get(f"{address}/copies").json()
        refused = client.request(method, f"{address}{suffix}", json=shared.WHOLE)

        unsaid = dict.fromkeys(("videos", "staying", "journeys"))
        assert shown == {"label": "Silo", "case": "unknown", "holdsOthers": True, **unsaid}
        assert (refused.status_code, refused.json()["code"]) == (403, "right.missing")
        assert refused.json()["params"] == {"rights": ["acquisition.see.others"]}
        assert "Silo.S01E01.mkv" in self._names(shared.folder)
        assert _acts(client) == []

    @pytest.mark.parametrize(("method", "suffix"), [("POST", "/discard"), ("DELETE", "")])
    def test_an_account_that_no_longer_sees_the_others_is_refused_at_the_acts_turn(
        self,
        v1_client: Callable[..., TestClient],
        shared: _LeftFolder,
        staging: Config,
        monkeypatch: pytest.MonkeyPatch,
        method: str,
        suffix: str,
    ) -> None:
        """The act was queued with the right; it is judged on the one the account has when it runs."""
        client = _with_rights(v1_client, _CONTROL)
        self._asked_by_me(client, monkeypatch)
        batch = TestAFolderLeftAsItIsUnderAnAct()._batch(client)
        act = client.request(method, f"/staging/media/{shared.media_id}{suffix}", json=shared.WHOLE).json()["act"]
        batch.settle(acts_module.Settlement.SUCCESS, time.time())
        shared.store.runs.save(batch)
        fewer = frozenset({Right.PIPELINE_CONTROL, Right.ACQUISITION_REQUEST})
        shared.store.roles.update_role(RoleId("role-own"), name=None, rights=fewer, now=2.0)
        held = self._names(shared.folder)

        assert _run(client, staging, act) == FAILED_EXIT

        assert self._names(shared.folder) == held
        [ended] = _acts(client)
        assert (ended["outcome"], ended["reason"]) == ("refused", "right.missing")

    def test_an_act_taken_back_sets_no_neighbour_going_that_another_act_waits_for(
        self, client: TestClient, left: _LeftFolder, staging: Config
    ) -> None:
        """The journey it names is over: the other one would file the folder before the act that waits for it."""
        TestAFolderLeftAsItIsUnderAnAct()._batch(client)
        client.post(f"/staging/media/{left.media_id}/continue")
        uid = left.runs("episode-1")
        address = f"/staging/media/{left.media_id}"
        discard = client.post(f"{address}/discard", json=left.own(2)).json()["act"]
        carrier = left.store.tunnels.get(TunnelId("episode-2"))
        assert carrier is not None
        for request in left.store.runs.open_for_tunnel(carrier.id):
            request.abandon(time.time())
            left.store.runs.save(request)
        carrier.done(1500)
        left.store.tunnels.save(carrier)
        delete = client.request("DELETE", address, json={**left.WHOLE, "journeyId": "episode-1"}).json()["act"]
        mark = kill_mark(staging.paths.data_dir, uid)
        assert mark.exists() and delete != discard

        assert client.delete(f"/acts/{discard}").status_code == 200
        assert mark.exists()

    @staticmethod
    def _asked_by_me(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
        """Make the signed-in account the asker of the journeys left on the folder, never of the stopped one."""
        me = client.get("/auth/me").json()["id"]
        build = CardReads._tunnel_card

        def card(self: CardReads, tunnel: Tunnel, *args: Any, **kwargs: Any) -> Any:
            """The card, asked for by this account unless its journey is the stopped one."""
            asker = CardRequester(AccountId(me), "Me", RequesterVia.REQUEST)
            one = build(self, tunnel, *args, **kwargs)
            return one if tunnel.id == "stopped" else dataclasses.replace(one, requesters=(asker,))

        monkeypatch.setattr(CardReads, "_tunnel_card", card)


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


def _held_twice(shelf: _Shelf, kind: str) -> tuple[Path, Path, dict[str, str], str]:
    """A medium in two folders: a film with one video in each, or a show whose first folder holds two.

    Args:
        shelf: The shelf.
        kind: ``"movie"`` or ``"show"``.

    Returns:
        The folder to keep, the other, the medium's reference and the kept folder's id.
    """
    index = shelf.index
    if kind == "movie":
        item = index.item("Ronin", tmdb="5")
        for folder in ("films/Ronin", "films/Ronin 4K"):
            index.movie_file(item, folder, name="movie.mkv")
            (shelf.root / folder).mkdir()
            (shelf.root / folder / "movie.mkv").write_bytes(b"x")
        film = {"provider": "tmdb", "providerId": "5"}
        return shelf.root / "films" / "Ronin", shelf.root / "films" / "Ronin 4K", film, "Disk1:films/Ronin"
    for folder, episodes in (("series/Show", [1, 2]), ("series/Show 4K", [1])):
        item = index.item(Path(folder).name, kind="show", tvdb="77")
        index.episodes(item, 1, episodes, folder=f"{folder}/Saison 01")
        (shelf.root / folder / "Saison 01").mkdir(parents=True)
        for number in episodes:
            (shelf.root / folder / "Saison 01" / f"s1e{number}.mkv").write_bytes(b"x")
    show = {"provider": "tvdb", "providerId": "77"}
    return shelf.root / "series" / "Show", shelf.root / "series" / "Show 4K", show, "Disk1:series/Show"


def _keep(client: TestClient, ref: dict[str, str], kind: str, keep: str) -> Any:
    """« Garder ce dossier », on the state the page shows now.

    Args:
        client: The client.
        ref: The medium.
        kind: ``"movie"`` or ``"show"``.
        keep: The folder's id.

    Returns:
        The response.
    """
    [medium] = [one for one in client.get("/library/duplicates").json() if one["kind"] == kind]
    body = {"ref": ref, "kind": kind, "keep": keep, "seen": medium["seen"]}
    return client.post("/library/duplicates/keep", json=body)


class TestAKeptFolder:
    """``keepLibraryFolder``: a film's one video is proved at once, a show's take the act's turn."""

    @pytest.mark.parametrize("sound", [True, False])
    def test_a_folder_of_several_videos_takes_its_turn_and_no_request_reads_them(
        self,
        v1_client: Callable[..., TestClient],
        test_config: Config,
        shelf: _Shelf,
        monkeypatch: pytest.MonkeyPatch,
        sound: bool,
    ) -> None:
        """Queued with nothing read; at its turn the others go, or the act says why they stayed."""
        client = v1_client(rights=_DELETE)
        kept, other, ref, folder = _held_twice(shelf, "show")
        if not sound:
            (kept / "Saison 01" / "s1e2.mkv").write_bytes(video(BROKEN, "an episode"))
        as_read(shelf)  # type: ignore[arg-type]
        read: list[Path] = []
        judge = kept_video.damage_of
        monkeypatch.setattr(kept_video, "damage_of", lambda path: read.append(path) or judge(path))

        response = _keep(client, ref, "show", folder)

        assert response.status_code == 200, response.text
        assert (response.json()["outcome"], read) == ("queued", [])
        assert other.is_dir()

        code = _run(client, test_config, response.json()["act"])

        [act] = _acts(client)
        if sound:
            assert (code, act["outcome"], other.exists(), kept.is_dir()) == (0, "done", False, True)
        else:
            assert (code, act["outcome"], act["reason"]) == (FAILED_EXIT, "refused", "library.kept_video_unsound")
            assert other.is_dir() and (kept / "Saison 01" / "s1e1.mkv").is_file()

    @pytest.mark.parametrize("sound", [True, False])
    def test_a_film_s_one_video_is_proved_in_the_request(
        self, v1_client: Callable[..., TestClient], shelf: _Shelf, sound: bool
    ) -> None:
        """Answered at once: done, or refused with its own code and the file, nothing deleted."""
        client = v1_client(rights=_DELETE)
        kept, other, ref, folder = _held_twice(shelf, "movie")
        if not sound:
            (kept / "movie.mkv").write_bytes(video(BROKEN, "a film"))
        as_read(shelf)  # type: ignore[arg-type]

        response = _keep(client, ref, "movie", folder)

        if sound:
            assert (response.status_code, response.json()["outcome"], other.exists()) == (200, "deleted", False)
        else:
            assert (response.status_code, response.json()["code"]) == (409, "library.kept_video_unsound")
            assert response.json()["params"] == {"file": "movie.mkv"}
            assert other.is_dir()
        assert _acts(client) == []
