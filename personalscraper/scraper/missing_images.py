"""One missing image of a filed medium, tried again.

A scrape says what it could not put in place, one reason an image: its ``part``, with the ``season`` and ``episode``
it is of (:class:`~personalscraper.reports.reasons.MissingPart`). Those three facts and the medium's folder are all
:func:`repair_missing_image` needs. It decides nothing of when: whoever keeps the schedule calls it.
"""

from __future__ import annotations

from collections.abc import Callable, Hashable, Mapping
from contextlib import AbstractContextManager, nullcontext
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, cast

from personalscraper.api._contracts import MediaType
from personalscraper.api.metadata.registry._errors import UnknownProviderError
from personalscraper.conf.sandbox_guard import assert_all_within_sandbox
from personalscraper.core.image_file import ImageState
from personalscraper.episode_names import episode_span
from personalscraper.lock import FolderBusy
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import PATTERNS
from personalscraper.nfo_utils import extract_nfo_metadata
from personalscraper.reports.reasons import MissingPart, ReasonParam, StepReason, StepReasonCode
from personalscraper.scraper._shared import unwritten_cause
from personalscraper.scraper._writeback import canonical_details
from personalscraper.scraper.artwork import ArtworkDownloader
from personalscraper.scraper.episode_manager import own_special_title
from personalscraper.scraper.existing_validator_repair import _fetch_season_episodes, _fetch_season_episodes_tvdb
from personalscraper.scraper.held_images import episode_file, held_state, without_part
from personalscraper.written_files import WrittenFiles

if TYPE_CHECKING:
    from personalscraper.api.metadata.registry import ProviderRegistry
    from personalscraper.api.metadata.tmdb import TMDBClient
    from personalscraper.api.metadata.tvdb import TVDBClient
    from personalscraper.conf.models.config import Config
    from personalscraper.core.destruction_port import DestructionPort

__all__ = ["TITLE_UNREAD", "NotFiledYet", "ProvidersAsked", "repair_missing_image", "repair_poster_language"]

#: The class a reason bears when a special may be the one listed, but its title was not read in the reader's language.
TITLE_UNREAD: Final = "TitleUnread"

log = get_logger("scraper.missing_images")


class ProvidersAsked:
    """What the providers said of one medium, kept while several of its images are repaired: each is asked once."""

    def __init__(self) -> None:
        """Nothing is asked yet."""
        self._said: dict[Hashable, Any] = {}

    def once(self, what: Hashable, ask: Callable[[], Any]) -> Any:
        """Ask, or give again what was said, a failure included.

        Args:
            what: Names the question.
            ask: Asks it.

        Returns:
            The answer.

        Raises:
            Exception: What the question raised, the first time or again.
        """
        if what not in self._said:
            try:
                self._said[what] = ask()
            except Exception as exc:  # noqa: BLE001 — a provider raises many classes: each is its answer, given again
                self._said[what] = exc
        said = self._said[what]
        if isinstance(said, Exception):
            raise said
        return said


class NotFiledYet(FolderBusy):
    """What was noted of a medium is not in its folder yet: its filing is waited for."""


def repair_poster_language(
    folder: Path,
    noted: Mapping[str, tuple[str, int | None]],
    *,
    config: Config,
    registry: ProviderRegistry,
    journal: DestructionPort | None,
    holding: Callable[[], AbstractContextManager[None]] = nullcontext,
) -> tuple[list[Path], dict[str, tuple[str, int | None]]]:
    """Give a filed medium the posters in its own language it was filed without, a provider being down.

    Args:
        folder: The medium's folder.
        noted: The posters the filing noted (:meth:`ArtworkDownloader.give_own_language`).
        config: The configuration: the images' language, the stores.
        registry: The metadata providers.
        journal: The destructive journal, which records each poster written over.
        holding: Takes the folder for a write.

    Returns:
        The posters replaced, and those still to be asked for.

    Raises:
        SandboxGuardError: In a sandbox, the folder is outside its own places.
        FolderBusy: ``holding`` could not take the folder.
        NotFiledYet: None of the posters is filed yet: the scrape noted them before.
        OSError: The disk or the journal refused: what was there stays.
        Exception: The medium's own provider did not answer; each client raises its own classes.
    """
    from personalscraper.verify.checks.nfo import movie_nfo_of  # noqa: PLC0415 — verify imports the scraper

    assert_all_within_sandbox(config, folder)
    show = folder / PATTERNS.tvshow_nfo
    kind, sheet, media_type = (
        ("tvshow", show, MediaType.TV) if show.is_file() else ("movie", movie_nfo_of(folder, PATTERNS), MediaType.MOVIE)
    )
    artwork = ArtworkDownloader(
        artwork_language=config.scraper.artwork_language,
        db_path=config.indexer.db_path,
        written=WrittenFiles(config.app_db_path),
        registry=registry,
        journal=journal,
        holding=holding,
    )
    there, waiting = artwork.noted_posters(folder, noted)
    if waiting and not there:
        raise NotFiledYet("the posters noted are not filed yet")
    if not there:
        return [], {}
    return artwork.give_own_language(
        canonical_details(sheet, folder, kind=kind, registry=registry), media_type, folder, noted
    )


def repair_missing_image(
    folder: Path,
    part: MissingPart,
    *,
    config: Config,
    registry: ProviderRegistry,
    journal: DestructionPort | None,
    season: int | None = None,
    episode: int | None = None,
    asked: ProvidersAsked | None = None,
    holding: Callable[[], AbstractContextManager[None]] = nullcontext,
) -> StepReason | None:
    """Try once more to put one image of a filed medium in place.

    The medium's own provider is asked again, then the others of the settings, and an image of the video stands in
    when none has it. A real image in place is never touched; one that does not decode, or that stands in, is replaced.
    The index is told of what is written. The caller holds the folder's lock, or ``holding`` takes it for the one write:
    the providers are asked, and the video read, without it.

    Args:
        folder: The medium's folder, in the library or the staging.
        part: Which image: any part but ``EPISODE_NFO``.
        config: The configuration: the images' language, the stores.
        registry: The metadata providers.
        journal: The destructive journal, which records an image written over; without one, none is written over.
        season: Its season, for a season's poster or an episode's image.
        episode: Its episode, for an episode's image.
        asked: What the providers said for the medium's other images, repaired in the same try.
        holding: Takes the folder for a write.

    Returns:
        ``None`` once a real image is there, read again on the disk; else why none is, with the same facts to try
        again with.

    Raises:
        ValueError: The part is no image, or lacks its season or episode.
        SandboxGuardError: In a sandbox, the folder is outside its own places.
        FolderBusy: ``holding`` could not take the folder: nothing was written.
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
        journal=journal,
        holding=holding,
    )
    asked = asked or ProvidersAsked()
    try:
        if held_state(folder, part, season, episode) is None:
            # That season, or that episode, is not in the folder any more: nothing was looked for.
            return _named(folder, _still_missing(part, season, episode, "gone"))
        if part is MissingPart.EPISODE_IMAGE:
            assert season is not None and episode is not None  # checked above
            said = _repair_episode(folder, season, episode, artwork, registry, asked)
        else:
            said = _repair_medium(folder, part, season, artwork, registry, asked)
        if not said and (state := held_state(folder, part, season, episode, decode=True)) is not ImageState.REAL:
            said = [_still_missing(part, season, episode, "gone" if state is None else "failed")]
            if state is ImageState.UNREAD:
                said = [StepReason(StepReasonCode.SCRAPE_IMAGE_UNREAD, _facts(part, season, episode))]
    except FolderBusy:
        raise
    except OSError as exc:
        log.warning("missing_image_folder_unread", folder=folder.name, part=part.value, error=str(exc))
        said = [_still_missing(part, season, episode, unwritten_cause(exc), type(exc).__name__)]
    except Exception as exc:  # noqa: BLE001 — a provider raises many classes: each is the reason it is still missing
        log.warning("missing_image_not_repaired", folder=folder.name, part=part.value, error=type(exc).__name__)
        said = [_still_missing(part, season, episode, "failed", type(exc).__name__)]
    return _named(folder, said[0]) if said else None


def _named(folder: Path, reason: StepReason) -> StepReason:
    """Name the medium in a reason.

    Args:
        folder: Its folder.
        reason: The reason.

    Returns:
        It, with the name.
    """
    return StepReason(reason.code, {"name": folder.name, **reason.params})


def _facts(part: MissingPart, season: int | None, episode: int | None) -> dict[str, ReasonParam]:
    """The facts that name an image.

    Args:
        part: Which.
        season: Its season, if any.
        episode: Its episode, if any.

    Returns:
        Them.
    """
    named = (("season", season), ("episode", episode))
    return {"part": part.value, **{key: value for key, value in named if value is not None}}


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
    facts = {**_facts(part, season, episode), "cause": cause}
    if error_class is not None:
        facts["errorClass"] = error_class
    return StepReason(StepReasonCode.SCRAPE_IMAGE_MISSING, facts)


def _repair_medium(
    folder: Path,
    part: MissingPart,
    season: int | None,
    artwork: ArtworkDownloader,
    registry: ProviderRegistry,
    asked: ProvidersAsked,
) -> list[StepReason]:
    """Put a poster, a landscape or a season's poster in place.

    Args:
        folder: The medium's folder.
        part: Which.
        season: The season of a season's poster.
        artwork: What writes the images.
        registry: The providers.
        asked: What they said already.

    Returns:
        Why it is still missing; empty once it is there.
    """
    from personalscraper.verify.checks.nfo import movie_nfo_of  # noqa: PLC0415 — verify imports the scraper

    said: list[StepReason] = []
    show = folder / PATTERNS.tvshow_nfo
    kind, sheet = ("tvshow", show) if show.is_file() else ("movie", movie_nfo_of(folder, PATTERNS))
    details = asked.once("details", lambda: canonical_details(sheet, folder, kind=kind, registry=registry))
    if kind == "movie":
        artwork.download_movie_artwork(details, folder, PATTERNS, reasons=said, only=part)
    else:
        artwork.download_tvshow_artwork(details, folder, PATTERNS, reasons=said, only=part, season=season)
    return said


def _repair_episode(
    folder: Path,
    season: int,
    episode: int,
    artwork: ArtworkDownloader,
    registry: ProviderRegistry,
    asked: ProvidersAsked,
) -> list[StepReason]:
    """Put an episode's image in place, beside its file.

    Args:
        folder: The show's folder.
        season: The season.
        episode: The episode.
        artwork: What writes the images.
        registry: The providers.
        asked: What they said already: a season is listed once for all its episodes.

    Returns:
        Why it is still missing; empty once it is there.
    """
    video = episode_file(folder, season, episode)
    if video is None:
        return [_still_missing(MissingPart.EPISODE_IMAGE, season, episode, "gone")]
    listed, answered, unanswered = asked.once(("season", season), lambda: _listing(folder, season, registry))
    named, unread = listed.get((season, episode), {}), False
    if season == 0 and not _same_special(video, named):
        # Another special under that number: nobody has an image of this one. One whose title was not read in the
        # reader's language may be it: that is no answer, and it is asked for again.
        unread = bool(named.get("title_unread"))
        named = {}
    address = named.get("still_path", "")
    dest = video.with_name(f"{video.stem}-thumb.jpg")
    return artwork.download_episode_image(
        address,
        dest,
        video,
        season,
        episode,
        answered=answered,
        unanswered=(TITLE_UNREAD,) if unread else ("ConnectionError",) if unanswered else (),
    )[1]


def _same_special(video: Path, named: dict[str, Any]) -> bool:
    """Whether the special a provider lists under a number is the one filed under it.

    The specials of a library may be numbered as another provider numbers them: the words tell, a number does not
    (:func:`~personalscraper.scraper.episode_manager.own_special_title`).

    Args:
        video: The special's file; one of several covers its first, one cut in parts is each part's.
        named: What the provider lists under its number; empty when it lists none.

    Returns:
        Whether the file says nothing else than its title.
    """
    span = episode_span(video.name)
    if not named or span is None:
        return False
    return any(
        own_special_title(f"{stem}{video.suffix}", span[1], named["title"]) is None
        for stem in (video.stem, without_part(video.stem))
    )


def _listing(
    folder: Path, season: int, registry: ProviderRegistry
) -> tuple[dict[tuple[int, int], dict[str, Any]], bool, bool]:
    """Ask the show's own provider for the episodes of a season.

    Args:
        folder: The show's folder, whose sheet names it.
        season: The season.
        registry: The providers.

    Returns:
        The episodes, whether a provider could be asked, and whether it did not answer.
    """
    named = extract_nfo_metadata(folder / PATTERNS.tvshow_nfo)
    listed: dict[tuple[int, int], dict[str, Any]] = {}
    unanswered: list[int] = []
    asked = bool(named["tvdb_id"] or named["tmdb_id"])
    try:
        if asked and named["tvdb_id"]:
            tvdb = cast("TVDBClient", registry.get("tvdb"))
            listed = _fetch_season_episodes_tvdb(tvdb, int(named["tvdb_id"]), [season], unanswered)
        elif asked:
            tmdb = cast("TMDBClient", registry.get("tmdb"))
            listed = _fetch_season_episodes(tmdb, int(named["tmdb_id"]), [season], unanswered)
    except UnknownProviderError:
        asked = False
    return listed, asked, bool(unanswered)
