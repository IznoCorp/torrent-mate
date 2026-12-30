"""Pre-scrape release preparation — RAR extraction and sample stripping.

Scene releases ship the real video inside a multi-part RAR set
(``release.rar`` + ``release.r00``..``release.rNN``, or
``release.partNN.rar``) alongside a small ``Sample/`` preview clip. The scraper
only understands plain video files, so without preparation it would (a) mistake
the 30-50 MB sample clip for the real episode/feature and (b) never reach the
real video locked inside the archives.

This module runs in the CLEAN sub-step, BEFORE scrape:

- :func:`extract_release_archives` (C): extracts each multi-part RAR set in
  place (next to the archives) so the scraper finds the real video, then
  removes the consumed archive parts once every file the set lists is on the disk,
  whole. Fail-soft — a missing
  ``unrar`` backend or a corrupt archive logs a warning and leaves the archives
  untouched so the downstream ``no_archive_files`` verify check blocks the item
  from dispatch (no silent data loss, no archive ever shipped).
- :func:`strip_sample_artifacts` (A): removes ``Sample/`` directories and
  ``*-sample.*`` clips so no sample survives into scrape or dispatch. Archives
  are deliberately NOT removed here (only on successful extraction) so a failed
  extraction keeps the real content for manual recovery.

Both are idempotent and ``--dry-run`` aware.
"""

from __future__ import annotations

import filecmp
import os
import re
import shutil
import zlib
from collections.abc import Callable, Collection, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from personalscraper.brought_files import LEFT_OUT_EXTENSIONS, NOTABLE_BYTES, BroughtFiles
from personalscraper.core.clips import films_among, read_videos
from personalscraper.core.destruction_port import DestructionPort
from personalscraper.core.media_types import (
    SAMPLE_DIR_NAMES,
    SAMPLE_MAX_BYTES,
    SUBTITLE_EXTENSIONS,
    VIDEO_EXTENSIONS,
    is_archive_filename,
    is_sample_filename,
    is_sample_path,
)
from personalscraper.indexer.destructive_journal import OP_DELETE
from personalscraper.logger import get_logger
from personalscraper.models import StepReport
from personalscraper.naming_patterns import is_merge_landing, merge_landings_in
from personalscraper.process._journal import JournalUnreachable, journaled
from personalscraper.reports.reasons import ReasonParam, StepReason, StepReasonCode, staging_relative
from personalscraper.text_utils import JUNK_FILE_NAMES

log = get_logger("process.extract")

# New-style multi-volume RAR entry/continuation: ``name.partNN.rar``.
_PART_RAR_RE = re.compile(r"\.part(\d+)\.rar$", re.IGNORECASE)

#: The size under which a file named like a sample clip is one (:data:`SAMPLE_MAX_BYTES`).
_SAMPLE_MAX_BYTES = SAMPLE_MAX_BYTES

#: Who the destructive journal names for a removal of this step.
_JOURNAL_ACTOR = "clean"
#: What the destructive journal says of each removal of this step.
_VOLUME_DETAIL = "extracted archive volume removed"
_LANDING_DETAIL = "extraction landing removed"
_SAMPLE_DIR_DETAIL = "sample directory stripped"
_SAMPLE_CLIP_DETAIL = "sample clip stripped"


class _SymlinkMemberError(Exception):
    """A RAR carries a symlink member — rejected as a filesystem-escape risk."""


class _MemberNameTakenError(Exception):
    """A member's name is held, in the release folder, by a file of another content: nothing is written over."""


class _IncompleteSetError(Exception):
    """An extraction ended, and a file the archive lists is missing from what came out, or has not its size."""


@dataclass(frozen=True)
class _Member:
    """A file an archive set lists.

    Attributes:
        path: Where it comes out, below the release's folder.
        size: The size the archive states.
        crc: Its CRC32; ``None`` when the archive gives none (one made with BLAKE2), or only that of a link.
    """

    path: Path
    size: int
    crc: int | None


#: How much of a file is read at once to compute its checksum.
_READ_AT_ONCE: Final = 4 * 1024 * 1024


def _opened(entry: Path) -> tuple[Any, list[_Member]]:
    """Open an archive set, and list the files it holds once its list is known to be whole.

    ``rarfile`` stops at the first header it cannot read, and hands over what it had read so far: the reader is asked
    to raise instead, and what it passes over without an error is refused here.

    Args:
        entry: The set's first volume.

    Returns:
        The reader, and the files the set lists, each where the extraction writes it, its folders left out.

    Raises:
        rarfile.Error: The list cannot be read, or not to its end; or the set holds a file nothing would prove.
        _SymlinkMemberError: A member is a symbolic link.
        OSError: A volume cannot be read.
    """
    import rarfile

    blocks: list[Any] = []
    archive = rarfile.RarFile(str(entry), errors="strict", info_callback=blocks.append)
    infos = archive.infolist()
    if any(info.is_symlink() for info in infos):
        raise _SymlinkMemberError(entry.name)
    if archive.needs_password():
        raise rarfile.PasswordRequired(entry.name)
    _require_the_end(archive.volumelist(), blocks)
    for block in blocks:
        if block.type == rarfile.RAR_BLOCK_FILE and block.flags & rarfile.RAR_FILE_VERSION:
            raise rarfile.BadRarFile("an older version of a file is in the archive, and is not listed")
        if getattr(block, "file_version", None) or getattr(block, "file_flags", 0) & _SIZE_UNKNOWN:
            raise rarfile.BadRarFile("a file of the archive has an older version, or no size")
    files = [info for info in infos if not info.is_dir()]
    if any(info.file_size and info.CRC is None and info.blake2sp_hash is None for info in files):
        raise rarfile.BadRarFile("a file of the archive has no checksum: nothing would prove it")
    return archive, [
        _Member(
            _where(info.filename),
            info.file_size,
            None if info.file_redir else info.CRC,
        )
        for info in files
    ]


#: RAR5's flag of a file whose size was not known when it was packed: the size it states is no size.
_SIZE_UNKNOWN: Final = 0x0008


def _require_the_end(volumes: Sequence[str], blocks: Sequence[Any]) -> None:
    """Refuse a set of which a volume was not read to its end: what comes after is in no list.

    A volume ends with its end block. The archives of RAR 2, and those packed without one, end with the file: their
    last block then reaches the last byte.

    Args:
        volumes: The volumes read.
        blocks: The blocks read in them, in order.

    Raises:
        rarfile.BadRarFile: A volume holds more than was read, or is not the one expected.
        OSError: A volume cannot be read.
    """
    import rarfile

    last = {block.volume: block for block in blocks}
    for index, volume in enumerate(volumes):
        block = last.get(index)
        if block is None:
            raise rarfile.BadRarFile(f"nothing was read in {Path(volume).name}")
        if block.type != rarfile.RAR_BLOCK_ENDARC and block.data_offset + block.add_size != os.stat(volume).st_size:
            raise rarfile.BadRarFile(f"{Path(volume).name} was not read to its end")
    for block in blocks:
        number = getattr(block, "main_volume_number", None)
        if number is not None and number != block.volume:
            raise rarfile.BadRarFile(f"{Path(volumes[block.volume]).name} is not the volume its name says")


def _has_its_size(place: Path, member: _Member) -> bool:
    """Whether a file is there, a plain one, with the size the archive states for a member."""
    try:
        return not place.is_symlink() and place.is_file() and place.stat().st_size == member.size
    except OSError:
        return False


def _is_the_member(place: Path, member: _Member) -> bool:
    """Whether a file that stood there before is a member of a set, by its size AND its CRC32.

    Args:
        place: The file.
        member: The member.

    Returns:
        Whether it is; False for one that cannot be read, or whose set gives no CRC32: a size proves nothing, and
        the set is then extracted and compared byte for byte.
    """
    if member.crc is None or not _has_its_size(place, member):
        return False
    crc = 0
    try:
        with place.open("rb") as file:
            while block := file.read(_READ_AT_ONCE):
                crc = zlib.crc32(block, crc)
    except OSError:
        return False
    return crc == member.crc


def _not_whole(folder: Path, members: Collection[_Member]) -> list[str]:
    """The files of a set that are not in a folder, each on its own, with the size the archive states.

    Args:
        folder: The folder.
        members: The files the set lists.

    Returns:
        Their paths below it, and those of the files that took one another's place (two names a disk does not tell
        apart, or a name listed twice); none when the set is there, whole.
    """
    lacking = [member.path.as_posix() for member in members if not _has_its_size(folder / member.path, member)]
    if lacking:
        return lacking
    by_file: dict[int, list[str]] = {}
    for member in members:
        by_file.setdefault((folder / member.path).stat().st_ino, []).append(member.path.as_posix())
    return [name for names in by_file.values() if len(names) > 1 for name in names]


def _elsewhere(medium: Path, wanted: Collection[Path], is_it: Callable[[Path, Path], bool]) -> dict[Path, Path]:
    """The videos of a set that an earlier run extracted, and that bear another name now.

    Args:
        medium: The medium's folder.
        wanted: The videos looked for, by the path the archive lists.
        is_it: Whether a file is the one looked for.

    Returns:
        Those found, each with the file it is now.
    """
    if not wanted or not medium.is_dir():
        return {}
    videos = sorted(
        one
        for one in medium.rglob("*")
        if _is_video(one) and not any(part.startswith(".") for part in one.relative_to(medium).parts)
    )
    found = {path: next((video for video in videos if is_it(video, path)), None) for path in wanted}
    return {path: video for path, video in found.items() if video is not None}


def _settle_on_disk(files: Iterable[Path]) -> None:
    """Have the disk itself take files just written: a failure it kept for later is raised now.

    Args:
        files: The files.

    Raises:
        OSError: One could not be written.
    """
    for file in files:
        descriptor = os.open(file, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def _is_video(path: Path) -> bool:
    """Whether a file has a video's extension."""
    return path.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS


#: The hidden folder, beside the archives, a set is extracted into before its members take their place.
#: Readers skip dot names; one left by a stopped run holds only that set's own, possibly half-written, members.
_LANDING_PREFIX = ".extracting-"


def _landed_members(landing: Path) -> list[Path]:
    """List the files an extraction wrote in its landing, relative to it.

    Args:
        landing: The landing folder.

    Returns:
        The relative path of each file, sorted.

    Raises:
        OSError: A folder of it cannot be listed: what it holds is unknown.
    """

    def refuse(error: OSError) -> None:
        """Raise what ``os.walk`` passes over."""
        raise error

    return sorted(
        Path(root, name).relative_to(landing)
        for root, _dirs, names in os.walk(landing, onerror=refuse)
        for name in names
    )


def _landings(release_dir: Path, base: str) -> list[Path]:
    """The landings of a set that stand in its folder, left by runs cut short.

    Args:
        release_dir: The release folder.
        base: The set's base stem.

    Returns:
        Them.
    """
    name = f"{_LANDING_PREFIX}{base}"
    return sorted(
        one for one in release_dir.iterdir() if one.name == name or re.fullmatch(rf"{re.escape(name)}~\d+", one.name)
    )


def _new_landing(release_dir: Path, base: str) -> Path:
    """Make a landing of its own for an extraction: one left before may hold the only whole copy of a file.

    Args:
        release_dir: The release folder.
        base: The set's base stem.

    Returns:
        It, empty.

    Raises:
        OSError: It could not be made.
    """
    landing, number = release_dir / f"{_LANDING_PREFIX}{base}", 1
    while os.path.lexists(landing):
        number += 1
        landing = release_dir / f"{_LANDING_PREFIX}{base}~{number}"
    landing.mkdir()
    return landing


def _clear_landing(landing: Path, journal: DestructionPort) -> None:
    """Remove an extraction landing and what it holds: members of the set, still in their archives.

    Args:
        landing: The landing folder; absent is fine.
        journal: The destructive journal the removal is recorded in.

    Raises:
        OSError: The landing could not be removed, or the journal does not answer.
    """
    if not os.path.lexists(landing):
        return
    if landing.is_dir() and not landing.is_symlink() and not _landed_members(landing):
        # Folders only, every member took its place: nothing is destroyed, nothing to trace.
        shutil.rmtree(landing)
        return
    journaled(
        journal,
        op=OP_DELETE,
        path=landing,
        actor=_JOURNAL_ACTOR,
        detail=_LANDING_DETAIL,
        act=lambda: shutil.rmtree(landing),
    )


def _place_landed_members(landing: Path, release_dir: Path, left: Collection[Path] = ()) -> None:
    """Move each extracted member from the landing to its place in the release folder, overwriting nothing.

    A place already held by a file equal to the member, byte for byte, is what the extraction would
    have written: the member is dropped. A place held by anything else refuses the whole set before
    any member moves, so a refused set leaves the release folder as it was.

    Args:
        landing: The landing folder the set was extracted into.
        release_dir: The release folder.
        left: The members left in the landing: the medium holds them under another name.

    Raises:
        _MemberNameTakenError: A member's place is held by something that is not its equal.
        OSError: A member could not be compared or moved.
    """
    members = [one for one in _landed_members(landing) if one not in left]
    equal: set[Path] = set()
    for member in members:
        place = release_dir / member
        if not os.path.lexists(place):
            continue
        if place.is_symlink() or not place.is_file() or not filecmp.cmp(landing / member, place, shallow=False):
            raise _MemberNameTakenError(str(member))
        equal.add(member)
    for member in members:
        if member in equal:
            continue
        place = release_dir / member
        place.parent.mkdir(parents=True, exist_ok=True)
        if os.path.lexists(place):  # appeared since the check: never renamed over
            raise _MemberNameTakenError(str(member))
        os.rename(landing / member, place)


def _why_not_out(error: Exception) -> str:
    """What kept a set from being extracted, as the interface words it.

    Args:
        error: What was raised.

    Returns:
        The cause's code; ``unknown`` for what none names.
    """
    import rarfile

    causes: tuple[tuple[tuple[type[Exception], ...], str], ...] = (
        ((rarfile.RarCannotExec,), "extractor"),
        ((rarfile.PasswordRequired, rarfile.RarWrongPassword, rarfile.NoCrypto), "password"),
        ((_MemberNameTakenError,), "taken"),
        ((JournalUnreachable,), "unknown"),
        ((rarfile.RarWriteError, rarfile.RarCreateError, OSError), "disk"),
        ((rarfile.BadRarFile, rarfile.NotRarFile, rarfile.NeedFirstVolume, rarfile.RarCRCError), "damaged"),
        ((rarfile.RarFatalError,), "damaged"),
    )
    return next((cause for kinds, cause in causes if isinstance(error, kinds)), "unknown")


def _is_first_volume(name: str) -> bool:
    """Check whether a ``.rar`` filename is the entry volume of its set.

    rarfile follows continuation volumes automatically, so only the FIRST
    volume must be opened. Old-style sets start at ``name.rar`` (continuations
    are ``.r00``..``.rNN``, which are not ``*.rar`` files). New-style sets start
    at ``name.part01.rar`` / ``name.part1.rar``.

    Args:
        name: Filename (basename only) ending in ``.rar``.

    Returns:
        ``True`` if this is the entry volume to hand to the extractor.
    """
    part = _PART_RAR_RE.search(name)
    if part:
        return int(part.group(1)) == 1
    return name.casefold().endswith(".rar")


def _medium_of(path: Path, category_dir: Path, holds_media: bool) -> Path:
    """The medium a file of the staging is of: what lies directly in the category, a folder or the file itself.

    Args:
        path: The file, under ``category_dir``.
        category_dir: The category, or one medium's folder.
        holds_media: ``category_dir`` is a category.

    Returns:
        It.
    """
    return category_dir / path.relative_to(category_dir).parts[0] if holds_media else category_dir


def _find_rar_entrypoints(category_dir: Path, *, holds_media: bool = True, medium: Path | None = None) -> list[Path]:
    """Find first-volume ``.rar`` files under a category directory (recursive).

    One named as a sample is a sample's, but for the one that is the release (:func:`_is_the_release`).

    Args:
        category_dir: Movies or TV-shows staging directory.
        holds_media: ``category_dir`` is a category; False for one medium's folder, or one inside it.
        medium: The medium's folder, when ``category_dir`` is one inside it.

    Returns:
        Sorted list of entry-volume ``.rar`` paths (deterministic order).
    """
    found: list[Path] = []
    for f in category_dir.rglob("*.rar"):
        if not f.is_file() or not _is_first_volume(f.name):
            continue
        searched = _medium_of(f, category_dir, holds_media)
        if not is_sample_path(searched, f) or _is_the_release(medium or searched, f):
            found.append(f)
    return sorted(found)


def _is_the_release(medium: Path, archive: Path) -> bool:
    """Say whether an archive named as a sample is the release itself, which nothing else in its medium can be.

    BESIDE ANYTHING THAT MAY BE THE FILM, OR THAT NOBODY KNOWS, it is the sample its name says, and stays packed: its
    video would otherwise be filed over the library's own. So does one in a ``Sample/`` folder.

    Args:
        medium: The medium's folder.
        archive: The archive's first volume.

    Returns:
        True when every other file of the folder is one of its volumes, of a kind known to be no film
        (:func:`_is_no_film`), or proven to have come out of it by a run cut short (:func:`_came_out_of`); False when
        the folder cannot be read whole.
    """
    if any(part.casefold() in SAMPLE_DIR_NAMES for part in archive.relative_to(medium).parts[:-1]):
        return False
    others: list[Path] = []

    def _unread(error: OSError) -> None:
        raise error

    try:
        for root, folders, names in os.walk(medium, onerror=_unread):
            # What a linked folder holds is not walked, and is unknown.
            if any(Path(root, name).is_symlink() for name in folders):
                return False
            others += [Path(root, name) for name in names]
        unexplained = [one for one in others if not _is_a_volume_of(archive, one) and not _is_no_film(one)]
    except OSError:
        return False
    return not unexplained or _came_out_of(archive, unexplained)


#: The kinds that stand beside a film and are never one. Closed: a kind not listed may be the film.
_NO_FILM: Final = LEFT_OUT_EXTENSIONS | SUBTITLE_EXTENSIONS


def _is_no_film(path: Path) -> bool:
    """Whether a file is known to be no film: a small plain one, of a listed kind or left by the system.

    Args:
        path: The file.

    Returns:
        Whether it is; False for any other kind, a big file, or a link.

    Raises:
        OSError: Its size cannot be read.
    """
    listed = path.suffix.lstrip(".").lower() in _NO_FILM or path.name in JUNK_FILE_NAMES or path.name.startswith("._")
    return listed and not path.is_symlink() and path.is_file() and path.stat().st_size < NOTABLE_BYTES


def _is_a_volume_of(archive: Path, path: Path) -> bool:
    """Whether a file is, by its name and its place, a volume of a set: « sample.zip » is none of « sample.rar ».

    Args:
        archive: The set's first volume.
        path: The file.

    Returns:
        Whether it is.
    """
    numbered = r"\.part\d+\.rar" if _PART_RAR_RE.search(archive.name) else r"\.(?:rar|[r-z]\d{2,3})"
    name = re.compile(re.escape(_archive_set_base(archive.name)) + numbered, re.IGNORECASE)
    return path.parent == archive.parent and name.fullmatch(path.name) is not None


def _came_out_of(archive: Path, files: Collection[Path]) -> bool:
    """Say whether files are what an earlier run brought out of an archive, by the archive's own list.

    A file put down is proven by its size and its checksum. One of a set that gives no CRC32 is only supposed here, at
    its place and with its size: the extraction then compares it byte for byte, and refuses the set when it differs.
    One in the hidden landing of this very set may be half-written: it stands where the archive lists it, no longer.

    Args:
        archive: The archive's first volume.
        files: The files to account for.

    Returns:
        True when each is. An archive that cannot be read accounts for its landing alone: the extraction refuses it
        in turn, touching nothing, and says why.
    """
    release_dir = archive.parent
    try:
        landings = _landings(release_dir, _archive_set_base(archive.name))
        landed = {one: landing for one in files for landing in landings if landing in one.parents}
        try:
            listed = _opened(archive)[1]
        except Exception as exc:  # noqa: BLE001 — rarfile raises of every kind; what is not proven stays packed
            log.info("process_sample_archive_unread", archive=archive.name, error=f"{type(exc).__name__}: {exc}")
            return len(landed) == len(files)
        return all(
            any(
                (landed[one] / member.path == one and not one.is_symlink() and one.stat().st_size <= member.size)
                if one in landed
                else _is_the_member(one, member)
                or (member.crc is None and release_dir / member.path == one and _has_its_size(one, member))
                for member in listed
            )
            for one in files
        )
    except OSError:
        return False


def _archive_set_base(name: str) -> str:
    """Return the base stem of a RAR-set entry volume.

    ``release.part01.rar`` → ``release``; ``release.rar`` → ``release``. Used to
    locate the set's ``.sfv`` sidecar for set-scoped removal.

    Args:
        name: Entry-volume filename (basename only).

    Returns:
        The set's base stem.
    """
    part = _PART_RAR_RE.search(name)
    if part:
        return name[: part.start()]
    if name.casefold().endswith(".rar"):
        return name[:-4]
    return Path(name).stem


def _has_real_video(directory: Path, members: Collection[Path] = ()) -> bool:
    """Check whether a directory holds a non-sample video file (non-recursive).

    Args:
        directory: Release directory to inspect — the extracted video lands
            directly next to the archives.
        members: What came out of the archives.

    Returns:
        ``True`` if a non-sample video file exists directly in ``directory``, or if one of a film's size came out alone
        under a sample's name (the film « Sample »).
    """
    videos = [f for f in directory.iterdir() if f.is_file() and f.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS]
    # The archives stand beside: only what came out of them may be the film under a sample's name.
    if any(not is_sample_path(directory, f) for f in videos):
        return True
    came_out = {member.name for member in members}
    return any(f.name in came_out for f in films_among(directory, videos))


def _holds_subtitles_only(members: list[Path]) -> bool:
    """Say whether an extracted set was a release's subtitles: a scene release packs them apart, in ``Subs/``.

    Args:
        members: What came out of the set.

    Returns:
        True when a subtitle, or the archive its images are in, is among them, and no video: a set that held a
        video is judged by that video.
    """
    kinds = [member.suffix.lstrip(".").lower() for member in members]
    return not any(kind in VIDEO_EXTENSIONS for kind in kinds) and any(
        kind in SUBTITLE_EXTENSIONS or is_archive_filename(member.name)
        for kind, member in zip(kinds, members, strict=True)
    )


def _remove_extracted_set(volumes: list[Path], base: str, release_dir: Path, journal: DestructionPort) -> None:
    """Delete ONLY the just-extracted set's volumes (+ its ``.sfv``).

    Set-scoped (not directory-scoped) so a sibling RAR set in the same release
    directory — a 2-CD movie, or a season pack with one set per episode flat in
    one folder — is never destroyed before it is extracted (DEV #1 / review
    BUG-1). Failures are logged, never raised.

    Args:
        volumes: The exact volume files of the extracted set (``rf.volumelist()``).
        base: The set's base stem, for the ``{base}.sfv`` sidecar.
        release_dir: Directory holding the set.
        journal: The destructive journal: each volume's removal is recorded before and after it.
    """
    targets = list(volumes)
    sfv = release_dir / f"{base}.sfv"
    if sfv.exists():
        targets.append(sfv)
    for f in targets:
        try:
            if f.exists():
                journaled(
                    journal,
                    op=OP_DELETE,
                    path=f,
                    actor=_JOURNAL_ACTOR,
                    detail=_VOLUME_DETAIL,
                    act=f.unlink,
                )
        except OSError as exc:
            log.warning("process_extract_part_remove_failed", filename=f.name, exc_info=True, error=str(exc))


@dataclass(frozen=True)
class _BroughtOut:
    """What became of a set whose every file was accounted for.

    Attributes:
        volumes: Its volumes.
        members: The paths it lists.
        out: The videos this run brought out.
        renamed: The videos the medium holds under another name, each with the file it is now.
    """

    volumes: list[Path]
    members: list[Path]
    out: list[Path]
    renamed: dict[Path, Path]


def _bring_out(entry: Path, medium: Path, journal: DestructionPort, brought: BroughtFiles | None) -> _BroughtOut:
    """Bring out of a set what the medium does not hold yet, and account for each file it lists.

    Args:
        entry: The set's first volume.
        medium: The medium's folder.
        journal: The destructive journal.
        brought: Where what the release holds beside its video is recorded.

    Returns:
        What became of it. With no video renamed, each file the set lists is in its place, whole, and on the disk.

    Raises:
        Exception: The set cannot be read whole or extracted, a file is missing or cut short, or a name is taken.
            Nothing of it was placed, unless a file moved could not be read back; its archives stay.
    """
    release_dir, base = entry.parent, _archive_set_base(entry.name)
    archive, listed = _opened(entry)
    by_path = {one.path: one for one in listed}
    volumes, paths = [Path(one) for one in archive.volumelist()], [one.path for one in listed]
    absent = [one for one in paths if _is_video(one) and not os.path.lexists(release_dir / one)]
    renamed = _elsewhere(medium, absent, lambda file, path: _is_the_member(file, by_path[path]))
    owed = [one for one in listed if one.path not in renamed and not _is_the_member(release_dir / one.path, one)]
    out: list[Path] = []
    if owed and not (renamed and not any(_is_video(one.path) for one in owed)):
        names = {one.path for one in owed}
        landing = _new_landing(release_dir, base)
        try:
            # Beside the archives, never over them: a member takes its place only when it is free, or holds its equal.
            archive.extractall(
                path=str(landing), members=[one for one in archive.infolist() if _where(one.filename) in names]
            )
            if lacking := _not_whole(landing, owed):
                raise _IncompleteSetError(", ".join(lacking))
            if brought is not None:
                brought.note(landing, release_dir.name)
            # A set that gives no CRC32 says which video was renamed only once it is out.
            unknown = [one for one in absent if one in names]
            twins = _elsewhere(medium, unknown, lambda file, path: _same_bytes(file, landing / path))
            renamed |= twins
            if not renamed or any(_is_video(one) and one not in twins for one in names):
                _place_landed_members(landing, release_dir, twins)
        finally:
            _clear_landing(landing, journal)
        out = [one for one in unknown if one not in twins]
    here = [one for one in listed if one.path not in renamed]
    if not renamed or out:
        if lacking := _not_whole(release_dir, here):
            raise _IncompleteSetError(", ".join(lacking))
        _settle_on_disk(release_dir / one.path for one in here)
    if not renamed and listed:
        for landing in _landings(release_dir, base):
            _clear_landing(landing, journal)
    return _BroughtOut(volumes, paths, out, renamed)


def _where(name: str) -> Path:
    """Where the extraction writes a member, below the release's folder.

    Args:
        name: Its name in the archive.

    Returns:
        The path.
    """
    from rarfile import sanitize_filename

    return Path(sanitize_filename(name, os.path.sep, False))


def _same_bytes(one: Path, other: Path) -> bool:
    """Whether two files hold the same bytes; False when one cannot be read."""
    try:
        return filecmp.cmp(one, other, shallow=False)
    except OSError:
        return False


def extract_release_archives(
    category_dir: Path,
    dry_run: bool = False,
    *,
    journal: DestructionPort,
    brought: BroughtFiles | None = None,
    holds_media: bool = True,
) -> StepReport:
    """Extract multi-part RAR sets in place before scrape (DEV #1 C).

    For every entry-volume ``.rar`` found under ``category_dir``, extracts the
    contained files next to the archive (so the scraper's recursive video
    discovery finds the real video) and removes ONLY that set's consumed volumes
    on success. Idempotence is structural: once a set is extracted its volumes
    are removed, so a finished release has no entry volume left and re-runs are a
    no-op — while a partial extraction or a sibling set keeps its entry volume and is
    extracted again. A set an earlier, interrupted run had extracted is recognised by
    its files, each of the size and CRC32 the archive states, and consumed.

    Safety guards (review-hardened):
    - Set-scoped removal (never deletes a sibling set's archives — BUG-1).
    - Symlink members are rejected (a malicious target can escape the release
      dir; ``rarfile`` does not sanitize symlink targets).
    - Nothing is written over: the set is extracted in a hidden landing beside the
      archives, and a member whose name is held by a file of another content
      refuses the set (the file and the archives stay).
    - A SET IS REMOVED ONLY ONCE ITS LIST WAS READ TO THE END, EVERY VOLUME OF IT, AND EVERY
      FILE IT LISTS IS ON THE DISK, with the size the archive states: the set may be the only
      copy, and a video that stood there before says nothing of it. A backend that exits 0
      with a file missing or cut short keeps its source, and what came out is not placed.
    - Nor is it removed when no video is there and what came out is not the release's
      subtitles (``Subs/*.rar``, whose own archive of images is then extracted in turn).
    - A set of which a video bears another name now (an earlier run extracted it, and the
      scrape named it) is not removed: its other videos are brought out, that one is not
      extracted a second time, and it is said.
    Fail-soft throughout: a missing ``unrar`` backend, a corrupt/locked archive,
    a symlink member, or a no-video result logs a warning, leaves the archives in
    place, and counts as an error, tried again by the next run — the ``no_archive_files`` verify check then
    blocks the item from dispatch.

    Args:
        category_dir: Movies or TV-shows staging directory, or one medium's folder.
        dry_run: If True, log intended extractions without extracting.
        holds_media: ``category_dir`` is a category; False for one medium's folder.
        journal: The destructive journal the consumed volumes' removals are recorded in.
        brought: Where what an archive holds beside its video is recorded as the release's; ``None`` records nothing.

    Returns:
        StepReport with ``success_count`` = archives extracted (or that would be
        extracted in dry-run) and ``error_count`` = extraction failures.
    """
    report = StepReport(name="extract")
    if not category_dir.exists():
        return report

    entries = _find_rar_entrypoints(category_dir, holds_media=holds_media)
    # The list grows: an archive that came out of another is extracted after it.
    for entry in entries:
        release_dir = entry.parent
        if not entry.exists():
            # A prior iteration's set-scoped removal already consumed this set.
            continue

        if dry_run:
            log.info("process_extract_would_extract", archive=entry.name, directory=release_dir.name)
            report.success_count += 1
            report.reasons.append(StepReason(StepReasonCode.CLEAN_WOULD_EXTRACT, {"name": entry.name}))
            continue

        medium = _medium_of(entry, category_dir, holds_media)
        try:
            done = _bring_out(entry, medium, journal, brought)
        except Exception as exc:  # rarfile.Error subclasses + OSError + symlink + a taken name (fail-soft)
            log.warning(
                "process_extract_failed",
                archive=entry.name,
                directory=release_dir.name,
                exc_info=True,
                error=f"{type(exc).__name__}: {exc}",
            )
            report.error_count += 1
            reason = StepReason(
                StepReasonCode.CLEAN_EXTRACT_FAILED,
                {"name": entry.name, "errorClass": type(exc).__name__, "cause": _why_not_out(exc)},
            )
            if isinstance(exc, _IncompleteSetError):
                reason = StepReason(StepReasonCode.CLEAN_EXTRACT_INCOMPLETE, {"name": entry.name, "files": str(exc)})
            report.reasons.append(reason)
            continue

        if done.renamed:
            files = ", ".join(sorted(file.name for file in done.renamed.values()))
            log.warning("process_extract_renamed_since", archive=entry.name, files=files, out=len(done.out))
            report.error_count += 1
            reason = StepReason(StepReasonCode.CLEAN_EXTRACT_RENAMED, {"name": entry.name, "file": files})
            if done.out:
                names = ", ".join(one.name for one in done.out)
                reason = StepReason(
                    StepReasonCode.CLEAN_EXTRACT_PARTLY, {"name": entry.name, "out": names, "file": files}
                )
            report.reasons.append(reason)
            continue

        # Every file the set lists is there, whole. With no video at all, what the set is for is unknown: it stays.
        members = done.members
        if not members or (not _has_real_video(release_dir, members) and not _holds_subtitles_only(members)):
            log.warning("process_extract_no_video", archive=entry.name, directory=release_dir.name)
            report.error_count += 1
            report.reasons.append(StepReason(StepReasonCode.CLEAN_EXTRACT_NO_VIDEO, {"name": entry.name}))
            continue

        _remove_extracted_set(done.volumes, _archive_set_base(entry.name), release_dir, journal)
        found = _find_rar_entrypoints(release_dir, holds_media=False, medium=medium)
        entries += [one for one in found if one not in entries]
        log.info("process_extract_done", archive=entry.name, directory=release_dir.name)
        report.success_count += 1
        report.reasons.append(StepReason(StepReasonCode.CLEAN_EXTRACTED, {"name": entry.name}))

    return report


def _is_sample_clip(path: Path) -> bool:
    """Say whether a file is a sample clip: a sample's name AND a clip's size.

    Args:
        path: The file.

    Returns:
        True when its name marks a sample and it weighs under :data:`_SAMPLE_MAX_BYTES`; False when its
        size cannot be read (an unknown is kept).
    """
    if not is_sample_filename(path.name):
        return False
    try:
        return path.stat().st_size < _SAMPLE_MAX_BYTES
    except OSError:
        return False


def _holds_more_than_a_preview(directory: Path) -> bool:
    """Say whether a directory may hold more than a preview: a file, or archives together, at or above a clip's size.

    Args:
        directory: The directory, searched whole.

    Returns:
        True when a file in it, whatever its kind, or its archives taken together weigh :data:`_SAMPLE_MAX_BYTES` or
        more (nothing read what they hold), or when any folder, entry type or size in it cannot be read (an unknown is
        kept). Symbolic links are not followed.
    """
    archives = 0
    # Not rglob: it skips a folder it cannot list without an error, so a full video behind it would read
    # as absent and the directory would go.
    folders = [directory]
    try:
        while folders:
            with os.scandir(folders.pop()) as entries:
                for entry in entries:
                    if entry.is_dir(follow_symlinks=False):
                        folders.append(Path(entry.path))
                    elif entry.is_file(follow_symlinks=False):
                        size = entry.stat(follow_symlinks=False).st_size
                        archives += size if is_archive_filename(entry.name) else 0
                        if max(size, archives) >= _SAMPLE_MAX_BYTES:
                            return True
    except OSError:
        return True
    return False


def _record_strip_failure(report: StepReport, rel: Path, params: dict[str, ReasonParam], exc: OSError) -> None:
    """Count and name a sample artifact that could not be removed.

    Args:
        report: The strip's report, updated in place.
        rel: The artifact, relative to the directory being stripped.
        params: The reason's parameters naming the artifact.
        exc: Why the removal failed.
    """
    log.warning("process_sample_strip_failed", path=str(rel), exc_info=True, error=str(exc))
    report.error_count += 1
    report.reasons.append(
        StepReason(StepReasonCode.CLEAN_SAMPLE_STRIP_FAILED, {**params, "errorClass": type(exc).__name__})
    )


def strip_sample_artifacts(
    category_dir: Path,
    dry_run: bool = False,
    *,
    journal: DestructionPort,
    holds_media: bool = True,
    staging_dir: Path | None = None,
) -> StepReport:
    """Remove scene ``Sample/`` directories and ``*-sample.*`` clips (DEV #1 A).

    Runs before scrape so no sample clip can be matched as an episode/feature or
    survive into dispatch. Only sample artifacts are removed; archive parts are
    left in place (they are removed only on successful extraction) so a failed
    extraction preserves the real content for manual recovery.

    Args:
        category_dir: Movies or TV-shows staging directory.
        dry_run: If True, log intended removals without deleting.
        journal: The destructive journal: each removal is recorded before and after it.
        holds_media: ``category_dir`` is a category, its direct children media folders: a medium named
            « Proof » or « Sample » is never stripped (N-2). False when ``category_dir`` is one medium
            (a tunnel's), whose direct ``Sample/`` is a release's.
        staging_dir: The staging root a reason names a removed path from;
            ``category_dir``'s parent when not given.

    Returns:
        StepReport with ``success_count`` = sample artifacts removed (or that
        would be removed in dry-run) and ``error_count`` = removals that failed.
    """
    report = StepReport(name="sample_strip")
    if not category_dir.exists():
        return report
    root = staging_dir or category_dir.parent

    # Remove sample directories first (deepest-first so nested cases are safe).
    sample_dirs = sorted(
        (
            d
            for d in category_dir.rglob("*")
            if d.is_dir() and d.name.casefold() in SAMPLE_DIR_NAMES and not (holds_media and d.parent == category_dir)
        ),
        key=lambda d: len(d.parts),
        reverse=True,
    )
    for sample_dir in sample_dirs:
        if not sample_dir.exists():
            continue
        rel = sample_dir.relative_to(category_dir)
        params: dict[str, ReasonParam] = {"path": staging_relative(sample_dir, root)}
        # ``None``: a folder in it cannot be listed. What it hides is unknown, and the full-video guard below keeps
        # it whole (``_holds_more_than_a_preview`` answers True on any listing error, row 776).
        landings = ([sample_dir] if is_merge_landing(sample_dir) else merge_landings_in(sample_dir)) or []
        if landings:
            # An interrupted merge's landing may hold the only copy: said, its folder never removed (wave 3, W3).
            log.warning("process_sample_merge_landing_kept", path=str(rel), landings=[str(f) for f in landings])
            continue
        if _holds_more_than_a_preview(sample_dir):
            # A name is no proof of a preview: a directory holding a real video stays, told.
            log.info("process_sample_dir_kept", path=str(rel))
            report.reasons.append(StepReason(StepReasonCode.CLEAN_SAMPLE_DIR_KEPT, params))
            continue
        if dry_run:
            log.info("process_sample_would_strip", path=str(rel))
            report.success_count += 1
            report.reasons.append(StepReason(StepReasonCode.CLEAN_WOULD_STRIP_SAMPLE, params))
            continue
        try:
            journaled(
                journal,
                op=OP_DELETE,
                path=sample_dir,
                actor=_JOURNAL_ACTOR,
                detail=_SAMPLE_DIR_DETAIL,
                act=lambda: shutil.rmtree(sample_dir),  # noqa: B023 — called at once
            )
            log.info("process_sample_stripped", path=str(rel))
            report.success_count += 1
            report.reasons.append(StepReason(StepReasonCode.CLEAN_SAMPLE_STRIPPED, params))
        except OSError as exc:
            _record_strip_failure(report, rel, params, exc)

    # Remove loose ``*-sample.*`` files not inside a Sample/ dir (those are
    # already handled by the directory removal above — skip them so dry-run does
    # not double-count and real runs do not chase deleted paths).
    for f in sorted(category_dir.rglob("*")):
        if not f.is_file() or not _is_sample_clip(f):
            continue
        if is_merge_landing(f):
            # An interrupted merge's landing may hold the only copy: said, never removed (wave 3, W3).
            log.warning("process_sample_merge_landing_kept", path=str(f))
            continue
        medium = _medium_of(f, category_dir, holds_media)
        if any(part.casefold() in SAMPLE_DIR_NAMES for part in f.relative_to(medium).parts[:-1]):
            continue
        if not f.exists():
            continue
        rel = f.relative_to(category_dir)
        # Its medium's folder says whether it is a sample: alone there, it may be the film. A lone file is a medium.
        try:
            known = medium != f and f in read_videos(medium).clips
        except OSError as exc:
            log.warning("process_sample_folder_unread", path=str(rel), error=str(exc))
            known = False
        if not known:
            log.warning("process_sample_kept", path=str(rel))
            report.reasons.append(StepReason(StepReasonCode.CLEAN_SAMPLE_KEPT, {"path": staging_relative(f, root)}))
            continue
        params = {"path": staging_relative(f, root)}
        if dry_run:
            log.info("process_sample_would_strip", path=str(rel))
            report.success_count += 1
            report.reasons.append(StepReason(StepReasonCode.CLEAN_WOULD_STRIP_SAMPLE, params))
            continue
        try:
            journaled(journal, op=OP_DELETE, path=f, actor=_JOURNAL_ACTOR, detail=_SAMPLE_CLIP_DETAIL, act=f.unlink)
            log.info("process_sample_stripped", path=str(rel))
            report.success_count += 1
            report.reasons.append(StepReason(StepReasonCode.CLEAN_SAMPLE_STRIPPED, params))
        except OSError as exc:
            _record_strip_failure(report, rel, params, exc)

    return report
