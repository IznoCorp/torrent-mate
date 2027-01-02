"""TV show scraper — canonical write + operator-forced resolve.

Split out of :mod:`personalscraper.scraper.tv_service` to keep both modules
under the 1000-LOC hard ceiling (``scripts/check-module-size.py``). Holds the
canonical show-write (:meth:`TvServiceWriteMixin._write_confirmed_show`) shared
by the automatic scrape and the forced resolve, plus the forced-resolve entry
points (:meth:`scrape_tvshow_forced` / :meth:`_forced_series_lookup`) that let a
manual resolution reuse the SAME complete write as the automatic scrape — folder
rename, episode rename, per-episode NFOs and artwork — instead of the previous
NFO-only write that left episodes unrenamed and ``verify`` blocking dispatch.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

import requests

from personalscraper.api._contracts import MediaType
from personalscraper.api.metadata._contracts import TvDetailsProvider
from personalscraper.conf.classifier import _read_nfo_category
from personalscraper.conf.sandbox_guard import assert_all_within_sandbox
from personalscraper.core.media_types import VIDEO_EXTENSIONS, in_trailers_folder, is_extras_path, is_sample_path
from personalscraper.logger import get_logger
from personalscraper.namesakes import aired_years, of_another_show, stated_show_year
from personalscraper.naming_patterns import SEASON_DIR_RE
from personalscraper.reports.reasons import StepReason, StepReasonCode
from personalscraper.scraper._drift_persistence import DriftIssueStore
from personalscraper.scraper._loose_subtitles import attach_episode_subtitles
from personalscraper.scraper._match import details_failed, to_wait_for
from personalscraper.scraper._other_works import names_only_another_show, say_names_another
from personalscraper.scraper._shared import ScrapeResult, refuse_unwritten_sheet
from personalscraper.scraper._tvdb_convert import fetch_show_data
from personalscraper.scraper._writeback import (
    keep_former_apart,
    names_no_other,
    remove_former_medium,
    remove_sheets_aside,
    titled_for_another,
)
from personalscraper.scraper.classifier import _parse_folder_name
from personalscraper.scraper.plexmatch import PLEXMATCH_FILENAME, write_plexmatch
from personalscraper.scraper.rename_service import (
    JoinsStaged,
    _cleanup_empty_release_dirs,
    _cleanup_stale_files,
    apply_canonical_dir_rename,
)
from personalscraper.text_utils import canonical_name
from personalscraper.verify.unplaced import placed_videos
from personalscraper.written_files import WrittenFiles, sheet_held

if TYPE_CHECKING:
    from collections.abc import Callable

    from personalscraper.api.metadata.registry import ProviderRegistry
    from personalscraper.conf.models.config import Config
    from personalscraper.core.destruction_port import DestructionPort
    from personalscraper.core.filing_port import FiledRecords
    from personalscraper.former_files import FormerAside
    from personalscraper.naming_patterns import NamingPatterns
    from personalscraper.scraper.artwork import ArtworkDownloader
    from personalscraper.scraper.confidence import MatchResult
    from personalscraper.scraper.nfo_generator import NFOGenerator

log = get_logger("scraper")

# A file this scraper already renamed: ``S01E01 - Title.mkv`` (or a ranged ``S01E01-E10 - ...``).
_CANONICAL_EPISODE_RE = re.compile(r"^S\d{2}E\d{2,}", re.IGNORECASE)


def _hold_nothing(_folder: Path) -> None:
    """Take no lock on a staged folder: no journey runs beside this scrape.

    Args:
        _folder: The folder joined.
    """


class TvServiceWriteMixin:
    """Canonical TV-show write + operator-forced resolve entry points.

    Composed into :class:`~personalscraper.scraper.orchestrator.Scraper`
    alongside the other scraper mixins via multiple inheritance. Declares the
    cross-mixin attributes/methods it consumes so mypy resolves them (the
    established mixin pattern — see :class:`TvServiceMixin`).
    """

    patterns: NamingPatterns
    dry_run: bool
    config: Config | None
    _registry: ProviderRegistry
    _journal: DestructionPort
    # Class default: a scraper given no records renames no library folder.
    _filings: FiledRecords | None = None
    # What holds the staged folder a journey's show joins. Class default: a run or a command, which excludes every
    # journey, holds nothing.
    enter_staged: Callable[[Path], None] | None = None
    # What moves out a corrected folder's former files a person confirmed. Class default: none was.
    former: FormerAside | None = None
    _written: WrittenFiles
    _imdb: Any
    _rotten_tomatoes: Any
    _scraper_language: str
    _scraper_fallback_language: str
    _nfo: NFOGenerator
    _artwork: ArtworkDownloader
    _classify_item: Callable[..., str | None]
    _resolve_title: Callable[..., str]
    _strip_trailing_year: Callable[[str], str]
    scrape_tvshow: Callable[[Path], ScrapeResult]
    _build_episode_map: Callable[..., dict[tuple[int, int], dict[str, Any]]]
    _xref_enrichment: Callable[..., None]
    _match_seasons: Callable[..., tuple[int, list[str]]]

    def _attach_subtitles(self, show_dir: Path, result: ScrapeResult, found: list[Path]) -> bool:
        """Bring beside its episode each subtitle a staged show's releases put elsewhere.

        Args:
            show_dir: The show's folder.
            result: The scrape's result.
            found: The videos as this scrape found them.

        Returns:
            Whether one was moved; never one of a library show, nor in a dry run.
        """
        staging = self.config.paths.staging_dir if self.config is not None else None
        if self.dry_run or (staging is not None and not show_dir.is_relative_to(staging)):
            return False
        return attach_episode_subtitles(show_dir, result, found=found)

    def _write_confirmed_show(
        self,
        show_dir: Path,
        match: MatchResult,
        show_data: dict[str, Any],
        tmdb_id: int | None,
        resolved_title: str,
        title: str,
        year: int | None,
        result: ScrapeResult,
        *,
        drift_rescrape_episode_nfo: bool,
        episodes: dict[tuple[int, int], dict[str, Any]] | None = None,
        told: bool = False,
    ) -> ScrapeResult:
        """Apply a confirmed TV-show match to the folder (rename + NFO + episodes + artwork).

        The canonical write shared by the automatic scrape
        (:meth:`~personalscraper.scraper.tv_service.TvServiceMixin.scrape_tvshow`,
        after a confident/selected match) and the operator-forced resolve
        (:meth:`scrape_tvshow_forced`). Renames the folder to ``Show (Year)``,
        classifies the category, writes ``tvshow.nfo``, sweeps episodes into
        ``Saison NN/`` with canonical names + per-episode NFOs, and downloads
        artwork — exactly the shape ``verify`` and dispatch expect. Extracted
        verbatim from ``scrape_tvshow`` so a manual resolution produces an
        identical, complete result instead of a partial NFO-only write.

        Args:
            show_dir: The show's staging directory (pre-rename).
            match: The confirmed :class:`MatchResult` (provider id/title/year/source).
            show_data: Provider show details (legacy TMDB-shaped dict).
            tmdb_id: Cross-referenced TMDB id (``None`` for a TVDB-only show).
            resolved_title: Local/canonical title chosen for the folder name.
            title: Parsed (possibly episode-recovered) folder title.
            year: Parsed/inferred show year (fallback when the API omits one).
            result: The :class:`ScrapeResult` to populate and return.
            drift_rescrape_episode_nfo: When True, ALSO re-sweep episodes already
                in ``Saison NN/`` so per-episode NFOs are regenerated (a forced
                resolve always passes True; ``rename_episodes`` is idempotent).
            episodes: The show's episodes, when they were read before anything was touched; ``None`` reads them here,
                as does a folder joined, which holds other seasons.
            told: Whether a person or a grab said which show the folder holds: a year every file of it states then
                contradicts nothing.

        Returns:
            The populated :class:`ScrapeResult` (``action="scraped"`` on success).
        """
        from personalscraper.scraper.tv_service import _provider_season_numbers  # noqa: PLC0415 — a cycle

        # Canonical folder name — the SAME ``movie_dir`` pattern the movie
        # write-back uses, with an explicit no-year branch. (SCRAPER-04: this
        # side used to pass ``Year=""`` into the pattern and produce ``Title ()``
        # when the year was unknown; the movie side hand-rolled an f-string that
        # bypassed the pattern entirely — the inverted use both now avoid by
        # going through ``format`` with a real no-year path.)
        old_dir_name = show_dir.name  # Save before potential rename
        api_year = match.api_year or year
        # A TITLE OF DOTS ALONE NAMES NO FOLDER (row 789): refused and said, never renamed to a bare year.
        if not canonical_name(resolved_title):
            result.error = f"Rename refused, the title has no character a folder can be named by: {resolved_title!r}"
            return result
        canonical = self.show_folder_name(resolved_title, api_year)

        # Rename the folder to its canonical name via the shared rename block
        # (rename_service — NFC-aware, case-safe, merge-on-collision). NFC guard
        # + case-only-rename trap live in that helper; see
        # ``verify_tvshow_scrape_drift`` for the matching normalization on the
        # read side.
        # A FOLDER WITH NO SHEET YET JOINS THE ONE ITS SHOW HAS (« Top Chef (2025) », which the sort kept apart for its
        # year): this scrape has just given it the id the other's sheet must bear, and no file is replaced.
        joins = None
        if self.enter_staged is not None and told or not (show_dir / self.patterns.tvshow_nfo).exists():
            joins = JoinsStaged({f"{match.source}_id": str(match.api_id)}, self.enter_staged or _hold_nothing)
        renamed = apply_canonical_dir_rename(
            show_dir,
            canonical,
            dry_run=self.dry_run,
            result=result,
            media_type="tvshow",
            journal=self._journal,
            staging_dir=self.config.paths.staging_dir if self.config is not None else None,
            filings=self._filings,
            joins=joins,
        )
        if result.error is not None:
            return result
        if renamed != show_dir:
            show_dir = renamed
            # Non-critical: clean stale files from before the rename. TV show
            # artwork uses fixed names (poster.jpg, tvshow.nfo), so this is a
            # no-op for standard shows — kept as a safety net. A folder joined holds another's files: none is stale.
            try:
                if joins is None or not result.merged:
                    _cleanup_stale_files(
                        show_dir, old_dir_name, canonical, written=self._written, journal=self._journal
                    )
            except OSError as exc:
                log.warning("stale_cleanup_failed", directory=show_dir.name, error=str(exc))

        # Classify item — must run before NFO write so the
        # category_id can be embedded in the NFO by nfo_generator.
        # For TV shows matched via TVDB the source TMDB ID may differ from
        # match.api_id — use tmdb_id which was resolved above.
        nfo_path = show_dir / self.patterns.tvshow_nfo
        # Found drifted, the sheet was set aside before the search: the category a person wrote in it is still theirs.
        held = sheet_held(nfo_path)
        speaks = names_no_other(held, match.source, match.api_id)
        found = self._category_was_found(held)
        category_id = self._classify_item(
            media_type=MediaType.TV,
            path=show_dir,
            title=resolved_title,
            api_data=show_data,
            tmdb_id=tmdb_id,
            nfo_path=held if speaks else None,
            own_sheet=found,
            result=result,
        )
        result.category_id = category_id
        if category_id is None and self.config is not None:
            # Config is present but no category matched — skip this item
            result.action = "skipped_no_category"
            return result

        by_person = speaks and not found and category_id is not None and _read_nfo_category(held) == category_id

        # Q5=B external-ids pass (provider-ids DESIGN §5 steps 2-4): re-validate
        # the non-canonical provider ids (TMDb xref + IMDb) against the confirmed
        # identity and fold the IMDb / Rotten-Tomatoes ratings into the show NFO.
        # Runs on the write shared by the automatic scrape and the operator-forced
        # resolve, so both paths emit an identical tvshow.nfo (forced==auto). It
        # sits AFTER classification (which reads the raw ``show_data``) and BEFORE
        # the NFO write, and touches only the id / rating fields the writer keys on.
        self._apply_external_ids(show_data, match, year)

        # Read while the former show's sheets are beside their episodes: they say which titles are its own.
        corrected = self.former is not None or (held.exists() and not speaks)
        former_titles = titled_for_another(show_dir, [show_dir]) if corrected else frozenset()

        # WHAT A PERSON CONFIRMED OF THE FORMER SHOW MOVES OUT FIRST: the new sheet bears the name of its sheet.
        if not self.dry_run and not keep_former_apart(self.former, show_dir, result):
            return result
        if self.former is not None:
            # A pass cut short had moved them already.
            former_titles |= titled_for_another(show_dir, [self.former.place_made()])

        # Generate tvshow.nfo
        try:
            xml = self._nfo.generate_tvshow_nfo(show_data, category_id=category_id)
            if not self.dry_run:
                self._nfo.write_nfo(xml, nfo_path, category_by_person=by_person)
                result.nfo_written = True
            else:
                log.info("nfo_would_write", filename="tvshow.nfo")
        except Exception as e:
            result.error = f"tvshow.nfo failed: {e}"
            refuse_unwritten_sheet(result, e)
            if self.former is not None:
                self.former.give_back()
            return result

        # Plex match-hint (PMS 1.25.9+): a .plexmatch carrying the canonical
        # TVDB id makes the Plex TV agent match this show exactly. The id is
        # the canonical one — match.api_id for a TVDB-backed match, else the
        # xref from show_data's external_ids.
        try:
            plex_tvdb_id = (
                match.api_id
                if match.source == "tvdb"
                else int(str((show_data.get("external_ids") or {}).get("tvdb_id") or "") or 0) or None
            )
        except ValueError:
            plex_tvdb_id = None
        if plex_tvdb_id is not None:
            hinted = write_plexmatch(
                show_dir,
                title=resolved_title,
                tvdb_id=plex_tvdb_id,
                dry_run=self.dry_run,
            )
            # A hint that was not rewritten is still the former medium's, and goes with it.
            if hinted and not self.dry_run:
                self._written.note(show_dir / PLEXMATCH_FILENAME)

        # WHAT THE FORMER MEDIUM LEFT GOES before the episodes and the artwork are looked at: an image or a sheet
        # already there is kept as it is, whoever it was made for.
        if not self.dry_run:
            if not remove_former_medium(self._written, show_dir, self._journal, result):
                return result
            remove_sheets_aside(self._written, show_dir, self._journal)

        # Process episodes — rglob to find files nested in release-group subdirs,
        # but skip files already organized in Saison XX/ directories.
        # Trailers/ holds Plex-conformant trailer mp4s, never episodes.
        #
        # Episode processing must run BEFORE artwork so the Saison NN/ dirs
        # exist when ``download_tvshow_artwork`` decides which season posters
        # to fetch: that helper skips seasons whose folder is absent.
        total_renamed = 0

        # On an episode-NFO drift re-scrape, ALSO include files that
        # are already organized in ``Saison NN/`` — otherwise
        # ``_generate_episode_nfos`` never runs and the episode NFOs
        # stay broken (the very condition that triggered drift in the
        # first place, producing an infinite drift→rescrape loop with
        # no fix). ``rename_episodes`` is idempotent (skips files
        # already at their destination), so the wider sweep is safe.
        def _is_in_season_dir(path: Path) -> bool:
            # Already organized = a canonically named episode in a season folder
            # directly under the show root. Raw names in a season-named folder
            # (``Show/Saison 1/Show.S01E01.mkv``, or one nested in a wrapper) still
            # need the rename and the move into ``Saison NN/``.
            return (
                bool(SEASON_DIR_RE.match(path.parent.name))
                and path.parent.parent == show_dir
                and _CANONICAL_EPISODE_RE.match(path.name) is not None
            )

        video_files = sorted(
            f
            for f in show_dir.rglob("*")
            if f.is_file()
            and f.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS
            and (drift_rescrape_episode_nfo or not _is_in_season_dir(f))
            and not in_trailers_folder(show_dir, f)
            and not is_sample_path(show_dir, f)
            and not is_extras_path(show_dir, f)
        )

        if video_files:
            # Resolve the synthetic-title prefix once per show so in-provider
            # episodes with empty names and post-facto fallbacks share the same
            # user-configurable wording (default "Episode").
            episode_default_name = self.config.scraper.episode_default_name if self.config is not None else "Episode"
            api_episodes = (
                self._build_episode_map(
                    show_dir, match, tmdb_id, episode_default_name, listed_seasons=_provider_season_numbers(show_data)
                )
                if episodes is None or result.merged
                else episodes
            )

            # A file that states another show's year keeps its name: named as this show's episode, the filing would
            # put it over the real one (« Doctor Who » of 2023 over that of 2005).
            foreign = set(of_another_show(show_dir, video_files, api_year, aired_years(api_episodes)))
            if told and foreign.issuperset(video_files):
                foreign = set()
            if foreign:
                say_names_another(show_dir, foreign, result.reasons)
                video_files = [one for one in video_files if one not in foreign]

            # Sequential xref enrichment (phase 5) — backfill the IDs of
            # the non-canonical provider into ``api_episodes`` so the
            # NFO writer can emit ``<uniqueid type=canonical>`` AND
            # ``<uniqueid type=xref>`` on every episode. Fail-soft : a
            # xref provider exception is logged, the canonical scrape
            # carries on with what it already has.
            canonical_provider = match.source
            tvdb_series_id = match.api_id if canonical_provider == "tvdb" else None
            self._xref_enrichment(
                api_episodes,
                canonical_provider=canonical_provider,
                tvdb_id=tvdb_series_id,
                tmdb_id=tmdb_id,
            )

            # The warnings cover the NFO write failures AND the renames skipped for a
            # collision: a skipped file stays loose beside the one holding its name, and a
            # log line alone left the scrape looking like a plain success.
            episode_reasons: list[StepReason] = []
            total_renamed, episode_warnings = self._match_seasons(
                video_files,
                api_episodes,
                show_dir,
                show_data,
                episode_default_name,
                reasons=episode_reasons,
                titled_for_another=former_titles,
            )
            result.warnings.extend(episode_warnings)
            result.reasons.extend(episode_reasons)

            self._attach_subtitles(show_dir, result, video_files)
            # Clean empty release-group subdirectories left after episode moves
            if not self.dry_run:
                try:
                    _cleanup_empty_release_dirs(
                        show_dir,
                        staging_dir=self.config.paths.staging_dir if self.config is not None else None,
                        journal=self._journal,
                        written=self._written,
                    )
                except OSError as exc:
                    log.warning("show_clean_release_dirs_failed", show=show_dir.name, error=str(exc))

            # Episodes detected at the show root but none matched/moved into
            # ``Saison NN/`` — file naming and provider season layout diverge.
            # Without this signal the operator gets ``action="scraped"`` and
            # no clue that videos are still loose; verify catches the
            # filesystem shape but the scrape result itself stays opaque.
            # A file kept for its unknown coverage is said under its own reason already, never twice.
            kept_unknown: set[str] = set()
            for reason in episode_reasons:
                files = reason.params.get("files")
                if reason.code is StepReasonCode.SCRAPE_EPISODE_COVERAGE_UNKNOWN and isinstance(files, list):
                    kept_unknown.update(files)
                if reason.code is StepReasonCode.SCRAPE_PIECE_HELD:
                    kept_unknown.add(str(reason.params["file"]))
            pieces = [one for one in episode_reasons if one.code is StepReasonCode.SCRAPE_PIECE_HELD]
            if pieces and not placed_videos(show_dir):
                # Nothing of the show is whole: its card says that, not that no episode is placed.
                result.refusal = StepReason(pieces[0].code, {"name": show_dir.name, **pieces[0].params})
                result.error = f"No whole episode: {pieces[0].params['file']} ({pieces[0].params['cause']})"
                result.action = "error"
                return result
            loose = [f.name for f in video_files if f.name not in kept_unknown]
            if total_renamed == 0 and loose:
                result.warnings.append(
                    f"Episodes unmatched against {match.source} api_id={match.api_id}: {', '.join(loose)}"
                )
                result.reasons.append(StepReason(StepReasonCode.SCRAPE_EPISODES_UNMATCHED, {"files": loose}))
                log.warning(
                    "show_episodes_unmatched",
                    provider=match.source,
                    api_id=match.api_id,
                    show=show_dir.name,
                    files=loose,
                )
        else:
            self._attach_subtitles(show_dir, result, [])

        # Download artwork (show-level + season posters). Runs after episode
        # processing so newly-created Saison NN/ dirs are visible to the
        # season-poster selection logic in ``download_tvshow_artwork``.
        try:
            downloaded = self._artwork.download_tvshow_artwork(
                show_data,
                show_dir,
                self.patterns,
                reasons=result.reasons,
            )
            result.artwork_downloaded = [p.name for p in downloaded]
        except (requests.RequestException, OSError, KeyError, AttributeError) as e:
            log.warning("show_artwork_failed", api_title=match.api_title, exc_info=True, error=str(e))
            result.warnings.append(f"Artwork failed: {e}")
            result.reasons.append(StepReason(StepReasonCode.SCRAPE_ARTWORK_FAILED, {"errorClass": type(e).__name__}))

        store = DriftIssueStore.from_config(self.config)
        if store is not None:
            store.clear(show_dir)
        result.episodes_renamed = total_renamed
        result.action = "scraped"
        return result

    def show_folder_name(self, title: str, year: int | None) -> str:
        """Name a show's folder as a filing names it.

        Args:
            title: The title chosen for the folder.
            year: Its year, or ``None``.

        Returns:
            The name.
        """
        return self.patterns.format("movie_dir", Title=title, Year=year) if year else canonical_name(title)

    def describe_show(self, source: str, provider_id: int) -> tuple[str, str, dict[str, Any]] | None:
        """Say what a first filing of a show would make, without writing anything.

        Args:
            source: ``"tvdb"`` or ``"tmdb"``.
            provider_id: The show's id there.

        Returns:
            Its folder's name, its category and its details; ``None`` when the provider does not answer, the title
            names no folder or no category takes it.
        """
        place = Path("new")
        lookup = self._forced_series_lookup(place, source, provider_id, ScrapeResult(place, "tvshow"))
        if lookup is None:
            return None
        match, show_data, tmdb_id, title = lookup
        if not canonical_name(title):
            return None
        name = self.show_folder_name(title, match.api_year)
        category = self._classify_item(
            media_type=MediaType.TV, path=Path(name), title=title, api_data=show_data, tmdb_id=tmdb_id
        )
        return None if category is None else (name, category, show_data)

    def _category_was_found(self, nfo_path: Path) -> bool:
        """Whether the category a show's sheet holds is one an earlier scrape found, not a person's choice.

        Args:
            nfo_path: The sheet.

        Returns:
            ``False`` without a sheet, for one a person wrote or edited, for one written since with the category
            they chose, and when nothing can be proven.
        """
        try:
            return nfo_path.exists() and self._written.found_category(nfo_path)
        except OSError as exc:
            log.warning("show_sheet_owner_unknown", path=str(nfo_path), error=str(exc))
            return False

    def _apply_external_ids(
        self,
        show_data: dict[str, Any],
        match: MatchResult,
        year: int | None,
    ) -> None:
        """Fold the Q5=B external-ids pass result into ``show_data`` in place.

        The canonical family is ``match.source`` (TVDB-primary, TMDB-fallback —
        never re-validated or dropped). The non-canonical families (the TMDb
        cross-ref and the IMDb id) are re-validated against the confirmed
        identity: an active facade rejection clears the offending id so the NFO
        no longer emits a stale ``<uniqueid>``; an unwired facade (OMDb absent)
        keeps the id unvalidated. Any resolved IMDb / RT ratings are merged with
        the canonical TMDb rating into ``notations`` so the show NFO renders a
        multi-source ``<ratings>`` block (DESIGN §5).

        Args:
            show_data: Legacy show payload consumed by the NFO generator (mutated:
                ``external_ids`` / ``id`` + optional ``notations`` /
                ``canonical_source``).
            match: The confirmed show match (canonical source / title / year).
            year: Parsed show year, used when the match omits one.
        """
        from personalscraper.api.metadata._base import Notations  # noqa: PLC0415
        from personalscraper.scraper._xref import apply_effective_id, run_external_ids_pass  # noqa: PLC0415

        external = dict(show_data.get("external_ids") or {})
        ids: dict[str, str] = {}
        tvdb_id = str(external.get("tvdb_id") or "")
        if tvdb_id:
            ids["tvdb"] = tvdb_id
        tmdb_id = str(show_data.get("id") or "")
        if tmdb_id:
            ids["tmdb"] = tmdb_id
        imdb_id = str(external.get("imdb_id") or "")
        if imdb_id:
            ids["imdb"] = imdb_id

        vote_average = show_data.get("vote_average") or 0
        base_notation = (
            Notations(
                provider="tmdb",
                source="tmdb",
                score=float(vote_average),
                votes_count=int(show_data.get("vote_count") or 0) or None,
            )
            if vote_average
            else None
        )

        effective_ids, notations = run_external_ids_pass(
            canonical_provider=match.source,
            ids=ids,
            expected_title=match.api_title,
            expected_year=match.api_year or year,
            registry=self._registry,
            imdb_client=self._imdb,
            rt_client=self._rotten_tomatoes,
            base_notation=base_notation,
        )

        if "tvdb" in ids:
            apply_effective_id(external, "tvdb_id", effective_ids, "tvdb")
        if "imdb" in ids:
            apply_effective_id(external, "imdb_id", effective_ids, "imdb")
        show_data["external_ids"] = external
        if "tmdb" in ids:
            apply_effective_id(show_data, "id", effective_ids, "tmdb")
        if notations:
            show_data["notations"] = notations
            show_data["canonical_source"] = "themoviedb"

    def _forced_series_lookup(
        self,
        show_dir: Path,
        source: str,
        provider_id: int,
        result: ScrapeResult,
    ) -> tuple[MatchResult, dict[str, Any], int | None, str] | None:
        """Build the ``(match, show_data, tmdb_id, resolved_title)`` tuple for a forced id.

        The forced counterpart of
        :meth:`~personalscraper.scraper.tv_service.TvServiceMixin._lookup_series`:
        skips matching entirely (the operator asserted the identity) and fetches
        the chosen provider id directly via the shared
        :func:`~personalscraper.scraper._tvdb_convert.fetch_show_data` helper,
        honouring the TVDB-primary / TMDB-fallback source-of-match invariant.

        Args:
            show_dir: The show's staging directory (title/year fallback source).
            source: Matched provider — ``"tvdb"`` or ``"tmdb"``.
            provider_id: TVDB series id (``source == "tvdb"``) or TMDB id.
            result: ScrapeResult to mark ``error`` on a fetch failure.

        Returns:
            The success tuple, or ``None`` (with ``result.error`` set) on failure.
        """
        from personalscraper.scraper.confidence import MatchResult  # noqa: PLC0415

        title, year = _parse_folder_name(show_dir.name)
        provider_client = self._registry.get(source)
        try:
            show_data, tmdb_id = fetch_show_data(
                source,
                provider_id,
                provider_client,
                preferred_language=self._scraper_language,
                fallback_language=self._scraper_fallback_language,
                registry=self._registry,
            )
        except Exception as exc:  # noqa: BLE001 — surfaced as a fail-soft result
            result.error = f"Get details failed: {exc}"
            details_failed(self._registry, TvDetailsProvider, source, exc, result)
            log.error("forced_show_details_failed", source=source, provider_id=provider_id, error=str(exc))
            return None
        api_title = str(show_data.get("name") or show_data.get("title") or title)
        first_air = str(show_data.get("first_air_date") or "")
        api_year = int(first_air[:4]) if first_air[:4].isdigit() else year
        match = MatchResult(
            api_id=provider_id,
            api_title=api_title,
            api_year=api_year,
            confidence=1.0,
            source=source,
        )
        resolved_title = self._strip_trailing_year(self._resolve_title(match.api_title, show_data, "tvshow"))
        return match, show_data, tmdb_id, resolved_title

    def scrape_tvshow_forced(
        self, show_dir: Path, source: str, provider_id: int, *, by_grab: bool = False
    ) -> ScrapeResult:
        """Scrape a TV show against an operator-chosen provider id, bypassing matching.

        A manual resolution / re-scrape: fetches the chosen id directly then runs
        the SAME canonical write as the automatic scrape
        (:meth:`_write_confirmed_show`) — folder rename, episode rename into
        ``Saison NN/``, per-episode NFOs and artwork. This is what makes a
        resolved show complete and dispatchable (product-intent, method section); the
        previous NFO-only resolve left episodes with raw release names, so
        ``verify`` blocked dispatch on "unrenamed episodes / no episode NFO".
        ``drift_rescrape_episode_nfo=True`` forces a full re-sweep so a
        re-scrape of an already-organised show regenerates its episode NFOs.

        Args:
            show_dir: The show's staging directory.
            source: Matched provider — ``"tvdb"`` or ``"tmdb"``.
            provider_id: TVDB series id (``source == "tvdb"``) or TMDB id.
            by_grab: What was grabbed gives the id, not a person: it is given up for the free match when every file
                states a year neither the show nor, by the provider's dates, its season can be of.

        Returns:
            A :class:`ScrapeResult`; ``action="error"`` with ``result.error`` set
            when the provider fetch fails (fail-soft, never raises).

        Raises:
            SandboxGuardError: In a sandbox, *show_dir* is outside the sandbox's marked,
                mounted roots. Nothing is written or renamed.
        """
        from personalscraper.scraper.tv_service import _provider_season_numbers  # noqa: PLC0415 — a cycle

        # Sandbox guard (a no-op in prod): the forced scrape bypasses ``run_scrape``, so the
        # choke point judges the folder itself before the NFOs, artwork and renames.
        if self.config is not None:
            assert_all_within_sandbox(self.config, show_dir)
        title, year = _parse_folder_name(show_dir.name)
        result = ScrapeResult(media_path=show_dir, media_type="tvshow")
        lookup = self._forced_series_lookup(show_dir, source, provider_id, result)
        if lookup is None:
            return result
        match, show_data, tmdb_id, resolved_title = lookup
        # The result names the identity it was forced with, as a free match's does (see ``scrape_movie_forced``).
        result.match = match
        episodes: dict[tuple[int, int], dict[str, Any]] | None = None
        if self.former is not None:
            # READ WHOLE BEFORE ANYTHING IS TOUCHED: the former show's episode sheets move out, and a provider that
            # then answers nothing of the new one's would leave the episodes with none.
            unread: list[tuple[str, Exception]] = []
            default_name = self.config.scraper.episode_default_name if self.config is not None else "Episode"
            listed = _provider_season_numbers(show_data)
            episodes = self._build_episode_map(
                show_dir, match, tmdb_id, default_name, unread=unread, listed_seasons=listed
            )
            if unread:
                # THE ONE THAT FAILED, which may not be the one that names the show: that one answers, and a journey
                # waiting for it would start again at once, for ever.
                failing, exc = to_wait_for(unread)
                result.error = f"Get episodes failed: {exc}"
                details_failed(self._registry, TvDetailsProvider, failing, exc, result)
                log.error("forced_show_episodes_failed", provider=failing, provider_id=provider_id, error=str(exc))
                return result
        elif by_grab and any(stated_show_year(one.name) for one in show_dir.rglob("*")):
            default_name = self.config.scraper.episode_default_name if self.config is not None else "Episode"
            listed = _provider_season_numbers(show_data)
            episodes = self._build_episode_map(show_dir, match, tmdb_id, default_name, listed_seasons=listed)
            if names_only_another_show(show_dir, match.api_year, episodes):
                log.warning("show_grab_id_given_up", directory=show_dir.name, provider=source, provider_id=provider_id)
                return self.scrape_tvshow(show_dir)
        return self._write_confirmed_show(
            show_dir,
            match,
            show_data,
            tmdb_id,
            resolved_title,
            title,
            year,
            result,
            drift_rescrape_episode_nfo=True,
            episodes=episodes,
            told=True,
        )
