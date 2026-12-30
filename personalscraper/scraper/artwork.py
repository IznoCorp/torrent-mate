"""Artwork downloader for movie and TV show images.

Downloads poster and background images from the medium's providers, in the settings' order
(:mod:`~personalscraper.scraper.image_sources`), else takes them from its video. Uses configurable
language-priority selection (default en > fr > null) and tenacity retry.

Only poster + background (``fanart.jpg``) are downloaded automatically for movies. TV shows
also get season posters. Other artwork types (banner, clearlogo, etc.)
are defined in NamingPatterns for compatibility with manually added files
but are NOT downloaded by this module.

Mapping notes (from docs/reference/tvdb-api.md):
- TMDB: posters[] → poster, backdrops[] → background
- TVDB: type 2 = Poster, type 3 = Background, type 7 = Season poster
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager, nullcontext
from dataclasses import dataclass, field
from functools import partial
from itertools import islice
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Final, cast
from urllib.parse import urlsplit

import requests
from tenacity import (
    retry,
    retry_if_exception,
    stop_after_attempt,
    wait_fixed,
)

from personalscraper.api._contracts import MediaType
from personalscraper.conf.models.scraper import ORIGINAL_ARTWORK
from personalscraper.core.artwork_naming import SEASON_ARTWORK_RE, background_plex_reads
from personalscraper.core.destruction_port import DestructionPort
from personalscraper.core.http_helpers import build_retry_logger, make_retryable_predicate
from personalscraper.core.image_file import (
    ImageState,
    Judged,
    PlaceKept,
    UndecodableImage,
    UnjudgedImage,
    fits,
    image_state,
    judged,
    place_image,
    whole_image,
)
from personalscraper.core.path_forms import one_spelling
from personalscraper.indexer.destructive_journal import OP_OVERWRITE
from personalscraper.indexer.outbox._disk import disk_id_for_path
from personalscraper.indexer.outbox._publish import publish_event
from personalscraper.lock import FolderBusy
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import PATTERNS, SEASON_DIR_RE, NamingPatterns, season_number_from_dir
from personalscraper.owed import POSTER_UNTOLD, OwedKindId, note_owed
from personalscraper.process._journal import JournalUnreachable, journaled
from personalscraper.reports.reasons import MissingPart, ReasonParam, StepReason, StepReasonCode
from personalscraper.scraper._shared import _find_video_file, unwritten_cause
from personalscraper.scraper.found_poster import (
    give_found_background,
    give_found_poster,
    give_found_season_posters,
    misses_background,
)
from personalscraper.scraper.held_images import best_of, images_showing
from personalscraper.scraper.image_sources import (
    UNREAD_DETAILS,
    MediumImages,
    as_artwork,
    ids_of,
    one_language,
    order_images,
)
from personalscraper.scraper.video_frame import frame_of
from personalscraper.written_files import WrittenFiles, media_named_by

if TYPE_CHECKING:
    from personalscraper.api.metadata._base import MediaDetails
    from personalscraper.api.metadata.registry import ProviderRegistry

log = get_logger("artwork")

# TMDB image base URL (HTTPS)
IMAGE_BASE_URL = "https://image.tmdb.org/t/p"
IMAGE_SIZE = "original"

# Default language priority for image selection (lower = better)
_DEFAULT_LANG_PRIORITY: dict[str | None, int] = {"en": 0, "fr": 1}

# Stem substrings → outbox artwork ``kind`` value.
# Order matters: the first match in iteration wins, so put the more specific
# tokens first (``clearlogo``/``clearart`` before ``logo``/``art``, etc.).
# Kinds must remain a subset of
# :data:`personalscraper.indexer.outbox._ALLOWED_ARTWORK_KINDS`; stems that
# match no entry skip the outbox publish entirely (best-effort contract).
_KIND_BY_STEM_TOKEN: tuple[tuple[str, str], ...] = (
    ("poster", "poster"),
    ("landscape", "landscape"),
    ("fanart", "fanart"),
    ("backdrop", "fanart"),
    ("banner", "banner"),
    ("clearlogo", "clearlogo"),
    ("clearart", "clearart"),
    ("discart", "discart"),
    ("characterart", "characterart"),
)


def _kind_from_stem(stem: str) -> str | None:
    """Resolve the outbox ``kind`` for an artwork file by stem.

    Args:
        stem: Filename stem (lower-cased), e.g. ``"poster"`` or
            ``"my-movie-fanart"``.

    Returns:
        A whitelisted ``kind`` value (subset of
        :data:`~personalscraper.indexer.outbox._ALLOWED_ARTWORK_KINDS`)
        when the stem contains a known token, otherwise ``None`` so the
        caller can skip the outbox publish. ``None`` for a season's image: a
        show with none of its own was said to hold a poster.
    """
    if SEASON_ARTWORK_RE.match(stem):
        return None
    lowered = stem.lower()
    for token, kind in _KIND_BY_STEM_TOKEN:
        if token in lowered:
            return kind
    return None


_is_retryable = make_retryable_predicate()


def build_lang_priority(preferred: str = "en") -> dict[str | None, int]:
    """Build a language priority map with the preferred language first.

    ``original`` (:data:`~personalscraper.conf.models.scraper.ORIGINAL_ARTWORK`) names no language: the order is then
    English and French, for what is not in the medium's own (:class:`MediumImages`). English and French are always
    included as fallbacks (this project targets French media). Languages not in the map get priority 3
    (same as textless/null images).

    Args:
        preferred: ISO 639-1 code for the preferred artwork language, or ``original``.

    Returns:
        Dict mapping language codes to priority (0 = best).
    """
    if preferred in ("en", ORIGINAL_ARTWORK):
        return {"en": 0, "fr": 1}
    if preferred == "fr":
        return {"fr": 0, "en": 1}
    return {preferred: 0, "en": 1, "fr": 2}


def poster_to_file(client: Any, details: MediaDetails, kind: str, *, artwork_language: str) -> str | None:
    """Choose the poster of a medium not filed yet as its scrape will, from the provider that names it.

    Args:
        client: The provider's client, asked once more only when the details carry no poster in the wanted language.
        details: What it said of the medium.
        kind: ``"movie"`` or ``"show"``.
        artwork_language: The ``scraper.artwork_language`` setting.

    Returns:
        The poster's address; ``None`` when the provider has none, or did not answer.
    """
    images = MediumImages(
        cast("ProviderRegistry", SimpleNamespace(providers_for=lambda _capability: [client])),
        MediaType.MOVIE if kind == "movie" else MediaType.TV,
        {details.provider: str(details.provider_id)},
        {"poster": [as_artwork(one) for one in details.images if one.type == "poster"]},
        build_lang_priority(artwork_language),
        one_language(details.original_language) if artwork_language == ORIGINAL_ARTWORK else None,
    )
    return next(images.addresses("poster"), None)


def select_best_image(
    images: list[dict[str, Any]],
    lang_priority: dict[str | None, int] | None = None,
) -> str | None:
    """Select the best image by language priority then vote average.

    Priority order (default, artwork_language="en"):
    1. English (iso_639_1 == "en")
    2. French (iso_639_1 == "fr")
    3. Neutral/no language (iso_639_1 is None) — textless images
    4. Any other language
    5. Within same priority level, highest vote_average wins

    Args:
        images: List of image dicts from TMDB API (with iso_639_1,
            vote_average, file_path keys).
        lang_priority: Language priority map. If None, uses default.

    Returns:
        Relative image path (file_path), or None if no images.
    """
    ordered = order_images(images, lang_priority or _DEFAULT_LANG_PRIORITY)
    return str(ordered[0]["file_path"]) if ordered else None


#: How many addresses are tried for one image: past them, what fails is the network or the disk, not one picture.
_MOST_TRIED: Final = 4
#: What the destructive journal says of an image written over.
_OVERWRITTEN: Final = "image taken from the video, broken or misshapen, replaced"
#: The same of a poster in another language, filed while the providers did not answer.
_LANGUAGE_FOUND: Final = "poster in another language, filed for want of an answer, replaced by one in the medium's own"


@dataclass(frozen=True, slots=True)
class _Place:
    """An image to put in place.

    Attributes:
        part: What it is.
        dest: Its place.
        videos: The video it can be taken from, or the folder that holds it.
        season: Its season, if it has one.
        episode: Its episode, if it has one.
        frame: Where an image of the video goes, when not in its place.
        details: What the medium's details say of its season.
    """

    part: MissingPart
    dest: Path
    videos: Path
    season: int | None = None
    episode: int | None = None
    frame: Path | None = None
    details: Mapping[str, Any] = field(default_factory=dict)

    @property
    def upright(self) -> bool:
        """Whether a poster goes there, else a wide picture.

        Returns:
            Whether it does.
        """
        return self.part in (MissingPart.POSTER, MissingPart.SEASON_POSTER)

    def reason(self, code: StepReasonCode, cause: str | None, error_class: str | None = None) -> StepReason:
        """Say what became of it.

        Args:
            code: ``SCRAPE_IMAGE_MISSING``, ``SCRAPE_IMAGE_STAND_IN`` or ``SCRAPE_IMAGE_UNREAD``.
            cause: Why no real image is there; ``None`` for one that could not be judged.
            error_class: The class of what failed, if anything did.

        Returns:
            The reason, with all a later try needs.
        """
        facts: dict[str, ReasonParam] = {"part": self.part.value}
        if cause is not None:
            facts["cause"] = cause
        if self.season is not None:
            facts["season"] = self.season
        if self.episode is not None:
            facts["episode"] = self.episode
        if error_class is not None:
            facts["errorClass"] = error_class
        return StepReason(code, facts)


#: Posters filed in another language than their medium's: by its name, what tells each one, and its season.
type _Noted = dict[str, tuple[str, int | None]]


def content_mark(path: Path) -> str | None:
    """What tells an image from any other put in its place since.

    Args:
        path: The image.

    Returns:
        Its SHA-256; ``None`` when it is not there.

    Raises:
        OSError: It cannot be read: nothing says what is there.
    """
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except (FileNotFoundError, NotADirectoryError):
        return None


def _followed(addresses: Iterable[str], tried: list[str]) -> Iterator[str]:
    """Give addresses on, keeping those asked for.

    Args:
        addresses: Them.
        tried: Receives each, the last being the one that served.

    Yields:
        Each.
    """
    for address in addresses:
        tried.append(address)
        yield address


def _refused_by(exc: OSError) -> str:
    """What kept an image from being written.

    Args:
        exc: What the writing raised.

    Returns:
        ``untraced`` when the destructive journal does not answer, else what the disk refused.
    """
    return "untraced" if isinstance(exc, JournalUnreachable) else unwritten_cause(exc)


def _absolute(address: str) -> str:
    """An image's whole address: TMDB's paths are given under its image server, any other is whole already.

    Args:
        address: The address as the provider gives it.

    Returns:
        The URL.
    """
    return address if address.startswith("http") else f"{IMAGE_BASE_URL}/{IMAGE_SIZE}{address}"


_STANDS_IN: Final = StepReasonCode.SCRAPE_IMAGE_STAND_IN


def _remembered_first(medium: str) -> int:
    """Rank a medium's names: the one the library remembers it under first.

    Args:
        medium: ``"<movie|tvshow>:<provider>:<id>"``.

    Returns:
        Its rank.
    """
    kind, provider, _id = medium.split(":", 2)
    return (("tvdb", "tmdb", "imdb") if kind == "tvshow" else ("tmdb", "tvdb", "imdb")).index(provider)


@dataclass(frozen=True, slots=True)
class _Listed:
    """What is known of an image its provider's listing of a season names.

    Attributes:
        answered: Whether the provider gave that listing.
        unanswered: The classes of what kept it from answering.
    """

    answered: bool = True
    unanswered: tuple[str, ...] = ()


class ArtworkDownloader:
    """Put a medium's images in place: from its providers in order, else from its own video.

    Downloads images with 30s timeout, retries twice on connection/server
    errors, and writes each one whole or not at all. A real image in place is
    never replaced; one that does not decode, or one taken from the video for
    want of a real one, is. What could not be done is said, one reason an image.

    Attributes:
        dry_run: If True, log planned downloads without writing files.
        _db_path: Path to the indexer SQLite database used for best-effort
            outbox publish on :meth:`download_image`.  ``None`` disables publishing.
    """

    def __init__(
        self,
        dry_run: bool = False,
        artwork_language: str = "en",
        db_path: Path | None = None,
        written: WrittenFiles | None = None,
        registry: ProviderRegistry | None = None,
        journal: DestructionPort | None = None,
        holding: Callable[[], AbstractContextManager[None]] = nullcontext,
    ):
        """Initialize the artwork downloader.

        Args:
            dry_run: If True, only log what would be downloaded.
            artwork_language: Preferred language for artwork selection (ISO 639-1), or ``original``: a poster is taken
                in its medium's own language first.
            db_path: Resolved ``Config.indexer.db_path`` passed through from
                the caller.  When ``None``, the write-through outbox publish
                in :meth:`download_image` is silently skipped (best-effort contract).
            written: Remembers each image as the application's; ``None`` remembers none.
            registry: The providers asked, in the settings' order, for an image a medium's details do not carry;
                ``None`` asks none.
            journal: The destructive journal, which records each image written over; without one, none is.
            holding: Takes the medium's folder for one write alone, no download nor video read being done meanwhile;
                raises :class:`FolderBusy`, which every method here lets through, when it cannot.
        """
        self._holding = holding
        self._journal = journal
        self._written = written or WrittenFiles(None)
        self.dry_run = dry_run
        self._lang_priority = build_lang_priority(artwork_language)
        self._own_language_first = artwork_language == ORIGINAL_ARTWORK
        self._session = requests.Session()
        self._put_marks: dict[Path, str] = {}
        self._db_path = db_path
        self._registry = registry

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_fixed(2),
        retry=retry_if_exception(_is_retryable),
        before_sleep=build_retry_logger(log, "artwork_download_retry"),
        reraise=True,
    )
    def download_image(self, url: str, dest: Path, *, upright: bool | None = None) -> bool:
        """Download a single image to the destination path.

        Skips if a real image is there already, or one that cannot be read; an
        image that does not decode, or that stands in for a real one, is replaced.
        In dry_run mode, logs the planned download without writing the file.

        Args:
            url: Full URL to the image.
            dest: Destination file path.
            upright: Whether a poster goes there, or a wide picture: an image of the other shape is refused;
                ``None`` takes any.

        Returns:
            True if downloaded successfully, False if skipped.

        Raises:
            requests.exceptions.HTTPError: On non-retryable HTTP errors (4xx).
            requests.exceptions.ConnectionError: After retry exhaustion.
            UndecodableImage: What was received is no whole image, or has another shape: what was there stays.
            PlaceKept: An image that is not to be written over came meanwhile: it stays.
            OSError: The disk refused it: what was there stays.
        """
        known = judged(dest, lambda place: self._state_of(place, upright))
        if not known.state.replaceable:
            log.info("artwork_exists_skip", filename=dest.name, state=known.state.value)
            return False

        if self.dry_run:
            log.info("artwork_would_download", url=url, dest=dest.name)
            return False

        # Before the download: a folder that goes meanwhile is not made again.
        dest.parent.mkdir(parents=True, exist_ok=True)
        response = self._session.get(url, timeout=30)
        response.raise_for_status()

        if len(response.content) == 0:
            log.warning("artwork_empty_response", url=url)
            return False

        if upright is not None and not fits(response.content, upright=upright):
            raise UndecodableImage(f"{dest.name}: an image of another shape")
        self._put(dest, response.content, upright, known)
        log.info("artwork_downloaded", filename=dest.name, bytes=len(response.content), replaced=known.state.value)
        return True

    def _state_of(self, dest: Path, upright: bool | None) -> ImageState:
        """Judge what is at an image's place, a banner the application once took for a poster included.

        Args:
            dest: The place.
            upright: Whether a poster goes there, a wide picture, or ``None`` when its shape is not asked.

        Returns:
            Its state; an image of another shape is broken only when the application wrote it, a person's stays.
        """
        found = image_state(dest, decode=True)
        if found is not ImageState.REAL or upright is None:
            return found
        try:
            misplaced = not fits(dest.read_bytes(), upright=upright) and self._written.wrote(dest)
        except OSError:
            return ImageState.UNREAD
        return ImageState.BROKEN if misplaced else found

    def _put(self, dest: Path, content: bytes, upright: bool | None, known: Judged) -> None:
        """Put an image in its place, remember it as the application's and tell the index.

        The image is decoded first; the folder is held only for the write, the place judged again in it.

        Args:
            dest: Its place.
            content: The image.
            upright: The shape of its place, as :meth:`_state_of` takes it.
            known: What was there when it was last judged.

        Raises:
            FolderBusy: The folder could not be taken: nothing was written.
            JournalUnreachable: An image is there, and the destructive journal does not answer: it stays.
            PlaceKept: What is there now is not to be written over: it stays.
            UndecodableImage: It is no whole image: what was there stays.
            OSError: The disk refused it: what was there stays.
        """
        if not known.state.replaceable:
            raise PlaceKept(dest, known.state)
        sure = whole_image(dest.name, content)
        if not sure and known.mark is not None:
            raise UnjudgedImage(f"{dest.name}: an image that could not be decoded here")
        with self._holding():
            place_image(
                dest,
                content,
                judge=lambda place: self._state_of(place, upright),
                known=known,
                only_free=not sure,
                over=lambda act: self._journaled(dest, act),
            )
            # Told from what was written: the disk may not answer when it is asked for.
            self._put_marks[dest] = hashlib.sha256(content).hexdigest()
            self._written.note(dest)
            self._tell_index(dest)

    def _journaled(self, dest: Path, act: Callable[[], None], *, detail: str = _OVERWRITTEN) -> None:
        """Write over an image, with its lines in the destructive journal.

        Args:
            dest: The image.
            act: What writes over it.
            detail: Why, for the journal.

        Raises:
            JournalUnreachable: The journal does not answer: nothing is written over.
            Exception: What *act* raises, traced as undone.
        """
        if self._journal is None:
            raise JournalUnreachable("no destructive journal is wired: an image is not written over untraced")
        journaled(self._journal, op=OP_OVERWRITE, path=dest, actor="scrape", detail=detail, act=act)

    def _tell_index(self, dest: Path) -> None:
        """Tell the index of an image written, best-effort.

        Args:
            dest: The image.
        """
        # Best-effort outbox publish for the indexer (DESIGN §9.1).
        # Skipped when _db_path is None (no config available at construction time)
        # or when the stem does not map to a whitelisted artwork ``kind`` — the
        # outbox drainer would otherwise mark the row permanently failed
        # (DESIGN §9.6 producer guard, IMPLEMENTATION cycle 2).
        if self._db_path is not None:
            kind = _kind_from_stem(dest.stem)
            if kind is None:
                log.debug("artwork_outbox_skipped_unknown_kind", filename=dest.name, stem=dest.stem)
            else:
                resolved = disk_id_for_path(dest, self._db_path)
                if resolved is not None:
                    disk_id, rel_path = resolved
                    publish_event(
                        disk_id,
                        op="artwork_write",
                        payload={
                            "rel_path": rel_path,
                            "kind": kind,
                        },
                        db_path=self._db_path,
                        source="scraper",
                    )

    def _obtain(
        self, place: _Place, addresses: Iterable[str], images: MediumImages | _Listed
    ) -> tuple[bool, list[StepReason]]:
        """Put one image in place: the first address that gives a whole one, else an image of the video.

        Args:
            place: What, and where.
            addresses: Where it can be downloaded, the best first; read no further than needed.
            images: What the addresses come from, which knows the providers that answered, and those that did not.

        Returns:
            Whether an image was downloaded, and why no real one is in place when none is.
        """
        before = self._state_of(place.dest, place.upright)
        if not before.replaceable:
            return False, self._left(place, before)
        still = _STANDS_IN if before is ImageState.STAND_IN else StepReasonCode.SCRAPE_IMAGE_MISSING
        failed: list[str] = []
        silent: set[str] = set()
        for address in addresses:
            url = _absolute(address)
            host = urlsplit(url).netloc
            if host in silent:
                continue
            if len(failed) == _MOST_TRIED:
                break
            try:
                if self.download_image(url, place.dest, upright=place.upright):
                    return True, []
                if self.dry_run:
                    return False, []
                if not (now := self._state_of(place.dest, place.upright)).replaceable:
                    return False, self._left(place, now)
                failed.append("EmptyResponse")
            except PlaceKept as exc:
                return False, self._left(place, exc.state)
            except (requests.exceptions.HTTPError, UndecodableImage) as exc:
                failed.append(type(exc).__name__)
            except requests.exceptions.RequestException as exc:
                failed.append(type(exc).__name__)
                silent.add(host)
            except OSError as exc:
                log.warning("artwork_not_written", filename=place.dest.name, error=str(exc))
                return False, [place.reason(still, _refused_by(exc), type(exc).__name__)]
        if self.dry_run:
            return False, []
        failed += images.unanswered
        if isinstance(images, MediumImages) and images.carried_unanswered:
            failed.append(images.carried_unanswered)
        log.warning("artwork_not_obtained", part=place.part.value, filename=place.dest.name, failed=failed)
        return False, self._stand_in(place, before, failed, images.answered)

    @staticmethod
    def _left(place: _Place, state: ImageState) -> list[StepReason]:
        """Say what an image left in place is, whether it was there first or came meanwhile.

        Args:
            place: What, and where.
            state: What is there.

        Returns:
            Nothing for a real one; else that it could not be judged, or is no real one.
        """
        log.info("artwork_exists_skip", filename=place.dest.name, state=state.value)
        if state is ImageState.REAL:
            return []
        if state is ImageState.UNREAD:
            return [place.reason(StepReasonCode.SCRAPE_IMAGE_UNREAD, None)]
        still = _STANDS_IN if state is ImageState.STAND_IN else StepReasonCode.SCRAPE_IMAGE_MISSING
        return [place.reason(still, "failed", PlaceKept.__name__)]

    def _stand_in(self, place: _Place, before: ImageState, failed: list[str], answered: bool) -> list[StepReason]:
        """Take the image from the video, no provider having given one, and say why no real one is there.

        Args:
            place: What, and where.
            before: What was there.
            failed: The classes of what failed, if anything did.
            answered: Whether a provider said what images it has.

        Returns:
            The reason; none when the folder holds a real image under another spelling, unless Plex reads none but the
            one that is not real in this place.
        """
        held = self._held_otherwise(place)
        if held is ImageState.REAL and (before is ImageState.ABSENT or self._read_by_plex(place)):
            return []
        if held is ImageState.UNREAD:
            return [place.reason(StepReasonCode.SCRAPE_IMAGE_UNREAD, None)]
        cause, error_class = ("none" if answered else "unasked"), None
        if failed:
            cause, error_class = ("unjudged" if failed[0] == UnjudgedImage.__name__ else "failed"), failed[0]
        missing = place.reason(StepReasonCode.SCRAPE_IMAGE_MISSING, cause, error_class)
        if held is ImageState.REAL:
            # Plex reads the broken one, or the frame: no other frame would better it.
            return [place.reason(_STANDS_IN, cause, error_class) if before is ImageState.STAND_IN else missing]
        # A background's frame goes under a name Plex does not read: it would hide one Plex has of its own.
        framed = place.frame is not None and held is ImageState.STAND_IN
        dest = place.frame or place.dest
        if before is not ImageState.STAND_IN and not framed:
            video = place.videos if place.videos.is_file() else _find_video_file(place.videos)
            frame = frame_of(video, upright=place.upright) if video is not None else None
            if frame is None:
                return [missing]
            if (held := self._held_otherwise(place)) in (ImageState.REAL, ImageState.UNREAD):
                return self._left(place, held)
            if not (now := self._state_of(place.dest, place.upright)).replaceable:
                return self._left(place, now)
            try:
                # Judged once the frame is there: the video took its time.
                known = judged(dest, lambda there: self._state_of(there, place.upright))
                self._put(dest, frame, place.upright, known)
            except PlaceKept as exc:
                return self._left(place, exc.state)
            except UndecodableImage as exc:
                log.warning("artwork_frame_undecodable", filename=place.dest.name, error=str(exc))
                return [missing]
            except OSError as exc:
                log.warning("artwork_not_written", filename=place.dest.name, error=str(exc))
                return [place.reason(StepReasonCode.SCRAPE_IMAGE_MISSING, _refused_by(exc), type(exc).__name__)]
            log.info("artwork_taken_from_video", filename=dest.name)
        return [place.reason(_STANDS_IN, cause, error_class)]

    @staticmethod
    def _read_by_plex(place: _Place) -> bool:
        """Whether the folder holds a real image under another name than the application's, which Plex reads.

        Args:
            place: What, and where.

        Returns:
            It; ``True`` for a season's or an episode's, whose other names are not told apart here, and for a folder
            that cannot be read any more.
        """
        reads = {MissingPart.POSTER: one_spelling, MissingPart.LANDSCAPE: background_plex_reads}.get(place.part)
        if reads is None:
            return True
        try:
            shown = images_showing(place.dest.parent, place.part) or []
        except OSError:
            return True
        return best_of([one for one in shown if one != place.dest and reads(one.name)], decode=True)[1] is (
            ImageState.REAL
        )

    @staticmethod
    def _held_otherwise(place: _Place) -> ImageState:
        """Judge what the folder holds of that image under another name than the application's.

        Args:
            place: What, and where.

        Returns:
            The state of the best one (a ``folder.jpg``, a name another tool gave); ``ABSENT`` when there is none.
        """
        folder = place.dest.parent.parent if place.part is MissingPart.EPISODE_IMAGE else place.dest.parent
        try:
            shown = images_showing(folder, place.part, place.season, place.episode) or []
        except OSError:
            return ImageState.UNREAD
        return best_of([one for one in shown if one != place.dest], decode=True)[1]

    def _images_of(self, details: dict[str, Any], media_type: MediaType) -> MediumImages:
        """The images of a medium, its details' first, then each provider's of the settings.

        Args:
            details: Its details, in the shape the sheets are written from.
            media_type: What it is.

        Returns:
            Them, no provider asked yet.
        """
        carried = details.get("images") or {}
        backdrops = list(carried.get("backdrops") or [])
        if not backdrops and details.get("backdrop_path"):
            backdrops = [{"file_path": details["backdrop_path"]}]
        return MediumImages(
            self._registry,
            media_type,
            ids_of(details, media_type),
            {"poster": list(carried.get("posters") or []), "backdrop": backdrops},
            self._lang_priority,
            one_language(details.get("original_language")) if self._own_language_first else None,
            answered=not details.get(UNREAD_DETAILS),
            carried_unanswered=carried.get("unanswered"),
        )

    def _obtain_each(
        self,
        places: Iterable[tuple[_Place, Iterable[str]]],
        images: MediumImages,
        reasons: list[StepReason] | None,
        refused: Iterable[tuple[_Place, OSError | PlaceKept]] = (),
    ) -> list[Path]:
        """Put several images of a medium in place, one that fails costing none of the others.

        Args:
            places: Each, with where it can be downloaded.
            images: What the addresses come from.
            reasons: Receives why an image is not there.
            refused: The images held that could not be written again under the name Plex reads, and what kept each:
                said too, unless another came in its stead or its absence is said already.

        Returns:
            The images downloaded.
        """
        downloaded: list[Path] = []
        told: list[StepReason] = []
        otherwise: dict[Path, dict[str, list[str | int | None]]] = {}
        for place, addresses in places:
            tried: list[str] = []
            done, said = self._obtain(place, _followed(addresses, tried), images)
            if done:
                downloaded.append(place.dest)
                mark = self._put_marks.get(place.dest)
                if mark and place.upright and images.misses_own_language(tried[-1], place.season, place.details):
                    kept = [mark, place.season]
                    otherwise.setdefault(place.dest.parent, {})[place.dest.name] = kept
            told += said
        for folder, posters in otherwise.items():
            for medium in sorted(media_named_by(folder), key=_remembered_first)[:1]:
                detail = "the providers did not give a poster in the medium's own language"
                note_owed(self._written.app_db, medium, OwedKindId.POSTER_LANGUAGE, detail, told=posters)
        for place, exc in refused:
            here = (place.part.value, place.season)
            if place.dest in downloaded or here in {(one.params["part"], one.params.get("season")) for one in told}:
                continue
            if isinstance(exc, PlaceKept):
                told += self._left(place, exc.state)
            else:
                told.append(place.reason(StepReasonCode.SCRAPE_IMAGE_MISSING, _refused_by(exc), type(exc).__name__))
        if reasons is not None:
            reasons.extend(told)
        return downloaded

    def download_movie_artwork(
        self,
        movie_data: dict[str, Any],
        movie_dir: Path,
        patterns: NamingPatterns,
        *,
        reasons: list[StepReason] | None = None,
        only: MissingPart | None = None,
    ) -> list[Path]:
        """Put a film's poster and background in place.

        Args:
            movie_data: Its details (from ``get_movie()``, as a dict).
            movie_dir: Its folder.
            patterns: Naming patterns for file names.
            reasons: Receives why an image is missing, or is the video's, one an image.
            only: The one part asked; ``None`` for both.

        Returns:
            The images put in place: those downloaded, and those written again under the name Plex finds.
        """
        title = movie_data.get("title", "")
        images = self._images_of(movie_data, MediaType.MOVIE)
        poster = movie_dir / patterns.format("movie_poster", Title=title)
        found: Path | None = None
        refused: list[tuple[_Place, OSError | PlaceKept]] = []
        if not self.dry_run and only in (None, MissingPart.POSTER) and poster.name == patterns.accented_movie_poster:
            # One a person or an earlier version named by the title is kept, not asked for anew.
            try:
                found = give_found_poster(movie_dir, holding=partial(self._owing_plex_the_word, movie_dir))
            except (OSError, PlaceKept) as exc:
                log.warning("poster_not_named_for_plex", folder=movie_dir.name, error=str(exc))
                refused.append((_Place(MissingPart.POSTER, poster, movie_dir), exc))
        frame = movie_dir / patterns.format("movie_landscape", Title=title)
        places: list[tuple[_Place, Iterable[str]]] = [
            (_Place(MissingPart.POSTER, poster, movie_dir), images.addresses("poster")),
            (
                _Place(MissingPart.LANDSCAPE, movie_dir / patterns.background, movie_dir, frame=frame),
                images.addresses("backdrop"),
            ),
        ]
        again = [one for one in (found, self._background_again(movie_dir, only, refused)) if one is not None]
        came = self._obtain_each(self._to_fill(places, only), images, reasons, refused)
        return [*(one for one in again if one not in came), *came]

    def _background_again(
        self, folder: Path, only: MissingPart | None, refused: list[tuple[_Place, OSError | PlaceKept]]
    ) -> Path | None:
        """Write a background held as a ``landscape`` again under the name Plex reads, instead of asking for one.

        Args:
            folder: The medium's.
            only: The one part asked; ``None`` for all of them.
            refused: Receives what kept it from being written.

        Returns:
            It; ``None`` when nothing was to be written, or could be: what was held stays.
        """
        if self.dry_run or only not in (None, MissingPart.LANDSCAPE):
            return None
        try:
            return give_found_background(folder, holding=self._holding)
        except (OSError, PlaceKept) as exc:
            log.warning("background_not_named_for_plex", folder=folder.name, error=str(exc))
            refused.append((_Place(MissingPart.LANDSCAPE, folder / PATTERNS.background, folder), exc))
            return None

    @contextmanager
    def _owing_plex_the_word(self, folder: Path) -> Iterator[None]:
        """Take a medium's folder for the posters Plex finds, the word of it being owed to Plex before it is written.

        The folder shows nothing missing after it: were the caller to stop, or Plex to be away, nobody would tell it.

        Args:
            folder: The medium's.

        Yields:
            Nothing.

        Raises:
            FolderBusy: The folder is in use.
        """
        with self._holding():
            # One word, under the name the library remembers the medium by.
            named = sorted(media_named_by(folder), key=_remembered_first)
            for medium in named[:1]:
                note_owed(self._written.app_db, medium, POSTER_UNTOLD, "poster written")
            yield

    def _to_fill(
        self, places: list[tuple[_Place, Iterable[str]]], only: MissingPart | None
    ) -> list[tuple[_Place, Iterable[str]]]:
        """Keep the images asked, less the background a folder holds under another name (``The Film-fanart.jpg``).

        Args:
            places: Each, with where it can be downloaded.
            only: The one part asked; ``None`` for all of them.

        Returns:
            Those to put in place: no second background is asked for beside a real one, but over a broken
            ``fanart.jpg``, the one Plex reads.
        """
        return [
            (place, addresses)
            for place, addresses in places
            if only in (None, place.part)
            and (
                place.part is not MissingPart.LANDSCAPE
                or self._held_otherwise(place) is not ImageState.REAL
                or (os.path.lexists(place.dest) and self._misses_background(place.dest.parent))
            )
        ]

    @staticmethod
    def _misses_background(folder: Path) -> bool:
        """Whether Plex reads no background of a folder that holds a real one.

        Args:
            folder: The medium's.

        Returns:
            It; ``False`` for a folder that cannot be read.
        """
        try:
            return misses_background(folder)
        except OSError:
            return False

    def download_tvshow_artwork(
        self,
        show_data: dict[str, Any],
        show_dir: Path,
        patterns: NamingPatterns,
        *,
        reasons: list[StepReason] | None = None,
        only: MissingPart | None = None,
        season: int | None = None,
    ) -> list[Path]:
        """Put a show's poster, background and season posters in place.

        Show-level images use fixed filenames (poster.jpg, fanart.jpg).
        Season posters use the names of NamingPatterns, for the
        seasons whose folder is there, the specials included: the season's own
        poster first, else the show's (:meth:`MediumImages.season_addresses`).

        Args:
            show_data: Its details (from ``get_tv()``, as a dict).
            show_dir: Its folder.
            patterns: Naming patterns for file names.
            reasons: Receives why an image is missing, or is the video's, one an image.
            only: The one part asked; ``None`` for all of them.
            season: The one season whose poster is asked; ``None`` for each.

        Returns:
            The images put in place: those downloaded, and those written again under the names Plex reads.
        """
        found: list[Path] = []
        refused: list[tuple[_Place, OSError | PlaceKept]] = []
        if not self.dry_run and only in (None, MissingPart.SEASON_POSTER):
            # Those an earlier version named in French are kept, not asked for anew.
            kept: dict[int, OSError | PlaceKept] = {}
            try:
                found = give_found_season_posters(
                    show_dir, holding=partial(self._owing_plex_the_word, show_dir), refused=kept
                )
            except (OSError, PlaceKept) as exc:
                log.warning("poster_not_named_for_plex", folder=show_dir.name, error=str(exc))
            for one, why in kept.items():
                if season in (None, one):
                    named = show_dir / patterns.format("season_poster", Season=one)
                    refused.append((_Place(MissingPart.SEASON_POSTER, named, show_dir, one), why))
        if (background := self._background_again(show_dir, only, refused)) is not None:
            found = [*found, background]
        images = self._images_of(show_data, MediaType.TV)
        places: list[tuple[_Place, Iterable[str]]] = [
            (_Place(MissingPart.POSTER, show_dir / patterns.tvshow_poster, show_dir), images.addresses("poster")),
            (
                _Place(
                    MissingPart.LANDSCAPE,
                    show_dir / patterns.background,
                    show_dir,
                    frame=show_dir / patterns.tvshow_landscape,
                ),
                images.addresses("backdrop"),
            ),
        ]
        listed = {one.get("season_number", 0): one for one in show_data.get("seasons") or []}
        for folder in sorted(path for path in show_dir.iterdir() if path.is_dir() and SEASON_DIR_RE.match(path.name)):
            number = season_number_from_dir(folder.name)
            if number is None or season not in (None, number):
                continue
            dest = show_dir / patterns.format("season_poster", Season=number)
            numbered = show_dir / patterns.season_poster.format(Season=number)
            if not dest.exists() and numbered.exists():
                # The specials' under its other name, a person's or a tool's: it is the one judged, never doubled.
                dest = numbered
            addresses = images.season_addresses(number, listed.get(number) or {})
            place = _Place(MissingPart.SEASON_POSTER, dest, folder, number, details=listed.get(number) or {})
            # One another tool wrote (``season-specials-poster.jpg``) is the season's own: no second one is fetched.
            if self._held_otherwise(place) is not ImageState.REAL:
                places.append((place, addresses))
        came = self._obtain_each(self._to_fill(places, only), images, reasons, refused)
        return [*(one for one in found if one not in came), *came]

    def give_own_language(
        self, details: dict[str, Any], media_type: MediaType, folder: Path, noted: Mapping[str, tuple[str, int | None]]
    ) -> tuple[list[Path], dict[str, tuple[str, int | None]]]:
        """Replace the posters filed in another language for want of an answer by one in the medium's own.

        ONLY THE VERY FILE THAT WAS NOTED GIVES WAY: one a person chose since, or that was in place before, stays.

        Args:
            details: The medium's details.
            media_type: What it is.
            folder: Its folder.
            noted: Each such poster by its name: what tells its content, and its season.

        Returns:
            The posters replaced, and what is still to be asked for; one that has none in its language is neither.

        Raises:
            FolderBusy: The folder could not be taken.
            JournalUnreachable: The destructive journal does not answer.
            OSError: The disk refused: what was there stays.
        """
        images = self._images_of(details, media_type)
        still, waiting = self.noted_posters(folder, noted)
        if images.own_language is None:
            # The filing knew the language: details that lack it answer nothing, unless the settings ask it no more.
            return [], {**still, **waiting} if self._own_language_first else {}
        listed = {one.get("season_number", 0): one for one in details.get("seasons") or []}
        given: list[Path] = []
        for name, (_, season) in list(still.items()):
            addresses = images.own_language_posters(season, listed.get(season) or {})
            try:
                left = self._give_noted(folder, name, still[name], addresses)
            except (FolderBusy, OSError) as exc:
                if not given:
                    raise
                # What was given is to be told; the rest waits.
                log.warning("own_language_poster_waits", filename=name, error=type(exc).__name__)
                break
            if left is None:
                given.append(folder / name)
            if left is None or (not left and not images.own_language_untold(season)):
                still.pop(name)
        return given, {**still, **waiting}

    def _give_noted(
        self, folder: Path, name: str, noted: tuple[str, int | None], addresses: Iterable[str]
    ) -> bool | None:
        """Put the first of some posters that comes in the place of the one noted.

        Args:
            folder: The medium's folder.
            name: The name of the one noted.
            noted: What tells it, and its season.
            addresses: Theirs, the best first.

        Returns:
            ``None`` once one is in place; else whether it is still to be asked for: one did not come, or the one noted
            left its place meanwhile. ``False`` when there is none, or a person's image is there.

        Raises:
            FolderBusy: The folder could not be taken.
            OSError: The disk or the destructive journal refused, or does not say what is there.
        """
        failed = False
        for address in islice(dict.fromkeys(addresses), _MOST_TRIED):
            try:
                if self._replace_noted(_absolute(address), folder / name, noted[0]):
                    return None
            except (requests.exceptions.RequestException, UndecodableImage) as exc:
                log.warning("own_language_poster_not_obtained", filename=name, error=type(exc).__name__)
                failed = True
                continue
            return any(self.noted_posters(folder, {name: noted}))
        return failed

    def noted_posters(self, folder: Path, noted: Mapping[str, tuple[str, int | None]]) -> tuple[_Noted, _Noted]:
        """Tell the posters noted that are in place from those not filed yet, and leave out those replaced since.

        Args:
            folder: The medium's folder.
            noted: Each by its name, as :meth:`give_own_language` takes them.

        Returns:
            Those in place, then those still to come: a pass may run before the filing, over an empty place or an image
            that gives way to the filing's. A real image of another content is a choice, and in neither.

        Raises:
            OSError: The disk does not say what is there.
        """
        there: _Noted = {}
        waiting: _Noted = {}
        for name, one in noted.items():
            mark = content_mark(folder / name)
            if mark == one[0]:
                there[name] = one
            elif mark is None or self._state_of(folder / name, True).replaceable:
                waiting[name] = one
        return there, waiting

    def _replace_noted(self, url: str, dest: Path, mark: str) -> bool:
        """Download an image over the one noted, unless another took its place.

        Args:
            url: Its address.
            dest: Its place.
            mark: What tells the one noted.

        Returns:
            Whether it was put in place; ``False`` when another image is there, or in a trial.

        Raises:
            requests.exceptions.RequestException: It did not come.
            UndecodableImage: What came is no whole upright image, or nothing here can say it is.
            FolderBusy: The folder could not be taken.
            OSError: The disk or the destructive journal refused: what was there stays.
        """
        if self.dry_run:
            return False
        response = self._session.get(url, timeout=30)
        response.raise_for_status()
        if not fits(response.content, upright=True) or not whole_image(dest.name, response.content):
            raise UndecodableImage(f"{dest.name}: no whole poster")

        def judge(place: Path) -> ImageState:
            return ImageState.STAND_IN if content_mark(place) == mark else ImageState.REAL

        try:
            with self._holding():
                over = partial(self._journaled, dest, detail=_LANGUAGE_FOUND)
                place_image(dest, response.content, judge=judge, known=judged(dest, judge), over=over)
                self._written.note(dest)
                self._tell_index(dest)
        except PlaceKept:
            return False
        log.info("poster_given_in_own_language", filename=dest.name)
        return True

    def download_episode_image(
        self,
        address: str,
        dest: Path,
        video: Path,
        season: int,
        episode: int,
        *,
        answered: bool = True,
        unanswered: tuple[str, ...] = (),
    ) -> tuple[bool, list[StepReason]]:
        """Put an episode's image in place.

        Args:
            address: Where its provider gives it; empty when it has none.
            dest: Its place.
            video: The episode.
            season: Its season.
            episode: Its number, a file of several naming its first.
            answered: Whether its provider was asked, and listed its season.
            unanswered: The classes of what kept the provider from answering.

        Returns:
            Whether it was downloaded, and why it is missing, or is the video's.
        """
        place = _Place(MissingPart.EPISODE_IMAGE, dest, video, season, episode)
        return self._obtain(place, [address] if address else [], _Listed(answered, unanswered))
