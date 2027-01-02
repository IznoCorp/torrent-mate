"""What a remote draws of Plex's items: what plays, the queue, the tracks. Nothing here is a name of Plex's.

A place of a queue is named by a number of this process; a film or a show by its provider id, or not at all.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets

from personalscraper.api.plex_playback import PlexMedium
from personalscraper.api.plex_remote import PlexQueue, PlexQueueItem, PlexTimeline
from personalscraper.app.library.one_title import TitleBook
from personalscraper.app.playback.history import medium_ref
from personalscraper.app.playback.model import Played
from personalscraper.app.playback.service import PlaybackView, ref_of
from personalscraper.app.playback.shelf import PlexShelf
from personalscraper.app.remote.model import Queue, QueueEntry, Track

__all__ = ["Screen", "tracks"]


class Screen:
    """Says Plex's items to a reader."""

    def __init__(self, reads: PlaybackView, shelf: PlexShelf | None) -> None:
        """Keep what is read.

        Args:
            reads: Holds the library's titles and the address of an episode's picture.
            shelf: Finds shows in Plex.
        """
        self._reads = reads
        self._shelf = shelf
        # What names an item or a place of a queue outside: Plex's own numbers stay here.
        self._secret = secrets.token_bytes(16)
        #: Name → item, of the places read: what puts a removed one back.
        self.known: dict[str, str] = {}

    def name(self, number: int | str) -> str:
        """Name an item or a place outside without Plex's number.

        Args:
            number: Plex's.

        Returns:
            The name.
        """
        return hmac.new(self._secret, str(number).encode(), hashlib.sha256).hexdigest()[:12]

    def name_of(self, line: PlexTimeline) -> str:
        """Name what a device plays.

        Args:
            line: What it says.

        Returns:
            The queue's place, or the item without a queue.
        """
        return self.name(line.queue_item_id if line.queue_item_id is not None else line.rating_key)

    def queue(self, queue: PlexQueue, *, stop_after: bool, editable: bool) -> Queue:
        """Say a queue.

        Args:
            queue: Plex's.
            stop_after: Whether the playback stops after the item playing.
            editable: Whether the device follows a change.

        Returns:
            It.
        """
        book = self._reads.titles()
        entries = []
        for one in queue.items:
            name = self.name(one.item_id)
            self.known[name] = one.rating_key
            entries.append(QueueEntry(item=name, played=self.played(one, book), duration_ms=one.duration_ms))
        return Queue(
            version=queue.version,
            items=tuple(entries),
            shuffled=queue.shuffled,
            may_shuffle=editable,
            stop_after=stop_after,
            editable=editable,
        )

    def played(self, item: PlexMedium | PlexQueueItem, book: TitleBook | None = None) -> Played:
        """Say what an item of Plex is, named by its provider id or not named at all.

        Args:
            item: The item.
            book: The library's titles and posters, when already read.

        Returns:
            It, with the library's poster and an episode's picture when an id names it.
        """
        episode = item.kind == "episode"
        guids: tuple[str, ...] = ()
        if episode and self._shelf is not None:
            show = self._shelf.medium(item.show_key)
            guids = () if show is None else show.guids
        elif isinstance(item, PlexMedium):
            guids = item.guids
        provider, provider_id = medium_ref("episode" if episode else "movie", guids) or (None, None)
        return Played(
            provider=provider,
            provider_id=provider_id,
            kind="episode" if episode else "movie",
            title=item.title or None,
            show_title=item.show_title,
            season=item.season,
            episode=item.episode,
            year=item.year if isinstance(item, PlexMedium) else None,
            poster=(book or self._reads.titles()).poster(ref_of(provider, provider_id), "show" if episode else "movie"),
            still=self._reads.still(provider, provider_id, item.season, item.episode) if episode else None,
        )


def tracks(medium: PlexMedium | None, kind: str, selected: int | None) -> tuple[Track, ...]:
    """Number the tracks of one kind.

    Args:
        medium: The item.
        kind: ``audio`` or ``subtitle``.
        selected: The stream the device plays.

    Returns:
        Them.
    """
    streams = [one for one in medium.tracks if one.kind == kind] if medium else []
    return tuple(Track(number, one.label, one.stream_id == selected) for number, one in enumerate(streams, 1))
