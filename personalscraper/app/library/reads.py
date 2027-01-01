"""``LibraryReads``: the library's listing and membership reads (K1 § C.3).

Reads over the index (``library.db``) and the aired catalogue (``acquire.db``). Every read
is ``library.read``: each method is authorised by ``@requires`` before it opens anything,
the same door the v1 perimeter holds; nothing filters by right past it.

Identity is the provider id (Q15): a medium is read by the id the wire names, never by
its title. An id held by two rows, or by one row in two media folders, is a duplicate;
the reads never merge one, they count it.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path, PurePath, PurePosixPath
from types import MappingProxyType
from typing import Final, Literal

from personalscraper.acquire.catalogue import CatalogueEpisode
from personalscraper.acquire.follow_posters import FollowPosters, OriginalLanguages, original_language_for, poster_for
from personalscraper.acquire.library_synopses import Synopses, SynopsesReader, no_synopses, synopsis_for
from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.authorise import requires
from personalscraper.app.accounts.rights import Right
from personalscraper.app.errors import AppBadRequest, AppNotFound, RefusalCode
from personalscraper.app.library.catalogue import (
    Completeness,
    aired_of_season,
    completeness,
    missing_pairs,
    off_catalogue,
)
from personalscraper.app.library.completeness import CatalogueView
from personalscraper.app.library.copies import SubtitleTrack, VideoTracks, read_folder, tracks_of, unplaced_subtitles
from personalscraper.app.library.facts import https_url, refuse_not_found
from personalscraper.app.library.files import MediumFiles, measure_folders
from personalscraper.app.library.identity import MediaKind, Provider, ref_key
from personalscraper.app.library.listing import (
    LibrarySort,
    deletable_folder,
    held_of,
    open_reader,
    ordered_by_missing,
    page_of,
)
from personalscraper.app.library.sheets import MediaSheets
from personalscraper.app.tunnels.on_its_way import NOTHING_COMING, Coming, brought
from personalscraper.core.identity import MediaRef
from personalscraper.core.media_types import is_extras_path
from personalscraper.core.sqlite import is_mounted
from personalscraper.core.title_search import says_something
from personalscraper.indexer.library_view import (
    LIBRARY_PAGE_SIZE,
    MARKED_ORDERS,
    IndexItem,
    LibraryIndex,
    ListingIndex,
    ListingOrder,
    UnidentifiedItem,
)

__all__ = [
    "LIBRARY_PAGE_SIZE",
    "RECENT_LIMIT",
    "CategoryCount",
    "IncompleteEntry",
    "LibraryEntry",
    "LibraryPage",
    "LibraryReads",
    "LibrarySort",
    "ListingIndex",
    "Membership",
    "MediumFiles",
    "SeasonFacts",
    "SeasonsFacts",
    "UnidentifiedItem",
]

#: Rows the « recently added » strip carries.
RECENT_LIMIT: Final[int] = 12


@dataclass(frozen=True)
class LibraryEntry:
    """One library entry, as a listing serves it: facts, never a pre-formatted line.

    Attributes:
        title: The title the library files it under.
        year: The year, or ``None``.
        kind: ``"movie"`` or ``"show"``.
        category_id: The engine's leaf category id.
        overview: The synopsis in the metadata language where one is held, else the NFO's, or ``None``.
        ids: Every provider id (at least one), TVDB/TMDB as integers, IMDb as text.
        poster_url: The provider poster URL the NFO names, or ``None``.
        local_poster: Whether the folder holds a poster file of its own (a poster file seen, whatever
            ``poster_url`` says): the v1 image route serves it.
        language_poster_url: The poster a follow of this medium holds, drawn when its folder holds no file; ``None``
            when no follow holds one.
    """

    title: str
    year: int | None
    kind: Literal["movie", "show"]
    category_id: str
    overview: str | None
    ids: Mapping[str, int | str]
    poster_url: str | None
    local_poster: bool = False
    language_poster_url: str | None = None


@dataclass(frozen=True)
class LibraryPage:
    """One page of the listing.

    Attributes:
        total: The library's count when nothing filters, else ``matching``.
        matching: How many entries the question matches — what the page is a page of.
        loaded: How many entries the library holds, whatever is filtered.
        items: The page's entries.
    """

    total: int
    matching: int
    loaded: int
    items: tuple[LibraryEntry, ...]


@dataclass(frozen=True)
class CategoryCount:
    """How many live entries one engine leaf category holds.

    Attributes:
        category_id: The leaf category id.
        count: Its live entries.
    """

    category_id: str
    count: int


@dataclass(frozen=True)
class IncompleteEntry:
    """A show missing aired episodes.

    Attributes:
        entry: The show.
        owned: Its aired episodes the library holds.
        aired: Its aired episodes.
        on_its_way: Of those not held, the ones a release taken or a journey brings, or of a season asked whole.
        only_asked: Of those, the ones asked, that no release is taken for yet.
    """

    entry: LibraryEntry
    owned: int
    aired: int
    on_its_way: int = 0
    only_asked: int = 0


@dataclass(frozen=True)
class Membership:
    """What the library holds of one medium, named by a provider id.

    Attributes:
        in_library: Whether some live row holds the id.
        rows: How many holdings the id names — rows, and the extra media folders of a row
            spread over several; two or more is a duplicate.
        incomplete: Whether it is a show the library holds with aired episodes missing.
        ids: The held row's provider ids, or ``None`` when no live row holds it.
        kind: The held row's kind, or ``None`` when no live row holds it.
    """

    in_library: bool
    rows: int
    incomplete: bool
    ids: Mapping[str, int | str] | None
    kind: Literal["movie", "show"] | None


@dataclass(frozen=True)
class SeasonFacts:
    """One season of a show, as the catalogue and the library know it.

    Attributes:
        number: The season number.
        episodes: How many episodes the catalogue lists, or ``None`` when never catalogued.
        air_date: The season's first catalogued air date, or ``None``.
        off_catalogue: Held episode numbers the catalogue does not list.
    """

    number: int
    episodes: int | None
    air_date: date | None
    off_catalogue: tuple[int, ...]


@dataclass(frozen=True)
class SeasonsFacts:
    """A show's seasons, what the library holds of them and what has aired.

    Attributes:
        seasons: The catalogued seasons and the held ones, by number.
        owned: The held episode numbers per season.
        aired: The aired count per season; ``None`` when nothing dated says.
        tally: The show's aired episodes and, of those, the held ones — ``completeness()``, the very
            figure the « Incomplets » row prints; ``None`` when the show was never catalogued.
        held_aired: Per season, how many of its aired episodes are held (``completeness()`` on the
            season); ``None`` where ``aired`` is ``None``.
        missing: Per season, the numbers of the aired episodes not held, ascending (empty for a season
            with nothing aired, the specials, and a show never catalogued).
        on_its_way: Per season, those of the missing ones a release taken or a journey brings, or asked and not taken.
        only_asked: Of those, per season, the ones no release is taken for yet.
        asked: The seasons asked whole whose request stands, no release taken yet.
        searching: The seasons a search or a take waits or runs for now, whole or for one of their episodes.
    """

    seasons: tuple[SeasonFacts, ...]
    owned: Mapping[int, tuple[int, ...]]
    aired: Mapping[int, int | None]
    tally: Completeness | None
    held_aired: Mapping[int, int | None]
    missing: Mapping[int, tuple[int, ...]]
    on_its_way: Mapping[int, tuple[int, ...]] = MappingProxyType({})
    only_asked: Mapping[int, tuple[int, ...]] = MappingProxyType({})
    asked: tuple[int, ...] = ()
    searching: tuple[int, ...] = ()


def _named(rows: Iterable[IndexItem]) -> list[tuple[str, Mapping[str, int | str]]]:
    """Name some rows as :data:`SynopsesReader` asks: the kind and the ids of each."""
    return [(row.kind, row.ids) for row in rows]


def _entry(row: IndexItem, posters: FollowPosters, synopses: Synopses) -> LibraryEntry:
    """Serve an index row as a library entry.

    Args:
        row: The row.
        posters: The posters the follows hold, read once for the listing.
        synopses: The texts held in the metadata language, read once for the listing; the NFO's stands where
            none is held.

    Returns:
        The entry.
    """
    return LibraryEntry(
        language_poster_url=poster_for(posters, row.kind, row.ids),
        title=row.title,
        year=row.year,
        kind=row.kind,
        category_id=row.category_id,
        overview=synopsis_for(synopses, row.kind, row.ids) or row.overview,
        ids=row.ids,
        poster_url=https_url(row.poster_url),
        local_poster=row.local_poster,
    )


def _by_season(pairs: set[tuple[int, int]]) -> dict[int, tuple[int, ...]]:
    """Group ``(season, episode)`` pairs by season.

    Args:
        pairs: The pairs.

    Returns:
        ``{season: sorted episode numbers}``, by season.
    """
    grouped: dict[int, list[int]] = {}
    for season, episode in pairs:
        grouped.setdefault(season, []).append(episode)
    return {season: tuple(sorted(grouped[season])) for season in sorted(grouped)}


class LibraryReads:
    """The library's listing, membership and seasons reads.

    The index is opened read-only for each read (a WAL read takes no lock); the catalogue
    view is shared with the sheets.
    """

    def __init__(
        self,
        *,
        index: LibraryIndex,
        view: CatalogueView,
        sheets: MediaSheets,
        clock: Callable[[], float] = time.time,
        language_posters: Callable[[], FollowPosters] = dict,
        language_synopses: SynopsesReader = no_synopses,
        original_languages: Callable[[], OriginalLanguages] = dict,
        disks: Mapping[str, Path] = MappingProxyType({}),
        mounted: Callable[[Path], bool] = is_mounted,
        on_its_way: Callable[[Actor], Coming] = lambda _reader: NOTHING_COMING,
    ) -> None:
        """Hold the index, the catalogue view and the sheets; nothing is opened yet.

        Args:
            index: ``library.db``, read-only.
            view: The aired catalogue and the ownership checker (shared: closed by its owner).
            sheets: The sheets, whose provider cache a show's seasons check an id against.
            clock: Epoch seconds; « today » for the aired counts.
            language_posters: Reads the posters the follows hold, once per
                listing; none by default.
            language_synopses: Reads the synopses held in the metadata language for a listing's rows; none by
                default.
            original_languages: Reads the original languages the follows hold, for the tracks that say « VO »; none
                by default.
            disks: Where each configured disk is, by its id.
            mounted: Whether a disk is there.
            on_its_way: Reads what is on its way to the library, as an account reads it; nothing is without it.
        """
        self._on_its_way = on_its_way
        self._disks = disks
        self._mounted = mounted
        self._language_synopses = language_synopses
        self._original_languages = original_languages
        self._language_posters = language_posters
        self._index = index
        self._view = view
        self._media_sheets = sheets
        self._clock = clock

    def _today(self) -> date:
        """« Today » by :class:`LibraryReads`' clock, local time."""
        return date.fromtimestamp(self._clock())

    # ------------------------------------------------------------------ reads

    @requires("readLibraryItems")
    def read_unidentified(self, actor: Actor) -> tuple[UnidentifiedItem, ...]:
        """Read the library folders no provider id names: on no listing, shown apart.

        Args:
            actor: Who reads; authorised by ``@requires`` (``library.read``).

        Returns:
            The folders, by title, each with its path and whether its disk is away: its folders stay listed as the
            last scan that read it saw them, and none can be identified until it is back. The path is served to
            ``pipeline.control`` alone, which identifies them; ``None`` to anyone else.

        Raises:
            AppUnavailable: ``library.unavailable`` when ``library.db`` cannot be read.
        """
        with open_reader(self._index) as reader:
            found = reader.unidentified_items()
        named = {one.disk for one in found if one.disk is not None and one.disk in self._disks}
        away = {disk for disk in named if not self._mounted(self._disks[disk])}
        # NO PATH OF THE MACHINE TO WHOEVER CANNOT ACT ON THE FOLDER (no right, not visible).
        located = actor.holds(Right.PIPELINE_CONTROL)
        return tuple(replace(one, disk_away=one.disk in away, folder=one.folder if located else None) for one in found)

    @requires("readLibraryItems")
    def read_items(
        self,
        actor: Actor,
        *,
        category: Sequence[str] | None,
        sort: LibrarySort,
        reversed_: bool,
        query: str | None,
        page: int,
    ) -> LibraryPage:
        """Read one page of the library.

        Args:
            actor: Who reads; authorised by ``@requires`` (``library.read``).
            category: The engine leaf categories to keep; ``None`` or empty keeps every one.
            sort: The order.
            reversed_: Whether to read it the other way round.
            query: The search text, looked for in every title of a medium by the one rule of every
                list (:mod:`~personalscraper.core.title_search`), the best answers first; ``None``, blank or bare
                punctuation matches every entry.
            page: The page, zero based.

        Returns:
            The page and its three counts.

        Raises:
            AppBadRequest: ``request.invalid`` on a negative page.
            AppUnavailable: ``library.unavailable`` when ``library.db`` cannot be read.
        """
        if page < 0:
            raise AppBadRequest("The page is negative.", code=RefusalCode.REQUEST_INVALID, params={"fields": ["page"]})
        wanted = set(category or ())
        posters = self._language_posters()
        if sort is not LibrarySort.MISSING:
            with open_reader(self._index) as reader:
                listed = reader.page(
                    categories=frozenset(wanted),
                    query=query,
                    order=ListingOrder(sort.value),
                    reversed_=reversed_,
                    page=page,
                )
            synopses = self._language_synopses(_named(listed.items))
            return LibraryPage(
                total=listed.total,
                matching=listed.matching,
                loaded=listed.loaded,
                items=tuple(_entry(row, posters, synopses) for row in listed.items),
            )
        # « Missing » crosses the aired catalogue (``acquire.db``): the one order SQL over
        # ``library.db`` cannot compute, read over every live row in Python.
        today = self._today()
        with open_reader(self._index) as reader:
            rows = reader.live_items()
            measured = self._view.library_completeness(reader, rows, today)
            answers = reader.answers(query) if query is not None and says_something(query) else None
        selected = [
            row
            for row in rows
            if (not wanted or row.category_id in wanted) and (answers is None or row.item_id in answers)
        ]
        filtered = bool(wanted) or answers is not None

        def missing_of(row: IndexItem) -> int | None:
            """The aired episodes a row lacks, or ``None`` when nothing says."""
            counts = measured.get(row.item_id)
            return counts.missing if counts is not None else None

        result = ordered_by_missing(selected, reversed_, missing_of)
        if answers is not None:
            result = sorted(result, key=lambda row: answers[row.item_id])
        shown = page_of(result, page)
        synopses = self._language_synopses(_named(shown))
        return LibraryPage(
            total=len(result) if filtered else len(rows),
            matching=len(result),
            loaded=len(rows),
            items=tuple(_entry(row, posters, synopses) for row in shown),
        )

    @requires("readLibraryIndex")
    def read_index(
        self,
        actor: Actor,
        *,
        category: Sequence[str] | None,
        sort: LibrarySort,
        reversed_: bool,
        query: str | None,
    ) -> ListingIndex | None:
        """Read where each letter or month starts in the listing :meth:`read_items` pages.

        Args:
            actor: Who reads; authorised by ``@requires`` (``library.read``).
            category: The engine leaf categories to keep; ``None`` or empty keeps every one.
            sort: The order.
            reversed_: Whether to read it the other way round.
            query: The search text; ``None`` or blank matches every entry.

        Returns:
            The marks, or ``None`` for a search and for an order no landmark runs through (« missing », the year,
            the kind): none of them is something a reader looks a title up by.

        Raises:
            AppUnavailable: ``library.unavailable`` when ``library.db`` cannot be read.
        """
        if sort is LibrarySort.MISSING or says_something(query) or ListingOrder(sort.value) not in MARKED_ORDERS:
            return None
        with open_reader(self._index) as reader:
            return reader.index(
                categories=frozenset(category or ()), order=ListingOrder(sort.value), reversed_=reversed_
            )

    @requires("readLibraryCategories")
    def read_categories(self, actor: Actor) -> list[CategoryCount]:
        """Count the live entries of each engine leaf category.

        Args:
            actor: Who reads; authorised by ``@requires`` (``library.read``).

        Returns:
            One count per leaf holding at least one entry, by category id.

        Raises:
            AppUnavailable: ``library.unavailable`` when ``library.db`` cannot be read.
        """
        with open_reader(self._index) as reader:
            counts = reader.category_counts()
        return [CategoryCount(category_id=leaf, count=counts[leaf]) for leaf in sorted(counts)]

    @requires("readLibraryRecent")
    def read_recent(self, actor: Actor) -> list[LibraryEntry]:
        """Read the most recently added entries.

        Args:
            actor: Who reads; authorised by ``@requires`` (``library.read``).

        Returns:
            The :data:`RECENT_LIMIT` newest live entries, newest first.

        Raises:
            AppUnavailable: ``library.unavailable`` when ``library.db`` cannot be read.
        """
        with open_reader(self._index) as reader:
            rows = reader.recent(RECENT_LIMIT)
        posters = self._language_posters()
        synopses = self._language_synopses(_named(rows))
        return [_entry(row, posters, synopses) for row in rows]

    @requires("readLibraryIncomplete")
    def read_incomplete(self, actor: Actor) -> list[IncompleteEntry]:
        """Read the library's shows missing aired episodes, library-wide.

        A show never catalogued is not listed: its completeness is unknown, never « complete »
        nor « incomplete ».

        Args:
            actor: Who reads; authorised by ``@requires`` (``library.read``).

        Returns:
            The shows whose aired episodes outnumber the held ones, most missing first, then
            most recently added.

        Raises:
            AppUnavailable: ``library.unavailable`` when ``library.db`` cannot be read.
        """
        coming = self._on_its_way(actor)
        with open_reader(self._index) as reader:
            rows = reader.live_items(kind="show")
            measured = self._view.library_completeness(reader, rows, self._today())
        posters = self._language_posters()
        synopses = self._language_synopses(_named(rows))
        found: list[tuple[int, IncompleteEntry]] = []
        for row in rows:
            counts = measured.get(row.item_id)
            if counts is not None and counts.missing > 0:
                found.append(
                    (
                        counts.missing,
                        IncompleteEntry(
                            _entry(row, posters, synopses),
                            counts.owned,
                            counts.aired,
                            *self._count_coming(row, coming),
                        ),
                    )
                )
        found.sort(key=lambda pair: -pair[0])
        return [entry for _, entry in found]

    def _count_coming(self, row: IndexItem, coming: Coming) -> tuple[int, int]:
        """Count a show's missing episodes something brings.

        Args:
            row: The show's row.
            coming: What is on its way.

        Returns:
            The count, and how many of them are only asked; its catalogue is read only for a show something is on
            its way for.
        """
        units = coming.of(row.ids)
        if not units:
            return 0, 0
        lacking = missing_pairs(self._view.catalogue_of(row) or [], self._view.owned_pairs(row), self._today())
        on_their_way = brought(units, lacking)
        return len(on_their_way), len(on_their_way - brought(coming.taken(row.ids), lacking))

    @requires("readLibraryMembership")
    def read_membership(self, actor: Actor, ref: MediaRef) -> Membership:
        """Say what the library holds of one medium.

        Args:
            actor: Who reads; authorised by ``@requires`` (``library.read``).
            ref: The medium, by the one id the wire names.

        Returns:
            The membership. ``rows`` counts every holding row (a 0-file phantom included)
            plus the extra media folders of a row spread over several.

        Raises:
            AppUnavailable: ``library.unavailable`` when ``library.db`` cannot be read.
        """
        with open_reader(self._index) as reader:
            holders, folders = held_of(reader, ref)
        rows = sum(max(1, len(folders.get(row.item_id, ()))) for row in holders)
        live = [row for row in holders if row.item_id in folders]
        if not live:
            return Membership(in_library=False, rows=rows, incomplete=False, ids=None, kind=None)
        held = live[0]
        measured = self._view.completeness(held, self._today())
        return Membership(
            in_library=True,
            rows=rows,
            incomplete=measured is not None and measured.missing > 0,
            ids=held.ids,
            kind=held.kind,
        )

    @requires("readMediaFiles")
    def read_files(self, actor: Actor, ref: MediaRef) -> MediumFiles:
        """Measure the files a deletion of one medium would remove: its media folders, as they stand on disk.

        Args:
            actor: Who reads; authorised by ``@requires`` (``library.read``).
            ref: The medium, by the one id the wire names.

        Returns:
            Its videos by name, size and tracks and the other files of its folders counted and
            summed. A folder the deletion would not touch (on a disk that is not mounted or on no
            mounted volume, outside its disk, behind a symlink) or that cannot be read is
            counted ``unread``, never empty. An id held more than once reads every holder's
            folders, each directory once.

        Raises:
            AppNotFound: ``media.not_found`` when no row holding the id has a live file.
            AppUnavailable: ``library.unavailable`` when ``library.db`` cannot be read.
        """
        provider, provider_id = ref_key(ref)
        with open_reader(self._index) as reader:
            holders, folders = held_of(reader, ref)
            live = [row for row in holders if row.item_id in folders]
            if not live:
                raise AppNotFound(
                    "No library row holds this id.",
                    code=RefusalCode.MEDIA_NOT_FOUND,
                    params={"provider": provider.value, "providerId": provider_id},
                )
            mounted = {row.item_id: reader.mounted_media_folders(row.item_id) for row in live}
            copies = [(row, copy) for row in live for copy in reader.item_copies(row.item_id)]
        # One directory once, whichever spelling reached it (NFC / NFD are one folder on APFS).
        found: dict[tuple[int, int], Path] = {}
        read_at: dict[tuple[str | None, str], Path] = {}
        unresolved = 0
        for row in live:
            unmounted = max(0, len(folders[row.item_id]) - len(mounted[row.item_id]))
            unresolved += unmounted
            for mount_path, folder in mounted[row.item_id]:
                resolved = deletable_folder((mount_path, folder))
                if resolved is None:
                    unresolved += 1
                    continue
                try:
                    stat = os.stat(resolved[1])
                except OSError:
                    unresolved += 1
                    continue
                read_at[mount_path, folder] = found.setdefault((stat.st_dev, stat.st_ino), resolved[1])
        tracks: dict[Path, dict[str, VideoTracks]] = {}
        unplaced: dict[Path, tuple[SubtitleTrack, ...]] = {}
        no_episode: list[str] = []
        languages = self._original_languages()
        for row, copy in copies:
            kind = row.kind
            directory = next((read_at[at] for one in copy.spellings if (at := (copy.mount_path, one)) in read_at), None)
            content = read_folder(directory) if directory is not None else None
            if directory is not None and content is not None:
                tracks.setdefault(directory, {}).update(
                    tracks_of(copy, content, kind, original_language_for(languages, kind, row.ids))
                )
                unplaced[directory] = unplaced_subtitles(content, kind)
                no_episode += [
                    PurePosixPath(one.name).name
                    for one in copy.files
                    if kind == "show"
                    and one.episode is None
                    and one.name in content.videos
                    # A bonus is no episode misnamed: Maintenance leaves it out of the same count.
                    and not is_extras_path(PurePath(), PurePath(one.name))
                ]
        return measure_folders(
            found.values(),
            unresolved=unresolved,
            tracks=tracks,
            unplaced=[one for beside in unplaced.values() for one in beside],
            unplaced_videos=no_episode,
        )

    @requires("readMediaSeasons")
    def read_seasons(self, actor: Actor, ref: MediaRef, kind: MediaKind | None = None) -> SeasonsFacts:
        """Read a show's seasons against its catalogue and the library.

        Args:
            actor: Who reads; authorised by ``@requires`` (``library.read``).
            ref: The show.
            kind: ``"movie"`` or ``"show"`` when the caller knows it: a film has no seasons, and a ``show``
                kind names the show even where a held film carries the same number.

        Returns:
            The catalogued and held seasons, the held episodes, the aired counts. A held show
            never catalogued lists its held seasons with nothing known of them; one the library does not
            hold lists what its provider answers.

        Raises:
            AppNotFound: ``media.not_found`` for a ``movie`` kind, for an id a held movie carries when no kind is
                named, for an IMDb id the library does not hold, and when the provider does not know the id.
            AppUnavailable: ``library.unavailable`` when ``library.db`` cannot be read;
                ``provider.unavailable`` when the provider is not configured or
                does not answer for an id the library does not hold.
        """
        provider, provider_id = ref_key(ref)
        if kind == "movie":
            raise refuse_not_found(provider.value)
        coming = self._on_its_way(actor)
        with open_reader(self._index) as reader:
            # A ``show`` kind asks the index for the show holders: a film held at the same TMDB number
            # would otherwise be the only holder it answers.
            holders, folders = held_of(reader, ref, "show" if kind == "show" else None)
        shows = [row for row in holders if row.kind == "show"]
        if holders and not shows and kind is None:
            raise refuse_not_found(provider.value)
        if not shows:
            # A held film under this number is ANOTHER medium than the show a ``show`` kind names.
            if provider is Provider.IMDB:
                raise refuse_not_found(provider.value)
            answer = self._media_sheets.provider_sheet(provider.value, provider_id, "show")
        held_row = next((row for row in shows if row.item_id in folders), shows[0] if shows else None)
        if held_row is not None:
            episodes = self._view.catalogue_of(held_row)
        else:
            # A SHOW THE LIBRARY DOES NOT HOLD: its catalogue where one is kept, else what its provider lists.
            episodes = self._view.episodes_at((provider.value, provider_id))
            if episodes is None:
                episodes = self._media_sheets.provider_episodes(provider.value, provider_id, answer.details)
        owned_pairs: set[tuple[int, int]] = set()
        for row in shows:
            owned_pairs |= self._view.owned_pairs(row)
        owned = _by_season(owned_pairs)
        catalogued: dict[int, list[CatalogueEpisode]] = {}
        for episode in episodes or []:
            catalogued.setdefault(episode.season, []).append(episode)
        today = self._today()
        seasons: list[SeasonFacts] = []
        aired: dict[int, int | None] = {}
        held_aired: dict[int, int | None] = {}
        missing: dict[int, tuple[int, ...]] = {}
        for number in sorted(set(catalogued) | set(owned)):
            listed = catalogued.get(number, [])
            dates = [ep.air_date for ep in listed if ep.air_date is not None]
            seasons.append(
                SeasonFacts(
                    number=number,
                    episodes=len(listed) if episodes is not None else None,
                    air_date=min(dates, default=None),
                    off_catalogue=(
                        off_catalogue(owned.get(number, ()), [ep.episode for ep in listed])
                        if episodes is not None
                        else ()
                    ),
                )
            )
            aired[number] = aired_of_season(listed, today)
            # THE LIST ROW'S RULE, per season: the aired pairs held, never « held number <= aired count »,
            # which counts a held episode as aired whenever the aired ones are not numbered 1..N (row 801).
            counted = completeness(listed, owned_pairs, today)
            held_aired[number] = counted.owned if counted is not None and aired[number] is not None else None
            missing[number] = tuple(sorted(episode for _, episode in missing_pairs(listed, owned_pairs, today)))
        ids: list[Mapping[str, object] | MediaRef] = [ref] if held_row is None else [ref, held_row.ids]
        units = frozenset().union(*(coming.of(one) for one in ids))
        taken = frozenset().union(*(coming.taken(one) for one in ids))
        asked = frozenset().union(*(coming.only_asked(one) for one in ids))
        lacking = [(one, number) for one in missing for number in missing[one]]
        on_their_way = brought(units, lacking)
        return SeasonsFacts(
            seasons=tuple(seasons),
            owned=owned,
            aired=aired,
            tally=completeness(episodes, owned_pairs, today),
            held_aired=held_aired,
            missing=missing,
            on_its_way=_by_season(set(on_their_way)),
            only_asked=_by_season(set(on_their_way - brought(taken, lacking))),
            asked=tuple(sorted(number for number, episode in asked if episode is None)),
            searching=tuple(sorted(frozenset().union(*(coming.searched(one) for one in ids)))),
        )
