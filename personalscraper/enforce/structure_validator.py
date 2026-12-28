"""Validate and fix directory structure for staging media items.

Checks NFO count, artwork duplicates, season structure, and torrent
residuals. Fixes what can be fixed, reports what can't.
"""

import re
from dataclasses import dataclass, field
from pathlib import Path

from personalscraper.conf.models.config import Config
from personalscraper.conf.sandbox_guard import assert_all_within_sandbox
from personalscraper.conf.staging import find_by_file_type, folder_name
from personalscraper.config import Settings
from personalscraper.core.destruction_port import DestructionPort
from personalscraper.core.event_bus import EventBus
from personalscraper.core.media_types import FileType
from personalscraper.enforce._items import media_folders
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import SEASON_DIR_RE, is_merge_landing, season_number_from_dir
from personalscraper.nfo_utils import is_nfo_complete
from personalscraper.pipeline_events import ItemProgressed
from personalscraper.reports.reasons import StepReason, StepReasonCode
from personalscraper.text_utils import sanitize_filename
from personalscraper.written_files import WrittenFiles

log = get_logger("enforce.structure")
#: Artwork is an image: a file of another kind is never grouped, nor unlinked, for what its name holds.
_IMAGE_SUFFIXES = frozenset({".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tbn"})
#: The counter a file manager appends to a copy (``Film-poster (1).jpg``): the marker still ends the stem. A
#: year (``Film-poster (2019).jpg``) is not a counter: four digits never match.
_COPY_COUNTER_RE = re.compile(r" \(\d{1,3}\)$")
_ARTWORK_SUFFIXES = (
    "-poster",
    "-fanart",
    "-banner",
    "-landscape",
    "-clearlogo",
    "-clearart",
    "-discart",
    "-thumb",
)


@dataclass
class StructureResult:
    """Result of validating/fixing structure for one media item.

    Attributes:
        path: Absolute path to the media directory.
        media_type: Either ``"movie"`` or ``"tvshow"``.
        action: Summary outcome — ``"validated"``, ``"repaired"``, or
            ``"error"``.
        fixes: List of human-readable descriptions of changes made.
        warnings: Non-fatal issues that did not prevent validation.
        fix_reasons: The code of each fix, in the order of ``fixes``.
        reasons: The code of each warning, in the order of ``warnings``.
    """

    path: Path
    media_type: str  # "movie" or "tvshow"
    action: str  # "validated", "repaired", "error"
    fixes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    fix_reasons: list[StepReason] = field(default_factory=list)
    reasons: list[StepReason] = field(default_factory=list)


@dataclass(frozen=True)
class _OwnFiles:
    """What the validation removes files with: the application's own only, each removal journaled first.

    Attributes:
        written: The record of what the application wrote.
        journal: The destructive journal; without one nothing is removed.
        dry_run: Whether the pass only says what it would do.
    """

    written: WrittenFiles
    journal: DestructionPort | None
    dry_run: bool

    def remove(self, path: Path, why: str) -> bool:
        """Remove a file that no longer serves.

        Args:
            path: The file.
            why: Why it no longer serves, for the journal.

        Returns:
            Whether it went, or would in a dry run; ``False`` when it stays: it is not the application's, or
            that could not be read, or the journal does not answer.
        """
        if self.journal is None:
            log.warning("enforce_structure_no_journal_kept", path=str(path))
            return False
        try:
            if self.dry_run:
                return self.written.wrote(path)
            return self.written.remove_own(path, self.journal, actor="enforce", detail=why)
        except OSError as exc:
            log.warning("enforce_structure_removal_refused", path=str(path), exc_info=True, error=str(exc))
            return False


def validate_structure(
    settings: Settings,
    config: Config,
    dry_run: bool = False,
    *,
    bus: EventBus,
    item: Path | None = None,
    kept: frozenset[Path] = frozenset(),
    destruction: DestructionPort | None = None,
) -> list[StructureResult]:
    """Validate and fix directory structure for all staging items.

    Iterates over every top-level directory in ``{movies_dir}/`` and
    ``{tvshows_dir}/``, running the appropriate validation logic for each.
    Fixes are applied in-place unless *dry_run* is ``True``.

    F8 real lifecycle: an ``ItemProgressed(status="started")`` is emitted on
    *bus* for each media directory BEFORE its validation/repair runs. The
    terminal ``ItemProgressed`` + report counters are recorded by
    ``run_enforce`` from the returned results.

    Args:
        settings: Pipeline configuration (reserved for future use).
        config: Application config used to resolve staging_dir and category folder names.
        dry_run: When ``True``, report planned fixes without modifying
            the filesystem.
        bus: Required in-process EventBus for the per-item ``started`` events.
        item: One medium folder to validate alone; ``None`` (default) validates
            every media directory of both categories.
        kept: Files an earlier step of the same pass kept on purpose (both sides of a sanitized-name
            collision): never removed here.
        destruction: The destructive journal each removal is recorded in first; ``None`` removes nothing.

    Returns:
        One :class:`StructureResult` per media directory scanned.

    Raises:
        SandboxGuardError: In a sandbox, a category directory is outside the
            sandbox's marked, mounted roots.
    """
    results: list[StructureResult] = []
    staging = config.paths.staging_dir
    own = _OwnFiles(WrittenFiles(config.app_db_path), destruction, dry_run)

    movies_dir = staging / folder_name(find_by_file_type(config, FileType.MOVIE))
    if movies_dir.exists():
        # Sandbox guard (a no-op in prod): validation repairs and purges under each category dir.
        assert_all_within_sandbox(config, movies_dir)
        for folder in media_folders(movies_dir, item):
            bus.emit(ItemProgressed(step="enforce", item=folder.name, status="started"))
            results.append(_validate_movie(folder, dry_run, own, kept))

    tvshows_dir = staging / folder_name(find_by_file_type(config, FileType.TVSHOW))
    if tvshows_dir.exists():
        assert_all_within_sandbox(config, tvshows_dir)
        for folder in media_folders(tvshows_dir, item):
            bus.emit(ItemProgressed(step="enforce", item=folder.name, status="started"))
            results.append(_validate_tvshow(folder, dry_run, own, kept))

    return results


def _validate_movie(
    movie_dir: Path, dry_run: bool, own: _OwnFiles, kept: frozenset[Path] = frozenset()
) -> StructureResult:
    """Validate a single movie directory.

    Checks:
    - Extra NFO files (keeps ``{Title}.nfo``, removes the residuals the application wrote).
    - Duplicate artwork of the same type (keeps the canonically-named
      file, removes the rest the application wrote).

    A sheet or an image nothing records as the application's stays: neither keeps the film from being filed.

    Args:
        movie_dir: Path to the movie directory (e.g. ``Film (2025)/``).
        dry_run: When ``True``, report planned fixes without touching
            the filesystem.
        own: What removes a file of the application's own.
        kept: Files an earlier step of the same pass kept on purpose: never removed as an extra NFO or a
            duplicate artwork.

    Returns:
        A :class:`StructureResult` for this movie directory.
    """
    result = StructureResult(path=movie_dir, media_type="movie", action="validated")

    # Derive expected NFO name from the folder name — strip year suffix first.
    title = re.sub(r"\s*\(\d{4}\)\s*$", "", movie_dir.name).strip()
    expected_nfo = sanitize_filename(title) + ".nfo"

    # --- Extra NFO handling ----------------------------------------------
    # Operator invariant: the pipeline must NEVER overwrite an identification.
    # A NFO that parses and carries a <uniqueid> IS an identification. If it is
    # mis-named (e.g. a manual resolve wrote "Title (Year).nfo" instead of the
    # canonical "Title.nfo"), REPAIR it by renaming to the canonical name rather
    # than deleting it — never leaving the item un-identified. Only genuinely
    # residual NFOs the application itself wrote (read, then unparseable / no <uniqueid>) are removed; an
    # unreadable one is kept, and so is one a person or a release put there.
    canonical_nfo = movie_dir / expected_nfo
    for nfo in list(movie_dir.glob("*.nfo")):
        if nfo.name == expected_nfo:
            continue
        try:
            nfo.read_bytes()
        except OSError as exc:
            # A sheet that cannot be read says nothing about what it holds: never judged residual, kept.
            log.warning("enforce_structure_nfo_unreadable", name=nfo.name, error=str(exc))
            result.warnings.append(_NFO_UNREADABLE.format(name=nfo.name))
            result.reasons.append(
                StepReason(StepReasonCode.ENFORCE_NFO_UNREADABLE, {"name": movie_dir.name, "file": nfo.name})
            )
            continue
        if is_merge_landing(nfo):
            # An interrupted merge's landing may hold the only copy: said, never removed (wave 3, W3).
            log.warning("enforce_structure_merge_landing_kept", path=str(nfo))
            result.warnings.append(_LANDING_KEPT.format(path=nfo))
            result.reasons.append(_landing_kept_reason(movie_dir, nfo))
            continue
        if nfo in kept:
            # A name collision of this pass kept it, both sides told: never removed behind it (wave 3).
            result.warnings.append(_NFO_COLLISION_KEPT.format(name=nfo.name))
            result.reasons.append(_collision_kept_reason(movie_dir, nfo))
            continue
        if is_nfo_complete(nfo):
            # A valid identification under a non-canonical name.
            if not canonical_nfo.exists():
                if not dry_run:
                    try:
                        nfo.rename(canonical_nfo)
                    except OSError as exc:
                        log.warning("enforce_structure_nfo_rename_failed", name=nfo.name, exc_info=True, error=str(exc))
                        continue
                result.fixes.append(f"Renamed NFO to canonical: {nfo.name} -> {expected_nfo}")
                result.fix_reasons.append(
                    StepReason(
                        StepReasonCode.ENFORCE_NFO_RENAMED,
                        {"name": movie_dir.name, "file": nfo.name, "newName": expected_nfo},
                    )
                )
            # else: a canonical NFO already exists — keep this valid one untouched
            # (never destroy an identification; a duplicate is harmless).
            continue
        # A residual NFO (no identification) goes only when the application wrote it.
        if not own.remove(nfo, "a sheet beside the film's own, naming no medium"):
            continue
        result.fixes.append(f"Removed extra NFO: {nfo.name}")
        result.fix_reasons.append(
            StepReason(StepReasonCode.ENFORCE_EXTRA_NFO_REMOVED, {"name": movie_dir.name, "file": nfo.name})
        )

    # --- Duplicate artwork removal ----------------------------------------
    # Group files by artwork type suffix so we can detect duplicates.
    artwork_by_type: dict[str, list[Path]] = {}
    for f in movie_dir.iterdir():
        if not f.is_file() or f.suffix.lower() not in _IMAGE_SUFFIXES:
            continue
        if is_merge_landing(f):
            # An interrupted merge's landing may hold the only copy: said, never a duplicate (wave 3, W3).
            log.warning("enforce_structure_merge_landing_kept", path=str(f))
            result.warnings.append(_LANDING_KEPT.format(path=f))
            result.reasons.append(_landing_kept_reason(movie_dir, f))
            continue
        for suffix in _ARTWORK_SUFFIXES:
            if _COPY_COUNTER_RE.sub("", f.stem).endswith(suffix):
                artwork_by_type.setdefault(suffix, []).append(f)
                break

    for art_type, files in artwork_by_type.items():
        if len(files) <= 1:
            continue

        # Canonical name is ``{sanitized_title}{art_type}.{ext}`` — prefer
        # the file whose stem matches exactly; fall back to the first file.
        expected_stem = sanitize_filename(title) + art_type
        keep = next((f for f in files if f.stem == expected_stem), files[0])

        for f in files:
            if f == keep:
                continue
            if f in kept:
                # A name collision of this pass kept it, both sides told: never removed behind it.
                result.warnings.append(_ARTWORK_COLLISION_KEPT.format(name=f.name))
                result.reasons.append(_collision_kept_reason(movie_dir, f))
                continue
            if not own.remove(f, f"a second image of its type, beside {keep.name}"):
                continue
            result.fixes.append(f"Removed duplicate artwork: {f.name} (kept {keep.name})")
            result.fix_reasons.append(
                StepReason(
                    StepReasonCode.ENFORCE_DUPLICATE_ARTWORK_REMOVED,
                    {"name": movie_dir.name, "file": f.name, "kept": keep.name},
                )
            )

    if result.fixes:
        result.action = "repaired"
    return result


def _landing_kept_reason(media_dir: Path, landing: Path) -> StepReason:
    """Give the code of a merge landing a removal kept.

    Args:
        media_dir: The medium folder being validated.
        landing: The landing kept.

    Returns:
        The reason naming the medium and the landing.
    """
    return StepReason(StepReasonCode.ENFORCE_MERGE_LANDING_KEPT, {"name": media_dir.name, "file": landing.name})


def _collision_kept_reason(media_dir: Path, file: Path) -> StepReason:
    """Give the code of a file a removal kept because a name collision of this pass kept it.

    Args:
        media_dir: The medium folder being validated.
        file: The file kept.

    Returns:
        The reason naming the medium and the file.
    """
    return StepReason(StepReasonCode.ENFORCE_COLLISION_KEPT, {"name": media_dir.name, "file": file.name})


#: The warning of a merge landing a removal kept (wave 3): an interrupted merge's, it may hold the only copy.
_LANDING_KEPT = "Merge landing kept, to check by hand: {path}"

#: The warnings of a file a removal kept because a name collision of this pass kept it (wave 3).
_NFO_COLLISION_KEPT = "Extra NFO {name} kept: a name collision of this pass kept it"
_ARTWORK_COLLISION_KEPT = "Duplicate artwork {name} kept: a name collision of this pass kept it"
_POSTER_COLLISION_KEPT = "Season poster {name} kept: a name collision of this pass kept it"

#: The warning of an extra NFO that cannot be read: it is kept.
_NFO_UNREADABLE = "extra NFO {name} could not be read, kept"

#: The warning of an orphan episode left at the root because its name is taken in its season folder.
_EPISODE_COLLISION = "orphan episode {name} not moved: {folder}/{name} is taken"

_EPISODE_SEASON_RE = re.compile(r"S(\d{1,2}|\d{4})E\d+", re.IGNORECASE)
_VIDEO_SUFFIXES = {".mkv", ".mp4", ".avi", ".mov", ".wmv", ".m4v", ".ts"}


def _place_taken(path: Path) -> OSError | None:
    """Say why *path* is not a free place to move a file to, when it is not.

    An entry that cannot be stat-ed for another reason than being absent is not free either: what
    cannot be seen is never overwritten.

    Args:
        path: The place.

    Returns:
        ``FileExistsError`` when something (a dangling symlink included) is there, the ``OSError`` of the
        failed stat when it cannot be read, ``None`` when the place is free.
    """
    try:
        path.lstat()
    except FileNotFoundError:
        return None
    except OSError as exc:
        return exc
    return FileExistsError(str(path))


def _move_orphan_episodes_to_seasons(show_dir: Path, result: StructureResult, dry_run: bool) -> None:
    """Move root-level episode video files into the matching ``Saison NN/`` subdir.

    Scans ``show_dir`` for video files that sit directly at the show root
    (i.e. not inside any ``Saison NN/`` subdirectory) and whose filename
    contains a season pattern such as ``S01E03``.  Each matching file is
    moved into ``Saison 01/`` (zero-padded two digits), which is created
    if it does not yet exist.  Files without a recognisable season number
    are left in place, and so is a file whose name is already taken in the
    season folder (reported, never overwritten).

    Args:
        show_dir: Path to the TV show directory (e.g. ``Show (2025)/``).
        result: :class:`StructureResult` to append fix/warning messages to.
        dry_run: When ``True``, report planned moves without touching the
            filesystem.
    """
    for f in list(show_dir.iterdir()):
        if not f.is_file() or f.suffix.lower() not in _VIDEO_SUFFIXES:
            continue
        match = _EPISODE_SEASON_RE.search(f.name)
        if not match:
            # No season number extractable — leave the file alone, but emit
            # an info event so operators know about extras/specials at the root.
            log.info("enforce.orphan_episode_no_season", path=str(f))
            continue
        season_num = int(match.group(1))
        season_dir = show_dir / f"Saison {season_num:02d}"
        dst = season_dir / f.name
        taken = _place_taken(dst)
        if taken is not None:
            # ``rename`` replaces a file in place on POSIX: a name already in the season folder is a
            # collision to report, never a file to overwrite (two releases of one episode may both be staged).
            # Told as the sanitizer tells one, both paths named; a place that cannot be read is taken too.
            log.warning("enforce.orphan_episode_name_collision", src=str(f), dst=str(dst), error=str(taken))
            result.warnings.append(_EPISODE_COLLISION.format(name=f.name, folder=season_dir.name))
            result.reasons.append(
                StepReason(
                    StepReasonCode.ENFORCE_NAME_COLLISION,
                    {"name": f.name, "newName": f"{season_dir.name}/{f.name}"},
                )
            )
            continue
        if not dry_run:
            season_dir.mkdir(exist_ok=True)
            try:
                f.rename(dst)
            except OSError as exc:
                log.warning(
                    "enforce.orphan_episode_move_failed",
                    src=str(f),
                    dst=str(dst),
                    exc_info=True,
                    error=str(exc),
                )
                result.warnings.append(f"Failed to move orphan episode '{f.name}' into Saison folder: {exc}")
                result.reasons.append(
                    StepReason(
                        StepReasonCode.ENFORCE_EPISODE_MOVE_FAILED,
                        {"name": show_dir.name, "file": f.name, "errorClass": type(exc).__name__},
                    )
                )
                continue
        log.info("enforce.orphan_episode_moved", src=str(f), dst=str(dst))
        result.fixes.append(f"Moved orphan episode: {f.name} → {season_dir.name}/")
        result.fix_reasons.append(
            StepReason(
                StepReasonCode.ENFORCE_ORPHAN_EPISODE_MOVED,
                {"name": show_dir.name, "file": f.name, "folder": season_dir.name},
            )
        )


def _validate_tvshow(
    show_dir: Path, dry_run: bool, own: _OwnFiles, kept: frozenset[Path] = frozenset()
) -> StructureResult:
    """Validate a single TV show directory.

    Checks:
    - Orphan episode video files at the root of a show with no ``tvshow.nfo`` that match ``SxxEyy`` —
      moved into the corresponding ``Saison NN/`` subdirectory (created if
      missing). Once the show is scraped, its root is left as it is.
    - Empty non-season subdirectories (leftover torrent extraction dirs).
    - The posters the application wrote for seasons the show no longer holds; one a person put there stays.

    Also warns when ``tvshow.nfo`` is absent, but does not mark this as
    an error — it will be addressed by the scraper step.

    Args:
        show_dir: Path to the TV show directory (e.g. ``Show (2025)/``).
        dry_run: When ``True``, report planned fixes without touching
            the filesystem.
        own: What removes a file of the application's own.
        kept: Files an earlier step of the same pass kept on purpose: never removed as an orphan
            season poster.

    Returns:
        A :class:`StructureResult` for this show directory.
    """
    result = StructureResult(path=show_dir, media_type="tvshow", action="validated")

    # Move orphan episode files at root level into their Saison NN/ subdir, on a show not scraped yet. The scrape
    # placed every episode it knows: one still at the root is known to nothing, and stays where its filing leaves it.
    if not (show_dir / "tvshow.nfo").is_file():
        _move_orphan_episodes_to_seasons(show_dir, result, dry_run)

    # Remove empty non-season subdirs left behind by torrent extractors.
    # Season dirs match ``Saison \d+`` and are always preserved.
    for subdir in list(show_dir.iterdir()):
        if not subdir.is_dir() or subdir.name.startswith(".") or SEASON_DIR_RE.match(subdir.name):
            continue

        # ``rglob("*")`` yields any file or sub-directory — an empty dir
        # produces no results at all, so ``any(...)`` is False.
        has_files = any(subdir.rglob("*"))
        if not has_files:
            if not dry_run:
                try:
                    subdir.rmdir()
                except OSError as exc:
                    log.warning("enforce_structure_torrent_dir_failed", name=subdir.name, exc_info=True, error=str(exc))
                    continue
            result.fixes.append(f"Removed empty torrent dir: {subdir.name}")
            result.fix_reasons.append(
                StepReason(StepReasonCode.ENFORCE_EMPTY_DIR_REMOVED, {"name": show_dir.name, "folder": subdir.name})
            )

    if not (show_dir / "tvshow.nfo").exists():
        result.warnings.append("Missing tvshow.nfo")
        result.reasons.append(StepReason(StepReasonCode.ENFORCE_TVSHOW_NFO_MISSING, {"name": show_dir.name}))

    # Remove season posters for non-present seasons
    # The season is read by its number, whatever the folder's language or padding ("Saison 1", "Season 01").
    present_seasons = {season_number_from_dir(d.name) for d in show_dir.iterdir() if d.is_dir()} - {None}
    for f in list(show_dir.iterdir()):
        if not f.is_file() or not f.name.startswith("season") or f.suffix.lower() not in _IMAGE_SUFFIXES:
            continue
        # Extract season number from "seasonNN-poster.jpg"
        match = re.match(r"^season(\d+)-", f.name)
        if not match:
            continue
        season_num = int(match.group(1))
        if season_num not in present_seasons:
            if f in kept:
                # A name collision of this pass kept it, both sides told: never removed behind it (wave 3).
                result.warnings.append(_POSTER_COLLISION_KEPT.format(name=f.name))
                result.reasons.append(_collision_kept_reason(show_dir, f))
                continue
            if not own.remove(f, "the poster of a season the show no longer holds"):
                continue
            result.fixes.append(f"Removed orphan season poster: {f.name}")
            result.fix_reasons.append(
                StepReason(StepReasonCode.ENFORCE_ORPHAN_POSTER_REMOVED, {"name": show_dir.name, "file": f.name})
            )

    if result.fixes:
        result.action = "repaired"
    return result
