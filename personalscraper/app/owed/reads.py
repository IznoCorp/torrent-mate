"""What the screens and the health check read of what is owed: one medium's, the whole list, and what does not come."""

from __future__ import annotations

import time
import unicodedata
from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.authorise import requires
from personalscraper.app.library.identity import MediaKind, Provider
from personalscraper.app.library.listing import open_reader
from personalscraper.app.library.plex_gone import TOLD_FOR_A_DAY, PlexKeeps
from personalscraper.app.owed.model import DAY_S, HOUR_S, TAKEN_EARLY_S, Cause, OwedKind, first_try, medium_keys
from personalscraper.app.store.owed_repository import ClosedLane, OwedRow
from personalscraper.app.store.plex_gone_repository import PlexGoneRow
from personalscraper.app.store.store import AppStore
from personalscraper.conf.models.config import Config
from personalscraper.conf.staging import library_series_of
from personalscraper.core.media_types import VIDEO_EXTENSIONS
from personalscraper.indexer.destructive_journal import media_deleted_at
from personalscraper.indexer.library_view import IndexItem, LibraryIndex
from personalscraper.owed import EPISODE_IMAGES_UNTOLD, POSTER_UNTOLD, OwedKindId

__all__ = ["DeletedMedium", "OwedMediumFact", "OwedReads", "OwedThing", "StillInPlex"]


#: What Plex is owed, and no medium lacks: said once Plex failed to take it.
_TOLD_TO_PLEX = frozenset({POSTER_UNTOLD, EPISODE_IMAGES_UNTOLD})


@dataclass(frozen=True, slots=True)
class OwedThing:
    """One thing a medium misses.

    Attributes:
        kind: What.
        cause: Why the last try gave nothing; ``None`` before the first.
        next_try_at: When the next one is, epoch seconds; ``None`` when none is left.
    """

    kind: OwedKindId
    cause: Cause | None
    next_try_at: float | None


@dataclass(frozen=True, slots=True)
class OwedMediumFact:
    """A medium of the library that misses something.

    Attributes:
        item: Its row of the index.
        things: What it misses.
    """

    item: IndexItem
    things: tuple[OwedThing, ...]


@dataclass(frozen=True, slots=True)
class DeletedMedium:
    """The provider identity a deletion was journaled under.

    Attributes:
        provider: The provider.
        provider_id: The id there.
        kind: A film or a show, by the category its folder was in.
    """

    provider: Provider
    provider_id: str
    kind: MediaKind


@dataclass(frozen=True, slots=True)
class StillInPlex:
    """A medium that left the disks and that Plex still lists.

    Attributes:
        name: The folder it was in, or its file without the extension.
        gone_at: When it was deleted, epoch seconds.
        cause: Why Plex keeps it.
        next_try_at: When Plex is told again.
        medium: What it was; ``None`` when its deletion does not name it.
    """

    name: str
    gone_at: float
    cause: PlexKeeps
    next_try_at: float
    medium: DeletedMedium | None = None


def _deleted(path: Path, named: tuple[str, str] | None, series: Mapping[str, bool]) -> DeletedMedium | None:
    """The medium a deleted folder held.

    Args:
        path: Where it was, in its category's folder.
        named: The provider and the id its deletion names, if any.
        series: Whether each category's folder files series.

    Returns:
        It; ``None`` when either is not known: a number names a film and a show alike.
    """
    show = series.get(unicodedata.normalize("NFC", path.parent.name))
    if named is None or show is None:
        return None
    return DeletedMedium(Provider(named[0]), named[1], "show" if show else "movie")


class OwedReads:
    """The reads, over the store and the index."""

    def __init__(
        self,
        *,
        store: AppStore,
        index: LibraryIndex,
        config: Config,
        kinds: Sequence[OwedKind],
        next_pass: Callable[[float], float | None] = lambda _due: None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Hold the stores; nothing is opened yet.

        Args:
            store: ``app.db``.
            index: The library.
            config: Which kinds are wanted, and what each category files.
            kinds: The kinds known.
            next_pass: The first retry pass at or after an instant, ``None`` where none is scheduled: a thing is tried
                by a pass, never at the minute it falls due, and the time told is that pass's.
            clock: The epoch clock.
        """
        self._store = store
        self._next_pass = next_pass
        self._index = index
        self._config = config
        self._kinds = {kind.id.value: kind for kind in kinds if kind.enabled(config)}
        self._clock = clock

    def of(self, item: IndexItem, lacking: Collection[str] | None) -> tuple[OwedThing, ...]:
        """What one medium misses, as its folder shows it now.

        A medium just filed is not known to the retry yet: what its folder lacks is said to come, at the time the retry
        will first ask for it. What is there again is no longer said to come.

        Args:
            item: The medium's row of the index.
            lacking: The kinds its folder lacks; ``None`` when it could not be read: only what is recorded is then said.

        Returns:
            Each thing, by kind.
        """
        everything = self._store.owed.rows()
        keys = medium_keys(item.kind, dict(item.ids))
        rows = [row for row in everything if row.medium in keys]
        if lacking is not None:
            seen = {name for name, kind in self._kinds.items() if kind.lacks is not None}
            rows = [row for row in rows if row.kind not in seen or row.kind in lacking]
            known = {row.kind for row in rows}
            now = self._clock()
            for name in seen & set(lacking) - known:
                when = first_try(item.date_created, now, self._store.owed.looked_at(name))
                rows.append(OwedRow(keys[0] if keys else "", name, now, next_try=when))
        return self._things(rows, self._store.owed.lanes(), self._turns(everything)) if rows else ()

    @requires("readOwedMedia")
    def read(self, actor: Actor) -> tuple[OwedMediumFact, ...]:
        """Every medium of the library that misses something.

        Args:
            actor: Who reads.

        Returns:
            Them, by title.

        Raises:
            AppUnavailable: The library cannot be read.
        """
        rows: dict[str, list[OwedRow]] = {}
        everything = self._store.owed.rows()
        turns = self._turns(everything)
        for row in everything:
            rows.setdefault(row.medium, []).append(row)
        if not rows:
            return ()
        lanes = self._store.owed.lanes()
        with open_reader(self._index) as reader:
            items = reader.live_items()
        found: list[OwedMediumFact] = []
        for item in items:
            # Taken out: a medium held twice is one line.
            its = [row for key in medium_keys(item.kind, dict(item.ids)) for row in rows.pop(key, ())]
            if things := self._things(its, lanes, turns):
                found.append(OwedMediumFact(item, things))
        return tuple(sorted(found, key=lambda one: (one.item.title.casefold(), one.item.item_id)))

    @requires("readOwedMedia")
    def still_in_plex(self, actor: Actor) -> tuple[StillInPlex, ...]:
        """What was deleted and Plex still lists, as it answered when it was last told.

        Args:
            actor: Who reads.

        Returns:
            Them, the oldest deletion first; one Plex was not asked about yet is not among them.
        """
        kept = self._kept()
        named = media_deleted_at(self._config.app_db_path, [row.path for row in kept])
        series = library_series_of(self._config) if named else {}
        return tuple(
            StillInPlex(
                row.path.stem if row.path.suffix.lower() in VIDEO_EXTENSIONS else row.path.name,
                row.gone_at,
                PlexKeeps(str(row.cause)),
                self._pass_at(row.next_try),
                _deleted(row.path, named.get(row.path), series),
            )
            for row in kept
        )

    def _kept(self) -> list[PlexGoneRow]:
        """What was deleted and Plex answered it still lists, those filed again since left out.

        Returns:
            Them, the oldest deletion first.
        """
        return [row for row in self._store.plex_gone.rows() if row.cause is not None and not row.back]

    def kept_by_plex(self) -> int:
        """How many deleted media Plex keeps listing after having been told for about a day.

        Returns:
            How many.
        """
        return sum(row.attempts >= TOLD_FOR_A_DAY for row in self._kept())

    def overdue(self) -> int:
        """How many things have been failing to come, or to reach Plex, for more than a day.

        What was found to exist nowhere, what was never tried, and what is tried no more are not among them: the
        lists say those, and an alert on them would never end.

        Returns:
            How many.
        """
        since = self._clock() - DAY_S
        refused = {name for name, lane in self._store.owed.lanes().items() if lane.refused_since < since}
        return sum(
            (row.kind in _TOLD_TO_PLEX and self._fails_since_a_day(row))
            or (
                row.next_try is not None
                and (kind := self._kinds.get(row.kind)) is not None
                and (
                    (row.failing_since is not None and row.failing_since < since)
                    or (kind.lane in refused and row.since < since and row.cause != Cause.NONE_FOUND)
                )
            )
            for row in self._store.owed.rows()
        )

    def _fails_since_a_day(self, row: OwedRow) -> bool:
        """Say whether a thing has been failing for more than a day.

        Args:
            row: Its row.

        Returns:
            Whether it has.
        """
        return row.failing_since is not None and row.failing_since < self._clock() - DAY_S

    def _pass_at(self, due: float, not_before: float = 0.0) -> float:
        """When what falls due at an instant is really tried.

        Args:
            due: The instant; the pass that runs just before takes it.
            not_before: When what it needs is there: a lane open, its turn come.

        Returns:
            That pass; the instant itself where no pass is scheduled.
        """
        fires = self._next_pass(max(due - TAKEN_EARLY_S, not_before))
        return max(due, not_before) if fires is None else float(fires)

    def _turns(self, rows: Sequence[OwedRow]) -> dict[tuple[str, str], float]:
        """When each medium filed long ago comes to its turn: they are due together and tried a few a pass.

        Args:
            rows: Everything owed, in the order it is tried.

        Returns:
            The time by medium and kind, for those of the backlog already due.
        """
        now = self._clock()
        before: Counter[str] = Counter()
        turns: dict[tuple[str, str], float] = {}
        for row in rows:
            kind = self._kinds.get(row.kind)
            if kind is None or not row.backlog or row.next_try is None or row.next_try > now:
                continue
            passes = before[row.kind] // kind.backlog_per_run
            before[row.kind] += 1
            if passes:
                turns[row.medium, row.kind] = now + passes * HOUR_S
        return turns

    def _things(
        self,
        rows: Sequence[OwedRow],
        lanes: Mapping[str, ClosedLane],
        turns: Mapping[tuple[str, str], float],
    ) -> tuple[OwedThing, ...]:
        """Word rows for a reader.

        Args:
            rows: One medium's.
            lanes: The lanes that refused: nothing of theirs is tried before they open.
            turns: The turn of those that wait behind others.

        Returns:
            One thing by kind known.
        """
        things: dict[str, OwedThing] = {}
        for row in rows:
            if row.kind in _TOLD_TO_PLEX and (row.attempts or self._fails_since_a_day(row)):
                things[row.kind] = OwedThing(
                    OwedKindId(row.kind), Cause.FAILED, None if row.next_try is None else self._pass_at(row.next_try)
                )
                continue
            if (kind := self._kinds.get(row.kind)) is None:
                continue
            lane = lanes.get(kind.lane)
            opens = lane.closed_until if lane is not None else 0.0
            things[row.kind] = OwedThing(
                kind.id,
                Cause(row.cause) if row.cause is not None else None,
                self._pass_at(row.next_try, max(opens, turns.get((row.medium, row.kind), 0.0)))
                if row.next_try is not None
                else None,
            )
        return tuple(things[name] for name in sorted(things))
