"""Episode management: season directories, file matching, and renaming.

Handles the creation of Saison XX/ directories, matching video files
to API episode data (via S/E extraction), and renaming episodes with
proper titles from TMDB/TVDB. Subtitle files (.srt, .sub, .vtt) are
renamed alongside their associated video files.

These functions are used by the TV show orchestrator (scraper.py)
to organize episodes after metadata matching.
"""

import re
import unicodedata
from pathlib import Path
from typing import Any

from personalscraper.logger import get_logger
from personalscraper.naming_patterns import NamingPatterns, is_merge_landing

log = get_logger("episode_manager")

# Subtitle extensions to rename alongside video files
SUBTITLE_EXTENSIONS = frozenset({"srt", "sub", "vtt", "ass", "ssa", "idx"})

# Regex patterns for extracting season/episode from filenames
# Ordered by specificity: most specific patterns first
_SE_PATTERNS = [
    # S01E04, s01e04, S01E01E02 (captures first episode of double)
    re.compile(r"[Ss](\d{1,2})[Ee](\d{1,3})"),
    # 1x04 format
    re.compile(r"(\d{1,2})x(\d{1,3})"),
    # Spelled out, French or English, accented or not: "Saison 1 Épisode 4",
    # "Season.01.Episode.04". Some web releases name episodes this way only.
    re.compile(r"(?:saison|season)[\s._-]*(\d{1,2})[\s._-]*(?:épisode|episode)[\s._-]*(\d{1,3})", re.IGNORECASE),
]


def _provider_id_fields(ep_info: dict[str, Any]) -> dict[str, str]:
    """Extract the propagated per-episode provider IDs from an API episode dict.

    Returns a sparse dict (keys absent rather than empty) so the
    upstream matched dict can rely on ``.get(...)`` returning ``None``
    when a provider had no ID for this episode. Only keys with the
    ``{provider}_episode_id`` shape are forwarded — the call site is
    DEV #2-specific and must not accidentally carry unrelated fields.

    Args:
        ep_info: Single entry from the ``api_episodes`` map produced
            by :meth:`TvServiceMixin._build_episode_map`.

    Returns:
        Dict mapping ``{provider}_episode_id`` to its string value,
        skipping providers that returned an empty / missing ID.
    """
    return {key: ep_info[key] for key in ep_info if key.endswith("_episode_id") and ep_info.get(key)}


def _extract_season_episode(name: str) -> tuple[int | None, int | None]:
    """Extract season and episode numbers from a filename.

    Supports common patterns: S01E04, s01e04, 1x04, S01E01E02.
    For double episodes, returns the first episode number.

    Args:
        name: Raw media filename or directory name.

    Returns:
        Tuple of (season, episode), both None if not found.
    """
    name = unicodedata.normalize("NFC", name)  # a decomposed accent must still match
    for pattern in _SE_PATTERNS:
        match = pattern.search(name)
        if match:
            return int(match.group(1)), int(match.group(2))
    return None, None


def name_coverage(name: str) -> set[tuple[int, int]] | None:
    """Every episode a file's name covers, read by dispatch's ``_covered_episodes`` (v0's one reader).

    Args:
        name: The file's name.

    Returns:
        The ``(season, episode)`` pairs, empty when the name carries no episode, ``None`` when it
        holds more than the reader reads.
    """
    from personalscraper.dispatch._tv import _covered_episodes  # noqa: PLC0415 — dispatch imports this module

    return _covered_episodes(name)


def names_only_episode(name: str, season: int | None, episode: int | None) -> bool:
    """Whether a file's name covers exactly one episode, and that it is ``(season, episode)``.

    A single-episode name (``S01E01 - Title``) keeps one episode: giving it to a file whose name holds
    more (``S01E01E02``) or holds what v0's reader cannot read (``S01E04.1920x1080``) would drop the
    others from every name-based guard downstream, and a later copy of the first episode would replace
    the file (wave 5). The coverage is read by :func:`name_coverage`.

    Args:
        name: The file's name.
        season: The season the caller read for it.
        episode: The episode the caller read for it.

    Returns:
        True only when the reader answers exactly ``{(season, episode)}``; an unknown coverage
        (``None``), an empty one, several episodes or another episode answer False.
    """
    return name_coverage(name) == {(season, episode)}


# Already-a-range pattern: a file this feature previously renamed
# (``S02E01-E151 - Title``). Re-parsing it as a plain ``S02E01`` would collapse
# the range on the next scrape, so it is re-affirmed as a season pack instead.
_SE_RANGE_STEM = re.compile(r"^[Ss](\d{1,2})[Ee](\d{1,3})-[Ee](\d{1,4})(?: - (.+))?$")


def _extract_season_episode_range(stem: str) -> tuple[int, int, int, str] | None:
    """Parse a ``SxxE01-Eyy - Title`` stem into ``(season, start, end, title)``.

    Args:
        stem: Filename without extension.

    Returns:
        ``(season, episode_start, episode_end, title)`` for an already-ranged
        season-pack filename, or ``None``. ``title`` is ``""`` when absent.
    """
    m = _SE_RANGE_STEM.match(stem)
    if m:
        return int(m.group(1)), int(m.group(2)), int(m.group(3)), (m.group(4) or "")
    return None


# Season-only patterns (no episode number) — used ONLY for season-pack
# detection, never for normal per-episode matching. ``S01`` must NOT be
# followed by an episode marker (``E\d``) so a real ``S01E01`` never matches
# here.
_SEASON_ONLY_PATTERNS = [
    re.compile(r"(?:^|[^A-Za-z0-9])[Ss](\d{1,2})(?![Ee]?\d)"),
    re.compile(r"(?:saison|season)[\s._-]*(\d{1,2})", re.IGNORECASE),
]


def _extract_season_only(name: str) -> int | None:
    """Extract a season number from a filename that has NO episode number.

    Returns ``None`` when the name carries a normal ``SxxExx`` (that is the
    per-episode matcher's job) or when no season token is present.

    Args:
        name: Raw media filename.

    Returns:
        The season number, or ``None``.
    """
    _, ep = _extract_season_episode(name)
    if ep is not None:  # a real SxxExx — not a season-only name
        return None
    for pattern in _SEASON_ONLY_PATTERNS:
        m = pattern.search(name)
        if m:
            return int(m.group(1))
    return None


def _file_season(name: str) -> int | None:
    """Return a file's season via SxxExx first, else the season-only token."""
    season, _ = _extract_season_episode(name)
    if season is not None:
        return season
    return _extract_season_only(name)


def _normalize_marker_text(text: str) -> str:
    """Lowercase + strip accents so 'Intégrale' matches the ascii 'integrale'."""
    import unicodedata

    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower()


def _has_season_pack_marker(name: str, markers: list[str]) -> bool:
    """True when a complete-season marker appears as a delimited token in *name*.

    Accent- and case-insensitive. A marker is matched only when it is bounded
    by non-alphanumerics (or string ends) so 'complete' does not match inside
    an unrelated word.

    Args:
        name: Raw filename.
        markers: Complete-season tokens (stored without accents).

    Returns:
        True if any marker is present.
    """
    norm = _normalize_marker_text(name)
    for marker in markers:
        mnorm = _normalize_marker_text(marker)
        if not mnorm:
            continue
        if re.search(rf"(?:^|[^a-z0-9]){re.escape(mnorm)}(?:[^a-z0-9]|$)", norm):
            return True
    return False


def _try_season_pack_match(
    video_path: Path,
    video_files: list[Path],
    api_episodes: dict[tuple[int, int], dict[str, Any]],
    markers: list[str],
) -> dict[str, Any] | None:
    """Return a range match for a genuine whole-season single file, else None.

    Applies the four cumulative gates (see :class:`MetadataSeasonPackPolicy`):
    explicit marker, season-known/episode-absent, exactly-one-video-for-season,
    and a non-empty provider episode list for that season. Only when ALL hold
    does it emit a range match (``episode`` = first, ``episode_end`` = last).

    Args:
        video_path: The candidate video file.
        video_files: Every video file for the show (to count per-season files).
        api_episodes: Provider episode map keyed by ``(season, episode)``.
        markers: Complete-season filename markers.

    Returns:
        A match dict with ``episode_end`` + ``is_season_pack=True``, or ``None``.
    """
    # Gate 2: season known, episode absent.
    season = _extract_season_only(video_path.name)
    if season is None:
        return None
    # Gate 1: explicit complete-season marker.
    if not _has_season_pack_marker(video_path.name, markers):
        return None
    # Gate 3: exactly one video file resolves to this season.
    if sum(1 for f in video_files if _file_season(f.name) == season) != 1:
        return None
    # Gate 4: provider has a non-empty episode list for this season.
    season_eps = sorted(ep for (s, ep) in api_episodes if s == season)
    if not season_eps:
        return None
    ep_start, ep_end = season_eps[0], season_eps[-1]
    first_info = api_episodes.get((season, ep_start), {})
    api_title = first_info.get("title") or f"Saison {season}"
    # Per-episode info for the Kodi multi-episode NFO (one episodedetails each).
    covered_infos = [
        {
            "episode": ep,
            "title": api_episodes.get((season, ep), {}).get("title", ""),
            "still_path": api_episodes.get((season, ep), {}).get("still_path", ""),
            **_provider_id_fields(api_episodes.get((season, ep), {})),
        }
        for ep in season_eps
    ]
    log.info(
        "episode_season_pack_matched",
        filename=video_path.name,
        season=season,
        episode_start=ep_start,
        episode_end=ep_end,
        covered=len(season_eps),
    )
    return {
        "season": season,
        "episode": ep_start,
        "episode_end": ep_end,
        "api_title": api_title,
        "still_path": first_info.get("still_path", ""),
        "fallback": False,
        "is_season_pack": True,
        "covered_episodes": season_eps,
        "covered_episode_infos": covered_infos,
        **_provider_id_fields(first_info),
    }


def create_season_dirs(
    show_dir: Path,
    episodes: list[dict[str, Any]],
    patterns: NamingPatterns,
    dry_run: bool = False,
) -> list[Path]:
    """Create Saison XX/ directories for detected seasons.

    Scans the episode list for unique season numbers and creates
    the corresponding directories using NamingPatterns.season_dir.
    Skips existing directories. Season 0 (specials) is skipped.

    Args:
        show_dir: Path to the TV show root directory.
        episodes: List of episode dicts with 'season_number' key.
        patterns: Naming patterns for directory names.
        dry_run: If True, log without creating directories.

    Returns:
        List of created (or would-be-created) directory paths.
    """
    season_nums = sorted({ep.get("season_number", ep.get("seasonNumber", 0)) for ep in episodes})

    created: list[Path] = []
    for season_num in season_nums:
        if season_num == 0:
            continue
        dir_name = patterns.format("season_dir", Season=season_num)
        season_dir = show_dir / dir_name
        if season_dir.exists():
            log.info("season_dir_exists", directory=dir_name)
            created.append(season_dir)
            continue
        if dry_run:
            log.info("season_dir_would_create", directory=dir_name)
            created.append(season_dir)
            continue
        season_dir.mkdir(parents=True, exist_ok=True)
        log.info("season_dir_created", directory=dir_name)
        created.append(season_dir)

    return created


def match_episode_files(
    video_files: list[Path],
    api_episodes: dict[tuple[int, int], dict[str, Any]],
    episode_default_name: str = "Episode",
    allow_synthetic_rename: bool = True,
    season_pack_markers: list[str] | None = None,
    provider_seasons: set[int] | None = None,
) -> dict[Path, dict[str, Any]]:
    """Match video files to API episode data by season/episode numbers.

    Resolves each file in three cascading passes:

    1. **Direct match** — the ``(season, episode)`` parsed from the filename
       exists in ``api_episodes``. Uses the provider title and still_path.
    2. **Phantom-season remap** — the filename labels a season the show's
       catalog doesn't have (common for parallel-numbering spin-offs whose
       releases mirror the main show's season, e.g. an S17 label on a show
       whose own catalog is S01..S04). When the provider's catalog does
       contain ``(max_season_in_catalog, episode)``, the file is remapped
       to that season with the provider's title. A season the provider
       lists (``provider_seasons``) is never a phantom, even when it was not
       fetched: remapping it would relabel a real season as another one.
    3. **Synthetic fallback** — no API entry available and no remap worked.
       Behavior depends on ``allow_synthetic_rename``:

       - ``True`` (legacy): the title becomes ``"{episode_default_name}
         {episode}"`` and the entry is flagged ``fallback=True`` so NFO
         generation can skip it. The file is propagated to
         ``rename_episodes`` and lands under ``Saison NN/``.
       - ``False`` (default contract per
         ``metadata.episode_scraping_policy.allow_synthetic_rename_on_unmatched``):
         the file is EXCLUDED from the result dict — no rename, no
         ``Saison NN/`` created. The file stays at the show-folder root
         with its raw filename. ``episode_unmatched_no_rename`` is logged
         for observability.

    Args:
        video_files: List of video file paths.
        api_episodes: Mapping from (season, episode) to episode info dict
            with keys "title" and "still_path".
        episode_default_name: Prefix used to forge a synthetic title when
            no API entry and no remap are available AND
            ``allow_synthetic_rename=True``. Combined with the episode
            number (e.g. ``"Episode" + " 8"`` → ``"Episode 8"``).
        allow_synthetic_rename: When ``True`` (legacy), Pass-3 synthesizes
            a title and the file is propagated for renaming. When
            ``False`` (current default contract), Pass-3 excludes the file
            entirely so it stays at its current location.
        season_pack_markers: Complete-season filename markers enabling the
            whole-season single-file path (see :func:`_try_season_pack_match`).
            ``None`` (default) disables that path entirely — a file with no
            episode number keeps the pre-existing skip behavior.
        provider_seasons: Season numbers the metadata provider lists for the
            show, fetched or not. A labelled season in this set is matched as
            itself and never remapped by Pass 2. ``None`` (default) means the
            caller has no such list: only the seasons present in
            ``api_episodes`` count as known (legacy behavior).

    Returns:
        Dict mapping video path to match info:
        {path: {"season": int, "episode": int, "api_title": str,
                "still_path": str, "fallback": bool}}.
        ``fallback=True`` signals synthetic data (no provider record) —
        downstream NFO generation should skip these entries. Files
        unmatched while ``allow_synthetic_rename=False`` are absent.
    """
    matched: dict[Path, dict[str, Any]] = {}
    available_seasons = {s for s, _ in api_episodes.keys()}
    # A season the provider lists but that was not fetched is a real season, not
    # a phantom one: only a season the provider does not know may be remapped.
    known_seasons = available_seasons | (provider_seasons or set())
    max_season = max(available_seasons) if available_seasons else None

    for video_path in video_files:
        # Idempotence: a file already named as a range (S02E01-E151 - Title) is
        # a season pack this feature placed earlier. Re-affirm it as-is so a
        # re-scrape does NOT collapse it back to a single S02E01. Independent of
        # the marker gate — this only preserves an existing valid state.
        already_range = _extract_season_episode_range(video_path.stem)
        if already_range is not None:
            r_season, r_start, r_end, r_title = already_range
            r_info = api_episodes.get((r_season, r_start), {})
            matched[video_path] = {
                "season": r_season,
                "episode": r_start,
                "episode_end": r_end,
                "api_title": r_title or r_info.get("title") or f"Saison {r_season}",
                "still_path": r_info.get("still_path", ""),
                "fallback": False,
                "is_season_pack": True,
                "covered_episodes": list(range(r_start, r_end + 1)),
                "covered_episode_infos": [],
                **_provider_id_fields(r_info),
            }
            continue

        season, episode = _extract_season_episode(video_path.name)
        if season is None or episode is None:
            # Season-pack path: a genuine whole-season single file (episode
            # absent) may be range-matched. Gated behind season_pack_markers
            # being provided (policy enabled) AND four strict criteria. When
            # not a season pack, the original skip behavior is preserved.
            if season_pack_markers is not None:
                pack = _try_season_pack_match(video_path, video_files, api_episodes, season_pack_markers)
                if pack is not None:
                    matched[video_path] = pack
                    continue
            log.warning("episode_se_not_found", filename=video_path.name)
            continue

        if not names_only_episode(video_path.name, season, episode):
            # Kept under its name: no rename, no NFO, no thumb, no season folder for it (wave 5).
            log.warning("episode_coverage_kept", filename=video_path.name, season=season, episode=episode)
            continue

        # Pass 1: direct API match.
        key = (season, episode)
        if key in api_episodes:
            ep_info = api_episodes[key]
            matched[video_path] = {
                "season": season,
                "episode": episode,
                "api_title": ep_info["title"],
                "still_path": ep_info.get("still_path", ""),
                "fallback": False,
                **_provider_id_fields(ep_info),
            }
            continue

        is_phantom_season = bool(available_seasons) and season not in known_seasons

        # Pass 2: phantom-season remap via (max_season, episode).
        if is_phantom_season and max_season is not None:
            remap_key = (max_season, episode)
            if remap_key in api_episodes:
                ep_info = api_episodes[remap_key]
                log.info(
                    "episode_phantom_season_remapped",
                    filename=video_path.name,
                    labeled_season=season,
                    remapped_season=max_season,
                    episode=episode,
                    api_title=ep_info["title"],
                )
                matched[video_path] = {
                    "season": max_season,
                    "episode": episode,
                    "api_title": ep_info["title"],
                    "still_path": ep_info.get("still_path", ""),
                    "fallback": False,
                    **_provider_id_fields(ep_info),
                }
                continue

        # Pass 3: synthetic fallback OR skip (per allow_synthetic_rename).
        if not allow_synthetic_rename:
            # Contract: file stays at the show-folder root with its raw
            # filename. Nothing is added to ``matched`` so downstream
            # ``rename_episodes`` never sees it.
            log.warning(
                "episode_unmatched_no_rename",
                filename=video_path.name,
                season=season,
                episode=episode,
                phantom_season=is_phantom_season,
                available_seasons=sorted(available_seasons),
            )
            continue

        # Legacy synthetic-rename branch (allow_synthetic_rename=True).
        if is_phantom_season:
            log.warning(
                "episode_phantom_season_fallback",
                filename=video_path.name,
                labeled_season=season,
                episode=episode,
                available_seasons=sorted(available_seasons),
            )
        else:
            log.warning(
                "episode_not_in_api_fallback",
                filename=video_path.name,
                season=season,
                episode=episode,
            )
        matched[video_path] = {
            "season": season,
            "episode": episode,
            "api_title": f"{episode_default_name} {episode}",
            "still_path": "",
            "fallback": True,
        }

    return matched


def rename_episodes(
    matched: dict[Path, dict[str, Any]],
    show_dir: Path,
    patterns: NamingPatterns,
    dry_run: bool = False,
) -> int:
    """Rename matched episodes and their subtitles to standard format.

    Moves video files into the correct Saison XX/ directory and renames
    them using the pattern S01E01 - Episode Title.ext. Associated subtitle
    files (same stem, subtitle extension) are renamed and moved alongside.
    A file given the single-episode form whose name does not cover exactly
    the one episode it reads (:func:`names_only_episode`) is kept under its
    name and warned; season packs and range names are renamed as before.

    Args:
        matched: Dict from match_episode_files() mapping video paths
            to {season, episode, api_title}.
        show_dir: Path to the TV show root directory.
        patterns: Naming patterns for episode filenames.
        dry_run: If True, log without renaming/moving files.

    Returns:
        Number of episodes successfully renamed.
    """
    renamed_count = 0

    for video_path, info in matched.items():
        season = info["season"]
        episode = info["episode"]
        api_title = info["api_title"]
        episode_end = info.get("episode_end")

        if episode_end is None and not names_only_episode(video_path.name, *_extract_season_episode(video_path.name)):
            # A single-episode name would drop what else the file holds: kept as it is (wave 5). Every season
            # pack and range name carries ``episode_end``, a one-episode pack included: renamed as before.
            log.warning("episode_coverage_kept", filename=video_path.name, season=season, episode=episode)
            continue

        # Build destination path: show_dir/Saison XX/S01E01 - Title.ext
        season_dir_name = patterns.format("season_dir", Season=season)
        season_dir = show_dir / season_dir_name

        # Season packs (a whole season in one file) get the Kodi multi-episode
        # form S01E01-E02; single episodes keep S01E01.
        if episode_end is not None and episode_end != episode:
            new_stem = patterns.format(
                "episode_video_range",
                Season=season,
                EpisodeStart=episode,
                EpisodeEnd=episode_end,
                EpisodeTitle=api_title,
            )
        else:
            new_stem = patterns.format(
                "episode_video",
                Season=season,
                Episode=episode,
                EpisodeTitle=api_title,
            )
        new_video_name = f"{new_stem}{video_path.suffix}"
        dest = season_dir / new_video_name

        # Skip if already correctly named and in the right place
        if video_path == dest:
            log.info("episode_already_named", filename=dest.name)
            renamed_count += 1
            continue

        # Never replace a file already at the destination: a mislabelled or
        # duplicate source would silently destroy the episode that is there.
        # Both files stay (with the source's subtitles and sidecars) so the
        # operator decides; ``Path.rename`` would overwrite without a word.
        if _destination_taken(video_path, dest):
            log.warning("episode_rename_collision", source=str(video_path), dest=str(dest))
            continue

        if dry_run:
            log.info("episode_would_rename", source=video_path.name, dest=str(dest))
        else:
            season_dir.mkdir(parents=True, exist_ok=True)
            video_path.rename(dest)
            log.info("episode_renamed", source=video_path.name, dest=dest.name)

        renamed_count += 1

        # Rename associated subtitle files
        _rename_subtitles(video_path, new_stem, season_dir, dry_run)

        # Cleanup orphan sibling .nfo and ``-thumb.jpg`` left behind by
        # the rename. ``_generate_episode_nfos`` writes the new NFO and
        # ``ArtworkDownloader`` writes the new thumb under the new
        # stem ; the stale siblings with the old stem would otherwise
        # confuse the drift validator and the verify checker (the
        # legacy NFO carries an empty ``<uniqueid>`` from before the
        # provider-ids fix).
        _cleanup_orphan_episode_siblings(video_path, dest, dry_run)

    return renamed_count


def _destination_taken(source: Path, dest: Path) -> bool:
    """Whether renaming *source* to *dest* would replace a different existing file.

    The filesystem is case-insensitive, so a rename that only changes the case
    of a name finds ``dest`` existing: that one is the same file, not a clash.

    Args:
        source: The file about to be renamed.
        dest: Its destination path.

    Returns:
        True when *dest* exists and is not *source* itself. When identity cannot
        be established (an ``OSError``) the destination counts as taken: refusing
        is the safe side of an overwrite.
    """
    if not dest.exists():
        return False
    try:
        return not dest.samefile(source)
    except OSError:
        return True


def _cleanup_orphan_episode_siblings(old_video_path: Path, new_video_path: Path, dry_run: bool) -> None:
    """Delete the sibling .nfo and -thumb.jpg of a just-renamed video.

    The new video lives at a different stem after the rename, so the
    old sibling files are no longer linked to any media. ``rename`` on
    the video file does not propagate to siblings — without this
    cleanup the old NFO (which carries the broken pre-provider-ids
    uniqueid shape) stays on disk and re-triggers the drift validator
    on every subsequent run.

    An old sibling that is the same file as the new stem's sibling is not
    stale: on a normalization- or case-insensitive filesystem (HFS+, APFS) an NFD
    name renamed to its NFC spelling, or a case-only rename, keeps one stem,
    and deleting the old name deletes the episode's own NFO. That sibling is
    renamed to the new spelling instead, so the video and its sidecars keep
    byte-identical stems (the indexer pairs them by exact stem). When identity
    cannot be established, both files are left as they are.

    Args:
        old_video_path: The source path of the rename.
        new_video_path: The destination path of the rename.
        dry_run: When True, log the actions without unlinking or renaming.
    """
    parent = old_video_path.parent
    old_stem = old_video_path.stem
    for suffix in (".nfo", "-thumb.jpg"):
        candidate = parent / f"{old_stem}{suffix}"
        if not candidate.exists():
            continue
        if is_merge_landing(candidate):
            # An interrupted merge's landing may hold the only copy: said, never removed (wave 3, W3).
            log.warning("episode_sibling_merge_landing_kept", path=str(candidate))
            continue
        counterpart = new_video_path.parent / f"{new_video_path.stem}{suffix}"
        identity = _sidecar_identity(candidate, counterpart)
        if identity is None:
            # Neither delete nor rename what may be the episode's own sidecar.
            log.warning("episode_sibling_identity_unknown", path=str(candidate), counterpart=str(counterpart))
            continue
        if identity:
            if not dry_run and candidate.name != counterpart.name:
                try:
                    candidate.rename(counterpart)
                except OSError as exc:
                    log.warning("episode_sibling_rename_failed", path=str(candidate), error=str(exc))
            log.info("episode_sibling_kept", path=str(counterpart))
            continue
        if dry_run:
            log.info("episode_sibling_would_delete", path=str(candidate))
            continue
        try:
            candidate.unlink()
            log.info("episode_sibling_deleted", path=str(candidate))
        except OSError as exc:
            log.warning(
                "episode_sibling_delete_failed",
                path=str(candidate),
                error=str(exc),
            )


def _sidecar_identity(first: Path, second: Path) -> bool | None:
    """Whether *first* and *second* name one file on disk.

    Args:
        first: A path that exists.
        second: Any path.

    Returns:
        True when *second* exists and is *first* itself, False when it is absent
        or another file, None when identity cannot be established (an
        ``OSError``): the caller then touches neither file.
    """
    try:
        if not second.exists():
            return False
        return first.samefile(second)
    except OSError:
        return None


def _rename_subtitles(
    video_path: Path,
    new_stem: str,
    dest_dir: Path,
    dry_run: bool,
) -> None:
    """Rename subtitle files associated with a video file.

    Looks for files with the same stem as the video file but with
    subtitle extensions (.srt, .sub, .vtt, etc.). Handles language
    suffixes like .en.srt or .fra.srt.

    Args:
        video_path: Original video file path (to find sibling subtitles).
        new_stem: New base filename stem (without extension).
        dest_dir: Destination directory for renamed subtitles.
        dry_run: If True, log without renaming.
    """
    video_stem = video_path.stem
    parent = video_path.parent

    for sub_file in parent.iterdir():
        if not sub_file.is_file():
            continue

        ext = sub_file.suffix.lstrip(".").lower()
        if ext not in SUBTITLE_EXTENSIONS:
            continue

        # Check if this subtitle belongs to the video file
        # Handles: video.srt, video.en.srt, video.fra.srt
        sub_stem = sub_file.stem
        if not sub_stem.startswith(video_stem):
            continue

        # Preserve language suffix if present (e.g. ".en", ".fra")
        lang_suffix = sub_stem[len(video_stem) :]
        new_sub_name = f"{new_stem}{lang_suffix}.{ext}"
        dest = dest_dir / new_sub_name

        if sub_file == dest:
            continue

        if dry_run:
            log.info("subtitle_would_rename", source=sub_file.name, dest=new_sub_name)
        else:
            sub_file.rename(dest)
            log.info("subtitle_renamed", source=sub_file.name, dest=new_sub_name)
