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
  removes the consumed archive parts on success. Fail-soft — a missing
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
from collections.abc import Collection
from pathlib import Path

from personalscraper.brought_files import BroughtFiles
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
from personalscraper.process._journal import journaled
from personalscraper.reports.reasons import ReasonParam, StepReason, StepReasonCode, staging_relative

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


#: The hidden folder, beside the archives, a set is extracted into before its members take their place.
#: Readers skip dot names; one left by a stopped run holds only that set's own, possibly half-written, members.
_LANDING_PREFIX = ".extracting-"


def _landed_members(landing: Path) -> list[Path]:
    """List the files an extraction wrote in its landing, relative to it.

    Args:
        landing: The landing folder.

    Returns:
        The relative path of each file, sorted.
    """
    return sorted(Path(root, name).relative_to(landing) for root, _dirs, names in os.walk(landing) for name in names)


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


def _place_landed_members(landing: Path, release_dir: Path) -> None:
    """Move each extracted member from the landing to its place in the release folder, overwriting nothing.

    A place already held by a file equal to the member, byte for byte, is what the extraction would
    have written: the member is dropped. A place held by anything else refuses the whole set before
    any member moves, so a refused set leaves the release folder as it was.

    Args:
        landing: The landing folder the set was extracted into.
        release_dir: The release folder.

    Raises:
        _MemberNameTakenError: A member's place is held by something that is not its equal.
        OSError: A member could not be compared or moved.
    """
    members = _landed_members(landing)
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


def _find_rar_entrypoints(category_dir: Path, *, holds_media: bool = True) -> list[Path]:
    """Find first-volume ``.rar`` files under a category directory (recursive).

    Args:
        category_dir: Movies or TV-shows staging directory.
        holds_media: ``category_dir`` is a category; False for one medium's folder, or one inside it.

    Returns:
        Sorted list of entry-volume ``.rar`` paths (deterministic order).
    """
    return sorted(
        f
        for f in category_dir.rglob("*.rar")
        if f.is_file() and not is_sample_path(_medium_of(f, category_dir, holds_media), f) and _is_first_volume(f.name)
    )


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
    no-op — while a partial extraction, a sibling set, or a redundant loose video
    next to still-present archives keeps its entry volume and is (re-)extracted so
    the archives are always consumed (and never left to block dispatch).

    Safety guards (review-hardened):
    - Set-scoped removal (never deletes a sibling set's archives — BUG-1).
    - Symlink members are rejected (a malicious target can escape the release
      dir; ``rarfile`` does not sanitize symlink targets).
    - Nothing is written over: the set is extracted in a hidden landing beside the
      archives, and a member whose name is held by a file of another content
      refuses the set (the file and the archives stay).
    - Archives are removed only after a real video is verified present, or once
      what came out is the release's subtitles (``Subs/*.rar``, whose own archive of
      images is then extracted in turn): a backend that exits 0 without producing
      either keeps its source.
    Fail-soft throughout: a missing ``unrar`` backend, a corrupt/locked archive,
    a symlink member, or a no-video result logs a warning, leaves the archives in
    place, and counts as an error — the ``no_archive_files`` verify check then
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

        base = _archive_set_base(entry.name)
        landing = release_dir / f"{_LANDING_PREFIX}{base}"
        try:
            import rarfile

            with rarfile.RarFile(str(entry)) as rf:
                if any(info.is_symlink() for info in rf.infolist()):
                    raise _SymlinkMemberError(entry.name)
                volumes = [Path(v) for v in rf.volumelist()]
                # Extracted beside the archives, never over them: a member takes its place only when
                # that place is free, or holds its equal.
                _clear_landing(landing, journal)
                landing.mkdir()
                rf.extractall(path=str(landing))
            if brought is not None:
                brought.note(landing, release_dir.name)
            members = _landed_members(landing)
            _place_landed_members(landing, release_dir)
            _clear_landing(landing, journal)
        except Exception as exc:  # rarfile.Error subclasses + OSError + symlink + a taken name (fail-soft)
            try:
                _clear_landing(landing, journal)
            except OSError as landing_exc:
                log.warning("process_extract_landing_left", directory=release_dir.name, error=str(landing_exc))
            log.warning(
                "process_extract_failed",
                archive=entry.name,
                directory=release_dir.name,
                exc_info=True,
                error=f"{type(exc).__name__}: {exc}",
            )
            report.error_count += 1
            report.reasons.append(
                StepReason(StepReasonCode.CLEAN_EXTRACT_FAILED, {"name": entry.name, "errorClass": type(exc).__name__})
            )
            continue

        # Only delete the archives once a real video, or the release's subtitles, are verified present.
        if not _has_real_video(release_dir, members) and not _holds_subtitles_only(members):
            log.warning("process_extract_no_video", archive=entry.name, directory=release_dir.name)
            report.error_count += 1
            report.reasons.append(StepReason(StepReasonCode.CLEAN_EXTRACT_NO_VIDEO, {"name": entry.name}))
            continue

        _remove_extracted_set(volumes, base, release_dir, journal)
        entries += [one for one in _find_rar_entrypoints(release_dir, holds_media=False) if one not in entries]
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


def _holds_full_size_video(directory: Path) -> bool:
    """Say whether a directory holds a video that is not a clip: a video at or above the clip size.

    Args:
        directory: The directory, searched whole.

    Returns:
        True when a video in it weighs :data:`_SAMPLE_MAX_BYTES` or more, or when any folder, entry type or
        size in it cannot be read (an unknown is kept). Symbolic links are not followed.
    """
    # Not rglob: it skips a folder it cannot list without an error, so a full video behind it would read
    # as absent and the directory would go.
    try:
        with os.scandir(directory) as entries:
            for entry in entries:
                if entry.is_dir(follow_symlinks=False):
                    if _holds_full_size_video(Path(entry.path)):
                        return True
                elif (
                    entry.is_file(follow_symlinks=False)
                    and Path(entry.name).suffix.lstrip(".").lower() in VIDEO_EXTENSIONS
                    and entry.stat(follow_symlinks=False).st_size >= _SAMPLE_MAX_BYTES
                ):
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
        # it whole (``_holds_full_size_video`` answers True on any listing error, row 776).
        landings = ([sample_dir] if is_merge_landing(sample_dir) else merge_landings_in(sample_dir)) or []
        if landings:
            # An interrupted merge's landing may hold the only copy: said, its folder never removed (wave 3, W3).
            log.warning("process_sample_merge_landing_kept", path=str(rel), landings=[str(f) for f in landings])
            continue
        if _holds_full_size_video(sample_dir):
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
