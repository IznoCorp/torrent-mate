"""What the playback's store holds and its reads answer."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

__all__ = [
    "Circle",
    "DeviceKind",
    "PersonRow",
    "DeviceRow",
    "ViewingRow",
    "NowRow",
    "ViewingQuery",
    "device_kind",
]


class Circle(StrEnum):
    """Who a Plex account is to this server."""

    OWNER = "owner"
    HOME = "home"
    FRIEND = "friend"


class DeviceKind(StrEnum):
    """What a device is, as the interface draws it."""

    APPLE_TV = "appleTv"
    TELEVISION = "television"
    PHONE = "phone"
    TABLET = "tablet"
    BROWSER = "browser"
    COMPUTER = "computer"
    OTHER = "other"


#: Systems and applications that say a television.
_TELEVISIONS = ("webos", "tizen", "vidaa", "(tv)", "android tv", "roku", "firetv", "playstation", "xbox", "netcast")
_BROWSERS = ("chrome", "firefox", "safari", "edge", "opera", "plex web")
_COMPUTERS = ("windows", "macos", "osx", "linux")


def device_kind(platform: str, product: str, name: str) -> DeviceKind:
    """Say what a device is, from what Plex gives: a system, an application and a name, any of them empty.

    Args:
        platform: Its system.
        product: Its Plex application.
        name: Its name.

    Returns:
        The kind; ``OTHER`` when nothing says.
    """
    system, application, called = platform.lower(), product.lower(), name.lower()
    said = f"{system} {application}"
    if system == "tvos" or "apple tv" in f"{said} {called}":
        return DeviceKind.APPLE_TV
    if any(one in said for one in _TELEVISIONS):
        return DeviceKind.TELEVISION
    if "ipad" in called or system == "ipados":
        return DeviceKind.TABLET
    if system in ("ios", "android"):
        return DeviceKind.PHONE
    if any(system == one or application == one for one in _BROWSERS):
        return DeviceKind.BROWSER
    if any(system.startswith(one) for one in _COMPUTERS):
        return DeviceKind.COMPUTER
    return DeviceKind.OTHER


@dataclass(frozen=True, slots=True)
class PersonRow:
    """One who watches.

    Attributes:
        id: TorrentMate's number.
        server_account_id: The server's.
        plex_id: plex.tv's, if known.
        name: The name.
        circle: Who they are to the server.
    """

    id: int
    server_account_id: int
    plex_id: int | None
    name: str
    circle: Circle


@dataclass(frozen=True, slots=True)
class DeviceRow:
    """One device.

    Attributes:
        id: TorrentMate's number.
        machine_id: Plex's identifier; never leaves the server.
        name: Its name.
        platform: Its system.
        product: Its Plex application.
        version: The application's version.
        capabilities: The families of commands it announced.
        listed_at: When the server last listed it as controllable.
        seen_at: When it was last heard of.
        last_act: The last command taken.
        last_act_by: The account that gave it.
        last_act_at: When.
    """

    id: int
    machine_id: str
    name: str
    platform: str
    product: str
    version: str
    capabilities: tuple[str, ...]
    listed_at: float | None
    seen_at: float
    last_act: str | None
    last_act_by: str | None
    last_act_at: float | None

    @property
    def kind(self) -> DeviceKind:
        """What it is."""
        return device_kind(self.platform, self.product, self.name)


@dataclass(frozen=True, slots=True)
class ViewingRow:
    """One viewing, as the table holds it (the columns of ``viewing``)."""

    id: int
    person_id: int
    device_id: int | None
    source: str
    marked: bool
    kind: str
    provider: str | None
    provider_id: str | None
    title: str | None
    show_title: str | None
    season: int | None
    episode: int | None
    year: int | None
    rating_key: str | None
    show_key: str | None
    started_at: float | None
    ended_at: float | None
    watched_s: int | None
    duration_s: int | None
    last_position_s: int | None
    finished: bool
    at_home: bool | None
    delivery: str | None
    resolution_from: str | None
    resolution_to: str | None
    mean_kbps: int | None


@dataclass(frozen=True, slots=True)
class NowRow:
    """One playback now.

    Attributes:
        play_id: What the contract names.
        session_key: The server's number of it.
        session_id: What ending it needs; ``""`` when Plex gave none.
        state: ``playing``, ``paused`` or ``buffering``.
        position_ms: Where it was.
        position_at: When it was there.
        kbps: The rate sent.
        reason: Why it is converted.
        viewing: Its viewing.
    """

    play_id: str
    session_key: str
    session_id: str
    state: str
    position_ms: int
    position_at: float
    kbps: int | None
    reason: str | None
    viewing: ViewingRow


@dataclass(frozen=True, slots=True)
class ViewingQuery:
    """What is asked of the history.

    Attributes:
        people: Whose viewings; none of them answers nothing.
        kind: ``movie`` or ``episode``; ``None`` for both.
        device_id: One device alone.
        since: Ended after.
        until: Ended before.
        typed: Words of a title.
        limit: How many.
        offset: How many to skip.
    """

    people: frozenset[int]
    kind: str | None = None
    device_id: int | None = None
    since: float | None = None
    until: float | None = None
    typed: str | None = None
    limit: int = 50
    offset: int = 0
