"""The proof a video that stays gives before a lesser copy of it goes.

An index row and a header are promises: a file holed, cut, made unreadable or replaced since keeps both. Every act
that deletes a copy because another one stays asks :func:`unproved` of each video that stays, on the disk, at the
last moment, under the folders' locks: both forms of ``library-keep-best-copy`` and « keep this folder ». Any doubt
keeps every copy.

WHAT ONE VIDEO COSTS IN READING, on a library disk, one file after the other, and only for a group about to lose a
copy (:func:`~personalscraper.core.video_length.damage_of`): its header; up to 200 blocks of 4 KiB spread over it
(800 KiB), and about 1 MiB around each block of zeros met; for a Matroska or an MP4, the packets of its last 30
seconds (30 s of its bit rate: about 40 MB at 10 Mbit/s, 300 MB at 80 Mbit/s). A video whose pictures stop before
its announced end is read near that end once more. It is never read whole. A hole of zeros small enough to fall between
two blocks sampled is not seen, and bytes overwritten by others than zeros are not seen either, however many, unless
they stop the header or the last pictures from being read.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path
from typing import Final

from personalscraper.app.library.copies import KeptWhole, changed_since_read
from personalscraper.core.video_length import Damage, damage_of, each_length_read_once, end_is_read, video_minutes
from personalscraper.indexer.duplicates import IndexFile
from personalscraper.logger import get_logger

log = get_logger("app.library.kept_video")

#: How much less than its index row says a video may hold, where its container only announces what it holds.
_MISSING_END_S: Final = 10


def _state(found: os.stat_result) -> tuple[int, int, int]:
    """What says a file is the same: its size, modification time and change time."""
    return found.st_size, found.st_mtime_ns, found.st_ctime_ns


def _cut_short(video: Path, indexed: IndexFile) -> bool:
    """Whether a file whose end is not read holds less than its header promised the index.

    An AVI cut short keeps the length its header was written with, which the index takes; read by what it holds, it is
    shorter.

    Args:
        video: The file.
        indexed: Its index row.

    Returns:
        Whether it is; ``False`` when either length is not known, which the judgement says on its own.
    """
    said = next((one.duration_ms for one in indexed.streams if one.kind == "video"), None)
    if not said or end_is_read(video.name):
        return False
    held = video_minutes(video)
    return bool(held) and said / 1000 - (held or 0) * 60 > _MISSING_END_S


def unproved(video: Path, indexed: IndexFile) -> KeptWhole | None:
    """Why a video that would stay is not proved to be the one judged, and sound.

    Args:
        video: The file.
        indexed: Its index row, which it was judged by.

    Returns:
        ``None`` when it is a regular file, readable, of the indexed size and modification time, not changed since
        its streams were read, sound, and unchanged while it was read. Else ``UNREAD``, ``DAMAGED`` or
        ``FILES_DIFFER``.
    """
    try:
        found = video.lstat()
        if not stat.S_ISREG(found.st_mode):
            return KeptWhole.FILES_DIFFER
        if (found.st_size, found.st_mtime_ns // 1_000_000_000) != (
            indexed.size_bytes,
            indexed.mtime_ns // 1_000_000_000,
        ):
            return KeptWhole.FILES_DIFFER
        with each_length_read_once():
            damage = damage_of(video)
            cut = damage is None and _cut_short(video, indexed)
        if cut:
            log.warning("app.library.kept_video_cut_short", path=str(video))
            return KeptWhole.DAMAGED
        if damage is not None:
            log.warning("app.library.kept_video_unsound", path=str(video), damage=damage.value)
            return KeptWhole.UNREAD if damage is Damage.UNREAD else KeptWhole.DAMAGED
        # Asked last: an unreadable or damaged file is said as such, whatever its change time.
        if indexed.read_at is None or changed_since_read(int(found.st_ctime), indexed):
            return KeptWhole.FILES_DIFFER
        if _state(video.lstat()) != _state(found):
            return KeptWhole.FILES_DIFFER
    except OSError as exc:
        log.warning("app.library.kept_video_unread", path=str(video), error=str(exc))
        return KeptWhole.UNREAD
    return None
