"""The shows somebody follows that nothing has come of for two years, proposed to leave (the operator, 2027-01-02).

« Des séries qui n'auraient pas d'épisodes pendant trop longtemps… seraient aussi proposées à sortir du suivi. » A show
followed again by hand waits for its next season and stays (:mod:`personalscraper.app.tunnels.show_ending`): two years
on, its follower is ASKED, and nothing leaves by itself.

- TWO YEARS SINCE THE LATER of its last aired episode and the day THIS account followed it: a show three years silent,
  followed today, was just asked for.
- NOTHING ANNOUNCED, by the rule a show between two seasons leaves on
  (:func:`~personalscraper.app.acquisition.states.aired_when_resting`): an ended show is not asked about, and an episode
  or a season listed without a date is announced. None of its requests is open.
- TO EACH FOLLOWER ITS OWN: one that leaves or keeps the show answers for itself alone. Kept, it is not proposed again
  to that account until an episode airs after that.
- WHAT IS NOT KNOWN PROPOSES NOTHING: a catalogue never read, or not read lately.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Final

from personalscraper.acquire.domain import OPEN_WANTED_STATUSES
from personalscraper.app.acquisition.follow_repository import FollowRepository
from personalscraper.app.acquisition.model import FollowId, Scope, Via
from personalscraper.app.acquisition.states import aired_when_resting

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.domain import WantedKind
    from personalscraper.app.accounts.ids import AccountId
    from personalscraper.core.identity import MediaRef

__all__ = ["PROPOSED_AFTER", "LongWait", "LongWaits", "last_aired"]

#: How long a show is waited for before its follower is asked.
PROPOSED_AFTER: Final = timedelta(days=2 * 365)

#: How old a reading of the catalogue may be and still say that nothing is announced.
_BELIEVED_S: Final = 7 * 86_400

_ASK_KINDS: Final[tuple[WantedKind, ...]] = ("episode", "season")


@dataclass(frozen=True, slots=True)
class LongWait:
    """A followed show proposed to leave.

    Attributes:
        media_ref: The show.
        title: The follow's title.
        year: The follow's year, ``None`` when unknown.
        poster: The follow's poster, ``None`` when none is known.
        last_aired: The day of its last aired episode.
    """

    media_ref: MediaRef
    title: str
    year: int | None
    poster: str | None
    last_aired: date


def last_aired(store: AcquireStore, followed_id: int, today: date) -> date | None:
    """Say when a show's last episode aired, as far as its catalogue knows.

    Args:
        store: The open acquire store.
        followed_id: The follow.
        today: The reference date.

    Returns:
        The day; ``None`` when none has aired or nothing is known.
    """
    days = [one.air_date for one in store.catalogue.followed(followed_id, today=today).episodes]
    return max((day for day in days if day is not None and day <= today), default=None)


class LongWaits:
    """Reads the shows proposed to leave, account by account."""

    def __init__(
        self,
        open_store: Callable[[], AcquireStore],
        *,
        owner: Callable[[], AccountId],
        clock: Callable[[], float] = time.time,
        today: Callable[[], date] = date.today,
    ) -> None:
        """Hold how ``acquire.db`` is opened.

        Args:
            open_store: Opens it for one call; the store is closed after it.
            owner: The account a follow with no requester is the ask of.
            clock: The epoch clock.
            today: The reference date.
        """
        self._open_store = open_store
        self._owner = owner
        self._clock = clock
        self._today = today

    def of(self, account_id: AccountId) -> Sequence[LongWait]:
        """Read the shows proposed to an account.

        Args:
            account_id: The account.

        Returns:
            Its own follows that have waited too long, the longest wait first.
        """
        today, now, owner = self._today(), self._clock(), self._owner()
        found: list[LongWait] = []
        with closing(self._open_store()) as store:
            repository = FollowRepository(store)
            kept = store.long_waits.kept_by(str(account_id))
            for row in store.follow.list_all():
                if (
                    row.id is None
                    or row.kind != "show"
                    or row.scope != Scope.FOLLOW.value
                    or row.removed_at is not None
                ):
                    continue
                follow = repository.get_by_id(FollowId(row.id))
                asks = () if follow is None else follow.requesters_or_owner(owner)
                own = next((one for one in asks if one.account_id == account_id and one.via is Via.FOLLOW), None)
                # READ BEFORE ITS CATALOGUE, which costs its every episode: most follows are younger than that.
                if own is None or datetime.fromtimestamp(own.since).date() > today - PROPOSED_AFTER:
                    continue
                last = self._silent_since(store, row.id, today=today, now=now)
                if last is None:
                    continue
                answered, at = kept.get(row.id, (date.min, 0))
                if answered >= last and at >= own.since:
                    continue
                card = store.follow.card(row.id)
                found.append(
                    LongWait(row.media_ref, row.shown_title, row.year, None if card is None else card.poster_url, last)
                )
        return sorted(found, key=lambda one: (one.last_aired, one.title))

    @staticmethod
    def _silent_since(store: AcquireStore, followed_id: int, *, today: date, now: float) -> date | None:
        """The last air date of a show silent for too long, with nothing announced nor asked.

        Args:
            store: The open acquire store.
            followed_id: The follow.
            today: The reference date.
            now: The instant, epoch seconds.

        Returns:
            The day; ``None`` when the show is not one, or not known to be.
        """
        known = store.catalogue.followed(followed_id, today=today)
        if known.fetched_at is None or now - known.fetched_at > _BELIEVED_S:
            return None
        episodes = [(one.season, one.episode, one.air_date) for one in known.episodes]
        if aired_when_resting(known.status, episodes, known.undated_seasons, today) is None:
            return None
        last = max(day for _, _, day in episodes if day is not None)
        if last > today - PROPOSED_AFTER:
            return None
        asks = (row for kind in _ASK_KINDS for row in store.wanted.list_for_followed(followed_id, kind=kind))
        return None if any(row.status in OPEN_WANTED_STATUSES for row in asks) else last
