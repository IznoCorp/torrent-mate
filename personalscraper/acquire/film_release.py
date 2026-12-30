"""A film's release, as its metadata provider answers it (row 813).

A film followed before it is released had no date anywhere: its card read « cherché, rien trouvé » and
every pass searched the trackers for a film none can hold. The provider's by-id answer says both the
date and whether the film is released; they are read here, the same way by the follow (at the ask)
and by the detection (for the rows that never had them, and again while the film is ahead).
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.domain import FollowCard, FollowedSeries, WantedItem

__all__ = [
    "RELEASED_STATUS",
    "SEARCH_LEAD_DAYS",
    "Awaited",
    "FilmRelease",
    "awaited_of",
    "followed_film_awaited",
    "film_release_of",
    "followed_film_can_exist",
    "followed_film_released_at",
    "other_film_taken",
    "release_can_exist",
    "released_at",
]

#: The provider's status of a film that is out (TMDB ``status``). Any other named status (« Rumored »,
#: « Planned », « In Production », « Post Production », « Canceled ») is a film not released.
RELEASED_STATUS = "Released"

#: How many days before a film's date a person's own search still runs: the date kept is one country's, and a
#: release can come out of another a little earlier. Further ahead no true release exists, and what a tracker
#: answers to its title is another film (« Avatar 5 », announced for 2031, took « Avatar » of 2009).
SEARCH_LEAD_DAYS = 30


@dataclass(frozen=True)
class FilmRelease:
    """What a provider answered about a film's release.

    Attributes:
        release_date: The release date, ISO-8601 (``YYYY-MM-DD``); ``None`` when the provider names
            none or names one that is no date.
        unreleased: The provider's status is not « Released », or it dates the film and names no status.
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
        The release; a date that does not parse is no date. With no status named, a dated film is said not
        released: its date alone tells, once past, that it is out (:func:`awaited_of`).
    """
    raw = getattr(details, "release_date", None)
    release_date: str | None = None
    if isinstance(raw, str) and raw.strip():
        try:
            release_date = date.fromisoformat(raw.strip()[:10]).isoformat()
        except ValueError:
            release_date = None
    status = getattr(details, "release_status", None)
    named = status.strip() if isinstance(status, str) else ""
    unreleased = named != RELEASED_STATUS if named else release_date is not None
    return FilmRelease(release_date=release_date, unreleased=unreleased)


@dataclass(frozen=True)
class Awaited:
    """A film that is not out yet, as a screen says it.

    Attributes:
        release_date: The release date still ahead, ISO-8601 (« sortie prévue le … »); ``None`` when the
            provider announces the film and names no date (« annoncé, date inconnue »).
        read: Whether the provider was asked yet: a film awaited by its year alone has a date nobody read.
    """

    release_date: str | None
    read: bool = True


def awaited_of(release_date: str | None, unreleased: bool, today: date, year: int | None = None) -> Awaited | None:
    """Tell whether a film is still awaited, from what was kept of the provider's answer.

    A FILM THE PROVIDER SAYS RELEASED IS OUT, whatever its date: TMDB's is the primary one, which can be a
    cinema's still ahead of a film already on sale or broadcast in another country. Of a film not said released, a
    date ahead is awaited until its day, and one with no date is awaited too; an old film whose date the
    provider never had is not « announced ». A date that is today or past is a film that is out, whatever
    status the provider still names. A film whose release was never read is judged by its year, as the search
    pass judges it (:func:`release_can_exist`): a year ahead is awaited, its date not known.

    Args:
        release_date: The release date kept, ISO-8601, or ``None``.
        unreleased: Whether the provider says the film is not released yet.
        today: The reference day.
        year: The film's year, or ``None``.

    Returns:
        What to say of the wait, or ``None`` when the film is not awaited (or nothing is known).
    """
    if not unreleased:
        return Awaited(None) if release_date is None and year is not None and year > today.year else None
    if release_date is None:
        return Awaited(None)
    try:
        ahead = date.fromisoformat(release_date) > today
    except ValueError:
        return None
    return Awaited(release_date) if ahead else None


def followed_film_awaited(follow: FollowedSeries | None, card: FollowCard | None, today: date) -> Awaited | None:
    """Tell whether a follow's film is still awaited, from what its row keeps (:func:`awaited_of`).

    Args:
        follow: The follow.
        card: Its card, which keeps the release read.
        today: The reference day.

    Returns:
        What to say of the wait; ``None`` for a show, for a film that is out or of which nothing is known, and for one
        the library holds and is asked to replace.
    """
    if follow is None or follow.kind != "movie" or follow.replace_owned:
        return None
    if card is None:
        awaited = awaited_of(None, False, today, follow.year)
    else:
        awaited = awaited_of(card.release_date, card.unreleased, today, follow.year)
    if awaited is None or (card is not None and card.release_read_at is not None):
        return awaited
    return replace(awaited, read=False)


def other_film_taken(release_name: str | None, follow: FollowedSeries | None, card: FollowCard | None) -> str | None:
    """Name the film a taken release states when it is not the one its follow asked for.

    Args:
        release_name: The name of the release taken, ``None`` when it is not known.
        follow: The film's follow.
        card: The follow's card, whose release date gives the year a follow without one lacks.

    Returns:
        What was taken instead (« Avatar (2009) »); ``None`` when the name contradicts nothing.
    """
    from personalscraper.acquire._filters import other_film_named  # noqa: PLC0415 — the matcher, read for a grab only

    if not release_name or follow is None or follow.kind != "movie":
        return None
    dated = card.release_date if card is not None else None
    year = follow.year or (int(dated[:4]) if dated is not None and dated[:4].isdigit() else None)
    return other_film_named(release_name, (follow.title, follow.original_title), year)


def release_can_exist(
    release_date: str | None, unreleased: bool, year: int | None, today: date, *, lead_days: int = 0
) -> bool:
    """Tell whether a tracker can hold a release of a film yet, from what is known of its release.

    A film announced with no date is not out. A film whose release was never read is judged by its year: a
    later year than this one is not out either. Nothing known refuses nothing.

    Args:
        release_date: The release date kept, ISO-8601, or ``None``.
        unreleased: Whether the provider says the film is not released yet.
        year: The film's year, or ``None``.
        today: The reference day.
        lead_days: How many days before the date a release is accepted to exist (:data:`SEARCH_LEAD_DAYS` for a
            person's own search, none for a scheduled one).

    Returns:
        ``False`` when the film is not out, the lead aside.
    """
    awaited = awaited_of(release_date, unreleased, today)
    if awaited is None:
        return release_date is not None or year is None or year <= (today + timedelta(days=lead_days)).year
    if awaited.release_date is None:
        return False
    return date.fromisoformat(awaited.release_date) <= today + timedelta(days=lead_days)


def released_at(card: FollowCard | None) -> int | None:
    """Read the instant of a film's release from its follow's card: the day's first, in local time.

    The date kept is often a cinema's: the copies come out in the months after it.

    Args:
        card: The follow's card.

    Returns:
        Unix epoch seconds; ``None`` when no date is kept, a show's case too.
    """
    kept = card.release_date if card is not None else None
    if not isinstance(kept, str):
        return None
    try:
        return int(datetime.combine(date.fromisoformat(kept), time.min).timestamp())
    except ValueError:
        return None


def followed_film_released_at(store: AcquireStore, item: WantedItem) -> int | None:
    """Read the release of the film a wanted row asks for (:func:`released_at`).

    Args:
        store: The acquire store.
        item: The row.

    Returns:
        Unix epoch seconds; ``None`` for an episode or a season, and for a film with no date kept.
    """
    return released_at(store.follow.card(item.followed_id)) if item.kind == "movie" else None


def followed_film_can_exist(store: AcquireStore, followed_id: int, today: date, *, lead_days: int = 0) -> bool:
    """Tell whether a release of a followed film can exist yet, from its row (:func:`release_can_exist`).

    A film the library holds and is asked to replace has had one already, whatever date its provider names.

    Args:
        store: The acquire store.
        followed_id: The film's follow.
        today: The reference day.
        lead_days: How many days before its date a release is accepted to exist.

    Returns:
        ``False`` when the film is not out; ``True`` when it is, or when nothing is known of it.
    """
    card = store.follow.card(followed_id)
    row = store.follow.get(followed_id)
    if row is not None and row.replace_owned:
        return True
    return release_can_exist(
        card.release_date if card is not None else None,
        card.unreleased if card is not None else False,
        row.year if row is not None else None,
        today,
        lead_days=lead_days,
    )
