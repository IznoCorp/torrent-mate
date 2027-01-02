"""Commands Plex players: what may be done, by whom, and one command at a time on each device.

Commands run in the web process, straight to Plex: a pause cannot wait in the supervisor's queue. Several people
may hold the remote of one device: under the device's lock, what the person was looking at (``expects``) is
compared with what the device says now, and nothing is sent when they differ. The remote names nobody: it says
what plays and whether the last act was the reader's.

A television is what it announces: a verb is offered when the server can honour it, by the device's own command,
by its queue or by starting the neighbouring episode (``moving.py``), and an ability a device refused is withdrawn
until its application changes, and no brand, model nor version is a case of its own. Nothing acts while
``playback.remote`` is off, nor on a device the guard does not list (``conf/remote_scope.py``), nor on a phone, a
tablet or a browser. Nothing here was tried on a real device.
"""

from __future__ import annotations

import random
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import replace as _replace
from typing import Final, Literal

from personalscraper.api.plex_playback import PlexPlayback, PlexPlayer, PlexSession
from personalscraper.api.plex_remote import PlexQueue, PlexRemote, PlexTimeline, Sent
from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.authorise import authorise, requires
from personalscraper.app.accounts.rights import Right, holds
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
from personalscraper.app.playback.model import Device, DeviceKind, DeviceRow, NowRow
from personalscraper.app.playback.service import PlaybackView
from personalscraper.app.playback.shelf import PlexShelf
from personalscraper.app.remote.abilities import QUEUE_CHANGE, Abilities
from personalscraper.app.remote.choosing import Chooser, Scope
from personalscraper.app.remote.continuing import carried, seen_playing
from personalscraper.app.remote.model import (
    Chapter,
    LastAct,
    Marker,
    NowPlaying,
    Remote,
    RemoteDevice,
    Resume,
    Verb,
)
from personalscraper.app.remote.moving import move, start, way_to
from personalscraper.app.remote.queueing import add_item, change_one, held_of, move_stop, put_order, stop_after
from personalscraper.app.remote.screen import Screen, tracks
from personalscraper.app.store.store import AppStore
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef

__all__ = ["RemoteService"]

#: Seconds a reading of the controllable players is good for.
_LISTED_S: Final = 10.0
#: How long a device not listed stays in the list after it was last heard of.
_SEEN_S: Final = 30 * 86400.0

#: The kinds that are watched on and never commanded.
_NOT_COMMANDED: Final = frozenset({DeviceKind.PHONE, DeviceKind.TABLET, DeviceKind.BROWSER})
#: Seconds a device's own word is good for, to the screens that only read it.
_LINE_S: Final = 1.0
#: Seconds during which a second « next » on the item just left is not sent: the device may not have moved yet.
_MOVING_S: Final = 5.0
#: The moves that must not be done twice from one screen.
_MOVES: Final = frozenset({Verb.NEXT, Verb.PREVIOUS, Verb.JUMP})
#: The verbs that are one command without a value.
_PLAIN: Final = {Verb.PLAY: "play", Verb.PAUSE: "pause", Verb.STOP: "stop"}

type Order = Literal["aired", "random"]
type QueueAct = Literal["add", "remove", "move", "shuffle", "stopAfter", "order"]
type Expects = tuple[str | None, str | None]
type Continued = Literal["moved", "both"]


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


#: The most items a queue is made of: well within the window Plex answers, so each later change is made on all of it.
_QUEUE_MOST: Final = 50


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
        shelf: PlexShelf | None = None,
        sleep: Callable[[float], None] = time.sleep,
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
            shelf: Finds films and episodes in Plex; one over ``plex`` by default.
            sleep: Waits between two askings of a player that is starting.
        """
        self._store = store
        self._reads = reads
        self._plex = plex
        self._remote = remote
        self._may = may_command
        self._bus = bus
        self._clock = clock
        self._sleep = sleep
        self._listing = threading.Lock()
        self._players: dict[str, PlexPlayer] = {}
        self._listed_at: float | None = None
        self._locks: dict[int, threading.Lock] = {}
        self._lines: dict[str, tuple[float, Sent, PlexTimeline | None]] = {}
        self._moved: dict[int, tuple[str, float]] = {}
        if shelf is None and plex is not None:
            shelf = PlexShelf(plex, clock=lambda: self._clock())
        self._shelf = shelf
        self._chooser = Chooser(store, shelf)
        self._screen = Screen(reads, shelf)
        self._abilities = Abilities(bus)

    @property
    def on(self) -> bool:
        """Whether the remote acts (``playback.remote``)."""
        return self._remote is not None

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
            and self._commanded_here(device)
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
        """List the televisions that may be commanded here.

        One never ready is not listed: what Plex does not show does not exist here. Nor is one playing away from home.

        Args:
            actor: Who reads.

        Returns:
            The ready ones first, then the latest heard of; none while the remote is off.
            A reader without ``playback.view`` is listed no screen away from home.
        """
        if self._remote is None:
            return []
        listed = self._listed()
        sees = actor.holds(Right.PLAYBACK_VIEW)
        playing = {now.viewing.device_id: now for now in self._store.playback.now()}
        book = self._reads.titles()
        found = []
        for row in self._store.playback.devices():
            now = playing.get(row.id)
            if not self._commanded_here(row):
                continue
            away = now is not None and now.viewing.at_home is False
            state: Literal["ready", "seen"] = "ready"
            if away or row.machine_id not in listed:
                if row.seen_at <= self._clock() - _SEEN_S:
                    continue
                if row.listed_at is None:
                    continue
                state = "seen"
            # Without ``playback.view``, only the home's televisions: never a screen away from home.
            if not sees and away:
                continue
            found.append(
                RemoteDevice(
                    device=Device(row.id, row.name, row.kind),
                    state=state,
                    playing=None if now is None else self._reads.played(now.viewing, book, relayed=sees),
                    seen_at=row.seen_at,
                    playing_state=None if now is None else _playing_state(now.state),
                )
            )
        return sorted(found, key=lambda one: (one.state != "ready", -one.seen_at))

    def ever_ready(self) -> bool:
        """Say whether any television has ever taken commands here: until then a sheet offers nothing to start.

        Returns:
            That; ``False`` while the remote is off.
        """
        return self._remote is not None and any(
            row.listed_at is not None and self._commanded_here(row) for row in self._store.playback.devices()
        )

    @requires("readRemoteResume")
    def read_resume(self, actor: Actor, device_id: int, ref: MediaRef, *, kind: Literal["movie", "show"]) -> Resume:
        """Say what « continue » would start on a device, for the profile open on it, naming nobody.

        Args:
            actor: Who reads.
            device_id: The device.
            ref: The film or the show.
            kind: Which of the two.

        Returns:
            The episode and where it was left; empty when who watches there is not known.

        Raises:
            AppRefusal: ``remote.off``, ``remote.device_gone``, ``remote.not_listed``, ``media.not_found``.
        """
        _remote, row = self._target(device_id)
        return self._chooser.resume(self._profile(actor, row), ref, kind)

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
            AppForbidden: ``remote.not_listed`` for a reader without ``playback.view``, of a screen away from home
                or of a device never ready here.
        """
        self._on()
        row = self._device(device_id)
        if not actor.holds(Right.PLAYBACK_VIEW):
            self._listed_here(row)
            there = self._playing_on(row)
            away = there is not None and there.viewing.at_home is False
            if away or (row.machine_id not in self._listed() and row.listed_at is None):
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
            expects: The item the person was looking at, and its state for play and pause.
            value: The position in milliseconds, the volume, or the track's number.
            item: The queue's place to jump to.

        Raises:
            AppRefusal: As :meth:`read_remote`; ``remote.not_listed``, ``remote.moved`` when what was expected
                has changed, ``remote.not_accepted``, ``remote.no_answer``; ``request.invalid`` without the
                value the command needs.
        """
        remote, row = self._target(device_id)
        wanted = Verb(verb)
        with self._lock(device_id):
            player = self._player(row)
            line = self._line(remote, row)
            current = (None, None) if line is None else (self._screen.name_of(line), _state(line.state))
            # The state is compared only where it is expected: play and pause say it, no other command does.
            if current[0] != expects[0] or (expects[1] is not None and current[1] != _state(expects[1])):
                raise _refusal(AppConflict, RefusalCode.REMOTE_MOVED, "The device plays something else.")
            moved = self._moved.get(device_id)
            just = moved is not None and moved[0] == current[0] and self._clock() - moved[1] < _MOVING_S
            if wanted in _MOVES and just:
                raise _refusal(AppConflict, RefusalCode.REMOTE_MOVED, "Somebody just moved it.")
            not_taken = _refusal(AppConflict, RefusalCode.REMOTE_NOT_ACCEPTED, "The device does not take this now.")
            if line is None or current[0] is None:
                raise not_taken
            if wanted in (Verb.NEXT, Verb.PREVIOUS):
                queue = None if line.queue_id is None else remote.queue(row.machine_id, line.queue_id)
                way = way_to(self._shelf, line, queue, step=1 if wanted is Verb.NEXT else -1)
                if way is None:
                    raise not_taken
                sent = move(remote, row.machine_id, player, way)
                if sent is Sent.ACCEPTED:
                    self._forget_cut(row)
            else:
                queued = wanted is Verb.JUMP and line.queue_id is not None and bool(line.controllable)
                if wanted not in self._abilities.controls(row, line) and not queued:
                    raise not_taken
                name, parameters = self._spelled(row, line, wanted, value, item)
                sent = remote.command(row.machine_id, name, parameters)
            self._abilities.answered(row, str(wanted), sent, verb=wanted)
            # Unanswered, it may have been done: the same move is not sent again from the item just left.
            if wanted in _MOVES and sent in (Sent.ACCEPTED, Sent.NO_ANSWER):
                self._moved[device_id] = (current[0], self._clock())
            _taken(sent)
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
        # A phone is never commanded, and its playback is still ended: Plex's server does it.
        if not self._may(row.machine_id):
            raise _refusal(AppForbidden, RefusalCode.REMOTE_NOT_LISTED, "This device is not commanded here.")
        if not now.session_id:
            raise _refusal(AppConflict, RefusalCode.REMOTE_NOT_ACCEPTED, "Plex gave no session to end.")
        sent = remote.end_playback(row.machine_id, now.session_id, message)
        self._abilities.answered(row, "terminate", sent)
        _taken(sent)
        self._note(actor, row, Verb.STOP)

    @requires("continuePlayback")
    def continue_on(
        self,
        actor: Actor,
        device_id: int,
        source_id: int,
        *,
        message: str,
        expects: str | None = None,
        replaces: str | None = None,
        play_id: str | None = None,
    ) -> Continued:
        """Start on one player what another plays, at the same place, then end it on the other.

        The new player starts first, and the old playback is ended only once the new one is seen playing it.

        Args:
            actor: Who moves it.
            device_id: The player it goes to.
            source_id: The one that plays it.
            message: What the old one's screen says.
            expects: The item the person was looking at on the old one, when they read its remote.
            replaces: The item the new one plays that this takes the place of.
            play_id: The playback the person was looking at, when they read it among what plays.

        Returns:
            ``moved``; ``both`` when the old one could not be ended.

        Raises:
            AppRefusal: As :meth:`play`; ``right.missing`` without ``playback.stop``, ``request.invalid`` for one
                player at both ends, ``playback.ended`` when nothing plays on the old one,
                ``remote.not_started`` when the new one is never seen playing it (the old one plays on).
        """
        authorise(actor, holds(Right.PLAYBACK_STOP))
        if source_id == device_id:
            raise _refusal(AppBadRequest, RefusalCode.REQUEST_INVALID, "It already plays there.")
        remote, row = self._target(device_id)
        source = self._source(actor, source_id, play_id)
        first, second = sorted((device_id, source_id))
        with self._lock(first), self._lock(second):
            player = self._player(row)
            line, session = self._read_source(remote, source, expects)
            before = self._line(remote, row)
            if before is not None and replaces != self._screen.name_of(before):
                raise _refusal(AppConflict, RefusalCode.REMOTE_MOVED, "The device already plays something.")
            what = carried(remote, source.machine_id, line, session, most=_QUEUE_MOST)
            sent = start(remote, row.machine_id, player, what.keys, offset=what.position_ms)
            self._abilities.answered(row, "playMedia", sent)
            _taken(sent)
            self._lines.pop(row.machine_id, None)
            there = seen_playing(remote, row.machine_id, what.keys[0], before, sleep=self._sleep)
            if there is None:
                raise _refusal(AppConflict, RefusalCode.REMOTE_NOT_STARTED, "The device never played it.")
            self._forget_cut(row)
            self._same_tracks(remote, row, there, what.audio_id, what.subtitle_id)
            self._note(actor, row, Verb.PLAY)
            if session is None or not session.session_id:
                return "both"
            sent = remote.end_playback(source.machine_id, session.session_id, message)
            self._abilities.answered(source, "terminate", sent)
            # A session the server no longer holds has ended.
            if sent not in (Sent.ACCEPTED, Sent.GONE):
                return "both"
            self._note(actor, source, Verb.STOP)
            return "moved"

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
        position_ms: int | None = None,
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
            position_ms: Where the first item starts; ``None`` where the profile on the device left it.

        Raises:
            AppRefusal: As :meth:`command`; ``media.not_found`` when Plex holds nothing of it;
                ``remote.episode_needed`` when who watches is not known.
        """
        remote, row = self._target(device_id)
        with self._lock(device_id):
            player = self._player(row)
            line = self._line(remote, row)
            if line is not None and replaces != self._screen.name_of(line):
                raise _refusal(AppConflict, RefusalCode.REMOTE_MOVED, "The device already plays something.")
            profile = self._profile(actor, row)
            found, chosen = self._chooser.chosen(profile, ref, kind=kind, scope=scope, season=season, episode=episode)
            if scope in ("next", "episode"):
                chosen = self._chooser.followed(found, chosen[0])
            aired = [one.rating_key for one in chosen]
            keys = aired[:_QUEUE_MOST]
            if order == "random":
                keys = random.sample(aired, min(len(aired), _QUEUE_MOST))
                aired = [key for key in aired if key in keys]
            offset = position_ms
            if offset is None:
                first = next(one for one in chosen if one.rating_key == keys[0])
                offset = self._chooser.left_at(profile, ref, found, first) or 0
            sent = start(
                remote,
                row.machine_id,
                player,
                keys,
                offset=offset,
                shuffled=aired if order == "random" else None,
            )
            self._abilities.answered(row, "playMedia", sent)
            _taken(sent)
            self._forget_cut(row)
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
        items: Sequence[str] | None = None,
        on: bool = True,
    ) -> Remote:
        """Add to a device's queue, take from it, move in it, shuffle it, stop it after its item or reorder it.

        Args:
            actor: Who changes it.
            device_id: The device.
            act: What is done.
            expects_version: The queue's version the person was looking at.
            item: The place taken or moved.
            after: The place it goes behind; ``None`` for the head of a move, the end of an addition.
            ref: What is added: a film, or with a season and an episode, an episode.
            season: Its season.
            episode: Its number.
            items: For ``order``: what follows the item playing, in order.
            on: For ``stopAfter``: false to put back what followed.

        Returns:
            The remote after it.

        Raises:
            AppRefusal: As :meth:`command`.
        """
        remote, row = self._target(device_id)
        with self._lock(device_id):
            player = self._player(row)
            line = self._line(remote, row)
            queue = None if line is None or line.queue_id is None else remote.queue(row.machine_id, line.queue_id)
            if line is None or queue is None:
                raise _refusal(AppConflict, RefusalCode.REMOTE_NOT_ACCEPTED, "The device has no queue.")
            if not self._abilities.editable(row, player):
                raise _refusal(AppConflict, RefusalCode.REMOTE_NOT_ACCEPTED, "The device follows no change of it.")
            if queue.version != expects_version:
                raise _refusal(AppConflict, RefusalCode.REMOTE_MOVED, "The queue has changed.")
            places = {self._screen.name(entry.item_id): entry.item_id for entry in queue.items}
            if any(name is not None and name not in places for name in (item, after)):
                raise _refusal(AppConflict, RefusalCode.REMOTE_MOVED, "The queue has changed.")
            if act == "add" and ref is not None:
                film = season is None and episode is None
                _found, [chosen] = self._chooser.chosen(
                    self._profile(actor, row),
                    ref,
                    kind="movie" if film else "show",
                    scope="film" if film else "episode",
                    season=season,
                    episode=episode,
                )
                behind = None if after is None else places[after]
                add_item(remote, row.machine_id, queue, chosen.rating_key, after=behind)
            elif act in ("stopAfter", "order"):
                current = line.queue_item_id
                if act == "stopAfter":
                    stop_after(self._store, remote, row.id, row.machine_id, queue, current, on=on)
                elif items is not None:
                    screen = self._screen
                    put_order(remote, row.machine_id, queue, current, items, name_of=screen.name, known=screen.known)
                else:
                    raise _refusal(AppBadRequest, RefusalCode.REQUEST_INVALID, "The order lacks its items.")
            else:
                behind = None if after is None else places[after]
                change_one(remote, row.machine_id, queue, act, None if item is None else places[item], behind)
            self._followed(remote, row, queue, cut=act == "stopAfter" and on, moved=act != "stopAfter")
            self._note(actor, row, "queue")
        return self._remote_of(actor, self._device(device_id))

    # -- Within --------------------------------------------------------------------------

    def _source(self, actor: Actor, device_id: int, play_id: str | None) -> DeviceRow:
        """Give the player a playback is taken from, refusing one the reader may not end or may not see.

        Without ``playback.view`` it is a television of the remote alone, as :meth:`read_remote` shows it.

        Args:
            actor: Who moves it.
            device_id: The player.
            play_id: The playback named among what plays.

        Returns:
            It.

        Raises:
            AppRefusal: ``remote.device_gone``, ``remote.not_listed``, ``playback.ended``.
        """
        row = self._device(device_id)
        # A phone is never commanded, and its playback is still ended: Plex's server does it.
        if not self._may(row.machine_id):
            raise _refusal(AppForbidden, RefusalCode.REMOTE_NOT_LISTED, "This device is not commanded here.")
        if not actor.holds(Right.PLAYBACK_VIEW):
            self._listed_here(row)
            there = self._playing_on(row)
            away = there is not None and there.viewing.at_home is False
            if away or (row.machine_id not in self._listed() and row.listed_at is None):
                raise _refusal(AppForbidden, RefusalCode.REMOTE_NOT_LISTED, "This device cannot be commanded.")
        if play_id is not None:
            people = self._reads.visible(actor)
            if not any(
                one.play_id == play_id and one.viewing.device_id == row.id and one.viewing.person_id in people
                for one in self._store.playback.now()
            ):
                raise _refusal(AppNotFound, RefusalCode.PLAYBACK_ENDED, "This playback has ended.")
        return row

    def _read_source(
        self, remote: PlexRemote, source: DeviceRow, expects: str | None
    ) -> tuple[PlexTimeline | None, PlexSession | None]:
        """Read, just before the start, what the player a playback is taken from plays.

        Args:
            remote: What asks.
            source: The player.
            expects: The item the person was looking at on it.

        Returns:
            What it says, when it is commanded, and what the server says of it; one at least is known.

        Raises:
            AppRefusal: ``remote.moved``, ``remote.no_answer``, ``playback.ended``, ``remote.not_accepted``.
        """
        line = None
        if self._commanded_here(source) and source.machine_id in self._listed():
            line = remote.timeline(source.machine_id)[1]
        if expects is not None and (line is None or self._screen.name_of(line) != expects):
            raise _refusal(AppConflict, RefusalCode.REMOTE_MOVED, "The device plays something else.")
        sessions = None if self._plex is None else self._plex.sessions()
        session = next((one for one in sessions or [] if one.player_id == source.machine_id), None)
        if line is None:
            if sessions is None:
                raise _refusal(AppUnavailable, RefusalCode.REMOTE_NO_ANSWER, "Plex did not answer.")
            if session is None:
                raise _refusal(AppNotFound, RefusalCode.PLAYBACK_ENDED, "This playback has ended.")
            if session.kind not in ("movie", "episode"):
                raise _refusal(AppConflict, RefusalCode.REMOTE_NOT_ACCEPTED, "Only a video goes to another player.")
        return line, session

    def _same_tracks(
        self, remote: PlexRemote, row: DeviceRow, line: PlexTimeline, audio_id: int | None, subtitle_id: int | None
    ) -> None:
        """Put on a player the language and the subtitles of the one it took over, where it takes them.

        Args:
            remote: What acts.
            row: The player.
            line: What it says it plays.
            audio_id: The audio stream to play.
            subtitle_id: The subtitle stream to show; 0 for none.
        """
        controls = self._abilities.controls(row, line)
        wanted = (
            (Verb.AUDIO, "audioStreamID", audio_id, line.audio_id),
            (Verb.SUBTITLES, "subtitleStreamID", subtitle_id, line.subtitle_id or 0),
        )
        for verb, name, value, shown in wanted:
            if value is not None and value != shown and verb in controls:
                sent = remote.command(row.machine_id, "setStreams", {name: str(value)})
                self._abilities.answered(row, "setStreams", sent, verb=verb)

    def _followed(self, remote: PlexRemote, row: DeviceRow, queue: PlexQueue, *, cut: bool, moved: bool) -> None:
        """Have a device take up its changed queue.

        Args:
            remote: What acts.
            row: The device.
            queue: The queue, as read before the change.
            cut: Whether what follows was just taken out.
            moved: Whether its items changed otherwise: a stop already asked goes behind the last of them.

        Raises:
            AppRefusal: As :func:`_taken`.
        """
        if moved:
            move_stop(self._store, remote, row.id, row.machine_id, queue.queue_id)
        sent = remote.command(row.machine_id, QUEUE_CHANGE, {"playQueueID": str(queue.queue_id)})
        self._abilities.answered(row, QUEUE_CHANGE, sent)
        if cut and sent is Sent.REFUSED:
            # The device goes on from the queue it knows: what was cut goes back, nothing else could put it there.
            stop_after(self._store, remote, row.id, row.machine_id, queue, None, on=False)
        _taken(sent)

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

    def _commanded_here(self, row: DeviceRow) -> bool:
        """Say whether a device is one that is ever commanded here.

        Args:
            row: The device.

        Returns:
            Whether the guard lists it and it is no phone, tablet or browser.
        """
        return self._may(row.machine_id) and row.kind not in _NOT_COMMANDED

    def _listed_here(self, row: DeviceRow) -> None:
        """Refuse a device that is not commanded here.

        Args:
            row: The device.

        Raises:
            AppForbidden: ``remote.not_listed``.
        """
        if not self._commanded_here(row):
            raise _refusal(AppForbidden, RefusalCode.REMOTE_NOT_LISTED, "This device is not commanded here.")

    def _profile(self, actor: Actor, row: DeviceRow) -> int | None:
        """Say whose history a television's « continue » reads.

        It is that of the last playback heard on it, and its next episode is its history: read for one who sees who
        watches, or whose own profile it is.

        Args:
            actor: Who asks.
            row: The device.

        Returns:
            The person's number; ``None`` when not known, or not the reader's to see.
        """
        last = self._store.playback.last_person_on(row.id)
        if last is None or (last not in self._reads.visible(actor) and last not in self._reads.own(actor)):
            return None
        return last

    def _playing_on(self, row: DeviceRow) -> NowRow | None:
        """Read what the server says plays on a device.

        Args:
            row: The device.

        Returns:
            It, or ``None``.
        """
        return next((one for one in self._store.playback.now() if one.viewing.device_id == row.id), None)

    def _target(self, device_id: int) -> tuple[PlexRemote, DeviceRow]:
        """Say what an act goes to, refusing what may not be acted on.

        Args:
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
        last = None
        if row.last_act is not None and row.last_act_at is not None:
            last = LastAct(row.last_act, row.last_act_by == actor.account_id, row.last_act_at)
        empty = Remote(
            device=Device(row.id, row.name, row.kind),
            state="silent",
            played=None if now is None else self._reads.played(now.viewing, self._reads.titles(), relayed=sees),
            now=None,
            controls=(),
            audio=(),
            subtitles=(),
            volume=None,
            queue=None,
            last_act=last,
        )
        away = now is not None and now.viewing.at_home is False
        if self._remote is None or away or not self._commanded_here(row):
            return empty
        player = self._listed().get(row.machine_id)
        if player is None:
            return empty
        sent, line = self._read_line(self._remote, row.machine_id)
        if sent is not Sent.ACCEPTED:
            return empty
        if line is None:
            return _replace(empty, state="ready")
        return self._drawn(self._remote, _replace(empty, state="ready"), row, player, line)

    def _drawn(
        self,
        remote: PlexRemote,
        empty: Remote,
        row: DeviceRow,
        player: PlexPlayer,
        line: PlexTimeline,
    ) -> Remote:
        """Draw what a ready device plays and what may be done to it.

        Args:
            remote: What asks.
            empty: The remote without it.
            row: The device.
            player: It, as listed.
            line: What it says it plays.

        Returns:
            It.
        """
        self._abilities.observe(row, player, line)
        medium = None if self._shelf is None else self._shelf.medium(line.rating_key)
        queue = None if line.queue_id is None else remote.queue(row.machine_id, line.queue_id)
        # The device is ahead of the listener: what it names wins over the viewing last heard.
        played = empty.played if medium is None else self._screen.played(medium)
        controls = set(self._abilities.controls(row, line))
        for step, verb in ((1, Verb.NEXT), (-1, Verb.PREVIOUS)):
            if way_to(self._shelf, line, queue, step=step) is not None:
                controls.add(verb)
        if queue is not None and len(queue.items) > 1 and line.controllable:
            controls.add(Verb.JUMP)
        held = held_of(self._store, row.id)
        stops = held is not None and (held.queue_id, held.item_id) == (line.queue_id, line.queue_item_id)
        return _replace(
            empty,
            played=played,
            now=NowPlaying(self._screen.name_of(line), line.state, line.position_ms, line.duration_ms),
            controls=tuple(verb for verb in Verb if verb in controls),
            audio=tracks(medium, "audio", line.audio_id),
            subtitles=tracks(medium, "subtitle", line.subtitle_id),
            volume=line.volume,
            queue=None
            if queue is None
            else self._screen.queue(queue, stop_after=stops, editable=self._abilities.editable(row, player)),
            chapters=() if medium is None else tuple(Chapter(*one) for one in medium.chapters),
            markers=() if medium is None else tuple(Marker(*one) for one in medium.markers),
        )

    def _forget_cut(self, row: DeviceRow) -> None:
        """Forget what « stop after this one » held: another queue or another item takes its place.

        Args:
            row: The device.
        """
        with self._store.immediate():
            self._store.playback.hold_queue(row.id, None)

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
            found = (
                next((one for one in queue.items if self._screen.name(one.item_id) == item), None) if queue else None
            )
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


def _state(state: str) -> str:
    """Take a device that is buffering for one that plays.

    Args:
        state: Its state.

    Returns:
        The state compared.
    """
    return "playing" if state == "buffering" else state


def _playing_state(state: str) -> Literal["playing", "paused"]:
    """Say whether a playback runs or stands still, as a list of devices says it.

    Args:
        state: The device's state.

    Returns:
        ``paused``, else ``playing``.
    """
    return "paused" if state == "paused" else "playing"
