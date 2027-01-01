"""The acquisition services' refusals (K3 DESIGN § 2.13): the model's errors as coded refusals.

Each refusal names the acquisition by its wire key in ``params.followedId``, the fact the interface's
words may name; never a sentence (X4).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from personalscraper.app.acquisition.model import AcquisitionKey, Follow
from personalscraper.app.errors import (
    AppBadRequest,
    AppConflict,
    AppForbidden,
    AppNotFound,
    AppUnavailable,
    RefusalCode,
)

if TYPE_CHECKING:
    from personalscraper.app.accounts.actor import Actor
    from personalscraper.app.accounts.ids import AccountId

__all__ = [
    "refuse_already_asked",
    "refuse_ambiguous",
    "refuse_client_silent",
    "refuse_complete",
    "refuse_film_only",
    "refuse_held",
    "refuse_not_better",
    "refuse_not_found",
    "refuse_not_held",
    "refuse_not_own",
    "refuse_not_requester",
    "refuse_not_restorable",
    "refuse_nothing_sought",
    "refuse_now_followed",
    "refuse_nothing_to_take",
    "refuse_ownership_unknown",
    "refuse_paused",
    "refuse_quality_unknown",
    "refuse_release_chosen",
    "refuse_release_unavailable",
    "refuse_season_pack_found",
    "refuse_season_unknown",
    "refuse_shared",
    "refuse_show_only",
    "refuse_still_arriving",
]

#: The fact every acquisition refusal carries: the key it was asked by.
_KEY_PARAM = "followedId"


def refuse_not_found(key: AcquisitionKey) -> AppNotFound:
    """No follow, request or owned medium answers the key (or the actor may not read it).

    Args:
        key: The key asked.

    Returns:
        The ``404 acquisition.not_found`` refusal.
    """
    return AppNotFound(
        "No acquisition answers this key.", code=RefusalCode.ACQUISITION_NOT_FOUND, params={_KEY_PARAM: key.wire}
    )


def refuse_not_held(key: AcquisitionKey) -> AppConflict:
    """A replacement asked of a film the library holds no live file of (row 1012).

    Args:
        key: The key asked.

    Returns:
        The ``409 replacement.not_held`` refusal.
    """
    return AppConflict(
        "The library holds no film under this identity.",
        code=RefusalCode.REPLACEMENT_NOT_HELD,
        params={_KEY_PARAM: key.wire},
    )


def refuse_already_asked(key: AcquisitionKey) -> AppConflict:
    """A replacement asked of a film whose replacement is already asked and not ended.

    Args:
        key: The key asked.

    Returns:
        The ``409 replacement.already_asked`` refusal.
    """
    return AppConflict(
        "A replacement of this film is already asked.",
        code=RefusalCode.REPLACEMENT_ALREADY_ASKED,
        params={_KEY_PARAM: key.wire},
    )


def refuse_held(key: AcquisitionKey, title: str) -> AppConflict:
    """A medium the library holds, asked again: it would be downloaded a second time.

    Args:
        key: The key asked.
        title: The medium's title.

    Returns:
        The ``409 acquisition.held`` refusal.
    """
    return AppConflict(
        "The library already holds it.",
        code=RefusalCode.ACQUISITION_HELD,
        params={_KEY_PARAM: key.wire, "title": title},
    )


def refuse_not_better(key: AcquisitionKey, held: str) -> AppConflict:
    """A held film asked again in a quality that is not above the one of the copy in place.

    Args:
        key: The key asked.
        held: The quality of the copy in place.

    Returns:
        The ``409 replacement.not_better`` refusal.
    """
    return AppConflict(
        "The quality asked is not above the one of the copy in place.",
        code=RefusalCode.REPLACEMENT_NOT_BETTER,
        params={_KEY_PARAM: key.wire, "held": held},
    )


def refuse_quality_unknown(key: AcquisitionKey) -> AppConflict:
    """A better copy asked of a film whose quality in place nothing says: nobody can tell what is better.

    Args:
        key: The key asked.

    Returns:
        The ``409 replacement.quality_unknown`` refusal.
    """
    return AppConflict(
        "The quality of the copy in place is not known.",
        code=RefusalCode.REPLACEMENT_QUALITY_UNKNOWN,
        params={_KEY_PARAM: key.wire},
    )


def refuse_ownership_unknown(key: AcquisitionKey) -> AppUnavailable:
    """A replacement asked while the library index cannot say whether it holds the film.

    Unknown is no « held »: nothing is asked, since the filing would replace a copy nobody read.

    Args:
        key: The key asked.

    Returns:
        The ``503 replacement.ownership_unknown`` refusal.
    """
    return AppUnavailable(
        "Whether the library holds this film cannot be read.",
        code=RefusalCode.REPLACEMENT_OWNERSHIP_UNKNOWN,
        params={_KEY_PARAM: key.wire},
    )


def refuse_film_only() -> AppBadRequest:
    """A replacement asked of anything but a film: a held show gets its missing episodes by its follow (row 1012).

    Returns:
        The ``400 replacement.film_only`` refusal, naming the field.
    """
    return AppBadRequest(
        "Only a film is replaced.", code=RefusalCode.REPLACEMENT_FILM_ONLY, params={"fields": ["kind"]}
    )


def refuse_show_only() -> AppBadRequest:
    """An episode set aside, or a season resumed, on a film's follow: a film's request ends by its own act.

    Returns:
        The ``400 request.invalid`` refusal, naming the field.
    """
    return AppBadRequest(
        "Only a followed show has episodes to set aside.",
        code=RefusalCode.REQUEST_INVALID,
        params={"fields": ["kind"]},
    )


def refuse_not_requester(key: AcquisitionKey) -> AppForbidden:
    """An own-scoped act on an acquisition the actor did not ask for.

    Args:
        key: The key asked.

    Returns:
        The ``403 acquisition.not_requester`` refusal.
    """
    return AppForbidden(
        "The signed-in account did not ask for this acquisition.",
        code=RefusalCode.ACQUISITION_NOT_REQUESTER,
        params={_KEY_PARAM: key.wire},
    )


def refuse_not_own(key: AcquisitionKey, follow: Follow, actor: Actor, owner: AccountId) -> AppForbidden | AppNotFound:
    """An own-scoped act on another account's acquisition: said only to an account that sees it.

    « You did not ask for it » told an account that may not see it that somebody had. It is told what a key nothing
    answers is told, word for word.

    Args:
        key: The key asked.
        follow: The follow or request that stands under it.
        actor: Who acts, neither a requester nor allowed to act on the others'.
        owner: The account a requester-less follow is the ask of.

    Returns:
        ``403 acquisition.not_requester`` to an account that reads it, else ``404 acquisition.not_found``.
    """
    return refuse_not_requester(key) if follow.readable_by(actor, owner) else refuse_not_found(key)


def refuse_shared(key: AcquisitionKey) -> AppForbidden:
    """The generic pause asked on a follow other accounts also asked for.

    Args:
        key: The key asked.

    Returns:
        The ``403 acquisition.follow_shared`` refusal.
    """
    return AppForbidden(
        "Other accounts asked for this follow too.",
        code=RefusalCode.ACQUISITION_FOLLOW_SHARED,
        params={_KEY_PARAM: key.wire},
    )


def refuse_release_chosen(key: AcquisitionKey, title: str) -> AppConflict:
    """A release picked on a row whose release was picked an instant before, and is being taken.

    Args:
        key: The key asked.
        title: The medium's title: nothing says who chose.

    Returns:
        The ``409 acquisition.release_chosen`` refusal.
    """
    return AppConflict(
        "A release was just chosen for this acquisition.",
        code=RefusalCode.ACQUISITION_RELEASE_CHOSEN,
        params={_KEY_PARAM: key.wire, "title": title},
    )


def refuse_release_unavailable(key: AcquisitionKey) -> AppConflict:
    """A release picked on a row that cannot take it now: its pick would be dropped (O-14).

    Args:
        key: The key asked.

    Returns:
        The ``409 acquisition.release_unavailable`` refusal.
    """
    return AppConflict(
        "The release's row is not waiting to be taken.",
        code=RefusalCode.ACQUISITION_RELEASE_UNAVAILABLE,
        params={_KEY_PARAM: key.wire},
    )


def refuse_paused(key: AcquisitionKey) -> AppConflict:
    """A search asked of a follow paused in force: no pass takes its rows.

    Args:
        key: The key asked.

    Returns:
        The ``409 follow.paused`` refusal.
    """
    return AppConflict(
        "The follow is paused: no search takes its asks.",
        code=RefusalCode.FOLLOW_PAUSED,
        params={_KEY_PARAM: key.wire},
    )


def refuse_not_released(key: AcquisitionKey) -> AppConflict:
    """A search asked of a film that is not out: what a tracker names after it is another film.

    Args:
        key: The key asked.

    Returns:
        The ``409 follow.not_released`` refusal.
    """
    return AppConflict(
        "The film is not out: no release of it can exist yet.",
        code=RefusalCode.FOLLOW_NOT_RELEASED,
        params={_KEY_PARAM: key.wire},
    )


def refuse_complete(key: AcquisitionKey) -> AppConflict:
    """A follow asked of a show its provider announces ended and the library holds whole.

    Args:
        key: The key asked.

    Returns:
        The ``409 follow.complete`` refusal.
    """
    return AppConflict(
        "The show has ended and the library holds every episode.",
        code=RefusalCode.FOLLOW_COMPLETE,
        params={_KEY_PARAM: key.wire},
    )


def refuse_client_silent(key: AcquisitionKey) -> AppUnavailable:
    """An end asked of a removed follow while the torrent client says nothing of its download.

    Args:
        key: The key asked.

    Returns:
        The ``503 acquisition.client_silent`` refusal.
    """
    return AppUnavailable(
        "The torrent client did not answer.",
        code=RefusalCode.ACQUISITION_CLIENT_SILENT,
        params={_KEY_PARAM: key.wire},
    )


def refuse_now_followed(key: AcquisitionKey) -> AppConflict:
    """A one-off request dropped where the medium is followed now: the leave would end the follow.

    Args:
        key: The key asked.

    Returns:
        The ``409 acquisition.now_followed`` refusal.
    """
    return AppConflict(
        "The medium is followed now.", code=RefusalCode.ACQUISITION_NOW_FOLLOWED, params={_KEY_PARAM: key.wire}
    )


def refuse_still_arriving(key: AcquisitionKey) -> AppConflict:
    """An end asked of a removed follow whose download is still awaited.

    Args:
        key: The key asked.

    Returns:
        The ``409 acquisition.still_arriving`` refusal.
    """
    return AppConflict(
        "The removed follow's download is still awaited.",
        code=RefusalCode.ACQUISITION_STILL_ARRIVING,
        params={_KEY_PARAM: key.wire},
    )


def refuse_nothing_sought(key: AcquisitionKey) -> AppConflict:
    """A search asked of a follow none of whose asks waits on a search.

    Args:
        key: The key asked.

    Returns:
        The ``409 acquisition.nothing_sought`` refusal.
    """
    return AppConflict(
        "No ask of this follow waits on a search.",
        code=RefusalCode.ACQUISITION_NOTHING_SOUGHT,
        params={_KEY_PARAM: key.wire},
    )


def refuse_season_unknown(key: AcquisitionKey) -> AppConflict:
    """A one-off season of a show whose episodes nothing lists: what it misses cannot be told.

    Args:
        key: The key asked.

    Returns:
        The ``409 acquisition.season_unknown`` refusal.
    """
    return AppConflict(
        "The episode list of that show is not known yet.",
        code=RefusalCode.ACQUISITION_SEASON_UNKNOWN,
        params={_KEY_PARAM: key.wire},
    )


def refuse_not_restorable(key: AcquisitionKey) -> AppNotFound:
    """Nothing removed under the key can be put back.

    Args:
        key: The key asked.

    Returns:
        The ``404 follow.not_restorable`` refusal.
    """
    return AppNotFound(
        "Nothing removed under this key.", code=RefusalCode.FOLLOW_NOT_RESTORABLE, params={_KEY_PARAM: key.wire}
    )


def refuse_ambiguous(key: AcquisitionKey) -> AppConflict:
    """Two or more follow rows hold the key's id (O-13: measured, settled by K9).

    Args:
        key: The key asked.

    Returns:
        The ``409 follow.ambiguous`` refusal.
    """
    return AppConflict(
        "Several follow rows hold this key.", code=RefusalCode.FOLLOW_AMBIGUOUS, params={_KEY_PARAM: key.wire}
    )


def refuse_season_pack_found(key: AcquisitionKey) -> AppConflict:
    """The season's episodes cannot be taken one by one: a pack of it was found since, or is downloading.

    Args:
        key: The key asked.

    Returns:
        The ``409 acquisition.season_pack_found`` refusal.
    """
    return AppConflict(
        "A pack of that season was found.",
        code=RefusalCode.ACQUISITION_SEASON_PACK_FOUND,
        params={_KEY_PARAM: key.wire},
    )


def refuse_nothing_to_take(key: AcquisitionKey) -> AppConflict:
    """No episode of the season is there to take one by one: the request ended, or the last search found none.

    Args:
        key: The key asked.

    Returns:
        The ``409 acquisition.nothing_to_take`` refusal.
    """
    return AppConflict(
        "No episode of that season is left to take.",
        code=RefusalCode.ACQUISITION_NOTHING_TO_TAKE,
        params={_KEY_PARAM: key.wire},
    )
