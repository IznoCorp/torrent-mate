"""The remote of a television, on the built client and v1, against a fake Plex: no real server, no real device."""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote

import pytest

from personalscraper.acquire.catalogue import CatalogueEpisode, CatalogueStore
from personalscraper.api import plex_remote
from personalscraper.app.accounts.rights import Right
from personalscraper.app.composition import build_app_services
from personalscraper.app.playback.listener import HEARD_AT_SETTING
from personalscraper.app.playback.model import Circle
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.http_v1.session_cookie import SESSION_COOKIE
from personalscraper.http_v1.standalone import build_standalone_v1_app
from tests._doubles.plex_server import FakePlex, Request, captured_session, fake_plex
from tests.app_e2e.conftest import AppServer, OfflineProviders, SeededLibrary, running, seed
from tests.app_e2e.test_left_open import _session

if TYPE_CHECKING:
    from playwright.sync_api import BrowserContext, Page

pytestmark = pytest.mark.app_e2e

_FILM = "/media/tmdb/949?kind=movie"
_SHOW = "/media/tvdb/404040?kind=show"
_TELEVISIONS = {"tv-1": "Living room", "tv-2": "Bedroom"}
#: A phone that plays: never commanded, and its playback still moved.
_PHONE = "phone-1"
#: A little more than a tap is refused for where the last one closed a panel (`CHAIN_MILLISECONDS`, lib/tap-guard.ts).
_SETTLE_MS = 1_200
_CONTROLS = "playPause,stop,seekTo,skipNext,skipPrevious,audioStream,subtitleStream"


def _items() -> dict[str, dict[str, Any]]:
    """The film and the show's two episodes, as Plex gives them."""
    streams = [
        {"id": 8, "streamType": 2, "displayTitle": "English", "selected": True},
        {"id": 10, "streamType": 3, "displayTitle": "French"},
    ]
    film = {"ratingKey": "500", "type": "movie", "title": "Heat", "duration": 6_000_000, "year": 1995}
    items = {"500": {**film, "Guid": [{"id": "tmdb://949"}], "Media": [{"Part": [{"Stream": streams}]}]}}
    for number, key in ((1, "901"), (2, "902")):
        items[key] = {
            "ratingKey": key,
            "type": "episode",
            "parentIndex": 1,
            "index": number,
            "title": f"Episode {number}",
            "grandparentTitle": "Outer Range",
            "grandparentRatingKey": "900",
            "duration": 3_000_000,
            "Media": [{"Part": [{"Stream": streams}]}],
        }
    return items


@dataclass
class Screen:
    """What one television of the fake plays.

    Attributes:
        keys: Its queue.
        at: The place in it.
        state: ``playing`` or ``paused``; ``""`` when nothing plays.
        position: Milliseconds.
        refuses: Commands answered 400.
        deaf: A start is taken and never made.
        sent: The commands it received.
    """

    keys: list[str] = field(default_factory=list)
    at: int = 0
    state: str = ""
    position: int = 0
    refuses: bool = False
    deaf: bool = False
    sent: list[tuple[str, dict[str, str]]] = field(default_factory=list)


class Home:
    """The fake server's library, its queues and its two televisions."""

    def __init__(self, fake: FakePlex) -> None:
        """Answer as a Plex would.

        Args:
            fake: The server.
        """
        self.items = _items()
        self.queues: list[list[str]] = []
        self.screens = {machine: Screen() for machine in _TELEVISIONS}
        # Plex's list of what plays, answered where a test asks for it; and whether the server ends a playback.
        self.sessions = False
        self.ends = True
        fake.serve(self._answer)

    def commands(self, machine: str) -> list[str]:
        """Name the commands a television received.

        Args:
            machine: The television.

        Returns:
            Them, in order.
        """
        return [name for name, _ in self.screens[machine].sent]

    def _queue(self, number: int) -> dict[str, Any]:
        keys = self.queues[number - 1]
        metadata = [{**self.items[key], "playQueueItemID": number * 100 + place} for place, key in enumerate(keys)]
        return {"playQueueID": number, "playQueueVersion": 1, "Metadata": metadata}

    def _timeline(self, screen: Screen) -> bytes:
        if not screen.state:
            return b"<MediaContainer/>"
        key = screen.keys[screen.at]
        number = next(n for n, keys in enumerate(self.queues, 1) if keys == screen.keys)
        return (
            f'<MediaContainer><Timeline type="video" state="{screen.state}" time="{screen.position}" '
            f'duration="{self.items[key]["duration"]}" ratingKey="{key}" controllable="{_CONTROLS}" '
            f'audioStreamID="8" subtitleStreamID="0" playQueueID="{number}" '
            f'playQueueItemID="{number * 100 + screen.at}" playQueueVersion="1"/></MediaContainer>'
        ).encode()

    def _command(self, screen: Screen, name: str, query: dict[str, str]) -> tuple[int, bytes]:
        screen.sent.append((name, query))
        if screen.refuses:
            return 400, b""
        if name == "playMedia" and screen.deaf:
            return 200, b""
        if name == "playMedia":
            number = int(query["containerKey"].split("?")[0].rsplit("/", 1)[1])
            screen.keys, screen.at, screen.state = self.queues[number - 1], 0, "playing"
            screen.position = int(query["offset"])
        elif name in ("play", "pause"):
            screen.state = "playing" if name == "play" else "paused"
        elif name == "seekTo":
            screen.position = int(query["offset"])
        elif name == "skipNext":
            screen.at, screen.position = screen.at + 1, 0
        elif name == "stop":
            screen.state = ""
        return 200, b""

    def _answer(self, asked: Request) -> dict[str, Any] | tuple[int, bytes] | None:
        path = asked.path
        target = asked.headers.get("x-plex-target-client-identifier", "")
        if path == "/clients":
            return {
                "Server": [
                    {
                        "machineIdentifier": machine,
                        "name": name,
                        "product": "Plex for Apple TV",
                        "platform": "tvOS",
                        "version": "9",
                        "protocolCapabilities": "timeline,playback,playqueues",
                    }
                    for machine, name in _TELEVISIONS.items()
                ]
            }
        if path == "/player/timeline/poll":
            return 200, self._timeline(self.screens[target])
        if path.startswith("/player/playback/"):
            return self._command(self.screens[target], path.rsplit("/", 1)[1], asked.query)
        if path == "/playQueues" and asked.method == "POST":
            self.queues.append(unquote(asked.query["uri"]).rsplit("/", 1)[1].split(","))
            return self._queue(len(self.queues))
        if path.startswith("/playQueues/"):
            return self._queue(int(path.split("/")[2]))
        if path == "/status/sessions" and self.sessions:
            playing = [(machine, one) for machine, one in self.screens.items() if one.state]
            entries = []
            for machine, one in playing:
                entry = captured_session(machine_id=machine, rating_key=int(one.keys[one.at]))
                entries.append({**entry, "Session": {"id": machine}, "viewOffset": one.position})
            return {"Metadata": entries}
        if path == "/status/sessions/terminate":
            if not self.ends:
                return 401, b""
            self.screens[asked.query["sessionId"]].state = ""
            return 200, b""
        if path == "/identity":
            return {"machineIdentifier": "server-1"}
        if path == "/security/token":
            return {"token": "transient-1"}
        if path == "/library/sections":
            return {"Directory": [{"key": "1", "title": "Films"}, {"key": "2", "title": "Series"}]}
        show = {"ratingKey": "900", "type": "show", "title": "Outer Range", "Guid": [{"id": "tvdb://404040"}]}
        if path == "/library/sections/1/all":
            return {"Metadata": [self.items["500"]]}
        if path == "/library/sections/2/all":
            return {"Metadata": [show]}
        if path == "/library/metadata/900/allLeaves":
            return {"Metadata": [self.items["901"], self.items["902"]]}
        if path.startswith("/library/metadata/"):
            key = path.rsplit("/", 1)[1]
            found = show if key == "900" else self.items.get(key)
            return None if found is None else {"Metadata": [found]}
        return None


@pytest.fixture
def home(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[FakePlex, Home]]:
    """A fake Plex with two televisions; the machine's network is never asked for a route to one.

    Args:
        monkeypatch: Pytest's.

    Yields:
        The server and what it holds.
    """
    monkeypatch.setattr(plex_remote, "_own_address", lambda device: None)
    with fake_plex() as fake:
        yield fake, Home(fake)


@pytest.fixture
def app_server(test_config: Config, published_client: Path, home: tuple[FakePlex, Home]) -> Iterator[AppServer]:
    """The lane's server, its Plex the fake one and its two televisions commandable.

    Args:
        test_config: The synthetic configuration.
        published_client: The served folder.
        home: The fake Plex.

    Yields:
        The running server.
    """
    config = test_config.model_copy(
        update={
            "web": test_config.web.model_copy(update={"cookie_secure": False}),
            "playback": test_config.playback.model_copy(update={"remote_devices": [*_TELEVISIONS, _PHONE]}),
        }
    )
    library = SeededLibrary()
    token = seed(config, library)
    # The sheet lists the episodes as rows once the catalogue names them.
    assert config.acquire.db_path is not None
    catalogue = CatalogueStore(config.acquire.db_path)
    aired = [CatalogueEpisode(1, number, date(2022, 4, number), f"Episode {number}") for number in (1, 2)]
    catalogue.replace_show("tvdb", "404040", "Ended", aired, time.time())
    catalogue.close()
    app = build_standalone_v1_app(
        config,
        Settings(_env_file=None, plex_url=home[0].url, plex_token="owner-token"),  # type: ignore[call-arg]
        event_bus=EventBus(),
        interface=published_client,
        providers=OfflineProviders(),  # type: ignore[arg-type]
    )
    with running(app) as origin:
        yield AppServer(origin=origin, owner_session=token, library=library)


def _open(page: Page, server: AppServer, path: str) -> None:
    page.goto(server.origin + path, wait_until="domcontentloaded")


def _until(page: Page, said: Any) -> None:
    """Wait for the fake to have been told something, within the page's limit."""
    for _ in range(150):
        if said():
            return
        page.wait_for_timeout(100)
    raise AssertionError("the television was not told")


def _part(page: Page, name: str) -> Any:
    return page.locator(f'[data-part="remote/{name}"]:visible')


def _box(page: Page, name: str) -> dict[str, float]:
    box = _part(page, name).bounding_box()
    assert box is not None
    return box


def _play_the_film(page: Page, server: AppServer, plex: Home) -> None:
    _open(page, server, _FILM)
    _part(page, "start").click()
    _part(page, "transport").wait_for()
    _until(page, lambda: plex.screens["tv-1"].state or plex.screens["tv-2"].state)


def _commanded(plex: Home) -> str:
    return next(machine for machine, screen in plex.screens.items() if screen.state)


def test_a_film_is_played_from_its_sheet_paused_and_moved(
    app_server: AppServer, signed_in_page: Page, home: tuple[FakePlex, Home]
) -> None:
    """The sheet starts it, then pause and +30 reach the television and the screen shows what it did."""
    page, plex = signed_in_page, home[1]

    _play_the_film(page, app_server, plex)
    machine = _commanded(plex)
    screen = plex.screens[machine]
    assert screen.keys == ["500"]

    _part(page, "toggle").click()
    _until(page, lambda: screen.state == "paused")
    page.locator('[data-part="remote/toggle"][aria-label="Resume playback"]:visible').wait_for()

    before = screen.position
    _part(page, "forward").click()
    _until(page, lambda: "seekTo" in plex.commands(machine))
    assert screen.position >= before + 25_000


def test_an_episode_is_played_from_its_panel_goes_on_with_the_following_and_next_moves(
    app_server: AppServer, signed_in_page: Page, home: tuple[FakePlex, Home]
) -> None:
    """No act on the row: its panel starts the episode, the following queued, then the next one asked."""
    page, plex = signed_in_page, home[1]
    _open(page, app_server, _SHOW)
    season = page.locator('[data-part="season"]').first
    season.wait_for()
    if season.get_attribute("open") is None:
        season.locator("summary").click()

    row = page.locator('[data-part="episode/row"]:visible').first
    assert row.locator("svg").count() == 0
    row.click()
    _part(page, "play-now").click()
    _part(page, "transport").wait_for()
    _until(page, lambda: any(screen.state for screen in plex.screens.values()))
    machine = _commanded(plex)
    assert plex.screens[machine].keys == ["901", "902"]

    _part(page, "next").click()
    _until(page, lambda: plex.screens[machine].at == 1)
    page.locator('[data-part="remote/head"]:visible', has_text="S01E02").wait_for()


def test_another_television_is_chosen_and_a_refusal_is_said(
    app_server: AppServer, signed_in_page: Page, home: tuple[FakePlex, Home]
) -> None:
    """The chooser leads to the other one; what it refuses is said, and nothing is taken for done."""
    page, plex = signed_in_page, home[1]
    _play_the_film(page, app_server, plex)
    first = _commanded(plex)
    first_address = page.url

    _part(page, "television").click()
    other = next(name for machine, name in _TELEVISIONS.items() if machine != first)
    page.locator('[data-part="sheet"] button, [role=dialog] button').filter(has_text=other).first.click()
    page.wait_for_url(lambda url: url != first_address)
    page.locator('[data-part="remote/idle"]:visible').wait_for()

    _part(page, "television").click()
    page.locator('[data-part="sheet"] button, [role=dialog] button').filter(has_text=_TELEVISIONS[first]).first.click()
    _part(page, "transport").wait_for()
    # The interface takes no tap on what a panel still on its way out covers (`lib/tap-guard.ts`).
    page.locator('[data-part="sheet"][data-open]').wait_for(state="detached")
    page.wait_for_timeout(_SETTLE_MS)
    plex.screens[first].refuses = True
    _part(page, "toggle").click()
    _until(page, lambda: "pause" in plex.commands(first))
    page.locator('[data-part="remote/line"][data-line="message"]:visible').wait_for()
    assert plex.screens[first].state == "playing"


def test_the_tracks_are_spread_clear_of_the_bottom_bar_on_a_phone(
    app_server: AppServer, signed_in_page: Page, home: tuple[FakePlex, Home]
) -> None:
    """Language and subtitles share the width around its middle, with air under them."""
    page, plex = signed_in_page, home[1]
    _play_the_film(page, app_server, plex)

    language, subtitles, tracks = _box(page, "audio"), _box(page, "subtitles"), _box(page, "tracks")
    bar = page.locator('nav:visible, [data-part="bottom-bar"]:visible').last.bounding_box()
    assert bar is not None
    middle = tracks["x"] + tracks["width"] / 2
    assert language["x"] + language["width"] <= middle <= subtitles["x"]
    left = language["x"] - tracks["x"]
    right = tracks["x"] + tracks["width"] - subtitles["x"] - subtitles["width"]
    assert abs(left - right) <= 2
    assert bar["y"] - (subtitles["y"] + subtitles["height"]) >= 8


def test_on_a_desktop_back_stands_over_the_content_and_the_start_button_under_the_poster(
    app_server: AppServer, browser: Any, home: tuple[FakePlex, Home]
) -> None:
    """At 1440, « Back » shares the left edge of what is under it, and « Continue » touches no poster."""
    context: BrowserContext = browser.new_context(locale="en-US", viewport={"width": 1440, "height": 900})
    context.set_default_timeout(15_000)
    try:
        context.add_cookies([{"name": SESSION_COOKIE, "value": app_server.owner_session, "url": app_server.origin}])
        page = context.new_page()
        _open(page, app_server, _FILM)
        _part(page, "start").wait_for()
        poster = page.locator(".herocover:visible").first.bounding_box()
        assert poster is not None
        assert _box(page, "start")["y"] - (poster["y"] + poster["height"]) >= 8

        _part(page, "start").click()
        _part(page, "transport").wait_for()
        back = page.locator('[data-part="screen/back"]:visible').bounding_box()
        assert back is not None
        assert abs(back["x"] - _box(page, "television")["x"]) <= 2
    finally:
        context.close()


@pytest.mark.parametrize("found", [True, False])
def test_who_may_not_see_viewings_has_the_remote_alone_and_is_told_where_players_are_looked_for(
    test_config: Config,
    app_server: AppServer,
    context: BrowserContext,
    home: tuple[FakePlex, Home],
    monkeypatch: pytest.MonkeyPatch,
    found: bool,
) -> None:
    """No tab, no history, nobody named, a player found or not (the operator, 2027-01-02)."""
    if not found:
        monkeypatch.setattr(f"{__name__}._TELEVISIONS", {})
    token, _ = _session(test_config, "member", frozenset({Right.LIBRARY_READ, Right.PLAYBACK_COMMAND}))
    context.add_cookies([{"name": SESSION_COOKIE, "value": token, "url": app_server.origin}])
    page = context.new_page()
    asked: list[str] = []
    page.on("request", lambda request: asked.append(request.url))

    _open(page, app_server, "/playback")
    page.locator('[data-part="remote/network"]:visible').wait_for()
    _part(page, "card").first.wait_for() if found else _part(page, "none").wait_for()

    shown = page.locator("body").inner_text()
    assert not [word for word in ("History", "watch", "viewing", "Now playing") if word.lower() in shown.lower()]
    assert not [url for url in asked if "/playback/now" in url or "/playback/viewings" in url]
    note = _box(page, "network")
    assert note["height"] < 48 and note["x"] >= 0 and note["x"] + note["width"] <= 390
    if (folder := os.environ.get("REMOTE_SHOTS")) is not None:
        page.screenshot(path=f"{folder}/rem-member-{'some' if found else 'none'}.png")


def _shot(page: Page, name: str) -> None:
    """Keep a capture where one is asked for."""
    if (folder := os.environ.get("REMOTE_SHOTS")) is not None:
        page.screenshot(path=f"{folder}/{name}.png")


_MOVED = "Playback continues on {to}."
#: Whether the top and the foot of an element are its own under the finger.
_UNCOVERED = """line => { const box = line.getBoundingClientRect();
  const own = y => line.contains(document.elementFromPoint(box.left + box.width / 2, y));
  return own(box.top + 3) && own(box.bottom - 3); }"""
_KEPT = "Playback continues on {from_}."


@pytest.mark.parametrize("width", [390, 1440])
@pytest.mark.parametrize(
    ("case", "said"),
    [
        pytest.param("moved", _MOVED, id="moved"),
        pytest.param("refused", "{to} refused. " + _KEPT, id="refused"),
        pytest.param("not-started", "{to} did not start. " + _KEPT, id="not-started"),
        pytest.param(
            "both", "{to} has started, but playback on {from_} could not be stopped: it runs on both.", id="both"
        ),
    ],
)
def test_a_playback_is_continued_on_the_other_television_or_says_why_not(
    app_server: AppServer, browser: Any, home: tuple[FakePlex, Home], case: str, said: str, width: int
) -> None:
    """From the remote's other acts: the new one starts, then the old one stops; each failure is said."""
    plex = home[1]
    context: BrowserContext = browser.new_context(
        locale="en-US", viewport={"width": width, "height": 844 if width == 390 else 900}
    )
    context.set_default_timeout(30_000)
    try:
        context.add_cookies([{"name": SESSION_COOKIE, "value": app_server.owner_session, "url": app_server.origin}])
        page = context.new_page()
        _play_the_film(page, app_server, plex)
        first = _commanded(plex)
        other = next(machine for machine in _TELEVISIONS if machine != first)
        plex.sessions = True
        plex.screens[other].refuses = case == "refused"
        plex.screens[other].deaf = case == "not-started"
        plex.ends = case != "both"
        plex.screens[first].position = 754_000
        words = said.format(to=_TELEVISIONS[other], from_=_TELEVISIONS[first])

        page.wait_for_timeout(_SETTLE_MS)
        _part(page, "more").click()
        _part(page, "continue").wait_for()
        page.wait_for_timeout(_SETTLE_MS)
        _shot(page, f"{case}-{width}-1-acts")
        _part(page, "continue").click()
        choice = page.locator('[data-part="remote/device-choice"]:visible')
        choice.first.wait_for()
        page.wait_for_timeout(_SETTLE_MS)
        assert choice.count() == 1 and _TELEVISIONS[other] in choice.first.inner_text()
        _shot(page, f"{case}-{width}-2-choice")
        choice.first.click()

        page.locator('[data-part="remote/line"]:visible', has_text=words).wait_for()
        page.wait_for_timeout(_SETTLE_MS)
        _shot(page, f"{case}-{width}-3-said")
        started = case in ("moved", "both")
        assert (plex.screens[other].state == "playing") is started
        assert (plex.screens[first].state == "playing") is (case != "moved")
        if started:
            assert plex.screens[other].position == 754_000 and plex.screens[other].keys == ["500"]
            chooser = page.locator('[data-part="remote/television"]:visible')
            assert _TELEVISIONS[other] in (chooser.get_attribute("aria-label") or "")
        box = _box(page, "line")
        assert box["x"] >= 0 and box["x"] + box["width"] <= width
        # THE WHOLE MESSAGE IS READ: nothing is drawn over it, and its warning sign stays a sign.
        assert _part(page, "line").evaluate(_UNCOVERED)
        assert box["height"] <= 90
    finally:
        context.close()


def _phone_plays(config: Config) -> None:
    """Keep, as the listener would, one playback of another person on a phone."""
    services = build_app_services(config, Settings(_env_file=None), event_bus=EventBus())  # type: ignore[call-arg]
    try:
        store, now = services.app_store, time.time()
        person = store.playback.put_person(7, plex_id=700, name="Alex", circle=Circle.HOME, now=now)
        device = store.playback.put_device(_PHONE, seen_at=now, name="Alex's phone", platform="iOS")
        viewing = store.playback.add_viewing(
            {
                "person_id": person,
                "device_id": device,
                "source": "heard",
                "kind": "movie",
                "rating_key": "500",
                "title": "Heat",
                "started_at": now - 60,
                "at_home": True,
                "finished": False,
            }
        )
        store.playback.put_now(
            session_key="4",
            viewing_id=viewing,
            session_id=_PHONE,
            state="playing",
            position_ms=754_000,
            position_at=now,
            kbps=None,
            reason=None,
            play_id="play-1",
        )
        store.settings.set_setting(HEARD_AT_SETTING, str(now))
    finally:
        services.close()


@pytest.mark.parametrize("width", [390, 1440])
def test_a_phone_s_playback_is_continued_on_a_television_from_its_detail(
    test_config: Config, app_server: AppServer, browser: Any, home: tuple[FakePlex, Home], width: int
) -> None:
    """Among what plays: the detail offers it, the television starts, the phone's playback is ended."""
    plex = home[1]
    plex.sessions = True
    plex.screens[_PHONE] = Screen(keys=["500"], state="playing", position=754_000)
    _phone_plays(test_config)
    context: BrowserContext = browser.new_context(
        locale="en-US", viewport={"width": width, "height": 844 if width == 390 else 900}
    )
    context.set_default_timeout(30_000)
    try:
        context.add_cookies([{"name": SESSION_COOKIE, "value": app_server.owner_session, "url": app_server.origin}])
        page = context.new_page()
        _open(page, app_server, "/playback")
        page.locator("[data-playback-open]:visible").first.click()
        _part(page, "continue").wait_for()
        page.wait_for_timeout(_SETTLE_MS)
        _shot(page, f"phone-{width}-1-detail")
        _part(page, "continue").click()
        choice = page.locator('[data-part="remote/device-choice"]:visible')
        choice.first.wait_for()
        page.wait_for_timeout(_SETTLE_MS)
        assert choice.count() == 2
        _shot(page, f"phone-{width}-2-choice")
        choice.filter(has_text=_TELEVISIONS["tv-2"]).click()

        page.get_by_text("Playback continues on Bedroom.").first.wait_for()
        _part(page, "transport").wait_for()
        page.wait_for_timeout(_SETTLE_MS)
        assert not page.get_by_text("Starting on Bedroom").is_visible()
        _shot(page, f"phone-{width}-3-said")
        assert plex.screens["tv-2"].keys == ["500"] and plex.screens["tv-2"].position == 754_000
        assert plex.screens[_PHONE].state == ""
    finally:
        context.close()
