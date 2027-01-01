"""Which Plex players this environment may command.

Development and preprod share the real Plex server: a trial there would act on a real television of the home. So a
sandbox commands only the devices ``playback.remote_devices`` lists (none by default); production commands every
device unless the list is written. :class:`~personalscraper.api.plex_remote.PlexRemote` is built with
:func:`may_command` and asks it before each request.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from personalscraper.conf.environment import Environment, current_environment

if TYPE_CHECKING:
    from personalscraper.conf.models.config import Config

__all__ = ["may_command"]


def may_command(config: Config, machine_id: str) -> bool:
    """Say whether a device may be commanded here.

    Args:
        config: The typed configuration (``playback.remote_devices``).
        machine_id: The device's Plex identifier.

    Returns:
        Whether it may.
    """
    if not machine_id:
        return False
    listed = config.playback.remote_devices
    if listed is None:
        return current_environment() is Environment.PROD
    return machine_id in listed
