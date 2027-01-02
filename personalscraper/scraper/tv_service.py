"""TV show scraper service."""

from __future__ import annotations

import re
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from personalscraper.api.metadata._contracts import TvDetailsProvider
from personalscraper.api.metadata._tvdb_parsers import map_language
from personalscraper.api.metadata.registry._errors import ProviderExhausted
from personalscraper.core.media_types import VIDEO_EXTENSIONS, is_extras_path, is_sample_path
from personalscraper.episode_names import first_episode
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import SEASON_DIR_RE, season_number_from_dir, series_title
from personalscraper.nfo_utils import is_nfo_complete as _is_nfo_complete
from personalscraper.owed import note_unread_titles
from personalscraper.reports.reasons import StepReason, StepReasonCode
from personalscraper.scraper._drift_persistence import DriftIssueStore
from personalscraper.scraper._match import failure_reason, run_chain, say_unanswered, went_unanswered
from personalscraper.scraper._name_keyed import stated_seasons
from personalscraper.scraper._shared import ScrapeResult, refuse_unwritten_sheet
from personalscraper.scraper._tvdb_convert import (
    _tvdb_series_to_show_data as _tvdb_series_to_show_data,
)
from personalscraper.scraper._tvdb_convert import (
    fetch_show_data,
)
from personalscraper.scraper._writeback import recover_artwork
from personalscraper.scraper.classifier import _parse_folder_name
from personalscraper.scraper.episode_manager import (
    LEFT_BY_A_RENAME,
    _file_season,
    create_season_dirs,
    match_episode_files,
    rename_episodes,
)
from personalscraper.scraper.existing_validator import _infer_year_from_child_names, _local_show_seasons
from personalscraper.scraper.nfo_generator import NFOGenerator
from personalscraper.scraper.tv_service_episodes import _episode_payload as _episode_payload
from personalscraper.written_files import set_sheet_aside

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Mapping

    from personalscraper.api.metadata.registry import ProviderRegistry
    from personalscraper.conf.models.config import Config
    from personalscraper.core.destruction_port import DestructionPort
    from personalscraper.naming_patterns import NamingPatterns
    from personalscraper.scraper.artwork import ArtworkDownloader
    from personalscraper.written_files import WrittenFiles

log = get_logger("scraper")

# Season/episode token pattern used to strip the trailing season/episode
# suffix from a cleaned episode title so only the show name remains.
# ``NameCleaner.clean`` appends the token at the END of the string —
# ``"{title} S{NN}"`` for a season pack or ``"{title} S{NN}E{MM}"`` for a
# single episode. The pattern is therefore END-ANCHORED with the episode
# marker OPTIONAL (so season-only packs strip correctly) and NO trailing
# ``.*`` (so a title-internal S-digit such as "S4C Documentary" — which is
# not at the end — survives).
_SEASON_TOKEN_RE = re.compile(r"\s*-?\s*S\d+(?:E\d+)?\s*$", re.IGNORECASE)


def _recover_title_from_episodes(show_dir: Path) -> str | None:
    """Recover the show title from episode filenames when the folder name is degenerate.

    When a staging folder is named with only a season token (e.g. `` S03``),
    ``_parse_folder_name`` returns that token as the title. This function
    inspects the episode files inside ``show_dir``, picks the first video
    file, runs ``NameCleaner.clean()`` on its stem, and strips the trailing
    season/episode token so only the show title remains.

    Two-tier candidate selection:

    1. **Restricted set** (PRIMARY): videos at the show root or in a
       ``SEASON_DIR_RE``-matching directory (``Saison NN``, ``Season NN``,
       ``Specials``), minus sample files. This is the cycle-2 behaviour and
       guarantees that an ``Extras/`` sibling never beats a proper season dir.

    2. **Fallback set**: when the restricted set is empty (e.g. all episodes
       are in exotic season dirs such as ``"Saison 3 - VOSTFR"``, ``"Staffel 3"``,
       ``"S03"``, ``"Disc 1"``), the fallback is all video files minus samples
       minus any file under an extras-type directory (``EXTRAS_DIR_NAMES``).

    Args:
        show_dir: Path to the TV show staging directory.

    Returns:
        Recovered show title string, or None if no video files are found or
        the recovery produces an empty / token-only string.
    """

    def _is_episode_location(path: Path) -> bool:
        """True for show-root or SEASON_DIR_RE-matching parent (strict set)."""
        return path.parent == show_dir or bool(SEASON_DIR_RE.match(path.parent.name))

    def _all_videos() -> list[Path]:
        """All video files under show_dir, excluding samples."""
        return [
            f
            for f in show_dir.rglob("*")
            if f.is_file() and f.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS and not is_sample_path(show_dir, f)
        ]

    # PRIMARY — restricted to root + canonical season dirs (cycle-2 behaviour).
    # Videos under Extras/ and similar non-season dirs are implicitly excluded
    # because neither their parent == show_dir nor do they match SEASON_DIR_RE.
    restricted = sorted(f for f in _all_videos() if _is_episode_location(f))

    if restricted:
        video_files = restricted
    else:
        # FALLBACK — all videos minus extras-type locations.
        # Handles exotic season dirs (VOSTFR, Staffel, S03, Disc NN, …) that do
        # not match SEASON_DIR_RE but are not bonus content either.
        video_files = sorted(f for f in _all_videos() if not is_extras_path(show_dir, f))

    if not video_files:
        return None

    first = video_files[0]
    try:
        from guessit.api import GuessitException  # noqa: PLC0415

        from personalscraper.sorter.cleaner import NameCleaner  # noqa: PLC0415

        cleaner = NameCleaner()
        raw_title = cleaner.clean(first.stem)
    except (
        ValueError,
        AttributeError,
        TypeError,
        GuessitException,
    ):  # pragma: no cover — guard against unexpected guessit failures
        return None

    if not raw_title:
        return None

    # Strip trailing SxxEyy and everything after it (episode number, title)
    recovered = _SEASON_TOKEN_RE.sub("", raw_title).strip(" -").strip()
    return recovered if recovered else None


def _provider_season_numbers(show_data: dict[str, Any]) -> set[int]:
    """Return the season numbers the metadata provider lists for a show.

    Reads the ``seasons`` summary both the TMDB and the TVDB show converters
    expose (``[{"season_number": n, ...}]``). Specials (season 0) are not
    regular seasons and are left out: a show may have some its provider does not list.

    Args:
        show_data: Show details dict from the matching provider.

    Returns:
        The positive season numbers listed; empty when the provider lists none.
    """
    return {
        n for season in show_data.get("seasons") or [] if isinstance(n := season.get("season_number"), int) and n > 0
    }


def _collision_warnings(collisions: list[tuple[Path, Path]], show_dir: Path) -> list[str]:
    """Describe the episodes a rename skipped because their destination already exists.

    The skipped file stays where it was, beside the episode that holds the name: only
    a line in the scrape result tells the operator it is still there.

    Args:
        collisions: ``(source, destination)`` pair of each skipped rename.
        show_dir: The show folder; the paths are shown relative to it.

    Returns:
        One line per skipped rename, then a closing line counting them; empty when none.
    """
    if not collisions:
        return []
    lines = [
        f"Episode not renamed, destination already exists: "
        f"{source.relative_to(show_dir).as_posix()} → {dest.relative_to(show_dir).as_posix()}"
        for source, dest in collisions
    ]
    lines.append(f"{len(collisions)} episode(s) not renamed: destination already exists")
    return lines


def _collision_reasons(collisions: list[tuple[Path, Path]], show_dir: Path) -> list[StepReason]:
    """Give the codes of :func:`_collision_warnings`' lines, one each.

    Args:
        collisions: ``(source, destination)`` pair of each skipped rename.
        show_dir: The show folder; the paths are given relative to it.

    Returns:
        One reason per skipped rename, then one counting them; empty when none.
    """
    if not collisions:
        return []
    reasons = [
        StepReason(
            StepReasonCode.SCRAPE_EPISODE_EXISTS,
            {"file": source.relative_to(show_dir).as_posix(), "destination": dest.relative_to(show_dir).as_posix()},
        )
        for source, dest in collisions
    ]
    return [*reasons, StepReason(StepReasonCode.SCRAPE_EPISODES_NOT_RENAMED, {"count": len(collisions)})]


class TvServiceMixin:
    """TV show scrape service methods.

    Provider access routes through ``self._registry`` (DESIGN §5.2). Phase 1
    uses ``self._registry.get("tmdb")`` / ``get("tvdb")`` for transitional
    direct access; Phase 2 migrates the matching path to
    ``registry.chain(Searchable | TvDetailsProvider | EpisodeFetcher)``.
    """

    patterns: NamingPatterns
    dry_run: bool
    _registry: ProviderRegistry
    # Class default: a scraper built without the acquire store queues every tie.
    _followed_ids: Mapping[str, frozenset[tuple[str, int]]] = MappingProxyType({})
    # Class default: a scraper built without the library's index knows of no medium held.
    _held_ids: Mapping[str, frozenset[tuple[str, int]] | None] = MappingProxyType({})
    _scraper_language: str
    _scraper_fallback_language: str
    _tvdb_language: str
    _tvdb_fallback_language: str
    _nfo: NFOGenerator
    _artwork: ArtworkDownloader
    config: Config | None
    _classify_item: Callable[..., str | None]
    _resolve_title: Callable[..., str]
    _strip_trailing_year: Callable[[str], str]
    _verify_existing_scrape: Callable[..., tuple[bool, str]]
    _check_missing_tvshow_artwork: Callable[..., list[str]]
    _repair_tvshow_dir: Callable[..., bool]
    _written: WrittenFiles
    _journal: DestructionPort
    _generate_episode_nfos: Callable[..., list[str]]  # from TvServiceNfoMixin (Phase 27.2 extraction)
    _write_confirmed_show: Callable[..., ScrapeResult]  # from TvServiceWriteMixin

    @staticmethod
    def _to_tvdb_language(language: str) -> str:
        """Convert configured scraper language to TVDB's 3-letter code."""
        code = language.split("-", 1)[0].lower()
        return map_language(code)

    def scrape_tvshow(self, show_dir: Path) -> ScrapeResult:
        """Scrape a TV show: match → NFO → artwork → seasons → episodes.

        Args:
            show_dir: Path to the TV show directory.

        Returns:
            ScrapeResult with action and details.
        """
        title, year = _parse_folder_name(show_dir.name)
        title = series_title(title)
        # Episode-filename fallback: if the folder title is a bare season/episode
        # token (e.g. " S03"), re-derive the show title from the first episode
        # file so the provider query uses the real title ("The Orville") instead
        # of the degenerate token.  is_degenerate_title is imported inline to
        # avoid a circular import with classifier.
        from personalscraper.scraper.classifier import is_degenerate_title  # noqa: PLC0415

        if is_degenerate_title(title):
            recovered = _recover_title_from_episodes(show_dir)
            if recovered:
                log.info(
                    "show_title_recovered_from_episodes",
                    degenerate_title=title,
                    recovered_title=recovered,
                    show_dir=str(show_dir),
                )
                title = recovered
        if year is None:
            year = _infer_year_from_child_names(show_dir, title)
        result = ScrapeResult(media_path=show_dir, media_type="tvshow")

        # Check for existing valid NFO
        nfo_path = show_dir / self.patterns.tvshow_nfo
        # ``drift_rescrape_episode_nfo`` flips True when the drift
        # validator rejects the existing scrape because of ANY
        # episode-level issue — missing canonical ``<uniqueid>`` tag
        # (provider-ids feature), non-conformant episode filename, or
        # a missing sibling episode NFO. Without this signal the full-
        # scrape path below would skip files already organized in
        # ``Saison NN/`` — exactly the DEV #2 symptom on a re-scrape
        # pass where only tvshow.nfo was regenerated but episode files
        # kept their raw release names.
        drift_rescrape_episode_nfo = False
        if _is_nfo_complete(nfo_path):
            # Fast path only when the previous scrape is still coherent with
            # the current scraper output (folder name, episode naming, NFO
            # content, artwork). Any drift → the normal scrape flow below
            # writes the sheet again.
            is_valid, drift_reason = self._verify_existing_scrape(show_dir, nfo_path)
            if not is_valid:
                log.info(
                    "show_rescrape_drift",
                    directory=show_dir.name,
                    reason=drift_reason,
                )
                store = DriftIssueStore.from_config(self.config)
                if store is not None:
                    store.persist(show_dir, drift_reason)
                # Any episode-level drift reason requires sweeping into
                # ``Saison NN/`` so the rescrape path can regenerate
                # NFOs, rename episodes, or both.  The three reasons
                # match the ``verify_tvshow_scrape_drift`` return slugs.
                if drift_reason.startswith(
                    (
                        "episode_nfo_missing_canonical_uniqueid",
                        "episode_naming_drift",
                        "episode_nfo_missing",
                    )
                ):
                    drift_rescrape_episode_nfo = True
                # Kept under another name: a search that fails or waits leaves the show with no sheet, which the
                # verification holds back, never filed under the identity in doubt.
                if not self.dry_run:
                    try:
                        set_sheet_aside(nfo_path)
                    except OSError as exc:
                        result.error = f"Cannot set the drifted NFO aside: {exc}"
                        refuse_unwritten_sheet(result, exc)
                        log.error("nfo_drift_aside_failed", path=str(nfo_path), error=str(exc))
                        return result
                # Fall through to the full rescrape path below.
            else:
                # Existing fast path: artwork recovery + dir repair.
                missing_art = self._check_missing_tvshow_artwork(show_dir)
                if missing_art:
                    if self.dry_run:
                        # Surface the work the real run would do so dry-run
                        # output is not misleading (operators previously saw
                        # ``skipped_already_done`` and then watched the real
                        # run unexpectedly download artwork).
                        log.info(
                            "artwork_would_recover",
                            directory=show_dir.name,
                            missing=missing_art,
                        )
                    else:
                        recover_artwork(
                            nfo_path,
                            show_dir,
                            result,
                            kind="tvshow",
                            registry=self._registry,
                            artwork=self._artwork,
                            patterns=self.patterns,
                        )
                # Repair pass: remove residual NFOs, root MKV duplicates, etc.
                repaired = self._repair_tvshow_dir(show_dir, result)
                if repaired and result.action != "artwork_recovered":
                    result.action = "repaired"
                elif result.action != "artwork_recovered":
                    result.action = "skipped_already_done"
                log.info("nfo_valid", action=result.action, directory=show_dir.name)
                return result

        # Corrupt/drifted NFO: do NOT delete it up front (mirrors the movie
        # branch, webui-overhaul #3). A confident re-scrape overwrites it
        # atomically below; a non-confident lookup returns early WITHOUT writing
        # a fresh NFO, so unlinking here would leave the show folder with no NFO
        # at all while a decision waits. Keeping the drifted NFO means the item
        # is never worse off than before the re-scrape.
        if nfo_path.exists() and not _is_nfo_complete(nfo_path):
            log.warning("nfo_drift_detected", filename=nfo_path.name)

        # Collect seasons present in the folder's video files — feeds
        # content-aware candidate disambiguation in match_tvshow_tvdb.
        local_seasons = _local_show_seasons(show_dir)

        # Match against TVDB/TMDB and fetch show details
        lookup = self._lookup_series(title, year, local_seasons, result)
        if lookup is None:
            return result
        match, show_data, tmdb_id, resolved_title = lookup
        return self._write_confirmed_show(
            show_dir,
            match,
            show_data,
            tmdb_id,
            resolved_title,
            title,
            year,
            result,
            drift_rescrape_episode_nfo=drift_rescrape_episode_nfo,
        )

    def _lookup_series(
        self,
        title: str,
        year: int | None,
        local_seasons: set[int],
        result: ScrapeResult,
    ) -> tuple[Any, dict[str, Any], int | None, str] | None:
        """Match a TV show against the TV chain and fetch full series details.

        Two-step lookup, both driven by
        :func:`personalscraper.scraper._match.run_chain` over
        ``registry.chain(TvDetailsProvider)`` (SCRAPER-02):

        1. **Match** — iterate the chain, matching each provider via
           :func:`~personalscraper.scraper.tv_service_episodes.match_tvshow_single_detailed`
           for the best :class:`MatchResult` + scored candidate list. TVDB is
           tried before TMDB by default configuration and run_chain's
           first-usable-result-wins semantics guarantee TVDB is never overridden
           by TMDB (the strict TV rule). A TVDB failure (circuit/network/other)
           or an empty TVDB result emits :class:`ProviderFallbackTriggered`
           before TMDB is consulted — the same fallback observability movies
           have; full exhaustion emits :class:`ProviderExhaustedEvent` and
           surfaces a fail-soft ``result.error`` (ACC-13).
        2. **Details** — once a match is accepted (confidence ≥
           ``LOW_CONFIDENCE``) the details fetch iterates the same chain again
           but filters to ``provider_name == match.source`` to honour the
           source-of-match invariant — cross-provider id translation
           (TVDB ↔ TMDB) is owned by ``registry.cross_ref``.

        Returns ``(match, show_data, tmdb_id, resolved_title)`` on
        success, ``None`` on failure (sets ``result.error`` /
        ``result.action``).

        Args:
            title: Parsed show title.
            year: Optional release year.
            local_seasons: Season numbers present on disk.
            result: ScrapeResult for tracking.

        Returns:
            Success tuple or ``None``.
        """
        # Scrape-arbiter DESIGN §4: call the detailed per-provider matcher to
        # get both the best match and the scored candidate list for the
        # three-tier trigger logic. run_chain owns the TVDB-first order (via
        # the registry chain), the fallback event emission, and the
        # ProviderExhausted raise on full failure (surfaced as a fail-soft
        # ``result.error`` — ACC-13).
        from personalscraper.scraper._match_tv import (  # noqa: PLC0415
            is_certain,
            settle_namesakes,
        )
        from personalscraper.scraper.tv_service_episodes import match_tvshow_single_detailed  # noqa: PLC0415

        item_context: dict[str, Any] = {"title": title, "year": year, "media_type": "tvshow"}

        # What TVDB answered without holding the title: offered to a person when TMDB does no better.
        unsure: list[tuple[Any, list[Any]]] = []
        tvdb: dict[str, Any] = {}
        asked: dict[str, Exception | None] = {}

        def _tvdb_failed(exc: Exception) -> None:
            """Say that TMDB stands in for TVDB, as run_chain does when TVDB fails the first question."""
            self._registry.emit_provider_fallback(
                capability=TvDetailsProvider.__name__,
                from_provider="tvdb",
                reason=failure_reason(exc),
                exc_type=type(exc).__name__,
                item=item_context,
            )

        def _attempt_match(provider: Any) -> tuple[Any, list[Any]] | None:
            """Match one TV provider; ``None`` when it answers nothing, or when TVDB does not hold the title."""
            name = str(getattr(provider, "provider_name", ""))
            asked[name] = None
            try:
                best, cands = match_tvshow_single_detailed(provider, title, year, local_seasons=local_seasons, **tvdb)
            except Exception as exc:
                asked[name] = exc
                raise
            is_tvdb = getattr(provider, "provider_name", "") == "tvdb"
            if is_tvdb:
                tvdb.update(tvdb=provider, on_tvdb_error=_tvdb_failed)
            if best is None:
                return None
            if is_tvdb and not is_certain(best):
                unsure.append((best, cands))
                return None
            return best, cands

        failure: ProviderExhausted | None = None
        try:
            matched = run_chain(self._registry, TvDetailsProvider, _attempt_match, item_context=item_context)
        except ProviderExhausted as exc:
            matched, failure = None, exc
        if unsure and (matched is None or matched[0].confidence < unsure[0][0].confidence):
            matched = unsure[0]
        if matched is None and failure is None:
            failure = say_unanswered(self._registry, TvDetailsProvider, item_context, asked)
        if matched is None and failure is not None:
            # No provider answered with a show, and one errored — run_chain already emitted
            # ProviderExhaustedEvent. Preserve the legacy fail-soft shape: the
            # last underlying exception detail carries into ``result.error``.
            self._match_failed(result, failure)
            return None

        match: Any
        candidates: list[Any]
        if matched is None:
            # Empty chain / every provider returned an empty result → legacy
            # "no confident match" path. ``classify_decision_trigger`` maps the
            # (None, []) pair to ``below_threshold``.
            match, candidates = None, []
        else:
            match, candidates = matched

        # Three-tier trigger logic delegates to the shared decision_triage
        # module (scrape-arbiter DESIGN §4). Only the log event names are
        # TV-specific.
        from personalscraper.scraper.decision_triage import (  # noqa: PLC0415
            apply_decision_to_result,
            classify_decision_trigger,
            level_with_followed,
            level_with_held,
            settle_tie_by_followed_id,
        )

        followed = self._followed_ids.get("tvshow", frozenset())
        settled = settle_tie_by_followed_id(match, candidates, followed)
        if settled is not None:
            log.info("show_tie_settled_by_follow", title=title, source=settled.source, provider_id=settled.api_id)
            match, candidates = settled, []
        held = self._held_ids.get("tvshow", frozenset())
        contested = level_with_followed(candidates, followed) or level_with_held(candidates, held or ())
        if contested is not None:
            candidates = contested
        elif classify_decision_trigger(match, candidates) == "ambiguous":
            providers: list[Any] = self._registry.chain(TvDetailsProvider)  # type: ignore[type-abstract]
            for tmdb in (one for one in providers if getattr(one, "provider_name", "") == "tmdb"):
                match, candidates = settle_namesakes(
                    tmdb,
                    title,
                    year,
                    match,
                    candidates,
                    tvdb.get("tvdb"),
                    local_seasons,
                    kept=None if held is None else held | followed,
                )
        trigger = classify_decision_trigger(match, candidates)
        if trigger is not None and (failure := say_unanswered(self._registry, TvDetailsProvider, item_context, asked)):
            # A DOUBT is no question for a person while the provider that stayed silent may settle it.
            self._match_failed(result, failure)
            return None
        if trigger is not None:
            apply_decision_to_result(result, match, candidates, trigger, held)
            if trigger == "below_threshold":
                log.warning(
                    "show_no_confident_match",
                    title=title,
                    year=year,
                    score=round(match.confidence if match else 0.0, 2),
                )
                return None
            assert match is not None  # narrowed by classify_decision_trigger
            extra: dict[str, Any] = {}
            if trigger == "ambiguous" and candidates:
                extra["runner_up_score"] = round(candidates[1].score, 2)
            log.info(
                "show_queued_for_decision",
                title=title,
                api_title=match.api_title,
                source=match.source,
                confidence=round(match.confidence, 2),
                trigger=trigger,
                **extra,
            )
            return None

        # Clean >= HIGH_CONFIDENCE — proceed with full scrape path.
        assert match is not None  # narrowed by classify_decision_trigger
        result.match = match
        log.info(
            "show_matched",
            title=title,
            api_title=match.api_title,
            source=match.source,
            confidence=round(match.confidence, 2),
        )

        # Step 2 — details fetch via chain iteration (DESIGN §6.2). Mirror
        # of the movie scrape_movie details path: iterate
        # ``chain(TvDetailsProvider)`` filtering to ``match.source``;
        # ApiError / network / circuit failures emit fallback events;
        # full exhaustion emits ProviderExhaustedEvent.
        details_item_context: dict[str, Any] = {
            "title": match.api_title,
            "year": match.api_year,
            "media_type": "tvshow",
            "provider_id": match.api_id,
        }

        def _fetch_details(provider: Any) -> tuple[dict[str, Any] | None, int | None]:
            """Fetch full show data from the source-of-match provider.

            The TVDB-primary / TMDB-fallback branch lives once in
            ``fetch_show_data``, shared with the maintenance rescraper so the
            discipline cannot diverge.
            """
            return fetch_show_data(
                match.source,
                match.api_id,
                provider,
                preferred_language=self._scraper_language,
                fallback_language=self._scraper_fallback_language,
                registry=self._registry,
            )

        def _is_source(provider: Any) -> bool:
            # Honour the source-of-match invariant: only consult the provider
            # that produced the MatchResult. Cross-provider translation is owned
            # by ``registry.cross_ref``.
            return bool(getattr(provider, "provider_name", "?") == match.source)

        try:
            fetched = run_chain(
                self._registry,
                TvDetailsProvider,
                _fetch_details,
                item_context=details_item_context,
                source_filter=_is_source,
            )
        except ProviderExhausted as exc:
            # Every source-matching provider errored — run_chain already emitted
            # ProviderExhaustedEvent + logged ``registry_chain_exhausted``.
            result.error = f"Get details failed: all providers exhausted for {TvDetailsProvider.__name__}"
            result.code = StepReasonCode.SCRAPE_DETAILS_FAILED
            result.error_class = type(exc.last_exception or exc).__name__
            return None

        show_data: dict[str, Any] | None = fetched[0] if fetched is not None else None
        tmdb_id: int | None = fetched[1] if fetched is not None else None
        if show_data is None:
            # No provider matched ``match.source`` (all filtered out), or the
            # source provider returned no show data.
            result.error = f"Get details failed: no provider available for source={match.source!r}"
            result.code = StepReasonCode.SCRAPE_PROVIDERS_UNAVAILABLE
            log.error("show_details_no_provider", api_title=match.api_title, source=match.source)
            return None

        resolved_title = self._strip_trailing_year(self._resolve_title(match.api_title, show_data, "tvshow"))
        return match, show_data, tmdb_id, resolved_title

    @staticmethod
    def _match_failed(result: ScrapeResult, failure: ProviderExhausted) -> None:
        """Write why a show could not be matched: the providers were silent, or the match itself failed.

        Args:
            result: The result, mutated in place.
            failure: The chain that ran out.
        """
        detail = failure.last_exception if failure.last_exception is not None else failure
        result.action, result.error = "error", f"Match failed: {detail}"
        result.code, result.error_class = StepReasonCode.SCRAPE_MATCH_FAILED, type(detail).__name__
        if went_unanswered(detail):
            result.code, result.error_class = StepReasonCode.SCRAPE_PROVIDERS_UNAVAILABLE, None

    def _build_episode_map(
        self,
        show_dir: Path,
        match: Any,
        tmdb_id: int | None,
        episode_default_name: str,
        *,
        unread: list[tuple[str, Exception]] | None = None,
        listed_seasons: Collection[int] = (),
    ) -> dict[tuple[int, int], dict[str, Any]]:
        """Fetch episode data from TVDB/TMDB keyed by (season, episode).

        Discovers seasons from the local filesystem — the ``Saison XX/``
        directories and the ``SxxEyy`` of every video file below the show
        folder — and queries metadata providers in the priority order declared by
        ``config.metadata.priorities.episode_scraping``. The first provider
        that returns a non-empty episode list for a given season wins; if
        it comes back empty or raises, the next provider is tried.
        Episodes with missing titles receive a synthetic
        ``"{episode_default_name} {number}"``.

        Args:
            show_dir: Path to the TV show directory.
            match: MatchResult from the scrape step.
            tmdb_id: TMDB ID resolved at lookup time (from cross-references
                on TVDB-matched shows or ``match.api_id`` on TMDB-matched
                shows). ``None`` disables the TMDB branch.
            episode_default_name: Fallback title prefix for unnamed episodes.
            unread: When given, receives the provider and the failure of each season none answered for.
            listed_seasons: The seasons the provider lists. A video with no episode number is matched by its title:
                the season it states is fetched, and every listed one when it states none.

        Returns:
            Dict mapping ``(season, episode)`` to ``{"title", "still_path"}``.
            Empty when every provider's catalog lacks the requested seasons.
        """
        dir_seasons = {
            s for d in show_dir.iterdir() if d.is_dir() and (s := season_number_from_dir(d.name)) is not None
        }
        # Union with the seasons of every video file below the show folder, release
        # subfolders included: a season pack merged beside an existing ``Saison NN/``
        # (a show split across two torrent folders) carries a season no folder names
        # yet. Fetching only the folders' seasons left it out of the episode map, and
        # the file was then mistaken for a phantom season. This is also the bootstrap
        # for a fresh torrent layout with no ``Saison NN/`` at all, so the API episode
        # map can still be built instead of the rescrape silently bailing out.
        season_nums = sorted(dir_seasons | _local_show_seasons(show_dir))
        # Season-pack bootstrap: a whole-season single file (e.g. Integrale.S01)
        # carries a season token but no episode, so neither discovery above sees
        # it. When season-pack handling is enabled, discover seasons from the
        # season-only token so the provider episode map — gate 4 of
        # ``_try_season_pack_match`` — can actually be built for this show.
        if not season_nums and self.config is not None and self.config.metadata.season_pack_policy.enabled:
            season_nums = sorted(
                {
                    s
                    for f in show_dir.rglob("*")
                    if f.is_file()
                    and f.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS
                    and not is_sample_path(show_dir, f)
                    and (s := _file_season(f.name)) is not None
                    and s > 0
                }
            )
        if listed_seasons:
            for video in show_dir.rglob("*"):
                if (
                    video.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS
                    and video.is_file()
                    and not is_sample_path(show_dir, video)
                    and not is_extras_path(show_dir, video)
                    and first_episode(video.name)[1] is None
                ):
                    season_nums = sorted(set(season_nums) | (stated_seasons(video) or set(listed_seasons)))
        if not season_nums:
            return {}

        # Derive the TVDB id when the show was matched via TVDB. TMDB-matched
        # shows currently leave ``tvdb_id`` unresolved (would require a
        # cross-reference fetch); the priority loop handles that gracefully by
        # skipping providers whose id is missing.
        tvdb_id = match.api_id if match.source == "tvdb" else None

        # Provider lock contract (DESIGN scraping.md §Episode Provider Lock).
        # When ``lock_to_series_provider`` is true (default), episodes are
        # fetched ONLY from the provider that matched the series. We neutralize
        # the other provider's id so ``_ordered_episode_providers`` won't
        # build a fallback candidate for it. Pinned by
        # ``TestEpisodeProviderLockContract`` in
        # tests/integration/test_design_scraper.py.
        lock_engaged = self.config is not None and self.config.metadata.episode_scraping_policy.lock_to_series_provider
        if lock_engaged:
            if match.source == "tvdb":
                if tmdb_id is not None:
                    log.info(
                        "provider_lock_engaged",
                        provider="tvdb",
                        show_id=match.api_id,
                        suppressed_provider="tmdb",
                        suppressed_id=tmdb_id,
                    )
                tmdb_id = None
            elif match.source == "tmdb":
                if tvdb_id is not None:
                    log.info(
                        "provider_lock_engaged",
                        provider="tmdb",
                        show_id=match.api_id,
                        suppressed_provider="tvdb",
                        suppressed_id=tvdb_id,
                    )
                tvdb_id = None

        providers = self._ordered_episode_providers(tvdb_id, tmdb_id, episode_default_name)
        if not providers:
            return {}

        api_episodes: dict[tuple[int, int], dict[str, Any]] = {}
        for s_num in season_nums:
            api_episodes.update(
                self._fetch_season_with_fallback(s_num, providers)
                if unread is None
                else self._fetch_season_with_fallback(s_num, providers, unread)
            )
        if tvdb_id is not None and self.config is not None and not self.dry_run:
            note_unread_titles(self.config.app_db_path, tvdb_id, api_episodes, show_dir)
        return api_episodes

    def _xref_enrichment(
        self,
        api_episodes: dict[tuple[int, int], dict[str, Any]],
        canonical_provider: str,
        tvdb_id: int | None,
        tmdb_id: int | None,
    ) -> None:
        """Backfill the per-episode IDs of the non-canonical provider in place.

        Thin delegate to
        :func:`personalscraper.scraper._xref.xref_enrichment` — see
        that function's docstring for the contract. The mixin wrapper
        exists so callers stay decoupled from the helper module
        location and so the TV/movie services can override the fetch
        callables (TVDB / TMDb seasons) without re-implementing the
        merge logic.
        """
        from personalscraper.scraper._xref import xref_enrichment as _xref  # noqa: PLC0415

        _xref(
            api_episodes,
            canonical_provider=canonical_provider,
            tvdb_fetcher=self._xref_fetch_tvdb_season,
            tmdb_fetcher=self._xref_fetch_tmdb_season,
            tvdb_id=tvdb_id,
            tmdb_id=tmdb_id,
        )

    def _xref_fetch_tmdb_season(self, tmdb_id: int, season: int) -> dict[int, dict[str, str]]:
        """Return ``{episode_number: external_ids}`` from a TMDb season fetch.

        Thin delegate to
        :func:`personalscraper.scraper.tv_service_episodes.xref_fetch_tmdb_season`.
        """
        from personalscraper.scraper.tv_service_episodes import xref_fetch_tmdb_season  # noqa: PLC0415

        return xref_fetch_tmdb_season(self._registry, tmdb_id, season)

    def _xref_fetch_tvdb_season(self, tvdb_id: int, season: int) -> dict[int, dict[str, str]]:
        """Return ``{episode_number: external_ids}`` from a TVDB season fetch.

        Thin delegate to
        :func:`personalscraper.scraper.tv_service_episodes.xref_fetch_tvdb_season`.
        """
        from personalscraper.scraper.tv_service_episodes import xref_fetch_tvdb_season  # noqa: PLC0415

        return xref_fetch_tvdb_season(self._registry, tvdb_id, season)

    def _ordered_episode_providers(
        self,
        tvdb_id: int | None,
        tmdb_id: int | None,
        episode_default_name: str,
    ) -> list[tuple[str, Callable[[int], list[tuple[int, dict[str, Any]]]]]]:
        """Build the per-season fetch list, ordered by ``episode_scraping`` priority.

        Thin delegate to
        :func:`personalscraper.scraper.tv_service_episodes.ordered_episode_providers`.
        """
        from personalscraper.scraper.tv_service_episodes import ordered_episode_providers  # noqa: PLC0415

        priority: dict[str, int] = self.config.metadata.priorities.episode_scraping if self.config is not None else {}
        return ordered_episode_providers(self._registry, priority, tvdb_id, tmdb_id, episode_default_name)

    def _fetch_season_with_fallback(
        self,
        season: int,
        providers: list[tuple[str, Callable[[int], list[tuple[int, dict[str, Any]]]]]],
        unread: list[tuple[str, Exception]] | None = None,
    ) -> dict[tuple[int, int], dict[str, Any]]:
        """Iterate providers in priority order, return the first non-empty result.

        Thin delegate to
        :func:`personalscraper.scraper.tv_service_episodes.fetch_season_with_fallback`.
        """
        from personalscraper.scraper.tv_service_episodes import fetch_season_with_fallback  # noqa: PLC0415

        return fetch_season_with_fallback(season, providers, unread)

    def _match_seasons(
        self,
        video_files: list[Path],
        api_episodes: dict[tuple[int, int], dict[str, Any]],
        show_dir: Path,
        show_data: dict[str, Any],
        episode_default_name: str,
        reasons: list[StepReason] | None = None,
        titled_for_another: Collection[Path] = (),
    ) -> tuple[int, list[str]]:
        """Match local video files to API episodes and organise into season dirs.

        Uses ``match_episode_files`` to pair local files with API episode data,
        then creates the necessary season directories and renames episodes into
        place. Only seasons that will actually receive a file are created.

        Args:
            video_files: Sorted list of video file paths in the show directory.
            api_episodes: Dict from ``_build_episode_map()``.
            show_dir: Path to the TV show directory.
            show_data: Full show data dict (for NFO generation).
            episode_default_name: Fallback title prefix for unnamed episodes.
            reasons: Receives the code of each warning, in order.
            titled_for_another: The videos whose title is the one of the medium the folder was first taken for.

        Returns:
            Tuple of (count of episodes renamed, warnings): the NFO write failures,
            then one line per episode left in place because its destination already
            exists and a closing line counting them.
        """
        # Pass the unmatched-episode policy through to ``match_episode_files``.
        # Default contract (``allow_synthetic_rename_on_unmatched=False``)
        # excludes files with no API record from the result so they stay at
        # the show-folder root with their raw filename — the user can
        # intervene manually. Set to ``True`` to restore the legacy synthetic
        # "Episode N" rename + Saison NN/ placement.
        # Pinned by ``TestUnmatchedEpisodeNoRenameContract`` in
        # tests/integration/test_design_scraper.py.
        allow_synthetic_rename = (
            self.config is None or self.config.metadata.episode_scraping_policy.allow_synthetic_rename_on_unmatched
        )
        # Season-pack markers (whole-season single-file handling). ``None``
        # disables the path entirely (byte-identical pre-existing behavior).
        season_pack_markers: list[str] | None = None
        if self.config is not None and self.config.metadata.season_pack_policy.enabled:
            season_pack_markers = self.config.metadata.season_pack_policy.markers
        coverage_unknown: list[Path] = []
        diverging: list[Path] = []
        pieces: dict[Path, StepReason] = {}
        show_titles = [
            re.sub(r"\s*\(\d{4}\)$", "", show_dir.name),
            show_dir.name,
            *(str(show_data[key]) for key in ("name", "original_name") if show_data.get(key)),
        ]
        matched = match_episode_files(
            video_files,
            api_episodes,
            episode_default_name=episode_default_name,
            allow_synthetic_rename=allow_synthetic_rename,
            season_pack_markers=season_pack_markers,
            provider_seasons=_provider_season_numbers(show_data),
            coverage_unknown=coverage_unknown,
            titled_for_another=titled_for_another,
            pieces=pieces,
            show_titles=show_titles,
            diverging=diverging,
        )
        reasons = [] if reasons is None else reasons
        unknown_warnings: list[str] = []
        if coverage_unknown:
            # A name whose coverage is unknown keeps it: renamed, it would name its first episode alone and
            # a later single copy of that episode would replace the file.
            unknown = [video.name for video in coverage_unknown]
            unknown_warnings.append(f"Episodes kept under their name, coverage unknown: {', '.join(unknown)}")
            reasons.append(StepReason(StepReasonCode.SCRAPE_EPISODE_COVERAGE_UNKNOWN, {"files": unknown}))
            log.warning("show_episodes_coverage_unknown", show=show_dir.name, files=unknown)
        reasons.extend(pieces.values())
        if diverging:
            differing = [video.name for video in diverging]
            reasons.append(StepReason(StepReasonCode.SCRAPE_EPISODE_TITLE_DIFFERS, {"files": differing}))
            log.warning("show_episodes_title_differs", show=show_dir.name, files=differing)
        if not matched:
            return 0, unknown_warnings
        needed_seasons = sorted({info["season"] for info in matched.values()})
        ep_list = [{"season_number": s, "episode_number": 0} for s in needed_seasons]
        create_season_dirs(show_dir, ep_list, self.patterns, self.dry_run)
        collisions: list[tuple[Path, Path]] = []
        total = rename_episodes(
            matched,
            show_dir,
            self.patterns,
            self.dry_run,
            skipped=collisions,
            remove_sibling=self._written.remover(self._journal, actor="scrape", detail=LEFT_BY_A_RENAME),
        )
        warnings = unknown_warnings + self._generate_episode_nfos(matched, show_dir, show_data, reasons=reasons)
        warnings.extend(_collision_warnings(collisions, show_dir))
        reasons.extend(_collision_reasons(collisions, show_dir))
        # R-8: a file left unrenamed (an unmatched episode, a phantom season under the setting off) is said
        # even when other episodes were renamed; with none renamed the caller lists them all.
        said = {*matched, *coverage_unknown, *pieces}
        loose = [video.name for video in video_files if video not in said]
        if total and loose:
            reasons.append(StepReason(StepReasonCode.SCRAPE_EPISODES_UNMATCHED, {"files": loose}))
            log.warning("show_episodes_left_unrenamed", show=show_dir.name, files=loose)
        return total, warnings
