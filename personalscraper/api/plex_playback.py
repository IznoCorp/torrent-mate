"""What plays on the Plex server and what was watched: reads only.

Every request here is a ``GET`` that changes nothing on the server. What acts on a player is
:mod:`personalscraper.api.plex_remote`'s, and nothing else's.

As in :mod:`personalscraper.api.plex`, whose request helper and three rules on the token it shares, nothing
raises: a read answers ``None`` when Plex did not answer, told apart from an empty answer. One direct play on
an Apple TV was captured on 2027-01-01 (field names); a converted one is read as python-plexapi names it. Every
field but the two a playback is told by may be absent.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, Final

from personalscraper.api.plex import _GUARD_TIMEOUT, _TIMEOUT, PlexClient
from personalscraper.logger import get_logger

__all__ = [
    "HISTORY_PAGE",
    "PlexDevice",
    "PlexHistoryPage",
    "PlexHistoryRow",
    "PlexMedium",
    "PlexPlayback",
    "PlexPlayer",
    "PlexSession",
    "PlexTrack",
]

log = get_logger("api.plex_playback")

#: Seconds the stream of notifications may stay silent before it is given up and opened again.
_STREAM_SILENCE: Final = 60.0
#: Rows asked of the history at a time.
HISTORY_PAGE: Final = 1000
#: Plex's number of a show among the kinds of its library.
_SHOWS: Final = "2"
#: The stream types of a part that a player may switch between.
_AUDIO: Final = 2
_SUBTITLE: Final = 3
_TRACK_KINDS: Final = {_AUDIO: "audio", _SUBTITLE: "subtitle"}
#: The markers told apart; another Plex adds is left out.
_MARKERS: Final = frozenset({"intro", "credits"})


@dataclass(frozen=True, slots=True)
class PlexPlayer:
    """A player the server lists as controllable now (``/clients``).

    Attributes:
        client_id: Its ``machineIdentifier``; stays on the server side.
        name: Its name.
        product: The Plex application.
        platform: Its system.
        version: The application's version.
        capabilities: The families of commands it announces.
        address: Where it is on the network; ``""`` when not said.
    """

    client_id: str
    name: str
    product: str
    platform: str
    version: str
    capabilities: frozenset[str]
    address: str = ""


@dataclass(frozen=True, slots=True)
class PlexSession:
    """One playback now (``/status/sessions``). Every field but the first two may be unknown.

    Attributes:
        session_key: The playback's number on the server.
        rating_key: The item.
        session_id: What ending it needs; ``""`` when Plex gives none.
        kind: ``movie``, ``episode``, or what else plays.
        title: The item's title.
        show_title: The show's, for an episode.
        show_key: The show's item.
        season: Season number.
        episode: Episode number.
        year: Year.
        position_ms: Where it is.
        duration_ms: How long the item is.
        state: ``playing``, ``paused`` or ``buffering``.
        account_id: The server's own number of the account, as the history gives it.
        account_name: Its name.
        player_id: The player's identifier; ``""`` when unknown.
        player_name: Its name.
        product: Its application.
        platform: Its system.
        version: Its application's version.
        local: Whether it is on the home's network.
        delivery: ``direct``, ``copy`` or ``converted``.
        reason: Why it is converted: ``video_format``, ``audio_format``, ``subtitles_burned``, ``unknown``.
        resolution_to: The resolution sent when the video is converted.
        kbps: The rate sent.
        audio_id: The audio stream played; ``None`` when not said.
        subtitle_id: The subtitle stream shown, 0 for none; ``None`` when not said.
    """

    session_key: str
    rating_key: str
    session_id: str
    kind: str
    title: str
    show_title: str | None
    show_key: str
    season: int | None
    episode: int | None
    year: int | None
    position_ms: int
    duration_ms: int | None
    state: str
    account_id: int | None
    account_name: str
    player_id: str
    player_name: str
    product: str
    platform: str
    version: str
    local: bool | None
    delivery: str
    reason: str | None
    resolution_to: str | None
    kbps: int | None
    audio_id: int | None = None
    subtitle_id: int | None = None


@dataclass(frozen=True, slots=True)
class PlexHistoryRow:
    """One viewing the server's history holds.

    Attributes:
        history_key: The row's own name, which never changes.
        rating_key: The item; ``""`` when Plex lost it.
        kind: ``movie``, ``episode``, or another.
        title: The item's title, if kept.
        show_title: The show's, for an episode.
        show_key: The show's item; ``""`` when lost.
        season: Season number.
        episode: Episode number.
        year: Year.
        viewed_at: Epoch seconds.
        account_id: The server's own number of the account.
        device_id: The server's own number of the device.
        section: The library section's key.
    """

    history_key: str
    rating_key: str
    kind: str
    title: str | None
    show_title: str | None
    show_key: str
    season: int | None
    episode: int | None
    year: int | None
    viewed_at: int
    account_id: int
    device_id: int | None
    section: str


@dataclass(frozen=True, slots=True)
class PlexHistoryPage:
    """One page of the history.

    Attributes:
        rows: Those that can be read.
        total: How many rows the request matches in all.
        read: How many rows the page held, unreadable ones included: where the next page starts from.
    """

    rows: tuple[PlexHistoryRow, ...]
    total: int
    read: int


@dataclass(frozen=True, slots=True)
class PlexDevice:
    """One device the server remembers (``/devices``).

    Attributes:
        client_id: Its identifier.
        name: Its name.
        platform: Its system.
    """

    client_id: str
    name: str
    platform: str


@dataclass(frozen=True, slots=True)
class PlexTrack:
    """An audio or subtitle track of an item.

    Attributes:
        stream_id: What choosing it names.
        kind: ``audio`` or ``subtitle``.
        label: Plex's own words for it.
        selected: Whether it is the one chosen.
    """

    stream_id: int
    kind: str
    label: str
    selected: bool


@dataclass(frozen=True, slots=True)
class PlexMedium:
    """One film or episode as Plex holds it.

    Attributes:
        rating_key: The item.
        kind: ``movie`` or ``episode``.
        title: Its title.
        show_title: The show's.
        show_key: The show's item.
        season: Season number.
        episode: Episode number.
        year: Year.
        duration_ms: Length.
        view_offset_ms: Where the owner stopped.
        view_count: How many times the owner watched it.
        resolution: The file's video resolution.
        guids: Provider ids, ``tmdb://…``.
        thumb: Plex's picture of it, a path on the server.
        tracks: Audio and subtitle tracks.
        chapters: ``(title, start in ms)``, where Plex's analysis found them.
        markers: ``(intro or credits, start in ms, end in ms)``, idem.
    """

    rating_key: str
    kind: str
    title: str
    show_title: str | None
    show_key: str
    season: int | None
    episode: int | None
    year: int | None
    duration_ms: int | None
    view_offset_ms: int
    view_count: int
    resolution: str | None
    guids: tuple[str, ...]
    thumb: str | None
    tracks: tuple[PlexTrack, ...]
    chapters: tuple[tuple[str | None, int], ...] = ()
    markers: tuple[tuple[str, int, int], ...] = ()


class PlexPlayback(PlexClient):
    """The reads of playback and history."""

    def players(self) -> list[PlexPlayer] | None:
        """List the players that accept commands now.

        Returns:
            Them; ``None`` when Plex did not answer.
        """
        container = self._container("/clients")
        if container is None:
            return None
        return [
            PlexPlayer(
                client_id=_text(one, "machineIdentifier"),
                name=_text(one, "name"),
                product=_text(one, "product"),
                platform=_text(one, "platform"),
                version=_text(one, "version"),
                capabilities=frozenset(filter(None, _text(one, "protocolCapabilities").split(","))),
                address=_text(one, "address"),
            )
            for one in _entries(container, "Server")
            if one.get("machineIdentifier")
        ]

    def sessions(self) -> list[PlexSession] | None:
        """List what plays now.

        Returns:
            Them; ``None`` when Plex did not answer.
        """
        container = self._container("/status/sessions")
        if container is None:
            return None
        found = [_session(one) for one in _entries(container, "Metadata")]
        return [one for one in found if one is not None]

    def history(
        self, *, since: float | None = None, start: int = 0, size: int = HISTORY_PAGE
    ) -> PlexHistoryPage | None:
        """Read one page of the history, oldest first, so that a row added meanwhile moves no page already read.

        Args:
            since: Only rows viewed after this instant; ``None`` for all.
            start: How many rows to skip.
            size: How many to read.

        Returns:
            The page; ``None`` when Plex did not answer.
        """
        parameters = {
            "sort": "viewedAt:asc",
            "X-Plex-Container-Start": str(start),
            "X-Plex-Container-Size": str(size),
        }
        if since is not None:
            parameters["viewedAt>"] = str(int(since))
        container = self._container("/status/sessions/history/all", parameters)
        if container is None:
            return None
        entries = _entries(container, "Metadata")
        rows = tuple(row for row in map(_history_row, entries) if row is not None)
        total = _number(container, "totalSize")
        return PlexHistoryPage(rows=rows, total=total if total is not None else start + len(entries), read=len(entries))

    def accounts(self) -> dict[int, str] | None:
        """Name the server's accounts.

        Returns:
            Number → name, those without a name left out; ``None`` when Plex did not answer.
        """
        container = self._container("/accounts")
        if container is None:
            return None
        return {
            number: _text(one, "name")
            for one in _entries(container, "Account")
            if (number := _number(one, "id")) is not None and _text(one, "name")
        }

    def devices(self) -> dict[int, PlexDevice] | None:
        """Name the devices the server remembers.

        Returns:
            Number → device; ``None`` when Plex did not answer.
        """
        container = self._container("/devices")
        if container is None:
            return None
        return {
            number: PlexDevice(_text(one, "clientIdentifier"), _text(one, "name"), _text(one, "platform"))
            for one in _entries(container, "Device")
            if (number := _number(one, "id")) is not None and _text(one, "clientIdentifier")
        }

    def medium(self, rating_key: str) -> PlexMedium | None:
        """Read one item with its provider ids, its tracks, its chapters and its markers.

        The chapters and markers are as Plex's clients document them; none was read on a real server.

        Args:
            rating_key: The item.

        Returns:
            It; ``None`` when Plex did not answer or holds none.
        """
        asked = {"includeGuids": "1", "includeChapters": "1", "includeMarkers": "1"}
        container = self._container(f"/library/metadata/{rating_key}", asked)
        if container is None:
            return None
        found = [_medium(one) for one in _entries(container, "Metadata") if one.get("ratingKey")]
        return found[0] if found else None

    def episodes(self, show_or_season_key: str) -> list[PlexMedium] | None:
        """List the episodes under a show or a season, in one request.

        Args:
            show_or_season_key: The show's or the season's item.

        Returns:
            Them, as Plex orders them; ``None`` when Plex did not answer.
        """
        container = self._container(f"/library/metadata/{show_or_season_key}/allLeaves")
        if container is None:
            return None
        return [_medium(one) for one in _entries(container, "Metadata") if one.get("ratingKey")]

    def library_ids(self, section_key: str) -> dict[str, tuple[str, ...]] | None:
        """List a section's films or shows with their provider ids.

        Args:
            section_key: The section.

        Returns:
            Item → ids; ``None`` when Plex did not answer.
        """
        container = self._container(f"/library/sections/{section_key}/all", {"includeGuids": "1"})
        if container is None:
            return None
        return {_text(one, "ratingKey"): _guids(one) for one in _entries(container, "Metadata") if one.get("ratingKey")}

    def shows_watched(self) -> list[tuple[tuple[str, ...], int]] | None:
        """Count the episodes the token's own account has watched, or marked so, of each show of the server.

        Returns:
            ``(provider ids, episodes)`` of each show with some; ``None`` when Plex did not answer.
        """
        container = self._container("/library/all", {"type": _SHOWS, "includeGuids": "1"})
        if container is None:
            return None
        counted = ((_guids(one), _number(one, "viewedLeafCount") or 0) for one in _entries(container, "Metadata"))
        return [(guids, count) for guids, count in counted if count]

    def played_threshold(self) -> int | None:
        """Read the percentage at which the server holds a video as watched.

        Returns:
            It; ``None`` when Plex did not say.
        """
        container = self._container("/:/prefs")
        if container is None:
            return None
        for one in _entries(container, "Setting"):
            if one.get("id") == "LibraryVideoPlayedThreshold":
                return _number(one, "value")
        return None

    def picture(self, rating_key: str) -> tuple[bytes, str] | None:
        """Read the picture Plex shows of an item.

        Args:
            rating_key: The item.

        Returns:
            The image and its type; ``None`` when Plex gives none.
        """
        if not rating_key.isdigit():
            return None
        try:
            response = self._get(f"/library/metadata/{rating_key}/thumb", timeout=_GUARD_TIMEOUT)
        except Exception as exc:  # noqa: BLE001 — fail-soft, and no token-bearing frame escapes
            log.warning("plex.picture_unread", error=type(exc).__name__)
            return None
        media_type = response.headers.get("Content-Type", "").partition(";")[0]
        if response.status_code != 200 or media_type not in ("image/jpeg", "image/png"):  # noqa: PLR2004
            return None
        return response.content, media_type

    def notifications(self) -> Iterator[str]:
        """Hold the server's stream of events of what plays, and yield each one's name as it comes.

        Ends when the server closes it, stays silent for a minute or cannot be reached; the caller opens it again.

        Yields:
            ``"playing"`` for each event of a playback.
        """
        try:
            response = self._session.get(
                f"{self.base_url}/:/eventsource/notifications",
                params={"filters": "playing"},
                headers={**self._headers(), "Accept": "text/event-stream"},
                timeout=(_TIMEOUT[0], _STREAM_SILENCE),
                allow_redirects=False,
                stream=True,
            )
            if response.status_code != 200:  # noqa: PLR2004 — HTTP's OK
                log.warning("plex.stream_http_error", status=response.status_code)
                return
            with response:
                # One byte at a time: a larger read would hold an event back until the next ones fill it.
                for line in response.iter_lines(chunk_size=1):
                    if line.startswith(b"event:") and line[6:].strip() == b"playing":
                        yield "playing"
        except Exception as exc:  # noqa: BLE001 — fail-soft, and no token-bearing frame escapes
            log.warning("plex.stream_lost", error=type(exc).__name__)

    def _container(self, path: str, parameters: dict[str, str] | None = None) -> dict[str, Any] | None:
        """Read the ``MediaContainer`` of one answer.

        Args:
            path: Server-absolute path.
            parameters: Query parameters.

        Returns:
            It; ``None`` when Plex did not answer, or answered something else.
        """
        try:
            response = self._get(path, parameters, timeout=_GUARD_TIMEOUT)
            if response.status_code != 200:  # noqa: PLR2004 — HTTP's OK
                log.warning("plex.read_http_error", path=path, status=response.status_code)
                return None
            container = response.json()["MediaContainer"]
        except Exception as exc:  # noqa: BLE001 — fail-soft, and no token-bearing frame escapes
            log.warning("plex.read_failed", path=path, error=type(exc).__name__)
            return None
        return container if isinstance(container, dict) else None


def _entries(container: dict[str, Any], key: str) -> list[dict[str, Any]]:
    """Give the objects of one list of an answer.

    Args:
        container: The answer.
        key: The list's name.

    Returns:
        Them; none when the key is absent or holds something else.
    """
    found = container.get(key)
    return [one for one in found if isinstance(one, dict)] if isinstance(found, list) else []


def _part(entry: dict[str, Any], key: str) -> dict[str, Any]:
    """Give one object inside an entry.

    Args:
        entry: The entry.
        key: Its name.

    Returns:
        It, empty when absent.
    """
    found = entry.get(key)
    return found if isinstance(found, dict) else {}


def _text(entry: dict[str, Any], key: str) -> str:
    """Give a field as text.

    Args:
        entry: The entry.
        key: The field.

    Returns:
        It; ``""`` when absent.
    """
    value = entry.get(key)
    return str(value) if isinstance(value, str | int) and not isinstance(value, bool) else ""


def _number(entry: dict[str, Any], key: str) -> int | None:
    """Give a field as a whole number, which Plex writes as a number or as text.

    Args:
        entry: The entry.
        key: The field.

    Returns:
        It; ``None`` when absent or not a number.
    """
    try:
        return int(_text(entry, key))
    except ValueError:
        return None


def _guids(entry: dict[str, Any]) -> tuple[str, ...]:
    """Give an entry's provider ids.

    Args:
        entry: The entry.

    Returns:
        Them.
    """
    return tuple(found for one in _entries(entry, "Guid") if (found := _text(one, "id")))


def _history_row(entry: dict[str, Any]) -> PlexHistoryRow | None:
    """Read one row of the history.

    Args:
        entry: The row.

    Returns:
        It; ``None`` without its name, its instant or its account.
    """
    history_key = _text(entry, "historyKey")
    viewed_at = _number(entry, "viewedAt")
    account = _number(entry, "accountID")
    if not history_key or viewed_at is None or account is None:
        return None
    aired = _text(entry, "originallyAvailableAt")[:4]
    return PlexHistoryRow(
        history_key=history_key,
        rating_key=_text(entry, "ratingKey"),
        kind=_text(entry, "type"),
        title=_text(entry, "title") or None,
        show_title=_text(entry, "grandparentTitle") or None,
        # The history gives a show's address, not its number.
        show_key=_text(entry, "grandparentKey").rpartition("/")[2],
        season=_number(entry, "parentIndex"),
        episode=_number(entry, "index"),
        year=int(aired) if aired.isdigit() else None,
        viewed_at=viewed_at,
        account_id=account,
        device_id=_number(entry, "deviceID"),
        section=_text(entry, "librarySectionID"),
    )


def _delivery(entry: dict[str, Any]) -> tuple[str, str | None]:
    """Say how a playback is sent, from the server's decision.

    Args:
        entry: The session.

    Returns:
        ``direct``, ``copy`` or ``converted``, and why it is converted.
    """
    transcode = _part(entry, "TranscodeSession")
    if not transcode:
        return "direct", None
    if _text(transcode, "subtitleDecision") == "burn":
        return "converted", "subtitles_burned"
    video, audio = _text(transcode, "videoDecision"), _text(transcode, "audioDecision")
    if video == "transcode":
        return "converted", "video_format"
    if audio == "transcode":
        return "converted", "audio_format"
    if not (video or audio):
        return "converted", "unknown"
    return "copy", None


def _session(entry: dict[str, Any]) -> PlexSession | None:
    """Read one playback.

    Args:
        entry: The session.

    Returns:
        It; ``None`` without the two keys a playback is told by.
    """
    session_key, rating_key = _text(entry, "sessionKey"), _text(entry, "ratingKey")
    if not session_key or not rating_key:
        return None
    player, user = _part(entry, "Player"), _part(entry, "User")
    media = _entries(entry, "Media")
    sent = media[0] if media else {}
    delivery, reason = _delivery(entry)
    local = player.get("local")
    height = _number(_part(entry, "TranscodeSession"), "height")
    parts = _entries(sent, "Part")
    streams = _entries(parts[0], "Stream") if parts else []
    shown = {
        _number(one, "streamType"): _number(one, "id")
        for one in streams
        if one.get("selected") in (True, 1, "1")
    }
    return PlexSession(
        session_key=session_key,
        rating_key=rating_key,
        session_id=_text(_part(entry, "Session"), "id"),
        kind=_text(entry, "type"),
        title=_text(entry, "title"),
        show_title=_text(entry, "grandparentTitle") or None,
        show_key=_text(entry, "grandparentRatingKey"),
        season=_number(entry, "parentIndex"),
        episode=_number(entry, "index"),
        year=_number(entry, "year"),
        position_ms=_number(entry, "viewOffset") or 0,
        duration_ms=_number(entry, "duration"),
        state=_text(player, "state") or "playing",
        account_id=_number(user, "id"),
        account_name=_text(user, "title"),
        player_id=_text(player, "machineIdentifier"),
        player_name=_text(player, "title"),
        product=_text(player, "product"),
        platform=_text(player, "platform"),
        version=_text(player, "version"),
        local=None if local is None else local in (True, 1, "1"),
        delivery=delivery,
        reason=reason,
        resolution_to=str(height) if height and reason == "video_format" else None,
        kbps=_number(sent, "bitrate"),
        audio_id=shown.get(_AUDIO),
        # Streams listed and none of them a subtitle chosen: none is shown.
        subtitle_id=(shown.get(_SUBTITLE) or 0) if streams else None,
    )


def _medium(entry: dict[str, Any]) -> PlexMedium:
    """Read one film or episode.

    Args:
        entry: The item.

    Returns:
        It.
    """
    media = _entries(entry, "Media")
    first = media[0] if media else {}
    parts = _entries(first, "Part")
    tracks = tuple(
        PlexTrack(
            stream_id=number,
            kind=_TRACK_KINDS[kind],
            label=_text(stream, "displayTitle"),
            selected=stream.get("selected") in (True, 1, "1"),
        )
        for stream in (_entries(parts[0], "Stream") if parts else [])
        if (kind := _number(stream, "streamType")) in _TRACK_KINDS and (number := _number(stream, "id")) is not None
    )
    return PlexMedium(
        rating_key=_text(entry, "ratingKey"),
        kind=_text(entry, "type"),
        title=_text(entry, "title"),
        show_title=_text(entry, "grandparentTitle") or None,
        show_key=_text(entry, "grandparentRatingKey"),
        season=_number(entry, "parentIndex"),
        episode=_number(entry, "index"),
        year=_number(entry, "year"),
        duration_ms=_number(entry, "duration"),
        view_offset_ms=_number(entry, "viewOffset") or 0,
        view_count=_number(entry, "viewCount") or 0,
        resolution=_text(first, "videoResolution") or None,
        guids=_guids(entry),
        thumb=_text(entry, "thumb") or None,
        tracks=tracks,
        chapters=tuple(
            (_text(one, "tag") or None, start)
            for one in _entries(entry, "Chapter")
            if (start := _number(one, "startTimeOffset")) is not None
        ),
        markers=tuple(
            (marked, start, end)
            for one in _entries(entry, "Marker")
            if (marked := _text(one, "type")) in _MARKERS
            and (start := _number(one, "startTimeOffset")) is not None
            and (end := _number(one, "endTimeOffset")) is not None
        ),
    )
