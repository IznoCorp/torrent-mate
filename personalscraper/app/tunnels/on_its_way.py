"""Which episodes of a show are on their way to the library: the one derivation every figure reads.

A missing episode is one that aired, that the library does not hold AND that nothing brings. An episode on its way
said missing offered its recovery a second time, and each screen counted it its own way (the operator, 2026-12-30).

Two facts say an episode is on its way, read together:

- a JOURNEY not ended carries it, from its arrival to its Plex check included, stopped for a person or not. Sorted, its
  release names its episodes and those alone are on their way; before, the season or the episode it was taken for;
- a RELEASE TAKEN for it is downloading, its journey not opened yet. Once a journey stands for that torrent the
  journey alone speaks: ended with an episode left out, that episode is missing again.

What is asked and not taken yet is not on its way: nothing brings it.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable, Mapping
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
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
        units: By show key, the seasons and the episodes on their way.
    """

    units: Mapping[str, frozenset[Unit]]

    def of(self, ids: Mapping[str, object] | MediaRef | None) -> frozenset[Unit]:
        """The units on their way of one show.

        Args:
            ids: The show's ids, or its reference.

        Returns:
            Them; none for a show with no id.
        """
        if ids is None:
            return frozenset()
        named = ids if isinstance(ids, Mapping) else {"tvdb": ids.tvdb_id, "tmdb": ids.tmdb_id, "imdb": ids.imdb_id}
        return frozenset().union(*(self.units.get(key, frozenset()) for key in show_keys(named)))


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

    def __init__(self, *, app_db: Path, acquire_db: Path) -> None:
        """Hold where both are; nothing is opened until a read.

        Args:
            app_db: ``app.db``.
            acquire_db: ``acquire.db``.
        """
        self._app_db = app_db
        self._acquire_db = acquire_db

    def read(self) -> Coming:
        """Read what is on its way now.

        Returns:
            It; nothing when a database is absent or cannot be read (logged): the figures then say missing what may
            be coming, and the queue still says what it carries.
        """
        try:
            return self._read()
        except sqlite3.Error:
            log.warning("app.tunnels.on_its_way_unreadable", exc_info=True)
            return NOTHING_COMING

    def _read(self) -> Coming:
        """Read both databases, read only.

        Returns:
            What is on its way.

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
