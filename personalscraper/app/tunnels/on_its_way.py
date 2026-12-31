"""Which episodes of a show are on their way to the library: the one derivation every figure reads.

A missing episode is one that aired, that the library does not hold AND that nothing brings. An episode on its way
said missing offered its recovery a second time, and each screen counted it its own way (the operator, 2026-12-30).

Two facts say an episode is on its way, read together:

- a JOURNEY not ended carries it, from its arrival to its Plex check included, stopped for a person or not. Sorted, its
  release names its episodes and those alone are on their way; before, the season or the episode it was taken for;
- a RELEASE TAKEN for it is downloading, its journey not opened yet, and the torrent client still holds it. Once a
  journey stands for that torrent the journey alone speaks: ended with an episode left out, that episode is missing
  again.

A DOWNLOAD THAT WILL NEVER BE FILED IS NOT ON ITS WAY (:attr:`Coming.refused`): complete, and kept by the triage for its
seeding, or taken once already. Its card waits for a person; nothing it was taken for is said to come.

A FILM is on its way by the same two facts. THE ENGINE READS THIS TOO, before it asks, searches or takes a release
(:mod:`personalscraper.acquire.arriving`): a torrent added by hand holds back a second one.

A third says it of the figures alone: what is ASKED (:attr:`Coming.asked`), its release not taken yet. A season asked
whole, for as long as its request stands, a search that found nothing included; an episode asked by itself, for as long
as its card stands in the queue. The counts say it apart from what truly comes, so no screen counts it missing. It
brings no file.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Collection, Iterable, Mapping
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING

from personalscraper.app.tunnels.model import OPEN_STATES, TunnelKind
from personalscraper.core.identity import keys_of
from personalscraper.core.sqlite import connect_read_only
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.app.tunnels.facts import AskedUnit
    from personalscraper.core.identity import MediaRef

__all__ = ["NOTHING_COMING", "Carrier", "Coming", "OnItsWay", "Unit", "brought"]

log = get_logger("app.tunnels.on_its_way")


#: One show's unit on its way: a season, and its episode or ``None`` for the season whole.
Unit = tuple[int, int | None]


@dataclass(frozen=True)
class Carrier:
    """What one release taken, or one journey, brings.

    Attributes:
        torrent: Its info hash, lower case; ``None`` for a folder dropped in the staging.
        keys: The keys of its medium.
        units: A show's seasons and episodes; ``None`` for a film.
        filed: Whether its journey filed its medium already, its Plex check still owed.
    """

    torrent: str | None
    keys: frozenset[str]
    units: frozenset[Unit] | None
    filed: bool = False


@dataclass(frozen=True)
class Coming:
    """What is on its way, read once for one answer.

    Attributes:
        units: By show key, the seasons and the episodes a release taken or a journey brings.
        asked: By show key, the seasons asked whole and the episodes asked by themselves, no release taken.
        searching: Of those, the ones a search or a take waits or runs for now.
        films: The keys of the films a release taken or a journey brings. Apart from the shows': one TMDB number
            names a film and a show.
        carriers: What brings each of them.
        refused: The torrents taken for a request whose complete download will never be filed, lower case.
    """

    units: Mapping[str, frozenset[Unit]]
    asked: Mapping[str, frozenset[Unit]] = MappingProxyType({})
    searching: Mapping[str, frozenset[Unit]] = MappingProxyType({})
    films: frozenset[str] = frozenset()
    carriers: tuple[Carrier, ...] = ()
    refused: frozenset[str] = frozenset()

    @classmethod
    def by(cls, carriers: Iterable[Carrier], refused: frozenset[str] = frozenset()) -> Coming:
        """What some releases and journeys bring together.

        Args:
            carriers: They.
            refused: The torrents whose download will never be filed.

        Returns:
            It.
        """
        kept = tuple(carriers)
        units: dict[str, set[Unit]] = {}
        films: set[str] = set()
        for one in kept:
            if one.units is None:
                films |= one.keys
                continue
            for key in one.keys:
                units.setdefault(key, set()).update(one.units)
        held = {key: frozenset(brought_by) for key, brought_by in units.items()}
        return cls(units=held, films=frozenset(films), carriers=kept, refused=refused)

    def without(self, torrents: Collection[str], *, filed: bool) -> Coming:
        """Leave out what some torrents bring: a request that gave them up waits for nothing of theirs.

        Args:
            torrents: Their info hashes, lower case.
            filed: Leave out too what the journeys that filed their medium bring.

        Returns:
            The rest, the seasons only asked left out.
        """
        kept = (one for one in self.carriers if one.torrent not in torrents and not (filed and one.filed))
        return Coming.by(kept, self.refused)

    def brings(self, ref: MediaRef, season: int | None = None, episode: int | None = None) -> bool:
        """Say whether a release taken or a journey brings a medium.

        Args:
            ref: The film, or the show.
            season: The show's season; ``None`` asks of the film.
            episode: Its episode; ``None`` asks of the season whole.

        Returns:
            Whether one does.
        """
        if season is None:
            return bool(self.films & keys_of(ref))
        units = self.taken(ref)
        return (season, None) in units or (season, episode) in units

    def of(self, ids: Mapping[str, object] | MediaRef | None) -> frozenset[Unit]:
        """The units of one show no figure says missing: brought, or asked.

        Args:
            ids: The show's ids, or its reference.

        Returns:
            Them; none for a show with no id.
        """
        return self.taken(ids) | _units_of(self.asked, ids)

    def only_asked(self, ids: Mapping[str, object] | MediaRef | None) -> frozenset[Unit]:
        """The units of one show asked that no release taken nor journey brings.

        Args:
            ids: The show's ids, or its reference.

        Returns:
            Them.
        """
        return _units_of(self.asked, ids) - self.taken(ids)

    def searched(self, ids: Mapping[str, object] | MediaRef | None) -> frozenset[int]:
        """The seasons of one show a search or a take waits or runs for, whole or for one of their episodes.

        Args:
            ids: The show's ids, or its reference.

        Returns:
            Their numbers.
        """
        return frozenset(season for season, _ in _units_of(self.searching, ids))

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
    return frozenset().union(*(units.get(key, frozenset()) for key in keys_of(ids)))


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
        asked: Callable[[], Iterable[AskedUnit]] = tuple,
        never_filed: Callable[[Mapping[str, int | None]], Collection[str]] | None = None,
    ) -> None:
        """Hold where both are; nothing is opened until a read.

        Args:
            app_db: ``app.db``.
            acquire_db: ``acquire.db``.
            asked: Reads what the shows are asked for, no release taken yet.
            never_filed: Of the torrents taken, each with the instant its request took it, those whose complete
                download will never be filed; without it, or while the client does not answer, every one comes.
        """
        self._never_filed = never_filed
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
        asked, searching = self._asked_now()
        return replace(taken, asked=asked, searching=searching)

    def _asked_now(self) -> tuple[Mapping[str, frozenset[Unit]], Mapping[str, frozenset[Unit]]]:
        """Read what is asked: what fails here costs no screen its answer.

        Returns:
            It by show key, then what of it is searched or taken now; none when ``acquire.db`` is absent, or when it
            cannot be read (logged once, until it is read again).
        """
        if not self._acquire_db.is_file():
            return {}, {}
        asked: dict[str, set[Unit]] = {}
        searching: dict[str, set[Unit]] = {}
        try:
            for one in self._asked():
                for key in one.keys:
                    asked.setdefault(key, set()).add((one.season, one.episode))
                    if one.searching:
                        searching.setdefault(key, set()).add((one.season, one.episode))
        except Exception:
            if not self._asked_unread:
                log.warning("app.tunnels.asked_seasons_unreadable", exc_info=True)
            self._asked_unread = True
            return {}, {}
        self._asked_unread = False
        kept, looked = ({key: frozenset(held) for key, held in one.items()} for one in (asked, searching))
        return kept, looked

    def _refused(self, torrents: Mapping[str, int | None]) -> frozenset[str]:
        """Read which downloads will never be filed: what fails here says that every one comes.

        Args:
            torrents: The torrents taken, each with the instant its request took it.

        Returns:
            Them.
        """
        if self._never_filed is None or not torrents:
            return frozenset()
        try:
            return frozenset(self._never_filed(torrents))
        except Exception:  # whatever the client raises: a download not known refused still comes, and hides nothing
            log.warning("app.tunnels.refused_downloads_unreadable", torrents=len(torrents), exc_info=True)
            return frozenset()

    def taken_now(self) -> Coming:
        """Read what a release or a journey brings, for an ask and for the engine: unread, a second release is taken.

        Returns:
            It, without the seasons only asked.

        Raises:
            sqlite3.Error: One cannot be read.
        """
        if not self._app_db.is_file() or not self._acquire_db.is_file():
            return NOTHING_COMING
        with closing(connect_read_only(self._app_db)) as conn:
            journeys = conn.execute(
                "SELECT lower(info_hash), followed_id, media_key, kind, season, episode, carried_json, state,"
                " filed_path IS NOT NULL FROM tunnel"
            ).fetchall()
        with closing(connect_read_only(self._acquire_db)) as conn:
            taken = conn.execute(
                "SELECT lower(w.grabbed_hash), w.media_ref_json, w.season, w.episode, p.grabbed_at FROM wanted w"
                " LEFT JOIN staging_provenance p ON p.info_hash = lower(w.grabbed_hash) WHERE w.status = 'grabbed'"
                # REMOVED FROM THE CLIENT, as the watcher read it: it brings nothing, and its season may be asked again.
                " AND NOT EXISTS (SELECT 1 FROM download_reading AS read WHERE read.removed_at IS NOT NULL"
                " AND read.info_hash = lower(w.grabbed_hash))"
            ).fetchall()
            follows = {
                row_id: (kind == "movie", keys_of(json.loads(ref)))
                for row_id, kind, ref in conn.execute("SELECT id, kind, media_ref_json FROM followed_series")
            }
        carriers: list[Carrier] = []
        # A TORRENT A JOURNEY STANDS FOR, ended or not: the journey says what is left of it.
        arrived = {row[0] for row in journeys if row[0] is not None}
        for torrent, followed_id, media_key, kind, season, episode, carried, state, filed in journeys:
            if state not in OPEN_STATES:
                continue
            of_a_film, keys = follows.get(followed_id, (kind == TunnelKind.MOVIE, frozenset()))
            keys |= {media_key} if media_key is not None else set()
            named: set[Unit] = {(int(one), int(number)) for one, number in json.loads(carried or "[]")}
            if named or season is not None:
                units: frozenset[Unit] | None = frozenset(named or {(season, episode)})
            elif of_a_film or (kind is None and followed_id is None):
                # A torrent added by hand names no kind: with no season and no episode, what it brings is a film.
                units = None
            else:
                continue
            if keys:
                carriers.append(Carrier(torrent, keys, units, bool(filed)))
        refused = self._refused({row[0]: row[4] for row in taken if row[0] is not None})
        for torrent, ref, season, episode, _taken_at in taken:
            if torrent not in arrived and torrent not in refused:
                units = None if season is None else frozenset({(season, episode)})
                carriers.append(Carrier(torrent, keys_of(json.loads(ref)), units))
        return Coming.by(carriers, refused)
