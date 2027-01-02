"""Which Plex players this environment may command.

Every player Plex announces, in production as on the preprod, unless ``playback.remote_devices`` narrows them.
Development shares the real Plex server and is where automated trials run: it commands the listed devices alone, none
by default, so that a trial never acts on a real television. :class:`~personalscraper.api.plex_remote.PlexRemote` is
built with :func:`may_command` and asks it before each request.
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
        return current_environment() is not Environment.DEV
    return machine_id in listed
