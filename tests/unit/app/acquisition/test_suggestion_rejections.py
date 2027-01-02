"""K3-G7's rejection store in ``app.db`` (O-9 A), and the titles a card's reason names.

The store is the environment's real ``app`` store on ``tmp_path`` (its migrations run); the deck is a
real acquire store; the library's index is a fake reader, save where the reader's own choice between
a film and a show is what is tested.
"""

from __future__ import annotations

from collections.abc import Collection, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, nullcontext
from dataclasses import replace
from pathlib import Path

import pytest

from personalscraper.acquire.domain import FollowedSeries, FollowRequester, SuggestionReason, SuggestionRow
from personalscraper.acquire.events import SuggestionsChanged
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.app.accounts.actor import Actor, RoleKind
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.model import Account
from personalscraper.app.accounts.rights import WRITE_RIGHTS, Right
from personalscraper.app.acquisition.rejection_repository import AccountRejections
from personalscraper.app.acquisition.suggestions import Suggestions
from personalscraper.app.errors import AppForbidden, AppNotFound, RefusalCode
from personalscraper.app.store.store import AppStore
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.indexer.library_view import IndexUnavailable, LibraryIndex
from tests.fixtures.acquire_rows import remove_follow_row
from tests.unit.app.library.world import FixtureIndex

_KEY = ("tmdb", "1", "show")
_OTHER_KEY = ("tmdb", "1", "movie")
_MINE = "account-mine"
_THEIRS = "account-theirs"
_OWNER = "account-owner"


def _actor(account: str = _MINE, *, read_only: bool = False, see_others: bool = False) -> Actor:
    """An actor of an account holding ``acquisition.request``, and ``acquisition.see.others`` when asked."""
    return Actor(
        account_id=account,
        name=account,
        role_id="household",
        role_kind=RoleKind.ORDINARY,
        role_rights=frozenset({Right.ACQUISITION_REQUEST, *({Right.ACQUISITION_SEE_OTHERS} if see_others else set())}),
        ceiling=InstanceCeiling(forbidden=WRITE_RIGHTS if read_only else frozenset(), read_only=read_only),
    )


@pytest.fixture
def app_store(tmp_path: Path) -> Iterator[AppStore]:
    """A real ``app.db`` holding two accounts.

    Args:
        tmp_path: Pytest's temporary directory.

    Yields:
        The store.
    """
    store = AppStore(tmp_path / "app.db")
    for account in (_MINE, _THEIRS):
        store.accounts.insert_account(
            Account(
                id=account,
                name=account,
                email=f"{account}@example.org",
                avatar="",
                role_id="household",
                password_hash=None,
                created_at=1.0,
                updated_at=1.0,
            )
        )
    try:
        yield store
    finally:
        store.close()


@pytest.fixture
def acquire(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """A real ``acquire.db`` to seed the deck and the follows in.

    Args:
        tmp_path: Pytest's temporary directory.

    Yields:
        The store.
    """
    store = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield store
    finally:
        store.close()


class _Item:
    """An index row, as far as a title is read off it."""

    def __init__(self, item_id: int, title: str, kind: str) -> None:
        self.item_id = item_id
        self.title = title
        self.kind = kind


class _Index:
    """A fake library reader: the titles it holds, by ``(provider, provider_id)``, as films.

    ``gone`` names the titles no live file holds any more: their rows stay in the index.
    """

    def __init__(self, titles: Mapping[tuple[str, str], str | tuple[str, ...]], *, gone: Collection[str] = ()) -> None:
        self.rows = {key: [named] if isinstance(named, str) else list(named) for key, named in titles.items()}
        self.gone = set(gone)
        self.asked: list[tuple[str, str]] = []
        self._held: dict[int, str] = {}

    def holders(self, provider: str, provider_id: str, kind: str | None = None) -> list[_Item]:
        """The rows of one kind bearing one provider id, live or not."""
        self.asked.append((provider, provider_id))
        items = []
        for title in self.rows.get((provider, provider_id), []):
            item_id = len(self._held) + 1
            self._held[item_id] = title
            items.append(_Item(item_id, title, "movie"))
        return [item for item in items if kind in (None, item.kind)]

    def live_folders(self, item_ids: Sequence[int]) -> dict[int, set[str]]:
        """The folders of the rows' live files: none for a title that is gone."""
        return {one: {"1:films/x"} for one in item_ids if self._held[one] not in self.gone}


class _Library:
    """A fake ownership reader of a library that owns none of the deck's titles."""

    def owns(self, media_ref: MediaRef, **_: object) -> bool:
        """No film is held."""
        return False

    def owned_pairs(self, media_ref: MediaRef) -> set[tuple[int, int]]:
        """No episode is held."""
        return set()

    def holds_show(self, media_ref: MediaRef) -> bool:
        """No show is held."""
        return False

    def close(self) -> None:
        """Nothing to release."""


def _unreadable() -> AbstractContextManager[_Index]:
    """An index that cannot be read."""
    raise IndexUnavailable("no index")


def _service(
    tmp_path: Path,
    app_store: AppStore,
    index: _Index | None = None,
    *,
    readable: bool = True,
    bus: EventBus | None = None,
) -> Suggestions:
    """The service over the test's two stores and a fake library."""
    held = index if index is not None else _Index({})
    return Suggestions(
        open_store=lambda: build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db")),
        open_ownership=_Library,  # type: ignore[arg-type]
        open_index=(lambda: nullcontext(held)) if readable else _unreadable,  # type: ignore[arg-type,return-value]
        cursor_key=lambda: b"k" * 32,
        owner=lambda: _OWNER,
        rejections=AccountRejections(app_store),
        bus=bus if bus is not None else EventBus(),
    )


def _row(provider_id: str, reason: SuggestionReason, seed_key: str, kind: str = "show") -> SuggestionRow:
    """A deck row."""
    return SuggestionRow(
        provider="tmdb",
        provider_id=provider_id,
        kind=kind,  # type: ignore[arg-type]
        title=f"Title {provider_id}",
        year=2021,
        rating=8.1,
        poster=None,
        reason=reason,
        seed_key=seed_key,
        refreshed_at=1_800_000_000,
    )


def _follow(
    acquire: ConcreteAcquireStore, title: str, ref: MediaRef, *, asked_by: str | None, scope: str = "follow"
) -> int:
    """Store one show's row, asked for by ``asked_by`` (``None``: no requester, the owner's)."""
    row = acquire.follow.add(FollowedSeries(media_ref=ref, title=title, added_at=1, kind="show"))
    if asked_by is not None:
        requester = FollowRequester(
            followed_id=row,
            account_id=asked_by,
            via=scope,
            floor=None,
            paused=False,
            since=2,  # type: ignore[arg-type]
        )
        acquire.requesters.save_follow(
            row,
            [requester],
            removed_at=None,
            min_resolution=None,
            active=True,
            scope=scope,  # type: ignore[arg-type]
        )
    return row


def _titles_told(tmp_path: Path, app_store: AppStore, actor: Actor, index: _Index | None = None) -> tuple[str, ...]:
    """The titles the reason of the deck's one card names to ``actor``; none when the card is not served."""
    cards = _service(tmp_path, app_store, index).read(actor, None).items
    return cards[0].reason_titles if cards else ()


class TestTheStore:
    """``suggestion_rejection``: one row per account and title."""

    def test_a_rejection_is_the_accounts_own(self, app_store: AppStore) -> None:
        """Another account's rejection never counts."""
        app_store.suggestion_rejections.add(_MINE, _KEY, now=1.0)

        assert app_store.suggestion_rejections.rejected(_MINE, [_KEY, _OTHER_KEY]) == {_KEY}
        assert app_store.suggestion_rejections.rejected(_THEIRS, [_KEY]) == set()

    def test_adding_twice_holds_one_row_and_removing_says_whether_it_held_one(self, app_store: AppStore) -> None:
        """A rejection is a state; the removal tells whether there was one."""
        app_store.suggestion_rejections.add(_MINE, _KEY, now=1.0)
        app_store.suggestion_rejections.add(_MINE, _KEY, now=2.0)

        assert app_store.suggestion_rejections.remove(_MINE, _KEY) is True
        assert app_store.suggestion_rejections.remove(_MINE, _KEY) is False
        assert app_store.suggestion_rejections.rejected(_MINE, [_KEY]) == set()

    def test_no_key_asked_is_no_key_answered(self, app_store: AppStore) -> None:
        """An empty page asks nothing of the table."""
        assert app_store.suggestion_rejections.rejected(_MINE, []) == set()

    def test_a_deleted_account_takes_its_rejections_with_it(self, app_store: AppStore, tmp_path: Path) -> None:
        """``ON DELETE CASCADE``: no row outlives its account."""
        app_store.suggestion_rejections.add(_MINE, _KEY, now=1.0)
        connection = app_store._ensure_open()

        connection.execute("DELETE FROM account WHERE id = ?", (_MINE,))

        assert connection.execute("SELECT COUNT(*) FROM suggestion_rejection").fetchone()[0] == 0


class TestTheDoorInProcess:
    """An in-process caller is refused what an HTTP one is."""

    @pytest.mark.parametrize("act", ["reject", "undo_rejection"])
    def test_a_read_only_instance_refuses_the_write(self, app_store: AppStore, tmp_path: Path, act: str) -> None:
        """403 before any store is opened."""
        with pytest.raises(AppForbidden) as refused:
            getattr(_service(tmp_path, app_store), act)(_actor(read_only=True), "show:tmdb:1")

        assert refused.value.code is RefusalCode.INSTANCE_FORBIDDEN_WRITE


class TestADeckThatMovesIsAnnounced:
    """A rejection made or taken back is said on the bus, naming the one account whose deck moved."""

    def test_a_rejection_and_its_undo_are_announced_and_a_repeat_is_not(
        self, app_store: AppStore, acquire: ConcreteAcquireStore, tmp_path: Path
    ) -> None:
        """``SuggestionsChanged`` once per move, the actor's account alone."""
        acquire.suggestions.replace_deck([_row("1", "similar_to_owned", "tmdb:9")])
        bus = EventBus()
        changed: list[SuggestionsChanged] = []
        bus.subscribe(SuggestionsChanged, changed.append)
        service = _service(tmp_path, app_store, bus=bus)

        service.reject(_actor(), "show:tmdb:1")
        service.reject(_actor(), "show:tmdb:1")
        service.undo_rejection(_actor(), "show:tmdb:1")
        with pytest.raises(AppNotFound):
            service.undo_rejection(_actor(), "show:tmdb:1")

        assert [one.account_ids for one in changed] == [(_MINE,), (_MINE,)]


class TestATitleOfSeveralIds:
    """A title refused is refused under every id it is known by."""

    def test_a_card_refused_under_a_slug_stays_away_under_its_number(
        self, app_store: AppStore, acquire: ConcreteAcquireStore, tmp_path: Path
    ) -> None:
        """The next deck brings it from another source; its undo brings it back."""
        slug = replace(
            _row("the-show", "similar_to_owned", "tmdb:9"),
            provider="trakt",
            external_ids={"tmdb": "41", "tvdb": "42"},
        )
        acquire.suggestions.replace_deck([slug])
        service = _service(tmp_path, app_store)
        service.reject(_actor(), "show:trakt:the-show")
        acquire.suggestions.replace_deck([_row("41", "similar_to_owned", "tmdb:9")])
        assert service.read(_actor(), None).items == ()
        assert len(service.read(_actor(_THEIRS), None).items) == 1

        service.undo_rejection(_actor(), "show:trakt:the-show")
        assert len(service.read(_actor(), None).items) == 1

    def test_a_card_refused_from_an_exploration_page_is_not_suggested(
        self, app_store: AppStore, acquire: ConcreteAcquireStore, tmp_path: Path
    ) -> None:
        """Refused by its TMDB id; the card bears a slug and that id beside it."""
        app_store.suggestion_rejections.add(_MINE, ("tmdb", "41", "show"), now=1.0)
        slug = replace(_row("the-show", "similar_to_owned", "tmdb:9"), provider="trakt", external_ids={"tmdb": "41"})
        acquire.suggestions.replace_deck([slug])
        assert _service(tmp_path, app_store).read(_actor(), None).items == ()


class TestTheReasonsTitles:
    """The reason names the seed by its title, read where the seed lives."""

    def test_a_followed_seed_is_named_by_its_follows_title(
        self, app_store: AppStore, acquire: ConcreteAcquireStore, tmp_path: Path
    ) -> None:
        """``similar_to_followed``: the follow's own title."""
        _follow(acquire, "Silo", MediaRef(tvdb_id=81189), asked_by=_MINE)
        acquire.suggestions.replace_deck([_row("1", "similar_to_followed", "tvdb:81189")])

        (card,) = _service(tmp_path, app_store).read(_actor(), None).items

        assert card.reason_titles == ("Silo",)

    def test_a_followed_seed_with_no_title_is_named_by_its_id(
        self, app_store: AppStore, acquire: ConcreteAcquireStore, tmp_path: Path
    ) -> None:
        """An old follow holds no title: the reason still says which one it is."""
        _follow(acquire, "", MediaRef(tvdb_id=81189), asked_by=_MINE)
        acquire.suggestions.replace_deck([_row("1", "similar_to_followed", "tvdb:81189")])

        (card,) = _service(tmp_path, app_store).read(_actor(), None).items

        assert card.reason_titles == ("tvdb:81189",)

    def test_an_owned_seed_is_named_by_the_librarys_title_read_once(
        self, app_store: AppStore, acquire: ConcreteAcquireStore, tmp_path: Path
    ) -> None:
        """``similar_to_owned``: the library's title, through the index, once per seed of a page."""
        index = _Index({("tmdb", "603"): "The Matrix"})
        acquire.suggestions.replace_deck([_row(n, "similar_to_owned", "tmdb:603", "movie") for n in ("1", "2")])

        cards = _service(tmp_path, app_store, index).read(_actor(), None).items

        assert [card.reason_titles for card in cards] == [("The Matrix",), ("The Matrix",)]
        assert index.asked == [("tmdb", "603")]

    def test_a_row_of_the_other_kind_under_the_same_number_names_nothing(
        self, app_store: AppStore, acquire: ConcreteAcquireStore, tmp_path: Path
    ) -> None:
        """TMDB numbers films and shows apart: a show's seed is never named by a film's title."""
        acquire.suggestions.replace_deck([_row("1", "similar_to_owned", "tmdb:603", "show")])

        (card,) = _service(tmp_path, app_store, _Index({("tmdb", "603"): "The Matrix"})).read(_actor(), None).items

        assert card.reason_titles == ()

    def test_a_show_seed_is_named_beside_a_film_that_bears_its_number(
        self, app_store: AppStore, acquire: ConcreteAcquireStore, tmp_path: Path
    ) -> None:
        """Over a real index, whose films come first for a TMDB number when no kind is asked."""
        library = FixtureIndex(tmp_path / "library.db")
        library.episodes(library.item("The Show", kind="show", tmdb="603"), 1, [1])
        library.movie_file(library.item("The Film", tmdb="603"))
        library.conn.close()
        acquire.suggestions.replace_deck([_row("1", "similar_to_owned", "tmdb:603", "show")])
        service = Suggestions(
            open_store=lambda: build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db")),
            open_ownership=_Library,  # type: ignore[arg-type]
            open_index=LibraryIndex(library.path).reader,
            cursor_key=lambda: b"k" * 32,
            owner=lambda: _OWNER,
            rejections=AccountRejections(app_store),
            bus=EventBus(),
        )

        (card,) = service.read(_actor(), None).items

        assert card.reason_titles == ("The Show",)

    def test_a_seed_nobody_holds_any_more_names_no_title(
        self, app_store: AppStore, acquire: ConcreteAcquireStore, tmp_path: Path
    ) -> None:
        """A medium deleted: no title is guessed; a follow gone suggests nothing any more."""
        acquire.suggestions.replace_deck(
            [_row("1", "similar_to_followed", "tvdb:1"), _row("2", "similar_to_owned", "imdb:tt0000001")]
        )

        cards = _service(tmp_path, app_store).read(_actor(), None).items

        assert [(card.provider_id, card.reason_titles) for card in cards] == [("2", ())]

    def test_an_unreadable_index_names_no_title_and_serves_the_deck(
        self, app_store: AppStore, acquire: ConcreteAcquireStore, tmp_path: Path
    ) -> None:
        """The words lose their title, never the reader their cards."""
        acquire.suggestions.replace_deck([_row("1", "similar_to_owned", "tmdb:603")])

        (card,) = _service(tmp_path, app_store, readable=False).read(_actor(), None).items

        assert card.reason_titles == ()


class TestWhoIsToldASeedsTitle:
    """A followed seed is named only to a reader of that follow (DESIGN § 2.3), while it stands."""

    @pytest.fixture(autouse=True)
    def _card(self, acquire: ConcreteAcquireStore) -> None:
        """One card, suggested after the show ``tvdb:81189``."""
        acquire.suggestions.replace_deck([_row("1", "similar_to_followed", "tvdb:81189")])

    @pytest.mark.parametrize("scope", ["follow", "request"])
    def test_another_accounts_ask_suggests_nothing(
        self, app_store: AppStore, acquire: ConcreteAcquireStore, tmp_path: Path, scope: str
    ) -> None:
        """Neither another account's follow nor its one-off request brings a card."""
        _follow(acquire, "Silo", MediaRef(tvdb_id=81189), asked_by=_THEIRS, scope=scope)

        assert _service(tmp_path, app_store).read(_actor(), None).items == ()

    def test_nor_to_a_reader_of_every_acquisition(
        self, app_store: AppStore, acquire: ConcreteAcquireStore, tmp_path: Path
    ) -> None:
        """To read what others ask is not to share their taste."""
        _follow(acquire, "Silo", MediaRef(tvdb_id=81189), asked_by=_THEIRS)

        assert _service(tmp_path, app_store).read(_actor(see_others=True), None).items == ()

    def test_a_follow_with_no_requester_is_read_as_the_owners(
        self, app_store: AppStore, acquire: ConcreteAcquireStore, tmp_path: Path
    ) -> None:
        """A row written before the model is the owner's: told to them, to no other."""
        _follow(acquire, "Silo", MediaRef(tvdb_id=81189), asked_by=None)

        assert _titles_told(tmp_path, app_store, _actor(_OWNER)) == ("Silo",)
        assert _titles_told(tmp_path, app_store, _actor()) == ()

    @pytest.mark.parametrize("see_others", [False, True])
    def test_a_removed_follow_is_named_to_no_one(
        self, app_store: AppStore, acquire: ConcreteAcquireStore, tmp_path: Path, see_others: bool
    ) -> None:
        """Nobody follows it any more: « vous suivez » would be false."""
        row = _follow(acquire, "Silo", MediaRef(tvdb_id=81189), asked_by=_MINE)
        remove_follow_row(acquire, row, now=3)

        assert _titles_told(tmp_path, app_store, _actor(see_others=see_others)) == ()

    @pytest.mark.parametrize("see_others", [False, True])
    def test_a_one_off_request_is_not_a_follow(
        self, app_store: AppStore, acquire: ConcreteAcquireStore, tmp_path: Path, see_others: bool
    ) -> None:
        """A request row follows nothing, whoever reads it."""
        _follow(acquire, "Silo", MediaRef(tvdb_id=81189), asked_by=_MINE, scope="request")

        assert _titles_told(tmp_path, app_store, _actor(see_others=see_others)) == ()


class TestAnOwnedSeedIsStillHeld:
    """An owned seed is named only while a live file holds it."""

    @pytest.fixture(autouse=True)
    def _card(self, acquire: ConcreteAcquireStore) -> None:
        """One card, suggested after the film ``tmdb:603``."""
        acquire.suggestions.replace_deck([_row("1", "similar_to_owned", "tmdb:603", "movie")])

    def test_a_row_with_no_live_file_names_nothing(self, app_store: AppStore, tmp_path: Path) -> None:
        """The index keeps a deleted medium's row; the reason does not say the reader has it."""
        index = _Index({("tmdb", "603"): "The Matrix"}, gone={"The Matrix"})

        assert _titles_told(tmp_path, app_store, _actor(), index) == ()

    def test_the_live_row_names_it_beside_a_dead_one(self, app_store: AppStore, tmp_path: Path) -> None:
        """Two rows under one id: the title is the one a live file holds."""
        index = _Index({("tmdb", "603"): ("Old row", "The Matrix")}, gone={"Old row"})

        assert _titles_told(tmp_path, app_store, _actor(), index) == ("The Matrix",)


def test_the_refresh_reads_each_account_s_rejections_apart(app_store: AppStore) -> None:
    """One set per account that rejected anything, every id of each title."""
    rejections = app_store.suggestion_rejections
    rejections.add(_MINE, ("tmdb", "1", "movie"), now=1.0, also=[("tvdb", "2", "movie")])
    rejections.add(_THEIRS, ("tmdb", "3", "show"), now=1.0)

    assert sorted(rejections.by_account(), key=len) == [
        {("tmdb", "3", "show")},
        {("tmdb", "1", "movie"), ("tvdb", "2", "movie")},
    ]
