"""Regression: the sort files a follow-driven grab by the KIND its grab recorded.

On 2026-12-12 « The Holy Boy » (2025) was grabbed for a followed movie, its provenance
row saying ``kind='movie'``. The sort typed the file from its name alone, read a TV
marker in it and filed it under the TV shows staging dir; the scrape then searched
TVDB, scored 0.23 and stranded the grab behind a decision. The grab already knew what
it fetched: the sort must take the provenance kind over the name heuristics.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.config import Config
from personalscraper.conf.staging import find_by_file_type, find_ingest_dir, staging_path
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.media_types import FileType
from personalscraper.sorter.run import run_sort


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a real acquire store on a temp acquire.db, closed afterwards."""
    s = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield s
    finally:
        s.close()


def _ingest(config: Config, store: ConcreteAcquireStore, name: str, kind: str, ref: MediaRef) -> Path:
    """Drop *name* in the ingest dir and track it as a follow-driven grab of *kind*.

    Args:
        config: The integration config.
        store: The real acquire store.
        name: The release file name.
        kind: The provenance kind the grab recorded.
        ref: The identity the grab recorded.

    Returns:
        The ingested file's path.
    """
    ingest_dir = staging_path(config, find_ingest_dir(config))
    ingest_dir.mkdir(parents=True, exist_ok=True)
    source = ingest_dir / name
    source.write_bytes(b"x" * 4096)
    info_hash = hashlib.sha1(name.encode()).hexdigest()  # noqa: S324 — a test key, not security
    store.provenance.upsert_grab(info_hash, followed_id=None, media_ref=ref, kind=kind, grabbed_at=1)
    store.provenance.set_ingest(info_hash, ingest_path=str(source), ingested_at=2)
    return source


def _sorted_under(config: Config, file_type: FileType, name: str) -> bool:
    """Whether a file named *name* now lives anywhere under the staging dir of *file_type*."""
    root = staging_path(config, find_by_file_type(config, file_type))
    return any(p.name == name for p in root.rglob("*"))


def test_movie_grab_with_a_tv_looking_name_is_sorted_as_a_movie(
    integration_config: Config, staging_tree: Path, store: ConcreteAcquireStore
) -> None:
    """« S1m0ne » (2002) reads as season 1 by name; its grab said movie, so it is a movie."""
    name = "S1m0ne.2002.1080p.WEB.h264-GRP.mkv"
    _ingest(integration_config, store, name, "movie", MediaRef(tmdb_id=9296))

    run_sort(Settings(), staging_tree, integration_config, event_bus=EventBus(), provenance=store.provenance)

    assert _sorted_under(integration_config, FileType.MOVIE, name)
    assert not _sorted_under(integration_config, FileType.TVSHOW, name)


def test_episode_grab_with_no_tv_marker_is_sorted_as_a_show(
    integration_config: Config, staging_tree: Path, store: ConcreteAcquireStore
) -> None:
    """An episode grab whose name carries no marker is still filed with the shows."""
    name = "Brothers.2026.Episode.5.1080p.WEB.h264-GRP.mkv"
    _ingest(integration_config, store, name, "episode", MediaRef(tvdb_id=448114))

    run_sort(Settings(), staging_tree, integration_config, event_bus=EventBus(), provenance=store.provenance)

    assert _sorted_under(integration_config, FileType.TVSHOW, name)
    assert not _sorted_under(integration_config, FileType.MOVIE, name)


def test_untracked_item_keeps_the_name_based_type(
    integration_config: Config, staging_tree: Path, store: ConcreteAcquireStore
) -> None:
    """A manual add has no provenance row: the name heuristics still decide."""
    ingest_dir = staging_path(integration_config, find_ingest_dir(integration_config))
    ingest_dir.mkdir(parents=True, exist_ok=True)
    (ingest_dir / "Show.S01E01.1080p.mkv").write_bytes(b"x" * 4096)

    run_sort(Settings(), staging_tree, integration_config, event_bus=EventBus(), provenance=store.provenance)

    assert _sorted_under(integration_config, FileType.TVSHOW, "Show.S01E01.1080p.mkv")


def _ingest_folder(config: Config, name: str, files: list[str]) -> Path:
    """Drop a release FOLDER holding *files* in the ingest dir.

    Args:
        config: The integration config.
        name: The release folder name.
        files: The file names it holds.

    Returns:
        The folder's path.
    """
    folder = staging_path(config, find_ingest_dir(config)) / name
    folder.mkdir(parents=True, exist_ok=True)
    for f in files:
        (folder / f).write_bytes(b"x" * 4096)
    return folder


def _track(store: ConcreteAcquireStore, info_hash: str, kind: str, path: Path) -> None:
    """Record an open follow-driven grab of *kind* sitting at *path*."""
    ref = MediaRef(tmdb_id=1) if kind == "movie" else MediaRef(tvdb_id=1)
    store.provenance.upsert_grab(info_hash, followed_id=None, media_ref=ref, kind=kind, grabbed_at=1)
    store.provenance.set_ingest(info_hash, ingest_path=str(path), ingested_at=2)


def _filed_under(config: Config, file_type: FileType, name: str) -> bool:
    """Whether a file or folder named *name* now lives under the staging dir of *file_type*."""
    root = staging_path(config, find_by_file_type(config, file_type))
    return any(p.name == name for p in root.rglob("*"))


_PACK = "Show.Complete.1080p.WEB.h264-GRP"
_PACK_FILES = ["Show.Complete.Part.One.mkv", "Show.Complete.Part.Two.mkv"]


def test_season_pack_folder_is_sorted_as_a_show(
    integration_config: Config, staging_tree: Path, store: ConcreteAcquireStore
) -> None:
    """A season pack folder with no marker, its season row on it and episode rows under it, is a show."""
    folder = _ingest_folder(integration_config, _PACK, _PACK_FILES)
    _track(store, "a" * 40, "season", folder)
    _track(store, "b" * 40, "episode", folder / _PACK_FILES[0])

    run_sort(Settings(), staging_tree, integration_config, event_bus=EventBus(), provenance=store.provenance)

    assert _filed_under(integration_config, FileType.TVSHOW, _PACK)
    assert not _filed_under(integration_config, FileType.MOVIE, _PACK_FILES[0])


def test_mixed_kinds_leave_the_name_to_decide(
    integration_config: Config, staging_tree: Path, store: ConcreteAcquireStore
) -> None:
    """Movie and episode grabs in one folder give no answer: the name types it (here a movie)."""
    folder = _ingest_folder(integration_config, _PACK, _PACK_FILES)
    _track(store, "a" * 40, "movie", folder)
    _track(store, "b" * 40, "episode", folder / _PACK_FILES[0])

    run_sort(Settings(), staging_tree, integration_config, event_bus=EventBus(), provenance=store.provenance)

    assert _filed_under(integration_config, FileType.MOVIE, _PACK_FILES[0])
    assert not _filed_under(integration_config, FileType.TVSHOW, _PACK)


class _RaisingKinds:
    """A provenance registry whose ``kinds_under`` read raises, its writes no-ops."""

    def kinds_under(self, folder: str) -> frozenset[str]:
        """Fail, as a broken registry would."""
        raise RuntimeError("registry unavailable")

    def move_path(self, old_path: str, new_path: str) -> None:
        """Unused here."""


def test_failed_kind_read_leaves_the_name_to_decide(integration_config: Config, staging_tree: Path) -> None:
    """A registry that cannot be read never fails the sort: the name types the item."""
    ingest_dir = staging_path(integration_config, find_ingest_dir(integration_config))
    ingest_dir.mkdir(parents=True, exist_ok=True)
    (ingest_dir / "Show.S01E01.1080p.mkv").write_bytes(b"x" * 4096)

    report = run_sort(Settings(), staging_tree, integration_config, event_bus=EventBus(), provenance=_RaisingKinds())

    assert report.error_count == 0
    assert _filed_under(integration_config, FileType.TVSHOW, "Show.S01E01.1080p.mkv")


def test_movie_grab_of_an_installer_stays_an_app(
    integration_config: Config, staging_tree: Path, store: ConcreteAcquireStore
) -> None:
    """The grab kind only chooses between movie and show: an ``.exe`` a movie grab fetched stays an app."""
    name = "The.Holy.Boy.2025.1080p.WEB.h264-GRP.exe"
    _ingest(integration_config, store, name, "movie", MediaRef(tmdb_id=1092936))

    run_sort(Settings(), staging_tree, integration_config, event_bus=EventBus(), provenance=store.provenance)

    assert _filed_under(integration_config, FileType.APP, name)
    assert not _filed_under(integration_config, FileType.MOVIE, name)
