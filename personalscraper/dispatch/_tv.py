"""TV show dispatch: merge existing or move new to best disk."""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

from personalscraper.dispatch import _transfer
from personalscraper.dispatch._identity import merge_identity_conflict
from personalscraper.dispatch._item import (
    DispatchSpec,
    _dispatch_item,
    canonical_name_from_destination,
    merge_transfer,
)
from personalscraper.dispatch._types import DispatchResult
from personalscraper.indexer._fs_capability import NTFS_MACFUSE, FilesystemCapability
from personalscraper.indexer.destructive_journal import OP_OVERWRITE
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import is_merge_landing, merge_landings_in

if TYPE_CHECKING:
    from personalscraper.dispatch.dispatcher import Dispatcher

log = get_logger("dispatcher.tv")

#: An ``SxxEyy`` marker with its chained episodes (``S01E01E02``). Its spans (``S02E01-E10``, ``S09E23-24``)
#: are the indexer's parser's.
_COVERED_RE = re.compile(r"[Ss](\d{1,2})((?:[Ee]\d{1,3})+)")
_EPISODE_NUMBER_RE = re.compile(r"[Ee](\d{1,3})")
#: Another episode marker ANYWHERE after the ones read, whatever joins them (``-S01E02``, ``.E02``,
#: `` & S01E02``, ``+E02``, ``,E02``, ``~E02``, ``-1x02``): a coverage the name holds but no v0 parser reads.
#: ``[Ee]\d+`` also finds a full ``SxxEyy``. A title holding such a marker reads unknown too: its older twin
#: then stays beside the new file (said).
_FURTHER_MARKER_RE = re.compile(r"[Ee]\d+|\d+x\d+")


def _covered_episodes(name: str) -> set[tuple[int, int]] | None:
    """Every episode one file covers, read from its name with v0's own parsers.

    Read: ``S01E04``, ``1x04``, the spelled-out form, ``S01E01E02``, ``S02E01-E10`` and the indexer's spans
    (``S09E23-24``, ``S01E01-E22``, :func:`~personalscraper.indexer.release_linker.parse_episode_span`).

    Args:
        name: The file's name.

    Returns:
        The ``(season, episode)`` pairs (empty when the name carries no episode), or ``None`` when the name
        holds more coverage than these parsers read (``S01E01-S01E02``, ``1x01-1x02``, ``S01E01.E02``, a
        reversed span): on a doubt, what it covers is unknown.
    """
    from personalscraper.indexer.release_linker import _EPISODE_RE, parse_episode_span  # noqa: PLC0415
    from personalscraper.scraper.episode_manager import _extract_season_episode  # noqa: PLC0415 — as the purge

    chained = _COVERED_RE.search(name)
    spanned = _EPISODE_RE.search(name)
    if chained is None and spanned is None:
        season, episode = _extract_season_episode(name)
        return set() if season is None or episode is None else {(season, episode)}
    numbers: set[int] = set()
    season = 0
    if chained is not None:
        season = int(chained.group(1))
        numbers = {int(number) for number in _EPISODE_NUMBER_RE.findall(chained.group(2))}
    if spanned is not None:
        span = parse_episode_span(name)
        if span is None or (spanned.group(3) is not None and span[0] == span[1]):
            return None  # a span the indexer reads as noise (reversed, too long)
        spanned_season = int(spanned.group(1) or spanned.group(4))
        if chained is not None and spanned_season != season:
            return None  # two markers of two seasons: what the file covers is unknown
        season = spanned_season
        numbers.update(range(span[0], span[1] + 1))
    end = max(m.end() for m in (chained, spanned) if m is not None)
    if _FURTHER_MARKER_RE.search(name, end):
        return None
    return {(season, episode) for episode in numbers}


def _tv_journal_detail(source_dir: Path) -> str:
    """Return the destructive-journal detail for a TV merge-overwrite.

    A TV merge journals a destruction only when it genuinely supersedes an
    existing episode **video** — a same-filename rsync overwrite, or a
    re-scrape-rename purge (same ``(season, episode)`` key under a different
    filename). The detail names the show folder whose episode(s) were superseded
    (**F1**, DESIGN §6/§7).

    Args:
        source_dir: The staging show folder that supersedes on-disk episode(s).

    Returns:
        The French journal detail string.
    """
    return f"MERGE série — épisode(s) écrasé(s) par « {source_dir.name} »"


def _tv_metadata_journal_detail(source_dir: Path) -> str:
    """Return the NON-destructive journal detail for a metadata-only TV merge.

    The scraper regenerates ``tvshow.nfo`` and the artwork on every pass, so a
    merge into an already-scraped show rewrites them even when it only ADDS a
    new episode. That is traced, but as a ``metadata-refresh`` — not as an
    overwrite: no episode is lost.

    Args:
        source_dir: The staging show folder whose sidecars were written.

    Returns:
        The French journal detail string.
    """
    return f"MERGE série — métadonnées et visuels régénérés pour « {source_dir.name} » (aucun épisode écrasé)"


def _staged_tree_refusal(source: Path) -> str | None:
    """Refuse a merge of a staged show holding a merge landing anywhere, or that cannot be listed whole.

    The merge's rsync ``--backup`` moves a library file of the same relative path into ``.merge_backup``, which
    a successful merge removes: a staged landing could thus overwrite a library landing, which may hold the
    only copy. With no landing in the staged tree, rsync has nothing that can overwrite one (wave 3, finding 3).

    Args:
        source: The staged show folder.

    Returns:
        The reason the merge is refused, each said by its own log event, or ``None`` when it may proceed.
    """
    landings = merge_landings_in(source)
    if landings is None:
        log.warning("dispatch.merge_staged_unlisted", source=str(source))
        return f"Not merged: {source} cannot be listed whole, what it holds is unknown"
    if landings:
        log.warning("dispatch.merge_staged_landing", source=str(source), landings=[str(p) for p in landings])
        return f"Not merged: {source} holds a merge landing, to check by hand: {', '.join(map(str, landings))}"
    return None


def _merge_guard(staging_dir: Path, target_dir: Path) -> str | None:
    """Skip a merge of a staged show holding a landing or unlisted, then apply the §7 identity guard.

    Args:
        staging_dir: The staged show folder.
        target_dir: The library show folder the merge would write into.

    Returns:
        The reason the merge is skipped, or ``None`` when it may proceed.
    """
    return _staged_tree_refusal(staging_dir) or merge_identity_conflict(staging_dir, target_dir)


#: TV specialisation of the shared dispatch template: merge into an existing
#: on-disk show (backup/restore), gated by the §7 provider-ID identity guard so
#: a same-named but DIFFERENT series is never overwritten (``tvshow.nfo``, TVDB
#: primary; fail-open + logged when unverifiable). Journals a supersede of an
#: existing episode as one ``overwrite`` row (F1); a merge that only rewrote the
#: regenerated NFO/artwork sidecars as one non-destructive ``metadata-refresh``
#: row. An add-only merge touches nothing pre-existing and journals nothing
#: (see ``merge_transfer``).
_TV_SPEC = DispatchSpec(
    media_type="tvshow",
    existing_action="merged",
    transfer_fn=merge_transfer,
    identity_guard=_merge_guard,
    canonical_name_rule=canonical_name_from_destination,
    journal_op=OP_OVERWRITE,
    journal_detail=_tv_journal_detail,
    bus_source="dispatch.tv",
    metadata_journal_detail=_tv_metadata_journal_detail,
)


def dispatch_tvshow(
    dispatcher: Dispatcher,
    show_dir: Path,
    category_id: str,
) -> DispatchResult:
    """Dispatch a TV show: merge if exists, move to best disk if new.

    Thin wrapper over :func:`personalscraper.dispatch._item._dispatch_item`
    parameterised by :data:`_TV_SPEC` (merge strategy, §7 provider-ID identity
    guard, ``overwrite`` journal on a genuine episode supersede). The shared scaffold —
    existing-copy detection, free-space + illegal-name gating, the §7.3
    seed-obligation permit consult, the transfer, the destructive journal, the
    index/outbox write-through and the ``ItemDispatched`` emit — lives in the
    template.

    Args:
        dispatcher: Dispatcher instance for config, index, and helper access.
        show_dir: Source TV show directory.
        category_id: Category ID (e.g. ``"tv_shows"``) from the classifier.

    Returns:
        DispatchResult with operation details.
    """
    return _dispatch_item(dispatcher, show_dir, category_id, _TV_SPEC)


def merge(
    source: Path,
    dest: Path,
    capability: FilesystemCapability = NTFS_MACFUSE,
) -> bool:
    """Merge TV show with backup-based rollback for existing files.

    Uses rsync --backup to preserve overwritten files in
    .merge_backup/ within the destination. On failure, originals
    are restored from the backup directory.

    Pre-step: episode-conflict resolution. The unique key for a TV
    episode file is the (season, episode) tuple, NOT the full
    filename. A re-scrape can change the title segment (e.g. EN
    ``S04E06 - YOU LOOK HORRIBLE.mkv`` vs FR ``S04E06 - T'AS UNE
    SALE GUEULE.mkv`` — same episode, different title). Plain rsync
    treats those as different files and would leave the destination
    with two copies of E06. We prune the destination of any episode
    whose (season, episode) key matches a source episode under a
    different filename, so the rsync that follows produces exactly
    one file per (season, episode) — the source version.

    Args:
        source: Source TV show directory.
        dest: Existing destination directory.
        capability: Filesystem capability for the destination volume.
            Defaults to ``NTFS_MACFUSE`` (NTFS-safe) so existing callers are
            byte-identical to the legacy behaviour.

    A ``.merge_backup`` already in ``dest`` is an earlier merge's, stopped mid-way: it may hold the
    only copy of a library episode, which this merge's cleanup would delete with its own backup, so
    the merge refuses to start (row 645). So does a staged show holding a merge landing or that cannot be
    listed whole (:func:`_staged_tree_refusal`); a backup holding a landing, or that cannot be listed whole,
    is kept and said, never removed (wave 3, finding 3).

    Returns:
        True if successful.
    """
    backup_dir = dest / ".merge_backup"
    if backup_dir.exists() or backup_dir.is_symlink():
        log.error("merge_refused_backup_present", show=dest.name, backup=str(backup_dir))
        return False
    if _staged_tree_refusal(source) is not None:
        return False

    try:
        # Resolve filename conflicts on (season, episode) key BEFORE
        # the rsync. Files moved to backup_dir here are restored on
        # rsync failure by _restore_merge_backup, same as overwrites.
        purge_episode_conflicts(source, dest, backup_dir)

        # rsync with backup for overwritten files
        if not _transfer.rsync_merge(source, dest, backup_dir, capability=capability):
            _transfer.restore_merge_backup(dest, backup_dir)
            return False

        # Verify transfer
        if not _transfer.verify_transfer(source, dest):
            log.error("merge_verify_failed", source=source.name)
            _transfer.restore_merge_backup(dest, backup_dir)
            return False
    except OSError as e:
        log.error("merge_failed", error=str(e), exc_info=True)
        _transfer.restore_merge_backup(dest, backup_dir)
        return False

    _clean_after_merge(source, backup_dir)
    return True


def _clean_after_merge(source: Path, backup_dir: Path) -> None:
    """Remove a verified merge's backup and staged source; a failure here never restores the backup.

    The merge is done and verified: restoring the backup now would put the old files back over the new ones,
    while a partly removed source may no longer hold them (wave 3, finding 3).

    Args:
        source: The staged show folder, merged and verified.
        backup_dir: The merge's ``.merge_backup``.
    """
    if backup_dir.exists():
        landings = merge_landings_in(backup_dir)
        if landings is None or landings:
            # A landing may hold the only copy: the backup stays, said here and by every sweep's
            # ``merge_backups_left``, and the show's next merge refuses until it is checked by hand.
            log.warning(
                "dispatch.merge_backup_landing_kept",
                backup=str(backup_dir),
                landings="unlisted" if landings is None else [str(p) for p in landings],
            )
        else:
            try:
                _transfer.force_rmtree(backup_dir)
            except OSError as e:
                log.warning("merge_backup_cleanup_failed", backup=str(backup_dir), error=str(e))
    try:
        _transfer.force_rmtree(source)
    except OSError as e:
        log.warning("merge_source_cleanup_failed", source=str(source), error=str(e))


def purge_episode_conflicts(
    source: Path,
    dest: Path,
    backup_dir: Path,
) -> None:
    """Move dest files that conflict with source on (season, episode) key.

    The unique key for a TV episode file is the (season, episode)
    tuple parsed from the filename (``S04E06`` etc.), not the full
    filename. A re-scrape that swaps the title segment (English
    original vs French localised) would otherwise leave both copies
    on disk after a plain rsync merge.

    For every source episode file we move any destination file that
    shares the same (season, episode) key but has a different
    filename into ``backup_dir``. The companion sidecars (.nfo and
    ``-thumb.jpg``) are matched the same way. The rsync that runs
    immediately after sees a clean destination for these episodes
    and writes exactly one file per (season, episode) — the source
    version — so duplicates cannot survive.

    A destination file is moved only when the source files of its season cover EVERY episode it
    covers (row 645): a double episode ``S01E01E02`` or a season pack ``S02E01-E10`` met by a
    single ``S01E01`` stays, or its other episodes would be in no copy once the backup is cleared.

    On rsync failure ``restore_merge_backup`` puts the moved files
    back, restoring the previous state.

    Args:
        source: Staging show directory (the new version).
        dest: On-disk show directory (the existing version).
        backup_dir: Directory where conflicting dest files are
            relocated to. Created on demand.
    """
    # Lazy-import to avoid circular module load between dispatcher
    # and scraper at package init.
    from personalscraper.scraper.episode_manager import _extract_season_episode  # noqa: PLC0415

    if not dest.is_dir():
        return

    # Collect (season, episode) → list of relative paths under source
    # so we know which keys to clean on the destination side. We only
    # care about top-level video / sidecar files in season subdirs;
    # rsync handles other tree shapes naturally.
    source_keys: set[tuple[int, int, str]] = set()
    for season_dir in source.iterdir():
        if not season_dir.is_dir():
            continue
        for f in season_dir.iterdir():
            if not f.is_file():
                continue
            season, episode = _extract_season_episode(f.name)
            if season is None or episode is None:
                continue
            source_keys.add((season, episode, season_dir.name))

    if not source_keys:
        return

    # Build the inverse lookup: for each season, which (season,
    # episode) keys does the source provide? Reduces per-file work
    # in the destination scan to a single set lookup.
    source_keys_by_season: dict[str, set[tuple[int, int]]] = {}
    for season, episode, season_dir_name in source_keys:
        source_keys_by_season.setdefault(season_dir_name, set()).add((season, episode))

    for season_dir_name, keys in source_keys_by_season.items():
        dest_season = dest / season_dir_name
        if not dest_season.is_dir():
            continue
        # Collect the source filenames so we can tell "same key,
        # same filename" (rsync will overwrite — leave alone) from
        # "same key, different filename" (must purge).
        src_filenames_for_keys: dict[tuple[int, int], set[str]] = {}
        src_season = source / season_dir_name
        src_covered: set[tuple[int, int]] = set()
        for f in src_season.iterdir():
            if not f.is_file():
                continue
            src_covered |= _covered_episodes(f.name) or set()
            s, e = _extract_season_episode(f.name)
            if s is None or e is None:
                continue
            if (s, e) in keys:
                src_filenames_for_keys.setdefault((s, e), set()).add(f.name)

        for f in dest_season.iterdir():
            if not f.is_file():
                continue
            if is_merge_landing(f):
                # An interrupted merge's landing may hold the only copy: said, never moved aside (wave 3, W3).
                log.warning("dispatch.merge_landing_kept", path=str(f))
                continue
            s, e = _extract_season_episode(f.name)
            if s is None or e is None:
                continue
            if (s, e) not in keys:
                continue
            if f.name in src_filenames_for_keys.get((s, e), set()):
                # Same filename → rsync will overwrite normally.
                continue
            covered = _covered_episodes(f.name)
            if covered is None or not covered <= src_covered:
                # The file also holds episodes the staged show does not bring: it stays.
                log.info("merge_episode_conflict_kept", show=dest.name, season=season_dir_name, kept=f.name)
                continue
            # Same (season, episode) under a different filename:
            # move it to backup_dir mirroring its relative path so
            # restore_merge_backup can roll it back unchanged on
            # rsync failure.
            rel = f.relative_to(dest)
            target = backup_dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            f.rename(target)
            log.info(
                "merge_episode_conflict_purged",
                show=dest.name,
                season=season_dir_name,
                episode=f"S{s:02d}E{e:02d}",
                removed=f.name,
                replacements=sorted(src_filenames_for_keys.get((s, e), set())),
            )
