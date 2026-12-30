"""Library rescraper — targeted API-based repairs for library items.

Detects what needs repair per item (NFO, artwork, episodes), resolves
TMDB/TVDB IDs from existing NFOs or re-matching, fetches API data once,
then applies only the needed fixes. Reuses existing scraper components.
"""

from __future__ import annotations

import os
import re
import shutil
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, cast

if TYPE_CHECKING:
    from personalscraper.api.metadata.tmdb import TMDBClient
    from personalscraper.api.metadata.tvdb import TVDBClient
    from personalscraper.config import Settings
    from personalscraper.core.destruction_port import DestructionPort
    from personalscraper.scraper.artwork import ArtworkDownloader
    from personalscraper.scraper.nfo_generator import NFOGenerator

from personalscraper._fs_utils import is_apple_double
from personalscraper.api.metadata.registry import ProviderRegistry
from personalscraper.conf.ids import TV_CATEGORY_IDS
from personalscraper.conf.models.config import Config
from personalscraper.conf.sandbox_guard import assert_within_sandbox
from personalscraper.core.event_bus import EventBus
from personalscraper.core.media_types import (
    SAMPLE_MAX_BYTES,
    VIDEO_EXTENSIONS,
    is_sample_path,
    is_trailer_path,
)
from personalscraper.core.sqlite._fs_probe import is_mounted
from personalscraper.core.unread import Unread, UnreadReason
from personalscraper.i18n import t
from personalscraper.indexer.destructive_journal import (
    FAILED_PREFIX,
    INTENT_PREFIX,
    OP_DELETE,
    OP_METADATA_REFRESH,
    OP_MOVE,
)
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import NamingPatterns
from personalscraper.nfo_utils import (
    episode_nfo_usable_or_unreadable,
    extract_nfo_metadata,
    is_nfo_complete,
    parse_title_year,
)
from personalscraper.owed import OwedKindId, is_owed, note_unread_titles
from personalscraper.reports.reasons import MissingPart, ReasonParam, StepReason, StepReasonCode
from personalscraper.scraper._film_identity import (
    RESCRAPE_YEAR_TOLERANCE,
    IdentityMismatch,
    identity_mismatch,
    parse_year,
    same_under_another_title,
)
from personalscraper.scraper._shared import unwritten_sheet
from personalscraper.scraper.confidence import (
    HIGH_CONFIDENCE,
    match_movie,
    match_tvshow,
)
from personalscraper.written_files import media_named_by

log = get_logger("library.rescraper")

#: ``destructive_op.actor`` of the library repair commands.
_JOURNAL_ACTOR = "maintenance"


# --- Rescrape action constants ---

ACTION_NFO_REGENERATED = "nfo_regenerated"
ACTION_EPISODE_NFO_REGENERATED = "episode_nfo_regenerated"
ACTION_ARTWORK_DOWNLOADED = "artwork_downloaded"
ACTION_EPISODES_RENAMED = "episodes_renamed"
ACTION_IMAGE_FROM_VIDEO = "image_taken_from_video"
SKIP_LOW_CONFIDENCE = "low_confidence_match"
SKIP_NO_MATCH = "no_match"
SKIP_ALREADY_OK = "already_conforming"
SKIP_NO_IMAGE = "no_image_anywhere"
#: A stored id (the folder's NFO, the index) answered for another title or year than the folder's.
SKIP_ID_MISMATCH = "id_mismatch"

_VALID_ONLY_FILTERS = {"nfo", "artwork", "episodes"}
_VALID_ID_SOURCES = {"nfo", "db", "api_match"}


@dataclass
class RescrapeAction:
    """Single repair action taken on a media item.

    Attributes:
        path: Absolute path to media directory (str for JSON).
        title: Media title.
        media_type: "movie" or "tvshow".
        disk: Disk name.
        category: Category name.
        actions_taken: List of action constants performed.
        actions_skipped: List of skip reason constants.
        errors: Per-item errors (API failure, NTFS write error, etc.).
        tmdb_id: TMDB ID used for API calls (str for JSON, converted from int).
        id_source: How the ID was obtained: "nfo" or "api_match".
        match_confidence: Match confidence 0.0-1.0 (None if ID from NFO).
        rescraped_at: ISO 8601 timestamp of this action.
        fetched_title: On an ``id_mismatch`` skip, the title the stored id returned (else its
            original title), ``None`` when it returned none or on any other outcome.
        fetched_year: On an ``id_mismatch`` skip, the year the stored id returned, ``None``
            when it returned none or on any other outcome.
        episodes_kept: The show's videos the episode pass left as they are, each relative to the
            show folder: the catalogue has no episode for them, so they got no name, and their
            sidecars stay.
        failures: Why each of ``errors`` happened, or why the item was left as it is, as the interface words it; an
            error with no such reason has none.
    """

    path: str
    title: str
    media_type: str
    disk: str
    category: str
    actions_taken: list[str]
    actions_skipped: list[str]
    errors: list[str]
    tmdb_id: str | None
    id_source: str | None
    match_confidence: float | None
    rescraped_at: str = ""
    fetched_title: str | None = None
    fetched_year: int | None = None
    episodes_kept: list[str] = field(default_factory=list)
    failures: list[StepReason] = field(default_factory=list)

    def __post_init__(self) -> None:
        """Enforce media_type and confidence constraints."""
        if self.media_type not in ("movie", "tvshow"):
            raise ValueError(f"media_type must be 'movie' or 'tvshow', got '{self.media_type}'")
        if self.match_confidence is not None and not (0.0 <= self.match_confidence <= 1.0):
            raise ValueError(f"match_confidence must be 0.0-1.0, got {self.match_confidence}")
        if self.id_source is not None and self.id_source not in _VALID_ID_SOURCES:
            raise ValueError(f"id_source must be one of {_VALID_ID_SOURCES} or None, got '{self.id_source}'")
        if self.tmdb_id is None and self.match_confidence is not None:
            self.match_confidence = None


@dataclass
class LibraryRescrapeResult:
    """Top-level container for library_rescrape.json.

    Attributes:
        rescraped_at: ISO 8601 timestamp of rescrape start.
        disk_filter: Disk filter applied (None = all disks).
        category_filter: Category filter applied (None = all).
        only_filter: Action filter ("nfo", "artwork", "episodes", or None = all).
        dry_run: Whether this was a dry-run (no actual changes).
        fixed_count: Items successfully repaired.
        skipped_count: Items skipped (low confidence, already OK, etc.).
        error_count: Items with errors.
        items: List of per-item rescrape actions.
        candidate_count: Number of items the rescrape resolved and attempted
            (``len(candidates)``). Distinguishes "item not found / not on disk"
            (0 candidates) from "item found but nothing to do" (>=1 candidate,
            0 fixed/skipped/error) — the latter must not be reported as not-found.
    """

    rescraped_at: str
    disk_filter: str | None
    category_filter: str | None
    only_filter: str | None
    dry_run: bool
    fixed_count: int
    skipped_count: int
    error_count: int
    items: list[RescrapeAction] = field(default_factory=list)
    candidate_count: int = 0

    def __post_init__(self) -> None:
        """Validate only_filter."""
        if self.only_filter is not None and self.only_filter not in _VALID_ONLY_FILTERS:
            raise ValueError(f"only_filter must be one of {_VALID_ONLY_FILTERS} or None")


def _detect_needs(
    media_dir: Path,
    media_type: str,
    only: str | None,
) -> tuple[bool, bool, bool]:
    """Detect what needs repair for a media item.

    Args:
        media_dir: Path to media directory.
        media_type: "movie" or "tvshow".
        only: Filter to specific action ("nfo", "artwork", "episodes") or None.

    Returns:
        Tuple of (needs_nfo, needs_artwork, needs_episodes).
    """
    title = parse_title_year(media_dir.name)[0]

    # NFO check
    if media_type == "movie":
        nfo_path = media_dir / f"{title}.nfo"
    else:
        nfo_path = media_dir / "tvshow.nfo"
    nfo_valid = is_nfo_complete(nfo_path)

    needs_nfo = not nfo_valid

    # Every image of the medium, whatever its NFO says, by the rule its sheet and the retry read: the poster alone was
    # looked at, and a rescrape called a success left a season's broken poster in place.
    from personalscraper.scraper.found_poster import misses_background, misses_poster  # noqa: PLC0415
    from personalscraper.scraper.lacks import images_to_repair  # noqa: PLC0415

    show = media_type == "tvshow"
    try:
        # A poster or a background Plex does not find is there, and lacks its name only.
        needs_artwork = (
            bool(images_to_repair(media_dir, show=show))
            or misses_poster(media_dir, show=show)
            or misses_background(media_dir)
        )
    except OSError:
        needs_artwork = True

    # Episode check (TV shows only)
    needs_episodes = False
    if media_type == "tvshow":
        for f in media_dir.rglob("*"):
            if not f.is_file() or f.suffix.lstrip(".").lower() not in VIDEO_EXTENSIONS:
                continue
            if _is_no_episode_video(f, media_dir):
                continue
            if not re.search(r"S\d+E\d+", f.name, re.IGNORECASE):
                needs_episodes = True
                break

    # Apply --only filter
    if only == "nfo":
        return needs_nfo, False, False
    if only == "artwork":
        return False, needs_artwork, False
    if only == "episodes":
        return False, False, needs_episodes

    return needs_nfo, needs_artwork, needs_episodes


def _resolve_tmdb_id(
    media_dir: Path,
    media_type: str,
    title: str,
    year: int | None,
    registry: ProviderRegistry,
    interactive: bool,
    external_ids_json: str | None = None,
    unread: list[Unread] | None = None,
) -> tuple[str | None, str | None, float | None, str | None]:
    """Resolve the metadata-provider ID + matched provider for a media item.

    Strategy:
    1. Extract from existing NFO (even partially valid)
    2. Extract from indexer DB external_ids (when NFO absent)
    3. Re-match via TMDB/TVDB API if no ID found

    Args:
        media_dir: Path to media directory.
        media_type: "movie" or "tvshow".
        title: Parsed title from directory name.
        year: Parsed year.
        registry: ProviderRegistry for resolving metadata clients.
        interactive: If True, prompt for low-confidence matches.
        external_ids_json: Raw JSON from ``media_item.external_ids_json``,
            consulted when the NFO is absent.  ``None`` for filesystem-walk
            callers that never loaded an indexer row.
        unread: When given, receives the media directory when a provider did not answer its match.

    Returns:
        Tuple of (provider_id_str, id_source, confidence, provider_source).
        provider_id_str is None if no match found.
    """
    tmdb_client = cast("TMDBClient", registry.get("tmdb"))
    tvdb_client = cast("TVDBClient", registry.get("tvdb"))

    # 1. Try to extract from NFO. Honour the canonical provider recorded there:
    # a TVDB-canonical show NFO must resolve to its TVDB id (so the fetch goes
    # through TVDB), not be mislabelled as a TMDB id. Provider is derived from
    # id presence (tvdb wins for TV), mirroring existing_validator.
    nfo_name = f"{title}.nfo" if media_type == "movie" else "tvshow.nfo"
    nfo_path = media_dir / nfo_name
    if nfo_path.exists():
        meta = extract_nfo_metadata(nfo_path)
        nfo_tvdb = meta.get("tvdb_id")
        nfo_tmdb = meta.get("tmdb_id")
        if nfo_tvdb and str(nfo_tvdb).isdigit():
            return str(nfo_tvdb), "nfo", None, "tvdb"
        if nfo_tmdb and str(nfo_tmdb).isdigit():
            return str(nfo_tmdb), "nfo", None, "tmdb"

    # 2. Try the indexer DB external_ids when the NFO is absent (or its
    # uniqueid is incomplete).  This is the NFO-regeneration safety net:
    # the item was already identified once — don't lose that knowledge.
    if external_ids_json:
        try:
            from personalscraper.indexer.external_ids import ExternalIds

            eids = ExternalIds.model_validate_json(external_ids_json)
        except Exception:
            pass  # Malformed JSON → skip to API title-match.
        else:
            if media_type == "tvshow":
                tvdb_sid = eids.tvdb.series_id
                if tvdb_sid:
                    return str(tvdb_sid), "db", None, "tvdb"
                tmdb_sid = eids.tmdb.series_id
                if tmdb_sid:
                    return str(tmdb_sid), "db", None, "tmdb"
            else:
                tmdb_sid = eids.tmdb.series_id
                if tmdb_sid:
                    return str(tmdb_sid), "db", None, "tmdb"

    # 3. Re-match via API
    def unanswered() -> None:
        """Hand up that no provider answered for this media directory."""
        if unread is not None:
            unread.append(Unread(str(media_dir), UnreadReason.CATALOGUE))

    try:
        if media_type == "movie":
            match = match_movie(tmdb_client, title, year)
        else:
            match = match_tvshow(tvdb_client, tmdb_client, title, year, on_tvdb_error=unanswered)
    except Exception as exc:
        log.warning("library_rescrape_match_failed", title=title, exc_info=True, error=str(exc))
        unanswered()
        return None, None, None, None

    if match is None:
        return None, None, None, None

    # Confidence check
    if match.confidence < HIGH_CONFIDENCE:
        if interactive:
            response = input(
                "  "
                + t(
                    "cli_maintenance.rescrape.confirm_match",
                    title=title,
                    match=match.api_title,
                    confidence=f"{match.confidence:.0%}",
                )
                + " "
            )
            if response.lower() not in ("y", t("cli_maintenance.rescrape.answer_yes")):
                return None, None, match.confidence, None
        else:
            log.info(
                "library_rescrape_low_confidence",
                title=title,
                confidence=round(match.confidence * 100),
            )
            return None, None, match.confidence, None

    # Movies are TMDB-only; TV honours the matched provider (TVDB-primary).
    source = "tmdb" if media_type == "movie" else match.source
    return str(match.api_id), "api_match", match.confidence, source


def _fetched_identity(api_data: Any, media_type: str) -> tuple[list[str | None], int | None]:
    """Read the titles and the year a stored id returned.

    Args:
        api_data: The provider's answer (``MediaDetails`` or its dict shape).
        media_type: ``"movie"`` or ``"tvshow"``.

    Returns:
        ``([title, original title], year)``, each ``None`` when the answer carries none.
    """
    from personalscraper.scraper._movie_convert import _coerce_to_movie_data, _coerce_to_show_data  # noqa: PLC0415

    if media_type == "movie":
        data = _coerce_to_movie_data(api_data)
        titles, date = [data.get("title"), data.get("original_title")], data.get("release_date")
    else:
        data = _coerce_to_show_data(api_data)
        titles, date = [data.get("name"), data.get("original_name")], data.get("first_air_date")
    return [str(name).strip() or None if name else None for name in titles], parse_year(str(date) if date else None)


def _find_largest_video(media_dir: Path) -> Path | None:
    """Find the largest video file in a directory.

    Args:
        media_dir: Path to search.

    Returns:
        Path to largest video file, or None.
    """
    largest = None
    largest_size = 0
    for f in media_dir.rglob("*"):
        if f.is_file() and f.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS and not is_apple_double(f.name):
            try:
                size = f.stat().st_size
                if size > largest_size:
                    largest = f
                    largest_size = size
            except OSError:
                continue
    return largest


#: What the destructive journal says of an NFO the rescrape writes over the previous one.
_NFO_REFRESH_DETAIL = "library-rescrape: NFO regenerated over the previous one"


def _is_sample_sized(video: Path) -> bool:
    """Tell whether a video weighs under the sample threshold.

    A name alone does not make a sample (``Show.S02E03.The.Sample.mkv`` is an episode): the size
    decides, and a size that cannot be read means the file is treated as an episode.

    Args:
        video: The video file.

    Returns:
        True when its size was read and is under :data:`SAMPLE_MAX_BYTES`.
    """
    try:
        return video.stat().st_size < SAMPLE_MAX_BYTES
    except OSError:
        return False


def _is_no_episode_video(video: Path, show_dir: Path) -> bool:
    """Tell whether a show's video is one the episode pass has nothing to do with.

    A trailer, as verify reads it (a ``-trailer`` name, or any file under a ``Trailers/`` folder), a
    sample and an AppleDouble twin carry no ``SxxEyy`` and never will: counted as an unrenamed episode,
    each would send the whole show through the episode pass, with its renames and its overwritten
    sheets and thumbnails, on every run.

    Args:
        video: A video file under the show.
        show_dir: The show's folder.

    Returns:
        True when the file is no episode of the show.
    """
    return (
        is_apple_double(video.name)
        or is_trailer_path(show_dir, video)
        or (is_sample_path(show_dir, video) and _is_sample_sized(video))
    )


def _write_nfo_journaled(
    nfo_gen: NFOGenerator, xml: str, path: Path, journal: DestructionPort | None, run_uid: str | None = None
) -> None:
    """Write an NFO; when it replaces a previous one, keep what that one held and journal the overwrite.

    WHAT THE PREVIOUS NFO HELD AND THE NEW ONE DOES NOT SAY IS CARRIED INTO IT
    (:func:`~personalscraper.scraper.nfo_carry_over.keep_what_nfo_held`): the generator rebuilds neither
    the trailer's address, nor the category the medium is filed under, nor anything the provider does not
    answer, and a rescrape never removes information.

    The intent row goes BEFORE the write, the act's own row once written, a failed row when the write
    raised: an intent no row closes is an overwrite the process stopped in the middle of. A new NFO
    destroys nothing and is not journaled.

    Args:
        nfo_gen: NFOGenerator used to write.
        xml: NFO content.
        path: Destination NFO.
        journal: ``app.db`` holding the destructive journal. ``None`` journals nothing.
        run_uid: The ``pipeline_run`` uid the journal row is tied to, ``None`` outside a run.

    Raises:
        OSError: The NFO replaces a previous one that cannot be read, or the journal does not answer
            (the write is not done in either case), or the write itself failed.
    """
    from personalscraper.scraper.nfo_carry_over import keep_what_nfo_held  # noqa: PLC0415

    xml = keep_what_nfo_held(xml, path)
    if journal is None or not path.exists():
        nfo_gen.write_nfo(xml, path)
        return
    if not journal.reachable():
        # R-5: an overwrite the journal could not trace is not done.
        raise OSError(f"the destructive journal does not answer: {path.name} is left as it is")
    journal.record(
        op=OP_METADATA_REFRESH,
        path=path,
        actor=_JOURNAL_ACTOR,
        detail=f"{INTENT_PREFIX}{_NFO_REFRESH_DETAIL}",
        run_uid=run_uid,
    )
    try:
        nfo_gen.write_nfo(xml, path)
    except BaseException:
        journal.record(
            op=OP_METADATA_REFRESH,
            path=path,
            actor=_JOURNAL_ACTOR,
            detail=f"{FAILED_PREFIX}{_NFO_REFRESH_DETAIL}",
            run_uid=run_uid,
        )
        raise
    journal.record(op=OP_METADATA_REFRESH, path=path, actor=_JOURNAL_ACTOR, detail=_NFO_REFRESH_DETAIL, run_uid=run_uid)


def _keep_episode_sidecars(source: Path, dest: Path) -> None:
    """Copy an episode's NFO and thumbnail under the name it is about to take, before anything of it moves.

    The rename deletes the sidecars left at the old name, and the NFO written after it holds no synopsis,
    air date nor watched state: what the old one held is there for the new one to keep
    (:func:`_write_nfo_journaled`). A sidecar already at the new name is never written over, and a copy that
    fails leaves nothing there: a cut one would be taken for the episode's own at the next rescrape.

    Args:
        source: The episode's path before the rename.
        dest: Its path after.

    Raises:
        OSError: A sidecar could not be copied: the episode is not to be renamed, its old sidecars would go.
    """
    made: list[Path] = []
    try:
        for suffix in (".nfo", "-thumb.jpg"):
            held, kept = source.with_name(f"{source.stem}{suffix}"), dest.with_name(f"{dest.stem}{suffix}")
            if held.is_file() and not kept.exists():
                made.append(kept)
                shutil.copyfile(held, kept)
    except OSError:
        for copy in made:
            copy.unlink(missing_ok=True)
        raise


def _inject_db_external_ids(
    data_dict: dict[str, Any],
    external_ids_json: str | None,
) -> None:
    """Merge indexer DB external_ids into a data dict before NFO/artwork generation.

    The DB may carry provider families that the current API fetch did not
    resolve (e.g. a TVDB-canonical show fetched via TMDB fallback won't
    surface ``tvdb_id`` in its API response).  Merging ensures the
    regenerated NFO carries ALL known id families, not just what the
    current API call returned.

    Only injects families that are NOT already present in the API data
    (API data wins when both exist — it is fresher).  A malformed JSON
    string is silently ignored (fail-soft: one broken column never breaks
    the NFO regen).

    Args:
        data_dict: Movie or show data dict, **mutated in-place**.
        external_ids_json: Raw JSON string from
            ``media_item.external_ids_json``.  ``None`` is a no-op.
    """
    if not external_ids_json:
        return
    try:
        from personalscraper.indexer.external_ids import ExternalIds

        eids = ExternalIds.model_validate_json(external_ids_json)
    except Exception:
        return  # Malformed JSON — skip, let the API ids stand.

    ext = data_dict.setdefault("external_ids", {})

    # Inject TVDB series_id (when present and not already in the API data).
    if eids.tvdb.series_id and "tvdb_id" not in ext:
        ext["tvdb_id"] = eids.tvdb.series_id

    # Inject IMDb series_id (when present and not already in the API data).
    if eids.imdb.series_id and "imdb_id" not in ext:
        ext["imdb_id"] = eids.imdb.series_id

    # TMDB id is NOT injected — the API fetch (which is what we're using
    # right now) already set data_dict["id"] to the correct TMDB id, and
    # the NFO generator reads it from there.


def _index_names_another_id(external_ids_json: str | None, source: str | None, provider_id: str) -> bool:
    """Tell whether the index holds, for the provider an id came from, another id than that one.

    Args:
        external_ids_json: The item's row, as stored; ``None`` when it was not read.
        source: The provider the id is from.
        provider_id: The id.

    Returns:
        ``True`` when both are known and differ. An unreadable row says nothing.
    """
    from personalscraper.indexer.external_ids import ExternalIds  # noqa: PLC0415

    try:
        held = ExternalIds.model_validate_json(external_ids_json) if external_ids_json else None
    except ValueError:
        return False
    if held is None:
        return False
    recorded = held.tvdb.series_id if source == "tvdb" else held.tmdb.series_id
    return bool(recorded) and str(recorded) != provider_id


def _failure(code: StepReasonCode, title: str, exc: Exception, **facts: int) -> StepReason:
    """Say why a part of a rescrape failed, without the exception's text: it can carry an address with a key.

    Args:
        code: What failed.
        title: The medium.
        exc: What was raised.
        **facts: The other facts the code takes.

    Returns:
        The reason.
    """
    return StepReason(code, {"name": title, "errorClass": type(exc).__name__, **facts})


def _rescrape_item(
    media_dir: Path,
    media_type: str,
    disk: str,
    category: str,
    title: str,
    year: int | None,
    *,
    registry: ProviderRegistry,
    nfo_gen: NFOGenerator,
    artwork_dl: ArtworkDownloader,
    patterns: NamingPatterns,
    only: str | None,
    interactive: bool,
    dry_run: bool,
    episode_default_name: str = "Episode",
    external_ids_json: str | None = None,
    force: bool = False,
    journal: DestructionPort | None = None,
    run_uid: str | None = None,
    doomed: list[Path] | None = None,
    unread: list[Unread] | None = None,
    app_db: Path | None = None,
    repair_episode: Callable[[Path, int, int], StepReason | None] | None = None,
) -> RescrapeAction | None:
    """Rescrape a single media item.

    Args:
        media_dir: Path to media directory.
        media_type: "movie" or "tvshow".
        disk: Disk name.
        category: Category name.
        title: Parsed title.
        year: Parsed year.
        registry: ProviderRegistry for resolving metadata clients.
        nfo_gen: NFOGenerator instance.
        artwork_dl: ArtworkDownloader instance.
        patterns: NamingPatterns instance.
        only: Action filter.
        interactive: Prompt for low-confidence matches.
        dry_run: Preview without changes.
        episode_default_name: Prefix used when an episode title is missing
            from the configured scraper-language response.
        external_ids_json: Raw ``media_item.external_ids_json`` for this item,
            consulted when the NFO is absent and merged into the regenerated
            NFO's id families. ``None`` on the filesystem-walk path.
        force: The item was targeted by id: its NFO is regenerated whatever the
            detectors find (unless *only* excludes the NFO), and an item left with
            nothing to do is reported skipped (``SKIP_ALREADY_OK``), never dropped.
        journal: ``app.db`` whose destructive journal takes the files this
            rescrape writes over or deletes. ``None`` journals nothing.
        run_uid: The ``pipeline_run`` uid the journal rows are tied to, ``None`` outside a run.
        doomed: When given, receives in a dry run each episode sidecar a real run would delete.
        unread: When given, receives the show or seasons whose catalogue did not answer.
        app_db: ``app.db``, which says whether the show is owed its episode titles, and takes that it is.
        repair_episode: Asks again for the image of an episode, by the show's folder, the season and the episode, and
            says why it is still missing; ``None`` leaves the episodes' images as they are.

    Returns:
        RescrapeAction, or None if the item is already OK and was not forced.
    """
    unread = [] if unread is None else unread
    needs_nfo, needs_artwork, needs_episodes = _detect_needs(media_dir, media_type, only)
    # ``--only nfo`` and the unfiltered run also repair the episode NFOs.
    episode_nfo_videos = _episodes_needing_nfo(media_dir) if media_type == "tvshow" and only in (None, "nfo") else []

    # A targeted rescrape asks the providers again: a conforming NFO is no reason
    # to skip it, or the one item the caller named would vanish from the counts.
    if force and only in (None, "nfo"):
        needs_nfo = True
    # Filed while the list in the client's language did not answer: every name looks right, and none is.
    if media_type == "tvshow" and only in (None, "episodes"):
        needs_episodes = needs_episodes or is_owed(app_db, media_named_by(media_dir), OwedKindId.EPISODE_TITLES)

    if not any([needs_nfo, needs_artwork, needs_episodes, episode_nfo_videos]):
        if not force:
            return None  # Already OK
        return RescrapeAction(
            path=str(media_dir),
            title=title,
            media_type=media_type,
            disk=disk,
            category=category,
            actions_taken=[],
            actions_skipped=[SKIP_ALREADY_OK],
            errors=[],
            tmdb_id=None,
            id_source=None,
            match_confidence=None,
            rescraped_at=datetime.now(tz=UTC).isoformat(),
        )

    # Resolve TMDB ID
    unread_before = len(unread)
    provider_id, id_source, confidence, source = _resolve_tmdb_id(
        media_dir,
        media_type,
        title,
        year,
        registry,
        interactive,
        external_ids_json=external_ids_json,
        unread=unread,
    )

    if provider_id is None:
        skip_reason = SKIP_LOW_CONFIDENCE if confidence is not None else SKIP_NO_MATCH
        why = StepReasonCode.SCRAPE_LOW_CONFIDENCE if confidence is not None else StepReasonCode.SCRAPE_UNMATCHED
        if confidence is None and len(unread) > unread_before:
            why = StepReasonCode.SCRAPE_PROVIDERS_UNAVAILABLE  # nobody answered: not « no match »
        return RescrapeAction(
            path=str(media_dir),
            title=title,
            media_type=media_type,
            disk=disk,
            category=category,
            actions_taken=[],
            actions_skipped=[skip_reason],
            errors=[],
            tmdb_id=None,
            id_source=None,
            match_confidence=confidence,
            rescraped_at=datetime.now(tz=UTC).isoformat(),
            failures=[StepReason(why, {"name": title})],
        )

    # Fetch API data once, honouring the source-of-match invariant via the
    # SHARED fetch_show_data (TVDB-primary / TMDB fallback) — the SAME helper
    # the initial tv_service scrape uses, so the provider-priority discipline
    # cannot diverge between scrape and rescrape. Movies stay TMDB-only.
    # provider_id is a TVDB series id when source == "tvdb".
    api_id = int(provider_id)
    tmdb = cast("TMDBClient", registry.get("tmdb"))
    report_tmdb_id: str | None = provider_id if media_type == "movie" else None
    api_data: Any
    mismatch: IdentityMismatch | None = None
    fetched_titles: list[str | None] = []
    fetched_year: int | None = None
    try:
        if media_type == "movie":
            api_data = tmdb.get_movie(api_id)
        else:
            from personalscraper.scraper._tvdb_convert import fetch_show_data

            provider = registry.get(source) if source else tmdb
            api_data, xref_tmdb = fetch_show_data(
                source or "tmdb",
                api_id,
                provider,
                preferred_language="fr-FR",
                fallback_language="en-US",
                registry=registry,
            )
            report_tmdb_id = str(xref_tmdb) if xref_tmdb else None
        # A stored id is trusted by nothing but itself: before anything is written for it (NFO,
        # episode renames, episode NFOs, artwork), what it fetched must name the folder's film.
        # An id found by the API re-match already passed title and year in the matcher.
        if id_source in ("db", "nfo"):
            fetched_titles, fetched_year = _fetched_identity(api_data, media_type)
            mismatch = identity_mismatch(
                title,
                year,
                fetched_titles,
                fetched_year,
                year_tolerance=RESCRAPE_YEAR_TOLERANCE,
                year_required=False,
            )
            # The provider answers one title, in one language: the folder may bear another title of the same medium.
            # A sheet and an index that disagree on the id prove nothing, whatever the titles.
            if mismatch is not None and not _index_names_another_id(external_ids_json, source, provider_id):
                titled = cast("TVDBClient", registry.get("tvdb")) if source == "tvdb" else tmdb
                kind: Literal["movie", "tv"] = "movie" if media_type == "movie" else "tv"
                if same_under_another_title(mismatch, title, year, lambda: titled.titles_of(kind, api_id)):
                    mismatch = None
    except Exception as exc:
        unread.append(Unread(str(media_dir), UnreadReason.CATALOGUE))
        return RescrapeAction(
            path=str(media_dir),
            title=title,
            media_type=media_type,
            disk=disk,
            category=category,
            actions_taken=[],
            actions_skipped=[],
            errors=[t("cli_maintenance.rescrape.api_error", error=str(exc))],
            tmdb_id=report_tmdb_id,
            id_source=id_source,
            match_confidence=confidence,
            rescraped_at=datetime.now(tz=UTC).isoformat(),
            failures=[_failure(StepReasonCode.SCRAPE_DETAILS_FAILED, title, exc)],
        )

    if mismatch is not None:
        log.warning(
            "library_rescrape_id_mismatch",
            path=str(media_dir),
            id_source=id_source,
            api_id=api_id,
            field=mismatch.field,
            fetched=mismatch.found,
            folder=mismatch.expected,
            folder_title=title,
            folder_year=year,
        )
        fetched_title = next((name for name in fetched_titles if name), None)
        named = fetched_title or f"{(source or 'tmdb').upper()} {api_id}"
        return RescrapeAction(
            path=str(media_dir),
            title=title,
            media_type=media_type,
            disk=disk,
            category=category,
            actions_taken=[],
            actions_skipped=[SKIP_ID_MISMATCH],
            errors=[],
            tmdb_id=report_tmdb_id,
            id_source=id_source,
            match_confidence=confidence,
            rescraped_at=datetime.now(tz=UTC).isoformat(),
            fetched_title=fetched_title,
            fetched_year=fetched_year,
            failures=[
                StepReason(
                    StepReasonCode.SCRAPE_IDENTITY_MISMATCH,
                    {"name": title, "fetched": named if fetched_year is None else f"{named} ({fetched_year})"},
                )
            ],
        )

    actions: list[str] = []
    skipped: list[str] = []
    errors: list[str] = []
    failures: list[StepReason] = []
    episodes_kept: list[Path] = []
    episodes_renamed: list[Path] = []

    # Fix NFO
    if needs_nfo:
        try:
            from personalscraper.scraper._movie_convert import (
                _coerce_to_movie_data,
                _coerce_to_show_data,
            )

            if media_type == "movie":
                nfo_name = patterns.format("movie_nfo", Title=title)
                nfo_path = media_dir / nfo_name
                from personalscraper.scraper.mediainfo import extract_stream_info

                video_file = _find_largest_video(media_dir)
                stream_info = extract_stream_info(video_file) if video_file else None
                movie_dict = _coerce_to_movie_data(api_data)
                _inject_db_external_ids(movie_dict, external_ids_json)
                xml = nfo_gen.generate_movie_nfo(movie_dict, stream_info, known_year=year)
            else:
                nfo_path = media_dir / "tvshow.nfo"
                show_dict = _coerce_to_show_data(api_data)
                _inject_db_external_ids(show_dict, external_ids_json)
                xml = nfo_gen.generate_tvshow_nfo(show_dict)
            if not dry_run:
                _write_nfo_journaled(nfo_gen, xml, nfo_path, journal, run_uid)
            actions.append(ACTION_NFO_REGENERATED)
            log.info("library_rescrape_nfo", title=title, dry_run=dry_run)
        except Exception as exc:
            errors.append(t("cli_maintenance.rescrape.nfo_failed", error=str(exc)))
            failures.append(unwritten_sheet(title, exc))
            log.error("library_rescrape_nfo_failed", title=title, exc_info=True, error=str(exc))

    # Fix episodes (TV shows only)
    if needs_episodes and media_type == "tvshow":
        try:
            _rescrape_episodes(
                media_dir,
                api_data,
                source or "tmdb",
                api_id,
                registry,
                patterns,
                dry_run,
                journal=journal,
                run_uid=run_uid,
                doomed=doomed,
                unread=unread,
                kept=episodes_kept,
                renamed=episodes_renamed,
                errors=errors,
                app_db=app_db,
            )
            actions.append(ACTION_EPISODES_RENAMED)
            log.info("library_rescrape_episodes", title=title, dry_run=dry_run)
        except Exception as exc:
            errors.append(t("cli_maintenance.rescrape.episode_rename_failed", error=str(exc)))
            failures.append(_failure(StepReasonCode.SCRAPE_FAILED, title, exc))
            unread.append(Unread(str(media_dir), UnreadReason.FAILED))
            log.error("library_rescrape_episodes_failed", title=title, exc_info=True, error=str(exc))

    # The rename above moves videos to new stems and deletes their old-stem sidecars:
    # the episode NFOs are listed again from the disk as it now is, so each is
    # written beside the renamed file and nothing deletes it afterwards.
    if needs_episodes and media_type == "tvshow" and only in (None, "nfo") and not dry_run:
        episode_nfo_videos = sorted({*_episodes_needing_nfo(media_dir), *episodes_renamed})

    # Fix episode NFOs (absent, empty, unreadable, or of a renamed episode), TV shows only
    if episode_nfo_videos:
        _rescrape_episode_nfos(
            episode_nfo_videos,
            media_dir,
            api_data,
            source or "tmdb",
            api_id,
            registry,
            nfo_gen,
            dry_run,
            actions,
            errors,
            journal=journal,
            run_uid=run_uid,
            unread=unread,
            patterns=patterns,
            failures=failures,
        )

    # Fix artwork
    if needs_artwork:
        try:
            downloaded = 0
            lacking: list[StepReason] = []
            held = _stand_ins(media_dir, media_type)
            if not dry_run:
                from personalscraper.scraper._movie_convert import (
                    _coerce_to_movie_data,
                    _coerce_to_show_data,
                )

                if media_type == "movie":
                    downloaded = len(
                        artwork_dl.download_movie_artwork(
                            _coerce_to_movie_data(api_data), media_dir, patterns, reasons=lacking
                        )
                    )
                else:
                    downloaded = len(
                        artwork_dl.download_tvshow_artwork(
                            _coerce_to_show_data(api_data), media_dir, patterns, reasons=lacking
                        )
                    )
                    if repair_episode is not None:
                        downloaded += _repair_episode_images(media_dir, repair_episode, lacking)
                failures.extend(StepReason(one.code, {"name": title, **one.params}) for one in lacking)
            # An image that exists nowhere is said among the reasons and fails nothing; one that may exist and is not
            # there does.
            refused = [one for one in lacking if one.params.get("cause") != "none"]
            if dry_run or downloaded:
                actions.append(ACTION_ARTWORK_DOWNLOADED)
                log.info("library_rescrape_artwork", title=title, dry_run=dry_run, files=downloaded)
            if any(one.code is StepReasonCode.SCRAPE_IMAGE_STAND_IN and _place_of(one) not in held for one in lacking):
                # Written too: Plex reads the folder again for it as for any other.
                actions.append(ACTION_IMAGE_FROM_VIDEO)
            if refused:
                errors.append(t("cli_maintenance.rescrape.images_missing", count=len(refused)))
                log.warning("library_rescrape_images_missing", title=title, count=len(refused))
            elif not dry_run and not downloaded and _poster_absent(media_dir):
                # Nothing for this id, a wrong one of an old sheet say, is never a false "fixed".
                errors.append(t("cli_maintenance.rescrape.no_artwork"))
                log.warning("library_rescrape_artwork_empty", title=title, api_id=api_id, source=source)
            elif not (dry_run or downloaded or actions):
                skipped.append(SKIP_NO_IMAGE)
        except Exception as exc:
            errors.append(t("cli_maintenance.rescrape.artwork_failed", error=str(exc)))
            failures.append(_failure(StepReasonCode.SCRAPE_ARTWORK_FAILED, title, exc))
            log.error("library_rescrape_artwork_failed", title=title, exc_info=True, error=str(exc))

    return RescrapeAction(
        path=str(media_dir),
        title=title,
        media_type=media_type,
        disk=disk,
        category=category,
        actions_taken=actions,
        actions_skipped=skipped,
        errors=errors,
        tmdb_id=report_tmdb_id,
        id_source=id_source,
        match_confidence=confidence,
        rescraped_at=datetime.now(tz=UTC).isoformat(),
        episodes_kept=[video.relative_to(media_dir).as_posix() for video in episodes_kept],
        failures=failures,
    )


def _place_of(reason: StepReason) -> tuple[ReasonParam | None, ...]:
    """Where the image a reason speaks of goes.

    Args:
        reason: The reason.

    Returns:
        Its part, its season and its episode.
    """
    return tuple(reason.params.get(name) for name in ("part", "season", "episode"))


def _stand_ins(media_dir: Path, media_type: str) -> set[tuple[ReasonParam | None, ...]]:
    """The places an image of the video already stands in at.

    Args:
        media_dir: The medium's folder.
        media_type: ``"movie"`` or ``"tvshow"``.

    Returns:
        Them; none when the folder cannot be read, and Plex is then told rather than not.
    """
    from personalscraper.scraper.lacks import images_to_repair  # noqa: PLC0415

    try:
        images = images_to_repair(media_dir, show=media_type == "tvshow")
    except OSError:
        return set()
    return {_place_of(one) for one in images if one.code is StepReasonCode.SCRAPE_IMAGE_STAND_IN}


def _poster_absent(media_dir: Path) -> bool:
    """Whether a medium holds no poster at all.

    Args:
        media_dir: Its folder.

    Returns:
        It; ``True`` too when the folder cannot be read.
    """
    from personalscraper.core.image_file import ImageState  # noqa: PLC0415
    from personalscraper.scraper.held_images import held_state  # noqa: PLC0415

    try:
        return held_state(media_dir, MissingPart.POSTER) in (None, ImageState.ABSENT)
    except OSError:
        return True


def _repair_episode_images(
    show_dir: Path, repair: Callable[[Path, int, int], StepReason | None], lacking: list[StepReason]
) -> int:
    """Ask again for each episode's image that is absent, broken or the video's own.

    Read on the disk as it now is: an episode just renamed took its image with it.

    Args:
        show_dir: The show's folder.
        repair: Asks for one, and says why it is still missing.
        lacking: Receives those reasons.

    Returns:
        How many came.

    Raises:
        OSError: The folder could not be listed.
    """
    from personalscraper.scraper.lacks import images_to_repair  # noqa: PLC0415

    came = 0
    for one in images_to_repair(show_dir, show=True):
        season, episode = one.params.get("season"), one.params.get("episode")
        if isinstance(season, int) and isinstance(episode, int):
            still = repair(show_dir, season, episode)
            if still is None:
                came += 1
            else:
                lacking.append(still)
    return came


def folders_written(result: LibraryRescrapeResult) -> list[Path]:
    """The media folders a rescrape wrote in.

    Args:
        result: What the rescrape did, item by item.

    Returns:
        Them; none for a trial.
    """
    return [] if result.dry_run else [Path(action.path) for action in result.items if action.actions_taken]


def tell_plex_of_rescrape(config: Config, settings: Settings, result: LibraryRescrapeResult) -> None:
    """Have Plex read again the media a rescrape wrote in: it scans no image of an item it already knows.

    Fail-soft, as every word to Plex: the rescrape's files are written.

    Args:
        config: Loaded configuration.
        settings: Loaded settings, naming the server.
        result: What the rescrape did, item by item.
    """
    from personalscraper.api.plex import PlexClient  # noqa: PLC0415 — loads only when a rescrape wrote
    from personalscraper.conf.plex_scope import library_settings  # noqa: PLC0415 — idem

    written = folders_written(result)
    server = library_settings(config, settings)
    if not written or not server.plex_token:
        return
    plex = PlexClient(server.plex_url, server.plex_token)
    for folder in written:
        log.info("library_rescrape_plex", path=str(folder), accepted=plex.changed(folder))


def episodes_kept_lines(items: list[RescrapeAction]) -> list[str]:
    """Word each show whose episode pass left files as they are, one line each.

    The summary counts the show among the repaired: the operator must read which files got no
    name, to identify them by hand.

    Args:
        items: The run's actions.

    Returns:
        One worded line per show holding such files, in the run's order.
    """
    return [
        t(
            "cli_library.analyze.rescrape_episodes_kept",
            title=action.title,
            number=len(action.episodes_kept),
            files=", ".join(action.episodes_kept),
        )
        for action in items
        if action.episodes_kept
    ]


def _fetch_episodes(
    show_dir: Path,
    source: str,
    api_id: int,
    registry: ProviderRegistry,
    season_nums: list[int],
    unread: list[Unread] | None = None,
) -> dict[tuple[int, int], dict[str, Any]]:
    """Get the episode catalogue of the seasons from the MATCHED provider.

    Source-aware (TVDB-primary): the shared twins are used, never
    ``tmdb.get_tv_season`` on a TVDB id (the divergence that caused the 404 abort).
    A provider failure is logged, handed to *unread* and yields nothing for what failed.

    Args:
        show_dir: TV show directory (log context and *unread*).
        source: Matched provider — ``"tvdb"`` or ``"tmdb"``.
        api_id: Provider id (TVDB series id when source == 'tvdb', else TMDB id).
        registry: ProviderRegistry to resolve the matched provider's client.
        season_nums: Season numbers to request.
        unread: When given, receives the seasons, or the show, whose catalogue did not answer.

    Returns:
        ``{(season, episode): episode_info}``, empty when nothing could be obtained.
    """
    from personalscraper.scraper.existing_validator_repair import (  # noqa: PLC0415
        _fetch_season_episodes,
        _fetch_season_episodes_tvdb,
    )

    unread = [] if unread is None else unread
    failed: list[int] = []
    try:
        if source == "tvdb":
            tvdb_client = cast("TVDBClient", registry.get("tvdb"))
            episodes = _fetch_season_episodes_tvdb(tvdb_client, api_id, season_nums, failed)
        else:
            tmdb_client = cast("TMDBClient", registry.get("tmdb"))
            episodes = _fetch_season_episodes(tmdb_client, api_id, season_nums, failed)
        unread.extend(Unread(str(show_dir), UnreadReason.CATALOGUE, season) for season in failed)
        return episodes
    except Exception as exc:
        unread.append(Unread(str(show_dir), UnreadReason.CATALOGUE))
        log.warning(
            "library_rescrape_season_fetch_failed",
            show=show_dir.name,
            source=source,
            exc_info=True,
            error=str(exc),
        )
        return {}


def _episodes_needing_nfo(show_dir: Path) -> list[Path]:
    """List the episode videos whose sibling NFO is absent, empty or malformed.

    Only files named like an episode (``SxxEyy``, season 1 or later) are considered:
    extras, specials and unrenamed files are not episodes to repair yet (``--only episodes`` handles those).
    "Conformant" is :func:`personalscraper.nfo_utils.episode_nfo_usable_or_unreadable`,
    the same rule the scraper applies before skipping an existing NFO. An NFO that is there and that
    the filesystem refuses to read is not listed: it may hold content written by hand, and a repair
    never writes over a file it could not read.

    Args:
        show_dir: TV show directory.

    Returns:
        Sorted video paths needing an NFO written next to them.
    """
    from personalscraper.scraper.episode_manager import _extract_season_episode  # noqa: PLC0415

    return sorted(
        f
        for f in show_dir.rglob("*")
        if f.is_file()
        and not is_apple_double(f.name)
        and f.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS
        and re.search(r"S\d+E\d+", f.name, re.IGNORECASE)
        # Specials (season 0) are not fetched by _rescrape_episode_nfos, so listing them
        # would only warn on every run without ever repairing them.
        and (_extract_season_episode(f.name)[0] or 0) > 0
        and _episode_nfo_to_write(f.with_suffix(".nfo"))
    )


def _episode_nfo_to_write(nfo_path: Path) -> bool:
    """Tell whether an episode's NFO is to be written: absent or not usable, and never one that cannot be read.

    Args:
        nfo_path: Path of the episode's ``.nfo``.

    Returns:
        True when the NFO is absent, empty or malformed; False when it is usable, or could not be read.
    """
    try:
        return not episode_nfo_usable_or_unreadable(nfo_path)
    except OSError as exc:
        log.warning("rescrape.episode_nfo_unreadable_kept", file=str(nfo_path), error=str(exc))
        return False


def _rescrape_episode_nfos(
    videos: list[Path],
    show_dir: Path,
    show_data: Any,
    source: str,
    api_id: int,
    registry: ProviderRegistry,
    nfo_gen: NFOGenerator,
    dry_run: bool,
    actions: list[str],
    errors: list[str],
    journal: DestructionPort | None = None,
    run_uid: str | None = None,
    unread: list[Unread] | None = None,
    patterns: NamingPatterns | None = None,
    failures: list[StepReason] | None = None,
) -> None:
    """Regenerate the NFO of each given episode video from the matched provider.

    The NFO is written at the video's own stem, so it pairs with the file as it
    is on disk. ``dry_run`` lists the files that would be written and writes
    nothing (no directory, no NFO, no stream probe).

    Args:
        videos: Episode videos needing an NFO (from :func:`_episodes_needing_nfo`).
        show_dir: TV show directory.
        show_data: Show metadata returned by the provider.
        source: Matched provider — ``"tvdb"`` or ``"tmdb"``.
        api_id: Provider id of the show.
        registry: ProviderRegistry to resolve the matched provider's client.
        nfo_gen: NFOGenerator used to render and write.
        dry_run: Preview without changes.
        actions: Appended with one ``episode_nfo_regenerated: <relative path>`` per file.
        errors: Appended with one message per file whose generation failed.
        journal: ``app.db`` whose destructive journal takes each NFO written over.
        run_uid: The ``pipeline_run`` uid the journal rows are tied to, ``None`` outside a run.
        unread: When given, receives the seasons, or the show, whose catalogue did not answer.
        patterns: Naming patterns, to read the title of an already filed episode; ``None``
            for the defaults.
        failures: When given, receives the reason of each file whose generation failed.
    """
    from personalscraper.scraper._movie_convert import _coerce_to_show_data  # noqa: PLC0415
    from personalscraper.scraper.episode_manager import (  # noqa: PLC0415
        _extract_season_episode,
        kept_filed_title,
        match_episode_files,
    )
    from personalscraper.scraper.mediainfo import extract_stream_info  # noqa: PLC0415
    from personalscraper.scraper.tv_service import _provider_season_numbers  # noqa: PLC0415

    season_nums = sorted({s for v in videos if (s := _extract_season_episode(v.name)[0]) is not None and s > 0})
    all_episodes = _fetch_episodes(show_dir, source, api_id, registry, season_nums, unread) if season_nums else {}
    show_dict = _coerce_to_show_data(show_data)
    # allow_synthetic_rename=False: a file with no provider record is left out, never given a made-up title.
    # A season the provider lists is never a phantom, even when its episodes came back empty:
    # remapping it would write another season's episode NFO next to the file.
    matched = (
        match_episode_files(
            videos,
            all_episodes,
            allow_synthetic_rename=False,
            provider_seasons=_provider_season_numbers(show_dict),
        )
        if all_episodes
        else {}
    )

    show_title = show_dict.get("name", "")
    mpaa = nfo_gen._extract_fr_rating(show_dict, tv=True)
    networks = show_dict.get("networks", [])
    studio = networks[0].get("name", "") if networks else ""

    for video in videos:
        rel = video.relative_to(show_dir).with_suffix(".nfo").as_posix()
        info = matched.get(video)
        if info is None or info.get("fallback"):
            # Not an error: the provider may simply not know the episode, and an error would
            # re-flag it on every run. The warning names the file for whoever looks.
            log.warning("library_rescrape_episode_nfo_no_provider_data", show=show_dir.name, nfo=rel)
            continue
        # A filed episode's NFO carries its filed title, never one not in the client's language.
        kept = kept_filed_title(video, info, show_dir, patterns or NamingPatterns())
        try:
            episode_data = {
                "name": kept or info["api_title"],
                "showtitle": show_title,
                "id": info.get("tmdb_episode_id", ""),
                "tvdb_id": info.get("tvdb_episode_id", ""),
                "imdb_id": info.get("imdb_episode_id", ""),
                "season_number": info["season"],
                "episode_number": info["episode"],
                "overview": info.get("overview", ""),
                "air_date": info.get("air_date", ""),
                "mpaa": mpaa,
                "studio": studio,
                "crew": [],
                "still_path": info.get("still_path", ""),
            }
            if not dry_run:
                xml = nfo_gen.generate_episode_nfo(episode_data, extract_stream_info(video))
                _write_nfo_journaled(nfo_gen, xml, video.with_suffix(".nfo"), journal, run_uid)
            actions.append(f"{ACTION_EPISODE_NFO_REGENERATED}: {rel}")
            log.info("library_rescrape_episode_nfo", show=show_dir.name, nfo=rel, dry_run=dry_run)
        except Exception as exc:
            errors.append(t("cli_maintenance.rescrape.episode_nfo_failed", nfo=rel, error=str(exc)))
            if failures is not None:
                numbers = {"season": info["season"], "episode": info["episode"]}
                failures.append(_failure(StepReasonCode.SCRAPE_EPISODE_NFO_FAILED, show_title, exc, **numbers))
            log.error("library_rescrape_episode_nfo_failed", nfo=rel, exc_info=True, error=str(exc))


def _rescrape_episodes(
    show_dir: Path,
    show_data: Any,
    source: str,
    api_id: int,
    registry: ProviderRegistry,
    patterns: NamingPatterns,
    dry_run: bool,
    journal: DestructionPort | None = None,
    run_uid: str | None = None,
    doomed: list[Path] | None = None,
    unread: list[Unread] | None = None,
    kept: list[Path] | None = None,
    renamed: list[Path] | None = None,
    errors: list[str] | None = None,
    app_db: Path | None = None,
) -> None:
    """Rescrape TV show episodes from the MATCHED provider, then rename.

    Honours the source-of-match invariant: a TVDB-matched show fetches episode
    data from TVDB (``_fetch_season_episodes_tvdb``), a TMDB-matched show from
    TMDB (``_fetch_season_episodes``) — the shared twins also used by
    ``existing_validator``. Never queries TMDB for a TVDB-matched show's
    episodes (which would 404 on the TVDB id).

    Args:
        show_dir: Path to TV show directory.
        show_data: Show metadata (TMDB MediaDetails or TVDB-derived dict).
        source: Matched provider — ``"tvdb"`` or ``"tmdb"``.
        api_id: Provider id (TVDB series id when source == 'tvdb', else TMDB id).
        registry: ProviderRegistry to resolve the matched provider's client.
        patterns: NamingPatterns instance.
        dry_run: Preview without changes.
        journal: ``app.db`` whose destructive journal takes each file the renames move
            and each sidecar they delete.
        run_uid: The ``pipeline_run`` uid the journal rows are tied to, ``None`` outside a run.
        doomed: When given, receives in a dry run each episode sidecar a real run would delete.
        unread: When given, receives the seasons, or the show, whose catalogue did not answer.
        kept: When given, receives each video left as it is because the catalogue read has no
            episode for it (not listed, a special, no episode marker, unknown coverage).
        renamed: When given, receives the new path of each episode renamed: its NFO is written again
            under its new name, from what the old one held.
        errors: When given, receives one message per episode left under its name because its NFO or its
            thumbnail could not be copied under the new one.
        app_db: ``app.db``, which takes that the show is owed the titles its own list did not answer.
    """
    from personalscraper.naming_patterns import season_number_from_dir
    from personalscraper.scraper._movie_convert import _coerce_to_show_data
    from personalscraper.scraper.episode_manager import (
        create_season_dirs,
        match_episode_files,
        rename_episodes,
    )
    from personalscraper.scraper.existing_validator_drift import _local_show_seasons, _seasons_to_request
    from personalscraper.scraper.tv_service import _provider_season_numbers

    # Seasons to request: the ``Saison NN/`` folders UNION the seasons of the video files below
    # the show folder that the provider lists. A season pack merged beside an existing
    # ``Saison NN/`` (a show split across two torrent folders) carries a season no folder names
    # yet; leaving it out of the request made the pack look like a phantom season and
    # relabelled it. A season only a loose file names and the provider does not list stays out.
    provider_seasons = _provider_season_numbers(_coerce_to_show_data(show_data))
    # The specials are left out: those of the library may be numbered as another provider numbers them, and a
    # rename by number alone would give them another special's title.
    dir_seasons = {s for d in show_dir.iterdir() if d.is_dir() and (s := season_number_from_dir(d.name)) is not None}
    requested = _seasons_to_request(dir_seasons, _local_show_seasons(show_dir), provider_seasons)
    season_nums = [season for season in requested if season != 0]
    if not season_nums:
        return

    all_episodes = _fetch_episodes(show_dir, source, api_id, registry, season_nums, unread)

    if not all_episodes:
        return
    if source == "tvdb" and not dry_run:
        note_unread_titles(app_db, api_id, all_episodes, show_dir)

    # A trailer or a sample named with an episode marker is not an episode to file: matched, it would be
    # renamed into its season as the episode it advertises.
    video_files = [
        f
        for f in show_dir.rglob("*")
        if f.is_file() and f.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS and not _is_no_episode_video(f, show_dir)
    ]

    # Only create season directories for seasons that actually receive
    # a local file: matching the in-scraper rule, this avoids creating
    # 16 empty Saison NN dirs for shows whose catalog spans seasons we
    # do not own locally.
    # allow_synthetic_rename=False, whatever the staging policy says: the permanent library is never
    # given a made-up identity. A file the catalogue has no episode for (not listed, a special) keeps
    # its name, its NFO and its thumbnail; renamed "Episode N" or onto the last season, it would be
    # indexed as an episode the library does not hold.
    matched = match_episode_files(
        video_files,
        all_episodes,
        allow_synthetic_rename=False,
        provider_seasons=provider_seasons,
    )
    if kept is not None:
        kept.extend(sorted(video for video in video_files if video not in matched))
    if matched:
        needed_seasons = sorted({info["season"] for info in matched.values()})
        season_dicts = [{"season_number": s, "episode_number": 0} for s in needed_seasons]
        create_season_dirs(show_dir, season_dicts, patterns, dry_run)

        def remove_sidecar(path: Path) -> bool:
            # What it held was copied under the episode's new name first (``keep_sidecars``).
            path.unlink()
            if journal is not None:
                journal.record(
                    op=OP_DELETE,
                    path=path,
                    actor=_JOURNAL_ACTOR,
                    detail="library-rescrape: sidecar of a renamed episode deleted",
                    run_uid=run_uid,
                )
            return True

        def keep_sidecars(source: Path, dest: Path) -> bool:
            try:
                _keep_episode_sidecars(source, dest)
            except OSError as exc:
                log.error("library_rescrape_sidecar_not_kept", path=str(source), exc_info=True, error=str(exc))
                if errors is not None:
                    errors.append(t("cli_maintenance.rescrape.episode_rename_failed", error=str(exc)))
                if unread is not None:
                    unread.append(Unread(str(source), UnreadReason.FAILED))
                return False
            return True

        def on_moved(source: Path, dest: Path) -> None:
            if journal is not None:
                journal.record(
                    op=OP_MOVE,
                    path=source,
                    actor=_JOURNAL_ACTOR,
                    detail=f"library-rescrape: {source} -> {dest}",
                    run_uid=run_uid,
                )
            if source in matched and renamed is not None:
                renamed.append(dest)

        rename_episodes(
            matched,
            show_dir,
            patterns,
            dry_run,
            remove_sibling=remove_sidecar,
            on_moved=on_moved,
            doomed=doomed,
            before_move=keep_sidecars,
        )


def _collect_rescrape_candidates(
    config: Config,
    conn: sqlite3.Connection | None,
    disk_filter: str | None,
    category_filter: str | None,
    item_id: int | None = None,
    unread: list[Unread] | None = None,
) -> list[tuple[Path, str, str, str, str | None]]:
    """Build a list of (media_dir, media_type, disk_id, category_id) candidates.

    When *item_id* is provided, the function enters an **item-id fast-path**:
    it resolves exactly that item from the indexer DB via ``item_repo.get_by_id``
    and returns it as the sole candidate, **bypassing**
    ``find_items_needing_rescrape`` entirely.  This allows force-rescraping an
    item whose ``nfo_status`` is already ``'valid'``.  *item_id* is mutually
    exclusive with *disk_filter* and *category_filter*; supplying either raises a
    :exc:`ValueError`.

    When *conn* is provided (and *item_id* is ``None``), queries the indexer DB
    for items where ``nfo_status != 'valid'`` or
    ``date_metadata_refreshed IS NULL``.  Paths are reconstructed from the
    ``disk.mount_path`` + ``path.rel_path`` columns.

    When *conn* is ``None`` and *item_id* is ``None``, falls back to a direct
    filesystem walk of ``config.disks``.

    Args:
        config: Loaded pipeline :class:`~personalscraper.conf.models.Config`.
        conn: Open SQLite connection, or ``None`` to use filesystem walk.
        disk_filter: Restrict to a single disk ID, or ``None`` for all.
        category_filter: Restrict to a single category ID, or ``None`` for all.
        item_id: When set, target exactly this item by its DB primary key.
            Mutually exclusive with *disk_filter* and *category_filter*.
        unread: When given, receives the disks and category folders the walk could not read.

    Returns:
        List of ``(media_dir, media_type, disk_id, category_id, external_ids_json)``
        tuples (``external_ids_json`` is ``None`` on the filesystem-walk path).

    Raises:
        ValueError: If *item_id* is set together with *disk_filter* or
            *category_filter* (mutually exclusive options).
    """
    from personalscraper.indexer.repos import item_repo as _item_repo  # noqa: PLC0415
    from personalscraper.indexer.scanner._modes._item_stage import _category_dirs_on_disk  # noqa: PLC0415

    candidates: list[tuple[Path, str, str, str, str | None]] = []
    unread = [] if unread is None else unread

    # --- item_id fast-path: resolve a single item, bypassing the predicate ---
    if item_id is not None:
        # Mutual exclusion check: combining item_id with a filter makes no sense
        # and would produce confusing silent no-ops; fail loud instead.
        if disk_filter or category_filter:
            raise ValueError(
                f"item_id={item_id!r} is mutually exclusive with disk_filter and "
                f"category_filter. Remove disk_filter={disk_filter!r} and "
                f"category_filter={category_filter!r} when targeting a single item."
            )

        # item_id requires an open DB connection; conn is guaranteed non-None by
        # the CLI (which validates this before calling us), but guard defensively.
        if conn is None:
            log.warning("library_rescrape_item_id_no_conn", item_id=item_id)
            return []

        item = _item_repo.get_by_id(conn, item_id)
        if item is None:
            log.warning(
                "library_rescrape_item_id_not_found",
                item_id=item_id,
            )
            return []

        # Resolve the full filesystem path from the dispatch flex attribute.
        # _ATTR_DISPATCH_PATH stores the complete path as written at dispatch time
        # (e.g. "/Volumes/Disk1/films/Movie (2024)"), so no path join is needed.
        path_attr = _item_repo.get_attr(conn, item_id, _item_repo._ATTR_DISPATCH_PATH)
        if not path_attr or not path_attr.value:
            log.warning(
                "library_rescrape_item_id_no_dispatch_path",
                item_id=item_id,
                title=item.title,
            )
            return []

        media_dir = Path(path_attr.value)
        if not media_dir.is_dir():
            log.warning(
                "library_rescrape_item_id_dir_missing",
                item_id=item_id,
                title=item.title,
                path=str(media_dir),
            )
            return []

        # Retrieve the config disk_id from the dispatch disk attribute.
        # The value can be None if the attribute row has a NULL value column,
        # so we fall back to "" to satisfy the tuple[..., str, ...] contract.
        disk_attr = _item_repo.get_attr(conn, item_id, _item_repo._ATTR_DISPATCH_DISK)
        disk_id: str = (disk_attr.value or "") if disk_attr else ""

        media_type = "tvshow" if item.kind == "show" else "movie"
        return [(media_dir, media_type, disk_id, item.category_id, item.external_ids_json)]

    if conn is not None:
        # DB-query path: find items needing rescrape by NFO / refresh status.
        db_items = _item_repo.find_items_needing_rescrape(conn)
        for item_row, mount_path, rel_path in db_items:
            if not mount_path or not rel_path:
                continue
            media_dir = Path(mount_path) / rel_path
            if not _is_there(media_dir, unread):
                continue

            # The disk is the one the item lives on, as the item_id path reads it:
            # a disk's categories only gate where NEW media go, so mapping by
            # category labels a series on a frozen disk with another disk. A row
            # never stamped with a configured disk falls back to that mapping.
            configured = {disk.id for disk in config.disks}
            disk_attr = _item_repo.get_attr(conn, item_row.id, _item_repo._ATTR_DISPATCH_DISK)
            disk_id = disk_attr.value if disk_attr and disk_attr.value in configured else ""
            if not disk_id:
                disk_id = next((disk.id for disk in config.disks if item_row.category_id in disk.categories), "")
            if not disk_id or (disk_filter and disk_id != disk_filter):
                continue

            if category_filter and item_row.category_id != category_filter:
                continue

            media_type = "tvshow" if item_row.kind == "show" else "movie"
            candidates.append((media_dir, media_type, disk_id, item_row.category_id, item_row.external_ids_json))
    else:
        # Filesystem-walk fallback: iterate config.disks → category dirs → media dirs.
        for disk in config.disks:
            if disk_filter and disk.id != disk_filter:
                continue
            if not is_mounted(disk.path):
                log.warning("library_rescrape_disk_not_mounted", disk=disk.id, path=str(disk.path))
                unread.append(Unread(disk.id, UnreadReason.DISK_NOT_MOUNTED))
                continue

            # Every video category folder present on the disk, as the full scan
            # walks it: a disk frozen to audiobooks still holds series.
            try:
                category_dirs = _category_dirs_on_disk(config, disk)
            except OSError as exc:
                log.warning("library_rescrape_list_error", path=str(disk.path), error=str(exc))
                unread.append(Unread(str(disk.path), UnreadReason.FOLDER))
                continue
            for category_id, category_dir in category_dirs:
                if category_filter and category_id != category_filter:
                    continue

                is_series = category_id in TV_CATEGORY_IDS
                media_type = "tvshow" if is_series else "movie"

                try:
                    media_dirs = sorted(category_dir.iterdir())
                except OSError as exc:
                    log.warning("library_rescrape_list_error", path=str(category_dir), error=str(exc))
                    unread.append(Unread(str(category_dir), UnreadReason.FOLDER))
                    continue

                for media_dir in media_dirs:
                    if media_dir.name.startswith(".") or not _is_there(media_dir, unread):
                        continue
                    candidates.append((media_dir, media_type, disk.id, category_id, None))

    return candidates


def _is_there(media_dir: Path, unread: list[Unread]) -> bool:
    """Whether a medium's folder is there; one its disk answers an error for is said, and the others go on.

    Args:
        media_dir: The media directory.
        unread: Receives it when it cannot be read.

    Returns:
        ``True`` for a folder that is there.
    """
    try:
        return media_dir.is_dir()
    except OSError as exc:
        log.warning("library_rescrape_list_error", path=str(media_dir), error=str(exc))
        unread.append(Unread(str(media_dir), UnreadReason.FOLDER))
        return False


def _unread_in(media_dir: Path, media_type: str) -> list[Unread]:
    """The folders of a media directory that cannot be listed, and its NFO when it cannot be opened.

    The detectors' recursive globs skip such a folder without a word.

    Args:
        media_dir: The media directory.
        media_type: "movie" or "tvshow".

    Returns:
        What was not read.
    """
    found: list[Unread] = []

    def _refused(exc: OSError) -> None:
        """Keep the folder ``os.walk`` could not list."""
        found.append(Unread(str(exc.filename), UnreadReason.FOLDER))

    for _walked in os.walk(media_dir, onerror=_refused):
        pass
    if any(one.entry == str(media_dir) for one in found):
        return found
    title = parse_title_year(media_dir.name)[0]
    nfo_path = media_dir / (f"{title}.nfo" if media_type == "movie" else "tvshow.nfo")
    try:
        with nfo_path.open("rb"):
            pass
    except FileNotFoundError:
        pass
    except OSError:
        found.append(Unread(str(nfo_path), UnreadReason.NFO))
    return found


def publish_rescrape_to_index(conn: sqlite3.Connection, config: Config, result: LibraryRescrapeResult) -> None:
    """Bring the index up to date with what a live rescrape just wrote, when the rescrape ends.

    A rescrape writes an NFO through the outbox (``nfo_write``), and the index's own facts of the
    item (its overview, its poster, the date the provider data was read: the NFO's mtime) are read
    from the file by the scanner's item stage, which only a pipeline run or a scan ran. The outbox
    waited for the next run and the sheet kept the earlier read (row 534, D16). Both are done here:
    the outbox is drained, then each rescraped folder is staged again as the dispatch stages what it
    moved. Fail-soft, as the dispatch's index work: the rescrape's files are written, and the next
    scan catches the index up.

    Args:
        conn: Open connection to the indexer database the rescrape wrote its outbox rows in.
        config: Loaded configuration (the disks name where a folder lives).
        result: What the rescrape did, item by item.
    """
    from personalscraper.indexer.outbox._drain import drain_if_present  # noqa: PLC0415 — the indexer loads when a rescrape ends
    from personalscraper.indexer.scanner._modes._item_stage import scan_and_stage_dir  # noqa: PLC0415 — idem

    try:
        drain_if_present(conn, config.indexer)
    except Exception:  # noqa: BLE001 — the files are written; the next drain applies the rows
        log.warning("library_rescrape_outbox_drain_failed", exc_info=True)
    disks = {disk.id: disk for disk in config.disks}
    for action in result.items:
        disk = disks.get(action.disk)
        folder = Path(action.path)
        if disk is None or not folder.is_dir():
            log.warning("library_rescrape_index_skipped", path=action.path, disk=action.disk)
            continue
        try:
            scan_and_stage_dir(
                conn,
                folder,
                disk,
                action.category,
                "show" if action.media_type == "tvshow" else "movie",
                disks=config.disks,
            )
            conn.commit()
        except Exception:  # noqa: BLE001 — idem: the next scan reads the folder
            log.warning("library_rescrape_index_stage_failed", path=action.path, exc_info=True)


def _name_half_renamed_back(config: Config, journal: DestructionPort | None) -> None:
    """Give the library folders a killed re-scrape left between two names their name back, before any is read.

    The index still holds the former name: read as they are, they would be media gone from their disks. A disk that
    cannot be read is said by the sweep and passed: a medium on another one is re-scraped all the same.

    Args:
        config: The configuration, whose disks are looked at; a sandbox's other disks are refused by the sweep.
        journal: The destructive journal, which receives one move line per folder named back.
    """
    from personalscraper.dispatch.crash_recovery import (  # noqa: PLC0415 — with the re-scrape alone
        ARTIFACT_TABLE,
        RootKind,
        Shape,
        SweepRoot,
        sweep_orphans,
    )

    sweep_orphans(
        [SweepRoot(disk.path, RootKind.MEDIA_TREE) for disk in config.disks],
        artifacts=[rule for rule in ARTIFACT_TABLE if rule.shape is Shape.CASE_RENAME],
        dry_run=False,
        config=config,
        destruction=journal,
    )


def _episode_repairer(
    config: Config, registry: ProviderRegistry, journal: DestructionPort | None
) -> Callable[[Path, int, int], StepReason | None]:
    """What asks again for the episodes' images of one show, its seasons listed once each.

    Args:
        config: Loaded configuration.
        registry: The metadata providers.
        journal: The destructive journal; without one, no image is written over.

    Returns:
        It, by the show's folder, the season and the episode.
    """
    from personalscraper.scraper.missing_images import ProvidersAsked, repair_missing_image  # noqa: PLC0415

    asked = ProvidersAsked()

    def repair(show_dir: Path, season: int, episode: int) -> StepReason | None:
        """Ask for one."""
        return repair_missing_image(
            show_dir,
            MissingPart.EPISODE_IMAGE,
            config=config,
            registry=registry,
            journal=journal,
            season=season,
            episode=episode,
            asked=asked,
        )

    return repair


def rescrape_library(
    config: Config,
    conn: sqlite3.Connection | None = None,
    disk_filter: str | None = None,
    category_filter: str | None = None,
    item_id: int | None = None,
    only: str | None = None,
    interactive: bool = False,
    dry_run: bool = True,
    max_items: int | None = None,
    *,
    event_bus: EventBus,
    registry: ProviderRegistry,
    run_uid: str | None = None,
    doomed: list[Path] | None = None,
    unread: list[Unread] | None = None,
    journal: DestructionPort | None = None,
) -> LibraryRescrapeResult:
    """Rescrape library items that need repair.

    Only repairs what is broken per item. Reuses existing scraper components.
    When *conn* is provided, candidate items are discovered by querying
    ``media_item WHERE nfo_status != 'valid' OR date_metadata_refreshed IS NULL``
    (indexer DB path).  When *conn* is ``None``, falls back to a filesystem walk
    of ``config.disks``.

    When *item_id* is set, exactly that item is targeted by DB look-up,
    bypassing the needs-rescrape predicate so that items with
    ``nfo_status='valid'`` can be force-rescraped.  *item_id* is mutually
    exclusive with *disk_filter* and *category_filter* (enforced by
    :func:`_collect_rescrape_candidates`).

    Args:
        config: Config with disk and category definitions.
        conn: Optional open SQLite connection to the indexer DB.  When supplied,
            items are found via DB query instead of a full filesystem walk.
        disk_filter: Only rescrape this disk (by disk.id). None = all.
        category_filter: Only rescrape this category_id. None = all.
        item_id: Target exactly this item by its indexer DB id, bypassing the
            needs-rescrape predicate and forcing its NFO's regeneration (see
            ``_rescrape_item``'s *force*).  Mutually exclusive with *disk_filter* and
            *category_filter*.  None = use standard candidate discovery.
        only: Only apply this action: "nfo", "artwork", "episodes". None = all.
        interactive: If True, prompt for low-confidence matches.
        dry_run: If True, preview without modifying files.
        max_items: Maximum items to process. None = unlimited.
        event_bus: Required :class:`EventBus` propagated to TMDB/TVDB
            transports so circuit-breaker trips during a long rescrape
            reach the run's push relay and RichConsole subscribers.
        registry: Configured :class:`ProviderRegistry` for resolving metadata
            clients (TMDB, TVDB).
        run_uid: The ``pipeline_run`` uid of the run that asked the rescrape, written on every
            journal row so a row can be tied to its run; ``None`` outside a run.
        doomed: When given, receives in a dry run each episode sidecar a real run would delete.
        unread: When given, receives what the run could not read: disks, folders, NFOs and the
            shows or seasons whose catalogue did not answer.
        journal: The destructive journal, given by the composition root, that every file the rescrape
            writes over or moves is recorded in; ``None`` records nothing (a preview).

    Returns:
        LibraryRescrapeResult with per-item actions. In a sandbox, an item outside
        the sandbox's marked, mounted roots is refused and reported as an error.
    """
    from personalscraper.scraper.artwork import ArtworkDownloader  # noqa: PLC0415
    from personalscraper.scraper.nfo_generator import NFOGenerator  # noqa: PLC0415

    scraper_config = config.scraper
    # Pass db_path so write-through outbox publishes land in the user-configured
    # DB rather than the default IndexerConfig().db_path (DESIGN §9.4).
    from personalscraper.written_files import WrittenFiles  # noqa: PLC0415

    written = WrittenFiles(config.app_db_path)
    nfo_gen = NFOGenerator(db_path=config.indexer.db_path, written=written)
    artwork_dl = ArtworkDownloader(
        dry_run=dry_run,
        artwork_language=scraper_config.artwork_language,
        db_path=config.indexer.db_path,
        written=written,
        registry=registry,
        journal=journal,
    )
    patterns = NamingPatterns()

    items: list[RescrapeAction] = []
    fixed_count = 0
    skipped_count = 0
    error_count = 0
    items_processed = 0
    start = datetime.now(tz=UTC).isoformat()

    unread = [] if unread is None else unread
    if not dry_run:
        _name_half_renamed_back(config, journal)
    candidates = _collect_rescrape_candidates(
        config, conn, disk_filter, category_filter, item_id=item_id, unread=unread
    )

    for media_dir, media_type, disk_id, category_id, external_ids_json in candidates:
        if max_items and items_processed >= max_items:
            break

        title, year = parse_title_year(media_dir.name)

        if dry_run:
            hidden = _unread_in(media_dir, media_type)
            unread.extend(hidden)
            # A folder that cannot be listed at all holds nothing a trial could examine.
            if any(one.entry == str(media_dir) for one in hidden):
                continue

        try:
            # Sandbox guard (a no-op in prod): a refusal lands in this item's error branch.
            assert_within_sandbox(config, media_dir)
            action = _rescrape_item(
                media_dir=media_dir,
                media_type=media_type,
                disk=disk_id,
                category=category_id,
                title=title,
                year=year,
                registry=registry,
                nfo_gen=nfo_gen,
                artwork_dl=artwork_dl,
                patterns=patterns,
                only=only,
                interactive=interactive,
                dry_run=dry_run,
                episode_default_name=scraper_config.episode_default_name,
                external_ids_json=external_ids_json,
                force=item_id is not None,
                journal=journal,
                run_uid=run_uid,
                doomed=doomed,
                unread=unread,
                app_db=config.app_db_path,
                repair_episode=_episode_repairer(config, registry, journal),
            )
        except Exception as exc:
            log.exception("library_rescrape_item_error", media_dir=str(media_dir), error=str(exc))
            unread.append(Unread(str(media_dir), UnreadReason.FAILED))
            items.append(
                RescrapeAction(
                    path=str(media_dir),
                    title=title,
                    media_type=media_type,
                    disk=disk_id,
                    category=category_id,
                    actions_taken=[],
                    actions_skipped=[],
                    errors=[str(exc)],
                    failures=[_failure(StepReasonCode.SCRAPE_FAILED, title, exc)],
                    tmdb_id=None,
                    id_source=None,
                    match_confidence=None,
                    rescraped_at=datetime.now(tz=UTC).isoformat(),
                )
            )
            error_count += 1
            items_processed += 1
            continue

        if action is None:
            pass  # Already OK — not tracked
        elif action.errors:
            items.append(action)
            error_count += 1
        elif action.actions_skipped:
            items.append(action)
            skipped_count += 1
        else:
            items.append(action)
            fixed_count += 1

        items_processed += 1

    return LibraryRescrapeResult(
        rescraped_at=start,
        disk_filter=disk_filter,
        category_filter=category_filter,
        only_filter=only,
        dry_run=dry_run,
        fixed_count=fixed_count,
        skipped_count=skipped_count,
        error_count=error_count,
        items=items,
        candidate_count=len(candidates),
    )
