"""Tests for `scripts/tm_secrets_backup.py`: the encrypted archive of the secrets, and its restore.

Everything is invented, under ``tmp_path``: a home folder with one file per kind of secret, and a throw-away key
pair made by the very command the operator is given, its passphrase passed instead of typed.
"""

from __future__ import annotations

import importlib.util
import shlex
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "tm_secrets_backup", Path(__file__).resolve().parents[2] / "scripts" / "tm_secrets_backup.py"
)
assert _SPEC is not None and _SPEC.loader is not None
backup = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(backup)

_PASSPHRASE = "a throw-away passphrase"
_VALUE = "planted-secret-value"

pytestmark = pytest.mark.skipif(shutil.which("openssl") is None, reason="the archive is encrypted by openssl")


@pytest.fixture(scope="module")
def pair(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A key pair made by ``KEY_COMMAND``, whole, the passphrase its only addition.

    Returns:
        The folder holding ``torrentmate-backup.key`` and ``torrentmate-backup.pem``.
    """
    folder = tmp_path_factory.mktemp("another-computer")
    make_key, sign = (shlex.split(part) for part in backup.KEY_COMMAND.split(" && "))
    subprocess.run([*make_key, "-pass", f"pass:{_PASSPHRASE}"], cwd=folder, check=True, capture_output=True)
    subprocess.run([*sign, "-passin", f"pass:{_PASSPHRASE}"], cwd=folder, check=True, capture_output=True)
    return folder


@pytest.fixture
def home(tmp_path: Path) -> Path:
    """A home folder holding a file of each kind."""
    folder = tmp_path / "home"
    files = {
        ".torrentmate/.env-prod": f"PLEX_TOKEN={_VALUE}\n",
        ".torrentmate/.env-staging": f"PLEX_TOKEN={_VALUE}-2\n",
        ".torrentmate/.env-staging.lock": "",
        ".torrentmate/secrets/service-account.json": f'{{"private_key": "{_VALUE}"}}',
        ".torrentmate/config-prod/tracker.json5": "{}",
        ".torrentmate/config-prod/.git/HEAD": "ref: refs/heads/main\n",
        ".torrentmate/data/app.cursor.key": _VALUE,
        ".torrentmate/data/library.db": "not a secret, the snapshot's",
        ".pm2/dump.pm2": "[]",
    }
    for name, text in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        path.chmod(0o600)
    return folder


def _install(home: Path, certificate: bytes) -> None:
    """Put a certificate where the backup looks for it."""
    target = home / ".torrentmate" / "backups" / "backup-recipient.pem"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(certificate)


def _run(home: Path, *args: str) -> int:
    """Run the script over an invented home folder."""
    return backup.main(["--home", str(home), *args])


def _archive(home: Path) -> Path:
    """The one archive written."""
    (archive,) = (home / ".torrentmate" / "backups" / "secrets").iterdir()
    return archive


def test_the_key_the_command_makes_is_protected_by_its_passphrase(pair: Path) -> None:
    """The private key is useless without the passphrase, and the certificate carries none of it."""
    assert b"BEGIN ENCRYPTED PRIVATE KEY" in (pair / "torrentmate-backup.key").read_bytes()
    assert b"PRIVATE" not in (pair / "torrentmate-backup.pem").read_bytes()


def test_a_backup_restores_every_file_as_it_was(
    home: Path, pair: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """End to end with a throw-away pair: archived, decrypted, compared byte for byte; no value printed."""
    _install(home, (pair / "torrentmate-backup.pem").read_bytes())
    assert _run(home, "backup") == 0
    archive = _archive(home)
    assert stat.S_IMODE(archive.stat().st_mode) == 0o600
    assert _VALUE.encode() not in archive.read_bytes()
    into = tmp_path / "restored"
    asked = ["restore", str(archive), "--key", str(pair / "torrentmate-backup.key"), "--passin", f"pass:{_PASSPHRASE}"]
    assert _run(home, *asked) == 0
    assert not into.exists()
    assert _run(home, *asked, "--into", str(into)) == 0
    restored = {path.relative_to(into).as_posix(): path for path in into.rglob("*") if path.is_file()}
    assert set(restored) == {
        ".torrentmate/.env-prod",
        ".torrentmate/.env-staging",
        ".torrentmate/secrets/service-account.json",
        ".torrentmate/config-prod/tracker.json5",
        ".torrentmate/config-prod/.git/HEAD",
        ".torrentmate/data/app.cursor.key",
        ".pm2/dump.pm2",
    }
    for name, path in restored.items():
        assert path.read_bytes() == (home / name).read_bytes()
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    printed = capsys.readouterr()
    assert _VALUE not in printed.out + printed.err


def test_nothing_plain_is_written_while_archiving(
    home: Path, pair: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """While openssl runs, the only files that hold a value are the ones being saved."""
    _install(home, (pair / "torrentmate-backup.pem").read_bytes())
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    saved = {path for path in tmp_path.rglob("*") if path.is_file()}
    seen: set[Path] = set()
    run = subprocess.run

    def spying(*args: object, **kwargs: object) -> object:
        seen.update(path for path in tmp_path.rglob("*") if path.is_file())
        return run(*args, **kwargs)  # type: ignore[call-overload]

    monkeypatch.setattr(backup.subprocess, "run", spying)
    assert _run(home, "backup") == 0
    assert seen == saved
    left = {path for path in tmp_path.rglob("*") if path.is_file()} - saved
    assert left == {_archive(home)}


@pytest.mark.parametrize("spoil", ["absent", "private", "unreadable"])
def test_no_certificate_no_archive(home: Path, pair: Path, capsys: pytest.CaptureFixture[str], spoil: str) -> None:
    """Without a certificate, or with a private key in its place, nothing is archived."""
    if spoil == "private":
        whole = (pair / "torrentmate-backup.pem").read_bytes() + (pair / "torrentmate-backup.key").read_bytes()
        _install(home, whole)
    elif spoil == "unreadable":
        _install(home, b"no certificate\n")
    assert _run(home, "backup") == 1
    assert not (home / ".torrentmate" / "backups" / "secrets").exists()
    said = capsys.readouterr().err
    assert said.startswith("REFUSED")
    assert (backup.KEY_COMMAND in said) is (spoil == "absent")


def test_a_required_file_that_is_absent_stops_the_backup(
    home: Path, pair: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An archive without production's own secrets would read as a backup and be none."""
    _install(home, (pair / "torrentmate-backup.pem").read_bytes())
    (home / ".torrentmate" / ".env-prod").unlink()
    assert _run(home, "backup") == 1
    assert ".env-prod" in capsys.readouterr().err


def test_an_altered_archive_is_refused(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A file that is not what the manifest says is never given back as the one saved."""
    plain, _ = backup.pack(home)
    assert len(list(backup._entries(plain))) == 7
    monkeypatch.setattr(backup.hashlib, "sha256", lambda content: type("D", (), {"hexdigest": lambda self: "0"})())
    with pytest.raises(backup.Refused, match="sha256"):
        list(backup._entries(plain))


def test_a_restore_never_writes_over_a_folder_in_use(home: Path, pair: Path, tmp_path: Path) -> None:
    """The live files are never overwritten: a restore goes to a new folder."""
    _install(home, (pair / "torrentmate-backup.pem").read_bytes())
    assert _run(home, "backup") == 0
    key = str(pair / "torrentmate-backup.key")
    passin = f"pass:{_PASSPHRASE}"
    assert _run(home, "restore", str(_archive(home)), "--key", key, "--passin", passin, "--into", str(home)) == 1


def test_the_listing_names_and_never_quotes(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """The list says what is present, absent, or readable by others."""
    (home / ".torrentmate" / ".env-staging").chmod(0o644)
    assert _run(home, "list") == 0
    said = capsys.readouterr().out
    assert "~/.torrentmate/.env-dev: absent" in said
    assert "~/.torrentmate/.env-staging: 1 file, readable by other accounts" in said
    assert _VALUE not in said


def test_a_file_the_client_writes_meanwhile_is_read_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Half of an old file and half of a new one would be a torrent that no longer starts."""
    for name in ("a.torrent", "a.fastresume"):
        (tmp_path / name).write_bytes(b"old")
    monkeypatch.setattr(backup.time, "sleep", lambda _s: None)
    real, written = Path.read_bytes, []

    def read(path: Path) -> bytes:
        content = real(path)
        if path.name == "a.fastresume" and not written:
            written.append(path.write_bytes(b"newer"))
            (tmp_path / "b.torrent").write_bytes(b"added")
            (tmp_path / "b.fastresume").write_bytes(b"added")
        return content

    monkeypatch.setattr(Path, "read_bytes", read)

    held, torrents, bare = backup.read_client(tmp_path)

    assert held["a.fastresume"] == b"newer"
    assert (torrents, bare) == (2, 0)


def test_a_client_that_never_stands_still_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Said, rather than archived torn."""
    (tmp_path / "a.torrent").write_bytes(b"x")
    monkeypatch.setattr(backup.time, "sleep", lambda _s: None)
    monkeypatch.setattr(backup, "_unmoved", lambda _path: None)
    with pytest.raises(backup.Refused, match="changed during"):
        backup.read_client(tmp_path)
