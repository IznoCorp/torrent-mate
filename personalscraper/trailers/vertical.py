"""``trailers remove-vertical``: a vertical trailer already filed leaves its medium's folder (ruling of 2026-12-31).

No trailer rather than a vertical one. The candidates are the index's (those ``trailers audit`` names); each is
read again from the file itself, its rotation included, and only one shown taller than wide goes. It is not
deleted: it is moved to the disk's kept place (:mod:`personalscraper.former_files`), journaled, where it can be
given back or deleted. The hourly ``owed-retry`` job then asks for a trailer again where none is left.

A doubt keeps the file: an unread shape, a video that may be the film itself, a folder that cannot be read.
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import unicodedata
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

from personalscraper.app.owed.model import medium_keys
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor import hold
from personalscraper.app.tunnels.filed_index import owe_written
from personalscraper.conf.environment import StoreName, store_path
from personalscraper.conf.sandbox_guard import SandboxGuardError, assert_all_within_sandbox
from personalscraper.core.clips import read_videos
from personalscraper.core.media_types import MEDIA_FOLDER_DEPTH, in_trailers_folder
from personalscraper.core.sqlite import SqliteLockError, connect_read_only
from personalscraper.former_files import FormerAside, FormerOrder, place_held
from personalscraper.indexer.deletion import tell_gone
from personalscraper.indexer.library_view import LibraryIndex
from personalscraper.lock import acquire_tunnel_lock, library_folder_lock, release_tunnel_lock, tunnel_locks_dir_for
from personalscraper.logger import get_logger
from personalscraper.owed import OwedKindId
from personalscraper.trailers.lacking import vertical_trailers
from personalscraper.written_files import WrittenFiles

if TYPE_CHECKING:
    from personalscraper.conf.models.config import Config

log = get_logger("trailers.vertical")


class Shape(StrEnum):
    """How a video is shown."""

    VERTICAL = "vertical"
    UPRIGHT = "upright"
    UNKNOWN = "unknown"


class Outcome(StrEnum):
    """What became, or would become, of one trailer the index reads as vertical."""

    WOULD_REMOVE = "would_remove"
    REMOVED = "removed"
    UPRIGHT = "upright"
    UNKNOWN = "unknown"
    OUTSIDE = "outside"
    BUSY = "busy"
    FAILED = "failed"


def shape_of(video: Path) -> Shape:
    """Read from the file how it is shown: its picture's size, its pixels' shape and its rotation.

    Args:
        video: The file.

    Returns:
        :attr:`Shape.UNKNOWN` whenever any of it cannot be told.
    """
    entries = "stream=width,height,sample_aspect_ratio:stream_disposition=attached_pic"
    command = ["ffprobe", "-v", "error", "-select_streams", "v", "-of", "json", "-show_entries"]
    try:
        if video.is_symlink() or not video.is_file():
            return Shape.UNKNOWN
        read = subprocess.run(
            [*command, f"{entries}:stream_tags=rotate:stream_side_data=rotation", str(video)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if read.returncode != 0:
            return Shape.UNKNOWN
        streams = json.loads(read.stdout)["streams"]
        shapes = {_shape(one) for one in streams if not one.get("disposition", {}).get("attached_pic")}
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, ZeroDivisionError):
        return Shape.UNKNOWN
    return shapes.pop() if len(shapes) == 1 else Shape.UNKNOWN


def _shape(stream: dict[str, object]) -> Shape:
    """The shape of one video stream, as ffprobe says it.

    Args:
        stream: It.

    Returns:
        The shape.

    Raises:
        ValueError, KeyError, TypeError, ZeroDivisionError: It does not say enough.
    """
    width, height = float(str(stream["width"])), float(str(stream["height"]))
    across, _, down = str(stream.get("sample_aspect_ratio") or "1:1").partition(":")
    if float(across) and float(down):  # « 0:1 » says none
        width *= float(across) / float(down)
    turns = [one["rotation"] for one in stream.get("side_data_list", []) if "rotation" in one]  # type: ignore[attr-defined]
    turn = float(turns[0] if turns else stream.get("tags", {}).get("rotate", 0))  # type: ignore[attr-defined]
    if width <= 0 or height <= 0 or turn % 90:
        return Shape.UNKNOWN
    if turn % 180:
        width, height = height, width
    return Shape.VERTICAL if height > width else Shape.UPRIGHT


def _clips(folder: Path) -> frozenset[Path]:
    """The videos of a film's folder that are proved not to be the film.

    Args:
        folder: The folder.

    Returns:
        Them.

    Raises:
        OSError: The folder cannot be read.
    """
    return read_videos(folder).clips


def _owe_anew(store: AppStore, index_db: Path, folders: list[Path]) -> None:
    """Forget what the hourly job kept of these media's trailer: its tries, spent or not, were of another debt.

    A debt whose tries are all spent is never tried again, and the trailer just taken out would not be asked for.
    The job's next whole look opens the debt where one is missing.

    Args:
        store: ``app.db``.
        index_db: The index.
        folders: The media folders that lost a trailer.
    """
    with LibraryIndex(index_db).reader() as reader:
        for item in reader.live_items():
            if any(Path(mount) / name in folders for mount, name in reader.mounted_media_folders(item.item_id)):
                for key in medium_keys(item.kind, dict(item.ids)):
                    store.owed.forget(key, OwedKindId.TRAILER)


def settle(
    config: Config, *, apply: bool, clips: Callable[[Path], frozenset[Path]] = _clips
) -> list[tuple[Path, Outcome]]:
    """Say, or with *apply* make, the removal of each vertical trailer of the library.

    Args:
        config: The configuration.
        apply: Move them out; else nothing is written.
        clips: Names a folder's videos that are not its film.

    Returns:
        Each trailer the index reads as vertical, with what became of it.

    Raises:
        sqlite3.Error: The index cannot be read.
    """
    assert config.indexer.db_path is not None, "indexer.db_path is resolved at load"
    with closing(connect_read_only(config.indexer.db_path)) as conn:
        found = vertical_trailers(conn)
    done: dict[Path, Outcome] = {}
    going: dict[tuple[Path, Path], list[Path]] = {}
    for trailer in found:
        disk = next((one.path for one in config.disks if trailer.is_relative_to(one.path)), None)
        if disk is None:
            done[trailer] = Outcome.UNKNOWN
            continue
        folder = disk.joinpath(*trailer.relative_to(disk).parts[:MEDIA_FOLDER_DEPTH])
        done[trailer] = _judged(folder, trailer, clips)
        if done[trailer] is Outcome.WOULD_REMOVE:
            going.setdefault((disk, folder), []).append(trailer)
    if apply and going:
        _remove(config, going, done, clips)
    return [(trailer, done[trailer]) for trailer in found]


def _judged(folder: Path, trailer: Path, clips: Callable[[Path], frozenset[Path]]) -> Outcome:
    """Whether one file is a vertical trailer for sure.

    Args:
        folder: Its medium's folder.
        trailer: It.
        clips: As :func:`settle`'s.

    Returns:
        :attr:`Outcome.WOULD_REMOVE` when it is; else why it stays.
    """
    shape = shape_of(trailer)
    if shape is not Shape.VERTICAL:
        return Outcome(shape.value)
    if not in_trailers_folder(folder, trailer):
        # A video named « …-trailer » may be the film itself.
        try:
            proved = {unicodedata.normalize("NFC", str(one)) for one in clips(folder)}
        except OSError:
            return Outcome.UNKNOWN
        if unicodedata.normalize("NFC", str(trailer)) not in proved:
            return Outcome.UNKNOWN
    return Outcome.WOULD_REMOVE


@contextmanager
def _held(folder: Path, data_dir: Path, writer_runs: Callable[[], bool]) -> Iterator[bool]:
    """Hold a library folder as the hourly job does, without waiting.

    Args:
        folder: It.
        data_dir: The data directory.
        writer_runs: Says whether a writer of the library is at work.

    Yields:
        Whether it is held.
    """
    claim = acquire_tunnel_lock(folder, writer_runs, tunnel_locks_dir_for(data_dir))
    if claim is None:
        yield False
        return
    try:
        lock = library_folder_lock(folder, data_dir, timeout=0)
        try:
            lock.__enter__()
        except SqliteLockError:
            yield False
            return
        try:
            yield True
        finally:
            lock.__exit__(None, None, None)
    finally:
        release_tunnel_lock(claim)


def _remove(
    config: Config,
    going: dict[tuple[Path, Path], list[Path]],
    done: dict[Path, Outcome],
    clips: Callable[[Path], frozenset[Path]],
) -> None:
    """Move the trailers judged out of their folders, one folder at a time, and tell the index.

    Args:
        config: The configuration.
        going: The trailers, by disk and medium folder.
        done: Where what became of each is written.
        clips: As :func:`settle`'s.
    """
    from personalscraper.app.composition import build_engine_ports  # noqa: PLC0415 — idem
    from personalscraper.dispatch.post_maintenance import drain_outbox  # noqa: PLC0415 — loads only to act

    data_dir = Path(config.paths.data_dir)
    store = AppStore(store_path(data_dir, StoreName.APP))
    try:
        writer = hold.reader(store)
        journal, written = build_engine_ports(config).destruction, WrittenFiles(config.app_db_path)
        assert config.indexer.db_path is not None, "indexer.db_path is resolved at load"
        changed: list[Path] = []
        for (disk, folder), trailers in going.items():
            with _held(folder, data_dir, lambda: hold.excludes(writer())) as held:
                if not held:
                    done.update(dict.fromkeys(trailers, Outcome.BUSY))
                    continue
                # Read again under the locks: the folder may have changed since it was listed.
                done.update({one: _judged(folder, one, clips) for one in trailers})
                sure = [one for one in trailers if done[one] is Outcome.WOULD_REMOVE]
                if not sure:
                    continue
                names = tuple(one.relative_to(folder).as_posix() for one in sure)
                order = FormerOrder(uuid4().hex[:12], names, frozenset())
                aside = FormerAside(
                    order,
                    title=folder.name,
                    disk=disk,
                    kind="movie",
                    written=written,
                    journal=journal,
                    decision=0,
                    vertical_trailer=True,
                )
                try:
                    assert_all_within_sandbox(config, folder, aside.place)
                    with place_held(aside.place, data_dir, timeout=0):
                        aside.carry_out(folder)
                except SandboxGuardError as exc:
                    log.error("trailers_vertical_refused", folder=str(folder), error=str(exc))
                    done.update(dict.fromkeys(sure, Outcome.OUTSIDE))
                    continue
                except (OSError, SqliteLockError) as exc:
                    log.error("trailers_vertical_not_removed", folder=str(folder), error=str(exc))
                    done.update(dict.fromkeys(sure, Outcome.FAILED))
                    continue
                done.update({one: Outcome.FAILED if one.exists() else Outcome.REMOVED for one in sure})
                log.info("trailers_vertical_removed", folder=str(folder), place=str(aside.place))
                changed.append(folder)
                tell_gone(folder, config.indexer.db_path)
        _owe_anew(store, config.indexer.db_path, changed)
        owe_written(config, changed)
        if changed:
            try:
                drain_outbox(config)
            except sqlite3.Error as exc:  # a scan holds the index: the supervisor applies them
                log.info("trailers_vertical_index_told_later", error=str(exc))
    finally:
        store.close()
