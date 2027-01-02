"""Extracted scraper service module."""

from __future__ import annotations

import re
from functools import partial
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, cast
from xml.etree import ElementTree

import requests

from personalscraper.api.metadata._base import MediaDetails, Notations
from personalscraper.api.metadata._contracts import MovieDetailsProvider
from personalscraper.api.metadata.registry import AttemptOutcome, RegistryProviderName
from personalscraper.api.metadata.registry._errors import ProviderExhausted
from personalscraper.conf.sandbox_guard import assert_all_within_sandbox
from personalscraper.core.whole_work import Piece
from personalscraper.logger import get_logger
from personalscraper.nfo_utils import is_nfo_complete as _is_nfo_complete
from personalscraper.nfo_utils import provider_ids, read_nfo_root
from personalscraper.reports.reasons import StepReason, StepReasonCode
from personalscraper.scraper._db_restore import Restored, _restore_from_db
from personalscraper.scraper._extras import set_aside
from personalscraper.scraper._film_subtitles import NamesGiven, name_film_subtitles
from personalscraper.scraper._loose_subtitles import attach_film_subtitles
from personalscraper.scraper._match import run_chain
from personalscraper.scraper._movie_convert import _coerce_to_movie_data
from personalscraper.scraper._other_works import refuse_another_film
from personalscraper.scraper._pieces import FilmVideos, film_videos, name_parts
from personalscraper.scraper._root_videos import rename_video, root_feature_videos, settle_root_videos
from personalscraper.scraper._shared import ScrapeResult, _find_video_file, refuse_unwritten_sheet
from personalscraper.scraper._writeback import (
    keep_former_apart,
    names_no_other,
    recover_artwork,
    remove_former_medium,
)
from personalscraper.scraper.classifier import _parse_folder_name
from personalscraper.scraper.decision_triage import (
    apply_decision_to_result,
    classify_decision_trigger,
    level_with_held,
    settle_tie_by_followed_id,
)
from personalscraper.scraper.plexmatch import PLEXMATCH_FILENAME, write_plexmatch
from personalscraper.scraper.rename_service import _cleanup_stale_files, apply_canonical_dir_rename, rename_filed
from personalscraper.text_utils import canonical_name
from personalscraper.written_files import WrittenFiles

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from personalscraper.api.metadata.registry import ProviderRegistry
    from personalscraper.api.metadata.tmdb import TMDBClient
    from personalscraper.conf.models.config import Config
    from personalscraper.core.destruction_port import DestructionPort
    from personalscraper.core.filing_port import FiledRecords
    from personalscraper.former_files import FormerAside
    from personalscraper.naming_patterns import NamingPatterns
    from personalscraper.scraper.artwork import ArtworkDownloader
    from personalscraper.scraper.confidence import MatchResult
    from personalscraper.scraper.decision_candidate import DecisionCandidate
    from personalscraper.scraper.nfo_generator import NFOGenerator

log = get_logger("scraper")


_FOLDER_PATTERN = re.compile(r"^(.+?)\s*\((\d{4})\)\s*$")


def _original_title(movie_data: MediaDetails | dict[str, Any]) -> str | None:
    """The title a film was released under, which a release's file is often named by.

    Args:
        movie_data: The provider's details.

    Returns:
        It, when they say one.
    """
    if isinstance(movie_data, dict):
        return movie_data.get("original_title")
    return movie_data.original_title


def _runtime(movie_data: MediaDetails | dict[str, Any]) -> float | None:
    """How long a film runs, by its provider.

    Args:
        movie_data: The provider's details.

    Returns:
        Its minutes; ``None`` when they say none.
    """
    minutes = movie_data.get("runtime") if isinstance(movie_data, dict) else movie_data.runtime_minutes
    return float(minutes) if isinstance(minutes, (int, float)) and minutes > 0 else None


def _held(result: ScrapeResult, reason: StepReason) -> ScrapeResult:
    """End a film's scrape on a video that is not the whole film.

    Args:
        result: The scrape's result.
        reason: What the video is.

    Returns:
        The result, refused.
    """
    result.action = "error"
    result.error = f"Not the whole film: {reason.params['file']} ({reason.params['cause']})"
    result.refusal = reason
    return result


def _is_tmdb(provider: object) -> bool:
    """Tell TMDB, the one provider a film is identified at, from the others of the chain."""
    return getattr(provider, "provider_name", None) == "tmdb"


class MovieServiceMixin:
    """Movie scrape service methods.

    Provider access goes through ``self._registry`` (DESIGN §5.2). Phase 1 uses
    ``self._registry.get("tmdb")`` / ``get("tvdb")`` as transitional direct
    access; Phase 2 will migrate Movie/TV matching to ``registry.chain()`` and
    Artwork/Keyword/Video to ``registry.locked()`` (identity-locked semantics).
    """

    patterns: NamingPatterns
    dry_run: bool
    _registry: ProviderRegistry
    _journal: DestructionPort
    # Class default: a scraper given no records renames no library folder.
    _filings: FiledRecords | None = None
    _written: WrittenFiles
    # Class default: a scraper built without the acquire store queues every tie.
    _followed_ids: Mapping[str, frozenset[tuple[str, int]]] = MappingProxyType({})
    # Class default: a scraper built without the library's index knows of no medium held.
    _held_ids: Mapping[str, frozenset[tuple[str, int]] | None] = MappingProxyType({})
    # A year a person typed for the film a folder held, which the folder's name may carry: the release never said it,
    # so it dates no film scraped there (``_parsed_folder``). Class default: none was typed.
    typed_year: int | None = None
    # What moves out a corrected folder's former files a person confirmed. Class default: none was.
    former: FormerAside | None = None
    _artwork: ArtworkDownloader
    _imdb: Any
    _rotten_tomatoes: Any
    config: Config | None
    _nfo: NFOGenerator
    _classify_item: Callable[..., str | None]
    _resolve_title: Callable[..., str]
    _strip_trailing_year: Callable[[str], str]
    _check_missing_movie_artwork: Callable[..., list[str]]
    _repair_movie_dir: Callable[..., bool]

    def _titles_known_to_tmdb(self, tmdb_id: int) -> tuple[str, ...]:
        """Read every title TMDB knows a film by, for a restore whose sheet and row name it differently.

        Args:
            tmdb_id: The film's TMDB id.

        Returns:
            Its titles, its translations' and its alternative ones.
        """
        return cast("TMDBClient", self._registry.get("tmdb")).titles_of("movie", tmdb_id)

    def _match_movie_candidates(
        self,
        title: str,
        year: int | None,
        result: ScrapeResult,
    ) -> tuple[MatchResult | None, list[DecisionCandidate]]:
        """Search the configured movie chain for candidates matching title + year.

        Iterates ``self._registry.chain(MovieDetailsProvider)`` per DESIGN §6.2
        and tries each eligible provider in priority order. Per-provider
        failures emit :class:`ProviderFallbackTriggered`; full chain
        exhaustion (every attempt errored) emits
        :class:`ProviderExhaustedEvent` **and raises**
        :class:`ProviderExhausted` (DESIGN §6.2 line 79, restored in
        Phase 16). The immediate caller (:meth:`scrape_movie`) catches
        and surfaces a legacy fail-soft ``result.error`` containing the
        original exception's message — the ACC-13 contract
        (``"API down" in result.error``) is preserved because
        :attr:`ProviderExhausted.last_exception` carries the underlying
        :class:`ApiError` / :class:`OSError`.

        Branch semantics (closed list — DESIGN §6.2):

        - ``circuit_open`` — :class:`CircuitOpenError` raised by the
          provider; record outcome, emit fallback, continue.
        - ``network`` — :class:`ApiError`, :class:`requests.RequestException`,
          or :class:`OSError` (including :class:`ConnectionError`); record
          outcome with ``exc_type``, emit fallback, continue.
        - ``empty_result`` — provider returned ``None`` (no candidates);
          emit fallback, continue.
        - Any other exception — set ``result.error``, log, return ``None``
          (preserves the legacy fail-soft contract used by orchestrator).

        Returns the **first** provider's MatchResult and scored candidate list
        (even if low-confidence — the confidence threshold is the caller's
        responsibility, see ``_select_best_candidate``).

        ONLY TMDB IDENTIFIES A FILM: its id is what the NFO, the artwork, a hand choice and the
        duplicate checks name a film by, and the scoring below knows its search alone. TVDB, second
        in the chain for a film's details, is never asked: a film TMDB does not know is not
        identified, and waits for a person (« below_threshold »); TMDB out of reach is an error.

        Args:
            title: Movie title to search for.
            year: Optional release year to narrow the search.
            result: ScrapeResult for error tracking.

        Returns:
            Tuple of (MatchResult, top-5 DecisionCandidate list) on the first
            successful provider call, or ``(None, [])`` when
            ``result.error`` was populated (unclassified exception)
            or every chain provider returned an empty result (legacy
            ``skipped_low_confidence`` path).

        Raises:
            ProviderExhausted: When at least one chain provider raised
                a classified failure (``circuit_open`` / ``network``) and
                no provider returned a match. The caller is responsible
                for catching and surfacing the error in ``result.error``.
        """
        from personalscraper.scraper.confidence import match_movie_detailed  # noqa: PLC0415

        item_context: dict[str, Any] = {"title": title, "year": year, "media_type": "movie"}

        def _attempt_match(provider: TMDBClient) -> tuple[MatchResult, list[DecisionCandidate]] | None:
            """Match against one provider; ``None`` signals an empty result."""
            best, candidates = match_movie_detailed(provider, title, year)
            if best is None:
                return None
            return best, candidates

        # ``run_chain`` owns the per-provider try/except classification,
        # AttemptOutcome accumulation, fallback/exhausted emission and the
        # ``ProviderExhausted`` raise (DESIGN §6.2). A classified error-exhaustion
        # propagates ``ProviderExhausted`` — ``scrape_movie`` catches it and
        # surfaces the ACC-13 fail-soft ``result.error`` shape.
        outcome = run_chain(
            self._registry,
            MovieDetailsProvider,
            _attempt_match,
            item_context=item_context,
            source_filter=_is_tmdb,
        )
        eligible = self._registry.chain(MovieDetailsProvider)  # type: ignore[type-abstract]
        if outcome is None and not any(map(_is_tmdb, eligible)):
            # TMDB held off by its open circuit was not asked: that is an outage, never « unknown to TMDB ».
            attempted = [AttemptOutcome(provider=RegistryProviderName("tmdb"), reason="circuit_open")]
            self._registry.emit_provider_exhausted(
                capability=MovieDetailsProvider.__name__, attempted=attempted, item=item_context
            )
            raise ProviderExhausted(capability=MovieDetailsProvider, attempted=attempted, item_context=item_context)
        if outcome is None:
            # Empty chain or every provider returned an empty result → legacy
            # "no confident match" path (caller branches on the None return to
            # set ``skipped_low_confidence`` and try ``_restore_from_db``).
            return None, []
        return outcome

    def _select_best_candidate(
        self,
        match: MatchResult | None,
        title: str,
        year: int | None,
        result: ScrapeResult,
        candidates: list[DecisionCandidate] | None = None,
    ) -> bool:
        """Route a match through the three-tier decision logic (DESIGN §4).

        Delegates to :mod:`~personalscraper.scraper.decision_triage`.

        Returns:
            True for clean auto-accept, False otherwise.
        """
        settled = settle_tie_by_followed_id(match, candidates, self._followed_ids.get("movie", frozenset()))
        if settled is not None:
            log.info("movie_tie_settled_by_follow", title=title, year=year, tmdb_id=settled.api_id)
            match, candidates = settled, None
        held = self._held_ids.get("movie", frozenset()) or frozenset()
        candidates = level_with_held(candidates, held) or candidates
        trigger = classify_decision_trigger(match, candidates)
        if trigger is not None:
            apply_decision_to_result(result, match, candidates, trigger, held)
            if trigger == "below_threshold":
                log.warning(
                    "movie_no_confident_match",
                    title=title,
                    year=year,
                    score=round(match.confidence if match else 0.0, 2),
                )
            else:
                assert match is not None  # narrowed by classify_decision_trigger
                log.info(
                    "movie_queued_for_decision",
                    title=title,
                    api_title=match.api_title,
                    source=match.source,
                    confidence=round(match.confidence, 2),
                    trigger=trigger,
                    runner_up_score=(round(candidates[1].score, 2) if trigger == "ambiguous" and candidates else None),
                )
            return False
        assert match is not None  # narrowed by classify_decision_trigger
        result.match = match
        log.info(
            "movie_matched",
            title=title,
            api_title=match.api_title,
            source=match.source,
            confidence=round(match.confidence, 2),
        )
        return True

    def _parsed_folder(self, movie_dir: Path) -> tuple[str, int | None]:
        """Read a film's title and year off its folder's name, a year typed by a person left out.

        Args:
            movie_dir: The folder.

        Returns:
            The title, and the year the release says; ``None`` for none, or for the one typed.
        """
        title, year = _parse_folder_name(movie_dir.name)
        return title, None if year == self.typed_year else year

    def _is_staged(self, movie_dir: Path) -> bool:
        """Whether a film's folder is in the staging, never a library folder.

        Args:
            movie_dir: The folder.

        Returns:
            Whether it is; ``True`` without a configuration, which names no library.
        """
        return self.config is None or movie_dir.is_relative_to(self.config.paths.staging_dir)

    def _name_subtitles_of_done(self, movie_dir: Path, title: str, year: int | None, result: ScrapeResult) -> bool:
        """Name the subtitles of a staged film scraped already, whose video bears its name.

        Args:
            movie_dir: The film's folder.
            title: Its title, as the folder says it.
            year: Its year, likewise.
            result: The scrape's result.

        Returns:
            Whether one was renamed.
        """
        video = _find_video_file(movie_dir) if self._is_staged(movie_dir) else None
        if video is None or video.parent != movie_dir:
            return False
        known: dict[str, Any] = {"former": video, "titles": (title,), "years": (year,), "dry_run": self.dry_run}
        named = name_film_subtitles(movie_dir, video, result, **known)
        return attach_film_subtitles(movie_dir, video, result, **known) or named

    def _hint_of_done(self, movie_dir: Path, nfo_path: Path) -> None:
        """Write the Plex hint a staged film already scraped lacks.

        A scrape killed right after the sheet left none, and the next one finds the film done.

        Args:
            movie_dir: The film's folder.
            nfo_path: Its sheet, complete.
        """
        hint = movie_dir / PLEXMATCH_FILENAME
        if self.dry_run or not self._is_staged(movie_dir) or (hint.exists() and hint.stat().st_size):
            return
        try:
            sheet = read_nfo_root(nfo_path)
        except (ElementTree.ParseError, OSError) as exc:
            log.warning("plexmatch_sheet_unread", path=str(nfo_path), error=str(exc))
            return
        named, tmdb_id = (sheet.findtext("title") or "").strip(), provider_ids(sheet).get("tmdb", "")
        if named and tmdb_id.isdigit() and write_plexmatch(movie_dir, title=named, tmdb_id=int(tmdb_id), dry_run=False):
            self._written.note(hint)

    def scrape_movie(self, movie_dir: Path) -> ScrapeResult:
        """Scrape a single movie: match -> NFO -> artwork.

        Flow:
        1. Parse title + year from folder name
        2. If valid NFO exists: recover missing artwork if needed, then skip
        3. If corrupt NFO exists: delete it and re-scrape
        4. Match against TMDB
        5. Get full movie details + resolve local title
        6. Rename folder to canonical format
        7. Extract stream info from video file
        8. Generate and write NFO
        9. Download artwork (poster + landscape)

        Args:
            movie_dir: Path to the movie directory.

        Returns:
            ScrapeResult with action and details.
        """
        title, year = self._parsed_folder(movie_dir)
        result = ScrapeResult(media_path=movie_dir, media_type="movie")

        # Check for existing valid NFO
        nfo_name = self.patterns.format("movie_nfo", Title=title)
        nfo_path = movie_dir / nfo_name
        if _is_nfo_complete(nfo_path):
            # Check for missing artwork -- recover without re-scraping
            missing = self._check_missing_movie_artwork(movie_dir, title)
            if missing and not self.dry_run:
                recover_artwork(
                    nfo_path,
                    movie_dir,
                    result,
                    kind="movie",
                    registry=self._registry,
                    artwork=self._artwork,
                    patterns=self.patterns,
                )
            # Set action: artwork_recovered if recovery succeeded, else skipped
            # Repair pass: remove residual NFOs
            repaired = self._repair_movie_dir(movie_dir, title)
            repaired = self._name_subtitles_of_done(movie_dir, title, year, result) or repaired
            self._hint_of_done(movie_dir, nfo_path)
            if repaired and result.action != "artwork_recovered":
                result.action = "repaired"
            elif result.action != "artwork_recovered":
                result.action = "skipped_already_done"
            log.info("nfo_valid", action=result.action, directory=movie_dir.name)
            return result

        # Corrupt/drifted NFO: do NOT delete it up front.  A confident
        # re-scrape overwrites it atomically (``write_nfo`` → ``atomic_write_text``)
        # further down, so the pre-emptive unlink was unnecessary there — and
        # harmful when the re-match turns out AMBIGUOUS: that path returns early
        # (``queued_for_decision``) WITHOUT writing a fresh NFO, so unlinking here
        # left the folder with no NFO at all while a decision waited (webui-overhaul
        # #3 — 'resolved but unscraped'). Keeping the drifted NFO means the item is
        # never worse off than before the re-scrape: the confident path replaces it,
        # every early-return path preserves it.
        if nfo_path.exists() and not _is_nfo_complete(nfo_path):
            log.warning("nfo_drift_detected", filename=nfo_path.name)

        # Match against TMDB. The chain raises ``ProviderExhausted`` when
        # every eligible provider failed with a classified error
        # (``circuit_open`` / ``network``) — DESIGN §6.2 line 79. Catch
        # and surface the original exception detail in ``result.error``
        # to preserve the ACC-13 legacy contract.
        try:
            match, candidates = self._match_movie_candidates(title, year, result)
        except ProviderExhausted as exc:
            detail = exc.last_exception if exc.last_exception is not None else exc
            result.error = f"Match failed: {detail}"
            result.code, result.error_class = StepReasonCode.SCRAPE_MATCH_FAILED, type(detail).__name__
            result.action = "error"
            return result
        if result.error:
            return result
        if not self._select_best_candidate(match, title, year, result, candidates):
            # queued_for_decision items (mid_band, ambiguous) return early —
            # no db restore, no NFO/artwork. The item stays in staging until
            # the operator resolves the decision.
            if result.action == "queued_for_decision":
                return result
            # below_threshold → try db restore (existing behavior), then
            # additively set decision_candidates so the item lands in the
            # decision queue even when restoration fails.
            outcome = _restore_from_db(
                self.config, self.dry_run, movie_dir, title, year, known_titles=self._titles_known_to_tmdb
            )
            if isinstance(outcome, Restored):
                result.action = "restored_from_db"
                # A successful restore recovered a valid NFO (identity already
                # known, item healthy + dispatchable) — it needs no operator
                # decision.  Clear the additive decision fields set above so the
                # enqueue path in run_scrape does not create a spurious pending
                # row for it (F10/F17: restored items are not queued).
                result.decision_candidates = None
                result.decision_trigger = None
            else:
                result.action = "skipped_low_confidence"
            return result
        assert match is not None  # narrowed by _select_best_candidate returning True

        # Get full movie details via chain iteration (DESIGN §6.2). Iterate
        # ``registry.chain(MovieDetailsProvider)`` and try each provider that
        # owns the match's source id (others would need cross_ref translation
        # — out of scope until sub-phase 7.4). Per-provider failures emit
        # ``ProviderFallbackTriggered``; total chain exhaustion emits
        # ``ProviderExhaustedEvent`` and populates ``result.error``.
        details_item_context: dict[str, Any] = {
            "title": match.api_title,
            "year": match.api_year,
            "media_type": "movie",
            "provider_id": match.api_id,
        }

        def _fetch_details(provider: Any) -> MediaDetails | dict[str, Any] | None:
            """Fetch full movie details from the source-of-match provider.

            ``| None`` documents run_chain's empty-result contract (a provider
            returning ``None`` rolls the chain forward); ``get_movie`` in
            practice returns data or raises.
            """
            return cast("MovieDetailsProvider", provider).get_movie(str(match.api_id))

        def _is_source(provider: Any) -> bool:
            # Honour the source-of-match invariant: only consult the provider
            # that produced the MatchResult (cross-provider id translation is
            # owned by ``registry.cross_ref``). The isinstance narrowing keeps
            # the MovieDetailsProvider Protocol shape for ``get_movie``.
            provider_name = getattr(provider, "provider_name", "?")
            return provider_name == match.source and isinstance(provider, MovieDetailsProvider)

        try:
            # ``cast`` narrows run_chain's generic result: mypy infers ``T`` as
            # ``object`` when the attempt returns a union of two concrete types
            # (``MediaDetails | dict``), so pin it back to the real shape.
            movie_data = cast(
                "MediaDetails | dict[str, Any] | None",
                run_chain(
                    self._registry,
                    MovieDetailsProvider,
                    _fetch_details,
                    item_context=details_item_context,
                    source_filter=_is_source,
                ),
            )
        except ProviderExhausted as exc:
            # Every source-matching provider errored — run_chain already emitted
            # ProviderExhaustedEvent + logged ``registry_chain_exhausted``.
            result.error = f"Get details failed: all providers exhausted for {MovieDetailsProvider.__name__}"
            result.code = StepReasonCode.SCRAPE_DETAILS_FAILED
            result.error_class = type(exc.last_exception or exc).__name__
            return result
        if movie_data is None:
            # No provider matched ``match.source`` (all filtered out).
            result.error = f"Get details failed: no provider available for source={match.source!r}"
            result.code = StepReasonCode.SCRAPE_PROVIDERS_UNAVAILABLE
            log.error("movie_details_no_provider", api_title=match.api_title, source=match.source)
            return result

        # Nobody chose this film: a video that says another one is not renamed as it. A person's choice is theirs.
        titles = (
            match.api_title,
            _original_title(movie_data),
            self._resolve_title(match.api_title, movie_data, "movie"),
        )
        if self._is_staged(movie_dir) and refuse_another_film(
            movie_dir, _find_video_file(movie_dir), titles, match.api_year or year, result
        ):
            return result
        return self._write_confirmed_movie(movie_dir, match, movie_data, title, year, result)

    def _write_confirmed_movie(
        self,
        movie_dir: Path,
        match: MatchResult,
        movie_data: MediaDetails | dict[str, Any],
        title: str,
        year: int | None,
        result: ScrapeResult,
    ) -> ScrapeResult:
        """Apply a confirmed movie match to the folder; one refused gives a filed film its names back.

        Args:
            movie_dir: The movie's directory (pre-rename).
            match: The confirmed match.
            movie_data: Provider details.
            title: Parsed folder title (year stripped).
            year: Parsed folder year.
            result: The :class:`ScrapeResult` to populate and return.

        Returns:
            The populated :class:`ScrapeResult`.
        """
        with NamesGiven() as given:
            written = self._write_movie(movie_dir, match, movie_data, title, year, result, given)
        if given.folder is not None:
            written.media_path = given.folder
        return written

    def _clean_stale(self, movie_dir: Path, former: str, title: str) -> None:
        """Clean the artwork and the sheet a renamed folder holds under its former title too; it never raises.

        Args:
            movie_dir: The film's folder.
            former: The former title.
            title: The title.
        """
        try:
            _cleanup_stale_files(movie_dir, former, title, written=self._written, journal=self._journal)
        except OSError as exc:
            log.warning("stale_cleanup_failed", directory=movie_dir.name, error=str(exc))

    def _write_movie(
        self,
        movie_dir: Path,
        match: MatchResult,
        movie_data: MediaDetails | dict[str, Any],
        title: str,
        year: int | None,
        result: ScrapeResult,
        given: NamesGiven,
    ) -> ScrapeResult:
        """Apply a confirmed movie match to the folder (rename + NFO + artwork).

        The canonical write shared by the automatic scrape (:meth:`scrape_movie`,
        after a confident/selected match) and the operator-forced resolve
        (:meth:`scrape_movie_forced`). Renames the folder to ``Title (Year)``,
        renames the video to the canonical ``Title.<ext>``, removes orphan root
        videos, classifies the category, writes the NFO and downloads artwork —
        exactly the shape the ``verify`` step and dispatch expect. Extracted
        verbatim from ``scrape_movie`` so a manual resolution produces an
        identical, complete result instead of a partial NFO-only write.

        Args:
            movie_dir: The movie's staging directory (pre-rename).
            match: The confirmed :class:`MatchResult` (provider id/title/year).
            movie_data: Provider details (typed ``MediaDetails`` or legacy dict).
            title: Parsed folder title (year stripped).
            year: Parsed folder year (fallback when the API omits one).
            result: The :class:`ScrapeResult` to populate and return.
            given: The names a filed film's folder and files are given, kept once the new sheet is written.

        Returns:
            The populated :class:`ScrapeResult` (``action="scraped"`` on success).
        """
        nfo_name = self.patterns.format("movie_nfo", Title=title)
        nfo_path = movie_dir / nfo_name

        # Resolve title: use local FR title if preferred and available
        resolved_title = self._strip_trailing_year(self._resolve_title(match.api_title, movie_data, "movie"))
        api_year = match.api_year or year
        # Folder name is filesystem-safe (sanitize_filename strips ``:``, ``?``,
        # ``"`` etc. for NTFS compatibility) while the NFO ``<title>`` keeps
        # the original punctuation for Plex/Kodi display. The two values are
        # *intentionally* allowed to diverge -- same item ``Some Show: Subtitle``
        # ends up as folder ``Some Show Subtitle`` and NFO title
        # ``Some Show: Subtitle``. Verified items downstream (verify/run.py)
        # compare on NFC-normalised, NTFS-sanitised forms so this asymmetry
        # does not cause false-positive drift.
        # Canonical folder name — derived from the SAME ``movie_dir`` pattern the
        # TV write-back uses, with an explicit no-year branch. (SCRAPER-04: the
        # two sides used ``NamingPatterns`` inverted — the movie side hand-rolled
        # an f-string that bypassed the pattern, the TV side ran the pattern with
        # ``Year=""`` and produced ``Title ()``; both now go through ``format``
        # with a real no-year path.)
        # The folder name is the settled Kodi contract and NEVER carries a match
        # hint — the Plex hint lives in the .plexmatch sidecar written below.
        # A TITLE OF DOTS ALONE NAMES NO FOLDER (row 789): refused and said, never renamed to a bare year.
        if not canonical_name(resolved_title):
            result.error = f"Rename refused, the title has no character a folder can be named by: {resolved_title!r}"
            return result
        clean_name = (
            self.patterns.format("movie_dir", Title=resolved_title, Year=api_year)
            if api_year
            else canonical_name(resolved_title)
        )

        # WHOLE, OR LEFT AS IT CAME: renamed, a bonus or one disc of two would bear the film's name and take the
        # place of the film the library holds. Only a staged folder is asked: a filed film is what it is.
        # A part joins its folder first: the others may be waiting there.
        told = (title, resolved_title, match.api_title, _original_title(movie_data))
        read_videos = partial(film_videos, titles=told, years=(match.api_year, year), runtime=_runtime(movie_data))
        videos = read_videos(movie_dir) if self._is_staged(movie_dir) else FilmVideos()
        if videos.held is not None and videos.held.params["cause"] != Piece.PART:
            return _held(result, videos.held)

        # Rename the folder to its canonical name via the shared rename block
        # (rename_service — NFC-aware, case-safe, merge-on-collision). Save the
        # old title first so stale artwork/NFO from before the rename can be
        # cleaned once the new directory exists.
        old_title = title
        renamed = apply_canonical_dir_rename(
            movie_dir,
            clean_name,
            dry_run=self.dry_run,
            result=result,
            media_type="movie",
            journal=self._journal,
            staging_dir=self.config.paths.staging_dir if self.config is not None else None,
            filings=self._filings,
        )
        if result.error is not None:
            return result
        staged = self._is_staged(renamed)
        if renamed != movie_dir and not staged and not self.dry_run:
            given.note_folder(movie_dir, renamed, partial(rename_filed, filings=self._filings))
        stale = renamed != movie_dir
        if renamed != movie_dir:
            movie_dir = renamed
            title = resolved_title
            nfo_name = self.patterns.format("movie_nfo", Title=title)
            nfo_path = movie_dir / nfo_name
            if staged:
                self._clean_stale(movie_dir, old_title, title)

        if videos.held is not None and (videos := read_videos(movie_dir)).held is not None:
            return _held(result, videos.held)
        if not self.dry_run:
            set_aside(movie_dir, [movie_dir / one.name for one in videos.aside])

        # R-1: a second root video goes only after this pass's proven merge, never a part file; with
        # several left, none is renamed (which one is « the film » is not known).
        in_parts = self._named_in_parts(movie_dir, title, videos.parts, result)
        single_root_video = not in_parts and settle_root_videos(
            movie_dir,
            result,
            staged=staged,
            journal=self._journal,
            dry_run=self.dry_run,
        )

        # Rename video file to clean title and extract stream info
        video_file = _find_video_file(movie_dir)
        stream_info = None
        if video_file:
            clean_video_name = (
                self.patterns.format(
                    "movie_video",
                    Title=title,
                )
                + video_file.suffix
            )
            new_video = movie_dir / clean_video_name
            renames = single_root_video and video_file.name != clean_video_name
            known: dict[str, Any] = {
                "result": result,
                "former": video_file,
                "titles": (old_title, title, resolved_title, match.api_title, _original_title(movie_data)),
                "years": (year, match.api_year),
                "dry_run": self.dry_run,
            }
            naming = partial(name_film_subtitles, movie_dir, **known)
            if renames and not staged:
                naming(video=new_video, filed=given)
            if renames and self.dry_run:
                log.info("movie_video_would_rename", source=video_file.name, dest=clean_video_name)
            elif renames:
                found, video_file = video_file, rename_video(video_file, new_video, result)
                if video_file == found:
                    given.give_files_back()
                elif not staged:
                    given.note(found, video_file)
            if single_root_video and staged:
                naming(video=new_video if self.dry_run else video_file)
            if staged and not in_parts:
                attach_film_subtitles(movie_dir, new_video if self.dry_run else video_file, **known)

            from personalscraper.scraper import scraper as scraper_api  # noqa: PLC0415

            stream_info = scraper_api.extract_stream_info(video_file)

        # Classify item -- must run before NFO write so the
        # category_id can be embedded in the NFO by nfo_generator.
        category_id = self._classify_item(
            media_type="movie",
            path=movie_dir,
            title=title,
            api_data=movie_data,
            tmdb_id=match.api_id,
            nfo_path=nfo_path if names_no_other(nfo_path, "tmdb", match.api_id) else None,
        )
        result.category_id = category_id
        if category_id is None and self.config is not None:
            # Config is present but no category matched -- skip this item
            result.action = "skipped_no_category"
            return result

        # api-unify phase 27: movie_data arrives as MediaDetails from
        # ``self._registry.get("tmdb").get_movie``. Adapt to the legacy raw-dict shape the
        # NFO generator + artwork downloader still consume. Once those two
        # consumers migrate to MediaDetails, this conversion can be deleted.
        movie_data_dict = _coerce_to_movie_data(movie_data)

        # Q5=B external-ids pass (provider-ids DESIGN §5 steps 2-4): re-validate
        # the non-canonical IMDb id against the confirmed identity and fold the
        # IMDb / Rotten-Tomatoes ratings into the NFO. Runs here, on the write
        # shared by the automatic scrape and the operator-forced resolve, so
        # both paths produce an identical NFO (the forced==auto invariant).
        self._apply_movie_external_ids(movie_data_dict, match, year)

        # WHAT A PERSON CONFIRMED OF THE FORMER MEDIUM MOVES OUT FIRST: the new sheet may bear its sheet's name.
        if not self.dry_run and not keep_former_apart(self.former, movie_dir, result):
            return result

        # Generate and write NFO
        try:
            xml = self._nfo.generate_movie_nfo(
                movie_data_dict, stream_info, category_id=category_id, known_year=api_year
            )
            if not self.dry_run:
                self._nfo.write_nfo(xml, nfo_path)
                result.nfo_written = True
                given.keep()
                log.info("nfo_written", filename=nfo_path.name)
            else:
                log.info("nfo_would_write", filename=nfo_path.name)
        except Exception as e:
            result.error = f"NFO generation failed: {e}"
            refuse_unwritten_sheet(result, e)
            if self.former is not None:
                self.former.give_back()
            log.error("nfo_generation_failed", title=title, error=str(e), exc_info=True)
            return result

        # A FILED FILM'S FORMER SHEET STAYS UNTIL THERE IS A NEW ONE: a correction refused leaves it its own.
        if stale and not staged and not self.dry_run:
            self._clean_stale(movie_dir, old_title, title)

        # Plex match-hint: a .plexmatch sidecar carrying the canonical TMDB id
        # makes the Plex agent match this movie exactly. NAME-NEUTRAL — the
        # folder and file names are the settled Kodi contract and stay exactly
        # as they are; the hint lives only in this file.
        if match.source == "tmdb":
            hinted = write_plexmatch(
                movie_dir,
                title=resolved_title,
                tmdb_id=match.api_id,
                dry_run=self.dry_run,
            )
            # A hint that was not rewritten is still the former medium's, and goes with it.
            if hinted and not self.dry_run:
                self._written.note(movie_dir / PLEXMATCH_FILENAME)

        # WHAT THE FORMER MEDIUM LEFT GOES before the episodes and the artwork are looked at: an image or a sheet
        # already there is kept as it is, whoever it was made for.
        if not self.dry_run and not remove_former_medium(self._written, movie_dir, self._journal, result):
            return result

        # Download artwork
        try:
            downloaded = self._artwork.download_movie_artwork(
                movie_data_dict,
                movie_dir,
                self.patterns,
                reasons=result.reasons,
            )
            result.artwork_downloaded = [p.name for p in downloaded]
        except (requests.RequestException, OSError, KeyError, AttributeError) as e:
            log.warning("movie_artwork_failed", title=title, exc_info=True, error=str(e))
            result.warnings.append(f"Artwork failed: {e}")
            result.reasons.append(StepReason(StepReasonCode.SCRAPE_ARTWORK_FAILED, {"errorClass": type(e).__name__}))

        result.action = "scraped"
        return result

    def _named_in_parts(self, movie_dir: Path, title: str, parts: Sequence[Path], result: ScrapeResult) -> bool:
        """Name the parts of a film in several files, when the folder holds them and nothing else.

        Args:
            movie_dir: The film's folder, renamed.
            title: The film's title.
            parts: Its parts in order, as they were before that rename; none for a film in one file.
            result: The scrape's result, given what could not be renamed.

        Returns:
            Whether the film is in parts: its folder holds several videos, and rightly so.
        """
        there = [movie_dir / part.name for part in parts] if not self.dry_run else list(parts)
        if not there or {one.name for one in root_feature_videos(movie_dir)} != {one.name for one in there}:
            return False
        name_parts(there, self.patterns.format("movie_video", Title=title), result, dry_run=self.dry_run)
        return True

    def _apply_movie_external_ids(
        self,
        movie_data_dict: dict[str, Any],
        match: MatchResult,
        year: int | None,
    ) -> None:
        """Fold the Q5=B external-ids pass result into ``movie_data_dict`` in place.

        Named apart from ``TvServiceWriteMixin._apply_external_ids``: ``Scraper`` composes both
        mixins, and a shared name made the movie pass (TMDB hard-wired canonical) answer the TV
        write, so a TVDB-canonical show's TMDB id was never validated.

        Movies are TMDB-canonical, so ``tmdb`` is never re-validated or dropped;
        the only non-canonical family is the IMDb id carried in TMDb's
        ``external_ids``. On an active facade rejection the IMDb id is cleared so
        the NFO no longer emits a stale ``<uniqueid type="imdb">``; when OMDb is
        not provisioned the id is kept unvalidated. Any resolved IMDb / RT
        ratings are merged with the canonical TMDb rating into ``notations`` so
        the NFO renders a multi-source ``<ratings>`` block (DESIGN §5).

        Args:
            movie_data_dict: Legacy movie payload consumed by the NFO generator
                (mutated: ``external_ids.imdb_id`` + optional ``notations`` /
                ``canonical_source``).
            match: The confirmed movie match (canonical title / year).
            year: Parsed folder year, used when the match omits one.
        """
        from personalscraper.scraper._xref import apply_effective_id, run_external_ids_pass  # noqa: PLC0415

        external = dict(movie_data_dict.get("external_ids") or {})
        ids: dict[str, str] = {}
        tmdb_id = str(movie_data_dict.get("id") or "")
        if tmdb_id:
            ids["tmdb"] = tmdb_id
        imdb_id = str(external.get("imdb_id") or "")
        if imdb_id:
            ids["imdb"] = imdb_id

        vote_average = movie_data_dict.get("vote_average") or 0
        base_notation = (
            Notations(
                provider="tmdb",
                source="tmdb",
                score=float(vote_average),
                votes_count=int(movie_data_dict.get("vote_count") or 0),
            )
            if vote_average
            else None
        )

        effective_ids, notations = run_external_ids_pass(
            canonical_provider="tmdb",
            ids=ids,
            expected_title=match.api_title,
            expected_year=match.api_year or year,
            registry=self._registry,
            imdb_client=self._imdb,
            rt_client=self._rotten_tomatoes,
            base_notation=base_notation,
        )

        if "imdb" in ids:
            apply_effective_id(external, "imdb_id", effective_ids, "imdb")
        movie_data_dict["external_ids"] = external
        if notations:
            movie_data_dict["notations"] = notations
            movie_data_dict["canonical_source"] = "themoviedb"

    def scrape_movie_forced(self, movie_dir: Path, provider_id: int) -> ScrapeResult:
        """Scrape a movie against an operator-chosen TMDB id, bypassing matching.

        A manual resolution / re-scrape: the operator has already asserted the
        identity, so this skips confidence matching entirely and fetches the
        chosen TMDB id directly, then runs the SAME canonical write as the
        automatic scrape (:meth:`_write_confirmed_movie`) — folder rename, video
        rename, NFO and artwork. This is what makes a resolved item complete and
        dispatchable (webui-overhaul / product-intent, method section); the previous
        NFO-only resolve left the folder + video unrenamed, so ``verify`` blocked
        dispatch on a poster-name mismatch.

        Args:
            movie_dir: The movie's staging directory.
            provider_id: The operator-chosen TMDB movie id (movies are TMDB-only).

        Returns:
            A :class:`ScrapeResult`; ``action="error"`` with ``result.error`` set
            when the provider fetch fails (fail-soft, never raises).

        Raises:
            SandboxGuardError: In a sandbox, *movie_dir* is outside the sandbox's marked,
                mounted roots. Nothing is written or renamed.
        """
        from personalscraper.scraper.confidence import MatchResult  # noqa: PLC0415

        # Sandbox guard (a no-op in prod): the forced scrape bypasses ``run_scrape``, so the
        # choke point judges the folder itself before the NFO, artwork and renames.
        if self.config is not None:
            assert_all_within_sandbox(self.config, movie_dir)

        title, year = self._parsed_folder(movie_dir)
        result = ScrapeResult(media_path=movie_dir, media_type="movie")
        # Movies are TMDB-only; cast to the details protocol for the direct fetch
        # (the automatic path reaches the same call via a chain + isinstance guard).
        provider = cast("MovieDetailsProvider", self._registry.get("tmdb"))
        try:
            movie_data = provider.get_movie(str(provider_id))
        except Exception as exc:  # noqa: BLE001 — surfaced as a fail-soft result
            result.error = f"Get details failed: {exc}"
            result.code, result.error_class = StepReasonCode.SCRAPE_DETAILS_FAILED, type(exc).__name__
            result.action = "error"
            log.error("forced_movie_details_failed", provider_id=provider_id, error=str(exc))
            return result
        # Build the forced match from the fetched details so ``_resolve_title``
        # has the provider's canonical title even when ``prefer_local_title`` is
        # off (it falls back to ``match.api_title``). Year comes from the coerced
        # ``release_date`` (the dict shape has no ``year`` key).
        coerced = _coerce_to_movie_data(movie_data)
        api_title = str(coerced.get("title") or title)
        release_date = str(coerced.get("release_date") or "")
        api_year = int(release_date[:4]) if release_date[:4].isdigit() else year
        match = MatchResult(
            api_id=provider_id,
            api_title=api_title,
            api_year=api_year,
            confidence=1.0,
            source="tmdb",
        )
        # The result names the identity it was forced with, as a free match's does: a tunnel records
        # "the engine identified this folder" from it, and a scrape a follow forced left none.
        result.match = match
        return self._write_confirmed_movie(movie_dir, match, movie_data, title, year, result)
