#!/usr/bin/env python3
"""Archive the secrets this project needs, encrypted to the operator's PUBLIC certificate.

Usage, from any folder (the standard library and ``openssl`` only, so any ``python3`` runs it)::

    tm_secrets_backup.py list                               what is saved, by name: present or absent
    tm_secrets_backup.py key-command                        the command that makes the key pair
    tm_secrets_backup.py backup [--out DIR]                 write tm-secrets-<stamp>.tar.gz.cms
    tm_secrets_backup.py client-backup --folder DIR --out DIR   the torrent client's own state, encrypted the same way
    tm_secrets_backup.py restore ARCHIVE --key KEY          decrypt and check, writing nothing
    tm_secrets_backup.py restore ARCHIVE --key KEY --into DIR    and write the files under DIR

The machine holds only the certificate. The private key is made and kept elsewhere, so whoever takes this
machine or its backup disk reads nothing, and a machine that is lost does not take the key with it.

- ``backup`` refuses with no certificate, with one that is unreadable, and with a file holding a private key.
- The archive is made in memory and piped to ``openssl``: no plain copy ever reaches a disk.
- It begins with ``MANIFEST.json``: each file's path under the home folder, its mode, size and sha256.
  ``restore`` checks every file against it, and refuses an archive that does not match.
- Names only are printed, never a value; of the torrent client's state, counts only.
- ``client-backup`` takes what the client needs to seed again: one ``.torrent`` and one ``.fastresume`` a torrent, and
  its queue. They hold private announce addresses. The client runs meanwhile and is only read: a file that changes
  while it is read is taken again. The archive's name ends with how many torrents it holds, which a machine without
  the private key can then say: ``tm-client-<stamp>-<torrents>.tar.gz.cms``.

Exit status 0, or 1 with one line saying why; ``client-backup`` ends with 3 when its archive is written and torrents in
it have no ``.fastresume``, which says where their files are.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import time
from collections.abc import Iterator, Sequence
from pathlib import Path, PurePosixPath
from typing import NamedTuple

#: The command that makes the key pair, run by the operator on ANOTHER computer. It asks for the
#: passphrase twice, then once more to sign the certificate.
KEY_COMMAND = (
    "openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:4096 -aes-256-cbc -out torrentmate-backup.key"
    ' && openssl req -x509 -new -sha256 -days 7300 -subj "/CN=TorrentMate backup"'
    " -key torrentmate-backup.key -out torrentmate-backup.pem"
)

MANIFEST = "MANIFEST.json"

#: The folder the torrent client's state is archived under, whatever its own is called.
CLIENT_FOLDER = "BT_backup"

#: How many times the client's folder is read before it is said to move too much.
CLIENT_TRIES = 5


class Source(NamedTuple):
    """One thing to save.

    Attributes:
        pattern: A file, a folder or a glob, under the home folder.
        why: What it is.
        required: The backup refuses without it.
    """

    pattern: str
    why: str
    required: bool = False


#: Everything this project cannot be put back without, and that no repository holds. ``~/.torrentmate/data*``
#: is the snapshot's (``tm-data-snapshot.sh``), save the keys beside the stores, which it leaves here.
SOURCES = (
    Source(".torrentmate/.env-prod", "production's secrets file", required=True),
    Source(".torrentmate/.env-staging", "the preprod's secrets file"),
    Source(".torrentmate/.env-dev", "dev's secrets file"),
    Source(".torrentmate/.env", "the previous version's secrets file, which the torrent client's watchdog reads too"),
    Source("deploy/torrentmate/.env", "the previous version's own secrets file"),
    Source("dev/PersonalScraper/.env", "the development checkout's secrets file"),
    Source(".torrentmate/secrets", "the push channel's service account", required=True),
    Source(".torrentmate/config-prod", "production's overlay, with its history", required=True),
    Source(".torrentmate/config-staging", "the preprod's overlay, with its history"),
    Source(".torrentmate/config-dev", "dev's overlay, with its history"),
    Source(".torrentmate/config", "the previous version's overlay, with its history"),
    Source(".torrentmate/data/*.key", "production's cursor and request keys"),
    Source(".torrentmate/data-staging/*.key", "the preprod's cursor and request keys"),
    Source(".torrentmate/data-dev/*.key", "dev's cursor and request keys"),
    Source(".pm2/dump.pm2", "PM2's declarations: every app, its command and its environment"),
)


class Refused(Exception):
    """The run stops. The message names files, never a value."""


def files_of(home: Path, source: Source) -> list[Path]:
    """List the files one source names.

    Args:
        home: The home folder.
        source: What to save.

    Returns:
        Its files, sorted; empty when it is absent. A folder gives everything under it, ``.git`` included.
    """
    found: set[Path] = set()
    for hit in home.glob(source.pattern):
        inside = hit.rglob("*") if hit.is_dir() else [hit]
        found.update(path for path in inside if path.is_file() and path.suffix != ".lock")
    return sorted(found)


def check_recipient(recipient: Path, openssl: str) -> None:
    """Refuse anything but a readable public certificate.

    Args:
        recipient: The certificate.
        openssl: The openssl binary.

    Raises:
        Refused: It is absent, unreadable, or holds a private key.
    """
    if not recipient.is_file():
        raise Refused(
            f"no public certificate at {recipient}: nothing is archived. The operator makes the key pair on "
            f"another computer with:\n  {KEY_COMMAND}\nand only torrentmate-backup.pem comes here, under that name."
        )
    if b"PRIVATE KEY" in recipient.read_bytes():
        raise Refused(f"{recipient} holds a PRIVATE key: remove it from this machine, only the certificate comes here")
    read = subprocess.run([openssl, "x509", "-in", str(recipient), "-noout"], capture_output=True, check=False)
    if read.returncode != 0:
        raise Refused(f"{recipient} is not a readable certificate")


def pack(home: Path) -> tuple[bytes, list[str]]:
    """Make the plain archive, in memory.

    Args:
        home: The home folder.

    Returns:
        The ``.tar.gz`` and the paths it holds, under the home folder.

    Raises:
        Refused: A required source is absent, or a file cannot be read.
    """
    missing = [source.pattern for source in SOURCES if source.required and not files_of(home, source)]
    if missing:
        raise Refused(f"absent and required: {', '.join(missing)}")
    held: list[tuple[str, int, bytes]] = []
    for source in SOURCES:
        for path in files_of(home, source):
            name = path.relative_to(home).as_posix()
            try:
                held.append((name, path.stat().st_mode & 0o777, path.read_bytes()))
            except OSError as exc:
                raise Refused(f"{name} cannot be read: {exc.strerror}") from exc
    return _tar(held), [name for name, _, _ in held]


def _tar(held: Sequence[tuple[str, int, bytes]]) -> bytes:
    """Make a plain archive, in memory, its manifest first.

    Args:
        held: Each file's path in it, its mode and its content.

    Returns:
        The ``.tar.gz``.
    """
    manifest = {
        "created": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "files": [
            {"path": name, "mode": mode, "size": len(content), "sha256": hashlib.sha256(content).hexdigest()}
            for name, mode, content in held
        ],
    }
    listed = json.dumps(manifest, indent=1).encode("utf-8")
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name, mode, content in [(MANIFEST, 0o600, listed), *held]:
            entry = tarfile.TarInfo(name)
            entry.size, entry.mode, entry.mtime = len(content), mode, int(time.time())
            tar.addfile(entry, io.BytesIO(content))
    return buffer.getvalue()


def _unmoved(path: Path) -> bytes | None:
    """Read a file another program may be writing.

    Args:
        path: The file.

    Returns:
        Its content; ``None`` when it changed or went meanwhile.

    Raises:
        Refused: It is there and cannot be read. Its name is not said: it is a torrent's.
    """
    try:
        before = path.stat()
        content = path.read_bytes()
        after = path.stat()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise Refused(f"a file of the torrent client's folder cannot be read: {exc.strerror}") from exc
    same = (before.st_ino, before.st_mtime_ns, before.st_size) == (after.st_ino, after.st_mtime_ns, after.st_size)
    return content if same and len(content) == after.st_size else None


def read_client(folder: Path) -> tuple[dict[str, bytes], int, int]:
    """Read the torrent client's state while it runs.

    Args:
        folder: The client's ``BT_backup``.

    Returns:
        Each file's content by its name, how many torrents there are, and how many of them lack their ``.fastresume``.

    Raises:
        Refused: The folder cannot be listed, holds no torrent, or never stood still long enough to be read.
    """

    def listed() -> set[str]:
        try:
            return {
                path.name
                for path in folder.iterdir()
                if path.is_file() and (path.suffix in {".torrent", ".fastresume"} or path.name == "queue")
            }
        except OSError as exc:
            raise Refused(f"the torrent client's folder cannot be listed: {exc.strerror}") from exc

    held: dict[str, bytes] = {}
    for attempt in range(CLIENT_TRIES):
        if attempt:
            time.sleep(1)
        names = listed()
        held = {name: content for name, content in held.items() if name in names}
        for name in sorted(names - held.keys()):
            content = _unmoved(folder / name)
            if content is not None:
                held[name] = content
        if held.keys() == names == listed():
            break
    else:
        raise Refused(f"the torrent client's folder changed during each of {CLIENT_TRIES} readings")
    torrents = {name.removesuffix(".torrent") for name in held if name.endswith(".torrent")}
    if not torrents:
        raise Refused("the torrent client's folder holds no torrent: nothing is archived over the earlier ones")
    return held, len(torrents), sum(f"{one}.fastresume" not in held for one in torrents)


def write_client_backup(folder: Path, recipient: Path, out: Path, openssl: str, stamp: str) -> tuple[Path, int, int]:
    """Write one encrypted archive of the torrent client's state.

    Args:
        folder: The client's ``BT_backup``, only read.
        recipient: The operator's public certificate.
        out: The folder the archive goes in, made if absent.
        openssl: The openssl binary.
        stamp: The archive's date, in its name.

    Returns:
        The archive, how many torrents it holds, and how many of them lack their ``.fastresume``.

    Raises:
        Refused: The certificate, the reading or the encryption fails. Nothing is written then.
    """
    check_recipient(recipient, openssl)
    held, torrents, bare = read_client(folder)
    plain = _tar([(f"{CLIENT_FOLDER}/{name}", 0o600, content) for name, content in sorted(held.items())])
    archive = out / f"tm-client-{stamp}-{torrents}.tar.gz.cms"
    _seal(plain, recipient, archive, openssl)
    return archive, torrents, bare


def write_backup(home: Path, recipient: Path, out: Path, openssl: str, stamp: str) -> tuple[Path, list[str]]:
    """Write one encrypted archive.

    Args:
        home: The home folder.
        recipient: The operator's public certificate.
        out: The folder the archive goes in, made if absent.
        openssl: The openssl binary.
        stamp: The archive's date, in its name.

    Returns:
        The archive, and the paths it holds.

    Raises:
        Refused: The certificate, a source or the encryption fails. Nothing is written then.
    """
    check_recipient(recipient, openssl)
    plain, names = pack(home)
    archive = out / f"tm-secrets-{stamp}.tar.gz.cms"
    _seal(plain, recipient, archive, openssl)
    return archive, names


def _seal(plain: bytes, recipient: Path, archive: Path, openssl: str) -> None:
    """Encrypt a plain archive held in memory, and write it whole or not at all.

    Args:
        plain: The ``.tar.gz``.
        recipient: The operator's public certificate.
        archive: The file to write, its folder made if absent.
        openssl: The openssl binary.

    Raises:
        Refused: The encryption fails. Nothing is written then.
    """
    # AES-256, its key sealed to the certificate's; DER is openssl's own binary form of the message.
    command = [openssl, "cms", "-encrypt", "-binary", "-aes256", "-outform", "DER", str(recipient)]
    done = subprocess.run(command, input=plain, capture_output=True, check=False)
    if done.returncode != 0 or len(done.stdout) < len(plain):
        raise Refused("openssl did not encrypt the archive; nothing is written")
    archive.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    draft = archive.with_name(archive.name + ".tmp")
    descriptor = os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "wb") as file:
        file.write(done.stdout)
        file.flush()
        os.fsync(file.fileno())
    os.replace(draft, archive)


def _entries(plain: bytes) -> Iterator[tuple[str, int, bytes]]:
    """Read a decrypted archive, each file checked against its manifest.

    Args:
        plain: The ``.tar.gz``.

    Yields:
        Each file's path under the home folder, its mode and its content.

    Raises:
        Refused: It is no archive of this script, or a file is missing, added, changed or misplaced.
    """
    try:
        with tarfile.open(fileobj=io.BytesIO(plain), mode="r:gz") as tar:
            content = {member.name: tar.extractfile(member) for member in tar.getmembers()}
            held = {name: file.read() for name, file in content.items() if file is not None}
        wanted = {entry["path"]: entry for entry in json.loads(held.pop(MANIFEST))["files"]}
    except (tarfile.TarError, OSError, EOFError, KeyError, ValueError) as exc:
        raise Refused(f"not an archive of this script ({type(exc).__name__})") from exc
    if wanted.keys() != held.keys():
        raise Refused(f"the archive and its manifest differ on: {', '.join(sorted(wanted.keys() ^ held.keys()))}")
    for name, entry in wanted.items():
        path = PurePosixPath(name)
        if path.is_absolute() or ".." in path.parts:
            raise Refused(f"the archive holds a path outside the home folder: {name}")
        if hashlib.sha256(held[name]).hexdigest() != entry["sha256"]:
            raise Refused(f"{name} is not what was saved (sha256 differs)")
    for name, entry in wanted.items():
        yield name, int(entry["mode"]), held[name]


def restore(archive: Path, key: Path, into: Path | None, openssl: str, passin: str | None) -> list[str]:
    """Decrypt an archive, check it whole, and write its files when asked.

    Args:
        archive: The encrypted archive.
        key: The operator's private key; openssl asks for its passphrase itself.
        into: The folder to write under, absent or empty; ``None`` checks only.
        openssl: The openssl binary.
        passin: Where openssl reads the passphrase instead (its ``-passin``), ``None`` for the terminal.

    Returns:
        The paths the archive holds.

    Raises:
        Refused: Anything is wrong. Nothing is written then.
    """
    if into is not None and into.exists() and (not into.is_dir() or any(into.iterdir())):
        raise Refused(f"{into} exists and is not empty: give a new folder")
    command = [openssl, "cms", "-decrypt", "-binary", "-inform", "DER", "-in", str(archive), "-inkey", str(key)]
    if passin is not None:
        command += ["-passin", passin]
    # openssl's own words reach the terminal: the passphrase's question among them.
    done = subprocess.run(command, stdout=subprocess.PIPE, check=False)
    if done.returncode != 0:
        raise Refused(f"openssl did not decrypt {archive} with {key}")
    entries = list(_entries(done.stdout))
    if into is not None:
        into.mkdir(mode=0o700, parents=True, exist_ok=True)
        into.chmod(0o700)
        for name, mode, content in entries:
            path = into / name
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            # Whatever its mode was, a restored file is its owner's alone to write and read.
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode & 0o700)
            with os.fdopen(descriptor, "wb") as file:
                file.write(content)
    return [name for name, _, _ in entries]


def _listing(home: Path) -> None:
    """Print what is saved, by name.

    Args:
        home: The home folder.
    """
    for source in SOURCES:
        files = files_of(home, source)
        state = f"{len(files)} file{'s' if len(files) > 1 else ''}" if files else "absent"
        if files and not (home / source.pattern).is_dir() and any(path.stat().st_mode & 0o077 for path in files):
            state += ", readable by other accounts (chmod 600)"
        print(f"~/{source.pattern}: {state} — {source.why}{' (required)' if source.required else ''}")


def main(argv: Sequence[str] | None = None) -> int:
    """Run one of the commands.

    Args:
        argv: The arguments, ``sys.argv[1:]`` when ``None``.

    Returns:
        0, 1 when the run was refused, or 3 when the client's archive is written with torrents that lack their
        ``.fastresume``.
    """
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--home", type=Path, default=Path.home(), help="the home folder (a test's own)")
    parser.add_argument("--openssl", default=shutil.which("openssl") or "openssl")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="what is saved, by name")
    commands.add_parser("key-command", help="the command that makes the key pair, on another computer")
    backup = commands.add_parser("backup", help="write one encrypted archive")
    backup.add_argument("--recipient", type=Path, help="default: ~/.torrentmate/backups/backup-recipient.pem")
    backup.add_argument("--out", type=Path, help="default: ~/.torrentmate/backups/secrets")
    backup.add_argument("--stamp", default=time.strftime("%Y%m%d-%H%M%S"))
    client = commands.add_parser("client-backup", help="write one encrypted archive of the torrent client's state")
    client.add_argument("--folder", type=Path, required=True, help="the client's BT_backup")
    client.add_argument("--recipient", type=Path, help="default: ~/.torrentmate/backups/backup-recipient.pem")
    client.add_argument("--out", type=Path, help="default: ~/.torrentmate/backups/client")
    client.add_argument("--stamp", default=time.strftime("%Y%m%d-%H%M%S"))
    back = commands.add_parser("restore", help="decrypt and check an archive, and write its files with --into")
    back.add_argument("archive", type=Path)
    back.add_argument("--key", type=Path, required=True, help="the private key")
    back.add_argument("--into", type=Path, help="an absent or empty folder")
    back.add_argument("--passin", help="openssl's -passin, instead of typing the passphrase")
    args = parser.parse_args(argv)
    backups = args.home / ".torrentmate" / "backups"
    try:
        if args.command == "list":
            _listing(args.home)
        elif args.command == "key-command":
            print(KEY_COMMAND)
        elif args.command == "backup":
            recipient = args.recipient or backups / "backup-recipient.pem"
            archive, names = write_backup(
                args.home, recipient, args.out or backups / "secrets", args.openssl, args.stamp
            )
            print(f"{archive} ({len(names)} files)")
        elif args.command == "client-backup":
            recipient = args.recipient or backups / "backup-recipient.pem"
            archive, torrents, bare = write_client_backup(
                args.folder, recipient, args.out or backups / "client", args.openssl, args.stamp
            )
            print(f"{archive.name} ({torrents} torrents, {bare} without their .fastresume)")
            return 3 if bare else 0
        else:
            names = restore(args.archive, args.key, args.into, args.openssl, args.passin)
            torrents = sum(name.startswith(f"{CLIENT_FOLDER}/") and name.endswith(".torrent") for name in names)
            print(f"{torrents} torrents" if torrents else "\n".join(names))
            done = "checked, nothing written" if args.into is None else f"checked and written under {args.into}"
            print(f"{len(names)} files {done}")
    except Refused as refused:
        print(f"REFUSED: {refused}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
