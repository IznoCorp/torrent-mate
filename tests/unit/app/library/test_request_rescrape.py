"""Rescrape by medium: one medium, named by a provider id, asked through the run queue."""

from __future__ import annotations

import errno
import os
import socket
import sqlite3
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from personalscraper.app.composition import _build_library_services
from personalscraper.app.errors import AppForbidden, AppNotFound, RefusalCode
from personalscraper.app.library.identity import Provider
from personalscraper.app.library.rescrape import LibraryRescrape, RescrapeAccepted
from personalscraper.app.maintenance.registry import REGISTRY
from personalscraper.app.supervisor.model import RequestState, RunKind
from personalscraper.conf.models.config import Config
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.sqlite import _fs_probe
from personalscraper.indexer.library_view import LibraryIndex
from tests.unit.app.library.world import World

_RUNNER_PID = 4242


@pytest.fixture(autouse=True)
def no_process(monkeypatch: pytest.MonkeyPatch) -> list[tuple[object, ...]]:
    """Forbid every process spawn: a rescrape is asked, never started by the asker.

    Args:
        monkeypatch: Pytest's monkeypatch.

    Returns:
        The spawns attempted (the tests assert it stays empty).
    """
    calls: list[tuple[object, ...]] = []
    # THE STORE'S ONE MOUNT PROBE (``mount``, macOS only, cached per process) is no rescrape's spawn: it is
    # taken before spawns are refused, or this file run alone fails on the first store it opens.
    _fs_probe._run_mount()

    def refuse(*args: object, **kwargs: object) -> None:
        """Record the attempt and fail it."""
        calls.append(args)
        raise AssertionError("a rescrape request must not spawn a process")

    monkeypatch.setattr(subprocess, "Popen", refuse)
    return calls


def _asked(world: World) -> list[tuple[int, RequestState, str]]:
    """Read the queue: every rescrape request, oldest first.

    Args:
        world: The test world.

    Returns:
        ``(item_id, state, uid)`` per request.
    """
    view = world.runs.queue_view()
    requests = [*([view.running] if view.running else []), *view.queued]
    return [(r.options.item_id, r.state, r.uid) for r in requests if r.kind is RunKind.RESCRAPE]


def _runs(app_db: Path) -> list[tuple[str, str]]:
    """Read the maintenance runs reserved in ``app.db`` (the run history's home).

    Args:
        app_db: ``app.db``.

    Returns:
        ``(run_uid, command)`` per row.
    """
    if not app_db.exists():
        return []
    with sqlite3.connect(app_db) as conn:
        return conn.execute("SELECT run_uid, command FROM pipeline_run WHERE kind='maintenance'").fetchall()


def test_a_held_movie_is_queued_for_rescrape(world: World, no_process: list[tuple[object, ...]]) -> None:
    """One request is queued for the holding row; nothing is spawned nor reserved in ``app.db``."""
    movie = world.index.item("Heat", tmdb="949", imdb="tt0113277")
    world.index.movie_file(movie, "films/Heat")

    accepted = world.rescrape.request_rescrape(world.actor, MediaRef(tmdb_id=949))

    assert (accepted.provider, accepted.provider_id, accepted.queued) == (Provider.TMDB, "949", False)
    assert _asked(world) == [(movie, RequestState.QUEUED, accepted.run_uid)]
    assert no_process == []
    assert _runs(world.data_dir / "app.db") == []


def test_a_show_is_rescraped_by_its_tvdb_id(world: World) -> None:
    """A show is addressed by its TVDB id and answered under it."""
    show = world.index.item("Holes", kind="show", tvdb="81189", tmdb="1396")
    world.index.episodes(show, 1, [1, 2])

    accepted = world.rescrape.request_rescrape(world.actor, MediaRef(tvdb_id=81189))

    assert (accepted.provider, accepted.provider_id) == (Provider.TVDB, "81189")
    assert [item for item, _state, _uid in _asked(world)] == [show]


def test_an_unknown_id_is_not_found_and_nothing_is_queued(world: World) -> None:
    """No row holds the id: 404 ``media.not_found``, no request."""
    with pytest.raises(AppNotFound) as refused:
        world.rescrape.request_rescrape(world.actor, MediaRef(tmdb_id=1))

    assert refused.value.code is RefusalCode.MEDIA_NOT_FOUND
    assert _asked(world) == []


def test_a_kind_the_library_does_not_hold_under_that_id_is_not_found(world: World) -> None:
    """The library holds a film at ``tmdb/949``: a rescrape asked of the show of that number is refused."""
    movie = world.index.item("Heat", tmdb="949")
    world.index.movie_file(movie, "films/Heat")

    with pytest.raises(AppNotFound) as refused:
        world.rescrape.request_rescrape(world.actor, MediaRef(tmdb_id=949), "show")

    assert refused.value.code is RefusalCode.MEDIA_NOT_FOUND
    assert _asked(world) == []
    accepted = world.rescrape.request_rescrape(world.actor, MediaRef(tmdb_id=949), "movie")
    assert [item for item, _state, _uid in _asked(world)] == [movie]
    assert accepted.run_uid is not None


def test_an_ask_is_said_queued_only_when_something_else_is_in_its_way(world: World) -> None:
    """Alone in the queue it is not « en file »; behind another medium's request, running or waiting, it is."""
    for title, tmdb in (("Heat", "949"), ("Alien", "348"), ("Ran", "11645")):
        world.index.movie_file(world.index.item(title, tmdb=tmdb), f"films/{title}")

    alone = world.rescrape.request_rescrape(world.actor, MediaRef(tmdb_id=949))
    behind_a_waiting_one = world.rescrape.request_rescrape(world.actor, MediaRef(tmdb_id=348))
    first = world.runs.request(alone.run_uid)
    assert first is not None
    first.admit(_RUNNER_PID, 1_001.0)
    assert world.app_store.runs.save(first)
    behind_a_running_one = world.rescrape.request_rescrape(world.actor, MediaRef(tmdb_id=11645))

    assert (alone.queued, behind_a_waiting_one.queued, behind_a_running_one.queued) == (False, True, True)


@pytest.mark.parametrize("held_by", ["pause", "no_supervisor", "command"])
def test_an_ask_nothing_will_start_yet_is_said_queued(world: World, held_by: str) -> None:
    """Paused, with no supervisor, or under a hand command: alone in the queue, it was said asked of the providers."""
    world.index.movie_file(world.index.item("Heat", tmdb="949"), "films/Heat")
    if held_by == "pause":
        (world.data_dir / "pipeline.pause").touch()
    else:
        assert world.app_store.lease.release(os.getpid(), socket.gethostname())
    if held_by == "command":
        world.app_store.lease.claim(
            _RUNNER_PID, "elsewhere", time.time(), 600.0, lambda _pid: True, holder_kind="command", holder_command="run"
        )

    assert world.rescrape.request_rescrape(world.actor, MediaRef(tmdb_id=949)).queued is True


def test_holders_without_live_files_are_not_found(world: World) -> None:
    """Rows hold the id but none has a live file (a tombstone, a 0-file phantom): 404, no request."""
    gone = world.index.item("Gone", tmdb="7")
    world.index.movie_file(gone, "films/Gone", deleted=True)
    world.index.item("Gone", tmdb="7", year=2021)

    with pytest.raises(AppNotFound) as refused:
        world.rescrape.request_rescrape(world.actor, MediaRef(tmdb_id=7))

    assert refused.value.code is RefusalCode.MEDIA_NOT_FOUND
    assert _asked(world) == []


def test_of_two_rows_only_the_one_with_live_files_is_rescraped(world: World) -> None:
    """A duplicate whose second row is a 0-file phantom rescrapes the row holding the files."""
    world.index.item("Friends", kind="show", tvdb="79168", year=1994)
    held = world.index.item("Friends [UNCUT]", kind="show", tvdb="79168", year=1994)
    world.index.episodes(held, 1, [1])

    accepted = world.rescrape.request_rescrape(world.actor, MediaRef(tvdb_id=79168))

    assert _asked(world) == [(held, RequestState.QUEUED, accepted.run_uid)]


def test_two_rows_with_live_files_are_both_queued(world: World) -> None:
    """Both rows hold files: one request each; the answer names the lowest row's request."""
    first = world.index.item("Friends", kind="show", tvdb="79168", year=1994)
    world.index.episodes(first, 1, [1], folder="series/Friends/Saison 01")
    second = world.index.item("Friends [UNCUT]", kind="show", tvdb="79168", year=1994)
    world.index.episodes(second, 1, [1], folder="series/Friends UNCUT/Saison 01")

    accepted = world.rescrape.request_rescrape(world.actor, MediaRef(tvdb_id=79168))

    asked = _asked(world)
    assert sorted(item for item, _state, _uid in asked) == sorted([first, second])
    assert accepted.run_uid == next(uid for item, _state, uid in asked if item == min(first, second))


def test_a_tmdb_id_held_by_a_film_and_a_show_rescrapes_the_film(world: World) -> None:
    """TMDB's movie and TV id spaces are distinct: a TMDB id names its movie holders first."""
    film = world.index.item("Film", tmdb="500")
    world.index.movie_file(film, "films/Film")
    show = world.index.item("Show", kind="show", tmdb="500")
    world.index.episodes(show, 1, [1])

    world.rescrape.request_rescrape(world.actor, MediaRef(tmdb_id=500))

    assert [item for item, _state, _uid in _asked(world)] == [film]


def test_a_second_ask_joins_the_waiting_request(world: World) -> None:
    """The same medium asked twice: the second is answered by the first's request, nothing more is queued."""
    movie = world.index.item("Heat", tmdb="949")
    world.index.movie_file(movie, "films/Heat")

    first = world.rescrape.request_rescrape(world.actor, MediaRef(tmdb_id=949))
    second = world.rescrape.request_rescrape(world.actor, MediaRef(tmdb_id=949))

    assert second == first
    assert len(_asked(world)) == 1


def test_a_rescrape_already_running_is_joined_and_not_queued(world: World) -> None:
    """The row's rescrape already runs: the ask is accepted on that request, ``queued`` is false."""
    movie = world.index.item("Heat", tmdb="949")
    world.index.movie_file(movie, "films/Heat")
    waiting = world.rescrape.request_rescrape(world.actor, MediaRef(tmdb_id=949))
    request = world.runs.request(waiting.run_uid)
    assert request is not None
    request.admit(_RUNNER_PID, 1_001.0)
    assert world.app_store.runs.save(request)

    accepted = world.rescrape.request_rescrape(world.actor, MediaRef(tmdb_id=949))

    assert accepted == RescrapeAccepted(
        provider=Provider.TMDB, provider_id="949", queued=False, run_uid=waiting.run_uid
    )
    assert len(_asked(world)) == 1


def test_the_per_medium_action_is_a_write_without_dry_run() -> None:
    """The action the service launches: a live write, one required integer item id."""
    (action,) = [a for a in REGISTRY if a.id == "library-rescrape-item"]

    assert (action.risk, action.dry_run, action.category) == ("write", "unsupported", "analyze")
    assert [(o.name, o.type, o.required) for o in action.options] == [("item_id", "int", True)]


# ── Row 718: a rescrape the sandbox guard would refuse is refused at the ask, for its own reason ──


def _tree(root: Path) -> dict[str, bytes | None]:
    """Every entry under *root*, byte for byte: a file's bytes, ``None`` for a directory.

    Args:
        root: The folder read.

    Returns:
        ``{path below root: bytes or None}``.
    """
    return {
        str(path.relative_to(root)): None if path.is_dir() else path.read_bytes() for path in sorted(root.rglob("*"))
    }


def _shelved(world: World, title: str, tmdb: str) -> tuple[int, Path]:
    """A film held on disk 1, mounted at a real folder, its media folder holding a video and its NFO.

    Args:
        world: The test world.
        title: The film's title and folder name.
        tmdb: Its TMDB id.

    Returns:
        The row id and the media folder.
    """
    root = world.data_dir / "Disk1" / "medias"
    world.index.mount(1, root)
    movie = world.index.item(title, tmdb=tmdb)
    world.index.movie_file(movie, f"films/{title}")
    folder = root / "films" / title
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "movie.mkv").write_bytes(b"video")
    (folder / "movie.nfo").write_bytes(b"<movie/>")
    return movie, folder


def _sandbox(world: World, monkeypatch: pytest.MonkeyPatch, own: Path, environment: str = "staging") -> LibraryRescrape:
    """The rescrape as a sandbox whose one marked, mounted root is *own*.

    Args:
        world: The test world.
        monkeypatch: Pytest's monkeypatch.
        own: The sandbox's own root, marked here.
        environment: ``staging`` or ``dev``.

    Returns:
        A rescrape service over the world's index and queue, configured with that root.
    """
    from personalscraper.conf import sandbox_guard
    from personalscraper.conf.environment import Environment

    own.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("PERSONALSCRAPER_ENV", environment)
    monkeypatch.setattr(sandbox_guard, "is_mounted", lambda path: True)
    (own / sandbox_guard.root_marker(Environment(environment))).write_bytes(b"")
    config = SimpleNamespace(
        disks=[SimpleNamespace(path=own)], paths=SimpleNamespace(staging_dir=own), torrent=SimpleNamespace(clients={})
    )
    return LibraryRescrape(index=LibraryIndex(world.index.path), runs=world.runs, config=config)  # type: ignore[arg-type]


@pytest.mark.parametrize("environment", ["staging", "dev"])
def test_a_medium_inside_the_sandbox_roots_is_queued(
    world: World, monkeypatch: pytest.MonkeyPatch, environment: str
) -> None:
    """Its folder lies under the sandbox's own marked root: the ask is queued as in prod."""
    movie, _ = _shelved(world, "Invented Film (2031)", "9101")
    rescrape = _sandbox(world, monkeypatch, world.data_dir / "Disk1" / "medias", environment)

    accepted = rescrape.request_rescrape(world.actor, MediaRef(tmdb_id=9101))

    assert _asked(world) == [(movie, RequestState.QUEUED, accepted.run_uid)]


@pytest.mark.parametrize("environment", ["staging", "dev"])
def test_a_medium_outside_the_sandbox_roots_is_refused_with_its_reason_and_nothing_moves(
    world: World, monkeypatch: pytest.MonkeyPatch, environment: str
) -> None:
    """Its folder lies outside every root (prod's copied library): 403 ``media.outside_sandbox``, nothing asked."""
    _, folder = _shelved(world, "Invented Film (2031)", "9101")
    rescrape = _sandbox(world, monkeypatch, world.data_dir / "SandboxDisk", environment)
    before = _tree(world.data_dir / "Disk1")

    with pytest.raises(AppForbidden) as refused:
        rescrape.request_rescrape(world.actor, MediaRef(tmdb_id=9101))

    assert refused.value.code is RefusalCode.MEDIA_OUTSIDE_SANDBOX
    assert refused.value.params == {"provider": "tmdb", "providerId": "9101"}
    assert _asked(world) == []
    assert _runs(world.data_dir / "app.db") == []
    assert _tree(world.data_dir / "Disk1") == before
    assert (folder / "movie.nfo").read_bytes() == b"<movie/>"


def test_one_row_outside_the_roots_refuses_the_whole_ask(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """A duplicate whose second row lies outside the roots: refused whole, no row of it asked."""
    _shelved(world, "Invented Film (2031)", "9101")
    other = world.index.item("Invented Film (2031) [Copy]", tmdb="9101")
    world.index.movie_file(other, "films/Invented Film Copy", disk=2)
    elsewhere = world.data_dir / "Disk2"
    (elsewhere / "films" / "Invented Film Copy").mkdir(parents=True)
    world.index.mount(2, elsewhere)
    rescrape = _sandbox(world, monkeypatch, world.data_dir / "Disk1" / "medias")

    with pytest.raises(AppForbidden) as refused:
        rescrape.request_rescrape(world.actor, MediaRef(tmdb_id=9101))

    assert refused.value.code is RefusalCode.MEDIA_OUTSIDE_SANDBOX
    assert _asked(world) == []


def test_a_sandbox_without_its_config_refuses(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """A sandbox that was not handed its configuration cannot know its roots: refused, nothing asked."""
    _shelved(world, "Invented Film (2031)", "9101")
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "staging")
    rescrape = LibraryRescrape(index=LibraryIndex(world.index.path), runs=world.runs)

    with pytest.raises(AppForbidden) as refused:
        rescrape.request_rescrape(world.actor, MediaRef(tmdb_id=9101))

    assert refused.value.code is RefusalCode.MEDIA_OUTSIDE_SANDBOX
    assert _asked(world) == []


def test_an_os_error_judging_the_folder_is_never_read_as_the_sandbox_refusal(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The guard cannot read the folder: the error rises as it is, never ``media.outside_sandbox``; nothing asked."""
    from personalscraper.app.library import rescrape as rescrape_module

    _shelved(world, "Invented Film (2031)", "9101")
    rescrape = _sandbox(world, monkeypatch, world.data_dir / "Disk1" / "medias")

    def unreadable(_config: object, path: Path, *_args: object) -> None:
        raise PermissionError(errno.EACCES, "Permission denied", str(path))

    monkeypatch.setattr(rescrape_module, "assert_within_sandbox", unreadable)

    with pytest.raises(PermissionError):
        rescrape.request_rescrape(world.actor, MediaRef(tmdb_id=9101))

    assert _asked(world) == []


def test_the_composition_hands_the_rescrape_its_config(test_config: Config) -> None:
    """The composition root gives the rescrape the environment's config: without it, a sandbox refuses every ask."""
    services = _build_library_services(
        test_config,
        providers=MagicMock(),
        plex=None,
        runs=MagicMock(),
        event_bus=EventBus(),
        app_store=MagicMock(),
        owed=MagicMock(),
        on_its_way=MagicMock(),
    )
    assert services[3]._config is test_config
