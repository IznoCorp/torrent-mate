"""Repair helpers extracted from existing_validator.py (Phase 10)."""

from __future__ import annotations

import os
from collections.abc import Callable
from http import HTTPStatus
from pathlib import Path
from typing import TYPE_CHECKING, Any

from personalscraper.core._contracts import ApiError
from personalscraper.indexer.destructive_journal import OP_DELETE
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import NamingPatterns
from personalscraper.scraper.episode_manager import (
    _episode_facts,
    episode_file_stem,
    episode_name_span,
    is_untitled_special,
    may_be_another_special,
    own_special_title,
)
from personalscraper.scraper.image_sources import told_of, whole_still

if TYPE_CHECKING:
    from personalscraper.api.metadata._base import EpisodeInfo, SeasonDetails
    from personalscraper.api.metadata.tmdb import TMDBClient
    from personalscraper.api.metadata.tvdb import TVDBClient
    from personalscraper.core.destruction_port import DestructionPort

log = get_logger("scraper")

#: What the destructive journal says of an older root copy removed once the newest is filed.
_DUPLICATE_DETAIL = "older root copy of {} removed once the newest was filed"


def _repair_episode_payload(ep: EpisodeInfo) -> dict[str, Any]:
    """Build a repair-path episode payload, including per-episode provider IDs.

    Mirrors :func:`personalscraper.scraper.tv_service_episodes._episode_payload`:
    the ``{provider}_episode_id`` keys are what reach the NFO writer as the
    episode ``<uniqueid>`` elements. Omitting them (the pre-0.35.1 repair bug)
    produced repaired episode NFOs with no canonical ``<uniqueid>``, which fails
    verify's ``EpisodeCanonicalUniqueidPresent`` check.

    Args:
        ep: Episode parsed from a TMDB / TVDB season response.

    Returns:
        Dict with the display title, the still image's address, and the
        per-provider episode IDs surfaced by the parser.
    """
    payload: dict[str, Any] = {
        "title": ep.title or f"Episode {ep.episode_number}",
        "still_path": whole_still(ep.still_url),
        # Not in the client's language: never a name to rename an already filed episode to.
        "title_fallback": ep.title_fallback or not ep.title,
        # The client's language did not answer: the show is owed its titles.
        "title_unread": ep.title_unread,
        **told_of(ep),
    }
    for provider, value in ep.external_ids.items():
        if not value:
            continue
        payload[f"{provider}_episode_id"] = value
    return payload


def _read_seasons(
    provider: str, read: Callable[[int], SeasonDetails], season_numbers: list[int], failed: list[int] | None
) -> dict[tuple[int, int], dict[str, Any]]:
    """Read a show's seasons one by one, each on its own.

    Args:
        provider: The provider asked, for the log.
        read: Reads one season there.
        season_numbers: The seasons.
        failed: When given, receives each season the provider did not answer for.

    Returns:
        The episodes of every season read. One the provider does not hold has none: that is an answer.
    """
    episodes: dict[tuple[int, int], dict[str, Any]] = {}
    for number in season_numbers:
        try:
            for ep in read(number).episodes:
                episodes[(number, ep.episode_number)] = _repair_episode_payload(ep)
        except Exception as exc:  # noqa: BLE001 — whatever fails one season, the others are still to be read
            if isinstance(exc, ApiError) and exc.http_status == HTTPStatus.NOT_FOUND:
                log.info("repair_season_not_listed", provider=provider, season=number)
                continue
            log.warning("repair_season_fetch_failed", provider=provider, season=number, error=str(exc))
            if failed is not None:
                failed.append(number)
    return episodes


def _fetch_season_episodes(
    tmdb: TMDBClient,
    tmdb_id: int,
    season_numbers: list[int],
    failed: list[int] | None = None,
) -> dict[tuple[int, int], dict[str, Any]]:
    """Fetch TMDB episode data for one or more seasons.

    Args:
        tmdb: TMDBClient instance.
        tmdb_id: TMDB series ID.
        season_numbers: List of season numbers to fetch.
        failed: When given, receives each season the provider did not answer for.

    Returns:
        Dict mapping ``(season, episode)`` to the per-episode payload (title,
        still-path placeholder, and per-provider ``{provider}_episode_id`` keys —
        see :func:`_repair_episode_payload`). May be empty when all seasons
        failed to fetch or had no episodes.
    """
    return _read_seasons("tmdb", lambda season: tmdb.get_tv_season(tmdb_id, season), season_numbers, failed)


def _fetch_season_episodes_tvdb(
    tvdb: TVDBClient,
    tvdb_id: int,
    season_numbers: list[int],
    failed: list[int] | None = None,
) -> dict[tuple[int, int], dict[str, Any]]:
    """Fetch TVDB episode data for one or more seasons.

    TVDB-primary mirror of :func:`_fetch_season_episodes`. Used by the repair
    pass when a show was scraped via TVDB-only (no TMDB id in NFO).

    Args:
        tvdb: TVDBClient instance.
        tvdb_id: TVDB series ID.
        season_numbers: List of season numbers to fetch.
        failed: When given, receives each season the provider did not answer for.

    Returns:
        Dict mapping ``(season, episode)`` to the per-episode payload (title,
        still-path placeholder, and per-provider ``{provider}_episode_id`` keys —
        see :func:`_repair_episode_payload`).
    """
    return _read_seasons("tvdb", lambda season: tvdb.get_series_episodes(tvdb_id, season), season_numbers, failed)


#: The public name of the read above: the retry of a show's titles asks the list as the repair does.
fetch_season_episodes_tvdb = _fetch_season_episodes_tvdb


def _root_keeper(candidates: list[Path]) -> tuple[Path, list[Path]] | None:
    """The root copy of one episode the repair files, and the older ones, newest first by mtime.

    Args:
        candidates: The root copies of one ``(season, episode)``.

    Returns:
        ``(keeper, older)``, or ``None`` when a modification time cannot be read: no order is proven.
    """
    try:
        ordered = sorted(candidates, key=lambda f: f.stat().st_mtime, reverse=True)
    except OSError as exc:
        log.warning("repair_duplicate_order_unknown", filenames=[f.name for f in candidates], error=str(exc))
        return None
    return ordered[0], ordered[1:]


def group_by_words(files: list[Path]) -> list[list[Path]]:
    """Part the root files of one number into those that may be copies of each other.

    Args:
        files: The root files of one ``(season, episode)``.

    Returns:
        One group for an ordinary episode; for a special, one per title, then one per file whose name says none: two
        specials of one number are copies only when their words agree
        (:func:`~personalscraper.scraper.episode_manager.may_be_another_special`).
    """
    groups: list[list[Path]] = []
    for file in files:
        alike = next((one for one in groups if not may_be_another_special(one[0].name, file.name)), None)
        if alike is None:
            groups.append([file])
        else:
            alike.append(file)
    # One that says its title is filed before one that would be given that title by its number alone. A name that says
    # none is the only one not even known to be a copy of itself.
    return sorted(groups, key=lambda group: is_untitled_special(group[0].name))


def _dedup_and_move_root_episode(
    show_dir: Path,
    s_num: int,
    e_num: int,
    candidates: list[Path],
    root_api_episodes: dict[tuple[int, int], dict[str, Any]],
    patterns: NamingPatterns,
    dry_run: bool,
    allow_synthetic_rename: bool = False,
    *,
    journal: DestructionPort,
) -> bool:  # french-ok: the docstring quotes a French title as its example
    """Deduplicate and move a root-level episode into its season directory.

    When multiple files match the same ``(season, episode)``, the newest by
    mtime is renamed using the naming patterns and moved into ``Saison XX/``,
    never over a file already there; only then are the older copies removed,
    journaled first, and only those whose episodes the keeper's filed name covers
    (R-7) and that are no other special (:func:`group_by_words`). The keeper's name keeps
    every episode it covers (``S01E01-E02``); a keeper whose coverage is unknown is
    neither moved nor followed by any removal.

    Args:
        show_dir: Path to the TV show directory.
        s_num: Season number.
        e_num: Episode number.
        candidates: List of file paths matching this (s_num, e_num).
        root_api_episodes: Dict from ``_fetch_season_episodes()``.
        patterns: NamingPatterns for file and directory naming.
        dry_run: If True, log what the real run would do, its refusals included, without making changes.
        allow_synthetic_rename: When ``False`` (the default, and the contract of
            ``metadata.episode_scraping_policy.allow_synthetic_rename_on_unmatched``)
            AND the provider has no record for ``(s_num, e_num)``, the
            file is LEFT at the show root with its raw filename
            instead of being moved with a synthetic ``"Episode N"``
            title. Pinned by the Top Chef Le Concours Parallèle S17
            integration case.
        journal: The destructive journal each removal is recorded in.

    Returns:
        True if the keeper was filed (or would be, in a dry run); False when nothing was touched.
    """
    # Unmatched-episode policy gate (DESIGN scraping.md §Unmatched
    # Episode Policy). When the provider catalog has no entry for this
    # (season, episode) AND synthetic rename is disabled, leave the
    # file at the root and log for observability.
    if not allow_synthetic_rename and (s_num, e_num) not in root_api_episodes:
        log.warning(
            "episode_unmatched_no_rename",
            filename=candidates[0].name,
            season=s_num,
            episode=e_num,
            available_seasons=sorted({s for s, _ in root_api_episodes}),
        )
        return False

    # R-7: the newest is filed first, refusing a taken name; only then do the older copies go, each
    # journaled first, and only those covering no episode the keeper does not (a double stays beside a
    # newer single).
    ordered = _root_keeper(candidates)
    if ordered is None:
        return False
    keeper, older = ordered

    # The keeper is filed under a name holding every episode it covers (a double keeps its range); one
    # whose coverage is unknown stays at the root, as named: filed, it would name its first episode alone.
    span = episode_name_span(keeper.name)
    if span is None or span[:2] != (s_num, e_num):
        log.warning("repair_episode_coverage_unknown", filename=keeper.name, season=s_num, episode=e_num)
        return False

    # Rename and move keeper to Saison XX/
    ep_info = root_api_episodes.get((s_num, e_num))
    ep_title = ep_info["title"] if ep_info else f"Episode {e_num}"
    if s_num == 0:
        ep_title = own_special_title(keeper.name, e_num, ep_info["title"] if ep_info else None) or ep_title
    season_dir_name = patterns.format("season_dir", Season=s_num)
    new_stem = episode_file_stem(patterns, s_num, e_num, ep_title, span[2])
    season_dir = show_dir / season_dir_name
    dest = season_dir / f"{new_stem}{keeper.suffix}"
    try:
        if os.path.lexists(dest):
            raise FileExistsError(f"the episode's name is already taken in its season: {dest.name}")
        if not dry_run:
            season_dir.mkdir(parents=True, exist_ok=True)
            keeper.rename(dest)
    except OSError as exc:
        log.warning("repair_episode_move_failed", filename=keeper.name, error=str(exc))
        return False
    log.info(
        "repair_episode_would_move" if dry_run else "repair_episode_moved",
        source=keeper.name,
        season_dir=season_dir_name,
        dest=dest.name,
    )

    from personalscraper.dispatch._item import _covered_episodes  # noqa: PLC0415 — the dispatch's own reading
    from personalscraper.process._journal import journaled  # noqa: PLC0415 — process imports the scraper

    # The removal reads the name the keeper is filed under, the one every later reader sees: a name that
    # did not hold an episode would never let a copy holding it go.
    kept_covered = _covered_episodes(dest.name)
    for old_f in older:
        if may_be_another_special(keeper.name, old_f.name):
            log.warning("special_kept_beside_another", kept=old_f.name, filed=dest.name)
            continue
        old_covered = _covered_episodes(old_f.name)
        # An empty coverage is a name no reader parses: what it holds is unknown, so it is kept, never
        # taken as covered by the keeper (an empty set is a subset of any).
        if kept_covered is None or not old_covered or not set(old_covered) <= set(kept_covered):
            log.warning("repair_duplicate_kept_coverage", kept=old_f.name, filed=dest.name)
            continue
        if dry_run:
            log.info("repair_duplicate_would_delete", deleted=old_f.name, kept=keeper.name)
            continue
        try:
            journaled(
                journal,
                op=OP_DELETE,
                path=old_f,
                actor="scrape",
                detail=_DUPLICATE_DETAIL.format(dest.name),
                act=old_f.unlink,
            )
            log.info("repair_duplicate_deleted", deleted=old_f.name, kept=keeper.name)
        except OSError as exc:
            log.warning("repair_duplicate_delete_failed", filename=old_f.name, error=str(exc))
    return True


def _build_root_moved_map(
    root_new: dict[tuple[int, int], list[Path]],
    root_api_episodes: dict[tuple[int, int], dict[str, Any]],
    show_dir: Path,
    patterns: NamingPatterns,
) -> dict[Path, dict[str, Any]]:
    """Build a map of destination paths to episode info for NFO generation.

    Constructs a dict compatible with ``_generate_episode_nfos()`` from the
    root-new dictionary and API episode data. Each entry is the copy the repair
    files (the newest), under the name :func:`_dedup_and_move_root_episode` gives
    it: a double carries its range (``episode_end``), so its NFO is the
    multi-episode one under the same name; a copy whose coverage is unknown is
    left at the root, and gets no entry. Called before the moves, while the
    root copies' times can still be read.

    Args:
        root_new: Dict mapping ``(season, episode)`` to candidate file list.
        root_api_episodes: Dict from ``_fetch_season_episodes()``.
        show_dir: Path to the TV show directory.
        patterns: NamingPatterns for file naming.

    Returns:
        Dict mapping destination ``Path`` to episode info dict, or empty
        when no API episode data is available for any entry.
    """
    root_moved: dict[Path, dict[str, Any]] = {}
    for (s_num, e_num), candidates in root_new.items():
        ep_info = root_api_episodes.get((s_num, e_num))
        if ep_info is None:
            continue
        ordered = _root_keeper(candidates)
        if ordered is None:
            continue
        keeper = ordered[0]
        span = episode_name_span(keeper.name)
        if span is None or span[:2] != (s_num, e_num):
            continue
        ep_title = ep_info["title"]
        if s_num == 0 and own_special_title(keeper.name, e_num, ep_title) is not None:
            continue  # filed under its own words: it is not the episode listed under that number
        season_dir_name = patterns.format("season_dir", Season=s_num)
        new_stem = episode_file_stem(patterns, s_num, e_num, ep_title, span[2])
        # The keeper's own extension, as the move names it: the first candidate's may be another copy's
        # (an older ``.avi`` beside the newer ``.mkv``), and the entry would name a file the move never
        # makes, or the one a later run files under it.
        suffix = keeper.suffix
        dest = show_dir / season_dir_name / f"{new_stem}{suffix}"
        episode_range: dict[str, Any] = {"episode_end": span[2]} if span[2] != e_num else {}
        root_moved[dest] = {
            "season": s_num,
            "episode": e_num,
            "api_title": ep_title,
            "still_path": ep_info.get("still_path", ""),
            **episode_range,
            # Carry the per-episode provider IDs through to _generate_episode_nfos
            # so the root-moved repair path also emits <uniqueid> (the artwork-repair
            # path gets these via match_episode_files / _episode_facts; this path
            # builds the dict directly and would otherwise drop them — RF-1).
            **_episode_facts(ep_info),
        }
    return root_moved
