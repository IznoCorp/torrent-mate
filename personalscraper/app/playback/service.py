"""The reads of the playback: who watches what, on what.

One right, ``playback.view``, sees all of it and without it nothing of it is answered (the operator, 2027-01-01).
The player's remote (``playback.command``) has its own reads, which name nobody (``app/remote``).
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Final, Literal

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.authorise import requires
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.accounts.rights import Right
from personalscraper.app.errors import AppNotFound, RefusalCode
from personalscraper.app.library.one_title import TitleBook
from personalscraper.app.playback.listener import HEARD_AT_SETTING, IDLE_S, PLEX_SETTING
from personalscraper.app.playback.model import (
    Device,
    DeviceRow,
    MediumPerson,
    NowRow,
    Person,
    PersonRow,
    Playback,
    Played,
    Viewing,
    ViewingQuery,
    ViewingRow,
)
from personalscraper.app.playback.shared import Link, is_person, shareable
from personalscraper.app.playback.shelf import PlexShelf
from personalscraper.app.store.store import AppStore
from personalscraper.core.identity import MediaRef

__all__ = ["PlaybackService", "PlaybackView", "people_of", "ref_of"]

#: Past this silence the server is said away.
_AWAY_S: Final = IDLE_S + 60.0
#: The relay of Plex's picture of a viewing's item.
_POSTER_ROUTE: Final = "/api/v1/playback/viewings/{viewing}/poster"
_AVATAR: Final = "https://plex.tv/users/{uuid}/avatar"

#: The relay of Plex's picture of an episode, by the show's provider id.
_STILL_ROUTE: Final = "/api/v1/media/{provider}/{provider_id}/episodes/{season}/{episode}/still"
#: Whether the reader may command or end the playback on a device.
type May = Callable[[Actor, DeviceRow], bool]
#: Plex's picture of an item and its type.
type Picture = Callable[[str], tuple[bytes, str] | None]


def _never(actor: Actor, device: DeviceRow) -> bool:
    """Say that nothing is commanded.

    Args:
        actor: Who asks.
        device: Which device.

    Returns:
        ``False``.
    """
    return False


def people_of(store: AppStore, account_id: str) -> set[int]:
    """Say whose viewings count as an account's: its own identity's, and those of the profiles it shares.

    This is for what is proposed to the account and what it has seen. It is never who the reader is, nor what the
    reader may see: those are :class:`PlaybackView`'s, on the account's own link alone.

    Args:
        store: The environment's ``app.db``.
        account_id: The account.

    Returns:
        Their numbers; none for an account whose access is cut, or with neither a Plex identity nor a shared profile.
    """
    account = store.accounts.account(AccountId(account_id))
    if account is None or not account.sign_in_allowed:
        return set()
    link = store.accounts.plex_link(account.id)
    found: set[int] = set()
    if link is not None:
        told = (link.plex_id, link.server_access == "owner", link.plex_uuid)
        found = {row.id for row in store.playback.people() if is_person(row, told)}
    given = store.playback.shared_with(account.id)
    if given:
        found |= given & {row.id for row in shareable(store)}
    return found


class PlaybackView:
    """Says who a reader may see, and what of a playback: the one cut, shared with the remote."""

    def __init__(
        self,
        store: AppStore,
        *,
        book: Callable[[], TitleBook],
        link_of: Callable[[str], Link | None],
        picture: Picture | None = None,
        commandable: May = _never,
        stoppable: May = _never,
    ) -> None:
        """Keep what is read.

        Args:
            store: The environment's ``app.db``.
            book: The library's titles and posters.
            link_of: An account's link to its plex.tv identity.
            picture: Reads Plex's picture of an item; ``None`` without a Plex.
            commandable: Whether the reader may command a device.
            stoppable: Whether the reader may end what a device plays.
        """
        self._store = store
        self.titles = book
        self._link_of = link_of
        self.picture = picture
        self.commandable = commandable
        self.stoppable = stoppable

    def playbacks(self, actor: Actor, rows: list[NowRow]) -> list[Playback]:
        """Say playbacks to a reader who may see them.

        Args:
            actor: Who reads.
            rows: Playbacks of people the reader may see.

        Returns:
            Them, each with what the reader may do to it.
        """
        people = self.visible(actor)
        devices = {one.id: one for one in self._store.playback.devices()}
        book = self.titles()
        found = []
        for now in rows:
            row = None if now.viewing.device_id is None else devices.get(now.viewing.device_id)
            found.append(
                Playback(
                    now=now,
                    person=people[now.viewing.person_id],
                    device=None if row is None else _device(row),
                    played=self.played(now.viewing, book),
                    commandable=row is not None and now.viewing.at_home is not False and self.commandable(actor, row),
                    stoppable=row is not None and bool(now.session_id) and self.stoppable(actor, row),
                )
            )
        return found

    def visible(self, actor: Actor) -> dict[int, Person]:
        """Say whose playbacks the reader may see: everybody's with ``playback.view``, nobody's without.

        Args:
            actor: Who reads.

        Returns:
            TorrentMate's number → the person.
        """
        if not actor.holds(Right.PLAYBACK_VIEW):
            return {}
        link = self._link_of(actor.account_id)
        found: dict[int, Person] = {}
        for row in self._store.playback.people():
            me = link is not None and is_person(row, link)
            avatar = _AVATAR.format(uuid=link[2]) if me and link is not None else None
            found[row.id] = Person(row.id, row.name, avatar, row.circle, me)
        return found

    def own(self, actor: Actor) -> set[int]:
        """Say which of those who watch is the reader.

        Args:
            actor: Who asks.

        Returns:
            Their numbers; none for an account with no Plex identity.
        """
        link = self._link_of(actor.account_id)
        return set() if link is None else {row.id for row in self._store.playback.people() if is_person(row, link)}

    def played(self, row: ViewingRow, book: TitleBook, *, relayed: bool = True) -> Played:
        """Say what a viewing is of, with the library's title and poster when it holds the medium.

        Args:
            row: The viewing.
            book: The library's titles.
            relayed: Point at Plex's picture when the library holds none; a reader without ``playback.view``
                may not be served it.

        Returns:
            It.
        """
        ref = ref_of(row.provider, row.provider_id)
        kind: Literal["movie", "show"] = "show" if row.kind == "episode" else "movie"
        held = book.held(ref, kind)
        poster = book.poster(ref, kind)
        if (
            poster is None
            and relayed
            and self.picture is not None
            and (row.show_key if kind == "show" else row.rating_key)
        ):
            poster = _POSTER_ROUTE.format(viewing=row.id)
        return Played(
            provider=row.provider,
            provider_id=row.provider_id,
            kind=row.kind,
            title=(held or row.title) if kind == "movie" else row.title,
            show_title=(held or row.show_title) if kind == "show" else None,
            season=row.season,
            episode=row.episode,
            year=row.year,
            poster=poster,
            still=self.still(row.provider, row.provider_id, row.season, row.episode) if kind == "show" else None,
        )

    def still(
        self, provider: str | None, provider_id: str | None, season: int | None, episode: int | None
    ) -> str | None:
        """Give the address of an episode's picture.

        Args:
            provider: The provider of the show's id.
            provider_id: The id there.
            season: Season number.
            episode: Episode number.

        Returns:
            It; ``None`` without a Plex or without what names the episode.
        """
        if self.picture is None or provider is None or provider_id is None or season is None or episode is None:
            return None
        return _STILL_ROUTE.format(provider=provider, provider_id=provider_id, season=season, episode=episode)


class PlaybackService:
    """Reads what plays and what was watched."""

    def __init__(
        self,
        store: AppStore,
        view: PlaybackView,
        *,
        shelf: PlexShelf | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Keep what is read.

        Args:
            store: The environment's ``app.db``.
            view: What says what a reader may see.
            shelf: Finds episodes in Plex; ``None`` without a Plex.
            clock: Epoch seconds.
        """
        self._store = store
        self.view = view
        self._shelf = shelf
        self._clock = clock

    # -- The reads ----------------------------------------------------------

    @requires("readPlaybacks")
    def read_now(self, actor: Actor) -> tuple[float | None, Literal["heard", "away"], list[Playback]]:
        """Read what plays now.

        Args:
            actor: Who reads.

        Returns:
            When the server was last heard, whether it is heard, and what plays; nothing when it is away.
        """
        settings = self._store.settings
        stored = settings.setting(HEARD_AT_SETTING)
        heard_at = None if stored is None else float(stored)
        if heard_at is None or settings.setting(PLEX_SETTING) == "away" or self._clock() - heard_at > _AWAY_S:
            return heard_at, "away", []
        people = self.view.visible(actor)
        there = [one for one in self._store.playback.now() if one.viewing.person_id in people]
        return heard_at, "heard", self.view.playbacks(actor, there)

    @requires("readViewings")
    def read_viewings(
        self,
        actor: Actor,
        *,
        person: int | None = None,
        kind: str | None = None,
        since: float | None = None,
        until: float | None = None,
        device: int | None = None,
        typed: str | None = None,
        medium: tuple[str, str] | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[int, list[Viewing]]:
        """Read a page of the history, newest first.

        Args:
            actor: Who reads.
            person: One person alone.
            kind: ``movie`` or ``episode``.
            since: Ended after.
            until: Ended before.
            device: One device alone.
            typed: Words of a title.
            medium: One film or show alone, as ``(provider, id)``, with its ``kind``.
            limit: How many.
            offset: How many to skip.

        Returns:
            How many match among what the reader may see, and the page's.
        """
        people = self.view.visible(actor)
        wanted = frozenset(people) if person is None else frozenset(people) & {person}
        total, rows = self._store.playback.page(
            ViewingQuery(
                people=wanted,
                kind=kind,
                device_id=device,
                since=since,
                until=until,
                typed=typed,
                medium=medium,
                limit=limit,
                offset=offset,
            )
        )
        devices = {one.id: one for one in self._store.playback.devices()}
        book = self.view.titles()
        return total, [
            Viewing(
                row=row,
                person=people[row.person_id],
                device=None if row.device_id is None else _device(devices[row.device_id]),
                played=self.view.played(row, book),
            )
            for row in rows
        ]

    @requires("readViewingChoices")
    def read_choices(self, actor: Actor) -> tuple[list[Person], list[Device], float | None]:
        """Read what the history's filters may offer the reader.

        Args:
            actor: Who reads.

        Returns:
            The people and devices it may filter by, and since when there are viewings.
        """
        people = self.view.visible(actor)
        seen, devices, since = self._store.playback.seen_by(frozenset(people))
        return (
            [person for number, person in people.items() if number in seen],
            [_device(one) for one in self._store.playback.devices() if one.id in devices],
            since,
        )

    @requires("readMediumViewings")
    def read_medium(self, actor: Actor, provider: str, provider_id: str, kind: str) -> list[MediumPerson]:
        """Read who saw a film or a show.

        Args:
            actor: Who reads.
            provider: The provider.
            provider_id: The id there.
            kind: ``movie`` or ``show``.

        Returns:
            One entry per person the reader may see who watched it, the latest first.
        """
        people = self.view.visible(actor)
        watched = "episode" if kind == "show" else "movie"
        rows = self._store.playback.of_medium(provider, provider_id, watched, frozenset(people))
        playing = {now.viewing.id for now in self._store.playback.now()}
        by_person: dict[int, list[ViewingRow]] = {}
        for row in rows:
            by_person.setdefault(row.person_id, []).append(row)
        return [
            MediumPerson(
                person=people[number],
                finished=any(row.finished for row in theirs),
                episodes=None
                if watched == "movie"
                else len({(row.season, row.episode) for row in theirs if row.finished}),
                last_at=theirs[0].ended_at or theirs[0].started_at or 0.0,
                last_season=theirs[0].season,
                last_episode=theirs[0].episode,
                playing=any(row.id in playing for row in theirs),
            )
            for number, theirs in by_person.items()
        ]

    @requires("readEpisodeStill")
    def read_still(self, actor: Actor, ref: MediaRef, season: int, episode: int) -> tuple[bytes, str]:
        """Relay Plex's picture of an episode, the show found by its provider id.

        Args:
            actor: Who reads.
            ref: The show.
            season: Season number.
            episode: Episode number.

        Returns:
            The image and its type.

        Raises:
            AppNotFound: ``media.not_found`` when Plex holds no picture of it.
        """
        found = None
        if self._shelf is not None and self.view.picture is not None:
            show = self._shelf.find(ref, "show")
            episodes = None if show is None else self._shelf.episodes(show.rating_key)
            key = next(
                (one.rating_key for one in episodes or () if (one.season, one.episode) == (season, episode)), None
            )
            found = None if key is None else self.view.picture(key)
        if found is None:
            raise AppNotFound("No picture is held of this episode.", code=RefusalCode.MEDIA_NOT_FOUND)
        return found

    @requires("readViewingPoster")
    def read_poster(self, actor: Actor, viewing_id: int) -> tuple[bytes, str]:
        """Relay Plex's picture of what a viewing is of.

        Args:
            actor: Who reads.
            viewing_id: The viewing.

        Returns:
            The image and its type.

        Raises:
            AppNotFound: ``media.not_found`` for a viewing that does not exist, or one Plex has no picture of.
        """
        row = self._store.playback.viewing(viewing_id)
        found = None
        if row is not None and self.view.picture is not None:
            if row.person_id in self.view.visible(actor):
                key = row.show_key if row.kind == "episode" else row.rating_key
                found = None if not key else self.view.picture(key)
        if found is None:
            raise AppNotFound("No picture is held of this viewing.", code=RefusalCode.MEDIA_NOT_FOUND)
        return found


def _device(row: DeviceRow) -> Device:
    """Say a device to a reader.

    Args:
        row: The device.

    Returns:
        It, without Plex's identifier.
    """
    return Device(row.id, row.name, row.kind)


def ref_of(provider: str | None, provider_id: str | None) -> MediaRef | None:
    """Build the reference of a stored id.

    Args:
        provider: The provider.
        provider_id: The id.

    Returns:
        It; ``None`` when there is none or it is not one the provider writes.
    """
    if provider is None or provider_id is None:
        return None
    if provider == "imdb":
        return MediaRef(imdb_id=provider_id)
    if not provider_id.isdigit():
        return None
    return MediaRef(tvdb_id=int(provider_id)) if provider == "tvdb" else MediaRef(tmdb_id=int(provider_id))
