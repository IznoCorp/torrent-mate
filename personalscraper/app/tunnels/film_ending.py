"""A followed medium's journey ends its follow: a film's once Plex shows it (the operator's ruling of 2026-09-15).

The dispatch that files a film closes its request, yet the film is not confirmed: its journey still has the
Plex check to pass (``plex.py``), and a check that finds another title waits for the operator. The follow, and
the card it draws, stay until that journey ends:

- :class:`FilmJourneys` says whether an open journey still carries a film; the reconciliation that follows a
  dispatch (:mod:`personalscraper.subscribers.dispatch_reconcile`) and the detection
  (:mod:`personalscraper.acquire.detect`) keep the follow while one does;
- :class:`FollowEnding` hears the journey's end (:class:`~personalscraper.app.tunnels.events.TunnelDone`) and
  removes the follow there, in whichever process the journey ended: the worker that ran the check, or the web
  when the operator confirmed the match. A journey ended by a correction hands its Plex check to the
  correction's journey, which carries the film from then on: the follow waits for that one. A SHOW's follow ends
  there too when the show is over (:class:`~personalscraper.app.tunnels.show_ending.EndedShows`).

A journey that ends closed (its filed folder was deleted), or one whose end no process heard, is caught by the
next detection: no open journey carries the film any more. A film the library holds is acquired; one it no longer
holds was filed (:meth:`FilmJourneys.filed_at`) then deleted, and its follow ends without asking it again.
"""

from __future__ import annotations

import json
import sqlite3
import time
import unicodedata
from collections.abc import Callable, Mapping
from contextlib import closing
from datetime import date
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Protocol

from personalscraper.acquire.domain import OPEN_WANTED_STATUSES
from personalscraper.acquire.events import FilmAcquired
from personalscraper.app.tunnels.events import TunnelDone
from personalscraper.app.tunnels.model import Rung, Tunnel, TunnelId, TunnelKind, TunnelState
from personalscraper.app.tunnels.remarks import keep_follow_remark
from personalscraper.core.sqlite import connect_read_only
from personalscraper.logger import get_logger
from personalscraper.reports.reasons import StepReason, StepReasonCode

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.domain import FollowedSeries
    from personalscraper.app.tunnels.show_ending import EndedShows
    from personalscraper.core.event_bus import EventBus

__all__ = ["FollowEnding", "FilmJourneys"]

log = get_logger("app.tunnels.film_ending")

#: The states a journey is still on its way in.
_OPEN = (TunnelState.QUEUED, TunnelState.RUNNING, TunnelState.BLOCKED)


class ReadsTunnels(Protocol):
    """Where the journey that ended is read (``TunnelRepository``)."""

    def get(self, tunnel_id: TunnelId) -> Tunnel | None:
        """Read one tunnel.

        Args:
            tunnel_id: Its id.

        Returns:
            The tunnel, or ``None``.
        """
        ...


def _keys(film: FollowedSeries) -> frozenset[str]:
    """The keys a journey may name a film by.

    Args:
        film: The film's follow.

    Returns:
        ``"<provider>:<id>"`` for each id the follow holds.
    """
    ref = film.media_ref
    ids = (("tmdb", ref.tmdb_id), ("tvdb", ref.tvdb_id), ("imdb", ref.imdb_id))
    return frozenset(f"{provider}:{value}" for provider, value in ids if value is not None)


class FilmJourneys:
    """What the journeys say of a followed film: whether one still carries it, and when one last filed it.

    ``app.db`` is read only, and at each question: the journeys move while a pass runs. Absent, it holds no
    journey; one that cannot be read raises, and its caller leaves the follow as it is: an unread journey is no
    proof of anything.
    """

    def __init__(self, app_db: Path) -> None:
        """Hold where the journeys are.

        Args:
            app_db: ``app.db``.
        """
        self._app_db = app_db

    def on_their_way(self, film: FollowedSeries) -> bool:
        """Say whether an open journey still carries a film to its Plex check.

        Args:
            film: The film's follow.

        Returns:
            Whether one does.
        """
        marks = ", ".join("?" for _ in _OPEN)
        query = f"SELECT followed_id, media_key, kind, 1 FROM tunnel WHERE state IN ({marks})"  # noqa: S608 — marks only
        return bool(self._of(film, query, tuple(state.value for state in _OPEN)))

    def torrents_on_their_way(self) -> frozenset[str]:
        """Name the torrents an open journey still carries.

        Returns:
            Their lower-case info hashes.
        """
        if not self._app_db.is_file():
            return frozenset()
        marks = ", ".join("?" for _ in _OPEN)
        query = f"SELECT lower(info_hash) FROM tunnel WHERE info_hash IS NOT NULL AND state IN ({marks})"  # noqa: S608
        with closing(connect_read_only(self._app_db)) as conn:
            return frozenset(row[0] for row in conn.execute(query, tuple(state.value for state in _OPEN)))

    def filed_at(self, film: FollowedSeries) -> int | None:
        """Say when a journey last filed a film into the library.

        Its dispatch is what files it. The journey of a correction files nothing: it takes over a folder the
        library already holds, and never counts.

        Args:
            film: The film's follow.

        Returns:
            Epoch seconds; ``None`` when no journey filed it.
        """
        query = (
            "SELECT t.followed_id, t.media_key, t.kind, MAX(COALESCE(r.left_at, r.entered_at))"
            " FROM tunnel t JOIN tunnel_rung r ON r.tunnel_id = t.id"
            " WHERE t.filed_path IS NOT NULL AND r.rung = ? GROUP BY t.id"
        )
        return max(self._of(film, query, (Rung.DISPATCH.value,)), default=None)

    def answered_by(self, film: FollowedSeries) -> str | None:
        """Name the film a film's request brought in its place: the last folder it filed is another medium's now.

        Corrected since its filing, or identified as another before it. The film asked for is then neither held nor
        sought, and nothing asks it again but a person: a second download is their ratio.

        Args:
            film: The film's follow, standing or removed.

        Returns:
            The other film's title, as its library folder is named; ``None`` when the last one filed is the film
            asked for, when nothing was filed, or while a correction has not been scraped yet.
        """
        return None if film.id is None else self._brought(film.id, _keys(film))

    def answered_ids(self, acquire_db: Path, ids: Mapping[str, int | str]) -> str | None:
        """Name the same for the film a sheet names by its ids, its follow standing or removed.

        Fail-soft: a store that cannot be read loses this line, never the sheet.

        Args:
            acquire_db: ``acquire.db``, read only.
            ids: ``"tmdb"`` / ``"tvdb"`` / ``"imdb"`` → the id.

        Returns:
            The other film's title; ``None`` for a film nobody asked for too.
        """
        asked = {f"{provider}:{value}" for provider, value in ids.items()}
        try:
            with closing(connect_read_only(acquire_db)) as conn:
                rows = conn.execute(
                    "SELECT id, media_ref_json FROM followed_series WHERE kind = 'movie' ORDER BY id DESC"
                ).fetchall()
            for followed_id, ref in rows:
                if asked & {f"{key.removesuffix('_id')}:{value}" for key, value in json.loads(ref).items() if value}:
                    return self._brought(int(followed_id), frozenset(asked))
        except (sqlite3.Error, ValueError):
            log.warning("app.tunnels.answered_by_unread", exc_info=True)
        return None

    def _brought(self, followed_id: int, keys: frozenset[str]) -> str | None:
        """Name the film the last folder a follow's journeys filed holds, when it is another one.

        Args:
            followed_id: The follow.
            keys: The keys of the film asked for.

        Returns:
            Its title, or ``None``.
        """
        if not self._app_db.is_file():
            return None
        with closing(connect_read_only(self._app_db)) as conn:
            last = conn.execute(
                "SELECT media_key, filed_path FROM tunnel WHERE followed_id = ? AND filed_path IS NOT NULL"
                " ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (followed_id,),
            ).fetchone()
        if last is None or last[0] is None or last[0] in keys:
            return None
        # Two providers' ids are never compared: a key of a provider the follow holds no id of tells nothing.
        if last[0].partition(":")[0] not in {one.partition(":")[0] for one in keys}:
            return None
        return unicodedata.normalize("NFC", PurePosixPath(last[1]).name)

    def _of(self, film: FollowedSeries, query: str, values: tuple[str, ...]) -> list[int]:
        """Read one figure of each journey a query finds, for those of one film.

        A journey is a film's by the follow it carries, else by its medium's key.

        Args:
            film: The film's follow.
            query: Selects ``followed_id, media_key, kind`` and the figure.
            values: What the query binds.

        Returns:
            The figures of the film's journeys.
        """
        if not self._app_db.is_file():
            return []
        with closing(connect_read_only(self._app_db)) as conn:
            rows = conn.execute(query, values).fetchall()
        keys = _keys(film)
        return [
            int(figure)
            for followed_id, media_key, kind, figure in rows
            if (
                followed_id == film.id
                if followed_id is not None
                else media_key in keys and kind in (None, TunnelKind.MOVIE)
            )
        ]


class FollowEnding:
    """Ends the follow of the medium whose journey ended, filed and its request closed: a film, or an ended show."""

    def __init__(
        self,
        tunnels: ReadsTunnels,
        open_store: Callable[[], AcquireStore],
        on_their_way: Callable[[FollowedSeries], bool],
        ended_shows: EndedShows,
        data_dir: Path,
    ) -> None:
        """Hold where the journey and the follow are read.

        Args:
            tunnels: The journeys.
            open_store: Opens the acquire store; it is closed after each journey.
            on_their_way: Whether an open journey still carries a film (:meth:`FilmJourneys.on_their_way`): its
                follow then ends with that one.
            ended_shows: Ends the follow of a show that is over.
            data_dir: Where the journey keeps that it ended a follow, for its line in the history.
        """
        self._data_dir = data_dir
        self._ended_shows = ended_shows
        self._on_their_way = on_their_way
        self._tunnels = tunnels
        self._open_store = open_store

    def subscribe(self, bus: EventBus) -> None:
        """Hear the journeys that end on a bus, and announce there the films acquired.

        Args:
            bus: The process's bus.
        """
        bus.subscribe(TunnelDone, lambda event: self._ended(event, bus))

    def _ended(self, event: TunnelDone, bus: EventBus) -> None:
        """Remove the follow of the medium a journey brought, when nothing is left to want.

        Fail-soft: the journey has ended whatever happens here, and the next detection removes the follow.

        Args:
            event: The journey's end.
            bus: Where ``FilmAcquired`` is announced.
        """
        try:
            tunnel = self._tunnels.get(event.tunnel_id)
            if tunnel is None or not tunnel.filed:
                return
            with closing(self._open_store()) as store:
                show = _show_of(store, tunnel)
                if show is not None and self._ended_shows.end(
                    store, show, bus, today=date.today(), now=int(time.time())
                ):
                    self._say(tunnel, StepReasonCode.FOLLOW_SHOW_ENDED, show)
                film = _film_of(store, tunnel)
                if film is None or film.id is None:
                    return
                if self._on_their_way(film):
                    # A correction ended this journey and took its Plex check over.
                    log.info("tunnel.film_still_on_its_way", tunnel_id=event.tunnel_id, followed_id=film.id)
                    return
                store.follow.delete(film.id)
        except Exception:
            log.warning("tunnel.film_follow_not_ended", tunnel_id=event.tunnel_id, exc_info=True)
            return
        self._say(tunnel, StepReasonCode.FOLLOW_FILM_ENDED, film)
        log.info("tunnel.film_follow_ended", tunnel_id=event.tunnel_id, followed_id=film.id)
        bus.emit(FilmAcquired(media_ref=film.media_ref, title=film.shown_title, followed_id=film.id))

    def _say(self, tunnel: Tunnel, code: StepReasonCode, followed: FollowedSeries) -> None:
        """Keep, for the journey's line in the history, that it ended a follow.

        Args:
            tunnel: The journey.
            code: Whether a film's or a show's.
            followed: The follow that ended.
        """
        keep_follow_remark(self._data_dir, tunnel.id, StepReason(code, {"name": followed.shown_title}))


def _film_of(store: AcquireStore, tunnel: Tunnel) -> FollowedSeries | None:
    """The standing follow of the film a journey filed, once its request is closed.

    Args:
        store: The acquire store.
        tunnel: The journey, its medium filed.

    Returns:
        The follow; ``None`` for a show, for a medium nobody follows, or while a request of the film is open.
    """
    if tunnel.followed_id is not None:
        film = store.follow.get(tunnel.followed_id)
    else:
        films = (one for one in store.follow.list_active() if one.kind == "movie")
        film = next((one for one in films if tunnel.media_key in _keys(one)), None)
    if film is None or film.id is None or film.kind != "movie" or film.removed_at is not None:
        return None
    rows = store.wanted.list_for_followed(film.id, kind="movie")
    return film if rows and all(one.status not in OPEN_WANTED_STATUSES for one in rows) else None


def _show_of(store: AcquireStore, tunnel: Tunnel) -> FollowedSeries | None:
    """The follow of the show a journey filed an episode of, found as a film's is.

    Args:
        store: The acquire store.
        tunnel: The journey, its medium filed.

    Returns:
        The follow; ``None`` for a film, or for a medium nobody follows.
    """
    if tunnel.followed_id is not None:
        found = store.follow.get(tunnel.followed_id)
        return found if found is not None and found.kind == "show" else None
    if tunnel.kind is TunnelKind.MOVIE:
        return None
    shows = (one for one in store.follow.list_active() if one.kind == "show")
    return next((one for one in shows if tunnel.media_key in _keys(one)), None)
