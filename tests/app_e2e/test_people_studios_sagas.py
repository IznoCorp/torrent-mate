"""A person's, a studio's and a saga's pages on the built application, against the real server.

The provider is a double holding invented people and companies; the library holds part of what they list, a show in
part, and two accounts follow different titles.
"""

from __future__ import annotations

import os
import re
import sqlite3
import time
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

import pytest

from personalscraper.acquire.catalogue import CatalogueEpisode, CatalogueStore
from personalscraper.api._contracts import ApiError, MediaType
from personalscraper.api.metadata._base import CastMember, MediaDetails, NamedRef
from personalscraper.api.metadata._tmdb_catalogue import CatalogueTitle, Credit
from personalscraper.api.metadata._tmdb_explore import CompanyPage, CompanyRecord, PersonRecord
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.http_v1.session_cookie import SESSION_COOKIE
from personalscraper.http_v1.standalone import build_standalone_v1_app
from tests.app_e2e.conftest import OfflineProviders, SearchableClient, SeededLibrary, running, seed
from tests.app_e2e.several_world import Downloads, Several
from tests.unit.app.library.world import FixtureIndex

if TYPE_CHECKING:
    from playwright.sync_api import Browser, BrowserContext, Page

pytestmark = pytest.mark.app_e2e

PHONE: Final = {"width": 390, "height": 844}
DESKTOP: Final = {"width": 1440, "height": 900}

LONG_NAME: Final = "Wilhelmina-Constance Aberravanderquist de la Montagne-Pellissier"
LONG_TITLE: Final = "The Extraordinarily Protracted Chronicle of the Lighthouse Keeper's Unanswered Correspondence"

#: The person the tests read, the one a sheet leads on to, and one with hundreds of titles.
PERSON: Final = 7
DIRECTOR: Final = 8
PROLIFIC: Final = 9
SMALL_STUDIO: Final = 60
LARGE_STUDIO: Final = 61
#: Small enough to be read whole, over several pages.
CROWD_STUDIO: Final = 62
SAGA: Final = 50


def _film(tmdb_id: int, released: str | None, title: str | None = None) -> CatalogueTitle:
    """One invented film of the provider, with no poster."""
    return CatalogueTitle(tmdb_id, MediaType.MOVIE, title or f"Invented Film {tmdb_id}", "", released, None, 1.0)


def _show(tmdb_id: int, released: str | None, title: str | None = None) -> CatalogueTitle:
    """One invented show of the provider, with no poster."""
    return CatalogueTitle(tmdb_id, MediaType.TV, title or f"Invented Show {tmdb_id}", "", released, None, 1.0)


#: 101 held, 102 followed by the owner, 103 followed by the member, 104 neither, 105 to come, 106 undated.
FILMS: Final = (
    _film(101, "2001-03-01"),
    _film(102, "2002-03-01"),
    _film(103, "2003-03-01"),
    _film(104, "2004-03-01", LONG_TITLE),
    _film(105, "2099-01-01"),
    _film(106, None),
    _film(107, "2000-03-01"),
)
#: Held in part.
SHOW: Final = _show(501, "2010-01-01", "Invented Harbour")
#: An appearance in a small part, set aside at the foot of a person's page.
WALK_ON: Final = _film(300, "1990-01-01")
#: Sixty films of one crowd, for a list that scrolls.
CROWD: Final = tuple(_film(200 + n, f"19{40 + n % 60:02d}-05-{1 + n % 28:02d}") for n in range(60))
#: Three hundred and fifty films, ten a day: a page of twenty ends inside a day.
CATALOGUE: Final = tuple(
    _film(1000 + n, f"{2000 - n // 120:04d}-{12 - (n // 10) % 12:02d}-{28 - (n // 10) % 3:02d}") for n in range(350)
)


class Posed(SearchableClient):
    """TMDB, posed: any title's sheet, three people, three studios and a saga."""

    #: ``None``, or the status every exploration read fails with.
    silent: int | None = None
    #: Seconds an exploration read waits before it answers.
    slow: float = 0.0
    #: Whether a page of a studio repeats the last title of the page before it, as a list sorted by day may.
    repeating: bool = False

    def _answering(self) -> None:
        """Wait, then fail where the provider is silent."""
        time.sleep(self.slow)
        if self.silent is not None:
            raise ApiError(provider="tmdb", http_status=self.silent, message="no answer")

    def _details(self, tmdb_id: str, kind: str, known: CatalogueTitle | None) -> MediaDetails:
        """The sheet of any title: its director, one actor, its studios and its saga."""
        return MediaDetails(
            provider="tmdb",
            provider_id=tmdb_id,
            title=known.title if known else f"Invented {tmdb_id}",
            year=int(known.release_date[:4]) if known and known.release_date else None,
            overview="",
            external_ids={},
            directors=["Dora Invented"],
            director_refs=[NamedRef(DIRECTOR, "Dora Invented")],
            cast=[CastMember(name=LONG_NAME, role="A part", portrait_url=None, person_id=PERSON)],
            studios=[NamedRef(SMALL_STUDIO, "Invented Pictures"), NamedRef(LARGE_STUDIO, "Invented Worldwide")],
            collection=NamedRef(SAGA, "The Invented Saga") if kind == "movie" else None,
        )

    def get_movie(self, movie_id: str | int) -> MediaDetails:
        """Answer any film, with the people and companies its sheet leads to."""
        known = next((one for one in (*FILMS, *CROWD, *CATALOGUE) if one.tmdb_id == int(movie_id)), None)
        posed = self._details(str(movie_id), "movie", known)
        held = self.movies.get(str(movie_id))
        if held is None:
            return posed
        linked = ("directors", "director_refs", "cast", "studios", "collection")
        return replace(held, **{name: getattr(posed, name) for name in linked})

    def get_tv(self, provider_id: str | int) -> MediaDetails:
        """Answer any show."""
        return self.shows.get(str(provider_id)) or self._details(str(provider_id), "show", SHOW)

    def person_record(self, person_id: int) -> PersonRecord:
        """One of the three people."""
        self._answering()
        if person_id == PERSON:
            acted = tuple(Credit(one, ("A part",), "main") for one in (*FILMS, SHOW, *CROWD))
            acted = (*acted, Credit(WALK_ON, ("A voice",), "minor"))
            return PersonRecord(LONG_NAME, None, "1970-01-01", None, "Acting", {"acting": acted}, "female")
        if person_id == DIRECTOR:
            made = tuple(Credit(one, ("Director",), "main") for one in FILMS)
            return PersonRecord("Dora Invented", None, None, None, "Directing", {"directing": made})
        if person_id == PROLIFIC:
            many = tuple(Credit(one, ("A part",), "main") for one in CATALOGUE)
            return PersonRecord("Priya Invented", None, None, None, "Acting", {"acting": many})
        raise ApiError(provider="tmdb", http_status=404, message="nobody")

    def saga_films(self, saga_id: int) -> tuple[CatalogueTitle, ...]:
        """The saga: the six films."""
        self._answering()
        return FILMS

    def company_record(self, of: str, company_id: int) -> CompanyRecord:
        """One of the three studios."""
        self._answering()
        names = {SMALL_STUDIO: "Invented Pictures", LARGE_STUDIO: "Invented Worldwide", CROWD_STUDIO: "Invented Crowd"}
        name = names[company_id]
        return CompanyRecord(name, None, "FR", "", None, "")

    def company_page(self, of: str, company_id: int, media_type: MediaType, **asked: Any) -> CompanyPage:
        """One page of a studio's titles, by date, the undated last."""
        self._answering()
        every = {SMALL_STUDIO: (*FILMS, SHOW), CROWD_STUDIO: CROWD}.get(company_id, CATALOGUE)
        after, until, year = asked.get("released_from"), asked.get("released_to"), asked.get("year")
        rows = [
            one
            for one in every
            if one.media_type == media_type
            and (after is None or (one.release_date or "") >= after)
            and (until is None or (one.release_date is not None and one.release_date <= until))
            and (year is None or (one.release_date or "").startswith(str(year)))
        ]
        dated = sorted(
            (one for one in rows if one.release_date),
            key=lambda one: str(one.release_date),
            reverse=not asked.get("ascending"),
        )
        rows = dated + [one for one in rows if not one.release_date]
        page = asked.get("page", 1)
        shown = rows[(page - 1) * 20 : page * 20]
        if self.repeating and page > 1 and shown:
            shown = [rows[(page - 1) * 20 - 1], *shown[:-1]]
        return CompanyPage(tuple(shown), -(-len(rows) // 20), len(rows))


class Providers(OfflineProviders):
    """The lane's providers, TMDB posed."""

    def __init__(self) -> None:
        """Hold the posed TMDB beside the lane's TVDB."""
        super().__init__()
        self.tmdb = Posed(movies=dict(self._clients["tmdb"].movies))
        self._clients["tmdb"] = self.tmdb


@dataclass
class Explored:
    """The server under test.

    Attributes:
        origin: Where it answers.
        sessions: The session token of « owner » and of « member ».
        tmdb: The posed provider.
    """

    origin: str
    sessions: dict[str, str]
    tmdb: Posed


def _library(config: Config) -> None:
    """Hold film 101 and the show in part, and say a full scan ran."""
    assert config.indexer.db_path is not None
    index = FixtureIndex.__new__(FixtureIndex)
    index.path = Path(config.indexer.db_path)
    index.conn = sqlite3.connect(str(index.path), isolation_level=None)
    index._created = 1_800_000_000
    index.movie_file(index.item("Invented Film 101", tmdb="101", year=2001), "films/Invented Film 101 (2001)")
    # Held, and the library has no TMDB id for it.
    index.movie_file(index.item("Invented Film 107", imdb="tt0000107", year=2000), "films/Invented Film 107 (2000)")
    show = index.item("Invented Harbour", kind="show", year=2010, tvdb="9001", tmdb="501")
    index.episodes(show, 1, [1, 2])
    index.conn.execute(
        "INSERT INTO scan_run (mode, status, started_at, finished_at, generation, stats_json)"
        " VALUES ('full', 'ok', 1, 2, 1, '{\"disks_unfinished\": []}')"
    )
    index.conn.close()
    assert config.acquire.db_path is not None
    catalogue = CatalogueStore(config.acquire.db_path)
    try:
        episodes = [CatalogueEpisode(season, number, date(2020, 1, 1), None) for season in (1, 2) for number in (1, 2)]
        catalogue.replace_show("tvdb", "9001", "Continuing", episodes, 1)
    finally:
        catalogue.close()


def _follow(page: Page, origin: str, token: str, tmdb_id: int) -> None:
    """Follow a film as the interface does, for the account of a session."""
    answer = page.request.post(
        f"{origin}/api/v1/acquisition/followed",
        data={"title": f"Invented Film {tmdb_id}", "kind": "movie", "provider": "tmdb", "providerId": tmdb_id},
        headers={"Origin": origin, "Idempotency-Key": f"follow-{tmdb_id}", "Cookie": f"{SESSION_COOKIE}={token}"},
    )
    assert answer.status == 200, answer.text()


@pytest.fixture
def explored(
    test_config: Config, published_client: Path, browser: Browser, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Explored]:
    """A server over the posed provider, the library held in part, each account with a follow of its own.

    Args:
        test_config: The synthetic configuration.
        published_client: The served folder.
        browser: The lane's browser, which sends the follows.
        monkeypatch: Pytest's monkeypatch fixture.

    Yields:
        The server.
    """
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "prod")
    config = test_config.model_copy(update={"web": test_config.web.model_copy(update={"cookie_secure": False})})
    owner = seed(config, SeededLibrary())
    _library(config)
    member = Several(config, Downloads(), EventBus()).member()
    providers = Providers()
    app = build_standalone_v1_app(
        config,
        Settings(_env_file=None),  # type: ignore[call-arg]
        event_bus=EventBus(),
        interface=published_client,
        providers=providers,  # type: ignore[arg-type]
    )
    with running(app) as origin:
        with browser.new_context() as sender:
            page = sender.new_page()
            _follow(page, origin, owner, 102)
            _follow(page, origin, member, 103)
        yield Explored(origin, {"owner": owner, "member": member}, providers.tmdb)


def _opened(browser: Browser, explored: Explored, who: str, viewport: dict[str, int]) -> tuple[BrowserContext, Page]:
    """A signed-in page of one account at one width."""
    context = browser.new_context(locale="en-US", viewport=viewport)  # type: ignore[arg-type]
    context.set_default_timeout(15_000)
    context.add_cookies([{"name": SESSION_COOKIE, "value": explored.sessions[who], "url": explored.origin}])
    return context, context.new_page()


def _marks(page: Page) -> dict[str, str]:
    """The mark of each title drawn, by its provider id."""
    return dict(
        page.evaluate(
            '() => [...document.querySelectorAll(\'[data-part="screen"][data-open] [data-part="tile"]\')]'
            ".map((one) => [one.dataset.providerId, one.dataset.mark])"
        )
    )


_SCREEN: Final = '[data-part="screen"][data-open]'
_SAGA_PATH: Final = f"/saga/{SAGA}?name=The%20Invented%20Saga"


def _said(page: Page, part: str = "") -> str:
    """What the open screen, or one part of it, writes."""
    return re.sub(r"\s+", " ", page.locator(f"{_SCREEN} {part}".strip()).first.inner_text())


def _pill(page: Page) -> str:
    """The filter pill: the filter in force and how many titles it keeps, its spaces taken out."""
    return _said(page, "[data-explore-filter-pill]").replace(" ", "")


def _scroll(page: Page, to: float | None = None) -> int:
    """Read where the open screen stands, after moving it where asked."""
    port = page.locator(f'{_SCREEN} [data-part="viewport"]')
    if to is not None:
        port.evaluate("(element, y) => element.scrollTo(0, y)", to)
        page.wait_for_timeout(500)
    return int(port.evaluate("(element) => element.scrollTop"))


def _stands_at(page: Page, place: int) -> None:
    """Wait for the open screen to stand where it was left: the place is put back once the list is drawn."""
    page.wait_for_function(
        """(place) => Math.abs(document.querySelector(
            '[data-part="screen"][data-open] [data-part="viewport"]')?.scrollTop - place) <= 2""",
        arg=place,
    )


# The last page of a person's films answers when the test lets it.
_HELD_PAGE: Final = """(() => { const ask = window.fetch;
    const held = new Promise((let_go) => { window.__letGo = let_go; });
    window.fetch = async (...asked) => {
        const answer = await ask(...asked);
        if (String(asked[0]?.url ?? asked[0]).includes('page=4')) { await held; window.__given = true; }
        return answer;
    };
})()"""

# The first title read under the screen's bar, and how far under it.
_FIRST_READ: Final = """() => { const port = document.querySelector(
        '[data-part="screen"][data-open] [data-part="viewport"]');
    const head = port.getBoundingClientRect().top;
    return [...port.querySelectorAll('[data-part="tile"]')]
        .map((tile) => [tile.dataset.providerId, Math.round(tile.getBoundingClientRect().top - head)])
        .filter(([, top]) => top >= 0).sort(([, one], [, other]) => one - other)[0];
}"""


def _every_tile(page: Page) -> list[str]:
    """Every title of a windowed list, read from its top to its foot: the provider id of each, in order."""
    found: dict[str, str] = {}
    at = 0
    while True:
        _scroll(page, at)
        # A place in the list is the line's and the column's: one title drawn at two places is counted twice.
        found.update(
            page.evaluate(
                """() => Object.fromEntries([...document.querySelectorAll(
                    '[data-part="screen"][data-open] [data-part="poster-window"] [data-index] [data-part="tile"]')]
                    .map((tile) => [
                      tile.closest('[data-index]').dataset.index + ':'
                        + [...tile.closest('[data-part="grid"]').children].findIndex((cell) => cell.contains(tile)),
                      tile.dataset.providerId,
                    ]))"""
            )
        )
        if at > _scroll(page):
            break
        at += 300
    return [found[place] for place in sorted(found, key=lambda one: tuple(map(int, one.split(":"))))]


@pytest.mark.parametrize("viewport", [PHONE, DESKTOP], ids=["390", "1440"])
def test_each_account_reads_what_is_held_and_what_it_follows(
    explored: Explored, browser: Browser, viewport: dict[str, int]
) -> None:
    """Held, held in part, followed by oneself, by another, and not checked, on the three pages."""
    own = {"owner": "102", "member": "103"}
    for who, followed in own.items():
        context, page = _opened(browser, explored, who, viewport)
        with context:
            page.goto(explored.origin + _SAGA_PATH)
            page.locator(f'{_SCREEN} [data-part="tile"][data-mark]').first.wait_for()
            expected = {"101": "held", "102": "missing", "103": "missing", "104": "missing", "107": "unknown"}
            expected[followed] = "followed"
            assert _marks(page) == expected
            assert "1 held · 1 followed · 2 to discover · 1 not checked" in _said(page, '[data-part="explore/meter"]')
            assert _pill(page) == "All5"

            page.goto(f"{explored.origin}/studio/{SMALL_STUDIO}")
            page.locator(f'{_SCREEN} [data-part="tile"][data-mark]').first.wait_for()
            assert _marks(page)["9001"] == "partial"
            assert _marks(page)[followed] == "followed"
            assert "2 held · 1 followed · 2 to discover · 1 not checked" in _said(page, '[data-part="explore/meter"]')
            assert _pill(page) == "All6"

            # A filter's figure is the number of titles its list holds.
            page.goto(f"{explored.origin}/studio/{SMALL_STUDIO}?only=held")
            page.locator(f'{_SCREEN} [data-part="tile"][data-mark]').first.wait_for()
            assert sorted(_marks(page)) == ["101", "9001"]
            assert _pill(page) == "Held2"


def test_the_way_back_runs_through_every_page_to_the_same_place(explored: Explored, browser: Browser) -> None:
    """A person's list, a sheet, another person, a sheet, and back to each where it was left."""
    context, page = _opened(browser, explored, "owner", PHONE)
    with context:
        page.goto(f"{explored.origin}/person/{PERSON}")
        page.locator(f'{_SCREEN} [data-part="tile"][data-mark]').first.wait_for()
        left = _scroll(page, 1800)
        tile = page.evaluate(
            """() => [...document.querySelectorAll('[data-part="screen"][data-open] [data-part="tile"]')]
                .find((one) => one.getBoundingClientRect().top > 250).dataset.providerId"""
        )
        page.locator(f'{_SCREEN} [data-part="tile"][data-provider-id="{tile}"]').click()
        page.locator('[data-part="sheet-link"]', has_text="Dora Invented").click()
        page.wait_for_url(f"**/person/{DIRECTOR}")
        page.locator(f'{_SCREEN} [data-part="tile"][data-provider-id="104"]').click()
        page.wait_for_url("**/media/tmdb/104?kind=movie")
        for address in (f"**/person/{DIRECTOR}", f"**/media/tmdb/{tile}?kind=movie", f"**/person/{PERSON}"):
            page.go_back()
            page.wait_for_url(address)
        page.locator(f'{_SCREEN} [data-part="tile"][data-provider-id="{tile}"]').wait_for()
        _stands_at(page, left)


def test_a_row_says_the_count_of_the_list_it_opens(explored: Explored, browser: Browser) -> None:
    """« Coming » over a list and the small parts at its foot, then back to the foot."""
    context, page = _opened(browser, explored, "owner", PHONE)
    with context:
        page.goto(f"{explored.origin}/person/{PERSON}")
        # THE LIST WHOLE, which the meter alone says: the foot read while a later page is on its way is not the foot.
        page.locator(f'{_SCREEN} [data-part="explore/meter"]').wait_for()
        row = page.locator(f'{_SCREEN} [data-part="explore/aside/small"]')
        row.scroll_into_view_if_needed()
        assert row.inner_text().split()[-1] == "1"
        left = _scroll(page, 1_000_000)
        row.click()
        page.wait_for_url("**part=small**")
        page.locator(f'{_SCREEN} [data-part="tile"][data-provider-id="300"]').wait_for()
        assert _pill(page) == "All1"
        page.go_back()
        page.wait_for_url(f"**/person/{PERSON}")
        row.wait_for()
        _stands_at(page, left)
        _scroll(page, 0)
        coming = page.locator(f'{_SCREEN} [data-part="explore/aside/upcoming"]')
        assert "Coming · 2" in coming.inner_text()
        coming.click()
        page.wait_for_url("**part=upcoming**")
        page.locator(f'{_SCREEN} [data-part="tile"][data-provider-id="106"]').wait_for()
        assert _pill(page) == "All2"


@pytest.mark.parametrize("viewport", [PHONE, DESKTOP], ids=["390", "1440"])
def test_the_way_back_gives_the_same_titles_when_the_head_grew_meanwhile(
    explored: Explored, browser: Browser, viewport: dict[str, int]
) -> None:
    """Left at the foot of a list still being read, whole by the way back: the same title at the same height."""
    context, page = _opened(browser, explored, "owner", viewport)
    with context:
        page.add_init_script(_HELD_PAGE)
        page.goto(f"{explored.origin}/person/{PERSON}")
        page.locator(f'{_SCREEN} [data-part="tile"][data-mark]').first.wait_for()
        row = page.locator(f'{_SCREEN} [data-part="explore/aside/small"]')
        row.scroll_into_view_if_needed()
        _scroll(page, 1_000_000)
        read = page.evaluate(_FIRST_READ)
        assert page.locator(f'{_SCREEN} [data-part="explore/meter"]').count() == 0
        row.click()
        page.wait_for_url("**part=small**")
        page.locator(f'{_SCREEN} [data-part="tile"][data-provider-id="300"]').wait_for()
        page.evaluate("() => window.__letGo()")
        page.wait_for_function("() => window.__given")
        page.go_back()
        page.wait_for_url(f"**/person/{PERSON}")
        page.locator(f'{_SCREEN} [data-part="explore/meter"]').wait_for()
        page.wait_for_timeout(1_000)
        assert page.evaluate(_FIRST_READ) == read


def test_a_silent_provider_is_said_never_an_empty_list(explored: Explored, browser: Browser) -> None:
    """A person, a studio and a saga never read: each says the provider is not answering, with a way to ask again."""
    explored.tmdb.silent = 500
    context, page = _opened(browser, explored, "owner", PHONE)
    with context:
        for path in (f"/person/{PERSON}", f"/studio/{SMALL_STUDIO}", _SAGA_PATH):
            page.goto(explored.origin + path)
            error = page.locator(f'{_SCREEN} [data-part="surface-error"]')
            error.wait_for()
            assert "The metadata provider is not answering" in error.inner_text()
            assert page.locator(f'{_SCREEN} [data-part="surface-error/retry"]').is_visible()
            assert "No known title" not in _said(page)


@pytest.mark.parametrize("viewport", [PHONE, DESKTOP], ids=["phone", "desktop"])
def test_a_person_the_catalogue_ignores_is_said_so(
    explored: Explored, browser: Browser, viewport: dict[str, int]
) -> None:
    """The page speaks of a person, not of a medium of the library, and offers no second try."""
    context, page = _opened(browser, explored, "owner", viewport)
    with context:
        page.goto(f"{explored.origin}/person/999999")
        page.get_by_text("The catalogue does not know this person.").wait_for()
        assert page.locator(f'{_SCREEN} [data-part="surface-error/retry"]').count() == 0
        if folder := os.environ.get("APP_E2E_SCREENS"):
            page.screenshot(path=Path(folder) / f"person-not-known-{viewport['width']}.png")


def test_a_title_two_pages_both_hold_is_listed_and_counted_once(explored: Explored, browser: Browser) -> None:
    """A studio read whole over three pages, one repeating the title the one before ended on."""
    explored.tmdb.repeating = True
    context, page = _opened(browser, explored, "owner", PHONE)
    with context:
        page.goto(f"{explored.origin}/studio/{CROWD_STUDIO}")
        page.locator(f'{_SCREEN} [data-part="explore/meter"]').wait_for()
        drawn = _every_tile(page)
        assert len(drawn) == len(set(drawn)), "a title is drawn twice"
        # Sixty films, of which the one repeated place hides one.
        assert len(drawn) == 59
        assert _pill(page) == "All59"
        assert "0 held · 59 to discover" in _said(page, '[data-part="explore/meter"]')


def test_a_title_the_next_page_repeats_is_not_drawn_again(explored: Explored, browser: Browser) -> None:
    """A studio read page by page: « Show more » adds only what is not listed yet."""
    explored.tmdb.repeating = True
    context, page = _opened(browser, explored, "owner", PHONE)
    with context:
        page.goto(f"{explored.origin}/studio/{LARGE_STUDIO}")
        more = page.locator(f'{_SCREEN} [data-part="explore/more"]')
        with page.expect_response("**/titles?*page=2*"):
            more.click()
        drawn = _every_tile(page)
        assert len(drawn) == len(set(drawn)), "a title is drawn twice"
        assert len(drawn) == 39
