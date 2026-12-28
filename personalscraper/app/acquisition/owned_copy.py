"""The copy the library holds of a film a search result names, as the replacement dialog reads it.

``SearchResult.ownedCopy``: what filing a replacement over the held copy will do to its torrent's seeding,
whether its disk answers, and whether a replacement is already asked. The seeding answer is
:meth:`~personalscraper.acquire.delete_authority.DeleteAuthority.replacement_seed_duty`'s, the very
functions the filing calls (the permit, then what the filing would break), never a second
judgement here.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, ExitStack, closing, contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from personalscraper.acquire.delete_authority import (
    SEED_DUTY_ELSEWHERE,
    SEED_DUTY_NONE,
    SEED_DUTY_UNKNOWN,
    SEED_DUTY_WAITS,
    DeleteAuthority,
    ReplacementSeedDuty,
)
from personalscraper.acquire.desired import ProfileOverride, QualityProfile, held_copy_of, quality_profile_from_json
from personalscraper.acquire.domain import OPEN_WANTED_STATUSES
from personalscraper.app.acquisition.model import QualityFloor
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from pathlib import Path

    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.domain import FollowedSeries, WantedItem
    from personalscraper.acquire.store import ConcreteAcquireStore
    from personalscraper.app.acquisition.held_films import HeldFilms
    from personalscraper.core.identity import MediaRef

log = get_logger("app.acquisition.owned_copy")

__all__ = ["OwnedCopy", "OwnedCopyReader", "ProfileInForce", "combined_duty", "filing_authority", "to_confirm_again"]

#: The duties from the gentlest to the gravest: a film held in several folders reads its gravest.
_GRAVITY: tuple[str, ...] = (SEED_DUTY_NONE, SEED_DUTY_ELSEWHERE, SEED_DUTY_UNKNOWN, SEED_DUTY_WAITS)


@dataclass(frozen=True)
class ProfileInForce:
    """The quality profile a film is searched under, as a replacement's confirmation shows it, then sends it back.

    THE CONFIRMATION FIXES THE WHOLE OF IT for the replacement: what is confirmed is what was shown.

    Attributes:
        floor: The resolution floor in force, ``None`` for none.
        subtitles_accepted: Whether a release subtitled in French is taken as well.
        override: What the film changes in the profile for itself.
    """

    floor: QualityFloor | None = None
    subtitles_accepted: bool = False
    override: ProfileOverride = field(default_factory=ProfileOverride)

    @classmethod
    def of(cls, profile: QualityProfile) -> ProfileInForce:
        """Read it from the engine's profile.

        Args:
            profile: The profile a follow stores, or the one a replacement was confirmed under.

        Returns:
            The profile; a floor no requester can set reads none, as the follow's own page reads it.
        """
        floor = profile.min_resolution
        return cls(
            floor=QualityFloor(int(floor)) if floor is not None and int(floor) in list(QualityFloor) else None,
            subtitles_accepted="VOSTFR" in profile.required_audio,
            override=profile.override,
        )


@dataclass(frozen=True)
class OwnedCopy:
    """The held copy of a film, as the replacement dialog reads it.

    Attributes:
        seed_duty: ``none``, ``seedsElsewhere``, ``waits`` or ``unknown``; ``None`` when the obligations
            cannot be read (the filing does not replace then).
        seed_owed_until: When the seeding owed is met, epoch seconds, when an instant is known.
        disk_readable: Every folder of the copy answers on its disk.
        replacing: A replacement of the film is already asked and not ended.
        folders: The copy's media folders as the library names them: what the replacement replaces.
        quality: The frame size of its largest video file, ``None`` when its streams were never read.
        profile: The profile the film's replacement is fixed under once confirmed: its follow's, whoever chose it,
            the plain one when no follow stands, ``None`` when the follows cannot be read.
        confirmable: The replacement asked may be confirmed again (:func:`to_confirm_again`): a second ask is taken.
    """

    seed_duty: str | None
    seed_owed_until: int | None
    disk_readable: bool
    replacing: bool
    folders: tuple[str, ...] = ()
    quality: str | None = None
    profile: ProfileInForce | None = field(default_factory=ProfileInForce)
    confirmable: bool = False


def to_confirm_again(store: AcquireStore, row: FollowedSeries) -> WantedItem | None:
    """The request of a standing replacement whose film's profile is no longer the one it was confirmed under.

    The replacement goes on within what was confirmed; the person who may delete from the library may confirm it
    again under the profile in force now. A release already taken is past confirming.

    Args:
        store: The open acquire store.
        row: The film's follow.

    Returns:
        The request; ``None`` when nothing is left to confirm.
    """
    if row.id is None or row.kind != "movie" or not row.replace_owned or row.removed_at is not None:
        return None
    want = store.wanted.find(
        followed_id=row.id, kind="movie", season=None, episode=None, statuses=tuple(sorted(OPEN_WANTED_STATUSES))
    )
    held = None if want is None or want.grabbed_hash else held_copy_of(want.criteria_json)
    if held is None or quality_profile_from_json(row.quality_profile_json) == held.confirmed:
        return None
    return want


def combined_duty(duties: list[ReplacementSeedDuty | None]) -> ReplacementSeedDuty | None:
    """The duty of a film held in several folders: the gravest, an unreadable one first.

    Args:
        duties: Each folder's duty.

    Returns:
        ``None`` when any folder's obligations cannot be read; else the gravest duty, owed until the latest
        instant named.
    """
    if any(duty is None for duty in duties):
        return None
    known = [duty for duty in duties if duty is not None]
    gravest = max((duty.duty for duty in known), key=_GRAVITY.index, default=SEED_DUTY_NONE)
    instants = [duty.owed_until for duty in known if duty.owed_until is not None]
    return ReplacementSeedDuty(gravest, max(instants) if instants else None)


class OwnedCopyReader:
    """Reads the held copy of a film: the library's folders, the filing's seeding answer, the follow's flag."""

    def __init__(
        self,
        *,
        held: HeldFilms,
        authority: Callable[[], AbstractContextManager[DeleteAuthority]],
        open_store: Callable[[], ConcreteAcquireStore],
    ) -> None:
        """Hold the seams; nothing is opened yet.

        Args:
            held: What the library holds of a film.
            authority: Opens the filing's delete authority for one read (its store and client), closed after it.
            open_store: Opens ``acquire.db`` for one read of the follows' replacement flag.
        """
        self._held = held
        self._authority = authority
        self._open_store = open_store

    def owned_copy(self, ref: MediaRef) -> OwnedCopy | None:
        """The held copy of the film under *ref*.

        Args:
            ref: The film's provider ids.

        Returns:
            The copy; ``None`` when the library holds no live file of it.

        Raises:
            AppUnavailable: ``library.unavailable`` when ``library.db`` cannot be read.
        """
        film = self._held.held(ref)
        if film is None:
            return None
        duty = self._duty(film.folders)
        replacing, confirmable, profile = self._follow(ref)
        return OwnedCopy(
            seed_duty=None if duty is None else duty.duty,
            seed_owed_until=None if duty is None else duty.owed_until,
            disk_readable=film.disk_readable,
            replacing=replacing,
            folders=film.names,
            quality=film.quality,
            profile=profile,
            confirmable=confirmable,
        )

    def _duty(self, folders: tuple[Path, ...]) -> ReplacementSeedDuty | None:
        """The filing's seeding answer over every folder of the copy.

        Args:
            folders: The copy's folders.

        Returns:
            Their combined duty; ``None`` when no folder is known or the obligations cannot be read.
        """
        if not folders:
            return None
        try:
            with self._authority() as authority:
                return combined_duty([authority.replacement_seed_duty(folder) for folder in folders])
        except Exception as exc:  # noqa: BLE001 — a read the authority could not open is an unread one
            log.warning("app.acquisition.owned_copy.unread", error=type(exc).__name__)
            return None

    def _follow(self, ref: MediaRef) -> tuple[bool, bool, ProfileInForce | None]:
        """What the STANDING film follow under *ref* says of a replacement.

        The server's own test for refusing a second ask (``FollowService.ask_replacement``): a removed
        follow keeps its flag while its torrent is in flight, and a new ask of it is accepted, so the
        screen must not read « demandé » there.

        Args:
            ref: The film's provider ids.

        Returns:
            Whether a replacement is asked and not ended; whether it may be confirmed again; the profile in
            force, whoever chose it. An unreadable store reads no replacement and ``None`` (logged).
        """
        try:
            with closing(self._open_store()) as store:
                rows = [row for row in store.follow.find_all_by_refs([(ref, "movie")])[0] if row.removed_at is None]
                return (
                    any(row.replace_owned for row in rows),
                    any(to_confirm_again(store, row) is not None for row in rows),
                    next(
                        (ProfileInForce.of(quality_profile_from_json(row.quality_profile_json)) for row in rows),
                        ProfileInForce(),
                    ),
                )
        except Exception as exc:  # noqa: BLE001 — the dialog then reads no replacement asked
            log.warning("app.acquisition.owned_copy.follows_unread", error=type(exc).__name__)
            return False, False, None


@contextmanager
def filing_authority(
    open_store: Callable[[], ConcreteAcquireStore],
    borrow_client: Callable[[], AbstractContextManager[object | None]],
    build: Callable[[ConcreteAcquireStore, object | None], DeleteAuthority],
) -> Iterator[DeleteAuthority]:
    """Open the filing's delete authority for one read: its store, the client borrowed for the read.

    A client that cannot be borrowed is no client: the authority then answers ``unknown``, as the filing
    waits then.

    Args:
        open_store: Opens ``acquire.db``.
        borrow_client: Borrows the process's download client (``None`` when none is configured).
        build: Builds the authority over the store and the client, as the pipeline's factory does.

    Yields:
        The authority.
    """
    with closing(open_store()) as store, ExitStack() as stack:
        client: object | None
        try:
            client = stack.enter_context(borrow_client())
        except Exception as exc:  # noqa: BLE001 — no client: where the torrents seed from is unknown
            log.warning("app.acquisition.owned_copy.client_unborrowed", error=type(exc).__name__)
            client = None
        yield build(store, client)
