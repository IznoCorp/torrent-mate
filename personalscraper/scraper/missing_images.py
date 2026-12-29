"""One missing image of a filed medium, tried again.

A scrape says what it could not put in place, one reason an image: its ``part``, with the ``season`` and ``episode``
it is of (:class:`~personalscraper.reports.reasons.MissingPart`). Those three facts and the medium's folder are all
:func:`repair_missing_image` needs. It decides nothing of when: whoever keeps the schedule calls it.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from personalscraper.conf.sandbox_guard import assert_all_within_sandbox
from personalscraper.core.media_types import VIDEO_EXTENSIONS, is_trailer_filename
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import PATTERNS, SEASON_DIR_RE, season_number_from_dir
from personalscraper.nfo_utils import extract_nfo_metadata
from personalscraper.reports.reasons import MissingPart, ReasonParam, StepReason, StepReasonCode
from personalscraper.scraper._writeback import canonical_details
from personalscraper.scraper.artwork import ArtworkDownloader
from personalscraper.scraper.episode_manager import episode_name_span
from personalscraper.scraper.existing_validator_repair import _fetch_season_episodes, _fetch_season_episodes_tvdb
from personalscraper.written_files import WrittenFiles

if TYPE_CHECKING:
    from personalscraper.api.metadata.registry import ProviderRegistry
    from personalscraper.api.metadata.tmdb import TMDBClient
    from personalscraper.api.metadata.tvdb import TVDBClient
    from personalscraper.conf.models.config import Config

__all__ = ["repair_missing_image"]

log = get_logger("scraper.missing_images")


def repair_missing_image(
    folder: Path,
    part: MissingPart,
    *,
    config: Config,
    registry: ProviderRegistry,
    season: int | None = None,
    episode: int | None = None,
) -> StepReason | None:
    """Try once more to put one image of a filed medium in place.

    The medium's own provider is asked again, then the others of the settings, and an image of the video stands in
    when none has it. A real image in place is never touched; one that does not decode, or that stands in, is replaced.
    The index is told of what is written. The caller holds the folder's lock.

    Args:
        folder: The medium's folder, in the library or the staging.
        part: Which image: any part but ``EPISODE_NFO``.
        config: The configuration: the images' language, the stores.
        registry: The metadata providers.
        season: Its season, for a season's poster or an episode's image.
        episode: Its episode, for an episode's image.

    Returns:
        ``None`` once a real image is there; else why none is, with the same facts to try again with.

    Raises:
        ValueError: The part is no image, or lacks its season or episode.
        SandboxGuardError: In a sandbox, the folder is outside its own places.
    """
    needs = {MissingPart.SEASON_POSTER: (season,), MissingPart.EPISODE_IMAGE: (season, episode)}.get(part, ())
    if part is MissingPart.EPISODE_NFO or None in needs:
        raise ValueError(f"no image to repair: {part.value}, season {season}, episode {episode}")
    assert_all_within_sandbox(config, folder)
    artwork = ArtworkDownloader(
        artwork_language=config.scraper.artwork_language,
        db_path=config.indexer.db_path,
        written=WrittenFiles(config.app_db_path),
        registry=registry,
    )
    try:
        if part is MissingPart.EPISODE_IMAGE:
            assert season is not None and episode is not None  # checked above
            said = _repair_episode(folder, season, episode, artwork, registry)
        else:
            said = _repair_medium(folder, part, season, artwork, registry)
    except Exception as exc:  # noqa: BLE001 — a provider raises many classes: each is the reason it is still missing
        log.warning("missing_image_not_repaired", folder=folder.name, part=part.value, error=type(exc).__name__)
        said = [_still_missing(part, season, episode, "failed", type(exc).__name__)]
    return StepReason(said[0].code, {"name": folder.name, **said[0].params}) if said else None


def _still_missing(
    part: MissingPart, season: int | None, episode: int | None, cause: str, error_class: str | None = None
) -> StepReason:
    """Say an image is still missing.

    Args:
        part: Which.
        season: Its season, if any.
        episode: Its episode, if any.
        cause: Why.
        error_class: The class of what failed, if anything did.

    Returns:
        The reason.
    """
    facts: dict[str, ReasonParam] = {"part": part.value, "cause": cause}
    if season is not None:
        facts["season"] = season
    if episode is not None:
        facts["episode"] = episode
    if error_class is not None:
        facts["errorClass"] = error_class
    return StepReason(StepReasonCode.SCRAPE_IMAGE_MISSING, facts)


def _repair_medium(
    folder: Path, part: MissingPart, season: int | None, artwork: ArtworkDownloader, registry: ProviderRegistry
) -> list[StepReason]:
    """Put a poster, a landscape or a season's poster in place.

    Args:
        folder: The medium's folder.
        part: Which.
        season: The season of a season's poster.
        artwork: What writes the images.
        registry: The providers.

    Returns:
        Why it is still missing; empty once it is there.
    """
    from personalscraper.verify.checks.nfo import movie_nfo_of  # noqa: PLC0415 — verify imports the scraper

    said: list[StepReason] = []
    show = folder / PATTERNS.tvshow_nfo
    kind, sheet = ("tvshow", show) if show.is_file() else ("movie", movie_nfo_of(folder, PATTERNS))
    details = canonical_details(sheet, folder, kind=kind, registry=registry)
    if details is None:
        return [_still_missing(part, season, None, "none")]
    if kind == "movie":
        artwork.download_movie_artwork(details, folder, PATTERNS, reasons=said, only=part)
    else:
        artwork.download_tvshow_artwork(details, folder, PATTERNS, reasons=said, only=part, season=season)
    return said


def _repair_episode(
    folder: Path, season: int, episode: int, artwork: ArtworkDownloader, registry: ProviderRegistry
) -> list[StepReason]:
    """Put an episode's image in place, beside its file.

    Args:
        folder: The show's folder.
        season: The season.
        episode: The episode.
        artwork: What writes the images.
        registry: The providers.

    Returns:
        Why it is still missing; empty once it is there.
    """
    video = _episode_file(folder, season, episode)
    if video is None:
        return [_still_missing(MissingPart.EPISODE_IMAGE, season, episode, "gone")]
    named = extract_nfo_metadata(folder / PATTERNS.tvshow_nfo)
    listed: dict[tuple[int, int], dict[str, Any]] = {}
    if named["tvdb_id"]:
        listed = _fetch_season_episodes_tvdb(cast("TVDBClient", registry.get("tvdb")), int(named["tvdb_id"]), [season])
    elif named["tmdb_id"]:
        listed = _fetch_season_episodes(cast("TMDBClient", registry.get("tmdb")), int(named["tmdb_id"]), [season])
    address = listed.get((season, episode), {}).get("still_path", "")
    dest = video.with_name(f"{video.stem}-thumb.jpg")
    return artwork.download_episode_image(address, dest, video, season, episode)[1]


def _episode_file(folder: Path, season: int, episode: int) -> Path | None:
    """Find an episode's file in its season's folder.

    Args:
        folder: The show's folder.
        season: The season.
        episode: The episode.

    Returns:
        It; ``None`` when no file of the season names it.
    """
    for place in sorted(folder.iterdir()):
        if not place.is_dir() or not SEASON_DIR_RE.match(place.name) or season_number_from_dir(place.name) != season:
            continue
        for video in sorted(place.iterdir()):
            if video.suffix.lstrip(".").lower() not in VIDEO_EXTENSIONS or is_trailer_filename(video.name):
                continue
            span = episode_name_span(video.name)
            if span is not None and span[0] == season and span[1] <= episode <= (span[2] or span[1]):
                return video
    return None
