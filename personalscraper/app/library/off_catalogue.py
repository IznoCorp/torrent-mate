"""The episode files the provider's catalogue does not know, listed for a person to say which ones are right.

An episode the library holds under a number its show's catalogue lacks is right (the catalogue is late, or counts
otherwise) or misnumbered. Nothing here says which. :meth:`OffCatalogue.read` lists each file with what the catalogue
holds near it; the person says it is right (:meth:`OffCatalogue.accept`), and it leaves the queue for good, or says
which episode it is (:mod:`~personalscraper.app.library.episode_correction`).

Read from the index and the catalogue the daily refresh stored; no disk and no provider is asked. A show with no
provider id, or whose catalogue was never fetched or is empty, has nothing to be compared with: it is counted, and none
of its files is listed.

The videos of a show that no episode holds at all (filed under their release's name) are listed beside them: no count
and no sheet names them otherwise. They are only said; nothing here moves or removes a file.
"""

from __future__ import annotations

import time
import unicodedata
from collections import Counter
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Final

from personalscraper.acquire.catalogue import CatalogueEpisode
from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.authorise import requires
from personalscraper.app.errors import AppConflict, AppNotFound, RefusalCode
from personalscraper.app.library.catalogue import catalogue_key
from personalscraper.app.library.listing import open_reader
from personalscraper.app.store.off_catalogue_repository import AcceptedEpisode
from personalscraper.core.identity import ItemId
from personalscraper.core.path_forms import fold_text
from personalscraper.indexer.episode_files import EpisodeFile, UnplacedFile
from personalscraper.indexer.events import OffCatalogueAnswered
from personalscraper.indexer.library_view import IndexItem, LibraryIndex, LibraryReader
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.app.library.completeness import CatalogueView
    from personalscraper.app.store.store import AppStore
    from personalscraper.core.event_bus import EventBus

log = get_logger("app.library.off_catalogue")

__all__ = [
    "AcceptedEpisode",
    "CatalogueEpisode",
    "CatalogueSeason",
    "OffCatalogue",
    "OffCatalogueFile",
    "OffCatalogueQueue",
    "OffCatalogueShow",
    "ShowOfFile",
    "ShownFile",
    "UnplacedShow",
]

#: How many catalogued episodes are shown near a file.
NEARBY: Final = 3


@dataclass(frozen=True, slots=True)
class CatalogueSeason:
    """What the catalogue holds of one season.

    Attributes:
        season: Its number, 0 for the specials.
        episodes: How many episodes.
        last: The last one's number.
    """

    season: int
    episodes: int
    last: int


@dataclass(frozen=True, slots=True)
class OffCatalogueFile:
    """One file the catalogue does not know.

    Attributes:
        file: The file, as the index holds it.
        nearby: The catalogued episodes nearest to it, in order.
    """

    file: EpisodeFile
    nearby: tuple[CatalogueEpisode, ...]


@dataclass(frozen=True, slots=True)
class ShownFile:
    """A file as the person who answers for it saw it.

    Attributes:
        episodes: The numbers it bears, which the answer is kept by.
        name: Its name.
        size_bytes: Its size.
    """

    episodes: AcceptedEpisode
    name: str
    size_bytes: int


@dataclass(frozen=True, slots=True)
class OffCatalogueShow:
    """A show and its files the catalogue does not know.

    Attributes:
        provider: ``"tvdb"`` or ``"tmdb"``: whose catalogue it is compared with.
        provider_id: Its id there.
        title: Its title.
        year: Its year.
        seasons: What the catalogue holds.
        files: The files, by season then episode.
        read_at: When the catalogue was last read at its provider, epoch seconds.
    """

    provider: str
    provider_id: str
    title: str
    year: int | None
    seasons: tuple[CatalogueSeason, ...]
    files: tuple[OffCatalogueFile, ...]
    read_at: float | None


@dataclass(frozen=True, slots=True)
class UnplacedShow:
    """A show and its videos that no episode holds.

    Attributes:
        key: The provider its sheet is addressed by and its id there; ``None`` when it carries none.
        title: Its title.
        year: Its year.
        files: The videos, by directory then name.
    """

    key: tuple[str, str] | None
    title: str
    year: int | None
    files: tuple[UnplacedFile, ...]


@dataclass(frozen=True, slots=True)
class OffCatalogueQueue:
    """The files the catalogue does not know, and what the comparison leaves out.

    Attributes:
        shows: The shows with a file nobody answered, by sort title.
        accepted: The shows with a file somebody said is right, and those files alone.
        compared: How many shows with files were compared with their catalogue.
        uncompared: How many shows with files have no catalogue to be compared with.
        unplaced: The shows with a video no episode holds, by sort title.
    """

    shows: tuple[OffCatalogueShow, ...]
    accepted: tuple[OffCatalogueShow, ...]
    compared: int
    uncompared: int
    unplaced: tuple[UnplacedShow, ...] = ()


@dataclass(frozen=True, slots=True)
class ShowOfFile:
    """A show as a file of it is judged: its row, its key and its catalogue.

    Attributes:
        row: The index row.
        provider: Its catalogue's provider.
        provider_id: Its id there.
        catalogue: Its episodes, by season and number.
    """

    row: IndexItem
    provider: str
    provider_id: str
    catalogue: Mapping[tuple[int, int], CatalogueEpisode]

    def knows(self, season: int, numbers: Collection[int]) -> bool:
        """Whether the catalogue holds every one of some episodes.

        Args:
            season: Their season.
            numbers: Their numbers.

        Returns:
            Whether it does.
        """
        return all((season, number) in self.catalogue for number in numbers)

    def key_of(self, file: EpisodeFile) -> AcceptedEpisode:
        """Name a file's episodes as nothing renumbers them.

        Args:
            file: The file.

        Returns:
            Their key.
        """
        return AcceptedEpisode(self.provider, self.provider_id, file.season, file.first, file.last)

    def shown(self, file: EpisodeFile) -> ShownFile:
        """What tells a file from another that would come under the same numbers.

        Args:
            file: The file.

        Returns:
            It, its name in the one spelling answers are compared in.
        """
        return ShownFile(self.key_of(file), unicodedata.normalize("NFC", file.name), file.size_bytes)

    def seasons(self) -> tuple[CatalogueSeason, ...]:
        """What the catalogue holds, by season.

        Returns:
            The seasons, in order.
        """
        counts = Counter(season for season, _ in self.catalogue)
        lasts = {season: max(number for one, number in self.catalogue if one == season) for season in counts}
        return tuple(CatalogueSeason(season, counts[season], lasts[season]) for season in sorted(counts))


#: Shows, each with some of its files.
type _Unknown = list[tuple[ShowOfFile, list[EpisodeFile]]]


def _kept(unknown: _Unknown, accepted: Collection[AcceptedEpisode], *, said: bool) -> _Unknown:
    """Keep the files somebody said are right, or the others.

    Args:
        unknown: The files their catalogue does not know, by show.
        accepted: What was said right.
        said: Which are kept.

    Returns:
        The shows with one left.
    """
    kept = [(show, [file for file in files if (show.key_of(file) in accepted) is said]) for show, files in unknown]
    return [(show, files) for show, files in kept if files]


def _nearby(catalogue: Collection[CatalogueEpisode], file: EpisodeFile) -> tuple[CatalogueEpisode, ...]:
    """The catalogued episodes nearest to a file's number: of its season, else of the nearest one.

    Args:
        catalogue: The show's episodes.
        file: The file.

    Returns:
        :data:`NEARBY` at most, in order.
    """
    nearest = min((abs(one.season - file.season), one.season) for one in catalogue)[1]
    near = sorted((one for one in catalogue if one.season == nearest), key=lambda one: abs(one.episode - file.first))
    return tuple(sorted(near[:NEARBY], key=lambda one: one.episode))


def _unplaced(reader: LibraryReader) -> tuple[UnplacedShow, ...]:
    """The videos of the shows that no episode holds.

    Args:
        reader: The open index.

    Returns:
        Them, by show, in the order of their sort titles.
    """
    by_show: dict[ItemId, list[UnplacedFile]] = {}
    for file in reader.unplaced_files():
        by_show.setdefault(file.item_id, []).append(file)
    if not by_show:
        return ()
    rows = [row for row in reader.live_items() if row.item_id in by_show]
    return tuple(
        UnplacedShow(catalogue_key(row.ids, row.canonical_provider), row.title, row.year, tuple(by_show[row.item_id]))
        for row in sorted(rows, key=lambda one: (fold_text(one.title_sort), one.item_id))
    )


class OffCatalogue:
    """Lists the files the catalogue does not know, and keeps what a person says is right."""

    def __init__(
        self,
        *,
        index: LibraryIndex,
        view: CatalogueView,
        store: AppStore,
        bus: EventBus,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Hold what is read; nothing is opened yet.

        Args:
            index: ``library.db``, read-only.
            view: The catalogues.
            store: The environment's ``app.db``, which holds what was accepted.
            bus: The process's bus, where an answer is published.
            clock: The epoch clock.
        """
        self._index = index
        self._view = view
        self._store = store
        self._bus = bus
        self._clock = clock

    @requires("readOffCatalogue")
    def read(self, actor: Actor) -> OffCatalogueQueue:
        """The files the catalogue does not know, by show: those to answer, and those said right.

        Args:
            actor: Who reads; authorised by ``@requires``.

        Returns:
            Them.

        Raises:
            AppUnavailable: ``library.unavailable`` when ``library.db`` cannot be read.
        """
        del actor  # authorised by ``@requires``
        with open_reader(self._index) as reader:
            unknown, compared, uncompared = self._unknown(reader)
            unplaced = _unplaced(reader)
        accepted = self._store.off_catalogue.accepted()
        return OffCatalogueQueue(
            shows=self._shown(_kept(unknown, accepted, said=False)),
            accepted=self._shown(_kept(unknown, accepted, said=True)),
            compared=compared,
            uncompared=uncompared,
            unplaced=unplaced,
        )

    def _shown(self, unknown: _Unknown) -> tuple[OffCatalogueShow, ...]:
        """Say of each show what its page shows.

        Args:
            unknown: The shows and their files.

        Returns:
            Them, by sort title.
        """
        return tuple(
            OffCatalogueShow(
                provider=show.provider,
                provider_id=show.provider_id,
                title=show.row.title,
                year=show.row.year,
                seasons=show.seasons(),
                files=tuple(OffCatalogueFile(file, _nearby(show.catalogue.values(), file)) for file in files),
                read_at=self._view.read_at((show.provider, show.provider_id)),
            )
            for show, files in sorted(unknown, key=lambda one: (fold_text(one[0].row.title_sort), one[0].row.item_id))
        )

    @requires("acceptOffCatalogue")
    def accept(self, actor: Actor, shown: Collection[ShownFile], *, accepted: bool) -> int:
        """Say files are right as they are, or take that back; all of them, or none.

        The answer is kept by the numbers, for good: it is taken only of the very files that were shown. One that
        changed, that waits no more, or that came under the same numbers meanwhile refuses the whole.

        Args:
            actor: Who says it; authorised by ``@requires``.
            shown: Every file shown under the numbers answered.
            accepted: Whether they are right; ``False`` puts them back in the queue.

        Returns:
            How many files were taken.

        Raises:
            AppConflict: ``library.folders_changed`` when they are not what is there; nothing is written.
            AppUnavailable: ``library.unavailable``.
        """
        said = {replace(one, name=unicodedata.normalize("NFC", one.name)) for one in shown}
        episodes = {one.episodes for one in said}
        with open_reader(self._index) as reader:
            unknown = self._unknown(reader)[0]
        there = {
            show.shown(file)
            for show, files in _kept(unknown, self._store.off_catalogue.accepted(), said=not accepted)
            for file in files
            if show.key_of(file) in episodes
        }
        if not said or there != said:
            raise AppConflict("The list changed since it was shown.", code=RefusalCode.LIBRARY_FOLDERS_CHANGED)
        if accepted:
            self._store.off_catalogue.accept(episodes, by=actor.account_id, now=self._clock())
        else:
            self._store.off_catalogue.withdraw(episodes)
        log.info("app.library.off_catalogue_answered", files=len(said), accepted=accepted, by=actor.account_id)
        self._bus.emit(OffCatalogueAnswered(files=len(said)))
        return len(said)

    def waiting_file(self, reader: LibraryReader, file_id: int) -> tuple[ShowOfFile, EpisodeFile]:
        """Find one file of the queue.

        Args:
            reader: The open index.
            file_id: The file.

        Returns:
            Its show and itself.

        Raises:
            AppNotFound: ``library.file_not_waiting`` when it does not wait: renamed, gone, known or accepted since.
        """
        for show, files in _kept(self._unknown(reader)[0], self._store.off_catalogue.accepted(), said=False):
            for file in files:
                if file.file_id == file_id:
                    return show, file
        raise AppNotFound("No such file waits.", code=RefusalCode.LIBRARY_FILE_NOT_WAITING)

    def held_show(
        self, reader: LibraryReader, provider: str, provider_id: str
    ) -> tuple[ShowOfFile, set[ItemId]] | None:
        """A show the library holds, as a file may be said to belong to it.

        Args:
            reader: The open index.
            provider: ``"tvdb"``, ``"tmdb"`` or ``"imdb"``.
            provider_id: Its id there.

        Returns:
            It with every live row that carries the id; ``None`` when the library holds none, or none with a
            catalogue.
        """
        ids = {row.item_id for row in reader.holders(provider, provider_id, "show")}
        rows = [row for row in reader.live_items() if row.item_id in ids]
        show = next((found for row in rows if (found := self.show_of(row)) is not None), None)
        return None if show is None else (show, {row.item_id for row in rows})

    def show_of(self, row: IndexItem) -> ShowOfFile | None:
        """A show with the catalogue its files are judged by.

        Args:
            row: Its row.

        Returns:
            It; ``None`` when it carries no TVDB nor TMDB id, or when its catalogue was never fetched or is empty.
        """
        key = catalogue_key(row.ids, row.canonical_provider)
        catalogue = self._view.catalogue_of(row) if key is not None else None
        if key is None or not catalogue:
            return None
        return ShowOfFile(row, *key, {(one.season, one.episode): one for one in catalogue})

    def _unknown(self, reader: LibraryReader) -> tuple[_Unknown, int, int]:
        """Compare every show with its catalogue.

        Args:
            reader: The open index.

        Returns:
            Each show with a file its catalogue does not know, and those files, the rows of one provider id being one
            show, as an answer is kept by that id; then how many shows were compared, and how many have no catalogue
            to be compared with.
        """
        rows = {row.item_id: row for row in reader.live_items() if row.kind == "show"}
        by_show: dict[ItemId, list[EpisodeFile]] = {}
        for file in reader.episode_files():
            by_show.setdefault(file.item_id, []).append(file)
        found: dict[tuple[str, str], tuple[ShowOfFile, list[EpisodeFile]]] = {}
        uncompared = 0
        for item_id, files in by_show.items():
            # A show with no provider id at all is in no listing, and is counted like the others.
            row = rows.get(item_id)
            show = self.show_of(row) if row is not None else None
            if show is None:
                uncompared += 1
                continue
            unknown = [file for file in files if not show.knows(file.season, file.numbers)]
            if unknown:
                found.setdefault((show.provider, show.provider_id), (show, []))[1].extend(unknown)
        for _, files in found.values():
            files.sort(key=lambda file: (file.season, file.first, file.name))
        return list(found.values()), len(by_show) - uncompared, uncompared
