"""Which episodes of a show are on their way to the library: the one derivation every figure reads.

A missing episode is one that aired, that the library does not hold AND that nothing brings. An episode on its way
said missing offered its recovery a second time, and each screen counted it its own way (the operator, 2026-12-30).

Two facts say an episode is on its way, read together:

- a JOURNEY not ended carries it, from its arrival to its Plex check included, stopped for a person or not. Sorted, its
  release names its episodes and those alone are on their way; before, the season or the episode it was taken for;
- a RELEASE TAKEN for it is downloading, its journey not opened yet, and the torrent client still holds it. Once a
  journey stands for that torrent the journey alone speaks: ended with an episode left out, that episode is missing
  again.

A third says it of the figures alone: a season ASKED WHOLE stands in the queue (:attr:`Coming.asked`), its release not
taken yet. Its row reads « Demandée » on the sheet and the panel, so no screen counts it missing. It brings no file: a
new ask of that season is refused by its open row, never by this reading.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Iterable, Mapping
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING

from personalscraper.app.tunnels.model import TunnelState
from personalscraper.core.sqlite import connect_read_only
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.core.identity import MediaRef

__all__ = ["NOTHING_COMING", "Coming", "OnItsWay", "Unit", "brought", "show_keys"]

log = get_logger("app.tunnels.on_its_way")

#: The states a journey still brings something in.
_OPEN = frozenset({TunnelState.QUEUED, TunnelState.RUNNING, TunnelState.BLOCKED})

#: One show's unit on its way: a season, and its episode or ``None`` for the season whole.
Unit = tuple[int, int | None]


def show_keys(ids: Mapping[str, object]) -> frozenset[str]:
    """Name a show by each id it is known by, as a journey names its medium.

    Args:
        ids: Its ids by provider, or a stored reference's (``tvdb_id``…).

    Returns:
        ``"<provider>:<id>"`` for each id held.
    """
    return frozenset(
        f"{provider}:{value}"
        for provider in ("tvdb", "tmdb", "imdb")
        if (value := ids.get(provider, ids.get(f"{provider}_id"))) is not None
    )


@dataclass(frozen=True)
class Coming:
    """What is on its way, read once for one answer.

    Attributes:
        units: By show key, the seasons and the episodes a release taken or a journey brings.
        asked: By show key, the seasons asked whole whose card stands in the queue, no release taken.
    """

    units: Mapping[str, frozenset[Unit]]
    asked: Mapping[str, frozenset[Unit]] = MappingProxyType({})

    def of(self, ids: Mapping[str, object] | MediaRef | None) -> frozenset[Unit]:
        """The units of one show no figure says missing: brought, or asked.

        Args:
            ids: The show's ids, or its reference.

        Returns:
            Them; none for a show with no id.
        """
        return self.taken(ids) | _units_of(self.asked, ids)

    def taken(self, ids: Mapping[str, object] | MediaRef | None) -> frozenset[Unit]:
        """The units of one show a release taken or a journey brings.

        Args:
            ids: The show's ids, or its reference.

        Returns:
            Them; none for a show with no id.
        """
        return _units_of(self.units, ids)


def _units_of(units: Mapping[str, frozenset[Unit]], ids: Mapping[str, object] | MediaRef | None) -> frozenset[Unit]:
    """One show's units, whichever id names it.

    Args:
        units: The units, by show key.
        ids: The show's ids, or its reference.

    Returns:
        Them; none for a show with no id.
    """
    if ids is None:
        return frozenset()
    named = ids if isinstance(ids, Mapping) else {"tvdb": ids.tvdb_id, "tmdb": ids.tmdb_id, "imdb": ids.imdb_id}
    return frozenset().union(*(units.get(key, frozenset()) for key in show_keys(named)))


#: Nothing on its way, or no reader wired.
NOTHING_COMING = Coming(units={})


def brought(units: frozenset[Unit], pairs: Iterable[tuple[int, int]]) -> frozenset[tuple[int, int]]:
    """Which of some episodes are on their way.

    Args:
        units: The show's units on their way.
        pairs: The episodes, ``(season, episode)``.

    Returns:
        Those a unit covers.
    """
    return frozenset(pair for pair in pairs if pair in units or (pair[0], None) in units)


class OnItsWay:
    """Reads what is on its way, from ``app.db`` (the journeys) and ``acquire.db`` (the releases taken)."""

    def __init__(
        self,
        *,
        app_db: Path,
        acquire_db: Path,
        asked: Callable[[], Iterable[tuple[frozenset[str], int]]] = tuple,
    ) -> None:
        """Hold where both are; nothing is opened until a read.

        Args:
            app_db: ``app.db``.
            acquire_db: ``acquire.db``.
            asked: Reads the seasons asked whole whose card stands in the queue, each with its show's keys.
        """
        self._app_db = app_db
        self._acquire_db = acquire_db
        self._asked = asked
        self._asked_unread = False

    def read(self) -> Coming:
        """Read what is on its way now.

        Returns:
            It; nothing when a database is absent or cannot be read (logged): the figures then say missing what may
            be coming, and the queue still says what it carries. The seasons asked unread, what is taken stands.
        """
        try:
            taken = self.taken_now()
        except sqlite3.Error:
            log.warning("app.tunnels.on_its_way_unreadable", exc_info=True)
            return NOTHING_COMING
        return replace(taken, asked=self._asked_now())

    def _asked_now(self) -> Mapping[str, frozenset[Unit]]:
        """Read the seasons asked whole: what fails here costs no screen its answer.

        Returns:
            Them by show key; none when ``acquire.db`` is absent, or when they cannot be read (logged once, until
            they are read again).
        """
        if not self._acquire_db.is_file():
            return {}
        asked: dict[str, set[Unit]] = {}
        try:
            for keys, number in self._asked():
                for key in keys:
                    asked.setdefault(key, set()).add((number, None))
        except Exception:
            if not self._asked_unread:
                log.warning("app.tunnels.asked_seasons_unreadable", exc_info=True)
            self._asked_unread = True
            return {}
        self._asked_unread = False
        return {key: frozenset(held) for key, held in asked.items()}

    def taken_now(self) -> Coming:
        """Read what a release or a journey brings, for a season's ask: unread, it would take a second release.

        Returns:
            It, without the seasons only asked.

        Raises:
            sqlite3.Error: One cannot be read.
        """
        if not self._app_db.is_file() or not self._acquire_db.is_file():
            return NOTHING_COMING
        with closing(connect_read_only(self._app_db)) as conn:
            journeys = conn.execute(
                "SELECT lower(info_hash), followed_id, media_key, season, episode, carried_json, state FROM tunnel"
            ).fetchall()
        with closing(connect_read_only(self._acquire_db)) as conn:
            taken = conn.execute(
                "SELECT lower(grabbed_hash), media_ref_json, season, episode FROM wanted"
                " WHERE status = 'grabbed' AND season IS NOT NULL"
                # REMOVED FROM THE CLIENT, as the watcher read it: it brings nothing, and its season may be asked again.
                " AND NOT EXISTS (SELECT 1 FROM download_reading AS read WHERE read.removed_at IS NOT NULL"
                " AND read.info_hash = lower(wanted.grabbed_hash))"
            ).fetchall()
            follows = {
                row_id: show_keys(json.loads(ref))
                for row_id, ref in conn.execute("SELECT id, media_ref_json FROM followed_series WHERE kind = 'show'")
            }
        units: dict[str, set[Unit]] = {}
        # A TORRENT A JOURNEY STANDS FOR, ended or not: the journey says what is left of it.
        arrived = {row[0] for row in journeys if row[0] is not None}
        for _, followed_id, media_key, season, episode, carried, state in journeys:
            if state not in _OPEN:
                continue
            named: set[Unit] = {(int(one), int(number)) for one, number in json.loads(carried or "[]")}
            if not named and season is None:
                continue
            for key in follows.get(followed_id, frozenset()) | ({media_key} if media_key is not None else set()):
                units.setdefault(key, set()).update(named or {(season, episode)})
        for info_hash, ref, season, episode in taken:
            if info_hash in arrived:
                continue
            for key in show_keys(json.loads(ref)):
                units.setdefault(key, set()).add((season, episode))
        return Coming(units={key: frozenset(held) for key, held in units.items()})
