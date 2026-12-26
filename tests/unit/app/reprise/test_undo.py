"""``--undo``: v1 as a run of the reprise found it, whatever that run wrote."""

from __future__ import annotations

import json
import os
import socket
import sqlite3
import stat
import time
from contextlib import closing
from pathlib import Path

import pytest

from personalscraper.acquire.store import build_acquire_store
from personalscraper.app.reprise import write as write_module
from personalscraper.app.reprise.aside import undo_reprise
from personalscraper.app.reprise.refusals import Refusal, RepriseRefused
from personalscraper.app.reprise.write import apply_reprise, rehearse_reprise
from personalscraper.app.store.store import build_app_store
from personalscraper.app.supervisor.supervisor import pid_alive
from personalscraper.cli import app as cli_app
from personalscraper.ingest.tracker import tracker_file
from tests.conftest import make_cli_runner
from tests.unit.app.reprise.conftest import World


def _dump(store: Path) -> list[str]:
    """Everything a store holds.

    Args:
        store: The store.

    Returns:
        Its schema and rows as SQL.
    """
    with closing(sqlite3.connect(store)) as conn:
        return list(conn.iterdump())


def _stores(world: World) -> dict[str, object]:
    """Everything v1 holds.

    Args:
        world: The world.

    Returns:
        Each store's dump, and the ingest tracker.
    """
    assert world.config.acquire.db_path is not None
    stores = (world.config.acquire.db_path, world.index.db, world.config.app_db_path)
    tracker = tracker_file(world.config.paths.data_dir)
    return {
        **{store.name: _dump(store) if store.is_file() else None for store in stores},
        "tracker": json.loads(tracker.read_text(encoding="utf-8")) if tracker.is_file() else {},
    }


def test_undo_puts_back_what_the_run_found(filled: World) -> None:
    """What v1 held before (here a line of its own and a torrent) stays; what was carried goes."""
    build_acquire_store(filled.config.acquire).close()
    assert filled.config.acquire.db_path is not None
    with closing(sqlite3.connect(filled.config.acquire.db_path, isolation_level=None)) as conn:
        conn.execute("INSERT INTO cross_seed_history (source_hash, tracker, searched_at) VALUES ('ff01', 'own', 1.0)")
    tracker_file(filled.config.paths.data_dir).write_text('{"ff01": {"name": "Own", "date": null}}', encoding="utf-8")
    before = _stores(filled)

    plan = apply_reprise(filled.config, filled.v0.root)
    assert plan.aside is not None
    assert stat.S_IMODE(plan.aside.stat().st_mode) == 0o700
    assert _stores(filled) != before

    undo_reprise(filled.config, plan.aside)

    assert _stores(filled) == before


def test_undo_removes_a_store_the_run_made_and_the_reprise_runs_again(filled: World) -> None:
    """A first run on an environment with no acquire.db is undone to none, and can be done over."""
    before = _stores(filled)
    assert before["acquire.db"] is None
    first = apply_reprise(filled.config, filled.v0.root)
    assert first.aside is not None

    undo_reprise(filled.config, first.aside)

    assert _stores(filled) == before
    assert apply_reprise(filled.config, filled.v0.root).lines == first.lines


def test_undo_answers_a_run_cut_in_the_middle(filled: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """The stores are set aside before the first write: a run that never said its folder left it."""
    before = _stores(filled)

    def cut(*_: object) -> None:
        """The process dies once a line is written."""
        raise KeyboardInterrupt

    write_line = write_module._write_line
    written = iter((write_line, write_line, cut))
    monkeypatch.setattr(write_module, "_write_line", lambda *args: next(written)(*args))
    with pytest.raises(KeyboardInterrupt):
        apply_reprise(filled.config, filled.v0.root)
    (aside,) = filled.config.paths.data_dir.glob("reprise-before-*")

    undo_reprise(filled.config, aside)

    assert _stores(filled) == before


def test_a_dry_run_sets_nothing_aside(filled: World) -> None:
    """It writes no store of v1's: there is nothing to put back."""
    assert rehearse_reprise(filled.config, filled.v0.root).aside is None
    assert not list(filled.config.paths.data_dir.glob("*reprise-*"))


def test_undo_refuses_another_folder_and_a_running_supervisor(filled: World, tmp_path: Path) -> None:
    """v1 working writes the stores it would lose; a folder no run made is not a state of v1."""
    plan = apply_reprise(filled.config, filled.v0.root)
    assert plan.aside is not None
    with pytest.raises(RepriseRefused) as other:
        undo_reprise(filled.config, tmp_path)
    assert other.value.code is Refusal.NOT_SET_ASIDE

    app = build_app_store(filled.config)
    app.lease.claim(os.getpid(), socket.gethostname(), time.time(), 60.0, pid_alive)
    app.close()
    after = _stores(filled)
    with pytest.raises(RepriseRefused) as running:
        undo_reprise(filled.config, plan.aside)
    assert running.value.code is Refusal.SUPERVISOR_RUNNING
    assert _stores(filled) == after


def test_the_command_says_the_folder_and_undoes_from_it(filled: World) -> None:
    """The folder printed by ``--apply`` is the one ``--undo`` takes."""
    before = _stores(filled)
    source = ["reprise", "--from", str(filled.v0.root)]
    applied = make_cli_runner().invoke(cli_app, [*source, "--apply"])
    (aside,) = filled.config.paths.data_dir.glob("reprise-before-*")
    assert aside.name in applied.output.replace("\n", "")

    undone = make_cli_runner().invoke(cli_app, [*source, "--undo", str(aside)])

    assert undone.exit_code == 0, undone.output
    assert _stores(filled) == before
