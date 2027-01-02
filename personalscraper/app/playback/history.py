"""Plex's history into ``app.db``: the import and the hourly catch-up are the same code.

A row of the history matches a heard viewing of the same person and item whose span, widened by
:data:`MATCH_S`, holds its instant: it gives that viewing Plex's key. Otherwise it is written as ``plex``. It is
``marked`` when it follows the same person's previous one of the history by less than :data:`MARKED_S`: marked as
watched by hand, not watched. Reading it twice writes nothing twice.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Final

from personalscraper.api.plex_playback import PlexDevice, PlexHistoryRow, PlexPlayback
from personalscraper.app.playback.model import Circle
from personalscraper.app.store.store import AppStore
from personalscraper.logger import get_logger

__all__ = [
    "MARKED_S",
    "MATCH_S",
    "OWNER_ACCOUNT",
    "OWNER_SHOWS_SETTING",
    "PlaybackHistory",
    "PlexHome",
    "medium_ref",
]

log = get_logger("app.playback.history")

#: The instant up to which the history was read, among ``app_setting``.
READ_UNTIL_SETTING: Final = "playback.history_read_until"
#: The Plex items whose ids are still to read, among ``app_setting``: ``[[kind, item, times asked], …]``.
OWED_SETTING: Final = "playback.items_to_identify"
#: The shows the server's owner has watched as Plex itself counts them, among ``app_setting``:
#: ``[[["tvdb://1", …], episodes], …]``. Plex's history has no row of an episode marked as watched in some
#: applications; its own count has. Only the owner's can be read: the server's token is theirs.
OWNER_SHOWS_SETTING: Final = "playback.owner_shows"
#: How many times an item is asked for before it is left: one Plex no longer holds never answers. An hour apart.
_ASKED_MAX: Final = 48
#: How far from a heard viewing's span a row of the history may fall, in seconds.
MATCH_S: Final = 600.0
#: Rows closer than this to the same person's previous one were marked by hand, in seconds.
MARKED_S: Final = 20.0
#: How much is read again before the last instant read, in seconds.
_OVERLAP_S: Final = 60.0
#: Up to this many items, each is asked for its ids; beyond, each library section is listed once.
_ONE_BY_ONE: Final = 20
#: The server's number of no account.
_NOBODY: Final = 0
#: The server's number of its owner.
OWNER_ACCOUNT: Final = 1
#: The providers a medium is named by, the first it has winning: as the library names it.
_ORDER: Final[Mapping[str, tuple[str, ...]]] = {
    "movie": ("tmdb", "tvdb", "imdb"),
    "episode": ("tvdb", "tmdb", "imdb"),
}


@dataclass(frozen=True)
class PlexHome:
    """The owner's Plex Home, as plex.tv lists it.

    Attributes:
        owner_plex_id: The owner's plex.tv id.
        members: The plex.tv ids of everyone in it, the owner included.
    """

    owner_plex_id: int | None
    members: frozenset[int]


def medium_ref(kind: str, guids: tuple[str, ...]) -> tuple[str, str] | None:
    """Choose the id a film or a show is named by.

    Args:
        kind: ``movie``, or ``episode`` for its show's ids.
        guids: Plex's, ``tmdb://…``.

    Returns:
        The provider and the id; ``None`` when Plex gives none that counts.
    """
    ids = dict(one.split("://", 1) for one in guids if "://" in one)
    return next(((provider, ids[provider]) for provider in _ORDER.get(kind, ()) if ids.get(provider)), None)


def item_ids(guids: tuple[str, ...]) -> list[tuple[str, str]]:
    """Read every id of a Plex item that names its medium.

    Args:
        guids: Plex's, ``tmdb://…``.

    Returns:
        ``(provider, id)``, each provider once.
    """
    ids = dict(one.split("://", 1) for one in guids if "://" in one)
    return [(provider, value) for provider, value in ids.items() if provider in _ORDER["movie"] and value]


class PlaybackHistory:
    """Writes the people and Plex's history into ``app.db``."""

    def __init__(self, store: AppStore, client: PlexPlayback, *, home: Callable[[], PlexHome | None]) -> None:
        """Keep what is read and what is written.

        Args:
            store: The environment's ``app.db``.
            client: The server's reads.
            home: Reads the owner's Plex Home; ``None`` when it cannot be.
        """
        self._store = store
        self._client = client
        self._home = home
        #: The server's names of the accounts, as last read.
        self._names: dict[int, str] = {}

    def refresh_people(self, now: float) -> bool:
        """Read who the server knows and who of them is of the Home.

        Args:
            now: Epoch seconds.

        Returns:
            Whether the accounts were read.
        """
        names = self._client.accounts()
        if names is None:
            return False
        self._names = names
        home = self._home()
        with self._store.immediate():
            for number, name in names.items():
                if number == _NOBODY:
                    continue
                if home is None:
                    # Nobody moves from a circle on a Home unread; somebody new is a friend.
                    self._store.playback.person_of(number, name=name, now=now)
                    continue
                plex_id = home.owner_plex_id if number == OWNER_ACCOUNT else number
                circle = Circle.OWNER if number == OWNER_ACCOUNT else Circle.FRIEND
                if circle is Circle.FRIEND and number in home.members:
                    circle = Circle.HOME
                self._store.playback.put_person(number, plex_id=plex_id, name=name, circle=circle, now=now)
        return True

    def catch_up(self, now: float, *, keep_days: int | None = None) -> int:
        """Read the rows of the history newer than the last one read, and forget what is older than is kept.

        Args:
            now: Epoch seconds.
            keep_days: How many days are kept; ``None`` keeps everything.

        Returns:
            How many viewings were written.
        """
        floor = None if keep_days is None else now - keep_days * 86400.0
        if floor is not None:
            self._store.playback.delete_before(floor)
        stored = self._store.settings.setting(READ_UNTIL_SETTING)
        since = None if stored is None else float(stored) - _OVERLAP_S
        if floor is not None:
            since = floor if since is None else max(since, floor)
        devices = self._client.devices()
        if devices is None:
            return 0
        start, written, latest = 0, 0, float(stored or 0)
        owed = self._owed()
        known_devices: dict[str, int] = {}
        while True:
            page = self._client.history(since=since, start=start)
            if page is None:
                break
            with self._store.immediate():
                for row in page.rows:
                    if floor is not None and row.viewed_at < floor:
                        continue
                    written += self._take(row, devices, known_devices, owed, now)
                    latest = max(latest, float(row.viewed_at))
                if latest:
                    # Oldest first: what was read stays read, whatever the next page answers.
                    self._store.settings.set_setting(READ_UNTIL_SETTING, str(latest))
                # WITH THE ROWS THEMSELVES: a stop before their ids are read loses none of them.
                self._owe(owed)
            start += page.read
            if not page.read or start >= page.total:
                break
        self._identify(owed)
        self._count_owner_shows()
        return written

    def _count_owner_shows(self) -> None:
        """Keep the owner's count of each show's episodes watched; the last one stands while Plex does not answer."""
        counted = self._client.shows_watched()
        if counted is not None:
            self._store.settings.set_setting(OWNER_SHOWS_SETTING, json.dumps(counted))

    def _take(
        self,
        row: PlexHistoryRow,
        devices: Mapping[int, PlexDevice],
        known: dict[str, int],
        owed: dict[tuple[str, str], int],
        now: float,
    ) -> int:
        """Write one row of the history.

        Args:
            row: It.
            devices: The server's devices by number.
            known: TorrentMate's number of the devices written during this reading.
            owed: The items whose ids are still to read, each with the times it was asked; this row's is added.
            now: Epoch seconds.

        Returns:
            1 when a viewing was written, 0 when the row was here or joined a heard one.
        """
        playback = self._store.playback
        if row.kind not in _ORDER or row.account_id == _NOBODY or playback.has_history_key(row.history_key):
            return 0
        person = playback.person_of(row.account_id, name=self._names.get(row.account_id, str(row.account_id)), now=now)
        at = float(row.viewed_at)
        if row.rating_key:
            heard = playback.heard_without_key(person, row.rating_key, at, MATCH_S)
            if heard is not None:
                playback.update_viewing(heard, {"history_key": row.history_key})
                return 0
        device_id = None
        device = devices.get(row.device_id) if row.device_id is not None else None
        if device is not None:
            device_id = known.get(device.client_id)
            if device_id is None:
                device_id = playback.put_device(
                    device.client_id, seen_at=at, name=device.name, platform=device.platform
                )
                known[device.client_id] = device_id
        previous = playback.last_plex_end(person, at)
        playback.add_viewing(
            {
                "person_id": person,
                "device_id": device_id,
                "source": "plex",
                "marked": previous is not None and at - previous < MARKED_S,
                "kind": row.kind,
                "title": row.title,
                "show_title": row.show_title,
                "season": row.season,
                "episode": row.episode if row.kind == "episode" else None,
                "year": row.year,
                "rating_key": row.rating_key or None,
                "show_key": row.show_key or None,
                "ended_at": at,
                "finished": True,
                "history_key": row.history_key,
            }
        )
        item = row.show_key if row.kind == "episode" else row.rating_key
        if item:
            owed.setdefault((row.kind, item), 0)
        return 1

    def _owed(self) -> dict[tuple[str, str], int]:
        """Read the items whose ids are still to read.

        Returns:
            ``(kind, item)`` → how many times it was asked.
        """
        stored = self._store.settings.setting(OWED_SETTING)
        return {} if stored is None else {(kind, item): asked for kind, item, asked in json.loads(stored)}

    def _owe(self, owed: Mapping[tuple[str, str], int]) -> None:
        """Keep the items whose ids are still to read.

        Args:
            owed: They, as :meth:`_owed` answers them.
        """
        self._store.settings.set_setting(
            OWED_SETTING, json.dumps([[kind, item, asked] for (kind, item), asked in owed.items()])
        )

    def _identify(self, owed: Mapping[tuple[str, str], int]) -> None:
        """Give the viewings that wait for it the medium they are of; an item that did not answer stays owed.

        Args:
            owed: The items to ask, each with the times it was asked.
        """
        if not owed:
            return
        guids: dict[str, tuple[str, ...]] = {}
        whole = True
        if len(owed) <= _ONE_BY_ONE:
            for _kind, item in owed:
                found = self._client.medium(item)
                if found is not None:
                    guids[item] = found.guids
            whole = len(guids) == len(owed)
        else:
            sections = self._client.sections()
            whole = bool(sections)
            for section in sections:
                listed = self._client.library_ids(section.key)
                whole = whole and listed is not None
                guids.update(listed or {})
        # A LIBRARY READ WHOLE has answered for every item, those it no longer holds included.
        left = {
            key: asked + 1
            for key, asked in owed.items()
            if not whole and key[1] not in guids and asked + 1 < _ASKED_MAX
        }
        waiting = self._store.playback.unidentified()
        with self._store.immediate():
            for kind, item in owed:
                self._store.playback.put_item_ids(item, item_ids(guids.get(item, ())))
                ref = medium_ref(kind, guids.get(item, ()))
                if ref is not None:
                    self._store.playback.set_identity(waiting.get((kind, item), ()), *ref)
            self._owe(left)
        log.info("playback.history_identified", items=len(owed), found=len(guids), left=len(left))
