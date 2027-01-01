"""PlexRemote's settings (``playback.json5``): what is recorded and for how long."""

from pydantic import Field

from personalscraper.conf.models._base import _StrictModel


class PlaybackConfig(_StrictModel):
    """What TorrentMate hears of the playbacks on the Plex server.

    Attributes:
        record: Hear, record and import the viewings. ``False``: no listener runs.
        keep_days: How many days of viewings are kept; ``None`` keeps everything.
    """

    record: bool = True
    keep_days: int | None = Field(default=None, ge=1)
