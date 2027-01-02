"""``MediaSheets``: a medium's sheet and poster, the provider's facts crossed with the library's.

Reads over the index (``library.db``), the aired catalogue (``acquire.db``) and the
metadata providers. Every read is ``library.read``: each method is authorised by
``@requires`` before it opens anything.
"""

from __future__ import annotations

import mimetypes
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Final

from personalscraper.acquire.catalogue import CatalogueEpisode, ProviderLookup, with_aired_by
from personalscraper.acquire.follow_posters import FollowPosters, poster_for
from personalscraper.acquire.library_synopses import SynopsesReader, no_synopses, synopsis_for
from personalscraper.api.metadata import MediaDetails
from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.authorise import requires
from personalscraper.app.errors import AppNotFound, AppUnavailable, RefusalCode, provider_refusal
from personalscraper.app.library.catalogue import catalogue_key
from personalscraper.app.library.completeness import CatalogueView
from personalscraper.app.library.facts import (
    NOT_FOUND,
    EpisodeFact,
    MediaSheetFacts,
    ProviderSheet,
    ProviderSheetCache,
    SeasonSummaryFact,
    SheetClient,
    cast_of,
    cast_portraits_of,
    fetch_details,
    genres_of,
    hero_of,
    https_url,
    poster_of,
    refuse_not_found,
    status_of,
    trailer_key_of,
    with_tmdb_refs,
    youtube_key,
)
from personalscraper.app.library.folder_look import LOOK_WAIT_S, FolderLook, ImageJudge
from personalscraper.app.library.identity import MediaKind, Provider, ref_key
from personalscraper.app.library.listing import held_of, open_reader, resolve_media_folder
from personalscraper.app.library.provider_episodes import SHEET_WAIT_S, ProviderEpisodes
from personalscraper.app.owed.model import owed_part
from personalscraper.core.artwork_naming import artwork_inventory
from personalscraper.core.identity import MediaRef
from personalscraper.indexer.library_view import IndexItem, LibraryIndex
from personalscraper.logger import get_logger
from personalscraper.owed import OwedKindId
from personalscraper.reports.reasons import StepReason, StepReasonCode

if TYPE_CHECKING:
    from personalscraper.app.owed.reads import OwedThing

log = get_logger("app.library.sheets")

__all__ = ["POSTER_MAX_BYTES", "LocalPoster", "MediaSheets", "ProviderPoster"]

#: The largest poster file served, in bytes: a request reads it whole into memory, so a
#: file above this (no real poster is) is refused before it is read.
POSTER_MAX_BYTES: Final[int] = 20 * 1024 * 1024


class LocalPoster:
    """The poster file a medium's library folder holds, its bytes read only when asked for.

    The file's stamp (size, modification time) comes from its stat, so a caller whose own copy is
    still fresh answers without ``content`` ever touching the disk.

    Attributes:
        media_type: Its media type, from its extension (``image/jpeg``, ``image/png``).
        size: The file's size in bytes, or ``None`` when the poster was not read from a file.
        mtime_ns: The file's modification time in nanoseconds, or ``None`` likewise.
    """

    def __init__(
        self,
        media_type: str,
        content: bytes | None = None,
        *,
        path: Path | None = None,
        size: int | None = None,
        mtime_ns: int | None = None,
    ) -> None:
        """Hold a poster, given its bytes or the file they are read from.

        Args:
            media_type: Its media type.
            content: The bytes, when the caller already holds them.
            path: The file the bytes are read from on first use, when ``content`` is absent.
            size: The file's size in bytes.
            mtime_ns: The file's modification time in nanoseconds.
        """
        self.media_type = media_type
        self.size = size
        self.mtime_ns = mtime_ns
        self._content = content
        self._path = path

    @property
    def content(self) -> bytes:
        """The file's bytes, read now from the disk when they were not given.

        Raises:
            OSError: When the file can no longer be read.
        """
        if self._content is not None:
            return self._content
        if self._path is None:
            return b""
        return self._path.read_bytes()


@dataclass(frozen=True)
class ProviderPoster:
    """The provider's poster, answered when the folder's own file cannot be read.

    Attributes:
        url: The https poster URL the library's NFO names.
    """

    url: str


def _folder_poster(mount_path: str, folder: str) -> LocalPoster | None:
    """Read the item-level poster of one media folder, never anything outside it.

    The folder is resolved inside its disk (:func:`resolve_media_folder`), and the poster
    file (the name the artwork inventory recognises) must resolve directly inside the
    folder: a symlink or a ``..`` leading elsewhere is refused, whatever it reaches.

    Args:
        mount_path: The disk's mount point, as the index names it.
        folder: The media folder below it, as the index names it.

    Returns:
        The poster (its bytes not yet read), or ``None`` when the disk, the folder or the poster is
        not there or cannot be opened, when a path escapes, when a symlink loops, or when the poster
        exceeds ``POSTER_MAX_BYTES``.
    """
    resolved = resolve_media_folder(mount_path, folder)
    if resolved is None:
        return None
    _, directory = resolved
    try:
        name = artwork_inventory(directory)["poster"]
        if name is None:
            return None
        poster = (directory / name).resolve(strict=True)
        if poster.parent != directory or not poster.is_file():
            return None
        stat = poster.stat()
        if stat.st_size > POSTER_MAX_BYTES:
            return None
        # Opened, never read: the file is proved readable now, its bytes are read only if a caller asks.
        with poster.open("rb"):
            pass
    except (OSError, RuntimeError):
        # Python 3.12's strict resolve raises RuntimeError, not OSError, on a symlink loop.
        return None
    media_type, _ = mimetypes.guess_type(poster.name)
    return LocalPoster(
        media_type=media_type or "application/octet-stream", path=poster, size=stat.st_size, mtime_ns=stat.st_mtime_ns
    )


def _sheet_ids(
    held: IndexItem | None, answered: Mapping[str, str], provider: str, provider_id: str
) -> dict[str, int | str]:
    """Merge the ids the library's row holds with those the provider answered.

    The row's ids win; the provider's fill the gaps. Placeholders (``""``, ``"0"``) name nothing.

    Args:
        held: The live row holding the medium, or ``None``.
        answered: The provider's ``external_ids`` (text values).
        provider: The provider asked.
        provider_id: The id it was asked at.

    Returns:
        ``{"tvdb": int, "tmdb": int, "imdb": str}`` in that order, the absent ones left out.
    """
    known = {**answered, provider: provider_id}
    ids: dict[str, int | str] = {}
    for name in ("tvdb", "tmdb", "imdb"):
        if held is not None and name in held.ids:
            ids[name] = held.ids[name]
            continue
        raw = str(known.get(name) or "").strip()
        if name == "imdb" and raw:
            ids[name] = raw
        elif raw.isdigit() and raw != "0":
            ids[name] = int(raw)
    return ids


def _synopsis(held: IndexItem | None, details: MediaDetails, synopses: SynopsesReader) -> str | None:
    """Choose the synopsis a sheet shows: the configured language's first.

    An NFO written before its provider held the translation keeps the English text for good, while the add
    screen shows the French one of the same show. The provider's text in the configured language therefore
    speaks first; with none, the one the library's lists show (another provider's), the NFO, then whatever the
    provider holds.

    Args:
        held: The live row holding the medium, or ``None``.
        details: The provider's answer.
        synopses: Reads the texts held in the metadata language.

    Returns:
        The synopsis, or ``None`` when neither holds one.
    """
    if details.overview_localized and details.overview:
        return details.overview
    if held is None:
        return details.overview or None
    stored = synopsis_for(synopses([(held.kind, held.ids)]), held.kind, held.ids)
    return stored or held.overview or details.overview or None


def _crossed_trailer_and_rating(details: MediaDetails, crossed: MediaDetails) -> MediaDetails:
    """Fill a TVDB answer's missing trailer and rating from the TMDB answer for the same show.

    The trailer travels whole (URL, name, language) so its parts never mix two providers.

    Args:
        details: TVDB's answer.
        crossed: TMDB's answer for the same show.

    Returns:
        TVDB's answer with TMDB's trailer when TVDB has none, and TMDB's rating when TVDB
        has none.
    """
    trailer = details if details.trailer_url else crossed
    return replace(
        details,
        trailer_url=trailer.trailer_url,
        trailer_name=trailer.trailer_name,
        trailer_language=trailer.trailer_language,
        next_trailers=trailer.next_trailers,
        rating=details.rating if details.rating is not None else crossed.rating,
    )


def _still_there(details: MediaDetails, gone: Callable[[str], bool]) -> MediaDetails:
    """Pass over the trailers YouTube no longer has: the next one in order is offered, or none.

    Args:
        details: The provider's answer.
        gone: Says whether a video was removed, by its key.

    Returns:
        The answer, its trailer one that is not known to be gone.
    """
    listed = iter(details.next_trailers)
    while (key := trailer_key_of(details)) is not None and gone(key):
        following = next(listed, None)
        details = replace(
            details,
            trailer_url=following.url if following is not None else None,
            trailer_name=following.name if following is not None else None,
            trailer_language=following.language if following is not None else None,
        )
    return details


class MediaSheets:
    """A medium's sheet and its local poster.

    The provider's answers are cached for five minutes; the catalogue view is shared with
    the reads.
    """

    def __init__(
        self,
        *,
        index: LibraryIndex,
        view: CatalogueView,
        providers: ProviderLookup,
        clock: Callable[[], float] = time.time,
        language_posters: Callable[[], FollowPosters] = dict,
        language_synopses: SynopsesReader = no_synopses,
        owed: Callable[[IndexItem, set[str] | None], tuple[OwedThing, ...]] = lambda _held, _lacking: (),
        judging: Callable[[], ImageJudge | None] = lambda: None,
        look_wait_s: float = LOOK_WAIT_S,
        answered_by: Callable[[Mapping[str, int | str]], str | None] = lambda _ids: None,
        reread: Callable[[tuple[str, str], float | None], None] = lambda _key, _read_at: None,
        trailer_gone: Callable[[str], bool] = lambda _key: False,
    ) -> None:
        """Hold the index, the catalogue view and the providers; nothing is opened yet.

        Args:
            index: ``library.db``, read-only.
            view: The aired catalogue and the ownership checker (shared: closed by its owner).
            providers: Where the metadata provider clients are found; ``None`` for an unavailable one.
            clock: Epoch seconds; the provider cache's clock.
            language_posters: Reads the posters the follows hold; none by default.
            language_synopses: Reads the synopses held in the metadata language; none by default.
            owed: Reads what a filed medium still misses, from what its folder lacks now; nothing by default.
            judging: Gives, a sheet at a time, what judges its images: a show has one an episode, and those the daily
                look remembers need not be opened; by default each is read.
            look_wait_s: How long a sheet waits for its folder to be read, seconds.
            answered_by: Names the film a film's request brought in its place, by the ids of the one asked for;
                nothing by default.
            reread: Told the key and the reading's date of a show's catalogue a sheet answers from, to read an
                old one again behind it; nothing by default.
            trailer_gone: Says whether YouTube no longer has a video, by its key; never by default.
        """
        self._trailer_gone = trailer_gone
        self._reread = reread
        self._answered_by = answered_by
        self._owed = owed
        self._folder_look = FolderLook(judging, wait_s=look_wait_s)
        self._language_posters = language_posters
        self._language_synopses = language_synopses
        self._index = index
        self._view = view
        self._providers = providers
        self._sheets = ProviderSheetCache(clock)
        self._provider_episodes = ProviderEpisodes(providers, clock)

    @requires("readMediaSheet")
    def read_sheet(
        self, actor: Actor, ref: MediaRef, kind: MediaKind | None = None, *, ahead: bool = False
    ) -> MediaSheetFacts:
        """Read a medium's sheet: the provider's facts crossed with the library's.

        A medium the library does not hold is still answered (owned ``False``). One it holds is answered
        whatever its provider says: a provider down leaves its own facts unknown and the refusal beside them.

        A film and a show share provider numbers, so a caller that knows what it asks names the
        ``kind``: it is then the only kind the provider is asked, and a held row of the other kind
        is ANOTHER medium that happens to share the number, so the sheet reads the provider as the
        asked kind and is not owned. With no ``kind`` the show is asked first (an address that carries none).

        Args:
            actor: Who reads; authorised by ``@requires`` (``library.read``).
            ref: The medium.
            kind: ``"movie"`` or ``"show"`` when the caller knows it.
            ahead: Whether the sheet is read before anyone opens it: its library folder is then not looked at, so
                that a list read ahead opens no disk, and it is said to be still being read.

        Returns:
            The sheet's facts.

        Raises:
            AppNotFound: ``media.not_found`` when the library does not hold the id and the provider does not
                know it as that kind, or for an IMDb id it does not hold (no client reads a sheet by IMDb id).
            AppUnavailable: ``library.unavailable`` when ``library.db`` cannot be read;
                ``provider.unavailable`` when the provider is not configured or
                does not answer for a medium the library does not hold.
        """
        with open_reader(self._index) as reader:
            # Asked BY KIND: a TMDB or IMDb id names the movie holders first, so a show held beside a film
            # of the same number would never be seen by a ``show`` read.
            holders, folders = held_of(reader, ref, kind)
            live = [row for row in holders if row.item_id in folders]
            held = next((row for row in live if kind in (None, row.kind)), None)
            mounted = reader.mounted_media_folders(held.item_id) if held is not None else []
        refusal: RefusalCode | None = None
        # The id asked, until the row names the one its provider reads: an IMDb id the row holds alone has none.
        named, provider_id = ref_key(ref)
        provider = named.value
        try:
            provider, provider_id = self._provider_for(ref, held)
            answer = self.provider_sheet(provider, provider_id, held.kind if held is not None else kind)
        except (AppUnavailable, AppNotFound) as refused:
            if held is None:
                raise
            refusal = refused.code
            silent = MediaDetails(provider=provider, provider_id=provider_id)
            answer = ProviderSheet(details=silent, kind=held.kind, creators=())
        details = _still_there(answer.details, self._trailer_gone)
        ids = _sheet_ids(held, details.external_ids, provider, provider_id)
        is_show = answer.kind == "show"
        episodes: list[CatalogueEpisode] | None = None
        if is_show:
            key = catalogue_key(held.ids, held.canonical_provider) if held is not None else catalogue_key(ids, provider)
            if key is not None:
                episodes = self._view.episodes_at(key)
                if episodes is not None:
                    self._reread(key, self._view.read_at(key))
            if episodes is None and held is None:
                episodes = self.provider_episodes(provider, provider_id, details, wait_s=SHEET_WAIT_S)
        provider_poster = poster_of(details)
        poster_url = provider_poster or (https_url(held.poster_url) if held is not None else None)
        refreshed = held.date_provider_read if held is not None else None
        tmdb_tv = ids.get("tmdb") if is_show else None
        trailer_key = trailer_key_of(details)
        folder_read, lacks, trailer_filed, filed_from, owed = self._folder_facts(
            held, mounted, answer.kind, ahead=ahead
        )
        title = held.title if held is not None else details.title
        # THE ONE FILED IS WATCHED AT THE ADDRESS IT CAME FROM, save over a French one of the provider's: the engine
        # looks for a French trailer, then a subtitled one, further than the provider's list (operator, 2027-01-01).
        trailer = (trailer_key, details.trailer_name, details.trailer_language)
        filed_key = youtube_key(filed_from)
        preferred = details.trailer_language == "fr" or filed_key == trailer_key
        if filed_key is not None and not preferred and not self._trailer_gone(filed_key):
            trailer = (filed_key, title, "")
        return MediaSheetFacts(
            title=title,
            kind=answer.kind,
            # ONE YEAR FOR ONE MEDIUM, as its title: the library's own, which its folder, its card and Plex say.
            year=held.year if held is not None and held.year is not None else details.year,
            rating=details.rating,
            genres=genres_of(details),
            runtime=details.runtime_minutes,
            overview=_synopsis(held, details, self._language_synopses),
            directors=tuple(details.directors),
            creators=answer.creators,
            cast=cast_of(details),
            cast_portraits=cast_portraits_of(details),
            trailer_key=trailer[0],
            trailer_name=trailer[1],
            trailer_language=trailer[2],
            ids=ids,
            status=status_of(details),
            owned=held is not None,
            answered_by=self._answered_by(ids) if held is None and not is_show else None,
            episodes=self._episode_facts(episodes) if is_show else None,
            seasons=self._season_summaries(details, episodes) if is_show else None,
            tmdb_television_id=str(tmdb_tv) if tmdb_tv is not None else None,
            poster_url=poster_url,
            local_poster=held is not None and held.has_local_poster,
            poster_high_definition_url=provider_poster,
            hero_url=hero_of(details),
            metadata_refreshed_at=datetime.fromtimestamp(refreshed).date() if refreshed is not None else None,
            # THE TRAILER THE ENGINE FILED (row 409, D17), from an address nothing records any more: « no trailer
            # from the provider » was said over a folder holding one.
            trailer_filed=trailer[0] is None and trailer_filed,
            lacks=lacks,
            folder_being_read=not folder_read,
            held_ids=dict(held.ids) if held is not None else {},
            language_poster_url=poster_for(self._language_posters(), answer.kind, held.ids if held else ids),
            provider_refusal=refusal,
            owed=owed,
            director_people=tuple(details.director_refs),
            creator_people=tuple(details.creator_refs),
            studios=tuple(details.studios),
            networks=tuple(details.networks),
            saga=details.collection,
        )

    @requires("readMediaPoster")
    def read_local_poster(
        self, actor: Actor, ref: MediaRef, kind: MediaKind | None = None
    ) -> LocalPoster | ProviderPoster:
        """Read the poster file of the library folder holding a medium.

        The folder is the index's (the row the sheet reads: the lowest holding row with
        live files), on a disk the index says is mounted; the file is resolved now, never
        named by the request. A held medium whose file cannot be read (disk unmounted, file
        gone) is answered its provider's poster URL when its NFO names one.

        Args:
            actor: Who reads; authorised by ``@requires`` (``library.read``).
            ref: The medium.
            kind: ``"movie"`` or ``"show"`` when the caller knows it: only a row of that kind is read.

        Returns:
            The folder's poster (its bytes read on demand) and media type; else the provider's URL.

        Raises:
            AppNotFound: ``media.not_found`` when no row holding the id has a live file, or
                when none of its folders holds a poster that can be read inside it and the NFO
                names no provider URL.
            AppUnavailable: ``library.unavailable`` when ``library.db`` cannot be read.
        """
        provider, _ = ref_key(ref)
        with open_reader(self._index) as reader:
            holders, folders = held_of(reader, ref, kind)
            live = [row for row in holders if row.item_id in folders]
            mounted = reader.mounted_media_folders(live[0].item_id) if live else []
        for mount_path, folder in mounted:
            poster = _folder_poster(mount_path, folder)
            if poster is not None:
                return poster
        provider_url = https_url(live[0].poster_url) if live else None
        # Only an https address is handed to a browser as a redirect: the NFO is a file, not a trusted input.
        if provider_url is not None and provider_url.startswith("https://"):
            return ProviderPoster(url=provider_url)
        raise refuse_not_found(provider.value)

    # ------------------------------------------------------------------ the sheet's parts

    def _folder_facts(
        self, held: IndexItem | None, mounted: Sequence[tuple[str, str]], kind: MediaKind, *, ahead: bool
    ) -> tuple[bool, tuple[StepReason, ...], bool, str | None, tuple[OwedThing, ...]]:
        """Say what a held medium's folder lacks, and what is asked for again.

        Args:
            held: The live row holding the medium, or ``None``: nothing then lacks.
            mounted: Its media folders on mounted disks.
            kind: What it is.
            ahead: Whether nobody has opened the sheet: the folder is not looked at.

        Returns:
            Whether the folder was read in time, what it lacks, whether it holds a trailer, the address that one came
            from, and what the medium is owed: only what is recorded of it while its folder is not read.
        """
        if held is None:
            return True, (), False, None, ()
        found = None if ahead else self._folder_look.look(mounted, kind)
        if found is None:
            return False, (), False, None, self._owed(held, None)
        if found.lacks is None:
            # UNREAD IS NOT COMPLETE: its disk is away, or its folder is not where the index says.
            unread = StepReason(StepReasonCode.SCRAPE_FOLDER_UNREADABLE, {"name": held.title})
            return True, (unread,), found.trailer, found.trailer_url, self._owed(held, None)
        lacking = {part for one in found.lacks if (part := owed_part(one)) is not None}
        if not found.trailer:
            lacking.add(OwedKindId.TRAILER.value)
        return True, found.lacks, found.trailer, found.trailer_url, self._owed(held, lacking)

    def _provider_for(self, ref: MediaRef, held: IndexItem | None) -> tuple[str, str]:
        """Choose the provider and id a sheet is read at.

        TVDB and TMDB ids are read where the wire names them. An IMDb id is read at the held
        row's TVDB id for a show or TMDB id for a movie (then the other one).

        Args:
            ref: The medium.
            held: The live row holding it, or ``None``.

        Returns:
            ``(provider, id as text)``.

        Raises:
            AppNotFound: ``media.not_found`` for an IMDb id no live row resolves, or whose row holds no other id.
        """
        provider, provider_id = ref_key(ref)
        if provider is not Provider.IMDB:
            return provider.value, provider_id
        if held is not None:
            order = ("tvdb", "tmdb") if held.kind == "show" else ("tmdb", "tvdb")
            for name in order:
                if name in held.ids:
                    return name, str(held.ids[name])
        raise refuse_not_found(Provider.IMDB.value)

    def provider_sheet(self, provider: str, provider_id: str, kind: MediaKind | None) -> ProviderSheet:
        """Read a provider's answer, through the five-minute cache.

        A TVDB show is crossed with TMDB through its TMDB id for what TVDB does not give:
        the creators, whom it never names (operator ruling 2026-08-04), the trailer and the
        rating (TVDB has neither, and the interface opens a show at TVDB first). Fail-soft:
        a failed cross leaves those facts unknown and the sheet answers from TVDB alone. Such
        an answer is not kept: the next read asks again, and is whole once TMDB is back.

        Args:
            provider: ``"tvdb"`` or ``"tmdb"``.
            provider_id: The id at that provider.
            kind: The medium's kind when the library or the caller knows it; the only kind asked.

        Returns:
            The answer. The cache keeps a film and a show of one number apart; with no ``kind``
            a cached show answers first, as the provider asks it first.
        """
        for asked in (kind,) if kind is not None else ("show", "movie"):
            cached = self._sheets.get((provider, provider_id, asked))
            if cached is not None:
                return cached
        details, answered = fetch_details(self._providers.get(provider), provider, provider_id, kind)
        creators = tuple(details.creators)
        tmdb_id = details.external_ids.get("tmdb", "").strip()
        tmdb = self._providers.get("tmdb")
        whole = True
        lacking = not creators or not details.trailer_url or details.rating is None
        if answered == "show" and lacking and provider == "tvdb" and tmdb_id not in ("", "0"):
            if isinstance(tmdb, SheetClient):
                try:
                    crossed = tmdb.get_tv(tmdb_id)
                except Exception as exc:  # noqa: BLE001 — fail-soft: the crossed facts stay unknown
                    log.debug("app.library.creator_cross_failed", tmdb_id=tmdb_id, error=str(exc))
                    whole = getattr(exc, "http_status", None) == NOT_FOUND
                else:
                    creators = creators or tuple(crossed.creators)
                    details = with_tmdb_refs(_crossed_trailer_and_rating(details, crossed), crossed)
        answer = ProviderSheet(details=details, kind=answered, creators=creators)
        if whole:
            self._sheets.put((provider, provider_id, answered), answer)
        return answer

    def provider_episodes(
        self, provider: str, provider_id: str, details: MediaDetails, *, wait_s: float | None = None
    ) -> list[CatalogueEpisode] | None:
        """Read the episodes of a show the library does not hold, which no catalogue refresh stores.

        Args:
            provider: ``"tvdb"`` or ``"tmdb"``.
            provider_id: The show's id at that provider.
            details: What the provider answered of it, whose seasons are read.
            wait_s: How long its answer is waited for, seconds; ``None`` waits for it.

        Returns:
            Its episodes, or ``None`` when the provider does not say them, or not yet.
        """
        seasons = [season.season_number for season in details.seasons]
        found = self._provider_episodes.read(provider, provider_id, seasons, wait_s=wait_s) if seasons else None
        return None if found is None else with_aired_by(details.series_status, found)

    def listed_episodes(self, provider: str, provider_id: str, details: MediaDetails) -> list[CatalogueEpisode] | None:
        """Read the episodes of a show the library does not hold, for an answer that is made of them alone.

        Args:
            provider: ``"tvdb"`` or ``"tmdb"``.
            provider_id: The show's id at that provider.
            details: What the provider answered of it, whose seasons are read.

        Returns:
            Its episodes, or ``None`` when the provider lists none.

        Raises:
            AppUnavailable: ``provider.unavailable`` or ``provider.key_refused``, the provider did not answer: an
                empty list said that the show had no season, and the page kept it.
        """
        found = self.provider_episodes(provider, provider_id, details)
        failure = self._provider_episodes.failure_of(provider, provider_id)
        if found is None and failure is not None:
            raise provider_refusal(provider, failure) from failure
        return found

    @staticmethod
    def _episode_facts(episodes: Sequence[CatalogueEpisode] | None) -> dict[int, tuple[EpisodeFact, ...]] | None:
        """Group the catalogue's episodes by season for the sheet.

        Args:
            episodes: The show's catalogue, or ``None`` when never fetched.

        Returns:
            ``{season: episodes}``, or ``None`` when the catalogue is unknown.
        """
        if episodes is None:
            return None
        grouped: dict[int, list[EpisodeFact]] = {}
        for ep in episodes:
            grouped.setdefault(ep.season, []).append(EpisodeFact(ep.episode, ep.title, ep.air_date))
        return {season: tuple(grouped[season]) for season in sorted(grouped)}

    @staticmethod
    def _season_summaries(
        details: MediaDetails, episodes: Sequence[CatalogueEpisode] | None
    ) -> tuple[SeasonSummaryFact, ...]:
        """List a show's seasons as the provider knows them.

        Args:
            details: The provider's details (its ``seasons``).
            episodes: The show's catalogue, for each season's first air date, or ``None``.

        Returns:
            One summary per provider season; a count of 0 reads « not said ».
        """
        first: dict[int, date] = {}
        for ep in episodes or []:
            if ep.air_date is not None and (ep.season not in first or ep.air_date < first[ep.season]):
                first[ep.season] = ep.air_date
        return tuple(
            SeasonSummaryFact(
                number=season.season_number,
                episodes=season.episode_count or None,
                air_date=first.get(season.season_number),
            )
            for season in sorted(details.seasons, key=lambda s: s.season_number)
        )
