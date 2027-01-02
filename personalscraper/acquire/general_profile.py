"""The application's general quality profile, which each acquisition starts from and may change for itself.

Ruled on 2026-08-30 (« une surcharge propre à l'acquisition, jamais l'édition du profil lui-même ») and on 2027-01-02:
one profile for the whole application, set in the settings, and a follow changes it for that follow alone.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from personalscraper.acquire.desired import (
    OVERRIDE_CODECS,
    OVERRIDE_SOURCES,
    ProfileOverride,
    QualityProfile,
    Resolution,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from personalscraper.conf.models.acquire import AcquireConfig

__all__ = ["general_profile"]


def _kept(accepted: Sequence[str], offered: Sequence[str]) -> frozenset[str]:
    """What a list of the configuration keeps to.

    Args:
        accepted: The values accepted.
        offered: Every value there is.

    Returns:
        Them; nothing when all are accepted, since nothing is then refused.
    """
    return frozenset() if set(offered) <= set(accepted) else frozenset(accepted)


def general_profile(config: AcquireConfig) -> QualityProfile:
    """Read the general profile out of the configuration.

    The accepted audio is not in it: the filters read ``acquire.accepted_audio`` themselves, for a profile that names
    none.

    Args:
        config: The acquisition's configuration.

    Returns:
        Its minimum resolution, the sources and codecs it keeps, and those it puts first.
    """
    floor = None if config.min_resolution == "any" else Resolution.from_token(config.min_resolution)
    first = {"source": config.preferred_source, "codec": config.preferred_codec}
    return QualityProfile(
        min_resolution=floor,
        override=ProfileOverride(
            sources=_kept(config.accepted_sources, OVERRIDE_SOURCES),
            codecs=_kept(config.accepted_codecs, OVERRIDE_CODECS),
            prefers={name: value for name, value in first.items() if value != "ranking"},
        ),
    )
