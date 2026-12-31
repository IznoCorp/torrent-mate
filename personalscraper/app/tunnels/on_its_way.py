"""Which episodes of a show are on their way to the library: the one derivation every figure reads.

A missing episode is one that aired, that the library does not hold AND that nothing brings. An episode on its way
said missing offered its recovery a second time, and each screen counted it its own way (the operator, 2026-12-30).

Two facts say an episode is on its way, read together:

- a JOURNEY not ended carries it, from its arrival to its Plex check included, stopped for a person or not. Sorted, its
  release names its episodes and those alone are on their way; before, what the requests holding its torrent asked: a
  journey just opened names nothing yet, and an episode being copied was said missing by every screen. What it FILED
  still comes, its journey ended or not, while the library's index is owed the folder: a scan held the index;
- a RELEASE TAKEN for it is downloading, its journey not opened yet, and the torrent client still holds it. Once a
  journey stands for that torrent the journey alone speaks: ended with an episode left out, that episode is missing
  again.

A FILM is on its way by the same two facts. THE ENGINE READS THIS TOO, before it asks, searches or takes a release
(:mod:`personalscraper.acquire.arriving`): a torrent added by hand holds back a second one.

A third says it of the figures alone: what is ASKED (:attr:`Coming.asked`), its release not taken yet, a season as an
episode. What a person asked for, for as long as the request stands, a search that found nothing included; what a
follow looks for by itself, until it was searched in vain. The counts say it apart from what truly comes, so no screen
counts it missing. It brings no file.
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

from personalscraper.app.tunnels.model import TunnelKind, TunnelState
from personalscraper.core.sqlite import connect_read_only
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.app.accounts.actor import Actor
    from personalscraper.app.tunnels.facts import AskedUnit
    from personalscraper.core.identity import MediaRef

__all__ = ["NOTHING_COMING", "Carrier", "Coming", "OnItsWay", "Unit", "brought", "show_keys"]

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
        searching: The ones a search or a take waits or runs for now, those missing it looks for again included.
        films: The keys of the films a release taken or a journey brings. Apart from the shows': one TMDB number
            names a film and a show.
        carriers: What brings each of them.
    """

    units: Mapping[str, frozenset[Unit]]
    asked: Mapping[str, frozenset[Unit]] = MappingProxyType({})
    searching: Mapping[str, frozenset[Unit]] = MappingProxyType({})
    films: frozenset[str] = frozenset()
    carriers: tuple[Carrier, ...] = ()

    @classmethod
    def by(cls, carriers: Iterable[Carrier]) -> Coming:
        """What some releases and journeys bring together.

        Args:
            carriers: They.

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
        return cls(units=held, films=frozenset(films), carriers=kept)

    def without(self, torrents: Collection[str], *, filed: bool) -> Coming:
        """Leave out what some torrents bring: a request that gave them up waits for nothing of theirs.

        Args:
            torrents: Their info hashes, lower case.
            filed: Leave out too what the journeys that filed their medium bring.

        Returns:
            The rest, the seasons only asked left out.
        """
        return Coming.by(one for one in self.carriers if one.torrent not in torrents and not (filed and one.filed))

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
            return bool(self.films & _keys_of(ref))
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
    return frozenset().union(*(units.get(key, frozenset()) for key in _keys_of(ids)))


def _keys_of(ids: Mapping[str, object] | MediaRef) -> frozenset[str]:
    """Name a medium by each id it is known by, from its ids or its reference.

    Args:
        ids: Either.

    Returns:
        Its keys.
    """
    named = ids if isinstance(ids, Mapping) else {"tvdb": ids.tvdb_id, "tmdb": ids.tmdb_id, "imdb": ids.imdb_id}
    return show_keys(named)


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


def _unit(season: int | None, episode: int | None) -> frozenset[Unit] | None:
    """What one request asked, or one record filed.

    Args:
        season: Its season; ``None`` for a film.
        episode: Its episode; ``None`` for the season whole.

    Returns:
        It; ``None`` for a film.
    """
    return None if season is None else frozenset({(season, episode)})


def _held_for(
    requests: Iterable[tuple[int, str, str, int | None, int | None]],
) -> dict[str | int | None, list[Carrier]]:
    """What each torrent was taken for, whatever became of the request since: its files come all the same.

    Args:
        requests: The requests that hold one: their row, its hash, their medium, season and episode.

    Returns:
        What they asked, by torrent and by request.
    """
    held: dict[str | int | None, list[Carrier]] = {}
    for wanted_id, torrent, ref, season, episode in requests:
        one = Carrier(torrent, show_keys(json.loads(ref)), _unit(season, episode))
        held.setdefault(torrent, []).append(one)
        held.setdefault(wanted_id, []).append(one)
    return held


class OnItsWay:
    """Reads what is on its way, from ``app.db`` (the journeys) and ``acquire.db`` (the releases taken)."""

    def __init__(
        self,
        *,
        app_db: Path,
        acquire_db: Path,
        asked: Callable[[], Iterable[AskedUnit]] = tuple,
        unindexed: Callable[[], Mapping[str, float]] = dict,
    ) -> None:
        """Hold where both are; nothing is opened until a read.

        Args:
            app_db: ``app.db``.
            acquire_db: ``acquire.db``.
            asked: Reads what the shows are asked for, no release taken yet.
            unindexed: Reads the filed folders the index was not told of yet, each with since when it is owed
                (:func:`~personalscraper.app.tunnels.filed_index.index_owed`).
        """
        self._app_db = app_db
        self._acquire_db = acquire_db
        self._asked = asked
        self._unindexed = unindexed
        self._asked_unread = False

    def read(self, reader: Actor | None = None) -> Coming:
        """Read what is on its way now.

        Args:
            reader: The account whose screens say it: an ask its own pause leaves aside is not in it
                (:func:`~personalscraper.app.tunnels.read_model.left_aside`). ``None`` reads every ask.

        Returns:
            It; nothing when a database is absent or cannot be read (logged): the figures then say missing what may
            be coming, and the queue still says what it carries. The seasons asked unread, what is taken stands.
        """
        # WHAT IS ASKED IS READ FIRST: read after, a request whose release was taken in between was in neither, and
        # its episodes read missing for one answer. In both, it is taken (``Coming.only_asked``).
        asked, searching = self._asked_now(reader)
        try:
            taken = self.taken_now()
        except sqlite3.Error:
            log.warning("app.tunnels.on_its_way_unreadable", exc_info=True)
            return NOTHING_COMING
        return replace(taken, asked=asked, searching=searching)

    def _asked_now(self, reader: Actor | None) -> tuple[Mapping[str, frozenset[Unit]], Mapping[str, frozenset[Unit]]]:
        """Read what is asked: what fails here costs no screen its answer.

        Args:
            reader: The account it is read for; ``None`` for every ask.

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
                if reader is not None and one.left_aside_for(reader):
                    continue
                for key in one.keys:
                    if not one.missing:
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

    def taken_now(self) -> Coming:
        """Read what a release or a journey brings, for an ask and for the engine: unread, a second release is taken.

        Returns:
            It, without the seasons only asked.

        Raises:
            sqlite3.Error: One cannot be read.
        """
        if not self._app_db.is_file() or not self._acquire_db.is_file():
            return NOTHING_COMING
        # READ FIRST: a folder told to the index meanwhile is held by the library, which every caller reads after.
        unindexed = self._unindexed()
        with closing(connect_read_only(self._app_db)) as conn:
            journeys = conn.execute(
                "SELECT lower(info_hash), followed_id, media_key, kind, season, episode, carried_json, state,"
                " filed_path, wanted_id FROM tunnel"
            ).fetchall()
            filed_units = (
                conn.execute(
                    "SELECT lower(one.info_hash), journey.followed_id, one.media_key, one.season, one.episode,"
                    " one.filed_at FROM filed_release AS one JOIN tunnel AS journey ON journey.id = one.tunnel_id"
                ).fetchall()
                if unindexed
                else []
            )
        with closing(connect_read_only(self._acquire_db)) as conn:
            requests = conn.execute(
                "SELECT id, lower(grabbed_hash), media_ref_json, season, episode,"
                # A RELEASE HANDED TO THE CLIENT holds its request, « searching » until the client answered.
                " status IN ('grabbed', 'searching')"
                # REMOVED FROM THE CLIENT, as the watcher read it: it brings nothing, and its season may be asked again.
                " AND NOT EXISTS (SELECT 1 FROM download_reading AS read WHERE read.removed_at IS NOT NULL"
                " AND read.info_hash = lower(wanted.grabbed_hash))"
                " FROM wanted WHERE grabbed_hash IS NOT NULL AND grabbed_hash != ''"
            ).fetchall()
            follows = {
                row_id: (kind == "movie", show_keys(json.loads(ref)))
                for row_id, kind, ref in conn.execute("SELECT id, kind, media_ref_json FROM followed_series")
            }
        held_for = _held_for(row[:5] for row in requests)
        owed_since = {row[2]: int(unindexed[row[8]]) for row in journeys if row[8] in unindexed}
        carriers = [
            Carrier(
                torrent, follows.get(followed_id, (False, frozenset()))[1] | {key}, _unit(season, episode), filed=True
            )
            for torrent, followed_id, key, season, episode, filed_at in filed_units
            if key in owed_since and filed_at >= owed_since[key]
        ]
        # A TORRENT A JOURNEY STANDS FOR, ended or not: the journey says what is left of it.
        arrived = {row[0] for row in journeys if row[0] is not None}
        for torrent, followed_id, media_key, kind, season, episode, carried, state, filed, wanted_id in journeys:
            if state not in _OPEN:
                continue
            of_a_film, keys = follows.get(followed_id, (kind == TunnelKind.MOVIE, frozenset()))
            keys |= {media_key} if media_key is not None else set()
            named: set[Unit] = {(int(one), int(number)) for one, number in json.loads(carried or "[]")}
            if named or season is not None:
                units: frozenset[Unit] | None = frozenset(named or {(season, episode)})
            elif not of_a_film and (asked := held_for.get(torrent) or held_for.get(wanted_id)):
                # NOTHING NAMED YET: each request that holds its torrent says what it was taken for.
                carriers.extend(replace(one, torrent=torrent, filed=filed is not None) for one in asked)
                continue
            elif of_a_film or (kind is None and followed_id is None):
                # A torrent added by hand names no kind: with no season and no episode, what it brings is a film.
                units = None
            else:
                continue
            if keys:
                carriers.append(Carrier(torrent, keys, units, filed is not None))
        coming = {torrent for _, torrent, _, _, _, comes in requests if comes and torrent not in arrived}
        carriers.extend(one for torrent in sorted(coming) for one in held_for[torrent])
        return Coming.by(carriers)
