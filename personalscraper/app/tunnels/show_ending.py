"""A show's follow ends as a film's does, once the show is OVER and Plex holds it (the operator, 2026-12-29).

« Si elles sont terminées, c'est comme les films. Ils peuvent partir du suivi une fois que le dernier épisode a bien
été intégré dans la médiathèque Plex » ; « Si la série n'a pas été annoncée comme terminée, alors elle n'est pas
retirée ». A show leaves when, all at once:

- its provider announces it ended, and lists nothing still to come, dated or not
  (:func:`~personalscraper.app.acquisition.states.aired_when_over`), in a catalogue read lately;
- the library holds every aired episode, and none of its asks is open;
- no journey still carries it, and Plex shows it: each journey that filed it passed its Plex check, which is what a
  film's follow waits for. A show no journey filed, or one filed by a journey that ended without that check, is
  looked up in Plex by its folders: every aired episode must be among the files Plex lists, under the show's own id.

A show BETWEEN TWO SEASONS leaves on the same proofs (the operator, 2027-01-02: « À un mois après, on peut retirer une
série du suivi si elle n'a pas de nouvel épisode annoncé »): a month after its last episode, nothing announced
(:func:`~personalscraper.app.acquisition.states.aired_when_resting`). ONE THAT WAITS FOR ITS NEXT SEASON STAYS: followed
after its last episode, when nothing of it was left to bring, it can only be that. SO DOES ONE SOMEBODY KEEPS:
« Garder », answered in « À traiter » (:mod:`~personalscraper.app.acquisition.long_waits`), holds the follow until a
new episode airs.

ANYTHING UNKNOWN KEEPS THE FOLLOW: a catalogue not read lately, an index or a journey that cannot be read, a Plex that
is not wired or does not answer. The next detection asks again.

:meth:`EndedShows.end` is called where a film's follow ends: at the end of a journey
(:class:`~personalscraper.app.tunnels.film_ending.FollowEnding`) and by the detection
(:class:`~personalscraper.acquire.detect.DetectService`). It removes the follow and nothing else: no file, torrent nor
obligation is touched.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Final, Protocol

from personalscraper.acquire.domain import OPEN_WANTED_STATUSES, series_has_ended
from personalscraper.acquire.events import SeriesUnfollowed
from personalscraper.app.acquisition.states import aired_when_over, aired_when_resting
from personalscraper.app.tunnels.model import OPEN_STATES, Rung, RungState, TunnelKind, TunnelState
from personalscraper.conf.plex_scope import library_settings
from personalscraper.core.identity import keys_of
from personalscraper.core.sqlite import connect_read_only
from personalscraper.indexer.library_view import LibraryIndex
from personalscraper.logger import get_logger
from personalscraper.maintenance.plex_guard import norm_path

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.domain import FollowedSeries, SeriesCatalog, WantedKind
    from personalscraper.api.plex import PlexItem
    from personalscraper.conf.models.config import Config
    from personalscraper.config import Settings
    from personalscraper.core.event_bus import EventBus
    from personalscraper.core.identity import MediaRef

__all__ = ["EndedShows"]

log = get_logger("app.tunnels.show_ending")

#: How long a kept catalogue is believed when a journey ends: two passes of the daily detection.
_CATALOGUE_FRESH_S: Final = 2 * 86_400

_ASK_KINDS: Final[tuple[WantedKind, ...]] = ("episode", "season")


#: Each journey still open or that filed its medium, and how its last Plex check went.
_JOURNEYS_SQL: Final = """
SELECT t.followed_id, t.media_key, t.kind, t.state,
       (SELECT r.state FROM tunnel_rung r WHERE r.tunnel_id = t.id AND r.rung = ? ORDER BY r.rowid DESC LIMIT 1)
FROM tunnel t WHERE t.filed_path IS NOT NULL OR t.state IN (?, ?, ?)
"""

#: Each aired episode, to the files that hold it, each with the show's folder it lies in.
_Held = dict[tuple[int, int], list[tuple[Path, Path]]]


class ListsShows(Protocol):
    """The Plex server, as a show's folder is looked up in it (``PlexClient``)."""

    def show_under(self, folder: Path) -> tuple[PlexItem, frozenset[str]] | None:
        """Find the show under a folder.

        Args:
            folder: The folder.

        Returns:
            The show and the files Plex lists there; ``None`` when it shows none, or does not answer.
        """
        ...


def _ids(ref: MediaRef) -> dict[str, int | str]:
    """The provider ids a show is known by.

    Args:
        ref: The show.

    Returns:
        Each provider to its id.
    """
    ids = {"tvdb": ref.tvdb_id, "tmdb": ref.tmdb_id, "imdb": ref.imdb_id}
    return {provider: value for provider, value in ids.items() if value is not None}


def _awaits_next(store: AcquireStore, follow: FollowedSeries, episodes: Iterable[tuple[int, int, date | None]]) -> bool:
    """Whether somebody follows a show for its next season: since after its last episode, with nothing of it to bring.

    OR SAID SO: « Garder » on that last episode, by who follows it still and since before the answer.

    EACH FOLLOWER'S OWN DATE COUNTS, beside the row's: a show followed again, or joined, keeps the row it had.

    Args:
        store: The open acquire store.
        follow: The show's follow.
        episodes: Its episodes, ``(season, episode, air date)``.

    Returns:
        Whether one of them keeps it, or, since one of these dates, no episode aired and none was asked for.
    """
    if follow.id is None:
        return False
    last = max((day for _, _, day in episodes if day is not None), default=date.min)
    asked = [row.enqueued_at for kind in _ASK_KINDS for row in store.wanted.list_for_followed(follow.id, kind=kind)]
    followers = {one.account_id: one.since for one in store.requesters.list_for(follow.id) if one.via == "follow"}
    for account_id, (answered, at) in store.long_waits.keepers(follow.id).items():
        # A follow with no requester is the owner's, who alone may have answered.
        since = followers.get(account_id) if followers else follow.added_at
        if since is not None and answered >= last and at >= since:
            return True
    return any(
        last < datetime.fromtimestamp(since).date() and all(one < since for one in asked)
        for since in (follow.added_at, *followers.values())
    )


class EndedShows:
    """Ends the follow of a show that is over or between two seasons, held whole and shown by Plex."""

    def __init__(self, *, app_db: Path, index_db: Path, plex: Callable[[], ListsShows | None]) -> None:
        """Hold where the facts are read; nothing is opened yet.

        Args:
            app_db: ``app.db``, the journeys.
            index_db: ``library.db``, the files held.
            plex: Opens the Plex server's client; it answers ``None`` where none is wired: only a journey's own Plex
                check then proves a show.
        """
        self._app_db = app_db
        self._index = LibraryIndex(index_db)
        self._plex = plex

    @classmethod
    def for_environment(cls, config: Config, settings: Settings) -> EndedShows:
        """Build it over an environment's databases and Plex server.

        Args:
            config: The configuration.
            settings: The settings.

        Returns:
            The rule, bound.
        """
        index_db = config.indexer.db_path
        assert index_db is not None  # resolved by the config loader

        def plex() -> ListsShows | None:
            """Open a client whose sections are read anew; ``None`` without a token."""
            from personalscraper.api.plex import PlexClient  # noqa: PLC0415 — loaded only when Plex is asked

            server = library_settings(config, settings)
            return PlexClient(server.plex_url, server.plex_token) if server.plex_token else None

        return cls(app_db=config.app_db_path, index_db=index_db, plex=plex)

    def end(
        self,
        store: AcquireStore,
        show: FollowedSeries,
        bus: EventBus,
        *,
        today: date,
        now: int,
        polled: SeriesCatalog | None = None,
    ) -> bool:
        """Remove a show's follow when the show is over, held whole and shown by Plex; leave it otherwise.

        It never raises: what cannot be read proves nothing, and the follow stays.

        Args:
            store: The open acquire store.
            show: The show's follow.
            bus: Where its removal is announced, after the commit.
            today: The reference date.
            now: The instant, epoch seconds.
            polled: What the provider answered in this very pass, which must say the show over too; ``None`` at the
                end of a journey, which asks no provider.

        Returns:
            Whether the follow ended.
        """
        if show.id is None:
            return False
        try:
            if polled is not None and self._announced_over(polled, today) is None:
                return False
            aired = self._over(store, show.id, today=today, now=now)
            if aired is None:
                return False
            held = self._held(show.media_ref, aired)
            if held is None:
                return False
            if not self._shown(show, held):
                log.info("tunnel.show_awaits_plex", followed_id=show.id, title=show.shown_title)
                return False
            with store.transaction():
                # Plex was asked meanwhile: what a person asked since then stands.
                if self._over(store, show.id, today=today, now=now) != aired:
                    return False
                store.follow.delete(show.id)
        except Exception:
            log.warning("tunnel.show_follow_not_ended", followed_id=show.id, title=show.shown_title, exc_info=True)
            return False
        log.info("tunnel.show_follow_ended", followed_id=show.id, title=show.shown_title, episodes=len(aired))
        bus.emit(SeriesUnfollowed(media_ref=show.media_ref))
        return True

    def would_end(self, store: AcquireStore, show: FollowedSeries, *, today: date, polled: SeriesCatalog) -> bool:
        """Say whether a detection would end a show's follow, on the catalogue this pass read and has not kept.

        THE SAME CONDITIONS AS :meth:`end`, and nothing written; Plex is asked, which only reads. An open ask of an
        episode the library holds does not count: the detection closes those asks before it ends anything.
        It never raises: what cannot be read proves nothing.

        Args:
            store: The open acquire store.
            show: The show's follow.
            today: The reference date.
            polled: What the provider answered in this very pass.

        Returns:
            Whether the follow would end.
        """
        if show.id is None:
            return False
        try:
            follow = store.follow.get(show.id)
            aired = self._announced_over(polled, today)
            if aired is None or follow is None or follow.removed_at is not None or follow.scope != "follow":
                return False
            seasons = {season for season, _ in aired}
            for kind in _ASK_KINDS:
                for row in store.wanted.list_for_followed(show.id, kind=kind):
                    answered = row.season in seasons if kind == "season" else (row.season, row.episode) in aired
                    if row.status in OPEN_WANTED_STATUSES and not answered:
                        return False
            known = [(one.season, one.episode, one.air_date) for one in polled.episodes]
            if not series_has_ended(polled.series_status) and _awaits_next(store, follow, known):
                return False
            held = self._held(show.media_ref, aired)
            return held is not None and self._shown(show, held)
        except Exception:
            log.warning("tunnel.show_ending_not_previewed", followed_id=show.id, title=show.shown_title, exc_info=True)
            return False

    @staticmethod
    def _announced_over(polled: SeriesCatalog, today: date) -> frozenset[tuple[int, int]] | None:
        """The aired episodes of a show its provider has just said over, or between two seasons.

        Args:
            polled: What the provider answered.
            today: The reference date.

        Returns:
            Them; ``None`` when it was read in part or says neither.
        """
        if not polled.complete:
            return None
        episodes = [(one.season, one.episode, one.air_date) for one in polled.episodes]
        said = (polled.series_status, episodes, polled.undated_seasons, today)
        return aired_when_over(*said) or aired_when_resting(*said)

    @staticmethod
    def _over(store: AcquireStore, followed_id: int, *, today: date, now: int) -> frozenset[tuple[int, int]] | None:
        """The aired episodes of a standing follow whose show is over and asks for nothing.

        Args:
            store: The open acquire store.
            followed_id: The follow.
            today: The reference date.
            now: The instant, epoch seconds.

        Returns:
            Them; ``None`` when the show is neither, its catalogue is old or unknown, or an ask is open.
        """
        follow = store.follow.get(followed_id)
        if follow is None or follow.removed_at is not None or follow.scope != "follow":
            return None
        known = store.catalogue.followed(followed_id, today=today)
        if not known.episodes or known.fetched_at is None or now - known.fetched_at > _CATALOGUE_FRESH_S:
            return None
        asks = (row for kind in _ASK_KINDS for row in store.wanted.list_for_followed(followed_id, kind=kind))
        if any(row.status in OPEN_WANTED_STATUSES for row in asks):
            return None
        episodes = [(one.season, one.episode, one.air_date) for one in known.episodes]
        said = (known.status, episodes, known.undated_seasons, today)
        over = aired_when_over(*said)
        if over is not None:
            return over
        return None if _awaits_next(store, follow, episodes) else aired_when_resting(*said)

    def _held(self, ref: MediaRef, aired: frozenset[tuple[int, int]]) -> _Held | None:
        """The files of a show's aired episodes in the library.

        Args:
            ref: The show.
            aired: Its aired episodes.

        Returns:
            The files of each; ``None`` when the library lacks one.
        """
        held: _Held = {}
        with self._index.reader() as reader:
            items = {
                item.item_id
                for provider, value in _ids(ref).items()
                for item in reader.holders(provider, str(value), "show")
            }
            for file in reader.episode_files() if items else []:
                if file.item_id not in items or file.size_bytes <= 0 or file.mount_path is None:
                    continue
                root = Path(file.mount_path)
                place = (root / file.directory.strip("/") / file.name, root / file.media_folder)
                for number in file.numbers:
                    held.setdefault((file.season, number), []).append(place)
        return {one: held[one] for one in aired} if aired <= held.keys() else None

    def _shown(self, show: FollowedSeries, held: _Held) -> bool:
        """Whether Plex shows a show the library holds whole.

        Args:
            show: The show's follow.
            held: The files of its aired episodes.

        Returns:
            Whether every journey that filed it passed its Plex check, or else Plex lists each episode now.
        """
        passed = self._journeys_passed(show)
        if passed is not None:
            return passed
        client = self._plex()
        if client is None:
            return False
        guids = {f"{provider}://{value}" for provider, value in _ids(show.media_ref).items()}
        listed: set[str] = set()
        for folder in sorted({folder for places in held.values() for _, folder in places}):
            found = client.show_under(folder)
            if found is not None and guids & set(found[0].guids):
                listed |= {norm_path(name) for name in found[1]}
        return all(any(norm_path(str(path)) in listed for path, _ in places) for places in held.values())

    def _journeys_passed(self, show: FollowedSeries) -> bool | None:
        """What the journeys say of a show's place in Plex.

        Args:
            show: The show's follow.

        Returns:
            ``False`` while one still carries it, ``True`` when each that filed it passed its Plex check, ``None`` when
            they do not say: none filed it, or one ended without that check.
        """
        if not self._app_db.is_file():
            return None
        with closing(connect_read_only(self._app_db)) as conn:
            rows = conn.execute(_JOURNEYS_SQL, (Rung.PLEX.value, *(state.value for state in OPEN_STATES))).fetchall()
        keys = keys_of(show.media_ref)
        # A journey of no known kind counts too: its key may be a film's, and it then only asks Plex.
        own = [
            (kind, state, check)
            for followed_id, key, kind, state, check in rows
            if followed_id == show.id or (key in keys and kind != TunnelKind.MOVIE)
        ]
        if any(state in OPEN_STATES for _, state, _ in own):
            return False
        checked = all(
            kind is not None and state == TunnelState.DONE and check == RungState.DONE for kind, state, check in own
        )
        return True if own and checked else None
