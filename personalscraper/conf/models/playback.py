"""PlexRemote's settings (``playback.json5``): what is recorded, and what may be commanded."""

from pydantic import Field

from personalscraper.conf.models._base import _StrictModel


class PlaybackConfig(_StrictModel):
    """What TorrentMate hears of the playbacks on the Plex server, and what it may command.

    Attributes:
        record: Hear, record and import the viewings. ``False``: no listener runs.
        keep_days: How many days of viewings are kept; ``None`` keeps everything.
        remote: The remote's operations act (the operator, 2027-01-01). ``False`` hides everything of it.
        remote_devices: The Plex identifiers of the devices that may be commanded. ``None``: every one Plex
            announces, and none in development.
    """

    record: bool = True
    keep_days: int | None = Field(default=None, ge=1)
    remote: bool = True
    remote_devices: list[str] | None = None
