"""A film's release, as its metadata provider answers it (row 813).

A film followed before it is released had no date anywhere: its card read « cherché, rien trouvé » and
every pass searched the trackers for a film none can hold. The provider's by-id answer says both the
date and whether the film is released; they are read here, the same way by the follow (at the ask)
and by the detection (for the rows that never had them, and again while the film is ahead).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

__all__ = ["RELEASED_STATUS", "Awaited", "FilmRelease", "awaited_of", "film_release_of"]

#: The provider's status of a film that is out (TMDB ``status``). Any other named status (« Rumored »,
#: « Planned », « In Production », « Post Production », « Canceled ») is a film not released.
RELEASED_STATUS = "Released"


@dataclass(frozen=True)
class FilmRelease:
    """What a provider answered about a film's release.

    Attributes:
        release_date: The release date, ISO-8601 (``YYYY-MM-DD``); ``None`` when the provider names
            none or names one that is no date.
        unreleased: The provider names a status and it is not « Released ».
    """

    release_date: str | None
    unreleased: bool


def film_release_of(details: object) -> FilmRelease:
    """Read a film's release from a provider's by-id details.

    Read by ``getattr`` so a partial stand-in, or a provider that carries neither field, answers
    « no date, not known unreleased » rather than raising.

    Args:
        details: A :class:`~personalscraper.api.metadata._base.MediaDetails`, or any object exposing
            ``release_date`` and ``release_status``.

    Returns:
        The release; a date that does not parse is no date.
    """
    raw = getattr(details, "release_date", None)
    release_date: str | None = None
    if isinstance(raw, str) and raw.strip():
        try:
            release_date = date.fromisoformat(raw.strip()[:10]).isoformat()
        except ValueError:
            release_date = None
    status = getattr(details, "release_status", None)
    unreleased = isinstance(status, str) and bool(status.strip()) and status.strip() != RELEASED_STATUS
    return FilmRelease(release_date=release_date, unreleased=unreleased)


@dataclass(frozen=True)
class Awaited:
    """A film that is not out yet, as a screen says it.

    Attributes:
        release_date: The release date still ahead, ISO-8601 (« sortie prévue le … »); ``None`` when the
            provider announces the film and names no date (« annoncé, date inconnue »).
    """

    release_date: str | None


def awaited_of(release_date: str | None, unreleased: bool, today: date) -> Awaited | None:
    """Tell whether a film is still awaited, from what was kept of the provider's answer.

    A date ahead is awaited until its day. With no date, the film is awaited only when the provider says
    it is not released: an old film whose date the provider never had is not « announced ». A date that
    is today or past is a film that is out, whatever status the provider still names.

    Args:
        release_date: The release date kept, ISO-8601, or ``None``.
        unreleased: Whether the provider says the film is not released yet.
        today: The reference day.

    Returns:
        What to say of the wait, or ``None`` when the film is not awaited (or nothing is known).
    """
    if release_date is None:
        return Awaited(None) if unreleased else None
    try:
        ahead = date.fromisoformat(release_date) > today
    except ValueError:
        return None
    return Awaited(release_date) if ahead else None
