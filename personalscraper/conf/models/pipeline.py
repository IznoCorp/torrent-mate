"""Pipeline configuration models: the tunnels (K4b, DESIGN § 2.3).

A tunnel carries one release from its completion to its Plex match. The key is inert until the
supervisor's TUNNEL lane reads it: with ``enabled`` false (the default) the batch path runs as
before.
"""

from pydantic import Field

from personalscraper.conf.models._base import _StrictModel


class TunnelsConfig(_StrictModel):
    """The tunnels: whether they run, and how many at once.

    Attributes:
        enabled: Tunnels replace the batch run. Off by default: production keeps the batch path.
        max_parallel: How many tunnels run at once; the others wait their turn. At least one;
            default 2 (orchestrator ruling O-8 A, the machine's load rules).
        settle_s: How long a completed release stays still before its tunnel starts. ``None``
            reads ``watch.debounce_s``.
    """

    enabled: bool = False
    max_parallel: int = Field(default=2, ge=1)
    settle_s: int | None = Field(default=None, ge=1)


class PipelineConfig(_StrictModel):
    """The ``pipeline`` file.

    Attributes:
        tunnels: The tunnels' switch and bound.
    """

    tunnels: TunnelsConfig = Field(default_factory=TunnelsConfig)
