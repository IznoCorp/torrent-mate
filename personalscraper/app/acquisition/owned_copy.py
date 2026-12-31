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
from dataclasses import dataclass
from typing import TYPE_CHECKING

from personalscraper.acquire.delete_authority import (
    SEED_DUTY_ELSEWHERE,
    SEED_DUTY_NONE,
    SEED_DUTY_UNKNOWN,
    SEED_DUTY_WAITS,
    DeleteAuthority,
    ReplacementSeedDuty,
)
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from pathlib import Path

    from personalscraper.acquire.domain import FollowedSeries
    from personalscraper.acquire.store import ConcreteAcquireStore
    from personalscraper.app.accounts.actor import Actor
    from personalscraper.app.acquisition.held_films import HeldFilm, HeldFilms
    from personalscraper.core.identity import MediaRef

log = get_logger("app.acquisition.owned_copy")

__all__ = ["OwnedCopy", "OwnedCopyReader", "combined_duty", "filing_authority"]

#: The duties from the gentlest to the gravest: a film held in several folders reads its gravest.
_GRAVITY: tuple[str, ...] = (SEED_DUTY_NONE, SEED_DUTY_ELSEWHERE, SEED_DUTY_UNKNOWN, SEED_DUTY_WAITS)


@dataclass(frozen=True)
class OwnedCopy:
    """The held copy of a film, as the replacement dialog reads it.

    Attributes:
        seed_duty: ``none``, ``seedsElsewhere``, ``waits`` or ``unknown``; ``None`` when the obligations
            cannot be read (the filing does not replace then).
        seed_owed_until: When the seeding owed is met, epoch seconds, when an instant is known.
        disk_readable: Every folder of the copy answers on its disk.
        replacing: The reader already asks a replacement of the film that is not ended: another's is joined.
        folders: The copy's media folders as the library names them: what the replacement replaces.
        quality: The frame size of its largest video file, ``None`` when its streams were never read.
    """

    seed_duty: str | None
    seed_owed_until: int | None
    disk_readable: bool
    replacing: bool
    folders: tuple[str, ...] = ()
    quality: str | None = None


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
        asks: Callable[[Actor, FollowedSeries, HeldFilm], bool],
    ) -> None:
        """Hold the seams; nothing is opened yet.

        Args:
            held: What the library holds of a film.
            authority: Opens the filing's delete authority for one read (its store and client), closed after it.
            open_store: Opens ``acquire.db`` for one read of the follows' replacement flag.
            asks: Whether an account is among those the replacement a follow carries is asked by.
        """
        self._held = held
        self._authority = authority
        self._open_store = open_store
        self._asks = asks

    def owned_copy(self, reader: Actor, ref: MediaRef) -> OwnedCopy | None:
        """The held copy of the film under *ref*.

        Args:
            reader: The account reading: it is told of its own ask, never of another's.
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
        return OwnedCopy(
            seed_duty=None if duty is None else duty.duty,
            seed_owed_until=None if duty is None else duty.owed_until,
            disk_readable=film.disk_readable,
            replacing=self._replacing(reader, ref, film),
            folders=film.names,
            quality=film.quality,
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

    def _replacing(self, reader: Actor, ref: MediaRef, film: HeldFilm) -> bool:
        """Whether a STANDING film follow under *ref* carries a replacement the reader asks, not ended.

        The server's own test for refusing a second ask (``FollowService.ask_replacement``): another
        account's replacement is joined, and a removed follow keeps its flag while its torrent is in
        flight, a new ask of it accepted, so the screen must not read « demandé » there.

        Args:
            reader: The account reading.
            ref: The film's provider ids.
            film: The copy held.

        Returns:
            True when one does; an unreadable store reads ``False`` (logged).
        """
        try:
            with closing(self._open_store()) as store:
                rows = store.follow.find_all_by_refs([(ref, "movie")])[0]
            return any(row.replace_owned and row.removed_at is None and self._asks(reader, row, film) for row in rows)
        except Exception as exc:  # noqa: BLE001 — the dialog then reads no replacement asked
            log.warning("app.acquisition.owned_copy.follows_unread", error=type(exc).__name__)
            return False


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
