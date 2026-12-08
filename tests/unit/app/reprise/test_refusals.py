"""The reprise refuses to start: v0 running, v1 supervising, no owner, an index not ready, a wrong folder."""

from __future__ import annotations

import os
import socket
import sqlite3
import time
from pathlib import Path

import pytest

from personalscraper.app.reprise.plan import End, Table, plan_reprise
from personalscraper.app.reprise.refusals import Refusal, RepriseRefused
from personalscraper.app.store.store import build_app_store
from personalscraper.app.supervisor.supervisor import pid_alive
from personalscraper.cli import app as cli_app
from personalscraper.conf.models.config import Config
from personalscraper.indexer.merkle import DiskMountStatus
from tests.conftest import make_cli_runner
from tests.unit.app.reprise.conftest import World
from tests.unit.app.reprise.world import (
    V0,
    V1Index,
    external_ids,
    link_owner,
    mark_environment,
    media_ref,
)


def _refusal(config: Config, source: Path) -> Refusal:
    """The refusal a start meets.

    Args:
        config: v1's configuration.
        source: v0's data folder.

    Returns:
        The refusal's code; the test fails when none is raised.
    """
    with pytest.raises(RepriseRefused) as caught:
        plan_reprise(config, source)
    return caught.value.code


def test_a_ready_world_is_not_refused(ready: World) -> None:
    """The control: nothing refuses the world every other test breaks."""
    assert plan_reprise(ready.config, ready.v0.root).lines == ()


def test_a_process_holds_v0s_pipeline_lock(ready: World) -> None:
    """A live pid in v0's ``pipeline.lock``; a dead one refuses nothing."""
    lock = ready.v0.root / "pipeline.lock"
    lock.write_text(str(os.getpid()), encoding="utf-8")
    assert _refusal(ready.config, ready.v0.root) is Refusal.PIPELINE_RUNNING

    lock.write_text("999999999", encoding="utf-8")
    plan_reprise(ready.config, ready.v0.root)
    assert lock.read_text(encoding="utf-8") == "999999999"


def test_v1s_supervisor_holds_its_lease(ready: World) -> None:
    """A live lease of a live holder."""
    store = build_app_store(ready.config)
    store.lease.claim(os.getpid(), socket.gethostname(), time.time(), 60.0, pid_alive)
    store.close()

    assert _refusal(ready.config, ready.v0.root) is Refusal.SUPERVISOR_RUNNING


def test_no_account_is_the_plex_servers_owner(tmp_path: Path, test_config: Config) -> None:
    """The owner has not signed in yet: nobody to give the lines to, and no account is created."""
    mark_environment(test_config)
    V1Index(test_config).movie("Film", external_ids(tmdb=1))
    v0 = V0(tmp_path / "v0")

    assert _refusal(test_config, v0.root) is Refusal.NO_OWNER


def test_two_accounts_are_the_plex_servers_owner(ready: World) -> None:
    """Which one cannot be told: refused, never picked."""
    link_owner(ready.config, "account-former", plex_id=2)

    assert _refusal(ready.config, ready.v0.root) is Refusal.SEVERAL_OWNERS


def test_an_empty_index(tmp_path: Path, test_config: Config) -> None:
    """No live file: every ownership answer would be « no »."""
    mark_environment(test_config)
    link_owner(test_config)
    v0 = V0(tmp_path / "v0")
    assert _refusal(test_config, v0.root) is Refusal.INDEX_EMPTY

    V1Index(test_config)
    assert _refusal(test_config, v0.root) is Refusal.INDEX_EMPTY


def test_less_than_99_percent_of_the_live_files_linked(ready: World) -> None:
    """One unlinked file in four refuses; one in a hundred does not."""
    ready.index.file(None)
    assert _refusal(ready.config, ready.v0.root) is Refusal.INDEX_NOT_LINKED

    for _ in range(95):
        ready.index.file(1)
    plan_reprise(ready.config, ready.v0.root)


def test_a_scanned_index_is_refused_until_it_is_linked(
    tmp_path: Path, test_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A full scan writes the files, not their link to the titles: the link makes them owned."""
    # A temporary folder is no volume: it has no identity to read, nor a root to write one on.
    monkeypatch.setattr("personalscraper.indexer.merkle.bootstrap_disk_identity", lambda path: f"uuid-{path.name}")
    monkeypatch.setattr(
        "personalscraper.indexer.merkle.verify_disk_mounted", lambda disk: DiskMountStatus.MOUNTED_AND_VERIFIED
    )
    for disk in test_config.disks:
        disk.path.mkdir(parents=True, exist_ok=True)
    mark_environment(test_config)
    link_owner(test_config)
    folder = test_config.disks[0].path / test_config.category("movies").folder_name / "Invented Film (2020)"
    folder.mkdir(parents=True)
    (folder / "Invented Film (2020).mkv").write_bytes(b"x" * 1024)
    (folder / "Invented Film.nfo").write_text(
        '<movie><title>Invented Film</title><year>2020</year><uniqueid type="tmdb">4242</uniqueid></movie>',
        encoding="utf-8",
    )
    v0 = V0(tmp_path / "v0")
    follow = v0.follow("Invented Film", media_ref(tmdb=4242), kind="movie")
    v0.wanted(follow, media_ref(tmdb=4242), status="done", kind="movie", season=None, episode=None)
    runner = make_cli_runner()

    scan = runner.invoke(cli_app, ["library-index", "--mode", "full", "--no-budget"])
    assert scan.exit_code == 0, scan.output
    assert _refusal(test_config, v0.root) is Refusal.INDEX_NOT_LINKED

    link = runner.invoke(cli_app, ["library-relink", "--apply"])
    assert link.exit_code == 0, link.output
    plan = plan_reprise(test_config, v0.root)
    assert [line.end for line in plan.lines if line.table is Table.WANTED] == [End.LEFT]


@pytest.mark.parametrize("marker", [None, "staging", "nonsense"])
def test_the_data_folder_does_not_name_the_environment(ready: World, marker: str | None) -> None:
    """Unmarked (v0's own folder is), marked for another environment, or unreadable."""
    path = ready.config.paths.data_dir / ".tm-environment"
    if marker is None:
        path.unlink()
    else:
        path.write_text(marker, encoding="utf-8")

    assert _refusal(ready.config, ready.v0.root) is Refusal.WRONG_ENVIRONMENT


@pytest.mark.parametrize(("acquire", "library"), [(23, 16), (24, 15), (25, 16), (24, 17)])
def test_another_schema_number(tmp_path: Path, ready: World, acquire: int, library: int) -> None:
    """v0's stores are read at the numbers the reprise knows, and no other; nothing is migrated."""
    other = V0(tmp_path / "other", acquire_schema=acquire, library_schema=library)
    before = (other.acquire.read_bytes(), other.library.read_bytes())

    with pytest.raises(RepriseRefused) as caught:
        plan_reprise(ready.config, other.root)

    assert caught.value.code is Refusal.SOURCE_SCHEMA
    assert caught.value.params["known"] == (24 if acquire != 24 else 16)
    assert (other.acquire.read_bytes(), other.library.read_bytes()) == before


@pytest.mark.parametrize("name", ["acquire.db", "library.db", "ingested_torrents.json"])
def test_a_missing_v0_file(ready: World, name: str) -> None:
    """A file absent is not an empty one: without the ingest tracker every torrent would arrive again."""
    (ready.v0.root / name).unlink()

    assert _refusal(ready.config, ready.v0.root) is Refusal.SOURCE_MISSING
    assert not (ready.v0.root / name).exists()


@pytest.mark.parametrize("name", ["acquire.db", "ingested_torrents.json"])
def test_an_unreadable_v0_file(ready: World, name: str) -> None:
    """A file that cannot be read stops the run."""
    (ready.v0.root / name).write_text("not a store", encoding="utf-8")

    assert _refusal(ready.config, ready.v0.root) is Refusal.SOURCE_UNREADABLE


def test_a_v0_store_another_process_is_writing(ready: World) -> None:
    """A locked store is refused, never read past its writer."""
    writer = sqlite3.connect(ready.v0.acquire, isolation_level=None)
    writer.execute("PRAGMA locking_mode=EXCLUSIVE")
    writer.execute("BEGIN EXCLUSIVE")
    try:
        assert _refusal(ready.config, ready.v0.root) is Refusal.SOURCE_UNREADABLE
    finally:
        writer.close()
