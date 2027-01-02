#!/usr/bin/env python3
"""Coherence of the staging area and of the library: what the stores say against what stands on the disks.

The equivalent, past the arrival, of ``check-acquisition-coherence.py``. It opens ``library.db`` and ``app.db``
READ-ONLY, lists folders, and writes nothing anywhere. One line per anomaly, ``[RULE] title: explanation``.

The library:

- FILE_GONE              — a live file of the library that is not on its disk, one line per folder.
- ITEM_WITHOUT_FILE      — a sheet of the library with no live file (warning).
- ITEM_WITHOUT_IDENTITY  — a sheet with no provider id: nothing can match it to a follow or to Plex (warning).
- IDENTITY_TWICE         — one provider id under two sheets of the same kind: one medium counted twice.
- DISK_NOT_READ          — a disk that is not mounted: nothing is said of its files (info, never counted).

The staging area and its journeys:

- JOURNEY_FOLDER_GONE    — a journey on its way whose staged folder is not there: no step can move it.
- FILED_FOLDER_GONE      — a journey waiting for its Plex check whose filed folder is not on its disk.
- FILED_NOT_IN_LIBRARY   — a folder a journey filed, on its disk, that no live file of the library stands in:
  the medium was filed and no screen shows it.
- FOLDER_WITHOUT_JOURNEY — a staged folder unchanged for a day that no journey carries nor holds and no question
  asks about: nothing will file it (warning).
- QUESTION_FOLDER_GONE   — a pending identification of a folder that is not there.

Severity: ``error`` and ``warning`` are counted, ``info`` is printed and never counted. Exit code: the number of
counted anomalies, capped at 255; 0 = coherent; 2 with a message when a store cannot be found.

Usage:
    python scripts/check-library-coherence.py          # human-readable
    python scripts/check-library-coherence.py --json   # JSON anomaly dump
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import time
import unicodedata
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field

_MARKERS = {"error": "❌", "warning": "⚠️", "info": "ℹ️"}

#: A folder that arrived less than this ago waits for the pass that opens its journey: it is no anomaly yet.
_UNCLAIMED_AFTER_S = 24 * 3600

#: The states of a journey still on its rungs (``app/tunnels/model.py``).
_ON_ITS_WAY = ("queued", "running", "blocked")


@dataclass
class Anomaly:
    """One incoherence between a store and the disks.

    Attributes:
        rule: The rule's tag.
        title: The medium, or the disk, it is about.
        explanation: What is wrong, in one line.
        severity: ``error``, ``warning`` or ``info``.
        counted: Whether it counts in the exit code: every severity but ``info``.
    """

    rule: str
    title: str
    explanation: str
    severity: str = "error"
    counted: bool = field(init=False, default=True)

    def __post_init__(self) -> None:
        """Derive :attr:`counted` from the severity."""
        self.counted = self.severity != "info"

    def line(self) -> str:
        """The anomaly as one line.

        Returns:
            ``[RULE] title: explanation``.
        """
        return f"[{self.rule}] {self.title}: {self.explanation}"


def _nfc(path: str) -> str:
    """A path in the one form both stores and the disks are compared in.

    Args:
        path: The path.

    Returns:
        It, NFC, with no trailing slash.
    """
    return unicodedata.normalize("NFC", path).rstrip("/")


def _names_in(folder: str) -> set[str] | None:
    """The names a folder holds.

    Args:
        folder: The folder.

    Returns:
        Them, NFC; an empty set when the folder is not there, ``None`` when it cannot be read (unknown is not
        absent).
    """
    try:
        return {unicodedata.normalize("NFC", name) for name in os.listdir(folder)}
    except (FileNotFoundError, NotADirectoryError):
        return set()
    except OSError:
        return None


def _library_anomalies(library: sqlite3.Connection, mounts: dict[int, str]) -> tuple[list[Anomaly], set[str]]:
    """Check the library's files and sheets.

    Args:
        library: ``library.db``.
        mounts: The mounted disks' roots, by disk id.

    Returns:
        The anomalies, and every folder a live file stands in (NFC), mounted disks only.
    """
    found: list[Anomaly] = []
    folders: dict[str, list[str]] = {}
    for disk_id, rel_path, filename in library.execute(
        "SELECT p.disk_id, p.rel_path, f.filename FROM media_file f JOIN path p ON p.id = f.path_id "
        "WHERE f.deleted_at IS NULL ORDER BY p.disk_id, p.rel_path, f.filename"
    ):
        if disk_id in mounts:
            folders.setdefault(_nfc(os.path.join(mounts[disk_id], rel_path)), []).append(filename)
    for folder, files in folders.items():
        names = _names_in(folder)
        gone = [] if names is None else [one for one in files if unicodedata.normalize("NFC", one) not in names]
        if gone:
            found.append(
                Anomaly(
                    "FILE_GONE",
                    os.path.basename(folder),
                    f"{len(gone)} of {len(files)} file(s) the library holds in {folder} are not on the disk "
                    f"(first: {gone[0]})",
                )
            )
    held_items = {
        row[0]
        for row in library.execute(
            "SELECT DISTINCT COALESCE(r.item_id, s.item_id) FROM media_file f "
            "JOIN media_release r ON r.id = f.release_id LEFT JOIN episode e ON e.id = r.episode_id "
            "LEFT JOIN season s ON s.id = e.season_id WHERE f.deleted_at IS NULL"
        )
    }
    holders: dict[tuple[str, str, str], list[tuple[int, str]]] = {}
    for item_id, kind, title, year, ids_json in library.execute(
        "SELECT id, kind, title, year, external_ids_json FROM media_item ORDER BY id"
    ):
        name = f"{title} ({year})" if year else title
        if item_id not in held_items:
            found.append(
                Anomaly("ITEM_WITHOUT_FILE", name, f"{kind} sheet #{item_id} has no live file", severity="warning")
            )
        ids = _provider_ids(ids_json)
        if not ids:
            found.append(
                Anomaly(
                    "ITEM_WITHOUT_IDENTITY", name, f"{kind} sheet #{item_id} has no provider id", severity="warning"
                )
            )
        for provider, value in ids.items():
            holders.setdefault((kind, provider, value), []).append((item_id, name))
    # One pair of sheets is one anomaly, whatever the number of ids they share.
    shared: dict[tuple[int, ...], list[str]] = {}
    names_of: dict[tuple[int, ...], str] = {}
    for (_kind, provider, value), items in holders.items():
        if len(items) > 1:
            key = tuple(one for one, _name in items)
            shared.setdefault(key, []).append(f"{provider}:{value}")
            names_of[key] = " / ".join(name for _one, name in items)
    for key, ids_said in shared.items():
        sheets = ", ".join(f"#{one}" for one in key)
        found.append(Anomaly("IDENTITY_TWICE", names_of[key], f"sheets {sheets} hold {', '.join(ids_said)}"))
    return found, set(folders)


def _provider_ids(ids_json: str | None) -> dict[str, str]:
    """The TVDB, TMDB and IMDb ids a sheet carries.

    Args:
        ids_json: Its ``external_ids_json``.

    Returns:
        Its ids by provider; none for a payload that cannot be read.
    """
    try:
        held = json.loads(ids_json or "{}")
    except ValueError:
        return {}
    if not isinstance(held, dict):
        return {}
    ids: dict[str, str] = {}
    for provider in ("tvdb", "tmdb", "imdb"):
        one = held.get(provider)
        value = one.get("series_id") if isinstance(one, dict) else None
        if value:
            ids[provider] = str(value)
    return ids


def _journey_anomalies(
    app: sqlite3.Connection, mounts: dict[int, str], held_folders: set[str], staged: Sequence[str], now: int
) -> list[Anomaly]:
    """Check the journeys, the staged folders and the pending questions.

    Args:
        app: ``app.db``.
        mounts: The mounted disks' roots, by disk id.
        held_folders: Every folder a live file of the library stands in, NFC.
        staged: The media folders the staging holds.
        now: The report's clock, epoch seconds.

    Returns:
        The anomalies.
    """
    found: list[Anomaly] = []
    spoken_for: set[str] = set()
    filed: dict[str, tuple[str, str]] = {}
    for uid, state, rung, staging_path, filed_path, folder_left_at, release in app.execute(
        "SELECT id, state, rung, staging_path, filed_path, folder_left_at, release_name FROM tunnel ORDER BY created_at"
    ):
        on_its_way = state in _ON_ITS_WAY
        is_filed = filed_path is not None or rung == "plex"
        if staging_path is not None:
            # A closed journey holds its folder until the folder left (« gardé : une plus récente a pris sa place »).
            if (on_its_way and not is_filed) or (state == "closed" and folder_left_at is None):
                spoken_for.add(_nfc(staging_path))
            if on_its_way and not is_filed and not os.path.isdir(staging_path):
                found.append(
                    Anomaly(
                        "JOURNEY_FOLDER_GONE",
                        release or os.path.basename(staging_path),
                        f"journey {uid} is {state} at {rung} and its folder {staging_path} is not there",
                    )
                )
        if filed_path is not None and state != "closed":
            # The last journey of a folder speaks for it: an older filing there was replaced.
            filed[_nfc(filed_path)] = (release or os.path.basename(filed_path), state)
    for folder, (name, state) in filed.items():
        if not any(folder.startswith(_nfc(root) + "/") for root in mounts.values()):
            continue  # its disk is not read: DISK_NOT_READ says so
        if not os.path.isdir(folder):
            # A medium deleted since its journey ended is no anomaly: only a journey still waiting is.
            if state in _ON_ITS_WAY:
                found.append(Anomaly("FILED_FOLDER_GONE", name, f"its Plex check waits and {folder} is not there"))
        elif not any(one == folder or one.startswith(folder + "/") for one in held_folders):
            found.append(
                Anomaly("FILED_NOT_IN_LIBRARY", name, f"{folder} was filed and the library holds no file of it")
            )
    for staging_path, title in app.execute(
        "SELECT staging_path, extracted_title FROM scrape_decision WHERE status = 'pending' ORDER BY id"
    ):
        spoken_for.add(_nfc(staging_path))
        if not os.path.isdir(staging_path):
            found.append(
                Anomaly("QUESTION_FOLDER_GONE", title, f"its identification is asked and {staging_path} is gone")
            )
    for folder in staged:
        if _nfc(folder) in spoken_for:
            continue
        try:
            age = now - os.stat(folder).st_mtime
        except OSError:
            continue  # it left between the listing and now
        if age >= _UNCLAIMED_AFTER_S:
            found.append(
                Anomaly(
                    "FOLDER_WITHOUT_JOURNEY",
                    os.path.basename(folder),
                    f"unchanged for {int(age // 3600)} h, and no journey nor question speaks for {folder}",
                    severity="warning",
                )
            )
    return found


def collect_anomalies(
    library: sqlite3.Connection,
    app: sqlite3.Connection,
    staged: Sequence[str],
    *,
    now: int | None = None,
    read_disks: bool = True,
) -> list[Anomaly]:
    """Compare the two stores with the disks.

    Args:
        library: ``library.db``, open for reading.
        app: ``app.db``, open for reading.
        staged: The media folders the staging holds.
        now: The report's clock, epoch seconds; the machine's when ``None``.
        read_disks: Look at the library's disks. ``False`` leaves them alone: no rule about a file or a filed
            folder there is said, and no disk is reported as not read.

    Returns:
        The anomalies: the disks not read, the library's, then the staging's and the journeys'.
    """
    found: list[Anomaly] = []
    mounts: dict[int, str] = {}
    rows = library.execute("SELECT id, label, mount_path FROM disk ORDER BY id") if read_disks else ()
    for disk_id, label, mount_path in rows:
        if mount_path is not None and os.path.isdir(mount_path):
            mounts[disk_id] = mount_path
        else:
            found.append(
                Anomaly("DISK_NOT_READ", label, "not mounted: nothing is said of the files it holds", severity="info")
            )
    of_library, held_folders = _library_anomalies(library, mounts)
    return [
        *found,
        *of_library,
        *_journey_anomalies(app, mounts, held_folders, staged, int(time.time()) if now is None else now),
    ]


def _open_ro(path: str) -> sqlite3.Connection:
    """Open a store strictly read-only.

    Args:
        path: Its file.

    Returns:
        The connection.
    """
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True)


class StoreUnreadable(Exception):
    """A store the check needs is not there."""


def gather(config: object, *, read_disks: bool = True) -> tuple[list[Anomaly], int]:
    """Read the environment's stores and staging area, and compare them.

    Args:
        config: The loaded :class:`~personalscraper.conf.models.config.Config`.
        read_disks: Look at the library's disks (:func:`collect_anomalies`).

    Returns:
        The anomalies, and how many staged folders were read.

    Raises:
        StoreUnreadable: A store is not there.
    """
    from personalscraper.app.tunnels.arrivals import StagingTree  # noqa: PLC0415

    library_path, app_path = config.indexer.db_path, config.app_db_path  # type: ignore[attr-defined]
    for label, path in (("library.db", library_path), ("app.db", app_path)):
        if path is None or not path.exists():
            raise StoreUnreadable(f"{label} not found at {path}")
    staged = [one.path for one in StagingTree(config).staged_folders()]
    library, app = _open_ro(str(library_path)), _open_ro(str(app_path))
    try:
        return collect_anomalies(library, app, staged, read_disks=read_disks), len(staged)
    finally:
        library.close()
        app.close()


def main() -> int:
    """Run the check against the environment's own stores.

    Returns:
        The number of counted anomalies, capped at 255; 2 when a store is not there.
    """
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--json", action="store_true", help="Dump the anomaly list as JSON instead of human lines.")
    args = parser.parse_args()

    from personalscraper.conf.loader import load_config  # noqa: PLC0415

    try:
        anomalies, staged = gather(load_config())
    except StoreUnreadable as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return 2

    counted = sum(1 for one in anomalies if one.counted)
    if args.json:
        print(json.dumps([asdict(one) for one in anomalies], indent=2, ensure_ascii=False))
    else:
        for one in anomalies:
            print(f"{_MARKERS[one.severity]} {one.line()}")
        print(f"\n{len(anomalies)} anomalies ({counted} counted), {staged} staged folder(s) read.")
    return min(counted, 255)


if __name__ == "__main__":
    sys.exit(main())
