"""Tests for scripts/check-served-agreement.py (served-state P33, the lot's meter).

The script walks the v1 API of an environment and prints one line per disagreement between
two operations that serve an answer about the same medium. These tests run its ``main`` against
a FABRICATED server (``World``): a small consistent environment that passes clean, which each
test then bends in ONE place so two operations disagree. A check that cannot be made to fail is
no check, so each test shows exit 1 and the line naming both operations.

- ``test_a_consistent_world_agrees`` — the clean world: exit 0, the coverage line and the
  served commit printed, the checks that cannot be made yet named.
- the counters: ``test_counter_*``.
- the one tab: ``test_one_tab_*``.
- followed and held: ``test_held_*``, ``test_followed_*``.
- the three baseline checks: ``test_rm1_*`` (journey ended or medium held while carded),
  ``test_rm3_rm4_*`` (the queue section against the follow status), ``test_rm6_*`` (the outage's
  waiting count against the cards that wait on that tracker).
- it cannot pass by seeing nothing: ``test_an_operation_that_errors_is_exit_1``,
  ``test_a_walk_of_fewer_media_than_served_is_exit_1``, ``test_a_failed_sign_in_is_exit_1``.
- the discipline: logout in ``finally``, no secret printed, a pause between calls, the public
  address only.
"""

from __future__ import annotations

import copy
import importlib.util as _util
import sys
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check-served-agreement.py"

_spec = _util.spec_from_file_location("check_served_agreement", SCRIPT)
assert _spec is not None, f"Could not load spec from {SCRIPT}"
_mod = _util.module_from_spec(_spec)
assert _spec.loader is not None
# Registered before exec_module so the @dataclass decorators can resolve their module.
sys.modules["check_served_agreement"] = _mod
_spec.loader.exec_module(_mod)

main = _mod.main

BASE = "https://env.example.test"
LOGIN = "walker@example.test"
PASSWORD = "not-a-real-password-7731"
ENV = {"TM_STAGING_LOGIN": LOGIN, "TM_STAGING_PASSWORD": PASSWORD}
PAGE = 1  # the fabricated server pages ONE item at a time: the walk must reach the last page.

# The rungs of a card on its way: the downloading rung is the one in motion.
DOWNLOADING = [
    {"rung": "requested", "state": "done"},
    {"rung": "searched", "state": "done"},
    {"rung": "grabbed", "state": "done"},
    {"rung": "downloading", "state": "now"},
    {"rung": "arrived", "state": "pending"},
    {"rung": "shelved", "state": "pending"},
]
ENDED = [
    {"rung": name, "state": "done"}
    for name in ("requested", "searched", "grabbed", "downloading", "arrived", "shelved")
]
ASIDE = [*DOWNLOADING[:3], {"rung": "downloading", "state": "aside", "at": 1}, *DOWNLOADING[4:]]
BLOCKED = [
    *DOWNLOADING[:3],
    {"rung": "downloading", "state": "blocked", "reason": "ratio_below_threshold"},
    *DOWNLOADING[4:],
]


def _waiting_on(tracker: str | None) -> list[dict[str, Any]]:
    """A ladder whose searched rung waits on a tracker that does not answer.

    Args:
        tracker: The tracker the rung names, or None for a rung that names none.

    Returns:
        The ladder.
    """
    rung: dict[str, Any] = {"rung": "searched", "state": "waiting", "reason": "tracker_unreachable"}
    if tracker is not None:
        rung["tracker"] = tracker
    return [{"rung": "requested", "state": "done"}, rung, {"rung": "grabbed", "state": "pending"}]


def catalogue(world: World, seasons: dict[int, list[tuple[int, str]]]) -> None:
    """Make the media sheet of the show serve its catalogue: ``{season: [(episode, air date)]}``.

    Args:
        world: The fabricated server.
        seasons: The catalogue by season, each episode with its air date (an ISO date, or a far future one).
    """
    sheet = dict(world.routes["/api/v1/media/tvdb/100"])
    sheet["episodes"] = {
        str(season): [{"number": number, "title": None, "airDate": day} for number, day in episodes]
        for season, episodes in seasons.items()
    }
    world.put("/api/v1/media/tvdb/100", sheet)


PAST, FUTURE = "2020-01-01", "2999-01-01"


def card(title: str = "Silo", *, ladder: list[dict[str, Any]] | None = None, **fields: Any) -> dict[str, Any]:
    """One fabricated queue card of the show Silo (tvdb 100), episode 2 of season 1.

    Args:
        title: The card's title.
        ladder: Its ladder; the downloading ladder by default.
        **fields: Fields that replace the defaults.

    Returns:
        The card.
    """
    base: dict[str, Any] = {
        "journeyId": "J1",
        "acquisitionId": "A1",
        "mediaId": None,
        "title": title,
        "kind": "show",
        "ids": {"tvdb": 100},
        "season": 1,
        "episode": 2,
        "ladder": DOWNLOADING if ladder is None else ladder,
        "requesters": [{"id": "u1", "name": "Walker", "via": "follow"}],
    }
    base.update(fields)
    return base


def movie_card(**fields: Any) -> dict[str, Any]:
    """One fabricated queue card of the film Heat (tmdb 200).

    Args:
        **fields: Fields that replace the defaults.

    Returns:
        The card.
    """
    return card(
        "Heat",
        journeyId="J2",
        acquisitionId="A2",
        kind="movie",
        ids={"tmdb": 200},
        season=None,
        episode=None,
        requesters=[],
        **fields,
    )


def _episode(number: int, state: str) -> dict[str, Any]:
    return {"episode": number, "title": None, "airDate": "2024-01-01", "state": state, "lastSearchOutcome": None}


class World:
    """A fabricated environment: every answer a route serves, and the calls made to it."""

    def __init__(self) -> None:
        """Build the CONSISTENT world: two media, one follow, an empty queue."""
        silo = {
            "title": "Silo",
            "ids": {"tvdb": 100},
            "kind": "show",
            "category": "tv_shows",
            "poster": None,
            "year": 2023,
        }
        heat = {
            "title": "Heat",
            "ids": {"tmdb": 200},
            "kind": "movie",
            "category": "movies",
            "poster": None,
            "year": 1995,
        }
        self.items = [silo, heat]
        self.total = 2
        self.routes: dict[str, Any] = {
            "/api/v1/health": {"status": "ok", "buildCommit": "abc1234def"},
            "/api/v1/library/categories": [{"id": "tv_shows", "count": 1}, {"id": "movies", "count": 1}],
            "/api/v1/library/incomplete": [],
            "/api/v1/acquisition/followed": [
                {
                    "title": "Silo",
                    "kind": "show",
                    "status": "up_to_date",
                    "owned": 2,
                    "aired": 2,
                    "ids": {"tvdb": 100},
                    "requesters": [{"id": "u1", "name": "Walker"}],
                }
            ],
            "/api/v1/acquisition/to-handle": {
                "takeable": [],
                "blocked": [],
                "inFlight": [],
                "arrivals": [],
                "outages": [],
            },
            "/api/v1/staging/media": {"stuck": [], "moving": [], "settled": []},
            "/api/v1/library/membership?tvdb:100": {
                "inLibrary": True,
                "rows": 1,
                "incomplete": False,
                "ids": {"tvdb": 100},
                "kind": "show",
            },
            "/api/v1/library/membership?tmdb:200": {
                "inLibrary": True,
                "rows": 1,
                "incomplete": False,
                "ids": {"tmdb": 200},
                "kind": "movie",
            },
            "/api/v1/media/tvdb/100": {"title": "Silo", "kind": "show", "owned": True, "ids": {"tvdb": 100}},
            "/api/v1/media/tmdb/200": {"title": "Heat", "kind": "movie", "owned": True, "ids": {"tmdb": 200}},
            "/api/v1/media/tvdb/100/seasons": {
                "seasons": [{"number": 1, "episodes": 2, "offCatalogue": []}],
                "owned": {"1": [1, 2]},
                "aired": {"1": 2},
            },
            "/api/v1/acquisition/followed/tvdb:100/completeness": {
                "followedId": "tvdb:100",
                "title": "Silo",
                "kind": "show",
                "source": "cache",
                "providerCatalogEmpty": False,
                "seasons": [
                    {
                        "season": 1,
                        "total": 2,
                        "owned": 2,
                        "queued": 0,
                        "announced": 0,
                        "episodes": [_episode(1, "in_library"), _episode(2, "in_library")],
                    }
                ],
            },
            "/api/v1/acquisition/journeys/J1": DOWNLOADING,
            "/api/v1/acquisition/journeys/J2": DOWNLOADING,
            "/api/v1/auth/login": {"id": "u1", "name": "Walker"},
            "/api/v1/auth/logout": {"ok": True},
        }
        self.status: dict[str, int] = {}
        self.calls: list[tuple[str, str]] = []
        self.sleeps: list[float] = []
        self.raise_on: str | None = None

    def put(self, route: str, body: Any) -> None:
        """Replace one route's answer.

        Args:
            route: The route key.
            body: Its new answer.
        """
        assert route in self.routes, route
        self.routes[route] = body

    def fail(self, route: str, status: int) -> None:
        """Make one route answer an error status.

        Args:
            route: The route key.
            status: The HTTP status.
        """
        self.status[route] = status

    def queue(self, **lists: list[dict[str, Any]]) -> None:
        """Put cards in the queue's lists.

        Args:
            **lists: Cards by list name (``inFlight``, ``arrivals``, ``blocked``, ``takeable``).
        """
        queue = self.routes["/api/v1/acquisition/to-handle"]
        for name, cards in lists.items():
            queue[name] = copy.deepcopy(cards)

    def transport(self, method: str, path: str, params: dict[str, Any] | None, body: Any) -> tuple[int, Any]:
        """Answer one request the way the server would.

        Args:
            method: GET or POST.
            path: The path.
            params: The query parameters.
            body: The JSON body.

        Returns:
            The status and the answer.
        """
        path = unquote(path)
        self.calls.append((method, path))
        if self.raise_on is not None and path.endswith(self.raise_on):
            raise RuntimeError("the walk died")
        if path == "/api/v1/auth/login":
            ok = body == {"email": LOGIN, "password": PASSWORD}
            return (
                (200, self.routes[path])
                if ok and self.status.get(path) is None
                else (self.status.get(path, 401), {"title": "refused"})
            )
        if path == "/api/v1/library/items":
            page = int((params or {}).get("page", 0))
            chunk = self.items[page * PAGE : (page + 1) * PAGE]
            return 200, {"items": chunk, "total": self.total, "matching": self.total, "loaded": self.total}
        key = path
        if path == "/api/v1/library/membership":
            assert params is not None
            key = f"{path}?{params['provider']}:{params['providerId']}"
        if key in self.status:
            return self.status[key], {"title": "problem"}
        if key not in self.routes:
            return 404, {"title": "not found"}
        return 200, self.routes[key]

    def run(self, capsys: pytest.CaptureFixture[str], **overrides: Any) -> tuple[int, str]:
        """Run the script against this world.

        Args:
            capsys: The capture fixture.
            **overrides: Arguments of ``main`` that replace the defaults.

        Returns:
            The exit code and what the script printed.
        """
        arguments = overrides.pop("argv", ["--base-url", BASE])
        code = main(
            arguments,
            transport=overrides.pop("transport", self.transport),
            env=overrides.pop("env", ENV),
            sleep=self.sleeps.append,
        )
        return code, capsys.readouterr().out


def _lines(out: str, check: str) -> list[str]:
    return [line for line in out.splitlines() if line.startswith(f"[{check}]")]


# ---------------------------------------------------------------------------
# The clean world
# ---------------------------------------------------------------------------


def test_a_consistent_world_agrees(capsys: pytest.CaptureFixture[str]) -> None:
    """The consistent world is exit 0, prints its coverage beside the served commit, and says what it cannot check."""
    world = World()
    code, out = world.run(capsys)
    assert code == 0, out
    assert "served commit: abc1234def" in out
    assert "coverage: media 2/2, follows 1/1, acquisitions 0/0" in out
    for name in ("served tab", "tab counters", "current rung", "episode state", "followed by whom"):
        assert f"cannot be checked yet: {name}" in out
    assert not [line for line in out.splitlines() if line.startswith("[")]


# ---------------------------------------------------------------------------
# The counters
# ---------------------------------------------------------------------------


def test_counter_category_count_against_the_walked_list(capsys: pytest.CaptureFixture[str]) -> None:
    """A category pill that says 2 over a list of 1 names the categories and the listing."""
    world = World()
    world.put("/api/v1/library/categories", [{"id": "tv_shows", "count": 1}, {"id": "movies", "count": 2}])
    code, out = world.run(capsys)
    assert code == 1
    assert any(
        "readLibraryCategories" in line and "readLibraryItems" in line and "movies" in line
        for line in _lines(out, "counter")
    ), out


def test_counter_listing_total_against_the_walked_list(capsys: pytest.CaptureFixture[str]) -> None:
    """A total the listing claims, over fewer rows than it serves, is exit 1 with both operations named."""
    world = World()
    world.total = 3
    code, out = world.run(capsys)
    assert code == 1
    assert any("readLibraryItems.total" in line for line in _lines(out, "counter"))
    assert "coverage: media 2/3" in out


def test_counter_follow_aired_against_the_panel(capsys: pytest.CaptureFixture[str]) -> None:
    """A follow's « owned/aired » that the follow panel's seasons do not add up to names both operations."""
    world = World()
    follows = world.routes["/api/v1/acquisition/followed"]
    follows[0]["aired"] = 3
    code, out = world.run(capsys)
    assert code == 1
    lines = [line for line in _lines(out, "counter") if "readFollowCompleteness" in line]
    assert lines and lines[0].startswith("[counter] Silo | show:tvdb:100"), out
    assert "readFollows.aired = 3" in lines[0]


def test_counter_season_owned_against_its_episodes(capsys: pytest.CaptureFixture[str]) -> None:
    """A season that counts 2 owned over episodes of which one is held disagrees with its own list."""
    world = World()
    panel = world.routes["/api/v1/acquisition/followed/tvdb:100/completeness"]
    panel["seasons"][0]["episodes"][1]["state"] = "to_grab"
    code, out = world.run(capsys)
    assert code == 1
    assert any("seasons[1].owned" in line and "episodes" in line for line in _lines(out, "counter"))


# ---------------------------------------------------------------------------
# One tab
# ---------------------------------------------------------------------------


def test_one_tab_the_same_acquisition_in_two_lists(capsys: pytest.CaptureFixture[str]) -> None:
    """An acquisition in flight in one list and set aside in another sits in two tabs: both lists named."""
    world = World()
    world.queue(inFlight=[card()], arrivals=[card(ladder=ASIDE)])
    code, out = world.run(capsys)
    assert code == 1
    (line,) = _lines(out, "one-tab")
    assert "Silo" in line and "show:tvdb:100" in line
    assert "readAcquisitionQueue.inFlight = now" in line and "readAcquisitionQueue.arrivals = aside" in line


def test_one_tab_the_card_against_its_journey(capsys: pytest.CaptureFixture[str]) -> None:
    """A card in flight whose journey reads blocked sits in « En cours » and « À traiter »: card and journey named."""
    world = World()
    world.queue(inFlight=[card()])
    world.put("/api/v1/acquisition/journeys/J1", BLOCKED)
    code, out = world.run(capsys)
    assert code == 1
    (line,) = _lines(out, "one-tab")
    assert "readAcquisitionQueue.inFlight = now" in line and "readJourney = todo" in line


# ---------------------------------------------------------------------------
# Held and followed
# ---------------------------------------------------------------------------


def test_held_listing_against_membership(capsys: pytest.CaptureFixture[str]) -> None:
    """A medium the listing serves that the membership read says the library does not hold."""
    world = World()
    world.put(
        "/api/v1/library/membership?tmdb:200",
        {"inLibrary": False, "rows": 0, "incomplete": False, "ids": None, "kind": None},
    )
    code, out = world.run(capsys)
    assert code == 1
    (line,) = _lines(out, "held")
    assert line.startswith("[held] Heat | movie:tmdb:200")
    assert "readLibraryItems = held" in line and "readLibraryMembership = not held" in line


def test_held_listing_against_the_media_sheet(capsys: pytest.CaptureFixture[str]) -> None:
    """A medium the listing serves that its own sheet says is not owned."""
    world = World()
    world.put("/api/v1/media/tvdb/100", {"title": "Silo", "kind": "show", "owned": False, "ids": {"tvdb": 100}})
    code, out = world.run(capsys)
    assert code == 1
    assert any(
        "readLibraryItems = held" in line and "readMediaSheet = not held" in line for line in _lines(out, "held")
    )


def test_followed_follows_against_the_panel(capsys: pytest.CaptureFixture[str]) -> None:
    """A follow the follows list serves for which the follow panel answers « not followed » (404)."""
    world = World()
    world.fail("/api/v1/acquisition/followed/tvdb:100/completeness", 404)
    code, out = world.run(capsys)
    assert code == 1
    (line,) = _lines(out, "followed")
    assert "readFollows = followed" in line and "readFollowCompleteness = not followed" in line


def test_followed_card_requested_by_a_follow_nobody_holds(capsys: pytest.CaptureFixture[str]) -> None:
    """A card that says a follow asked for it, over a follows list that does not hold the medium."""
    world = World()
    world.put("/api/v1/acquisition/followed", [])
    world.queue(inFlight=[card()])
    code, out = world.run(capsys)
    assert code == 1
    assert any(
        "readFollows = not followed" in line and "readAcquisitionQueue.inFlight" in line
        for line in _lines(out, "followed")
    )


# ---------------------------------------------------------------------------
# The three baseline checks
# ---------------------------------------------------------------------------


def test_rm1_carded_while_its_journey_is_ended(capsys: pytest.CaptureFixture[str]) -> None:
    """RM-1: a card in a queue section whose journey reads every rung done."""
    world = World()
    world.queue(inFlight=[card()])
    world.put("/api/v1/acquisition/journeys/J1", ENDED)
    code, out = world.run(capsys)
    assert code == 1
    lines = _lines(out, "carded-but-done")
    assert any("readAcquisitionQueue.inFlight = now" in line and "readJourney = ended" in line for line in lines), out


def test_rm1_carded_while_its_medium_is_held(capsys: pytest.CaptureFixture[str]) -> None:
    """RM-1: a film carded in flight while the library holds it."""
    world = World()
    world.queue(inFlight=[movie_card()])
    code, out = world.run(capsys)
    assert code == 1
    lines = _lines(out, "carded-but-done")
    assert any(
        line.startswith("[carded-but-done] Heat | movie:tmdb:200")
        and "readAcquisitionQueue.inFlight = now" in line
        and "readLibraryMembership = held" in line
        for line in lines
    ), out


def test_rm1_an_episode_carded_while_its_episode_is_held(capsys: pytest.CaptureFixture[str]) -> None:
    """RM-1 for a show: the episode the card is of is in the owned list of the seasons read."""
    world = World()
    world.queue(inFlight=[card()])
    code, out = world.run(capsys)
    assert code == 1
    assert any("readMediaSeasons" in line and "S01E02" in line for line in _lines(out, "carded-but-done")), out


def test_rm3_rm4_in_flight_over_an_episode_the_follow_calls_held(capsys: pytest.CaptureFixture[str]) -> None:
    """RM-3: a queue card in flight for an episode the follow panel reads in the library."""
    world = World()
    world.queue(inFlight=[card()])
    world.put("/api/v1/acquisition/journeys/J1", DOWNLOADING)
    code, out = world.run(capsys)
    assert code == 1
    lines = _lines(out, "queue-vs-follow")
    assert any(
        "readAcquisitionQueue.inFlight = now" in line and "readFollowCompleteness S01E02 = in_library" in line
        for line in lines
    ), out


def test_rm3_rm4_in_flight_over_an_episode_nothing_moves_on(capsys: pytest.CaptureFixture[str]) -> None:
    """RM-4: a queue card in flight for an episode the follow reads « unverified » (nothing moves)."""
    world = World()
    panel = world.routes["/api/v1/acquisition/followed/tvdb:100/completeness"]
    panel["seasons"][0]["episodes"][1]["state"] = "unverified"
    panel["seasons"][0]["owned"] = 1
    world.routes["/api/v1/acquisition/followed"][0]["aired"] = 2
    world.routes["/api/v1/acquisition/followed"][0]["owned"] = 1
    world.put("/api/v1/media/tvdb/100/seasons", {"seasons": [], "owned": {"1": [1]}, "aired": {"1": 2}})
    world.queue(inFlight=[card()])
    code, out = world.run(capsys)
    assert code == 1
    assert any("readFollowCompleteness S01E02 = unverified" in line for line in _lines(out, "queue-vs-follow")), out


def test_rm6_outage_waiting_against_the_cards(capsys: pytest.CaptureFixture[str]) -> None:
    """RM-6: an outage that says 2 waiting over one card that shows a wait on that tracker."""
    world = World()
    world.queue(
        inFlight=[card(ladder=_waiting_on("TRK-A"))],
        outages=[{"tracker": "TRK-A", "since": 1, "waiting": 2}],
    )
    code, out = world.run(capsys)
    assert code == 1
    (line,) = _lines(out, "outage-waiting")
    assert "readAcquisitionQueue.outages[TRK-A].waiting = 2" in line
    assert "readAcquisitionQueue cards waiting on TRK-A = 1" in line


def test_rm6_a_card_waits_on_a_tracker_no_outage_names(capsys: pytest.CaptureFixture[str]) -> None:
    """RM-6: a card waits on a tracker the outages do not list."""
    world = World()
    world.queue(inFlight=[card(ladder=_waiting_on("TRK-B"))])
    code, out = world.run(capsys)
    assert code == 1
    assert any("readAcquisitionQueue.outages[TRK-B] = absent" in line for line in _lines(out, "outage-waiting")), out


# ---------------------------------------------------------------------------
# It cannot pass by seeing nothing
# ---------------------------------------------------------------------------


def test_an_operation_that_errors_is_exit_1(capsys: pytest.CaptureFixture[str]) -> None:
    """An operation that answers an error is exit 1 and a line that names it, never a skip."""
    world = World()
    world.fail("/api/v1/library/membership?tvdb:100", 500)
    code, out = world.run(capsys)
    assert code == 1
    assert any(
        line.startswith("[read-failure]") and "readLibraryMembership" in line and "500" in line
        for line in out.splitlines()
    )
    assert "coverage: media 1/2" in out


def test_a_walk_of_fewer_media_than_served_is_exit_1(capsys: pytest.CaptureFixture[str]) -> None:
    """The listing serves a total the walk does not reach: the coverage line says it and the exit is 1."""
    world = World()
    world.total = 5
    code, out = world.run(capsys)
    assert code == 1
    assert "coverage: media 2/5" in out
    assert "walked fewer than served" in out


def test_a_failed_sign_in_is_exit_1(capsys: pytest.CaptureFixture[str]) -> None:
    """A sign-in the server refuses is exit 1; nothing else is read, and the secret is not printed."""
    world = World()
    world.fail("/api/v1/auth/login", 401)
    code, out = world.run(capsys)
    assert code == 1
    assert "sign-in failed" in out
    assert [call for call in world.calls if call[0] == "GET" and "/library/" in call[1]] == []
    assert PASSWORD not in out and LOGIN not in out


def test_an_unreadable_page_is_exit_1(capsys: pytest.CaptureFixture[str]) -> None:
    """A page that is not JSON is a read failure, not an empty list."""
    world = World()

    def transport(method: str, path: str, params: dict[str, Any] | None, body: Any) -> tuple[int, Any]:
        if unquote(path) == "/api/v1/acquisition/followed":
            return 200, _mod.UNREADABLE
        return world.transport(method, path, params, body)

    code, out = world.run(capsys, transport=transport)
    assert code == 1
    assert any(line.startswith("[read-failure]") and "readFollows" in line for line in out.splitlines())


# ---------------------------------------------------------------------------
# The discipline
# ---------------------------------------------------------------------------


def test_logout_is_called_when_the_walk_dies(capsys: pytest.CaptureFixture[str]) -> None:
    """The session is closed in a finally: a walk that raises still POSTs the logout."""
    world = World()
    world.raise_on = "/library/categories"
    with pytest.raises(RuntimeError):
        world.run(capsys)
    assert ("POST", "/api/v1/auth/logout") in world.calls


def test_a_clean_run_logs_out_once_and_only_reads(capsys: pytest.CaptureFixture[str]) -> None:
    """Only GETs, the sign-in and the logout: nothing else is ever sent."""
    world = World()
    code, _out = world.run(capsys)
    assert code == 0
    posts = [call for call in world.calls if call[0] != "GET"]
    assert posts == [("POST", "/api/v1/auth/login"), ("POST", "/api/v1/auth/logout")]


def test_a_pause_follows_every_read(capsys: pytest.CaptureFixture[str]) -> None:
    """Sequential reads with a pause between them: one sleep per GET, of the asked length."""
    world = World()
    code, _out = world.run(capsys, argv=["--base-url", BASE, "--pause", "0.5"])
    assert code == 0
    gets = [call for call in world.calls if call[0] == "GET"]
    assert len(world.sleeps) == len(gets)
    assert set(world.sleeps) == {0.5}


def test_secrets_are_never_printed(capsys: pytest.CaptureFixture[str]) -> None:
    """Neither the login nor the password appears in the output, whatever the run."""
    world = World()
    world.put("/api/v1/library/categories", [{"id": "tv_shows", "count": 9}])
    _code, out = world.run(capsys)
    assert LOGIN not in out and PASSWORD not in out


def test_only_the_public_address_is_walked(capsys: pytest.CaptureFixture[str]) -> None:
    """A loopback address is refused before any request: the script goes through the public address."""
    world = World()
    code, out = world.run(capsys, argv=["--base-url", "http://127.0.0.1:8712"])
    assert code == 2
    assert world.calls == []
    assert "public address" in out


def test_missing_credentials_are_exit_1_without_a_request(capsys: pytest.CaptureFixture[str]) -> None:
    """No pair in the environment: the names of the missing variables are printed, never a value."""
    world = World()
    code, out = world.run(capsys, env={})
    assert code == 1
    assert "TM_STAGING_LOGIN" in out and "TM_STAGING_PASSWORD" in out
    assert world.calls == []


# ---------------------------------------------------------------------------
# The branches of each check
# ---------------------------------------------------------------------------


def test_counter_follow_against_the_media_seasons(capsys: pytest.CaptureFixture[str]) -> None:
    """A follow's owned count against the seasons read of the same medium, the panel agreeing."""
    world = World()
    world.put("/api/v1/media/tvdb/100/seasons", {"seasons": [], "owned": {"1": [1]}, "aired": {"1": 2}})
    catalogue(world, {1: [(1, PAST), (2, PAST)]})
    code, out = world.run(capsys)
    assert code == 1
    assert any(
        "readFollows.owned = 2" in line and "readMediaSeasons (owned among aired) = 1" in line
        for line in _lines(out, "counter")
    )


def test_counter_incomplete_against_the_media_seasons(capsys: pytest.CaptureFixture[str]) -> None:
    """The incomplete list's owned count against the same show's seasons read."""
    world = World()
    catalogue(world, {1: [(1, PAST), (2, PAST)]})
    world.put(
        "/api/v1/library/incomplete",
        [
            {
                "title": "Silo",
                "owned": 1,
                "aired": 2,
                "ids": {"tvdb": 100},
                "kind": "show",
                "category": "tv_shows",
                "year": 2023,
            }
        ],
    )
    code, out = world.run(capsys)
    assert code == 1
    assert any(
        "readLibraryIncomplete.owned = 1" in line and "readMediaSeasons (owned among aired) = 2" in line
        for line in _lines(out, "counter")
    )


def test_one_tab_a_closure_card_is_in_todo(capsys: pytest.CaptureFixture[str]) -> None:
    """A card with a closure not yet seen sits in « À traiter », the same acquisition in flight in another list."""
    world = World()
    world.queue(inFlight=[card()], arrivals=[card(closure={"reason": "torrent_removed", "at": 1, "winner": None})])
    code, out = world.run(capsys)
    assert code == 1
    assert any(
        "readAcquisitionQueue.inFlight = now" in line and "readAcquisitionQueue.arrivals = todo" in line
        for line in _lines(out, "one-tab")
    )


def test_one_tab_a_takeable_card_is_not_a_tab_of_the_others(capsys: pytest.CaptureFixture[str]) -> None:
    """The same acquisition takeable in one list and in flight in another sits in two places."""
    world = World()
    world.queue(takeable=[card(journeyId=None)], inFlight=[card(journeyId=None)])
    code, out = world.run(capsys)
    assert code == 1
    assert any("readAcquisitionQueue.takeable = takeable" in line for line in _lines(out, "one-tab"))


def test_one_tab_a_card_in_two_lists_of_one_tab_agrees(capsys: pytest.CaptureFixture[str]) -> None:
    """The same acquisition in two lists, in the same tab, is not a disagreement of tabs."""
    world = World()
    world.queue(inFlight=[card()], arrivals=[card()])
    world.put("/api/v1/media/tvdb/100/seasons", {"seasons": [], "owned": {"1": [1]}, "aired": {"1": 2}})
    world.put(
        "/api/v1/acquisition/followed/tvdb:100/completeness",
        {
            "followedId": "tvdb:100",
            "title": "Silo",
            "kind": "show",
            "source": "cache",
            "providerCatalogEmpty": False,
            "seasons": [
                {
                    "season": 1,
                    "total": 2,
                    "owned": 1,
                    "queued": 1,
                    "announced": 0,
                    "episodes": [_episode(1, "in_library"), _episode(2, "acquiring")],
                }
            ],
        },
    )
    world.routes["/api/v1/acquisition/followed"][0]["owned"] = 1
    code, out = world.run(capsys)
    assert code == 0, out


def test_held_a_shelved_card_against_the_membership(capsys: pytest.CaptureFixture[str]) -> None:
    """A card whose shelved rung is done says the library holds it, while the membership says it does not."""
    world = World()
    world.put(
        "/api/v1/library/membership?tmdb:200",
        {"inLibrary": False, "rows": 0, "incomplete": False, "ids": None, "kind": None},
    )
    world.items = [world.items[0]]
    world.total = 1
    world.put("/api/v1/library/categories", [{"id": "tv_shows", "count": 1}])
    world.queue(inFlight=[movie_card(ladder=ENDED)])
    code, out = world.run(capsys)
    assert code == 1
    assert any(
        "readAcquisitionQueue.inFlight = held" in line and "readLibraryMembership = not held" in line
        for line in _lines(out, "held")
    )


def test_rm1_a_season_pack_carded_while_every_aired_episode_is_held(capsys: pytest.CaptureFixture[str]) -> None:
    """RM-1 for a season pack: the owned list holds as many episodes as aired."""
    world = World()
    world.queue(inFlight=[card(episode=None)])
    code, out = world.run(capsys)
    assert code == 1
    assert any("readMediaSeasons = owned 2 of 2 aired of S01" in line for line in _lines(out, "carded-but-done")), out


def test_rm1_a_card_shelved_and_left_is_not_carded(capsys: pytest.CaptureFixture[str]) -> None:
    """An arrival that has left every tab is not « carded »: its ended journey is no disagreement of RM-1."""
    world = World()
    world.queue(arrivals=[card(ladder=ENDED)])
    world.put("/api/v1/acquisition/journeys/J1", ENDED)
    code, out = world.run(capsys)
    assert not _lines(out, "carded-but-done")
    assert not _lines(out, "one-tab")
    assert code == 0, out


def test_rm3_rm4_a_film_in_flight_against_its_follow_status(capsys: pytest.CaptureFixture[str]) -> None:
    """A film card in flight over a follow the status calls up to date."""
    world = World()
    world.routes["/api/v1/acquisition/followed"].append(
        {"title": "Heat", "kind": "movie", "status": "up_to_date", "ids": {"tmdb": 200}, "requesters": []}
    )
    world.put(
        "/api/v1/acquisition/to-handle", {**world.routes["/api/v1/acquisition/to-handle"], "inFlight": [movie_card()]}
    )
    world.routes["/api/v1/acquisition/followed/tmdb:200/completeness"] = {
        "followedId": "tmdb:200",
        "title": "Heat",
        "kind": "movie",
        "source": "unknown",
        "providerCatalogEmpty": False,
        "seasons": [],
    }
    code, out = world.run(capsys)
    assert code == 1
    assert any(
        "readAcquisitionQueue.inFlight = now" in line and "readFollows.status = up_to_date" in line
        for line in _lines(out, "queue-vs-follow")
    )


def test_rm3_rm4_a_takeable_card_against_an_episode_the_follow_holds(capsys: pytest.CaptureFixture[str]) -> None:
    """A takeable card over an episode the follow panel reads in the library."""
    world = World()
    world.queue(takeable=[card(journeyId=None)])
    code, out = world.run(capsys)
    assert code == 1
    assert any(
        "readAcquisitionQueue.takeable = takeable" in line and "= in_library" in line
        for line in _lines(out, "queue-vs-follow")
    )


def test_rm3_rm4_a_season_pack_in_flight_over_a_season_the_follow_holds(capsys: pytest.CaptureFixture[str]) -> None:
    """A season's card in flight over a season whose every episode the follow reads in the library."""
    world = World()
    world.queue(inFlight=[card(episode=None)])
    code, out = world.run(capsys)
    assert code == 1
    assert any("readFollowCompleteness S01 = in_library" in line for line in _lines(out, "queue-vs-follow")), out


def test_rm3_rm4_a_card_over_a_matching_state_agrees(capsys: pytest.CaptureFixture[str]) -> None:
    """A card in flight over an episode the follow calls acquiring is no disagreement of the queue and the follow."""
    world = World()
    panel = world.routes["/api/v1/acquisition/followed/tvdb:100/completeness"]
    panel["seasons"][0]["episodes"][1]["state"] = "acquiring"
    panel["seasons"][0]["owned"] = 1
    world.routes["/api/v1/acquisition/followed"][0]["owned"] = 1
    world.put("/api/v1/media/tvdb/100/seasons", {"seasons": [], "owned": {"1": [1]}, "aired": {"1": 2}})
    world.queue(inFlight=[card()])
    code, out = world.run(capsys)
    assert not _lines(out, "queue-vs-follow")
    assert code == 0, out


def test_rm6_a_card_that_names_no_tracker(capsys: pytest.CaptureFixture[str]) -> None:
    """A card that waits on an outage and names no tracker counts for no outage: said, not dropped."""
    world = World()
    world.queue(inFlight=[card(ladder=_waiting_on(None))], outages=[{"tracker": "TRK-A", "since": 1, "waiting": 1}])
    code, out = world.run(capsys)
    assert code == 1
    assert any("(no tracker named)" in line for line in _lines(out, "outage-waiting"))
    assert any("outages[TRK-A].waiting = 1" in line for line in _lines(out, "outage-waiting"))


def test_rm6_the_same_acquisition_in_two_lists_counts_once(capsys: pytest.CaptureFixture[str]) -> None:
    """An acquisition served by two lists is ONE acquisition waiting on the tracker."""
    world = World()
    waiting = _waiting_on("TRK-A")
    world.queue(
        inFlight=[card(ladder=waiting)],
        arrivals=[card(ladder=waiting)],
        outages=[{"tracker": "TRK-A", "since": 1, "waiting": 1}],
    )
    _code, out = world.run(capsys)
    assert not _lines(out, "outage-waiting")


def test_a_card_with_no_identity_is_said_in_the_coverage_line(capsys: pytest.CaptureFixture[str]) -> None:
    """A card no medium can be told from is counted aloud, not skipped."""
    world = World()
    world.queue(inFlight=[card(kind=None, ids=None, journeyId=None)])
    _code, out = world.run(capsys)
    assert "cards with no usable id 1" in out


def test_every_page_of_a_listing_is_read(capsys: pytest.CaptureFixture[str]) -> None:
    """The listing is read page after page until the served total is reached."""
    world = World()
    _code, _out = world.run(capsys)
    pages = [call for call in world.calls if call[1] == "/api/v1/library/items"]
    assert len(pages) == 2


def test_a_health_that_cannot_be_read_is_exit_1(capsys: pytest.CaptureFixture[str]) -> None:
    """The served commit cannot be told: exit 1, never a blank beside the coverage line."""
    world = World()
    world.fail("/api/v1/health", 500)
    code, out = world.run(capsys)
    assert code == 1
    assert "served commit: unreadable" in out


def test_counter_follow_aired_against_the_media_seasons(capsys: pytest.CaptureFixture[str]) -> None:
    """A follow's aired count against the aired episodes the seasons read serves, the panel agreeing."""
    world = World()
    world.put("/api/v1/media/tvdb/100/seasons", {"seasons": [], "owned": {"1": [1, 2]}, "aired": {"1": 3}})
    code, out = world.run(capsys)
    assert code == 1
    assert any(
        "readFollows.aired = 2" in line and "readMediaSeasons (aired) = 3" in line for line in _lines(out, "counter")
    )


# ---------------------------------------------------------------------------
# Correction round 1: like with like, absent is 0, absorbed, nothing walked
# ---------------------------------------------------------------------------

#: A seasons read that holds the specials and an episode above what aired, besides the two aired ones.
SEASONS_WITH_EXTRAS = {
    "seasons": [],
    "owned": {"0": [1, 2], "1": [1, 2, 3]},
    "aired": {"0": None, "1": 2},
}


def test_owned_rule_two_rules_that_differ_only_by_specials_and_unaired(capsys: pytest.CaptureFixture[str]) -> None:
    """Owned among aired against every held pair, apart by specials and an unaired number: an owned-rule line only."""
    world = World()
    world.put("/api/v1/media/tvdb/100/seasons", SEASONS_WITH_EXTRAS)
    code, out = world.run(capsys)
    assert code == 1
    (line,) = _lines(out, "owned-rule")
    assert "readFollows.owned (owned among aired) = 2" in line
    assert "readMediaSeasons owned (every held pair) = 5" in line
    assert not _lines(out, "counter"), out


def test_owned_rule_the_incomplete_list_against_every_held_pair(capsys: pytest.CaptureFixture[str]) -> None:
    """The incomplete list counts among aired too: it names its rule against the seasons read's."""
    world = World()
    world.put("/api/v1/media/tvdb/100/seasons", SEASONS_WITH_EXTRAS)
    world.put(
        "/api/v1/library/incomplete",
        [
            {
                "title": "Silo",
                "owned": 2,
                "aired": 2,
                "ids": {"tvdb": 100},
                "kind": "show",
                "category": "tv_shows",
                "year": 2023,
            }
        ],
    )
    _code, out = world.run(capsys)
    assert any("readLibraryIncomplete.owned (owned among aired) = 2" in line for line in _lines(out, "owned-rule"))
    assert not _lines(out, "counter"), out


def test_counter_a_same_rule_disagreement_is_a_counter_line(capsys: pytest.CaptureFixture[str]) -> None:
    """Owned among aired against owned among aired, one episode apart: a counter line, the rule being the same."""
    world = World()
    world.put("/api/v1/media/tvdb/100/seasons", {"seasons": [], "owned": {"0": [1], "1": [1, 2, 3]}, "aired": {"1": 3}})
    catalogue(world, {1: [(1, PAST), (2, PAST), (3, PAST)]})
    world.routes["/api/v1/acquisition/followed"][0]["aired"] = 3
    code, out = world.run(capsys)
    assert code == 1
    assert any(
        "readFollows.owned = 2" in line and "readMediaSeasons (owned among aired) = 3" in line
        for line in _lines(out, "counter")
    )


def test_counter_absent_counts_read_as_zero_and_say_it_apart(capsys: pytest.CaptureFixture[str]) -> None:
    """A follow that serves no owned and no aired reads as 0 against a panel of 0: no line, one info line, exit 0."""
    world = World()
    follow = world.routes["/api/v1/acquisition/followed"][0]
    del follow["owned"], follow["aired"]
    world.put(
        "/api/v1/acquisition/followed/tvdb:100/completeness",
        {
            "followedId": "tvdb:100",
            "title": "Silo",
            "kind": "show",
            "source": "unknown",
            "providerCatalogEmpty": True,
            "seasons": [],
        },
    )
    world.put("/api/v1/media/tvdb/100/seasons", {"seasons": [], "owned": {}, "aired": {}})
    world.put(
        "/api/v1/library/membership?tvdb:100",
        {"inLibrary": True, "rows": 1, "incomplete": False, "ids": {"tvdb": 100}, "kind": "show"},
    )
    code, out = world.run(capsys)
    assert not _lines(out, "counter") and not _lines(out, "owned-rule"), out
    assert any(
        line.startswith("[info] Silo | show:tvdb:100 | readFollows serves no owned and no aired")
        for line in out.splitlines()
    )
    assert code == 0, out


def test_counter_absent_counts_against_a_real_count_are_a_disagreement(capsys: pytest.CaptureFixture[str]) -> None:
    """A follow that serves no count against a panel that counts 2 owned and 2 aired is a disagreement."""
    world = World()
    follow = world.routes["/api/v1/acquisition/followed"][0]
    del follow["owned"], follow["aired"]
    code, out = world.run(capsys)
    assert code == 1
    assert any("readFollows.owned = 0" in line and "readFollowCompleteness" in line for line in _lines(out, "counter"))


def test_an_absorbed_card_is_in_no_tab(capsys: pytest.CaptureFixture[str]) -> None:
    """A card a season's recovery covers is drawn in no tab: no RM-1, no RM-3 and no one-tab line for it."""
    world = World()
    world.queue(inFlight=[card(absorbedBy="A9")])
    _code, out = world.run(capsys)
    assert not _lines(out, "carded-but-done"), out
    assert not _lines(out, "queue-vs-follow"), out
    assert not _lines(out, "one-tab"), out


def test_an_absorbed_card_is_covered_against_a_card_in_flight(capsys: pytest.CaptureFixture[str]) -> None:
    """The same acquisition covered in one list and in flight in another sits in two places."""
    world = World()
    world.queue(inFlight=[card()], arrivals=[card(absorbedBy="A9")])
    _code, out = world.run(capsys)
    assert any("readAcquisitionQueue.arrivals = covered" in line for line in _lines(out, "one-tab")), out


def test_a_walk_that_saw_nothing_is_exit_1(capsys: pytest.CaptureFixture[str]) -> None:
    """A server that answers 200 with empty lists everywhere is not proof of agreement."""
    world = World()
    world.items, world.total = [], 0
    world.put("/api/v1/library/categories", [])
    world.put("/api/v1/acquisition/followed", [])
    code, out = world.run(capsys)
    assert code == 1
    assert "walked nothing" in out


# ---------------------------------------------------------------------------
# Correction round 2: the server's set intersection, not a count
# ---------------------------------------------------------------------------

#: A season whose catalogue lists 1, 2, 3, 5, 6 (no 4), all dated and past.
GAP = [(1, PAST), (2, PAST), (3, PAST), (5, PAST), (6, PAST)]


def incomplete_of(owned: int) -> list[dict[str, Any]]:
    """The incomplete list holding the show with a count.

    Args:
        owned: What the list serves as owned.

    Returns:
        The list's answer.
    """
    return [
        {
            "title": "Silo",
            "owned": owned,
            "aired": 5,
            "ids": {"tvdb": 100},
            "kind": "show",
            "category": "tv_shows",
            "year": 2023,
        }
    ]


def _incomplete_lines(out: str, *kinds: str) -> list[str]:
    """The lines of the given kinds that name the incomplete list's owned count.

    Args:
        out: The script's output.
        kinds: The kinds to keep.

    Returns:
        The matching lines.
    """
    return [line for kind in kinds for line in _lines(out, kind) if "readLibraryIncomplete.owned" in line]


def test_the_exact_intersection_a_gap_in_the_catalogue_is_no_disagreement(capsys: pytest.CaptureFixture[str]) -> None:
    """Catalogue 1, 2, 3, 5, 6 and held 1-5: the server serves 4 (the pairs 1, 2, 3, 5), not the 5 a count gives."""
    world = World()
    world.put("/api/v1/media/tvdb/100/seasons", {"seasons": [], "owned": {"1": [1, 2, 3, 4, 5]}, "aired": {"1": 5}})
    catalogue(world, {1: GAP})
    world.put("/api/v1/library/incomplete", incomplete_of(4))
    _code, out = world.run(capsys)
    assert not _incomplete_lines(out, "counter", "owned-approx"), out


def test_the_exact_intersection_the_server_serving_the_count_is_a_counter(capsys: pytest.CaptureFixture[str]) -> None:
    """The same catalogue and held 1-5: a list that serves 5 is wrong by the set intersection, a counter line."""
    world = World()
    world.put("/api/v1/media/tvdb/100/seasons", {"seasons": [], "owned": {"1": [1, 2, 3, 4, 5]}, "aired": {"1": 5}})
    catalogue(world, {1: GAP})
    world.put("/api/v1/library/incomplete", incomplete_of(5))
    _code, out = world.run(capsys)
    assert any(
        "readLibraryIncomplete.owned = 5" in line and "readMediaSeasons (owned among aired) = 4" in line
        for line in _lines(out, "counter")
    )


def test_the_exact_intersection_holds_for_the_mirror_case(capsys: pytest.CaptureFixture[str]) -> None:
    """Catalogue 1, 2, 3, 5, 6 and held 1, 2, 3, 5, 6: the server serves 5, the count's ``<= 5`` gives 4."""
    world = World()
    world.put("/api/v1/media/tvdb/100/seasons", {"seasons": [], "owned": {"1": [1, 2, 3, 5, 6]}, "aired": {"1": 5}})
    catalogue(world, {1: GAP})
    world.put("/api/v1/library/incomplete", incomplete_of(5))
    _code, out = world.run(capsys)
    assert not _incomplete_lines(out, "counter", "owned-approx"), out


def test_a_future_episode_has_not_aired(capsys: pytest.CaptureFixture[str]) -> None:
    """An episode dated after today, and a special, are not in the aired pairs the intersection uses."""
    world = World()
    world.put("/api/v1/media/tvdb/100/seasons", {"seasons": [], "owned": {"1": [1, 2], "0": [1]}, "aired": {"1": 1}})
    catalogue(world, {0: [(1, PAST)], 1: [(1, PAST), (2, FUTURE)]})
    world.put("/api/v1/library/incomplete", incomplete_of(1))
    _code, out = world.run(capsys)
    assert not _incomplete_lines(out, "counter", "owned-approx"), out


def test_owned_approx_without_a_catalogue_the_list_serving_less_is_approximate(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """No catalogue read: a list serving LESS than the derivation may come from a gap, an owned-approx line."""
    world = World()
    world.put("/api/v1/media/tvdb/100/seasons", {"seasons": [], "owned": {"1": [1, 2, 3, 4, 5]}, "aired": {"1": 5}})
    world.put("/api/v1/library/incomplete", incomplete_of(4))
    code, out = world.run(capsys)
    assert code == 1
    (line,) = _incomplete_lines(out, "owned-approx")
    assert "readLibraryIncomplete.owned = 4" in line and "approximate) = 5" in line
    assert not _incomplete_lines(out, "counter")


def test_owned_approx_without_a_catalogue_the_mirror_case_is_approximate(capsys: pytest.CaptureFixture[str]) -> None:
    """No catalogue read: held 1, 2, 3, 5, 6 with 5 aired. The server may serve 5 where the derivation gives 4."""
    world = World()
    world.put("/api/v1/media/tvdb/100/seasons", {"seasons": [], "owned": {"1": [1, 2, 3, 5, 6]}, "aired": {"1": 5}})
    world.put("/api/v1/library/incomplete", incomplete_of(5))
    _code, out = world.run(capsys)
    assert _incomplete_lines(out, "owned-approx")
    assert not _incomplete_lines(out, "counter")


def test_counter_without_a_catalogue_a_list_above_what_the_rule_can_give_is_a_counter(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """No catalogue read: 5 held, 5 aired: at most 5 owned among aired. A list serving 6 is no gap."""
    world = World()
    world.put("/api/v1/media/tvdb/100/seasons", {"seasons": [], "owned": {"1": [1, 2, 3, 4, 5]}, "aired": {"1": 5}})
    world.put("/api/v1/library/incomplete", incomplete_of(6))
    _code, out = world.run(capsys)
    assert any(
        "readLibraryIncomplete.owned = 6" in line and "(at most owned among aired) = 5" in line
        for line in _lines(out, "counter")
    )
    assert not _incomplete_lines(out, "owned-approx")


def test_owned_approx_counts_toward_exit_1(capsys: pytest.CaptureFixture[str]) -> None:
    """An owned-approx line alone is exit 1, and the last line splits the kinds."""
    world = World()
    world.put("/api/v1/media/tvdb/100/seasons", {"seasons": [], "owned": {"1": [1, 2, 3, 4, 5]}, "aired": {"1": 5}})
    world.put("/api/v1/library/incomplete", incomplete_of(4))
    code, out = world.run(capsys)
    assert code == 1
    last = out.strip().splitlines()[-1]
    assert "counter: 1, owned-rule: 2, owned-approx: 2, other: 0" in last, last


def test_aired_pairs_leave_out_the_specials_and_the_undated() -> None:
    """The server's ``aired_pairs``: season 1 or later, dated, on or before today, nothing else."""
    from datetime import date

    sheet = {
        "episodes": {
            "0": [{"number": 1, "airDate": PAST}],
            "1": [
                {"number": 1, "airDate": PAST},
                {"number": 2, "airDate": None},
                {"number": 3, "airDate": FUTURE},
                {"number": 4},
                {"number": 5, "airDate": "2024-02-02"},
            ],
        }
    }
    assert _mod.aired_pairs_of(sheet, date(2024, 2, 2)) == {(1, 1), (1, 5)}
    assert _mod.aired_pairs_of({"title": "no catalogue"}, date(2024, 2, 2)) is None


def test_counter_without_a_catalogue_the_ceiling_is_capped_by_the_aired_count(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Five held and three aired give at most 3 owned among aired: a list serving 4 is above it, a counter."""
    world = World()
    world.put("/api/v1/media/tvdb/100/seasons", {"seasons": [], "owned": {"1": [1, 2, 3, 4, 5]}, "aired": {"1": 3}})
    world.put("/api/v1/library/incomplete", incomplete_of(4))
    _code, out = world.run(capsys)
    assert any("(at most owned among aired) = 3" in line for line in _incomplete_lines(out, "counter")), out


def test_the_served_tally_of_scattered_aired_numbers_agrees_with_the_incomplete_row(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Row 801's shape: 27 aired numbers scattered between 1 and 98, held 1..41, read 0 disagreements.

    The seasons read serves the tally the incomplete list prints (13 of 27); the meter rebuilds the server's
    intersection from the catalogue and finds the two equal.
    """
    low = [1, 3, 5, 7, 9, 12, 15, 19, 22, 26, 30, 33, 40]
    high = [44, 47, 50, 53, 57, 60, 64, 68, 71, 75, 80, 86, 91, 98]
    world = World()
    world.put("/api/v1/acquisition/followed", [])
    catalogue(world, {1: [(number, PAST) for number in low + high] + [(2, FUTURE)]})
    world.put(
        "/api/v1/media/tvdb/100/seasons",
        {
            "seasons": [{"number": 1, "episodes": 28, "offCatalogue": []}],
            "owned": {"1": list(range(1, 42))},
            "aired": {"1": 27},
            "tally": {"aired": 27, "owned": 13},
            "heldAired": {"1": 13},
            "missing": {"1": high},
        },
    )
    membership = dict(world.routes["/api/v1/library/membership?tvdb:100"], incomplete=True)
    world.put("/api/v1/library/membership?tvdb:100", membership)
    world.put(
        "/api/v1/library/incomplete",
        [
            {
                "title": "Silo",
                "owned": 13,
                "aired": 27,
                "ids": {"tvdb": 100},
                "kind": "show",
                "category": "tv_shows",
                "year": 2023,
            }
        ],
    )
    code, out = world.run(capsys)
    assert not [line for line in out.splitlines() if line.startswith("[")], out
    assert code == 0, out


def test_a_served_tally_that_differs_from_the_incomplete_row_is_a_counter(capsys: pytest.CaptureFixture[str]) -> None:
    """With the seasons read serving its tally, one rule counts both: a difference is a ``counter``, not ``owned-rule``.

    The meter still reports a real difference: never 0 by construction.
    """
    world = World()
    world.put("/api/v1/acquisition/followed", [])
    world.put(
        "/api/v1/media/tvdb/100/seasons",
        {
            "seasons": [{"number": 1, "episodes": 2, "offCatalogue": []}],
            "owned": {"1": [1, 2]},
            "aired": {"1": 2},
            "tally": {"aired": 2, "owned": 2},
            "heldAired": {"1": 2},
            "missing": {"1": []},
        },
    )
    world.put(
        "/api/v1/library/incomplete",
        [{"title": "Silo", "owned": 1, "aired": 2, "ids": {"tvdb": 100}, "kind": "show", "category": "tv_shows"}],
    )
    code, out = world.run(capsys)
    assert code == 1
    assert any(
        "readLibraryIncomplete.owned = 1" in line and "readMediaSeasons.tally.owned = 2" in line
        for line in _lines(out, "counter")
    ), out
    assert not _lines(out, "owned-rule"), out
