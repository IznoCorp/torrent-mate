"""The coded refusals of the staged media's and the journeys' verbs, one table for whoever runs them.

The domain raises its own errors; a route, and the act a queued request runs once its turn comes, answer each
under the code that says it (product-intent § 14.3, NE-DOIT-PAS-3).
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Final

from personalscraper.app.errors import (
    AppBadRequest,
    AppConflict,
    AppForbidden,
    AppInternalError,
    AppNotFound,
    AppRefusal,
    AppUnavailable,
    RefusalCode,
)
from personalscraper.app.tunnels.model import IllegalMove, MediumFiled
from personalscraper.app.tunnels.quarantine import QuarantineUnreadable
from personalscraper.app.tunnels.service import (
    AudioNotAwaited,
    ClosureNotDue,
    JourneyEnded,
    JourneyFiled,
    JourneyNotFiled,
    JourneyRunning,
    NotAtPlexMatch,
    NothingToConfirm,
    PlexMatchChanged,
    TunnelNotFound,
    YearNotAwaited,
)
from personalscraper.app.tunnels.staging import (
    InTunnel,
    KindRequired,
    LibraryUnavailable,
    NotEnqueueable,
    NotInTunnel,
    NotReclassified,
    OutsideSandbox,
    PlaceTaken,
    StagedFolderGone,
    StagedFolderUnread,
    StagedMediumChanged,
    StagedMediumNotFound,
    StagingMoveFailed,
    UnknownDestination,
)
from personalscraper.logger import get_logger

log = get_logger("app.tunnels.refusals")

#: Each domain refusal of the staged verbs, in the order they are matched (a subclass before its base),
#: and the refusal answering it: ``NotEnqueueable`` and the two ``StagedFolder…`` are ``StagedMediumNotFound``;
#: ``InTunnel`` and ``MediumFiled`` are ``IllegalMove`` that are not a lock (row 119).
_STAGED_REFUSALS: Final[tuple[tuple[type[Exception], Callable[[], AppRefusal]], ...]] = (
    (
        NotEnqueueable,
        lambda: AppConflict(
            "The staged medium is not one a decision resolves.", code=RefusalCode.STAGING_NOT_ENQUEUEABLE
        ),
    ),
    (StagedFolderGone, lambda: AppNotFound("The folder left the staging.", code=RefusalCode.STAGING_FOLDER_GONE)),
    (StagedFolderUnread, lambda: AppUnavailable("The staging cannot be read.", code=RefusalCode.STAGING_UNREADABLE)),
    (StagedMediumNotFound, lambda: AppNotFound("No staged folder has this id.", code=RefusalCode.MEDIA_NOT_FOUND)),
    (
        NotInTunnel,
        lambda: AppConflict("No tunnel carries the staged medium.", code=RefusalCode.STAGING_NOT_IN_TUNNEL),
    ),
    (
        NotReclassified,
        lambda: AppConflict("The staged medium was never reclassified.", code=RefusalCode.STAGING_NOT_RECLASSIFIED),
    ),
    (PlaceTaken, lambda: AppConflict("A folder of that name holds the place.", code=RefusalCode.STAGING_PLACE_TAKEN)),
    (
        StagedMediumChanged,
        lambda: AppConflict("The medium changed since it was shown.", code=RefusalCode.LIBRARY_FOLDERS_CHANGED),
    ),
    (
        InTunnel,
        lambda: AppConflict("A tunnel on its way carries the staged medium.", code=RefusalCode.STAGING_IN_TUNNEL),
    ),
    (
        MediumFiled,
        lambda: AppConflict("The tunnel's medium is filed: it left the staging.", code=RefusalCode.TUNNEL_MEDIUM_FILED),
    ),
    (
        IllegalMove,
        lambda: AppConflict("The tunnel carrying the staged medium runs.", code=RefusalCode.LIBRARY_LOCKED),
    ),
    (
        UnknownDestination,
        lambda: AppBadRequest(
            "Unknown destination.", code=RefusalCode.REQUEST_INVALID, params={"fields": ["destination"]}
        ),
    ),
    (
        KindRequired,
        lambda: AppBadRequest(
            "An unsorted item needs its kind.", code=RefusalCode.REQUEST_INVALID, params={"fields": ["mediaKind"]}
        ),
    ),
    (
        OutsideSandbox,
        lambda: AppForbidden(
            "The sandbox forbids a write outside its roots.", code=RefusalCode.INSTANCE_FORBIDDEN_WRITE
        ),
    ),
    (
        LibraryUnavailable,
        lambda: AppUnavailable("The library cannot be read or written.", code=RefusalCode.LIBRARY_UNAVAILABLE),
    ),
    (
        QuarantineUnreadable,
        lambda: AppUnavailable("The quarantine cannot be read.", code=RefusalCode.STAGING_QUARANTINE_UNREADABLE),
    ),
    (
        StagingMoveFailed,
        lambda: AppInternalError("The staged folder could not be moved.", code=RefusalCode.INTERNAL),
    ),
)


@contextmanager
def staged_answers() -> Iterator[None]:
    """Answer a staged verb's domain refusal under the code that says it (:data:`_STAGED_REFUSALS`).

    Yields:
        Nothing; the verb runs inside.

    Raises:
        AppNotFound: ``media.not_found``, no staged folder has the ``mediaId``.
        AppConflict: ``staging.not_enqueueable``, ``staging.not_in_tunnel``,
            ``staging.not_reclassified``, ``staging.place_taken``, ``staging.in_tunnel`` under a
            tunnel that does not run, ``tunnel.medium_filed`` for a move a tunnel refuses because its
            medium is filed, or ``library.locked`` while the tunnel carrying the folder runs.
        AppBadRequest: ``request.invalid`` naming ``destination`` or ``mediaKind``.
        AppForbidden: ``instance.forbidden_write``, a sandbox path outside its roots.
        AppUnavailable: ``library.unavailable``, the library or its deletion journal does not answer.
        AppUnavailable: ``staging.quarantine_unreadable``, what the quarantine holds is not known.
        AppInternalError: ``internal``, the move or the removal failed on the disk.
    """
    try:
        yield
    except tuple(kind for kind, _ in _STAGED_REFUSALS) as exc:
        if isinstance(exc, StagingMoveFailed):
            log.error("app.tunnels.staging.move_failed", error=str(exc))
        refusal = next(answer for kind, answer in _STAGED_REFUSALS if isinstance(exc, kind))
        raise refusal() from exc


def unknown_journey() -> AppRefusal:
    """The refusal of a journey no tunnel has, or one the reader may not see.

    Returns:
        400 ``request.invalid`` naming ``journeyId``.
    """
    return AppBadRequest("No journey has this id.", code=RefusalCode.REQUEST_INVALID, params={"fields": ["journeyId"]})


#: Each domain refusal of the journey verbs, and the refusal answering it.
_JOURNEY_REFUSALS: Final[tuple[tuple[type[Exception], Callable[[], AppRefusal]], ...]] = (
    (TunnelNotFound, unknown_journey),
    (JourneyEnded, lambda: AppConflict("This journey has ended.", code=RefusalCode.JOURNEY_ENDED)),
    (JourneyFiled, lambda: AppConflict("This journey's medium is filed.", code=RefusalCode.JOURNEY_FILED)),
    (NotAtPlexMatch, lambda: AppConflict("This journey waits on no Plex match.", code=RefusalCode.JOURNEY_NOT_AT_PLEX)),
    (
        PlexMatchChanged,
        lambda: AppConflict(
            "Plex shows another match than the one judged.", code=RefusalCode.JOURNEY_PLEX_MATCH_CHANGED
        ),
    ),
    (
        NothingToConfirm,
        lambda: AppConflict("Plex showed no item to confirm.", code=RefusalCode.JOURNEY_NOTHING_TO_CONFIRM),
    ),
    (ClosureNotDue, lambda: AppConflict("This journey is not closed.", code=RefusalCode.JOURNEY_NOT_CLOSED)),
    (JourneyRunning, lambda: AppConflict("This journey is running.", code=RefusalCode.JOURNEY_RUNNING)),
    (
        YearNotAwaited,
        lambda: AppConflict("This journey waits on no year.", code=RefusalCode.JOURNEY_YEAR_NOT_AWAITED),
    ),
    (
        AudioNotAwaited,
        lambda: AppConflict("This journey asks nothing about its audio.", code=RefusalCode.JOURNEY_AUDIO_NOT_AWAITED),
    ),
    (JourneyNotFiled, lambda: AppConflict("This journey's medium is not filed.", code=RefusalCode.JOURNEY_NOT_FILED)),
)


@contextmanager
def journey_answers() -> Iterator[None]:
    """Answer a journey verb's domain refusal under the code that says it (:data:`_JOURNEY_REFUSALS`).

    Yields:
        Nothing; the verb runs inside.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``journeyId``, no tunnel has it.
        AppConflict: ``journey.ended``, ``journey.filed``, ``journey.not_at_plex``,
            ``journey.nothing_to_confirm``, ``journey.plex_match_changed``, ``journey.not_closed``, ``journey.running``,
            ``journey.not_filed``, ``journey.year_not_awaited`` or
            ``journey.audio_not_awaited``.
    """
    try:
        yield
    except tuple(kind for kind, _ in _JOURNEY_REFUSALS) as exc:
        refusal = next(answer for kind, answer in _JOURNEY_REFUSALS if isinstance(exc, kind))
        raise refusal() from exc
