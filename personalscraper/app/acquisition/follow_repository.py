"""``FollowRepository``: the acquisition model's follows, read from and written to the acquire store.

A :class:`~personalscraper.app.acquisition.model.Follow` is loaded by its key through the engine's
lookup by any provider id (K3 P1); two rows holding the key are a duplicate the repository refuses to
choose between (:class:`FollowAmbiguous`, ``409 follow.ambiguous`` at the service). Saving writes the
requesters and the PROJECTION of what they put in force (DESIGN § 2.4) on the ``followed_series`` row
in one ``BEGIN IMMEDIATE``: ``min_resolution`` ← the floor in force, ``active`` ← not paused and not
removed — the columns the engine already reads. The save answers whether ``active`` went from false
to true, the transition that asks a prime (§ 2.3), so no operation tests it on its own.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from personalscraper.acquire.desired import (
    quality_profile_from_json,
    source_criteria_from_json,
    source_criteria_to_json,
)
from personalscraper.acquire.domain import FollowedSeries, FollowKind, FollowRequester
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.acquisition.model import (
    AcquisitionKey,
    Follow,
    FollowId,
    InForce,
    QualityFloor,
    Requester,
    Scope,
    Via,
)
from personalscraper.app.library.identity import Provider

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore

__all__ = ["FollowAmbiguous", "FollowRepository", "requester_of"]


class FollowAmbiguous(Exception):
    """Two or more follow rows hold the key's id: one medium written twice (O-13 settles them).

    Attributes:
        key: The key looked up.
        follow_ids: The rows holding it.
    """

    def __init__(self, key: AcquisitionKey, follow_ids: list[FollowId]) -> None:
        """Name the key and the rows holding it.

        Args:
            key: The key looked up.
            follow_ids: The rows holding it.
        """
        super().__init__(f"{key.wire} names follows {follow_ids}")
        self.key = key
        self.follow_ids = follow_ids


def requester_of(row: FollowRequester) -> Requester:
    """Map a stored requester onto the model's.

    Args:
        row: The ``acquisition_requester`` row.

    Returns:
        The model's requester.
    """
    return Requester(
        account_id=AccountId(row.account_id),
        via=Via(row.via),
        floor=QualityFloor(row.floor) if row.floor is not None else None,
        paused=row.paused,
        since=row.since,
    )


def _stored(follow_id: FollowId, requester: Requester) -> FollowRequester:
    """Map the model's requester onto the stored one.

    Args:
        follow_id: The follow it asks for.
        requester: The model's requester.

    Returns:
        The ``acquisition_requester`` row.
    """
    return FollowRequester(
        followed_id=follow_id,
        account_id=requester.account_id,
        via=requester.via.value,
        floor=int(requester.floor) if requester.floor is not None else None,
        paused=requester.paused,
        since=requester.since,
    )


def legacy_settings(row: FollowedSeries) -> InForce:
    """The v0 settings a follow row holds: its profile's floor and its pause.

    Args:
        row: The ``followed_series`` row.

    Returns:
        The floor (``None`` when the profile names none, or one no requester can set) and the
        pause (``not active``).
    """
    profile = quality_profile_from_json(row.quality_profile_json)
    floor = profile.min_resolution
    if floor is None or int(floor) not in {int(one) for one in QualityFloor}:
        return InForce(floor=None, paused=not row.active)
    return InForce(floor=QualityFloor(int(floor)), paused=not row.active, or_general=profile.or_general)


def _settings_read(row: FollowedSeries) -> InForce:
    """:func:`legacy_settings` for a read: a damaged profile names no floor, so every list still reads.

    Its card says it cannot be read; the reprise, which carries the settings, keeps refusing it.

    Args:
        row: The ``followed_series`` row.

    Returns:
        The settings.
    """
    try:
        return legacy_settings(row)
    except (ValueError, TypeError, AttributeError):
        return InForce(floor=None, paused=not row.active)


class FollowRepository:
    """Loads and saves :class:`Follow` aggregates on the acquire store."""

    def __init__(self, store: AcquireStore) -> None:
        """Bind the repository to its store.

        Args:
            store: The acquire store (``follow`` and ``requesters`` sub-stores).
        """
        self._store = store

    def get(self, key: AcquisitionKey, kind: FollowKind | None = None) -> Follow | None:
        """Load the follow of the medium *key* names, removed or not.

        TVDB and TMDB number films and shows apart: the kind, when the caller knows it, keeps a
        film's key from finding a show (and a film named ``tvdb:`` findable at all). A wire key
        carries no kind, so a caller without one learns it from the rows: the store's lookup takes
        a TVDB id for a show's and matches a TMDB id in either kind, and a TVDB key no show holds is
        tried again as a film's (a film with no TMDB id is named ``tvdb:``, and no other key finds it).
        A show named by a TVDB id wins over a film named by the same one. The fallback refuses as
        any lookup does: two films answering the key are :class:`FollowAmbiguous`, never one picked.

        Args:
            key: The medium's key.
            kind: The medium's kind, ``"show"`` or ``"movie"``, when the caller knows it.

        Returns:
            The follow, named by its row's own ids; ``None`` when no row holds the key.

        Raises:
            FollowAmbiguous: Two or more rows hold the key's id.
        """
        rows = self._store.follow.find_all_by_ref(key.ref(), kind=kind)
        if not rows and kind is None and key.provider is Provider.TVDB:
            rows = self._store.follow.find_all_by_ref(key.ref(), kind="movie")
        if not rows:
            return None
        if len(rows) > 1:
            raise FollowAmbiguous(key, [FollowId(row.id) for row in rows if row.id is not None])
        return self._aggregate(rows[0])

    def get_by_id(self, follow_id: FollowId) -> Follow | None:
        """Load a follow by its row, removed or not (a re-projection names follows by row).

        Args:
            follow_id: The ``followed_series`` row.

        Returns:
            The follow, or ``None`` when the row does not exist.
        """
        row = self._store.follow.get(follow_id)
        return None if row is None else self._aggregate(row)

    def row(self, follow_id: FollowId) -> FollowedSeries | None:
        """Read the subject row of a follow: its title, kind, year and card facts.

        Args:
            follow_id: The ``followed_series`` row.

        Returns:
            The row, or ``None`` when it does not exist.
        """
        return self._store.follow.get(follow_id)

    def _aggregate(self, row: FollowedSeries) -> Follow:
        """Build the aggregate of one subject row and its requesters.

        A standing row with no requester (every follow written before the model) carries its
        v0 settings as the owner's: the floor of its quality profile and the pause its
        ``active`` flag records.

        Args:
            row: The ``followed_series`` row, its id set.

        Returns:
            The follow.

        Raises:
            LookupError: The row carries no rowid (never, for a row the store read).
        """
        if row.id is None:
            raise LookupError("a stored follow row carries its rowid")
        follow_id = FollowId(row.id)
        requesters = tuple(requester_of(one) for one in self._store.requesters.list_for(follow_id))
        return Follow(
            id=follow_id,
            key=AcquisitionKey.of(row.media_ref, row.kind),
            scope=Scope(row.scope),
            requesters=requesters,
            removed_at=row.removed_at,
            legacy=None if requesters or row.removed_at is not None else _settings_read(row),
        )

    def left_ask(self, follow_id: FollowId) -> Requester | None:
        """Read the ask the last requester of a removed follow left with.

        Args:
            follow_id: The ``followed_series`` row.

        Returns:
            The ask, or ``None`` when the row keeps none.
        """
        kept = self._store.requesters.left_ask(follow_id)
        return None if kept is None else requester_of(kept)

    def save(self, follow: Follow, in_force: InForce, left_ask: Requester | None = None) -> bool:
        """Write the follow's requesters, their projection and its scope, in one transaction.

        Args:
            follow: The follow as the model left it.
            in_force: What its requesters put in force (``Follow.in_force``).
            left_ask: The ask the last requester left with, kept on the row a removal leaves so that
                a restore hands it back; ``None`` keeps what a removed row already holds.

        Returns:
            True when the follow starts taking work: ``active`` false before, true after.

        Raises:
            LookupError: The follow's row no longer exists (nothing is written).
        """
        active = not in_force.paused and follow.removed_at is None
        before = self._store.follow.get(follow.id)
        was_active = self._store.requesters.save_follow(
            follow.id,
            [_stored(follow.id, one) for one in follow.requesters],
            removed_at=follow.removed_at,
            min_resolution=int(in_force.floor) if in_force.floor is not None else None,
            or_general=in_force.or_general,
            active=active,
            scope=follow.scope.value,
            left_ask=None if left_ask is None else _stored(follow.id, left_ask),
        )
        if before is not None:
            self._mark_higher(before, follow, in_force.floor)
        return active and not was_active

    def _mark_higher(self, before: FollowedSeries, follow: Follow, floor: QualityFloor | None) -> None:
        """Mark a film's download under way, or just filed, when a higher floor than its search's comes in force.

        The download goes on to its end; :meth:`FollowService.ask_higher_after` asks the film again once it is
        filed, if somebody still asks more than what was filed. A SHOW IS NOT MARKED: its floor is its next
        episodes', and an episode held is never asked again.

        Args:
            before: The follow's row before the save.
            follow: The follow saved.
            floor: The floor now in force.
        """
        former = legacy_settings(before).floor
        if before.kind != "movie" or follow.removed_at is not None or floor is None or floor <= (former or 0):
            return
        # A follow that stood kept its film just filed, awaited in Plex; one coming back ended with it.
        taken = {"grabbed"} if before.removed_at is not None else {"grabbed", "done"}
        rows = [
            one for one in self._store.wanted.list_for_followed(follow.id, kind="movie") if one.status != "abandoned"
        ]
        if not rows or rows[-1].id is None or rows[-1].status not in taken:
            return
        criteria = replace(source_criteria_from_json(rows[-1].criteria_json), higher_after=True)
        self._store.wanted.set_criteria(rows[-1].id, source_criteria_to_json(criteria))
