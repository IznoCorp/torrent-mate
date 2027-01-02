"""The acquisition surfaces behind v1: the follows, the releases and the suggestions."""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Collection
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Literal

import pytest

from personalscraper.acquire.domain import FollowedSeries, FollowRequester, WantedItem
from personalscraper.acquire.store import build_acquire_store
from personalscraper.api.torrent._base import TorrentItem
from personalscraper.app import torrent_session
from personalscraper.conf.models.api_config import TorrentClientEntry
from personalscraper.conf.models.config import Config
from personalscraper.core.identity import MediaRef
from personalscraper.core.tags import SEED_PURE
from tests.app_e2e.conftest import OWNER_EMAIL, AppServer

if TYPE_CHECKING:
    from playwright.sync_api import Page, Route

pytestmark = pytest.mark.app_e2e

#: The height under which the empty note's sentence holds on one line: its line is under 20 px.
_ONE_LINE_PX = 30

#: The hash of the lane's one torrent.
_TORRENT = "ab" * 20

#: Longer than the interface's double tap window: what a person takes, at the least, to answer a question.
_READ_MS = 700


def test_the_empty_follows_say_how_to_add_one_on_one_line(app_server: AppServer, signed_in_page: Page) -> None:
    """On a desktop the sentence naming the « + » is one line, not one per piece of it."""
    page = signed_in_page
    page.set_viewport_size({"width": 1440, "height": 900})
    page.goto(app_server.origin + "/acquisition")
    note = page.locator('[data-part="empty-state"]')
    note.get_by_text("adds a film or a show").wait_for()

    height = note.evaluate(
        """node => {
            const sentence = document.createRange();
            sentence.setStartAfter(node.firstElementChild);
            sentence.setEndAfter(node.lastChild);
            return sentence.getBoundingClientRect().height;
        }"""
    )
    assert height < _ONE_LINE_PX


def test_the_releases_of_a_title_nothing_seeks_blame_no_profile(app_server: AppServer, signed_in_page: Page) -> None:
    """A library film no follow carries: nothing is being acquired, and the screen says that, with no search age.

    It said « 0 candidates kept by the quality profile » and offered to widen the profile, blaming it for an
    emptiness that is « nothing is sought » (journeys of 2026-12-25).
    """
    page = signed_in_page
    page.goto(app_server.origin + "/releases/" + app_server.library.movie)
    count = page.locator('[data-part="result/count"]')
    count.get_by_text("Nothing is being acquired for this title").wait_for()

    assert "min ago" not in count.inner_text()
    assert "kept by the quality profile" not in count.inner_text()
    # The note offering the profile is not drawn: the profile turned nothing down.
    assert page.locator('[data-part="empty-state"]').filter(has=page.locator("[data-profile]")).count() == 0


@pytest.mark.usefixtures("a_recommender")
def test_the_end_of_the_suggestions_speaks_of_no_mockup(app_server: AppServer, signed_in_page: Page) -> None:
    """Behind v1 the reserve is the server's: no sentence says a mockup loaded it."""
    page = signed_in_page
    with page.expect_response(lambda response: "/api/v1/acquisition/suggestions" in response.url) as suggestions:
        page.goto(app_server.origin + "/discover")
    assert suggestions.value.status == 200
    note = page.locator('[data-part="empty-state"]')
    note.wait_for()

    assert "mockup" not in page.locator("body").inner_text()
    # An empty reserve: nothing was seen, and nothing waits to be loaded.
    assert note.inner_text().strip() == "No suggestion for the moment."
    assert page.locator("[data-sugmore]").count() == 0


def test_an_empty_deck_with_no_source_says_so_and_names_what_each_lacks(
    app_server: AppServer, signed_in_page: Page, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D25: nothing recommends, so no refresh will fill the deck: the note says it, not « for the moment ».

    Only Trakt is named: OMDb answers no recommendation, so its key is no remedy (dev audit r874).
    """
    monkeypatch.delenv("TRAKT_CLIENT_ID", raising=False)
    monkeypatch.delenv("OMDB_API_KEY", raising=False)
    page = signed_in_page
    with page.expect_response(lambda response: "/api/v1/acquisition/suggestions" in response.url) as suggestions:
        page.goto(app_server.origin + "/discover")
    assert suggestions.value.status == 200
    note = page.locator('[data-part="empty-state"]')
    note.wait_for()

    text = note.inner_text()
    assert "No suggestions are possible." in text
    assert "Trakt: “Trakt client ID” is missing" in text
    assert "OMDb" not in text
    assert "for the moment" not in text


def test_suggestions_still_being_read_are_not_called_empty(app_server: AppServer, signed_in_page: Page) -> None:
    """A read that has not answered says nothing of the reserve: not that it holds no suggestion."""
    page = signed_in_page
    # Held for ever: the request is never continued.
    page.route("**/api/v1/acquisition/suggestions*", lambda route: None)
    page.goto(app_server.origin + "/discover")
    page.get_by_text("Reading suggestions…").wait_for()

    assert page.locator('#sugitems [data-part="empty-state"]').count() == 0


class _SeedingClient:
    """The lane's download client: one torrent, complete, kept for seeding only."""

    def __init__(self, info_hash: str) -> None:
        """Hold the torrent.

        Args:
            info_hash: Its hash.
        """
        self.held = True
        self._torrent = TorrentItem(
            hash=info_hash,
            name="Another.Film.2009",
            size_bytes=1024,
            progress=1.0,
            state="uploading",
            tags=[SEED_PURE],
            added_on=datetime.fromtimestamp(500, tz=UTC),
            completion_on=1_000,
        )

    def get_by_hashes(self, hashes: Collection[str]) -> list[TorrentItem]:
        """Answer the torrent when it is asked for.

        Args:
            hashes: The hashes asked.

        Returns:
            The torrent, or nothing.
        """
        return [self._torrent] if self.held and self._torrent.hash in {one.lower() for one in hashes} else []

    def get_completed(self) -> list[TorrentItem]:
        """List what is complete.

        Returns:
            The torrent.
        """
        return [self._torrent] if self.held else []

    def get_all_hashes(self) -> set[str]:
        """List every hash.

        Returns:
            The torrent's.
        """
        return {self._torrent.hash} if self.held else set()


def _statuses(db: Path) -> list[str]:
    """The asks' statuses in ``acquire.db``.

    Args:
        db: The database.

    Returns:
        Each ask's status, by id.
    """
    with closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True)) as conn:
        return [str(row[0]) for row in conn.execute("SELECT status FROM wanted ORDER BY id")]


@pytest.fixture
def a_seeding_client(test_config: Config, monkeypatch: pytest.MonkeyPatch) -> _SeedingClient:
    """Give the lane a download client holding one torrent kept for seeding only.

    Named by ``usefixtures``, so that the server is built over a configuration that lists it.

    Args:
        test_config: The synthetic configuration, shared with ``app_server``.
        monkeypatch: Pytest's monkeypatch fixture.

    Returns:
        The client.
    """
    client = _SeedingClient(_TORRENT)
    monkeypatch.setattr(test_config.torrent, "active", "qbittorrent")
    monkeypatch.setitem(test_config.torrent.clients, "qbittorrent", TorrentClientEntry())
    monkeypatch.setattr(torrent_session, "build_active_torrent_client", lambda _config: client)
    return client


@pytest.mark.usefixtures("a_seeding_client")
@pytest.mark.parametrize(
    ("kind", "removed_meanwhile"), [("movie", False), ("show", False), ("movie", True)], ids=["movie", "show", "gone"]
)
def test_a_request_whose_follow_was_removed_is_ended_from_its_card(
    app_server: AppServer,
    signed_in_page: Page,
    test_config: Config,
    a_seeding_client: _SeedingClient,
    kind: Literal["movie", "show"],
    removed_meanwhile: bool,
) -> None:
    """The preprod's card of 2026-12-28: its act was offered, the server found no standing follow, nothing left.

    A follow removed while its download ran, the download then kept for seeding only. Card, confirmation and
    server are the real ones: the card leaves, the outcome is said, and the ask is closed in ``acquire.db``.
    So it is when the torrent left the client between the card and the tap.
    """
    ref = MediaRef(tmdb_id=700_001) if kind == "movie" else MediaRef(tvdb_id=700_001)
    with closing(build_acquire_store(test_config.acquire)) as store:
        followed = store.follow.add(FollowedSeries(media_ref=ref, title="Glass Harbour", added_at=100, kind=kind))
        store.wanted.add(
            WantedItem(
                media_ref=ref,
                kind="movie" if kind == "movie" else "episode",
                status="grabbed",
                enqueued_at=100,
                followed_id=followed,
                season=None if kind == "movie" else 1,
                episode=None if kind == "movie" else 2,
                trigger="automatic",
            )
        )
    db = Path(str(test_config.acquire.db_path))
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("UPDATE wanted SET grabbed_hash = ?", (_TORRENT,))
        conn.execute("UPDATE followed_series SET active = 0, removed_at = 161")
    page = signed_in_page
    page.goto(app_server.origin + "/acquisition")
    tab = page.get_by_role("tab", name=re.compile("^To handle")).or_(
        page.get_by_role("button", name=re.compile("^To handle"))
    )
    tab.click()
    # NO ACT STANDS ON A CARD: its panel leads with them.
    page.locator('[data-part="card/body"]').click()
    act = page.locator('[data-part="sheet/action"]', has_text="Drop the request")
    act.first.wait_for()
    page.wait_for_timeout(_READ_MS)
    assert re.sub(r"\D", "", tab.inner_text()) == "1"
    assert act.count() == 1

    act.click()
    # The interface refuses the second tap of a double tap (``lib/tap-guard.ts``): a person reads the question first.
    page.wait_for_timeout(_READ_MS)
    a_seeding_client.held = not removed_meanwhile
    with page.expect_response(lambda response: response.request.method == "DELETE") as answer:
        page.locator('[data-part="dialog/button"]', has_text="Drop the request").click()

    assert answer.value.status == 200
    page.get_by_text(re.compile("dropped: nothing is deleted, its torrent is left as it is")).wait_for()
    act.wait_for(state="hidden")
    assert re.sub(r"\D", "", tab.inner_text()) == "", "the counter left with the card"
    assert _statuses(db) == ["abandoned"]


def test_a_request_dropped_after_the_show_was_followed_leaves_the_follow(
    app_server: AppServer, signed_in_page: Page, test_config: Config
) -> None:
    """The preprod's chain of 2026-12-28: a season asked once, the show followed, « Drop the request » on the old card.

    The follow was ended with it. The server refuses, the words say the title is followed, and the card read
    again offers no request to drop.
    """
    ref = MediaRef(tvdb_id=700_002)
    with closing(sqlite3.connect(test_config.app_db_path)) as conn:
        (account,) = conn.execute("SELECT id FROM account WHERE email = ?", (OWNER_EMAIL,)).fetchone()
    with closing(build_acquire_store(test_config.acquire)) as store:
        followed = store.follow.add(FollowedSeries(media_ref=ref, title="Harbour Lights", added_at=100, kind="show"))
        store.requesters.save_follow(
            followed,
            [FollowRequester(followed, account, via="request", floor=None, paused=False, since=100)],
            removed_at=None,
            min_resolution=None,
            active=True,
            scope="request",
        )
        store.wanted.add(
            WantedItem(
                media_ref=ref,
                kind="season",
                status="pending",
                enqueued_at=100,
                followed_id=followed,
                season=2,
                trigger="manual",
            )
        )
    page = signed_in_page
    page.goto(app_server.origin + "/acquisition")
    page.get_by_role("tab", name=re.compile("^In progress")).or_(
        page.get_by_role("button", name=re.compile("^In progress"))
    ).click()
    # NO ACT STANDS ON A CARD: its panel leads with them.
    page.locator('[data-part="card/body"]').click()
    act = page.locator('[data-part="sheet/action"]', has_text="Drop the request")
    act.first.wait_for()
    page.wait_for_timeout(_READ_MS)
    # Followed from another device: this page's card is the one drawn before.
    answer = page.request.post(
        app_server.origin + "/api/v1/acquisition/followed",
        data={"title": "Harbour Lights", "kind": "show", "year": 2020, "provider": "tvdb", "providerId": 700_002},
        headers={"Origin": app_server.origin, "Idempotency-Key": "follow-harbour-lights"},
    )
    assert answer.ok, answer.text()

    act.first.click()
    page.wait_for_timeout(_READ_MS)
    with page.expect_response(lambda response: response.request.method == "DELETE") as refused:
        page.locator('[data-part="dialog/button"]', has_text="Drop the request").click()

    assert refused.value.status == 409
    page.get_by_text(re.compile("This title is followed now")).wait_for()
    act.first.wait_for(state="hidden")
    with closing(build_acquire_store(test_config.acquire)) as store:
        row = store.follow.get(followed)
        assert row is not None
        assert (row.active, row.removed_at, row.scope) == (True, None, "follow")
        assert [one.status for one in store.wanted.list_for_followed(followed, kind="season")] == ["pending"]


@pytest.mark.parametrize("tracker", ["digitalcore", "draupnirr", "a-tracker-of-tomorrow", "sixteenletterstv"])
def test_the_name_of_a_tracker_that_does_not_answer_is_read_whole(
    app_server: AppServer, signed_in_page: Page, tracker: str
) -> None:
    """The name written in its card's picture was cut at both ends: « DigitalCore » is wider than the picture."""

    def down(route: Route) -> None:
        """Answer the queue the server serves, with the tracker down."""
        answer = route.fetch()
        queue = {**answer.json(), "outages": [{"tracker": tracker, "since": None, "waiting": 1}]}
        route.fulfill(response=answer, json=queue)

    page = signed_in_page
    page.route("**/api/v1/acquisition/to-handle*", down)
    page.goto(app_server.origin + "/acquisition")
    page.locator('[data-acqtab="todo"]').click()
    name = page.locator("[data-outage] [data-part='card/poster-fallback'] b")
    name.wait_for()
    whole = name.bounding_box()
    picture = page.locator("[data-outage] [data-part='card/poster-fallback']").bounding_box()

    assert whole is not None and picture is not None
    assert whole["x"] >= picture["x"] and whole["x"] + whole["width"] <= picture["x"] + picture["width"]
    # A line of it is a whole word, or a part a hyphen ends.
    lines = name.evaluate("""(b) => {
        const range = document.createRange(), text = b.firstChild, tops = [];
        for (let at = 0; at < text.length; at++) {
            range.setStart(text, at); range.setEnd(text, at + 1);
            const top = Math.round(range.getBoundingClientRect().top);
            if (at === 0 || top > tops[tops.length - 1].top) tops.push({ top, before: text.data[at - 1] });
        }
        return tops.slice(1).map((line) => line.before);
    }""")
    assert set(lines) <= {"-", " "}
