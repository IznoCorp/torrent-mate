"""Extracted scraper service module."""

from __future__ import annotations

import re
import unicodedata
from itertools import zip_longest
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from guessit.api import GuessitException

from personalscraper.api._contracts import MediaType
from personalscraper.api.metadata._base import MediaDetails
from personalscraper.api.metadata._contracts import KeywordProvider
from personalscraper.api.metadata.registry import ProviderMatch, RegistryProviderName
from personalscraper.logger import get_logger
from personalscraper.reports.reasons import StepReason, StepReasonCode
from personalscraper.scraper.series_category import NO_GENRE, GenreAnswer, answer_of, resolve_series_category

if TYPE_CHECKING:
    from personalscraper.api.metadata.registry import ProviderRegistry
    from personalscraper.api.metadata.tmdb import TMDBClient
    from personalscraper.api.metadata.tvdb import TVDBClient
    from personalscraper.conf.models.config import Config
    from personalscraper.scraper._shared import ScrapeResult
    from personalscraper.scraper.keywords_cache import KeywordsCache


def _media_details_to_classifier_dict(details: MediaDetails) -> dict[str, Any]:
    """Adapt typed MediaDetails into the legacy dict shape the classifier expects.

    Phase 27 transitional shim: ``_classify_item`` and ``_resolve_title`` still
    consume the raw provider-style dict (``{"title", "original_title",
    "genres": [{"id", "name"}], "origin_country": [...], ...}``) so that
    downstream consumers (NFO generator, artwork downloader) that have not
    yet been migrated keep their dict-based signatures unchanged. As soon as
    a consumer is migrated to MediaDetails, it should bypass this adapter.

    Args:
        details: Typed metadata payload from a provider client.

    Returns:
        Dict whose keys match the historical TMDB-flavoured shape used by
        every classifier path. ``name`` aliases ``title`` and
        ``original_name`` aliases ``original_title`` so TV-style lookups
        keep working.
    """
    # TVDB's ids stand apart: read as TMDB's, its « Children » (16) would be an animation.
    by_tvdb = details.provider == "tvdb"
    ids = [] if by_tvdb else details.genre_ids
    apart = {"tvdb_genre_ids": list(details.genre_ids)} if by_tvdb else {}
    return {
        **apart,
        "title": details.title,
        "name": details.title,
        "original_title": details.original_title,
        "original_name": details.original_title,
        "genres": [
            {"id": gid, "name": gname}
            for gid, gname in zip_longest(ids, details.genres, fillvalue=None)
            if gid is not None or gname
        ],
        "origin_country": list(details.origin_countries) or list(details.production_countries),
        "production_countries": [{"iso_3166_1": c} for c in details.production_countries],
    }


def _coerce_to_classifier_dict(data: MediaDetails | dict[str, Any]) -> dict[str, Any]:
    """Return ``data`` as a classifier-readable dict.

    Accepts either the typed model emitted by api-unify clients or the
    legacy raw-dict shape some test fixtures still pass.
    """
    if isinstance(data, MediaDetails):
        return _media_details_to_classifier_dict(data)
    return data


log = get_logger("scraper")

_FOLDER_PATTERN = re.compile(r"^(.+?)\s*\((\d{4})\)\s*$")
_SXXEXX_RE = re.compile(r"S(\d+)E(\d+)", re.IGNORECASE)
_EPISODE_STRICT_RE = re.compile(r"^S\d{2}E\d{2}(?:-E\d{2,})? - .+\.\w+$")
_EPISODE_FALLBACK_RE = re.compile(r"^S\d{2}E0*(\d+) - Episode 0*\1\.\w+$", re.IGNORECASE)

# Matches folder titles that are pure season or season+episode tokens with
# no show name — e.g. " S03", "S3", "S01E01". These trigger the episode-
# filename fallback in tv_service so the real show title can be recovered.
# Anchored with optional surrounding whitespace; must NOT match legit titles
# like "S.W.A.T.", "Sense8", "S Club 7", "S-Town" (verified in tests).
_DEGENERATE_TITLE_RE = re.compile(r"^\s*S\d+(E\d+)?\s*$", re.IGNORECASE)


def is_degenerate_title(title: str) -> bool:
    r"""Return True when ``title`` is empty, whitespace-only, or a bare season/episode token.

    A degenerate title is one that is either empty/whitespace, or matches
    ``^\s*S\d+(E\d+)?\s*$`` — for example `` S03``, ``S3``, ``S01E01``.
    Such titles arise when the sort step could not parse the torrent name
    (e.g. a torrent named ``Saison 3`` with no show title), leaving only
    the season token in the folder name.  An empty title arises when
    ``_parse_folder_name`` returns a blank string from a degenerate input.

    Legit titles that start with ``S`` followed by digits but are NOT season
    tokens — ``S.W.A.T.``, ``Sense8``, ``S Club 7``, ``S-Town``, ``S4C`` —
    do not match this pattern and correctly return False.

    Args:
        title: Show title as parsed from the staging folder name.

    Returns:
        True if the title is empty/whitespace or a degenerate season/episode token.
    """
    # Empty or whitespace-only titles are always degenerate (DESIGN: "empty OR season token").
    if not title.strip():
        return True
    return bool(_DEGENERATE_TITLE_RE.match(title))


def _parse_folder_name(name: str) -> tuple[str, int | None]:
    """Parse a media folder name into title and year.

    First tries the clean "Title (Year)" format. If that fails,
    uses NameCleaner (guessit) to extract title and year from raw
    release names like "Movie.Title.2024.1080p.BluRay.x264-GROUP".
    This allows the scraper to handle files deposited directly into
    category folders without going through the sort step.

    Args:
        name: Folder name — either clean or raw release format.

    Returns:
        Tuple of (title, year). Year is None if not found.
    """
    # Try clean format first: "Title (Year)"
    m = _FOLDER_PATTERN.match(name)
    if m:
        return unicodedata.normalize("NFC", m.group(1).strip()), int(m.group(2))

    # Fall back to guessit for raw release names
    try:
        from personalscraper.sorter.cleaner import NameCleaner, names_a_release

        cleaner = NameCleaner()
        title = cleaner.clean(name)
        year = cleaner.extract_year(name)
        if year is None and not names_a_release(name):
            # The sorter's own folder: read again, « Les 4400 » became the season 44 of « Les ».
            return unicodedata.normalize("NFC", name.strip()), None
        if title and title != name:
            log.info("folder_name_cleaned", raw=name, title=title, year=year)
            return title, year
    except ImportError:
        log.warning("folder_name_cleaner_unavailable", name=name)
    except (ValueError, AttributeError, TypeError, GuessitException) as exc:
        log.warning("folder_name_clean_failed", name=name, error=str(exc), exc_info=True)

    return name.strip(), None


class ClassifierMixin:
    """Classification and title helper methods for Scraper."""

    config: Config | None
    _needs_keywords: bool
    _keywords_cache: KeywordsCache | None
    _prefer_local_title: bool
    _registry: ProviderRegistry

    def _classify_item(
        self,
        media_type: MediaType,
        path: Path,
        title: str,
        api_data: MediaDetails | dict[str, Any],
        tmdb_id: int | None,
        nfo_path: Path | None = None,
        own_sheet: bool = False,
        result: ScrapeResult | None = None,
    ) -> str | None:
        """Classify a media item using the classifier pipeline.

        Fetches TMDB keywords first (using cache) when any category_rule uses
        ``tmdb_keyword``, then delegates to ``classifier.classify()``. A series is judged by
        :func:`~personalscraper.scraper.series_category.resolve_series_category`, which asks the
        other provider when the genres of the one that matched do not settle its category.

        Returns ``None`` when no config is set (legacy mode — classification
        is skipped) or when ``classify()`` returns ``None`` (unreachable in
        practice since defaults are always configured).

        Args:
            media_type: ``"movie"`` or ``"tv"`` (TMDB API convention).
            path: Source path of the media item.
            title: Resolved media title string.
            api_data: Either a typed ``MediaDetails`` (from api-unify clients)
                or a raw provider-shaped dict (legacy callers / test fixtures).
                The two are reconciled internally via
                :func:`_coerce_to_classifier_dict`.
            tmdb_id: TMDB numeric ID (used for /keywords fetch).
            nfo_path: Optional path to an existing NFO for priority-1 override.
            own_sheet: That NFO is the application's own, untouched since: its category is what an
                earlier scrape found, not a person's choice. A series is then classified again, and
                the sheet speaks only when no provider names a genre.
            result: The scrape's result, told when a series takes the default category for want of
                any genre.

        Returns:
            category_id string, or ``None`` if classification was skipped or
            produced no result.
        """
        if self.config is None:
            return None

        # Fetch TMDB keywords (via cache) only when needed
        tmdb_keywords: list[str] = []
        if self._needs_keywords and tmdb_id is not None and self._keywords_cache is not None:
            cached = self._keywords_cache.get(tmdb_id, media_type)
            if cached is not None:
                tmdb_keywords = cached
            else:
                match = ProviderMatch(
                    provider=RegistryProviderName("tmdb"),
                    id=str(tmdb_id),
                    media_type=media_type,
                )
                locked = self._registry.locked(KeywordProvider, match)  # type: ignore[type-abstract, type-var]
                if locked is None:
                    log.warning("classifier_keywords_unresolved", tmdb_id=tmdb_id, media_type=media_type)
                    fetched: list[str] = []
                else:
                    fetched = locked.provider.get_keywords(locked.bound_id, media_type)
                self._keywords_cache.set(tmdb_id, media_type, fetched)
                tmdb_keywords = fetched

        # api-unify: api_data may arrive as a typed MediaDetails. Coerce to
        # the legacy dict shape so the rest of this method keeps using the
        # historical key access pattern. Once NFO + artwork consumers are
        # migrated to MediaDetails too, this shim can move further upstream.
        data = _coerce_to_classifier_dict(api_data)

        answer = answer_of(data)

        from personalscraper.scraper import scraper as scraper_api  # noqa: PLC0415

        config = self.config

        def classify(said: GenreAnswer, sheet: Path | None) -> tuple[str | None, str]:
            """Classify the item on one provider's answer.

            Args:
                said: The answer.
                sheet: The NFO whose category is an override, if any.

            Returns:
                The category and why.
            """
            return scraper_api._classifier.classify(
                config,
                media_type=media_type,
                path=path,
                title=title,
                tmdb_keywords=tmdb_keywords or None,
                nfo_path=sheet,
                **said.arguments(),
            )

        if media_type != MediaType.TV:
            category_id, reason = classify(answer, nfo_path)
        else:
            category_id, reason = resolve_series_category(
                config,
                answer,
                lambda said: classify(said, None if own_sheet else nfo_path),
                lambda: self._ask_other_provider(answer.provider, data, tmdb_id),
            )
            if reason == NO_GENRE and own_sheet:
                category_id, held = classify(answer, nfo_path)
                reason = held if held == "nfo_override" else NO_GENRE

        if category_id is None:
            log.warning("classify_no_category", title=title, media_type=media_type, reason=reason)
            return None

        log.debug("classify_result", title=title, category_id=category_id, reason=reason)
        if reason == NO_GENRE:
            folder = config.category(category_id).folder_name
            log.warning("classify_defaulted_no_genre", title=title, category_id=category_id)
            if result is not None:
                result.reasons.append(StepReason(StepReasonCode.SCRAPE_CATEGORY_DEFAULTED, {"folder": folder}))
        return category_id

    def _ask_other_provider(self, asked: str, data: dict[str, Any], tmdb_id: int | None) -> GenreAnswer | None:
        """Ask the provider that did not match a series for its genres.

        Args:
            asked: The provider that matched it, ``"tvdb"`` or ``"tmdb"``.
            data: The show's data; a TVDB show's ``external_ids`` name it at TMDB.
            tmdb_id: Its TMDB id, when known.

        Returns:
            What the other provider says; ``None`` when it holds no such series, or does not answer.
        """
        try:
            if asked == "tmdb":
                if not tmdb_id:
                    return None
                # Asked of TMDB by itself: its details drop the TVDB id, which it serves as a number.
                tvdb_id = int(cast("TMDBClient", self._registry.get("tmdb")).get_external_ids(tmdb_id).get("tvdb", 0))
                if not tvdb_id:
                    return None
                details: object = cast("TVDBClient", self._registry.get("tvdb")).get_series(tvdb_id)
            else:
                tmdb = cast("TMDBClient", self._registry.get("tmdb"))
                imdb_id = str((data.get("external_ids") or {}).get("imdb_id") or "")
                if not tmdb_id and imdb_id:
                    tmdb_id = tmdb.find_ids_by_imdb(imdb_id).get("tv")
                if not tmdb_id:
                    return None
                details = tmdb.get_tv(tmdb_id)
        except Exception as exc:  # noqa: BLE001 — a second opinion: without it the first one stands
            log.warning("classify_other_provider_failed", asked=asked, error_type=type(exc).__name__)
            return None
        return answer_of(_media_details_to_classifier_dict(details)) if isinstance(details, MediaDetails) else None

    def _resolve_title(
        self,
        match_title: str,
        api_data: MediaDetails | dict[str, Any],
        media_type: str,
    ) -> str:
        """Pick the best title for folder renaming.

        When config.scraper.prefer_local_title is True and the API data
        contains a local (FR) title, uses it. Falls back to match_title
        if the local title is empty or identical to the original title.

        Args:
            match_title: Title from the match result (API default).
            api_data: Either a typed ``MediaDetails`` (from api-unify
                clients) or a raw provider-shaped dict (legacy callers /
                test fixtures).
            media_type: "movie" or "tvshow".

        Returns:
            Best title string for folder naming.
        """
        if not self._prefer_local_title:
            return match_title

        data = _coerce_to_classifier_dict(api_data)

        # TMDB movies use "title", TV shows use "name". The classifier-dict
        # shape exposes both fields (``name`` aliases ``title`` after
        # coercion) so either lookup hits the localised value.
        key = "title" if media_type == "movie" else "name"
        local_title = data.get(key, "")

        if not local_title:
            log.debug("title_no_local", match_title=match_title)
            return match_title

        # If local title is the same as original_title, it means
        # there's no translation — use match_title instead.
        original = data.get("original_title" if media_type == "movie" else "original_name", "")
        if local_title == original and local_title != match_title:
            log.debug("title_no_translation", local_title=local_title, match_title=match_title)
            return match_title

        return str(local_title)

    @staticmethod
    def _strip_trailing_year(title: str) -> str:
        """Remove a trailing (YYYY) suffix from a title.

        API sources (TVDB especially) include the year in the title as
        disambiguation (e.g. "Invincible (2021)"). Since callers always
        append the year separately via NamingPatterns, the trailing year
        must be stripped to avoid duplication like "Invincible (2021) (2021)".

        Args:
            title: Title that may contain a trailing year.

        Returns:
            Title with trailing (YYYY) removed, if present.
        """
        return re.sub(r"\s*\(\d{4}\)\s*$", "", title)
