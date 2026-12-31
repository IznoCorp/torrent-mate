"""The replacement of a held film, written on its follow: one path, whoever asks it (row 1012).

A person asks it (``askReplacement``), or a higher floor does that came in force while a lower release was already on
its way: that download goes on to its end and is filed, never two at once and never one thrown away; the film is then
asked again, once, above the copy filed (:func:`above_the_copy`, the operator, 2026-12-31). What is held is never asked
again in the same quality nor in a lower one.

SEVERAL ACCOUNTS ASK ONE REPLACEMENT. Each keeps the quality it asked, as its own floor; the one search runs at the
highest of them. Who joins a replacement running starts no second one (:func:`join_replacement`), and who leaves takes
its quality with it (:func:`settle_quality`).
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from personalscraper.acquire.desired import Resolution, source_criteria_from_json, source_criteria_to_json
from personalscraper.acquire.domain import OPEN_WANTED_STATUSES, WantedItem
from personalscraper.acquire.reconcile import release_landed
from personalscraper.app.accounts.rights import Right
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.app.acquisition.held_films import HeldFilm
    from personalscraper.app.acquisition.model import AcquisitionKey, Follow, QualityFloor, Requester, RightCheck

log = get_logger("app.acquisition.replacement")

__all__ = [
    "above_the_copy",
    "already_asks",
    "asks_above",
    "join_replacement",
    "lines_held",
    "settle_quality",
    "write_replacement",
]

#: Statuses whose search is under way or answered: a higher quality asked now is asked again after the filing.
_UNDER_WAY: frozenset[str] = frozenset({"searching", "grabbed"})


def lines_held(held: HeldFilm) -> Resolution | None:
    """The resolution of the copy in place, as a tier compared by number.

    Args:
        held: The copy.

    Returns:
        Its tier; ``None`` when nothing says it.
    """
    tier = Resolution.from_token(held.quality)
    return None if tier is Resolution.UNKNOWN else tier


def asks_above(one: Requester, holds: RightCheck, held: Resolution) -> bool:
    """Whether an account asks a quality above the copy in place, as its role may.

    Args:
        one: Its ask.
        holds: Whether an account's role holds a right.
        held: The copy's resolution.

    Returns:
        True for a floor above the copy, set by who chooses its quality or deletes from the library.
    """
    return (
        one.floor is not None
        and one.floor > held
        and any(holds(one.account_id, right) for right in (Right.ACQUISITION_QUALITY_OWN, Right.LIBRARY_DELETE))
    )


def already_asks(one: Requester | None, holds: RightCheck, held: Resolution | None) -> bool:
    """Whether an account is among those a running replacement is asked by.

    One that merely follows the film, and could not have asked its copy to be replaced as it stands, is not.

    Args:
        one: Its ask on the film's follow, ``None`` when it asks for nothing.
        holds: Whether an account's role holds a right.
        held: The copy's resolution, ``None`` when nothing says it.

    Returns:
        True for a quality of its own above the copy, or for who deletes from the library, whom any better copy answers.
    """
    if one is None:
        return False
    return holds(one.account_id, Right.LIBRARY_DELETE) or (held is not None and asks_above(one, holds, held))


def above_the_copy(follow: Follow, holds: RightCheck, held: Resolution) -> tuple[Requester, ...]:
    """The accounts whose own floor is above the copy in place, of those that may choose their quality.

    Args:
        follow: The film's follow, its requesters kept after it ended.
        holds: Whether an account's role holds a right.
        held: The copy's resolution.

    Returns:
        Their asks, in the order they asked.
    """
    return tuple(one for one in follow.requesters if asks_above(one, holds, held))


def _open_want(store: AcquireStore, followed_id: int) -> WantedItem | None:
    """The film's want still asked for.

    Args:
        store: The open store.
        followed_id: The follow's row.

    Returns:
        It, read whole; ``None`` when none is open.
    """
    statuses = tuple(sorted(OPEN_WANTED_STATUSES))
    found = store.wanted.find(followed_id=followed_id, kind="movie", season=None, episode=None, statuses=statuses)
    return None if found is None or found.id is None else store.wanted.get(found.id)


def join_replacement(store: AcquireStore, followed_id: int, asked: QualityFloor | None) -> int | None:
    """An account joins a replacement that runs: no second want, and one search at the highest quality asked.

    A release on its way goes to its end; a higher quality is then asked once
    (:meth:`~personalscraper.app.acquisition.follows.FollowService.ask_higher_after`).

    Args:
        store: The open store, its transaction open.
        followed_id: The film's follow.
        asked: The quality the account asks; ``None`` for any better copy, which the search already looks for.

    Returns:
        The want joined; ``None`` when none is open, and the replacement is to be written.
    """
    want = _open_want(store, followed_id)
    if want is None or want.id is None:
        return None
    criteria = source_criteria_from_json(want.criteria_json)
    if asked is not None and asked > (criteria.preferred_resolution or 0):
        if want.status != "grabbed":
            criteria = replace(criteria, preferred_resolution=Resolution(int(asked)))
        criteria = replace(criteria, higher_after=criteria.higher_after or want.status in _UNDER_WAY)
        store.wanted.set_criteria(want.id, source_criteria_to_json(criteria))
    return want.id


def settle_quality(store: AcquireStore, follow: Follow, holds: RightCheck) -> None:
    """Search a running replacement at the highest quality still asked, after an account left or changed its own.

    A release on its way is left alone. Where nobody states a quality above the copy, any better copy answers who may
    delete from the library; with no such account left, the quality searched stays: never lower than was asked.

    Args:
        store: The open store, its transaction open.
        follow: The follow as saved.
        holds: Whether an account's role holds a right.
    """
    row = store.follow.get(int(follow.id))
    if row is None or row.kind != "movie" or not row.replace_owned or follow.removed_at is not None:
        return
    want = _open_want(store, int(follow.id))
    if want is None or want.id is None or want.status == "grabbed":
        return
    criteria = source_criteria_from_json(want.criteria_json)
    held = Resolution.from_token(None if criteria.held_copy is None else criteria.held_copy.resolution)
    floors = [int(one.floor) for one in above_the_copy(follow, holds, held) if one.floor is not None]
    if not floors and not any(holds(one.account_id, Right.LIBRARY_DELETE) for one in follow.requesters):
        return
    searched = Resolution(max(floors)) if floors else None
    if searched == criteria.preferred_resolution:
        return
    store.wanted.set_criteria(want.id, source_criteria_to_json(replace(criteria, preferred_resolution=searched)))
    if (searched or 0) < (criteria.preferred_resolution or 0):
        # What the higher quality refused may answer now.
        store.follow.search_refused_again(int(follow.id), want.id)


def write_replacement(
    store: AcquireStore,
    key: AcquisitionKey,
    followed_id: int,
    held: HeldFilm,
    now: int,
    *,
    asked: QualityFloor | None = None,
) -> tuple[int, int]:
    """Write a film's replacement on its standing follow, inside the caller's transaction.

    The flag is raised, the want is open, the copy's hashes are among its ``tried_hashes``, and the want carries the
    copy in place as the library knows it now: the engine takes no release the ranking does not score strictly above
    it (``acquire/held_copy.py``). *asked* puts the floor at the quality asked too: a better source of the same
    quality is then no answer.

    Args:
        store: The open store, its transaction open.
        key: The film's key.
        followed_id: Its follow's row.
        held: The copy in place.
        now: Epoch seconds of the ask.
        asked: The quality asked, above the copy's; ``None`` for whatever the ranking puts above it.

    Returns:
        The want, and how many of the copy's hashes it excludes.
    """
    store.follow.set_replace_owned(followed_id)
    tried = sorted({one for folder in held.folders for one in store.seed.hashes_filed_under(folder)})
    want = _replacement_want(store, key, followed_id, now, held_hashes=frozenset(tried))
    current = store.wanted.get(want)
    criteria = source_criteria_from_json(None if current is None else current.criteria_json)
    preferred = None if asked is None else Resolution(int(asked))
    store.wanted.set_criteria(
        want, source_criteria_to_json(replace(criteria, held_copy=held.facts(), preferred_resolution=preferred))
    )
    # Asked now: a wish the film's earlier want still carried would ask it a second time once this copy is filed.
    for earlier in store.wanted.list_for_followed(followed_id, kind="movie"):
        settled = source_criteria_from_json(earlier.criteria_json)
        if earlier.id is not None and earlier.id != want and settled.higher_after:
            store.wanted.set_criteria(earlier.id, source_criteria_to_json(replace(settled, higher_after=False)))
    for info_hash in tried:
        store.wanted.append_tried_hash(want, info_hash)
    return want, len(tried)


def _replacement_want(
    store: AcquireStore, key: AcquisitionKey, followed_id: int, now: int, *, held_hashes: frozenset[str]
) -> int:
    """The film follow's want a replacement runs on, inside the caller's transaction (row 1012).

    An open want whose own release IS the copy in place (the film was just filed by this follow, the
    sweep has not closed its want yet) is closed ``done`` here, and the replacement runs on another:
    kept, the ownership predicate would read the replacement landed at the next sweep, with nothing
    searched and nothing replaced.

    Args:
        store: The open store, its transaction open.
        key: The film's key.
        followed_id: The follow's row.
        now: Epoch seconds of the ask.
        held_hashes: The lower-case hashes the library holds filed under the copy's folders.

    Returns:
        The open want kept as it is; else the abandoned one reopened with a fresh clock; else a new
        pending row a person asked (``manual``).
    """
    open_want = store.wanted.find(
        followed_id=followed_id,
        kind="movie",
        season=None,
        episode=None,
        statuses=tuple(sorted(OPEN_WANTED_STATUSES)),
    )
    if open_want is not None and open_want.id is not None:
        held_release = (open_want.grabbed_hash or "").lower()
        if not (held_release in held_hashes or release_landed(store, held_release)):
            return open_want.id
        store.wanted.mark_done(open_want.id)
        log.info("app.replacement.closed_landed_want", followed_id=followed_id, wanted_id=open_want.id)
    abandoned = store.wanted.find(
        followed_id=followed_id, kind="movie", season=None, episode=None, statuses=("abandoned",)
    )
    if abandoned is not None and abandoned.id is not None and store.wanted.resurrect(abandoned.id, now):
        return abandoned.id
    return store.wanted.add(
        WantedItem(
            media_ref=key.ref(),
            kind="movie",
            status="pending",
            enqueued_at=now,
            followed_id=followed_id,
            trigger="manual",
        )
    )
