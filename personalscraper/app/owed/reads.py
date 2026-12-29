"""What the screens and the health check read of what is owed: one medium's, the whole list, and what does not come."""

from __future__ import annotations

import time
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.authorise import requires
from personalscraper.app.library.listing import open_reader
from personalscraper.app.owed.model import DAY_S, Cause, OwedKind, medium_keys
from personalscraper.app.store.owed_repository import ClosedLane, OwedRow
from personalscraper.app.store.store import AppStore
from personalscraper.conf.models.config import Config
from personalscraper.indexer.library_view import IndexItem, LibraryIndex
from personalscraper.owed import OwedKindId

__all__ = ["OwedMediumFact", "OwedReads", "OwedThing"]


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


class OwedReads:
    """The reads, over the store and the index."""

    def __init__(
        self,
        *,
        store: AppStore,
        index: LibraryIndex,
        config: Config,
        kinds: Sequence[OwedKind],
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Hold the stores; nothing is opened yet.

        Args:
            store: ``app.db``.
            index: The library.
            config: Which kinds are wanted.
            kinds: The kinds known.
            clock: The epoch clock.
        """
        self._store = store
        self._index = index
        self._kinds = {kind.id.value: kind for kind in kinds if kind.enabled(config)}
        self._clock = clock

    def of(self, media: Collection[str]) -> tuple[OwedThing, ...]:
        """What one medium misses.

        Args:
            media: Its keys (:func:`~personalscraper.app.owed.model.medium_keys`).

        Returns:
            Each thing, by kind.
        """
        rows = self._store.owed.rows(media)
        return self._things(rows, self._store.owed.lanes()) if rows else ()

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
        for row in self._store.owed.rows():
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
            if things := self._things(its, lanes):
                found.append(OwedMediumFact(item, things))
        return tuple(sorted(found, key=lambda one: (one.item.title.casefold(), one.item.item_id)))

    def overdue(self) -> int:
        """How many things have been failing to come for more than a day.

        What was found to exist nowhere, what was never tried, and what is tried no more are not among them: the
        lists say those, and an alert on them would never end.

        Returns:
            How many.
        """
        since = self._clock() - DAY_S
        refused = {name for name, lane in self._store.owed.lanes().items() if lane.refused_since < since}
        return sum(
            row.next_try is not None
            and (kind := self._kinds.get(row.kind)) is not None
            and (
                (row.failing_since is not None and row.failing_since < since)
                or (kind.lane in refused and row.since < since and row.cause != Cause.NONE_FOUND)
            )
            for row in self._store.owed.rows()
        )

    def _things(self, rows: Sequence[OwedRow], lanes: Mapping[str, ClosedLane]) -> tuple[OwedThing, ...]:
        """Word rows for a reader.

        Args:
            rows: One medium's.
            lanes: The lanes that refused: nothing of theirs is tried before they open.

        Returns:
            One thing by kind known.
        """
        things: dict[str, OwedThing] = {}
        for row in rows:
            if (kind := self._kinds.get(row.kind)) is None:
                continue
            lane = lanes.get(kind.lane)
            opens = lane.closed_until if lane is not None else 0.0
            things[row.kind] = OwedThing(
                kind.id,
                Cause(row.cause) if row.cause is not None else None,
                max(row.next_try, opens) if row.next_try is not None else None,
            )
        return tuple(things[name] for name in sorted(things))
