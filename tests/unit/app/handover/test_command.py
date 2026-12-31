"""The command: what it refuses, and that a dry run, a run and a check go through it."""

from __future__ import annotations

from pathlib import Path

import pytest

from personalscraper.app.handover import carry
from personalscraper.conf.models.config import Config
from scripts import switchover_handover as command
from tests.unit.app.handover.world import CUT, World, build, film

FILM = '{"tvdb_id": null, "tmdb_id": 202, "imdb_id": null}'


@pytest.fixture
def world(tmp_path: Path, test_config: Config, monkeypatch: pytest.MonkeyPatch) -> World:
    """The two environments, wired where the command reads them."""
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "prod")
    monkeypatch.setattr(carry, "filesystem_type", lambda _path: "apfs")  # the operator's disks, on any machine
    world = build(tmp_path, test_config)
    folder = film(world.pre_disk, "Sight (2021)", 202)
    world.follow(3, "Sight", FILM, kind="movie", removed=True)
    world.filed("bbbb2222", folder, 3)
    world.index()
    monkeypatch.setattr(command, "load_preprod", lambda _folder: world.preprod)
    monkeypatch.setattr(command, "load_config", lambda: world.prod.config)
    monkeypatch.setattr(command, "check_environment", lambda _config: None)
    monkeypatch.setattr(command.StorePaths, "of", staticmethod(lambda _config: world.prod.stores))
    monkeypatch.setattr(command, "build_client", lambda *_args: world.client)
    monkeypatch.setattr(command, "PlexClient", lambda *_args: world.plex)
    return world


def test_dry_run_then_apply_then_verify(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    """The dry run files nothing; the run files; the check holds."""
    from datetime import datetime

    since = ["--since", datetime.fromtimestamp(CUT).isoformat()]
    folder = world.pre_disk / "cat_movies" / "Sight (2021)"

    assert command.main(since) == 0
    assert folder.is_dir()
    assert "nothing was written" in capsys.readouterr().out

    assert command.main([*since, "--apply"]) == 0
    assert not folder.exists()

    assert command.main([*since, "--verify"]) == 0
    assert "the handover holds" in capsys.readouterr().out


def test_refused_outside_production(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """Run as the preprod, it does nothing."""
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "staging")

    assert command.main(["--since", "3", "--apply"]) == 1
    assert (world.pre_disk / "cat_movies" / "Sight (2021)").is_dir()


def test_apply_refused_while_a_supervisor_runs(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    """The preprod's supervisor holding its lease stops the run before any write."""
    import os
    import socket
    import time

    world.sql(
        world.preprod,
        "app",
        "INSERT INTO run_lease (id, holder_pid, holder_host, taken_at, renewed_at, expires_at)"
        " VALUES (1, ?, ?, ?, ?, ?)",
        os.getpid(),
        socket.gethostname(),
        time.time(),
        time.time(),
        time.time() + 3600,
    )

    assert command.main(["--since", "3", "--apply"]) == 1
    assert "supervisor" in capsys.readouterr().err.lower()
    assert (world.pre_disk / "cat_movies" / "Sight (2021)").is_dir()
    assert not (world.prod.config.paths.data_dir / "handover.json").exists()
