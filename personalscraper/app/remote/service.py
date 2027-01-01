"""Commands Plex players: what may be done, by whom, and one command at a time on each device.

Commands run in the web process, straight to Plex: a pause cannot wait in the supervisor's queue. Several people
may hold the remote of one device: under the device's lock, what the person was looking at (``expects``) is
compared with what the device says now, and nothing is sent when they differ. What was taken is said with who did
it. Nothing acts while ``playback.remote`` is off, nor on a device the guard does not list
(``conf/remote_scope.py``). Nothing here was tried on a real device.
"""

from __future__ import annotations

import hashlib
import hmac
import random
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import replace as _replace
from typing import Final, Literal

from personalscraper.api.plex_playback import PlexMedium, PlexPlayback, PlexPlayer
from personalscraper.api.plex_remote import PlexQueue, PlexRemote, PlexTimeline, Sent
from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.authorise import requires
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.accounts.rights import Right
from personalscraper.app.errors import (
    AppBadRequest,
    AppConflict,
    AppForbidden,
    AppNotFound,
    AppRefusal,
    AppUnavailable,
    RefusalCode,
)
from personalscraper.app.playback.events import RemoteMoved
from personalscraper.app.playback.history import medium_ref
from personalscraper.app.playback.model import Device, DeviceKind, DeviceRow, NowRow, Played
from personalscraper.app.playback.service import PlaybackView
from personalscraper.app.remote.model import (
    LastAct,
    NowPlaying,
    Queue,
    QueueEntry,
    Remote,
    RemoteDevice,
    Track,
    Verb,
)
from personalscraper.app.store.store import AppStore
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef

__all__ = ["RemoteService"]

#: Seconds a reading of the controllable players is good for.
_LISTED_S: Final = 10.0
#: How long a device not listed stays in the list after it was last heard of.
_SEEN_S: Final = 30 * 86400.0
#: Seconds a device's own word is good for, to the screens that only read it.
_LINE_S: Final = 1.0
#: Seconds during which a second « next » on the item just left is not sent: the device may not have moved yet.
_MOVING_S: Final = 5.0
#: The moves that must not be done twice from one screen.
_MOVES: Final = frozenset({Verb.NEXT, Verb.PREVIOUS, Verb.JUMP})
#: The controls a device announces → the verbs they let a person use.
_CONTROLS: Final = (
    ("playPause", Verb.PLAY),
    ("playPause", Verb.PAUSE),
    ("stop", Verb.STOP),
    ("seekTo", Verb.SEEK),
    ("skipNext", Verb.NEXT),
    ("skipPrevious", Verb.PREVIOUS),
    ("skipNext", Verb.JUMP),
    ("audioStream", Verb.AUDIO),
    ("subtitleStream", Verb.SUBTITLES),
    ("volume", Verb.VOLUME),
)
#: The verbs that are one command without a value.
_PLAIN: Final = {
    Verb.PLAY: "play",
    Verb.PAUSE: "pause",
    Verb.STOP: "stop",
    Verb.NEXT: "skipNext",
    Verb.PREVIOUS: "skipPrevious",
}

type Scope = Literal["film", "next", "show", "season", "episode"]
type Order = Literal["aired", "random"]
type QueueAct = Literal["add", "remove", "move", "shuffle"]
type Expects = tuple[str | None, str | None]


def _refusal(kind: type[AppRefusal], code: RefusalCode, detail: str) -> AppRefusal:
    """Make a refusal.

    Args:
        kind: Its class.
        code: Its code.
        detail: The developer line.

    Returns:
        It.
    """
    return kind(detail, code=code)


def _taken(sent: Sent) -> None:
    """Refuse what the device or the server did not take.

    Args:
        sent: What became of a request.

    Raises:
        AppNotFound: ``remote.device_gone``.
        AppConflict: ``remote.not_accepted``.
        AppUnavailable: ``remote.no_answer``.
    """
    if sent is Sent.GONE:
        raise _refusal(AppNotFound, RefusalCode.REMOTE_DEVICE_GONE, "The device is not there any more.")
    if sent is Sent.REFUSED:
        raise _refusal(AppConflict, RefusalCode.REMOTE_NOT_ACCEPTED, "The device did not take the command.")
    if sent is Sent.NO_ANSWER:
        raise _refusal(AppUnavailable, RefusalCode.REMOTE_NO_ANSWER, "The device did not answer in time.")


class RemoteService:
    """The remote of the players of one Plex server."""

    def __init__(
        self,
        store: AppStore,
        *,
        reads: PlaybackView,
        plex: PlexPlayback | None,
        remote: PlexRemote | None,
        may_command: Callable[[str], bool],
        bus: EventBus,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Keep what is read and what acts.

        Args:
            store: The environment's ``app.db``.
            reads: What says whom a reader may see.
            plex: The server's reads; ``None`` without a Plex.
            remote: What acts on players; ``None`` while the remote is off.
            may_command: The guard, by device identifier.
            bus: Where a move is said.
            clock: Epoch seconds.
        """
        self._store = store
        self._reads = reads
        self._plex = plex
        self._remote = remote
        self._may = may_command
        self._bus = bus
        self._clock = clock
        self._listing = threading.Lock()
        self._players: dict[str, PlexPlayer] = {}
        self._listed_at: float | None = None
        self._locks: dict[int, threading.Lock] = {}
        self._lines: dict[str, tuple[float, Sent, PlexTimeline | None]] = {}
        self._moved: dict[int, tuple[str, float]] = {}
        # What names an item or a place of a queue outside: Plex's own numbers stay here.
        self._secret = secrets.token_bytes(16)

    # -- What a playback may be told ------------------------------------------

    @property
    def switched_on(self) -> bool:
        """Whether this environment's players are commanded at all (``playback.remote``)."""
        return self._remote is not None

    def join(self) -> None:
        """Have the playbacks say what may be commanded and ended."""
        self._reads.commandable = self._commandable
        self._reads.stoppable = self._stoppable

    def _commandable(self, actor: Actor, device: DeviceRow) -> bool:
        """Say whether a reader may command a device now.

        Args:
            actor: Who reads.
            device: The device.

        Returns:
            Whether the remote is on, the right held, the device listed here and by Plex.
        """
        return (
            self._remote is not None
            and actor.holds(Right.PLAYBACK_COMMAND)
            and self._may(device.machine_id)
            and device.machine_id in self._listed()
        )

    def _stoppable(self, actor: Actor, device: DeviceRow) -> bool:
        """Say whether a reader may end what a device plays.

        Args:
            actor: Who reads.
            device: The device.

        Returns:
            Whether the remote is on, the right held and the device listed here.
        """
        return self._remote is not None and actor.holds(Right.PLAYBACK_STOP) and self._may(device.machine_id)

    # -- The reads -------------------------------------------------------------------

    @requires("readRemoteDevices")
    def read_devices(self, actor: Actor) -> list[RemoteDevice]:
        """List the devices that may be commanded here.

        Args:
            actor: Who reads.

        Returns:
            The ready ones first, Apple TVs before the others, then the latest heard of; none while the remote is off.
            A reader without ``playback.view`` is listed only what can be commanded now, at home.
        """
        if self._remote is None:
            return []
        listed = self._listed()
        sees = actor.holds(Right.PLAYBACK_VIEW)
        playing = {now.viewing.device_id: now for now in self._store.playback.now()}
        book = self._reads.titles()
        found = []
        for row in self._store.playback.devices():
            ready = row.machine_id in listed
            if not self._may(row.machine_id) or not (ready or row.seen_at > self._clock() - _SEEN_S):
                continue
            now = playing.get(row.id)
            if not sees and (not ready or (now is not None and now.viewing.at_home is False)):
                continue
            found.append(
                RemoteDevice(
                    device=Device(row.id, row.name, row.kind),
                    ready=ready,
                    playing=None if now is None else self._reads.played(now.viewing, book, relayed=sees),
                    seen_at=row.seen_at,
                )
            )
        return sorted(found, key=lambda one: (not one.ready, one.device.kind is not DeviceKind.APPLE_TV, -one.seen_at))

    @requires("readRemote")
    def read_remote(self, actor: Actor, device_id: int) -> Remote:
        """Read one device's remote.

        Args:
            actor: Who reads.
            device_id: The device.

        Returns:
            It; without a control when the device is not listed, here or by Plex, or does not answer.

        Raises:
            AppConflict: ``remote.off``.
            AppNotFound: ``remote.device_gone``.
            AppForbidden: ``remote.not_listed`` for a reader without ``playback.view``, of a device it cannot
                command.
        """
        self._on()
        row = self._device(device_id)
        if not actor.holds(Right.PLAYBACK_VIEW):
            self._listed_here(row)
            there = self._playing_on(row)
            if row.machine_id not in self._listed() or (there is not None and there.viewing.at_home is False):
                raise _refusal(AppForbidden, RefusalCode.REMOTE_NOT_LISTED, "This device cannot be commanded.")
        return self._remote_of(actor, row)

    # -- The acts ---------------------------------------------------------------------------

    @requires("commandRemote")
    def command(
        self,
        actor: Actor,
        device_id: int,
        verb: str,
        *,
        expects: Expects,
        value: int | None = None,
        item: str | None = None,
    ) -> None:
        """Send one command.

        Args:
            actor: Who commands.
            device_id: The device.
            verb: The command.
            expects: The item and the state the person was looking at.
            value: The position in milliseconds, the volume, or the track's number.
            item: The queue's place to jump to.

        Raises:
            AppRefusal: As :meth:`read_remote`; ``remote.not_listed``, ``remote.moved`` when what was expected
                has changed, ``remote.not_accepted``, ``remote.no_answer``; ``request.invalid`` without the
                value the command needs.
        """
        remote, row = self._target(actor, device_id)
        wanted = Verb(verb)
        with self._lock(device_id):
            self._player(row)
            line = self._line(remote, row)
            current = (None, None) if line is None else (self._name_of(line), _state(line.state))
            if current != (expects[0], None if expects[1] is None else _state(expects[1])):
                raise _refusal(AppConflict, RefusalCode.REMOTE_MOVED, "The device plays something else.")
            moved = self._moved.get(device_id)
            just = moved is not None and moved[0] == current[0] and self._clock() - moved[1] < _MOVING_S
            if wanted in _MOVES and just:
                raise _refusal(AppConflict, RefusalCode.REMOTE_MOVED, "Somebody just moved it.")
            if line is None or wanted not in _controls(line):
                raise _refusal(AppConflict, RefusalCode.REMOTE_NOT_ACCEPTED, "The device does not take this now.")
            name, parameters = self._spelled(row, line, wanted, value, item)
            _taken(remote.command(row.machine_id, name, parameters))
            if wanted in _MOVES and current[0] is not None:
                self._moved[device_id] = (current[0], self._clock())
            self._note(actor, row, wanted)

    @requires("stopPlayback")
    def stop(self, actor: Actor, play_id: str, message: str) -> None:
        """End a playback, with a word shown on its screen.

        Args:
            actor: Who ends it.
            play_id: The playback.
            message: What the screen says.

        Raises:
            AppConflict: ``remote.off``, ``remote.not_accepted``.
            AppNotFound: ``playback.ended``, also for a playback the reader may not see.
            AppForbidden: ``remote.not_listed``.
        """
        remote = self._on()
        people = self._reads.visible(actor)
        now = next(
            (one for one in self._store.playback.now() if one.play_id == play_id and one.viewing.person_id in people),
            None,
        )
        if now is None or now.viewing.device_id is None:
            raise _refusal(AppNotFound, RefusalCode.PLAYBACK_ENDED, "This playback has ended.")
        row = self._device(now.viewing.device_id)
        self._listed_here(row)
        if not now.session_id:
            raise _refusal(AppConflict, RefusalCode.REMOTE_NOT_ACCEPTED, "Plex gave no session to end.")
        _taken(remote.end_playback(row.machine_id, now.session_id, message))
        self._note(actor, row, Verb.STOP)

    @requires("playOnDevice")
    def play(
        self,
        actor: Actor,
        device_id: int,
        ref: MediaRef,
        *,
        kind: Literal["movie", "show"],
        scope: Scope,
        season: int | None = None,
        episode: int | None = None,
        order: Order = "aired",
        replaces: str | None = None,
    ) -> None:
        """Start a film, a show, a season or an episode on a device.

        Args:
            actor: Who starts it.
            device_id: The device.
            ref: The film or the show.
            kind: Which of the two.
            scope: What of it.
            season: For a season or an episode.
            episode: For an episode.
            order: As aired, or at random.
            replaces: The item the device plays that this takes the place of.

        Raises:
            AppRefusal: As :meth:`command`; ``media.not_found`` when Plex holds nothing of it;
                ``remote.episode_needed`` when who watches is not known.
        """
        remote, row = self._target(actor, device_id)
        with self._lock(device_id):
            player = self._player(row)
            line = self._line(remote, row)
            if line is not None and replaces != self._name_of(line):
                raise _refusal(AppConflict, RefusalCode.REMOTE_MOVED, "The device already plays something.")
            keys = self._chosen(actor, row, ref, kind=kind, scope=scope, season=season, episode=episode)
            if order == "random":
                keys = random.sample(keys, len(keys))
            queue = remote.create_queue(row.machine_id, keys, first=keys[0])
            if queue is None:
                raise _refusal(AppConflict, RefusalCode.REMOTE_NOT_ACCEPTED, "Plex made no queue.")
            _taken(
                remote.play_media(
                    row.machine_id, device_address=player.address, rating_key=keys[0], queue_id=queue.queue_id
                )
            )
            self._note(actor, row, Verb.PLAY)

    @requires("changeRemoteQueue")
    def change_queue(
        self,
        actor: Actor,
        device_id: int,
        *,
        act: QueueAct,
        expects_version: int,
        item: str | None = None,
        after: str | None = None,
        ref: MediaRef | None = None,
        season: int | None = None,
        episode: int | None = None,
    ) -> Remote:
        """Add to a device's queue, take from it, move in it or shuffle it.

        Args:
            actor: Who changes it.
            device_id: The device.
            act: What is done.
            expects_version: The queue's version the person was looking at.
            item: The place taken or moved.
            after: The place it goes behind; ``None`` for the head.
            ref: What is added: a film, or with a season and an episode, an episode.
            season: Its season.
            episode: Its number.

        Returns:
            The remote after it.

        Raises:
            AppRefusal: As :meth:`command`.
        """
        remote, row = self._target(actor, device_id)
        with self._lock(device_id):
            self._player(row)
            line = self._line(remote, row)
            queue = None if line is None or line.queue_id is None else remote.queue(row.machine_id, line.queue_id)
            if queue is None:
                raise _refusal(AppConflict, RefusalCode.REMOTE_NOT_ACCEPTED, "The device has no queue.")
            if queue.version != expects_version:
                raise _refusal(AppConflict, RefusalCode.REMOTE_MOVED, "The queue has changed.")
            places = {self._name(entry.item_id): entry.item_id for entry in queue.items}
            if any(name is not None and name not in places for name in (item, after)):
                raise _refusal(AppConflict, RefusalCode.REMOTE_MOVED, "The queue has changed.")
            changed: PlexQueue | None
            if act == "add" and ref is not None:
                film = season is None and episode is None
                [key] = self._chosen(
                    actor,
                    row,
                    ref,
                    kind="movie" if film else "show",
                    scope="film" if film else "episode",
                    season=season,
                    episode=episode,
                )
                changed = remote.queue_add(row.machine_id, queue.queue_id, key)
            elif act == "remove" and item is not None:
                changed = remote.queue_remove(row.machine_id, queue.queue_id, places[item])
            elif act == "move" and item is not None:
                behind = None if after is None else places[after]
                changed = remote.queue_move(row.machine_id, queue.queue_id, places[item], behind)
            elif act == "shuffle":
                changed = remote.queue_shuffle(row.machine_id, queue.queue_id, not queue.shuffled)
            else:
                raise _refusal(AppBadRequest, RefusalCode.REQUEST_INVALID, "The act lacks what it is done on.")
            if changed is None:
                raise _refusal(AppConflict, RefusalCode.REMOTE_NOT_ACCEPTED, "Plex did not change the queue.")
            _taken(remote.command(row.machine_id, "refreshPlayQueue", {"playQueueID": str(queue.queue_id)}))
            self._note(actor, row, "queue")
        return self._remote_of(actor, self._device(device_id))

    # -- Within --------------------------------------------------------------------------

    def _on(self) -> PlexRemote:
        """Give what acts.

        Returns:
            It.

        Raises:
            AppConflict: ``remote.off``.
        """
        if self._remote is None:
            raise _refusal(AppConflict, RefusalCode.REMOTE_OFF, "The remote is off.")
        return self._remote

    def _device(self, device_id: int) -> DeviceRow:
        """Read one device.

        Args:
            device_id: TorrentMate's number.

        Returns:
            It.

        Raises:
            AppNotFound: ``remote.device_gone``.
        """
        found = next((one for one in self._store.playback.devices() if one.id == device_id), None)
        if found is None:
            raise _refusal(AppNotFound, RefusalCode.REMOTE_DEVICE_GONE, "No such device.")
        return found

    def _listed_here(self, row: DeviceRow) -> None:
        """Refuse a device the guard does not list.

        Args:
            row: The device.

        Raises:
            AppForbidden: ``remote.not_listed``.
        """
        if not self._may(row.machine_id):
            raise _refusal(AppForbidden, RefusalCode.REMOTE_NOT_LISTED, "This device is not commanded here.")

    def _playing_on(self, row: DeviceRow) -> NowRow | None:
        """Read what the server says plays on a device.

        Args:
            row: The device.

        Returns:
            It, or ``None``.
        """
        return next((one for one in self._store.playback.now() if one.viewing.device_id == row.id), None)

    def _target(self, actor: Actor, device_id: int) -> tuple[PlexRemote, DeviceRow]:
        """Say what an act goes to, refusing what may not be acted on.

        Args:
            actor: Who acts.
            device_id: The device.

        Returns:
            What acts, and the device.

        Raises:
            AppRefusal: ``remote.off``, ``remote.device_gone``, ``remote.not_listed``.
        """
        remote = self._on()
        row = self._device(device_id)
        self._listed_here(row)
        now = self._playing_on(row)
        if now is not None and now.viewing.at_home is False:
            raise _refusal(AppForbidden, RefusalCode.REMOTE_NOT_LISTED, "This device is not at home.")
        return remote, row

    def _listed(self) -> dict[str, PlexPlayer]:
        """List the players Plex lets be commanded, asked once in ten seconds at most.

        Returns:
            Identifier → player; none when Plex does not answer.
        """
        if self._plex is None:
            return {}
        with self._listing:
            now = self._clock()
            if self._listed_at is not None and now - self._listed_at < _LISTED_S:
                return self._players
            players = {one.client_id: one for one in self._plex.players() or ()}
            with self._store.immediate():
                for one in players.values():
                    number = self._store.playback.put_device(
                        one.client_id,
                        seen_at=now,
                        name=one.name,
                        platform=one.platform,
                        product=one.product,
                        version=one.version,
                    )
                    self._store.playback.mark_listed(number, one.capabilities, now)
            changed = set(players) != set(self._players)
            self._players, self._listed_at = players, now
        if changed:
            self._bus.emit(RemoteMoved())
        return players

    def _player(self, row: DeviceRow) -> PlexPlayer:
        """Give the listed player of a device.

        Args:
            row: The device.

        Returns:
            It.

        Raises:
            AppNotFound: ``remote.device_gone``.
        """
        found = self._listed().get(row.machine_id)
        if found is None:
            raise _refusal(AppNotFound, RefusalCode.REMOTE_DEVICE_GONE, "Plex does not list this device.")
        return found

    def _line(self, remote: PlexRemote, row: DeviceRow) -> PlexTimeline | None:
        """Read what a device says it plays, refusing its silence.

        Args:
            remote: What asks.
            row: The device.

        Returns:
            It; ``None`` when it plays nothing.
        """
        sent, line = remote.timeline(row.machine_id)
        _taken(sent)
        return line

    def _read_line(self, remote: PlexRemote, machine_id: str) -> tuple[Sent, PlexTimeline | None]:
        """Give what a device says for a screen, asked once a second at most.

        Args:
            remote: What asks.
            machine_id: The device.

        Returns:
            What became of the asking, and the line.
        """
        with self._listing:
            kept = self._lines.get(machine_id)
            if kept is not None and self._clock() - kept[0] < _LINE_S:
                return kept[1], kept[2]
        sent, line = remote.timeline(machine_id)
        self._lines[machine_id] = (self._clock(), sent, line)
        return sent, line

    def _lock(self, device_id: int) -> threading.Lock:
        """Give a device's lock.

        Args:
            device_id: The device.

        Returns:
            It.
        """
        return self._locks.setdefault(device_id, threading.Lock())

    def _name(self, number: int | str) -> str:
        """Name an item or a place outside without Plex's number.

        Args:
            number: Plex's.

        Returns:
            The name.
        """
        return hmac.new(self._secret, str(number).encode(), hashlib.sha256).hexdigest()[:12]

    def _name_of(self, line: PlexTimeline) -> str:
        """Name what a device plays.

        Args:
            line: What it says.

        Returns:
            The queue's place, or the item without a queue.
        """
        return self._name(line.queue_item_id if line.queue_item_id is not None else line.rating_key)

    def _note(self, actor: Actor, row: DeviceRow, verb: str) -> None:
        """Keep who did what, and say it.

        Args:
            actor: Who.
            row: The device.
            verb: What.
        """
        # The device has moved: what it said before is not shown again.
        self._lines.pop(row.machine_id, None)
        with self._store.immediate():
            self._store.playback.record_act(row.id, str(verb), actor.account_id, self._clock())
        self._bus.emit(RemoteMoved())

    def _remote_of(self, actor: Actor, row: DeviceRow) -> Remote:
        """Build one device's remote.

        Args:
            actor: Who reads.
            row: The device.

        Returns:
            It.
        """
        sees = actor.holds(Right.PLAYBACK_VIEW)
        now = self._playing_on(row)
        played = None if now is None else self._reads.played(now.viewing, self._reads.titles(), relayed=sees)
        last = None
        if row.last_act is not None and row.last_act_at is not None:
            account = None if row.last_act_by is None else self._store.accounts.account(AccountId(row.last_act_by))
            # WHO gave it is a person's name: only one who may see who watches is told.
            by = None if account is None or not sees else account.name
            last = LastAct(row.last_act, by, row.last_act_at)
        empty = Remote(
            device=Device(row.id, row.name, row.kind),
            ready=False,
            played=played,
            now=None,
            controls=(),
            audio=(),
            subtitles=(),
            volume=None,
            queue=None,
            last_act=last,
        )
        if self._remote is None or not self._may(row.machine_id) or row.machine_id not in self._listed():
            return empty
        sent, line = self._read_line(self._remote, row.machine_id)
        if sent is not Sent.ACCEPTED:
            return empty
        if line is None:
            return _replace(empty, ready=True)
        medium = None if self._plex is None else self._plex.medium(line.rating_key)
        queue = None if line.queue_id is None else self._remote.queue(row.machine_id, line.queue_id)
        return _replace(
            empty,
            ready=True,
            now=NowPlaying(self._name_of(line), line.state, line.position_ms, line.duration_ms),
            controls=_controls(line),
            audio=_tracks(medium, "audio", line.audio_id),
            subtitles=_tracks(medium, "subtitle", line.subtitle_id),
            volume=line.volume,
            queue=None if queue is None else self._queue_of(queue),
        )

    def _queue_of(self, queue: PlexQueue) -> Queue:
        """Say a queue to a reader.

        Args:
            queue: Plex's.

        Returns:
            It.
        """
        return Queue(
            version=queue.version,
            items=tuple(
                QueueEntry(
                    item=self._name(one.item_id),
                    played=Played(
                        provider=None,
                        provider_id=None,
                        kind="episode" if one.kind == "episode" else "movie",
                        title=one.title or None,
                        show_title=one.show_title,
                        season=one.season,
                        episode=one.episode,
                        year=None,
                        poster=None,
                    ),
                    duration_ms=one.duration_ms,
                )
                for one in queue.items
            ),
            shuffled=queue.shuffled,
            may_shuffle=True,
        )

    def _spelled(
        self, row: DeviceRow, line: PlexTimeline, verb: Verb, value: int | None, item: str | None
    ) -> tuple[str, dict[str, str]]:
        """Write a verb as Plex's command.

        Args:
            row: The device.
            line: What it plays.
            verb: The verb.
            value: Its value.
            item: The place jumped to.

        Returns:
            The command and its parameters.

        Raises:
            AppRefusal: ``request.invalid`` without the value, ``remote.moved`` for a place or track gone.
        """
        if verb in _PLAIN:
            return _PLAIN[verb], {}
        missing = _refusal(AppBadRequest, RefusalCode.REQUEST_INVALID, "The command lacks its value.")
        gone = _refusal(AppConflict, RefusalCode.REMOTE_MOVED, "What was chosen is not there any more.")
        if verb is Verb.JUMP:
            remote = self._on()
            queue = None if line.queue_id is None else remote.queue(row.machine_id, line.queue_id)
            if item is None:
                raise missing
            found = next((one for one in queue.items if self._name(one.item_id) == item), None) if queue else None
            if found is None:
                raise gone
            return "skipTo", {"key": f"/library/metadata/{found.rating_key}", "playQueueItemID": str(found.item_id)}
        if value is None or value < 0 or (verb is Verb.VOLUME and value > 100):
            raise missing
        if verb is Verb.SEEK:
            return "seekTo", {"offset": str(value)}
        if verb is Verb.VOLUME:
            return "setParameters", {"volume": str(value)}
        kind = "audio" if verb is Verb.AUDIO else "subtitle"
        parameter = "audioStreamID" if verb is Verb.AUDIO else "subtitleStreamID"
        if verb is Verb.SUBTITLES and value == 0:
            return "setStreams", {parameter: "0"}
        medium = None if self._plex is None else self._plex.medium(line.rating_key)
        streams = [one.stream_id for one in medium.tracks if one.kind == kind] if medium else []
        if not 1 <= value <= len(streams):
            raise gone
        return "setStreams", {parameter: str(streams[value - 1])}

    def _chosen(
        self,
        actor: Actor,
        row: DeviceRow,
        ref: MediaRef,
        *,
        kind: Literal["movie", "show"],
        scope: Scope,
        season: int | None,
        episode: int | None,
    ) -> list[str]:
        """Find in Plex the items a person chose, in the order aired.

        Args:
            actor: Who chose.
            row: The device.
            ref: The film or the show.
            kind: Which of the two.
            scope: What of it.
            season: For a season or an episode.
            episode: For an episode.

        Returns:
            Their keys, never empty.

        Raises:
            AppRefusal: ``media.not_found``, ``playback.plex_away``, ``remote.episode_needed``,
                ``request.invalid``.
        """
        ids = {"tvdb": ref.tvdb_id, "tmdb": ref.tmdb_id, "imdb": ref.imdb_id}
        found = self._held({f"{provider}://{one}" for provider, one in ids.items() if one}, kind)
        if (scope == "film") != (kind == "movie"):
            raise _refusal(AppBadRequest, RefusalCode.REQUEST_INVALID, "The scope does not fit the kind.")
        if scope == "film":
            return [found.rating_key]
        assert self._plex is not None
        episodes = self._plex.episodes(found.rating_key)
        if episodes is None:
            raise _refusal(AppUnavailable, RefusalCode.PLAYBACK_PLEX_AWAY, "Plex did not list the episodes.")
        aired = sorted(episodes, key=lambda one: (one.season or 0, one.episode or 0))
        if scope == "show":
            chosen = [one for one in aired if one.season]
        elif scope == "season":
            chosen = [one for one in aired if one.season == season and season is not None]
        elif scope == "episode":
            chosen = [one for one in aired if one.season == season and one.episode == episode]
        else:
            chosen = self._next(actor, row, found, ref, aired)
        if not chosen:
            raise _refusal(AppNotFound, RefusalCode.MEDIA_NOT_FOUND, "Plex holds none of what was chosen.")
        return [one.rating_key for one in chosen]

    def _held(self, wanted: set[str], kind: str) -> PlexMedium:
        """Find a film or a show in Plex by its provider ids, now: Plex's keys change.

        Args:
            wanted: The ids, ``tmdb://…``.
            kind: ``movie`` or ``show``.

        Returns:
            The item.

        Raises:
            AppRefusal: ``media.not_found``, ``playback.plex_away``.
        """
        if self._plex is None:
            raise _refusal(AppUnavailable, RefusalCode.PLAYBACK_PLEX_AWAY, "No Plex server.")
        sections = self._plex.sections()
        if not sections:
            raise _refusal(AppUnavailable, RefusalCode.PLAYBACK_PLEX_AWAY, "Plex did not list its sections.")
        for section in sections:
            for key, guids in (self._plex.library_ids(section.key) or {}).items():
                if wanted.isdisjoint(guids):
                    continue
                medium = self._plex.medium(key)
                if medium is not None and medium.kind == kind:
                    return medium
        raise _refusal(AppNotFound, RefusalCode.MEDIA_NOT_FOUND, "Plex holds nothing of this medium.")

    def _next(
        self, actor: Actor, row: DeviceRow, show: PlexMedium, ref: MediaRef, aired: list[PlexMedium]
    ) -> list[PlexMedium]:
        """Choose the first episode the profile of the television has not finished.

        The profile is that of the last playback heard on it.

        Args:
            actor: Who chose.
            row: The device.
            show: The show in Plex.
            ref: The show, as asked.
            aired: Its episodes in order.

        Returns:
            The one, or none when all are finished.

        Raises:
            AppConflict: ``remote.episode_needed`` when the profile is not known, or is not the reader's to see.
        """
        # The profile's next episode is its history: one who sees it, or whose own profile it is.
        last = self._store.playback.last_person_on(row.id)
        if last is None or (last not in self._reads.visible(actor) and last not in self._reads.own(actor)):
            raise _refusal(AppConflict, RefusalCode.REMOTE_EPISODE_NEEDED, "Who watches is not known.")
        asked = next(
            (provider, str(one))
            for provider, one in (("tvdb", ref.tvdb_id), ("tmdb", ref.tmdb_id), ("imdb", ref.imdb_id))
            if one
        )
        provider, provider_id = medium_ref("episode", show.guids) or asked
        finished = {
            (one.season, one.episode)
            for one in self._store.playback.of_medium(provider, provider_id, "episode", [last])
            if one.finished
        }
        return [one for one in aired if one.season and (one.season, one.episode) not in finished][:1]


def _state(state: str) -> str:
    """Take a device that is buffering for one that plays.

    Args:
        state: Its state.

    Returns:
        The state compared.
    """
    return "playing" if state == "buffering" else state


def _controls(line: PlexTimeline) -> tuple[Verb, ...]:
    """Say what may be drawn: what the device says it takes, and nothing else.

    Args:
        line: What it says.

    Returns:
        The verbs.
    """
    return tuple(
        verb
        for control, verb in _CONTROLS
        if control in line.controllable and (verb is not Verb.JUMP or line.queue_id is not None)
    )


def _tracks(medium: PlexMedium | None, kind: str, selected: int | None) -> tuple[Track, ...]:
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
