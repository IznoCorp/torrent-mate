"""Every request that acts on a Plex player: commands, timelines, play queues, the end of a playback.

Nothing else in the repository names these paths. A :class:`PlexRemote` is built with the guard that says which
devices may be commanded (``conf/remote_scope.py``), and asks it before **each** request, the reading of a
timeline included: a refusal raises before any socket is opened.

Commands go through the server, which passes them on to the device named by ``X-Plex-Target-Client-Identifier``.
Every call has a time limit, and nothing raises once the guard has passed: a request is accepted, refused,
unanswered, or about a device the server no longer knows. Nothing here was tried on a real device.
"""

from __future__ import annotations

import itertools
import socket
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Final
from urllib.parse import quote_plus, urlsplit

import requests

from personalscraper.api.plex import PlexClient
from personalscraper.logger import get_logger

__all__ = ["NotListed", "PlexQueue", "PlexQueueItem", "PlexRemote", "PlexTimeline", "Sent"]

log = get_logger("api.plex_remote")

#: Seconds to connect, then to read, of every call.
_TIMEOUT: Final = (2.0, 5.0)
_LIBRARY: Final = "com.plexapp.plugins.library"
_LOOPBACK: Final = frozenset({"localhost", "127.0.0.1", "::1"})
_TIMELINE: Final = "/player/timeline/poll"
_STATES: Final = frozenset({"playing", "paused", "buffering"})
#: Items of a queue a device is told to read at a time.
_WINDOW: Final = 100


class NotListed(Exception):
    """The guard does not let this device be commanded."""


class Sent(StrEnum):
    """What became of a request."""

    ACCEPTED = "accepted"
    REFUSED = "refused"
    NO_ANSWER = "no_answer"
    GONE = "gone"


@dataclass(frozen=True, slots=True)
class PlexTimeline:
    """What a device says of the video it plays.

    Attributes:
        state: ``playing``, ``paused`` or ``buffering``.
        position_ms: Where it is.
        duration_ms: How long the item is.
        rating_key: The item.
        controllable: The controls it takes.
        volume: 0 to 100, when it says.
        audio_id: The audio stream played.
        subtitle_id: The subtitle stream shown; 0 for none.
        queue_id: Its play queue.
        queue_item_id: The queue's item played.
        queue_version: The queue's version it read.
        attributes: The names of what it said, for the log.
    """

    state: str
    position_ms: int
    duration_ms: int | None
    rating_key: str
    controllable: frozenset[str]
    volume: int | None
    audio_id: int | None
    subtitle_id: int | None
    queue_id: int | None
    queue_item_id: int | None
    queue_version: int | None
    attributes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class PlexQueueItem:
    """One item of a play queue.

    Attributes:
        item_id: Its place's name in this queue.
        rating_key: The item.
        kind: ``movie`` or ``episode``.
        title: Its title.
        show_title: The show's.
        season: Season number.
        episode: Episode number.
        duration_ms: How long it is.
        played: Whether the queue's owner has watched it.
        show_key: The show's item, for an episode.
    """

    item_id: int
    rating_key: str
    kind: str
    title: str
    show_title: str | None
    season: int | None
    episode: int | None
    duration_ms: int | None
    played: bool
    show_key: str = ""


@dataclass(frozen=True, slots=True)
class PlexQueue:
    """A play queue the server holds.

    Attributes:
        queue_id: Its number.
        version: Moves with each change.
        shuffled: Whether it is shuffled.
        selected_item_id: The item it is at.
        items: The items of the window answered.
        total: How many the queue holds, where Plex says it.
    """

    queue_id: int
    version: int
    shuffled: bool
    selected_item_id: int | None
    items: tuple[PlexQueueItem, ...]
    total: int | None = None

    @property
    def whole(self) -> bool:
        """Say whether the items answered are all the queue holds.

        Returns:
            It; where Plex gives no count, whether the window was not filled.
        """
        return len(self.items) < _WINDOW if self.total is None else len(self.items) >= self.total


def _number(value: Any) -> int | None:
    """Read a whole number Plex writes as a number or a string.

    Args:
        value: It.

    Returns:
        It, or ``None``.
    """
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


class PlexRemote(PlexClient):
    """Commands Plex players through the server, within what the guard allows."""

    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        identifier: str,
        may_command: Callable[[str], bool],
        timeout: tuple[float, float] = _TIMEOUT,
    ) -> None:
        """Keep the server, TorrentMate's own name and the guard.

        Args:
            base_url: The server's root.
            token: The owner's token; it is never given to a device.
            identifier: TorrentMate's stable ``X-Plex-Client-Identifier``.
            may_command: Whether a device may be commanded.
            timeout: Seconds to connect and to read, of every call.
        """
        super().__init__(base_url, token)
        self._identifier = identifier
        self._may_command = may_command
        self._limit = timeout
        # Grows across restarts: a device ignores a number it has seen.
        self._commands = itertools.count(int(time.time()))

    # -- The one way out -------------------------------------------------------

    def _guard(self, device: str) -> None:
        """Refuse a device that may not be commanded.

        Args:
            device: Its identifier.

        Raises:
            NotListed: When the guard says no.
        """
        if not self._may_command(device):
            raise NotListed("this device is not listed for commands")

    def _send(
        self,
        method: str,
        path: str,
        parameters: dict[str, str],
        *,
        target: str | None = None,
    ) -> tuple[Sent, requests.Response | None]:
        """Issue one request and say what became of it.

        Args:
            method: The method.
            path: The path.
            parameters: The query.
            target: The device the server is to pass it on to.

        Returns:
            What became of it, and the answer when there is one.
        """
        headers = {"X-Plex-Client-Identifier": self._identifier, "X-Plex-Product": "TorrentMate"}
        if target is not None:
            headers["X-Plex-Target-Client-Identifier"] = target
        try:
            response = requests.request(
                method,
                f"{self.base_url}{path}",
                params=parameters,
                headers=self._headers(headers),
                timeout=self._limit,
                allow_redirects=False,
            )
        except requests.RequestException as exc:  # no exc_info: its frames hold the token
            log.warning("plex.remote_unanswered", path=path, error=type(exc).__name__)
            return Sent.NO_ANSWER, None
        if path != _TIMELINE:
            # What is not yet known of Plex's answers is read here once a real device is commanded: names only.
            log.info("plex.remote_answer", method=method, path=path, status=response.status_code, **_shape(response))
        if response.status_code == 404:  # noqa: PLR2004
            return Sent.GONE, response
        if not 200 <= response.status_code < 300:  # noqa: PLR2004
            log.warning("plex.remote_refused", path=path, status=response.status_code)
            return Sent.REFUSED, response
        return Sent.ACCEPTED, response

    def _container(self, method: str, path: str, parameters: dict[str, str]) -> dict[str, Any] | None:
        """Issue one request and read its ``MediaContainer``.

        Args:
            method: The method.
            path: The path.
            parameters: The query.

        Returns:
            It; ``None`` when Plex did not answer one.
        """
        sent, response = self._send(method, path, parameters)
        if sent is not Sent.ACCEPTED or response is None:
            return None
        try:
            container = response.json()["MediaContainer"]
        except (ValueError, KeyError, TypeError):
            return None
        return container if isinstance(container, dict) else None

    # -- The device ---------------------------------------------------------------

    def command(self, device: str, name: str, parameters: dict[str, str] | None = None) -> Sent:
        """Send one playback command to a device.

        Args:
            device: Its identifier.
            name: ``play``, ``pause``, ``stop``, ``skipNext``, ``skipPrevious``, ``seekTo``, ``skipTo``,
                ``setStreams``, ``setParameters`` or ``refreshPlayQueue``.
            parameters: The command's own.

        Returns:
            What became of it; accepted says Plex took it, not that the device moved.
        """
        self._guard(device)
        query = {**(parameters or {}), "type": "video", "commandID": str(next(self._commands))}
        return self._send("GET", f"/player/playback/{name}", query, target=device)[0]

    def timeline(self, device: str) -> tuple[Sent, PlexTimeline | None]:
        """Read what a device says of the video it plays.

        Args:
            device: Its identifier.

        Returns:
            What became of the asking, and the line; ``(ACCEPTED, None)`` for a device that plays nothing.
        """
        self._guard(device)
        query = {"wait": "0", "commandID": str(next(self._commands))}
        sent, response = self._send("GET", _TIMELINE, query, target=device)
        # An XML answer only; one that declares entities is not read.
        if sent is not Sent.ACCEPTED or response is None:
            return sent, None
        if b"<!" in response.content:
            return Sent.NO_ANSWER, None
        try:
            root = ET.fromstring(response.content)  # noqa: S314 — no declaration gets here
        except ET.ParseError:
            return Sent.NO_ANSWER, None
        for line in root.iter("Timeline"):
            state = line.get("state", "")
            if line.get("type") != "video" or state in ("", "stopped"):
                continue
            return Sent.ACCEPTED, PlexTimeline(
                # A state never met is shown as loading: nothing of the page depends on knowing it.
                state=state if state in _STATES else "buffering",
                position_ms=_number(line.get("time")) or 0,
                duration_ms=_number(line.get("duration")),
                rating_key=line.get("ratingKey", ""),
                controllable=frozenset(filter(None, line.get("controllable", "").split(","))),
                volume=_number(line.get("volume")),
                audio_id=_number(line.get("audioStreamID")),
                subtitle_id=_number(line.get("subtitleStreamID")),
                queue_id=_number(line.get("playQueueID")),
                queue_item_id=_number(line.get("playQueueItemID")),
                queue_version=_number(line.get("playQueueVersion")),
                attributes=tuple(sorted(line.keys())),
            )
        return Sent.ACCEPTED, None

    def play_media(
        self, device: str, *, device_address: str, rating_key: str, queue_id: int, offset_ms: int = 0
    ) -> Sent:
        """Tell a device to play a queue of this server.

        The device is given a temporary token (48 h at most), never the owner's.

        Args:
            device: Its identifier.
            device_address: Where it is on the network, to choose the server's address it can reach.
            rating_key: The item it starts at.
            queue_id: The queue.
            offset_ms: Where in the item.

        Returns:
            What became of it.
        """
        self._guard(device)
        server = self.machine_identifier()
        token = (self._container("GET", "/security/token", {"type": "delegation", "scope": "all"}) or {}).get("token")
        if server is None or not token:
            return Sent.REFUSED
        address = urlsplit(self.base_url)
        host = address.hostname or ""
        if host in _LOOPBACK and device_address:
            host = _own_address(device_address) or host
        return self.command(
            device,
            "playMedia",
            {
                "providerIdentifier": _LIBRARY,
                "machineIdentifier": server,
                "protocol": address.scheme,
                "address": host,
                "port": str(address.port or 32400),
                "offset": str(offset_ms),
                "key": f"/library/metadata/{rating_key}",
                "containerKey": f"/playQueues/{queue_id}?window={_WINDOW}&own=1",
                "token": str(token),
            },
        )

    def end_playback(self, device: str, session_id: str, reason: str) -> Sent:
        """Have the server end a playback.

        Plex documents the call as a POST (developer.plex.tv, « Terminate a session »); ``python-plexapi`` sends a
        GET. The documented one goes first, and the other where it is not taken.

        Args:
            device: The device that plays it.
            session_id: The session.
            reason: Shown on the screen.

        Returns:
            What became of it.
        """
        self._guard(device)
        asked = {"sessionId": session_id, "reason": reason}
        sent = self._send("POST", "/status/sessions/terminate", asked)[0]
        if sent in (Sent.REFUSED, Sent.GONE):
            sent = self._send("GET", "/status/sessions/terminate", asked)[0]
        return sent

    # -- The queue ------------------------------------------------------------------

    def _uri(self, rating_keys: Sequence[str]) -> str | None:
        """Name items as a queue is made of them.

        Args:
            rating_keys: The items, in order.

        Returns:
            The address; ``None`` when the server's identifier is not read.
        """
        path = f"/library/metadata/{','.join(rating_keys)}"
        if len(rating_keys) > 1:
            return f"library:///directory/{quote_plus(path)}"
        server = self.machine_identifier()
        return None if server is None else f"server://{server}/{_LIBRARY}{path}"

    def _queue(self, method: str, path: str, parameters: dict[str, str]) -> PlexQueue | None:
        """Issue one request about a queue and read what it answers.

        Args:
            method: The method.
            path: The path.
            parameters: The query.

        Returns:
            The queue; ``None`` when Plex did not answer one.
        """
        container = self._container(method, path, {**parameters, "own": "1", "window": str(_WINDOW)})
        if container is None or _number(container.get("playQueueID")) is None:
            return None
        items = tuple(
            PlexQueueItem(
                item_id=int(one["playQueueItemID"]),
                rating_key=str(one.get("ratingKey", "")),
                kind=str(one.get("type", "")),
                title=str(one.get("title", "")),
                show_title=one.get("grandparentTitle"),
                season=_number(one.get("parentIndex")),
                episode=_number(one.get("index")),
                duration_ms=_number(one.get("duration")),
                played=bool(_number(one.get("viewCount"))),
                show_key=str(one.get("grandparentRatingKey", "")),
            )
            for one in container.get("Metadata", [])
            if isinstance(one, dict) and _number(one.get("playQueueItemID")) is not None
        )
        return PlexQueue(
            queue_id=int(container["playQueueID"]),
            version=_number(container.get("playQueueVersion")) or 0,
            shuffled=bool(container.get("playQueueShuffled")),
            selected_item_id=_number(container.get("playQueueSelectedItemID")),
            items=items,
            total=_number(container.get("playQueueTotalCount")),
        )

    def create_queue(
        self, device: str, rating_keys: Sequence[str], *, first: str | None = None, shuffle: bool = False
    ) -> PlexQueue | None:
        """Make a queue for a device, in the order given.

        Args:
            device: The device.
            rating_keys: The items, in order.
            first: The item it starts at.
            shuffle: Have Plex shuffle it.

        Returns:
            The queue; ``None`` when Plex did not make one.
        """
        self._guard(device)
        uri = self._uri(rating_keys)
        if uri is None:
            return None
        parameters = {"type": "video", "uri": uri, "shuffle": str(int(shuffle)), "continuous": "0", "repeat": "0"}
        if first is not None:
            parameters["key"] = f"/library/metadata/{first}"
        return self._queue("POST", "/playQueues", parameters)

    def queue(self, device: str, queue_id: int) -> PlexQueue | None:
        """Read a queue.

        Args:
            device: The device that plays it.
            queue_id: The queue.

        Returns:
            It, or ``None``.
        """
        self._guard(device)
        return self._queue("GET", f"/playQueues/{queue_id}", {})

    def queue_add(self, device: str, queue_id: int, rating_keys: Sequence[str]) -> PlexQueue | None:
        """Add items at a queue's end, in the order given.

        Args:
            device: The device that plays it.
            queue_id: The queue.
            rating_keys: The items.

        Returns:
            The queue after it, or ``None``.
        """
        self._guard(device)
        uri = self._uri(rating_keys)
        return None if uri is None else self._queue("PUT", f"/playQueues/{queue_id}", {"uri": uri})

    def queue_remove(self, device: str, queue_id: int, item_id: int) -> PlexQueue | None:
        """Take an item out of a queue.

        Args:
            device: The device that plays it.
            queue_id: The queue.
            item_id: The item's place.

        Returns:
            The queue after it, or ``None``.
        """
        self._guard(device)
        return self._queue("DELETE", f"/playQueues/{queue_id}/items/{item_id}", {})

    def queue_move(self, device: str, queue_id: int, item_id: int, after: int | None) -> PlexQueue | None:
        """Move an item in a queue.

        Args:
            device: The device that plays it.
            queue_id: The queue.
            item_id: The item's place.
            after: The place it goes behind; ``None`` for the head.

        Returns:
            The queue after it, or ``None``.
        """
        self._guard(device)
        parameters = {} if after is None else {"after": str(after)}
        return self._queue("PUT", f"/playQueues/{queue_id}/items/{item_id}/move", parameters)

    def queue_shuffle(self, device: str, queue_id: int, on: bool) -> PlexQueue | None:
        """Shuffle a queue, or put it back in order.

        Args:
            device: The device that plays it.
            queue_id: The queue.
            on: Shuffle it.

        Returns:
            The queue after it, or ``None``.
        """
        self._guard(device)
        return self._queue("PUT", f"/playQueues/{queue_id}/{'shuffle' if on else 'unshuffle'}", {})


def _shape(response: requests.Response) -> dict[str, Any]:
    """Describe an answer by its type and the names it holds, never their values.

    Args:
        response: The answer.

    Returns:
        Its ``content_type`` and its ``names``.
    """
    names: list[str] = []
    try:
        container = response.json()["MediaContainer"]
        names = sorted(container) if isinstance(container, dict) else []
    except (ValueError, KeyError, TypeError):
        if response.content and b"<!" not in response.content:
            try:
                root = ET.fromstring(response.content)  # noqa: S314 — no declaration gets here
                names = [root.tag, *sorted(root.keys())]
            except ET.ParseError:
                names = []
    return {"content_type": response.headers.get("Content-Type", ""), "names": names}


def _own_address(device_address: str) -> str | None:
    """Give this machine's address on the route to a device.

    Args:
        device_address: The device's.

    Returns:
        It; ``None`` when there is no route. Nothing is sent.
    """
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect((device_address, 9))
            return str(probe.getsockname()[0])
    except OSError:
        return None
