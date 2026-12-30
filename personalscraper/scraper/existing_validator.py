"""Existing-scrape validation and repair services."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from personalscraper._fs_utils import name_key
from personalscraper.core.image_file import image_state
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import (
    SEASON_DIR_RE,
    NamingPatterns,
    is_merge_landing,
    season_number_from_dir,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from personalscraper.api.metadata.registry import ProviderRegistry
    from personalscraper.api.metadata.tmdb import TMDBClient
    from personalscraper.api.metadata.tvdb import TVDBClient
    from personalscraper.conf.models.config import Config
    from personalscraper.core.destruction_port import DestructionPort
    from personalscraper.scraper._shared import ScrapeResult
    from personalscraper.scraper.artwork import ArtworkDownloader
    from personalscraper.written_files import WrittenFiles

# DIRECT-mode capabilities (IDValidator) use ``registry.get("name")``
# (DESIGN §5.2) — this is the public API for ``Mode.DIRECT``. The return type is
# ``Named`` Protocol, so ``cast(...)`` unwraps either to a capability Protocol
# (preferred) or to the concrete client when the caller needs provider-specific
# methods outside the capability Protocol.
#
# Sub-phase 7.4 audit + sub-phase 17.3 migration (registry feature): every
# ``cast(...)`` site in this module is intentionally direct-dispatch — see the
# per-site rationale comments. All remaining sites fall into a single family:
# ID-bound canonical-provider refetch where the ID was minted by a specific
# provider (recorded in the NFO at scrape time) and any chain fallback would
# silently switch the canonical data source.
#
# The remaining sites are the Multi-method provider-specific sequences
# (``_repair_episode_files``, ``_repair_artwork``): they combine ``get_series``
# / ``get_tv`` with ``get_tv_season`` / ``get_series_episodes`` and helpers that
# consume the concrete client (``_fetch_season_episodes_tvdb``,
# ``_tvdb_series_to_show_data``). The Protocols in ``_contracts.py`` do not
# cover these methods → 4 sites keep ``cast("TMDBClient"|"TVDBClient", ...)``.
# These are the expected residual per DESIGN §5.2 (``Mode.DIRECT`` for methods
# without a capability Protocol).
#
# The single-call artwork refetch (formerly the ``_recover_movie_artwork`` /
# ``_recover_tvshow_artwork`` mixin delegates) was folded (P4.4, SCRAPER-09)
# into the ONE canonical-family helper ``_writeback.recover_artwork`` —
# resolving the provider from the item's canonical family (TVDB-primary for TV)
# rather than the TMDB-hardwired path. The thin delegates were removed (P4.6,
# SCRAPER-11) so the movie/TV scrape entry points call ``recover_artwork``
# directly, dropping two ``Callable`` cross-mixin contracts.

from personalscraper.core.media_types import VIDEO_EXTENSIONS, in_trailers_folder, is_extras_path, is_sample_path
from personalscraper.core.video_length import video_minutes
from personalscraper.core.whole_work import WHOLE_FILM, Piece
from personalscraper.indexer.destructive_journal import OP_DELETE
from personalscraper.nfo_utils import extract_nfo_metadata
from personalscraper.owed import note_unread_titles
from personalscraper.reports.reasons import MissingPart, StepReason, StepReasonCode
from personalscraper.scraper._other_works import left_for_another_show
from personalscraper.scraper._pieces import episode_pieces, in_parts, piece_reason, whole_copies
from personalscraper.scraper.episode_manager import (
    LEFT_BY_A_RENAME,
    _extract_season_episode,
    create_season_dirs,
    episode_name_span,
    is_untitled_special,
    match_episode_files,
    may_be_another_special,
    rename_episodes,
    title_after_episode,
)
from personalscraper.scraper.existing_validator_drift import (
    _episode_nfo_has_canonical_uniqueid,
    _infer_year_from_child_names,
    _local_show_seasons,
    _read_canonical_provider,
    _seasons_to_request,
    verify_tvshow_scrape_drift,
)
from personalscraper.scraper.existing_validator_repair import (
    _build_root_moved_map,
    _dedup_and_move_root_episode,
    _fetch_season_episodes,
    _fetch_season_episodes_tvdb,
    group_by_words,
)
from personalscraper.scraper.held_images import best_of, held_state, season_posters
from personalscraper.scraper.rename_service import _cleanup_empty_release_dirs
from personalscraper.text_utils import sanitize_filename

log = get_logger("scraper")

#: The name an organised episode is set aside under while its newer root copy takes its place.
_ASIDE_PREFIX = ".replacing-"
#: What the destructive journal says of an organised episode replaced by its newer root copy.
_REPLACED_DETAIL = "organised episode replaced by its newer root copy {}"

_SXXEXX_RE = re.compile(r"S(\d+)E(\d+)", re.IGNORECASE)


def _coerce_numeric_nfo_id(raw: str | None, nfo_path: Path, family: str) -> int | None:
    """Coerce an NFO id string (from ``extract_nfo_metadata``) to ``int``.

    Shared by the TMDB/TVDB repair-id readers so the NFO is parsed through the
    single canonical parser (:func:`personalscraper.nfo_utils.extract_nfo_metadata`,
    SCRAPER-09) rather than a third bespoke ``ElementTree`` walk.

    Args:
        raw: Provider id text read from the NFO, or ``None`` when absent.
        nfo_path: Source NFO path (for the non-numeric warning log).
        family: Provider family label (``"tmdb"`` / ``"tvdb"``) for the log.

    Returns:
        The id as ``int``, or ``None`` when absent or non-numeric.
    """
    if raw is None:
        return None
    try:
        return int(raw)
    except ValueError:
        log.warning("nfo_id_non_numeric", family=family, value=raw, path=str(nfo_path))
        return None


# Re-exports for backward compatibility (Phase 10 extraction).
__all__ = [
    "ExistingValidatorMixin",
    "_build_root_moved_map",
    "_dedup_and_move_root_episode",
    "_episode_nfo_has_canonical_uniqueid",
    "_fetch_season_episodes",
    "_fetch_season_episodes_tvdb",
    "_infer_year_from_child_names",
    "_local_show_seasons",
    "_read_canonical_provider",
    "verify_tvshow_scrape_drift",
]


#: What the destructive journal says of a sheet the repair of a scraped folder removed.
_RESIDUAL_SHEET = "not the medium's own sheet"


def lacks_background(folder: Path) -> bool:
    """Whether a medium's folder holds no real background, under any name (``fanart``, ``landscape``).

    Args:
        folder: It.

    Returns:
        Whether one is to be put in place.
    """
    state = held_state(folder, MissingPart.LANDSCAPE)
    return state is None or state.replaceable


class ExistingValidatorMixin:
    """Existing scrape validation and repair helper methods."""

    patterns: NamingPatterns
    dry_run: bool
    _registry: ProviderRegistry
    _journal: DestructionPort
    _attach_subtitles: Callable[[Path, ScrapeResult, list[Path]], bool]
    _written: WrittenFiles
    _artwork: ArtworkDownloader
    _generate_episode_nfos: Callable[..., list[str]]  # from TvServiceNfoMixin (Phase 27.2 S3 extraction)

    def _note_unread_titles(
        self, tvdb_id: int, episodes: dict[tuple[int, int], dict[str, Any]], show_dir: Path
    ) -> None:
        """Remember that the show is owed its titles when its own list did not answer.

        Args:
            tvdb_id: The show.
            episodes: The episodes the repair files with.
            show_dir: Its folder.
        """
        config = getattr(self, "config", None)
        if config is not None and not self.dry_run:
            note_unread_titles(config.app_db_path, tvdb_id, episodes, show_dir)

    def _repair_season_dir(
        self, show_dir: Path, reasons: list[StepReason] | None = None
    ) -> tuple[set[tuple[int, int]], bool]:
        """Collect organised episodes and replace them when a new root duplicate exists.

        Iterates ``Saison XX/`` directories to build the ``organized`` mapping of
        already-organised ``(season, episode)`` tuples, then for every root-level
        video file that targets an already-organised episode and covers exactly
        the episodes it covers, moves the root file into the organised file's
        place and only then removes the older copy, journaled first (R-3). A root
        file covering other episodes (a single against a double), or of unknown
        coverage, replaces nothing: both stay. So does a special whose words are not those of the one filed
        under its number (:func:`~personalscraper.scraper.episode_manager.may_be_another_special`): it is filed
        beside it (:meth:`_repair_episode_files`). The key stays organised either way.

        Design contract (operator-confirmed 2026-05-21): the latest download
        ALWAYS supersedes a previously-organised file. A fresh root download is
        a deliberate operator action — typically a re-fetch to repair a corrupt
        or unreadable previous copy — so the root file is preserved and the
        organised file is the one removed. Earlier revisions of this method had
        the opposite semantics (root duplicate deleted) which silently lost the
        newer copy.

        What takes the place of what: one whole root copy, that of one whole filed file of the same episodes, and
        judged against it alone (:func:`~personalscraper.scraper._pieces.whole_copies`). An episode filed in parts gives
        way to nothing here, nor does a part take the place of a whole one: named after the part it replaced, a whole
        episode made a pair with the other part.

        « The latest » is the latest of the same show: a root file whose name states another show's year
        (:func:`~personalscraper.scraper._other_works.left_for_another_show`) replaces nothing.

        Args:
            show_dir: Path to the TV show directory.
            reasons: When given, receives the files left for naming another show, and why each root copy that is
                no whole episode, or not known to be, stays.

        Returns:
            Tuple of ``(organized_set, repaired_flag)``. The set contains the
            organised ``(season, episode)`` tuples. The flag is ``True`` when at
            least one organised file was replaced by a fresher root copy.
        """

        def played(video: Path) -> float:
            """A video's minutes; 0 when they cannot be read."""
            return video_minutes(video) or 0.0

        # Several files of one number: two specials may be two episodes. An ordinary episode is the last listed.
        organized_files: dict[tuple[int, int], list[Path]] = {}
        for season_dir in show_dir.iterdir():
            if season_dir.is_dir() and SEASON_DIR_RE.match(season_dir.name):
                for f in season_dir.iterdir():
                    # A hidden file is no organised episode: a ``.replacing-`` aside an interrupted replace
                    # left may hold the only copy, and taken as the episode it would be replaced (R-3).
                    # It is named, never touched, as the merge names a ``.merging-`` landing.
                    if f.name.startswith(_ASIDE_PREFIX):
                        log.warning("replace_aside_found", aside=str(f))
                    if f.name.startswith("."):
                        continue
                    if f.is_file() and f.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS:
                        m = _SXXEXX_RE.search(f.stem)
                        if m:
                            organized_files.setdefault((int(m.group(1)), int(m.group(2))), []).append(f)

        repaired = False
        if organized_files:
            root_copies: dict[tuple[int, int], list[Path]] = {}
            for f in list(show_dir.iterdir()):
                if not f.is_file() or f.suffix.lstrip(".").lower() not in VIDEO_EXTENSIONS:
                    continue
                if f.name.startswith(".") or is_sample_path(show_dir, f):
                    continue
                m = _SXXEXX_RE.search(f.stem)
                if not m:
                    continue
                key = (int(m.group(1)), int(m.group(2)))
                if key in organized_files:
                    root_copies.setdefault(key, []).append(f)
            foreign = left_for_another_show(show_dir, [f for one in root_copies.values() for f in one], None, reasons)
            root_copies = {key: [f for f in one if f not in foreign] for key, one in root_copies.items()}
            for key, copies in root_copies.items():
                for filed in organized_files[key] if key[0] == 0 else organized_files[key][-1:]:
                    # A special of other words is another one: it is filed beside, never in its place.
                    alike = [one for one in copies if not _another_special(filed, one)]
                    # Only the newest root copy replaces the organised one, once (R-3): the listing order is no
                    # date, and a second replace would set aside the copy just filed. The others stay at the root.
                    # Nor one that is no whole episode: a bonus, a part, a copy much shorter than the one filed.
                    # The one filed says how long the episode is, to the minute.
                    its = [filed] if key[0] == 0 else organized_files[key]
                    length = sum(map(played, its)) if (parted := in_parts(its)) else played(filed)
                    named = {key: {"title": title_after_episode(filed.stem), "runtime_minutes": length}}
                    pieces = episode_pieces(alike, named, WHOLE_FILM)
                    beside = alike if parted else [one for one in alike if one in pieces.parts]
                    said = {one: piece_reason(None, one, Piece.BESIDE, played(one), length) for one in beside}
                    said = pieces.held | said
                    covered = episode_name_span(filed.name)
                    alike = [one for one in alike if one not in said and episode_name_span(one.name) == covered]
                    alike, shorter = whole_copies(alike, filed)
                    if reasons is not None:
                        reasons.extend(one for one in (*said.values(), *shorter) if one not in reasons)
                    newest = _newest_root_copy(alike) if alike else None
                    if newest is not None and _replace_organised_episode(
                        filed, newest, show_dir, self._journal, dry_run=self.dry_run
                    ):
                        copies.remove(newest)
                        repaired = True

        return set(organized_files.keys()), repaired

    def _repair_episode_files(
        self,
        show_dir: Path,
        organized: set[tuple[int, int]],
        reasons: list[StepReason] | None = None,
    ) -> bool:
        """Organise new root-level video files into season directories.

        Finds video files at the show root that parse as ``SxxExx`` but are
        not yet in any ``Saison XX/`` directory, fetches TMDB episode data,
        deduplicates, renames, and moves them into place. Generates episode
        NFOs for moved files.

        Args:
            show_dir: Path to the TV show directory.
            organized: Set of already-organised ``(season, episode)`` tuples.
            reasons: When given, receives each season the provider did not answer for, and what could not be done for
                the episodes filed.

        Returns:
            True if any repair was applied.
        """
        root_new: dict[tuple[int, int], list[Path]] = {}
        for f in list(show_dir.iterdir()):
            if not f.is_file() or f.suffix.lstrip(".").lower() not in VIDEO_EXTENSIONS:
                continue
            if is_sample_path(show_dir, f):
                continue
            if is_merge_landing(f):
                # An interrupted merge's landing may hold the only copy: said, never deduplicated (wave 3, W3).
                log.warning("repair_merge_landing_kept", path=str(f))
                continue
            m = _SXXEXX_RE.search(f.stem)
            if not m:
                continue
            key = (int(m.group(1)), int(m.group(2)))
            if key in organized:
                beside = _filed_specials(show_dir, *key) if key[0] == 0 else []
                if not beside or any(not _another_special(one, f) for one in beside):
                    continue
                _say_kept_beside(f, beside, reasons)
            root_new.setdefault(key, []).append(f)

        if not root_new:
            return False
        for (season, _), files in root_new.items():
            first, *others = group_by_words(files) if season == 0 else [files]
            for group in others:
                _say_kept_beside(group[0], first, reasons)

        nfo_path = show_dir / "tvshow.nfo"
        # TV-show repair must read TVDB id first (primary scraper for series per
        # series_scraping priority); TMDB is the fallback when the NFO carries
        # no TVDB id. Bailing out on a missing TMDB id alone would block every
        # TVDB-only show from being repaired.
        tvdb_id = self._extract_tvdb_id_from_nfo(nfo_path)
        tmdb_id = self._extract_tmdb_id_from_nfo(nfo_path)
        if not tvdb_id and not tmdb_id:
            log.warning("repair_root_episodes_no_id", show=show_dir.name)
            return False

        repaired = False
        try:
            season_nums = sorted({s for s, _ in root_new})
            failed: list[int] = []
            if tvdb_id:
                # Lazy import: tv_service imports from this module, so a top-level
                # import would be circular. The conversion is needed because
                # ``_generate_episode_nfos`` consumes show_data as a dict.
                from personalscraper.scraper.models import ScraperExternalIds  # noqa: PLC0415
                from personalscraper.scraper.tv_service import _tvdb_series_to_show_data  # noqa: PLC0415

                # Direct-dispatch (sub-phase 7.4 audit): the NFO-stored TVDB id was
                # minted by TVDB, and this sequence calls ``get_series`` +
                # ``_fetch_season_episodes_tvdb`` (uses ``get_series_episodes``) which
                # are TVDB-specific and not covered by any capability Protocol in
                # ``_contracts.py``. Chain fallback would silently swap the canonical
                # data source — forbidden for ID-bound refetch.
                tvdb_client = cast("TVDBClient", self._registry.get("tvdb"))
                tvdb_data = tvdb_client.get_series(tvdb_id)
                external_ids = tvdb_data.external_ids if hasattr(tvdb_data, "external_ids") else {}
                imdb_id = external_ids.get("imdb") or ""
                show_data = _tvdb_series_to_show_data(
                    tvdb_data,
                    tvdb_id,
                    tvdb_client,
                    preferred_language="fr-FR",
                    fallback_language="en-US",
                    external_ids=ScraperExternalIds(tmdb_id=tmdb_id, imdb_id=imdb_id),
                )
                root_api_episodes = _fetch_season_episodes_tvdb(tvdb_client, tvdb_id, season_nums, failed)
                self._note_unread_titles(tvdb_id, root_api_episodes, show_dir)
            else:
                assert tmdb_id is not None
                from personalscraper.scraper._movie_convert import _coerce_to_show_data

                # Direct-dispatch (sub-phase 7.4 audit): the NFO-stored TMDB id was
                # minted by TMDB, and ``_fetch_season_episodes`` calls TMDB-specific
                # ``get_tv_season`` — not in any capability Protocol. ID-bound
                # canonical refetch, chain fallback forbidden.
                tmdb_client = cast("TMDBClient", self._registry.get("tmdb"))
                show_data = _coerce_to_show_data(tmdb_client.get_tv(tmdb_id))
                root_api_episodes = _fetch_season_episodes(tmdb_client, tmdb_id, season_nums, failed)

            # Not known to be missing at the provider: no name is made up for an episode it may list.
            root_new = {key: files for key, files in root_new.items() if key[0] not in failed}
            foreign = left_for_another_show(
                show_dir, [f for files in root_new.values() for f in files], root_api_episodes, reasons
            )
            root_new = {
                key: kept for key, files in root_new.items() if (kept := [f for f in files if f not in foreign])
            }
            _say_unread(failed, reasons)

            _cfg = getattr(self, "config", None)
            allow_synthetic_rename = (
                _cfg is None or _cfg.metadata.episode_scraping_policy.allow_synthetic_rename_on_unmatched
            )
            root_moved: dict[Path, dict[str, Any]] = {}
            # A PIECE IS NO COPY: taken for one, a bonus took the episode's place, and of two parts the older went.
            pieces = episode_pieces([one for files in root_new.values() for one in files], root_api_episodes)
            if reasons is not None:
                reasons.extend(pieces.held.values())
            if pieces.parts:
                root_moved = self._file_parts(show_dir, list(pieces.parts), root_api_episodes)
                repaired = bool(root_moved)
            aside = {*pieces.held, *pieces.parts}
            root_new = {key: [one for one in files if one not in aside] for key, files in root_new.items()}
            for (s_num, e_num), group in (
                (key, group) for key, files in root_new.items() if files for group in group_by_words(files)
            ):
                # Each judged against the older copies it would remove: one too short is set aside, and said.
                candidates, shorter = whole_copies(group)
                if reasons is not None:
                    reasons.extend(shorter)
                if not candidates:
                    continue
                # Built before the move: it reads which root copy is filed, and under what name.
                sheets = _build_root_moved_map({(s_num, e_num): candidates}, root_api_episodes, show_dir, self.patterns)
                # An episode the repair could not file is still at the root: no sheet in its season for it.
                if _dedup_and_move_root_episode(
                    show_dir,
                    s_num,
                    e_num,
                    candidates,
                    root_api_episodes,
                    self.patterns,
                    self.dry_run,
                    allow_synthetic_rename=allow_synthetic_rename,
                    journal=self._journal,
                ):
                    root_moved |= sheets
                    repaired = True

            if root_moved and not self.dry_run:
                self._generate_episode_nfos(root_moved, show_dir, show_data, reasons=reasons)
        except (OSError, ConnectionError, TimeoutError, ValueError, KeyError) as e:
            log.warning("repair_root_episodes_failed", show=show_dir.name, exc_info=True, error=str(e))

        return repaired

    def _file_parts(
        self, show_dir: Path, parts: list[Path], episodes: dict[tuple[int, int], dict[str, Any]]
    ) -> dict[Path, dict[str, Any]]:
        """File the parts of whole episodes from the show's root into their seasons.

        Args:
            show_dir: The show's folder.
            parts: Them.
            episodes: The provider's episodes.

        Returns:
            What :meth:`_generate_episode_nfos` takes for them; empty when none is an episode it lists.
        """
        matched = match_episode_files(parts, episodes, allow_synthetic_rename=False)
        if matched:
            seasons = [{"season_number": one, "episode_number": 0} for one in {m["season"] for m in matched.values()}]
            create_season_dirs(show_dir, seasons, self.patterns, self.dry_run)
            rename_episodes(matched, show_dir, self.patterns, self.dry_run)
        return matched

    def _repair_artwork(self, show_dir: Path, reasons: list[StepReason] | None = None) -> bool:
        """Organise unstructured episodes from non-season subdirectories.

        Finds video files in non-season subdirectories (raw torrent dirs),
        fetches TMDB episode data, matches local files to episodes, renames
        and moves them into proper season directories, and generates per-episode
        NFO files.

        Args:
            show_dir: Path to the TV show directory.
            reasons: When given, receives each season the provider did not answer for, and what could not be done for
                the episodes filed.

        Returns:
            True if any repair was applied.
        """
        unorganized = sorted(
            f
            for f in show_dir.rglob("*")
            if f.is_file()
            and f.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS
            and not SEASON_DIR_RE.match(f.parent.name)
            and f.parent != show_dir
            and ".actors" not in f.relative_to(show_dir).parts
            and not in_trailers_folder(show_dir, f)
            and not is_sample_path(show_dir, f)
            and not is_extras_path(show_dir, f)
        )

        if not unorganized:
            return False

        nfo_path = show_dir / "tvshow.nfo"
        # TVDB-primary repair (see ``_repair_episode_files`` for the rationale).
        tvdb_id = self._extract_tvdb_id_from_nfo(nfo_path)
        tmdb_id = self._extract_tmdb_id_from_nfo(nfo_path)
        if not tvdb_id and not tmdb_id:
            log.warning("repair_organize_episodes_no_id", show=show_dir.name)
            return False

        try:
            # Discover season numbers from the local filesystem: the Saison NN/
            # dirs UNION the season of every video file below the show folder
            # (once the provider's show data is in, see ``_seasons_to_request``).
            # A season pack merged beside an existing Saison NN/ (a show split
            # across two torrent folders) carries a season no folder names yet;
            # leaving it out made the pack look like a phantom season and
            # relabelled it. It is also the bootstrap for a raw torrent layout
            # (no Saison NN/ yet), so the repair can build the structure.
            dir_seasons = {
                s for d in show_dir.iterdir() if d.is_dir() and (s := season_number_from_dir(d.name)) is not None
            }
            local_seasons = _local_show_seasons(show_dir)
            failed: list[int] = []
            # Lazy import (tv_service imports from this module): the seasons the provider
            # lists, so a listed season is never taken for a phantom one while matching.
            from personalscraper.scraper.tv_service import _provider_season_numbers  # noqa: PLC0415

            if tvdb_id:
                from personalscraper.scraper.models import ScraperExternalIds  # noqa: PLC0415
                from personalscraper.scraper.tv_service import _tvdb_series_to_show_data  # noqa: PLC0415

                # Direct-dispatch (sub-phase 7.4 audit): mirror of
                # ``_repair_episode_files`` TVDB branch — TVDB-specific
                # ``get_series`` + ``_fetch_season_episodes_tvdb``
                # (``get_series_episodes``) not covered by any Protocol.
                # ID-bound canonical refetch, chain fallback forbidden.
                tvdb_client = cast("TVDBClient", self._registry.get("tvdb"))
                tvdb_data = tvdb_client.get_series(tvdb_id)
                external_ids = tvdb_data.external_ids if hasattr(tvdb_data, "external_ids") else {}
                imdb_id = external_ids.get("imdb") or ""
                show_data = _tvdb_series_to_show_data(
                    tvdb_data,
                    tvdb_id,
                    tvdb_client,
                    preferred_language="fr-FR",
                    fallback_language="en-US",
                    external_ids=ScraperExternalIds(tmdb_id=tmdb_id, imdb_id=imdb_id),
                )
                season_nums = _seasons_to_request(dir_seasons, local_seasons, _provider_season_numbers(show_data))
                api_episodes = _fetch_season_episodes_tvdb(tvdb_client, tvdb_id, season_nums, failed)
                self._note_unread_titles(tvdb_id, api_episodes, show_dir)
            else:
                assert tmdb_id is not None
                from personalscraper.scraper._movie_convert import _coerce_to_show_data

                # Direct-dispatch (sub-phase 7.4 audit): mirror of
                # ``_repair_episode_files`` TMDB branch — TMDB-specific
                # ``get_tv_season`` via ``_fetch_season_episodes`` not covered
                # by any Protocol. ID-bound canonical refetch, chain
                # fallback forbidden.
                tmdb_client = cast("TMDBClient", self._registry.get("tmdb"))
                show_data = _coerce_to_show_data(tmdb_client.get_tv(tmdb_id))
                season_nums = _seasons_to_request(dir_seasons, local_seasons, _provider_season_numbers(show_data))
                api_episodes = _fetch_season_episodes(tmdb_client, tmdb_id, season_nums, failed)

            _say_unread(failed, reasons)
            unorganized = [f for f in unorganized if _extract_season_episode(f.name)[0] not in failed]
            foreign = left_for_another_show(show_dir, unorganized, api_episodes, reasons)
            unorganized = [f for f in unorganized if f not in foreign]
            if not api_episodes:
                return False

            # Honour the unmatched-episode policy in the repair path too —
            # otherwise the contract is enforced only on full scrapes and
            # bypassed on the (faster) repair path, leaving the Top Chef Le
            # Concours Parallèle S17 case mis-renamed.
            _cfg = getattr(self, "config", None)
            allow_synthetic_rename = (
                _cfg is None or _cfg.metadata.episode_scraping_policy.allow_synthetic_rename_on_unmatched
            )
            held: dict[Path, StepReason] = {}
            matched = match_episode_files(
                unorganized,
                api_episodes,
                allow_synthetic_rename=allow_synthetic_rename,
                provider_seasons=_provider_season_numbers(show_data),
                pieces=held,
            )
            if reasons is not None:
                reasons.extend(held.values())
            if not matched:
                return False

            needed_seasons = sorted({info["season"] for info in matched.values()})
            ep_list = [{"season_number": s, "episode_number": 0} for s in needed_seasons]
            create_season_dirs(show_dir, ep_list, self.patterns, self.dry_run)
            count = rename_episodes(
                matched,
                show_dir,
                self.patterns,
                self.dry_run,
                remove_sibling=self._written.remover(self._journal, actor="scrape", detail=LEFT_BY_A_RENAME),
            )
            if count > 0:
                log.info("repair_episodes_organized", count=count, show=show_dir.name)
            self._generate_episode_nfos(matched, show_dir, show_data, reasons=reasons)
            return count > 0
        except (OSError, ConnectionError, TimeoutError, ValueError, KeyError) as e:
            log.warning("repair_organize_episodes_failed", show=show_dir.name, exc_info=True, error=str(e))
            return False

    def _check_missing_movie_artwork(self, movie_dir: Path, title: str) -> list[str]:
        """List the essential artwork a movie directory has no real image of.

        Checks poster and background only (the two files required by
        the fast-skip gate in _has_unscraped_items).

        Args:
            movie_dir: Path to the movie directory.
            title: Movie title for filename patterns.

        Returns:
            List of missing artwork filenames. Empty if both present.
        """
        missing = []
        poster = self.patterns.format("movie_poster", Title=title)
        if image_state(movie_dir / poster).replaceable:
            missing.append(poster)
        if lacks_background(movie_dir):
            missing.append(self.patterns.background)
        return missing

    def _check_missing_tvshow_artwork(self, show_dir: Path) -> list[str]:
        """List the essential artwork a TV show directory has no real image of.

        Checks show-level poster/background and season posters for seasons
        already present on disk.

        Args:
            show_dir: Path to the TV show directory.

        Returns:
            List of missing artwork filenames. Empty if both present.
        """
        missing = []
        if image_state(show_dir / self.patterns.tvshow_poster).replaceable:
            missing.append(self.patterns.tvshow_poster)
        if lacks_background(show_dir):
            missing.append(self.patterns.background)
        for season_dir in show_dir.iterdir():
            season_num = season_number_from_dir(season_dir.name) if season_dir.is_dir() else None
            if season_num is None:
                continue
            season = season_number_from_dir(season_dir.name) or 0
            poster_name = self.patterns.format("season_poster", Season=season)
            if best_of(season_posters(show_dir, season))[1].replaceable:
                missing.append(poster_name)
        return missing

    @staticmethod
    def _extract_tmdb_id_from_nfo(nfo_path: Path) -> int | None:
        """Extract the TMDB id from a valid NFO file.

        Reads the ``<uniqueid type="tmdb">`` value through the single canonical
        NFO parser (:func:`personalscraper.nfo_utils.extract_nfo_metadata`) and
        coerces it to ``int`` — no third bespoke parser (SCRAPER-09).

        Args:
            nfo_path: Path to the NFO file.

        Returns:
            TMDB id as ``int``, or ``None`` if absent or non-numeric.
        """
        raw = extract_nfo_metadata(nfo_path).get("tmdb_id")
        return _coerce_numeric_nfo_id(raw, nfo_path, "tmdb")

    @staticmethod
    def _extract_tvdb_id_from_nfo(nfo_path: Path) -> int | None:
        """Extract the TVDB id from a valid NFO file.

        TVDB is the primary scraper for TV shows (per ``metadata.json5``
        ``series_scraping`` priority), so the repair pass reads the TVDB
        ``<uniqueid>`` first and only falls back to TMDB when absent. Reads
        through the single canonical NFO parser
        (:func:`personalscraper.nfo_utils.extract_nfo_metadata`, SCRAPER-09).

        Args:
            nfo_path: Path to the NFO file.

        Returns:
            TVDB id as ``int``, or ``None`` if absent or non-numeric.
        """
        raw = extract_nfo_metadata(nfo_path).get("tvdb_id")
        return _coerce_numeric_nfo_id(raw, nfo_path, "tvdb")

    def _remove_residual_sheet(self, nfo: Path) -> bool:
        """Remove a sheet that is not the medium's own, when the application wrote it; a dry run only says so.

        Args:
            nfo: The sheet.

        Returns:
            Whether it went, or would. One a person or a release put there stays: it keeps nothing from being filed.
        """
        try:
            if self.dry_run:
                would = self._written.wrote(nfo)
                if would:
                    log.info("repair_residual_nfo_would_remove", filename=nfo.name)
                return would
            return self._written.remove_own(nfo, self._journal, actor="scrape", detail=_RESIDUAL_SHEET)
        except OSError as exc:
            log.warning("repair_residual_nfo_delete_failed", filename=nfo.name, error=str(exc))
            return False

    def _repair_movie_dir(self, movie_dir: Path, title: str) -> bool:
        """Repair a movie directory with valid NFO.

        Removes the residual NFOs the application wrote; {sanitized_title}.nfo and anyone else's stay.
        Does not re-scrape or re-match.

        Args:
            movie_dir: Path to the movie directory.
            title: Parsed movie title from folder name.

        Returns:
            True if any repair was applied.
        """
        repaired = False
        expected_nfo = sanitize_filename(title) + ".nfo"

        for nfo in movie_dir.glob("*.nfo"):
            if is_merge_landing(nfo):
                log.warning("repair_merge_landing_kept", path=str(nfo))
                continue
            # Compared by name key: HFS+ lists every name NFD while the title is NFC,
            # and the movie's own NFO must not read as a residual.
            if name_key(nfo.name) != name_key(expected_nfo):
                repaired = self._remove_residual_sheet(nfo) or repaired

        return repaired

    def _verify_existing_scrape(self, show_dir: Path, nfo_path: Path) -> tuple[bool, str]:
        """Thin wrapper over ``verify_tvshow_scrape_drift``.

        Kept as an instance method so existing call sites keep threading
        ``self.patterns`` through the class.

        Args:
            show_dir: Path to the TV show directory.
            nfo_path: Path to ``tvshow.nfo``.

        Returns:
            ``(is_valid, reason)`` — see ``verify_tvshow_scrape_drift``.
        """
        return verify_tvshow_scrape_drift(show_dir, nfo_path, self.patterns)

    def _repair_tvshow_dir(self, show_dir: Path, result: ScrapeResult | None = None) -> bool:
        """Repair a TV show directory with valid NFO.

        1. Remove the residual NFOs the application wrote at the root (never tvshow.nfo).
        2. Remove root MKV duplicates (same SxxExx in Saison XX/).
        3. Organize new root episodes not yet in Saison XX/ (if TMDB ID available).
           Dedup rule: when multiple root files match the same SxxExx, keep the
           newest by mtime and delete the others before organizing.
        4. Organize unstructured episodes from non-season subdirs (if TMDB ID available).
        5. Bring beside its episode each subtitle a staged show's releases put elsewhere.

        Args:
            show_dir: Path to the TV show directory.
            result: The scrape's result, given each season the provider did not answer for, what could not be done for
                the episodes filed and what is to be said of the subtitles; without one, the subtitles are not looked
                at.

        Returns:
            True if any repair was applied.
        """
        repaired = False
        reasons = None if result is None else result.reasons
        found = [one for one in show_dir.rglob("*") if one.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS]

        # 1. Remove residual NFOs at root (keep tvshow.nfo)
        for nfo in show_dir.glob("*.nfo"):
            if is_merge_landing(nfo):
                log.warning("repair_merge_landing_kept", path=str(nfo))
                continue
            if nfo.name != "tvshow.nfo":
                repaired = self._remove_residual_sheet(nfo) or repaired

        # 2 + 3. Collect organised episodes from season dirs + remove root duplicates
        organized, season_repaired = self._repair_season_dir(show_dir, reasons)
        if season_repaired:
            repaired = True

        # 3b. Organise new root video files into season dirs
        if self._repair_episode_files(show_dir, organized, reasons):
            repaired = True

        # 4. Organise unstructured episodes from non-season subdirs
        if self._repair_artwork(show_dir, reasons):
            repaired = True

        if result is not None and self._attach_subtitles(show_dir, result, found):
            repaired = True

        # Always clean residual torrent dirs (even if no unorganized episodes)
        if not self.dry_run:
            try:
                cleaned = _cleanup_empty_release_dirs(
                    show_dir,
                    staging_dir=_staging_dir_of(getattr(self, "config", None)),
                    journal=self._journal,
                    written=self._written,
                )
                if cleaned > 0:
                    repaired = True
            except OSError as exc:
                log.warning("repair_clean_release_dirs_failed", show=show_dir.name, error=str(exc))

        return repaired


def _filed_specials(show_dir: Path, season: int, episode: int) -> list[Path]:
    """The videos of a special's number the show's season folders hold.

    Args:
        show_dir: The show's folder.
        season: Its season.
        episode: Its number.

    Returns:
        Them, by name.
    """
    return sorted(
        file
        for folder in show_dir.iterdir()
        if folder.is_dir() and SEASON_DIR_RE.match(folder.name)
        for file in folder.iterdir()
        if file.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS
        and not file.name.startswith(".")
        and (m := _SXXEXX_RE.search(file.stem)) is not None
        and (int(m.group(1)), int(m.group(2))) == (season, episode)
    )


def _another_special(filed: Path, root_file: Path) -> bool:
    """Whether a root file may be another special than one filed under its number.

    Both can stay here, one at the root and one in its season: of two files of one name that says no words, only those
    of one size are taken for copies.

    Args:
        filed: The one filed.
        root_file: The one at the root.

    Returns:
        Whether it may; ``True`` when a size cannot be read.
    """
    if may_be_another_special(filed.name, root_file.name):
        return True
    if not is_untitled_special(filed.name):
        return False
    try:
        return filed.stat().st_size != root_file.stat().st_size
    except OSError:
        return True


def _say_kept_beside(special: Path, beside: list[Path], reasons: list[StepReason] | None) -> None:
    """Say that a special stays beside those of its number: their words are not the same.

    Args:
        special: It.
        beside: The others.
        reasons: What the step says of the show, if anything listens.
    """
    others = [one.name for one in beside]
    log.warning("special_kept_beside_another", kept=special.name, filed=others)
    if reasons is not None:
        reasons.append(StepReason(StepReasonCode.SCRAPE_SPECIAL_KEPT, {"file": special.name, "files": others}))


def _say_unread(seasons: list[int], reasons: list[StepReason] | None) -> None:
    """Say each season a provider did not answer for, once.

    Args:
        seasons: The seasons.
        reasons: What the step says of the show, if anything listens.
    """
    said = [StepReason(StepReasonCode.SCRAPE_SEASON_UNREAD, {"season": season}) for season in seasons]
    if reasons is not None:
        reasons.extend(one for one in said if one not in reasons)


def _staging_dir_of(config: Config | None) -> Path | None:
    """The staging root of *config*, ``None`` without one.

    Args:
        config: The scraper's config, if any.

    Returns:
        The staging directory, or ``None``.
    """
    return config.paths.staging_dir if config is not None else None


def _newest_root_copy(copies: list[Path]) -> Path | None:
    """The most recently modified root copy of one episode; ``None`` when a time cannot be read.

    Args:
        copies: The root copies of one organised episode.

    Returns:
        The newest (size breaks a tie), or ``None``: an unread time proves no order, and every copy stays.
    """
    try:
        stats = {copy: copy.stat() for copy in copies}
    except OSError as exc:
        log.warning("repair_root_copies_unstated", files=[copy.name for copy in copies], error=str(exc))
        return None
    return max(copies, key=lambda copy: (stats[copy].st_mtime, stats[copy].st_size))


def _put_back(moved: Path, original: Path) -> None:
    """Rename a file back to the name it had, never over another, saying where it stays when refused.

    Args:
        moved: Where the file is now.
        original: The name it had.
    """
    try:
        if os.path.lexists(original):
            # The name is held by another file (the root copy whose own put-back was refused): a rename
            # would write over it.
            raise FileExistsError(f"the name is taken: {original.name}")
        moved.rename(original)
    except OSError as exc:
        # The file is kept under the name it has now: said by path, found again by the next repair's listing.
        log.error("replace_put_back_failed", kept=str(moved), name=str(original), error=str(exc))


def _replace_organised_episode(
    old_file: Path, root_file: Path, show_dir: Path, journal: DestructionPort, *, dry_run: bool
) -> bool:
    """Put a root copy of an organised episode in its place, the older copy removed last (R-3).

    The operator's « the latest download supersedes » holds for the same episodes only: the two names
    must cover the same episodes, read whole (``S01E01-E02``), else nothing is touched. The root file
    is moved in first, under the organised name (its extension kept), and only then is the older copy
    removed, the whole act journaled first; a move or a removal that fails puts both back.

    Args:
        old_file: The organised episode.
        root_file: The root copy of it.
        show_dir: The show's folder, for the log.
        journal: The destructive journal.
        dry_run: Touch nothing; log what would be done.

    Returns:
        Whether the organised episode was (or would be) replaced.
    """
    from personalscraper.dispatch._item import _covered_episodes  # noqa: PLC0415 — the dispatch's own reading
    from personalscraper.process._journal import journaled  # noqa: PLC0415 — process imports the scraper

    old_covered, root_covered = _covered_episodes(old_file.name), _covered_episodes(root_file.name)
    if _another_special(old_file, root_file):
        log.warning("special_kept_beside_another", kept=old_file.name, filed=root_file.name)
        return False
    # An empty coverage of the organised episode is a name no reader parses: what it holds is unknown, so
    # it is kept, never replaced because the root copy reads empty too.
    if not old_covered or root_covered is None or set(old_covered) != set(root_covered):
        log.warning("repair_root_duplicate_kept_coverage", new=root_file.name, kept=str(old_file.relative_to(show_dir)))
        return False
    if dry_run:
        log.info("repair_root_duplicate_would_replace", new=root_file.name, removed=str(old_file.relative_to(show_dir)))
        return True
    dest = old_file.with_suffix(root_file.suffix)
    aside = old_file.with_name(f"{_ASIDE_PREFIX}{old_file.name}")

    def _replace() -> None:
        if os.path.lexists(aside) or (dest != old_file and os.path.lexists(dest)):
            raise FileExistsError(f"cannot replace {old_file.name} in place: its aside or new name is taken")
        old_file.rename(aside)
        try:
            root_file.rename(dest)
        except OSError:
            _put_back(aside, old_file)
            raise
        try:
            aside.unlink()
        except OSError:
            # The older copy could not go: both are put back where they were, the key still organised.
            # Each step is tried on its own, so a refused one never keeps the other from running.
            _put_back(dest, root_file)
            _put_back(aside, old_file)
            raise

    try:
        journaled(
            journal,
            op=OP_DELETE,
            path=old_file,
            actor="scrape",
            detail=_REPLACED_DETAIL.format(root_file.name),
            act=_replace,
        )
    except OSError as exc:
        log.warning("repair_root_duplicate_replace_failed", old_file=old_file.name, error=str(exc))
        return False
    log.info("repair_root_duplicate_replaced", new=root_file.name, removed=str(old_file.relative_to(show_dir)))
    return True
