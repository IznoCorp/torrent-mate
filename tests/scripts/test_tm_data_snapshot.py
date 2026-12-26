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
        self.log = root / "snapshot.log"
        self.alert = root / "ALERT.txt"
        for path in (self.v0 / "library.db", self.v0 / "acquire.db"):
            _store(path)
        for name in ("library.db", "acquire.db", "app.db"):
            _store(self.v1 / name)
        (self.v1 / ".tm-environment").write_text("prod\n", encoding="utf-8")
        (self.v1 / "ingested_torrents.json").write_text("{}\n", encoding="utf-8")
        (self.v1 / "acquire.db.pre-migration-3.bak").write_text("old", encoding="utf-8")

    def snapshot(self, *args: str, stamp: str = "20261201-023000", v0: str | None = None) -> int:
        """Take a snapshot.

        Args:
            *args: The script's arguments.
            stamp: The date it is taken as.
            v0: What ``TM_V0_DATA`` says, v0's folder when ``None``.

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
