"""Before a lesser copy goes, the video that stays is proved on the disk: its header's word deletes nothing.

Real small videos made by ``ffmpeg``, indexed as a scan and an enrichment leave them, then damaged, cut, made
unreadable or replaced. Temporary folders, a temporary index and a temporary ``acquire.db`` only.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from personalscraper import lock
from personalscraper.app.library import deleting
from tests.integration.test_keep_best_copy_cli import _FOLDER, _HD, _SEASON, Shelf, shelf

__all__ = ["shelf"]

pytestmark = pytest.mark.real_lengths

#: A 1080p index row: what the ranking puts above :data:`_HD_720`.
_FULL_HD = _HD
_HD_720 = ("V_MPEG4/ISO/AVC", 1280, 720)
_FRENCH = (("A_AC3", "fre"),)


def _encode(made: Path, size: str) -> Path:
    """A real video of one minute with a French sound track."""
    picture = ["-f", "lavfi", "-i", f"testsrc=size={size}:rate=2:duration=60"]
    # Bounded itself: left endless and cut by `-shortest`, the sound ran minutes past the picture on a busy runner.
    sound = ["-f", "lavfi", "-t", "60", "-i", "anullsrc=r=8000:cl=mono", "-metadata:s:a:0", "language=fre"]
    codecs = ["-c:v", "mpeg4", "-q:v", "2", "-g", "10", "-c:a", "aac", "-b:a", "16k"]
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", *picture, *sound, *codecs, str(made)], check=True)
    return made


@pytest.fixture(scope="module")
def videos(tmp_path_factory: pytest.TempPathFactory) -> dict[str, bytes]:
    """The bytes of a 1080p, a 720p and a 480p video, made once."""
    if shutil.which("ffmpeg") is None:
        if os.environ.get("CI"):
            pytest.fail("ffmpeg is not installed")
        pytest.skip("ffmpeg is not installed")
    made = tmp_path_factory.mktemp("videos")
    sizes = {"1080p": "1920x1080", "720p": "1280x720", "480p": "854x480"}
    return {name: _encode(made / f"{name}.mkv", size).read_bytes() for name, size in sizes.items()}


def _a_second_passes() -> None:
    """The index dates a reading to the second: what changes after it does so in a later one."""
    time.sleep(1.1)


def _scanned(shelf: Shelf, path: Path) -> None:
    """The index holds the file as it is on the disk now, its headers just read."""
    held = path.stat()
    shelf.conn.execute(
        "UPDATE media_file SET size_bytes = ?, mtime_ns = ?, ctime_ns = ?, enriched_at = ? WHERE id ="
        " (SELECT f.id FROM media_file f JOIN path p ON p.id = f.path_id JOIN disk d ON d.id = p.disk_id"
        " WHERE d.mount_path || '/' || p.rel_path || '/' || f.filename = ?)",
        (held.st_size, held.st_mtime_ns, held.st_ctime_ns, int(time.time()), str(path)),
    )


def _two_copies(shelf: Shelf, videos: dict[str, bytes]) -> tuple[Path, Path]:
    """A film as a 1080p on disk 1 and a good 720p on disk 2, both scanned and read."""
    release = shelf.movie()
    best = shelf.file(release, 1, _FOLDER, "Film.mkv", video=_FULL_HD, audio=_FRENCH, duration=60_000)
    lesser = shelf.file(release, 2, _FOLDER, "Film.mkv", video=_HD_720, audio=_FRENCH, duration=60_000)
    for path, name in ((best, "1080p"), (lesser, "720p")):
        path.write_bytes(videos[name])
        _scanned(shelf, path)
    return best, lesser


def _rewrite(path: Path, data: bytes) -> None:
    """Put other bytes at *path*, its modification time carried over, as a copy of a file does."""
    held = path.stat()
    path.write_bytes(data)
    os.utime(path, ns=(held.st_atime_ns, held.st_mtime_ns))


def _replaced_by_a_480p(shelf: Shelf, best: Path, small: bytes) -> None:
    """A 480p of the same size and modification time takes the file's place, after its headers were read."""
    _a_second_passes()
    spare = best.stat().st_size - len(small)
    assert spare > 9
    # An EBML void element over what remains: the same size, and still a whole Matroska.
    _rewrite(best, small + b"\xec\x01" + (spare - 9).to_bytes(7, "big") + os.urandom(spare - 9))


def _holed(shelf: Shelf, best: Path) -> None:
    """The header intact, nothing but zeros after 30 %, same size and time; the index scanned and read it."""
    data = best.read_bytes()
    at = int(len(data) * 0.3)
    _rewrite(best, data[:at] + b"\0" * (len(data) - at))
    _scanned(shelf, best)


def _cut(shelf: Shelf, best: Path) -> None:
    """Cut at 70 %, still heavier than the 720p; the index scanned and read it."""
    data = best.read_bytes()
    _rewrite(best, data[: int(len(data) * 0.7)])
    _scanned(shelf, best)


def _unreadable(shelf: Shelf, best: Path) -> None:
    """No read permission, before any scan."""
    best.chmod(0)


def _unreadable_and_scanned(shelf: Shelf, best: Path) -> None:
    """No read permission, the index's times brought up to it."""
    best.chmod(0)
    _scanned(shelf, best)


_DOUBTS = {
    "holed": (_holed, "damaged"),
    "cut": (_cut, "damaged"),
    "unreadable": (_unreadable, None),
    "unreadable and scanned": (_unreadable_and_scanned, "unread"),
}


@pytest.fixture
def readable(shelf: Shelf) -> Iterator[None]:
    """Give every file back its permissions, so that the temporary tree can be removed."""
    yield
    for root in shelf.roots.values():
        for path in root.rglob("*.mkv"):
            path.chmod(0o644)


def _reason(done: dict[str, Any]) -> str | None:
    """Why the one group is kept whole."""
    [group] = done["groups"]
    return str(group["reason"]) if group["reason"] else None


def test_a_sound_1080p_still_takes_a_sound_720p_s_place(shelf: Shelf, videos: dict[str, bytes]) -> None:
    """The proof settles an ordinary group: trial and apply say the same, and the 720p goes."""
    best, lesser = _two_copies(shelf, videos)

    dry = shelf.payload()
    done = shelf.payload("--apply")

    assert (_reason(dry), dry["to_delete"], done["deleted"]) == (None, 1, 1)
    assert best.exists() and not lesser.exists()


@pytest.mark.parametrize("doubt", list(_DOUBTS))
def test_a_best_copy_that_cannot_be_proved_keeps_every_copy(
    shelf: Shelf, videos: dict[str, bytes], readable: None, doubt: str
) -> None:
    """The trial and ``--apply`` give one verdict, and nothing goes."""
    best, lesser = _two_copies(shelf, videos)
    damage, reason = _DOUBTS[doubt]
    damage(shelf, best)

    dry = shelf.payload()
    done = shelf.payload("--apply")

    assert (dry["to_delete"], done["deleted"]) == (0, 0)
    assert _reason(dry) == _reason(done) and _reason(done) is not None
    if reason is not None:
        assert _reason(done) == reason
    assert best.exists() and lesser.exists() and shelf.journal() == []


def test_a_best_copy_replaced_by_a_480p_since_it_was_read_keeps_the_720p(
    shelf: Shelf, videos: dict[str, bytes]
) -> None:
    """Same size, same modification time, before any scan: the change time says it, and its headers are read again."""
    best, lesser = _two_copies(shelf, videos)
    _replaced_by_a_480p(shelf, best, videos["480p"])

    done = shelf.payload("--apply")

    assert done["deleted"] == 0 and _reason(done) is not None
    assert best.exists() and lesser.exists()


@pytest.mark.parametrize("doubt", ["holed", "cut", "replaced since it was read"])
def test_the_video_an_episode_keeps_is_proved_the_same_way(shelf: Shelf, videos: dict[str, bytes], doubt: str) -> None:
    """``--in-folder`` asks the same proof of the file that would stay."""
    [release] = shelf.show(1)
    best = shelf.file(release, 1, _SEASON, "S01E01 - A.mkv", video=_FULL_HD, audio=_FRENCH, duration=60_000)
    lesser = shelf.file(release, 1, _SEASON, "Show.S01E01.mkv", video=_HD_720, audio=_FRENCH, duration=60_000)
    for path, name in ((best, "1080p"), (lesser, "720p")):
        path.write_bytes(videos[name])
        _scanned(shelf, path)
    if doubt == "replaced since it was read":
        _replaced_by_a_480p(shelf, best, videos["480p"])
    else:
        {"holed": _holed, "cut": _cut}[doubt](shelf, best)

    done = shelf.payload("--in-folder", "--apply")

    assert done["deleted"] == 0 and done["episodes"][0]["reason"] is not None
    assert best.exists() and lesser.exists()


@pytest.mark.parametrize("cut", [False, True])
def test_an_avi_cut_short_keeps_every_copy(
    shelf: Shelf, videos: dict[str, bytes], tmp_path_factory: pytest.TempPathFactory, cut: bool
) -> None:
    """Its header still promises the whole length, which the index takes: what it holds is shorter. A sound one settles.

    Args:
        shelf: The library.
        videos: The real videos.
        tmp_path_factory: Where the AVI is made.
        cut: Whether its last 30 % are missing.
    """
    folder = tmp_path_factory.mktemp("avi")
    made = _encode(folder / "best.avi", "1920x1080").read_bytes()
    release = shelf.movie()
    best = shelf.file(release, 1, _FOLDER, "Film.avi", video=_FULL_HD, audio=_FRENCH, duration=60_000)
    lesser = shelf.file(release, 2, _FOLDER, "Film.avi", video=_HD_720, audio=_FRENCH, duration=60_000)
    best.write_bytes(made[: int(len(made) * 0.7)] if cut else made)
    lesser.write_bytes(_encode(folder / "lesser.avi", "1280x720").read_bytes())
    for path in (best, lesser):
        _scanned(shelf, path)

    dry = shelf.payload()
    done = shelf.payload("--apply")

    assert (dry["to_delete"], done["deleted"]) == ((0, 0) if cut else (1, 1))
    assert _reason(dry) == _reason(done) == ("damaged" if cut else None)
    assert best.exists() and lesser.exists() is cut


def test_the_folder_kept_is_held_while_it_is_proved_and_the_others_go(
    shelf: Shelf, videos: dict[str, bytes], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A dispatch filing into the folder that stays would change it under the proof: the deletion waits for it."""
    best, lesser = _two_copies(shelf, videos)
    monkeypatch.setattr(deleting, "LIBRARY_FOLDER_WAIT_S", 0)

    with lock.library_folders_lock([best.parent], shelf.config.paths.data_dir, timeout=0):
        refused = shelf.run("library-keep-best-copy", "--apply")

    assert refused.exit_code == 1, refused.output
    assert "library.locked" in refused.output
    assert best.exists() and lesser.exists()
