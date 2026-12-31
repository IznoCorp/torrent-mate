"""The carried writes of the acquisition store, for the reprise of v0's data.

The carried form of a follow, of its requester, of a wanted row and of a medium in flight, beside
the follow service's own writes and validating as they do. Each keeps the dates it is given,
publishes no event, asks the supervisor for nothing, and looks the line's key up first: it answers
``carried``, ``already there`` or ``differs``, and never overwrites. The parents come first: a
requester or a wanted row of a follow not carried yet is refused ``acquisition.not_found``. The
look and the write of one line share one store transaction. One-off: deleted with the reprise.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from personalscraper.acquire.catalogue import follow_keys
from personalscraper.acquire.domain import FollowedSeries, FollowRequester, WantedItem
from personalscraper.app.acquisition.model import AcquisitionKey, QualityFloor, Via
from personalscraper.app.acquisition.refusals import refuse_ambiguous, refuse_not_found
from personalscraper.app.acquisition.seasons import LAST_SEASON
from personalscraper.app.carried import invalid, require_text
from personalscraper.app.errors import AppNotFound, RefusalCode
from personalscraper.app.library.identity import Provider, parse_media_ref
from personalscraper.core.carried import CarriedAnswer

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire._provenance_store import ProvenanceRow
    from personalscraper.acquire.domain import FollowKind
    from personalscraper.app.accounts.ids import AccountId
    from personalscraper.app.store.store import AppStore
    from personalscraper.core.identity import MediaRef

__all__ = ["CarriedWanted", "carry_follow", "carry_in_flight", "carry_requester", "carry_wanted"]

#: The kinds ``createFollow`` takes.
_FOLLOW_KINDS: tuple[FollowKind, ...] = ("movie", "show")

#: The wanted row families each kind of follow holds.
_ROW_KINDS: dict[str, tuple[str, ...]] = {"movie": ("movie",), "show": ("episode", "season")}

#: The statuses of a medium in flight: a filed journey is not carried.
_IN_FLIGHT = ("grabbed", "ingested", "scraped")

#: The kinds a journey holds.
_JOURNEY_KINDS = (None, "movie", "episode", "season")


@dataclass(frozen=True)
class CarriedWanted:
    """What became of a wanted line.

    Attributes:
        answer: ``carried``, ``already there`` or ``differs``.
        wanted_id: The v1 row holding the line's coordinates, which an absorbed episode names.
    """

    answer: CarriedAnswer
    wanted_id: int


def _checked(ref: MediaRef, kind: str) -> FollowKind:
    """Refuse the identity ``createFollow`` would refuse.

    Args:
        ref: The medium's ids.
        kind: Its kind.

    Returns:
        The kind.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``kind`` or ``providerId``.
    """
    found = next((one for one in _FOLLOW_KINDS if one == kind), None)
    if found is None:
        raise invalid("kind", "Unknown kind.")
    _check_ids(ref)
    return found


def _check_ids(ref: MediaRef) -> None:
    """Refuse a provider id no provider can hold, as ``createFollow`` does.

    Args:
        ref: The ids.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``providerId``.
    """
    held = ((Provider.TVDB, ref.tvdb_id), (Provider.TMDB, ref.tmdb_id), (Provider.IMDB, ref.imdb_id))
    for provider, provider_id in held:
        if provider_id is not None:
            parse_media_ref(provider.value, str(provider_id))


def _row_of(store: AcquireStore, ref: MediaRef, kind: FollowKind) -> FollowedSeries | None:
    """The follow row of the kind holding one of the ids, every column read.

    Args:
        store: The open store.
        ref: The medium's ids.
        kind: Its kind.

    Returns:
        The row, removed or not; ``None`` when none holds an id.

    Raises:
        AppConflict: ``follow.ambiguous`` when two rows of the kind hold them.
    """
    found = [row for row in store.follow.find_all_by_ref(ref, kind=kind) if row.kind == kind]
    if len(found) > 1:
        raise refuse_ambiguous(AcquisitionKey.of(ref, kind))
    if not found or found[0].id is None:
        return None
    return store.follow.get(found[0].id)  # the lookup omits the year


def _parent(store: AcquireStore, ref: MediaRef, kind: FollowKind) -> FollowedSeries:
    """The follow a carried child hangs on.

    Args:
        store: The open store.
        ref: The follow's ids.
        kind: Its kind.

    Returns:
        The row.

    Raises:
        AppNotFound: ``acquisition.not_found`` when no row holds the ids.
        AppConflict: ``follow.ambiguous``.
    """
    row = _row_of(store, ref, kind)
    if row is None:
        raise refuse_not_found(AcquisitionKey.of(ref, kind))
    return row


def carry_follow(
    open_store: Callable[[], AcquireStore],
    series: FollowedSeries,
    *,
    poster_url: str | None = None,
    overview: str | None = None,
    series_status: str | None = None,
) -> CarriedAnswer:
    """Write a follow as v0 held it: its date, its status and its metadata, nothing primed.

    No requester is written (:func:`carry_requester`). A metadata given as ``None`` is unknown, not
    a value: what v1 resolved since makes no difference.

    Args:
        open_store: Opens the acquire store for the call.
        series: The follow; its ``id``, ``scope`` and ``removed_at`` are not carried.
        poster_url: Its poster's address.
        overview: Its synopsis.
        series_status: The provider's production status of a show.

    Returns:
        ``carried``; ``already there``; ``differs`` when v1 holds the medium otherwise (another
        value, a removed follow, a row of the other kind under the very same ids).

    Raises:
        AppBadRequest: ``request.invalid``, as ``createFollow``.
        AppConflict: ``follow.ambiguous`` when two rows of the kind hold the ids.
    """
    kind = _checked(series.media_ref, series.kind)
    with closing(open_store()) as store, store.transaction():
        row = _row_of(store, series.media_ref, kind)
        if row is not None:
            return _compared(store, row, series, poster_url, series_status)
        # The engine's ``add`` would turn a row holding the very same ids into this kind.
        other: FollowKind = "movie" if kind == "show" else "show"
        if any(one.media_ref == series.media_ref for one in store.follow.find_all_by_ref(series.media_ref, kind=other)):
            return CarriedAnswer.DIFFERS
        followed_id = store.follow.add(replace(series, id=None, scope="follow", removed_at=None))
        store.follow.merge_metadata(followed_id, poster_url=poster_url, overview=overview, year=None)
        if series_status is not None:
            own = follow_keys(series.media_ref)
            if own and store.catalogue.followed(followed_id).status is None:
                store.catalogue.note_status(*own[0], status=series_status)
    return CarriedAnswer.CARRIED


def _compared(
    store: AcquireStore,
    row: FollowedSeries,
    series: FollowedSeries,
    poster_url: str | None,
    series_status: str | None,
) -> CarriedAnswer:
    """Tell a follow already there from one v1 holds otherwise.

    Args:
        store: The open store.
        row: The row v1 holds.
        series: The follow carried.
        poster_url: Its poster, ``None`` when unknown.
        series_status: Its production status, ``None`` when unknown.

    Returns:
        ``already there`` or ``differs``.
    """
    expected = replace(series, id=row.id, scope="follow", removed_at=None)
    if series.original_title is None:
        expected = replace(expected, original_title=row.original_title)
    # v0 never knew the original language: the one detect healed since is no difference (row 857).
    if series.original_language is None:
        expected = replace(expected, original_language=row.original_language)
    card = store.follow.card(row.id or 0)
    same = (
        row == expected
        and card is not None
        and (poster_url is None or card.poster_url == poster_url)
        and (series_status is None or card.series_status == series_status)
    )
    return CarriedAnswer.ALREADY_THERE if same else CarriedAnswer.DIFFERS


def carry_requester(
    open_store: Callable[[], AcquireStore],
    app_store: AppStore,
    ref: MediaRef,
    kind: str,
    account: AccountId,
    *,
    since: int,
    floor: int | None = None,
    paused: bool = False,
) -> CarriedAnswer:
    """Write one account's ask for a carried follow, with the date it asked.

    The follow's row is not touched: ``floor`` and ``paused`` are what the row already records
    (its quality profile's floor, its pause), now the requester's own.

    Args:
        open_store: Opens the acquire store for the call.
        app_store: The environment's ``app.db``: the roster.
        ref: The follow's ids.
        kind: Its kind.
        account: The asking account.
        since: Epoch seconds it asked.
        floor: Its quality floor as a vertical resolution.
        paused: Whether it paused its ask.

    Returns:
        ``carried``; ``already there``; ``differs`` when the account's ask is held otherwise, or the
        follow was removed since.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``kind``, ``providerId``, ``since`` or ``profile``.
        AppNotFound: ``account.unknown``, or ``acquisition.not_found``.
        AppConflict: ``follow.ambiguous``.
    """
    follow_kind = _checked(ref, kind)
    if since < 0:
        raise invalid("since", "A date is not negative.")
    if floor is not None and floor not in {int(one) for one in QualityFloor}:
        raise invalid("profile", "Unknown quality floor.")
    if app_store.accounts.account(account) is None:
        raise AppNotFound(
            "The target account does not exist.", code=RefusalCode.ACCOUNT_UNKNOWN, params={"accountId": account}
        )
    with closing(open_store()) as store, store.transaction():
        row = _parent(store, ref, follow_kind)
        followed_id = row.id or 0
        asked = FollowRequester(
            followed_id=followed_id,
            account_id=account,
            via=Via.FOLLOW.value,
            floor=floor,
            paused=paused,
            since=since,
        )
        held = next((one for one in store.requesters.list_for(followed_id) if one.account_id == account), None)
        if held is not None:
            return CarriedAnswer.ALREADY_THERE if held == asked else CarriedAnswer.DIFFERS
        if row.removed_at is not None:
            return CarriedAnswer.DIFFERS
        store.requesters.upsert(asked)
    return CarriedAnswer.CARRIED


def carry_wanted(
    open_store: Callable[[], AcquireStore],
    ref: MediaRef,
    follow_kind: str,
    item: WantedItem,
) -> CarriedWanted:
    """Write a wanted row on a carried follow: its status, its dates, its torrent and tried releases.

    The follow, the kind, the season and the episode are the line's key.

    Args:
        open_store: Opens the acquire store for the call.
        ref: The follow's ids.
        follow_kind: The follow's kind.
        item: The row; its ``id`` and ``followed_id`` are v0's and are not carried, its
            ``absorbed_by`` names the v1 season row carried before it.

    Returns:
        The answer and the v1 row: ``differs`` when rows stand at the key and none is the line,
        and then it names the oldest.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``kind``, ``providerId``, ``season``,
            ``episode`` or ``absorbedBy``.
        AppNotFound: ``acquisition.not_found``.
        AppConflict: ``follow.ambiguous``.
    """
    kind = _checked(ref, follow_kind)
    _checked(item.media_ref, kind)
    _check_coordinates(item, kind)
    # As ``append_tried_hash`` keeps them: lower case, once each.
    tried = tuple(dict.fromkeys(one.strip().lower() for one in item.tried_hashes if one.strip()))
    with closing(open_store()) as store, store.transaction():
        followed_id = _parent(store, ref, kind).id or 0
        expected = replace(item, followed_id=followed_id, tried_hashes=tried)
        if item.absorbed_by is not None:
            season = store.wanted.get(item.absorbed_by)
            if season is None or season.followed_id != followed_id or season.kind != "season":
                raise invalid("absorbedBy", "That row is no season of this follow.")
        at_key = [
            one.id or 0
            for one in store.wanted.list_for_followed(followed_id, kind=item.kind)
            if one.season == item.season and one.episode == item.episode
        ]
        for wanted_id in at_key:
            if store.wanted.get(wanted_id) == replace(expected, id=wanted_id):
                return CarriedWanted(CarriedAnswer.ALREADY_THERE, wanted_id)
        if at_key:
            return CarriedWanted(CarriedAnswer.DIFFERS, min(at_key))
        wanted_id = store.wanted.add(expected)
        if item.grabbed_hash is not None:
            store.wanted.set_carried_grabbed_hash(wanted_id, item.grabbed_hash)
        for info_hash in tried:
            store.wanted.append_tried_hash(wanted_id, info_hash)
    return CarriedWanted(CarriedAnswer.CARRIED, wanted_id)


def _check_coordinates(item: WantedItem, follow_kind: FollowKind) -> None:
    """Refuse the coordinates the API would refuse.

    A season is numbered as « request the season » numbers it; a film has none.

    Args:
        item: The row.
        follow_kind: Its follow's kind.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``kind``, ``season`` or ``episode``.
    """
    if item.kind not in _ROW_KINDS[follow_kind]:
        raise invalid("kind", "That follow holds no such row.")
    if item.kind == "movie":
        if item.season is not None:
            raise invalid("season", "A film has no season.")
        if item.episode is not None:
            raise invalid("episode", "A film has no episode.")
        return
    first = 1 if item.kind == "season" else 0
    if item.season is None or not first <= item.season <= LAST_SEASON:
        raise invalid("season", f"A season is numbered up to {LAST_SEASON}.")
    if item.kind == "season" and item.episode is not None:
        raise invalid("episode", "A season row names no episode.")
    if item.kind == "episode" and (item.episode is None or item.episode < 0):
        raise invalid("episode", "An episode row names its episode.")


def carry_in_flight(
    open_store: Callable[[], AcquireStore],
    journey: ProvenanceRow,
    *,
    follow_ref: MediaRef | None = None,
    follow_kind: str | None = None,
) -> CarriedAnswer:
    """Write a medium v0 had not filed: its grab date, its acquisition and where it stands.

    The hash is the line's key. v0's follow row id and run ids are not carried: the follow is named
    by its ids.

    Args:
        open_store: Opens the acquire store for the call.
        journey: The journey, as read from v0.
        follow_ref: The ids of the follow that grabbed it, ``None`` for a grab with no follow.
        follow_kind: That follow's kind, given with *follow_ref*.

    Returns:
        ``carried``, ``already there`` or ``differs``.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``infoHash``, ``status``, ``kind`` or ``providerId``.
        AppNotFound: ``acquisition.not_found`` when the follow named is not there.
        AppConflict: ``follow.ambiguous``.
    """
    require_text(journey.info_hash, "infoHash")
    if journey.status not in _IN_FLIGHT or journey.dispatch_path is not None or journey.dispatched_at is not None:
        raise invalid("status", "A filed medium is not in flight.")
    if journey.kind not in _JOURNEY_KINDS:
        raise invalid("kind", "Unknown kind.")
    for ref in (journey.media_ref, journey.scraped_ref):
        if ref is not None:
            _check_ids(ref)
    kind = None if follow_ref is None else _checked(follow_ref, follow_kind or "")
    with closing(open_store()) as store, store.transaction():
        followed_id = None
        if follow_ref is not None and kind is not None:
            followed_id = _parent(store, follow_ref, kind).id
        return store.provenance.carry(replace(journey, followed_id=followed_id))
