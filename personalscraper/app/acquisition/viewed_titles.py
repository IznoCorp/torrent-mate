"""The titles an account watched on Plex, as the seeds of its suggestions (2027-01-02).

Read from ``app.db``'s viewings of the account's own Plex person, named by the ids the viewing and its Plex item
carry, never by a title: a viewing no id names is no seed. Which title is a seed, and how heavy, is
:func:`personalscraper.acquire.viewed_seeds.weigh`'s. An account with no Plex link, or cut, has none.
"""

from __future__ import annotations

import json
from datetime import date
from typing import TYPE_CHECKING, Any

from personalscraper.acquire.viewed_seeds import TRIED_EPISODES, Viewed, weigh
from personalscraper.acquire.viewed_suggestions import ViewedSeed, viewed_keys
from personalscraper.app.playback.history import MARKED_S, OWNER_ACCOUNT, OWNER_SHOWS_SETTING, item_ids
from personalscraper.app.playback.service import people_of
from personalscraper.core.identity import MediaRef

if TYPE_CHECKING:
    from collections.abc import Iterator

    from personalscraper.acquire.catalogue import CatalogueStore
    from personalscraper.app.store.store import AppStore

__all__ = ["episodes_seen", "seen_titles", "viewed_seeds", "watched_by_accounts"]


def viewed_seeds(store: AppStore, account_id: str, catalogue: CatalogueStore, *, now: float) -> list[ViewedSeed]:
    """Read the seeds of one account's suggestions.

    Args:
        store: The environment's ``app.db``.
        account_id: The account.
        catalogue: The aired catalogue.
        now: Epoch seconds.

    Returns:
        Its seeds, the heaviest first, the latest watched first among equals.
    """
    rows = store.playback.watched(people_of(store, account_id), marked_within=MARKED_S)
    if not rows:
        return []
    item_ids = store.playback.every_item_id()
    today = date.fromtimestamp(now)
    seeds: list[ViewedSeed] = []
    for kind, ref, viewings, title in _titles(rows, item_ids):
        aired = None
        if kind == "show":
            for provider, number in (("tvdb", ref.tvdb_id), ("tmdb", ref.tmdb_id)):
                aired = None if number is None else catalogue.aired_numbers(provider, str(number), today)
                if aired is not None:
                    break
        weighed = weigh(kind, viewings, aired, now=now)
        if weighed is not None:
            seeds.append(ViewedSeed(ref, "movie" if kind == "movie" else "show", *weighed, title))
    return sorted(seeds, key=lambda seed: (seed.weight, -seed.watched_at, seed.key))


def seen_titles(store: AppStore, account_id: str) -> set[str]:
    """Name the titles an account has seen, which are no suggestion to it: a mark by hand says it as a viewing does.

    A film given up is not seen, nor a show of which no more than :data:`TRIED_EPISODES` episodes were watched.

    Args:
        store: The environment's ``app.db``.
        account_id: The account.

    Returns:
        The names :func:`~personalscraper.acquire.viewed_suggestions.viewed_keys` gives each, under every id known.
    """
    return {
        name
        for kind, names, count in _seen(store, account_id)
        if count > (0 if kind == "movie" else TRIED_EPISODES)
        for name in names
    }


def episodes_seen(store: AppStore, account_id: str) -> dict[str, int]:
    """Count the episodes an account has seen of each show, a mark by hand included.

    Args:
        store: The environment's ``app.db``.
        account_id: The account.

    Returns:
        The count by each of the show's names, as ``viewed_keys`` gives them; the larger when two readings say it.
    """
    counts: dict[str, int] = {}
    for kind, names, count in _seen(store, account_id):
        if kind == "show":
            counts.update((name, max(count, counts.get(name, 0))) for name in names)
    return counts


def _seen(store: AppStore, account_id: str) -> Iterator[tuple[str, set[str], int]]:
    """Read what an account has seen of each title.

    The server's owner is also told by Plex's own count of each show, which holds marks its history has no row of.

    Args:
        store: The environment's ``app.db``.
        account_id: The account.

    Yields:
        ``(kind, names, count)``: its episodes seen, or 1 for a film seen to its end; a show may come twice.
    """
    people = people_of(store, account_id)
    if any(one.id in people and one.server_account_id == OWNER_ACCOUNT for one in store.playback.people()):
        for guids, count in json.loads(store.settings.setting(OWNER_SHOWS_SETTING) or "[]"):
            counted = _ref(dict(item_ids(tuple(guids))))
            if counted is not None:
                yield "show", viewed_keys(counted, "show"), count
    rows = store.playback.watched(people, marked_within=MARKED_S)
    if not rows:
        return
    for kind, ref, viewings, _ in _titles(rows, store.playback.every_item_id()):
        done = {(one.season, one.episode) for one in viewings if one.finished or one.marked}
        yield kind, set(viewed_keys(ref, kind)), len(done)


def _titles(
    rows: list[tuple[Any, ...]], item_ids: dict[str, dict[str, str]]
) -> list[tuple[str, MediaRef, list[Viewed], str]]:
    """Group viewings by the film or show they are of: every group two ids join is one title.

    Args:
        rows: The viewings, as the repository reads them.
        item_ids: The ids of each Plex item.

    Returns:
        ``(kind, ids, viewings, title)`` of each title some id names.
    """
    groups: list[tuple[str, dict[str, str], list[Viewed], list[tuple[float, str]]]] = []
    of: dict[str, int] = {}
    for viewing_kind, provider, provider_id, item, season, episode, at, marked, finished, title in rows:
        kind = "movie" if viewing_kind == "movie" else "show"
        ids = dict(item_ids.get(item, {})) if item else {}
        if provider and provider_id:
            ids[provider] = provider_id
        ref = _ref(ids)
        if ref is None or at is None:
            continue
        names = viewed_keys(ref, kind)
        joined = sorted({of[name] for name in names if name in of})
        if not joined:
            joined = [len(groups)]
            groups.append((kind, {}, [], []))
        target = groups[joined[0]]
        for other in joined[1:]:
            _, their_ids, their_views, their_titles = groups[other]
            target[1].update(their_ids)
            target[2].extend(their_views)
            target[3].extend(their_titles)
            their_views.clear()
            for name, number in of.items():
                if number == other:
                    of[name] = joined[0]
        target[1].update(ids)
        target[2].append(Viewed(season or 0, episode or 0, float(at), bool(marked), bool(finished)))
        target[3].append((float(at), title or ""))
        for name in names:
            of[name] = joined[0]
    return [
        (kind, ref, views, max(titles)[1])
        for kind, ids, views, titles in groups
        if views and (ref := _ref(ids)) is not None
    ]


def _ref(ids: dict[str, str]) -> MediaRef | None:
    """Read the ids that are well formed.

    Args:
        ids: Provider → id.

    Returns:
        Them; ``None`` when none is.
    """
    tvdb, tmdb = (int(v) if (v := ids.get(name, "")).isascii() and v.isdigit() else None for name in ("tvdb", "tmdb"))
    imdb = ids.get("imdb") if ids.get("imdb", "").startswith("tt") else None
    if tvdb is None and tmdb is None and imdb is None:
        return None
    return MediaRef(tvdb_id=tvdb, tmdb_id=tmdb, imdb_id=imdb)


def watched_by_accounts(store: AppStore, catalogue: CatalogueStore, *, now: float) -> list[list[ViewedSeed]]:
    """Read every account's seeds, for the job that asks the recommenders.

    Args:
        store: The environment's ``app.db``.
        catalogue: The aired catalogue.
        now: Epoch seconds.

    Returns:
        The seeds of each account that has some.
    """
    return [seeds for one in store.accounts.accounts() if (seeds := viewed_seeds(store, one.id, catalogue, now=now))]
