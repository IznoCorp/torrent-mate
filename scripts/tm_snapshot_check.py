#!/usr/bin/env python3
"""Prove that a snapshot of ``tm-data-snapshot.sh`` RESTORES, and that it covers a data folder.

Usage (the standard library only, so any ``python3`` runs it)::

    tm_snapshot_check.py                                    the newest daily snapshot
    tm_snapshot_check.py ARCHIVE                            that one, wherever it is (the weekly mirror's too)
    tm_snapshot_check.py --covers ~/.torrentmate/data       and every store of that folder is in it: production's here,
                                                            the preprod's with data-staging; once for each folder
    tm_snapshot_check.py --max-age-hours 36                 and it is no older than that

The archive is extracted into a temporary folder, deleted at the end. Then, for each file its manifest lists: size and
sha256; for each store: ``integrity_check``, ``user_version``, and the rows of every table against the manifest's
counts. The newest archive of the torrent client's state, when there is one, is compared with its digest and says how many
torrents it holds: this machine cannot decrypt it. An archive of the rotation is first compared with its sha256 in ``INDEX.tsv``. Nothing else is written, and no
live store is opened.

Exit status 0 when every line is green, 1 otherwise.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
import tarfile
import tempfile
import time
from collections.abc import Sequence
from pathlib import Path, PurePosixPath
from typing import Any

#: The suffixes the snapshot leaves out (``skipped`` in tm-data-snapshot.sh).
_LEFT_OUT = (".bak", "-wal", "-shm", ".lock", ".tmp", ".log")


def _sha256(path: Path) -> str:
    """Digest a file.

    Args:
        path: The file.

    Returns:
        Its sha256, in hexadecimal.
    """
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for block in iter(lambda: file.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def index_faults(archive: Path) -> list[str]:
    """Compare an archive of the rotation with the digest ``INDEX.tsv`` kept of it.

    Args:
        archive: The snapshot.

    Returns:
        What is wrong; empty when the digests agree or the archive lies outside a rotation.
    """
    index = archive.parent.parent / "INDEX.tsv"
    if not index.is_file():
        return []
    name = f"{archive.parent.name}/{archive.name}"
    rows = [line.split("\t") for line in index.read_text(encoding="utf-8").splitlines()]
    kept = [row[3] for row in rows if len(row) == 4 and row[1] == name]
    if not kept:
        return [f"{name} is not in {index}"]
    return [] if _sha256(archive) == kept[-1] else [f"{name} is not the file {index.name} lists (sha256 differs)"]


def _extract(archive: Path, folder: Path) -> Path:
    """Extract an archive's plain files.

    Args:
        archive: The snapshot.
        folder: An empty folder.

    Returns:
        The snapshot's own folder, inside ``folder``.

    Raises:
        ValueError: It holds a path that leaves the folder, or not one folder.
        tarfile.TarError: It is not a readable archive.
    """
    tops: set[str] = set()
    with tarfile.open(archive, mode="r:gz") as tar:
        for member in tar:
            path = PurePosixPath(member.name)
            if path.is_absolute() or ".." in path.parts:
                raise ValueError(f"it holds {member.name}")
            tops.add(path.parts[0])
            content = tar.extractfile(member) if member.isfile() else None
            if content is None:
                continue
            target = folder / path
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("wb") as file:
                for block in iter(lambda source=content: source.read(1 << 20), b""):
                    file.write(block)
    if len(tops) != 1:
        raise ValueError(f"it holds {len(tops)} folders")
    return folder / tops.pop()


def store_faults(path: Path, entry: dict[str, Any]) -> list[str]:
    """Open a restored store and compare it with its manifest entry.

    Args:
        path: The restored store.
        entry: Its entry.

    Returns:
        What is wrong.
    """
    try:
        store = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)
        try:
            integrity = store.execute("PRAGMA integrity_check").fetchone()[0]
            version = store.execute("PRAGMA user_version").fetchone()[0]
            listed = "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            names = [row[0] for row in store.execute(listed)]
            quoted = {name: '"' + name.replace('"', '""') + '"' for name in names}
            counts = {name: store.execute(f"SELECT count(*) FROM {quoted[name]}").fetchone()[0] for name in names}
        finally:
            store.close()
    except sqlite3.Error as exc:
        return [f"does not open ({exc})"]
    faults = [] if integrity == "ok" else [f"integrity_check: {str(integrity)[:120]}"]
    if version != entry["user_version"]:
        faults.append(f"user_version {version}, the manifest says {entry['user_version']}")
    faults += [
        f"table {name}: {counts.get(name, 'absent')} rows, the manifest says {entry['tables'].get(name, 'none')}"
        for name in sorted(counts.keys() | entry["tables"].keys())
        if counts.get(name) != entry["tables"].get(name)
    ]
    return faults


def restore_lines(archive: Path) -> tuple[list[tuple[bool, str]], set[str]]:
    """Restore a snapshot into a temporary folder and judge every file of it.

    Args:
        archive: The snapshot.

    Returns:
        One ``(green, text)`` a file, and the paths the snapshot holds.
    """
    with tempfile.TemporaryDirectory(prefix="tm-snapshot-check-") as temporary:
        try:
            restored = _extract(archive, Path(temporary))
            entries = json.loads((restored / "manifest.json").read_text(encoding="utf-8"))["files"]
        except (OSError, EOFError, ValueError, KeyError, tarfile.TarError) as exc:
            return [(False, f"{archive.name} does not restore: {exc}")], set()
        lines: list[tuple[bool, str]] = []
        for entry in entries:
            path = restored / entry["path"]
            if not path.is_file():
                faults = ["absent from the archive"]
            elif path.stat().st_size != entry["size"] or _sha256(path) != entry["sha256"]:
                faults = ["not the file its manifest lists"]
            else:
                faults = store_faults(path, entry) if entry["kind"] == "sqlite" else []
            said = entry["path"]
            if entry["kind"] == "sqlite":
                said += f" (user_version {entry['user_version']}, {len(entry['tables'])} tables)"
            lines += [(False, f"{entry['path']}: {fault}") for fault in faults] or [(True, f"{said} restores")]
        return lines, {entry["path"] for entry in entries}


#: Of each environment saved: its folder in the snapshot, how it is called, its three stores.
_ENVIRONMENTS = {
    "prod": ("v1", "production", ("library.db", "acquire.db", "app.db")),
    "staging": ("staging", "the preprod", ("library-staging.db", "acquire-staging.db", "app-staging.db")),
}


def environment_of(data_dir: Path) -> str:
    """Say which environment a data folder is.

    Args:
        data_dir: The data folder.

    Returns:
        What its ``.tm-environment`` names, or its own name when it holds none.
    """
    try:
        return (data_dir / ".tm-environment").read_text(encoding="utf-8").strip()
    except OSError:
        return "staging" if data_dir.name.endswith("-staging") else "prod"


def cover_lines(held: set[str], data_dir: Path) -> list[tuple[bool, str]]:
    """Judge that a snapshot holds every store and state file of an environment's data folder.

    Args:
        held: The paths the snapshot holds.
        data_dir: The data folder; its files are only listed.

    Returns:
        One ``(green, text)`` a file missing, or one green line.
    """
    environment = environment_of(data_dir)
    if environment not in _ENVIRONMENTS:
        return [(False, f"{data_dir} is the folder of « {environment} », which no snapshot holds")]
    folder, called, stores = _ENVIRONMENTS[environment]
    live = [
        path.name
        for pattern in ("*.db", "*.json")
        for path in sorted(data_dir.glob(pattern))
        if path.is_file()
        and not path.name.endswith(_LEFT_OUT)
        and not (folder == "staging" and ".before-" in path.name)
    ]
    wanted = sorted({*live, *stores})
    missing = [name for name in wanted if f"{folder}/{name}" not in held]
    lines = [(False, f"{called}: {data_dir}/{name} is not in the snapshot") for name in missing]
    return lines or [(True, f"{called}: the snapshot holds the {len(wanted)} stores and state files of {data_dir}")]


def client_lines(backups: Path, max_age_hours: float | None) -> list[tuple[bool, str]]:
    """Judge the newest archive of the torrent client's state by what can be read without the private key.

    Args:
        backups: The backups' folder.
        max_age_hours: How old it may be, ``None`` for any age.

    Returns:
        One ``(green, text)`` a fact; none when no such archive was ever made.
    """
    # By date and never by name: the name ends with a count.
    archive = max(
        (backups / "client").glob("tm-client-*.tar.gz.cms"), key=lambda path: path.stat().st_mtime, default=None
    )
    if archive is None:
        return []
    torrents = archive.name.removesuffix(".tar.gz.cms").rpartition("-")[2]
    lines = [(False, fault) for fault in index_faults(archive)]
    age = (time.time() - archive.stat().st_mtime) / 3600
    green = max_age_hours is None or age <= max_age_hours
    return [*lines, (green, f"the torrent client's state is {age:.0f} h old and holds {torrents} torrents (encrypted)")]


def main(argv: Sequence[str] | None = None) -> int:
    """Check one snapshot and print one line per file.

    Args:
        argv: The arguments, ``sys.argv[1:]`` when ``None``.

    Returns:
        0 when every line is green, 1 otherwise.
    """
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("archive", type=Path, nargs="?", help="default: the newest daily snapshot")
    parser.add_argument("--backups", type=Path, default=Path.home() / ".torrentmate" / "backups")
    parser.add_argument(
        "--covers", type=Path, action="append", default=[], help="a data folder: production's, the preprod's"
    )
    parser.add_argument("--max-age-hours", type=float)
    args = parser.parse_args(argv)
    archive = args.archive or max((args.backups / "daily").glob("tm-data-*.tar.gz"), default=None)
    if archive is None or not archive.is_file():
        print(f"✗ no snapshot at {archive or args.backups / 'daily'}")
        return 1
    lines = [(False, fault) for fault in index_faults(archive)]
    age = (time.time() - archive.stat().st_mtime) / 3600
    if args.max_age_hours is not None:
        lines.append((age <= args.max_age_hours, f"{archive.name} is {age:.0f} h old (at most {args.max_age_hours:g})"))
    restored, held = restore_lines(archive)
    lines += restored
    for folder in args.covers:
        lines += cover_lines(held, folder)
    if args.archive is None:
        lines += client_lines(args.backups, args.max_age_hours)
    print(archive)
    for green, text in lines:
        print(f"{'✓' if green else '✗'} {text}")
    return 0 if all(green for green, _ in lines) else 1


if __name__ == "__main__":
    sys.exit(main())
