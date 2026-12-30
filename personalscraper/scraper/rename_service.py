"""Extracted scraper service module."""

from __future__ import annotations

import errno
import filecmp
import os
import re
import sqlite3
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from personalscraper._fs_utils import is_apple_double, name_key
from personalscraper.core.clips import read_videos
from personalscraper.core.folder_renames import merging_folder, rename_folder
from personalscraper.core.media_types import (
    SUBTITLE_EXTENSIONS,
    VIDEO_EXTENSIONS,
    is_archive_filename,
    is_extras_path,
    is_sample_path,
)
from personalscraper.core.path_forms import fold_text
from personalscraper.core.video_length import outlasted_short_of, played_minutes, video_minutes
from personalscraper.core.whole_work import Doubt, doubt_of
from personalscraper.indexer.destructive_journal import OP_DELETE, OP_OVERWRITE
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import (
    CASE_RENAME_MARK,
    MERGE_LANDING_PREFIX,
    SEASON_DIR_RE,
    before_case_rename,
    is_merge_landing,
)
from personalscraper.reports.reasons import ReasonParam, StepReason, StepReasonCode
from personalscraper.text_utils import JUNK_FILE_NAMES

if TYPE_CHECKING:
    from personalscraper.core.destruction_port import DestructionPort
    from personalscraper.core.filing_port import FiledRecords
    from personalscraper.scraper._shared import ScrapeResult
    from personalscraper.written_files import WrittenFiles

log = get_logger("scraper")

#: The name a merged item lands under beside what it replaces, before it takes its place.
_LANDING_PREFIX = MERGE_LANDING_PREFIX
#: What the destructive journal says of a merge, by the name of the folder merged away.
_MERGE_DETAIL = "scrape merge of {}"
#: What the destructive journal says of a residual release folder removed.
_RELEASE_DIR_DETAIL = "residual release folder removed"
#: What it says of a file left under the former title, by the name of the one that bears the new title.
_STALE_DETAIL = "left under the former title, beside {}"
#: The checksum list a release comes with: the clean removes it too.
_CHECKSUMS = ".sfv"

_FOLDER_PATTERN = re.compile(r"^(.+?)\s*\((\d{4})\)\s*$")
_SXXEXX_RE = re.compile(r"S(\d+)E(\d+)", re.IGNORECASE)
_EPISODE_STRICT_RE = re.compile(r"^S\d{2}E\d{2}(?:-E\d{2,})? - .+\.\w+$")
_EPISODE_FALLBACK_RE = re.compile(r"^S\d{2}E0*(\d+) - Episode 0*\1\.\w+$", re.IGNORECASE)


@dataclass(frozen=True)
class JoinsStaged:
    """What lets a show a person identified join the folder its medium already has in the staging (:func:`_join`).

    Attributes:
        ids: The provider ids the person gave it, by NFO field (``tvdb_id``); its own sheet is not written yet.
        enter: Holds the other folder until the scrape ends; raises when another journey works on it, nothing moved.
    """

    ids: Mapping[str, str]
    enter: Callable[[Path], None]


def _names_in_both(folder: Path, other: Path) -> list[str]:
    """The videos and the subtitles whose name two shows' folders both hold, at any depth.

    Which episode each is, or whether they are one file twice, the name does not say.

    Args:
        folder: A folder.
        other: Another.

    Returns:
        Their names as *folder* spells them, sorted; samples aside.

    Raises:
        OSError: A folder cannot be listed whole.
    """

    def named(show: Path) -> dict[str, str]:
        """Read the names of one folder, by the one spelling two of them are compared in."""
        return {
            fold_text(file.name): file.name
            for file in _listed_files(show)
            if file.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS | SUBTITLE_EXTENSIONS
            and not is_sample_path(show, file)
        }

    there = named(other)
    return sorted(name for key, name in named(folder).items() if key in there)


def _move_into(folder: Path, place: Path) -> None:
    """Move a folder whole to a place nothing holds: one rename, done or not done.

    Args:
        folder: The folder.
        place: Its new path, on the same disk.

    Raises:
        OSError: The place is taken, or the rename failed: the folder is where it was.
    """
    if os.path.lexists(place):
        raise FileExistsError(errno.EEXIST, "the place is taken", str(place))
    folder.rename(place)


def _join(current: Path, target: Path, joins: JoinsStaged, result: ScrapeResult) -> bool:
    """Put a show's folder whole, as the release it is, inside the folder its medium has in the staging.

    No file is replaced, and none is moved alone: the folder keeps its name and what it holds, one rename puts it
    there, and the scrape then places its episodes as those of any release's folder.

    Args:
        current: The folder a person identified.
        target: The staged folder that bears the show's name.
        joins: The ids the person gave, and what holds the target.
        result: Given the refusal, if any.

    Returns:
        Whether it joined; ``False`` with nothing moved.

    Raises:
        OSError: A folder cannot be read, or the rename failed: nothing moved.
    """
    from personalscraper.process._identity import merge_refusal  # noqa: PLC0415 — process imports this module

    joins.enter(target)
    names: dict[str, ReasonParam] = {"name": current.name, "newName": target.name}
    refusal = merge_refusal("tvshow", current, target, joins.ids)
    if refusal is not None:
        result.error = f"Merge refused, identity unverified: {refusal}"
        result.code = StepReasonCode.SCRAPE_MERGE_IDENTITY_UNVERIFIED
        result.refusal = StepReason(result.code, names)
        log.warning("staged_folder_join_refused", source=current.name, dest=target.name, reason=refusal)
        return False
    # A folder named as a bonus or a sample one would hide its episodes from every reading of the show.
    inside = target / current.name / "file"
    hidden = is_extras_path(target, inside) or is_sample_path(target, inside)
    place = target / (f"{target.name} - {current.name}" if hidden else current.name)
    taken = [place.name] if os.path.lexists(place) else _names_in_both(current, target)
    if taken:
        result.error = f"Merge refused, both folders hold: {', '.join(taken)}"
        result.code = StepReasonCode.SCRAPE_JOIN_NAME_TAKEN
        result.refusal = StepReason(result.code, {**names, "files": taken})
        log.warning("staged_folder_join_name_taken", source=current.name, dest=target.name, files=taken)
        return False
    rename_folder(current, target, lambda old, _new: _move_into(old, place))
    result.merged = True
    log.info("staged_folder_joined", source=current.name, dest=target.name)
    return True


def _doubt_beside(item: Path, dest: Path) -> Doubt | None:
    """Why a video does not take the place of the one of its name.

    Args:
        item: The one that arrives.
        dest: The one that is there.

    Returns:
        The doubt; ``None`` when it may.
    """
    doubt = doubt_of(played_minutes(item), video_minutes(dest))
    return Doubt.ARRIVAL_UNREAD if doubt is None and outlasted_short_of(item, dest) else doubt


def _merge_dirs(source: Path, target: Path) -> tuple[int, int]:
    """Merge contents of source directory into target, then remove source.

    Files in source that already exist in target are replaced
    (source always wins), once the source's item has moved in beside
    them: a refused move destroys nothing. Subdirectories are merged recursively.
    A file never replaces a directory, nor a directory a file (R-2): the item
    stays in source and counts failed. So does a video that is not whole beside the one of its
    name (:func:`~personalscraper.core.whole_work.doubt_of`). A ``samefile`` that cannot answer is no
    merge (R-10). Per-item errors are logged and skipped — the merge continues
    with remaining items. Source is only removed if fully emptied.

    Args:
        source: Directory to merge from (removed only if fully emptied).
        target: Directory to merge into (must exist).

    Returns:
        Tuple of (moved_count, failed_count).
    """
    import shutil as _shutil

    # Same-directory guard: on a case-insensitive filesystem (macOS APFS) a
    # case-only rename target ALIASES the source (``Flow (2024)`` vs
    # ``FLOW (2024)`` are the same directory), so "merging" would walk the
    # source items, see each dest as "already existing" (it IS the source
    # item), unlink it — destroying the only copy — then rmdir the emptied
    # source. Callers must use ``_rename_dir_case_safe`` for that case; this
    # guard makes the mistake harmless instead of data-destroying.
    try:
        if source.samefile(target):
            log.warning("merge_dirs_same_directory_skipped", source=str(source), target=str(target))
            return 0, 0
    except OSError as exc:
        # R-10: unknown is not « distinct ». A merge into a target that cannot be told apart from the
        # source could unlink each item against itself; nothing moves, and the whole source counts failed.
        log.warning("merge_dirs_identity_unknown", source=str(source), target=str(target), error=str(exc))
        return 0, 1

    moved = 0
    failed = 0
    # A landing an interrupted merge left holds a file put aside: said by name, never overwritten.
    try:
        for left in target.glob(f"{_LANDING_PREFIX}*"):
            log.warning("merge_landing_found", landing=str(left))
    except OSError as exc:
        log.warning("merge_landing_scan_failed", target=str(target), error=str(exc))
    for item in source.iterdir():
        dest = target / item.name
        try:
            if item.is_dir() and dest.is_dir():
                # Recursive merge for subdirectories (e.g. Saison 01/)
                sub_moved, sub_failed = _merge_dirs(item, dest)
                moved += sub_moved
                failed += sub_failed
            elif dest.exists() and item.is_dir() != dest.is_dir():
                # R-2: a file meeting a directory (or the reverse) is no copy of it; replacing one by the
                # other would remove a whole tree, or a file, that the source does not hold.
                failed += 1
                log.warning("merge_item_kind_mismatch", item=item.name, dest=str(dest))
            elif (
                dest.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS
                and dest.exists()
                and (doubt := _doubt_beside(item, dest)) is not None
            ):
                failed += 1
                log.warning("merge_video_not_whole", item=item.name, dest=str(dest), doubt=doubt.value)
            elif dest.exists():
                # Move first, beside what it replaces: a refused move leaves both where they were.
                # The landing name never starts with « ._ »: an item named « _… » would otherwise land
                # as an AppleDouble sidecar, which every listing filters out and enforce removes.
                landing = dest.with_name(f"{_LANDING_PREFIX}{dest.name}")
                if os.path.lexists(landing):
                    # An earlier merge's landing is in the way: it may hold the only copy, so nothing moves.
                    failed += 1
                    log.warning("merge_landing_in_the_way", item=item.name, landing=str(landing))
                    continue
                _shutil.move(str(item), str(landing))
                # Both are files here (a kind mismatch never reaches this branch): no tree is removed.
                dest.unlink()
                landing.rename(dest)
                moved += 1
            else:
                _shutil.move(str(item), str(dest))
                moved += 1
        except (OSError, _shutil.Error) as exc:
            failed += 1
            log.warning("merge_item_failed", item=item.name, dest=str(dest), error=str(exc))
    # Remove empty source after merge — preserve if items remain
    try:
        if source.exists() and not any(source.iterdir()):
            source.rmdir()
    except OSError as exc:
        log.warning("merge_source_rmdir_failed", source=source.name, error=str(exc))
    if failed:
        log.warning(
            "merge_partial",
            source=source.name,
            target=target.name,
            moved=moved,
            failed=failed,
        )
    return moved, failed


def _rename_dir_case_safe(source: Path, target: Path) -> Path:
    """Rename a directory, handling case-only renames on case-insensitive filesystems.

    A case-only rename goes through a second name. The folder is never left on it: when the second rename is
    refused it takes its former name back, and one a crash left there is named back at the next start
    (:func:`name_back`, and the crash-recovery sweep).

    Args:
        source: The folder.
        target: Its new path, in the same parent.

    Returns:
        *target*.

    Raises:
        OSError: The rename was refused: the folder has its former name, unless the disk refused that too,
            which the error then names.
    """
    try:
        only_case = target.exists() and source.samefile(target)
    except OSError as exc:
        log.info("rename_target_unread", source=source.name, dest=target.name, error=str(exc))
        only_case = False
    if not only_case:
        source.rename(target)
        return target
    tmp = source.with_name(f"{source.name}{CASE_RENAME_MARK}")
    suffix = 1
    while tmp.exists():
        tmp = source.with_name(f"{source.name}{CASE_RENAME_MARK}-{suffix}")
        suffix += 1
    source.rename(tmp)
    try:
        tmp.rename(target)
    except OSError as exc:
        try:
            tmp.rename(source)
        except OSError as stuck:
            log.error("case_rename_left_halfway", folder=str(tmp), former=source.name, error=str(stuck))
            raise OSError(f"{exc}; the folder is left named {tmp.name!r}: {stuck}") from exc
        raise
    return target


def name_back(folder: Path) -> bool:
    """Give a folder its name back when a crash left it half-way through a case-only rename.

    Args:
        folder: The folder by the name its records hold: nothing may be there.

    Returns:
        Whether it is there again. ``False`` when nothing is left under a half-way name, or several folders
        are and nothing says which.

    Raises:
        OSError: The parent cannot be listed, or the rename was refused.
    """
    left = [one for one in folder.parent.iterdir() if before_case_rename(one.name) == folder.name and one.is_dir()]
    if len(left) != 1 or os.path.lexists(folder):
        return False
    rename_folder(left[0], folder)
    log.warning("case_rename_named_back", folder=str(folder), found=left[0].name)
    return True


def rename_filed(current: Path, new_path: Path, filings: FiledRecords | None) -> None:
    """Rename a library folder with what is recorded of it, or leave both as they were.

    Args:
        current: The folder.
        new_path: Its new name.
        filings: The records naming it by its path; ``None`` when they could not be opened.

    Raises:
        OSError: The rename failed, or the records cannot follow: the folder keeps its name.
    """
    if filings is None:
        raise OSError("its seeding records cannot be read, so they could not follow it")
    renamed = False
    try:
        with filings.moving_filed(current, new_path):
            _rename_dir_case_safe(current, new_path)
            renamed = True
    except sqlite3.Error as exc:
        if renamed:
            _rename_dir_case_safe(new_path, current)
        raise OSError(f"its seeding records could not follow it: {exc}") from exc


def apply_canonical_dir_rename(
    current: Path,
    canonical_name: str,
    *,
    dry_run: bool,
    result: ScrapeResult,
    media_type: str,
    journal: DestructionPort,
    staging_dir: Path | None = None,
    filings: FiledRecords | None = None,
    joins: JoinsStaged | None = None,
) -> Path:
    """Rename a media directory to its canonical name (case-safe, NFC-aware).

    The ONE folder rename/merge/case-safe block shared by the movie and TV
    write-back (SCRAPER-04), folded out of the two hand-synchronised copies in
    ``movie_service`` / ``tv_service_write``. Compares ``current.name`` against
    *canonical_name* under NFC normalisation (macOS stores filenames in NFD,
    Python strings are typically NFC — a naive compare treats them as different
    and triggers a rename-into-self merge that empties the folder), then applies
    one of:

    * **no change** — names already match → returns *current* unchanged.
    * **dry-run** — logs the intended action and returns *current*.
    * **target absent** — a plain case-safe rename.
    * **target present, same dir** — a case-only rename on a case-insensitive
      filesystem (``Flow (2024)`` vs ``FLOW (2024)`` alias the same inode) →
      two-step case-safe rename, NEVER a merge (a merge would walk the source,
      see each dest as "already existing", unlink it against itself and destroy
      the only copy of the video).
    * **target present, distinct dir** — merge *current* into it (source wins),
      recording a warning on partial failure, only when both folders' NFO ids
      are read and equal (R-2, the guard of ``process``'s merges); else no merge,
      ``SCRAPE_MERGE_IDENTITY_UNVERIFIED``. The merge is journaled first (K-1),
      and ``result.merged`` says it happened; ``result.merged_one_onto_one`` says each side
      held exactly one root video before it (R-1).
    * **target present, ``samefile`` failing** — no merge, an error (R-10):
      unknown is not « distinct ».

    A LIBRARY FOLDER (one outside *staging_dir*) IS NEVER MERGED: the folder that holds the name keeps its files,
    whatever the two NFOs say. A merge there would replace a library video with no deletion permit asked, and the
    NFO read is the one before the scrape, so it names the identity the folder is leaving. ``result.folder_taken``
    names the folder in the way. Its plain rename takes its seeding records along (*filings*), or does not happen.

    On an :class:`OSError` the message is recorded on ``result.error`` and
    *current* is returned unchanged — the caller MUST check ``result.error`` and
    abort. On a successful move ``result.media_path`` is set to the new path.

    Args:
        current: The media directory as it currently exists on disk.
        canonical_name: The desired canonical folder name (already sanitised).
        dry_run: When True, only log the intended action (no filesystem change).
        result: The :class:`ScrapeResult` to update (``media_path`` on success,
            ``error`` on OS failure, ``warnings`` on partial merge).
        media_type: ``"movie"`` or ``"tvshow"``: which NFO the identity guard reads.
        journal: The destructive journal the merge is recorded in.
        staging_dir: The staging root: a folder outside it is the library's. ``None`` when there is none (a scraper
            built without a config): every folder is then a staged one.
        filings: What is recorded of a library folder by its path; ``None`` refuses to rename one.
        joins: For a show a person identified, which joins the target without replacing a file (:func:`_join`): its
            ids, read when *current* has no sheet of its own, and what holds the target. ``None`` when nobody
            asserted its identity.

    Returns:
        The resulting directory path — the new path on a successful rename/merge,
        else *current* (no-op, dry-run, or error).
    """
    if unicodedata.normalize("NFC", current.name) == unicodedata.normalize("NFC", canonical_name):
        return current

    new_path = current.parent / canonical_name
    if dry_run:
        action = "merge into" if new_path.exists() else "rename"
        log.info("media_folder_would_rename", action=action, source=current.name, dest=canonical_name)
        return current

    from personalscraper.process._identity import merge_refusal  # noqa: PLC0415 — process imports this module
    from personalscraper.process._journal import journaled, merge_failure  # noqa: PLC0415

    in_library = staging_dir is not None and not current.is_relative_to(staging_dir)
    try:
        if new_path.exists():
            # Case-only rename trap (macOS case-insensitive FS): the target
            # ALIASES the source, so merging would unlink each item against
            # itself. Same-dir → two-step case-safe rename, never a merge.
            # R-10: a samefile that cannot answer raises here, into the refusal below.
            is_same_dir = current.samefile(new_path)
            if is_same_dir:
                if in_library:
                    rename_filed(current, new_path, filings)
                else:
                    rename_folder(current, new_path, _rename_dir_case_safe)
                log.info("media_folder_renamed", source=current.name, dest=canonical_name)
            elif in_library:
                result.error = f"Rename refused, another library folder is named {canonical_name!r}"
                result.code = StepReasonCode.SCRAPE_RENAME_FAILED
                result.folder_taken = canonical_name
                log.warning("library_folder_name_taken", source=current.name, dest=canonical_name)
                return current
            elif joins is not None:
                if not _join(current, new_path, joins, result):
                    return current
            else:
                refusal = merge_refusal(media_type, current, new_path)
                if refusal is not None:
                    result.error = f"Merge refused, identity unverified: {refusal}"
                    result.code = StepReasonCode.SCRAPE_MERGE_IDENTITY_UNVERIFIED
                    log.warning("media_folder_merge_refused", source=current.name, dest=canonical_name, reason=refusal)
                    return current
                # R-1: each side's root videos are counted before the merge; a second video may go only
                # when each side held exactly one (the same film twice), never one the target already held.
                paired = media_type == "movie" and _holds_one_root_video(current) and _holds_one_root_video(new_path)
                with merging_folder(current, new_path):
                    moved, merge_failed = journaled(
                        journal,
                        op=OP_OVERWRITE,
                        path=new_path,
                        actor="scrape",
                        detail=_MERGE_DETAIL.format(current.name),
                        act=lambda: _merge_dirs(current, new_path),
                        failure=merge_failure(current),
                    )
                result.merged = True
                result.merged_one_onto_one = paired and not merge_failed
                log.info("media_folder_merged", source=current.name, dest=canonical_name, items=moved)
                if merge_failed:
                    result.warnings.append(f"Partial merge: {merge_failed} item(s) failed")
                    result.reasons.append(StepReason(StepReasonCode.SCRAPE_MERGE_INCOMPLETE, {"count": merge_failed}))
        else:
            if in_library:
                rename_filed(current, new_path, filings)
            else:
                rename_folder(current, new_path, _rename_dir_case_safe)
            log.info("media_folder_renamed", source=current.name, dest=canonical_name)
    except OSError as exc:
        result.error = f"Rename/merge failed: {exc}"
        result.code, result.error_class = StepReasonCode.SCRAPE_RENAME_FAILED, type(exc).__name__
        log.error("media_folder_rename_failed", source=current.name, dest=canonical_name, error=str(exc))
        return current

    result.media_path = new_path
    return new_path


#: A sheet or an image: only the record of what the application wrote tells its own from a person's.
_SHEETS_AND_IMAGES = frozenset({".nfo", ".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tbn"})


def _superseded(stale: Path, fresh: Path, written: WrittenFiles) -> bool:
    """Whether a file under the former title is lost to no one, now that one bears the new title.

    Args:
        stale: The file under the former title.
        fresh: The one of the same name under the new title.
        written: The record of what the application wrote.

    Returns:
        For a sheet or an image, whether the application wrote it; for anything else (a video, a subtitle),
        whether both hold the same bytes.

    Raises:
        OSError: A file or the record cannot be read: nothing is proven.
    """
    if stale.is_symlink() or is_merge_landing(stale):
        return False
    if stale.suffix.lower() in _SHEETS_AND_IMAGES:
        return written.wrote(stale)
    return fresh.is_file() and filecmp.cmp(stale, fresh, shallow=False)


def _cleanup_stale_files(
    directory: Path, old_prefix: str, new_prefix: str, *, written: WrittenFiles, journal: DestructionPort
) -> int:
    """Remove stale files with old title prefix when sanitized versions exist.

    After a folder rename (e.g., stripping ':'), old artwork/NFO files
    may remain alongside the new sanitized versions. This function removes
    the old duplicates only when a corresponding new file exists and
    :func:`_superseded` proves nothing is lost, each removal journaled first.

    Args:
        directory: Directory to scan for stale files.
        old_prefix: The old title prefix (e.g., "Title : Subtitle").
        new_prefix: The new sanitized prefix (e.g., "Title Subtitle").
        written: The record of what the application wrote.
        journal: The destructive journal each removal is recorded in; a file stays when it does not answer.

    Returns:
        Number of stale files removed.
    """
    from personalscraper.process._journal import journaled  # noqa: PLC0415 — process imports this module

    if old_prefix == new_prefix:
        return 0

    removed = 0
    for f in list(directory.iterdir()):
        if not f.is_file() or not f.name.startswith(old_prefix):
            continue
        # Build the expected sanitized equivalent
        new_name = new_prefix + f.name[len(old_prefix) :]
        target = directory / new_name
        if not target.exists():
            continue
        # A FILE MAY NOT VOUCH FOR ITSELF. macOS is case-insensitive, so when
        # the two prefixes differ ONLY by case — « Wargames » scraped as
        # « WarGames » — the sanitized equivalent of
        # `Wargames.1983.…-RiFiFi.mkv` IS that same inode. `exists()` answers
        # True, the guard « only remove the old copy once the new one is there »
        # reads as satisfied, and the unlink destroys the ONLY copy. That is how
        # a 12.6 GB film came out of the pipeline as an NFO and two posters.
        #
        # `samefile` compares device and inode, so it tells a genuine duplicate
        # from a file meeting itself under another spelling.
        if target.samefile(f):
            log.info("stale_file_kept_same_inode", filename=f.name, target=new_name)
            continue
        try:
            if not _superseded(f, target, written):
                log.info("stale_file_kept_unproven", filename=f.name, target=new_name)
                continue
            journaled(
                journal, op=OP_DELETE, path=f, actor="scrape", detail=_STALE_DETAIL.format(new_name), act=f.unlink
            )
            log.info("stale_file_removed", filename=f.name)
            removed += 1
        except OSError as exc:
            log.warning("stale_file_remove_failed", filename=f.name, error=str(exc))
    return removed


def _holds_one_root_video(folder: Path) -> bool:
    """Whether a film folder holds exactly one root video, as R-1 counts them; ``False`` when unlisted.

    Args:
        folder: The film's folder.

    Returns:
        Whether it does: a folder that cannot be listed proves nothing.
    """
    from personalscraper.scraper._root_videos import root_feature_videos  # noqa: PLC0415 — it imports this module's peers

    try:
        return len(root_feature_videos(folder)) == 1
    except OSError as exc:
        log.warning("merge_root_videos_unlisted", folder=str(folder), error=str(exc))
        return False


def _listed_files(folder: Path) -> list[Path]:
    """Every non-directory entry under *folder*, raising when any folder of it cannot be listed.

    ``rglob`` skips a folder it cannot list without a word (Python 3.12); a listing that failed is
    never « nothing found » (R-6).

    Args:
        folder: The folder to walk.

    Returns:
        The entries that are not directories, judged by the listing's names.

    Raises:
        OSError: A folder under *folder* could not be listed.
    """

    def _raise(exc: OSError) -> None:
        raise exc

    files: list[Path] = []
    for root, _dirs, names in os.walk(folder, onerror=_raise):
        files.extend(Path(root) / name for name in names)
    return files


def _keeping(subdir: Path, files: list[Path], written: WrittenFiles, samples: frozenset[Path]) -> list[Path]:
    """The files of a release folder a removal may not take: what is neither the release's leftover nor ours.

    Args:
        subdir: The release folder.
        files: What it holds, at every depth, once no episode, subtitle nor archive is left in it.
        written: The record of what the application wrote.
        samples: Its videos that are samples.

    Returns:
        All the application did not write, but the sheet bearing the folder's own name: an image, another sheet, a
        file of an unknown kind. A sample, a system's junk and a checksum list keep nothing.

    Raises:
        OSError: A file or the record cannot be read: nothing is proven.
    """
    # A linked folder is no file of the listing, and no release leaves one.
    keeping = [entry for entry in subdir.rglob("*") if entry.is_symlink() and entry.is_dir()]
    for file in files:
        suffix = file.suffix.lower()
        if file.is_symlink():
            theirs = True
        elif file.name in JUNK_FILE_NAMES or is_apple_double(file.name) or suffix == _CHECKSUMS:
            theirs = False
        elif suffix == ".nfo" and name_key(file.stem).casefold() == name_key(subdir.name).casefold():
            theirs = False
        elif file in samples:
            theirs = False
        else:
            # A show's folder joined to another brings its hint and its sheet set aside: ours by the record too.
            theirs = not written.wrote(file)
        if theirs:
            keeping.append(file)
    return keeping


def _cleanup_empty_release_dirs(
    show_dir: Path, *, staging_dir: Path | None, journal: DestructionPort, written: WrittenFiles
) -> int:
    """Remove release-group subdirectories with no video files.

    After episodes are moved to Saison XX/ directories, the original
    release-group subdirectories (e.g., Show.S01E01.1080p.WEB-GROUP/)
    may be left empty or contain only residual NFOs. This function
    removes them if they have no video, no subtitle, no archive and
    nothing a person may have put there (:func:`_keeping`), at any
    depth, each removal journaled first (K-1). A folder that stays
    does not keep the show from being filed.

    Skips hidden directories (.actors/) and season directories (Saison XX/).
    Never runs on a show outside the staging (R-6: « Corriger » scrapes a filed
    library folder), and keeps a folder any part of which cannot be listed.

    Args:
        show_dir: Path to the TV show directory.
        staging_dir: The staging root: a show outside it is never cleaned. ``None`` checks nothing
            (a scraper built without a config).
        journal: The destructive journal each removal is recorded in.
        written: The record of what the application wrote.

    Returns:
        Number of directories removed.
    """
    import shutil

    from personalscraper.process._journal import journaled  # noqa: PLC0415 — process imports this module

    if staging_dir is not None and not show_dir.is_relative_to(staging_dir):
        log.info("release_dir_cleanup_skipped_outside_staging", show=str(show_dir))
        return 0
    removed = 0
    for subdir in list(show_dir.iterdir()):
        if not subdir.is_dir():
            continue
        if subdir.name.startswith("."):
            continue
        if SEASON_DIR_RE.match(subdir.name):
            continue
        try:
            files = _listed_files(subdir)
        except OSError as exc:
            log.warning("release_dir_unlistable_kept", directory=subdir.name, error=str(exc))
            continue
        landings = [f for f in files if is_merge_landing(f)]
        if landings:
            # An interrupted merge's landing may hold the only copy: said, its folder never removed (wave 3, W3).
            log.warning("release_dir_merge_landing_kept", directory=subdir.name, landings=[str(f) for f in landings])
            continue
        # Keep the subdir if it still holds a REAL (non-sample) video — sample
        # clips no longer count as content (DEV #1) so a sample-only leftover
        # release dir is removed here.
        # A sample is one beside its episode, wherever in the show that one now is: alone, it may be the episode.
        try:
            clips = read_videos(show_dir).clips
        except OSError as exc:
            log.warning("release_dir_unlistable_kept", directory=subdir.name, error=str(exc))
            continue
        samples = frozenset(f for f in files if f in clips and is_sample_path(show_dir, f))
        if any(f.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS and f not in samples for f in files):
            continue
        # Subtitles left behind by the episode move are content the show still needs (R-6).
        if any(f.suffix.lstrip(".").lower() in SUBTITLE_EXTENSIONS for f in files):
            log.warning("release_dir_subtitles_retained", directory=subdir.name, files=[f.name for f in files])
            continue
        # Preserve a subdir that still holds un-extracted archives: extraction
        # failed (or never ran), and deleting it would destroy the only copy of
        # the real content. The no_archive_files verify check blocks dispatch so
        # the operator can extract it manually (DEV #1 safety net).
        if any(is_archive_filename(f.name) for f in files):
            log.warning("release_dir_archive_retained", directory=subdir.name, files=[f.name for f in files])
            continue
        try:
            keeping = _keeping(subdir, files, written, samples)
        except OSError as exc:
            log.warning("release_dir_unproven_kept", directory=subdir.name, error=str(exc))
            continue
        if keeping:
            log.info("release_dir_kept", directory=subdir.name, files=[f.name for f in keeping])
            continue
        non_video_files = [f.name for f in files]
        if non_video_files:
            log.warning("release_dir_residual_files", directory=subdir.name, files=non_video_files)
        try:
            journaled(
                journal,
                op=OP_DELETE,
                path=subdir,
                actor="scrape",
                detail=_RELEASE_DIR_DETAIL,
                act=lambda: shutil.rmtree(subdir),  # noqa: B023 — called at once
            )
            log.info("release_dir_removed", directory=subdir.name)
            removed += 1
        except OSError as exc:
            log.warning("release_dir_remove_failed", directory=subdir.name, error=str(exc))
    return removed
