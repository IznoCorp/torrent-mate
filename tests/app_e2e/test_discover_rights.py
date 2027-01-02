"""What each account meets on « Découvrir », the « + » search and a person's, studio's or saga's page, by its rights.

Several accounts, real roles and real sessions against the real server; the metadata provider is the lane's double.
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Final

import pytest

from personalscraper.acquire.domain import FollowedSeries, SourceOutcomeRow, SuggestionRow
from personalscraper.acquire.store import build_acquire_store
from personalscraper.api._contracts import MediaType
from personalscraper.api.metadata._tmdb_catalogue import CatalogueTitle, Credit
from personalscraper.api.metadata._tmdb_explore import CompanyPage, CompanyRecord, PersonRecord
from personalscraper.app.accounts.actor import RoleKind
from personalscraper.app.accounts.ids import AccountId, RoleId
from personalscraper.app.accounts.model import Account, PlexLink, Role
from personalscraper.app.accounts.rights import Right
from personalscraper.app.composition import build_app_services
from personalscraper.app.playback.model import Circle
from personalscraper.app.store.store import AppStore
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.http_v1.session_cookie import SESSION_COOKIE
from personalscraper.i18n import Language
from tests.app_e2e.conftest import AppServer, SearchableClient

if TYPE_CHECKING:
    from playwright.sync_api import BrowserContext, Page, Response

pytestmark = pytest.mark.app_e2e

#: Where a run keeps its screens, for a pull request to show them; none kept without it.
_SCREENS: Final = os.environ.get("APP_E2E_SCREENS")

_SIZES: Final = [(390, 844), (1440, 900)]

_MEMBER: Final = frozenset(
    {
        Right.LIBRARY_READ,
        Right.ACQUISITION_REQUEST,
        Right.ACQUISITION_FOLLOW,
        Right.ACQUISITION_TODO_VIEW,
        Right.ACQUISITION_PILOT_OWN,
        Right.ACQUISITION_PAUSE_OWN,
    }
)

#: The accounts beside the Admin, and what each one's role holds.
_ROLES: Final = {
    "member": _MEMBER,
    "guest": frozenset({Right.LIBRARY_READ}),
    "unshelved": _MEMBER - {Right.LIBRARY_READ},
}

#: What was watched, by the Admin and by the member alike.
_WATCHED: Final = "Invented Harbour"
#: The card the viewing brought, the card the library brought, and the card the Admin's follow alone brought.
_FROM_VIEWING: Final = "Invented Pier"
_FROM_LIBRARY: Final = "Invented Shore"
_FROM_THEIRS: Final = "Invented Reef"
#: The Admin's own follow, which the member is never told of.
_THEIRS: Final = "Invented Lighthouse"


def _card(provider_id: str, title: str, reason: str, seed: str) -> SuggestionRow:
    """One card of the deck.

    Args:
        provider_id: Its TMDB number.
        title: Its title.
        reason: The reason's code.
        seed: The title that brought it.

    Returns:
        The card.
    """
    return SuggestionRow(
        provider="tmdb",
        provider_id=provider_id,
        kind="movie",
        title=title,
        year=2001,
        rating=7.0,
        poster=None,
        reason=reason,  # type: ignore[arg-type]
        seed_key=seed,
        refreshed_at=1,
        external_ids={},
    )


@pytest.fixture(autouse=True)
def _catalogue(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give the lane's provider a person, a studio and a saga: one film the library holds, one it does not.

    Args:
        monkeypatch: Pytest's monkeypatch fixture.
    """
    held = CatalogueTitle(949, MediaType.MOVIE, "Heat", "", "1995-01-01", None, 1.0)
    absent = CatalogueTitle(555, MediaType.MOVIE, "Invented Tide", "", "2001-01-01", None, 1.0)
    credits = {"acting": tuple(Credit(one, ("A part",), "main") for one in (held, absent))}
    answers = {
        "person_record": lambda _self, _id: PersonRecord("Ann Invented", None, None, None, "Acting", credits),
        "saga_films": lambda _self, _id: (held, absent),
        "company_record": lambda _self, _of, _id: CompanyRecord("Invented Studio", None, "FR", "", None, ""),
        "company_page": lambda _self, _of, _id, media, **_asked: (
            CompanyPage((), 0, 0) if media == MediaType.TV else CompanyPage((held, absent), 1, 2)
        ),
    }
    for name, answer in answers.items():
        monkeypatch.setattr(SearchableClient, name, answer, raising=False)


@dataclass
class _Accounts:
    """The accounts of a play, and a page signed in as each.

    Attributes:
        server: The running server.
        context: The test's browser context.
        sessions: Each account's session, « admin » the Admin's.
    """

    server: AppServer
    context: BrowserContext
    sessions: dict[str, str] = field(default_factory=dict)

    def page(self, who: str, path: str, *, width: int = 390, height: int = 844) -> tuple[Page, list[Response]]:
        """Open a page as one account, every refused answer it meets kept.

        Args:
            who: The account.
            path: The address.
            width: The window's width.
            height: Its height.

        Returns:
            The page, and its refusals as they come.
        """
        self.context.clear_cookies()
        self.context.add_cookies([{"name": SESSION_COOKIE, "value": self.sessions[who], "url": self.server.origin}])
        page = self.context.new_page()
        page.set_viewport_size({"width": width, "height": height})
        refused: list[Response] = []
        page.on("response", lambda answer: refused.append(answer) if answer.status == 403 else None)
        page.goto(self.server.origin + path)
        return page, refused


def _seed(config: Config) -> dict[str, str]:
    """Write the accounts, what each watched, the Admin's follow and the deck.

    Args:
        config: The server's configuration.

    Returns:
        A session for each account beside the Admin.
    """
    services = build_app_services(config, Settings(_env_file=None), event_bus=EventBus())  # type: ignore[call-arg]
    try:
        owner = services.credentials.owner_account_id()
        assert owner is not None
        with closing(AppStore(config.app_db_path)) as store:
            for number, (name, rights) in enumerate(_ROLES.items()):
                role = Role(id=RoleId(f"role-{name}"), name=name.title(), kind=RoleKind.ORDINARY, rights=rights)
                store.roles.insert_role(role, now=1.0)
                account = Account(
                    id=AccountId(name),
                    name=name.title(),
                    email=f"{name}@example.org",
                    avatar="",
                    role_id=role.id,
                    password_hash=None,
                    created_at=1.0,
                    updated_at=1.0,
                    language=Language.EN,
                )
                store.accounts.insert_account(account)
                plex = 100 + number
                store.accounts.upsert_plex_link(PlexLink(account.id, plex, str(plex), name, "shared", None, None, 0, 0))
            # The Admin's Plex person is the one the lane's seed linked (Plex id 1).
            for plex, name in ((1, "lane-owner"), (100, "member")):
                person = store.playback.put_person(plex, plex_id=plex, name=name, circle=Circle.FRIEND, now=0)
                store.playback.add_viewing(
                    {
                        "person_id": person,
                        "source": "plex",
                        "kind": "movie",
                        "provider": "tmdb",
                        "provider_id": "777",
                        "title": _WATCHED,
                        "show_title": None,
                        "season": None,
                        "episode": None,
                        "ended_at": time.time() - 86400,
                        "finished": True,
                    }
                )
        sessions = {
            name: services.credentials.open_proven_session(AccountId(name), user_agent="app-e2e").session_token
            for name in _ROLES
        }
    finally:
        services.close()
    with closing(build_acquire_store(config.acquire)) as acquire:
        acquire.follow.add(FollowedSeries(media_ref=MediaRef(tmdb_id=888), title=_THEIRS, added_at=1, kind="movie"))
        acquire.suggestions.replace_deck(
            [
                _card("900", _FROM_LIBRARY, "similar_to_owned", "tmdb:949"),
                _card("902", _FROM_THEIRS, "similar_to_followed", "tmdb:888"),
            ]
        )
        acquire.viewed.replace(
            "movie:tmdb:777", [_card("901", _FROM_VIEWING, "similar_to_viewed", "movie:tmdb:777")], 1
        )
    return sessions


@pytest.fixture
def accounts(app_server: AppServer, context: BrowserContext, test_config: Config) -> Iterator[_Accounts]:
    """The play's accounts over the running server.

    Args:
        app_server: The server.
        context: The browser context.
        test_config: The server's configuration.

    Yields:
        Them.
    """
    sessions = {"admin": app_server.owner_session, **_seed(test_config)}
    yield _Accounts(app_server, context, sessions)


def _keep(page: Page, name: str) -> None:
    """Keep the screen when the run is asked to.

    Args:
        page: The page.
        name: The screen's name.
    """
    if _SCREENS is not None:
        page.wait_for_timeout(600)
        page.screenshot(path=Path(_SCREENS) / f"{name}.png")


def _card_of(page: Page, title: str) -> str:
    """Read one suggestion's row on the list.

    Args:
        page: The page, on « Découvrir ».
        title: The suggestion's title.

    Returns:
        Its words.
    """
    return page.locator('[data-part="suggestion/wrap"]', has_text=title).inner_text()


def _open_panel(page: Page, title: str) -> str:
    """Raise a suggestion's panel and read it.

    Args:
        page: The page, on « Découvrir ».
        title: The suggestion's title.

    Returns:
        The panel's words.
    """
    page.locator('[data-part="suggestion/wrap"]', has_text=title).get_by_text(title).click()
    shown = page.locator("#sheet:is([data-open], [data-docked])")
    shown.get_by_text(title).first.wait_for()
    return shown.inner_text()


def _close_panel(page: Page) -> None:
    """Close the panel and wait until it is gone: a tap on its way out is swallowed.

    Args:
        page: The page, a panel open.
    """
    page.keyboard.press("Escape")
    page.locator("#sheet:is([data-open], [data-docked])").wait_for(state="detached")
    # The panel slides out for 450 ms more.
    page.wait_for_timeout(700)


@pytest.mark.parametrize(("width", "height"), _SIZES)
def test_an_account_without_the_viewings_right_is_never_told_they_are_kept(
    accounts: _Accounts, width: int, height: int
) -> None:
    """Its own viewing still brings its card, which says it was chosen and not from what."""
    page, _ = accounts.page("member", "/discover", width=width, height=height)
    card = _card_of(page, _FROM_VIEWING)
    assert "You might like it." in card and _WATCHED not in card
    _keep(page, f"discover-member-{width}")
    assert "watched" not in _open_panel(page, _FROM_VIEWING).lower()
    _close_panel(page)

    page.locator("[data-discover-header]").click()
    shown = page.locator("#sheet:is([data-open], [data-docked])")
    shown.get_by_text("chosen for you", exact=False).wait_for()
    assert "watched" not in shown.inner_text().lower()
    _close_panel(page)

    # The new seasons, as a device that left the filter there opens them.
    page.evaluate("localStorage.setItem('discover-filter', 'seasons')")
    page.reload()
    page.get_by_text("No new season to propose.").wait_for()
    page.locator("[data-discover-header]").click()
    shown.get_by_text("new season", exact=False).last.wait_for()
    assert "seen" not in shown.inner_text().lower()


def test_the_admin_is_told_what_brought_a_card(accounts: _Accounts) -> None:
    """The right that reads viewings keeps the sentence."""
    page, _ = accounts.page("admin", "/discover")
    assert f"Because you watched {_WATCHED}." in _card_of(page, _FROM_VIEWING)


def test_nothing_another_account_follows_reaches_the_member(accounts: _Accounts) -> None:
    """No card, no count, no name: the deck and its figures are the member's own."""
    page, _ = accounts.page("member", "/discover")
    page.locator('[data-part="suggestion/wrap"]').first.wait_for()
    said = page.locator("body").inner_text()
    assert _FROM_THEIRS not in said and _THEIRS not in said
    assert "0 series and 2 movies to discover" in said
    page.goto(f"{accounts.server.origin}/saga/1?name=Invented")
    page.get_by_text("Invented Tide").wait_for()
    assert "another account" not in page.locator("body").inner_text()


@pytest.mark.parametrize("address", ["/discover", "/add?q=Heat", "/saga/1?name=Invented"])
def test_a_guest_opens_nothing_that_asks_for_a_title(accounts: _Accounts, address: str) -> None:
    """By its address, a page the role does not open answers as one nobody serves, and is refused nothing."""
    page, refused = accounts.page("guest", address)
    page.get_by_text("This address leads nowhere.").last.wait_for()
    page.wait_for_load_state("networkidle")
    assert [answer.url for answer in refused] == []


@pytest.mark.parametrize("address", ["/person/1", "/studio/1"])
def test_a_guest_reads_the_held_titles_alone(accounts: _Accounts, address: str) -> None:
    """No title the library lacks, no figure of what is missing, nothing to come."""
    page, refused = accounts.page("guest", address)
    page.locator('[data-part="screen"]').get_by_text("Heat").first.wait_for()
    said = page.locator('[data-part="screen"]').inner_text()
    assert "Invented Tide" not in said and "to discover" not in said
    assert page.locator('[data-part="explore/meter"]').count() == 0
    assert [answer.url for answer in refused] == []


@pytest.mark.parametrize(("width", "height"), _SIZES)
def test_no_door_to_a_sheet_stands_for_who_does_not_read_the_library(
    accounts: _Accounts, width: int, height: int
) -> None:
    """A suggestion's panel offers no sheet, its poster opens none, and no sheet is read for it."""
    page, refused = accounts.page("unshelved", "/discover", width=width, height=height)
    panel = _open_panel(page, _FROM_LIBRARY)
    assert "Not interested" in panel
    assert "See the sheet" not in panel
    _close_panel(page)

    page.locator('[data-sugmode="poster"]').click()
    page.locator(f'[data-mediasheet="{_FROM_LIBRARY}"]').first.click()
    page.wait_for_timeout(800)
    assert page.evaluate("location.pathname") == "/discover"

    # The pile, whose card a desktop completes from the sheet.
    page.locator('[data-sugmode="deck"]').click()
    page.locator('[data-part="deck/card"]').first.wait_for()
    page.wait_for_load_state("networkidle")
    # A sheet read ahead of any gesture answers in silence; one a card draws would not.
    asked = [answer.url for answer in refused if "/api/v1/media/" in answer.url and "ahead=true" not in answer.url]
    assert asked == []
    _keep(page, f"deck-unshelved-{width}")


@pytest.mark.parametrize(("width", "height"), _SIZES)
def test_a_sheet_opened_by_its_address_answers_as_one_nobody_serves(
    accounts: _Accounts, width: int, height: int
) -> None:
    """It drew the sheet's frame over « your role does not hold the right »."""
    page, refused = accounts.page("unshelved", "/media/tmdb/949?kind=movie", width=width, height=height)
    page.get_by_text("This address leads nowhere.").last.wait_for()
    page.wait_for_load_state("networkidle")
    assert "does not hold the right" not in page.locator("body").inner_text()
    assert [answer.url for answer in refused if "/api/v1/media/" in answer.url] == []
    _keep(page, f"sheet-unshelved-{width}")


@pytest.mark.parametrize(("width", "height"), _SIZES)
def test_a_missing_source_names_no_secret_to_who_does_not_read_the_configuration(
    accounts: _Accounts, test_config: Config, width: int, height: int
) -> None:
    """The member is told no suggestion can come; the Admin, what is missing and where."""
    with closing(build_acquire_store(test_config.acquire)) as acquire:
        acquire.suggestions.replace_deck([])
        acquire.viewed.forget(["movie:tmdb:777"])
    page, _ = accounts.page("member", "/discover", width=width, height=height)
    note = page.locator('[data-part="empty-state"]')
    note.wait_for()
    assert note.inner_text().strip() == "No suggestion can come."
    _keep(page, f"no-source-member-{width}")
    page.close()

    page, _ = accounts.page("admin", "/discover", width=width, height=height)
    page.get_by_text("Secrets and access", exact=False).first.wait_for()


def test_a_refused_source_sends_the_member_to_no_page_it_does_not_open(
    a_recommender: None, accounts: _Accounts, test_config: Config
) -> None:
    """The refusal is said to both; where the key is saved, to the Admin alone."""
    with closing(build_acquire_store(test_config.acquire)) as acquire:
        acquire.suggestions.record_outcomes([SourceOutcomeRow("trakt", "refused", 401, int(time.time()))])
    page, _ = accounts.page("member", "/discover")
    note = page.locator('[data-part="discover/source-refused"]')
    note.wait_for()
    assert "refuses our key" in note.inner_text()
    assert "Settings" not in note.inner_text()
    _keep(page, "source-refused-member-390")
    page.close()

    page, _ = accounts.page("admin", "/discover")
    page.get_by_text("Settings › Secrets and access", exact=False).wait_for()
