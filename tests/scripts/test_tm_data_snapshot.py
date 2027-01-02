"""Tests for `scripts/tm-data-snapshot.sh` and `scripts/tm_snapshot_check.py`: a snapshot is whole, and it restores.

The two scripts run as they do on the machine, over invented data folders in ``tmp_path``; no alert leaves the test.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

_SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
_SNAPSHOT = _SCRIPTS / "tm-data-snapshot.sh"
_CHECK = _SCRIPTS / "tm_snapshot_check.py"

pytestmark = pytest.mark.skipif(
    any(shutil.which(tool) is None for tool in ("sqlite3", "shasum", "timeout", "openssl")),
    reason="the snapshot runs on these tools",
)


#: The preprod's three stores, their names carrying the environment.
_STAGING_STORES = ("library-staging.db", "acquire-staging.db", "app-staging.db")


def _store(path: Path, rows: int = 100) -> None:
    """Make an invented store in WAL mode, its rows in one table of two.

    Args:
        path: The store.
        rows: How many rows it holds.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    store = sqlite3.connect(path)
    store.execute("PRAGMA journal_mode=WAL")
    store.execute("CREATE TABLE items(id INTEGER PRIMARY KEY, v TEXT)")
    store.execute("CREATE TABLE empty_one(x)")
    store.executemany("INSERT INTO items(v) VALUES (?)", [("a",)] * rows)
    store.execute("PRAGMA user_version=7")
    store.commit()
    store.close()


class Machine:
    """An invented home folder with v0's and v1's data, and the two scripts run over it."""

    def __init__(self, root: Path) -> None:
        """Lay it out.

        Args:
            root: The test's directory.
        """
        self.home = root / "home"
        self.v0 = self.home / "v0-data"
        self.v1 = self.home / ".torrentmate" / "data"
        self.backups = self.home / ".torrentmate" / "backups"
        self.staging = self.home / ".torrentmate" / "data-staging"
        self.client = self.home / "client" / "BT_backup"
        self.log = root / "snapshot.log"
        self.alert = root / "ALERT.txt"
        for path in (self.v0 / "library.db", self.v0 / "acquire.db"):
            _store(path)
        for name in ("library.db", "acquire.db", "app.db"):
            _store(self.v1 / name)
        (self.v1 / ".tm-environment").write_text("prod\n", encoding="utf-8")
        (self.v1 / "ingested_torrents.json").write_text("{}\n", encoding="utf-8")
        (self.v1 / "acquire.db.pre-migration-3.bak").write_text("old", encoding="utf-8")

    def with_a_preprod(self) -> None:
        """Lay out the preprod's data folder, with everything that is no part of it."""
        for name in _STAGING_STORES:
            _store(self.staging / name)
        (self.staging / ".tm-environment").write_text("staging\n", encoding="utf-8")
        (self.staging / "ingested_torrents.json").write_text("{}\n", encoding="utf-8")
        _store(self.staging / "app-staging.db.before-wave-9.db")
        _store(self.staging / "library-staging.before-relink.db")
        (self.staging / "app-staging.db.pre-migration-58.bak").write_text("old", encoding="utf-8")
        _store(self.staging / "before-wave-9" / "app-staging.db")

    def held(self, name: str) -> set[str]:
        """What a daily snapshot holds.

        Args:
            name: The archive.

        Returns:
            Its files, below its own folder.
        """
        with tarfile.open(self.backups / "daily" / name) as tar:
            return {member.name.partition("/")[2] for member in tar if member.isfile()}

    def snapshot(self, *args: str, stamp: str = "20261201-023000", v0: str | None = None, **said: str) -> int:
        """Take a snapshot.

        Args:
            *args: The script's arguments.
            stamp: The date it is taken as.
            v0: What ``TM_V0_DATA`` says, v0's folder when ``None``.
            **said: Other variables of the script.

        Returns:
            The exit status.
        """
        env = {
            **os.environ,
            "HOME": str(self.home),
            "TM_V0_DATA": v0 or str(self.v0),
            "TM_STATE_DIR": str(self.home / "state"),
            "TM_LOG": str(self.log),
            "TM_ALERT_FILE": str(self.alert),
            "TM_ALERT_TELEGRAM": "0",
            "TM_NOTIFIER": "true",
            "TM_PYTHON": sys.executable,
            "TM_STAMP": stamp,
            "TM_CLIENT_STATE": str(self.client),
            **said,
        }
        return subprocess.run(["bash", str(_SNAPSHOT), *args], env=env, check=False, timeout=60).returncode

    def check(self, *args: str) -> subprocess.CompletedProcess[str]:
        """Check a snapshot.

        Args:
            *args: The script's arguments.

        Returns:
            The finished process.
        """
        command = [sys.executable, str(_CHECK), "--backups", str(self.backups), *args]
        return subprocess.run(command, capture_output=True, text=True, check=False, timeout=60)

    @property
    def dailies(self) -> list[str]:
        """The daily snapshots kept, oldest first."""
        return sorted(path.name for path in (self.backups / "daily").iterdir())


@pytest.fixture
def machine(tmp_path: Path) -> Machine:
    """An invented machine."""
    return Machine(tmp_path)


def test_a_snapshot_taken_while_a_store_is_written_restores(machine: Machine) -> None:
    """Rows still in the ``-wal``, which a plain copy would miss, come back; the check proves the restore."""
    writer = sqlite3.connect(machine.v1 / "acquire.db")
    writer.execute("PRAGMA wal_autocheckpoint=0")
    writer.executemany("INSERT INTO items(v) VALUES (?)", [("w",)] * 40)
    writer.commit()
    try:
        assert machine.snapshot() == 0, machine.log.read_text(encoding="utf-8")
    finally:
        writer.close()
    done = machine.check("--covers", str(machine.v1), "--max-age-hours", "1")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "v1/app.db (user_version 7, 2 tables) restores" in done.stdout
    (archive,) = (machine.backups / "daily").iterdir()
    with tarfile.open(archive) as tar:
        names = tar.getnames()
        manifest = tar.extractfile(f"{archive.name.removesuffix('.tar.gz')}/manifest.json")
        assert manifest is not None and b'"items": 140' in manifest.read()
    assert not [name for name in names if name.endswith((".bak", "-wal", "-shm", ".lock"))]
    assert not machine.alert.exists()


def test_the_rotation_keeps_fourteen_days_and_one_a_week(machine: Machine) -> None:
    """After sixteen days: the fourteen newest, one a week, and the labeled one for good."""
    assert machine.snapshot("--label", "before-switchover") == 0
    for day in range(1, 17):
        assert machine.snapshot(stamp=f"202612{day:02d}-023000") == 0
    assert len(machine.dailies) == 14
    assert machine.dailies[0] == "tm-data-20261203-023000.tar.gz"
    assert len(list((machine.backups / "weekly").iterdir())) == 3
    assert [path.name for path in (machine.backups / "labeled").iterdir()] == [
        "tm-data-20261201-023000-before-switchover.tar.gz"
    ]


@pytest.mark.parametrize("name", ["library.db", "acquire.db", "app.db"])
def test_a_missing_v1_store_is_an_alert_not_a_snapshot(machine: Machine, name: str) -> None:
    """Production's three stores are required: a folder that moved is never saved empty in silence."""
    (machine.v1 / name).unlink()
    assert machine.snapshot() == 1
    assert machine.dailies == []
    assert name in machine.alert.read_text(encoding="utf-8")


def test_v0_given_up_is_left_out(machine: Machine) -> None:
    """``TM_V0_DATA=none``: v1 alone, and no alert for the folder that is gone."""
    shutil.rmtree(machine.v0)
    assert machine.snapshot() == 1
    assert machine.snapshot(v0="none") == 0, machine.log.read_text(encoding="utf-8")
    assert machine.check("--covers", str(machine.v1)).returncode == 0


def test_a_corrupt_store_never_replaces_the_good_snapshot(machine: Machine) -> None:
    """The copy's ``integrity_check`` stands between a damaged store and the rotation."""
    assert machine.snapshot() == 0
    with (machine.v1 / "library.db").open("r+b") as file:
        file.seek(4096)
        file.write(b"\xff" * 4096)
    assert machine.snapshot(stamp="20261202-023000") == 1
    assert machine.dailies == ["tm-data-20261201-023000.tar.gz"]


def test_a_snapshot_that_is_not_the_one_indexed_is_red(machine: Machine) -> None:
    """A damaged archive is said, and so is one that restores but does not hold a store."""
    assert machine.snapshot() == 0
    _store(machine.v1 / "later.db")
    done = machine.check("--covers", str(machine.v1))
    assert done.returncode == 1
    assert "later.db is not in the snapshot" in done.stdout
    (archive,) = (machine.backups / "daily").iterdir()
    archive.write_bytes(archive.read_bytes()[:-200])
    done = machine.check()
    assert done.returncode == 1
    assert "sha256 differs" in done.stdout and "does not restore" in done.stdout


def test_the_check_sees_rows_that_are_missing(machine: Machine, tmp_path: Path) -> None:
    """A store whose rows are not the manifest's is red, although it opens and its bytes are the archive's."""
    import hashlib
    import json

    assert machine.snapshot() == 0
    (archive,) = (machine.backups / "daily").iterdir()
    with tarfile.open(archive) as tar:
        tar.extractall(tmp_path / "x", filter="data")
    (folder,) = (tmp_path / "x").iterdir()
    store = sqlite3.connect(folder / "v1" / "app.db")
    store.execute("DELETE FROM items WHERE id > 90")
    store.commit()
    store.close()
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    content = (folder / "v1" / "app.db").read_bytes()
    for entry in manifest["files"]:
        if entry["path"] == "v1/app.db":
            entry.update(size=len(content), sha256=hashlib.sha256(content).hexdigest())
    (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    forged = tmp_path / "forged.tar.gz"
    with tarfile.open(forged, "w:gz") as tar:
        tar.add(folder, arcname=folder.name)
    done = machine.check(str(forged))
    assert done.returncode == 1
    assert "table items: 90 rows, the manifest says 100" in done.stdout


def test_the_secrets_archive_needs_the_certificate(machine: Machine, tmp_path: Path) -> None:
    """No certificate: said in the log, no alert, no archive. With one: written, indexed, and readable by its key."""
    torrentmate = machine.home / ".torrentmate"
    for name in (".env-prod", "secrets/fcm.json", "config-prod/paths.json5"):
        (torrentmate / name).parent.mkdir(exist_ok=True)
        (torrentmate / name).write_text("planted-secret-value\n", encoding="utf-8")
    assert machine.snapshot() == 0
    assert "secrets: SKIPPED" in machine.log.read_text(encoding="utf-8")
    key, certificate = tmp_path / "key.pem", machine.backups / "backup-recipient.pem"
    command = ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=t", "-days", "2"]
    subprocess.run([*command, "-keyout", str(key), "-out", str(certificate)], check=True, capture_output=True)
    assert machine.snapshot("--secrets", stamp="20261202-023000") == 0, machine.log.read_text(encoding="utf-8")
    (archive,) = (machine.backups / "secrets").iterdir()
    assert archive.name in (machine.backups / "INDEX.tsv").read_text(encoding="utf-8")
    restore = [sys.executable, str(_SCRIPTS / "tm_secrets_backup.py"), "restore", str(archive), "--key", str(key)]
    done = subprocess.run(restore, capture_output=True, text=True, check=False)
    assert done.returncode == 0 and ".torrentmate/.env-prod" in done.stdout, done.stderr
    assert "planted" not in machine.log.read_text(encoding="utf-8")


def test_the_preprod_is_saved_with_production(machine: Machine) -> None:
    """Its stores and its state files, and none of the copies kept beside them; the check says it in words."""
    machine.with_a_preprod()
    assert machine.snapshot() == 0, machine.log.read_text(encoding="utf-8")
    held = {path for path in machine.held(machine.dailies[0]) if path.startswith("staging/")}
    wanted = (*_STAGING_STORES, "ingested_torrents.json", ".tm-environment")
    assert held == {f"staging/{name}" for name in wanted}
    done = machine.check("--covers", str(machine.v1), "--covers", str(machine.staging))
    assert done.returncode == 0, done.stdout
    assert "✓ staging/app-staging.db (user_version 7, 2 tables) restores" in done.stdout
    assert "✓ production: the snapshot holds the 4 stores and state files" in done.stdout
    assert "✓ the preprod: the snapshot holds the 4 stores and state files" in done.stdout


@pytest.mark.parametrize("store", _STAGING_STORES)
@pytest.mark.parametrize("harm", ["missing", "corrupt"])
def test_a_preprod_that_cannot_be_saved_never_holds_production_back(machine: Machine, store: str, harm: str) -> None:
    """Production's snapshot is rotated in without it, nothing half saved, and the alert names the preprod."""
    machine.with_a_preprod()
    if harm == "missing":
        (machine.staging / store).unlink()
    else:
        with (machine.staging / store).open("r+b") as file:
            file.seek(4096)
            file.write(b"\xff" * 4096)
    assert machine.snapshot() == 1
    held = machine.held(machine.dailies[0])
    assert {"v1/library.db", "v1/acquire.db", "v1/app.db", "v0/library.db"} <= held
    assert not [path for path in held if path.startswith("staging/")]
    told = machine.alert.read_text(encoding="utf-8")
    assert "the PREPROD is not in this snapshot" in told and store in told
    assert "NOT rotated in" not in told
    assert machine.check("--covers", str(machine.v1)).returncode == 0
    done = machine.check("--covers", str(machine.staging))
    assert done.returncode == 1
    assert f"✗ the preprod: {machine.staging}/" in done.stdout


def test_production_s_failure_is_told_as_its_own(machine: Machine) -> None:
    """The preprod is whole, and the alert does not speak of it."""
    machine.with_a_preprod()
    (machine.v1 / "app.db").unlink()
    assert machine.snapshot() == 1
    assert machine.dailies == []
    told = machine.alert.read_text(encoding="utf-8")
    assert "v1: required store app.db missing" in told and "PREPROD" not in told


@pytest.mark.parametrize("left_out", [True, False])
def test_a_machine_without_a_preprod_is_no_alert(machine: Machine, left_out: bool) -> None:
    """Its folder gone, or given up by ``TM_STAGING_DATA=none``: the log says it."""
    if left_out:
        machine.with_a_preprod()
    assert machine.snapshot(**({"TM_STAGING_DATA": "none"} if left_out else {})) == 0
    assert not machine.alert.exists()
    assert not [path for path in machine.held(machine.dailies[0]) if path.startswith("staging/")]
    assert f"staging: {'left out' if left_out else 'SKIPPED'}" in machine.log.read_text(encoding="utf-8")


def test_the_check_refuses_a_folder_no_snapshot_holds(machine: Machine, tmp_path: Path) -> None:
    """Dev's data is not saved: the check does not answer for it."""
    dev = tmp_path / "data-dev"
    dev.mkdir()
    (dev / ".tm-environment").write_text("dev\n", encoding="utf-8")
    assert machine.snapshot() == 0
    done = machine.check("--covers", str(dev))
    assert done.returncode == 1
    assert "« dev », which no snapshot holds" in done.stdout


def _client(folder: Path, torrents: int) -> None:
    """Make an invented torrent client's state.

    Args:
        folder: Its ``BT_backup``.
        torrents: How many torrents it holds.
    """
    folder.mkdir(parents=True, exist_ok=True)
    for n in range(torrents):
        (folder / f"{n:040x}.torrent").write_bytes(b"d8:announce30:https://planted.example/secrete")
        (folder / f"{n:040x}.fastresume").write_bytes(b"d4:save5:/xxxxe")
    (folder / "queue").write_text("one\n", encoding="utf-8")


@pytest.fixture
def sealed(machine: Machine, tmp_path: Path) -> Path:
    """Give the machine the public certificate, and answer the private key made with it."""
    machine.backups.mkdir(parents=True, exist_ok=True)
    key = tmp_path / "private.pem"
    command = ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=t", "-days", "2"]
    certificate = machine.backups / "backup-recipient.pem"
    subprocess.run([*command, "-keyout", str(key), "-out", str(certificate)], check=True, capture_output=True)
    for name in (".env-prod", "secrets/fcm.json", "config-prod/paths.json5"):
        (machine.home / ".torrentmate" / name).parent.mkdir(exist_ok=True)
        (machine.home / ".torrentmate" / name).write_text("{}\n", encoding="utf-8")
    return key


def test_the_torrent_client_s_state_is_kept_encrypted(machine: Machine, sealed: Path, tmp_path: Path) -> None:
    """Every night, nothing of it in plain nor in the log, and it comes back whole with the private key."""
    _client(machine.client, 3)
    (machine.client / "notes.txt").write_text("not the client's", encoding="utf-8")

    assert machine.snapshot() == 0, machine.log.read_text(encoding="utf-8")

    (archive,) = (machine.backups / "client").iterdir()
    assert archive.name == "tm-client-20261201-023000-3.tar.gz.cms"
    assert b"planted" not in archive.read_bytes()
    with tarfile.open(next((machine.backups / "daily").iterdir())) as plain:
        assert not [
            name for name in plain.getnames() if "torrent" in name.rpartition("/")[2] and "ingested" not in name
        ]
    log = machine.log.read_text(encoding="utf-8")
    assert "3 torrents" in log and f"{0:040x}" not in log and "planted" not in log
    assert "holds 3 torrents (encrypted)" in machine.check("--max-age-hours", "1").stdout
    restore = [sys.executable, str(_SCRIPTS / "tm_secrets_backup.py"), "restore", str(archive), "--key", str(sealed)]
    done = subprocess.run(
        [*restore, "--into", str(tmp_path / "back")], capture_output=True, text=True, check=False, timeout=60
    )
    assert done.returncode == 0, done.stderr
    assert f"{0:040x}" not in done.stdout
    back = tmp_path / "back" / "BT_backup"
    assert {one.name: one.read_bytes() for one in back.iterdir()} == {
        one.name: one.read_bytes() for one in machine.client.iterdir() if one.name != "notes.txt"
    }


def test_a_machine_with_no_torrent_client_is_no_alert(machine: Machine, sealed: Path) -> None:
    """Said in the log, and the night is a good one."""
    assert machine.snapshot() == 0
    assert "client: SKIPPED" in machine.log.read_text(encoding="utf-8")
    assert not (machine.backups / "client").exists()


def test_a_client_emptied_overnight_never_takes_the_place_of_the_good_archives(machine: Machine, sealed: Path) -> None:
    """An alert, and the earlier archive stays; the stores are saved all the same."""
    _client(machine.client, 2)
    assert machine.snapshot() == 0
    for one in machine.client.iterdir():
        one.unlink()

    assert machine.snapshot(stamp="20261202-023000") == 1

    assert "holds no torrent" in machine.alert.read_text(encoding="utf-8")
    assert [one.name for one in (machine.backups / "client").iterdir()] == ["tm-client-20261201-023000-2.tar.gz.cms"]
    assert len(machine.dailies) == 2


def test_a_torrent_without_its_resume_file_is_said(machine: Machine, sealed: Path) -> None:
    """Where its files are would be lost: kept all the same, and told."""
    _client(machine.client, 2)
    (machine.client / f"{1:040x}.fastresume").unlink()

    assert machine.snapshot() == 1

    assert "2 torrents, 1 without" in machine.alert.read_text(encoding="utf-8")
    assert len(list((machine.backups / "client").iterdir())) == 1


def test_fourteen_nights_of_the_client_are_kept(machine: Machine, sealed: Path) -> None:
    """Whatever the count its name ends with."""
    for night in range(1, 17):
        _client(machine.client, 9 + night % 3)
        assert machine.snapshot(stamp=f"202612{night:02d}-023000") == 0
    kept = sorted(one.name for one in (machine.backups / "client").iterdir())
    assert len(kept) == 14 and kept[0].startswith("tm-client-20261203-")
