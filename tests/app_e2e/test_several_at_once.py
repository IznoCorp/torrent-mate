"""Several acquisitions advance together under two accounts whose screens stay open, and every screen agrees.

The operator (2027-01-01): « des téléchargements simultanés, vus depuis plusieurs comptes… la cohérence des pages, des
données, des pages entre elles ». An Admin and a member are signed in at once on a real server. Two seasons of one
show, a film and an episode are asked, taken, downloaded, filed and seen by Plex; one season fails and is asked again;
the member joins the film. No page is ever opened again: each step is written in the stores and told on the event
stream, and each screen must then say what the stores hold.

What each screen must say is worked out from the stores (:mod:`tests.app_e2e.several_world`), never read from a page.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, Final

import pytest

from personalscraper.api.metadata._base import MediaDetails
from personalscraper.app import torrent_session
from personalscraper.conf.models.api_config import TorrentClientEntry
from personalscraper.conf.models.config import Config
from personalscraper.core.identity import MediaRef
from personalscraper.http_v1.session_cookie import SESSION_COOKIE
from tests.app_e2e import conftest as lane
from tests.app_e2e.conftest import AppServer
from tests.app_e2e.several_world import Downloads, Several, Stage, Wanted, streaming

if TYPE_CHECKING:
    from playwright.sync_api import Browser, BrowserContext, Page

pytestmark = pytest.mark.app_e2e

_SHOW: Final = MediaRef(tvdb_id=9001)
_OTHER: Final = MediaRef(tvdb_id=9002)
_FILM: Final = MediaRef(tmdb_id=9101)

#: The episodes each show aired.
_AIRED: Final = {9001: {1: 3, 2: 3}, 9002: {1: 3}}

#: How long a screen has to say what the stores hold, its event told.
_SAID_WITHIN_S: Final = 12.0

#: What a card in « In progress » says of each stage.
_MOVING: Final = {
    Stage.ASKED: "waiting for a search",
    Stage.TAKEN: "downloading · 40%",
    Stage.IDENTIFIED: "identifying",
    Stage.CHECKED: "verifying in Plex",
}

#: The screens each account leaves open.
_SCREENS: Final = {
    "moving": "/acquisition?tab=now",
    "follows": "/acquisition?tab=follows",
    "todo": "/acquisition?tab=todo",
    "library": "/media",
    "show": "/media/tvdb/9001?kind=show",
    "other": "/media/tvdb/9002?kind=show",
    "film": "/media/tmdb/9101?kind=movie",
    "journeys": "/acquisition?panel=journeys:show:tvdb:9001",
}

#: Reads the cards, the counters and the text of a screen, as they stand in the page.
_READ: Final = r"""() => {
  const text = (node) => (node?.innerText ?? "").replace(/\s+/g, " ").trim();
  const count = (selector) => Number(document.querySelector(selector)?.textContent.trim() || 0);
  const tab = (name) => {
    const found = [...document.querySelectorAll('[role="tab"], [data-part="segment"] button')]
      .find((one) => one.textContent.trim().startsWith(name));
    return Number(found?.querySelector('[data-part="segment/count"]')?.textContent.trim() || 0);
  };
  const cards = [...document.querySelectorAll('[data-part="card"]')];
  return {
    cards: cards.map((card) => ({ title: text(card.querySelector('[data-part="card/title"]')), text: text(card) })),
    tiles: [...document.querySelectorAll('[data-part="tile/title"]')].map(text),
    tabs: { moving: tab("In progress"), todo: tab("To handle") },
    bar: count('[data-page="acq"] [data-part="shell/tab-badge"]'),
    menu: count('[data-navgo="acq"] [data-part="shell/drawer-count"]'),
    screen: text([...document.querySelectorAll('[data-part="screen"]')].at(-1)),
    panel: text(document.querySelector('[data-part="sheet"]')),
    toast: text(document.querySelector('[data-part="toast"]')),
    page: text(document.body),
  };
}"""


#: The rows that stand in both this step and the one before, where they changed places. The follows are sorted by
#: urgency: there a card whose state changed takes its rank, and every other one stays.
_MOVED: Final = r"""(byState) => {
  const rows = [...document.querySelectorAll('[data-part="card"], [data-part="tile"]')].map((row) =>
    (row.querySelector('[data-part$="/title"]')?.textContent ?? "") + " "
    + (row.innerText.match(/S\d\d(E\d\d)?/) ?? [""])[0]
    + (byState ? row.querySelector('[data-part="chip"]')?.textContent ?? "" : ""));
  const before = window.__rows ?? [];
  window.__rows = rows;
  const stay = before.filter((name) => rows.includes(name));
  const now = rows.filter((name) => before.includes(name));
  return stay.join("|") === now.join("|") ? [] : [stay, now];
}"""


@pytest.fixture
def downloads(test_config: Config, monkeypatch: pytest.MonkeyPatch) -> Downloads:
    """Give the server a download client this test holds, and a provider that knows its media."""
    client = Downloads()
    monkeypatch.setattr(test_config.torrent, "active", "qbittorrent")
    monkeypatch.setitem(test_config.torrent.clients, "qbittorrent", TorrentClientEntry())
    monkeypatch.setattr(torrent_session, "build_active_torrent_client", lambda _config: client)
    empty = lane.OfflineProviders.__init__

    def knowing(self: lane.OfflineProviders) -> None:
        """Build the lane's providers, and teach them the three media of the play."""
        empty(self)
        for provider, number, title in (
            ("tvdb", "9001", "Invented Harbour"),
            ("tvdb", "9002", "Quiet Orchard"),
            ("tmdb", "9101", "Paper Lanterns"),
        ):
            table = self._clients[provider].movies if provider == "tmdb" else self._clients[provider].shows
            table[number] = MediaDetails(
                provider=provider, provider_id=number, title=title, year=2024, overview="Invented.", external_ids={}
            )

    monkeypatch.setattr(lane.OfflineProviders, "__init__", knowing)
    return client


class _Screens:
    """Both accounts' screens, left open, and what they must say."""

    def __init__(self, play: Several, everything: list[Wanted]) -> None:
        """Hold the play.

        Args:
            play: The stores.
            everything: Every acquisition of the play, asked or not yet.
        """
        self.play = play
        self.everything = everything
        self.pages: dict[tuple[str, str], Page] = {}
        self.frames: dict[str, list[str]] = {"admin": [], "member": []}
        self.errors: list[str] = []

    def open(self, who: str, context: BrowserContext, origin: str) -> None:
        """Open an account's screens, each in its own page."""
        for name, address in _SCREENS.items():
            page = self.pages[who, name] = context.new_page()
            page.on("pageerror", lambda error, at=f"{who} {name}": self.errors.append(f"{at}: {error}"))
            page.on(
                "websocket", lambda socket: socket.on("framereceived", lambda one: self.frames[who].append(str(one)))
            )
            page.goto(origin + address)
            page.evaluate("window.__opened = true")

    # ── what the stores say ──────────────────────────────────────────────────

    def _seen(self, who: str) -> list[tuple[Wanted, Stage]]:
        """What an account is shown of the acquisitions: an Admin all, a member what they ask for."""
        return [
            (one, self.play.stage(one))
            for one in self.everything
            if one.row and (who == "admin" or who in self.play.asked_by(one))
        ]

    def _of(self, who: str, ref: MediaRef) -> list[tuple[Wanted, Stage]]:
        """What an account is shown of one medium, its latest season first."""
        return [(one, stage) for one, stage in self._seen(who) if one.ref == ref]

    def expected(self, who: str) -> dict[str, Any]:
        """Work out what every screen of an account must say, from the stores.

        Args:
            who: « admin » or « member ».

        Returns:
            The facts, by what they are.
        """
        seen = self._seen(who)
        failed = [one for one, stage in seen if stage is Stage.FAILED]
        moving = [(one, stage) for one, stage in seen if stage in _MOVING]
        facts: dict[str, Any] = {
            "moving": sorted((one.title, _mark(one), _MOVING[stage]) for one, stage in moving),
            "todo": sorted((one.title, _mark(one)) for one in failed),
            "moving tab": len(moving),
            "todo tab": len(failed),
            "bar": len(failed),
            "menu": len(failed),
        }
        facts["follows"] = sorted(
            (title, self._follow_word(mine), self._tally(mine[0][0]))
            for title, mine in ((title, self._of(who, ref)) for title, ref in _TITLES.items())
            if mine
        )
        held = {title: self.play.held(Wanted(title, ref, _KINDS[title])) for title, ref in _TITLES.items()}
        facts["library"] = sorted(["Heat", "Outer Range", *(title for title, count in held.items() if count)])
        for name, title in (("show", "Invented Harbour"), ("other", "Quiet Orchard"), ("film", "Paper Lanterns")):
            live = [stage for _, stage in self._of(who, _TITLES[title]) if stage is not Stage.DONE]
            facts[f"{name} sheet holds"] = held[title]
            facts[f"{name} sheet leads to"] = len(live)
        facts["journeys"] = sorted(
            (one.season, "identifying" if stage is Stage.FAILED else _MOVING[stage])
            for one, stage in self._of(who, _SHOW)
            if stage is not Stage.DONE
        )
        return facts

    def _follow_word(self, mine: list[tuple[Wanted, Stage]]) -> str:
        """Say what a follow's card says of its state."""
        one, stages = mine[0][0], [stage for _, stage in mine]
        if any(stage not in (Stage.ASKED, Stage.DONE) for stage in stages):
            return "Being acquired"
        if Stage.ASKED in stages:
            return "Waiting for a torrent"
        if one.kind == "movie":
            return "Acquired"
        return "Up to date" if self.play.held(one) == _aired(one) else "Not verified"

    def _tally(self, one: Wanted) -> str:
        """Say what a follow's card counts of its episodes: none for a film."""
        return "" if one.kind == "movie" else f"{self.play.held(one)}/{_aired(one)}"

    # ── what the screens say ─────────────────────────────────────────────────

    def said(self, who: str) -> dict[str, Any]:
        """Read every screen of an account.

        Args:
            who: « admin » or « member ».

        Returns:
            The same facts as :meth:`expected`, each from the screen that says it.
        """
        read = {name: self.pages[who, name].evaluate(_READ) for name in _SCREENS}
        acquisition = [read[name] for name in ("moving", "follows", "todo")]
        facts: dict[str, Any] = {
            "moving": sorted(
                (card["title"], _mark_in(card["text"]), _first(card["text"], _MOVING.values()))
                for card in read["moving"]["cards"]
            ),
            "todo": sorted((card["title"], _mark_in(card["text"])) for card in read["todo"]["cards"]),
            "moving tab": _one({one["tabs"]["moving"] for one in acquisition}),
            "todo tab": _one({one["tabs"]["todo"] for one in acquisition}),
            # THE BAR AND THE MENU STAND ON EVERY SCREEN: each of the eight says the one figure.
            "bar": _one({one["bar"] for one in read.values()}),
            "menu": _one({one["menu"] for one in read.values()}),
            "follows": sorted(
                (card["title"], _first(card["text"], _FOLLOW_WORDS), _tally_in(card["text"]))
                for card in read["follows"]["cards"]
            ),
            "library": sorted(read["library"]["tiles"]),
            "journeys": _seasons_in(read["journeys"]["panel"]),
        }
        for name in ("show", "other", "film"):
            facts[f"{name} sheet holds"] = _held_in(read[name]["screen"])
            facts[f"{name} sheet leads to"] = _ways_in(read[name]["screen"])
        return facts

    def agree(self, step: str) -> None:
        """Wait for every screen of both accounts to say what the stores hold.

        Args:
            step: What has just happened, named in the failure.
        """
        for who in ("admin", "member"):
            wanted, until = self.expected(who), time.monotonic() + _SAID_WITHIN_S
            while (said := self.said(who)) != wanted and time.monotonic() < until:
                time.sleep(0.15)
            differences = {
                name: {"the stores": wanted[name], "the screen": said[name]}
                for name in wanted
                if said[name] != wanted[name]
            }
            self._keep(who, step)
            assert not differences, f"{step}, {who}: {differences}"
        assert self.errors == []
        for (who, name), page in self.pages.items():
            assert page.evaluate("window.__opened"), f"{step}: the {name} screen of {who} was loaded again"
            assert page.evaluate(_READ)["toast"] == "", f"{step}: {name} of {who} says a notice nobody caused"
        for who, name in self.pages:
            if name in ("moving", "todo", "library", "follows"):
                moved = self.pages[who, name].evaluate(_MOVED, name == "follows")
                assert moved == [], f"{step}: the {name} list of {who} changed places: {moved}"
        self._hidden(step)

    def _hidden(self, step: str) -> None:
        """What the member does not ask for, and who else asks, is nowhere on their screens nor in their events."""
        theirs = {one.title for one, _ in self._seen("member")}
        for name in ("moving", "follows", "todo"):
            text = self.pages["member", name].evaluate(_READ)["page"]
            for title in _TITLES:
                assert title in theirs or title not in text, f"{step}: {name} shows the member {title}"
        for title, ref in _TITLES.items():
            # ONCE FILED IT IS THE LIBRARY'S, which the member reads.
            if title not in theirs and not self.play.held(Wanted(title, ref, _KINDS[title])):
                told = [one for one in self.frames["member"] if str(ref.tvdb_id or ref.tmdb_id) in one or title in one]
                assert told == [], f"{step}: the stream tells the member of {title}: {told}"
        for name in _SCREENS:
            text = self.pages["member", name].evaluate(_READ)["page"]
            assert "Server Owner" not in text, f"{step}: {name} names the Admin to the member"

    def _keep(self, who: str, step: str) -> None:
        """Keep a picture of each screen where ``APP_E2E_SCREENS`` names a folder."""
        folder = os.environ.get("APP_E2E_SCREENS")
        if folder:
            for name in _SCREENS:
                self.pages[who, name].screenshot(path=f"{folder}/several-{step.replace(' ', '-')}-{who}-{name}.png")


_TITLES: Final = {"Invented Harbour": _SHOW, "Quiet Orchard": _OTHER, "Paper Lanterns": _FILM}
_KINDS: Final[dict[str, Any]] = {"Invented Harbour": "season", "Quiet Orchard": "episode", "Paper Lanterns": "movie"}
_FOLLOW_WORDS: Final = ("Waiting for a torrent", "Being acquired", "Up to date", "Not verified", "Acquired")


def _aired(one: Wanted) -> int:
    """Count what a show aired."""
    assert one.ref.tvdb_id is not None
    return sum(_AIRED[one.ref.tvdb_id].values())


def _mark(one: Wanted) -> str:
    """Name what an acquisition asks of its show."""
    return "" if one.season is None else f"S{one.season:02d}" + ("" if one.episode is None else f"E{one.episode:02d}")


def _mark_in(text: str) -> str:
    """Read the season or the episode a card names."""
    return next((word for word in text.split() if word[:1] == "S" and word[1:3].isdigit()), "")


def _first(text: str, words: Any) -> str:
    """Read which of some words a card says; the card's whole text where it says none."""
    return next((word for word in words if word in text), text)


def _tally_in(text: str) -> str:
    """Read the count of episodes a card says."""
    return next((word for word in text.split() if "/" in word and word.replace("/", "").isdigit()), "")


def _one(figures: set[int]) -> Any:
    """Keep the figure every screen says; all of them where they differ."""
    return next(iter(figures)) if len(figures) == 1 else sorted(figures)


def _held_in(text: str) -> int:
    """Read how many files a sheet says the library holds."""
    words = text.split()
    if "Owned" not in words:
        return 0
    after = words[words.index("Owned") + 1]
    return 1 if after == "yes" else int(after)


def _ways_in(text: str) -> int:
    """Read how many journeys a sheet leads to."""
    if "See the journeys (" in text:
        return int(text.split("See the journeys (")[1].split(")")[0])
    return int(any(way in text for way in ("See the journey", "See the acquisition", "See the request")))


def _seasons_in(text: str) -> list[tuple[int, str]]:
    """Read the seasons under way a panel lists, each with its stage."""
    return sorted((int(part[:1]), _first(part, _MOVING.values())) for part in text.split("Season ")[1:])


def test_several_acquisitions_say_the_same_on_every_screen_of_two_accounts(
    downloads: Downloads, app_server: AppServer, test_config: Config, browser: Browser
) -> None:
    """Every screen of an Admin and of a member, never opened again, follows four acquisitions to their end."""
    play = streaming(test_config, downloads)
    first = Wanted("Invented Harbour", _SHOW, "season", season=1, info_hash="a1" * 20)
    second = Wanted("Invented Harbour", _SHOW, "season", season=2, info_hash="b2" * 20)
    film = Wanted("Paper Lanterns", _FILM, "movie", info_hash="c3" * 20)
    episode = Wanted("Quiet Orchard", _OTHER, "episode", season=1, episode=2, info_hash="d4" * 20)
    screens = _Screens(play, [first, second, film, episode])
    tokens = {"member": play.member(), "admin": app_server.owner_session}
    contexts = []
    try:
        for who, token in tokens.items():
            context = browser.new_context(locale="en-US", viewport={"width": 390, "height": 844})
            contexts.append(context)
            context.set_default_timeout(lane.PAGE_TIMEOUT_MS)
            context.add_cookies([{"name": SESSION_COOKIE, "value": token, "url": app_server.origin}])
            screens.open(who, context, app_server.origin)
        steps: list[tuple[str, Callable[[], None]]] = [
            ("nothing asked", lambda: None),
            ("the first season asked", lambda: play.asked(first, "admin", _AIRED[9001])),
            ("the film asked", lambda: play.asked(film, "admin", {})),
            ("the episode asked by the member", lambda: play.asked(episode, "member", _AIRED[9002])),
            ("the second season asked", lambda: play.asked(second, "admin", {})),
            ("both seasons taken", lambda: [play.taken(one, 0.4) for one in (first, second)] and None),
            ("the member joins the film", lambda: play.joined(film)),
            ("the film and the episode taken", lambda: [play.taken(one, 0.4) for one in (film, episode)] and None),
            ("the second season downloaded", lambda: play.arrived(second)),
            ("the second season fails", lambda: play.failed(second)),
            ("the others downloaded", lambda: [play.arrived(one) for one in (first, film, episode)] and None),
            ("the second season asked again", lambda: play.asked_again(second)),
            ("the film filed", lambda: play.filed(film, [])),
            ("the episode filed", lambda: play.filed(episode, [2])),
            ("the first season filed", lambda: play.filed(first, [1, 2, 3])),
            ("the film in Plex", lambda: play.in_plex(film)),
            ("the second season filed", lambda: play.filed(second, [1, 2, 3])),
            ("all in Plex", lambda: [play.in_plex(one) for one in (episode, first, second)] and None),
        ]
        for name, move in steps:
            move()
            screens.agree(name)
        # The stream is what carried it, to both: an account told nothing at all would be hidden nothing.
        for who, told in screens.frames.items():
            assert any('"TunnelDone"' in one for one in told), f"{who} was told no end"
    finally:
        for context in contexts:
            context.close()
