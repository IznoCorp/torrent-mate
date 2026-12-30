"""``FollowCompleteness``: what a follow has aired against what the library holds, season by season (v1).

v1's twin of ``web/acquisition/completeness.py`` (v1 never imports ``web/``), over the same facts and
the same derivation: the detect-written ``aired_episode`` cache (never a provider poll, NE-DOIT-PAS-8),
or, while a follow's cache is empty, the library catalogue (``catalogue_episode``) under the same
admission, the library's ownership by provider id, and the follow's ``wanted`` rows, whose governing row per
episode :func:`~personalscraper.app.acquisition.states.governing_facts_by_episode` picks. Every
episode's state comes from :func:`~personalscraper.app.acquisition.states.derive_episode_state`.

:func:`episode_states` is the ONE read both surfaces of a follow use: the completeness matrix here,
and the follow card's counts (``FollowService``), so the two cannot answer differently about one
episode. Read only; each source fail-soft (an unreadable cache is ignorance, never a 500).
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import TYPE_CHECKING, Literal, Protocol

from personalscraper.acquire.domain import OPEN_WANTED_STATUSES
from personalscraper.app.accounts.authorise import requires
from personalscraper.app.acquisition.follow_repository import FollowAmbiguous, FollowRepository
from personalscraper.app.acquisition.model import AcquisitionKey
from personalscraper.app.acquisition.refusals import refuse_ambiguous, refuse_not_found
from personalscraper.app.acquisition.states import (
    EpisodeState,
    derive_episode_state,
    facts_of_episode,
    governing_facts_by_episode,
    governing_facts_by_season,
)
from personalscraper.app.tunnels.on_its_way import NOTHING_COMING, Coming, brought
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.domain import AiredEpisodeRow, FollowedSeries, WantedItem
    from personalscraper.app.accounts.actor import Actor
    from personalscraper.app.accounts.ids import AccountId
    from personalscraper.app.library.one_title import OneTitle
    from personalscraper.core.identity import MediaRef

log = get_logger("app.acquisition.completeness")

#: Which table answered « which episodes aired »: the follow's cache, the library catalogue, or neither.
CompletenessSource = Literal["cache", "catalogue", "unknown"]

__all__ = [
    "Completeness",
    "CompletenessSource",
    "EpisodeCompleteness",
    "FollowCompleteness",
    "HeldReader",
    "OwnershipReader",
    "SeasonCompleteness",
    "episode_states",
]

#: The episode states a season header counts as « in motion »: takeable, taken, or carried by a season row.
_IN_MOTION: frozenset[EpisodeState] = frozenset({"to_grab", "acquiring", "absorbed"})


class OwnershipReader(Protocol):
    """What the library holds, by provider id: the indexer's ownership checker, as the follows read it."""

    def owns(
        self,
        media_ref: MediaRef,
        *,
        kind: Literal["movie", "episode"],
        season: int | None = None,
        episode: int | None = None,
    ) -> bool:
        """Whether the library holds a live file of a work (fail-open: an error reads not owned).

        Args:
            media_ref: The work's provider ids.
            kind: ``"movie"`` or ``"episode"``.
            season: The season of an episode.
            episode: The episode's number.

        Returns:
            True on a live file.
        """
        ...

    def owned_pairs(self, media_ref: MediaRef) -> set[tuple[int, int]]:
        """The ``(season, episode)`` pairs of a show the library holds live files of.

        Args:
            media_ref: The show's provider ids.

        Returns:
            The held pairs; empty on a read error.
        """
        ...

    def close(self) -> None:
        """Release the reader's connection."""
        ...


class HeldReader(OwnershipReader, Protocol):
    """The same checker, for a reader who is only told whether a show is held."""

    def holds_show(self, media_ref: MediaRef) -> bool:
        """Whether the library holds a show: its folder is enough, as its sheet says.

        Args:
            media_ref: The show's provider ids.

        Returns:
            Whether it does; False on a read error.
        """
        ...


class _Holds(Protocol):
    """What :func:`is_held` asks of the ownership checker."""

    def owns(self, media_ref: MediaRef, *, kind: Literal["movie", "episode"]) -> bool:
        """Whether a live file holds a film."""
        ...

    def holds_show(self, media_ref: MediaRef) -> bool:
        """Whether the library holds a show's folder."""
        ...


def is_held(ownership: _Holds, ref: MediaRef | None, kind: str) -> bool:
    """Whether the library holds a medium nobody follows: what a card of the search or of the discovery says.

    Args:
        ownership: The library's ownership reader.
        ref: The medium; ``None`` when no id the library knows names it.
        kind: ``"movie"``, else a show.

    Returns:
        ``True`` for a film a live file holds, or a show with a folder in the library, as its sheet says it.
    """
    if ref is None:
        return False
    return ownership.owns(ref, kind="movie") if kind == "movie" else ownership.holds_show(ref)


@dataclass(frozen=True)
class EpisodeCompleteness:
    """One episode of the aired catalogue, and its state.

    Attributes:
        season: Its season.
        episode: Its number within the season.
        title: Its title, ``None`` when the provider gave none.
        air_date: Its ISO ``YYYY-MM-DD`` air date, ``None`` when unknown (read as aired).
        state: The single derivation's reading.
        last_search_outcome: The verdict of the governing ``wanted`` row the state was derived from.
        kept: Acquiring on a torrent the instance's own triage keeps for seeding only (or no longer its own):
            it will never be filed, and a grabbed row is never searched again (row 866).
        on_its_way: Aired, not held, and brought by a release taken or a journey not ended, or its season asked
            whole (:mod:`personalscraper.app.tunnels.on_its_way`): never missing.
        set_aside: A person stopped waiting for it (« Ne plus attendre cet épisode »), or for its whole season,
            and the library does not hold it: no pass asks for it until « Reprendre ».
    """

    season: int
    episode: int
    title: str | None
    air_date: str | None
    state: EpisodeState
    last_search_outcome: str | None
    kept: bool = False
    set_aside: bool = False
    on_its_way: bool = False


@dataclass(frozen=True)
class SeasonCompleteness:
    """One season's tallies and its episodes.

    Attributes:
        season: Its number.
        owned: Aired episodes the library holds.
        queued: Aired episodes in motion (takeable, taken, or absorbed by a season row).
        total: Aired episodes (the announced ones apart).
        announced: Episodes whose air date is still ahead.
        episodes: Its episodes, by number.
        on_its_way: Aired episodes not held that something brings: neither held nor missing.
        set_aside: How many of its episodes a person stopped waiting for: what « Reprendre » takes back.
    """

    season: int
    owned: int
    queued: int
    total: int
    announced: int
    episodes: tuple[EpisodeCompleteness, ...]
    set_aside: int = 0
    on_its_way: int = 0


@dataclass(frozen=True)
class Completeness:
    """A follow's completeness.

    Attributes:
        follow_id: The follow's row.
        key: The follow's wire key: what the contract's ``FollowCompleteness.followedId`` carries.
        title: Its title.
        kind: ``"show"`` or ``"movie"`` (a film has no seasons).
        seasons: Its seasons, newest first; empty for a film or with no cached catalogue.
        source: ``"cache"`` when the follow's aired cache was read, ``"catalogue"`` when the library
            catalogue answered for an empty cache, ``"unknown"`` when neither holds the show.
        catalog_refreshed_at: Epoch seconds the answering table was written at (the detect pass, or the
            catalogue's fetch), ``None`` without one.
    """

    follow_id: int
    key: str
    title: str
    kind: str
    seasons: tuple[SeasonCompleteness, ...]
    source: CompletenessSource
    catalog_refreshed_at: float | None


def _parse_iso(value: str | None) -> date | None:
    """Parse an ISO ``YYYY-MM-DD`` air date, tolerating garbage.

    Args:
        value: The cached air date, or ``None``.

    Returns:
        The date, or ``None`` when absent or malformed (the episode then reads as aired).
    """
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return None


def episode_states(
    store: AcquireStore,
    ownership: OwnershipReader,
    row: FollowedSeries,
    today: date,
    kept: Callable[[Collection[str]], Collection[str]] | None = None,
    coming: Coming = NOTHING_COMING,
) -> tuple[list[EpisodeCompleteness], float | None, CompletenessSource]:
    """Derive the state of every aired-catalogue episode of a followed show.

    The follow's ``aired_episode`` cache answers; while it is empty (no detect pass has reached
    the follow yet), the library catalogue does, its rows admitted by the cache's own rule
    (``AiredSubStore.list_from_catalogue``). Either way the rows go through the one derivation
    below, so a show both tables hold reads the same.

    Args:
        store: The acquire store (aired cache, library catalogue, wanted rows).
        ownership: What the library holds.
        row: The follow's row, its id set.
        today: The reference date for the aired / announced split.
        kept: Of the hashes given, those the download client holds and the triage keeps (row 866), read in
            one call; ``None`` reads none kept.
        coming: What is on its way, read BEFORE the ownership: an episode filed between the two is then held,
            never missing.

    Returns:
        The episodes, by season then number, the epoch the answering table was written at, and
        which table answered; ``([], None, "unknown")`` for a film, a row without id, when neither
        table holds the show, or when the cache cannot be read.
    """
    if row.kind != "show" or row.id is None:
        return [], None, "unknown"
    source: CompletenessSource = "cache"
    try:
        cached = store.aired.list_for_followed(row.id)
        if not cached:
            source = "catalogue"
            cached = store.aired.list_from_catalogue(row.id, row.media_ref, today)
    except Exception:  # fail-soft: a broken cache read is ignorance, not a 500
        log.warning("app.acquisition.completeness_cache_unreadable", followed_id=row.id, exc_info=True)
        return [], None, "unknown"
    if not cached:
        return [], None, "unknown"
    unique: dict[tuple[int, int], AiredEpisodeRow] = {}
    for one in cached:
        unique.setdefault((one.season, one.episode), one)
    try:
        episode_rows = [
            (r.id or 0, r.season, r.episode, r.status, r.last_search_outcome, r.last_search_found, r.absorbed_by)
            for r in store.wanted.list_for_followed(row.id, kind="episode")
            if r.season is not None and r.episode is not None
        ]
        season_wanted = store.wanted.list_for_followed(row.id, kind="season")
        season_rows = [(r.id or 0, r.status, r.last_search_outcome, r.last_search_found) for r in season_wanted]
        facts = governing_facts_by_episode(episode_rows, season_rows)
        # A season row speaks for the episodes no row of their own carries, absorbed-linked or not.
        season_facts = governing_facts_by_season(
            (r.id or 0, r.season, r.status, r.last_search_outcome, r.last_search_found)
            for r in season_wanted
            if r.season is not None
        )
        held = _held_torrents(store.wanted.list_for_followed(row.id, kind="episode"), season_wanted)
    except Exception:  # fail-soft: an unreadable queue reads as « never searched »
        log.warning("app.acquisition.completeness_queue_unreadable", followed_id=row.id, exc_info=True)
        facts = {}
        season_facts = {}
        held = {}
    kept_hashes = _kept(kept, held)
    aside = _set_aside(store, row.id)
    owned = ownership.owned_pairs(row.media_ref)
    episodes: list[EpisodeCompleteness] = []
    for (season, number), one in sorted(unique.items()):
        status, outcome, found = facts_of_episode(facts, season_facts, season, number)
        episodes.append(
            EpisodeCompleteness(
                season=season,
                episode=number,
                title=one.title,
                air_date=one.air_date or None,
                state=derive_episode_state(
                    owned=(season, number) in owned,
                    wanted_status=status,
                    last_search_outcome=outcome,
                    last_search_found=found,
                    air_date=_parse_iso(one.air_date),
                    today=today,
                ),
                last_search_outcome=outcome,
            )
        )
        if episodes[-1].state == "acquiring" and _torrent_of(held, season, number) in kept_hashes:
            episodes[-1] = replace(episodes[-1], kept=True)
        # SET ASIDE BY HAND, and not held: an episode the library holds is simply held, whatever was asked.
        if episodes[-1].state != "in_library" and ((season, number) in aside or (season, None) in aside):
            episodes[-1] = replace(episodes[-1], set_aside=True)
    return _with_coming(episodes, coming, row.media_ref), float(max(one.updated_at for one in cached)), source


def _with_coming(episodes: list[EpisodeCompleteness], coming: Coming, ref: MediaRef) -> list[EpisodeCompleteness]:
    """Say of each episode whether something brings it, whatever its ask says.

    Args:
        episodes: The episodes, their state derived from their asks and the library.
        coming: What is on its way.
        ref: The show's ids.

    Returns:
        The episodes, those aired and not held: one brought reads « acquiring » and on its way; one whose season is
        asked and not taken yet is on its way too, and keeps the state its search gives it.
    """
    lacking = [(one.season, one.episode) for one in episodes if one.state not in ("in_library", "announced")]
    taken, on_its_way = brought(coming.taken(ref), lacking), brought(coming.of(ref), lacking)
    return [
        replace(one, state="acquiring" if (one.season, one.episode) in taken else one.state, on_its_way=True)
        if (one.season, one.episode) in on_its_way
        else one
        for one in episodes
    ]


def _governing(rows: Iterable[WantedItem]) -> WantedItem | None:
    """The row that speaks for one unit, as :func:`select_wanted_facts` selects it: open or absorbed, highest id.

    Args:
        rows: The unit's rows.

    Returns:
        The governing row; ``None`` when none is admitted.
    """
    admitted = [one for one in rows if one.status in OPEN_WANTED_STATUSES or one.status == "absorbed"]
    return max(admitted, key=lambda one: one.id or 0, default=None)


def _held_torrents(
    episode_rows: Iterable[WantedItem], season_rows: Iterable[WantedItem]
) -> dict[tuple[int, int | None], str | None]:
    """The torrent the GOVERNING row of each unit holds, lowercase: the one its state is derived from.

    An episode's own governing row speaks before its season's (:func:`facts_of_episode`): grabbed, its own
    torrent; absorbed, its season's; anything else, none — so an episode re-enqueued after its season fell back
    (R6) is judged on its own torrent, never on the pack it left. A season's key is ``(season, None)``.

    Args:
        episode_rows: The follow's episode rows.
        season_rows: The follow's season rows.

    Returns:
        Each unit with a governing row, to its torrent or ``None``.
    """

    def torrent(row: WantedItem | None) -> str | None:
        return row.grabbed_hash.lower() if row is not None and row.status == "grabbed" and row.grabbed_hash else None

    by_season: dict[int, list[WantedItem]] = {}
    for one in season_rows:
        if one.season is not None:
            by_season.setdefault(one.season, []).append(one)
    held: dict[tuple[int, int | None], str | None] = {
        (season, None): torrent(_governing(rows)) for season, rows in by_season.items()
    }
    by_episode: dict[tuple[int, int], list[WantedItem]] = {}
    for one in episode_rows:
        if one.season is not None and one.episode is not None:
            by_episode.setdefault((one.season, one.episode), []).append(one)
    for (season, number), rows in by_episode.items():
        own = _governing(rows)
        if own is not None:
            held[(season, number)] = held.get((season, None)) if own.status == "absorbed" else torrent(own)
    return held


def _set_aside(store: AcquireStore, followed_id: int | None) -> set[tuple[int, int | None]]:
    """The episodes and seasons of a follow a person stopped waiting for.

    Args:
        store: The open acquire store.
        followed_id: The follow's row.

    Returns:
        ``{(season, episode)}``, the episode ``None`` for a whole season; empty when the marks cannot be read
        (logged): the sheet then shows no « Reprendre », and the passes still read the marks themselves.
    """
    if followed_id is None:
        return set()
    try:
        return {(mark.season, mark.episode) for mark in store.set_aside.list_for(followed_id)}
    except Exception:  # fail-soft: marks that cannot be read hide no episode
        log.warning("app.acquisition.completeness_set_aside_unreadable", followed_id=followed_id, exc_info=True)
        return set()


def _torrent_of(held: Mapping[tuple[int, int | None], str | None], season: int, number: int) -> str | None:
    """The torrent an episode's state is derived from: its own governing row's, else its season's.

    Args:
        held: :func:`_held_torrents`'s answer.
        season: The episode's season.
        number: The episode's number.

    Returns:
        The hash, or ``None``.
    """
    return held[(season, number)] if (season, number) in held else held.get((season, None))


def _kept(
    kept: Callable[[Collection[str]], Collection[str]] | None, held: Mapping[tuple[int, int | None], str | None]
) -> set[str]:
    """The held torrents the triage keeps, in one read; none when nothing reads it, nothing is held, or it fails.

    Args:
        kept: The client's read (:func:`episode_states`).
        held: The torrents the follow's rows hold.

    Returns:
        The kept hashes, lowercase.
    """
    hashes = {one for one in held.values() if one is not None}
    if kept is None or not hashes:
        return set()
    try:
        return {one.lower() for one in kept(hashes)}
    except Exception:  # fail-soft: a client that cannot say what it keeps says nothing kept, never hides the episodes
        log.warning("app.acquisition.completeness_kept_unreadable", torrents=len(hashes), exc_info=True)
        return set()


def seasons_of(episodes: list[EpisodeCompleteness]) -> tuple[SeasonCompleteness, ...]:
    """Group episodes by season and tally each, newest season first.

    Args:
        episodes: The episodes :func:`episode_states` derived.

    Returns:
        The seasons.
    """
    by_season: dict[int, list[EpisodeCompleteness]] = {}
    for one in episodes:
        by_season.setdefault(one.season, []).append(one)
    return tuple(
        SeasonCompleteness(
            season=season,
            owned=sum(1 for e in eps if e.state == "in_library"),
            queued=sum(1 for e in eps if e.state in _IN_MOTION),
            total=sum(1 for e in eps if e.state != "announced"),
            announced=sum(1 for e in eps if e.state == "announced"),
            episodes=tuple(eps),
            set_aside=sum(1 for e in eps if e.set_aside),
            on_its_way=sum(1 for e in eps if e.on_its_way),
        )
        for season, eps in sorted(by_season.items(), reverse=True)
    )


class FollowCompleteness:
    """Reads a follow's completeness for an actor allowed to read the follow."""

    def __init__(
        self,
        *,
        open_store: Callable[[], AcquireStore],
        open_ownership: Callable[[], OwnershipReader],
        owner: Callable[[], AccountId],
        today: Callable[[], date] = date.today,
        kept: Callable[[Collection[str]], Collection[str]] | None = None,
        titles: OneTitle | None = None,
        on_its_way: Callable[[], Coming] = lambda: NOTHING_COMING,
    ) -> None:
        """Build the service; nothing is opened until a read.

        Args:
            open_store: Opens the acquire store for one call (closed after it).
            open_ownership: Opens the library's ownership reader for one call (closed after it).
            owner: The account a follow with no requester is the ask of (ruling 9).
            today: Today's date.
            kept: Of the hashes given, those the triage keeps (row 866); ``None`` reads none kept.
            titles: The titles the library says (row 811); without it the follow's own title is said.
            on_its_way: Reads what is on its way; nothing is without it.
        """
        self._on_its_way = on_its_way
        self._titles = titles
        self._open_store = open_store
        self._open_ownership = open_ownership
        self._owner = owner
        self._today = today
        self._kept = kept

    @requires("readFollowCompleteness")
    def read(self, actor: Actor, key: AcquisitionKey) -> Completeness:
        """Read the completeness of the follow *key* names.

        Args:
            actor: Who reads; reads a follow it asked for, or any with ``acquisition.see.others``.
            key: The medium's key.

        Returns:
            The completeness.

        Raises:
            AppNotFound: ``acquisition.not_found`` when no standing follow or request holds the key,
                or the actor may not read it (never a 403: a read is filtered).
            AppConflict: ``follow.ambiguous`` when two rows hold the key.
        """
        with closing(self._open_store()) as store:
            repository = FollowRepository(store)
            try:
                follow = repository.get(key)
            except FollowAmbiguous as exc:
                raise refuse_ambiguous(key) from exc
            if follow is None or follow.removed_at is not None or not follow.readable_by(actor, self._owner()):
                raise refuse_not_found(key)
            row = repository.row(follow.id)
            if row is None:
                raise refuse_not_found(key)
            coming = self._on_its_way()
            with closing(self._open_ownership()) as ownership:
                episodes, refreshed_at, source = episode_states(
                    store, ownership, row, self._today(), self._kept, coming
                )
        return Completeness(
            follow_id=int(follow.id),
            key=follow.key.wire,
            title=row.shown_title
            if self._titles is None
            else self._titles.book().of(row.media_ref, row.kind, row.shown_title),
            kind=row.kind,
            seasons=seasons_of(episodes),
            source=source,
            catalog_refreshed_at=refreshed_at,
        )
