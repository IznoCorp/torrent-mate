"""A film's follow ends once Plex shows the film (the operator's ruling of 2026-09-15).

The dispatch that files a film closes its request, yet the film is not confirmed: its journey still has the
Plex check to pass (``plex.py``), and a check that finds another title waits for the operator. The follow, and
the card it draws, stay until that journey ends:

- :func:`films_on_their_way` says whether an open journey still carries a film; the reconciliation that follows a
  dispatch (:mod:`personalscraper.subscribers.dispatch_reconcile`) and the detection
  (:mod:`personalscraper.acquire.detect`) keep the follow while it does;
- :class:`FilmFollowEnding` hears the journey's end (:class:`~personalscraper.app.tunnels.events.TunnelDone`) and
  removes the follow there, in whichever process the journey ended: the worker that ran the check, or the web
  when the operator confirmed the match.

A journey that ends closed (its filed folder was deleted), or one whose end no process heard, is caught by the
next detection: no open journey carries the film any more, and the library says whether it is held.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from personalscraper.acquire.domain import OPEN_WANTED_STATUSES
from personalscraper.acquire.events import FilmAcquired
from personalscraper.app.tunnels.events import TunnelDone
from personalscraper.app.tunnels.model import Tunnel, TunnelId, TunnelKind, TunnelState
from personalscraper.core.sqlite import connect_read_only
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.domain import FollowedSeries
    from personalscraper.core.event_bus import EventBus

__all__ = ["FilmFollowEnding", "films_on_their_way"]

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


def films_on_their_way(app_db: Path) -> Callable[[FollowedSeries], bool]:
    """Say, film by film, whether an open journey still carries it to its Plex check.

    Args:
        app_db: ``app.db``, read only and at each question: the journeys move while a pass runs.

    Returns:
        The predicate. ``app.db`` absent holds no journey; one that cannot be read raises, and its caller
        keeps the follow: an unread journey is no proof that Plex shows the film.
    """

    def carried(film: FollowedSeries) -> bool:
        """Whether an open journey carries a film: by its follow, or by its medium's key.

        Args:
            film: The film's follow.

        Returns:
            Whether one does.
        """
        if not app_db.is_file():
            return False
        with closing(connect_read_only(app_db)) as conn:
            marks = ", ".join("?" for _ in _OPEN)
            rows = conn.execute(
                f"SELECT followed_id, media_key, kind FROM tunnel WHERE state IN ({marks})",  # noqa: S608 — marks only
                tuple(state.value for state in _OPEN),
            ).fetchall()
        keys = _keys(film)
        return any(
            followed_id == film.id
            if followed_id is not None
            else media_key in keys and kind in (None, TunnelKind.MOVIE)
            for followed_id, media_key, kind in rows
        )

    return carried


class FilmFollowEnding:
    """Ends the follow of the film whose journey ended, its medium filed and its request closed."""

    def __init__(self, tunnels: ReadsTunnels, open_store: Callable[[], AcquireStore]) -> None:
        """Hold where the journey and the follow are read.

        Args:
            tunnels: The journeys.
            open_store: Opens the acquire store; it is closed after each journey.
        """
        self._tunnels = tunnels
        self._open_store = open_store

    def subscribe(self, bus: EventBus) -> None:
        """Hear the journeys that end on a bus, and announce there the films acquired.

        Args:
            bus: The process's bus.
        """
        bus.subscribe(TunnelDone, lambda event: self._ended(event, bus))

    def _ended(self, event: TunnelDone, bus: EventBus) -> None:
        """Remove the follow of the film a journey brought, when nothing is left to want.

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
                film = _film_of(store, tunnel)
                if film is None or film.id is None:
                    return
                store.follow.delete(film.id)
        except Exception:
            log.warning("tunnel.film_follow_not_ended", tunnel_id=event.tunnel_id, exc_info=True)
            return
        log.info("tunnel.film_follow_ended", tunnel_id=event.tunnel_id, followed_id=film.id)
        bus.emit(FilmAcquired(media_ref=film.media_ref, title=film.title, followed_id=film.id))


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
