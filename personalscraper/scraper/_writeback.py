"""Shared scraper write-back helpers — canonical-family artwork recovery.

Home of the ONE artwork-recovery helper (:func:`recover_artwork`) folded out of
the two hand-synchronised, TMDB-hardwired copies that used to live in
:mod:`personalscraper.scraper.existing_validator`
(``_recover_movie_artwork`` / ``_recover_tvshow_artwork``, SCRAPER-09).

Cohesion rationale (P4.4): this is a *provider-dispatch + download* concern —
resolve the item's canonical family from its NFO ids, refetch from that family
and re-pull the missing images. That is a different axis from the filesystem
move mechanics in :mod:`personalscraper.scraper.rename_service` (which owns
``apply_canonical_dir_rename`` / ``_merge_dirs`` / ``_rename_dir_case_safe``),
so it earns its own module rather than being wedged into the rename service.

Provider-separation invariant (unchanged, only the *dispatch* is fixed): the
canonical family is TVDB-primary for TV shows when a TVDB id is present, TMDB
otherwise — movies are always TMDB-canonical (IMDB is info-only). The refetch
goes through the shared :func:`personalscraper.scraper._tvdb_convert.fetch_show_data`
kernel so the TVDB-primary / TMDB-fallback discipline lives in ONE place.

F7 fix: a TVDB-only show (NFO carrying a ``tvdb`` id but no ``tmdb`` id) now
recovers its artwork from TVDB instead of silently short-circuiting on the
missing TMDB id.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any, cast

from personalscraper.core.media_types import VIDEO_EXTENSIONS
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import SEASON_DIR_RE
from personalscraper.nfo_utils import extract_nfo_metadata, parse_title_year, read_nfo_roots
from personalscraper.reports.reasons import StepReason, StepReasonCode
from personalscraper.scraper._shared import refuse_former_left
from personalscraper.scraper.episode_manager import bears_title
from personalscraper.scraper.image_sources import UNREAD_DETAILS
from personalscraper.written_files import sheets_aside

if TYPE_CHECKING:
    from pathlib import Path

    from personalscraper.api.metadata._contracts import MovieDetailsProvider
    from personalscraper.api.metadata.registry import ProviderRegistry
    from personalscraper.api.metadata.tmdb import TMDBClient
    from personalscraper.core.destruction_port import DestructionPort
    from personalscraper.former_files import FormerAside
    from personalscraper.naming_patterns import NamingPatterns
    from personalscraper.scraper._shared import ScrapeResult
    from personalscraper.scraper.artwork import ArtworkDownloader
    from personalscraper.written_files import WrittenFiles

log = get_logger("scraper")

# Languages for the TVDB → show_data conversion during recovery. Mirrors the
# sibling repair path (``existing_validator._repair_artwork``); the value only
# affects the show name/overview in the converted payload — image selection is
# driven by the downloader's own language priority, so recovery is insensitive
# to it in practice.
_RECOVERY_PREFERRED_LANGUAGE = "fr-FR"
_RECOVERY_FALLBACK_LANGUAGE = "en-US"


def _coerce_id(raw: str | int | None) -> int | None:
    """Coerce an NFO id (string as parsed by ``extract_nfo_metadata``) to int.

    Args:
        raw: The raw id value (``str`` / ``int`` / ``None``).

    Returns:
        The id as ``int``, or ``None`` when absent or non-numeric.
    """
    if raw is None or raw == "":
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def names_no_other(nfo_path: Path, provider: str, provider_id: int) -> bool:
    """Whether a sheet in place may speak for the medium matched: it is there and names no other one.

    The category a person wrote in a sheet is kept through a re-scrape; the one of the medium a folder was first
    taken for is not the new one's.

    Args:
        nfo_path: The sheet.
        provider: The provider matched.
        provider_id: Its id of the medium.

    Returns:
        ``False`` without a sheet, or when it names another id of that provider.
    """
    if not nfo_path.exists():
        return False
    named = _coerce_id(extract_nfo_metadata(nfo_path).get(f"{provider}_id"))
    return named is None or named == provider_id


def remove_former_medium(written: WrittenFiles, folder: Path, journal: DestructionPort, result: ScrapeResult) -> bool:
    """Remove what the application wrote in a folder for the medium it was first taken for, its new sheet written.

    Args:
        written: The record of what the application wrote.
        folder: The media folder.
        journal: The destructive journal.
        result: The scrape's result, whose error says a file that could not go: relaunched, the scrape tries again.

    Returns:
        Whether nothing of the former medium the application knows as its own is left.
    """
    try:
        written.remove_former(folder, journal)
    except OSError as exc:
        result.error = f"The former medium's files could not be removed: {exc}"
        refuse_former_left(result, exc)
        result.action = "error"
        log.error("former_medium_not_removed", folder=str(folder), error=str(exc))
        return False
    return True


def titled_for_another(show_dir: Path, sheets: Iterable[Path]) -> frozenset[Path]:
    """The episodes of a show being corrected that bear the title the application gave them, of its former medium.

    A special keeps the words of its name when they are not the title listed. After a correction they may be the wrong
    show's title of that number, which nobody chose. ONLY THE SHEET BESIDE THE VIDEO PROVES IT: it identifies the
    episode at a provider, and says that very title. Without such a sheet the words may be a person's, and stay.

    Args:
        show_dir: The show's folder.
        sheets: The folders the sheets of its seasons are read in: its own, and the one its former files are kept in.

    Returns:
        Their videos.
    """
    found: set[Path] = set()
    roots = list(sheets)
    for season in show_dir.iterdir():
        if not SEASON_DIR_RE.match(season.name) or not season.is_dir():
            continue
        for video in season.iterdir():
            if video.suffix.lstrip(".").lower() not in VIDEO_EXTENSIONS:
                continue
            if any(_names_it(root / season.name / f"{video.stem}.nfo", video.name) for root in roots):
                found.add(video)
    return frozenset(found)


def _names_it(sheet: Path, video: str) -> bool:
    """Whether an episode's sheet, identified at a provider, says the title its video bears.

    Args:
        sheet: The sheet, there or not.
        video: The video's name.

    Returns:
        Whether it does; ``False`` for one that cannot be read: nothing is proven.
    """
    if not sheet.is_file():
        return False
    try:
        roots = read_nfo_roots(sheet)
    except (ET.ParseError, OSError) as exc:
        log.warning("former_episode_sheet_unread", path=str(sheet), error=str(exc))
        return False
    return any(
        bears_title(video, (root.findtext("title") or "").strip())
        and any((one.text or "").strip() for one in root.findall("uniqueid"))
        for root in roots
    )


def keep_former_apart(former: FormerAside | None, folder: Path, result: ScrapeResult) -> bool:
    """Move out of a folder being corrected what a person confirmed of its former medium, its new sheet to be written.

    Args:
        former: What moves them; ``None`` when nothing was confirmed.
        folder: The media folder, under its name of now.
        result: The scrape's result, whose error says a file that could not move: all of them are where they were.

    Returns:
        Whether the new sheet may be written.
    """
    if former is None:
        return True
    try:
        former.carry_out(folder)
    except OSError as exc:
        result.error = f"The former medium's files could not be kept apart: {exc}"
        refuse_former_left(result, exc)
        result.action = "error"
        log.error("former_files_not_kept_apart", folder=str(folder), error=str(exc))
        return False
    return True


#: What the destructive journal says of a sheet set aside while its show was searched again.
_ASIDE_DETAIL = "the former sheet of a show, written again since"


def remove_sheets_aside(written: WrittenFiles, show_dir: Path, journal: DestructionPort) -> None:
    """Remove the application's own sheets set aside while the show was searched again, its new sheet written.

    One a person wrote or edited stays beside the new one, and so does one that cannot be judged: nothing reads it.

    Args:
        written: The record of what the application wrote.
        show_dir: The show's folder.
        journal: The destructive journal.
    """
    for sheet in sheets_aside(show_dir):
        try:
            written.remove_own(sheet, journal, actor="scrape", detail=_ASIDE_DETAIL)
        except OSError as exc:
            log.warning("sheet_aside_kept", path=str(sheet), error=str(exc))


def recover_artwork(
    nfo_path: Path,
    media_dir: Path,
    result: ScrapeResult,
    *,
    kind: str,
    registry: ProviderRegistry,
    artwork: ArtworkDownloader,
    patterns: NamingPatterns,
) -> None:
    """Re-download missing artwork, resolving the provider from the canonical family.

    Reads the provider ids from the existing NFO **once** via
    :func:`~personalscraper.nfo_utils.extract_nfo_metadata`, resolves the item's
    canonical family (TVDB-primary for a TV show when a TVDB id is present, TMDB
    otherwise; movies are always TMDB-canonical), refetches from that family and
    downloads the missing images (already-present files are skipped by the
    downloader). On success, sets ``result.action = "artwork_recovered"`` and
    records the downloaded filenames.

    Fixes F7 (SCRAPER-09): a TVDB-only show previously never recovered artwork
    because the path read only the TMDB uniqueid and returned early.

    Args:
        nfo_path: Path to the existing, valid NFO file.
        media_dir: Path to the movie / show directory.
        result: :class:`ScrapeResult` to update with recovery info.
        kind: ``"movie"`` or ``"tvshow"``.
        registry: Provider registry (``get(name)`` resolves the family client).
        artwork: The artwork downloader.
        patterns: Naming patterns for the downloaded filenames.
    """
    # Broad catch: reading the provider (ApiError / CircuitOpenError / requests)
    # and downloading (OSError) span a mixed API+IO surface not worth
    # narrowing here — every failure is a non-fatal recovery warning.
    try:
        details = canonical_details(nfo_path, media_dir, kind=kind, registry=registry)
        obtain = artwork.download_movie_artwork if kind == "movie" else artwork.download_tvshow_artwork
        downloaded = obtain(details, media_dir, patterns, reasons=result.reasons)
        if downloaded:
            result.action = "artwork_recovered"
            result.artwork_downloaded = [p.name for p in downloaded]
            log.info("artwork_recovered", count=len(downloaded), directory=media_dir.name)
    except Exception as e:  # mixed API+IO path; see comment above
        log.warning("artwork_recovery_failed", directory=media_dir.name, exc_info=True, error=str(e))
        result.warnings.append(f"Artwork recovery failed: {e}")
        result.reasons.append(
            StepReason(StepReasonCode.SCRAPE_ARTWORK_RECOVERY_FAILED, {"errorClass": type(e).__name__})
        )


def canonical_details(nfo_path: Path, media_dir: Path, *, kind: str, registry: ProviderRegistry) -> dict[str, Any]:
    """Read again the details of a medium its own sheet identifies, from the provider that identified it.

    Args:
        nfo_path: Its sheet.
        media_dir: Its folder.
        kind: ``"movie"`` or ``"tvshow"``.
        registry: The providers.

    Returns:
        Its details, in the shape the images are chosen from; when no provider can be asked for them, what its sheet
        says alone (:data:`~personalscraper.scraper.image_sources.UNREAD_DETAILS`): the other providers may still know
        it, and what it lacks is said.

    Raises:
        Exception: The provider did not answer; each client raises its own classes.
    """
    # Lazy import (matches the codebase convention for scraper cross-imports and
    # keeps the registry error type off the module import graph).
    from personalscraper.api.metadata.registry._errors import UnknownProviderError  # noqa: PLC0415

    meta = extract_nfo_metadata(nfo_path)
    tmdb_id = _coerce_id(meta.get("tmdb_id"))
    tvdb_id = _coerce_id(meta.get("tvdb_id"))

    # Canonical family: TVDB-primary for TV when present, else TMDB. Movies never
    # take the TVDB branch — TMDB is the movie canonical source.
    imdb_id = meta.get("imdb_id")
    family = "tvdb" if kind == "tvshow" and tvdb_id is not None else "tmdb"
    api_id = tvdb_id if family == "tvdb" else tmdb_id
    try:
        provider = registry.get(family)
        if api_id is None and imdb_id:
            found = cast("TMDBClient", provider).find_ids_by_imdb(str(imdb_id))
            api_id = found.get("movie" if kind == "movie" else "tv")
    except UnknownProviderError:
        api_id = None
    if api_id is None:
        log.info("details_not_asked", family=family, directory=media_dir.name)
        title = parse_title_year(media_dir.name)[0]
        external = {"tvdb_id": tvdb_id, "imdb_id": imdb_id}
        return {UNREAD_DETAILS: True, "id": tmdb_id, "title": title, "name": title, "external_ids": external}

    if kind == "movie":
        from personalscraper.scraper._movie_convert import _coerce_to_movie_data  # noqa: PLC0415

        # Direct-dispatch cast: ``registry.get`` returns the ``Named`` protocol; the id was minted by TMDB, so the
        # details are read there again (chain fallback would silently switch the provider).
        movie = _coerce_to_movie_data(cast("MovieDetailsProvider", provider).get_movie(api_id))
        # A film's images bear its folder's title, whatever its provider now calls it: its video bears it too.
        return {**movie, "title": parse_title_year(media_dir.name)[0]}
    # The single TVDB-primary / TMDB-fallback kernel, through its module (never the bound name) so the
    # patch/observation point stays ``_tvdb_convert.fetch_show_data``.
    from personalscraper.scraper import _tvdb_convert  # noqa: PLC0415

    show, _tmdb_xref = _tvdb_convert.fetch_show_data(
        family,
        api_id,
        provider,
        preferred_language=_RECOVERY_PREFERRED_LANGUAGE,
        fallback_language=_RECOVERY_FALLBACK_LANGUAGE,
    )
    return show
