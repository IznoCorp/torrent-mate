"""Tests for ``scripts/check-library-coherence.py``: each rule fires on its violation and keeps silent otherwise.

Over a real ``library.db`` and ``app.db`` (their own migrations) and real folders under ``tmp_path``: the script
compares what the stores say with what stands on the disks, and writes to neither.
"""

from __future__ import annotations

import importlib.util as _util
import json
import os
import sqlite3
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from personalscraper.app.store.store import AppStore
from personalscraper.app.tunnels.model import BlockReason, Rung, Tunnel, TunnelId
from personalscraper.indexer.db import apply_migrations

_ROOT = Path(__file__).resolve().parents[2]
_spec = _util.spec_from_file_location("check_library_coherence", _ROOT / "scripts" / "check-library-coherence.py")
assert _spec is not None and _spec.loader is not None
_mod = _util.module_from_spec(_spec)
sys.modules["check_library_coherence"] = _mod
_spec.loader.exec_module(_mod)

_NOW = 1_800_000_000
_DAY = 86_400


@dataclass
class _World:
    """The two stores, one disk and one staging category.

    Attributes:
        library: ``library.db``.
        app: The app store.
        app_db: Its file.
        disk: The disk's root.
        staging: The staging's film category.
    """

    library: sqlite3.Connection
    app: AppStore
    app_db: Path
    disk: Path
    staging: Path

    def film(self, name: str, *, ids: dict[str, str] | None = None, on_disk: bool = True, live: bool = True) -> Path:
        """Hold a film.

        Args:
            name: Its folder's name.
            ids: Its provider ids; a TMDB one of its own when ``None``.
            on_disk: Whether its file stands on the disk.
            live: Whether the library holds a live file for it.

        Returns:
            Its folder.
        """
        folder = self.disk / "films" / name
        folder.mkdir(parents=True, exist_ok=True)
        if on_disk:
            (folder / "film.mkv").write_bytes(b"x")
        held = {"tmdb": str(abs(hash(name)) % 10**6)} if ids is None else ids
        item = self.library.execute(
            "INSERT INTO media_item(kind, title, title_sort, year, category_id, external_ids_json, date_created, "
            "date_modified) VALUES ('movie', ?, ?, 2020, 'movies', ?, 1, 1)",
            (name, name, json.dumps({key: {"series_id": one, "episode_id": None} for key, one in held.items()})),
        ).lastrowid
        if live:
            path = self.library.execute(
                "INSERT INTO path(disk_id, rel_path) VALUES (1, ?)", (f"films/{name}",)
            ).lastrowid
            release = self.library.execute("INSERT INTO media_release(item_id) VALUES (?)", (item,)).lastrowid
            self.library.execute(
                "INSERT INTO media_file(release_id, path_id, filename, size_bytes, mtime_ns, scan_generation, "
                "last_verified_at) VALUES (?, ?, 'film.mkv', 1, 1, 1, 1)",
                (release, path),
            )
        self.library.commit()
        return folder

    def staged(self, name: str, *, age: int = 2 * _DAY) -> Path:
        """Put a medium in the staging.

        Args:
            name: Its folder's name.
            age: How long ago the folder last changed, seconds.

        Returns:
            Its folder.
        """
        folder = self.staging / name
        folder.mkdir()
        (folder / "film.mkv").write_bytes(b"x")
        os.utime(folder, (_NOW - age, _NOW - age))
        return folder

    def tunnel(self, uid: str, *, rung: Rung, staging: Path | None = None, filed: Path | None = None) -> Tunnel:
        """Save a journey standing on a rung.

        Args:
            uid: Its id.
            rung: The rung.
            staging: The staged folder it carries.
            filed: Where its medium was filed.

        Returns:
            The journey.
        """
        tunnel = Tunnel(id=TunnelId(uid), created_at=1, updated_at=1, info_hash=(uid * 40)[:40], release_name=uid)
        tunnel.staging_path = str(staging) if staging is not None else None
        tunnel.filed_path = str(filed) if filed is not None else None
        tunnel.advance(rung, 2)
        self.app.tunnels.save(tunnel)
        return tunnel

    def rules(self) -> list[str]:
        """Run the check.

        Returns:
            The rules that fired, sorted.
        """
        return sorted(one.rule for one in self.found())

    def found(self) -> list[object]:
        """Run the check over read-only connections.

        Returns:
            The anomalies.
        """
        with sqlite3.connect(f"file:{self.app_db}?mode=ro", uri=True) as app:
            staged = [str(one) for one in sorted(self.staging.iterdir())]
            found: list[object] = _mod.collect_anomalies(self.library, app, staged, now=_NOW)
            return found


@pytest.fixture
def world(tmp_path: Path) -> Iterator[_World]:
    """An empty library over one mounted disk, and an empty staging.

    Args:
        tmp_path: The test's directory.

    Yields:
        The world.
    """
    library = sqlite3.connect(tmp_path / "library.db")
    apply_migrations(library, _ROOT / "personalscraper" / "indexer" / "migrations")
    disk, staging = tmp_path / "disk", tmp_path / "staging" / "films"
    disk.mkdir()
    staging.mkdir(parents=True)
    library.execute(
        "INSERT INTO disk(id, uuid, label, mount_path, is_mounted) VALUES (1, 'u1', 'disk1', ?, 1)", (str(disk),)
    )
    library.commit()
    app = AppStore(tmp_path / "app.db")
    app.tunnels.listed()  # opened, and so created, at its first use
    try:
        yield _World(library, app, tmp_path / "app.db", disk, staging)
    finally:
        app.close()
        library.close()


def test_a_coherent_library_and_staging_say_nothing(world: _World) -> None:
    """A film held and on its disk, one on its way with its folder, one just filed: no rule fires."""
    world.film("Glass Harbour")
    world.tunnel("a", rung=Rung.SCRAPE, staging=world.staged("Nebula One"))
    world.tunnel("b", rung=Rung.PLEX, staging=world.staging / "Gone Since", filed=world.film("Quiet Orbit"))

    assert world.found() == []


def test_a_live_file_that_left_its_disk(world: _World) -> None:
    """The library says a film is held and its file is not there."""
    world.film("Glass Harbour", on_disk=False)

    assert world.rules() == ["FILE_GONE"]


def test_a_disk_not_mounted_is_said_and_its_files_are_not_called_gone(world: _World) -> None:
    """Unknown is not absent: the files of an unplugged disk are left out, and the report says which disk."""
    world.film("Glass Harbour", on_disk=False)
    world.library.execute("UPDATE disk SET mount_path = NULL, is_mounted = 0")

    (said,) = world.found()

    assert (said.rule, said.counted) == ("DISK_NOT_READ", False)  # type: ignore[attr-defined]


def test_an_item_of_the_library_with_no_live_file(world: _World) -> None:
    """A sheet that names a medium nothing holds."""
    world.film("Glass Harbour", live=False)

    assert world.rules() == ["ITEM_WITHOUT_FILE"]


def test_a_medium_with_no_identity_and_an_identity_held_twice(world: _World) -> None:
    """No provider id names no medium; one id under two sheets names two."""
    world.film("Glass Harbour", ids={})
    world.film("Quiet Orbit", ids={"tmdb": "7"})
    world.film("Quiet Orbit (2020)", ids={"tmdb": "7"})

    assert world.rules() == ["IDENTITY_TWICE", "ITEM_WITHOUT_IDENTITY"]


def test_a_journey_whose_staged_folder_left(world: _World) -> None:
    """A journey blocked on a folder that is not there any more can never move."""
    tunnel = world.tunnel("a", rung=Rung.SCRAPE, staging=world.staging / "Nebula One")
    tunnel.block(BlockReason.IDENTITY_PENDING, {}, 3)
    world.app.tunnels.save(tunnel)

    assert world.rules() == ["JOURNEY_FOLDER_GONE"]


def test_a_filing_the_library_does_not_hold(world: _World) -> None:
    """Filed on its disk, and no live file of the library stands there: the sheet never shows it."""
    folder = world.disk / "films" / "Nebula One"
    folder.mkdir(parents=True)
    (folder / "film.mkv").write_bytes(b"x")
    world.tunnel("a", rung=Rung.PLEX, filed=folder)

    assert world.rules() == ["FILED_NOT_IN_LIBRARY"]


def test_a_filed_folder_that_left_before_its_plex_check(world: _World) -> None:
    """The Plex check waits for a folder that is gone."""
    world.tunnel("a", rung=Rung.PLEX, filed=world.disk / "films" / "Nebula One")

    assert world.rules() == ["FILED_FOLDER_GONE"]


def test_a_staged_folder_no_journey_carries(world: _World) -> None:
    """A day old and carried by none, nothing will file it; one just arrived waits for the next pass."""
    world.staged("Nebula One")
    world.staged("Just Arrived", age=60)

    (said,) = world.found()

    assert (said.rule, said.title) == ("FOLDER_WITHOUT_JOURNEY", "Nebula One")  # type: ignore[attr-defined]


def test_a_question_asked_of_a_folder_that_left(world: _World) -> None:
    """A pending identification whose folder is gone asks a question nobody can answer; a settled one does not."""
    with sqlite3.connect(world.app_db) as conn:
        for status, name in (("pending", "Nebula One"), ("resolved", "Quiet Orbit")):
            conn.execute(
                'INSERT INTO scrape_decision(staging_path, media_kind, extracted_title, "trigger", candidates_json, '
                "status, created_at, updated_at) VALUES (?, 'movie', ?, 'ambiguous', '[]', ?, 1, 1)",
                (str(world.staging / name), name, status),
            )

    assert world.rules() == ["QUESTION_FOLDER_GONE"]
