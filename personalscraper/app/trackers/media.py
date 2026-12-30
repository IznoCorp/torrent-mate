"""Which medium a torrent is, and the title the engine composes for it (K5 DESIGN §§ 2.3, 2.5).

The acquisition that grabbed a hash (``wanted.grabbed_hash``) names its medium: its follow's title,
its season and episode, its provider ids. The composed title of an obligation falls back to the name
of the file the dispatch filed.

ONE TITLE PER MEDIUM (row 811): a follow whose medium the library holds is said with the library's title
here as on every screen. Every read of this package names a follow through :func:`follow_title`, so the
library's titles are given to this module once, by the composition (:func:`say_library_titles`), instead
of being threaded through each of the five readers that call it.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Final

from personalscraper.acquire.film_release import other_film_taken
from personalscraper.app.acquisition.model import AcquisitionKey
from personalscraper.app.errors import AppBadRequest
from personalscraper.core.identity import MediaRef

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.domain import WantedItem
    from personalscraper.app.library.one_title import MediumKind, OneTitle

__all__ = [
    "HeldMedium",
    "asked_title",
    "composed_title",
    "follow_title",
    "held_instead",
    "ids_of",
    "ids_of_keys",
    "library_title",
    "say_library_titles",
    "shares_an_id",
    "taken_instead",
    "wanted_by_hash",
]


@dataclass(frozen=True)
class HeldMedium:
    """The medium a grabbed torrent holds, when something says it better than the request that took it.

    Attributes:
        title: Its title; ``None`` when nothing gives one.
        ids: Its provider ids, if any.
    """

    title: str | None
    ids: MediaRef | None


#: The titles the library says, given by the composition; ``None`` until then (a follow reads its own title).
_library_titles: OneTitle | None = None


def say_library_titles(titles: OneTitle | None) -> None:
    """Give this package the titles the library says (row 811); ``None`` takes them back.

    Args:
        titles: The reader of the library's titles.
    """
    global _library_titles
    _library_titles = titles


#: The extensions dropped from a filed file's name when it stands for the title.
_VIDEO_EXTENSIONS: Final = frozenset({".mkv", ".mp4", ".avi"})


def wanted_by_hash(store: AcquireStore, hashes: Iterable[str]) -> dict[str, WantedItem]:
    """Read the acquisition that grabbed each hash, whatever its status.

    A season pack held by several rows reads as the season's, else as the oldest row's.

    Args:
        store: The open store.
        hashes: Info hashes, in any letter case.

    Returns:
        Lower-case hash → wanted row; a hash nothing grabbed is absent.
    """
    found: dict[str, WantedItem] = {}
    for item in store.wanted.list_by_grabbed_hashes(hashes):
        info_hash = (item.grabbed_hash or "").lower()
        held = found.get(info_hash)
        if held is None or (item.kind == "season" and held.kind != "season"):
            found[info_hash] = item
    return found


def follow_title(store: AcquireStore, followed_id: int | None) -> str | None:
    """Read the title a follow's medium is said with: the library's when it holds it, else the follow's own.

    Args:
        store: The open store.
        followed_id: The follow, if any.

    Returns:
        The title, else the follow's original one; ``None`` with no follow, or one with neither: the torrent's own name
        then says more than an id.
    """
    if followed_id is None:
        return None
    follow = store.follow.get(followed_id)
    if follow is None:
        return None
    held = None if _library_titles is None else _library_titles.book().held(follow.media_ref, follow.kind)
    return held or follow.title.strip() or (follow.original_title or "").strip() or None


def asked_title(store: AcquireStore, followed_id: int | None) -> str | None:
    """Say what a follow asked for, where nothing else names it: :func:`follow_title`, else the medium's id.

    Args:
        store: The open store.
        followed_id: The follow, if any.

    Returns:
        Its name, never blank; ``None`` with no follow.
    """
    if (title := follow_title(store, followed_id)) is not None or followed_id is None:
        return title
    follow = store.follow.get(followed_id)
    return None if follow is None else follow.shown_title


def library_title(media_key: str | None, kind: MediumKind | None) -> str | None:
    """Read the library's title of a medium named by its key alone.

    Args:
        media_key: The medium's ``<provider>:<id>`` wire key, if any.
        kind: A film or a show; ``None`` when nothing says it.

    Returns:
        The title; ``None`` when the library holds no such medium.
    """
    return None if _library_titles is None else _library_titles.book().held(ids_of(media_key), kind)


def library_poster(ref: MediaRef | None, kind: MediumKind) -> str | None:
    """Read the poster file the library's folder of a medium holds.

    Args:
        ref: The medium, if known.
        kind: A film or a show.

    Returns:
        Its address; ``None`` when no folder of that medium holds one.
    """
    return None if _library_titles is None else _library_titles.book().poster(ref, kind)


def held_instead(store: AcquireStore, wanted: WantedItem | None, since: str | None) -> str | None:
    """Say which medium a torrent's corrected folder holds in place of the one it was grabbed for.

    Args:
        store: The open store.
        wanted: The acquisition that grabbed the torrent, if any.
        since: The medium its folder holds since a correction, by key (``CorrectedMedia.key_of``).

    Returns:
        *since*; ``None`` where nothing was corrected, or the correction gave back the medium asked for, which the
        acquisition says better.
    """
    held = ids_of(since)
    if held is None or wanted is None:
        return since
    follow = store.follow.get(wanted.followed_id)
    asked = [wanted.media_ref, *([] if follow is None else [follow.media_ref])]
    return None if any(shares_an_id(held, one) for one in asked) else since


def shares_an_id(one: MediaRef, other: MediaRef) -> bool:
    """Say whether two references name one id of the same provider.

    Args:
        one: A reference.
        other: Another.

    Returns:
        ``True`` when a provider's id is set on both and equal.
    """
    return any(
        mine is not None and mine == theirs
        for mine, theirs in ((one.tvdb_id, other.tvdb_id), (one.tmdb_id, other.tmdb_id), (one.imdb_id, other.imdb_id))
    )


def taken_instead(store: AcquireStore, wanted: WantedItem | None) -> str | None:
    """Name the film a grabbed torrent carries when it is not the one it was grabbed for.

    A torrent is named by what it holds: « Avatar » of 2009, taken for « Avatar 5 », is not said to be « Avatar 5 ».

    Args:
        store: The open store.
        wanted: The acquisition that grabbed the torrent, if any.

    Returns:
        What its release names, or ``None`` when it contradicts nothing.
    """
    if wanted is None or wanted.kind != "movie" or wanted.grabbed_hash is None:
        return None
    provenance = store.provenance.by_hash(wanted.grabbed_hash)
    if provenance is None:
        return None
    return other_film_taken(
        provenance.release_name, store.follow.get(wanted.followed_id), store.follow.card(wanted.followed_id)
    )


def composed_title(
    store: AcquireStore, wanted: WantedItem | None, dispatched_path: str | None, held: HeldMedium | None = None
) -> str | None:
    """Compose an obligation's title.

    ``"<title> S01E10"`` for an episode, ``"<title> S01"`` for a season pack, the title alone for a
    film; else the filed file's name without its video extension. A torrent that holds another medium than the
    one asked for is titled by it, with the same season and episode.

    Args:
        store: The open store.
        wanted: The acquisition that grabbed the torrent, if any.
        dispatched_path: Where the dispatch filed the files, if it did.
        held: The medium it holds, when a correction or its identification says it (``CorrectedMediaRead.held``).

    Returns:
        The title, or ``None`` when neither names one.
    """
    if held is None and (other := taken_instead(store, wanted)) is not None:
        return other
    if held is not None:
        title = held.title
    else:
        title = None if wanted is None else follow_title(store, wanted.followed_id)
    if wanted is not None and title is not None:
        if wanted.season is not None and wanted.episode is not None:
            return f"{title} S{wanted.season:02d}E{wanted.episode:02d}"
        if wanted.season is not None:
            return f"{title} S{wanted.season:02d}"
        return title
    if not dispatched_path:
        return None
    path = PurePosixPath(dispatched_path)
    return (path.stem if path.suffix.lower() in _VIDEO_EXTENSIONS else path.name) or None


def ids_of(media_key: str | None) -> MediaRef | None:
    """Read the provider ids a tunnel's key names.

    Args:
        media_key: The ``<provider>:<id>`` wire key, if any.

    Returns:
        The reference, ``None`` with no key or one that names no provider id.
    """
    if media_key is None:
        return None
    try:
        return AcquisitionKey.parse(media_key).ref()
    except AppBadRequest:
        return None


def ids_of_keys(keys: Iterable[str]) -> MediaRef | None:
    """Read the provider ids a medium's keys name, all together.

    Args:
        keys: Its ``<provider>:<id>`` wire keys, one a provider.

    Returns:
        The reference holding each; ``None`` when none names a provider id.
    """
    refs = [ref for key in sorted(keys) if (ref := ids_of(key)) is not None]
    if not refs:
        return None
    return MediaRef(
        tvdb_id=next((ref.tvdb_id for ref in refs if ref.tvdb_id is not None), None),
        tmdb_id=next((ref.tmdb_id for ref in refs if ref.tmdb_id is not None), None),
        imdb_id=next((ref.imdb_id for ref in refs if ref.imdb_id is not None), None),
    )
