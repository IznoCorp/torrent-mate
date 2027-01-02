"""« Découvrir » and the title search on the built client, read as an Admin, a member and a guest.

Each account has its own Plex watchlist and its own follows, the library holds one show in part, and the providers
answer from invented tables. Media are told by their provider identifiers alone.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import closing
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

import pytest

from personalscraper.acquire.domain import FollowedSeries, FollowRequester, SuggestionRow
from personalscraper.acquire.store import build_acquire_store
from personalscraper.api.metadata._base import MediaDetails, MediaType, SearchResult
from personalscraper.app.accounts.actor import RoleKind
from personalscraper.app.accounts.ids import AccountId, RoleId
from personalscraper.app.accounts.model import Account, Role
from personalscraper.app.composition import build_app_services
from personalscraper.app.store.store import AppStore
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.http_v1.session_cookie import SESSION_COOKIE
from personalscraper.http_v1.standalone import build_standalone_v1_app
from personalscraper.i18n import Language
from tests.app_e2e.conftest import AppServer, SeededLibrary, running, seed
from tests.app_e2e.several_world import MEMBER_RIGHTS
from tests.unit.app.library.world import FakeClient

if TYPE_CHECKING:
    from playwright.sync_api import BrowserContext, Page

pytestmark = pytest.mark.app_e2e

_LIBRARY: Final = SeededLibrary(movie="The Salt Ledger", show="Harbour of Glass")

#: A show followed from a card that knew it by TMDB alone, under the title that card said.
_TIDE_TMDB: Final = 7001
_TIDE_TVDB: Final = 88001

#: A title too long for one line, with no poster and no synopsis.
_LONG: Final = "The Extraordinarily Protracted Chronicle of the Lighthouse Keeper Who Counted Every Passing Cormorant"


class _Tables(FakeClient):
    """A metadata provider answering from invented tables."""

    def __init__(self, films: list[SearchResult], found: list[SearchResult], **held: Any) -> None:
        """Hold the rows a title search answers.

        Args:
            films: The films it searches.
            found: The shows it searches.
            held: The tables of the sheets.
        """
        super().__init__(**held)
        self.films, self.found_shows = films, found

    def _matching(self, rows: list[SearchResult], title: str) -> list[SearchResult]:
        """Answer the rows whose title holds what is typed.

        Args:
            rows: The table.
            title: What is typed.

        Returns:
            The rows.

        Raises:
            ConnectionError: When the provider is down.
        """
        if self.down:
            raise ConnectionError("provider down")
        return [row for row in rows if title.casefold() in row.title.casefold()]

    def search_movie(self, title: str, year: int | None = None, max_pages: int | None = None) -> list[SearchResult]:
        """Search the films.

        Args:
            title: What is typed.
            year: The year searched.
            max_pages: The pages asked.

        Returns:
            The rows.
        """
        return self._matching(self.films, title)

    def search_tv(self, title: str, year: int | None = None, max_pages: int | None = None) -> list[SearchResult]:
        """Search the shows, as TMDB names it.

        Args:
            title: What is typed.
            year: The year searched.
            max_pages: The pages asked.

        Returns:
            The rows.
        """
        return self._matching(self.found_shows, title)

    def search_series(self, title: str, year: int | None = None) -> list[SearchResult]:
        """Search the shows, as TVDB names it.

        Args:
            title: What is typed.
            year: The year searched.

        Returns:
            The rows.
        """
        return self._matching(self.found_shows, title)

    def search_multi(self, title: str) -> list[SearchResult]:
        """Search both kinds.

        Args:
            title: What is typed.

        Returns:
            The rows.
        """
        return self._matching([*self.films, *self.found_shows], title)


def _film(number: int, title: str) -> SearchResult:
    """Spell one film of TMDB.

    Args:
        number: Its id.
        title: Its title.

    Returns:
        The row.
    """
    return SearchResult(provider="tmdb", provider_id=str(number), title=title, year=2001, media_type=MediaType.MOVIE)


class _Providers:
    """TMDB and TVDB, from tables."""

    def __init__(self) -> None:
        """Hold the invented media."""
        films = [
            _film(949, _LIBRARY.movie),
            _film(950, "The Salt Marsh"),
            _film(951, _LONG),
            *(_film(2000 + one, f"Ledger Number {one:02d}") for one in range(30)),
        ]
        tide = SearchResult(
            provider="tvdb",
            provider_id=str(_TIDE_TVDB),
            title="The Tide Tables",
            year=2019,
            media_type=MediaType.TV,
            external_ids={"tmdb": str(_TIDE_TMDB)},
        )
        glass = SearchResult(
            provider="tvdb", provider_id="404040", title=_LIBRARY.show, year=2022, media_type=MediaType.TV
        )
        sheet = MediaDetails(
            provider="tvdb", provider_id="404040", title=_LIBRARY.show, year=2022, overview="", external_ids={}
        )
        self.tmdb = _Tables(films, [])
        self.tvdb = _Tables([], [tide, glass], shows={"404040": sheet})

    def get(self, provider: str) -> _Tables:
        """Return one client.

        Args:
            provider: ``"tmdb"`` or ``"tvdb"``.

        Returns:
            It.
        """
        return self.tmdb if provider == "tmdb" else self.tvdb


def _card(number: int, title: str, kind: str = "movie") -> SuggestionRow:
    """Spell one card of the deck or of a watchlist.

    Args:
        number: Its TMDB id.
        title: Its title.
        kind: ``"movie"`` or ``"show"``.

    Returns:
        The row.
    """
    return SuggestionRow(
        provider="tmdb",
        provider_id=str(number),
        kind=kind,  # type: ignore[arg-type]
        title=title,
        year=2001,
        rating=None,
        poster=None,
        reason="popular_now",
        seed_key=f"tmdb:{number}",
        refreshed_at=1,
        details_at=1,
    )


@dataclass(frozen=True)
class World:
    """A running server and who reads it.

    Attributes:
        server: The server.
        sessions: ``admin``, ``member`` and ``guest``, each its session token.
        providers: The invented providers, to be silenced.
    """

    server: AppServer
    sessions: dict[str, str]
    providers: _Providers


def _accounts(config: Config) -> tuple[str, dict[str, str]]:
    """Add the member and the guest, and open each a session.

    Args:
        config: The server's configuration.

    Returns:
        The owner's account id, and the sessions of the two others.
    """
    services = build_app_services(config, Settings(_env_file=None), event_bus=EventBus())  # type: ignore[call-arg]
    try:
        owner = services.credentials.owner_account_id()
        assert owner is not None
        with closing(AppStore(config.app_db_path)) as store:
            store.roles.insert_role(
                Role(id=RoleId("role-member"), name="Member", kind=RoleKind.ORDINARY, rights=MEMBER_RIGHTS), now=1.0
            )
            for name, role in (("member", "role-member"), ("guest", "plex-guest")):
                store.accounts.insert_account(
                    Account(
                        id=AccountId(name),
                        name=name.title(),
                        email=f"{name}@example.org",
                        avatar="",
                        role_id=RoleId(role),
                        password_hash=None,
                        created_at=1.0,
                        updated_at=1.0,
                        language=Language.EN,
                    )
                )
        return str(owner), {
            name: services.credentials.open_proven_session(AccountId(name), user_agent="app-e2e").session_token
            for name in ("member", "guest")
        }
    finally:
        services.close()


def _stores(config: Config, owner: str) -> None:
    """Write the deck, each account's watchlist and the follows of two accounts.

    Args:
        config: The server's configuration.
        owner: The Admin's account id.
    """
    deck = [_card(3000 + one, f"Proposal {one:02d}") for one in range(45)]
    deck.insert(1, _card(951, _LONG))
    watch = {
        owner: [_card(949, _LIBRARY.movie), _card(4001, "Admin Wishes")],
        "member": [_card(949, _LIBRARY.movie), _card(4002, "Member Wishes"), _card(4003, "Another Wish")],
    }
    with closing(build_acquire_store(config.acquire)) as store:
        store.suggestions.replace_deck(deck)
        now = int(time.time())
        for ref, title, kind, asker in (
            (MediaRef(tmdb_id=_TIDE_TMDB), "Les Tables des Marees", "show", owner),  # french-ok: a provider's title
            (MediaRef(tmdb_id=950), "The Salt Marsh", "movie", "member"),
        ):
            follow = store.follow.add(
                FollowedSeries(media_ref=ref, title=title, added_at=now, kind=kind, year=2019)  # type: ignore[arg-type]
            )
            asks = [FollowRequester(follow, AccountId(asker), via="follow", floor=None, paused=False, since=now)]
            store.requesters.save_follow(
                follow, asks, removed_at=None, min_resolution=None, active=True, scope="follow"
            )
    with closing(AppStore(config.app_db_path)) as app:
        for account, rows in watch.items():
            with app.immediate():
                app.plex_watchlist.replace(
                    account,
                    [
                        SuggestionRow(**{**vars(row), "id": place, "reason": "on_plex_watchlist"})
                        for place, row in enumerate(rows, 1)
                    ],
                )


@pytest.fixture
def world(test_config: Config, published_client: Any) -> Iterator[World]:
    """A seeded server with three accounts, each with a watchlist and follows of their own.

    Args:
        test_config: The synthetic configuration on a fresh data directory.
        published_client: The served folder.

    Yields:
        The world.
    """
    config = test_config.model_copy(update={"web": test_config.web.model_copy(update={"cookie_secure": False})})
    admin = seed(config, _LIBRARY)
    owner, others = _accounts(config)
    _stores(config, owner)
    providers = _Providers()
    app = build_standalone_v1_app(
        config,
        Settings(_env_file=None),  # type: ignore[call-arg]
        event_bus=EventBus(),
        interface=published_client,
        providers=providers,  # type: ignore[arg-type]
    )
    with running(app) as origin:
        yield World(
            AppServer(origin=origin, owner_session=admin, library=_LIBRARY), {"admin": admin, **others}, providers
        )


def _as(context: BrowserContext, world: World, who: str, path: str) -> Page:
    """Open an address signed in as one account.

    Args:
        context: The browser context.
        world: The world.
        who: ``admin``, ``member`` or ``guest``.
        path: The address.

    Returns:
        The page.
    """
    context.add_cookies([{"name": SESSION_COOKIE, "value": world.sessions[who], "url": world.server.origin}])
    page = context.new_page()
    page.goto(world.server.origin + path)
    return page


def _card_said(page: Page, title: str) -> str:
    """Read what one search result's card says.

    Args:
        page: The add screen.
        title: Its title.

    Returns:
        The card's words.
    """
    card = page.locator('[data-part="result/list"] [data-part="card"]').filter(has_text=title)
    card.wait_for()
    return card.inner_text()


def _plex_list(page: Page) -> None:
    """Choose the reader's Plex list in « Découvrir »'s filter, as a list.

    Args:
        page: « Découvrir ».
    """
    page.locator("[data-sugmode=list]").click()
    # The filter offers the list once the deck's figures are read.
    page.locator('#sugitems [data-part="card"]').first.wait_for()
    page.locator("[data-discover-filter-pill]").click()
    page.locator('[data-discover-kind="plex"]').first.click()
    page.locator("#sugitems").get_by_text("It is on your Plex watchlist.").first.wait_for()


def _titles(page: Page) -> list[str]:
    """Read the titles « Découvrir »'s list holds.

    Args:
        page: « Découvrir ».

    Returns:
        The titles, in order.
    """
    return page.locator('#sugitems [data-part="card/title"]').all_inner_texts()


def test_a_show_followed_under_its_other_identifier_is_said_followed(world: World, context: BrowserContext) -> None:
    """Followed by its TMDB id, found by TVDB under another title: its card read as a show to add."""
    page = _as(context, world, "admin", "/add?q=tables")

    assert "Already followed" in _card_said(page, "The Tide Tables")


def test_each_account_reads_the_follows_that_are_its_own(world: World, context: BrowserContext) -> None:
    """One follow of the member's, one of the Admin's: each is told as it may be."""
    admin = _as(context, world, "admin", "/add?q=salt")
    assert "Followed by Member" in _card_said(admin, "The Salt Marsh")
    assert "Already in the library" in _card_said(admin, _LIBRARY.movie)

    context.clear_cookies()
    member = _as(context, world, "member", "/add?q=salt")
    assert "Already followed" in _card_said(member, "The Salt Marsh")
    member.goto(world.server.origin + "/add?q=tables")
    assert "follow" not in _card_said(member, "The Tide Tables").casefold()


@pytest.mark.parametrize(
    ("who", "held"),
    [
        ("admin", ["Admin Wishes", _LIBRARY.movie]),
        ("member", ["Member Wishes", "Another Wish", _LIBRARY.movie]),
    ],
)
def test_the_plex_list_is_the_readers_own_and_counts_what_it_holds(
    world: World, context: BrowserContext, who: str, held: list[str]
) -> None:
    """The pill's figure is the number of titles under it, the one the library holds said so."""
    page = _as(context, world, who, "/discover")
    _plex_list(page)

    assert _titles(page) == held
    assert page.locator("[data-discover-filter-pill]").inner_text().endswith(str(len(held)))
    assert "In the library" in page.locator('#sugitems [data-part="card"]').filter(has_text=_LIBRARY.movie).inner_text()


def test_a_title_of_the_plex_list_stays_on_it_once_added(world: World, context: BrowserContext) -> None:
    """It left the list and its figure at the tap, then came back at the next visit."""
    page = _as(context, world, "member", "/discover")
    _plex_list(page)
    asked = page.locator('#sugitems [data-part="card"]').filter(has_text="Member Wishes")

    asked.locator('[data-part="card/body"]').click()
    page.locator("[data-follow]:visible").wait_for()
    # A tap on a panel still rising is not taken for a choice.
    page.wait_for_timeout(1_000)
    page.locator("[data-follow]:visible").click()
    asked.filter(has_text="Followed").wait_for()

    assert sorted(_titles(page)) == sorted(["Member Wishes", "Another Wish", _LIBRARY.movie])
    assert page.locator("[data-discover-filter-pill]").inner_text().endswith("3")
    asked.locator('[data-part="card/body"]').click()
    page.get_by_text("Not interested").last.wait_for()
    assert page.locator("[data-follow]:visible").count() == 0


def test_the_count_line_names_the_kind_filtered_in_the_readers_language(world: World, context: BrowserContext) -> None:
    """An English reader read the French value the switch keeps for itself."""
    page = _as(context, world, "member", "/add?q=tables")
    _card_said(page, "The Tide Tables")

    page.locator('[data-part="view/switch"] button').filter(has_text="Shows").first.click()

    page.locator('[data-part="result/count"]').filter(has_text="filtered on “Shows”").wait_for()


def test_a_card_of_the_pile_is_named_in_the_readers_language(world: World, context: BrowserContext) -> None:
    """A screen reader heard French in an English application."""
    page = _as(context, world, "member", "/discover")
    page.locator("[data-sugmode=deck]").click()

    opener = page.locator('[data-part="deck/card"][data-depth="0"] [data-mediasheet]')

    assert opener.get_attribute("aria-label") == "Sheet for Proposal 00"


def test_a_guest_meets_neither_the_tab_nor_the_search(world: World, context: BrowserContext) -> None:
    """An account that may ask for nothing reads both addresses as ones that lead nowhere."""
    page = _as(context, world, "guest", "/discover")
    page.get_by_text("Address not found").first.wait_for()
    assert page.locator('a[href="/discover"]').count() == 0

    page.goto(world.server.origin + "/add?q=salt")
    page.get_by_text("Address not found").first.wait_for()
    assert page.locator('[data-part="result/list"]').count() == 0


def test_a_provider_that_does_not_answer_is_said_never_as_nothing_found(world: World, context: BrowserContext) -> None:
    """TMDB silent: the search says so and offers to ask again."""
    world.providers.tmdb.down = True
    page = _as(context, world, "member", "/add?q=salt")

    page.get_by_text("The metadata provider is not answering").wait_for()

    assert page.get_by_text("No result for").count() == 0


def test_back_from_a_sheet_gives_each_list_back_where_it_was(world: World, context: BrowserContext) -> None:
    """The deck's list and a search read to its second page, a long title among them, at a phone's width."""
    page = _as(context, world, "member", "/discover")
    page.locator("[data-sugmode=list]").click()
    page.locator("#sugitems").get_by_text(_LONG).wait_for()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    for address, port, posters, nth in (
        (None, "#port", '#sugitems [data-part="card/poster"]', 18),
        (
            "/add?q=ledger",
            '[data-part="screen"] [data-part="viewport"]',
            '[data-part="result/list"] [data-part="card/poster"]',
            25,
        ),
    ):
        if address is not None:
            page.goto(world.server.origin + address)
            page.locator('[data-part="result/more"]').click()
        poster = page.locator(posters).nth(nth)
        poster.scroll_into_view_if_needed()
        page.wait_for_timeout(500)
        place = f"document.querySelector('{port}').scrollTop"
        left_at, held = page.evaluate(place), page.locator(posters).count()

        poster.click()
        page.wait_for_url("**/media/**")
        page.go_back()

        page.locator(posters).nth(nth).wait_for()
        page.wait_for_timeout(1_000)
        assert (page.evaluate(place), page.locator(posters).count()) == (left_at, held)
