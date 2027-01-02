"""What a device can do: what it announces and nothing else, less what it refused.

Each ability stands alone: one not announced, or refused by this version of the application, removes its button and
nothing else. What a device announces and what it answers are logged, without a title or a person's name, so that
what was written from documentation can be corrected from what real devices say.
"""

from __future__ import annotations

from typing import Final

from personalscraper.api.plex_playback import PlexPlayer
from personalscraper.api.plex_remote import PlexTimeline, Sent
from personalscraper.app.playback.events import RemoteMoved
from personalscraper.app.playback.model import DeviceRow
from personalscraper.app.remote.families import family_of
from personalscraper.app.remote.model import Verb
from personalscraper.core.event_bus import EventBus
from personalscraper.logger import get_logger

__all__ = ["QUEUE_CHANGE", "Abilities"]

log = get_logger("app.remote")

#: The controls a device announces → the verbs they let a person use. Next, previous and jump are not here: they
#: are offered by what the server can do.
_CONTROLS: Final = (
    ("playPause", Verb.PLAY),
    ("playPause", Verb.PAUSE),
    ("stop", Verb.STOP),
    ("seekTo", Verb.SEEK),
    ("audioStream", Verb.AUDIO),
    ("subtitleStream", Verb.SUBTITLES),
    ("volume", Verb.VOLUME),
)
#: The abilities a refusal withdraws: those an application may announce and ignore.
_DOUBTFUL: Final = frozenset({"audioStream", "subtitleStream"})
#: The command that has a device read its queue again.
QUEUE_CHANGE: Final = "refreshPlayQueue"


class Abilities:
    """Keeps what each application refused, for as long as the process lives."""

    def __init__(self, bus: EventBus) -> None:
        """Keep where a change is said.

        Args:
            bus: The event bus.
        """
        self._bus = bus
        # (device, application version, ability)
        self._refused: set[tuple[str, str, str]] = set()
        self._announced: set[tuple[object, ...]] = set()

    def controls(self, row: DeviceRow, line: PlexTimeline) -> tuple[Verb, ...]:
        """Say which of a device's own controls are offered.

        Args:
            row: The device.
            line: What it says.

        Returns:
            The verbs.
        """
        withheld = family_of(row.platform).withheld
        return tuple(
            verb
            for control, verb in _CONTROLS
            if control in line.controllable and control not in withheld and self._kept(row, control)
        )

    def editable(self, row: DeviceRow, player: PlexPlayer) -> bool:
        """Say whether a change of the queue is followed by a device.

        Args:
            row: The device.
            player: It, as listed.

        Returns:
            Whether it announces play queues and has not refused to read one again.
        """
        return "playqueues" in player.capabilities and self._kept(row, QUEUE_CHANGE)

    def answered(self, row: DeviceRow, command: str, sent: Sent, *, verb: Verb | None = None) -> None:
        """Log what a device's application did with a command, and withdraw an ability it refused.

        Args:
            row: The device.
            command: The command.
            sent: What became of it.
            verb: The verb it served, when one.
        """
        log.info(
            "remote.command_answer",
            device=row.id,
            command=command,
            answer=sent.value,
            platform=row.platform,
            product=row.product,
            version=row.version,
        )
        if sent is not Sent.REFUSED:
            return
        ability = QUEUE_CHANGE if command == QUEUE_CHANGE else None
        for control, one in _CONTROLS:
            if one is verb and control in _DOUBTFUL:
                ability = control
        if ability is not None:
            self._refused.add((row.machine_id, row.version, ability))
            log.warning("remote.ability_withdrawn", device=row.id, control=ability, version=row.version)
            self._bus.emit(RemoteMoved())

    def observe(self, row: DeviceRow, player: PlexPlayer, line: PlexTimeline) -> None:
        """Log once what a device announces.

        Args:
            row: The device.
            player: It, as listed.
            line: What it says.
        """
        seen = (row.id, row.version, player.capabilities, line.controllable, line.attributes)
        if seen not in self._announced:
            self._announced.add(seen)
            log.info(
                "remote.device_abilities",
                device=row.id,
                platform=row.platform,
                product=row.product,
                version=row.version,
                capabilities=sorted(player.capabilities),
                controllable=sorted(line.controllable),
                timeline=list(line.attributes),
            )

    def _kept(self, row: DeviceRow, control: str) -> bool:
        """Say whether an ability was not refused by this application.

        Args:
            row: The device.
            control: The ability.

        Returns:
            That.
        """
        return (row.machine_id, row.version, control) not in self._refused
