"""Where each title of an exploration list stands: held, held in part, followed, refused.

ONE LOCAL READING for any number of titles, and never a request per title. It is the reading the library makes:
``LiveTitles.holds`` says what is held, ``CatalogueView.library_completeness`` what a held show lacks, the follows and
the account's rejections the rest.

A follow written under a TVDB id alone shares no id with a title the provider names by its TMDB one. The two are
joined by the ids a store holds side by side, and where no store holds that TVDB id, by title, year and kind when
both state them and nothing else fits either. A doubt joins nothing.

A title the library may hold without this reading seeing it is said ``unknown``, never ``missing``: the library could
not be read whole, or it holds a title of that name with no TMDB id, by which the provider's lists name theirs.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING, Literal, Protocol

from personalscraper.acquire.provider_title import ProviderTitle, title_words
from personalscraper.app.accounts.rights import Right
from personalscraper.app.acquisition.follow_repository import FollowRepository
from personalscraper.app.acquisition.model import FollowId
from personalscraper.app.acquisition.refused_titles import Refusals
from personalscraper.app.acquisition.suggestions import media_ref_of, rejection_keys, whole_deck
from personalscraper.app.errors import AppUnavailable
from personalscraper.app.library.listing import open_reader

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.domain import FollowedSeries, FollowKind
    from personalscraper.app.accounts.actor import Actor
    from personalscraper.app.accounts.ids import AccountId
    from personalscraper.app.acquisition.suggestions import RejectionStore
    from personalscraper.app.library.completeness import CatalogueView
    from personalscraper.core.ownership import LiveTitles
    from personalscraper.indexer.library_view import IndexItem, LibraryIndex

__all__ = ["Marked", "Marker", "Possession", "State"]

type Possession = Literal["held", "partial", "missing", "unknown"]
type State = Literal["held", "partial", "followed", "none", "unknown"]


#: The TMDB ids a store holds beside a TVDB id, by kind and TVDB id.
type _Pairs = dict[tuple[str, int], set[int]]


class _Ownership(Protocol):
    """What the library says it holds."""

    def live_titles(self) -> LiveTitles:
        """Read every title held, and whether the library could be read whole."""
        ...

    def close(self) -> None:
        """Release what was opened."""
        ...


@dataclass(frozen=True)
class Marked:
    """Where one title stands for an account.

    Attributes:
        possession: Held, a show held in part, not held, or not known.
        followed: The account follows it.
        followed_by_others: Another account follows it; ``None`` for an account that may not see others' asks.
        refused: The account refused it.
        ids: The ids it is known by: TMDB's, and the library's own for one it holds.
        held_seasons: A show held in part: its seasons held whole.
        total_seasons: The seasons it has out.
        estimated_bytes: A film not held: what a film of the library usually weighs, under the films' size ceiling.
    """

    possession: Possession
    followed: bool
    followed_by_others: bool | None
    refused: bool
    ids: dict[str, int | str]
    held_seasons: int | None = None
    total_seasons: int | None = None
    estimated_bytes: int | None = None

    @property
    def state(self) -> State:
        """The one word a list shows: held before followed, followed before a doubt."""
        if self.possession in ("held", "partial"):
            return self.possession
        if self.followed:
            return "followed"
        return "unknown" if self.possession == "unknown" else "none"


@dataclass(frozen=True)
class _Library:
    """What one reading of the library says of a list.

    Attributes:
        live: What is held, by id.
        rows: The held row of each TMDB id, by kind.
        untold: The years of the held titles with no TMDB id, by kind and name.
        short: The seasons held and out of each held show with an aired episode missing, by row.
        pairs: The TMDB ids its rows hold beside a TVDB id.
        untied: The rows with a TVDB id and no TMDB one: their kind, TVDB id, names and year.
        film_bytes: What a film usually weighs, ``None`` when nothing tells.
        unread: The library could not be read whole.
    """

    live: LiveTitles
    rows: dict[tuple[str, int], IndexItem]
    untold: dict[tuple[str, str], list[int | None]]
    short: dict[int, tuple[int, int]]
    pairs: _Pairs
    untied: list[tuple[str, int, set[str], int | None]]
    film_bytes: int | None
    unread: bool


def _name(title: str) -> str:
    """The form two spellings of one title share."""
    return " ".join(title_words(title))


class Marker:
    """Marks the titles of a list for one account, each store read once."""

    def __init__(
        self,
        *,
        open_store: Callable[[], AcquireStore],
        open_ownership: Callable[[], _Ownership],
        index: LibraryIndex,
        view: CatalogueView,
        rejections: RejectionStore,
        owner: Callable[[], AccountId],
        today: Callable[[], date],
        max_film_bytes: float | None = None,
    ) -> None:
        """Hold the seams; nothing is opened yet.

        Args:
            open_store: Opens the acquire store for one call (closed after it).
            open_ownership: Opens the library's ownership reader for one call (closed after it).
            index: ``library.db``, read-only.
            view: The aired catalogue, crossed with what the library holds.
            rejections: The titles each account refused.
            owner: The account a follow with no requester is the ask of.
            today: Today's date.
            max_film_bytes: The size ceiling of a film, which bounds an estimate; ``None`` for none.
        """
        self._open_store = open_store
        self._open_ownership = open_ownership
        self._index = index
        self._view = view
        self._rejections = rejections
        self._owner = owner
        self._today = today
        self._max_film_bytes = max_film_bytes

    def mark(self, actor: Actor, titles: Sequence[ProviderTitle]) -> tuple[dict[tuple[str, int], Marked], bool]:
        """Say where each title stands.

        Args:
            actor: The reader.
            titles: The titles, as the provider names them.

        Returns:
            The mark of each by ``(kind, tmdb id)``, and whether the library could not be read whole.
        """
        library = self._read_library(titles)
        marks: dict[tuple[str, int], Marked] = {}
        with closing(self._open_store()) as store:
            follows: dict[tuple[str, str, str], list[FollowedSeries]] = {}
            rows = store.follow.list_all()
            for row in rows:
                if row.scope != "follow" or row.removed_at is not None:
                    continue
                for provider, one, kind in rejection_keys(row.media_ref, row.kind):
                    follows.setdefault((kind, provider, one), []).append(row)
            joined = _joined(store, rows, follows, library, titles)
            refused = Refusals(self._rejections.refusals(actor))
            mine: dict[int, bool] = {}
            sees_others = actor.holds(Right.ACQUISITION_SEE_OTHERS)
            for title in titles:
                held_row = library.rows.get(title.key)
                ids: dict[str, int | str] = {"tmdb": title.tmdb_id}
                if held_row is not None:
                    ids.update(held_row.ids)
                known = _with_ids(title, ids)
                followers = {
                    row.id: row
                    for provider, one, kind in rejection_keys(known.ref, known.kind)
                    for row in follows.get((kind, provider, one), ())
                }
                followers.update((row.id, row) for row in joined.get(title.key, ()))
                own = [self._asked_by(actor, store, row, mine) for row in followers.values()]
                possession = _possession(library, known, held_row)
                short = library.short.get(held_row.item_id) if held_row is not None else None
                weighed = title.kind == "movie" and possession in ("missing", "unknown")
                marks[title.key] = Marked(
                    possession,
                    followed=any(own),
                    followed_by_others=(bool(own) and not all(own)) if sees_others else None,
                    refused=bool(refused.of(known)),
                    ids=ids,
                    held_seasons=None if short is None else short[0],
                    total_seasons=None if short is None else short[1],
                    estimated_bytes=library.film_bytes if weighed else None,
                )
        return marks, library.unread

    def _read_library(self, titles: Sequence[ProviderTitle]) -> _Library:
        """Read the library once for a list.

        Args:
            titles: The titles of the list.

        Returns:
            What it says.
        """
        with closing(self._open_ownership()) as ownership:
            live = ownership.live_titles()
        unread = live.unknown is not None
        by_tmdb: dict[tuple[str, int], IndexItem] = {}
        untold: dict[tuple[str, str], list[int | None]] = {}
        short: dict[int, tuple[int, int]] = {}
        pairs: _Pairs = {}
        untied: list[tuple[str, int, set[str], int | None]] = []
        film_bytes = None
        try:
            with open_reader(self._index) as reader:
                for row in reader.live_items():
                    tmdb_id, tvdb_id = row.ids.get("tmdb"), row.ids.get("tvdb")
                    if isinstance(tmdb_id, int) and isinstance(tvdb_id, int):
                        pairs.setdefault((row.kind, tvdb_id), set()).add(tmdb_id)
                    if isinstance(tmdb_id, int):
                        by_tmdb.setdefault((row.kind, tmdb_id), row)
                        continue
                    names = {_name(one) for one in (row.title, row.original_title) if one} - {""}
                    if isinstance(tvdb_id, int):
                        untied.append((row.kind, tvdb_id, names, row.year))
                    for name in names:
                        untold.setdefault((row.kind, name), []).append(row.year)
                listed = [by_tmdb[key] for one in titles if (key := one.key) in by_tmdb and one.kind == "show"]
                if listed:
                    measured = self._view.library_completeness(reader, listed, self._today())
                    short = {
                        item_id: (counts.seasons_held, counts.seasons_out)
                        for item_id, counts in measured.items()
                        if counts.missing > 0
                    }
                film_bytes, _ = reader.typical_sizes()
        except AppUnavailable:
            unread = True
        if film_bytes is not None and self._max_film_bytes is not None:
            film_bytes = min(film_bytes, int(self._max_film_bytes))
        return _Library(live, by_tmdb, untold, short, pairs, untied, film_bytes, unread)

    def _asked_by(self, actor: Actor, store: AcquireStore, row: FollowedSeries, read: dict[int, bool]) -> bool:
        """Whether the account is one of a follow's requesters, asked of the store once.

        Args:
            actor: The account.
            store: The open store.
            row: The follow.
            read: What was already asked, by the follow's row.

        Returns:
            ``True`` when it is.
        """
        assert row.id is not None  # read from the store
        if row.id not in read:
            follow = FollowRepository(store).get_by_id(FollowId(row.id))
            read[row.id] = follow is not None and any(
                one.account_id == actor.account_id for one in follow.requesters_or_owner(self._owner())
            )
        return read[row.id]


def _joined(
    store: AcquireStore,
    rows: Sequence[FollowedSeries],
    follows: dict[tuple[str, str, str], list[FollowedSeries]],
    library: _Library,
    titles: Sequence[ProviderTitle],
) -> dict[tuple[FollowKind, int], list[FollowedSeries]]:
    """Find the listed titles of the follows that are known by a TVDB id alone, no provider asked.

    Args:
        store: The open store.
        rows: Every follow row, standing or not.
        follows: The standing follows, by each id they are known by.
        library: What the library says of the list.
        titles: The titles of the list.

    Returns:
        The follows of each title they are joined to, by ``(kind, tmdb id)``; a follow in doubt is joined to none.
    """
    alone = {
        row.id: row
        for held in follows.values()
        for row in held
        if row.media_ref.tvdb_id is not None and row.media_ref.tmdb_id is None
    }
    if not alone:
        return {}
    pairs = {key: set(ids) for key, ids in library.pairs.items()}
    for kind, ref in (
        *((row.kind, row.media_ref) for row in rows),
        *((card.kind, media_ref_of(card.provider, card.provider_id, card.external_ids)) for card in whole_deck(store)),
    ):
        if ref is not None and ref.tvdb_id is not None and ref.tmdb_id is not None:
            pairs.setdefault((kind, ref.tvdb_id), set()).add(ref.tmdb_id)
    listed = {title.key: title for title in titles}
    # The listed titles a store holds a TVDB id for: none of them is the title of a TVDB id no store pairs.
    paired = {(kind, tmdb_id) for (kind, _), ids in pairs.items() for tmdb_id in ids}
    unpaired = {key: title for key, title in listed.items() if key not in paired}
    joined: dict[tuple[FollowKind, int], list[FollowedSeries]] = {}
    for row in alone.values():
        assert row.media_ref.tvdb_id is not None  # chosen for it
        known = pairs.get((row.kind, row.media_ref.tvdb_id))
        if known is not None:
            # THE IDS SETTLE IT, and two TMDB ids beside one TVDB id settle nothing.
            key = (row.kind, next(iter(known)))
            if len(known) == 1 and key in listed:
                joined.setdefault(key, []).append(row)
            continue
        found = _only_namesake(store, row, rows, library.untied, unpaired)
        if found is not None:
            joined.setdefault(found, []).append(row)
    return joined


def _only_namesake(
    store: AcquireStore,
    row: FollowedSeries,
    rows: Sequence[FollowedSeries],
    untied: Sequence[tuple[str, int, set[str], int | None]],
    listed: dict[tuple[FollowKind, int], ProviderTitle],
) -> tuple[FollowKind, int] | None:
    """Find the one title of a follow's name, year and kind, where nothing else fits on either side.

    Args:
        store: The open store.
        row: A follow known by a TVDB id alone.
        rows: Every follow row.
        untied: The held rows with a TVDB id and no TMDB one.
        listed: The titles of the list no store holds a TVDB id for.

    Returns:
        The title's key; ``None`` when the year or the name is not stated, none fits, or two do.
    """
    assert row.id is not None  # read from the store
    stated = store.follow.get(row.id)
    names = {_name(one) for one in (row.title, row.original_title) if one} - {""}
    if stated is None or stated.year is None:
        return None
    fits = [
        key
        for key, title in listed.items()
        if title.kind == row.kind
        and title.year == stated.year
        and not names.isdisjoint({_name(title.title), _name(title.original_title)})
    ]
    if len(fits) != 1:
        return None
    title = listed[fits[0]]
    either = names | ({_name(title.title), _name(title.original_title)} - {""})
    # A held one of that name and year under another TVDB id fits the listed title as well as the follow does.
    if any(
        kind == row.kind
        and tvdb_id != row.media_ref.tvdb_id
        and year in (None, stated.year)
        and not either.isdisjoint(held)
        for kind, tvdb_id, held, year in untied
    ):
        return None
    namesakes: Counter[str] = Counter()
    for other in rows:
        if other.id is None or other.kind != row.kind:
            continue
        if not names.isdisjoint({_name(other.title), _name(other.original_title or "")}):
            # One medium may hold several rows; a year unknown may be that year.
            full = store.follow.get(other.id)
            if full is not None and full.year in (None, stated.year):
                namesakes[other.media_ref.name] += 1
    return fits[0] if len(namesakes) == 1 else None


def _possession(library: _Library, title: ProviderTitle, held_row: IndexItem | None) -> Possession:
    """Whether the library holds a title; a doubt is said, never « not held »."""
    if held_row is not None and held_row.item_id in library.short:
        return "partial"
    if held_row is not None or library.live.holds(title.kind, title.ref):
        return "held"
    return "unknown" if library.unread or _may_be_held(title, library.untold) else "missing"


def _with_ids(title: ProviderTitle, ids: dict[str, int | str]) -> ProviderTitle:
    """The title under every id it is known by."""
    tvdb, imdb = ids.get("tvdb"), ids.get("imdb")
    return ProviderTitle(
        kind=title.kind,
        tmdb_id=title.tmdb_id,
        title=title.title,
        original_title=title.original_title,
        release_date=title.release_date,
        tvdb_id=tvdb if isinstance(tvdb, int) else None,
        imdb_id=imdb if isinstance(imdb, str) else None,
    )


def _may_be_held(title: ProviderTitle, untold: dict[tuple[str, str], list[int | None]]) -> bool:
    """Whether the library holds a title of that name and year that carries no TMDB id.

    Args:
        title: The title.
        untold: The years of the held titles with no TMDB id, by kind and name.

    Returns:
        ``True`` when one of them may be it.
    """
    for name in (title.title, title.original_title):
        years = untold.get((title.kind, _name(name)), [])
        # A year apart is two catalogues dating one premiere: not known, so it may be it.
        if any(year is None or title.year is None or abs(year - title.year) <= 1 for year in years):
            return True
    return False
