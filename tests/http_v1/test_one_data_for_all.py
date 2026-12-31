"""Every account reads the same data: what one member receives, the Admin receives too.

The operator, 2026-12-30: a member of the household was shown things the Admin no longer saw, each « seen » mark being
kept per account. So every read of the contract is walked here, by an Admin, a member who sees the others' acquisitions
and one who does not, over one store, before and after each act that settles something: whatever a member is served, the
Admin is served. And what one of them settled is settled for the others.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any, Final

import pytest
from fastapi.testclient import TestClient

import personalscraper.indexer.migrations as _migrations_pkg
from personalscraper.acquire.domain import FollowedSeries, FollowRequester, SeedObligation, SuggestionRow, WantedItem
from personalscraper.acquire.store import build_acquire_store
from personalscraper.app.accounts.actor import Actor, RoleKind
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId, RoleId
from personalscraper.app.accounts.model import Account, Role
from personalscraper.app.accounts.rights import Right
from personalscraper.app.acquisition.held_films import HeldFilm
from personalscraper.app.services import AppServices
from personalscraper.app.store.store import _MIGRATIONS_DIR
from personalscraper.app.tunnels.model import BlockReason, ClosureReason, Rung, Tunnel, TunnelId, TunnelKind
from personalscraper.conf.models.api_config import TrackerProviderConfig
from personalscraper.conf.models.config import Config
from personalscraper.conf.staging import folder_name
from personalscraper.core.identity import MediaRef
from personalscraper.http_v1.session_cookie import SESSION_COOKIE
from personalscraper.indexer.db import apply_migrations
from personalscraper.scraper.decision_writer import DecisionWriter
from tests._aired import seed_show

_CONTRACT: Final = Path(__file__).parents[2] / "contract" / "openapi.json"

ADMIN: Final = "admin"
SEER: Final = "seer"
MEMBER: Final = "member"
_ACCOUNTS: Final = (ADMIN, SEER, MEMBER)

_HOUSEHOLD: Final = frozenset(
    {
        Right.LIBRARY_READ,
        Right.ACQUISITION_REQUEST,
        Right.ACQUISITION_FOLLOW,
        Right.ACQUISITION_TODO_VIEW,
        Right.ACQUISITION_PILOT_OWN,
        Right.ACQUISITION_PAUSE_OWN,
        Right.ACQUISITION_QUALITY_OWN,
    }
)

#: What is an account's own, by the operator's ruling of 2026-12-30, and so differs from one to the other.
_PERSONAL: Final = {
    "readAccount": "who is signed in",
    "readOwnSessions": "its own devices",
    "readNotices": "its own notices, and which it read",
    "readNotificationPreferences": "its own switches",
    "readSuggestions": "without the titles it rejected",
    "readFollowRules": "its own rules",
    "readFollowRuleMatches": "its own rule's proposals",
}

#: The keys an item of a list is told apart by, the first it has.
_KEYS: Final = ("journeyId", "id", "uid", "runUid", "infoHash", "acquisitionId", "mediaId", "tracker", "key", "title")

#: The journeys posed, by who asked: a member, the Admin, both, or nobody (added in the download client).
_ASKED: Final = {"hers": (MEMBER,), "his": (ADMIN,), "shared": (MEMBER, ADMIN), "direct": ()}


@pytest.fixture
def house(test_config: Config, v1_client: Callable[..., TestClient]) -> dict[str, TestClient]:
    """One environment read by three accounts, holding something of each in every state.

    Args:
        test_config: The synthetic config.
        v1_client: The client factory, signed in as the owner.

    Returns:
        By account, its client; all of one application.
    """
    library = test_config.indexer.db_path
    assert library is not None
    library.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(str(library))) as conn:
        apply_migrations(conn, Path(_migrations_pkg.__file__).parent)
    test_config.tracker.providers["c411"] = TrackerProviderConfig(enabled=True)
    first = v1_client(role="admin")
    services: AppServices = first.app.state.services  # type: ignore[attr-defined]
    clients = {}
    for name in _ACCOUNTS:
        role = "admin"
        if name != ADMIN:
            role = f"role-{name}"
            rights = _HOUSEHOLD | ({Right.ACQUISITION_SEE_OTHERS} if name == SEER else frozenset())
            services.app_store.roles.insert_role(
                Role(id=RoleId(role), name=name, kind=RoleKind.ORDINARY, rights=rights), now=1.0
            )
        services.app_store.accounts.insert_account(
            Account(AccountId(name), name, f"{name}@example.org", "", RoleId(role), None, 1.0, 1.0)
        )
        client = TestClient(first.app, raise_server_exceptions=False)
        client.cookies.set(SESSION_COOKIE, services.sessions.open(AccountId(name), user_agent="pytest"))
        clients[name] = client
    _pose(test_config, services)
    return clients


def _pose(config: Config, services: AppServices) -> None:
    """Hold a follow, a blocked and a closed journey of each account, one of nobody, a decision and a broken torrent.

    Args:
        config: The config whose stores hold them.
        services: The services over it.
    """
    with closing(build_acquire_store(config.acquire)) as store:
        for number, (name, askers) in enumerate(_ASKED.items(), start=1):
            followed = wanted = None
            if askers:
                ref = MediaRef(tvdb_id=9000 + number)
                followed = store.follow.add(FollowedSeries(media_ref=ref, title=f"Show {name}", added_at=10))
                for asker in askers:
                    store.requesters.upsert(FollowRequester(followed, asker, "follow", None, False, 10))
                wanted = store.wanted.add(
                    WantedItem(
                        media_ref=ref, kind="season", status="grabbed", enqueued_at=20, followed_id=followed, season=1
                    )
                )
            for offset, state in enumerate(("blocked", "closed")):
                tunnel = Tunnel(
                    id=TunnelId(f"{state}-{name}"),
                    created_at=1000,
                    updated_at=1000,
                    info_hash=f"{number * 2 + offset:x}" * 40,
                    release_name=f"Show.{name}.S01",
                    followed_id=followed,
                    wanted_id=wanted,
                    kind=TunnelKind.SEASON if wanted else None,
                    season=1 if wanted else None,
                )
                tunnel.advance(Rung.SCRAPE, 1100)
                if state == "blocked":
                    tunnel.block(BlockReason.STEP_ERROR, {"error": "boom"}, 1200)
                else:
                    tunnel.close(ClosureReason.TORRENT_REMOVED, None, 1300)
                services.app_store.tunnels.save(tunnel)
        broken = SeedObligation(
            info_hash="f" * 40,
            source_tracker="c411",
            min_seed_time_s=259_200,
            min_ratio=1.0,
            added_at=100,
            dispatched_path="/library/Ronin (1998)/Ronin.mkv",
        )
        owed = store.seed.add(broken)
        store.seed.mark_breached(owed, 500)
        store.seed.mark_absent(owed, 500)
        store.suggestions.replace_deck(
            [
                SuggestionRow(
                    "tmdb", "42", "movie", "An Invented Film", 2020, 7.0, None, "similar_to_owned", "tmdb:603", 1
                )
            ]
        )
    movies = folder_name(next(one for one in config.staging_dirs if one.file_type == "movie"))
    folder = config.paths.staging_dir / movies / "Dune (2021)"
    folder.mkdir(parents=True)
    (folder / "video.mkv").write_bytes(b"x")
    DecisionWriter(config.app_db_path).upsert(folder, "movie", "Dune", 2021, "mid_band", "[]", "run-1")


def _reads() -> dict[str, tuple[str, list[dict[str, Any]]]]:
    """Every read operation of the contract.

    Returns:
        By operation, its path and its declared parameters.
    """
    paths = json.loads(_CONTRACT.read_text())["paths"]
    return {
        methods["get"]["operationId"]: (path, [one for one in methods["get"].get("parameters", []) if "name" in one])
        for path, methods in paths.items()
        if "get" in methods
    }


def _addresses(path: str, parameters: list[dict[str, Any]]) -> list[tuple[str, dict[str, str]]]:
    """The addresses one operation is read at: each journey's for a journey, one of the posed show for a medium.

    Args:
        path: Its path.
        parameters: Its parameters.

    Returns:
        Each address with its query.
    """
    known = {
        "provider": "tvdb",
        "providerId": "9001",
        "followedId": "tvdb:9001:show",
        "id": "9001",
        "kind": "show",
        "query": "Show",
        "media": "tvdb:9001",
        "season": "1",
        "episode": "1",
        "tracker": "c411",
        "infoHash": "f" * 40,
    }
    query = {
        one["name"]: known[one["name"]]
        for one in parameters
        if one["in"] == "query" and one.get("required") and one["name"] in known
    }
    if "{journeyId}" in path:
        journeys = [f"{state}-{name}" for state in ("blocked", "closed") for name in _ASKED]
        return [(path.replace("{journeyId}", journey), query) for journey in journeys]
    return [(re.sub(r"\{(\w+)\}", lambda found: known.get(found[1], "none"), path), query)]


def _items(body: Any, at: str = "") -> set[tuple[str, str]]:
    """Every item a body lists, told by where it is listed and by its key.

    Args:
        body: The body.
        at: Where it stands in the answer.

    Returns:
        The items.
    """
    if isinstance(body, dict):
        # ``keptGoingBy`` leaves its own reader out: whom it names is one of ``requesters``, which the Admin reads.
        return {one for key, value in body.items() if key != "keptGoingBy" for one in _items(value, f"{at}.{key}")}
    if not isinstance(body, list):
        return set()
    found: set[tuple[str, str]] = set()
    for one in body:
        keyed = next((one[name] for name in _KEYS if one.get(name)), None) if isinstance(one, dict) else None
        key = str(keyed) if keyed is not None else json.dumps(one, sort_keys=True)
        found |= {(at, key), *_items(one, f"{at}[{key}]")}
    return found


def _more_than_the_admin(house: dict[str, TestClient]) -> tuple[list[str], set[str]]:
    """Walk every read, and tell what a member is served that the Admin is not.

    Args:
        house: The clients.

    Returns:
        The items, and the operations that listed something to a member.
    """
    more: list[str] = []
    listed: set[str] = set()
    for operation, (path, parameters) in _reads().items():
        if operation in _PERSONAL:
            continue
        for address, query in _addresses(path, parameters):
            answers = {name: client.get(address, params=query) for name, client in house.items()}
            for name in (SEER, MEMBER):
                if answers[name].status_code != 200:
                    continue
                if answers[ADMIN].status_code != 200:
                    more.append(f"{address}: answered to {name}, {answers[ADMIN].status_code} to the Admin")
                    continue
                if "json" not in answers[name].headers["content-type"]:
                    continue
                items = _items(answers[name].json())
                if items:
                    listed.add(operation)
                more += [f"{address}: {name} has {one}" for one in sorted(items - _items(answers[ADMIN].json()))]
    return more, listed


def _to_handle(client: TestClient) -> set[str]:
    """The closed journeys an account is served to handle.

    Args:
        client: Its client.

    Returns:
        Their ids.
    """
    arrivals = client.get("/acquisition/to-handle").json()["arrivals"]
    return {card["journeyId"] for card in arrivals if card.get("closure") is not None}


def test_a_member_never_reads_what_the_admin_does_not(house: dict[str, TestClient]) -> None:
    """Every read, before anything is settled and after each act that settles something, by whoever may."""
    more, listed = _more_than_the_admin(house)
    assert more == []
    # The walk read something: a list left empty by the pose would prove nothing.
    assert {"readAcquisitionQueue", "readStaging", "readJourney", "readDecisions", "readFollows"} <= listed

    acts: list[tuple[str, str, dict[str, Any] | None]] = [
        *((MEMBER, f"/acquisition/journeys/closed-{name}/closure/seen", None) for name in ("hers", "shared")),
        *((ADMIN, f"/acquisition/journeys/closed-{name}/closure/seen", None) for name in ("his", "direct")),
        (ADMIN, "/decisions/1/dismiss", None),
        (ADMIN, f"/trackers/c411/broken-obligations/{'f' * 40}/seen", None),
        *((one, "/notices/read", {"upTo": 1}) for one in _ACCOUNTS),
        *((one, "/acquisition/suggestions/movie:tmdb:42/rejection", None) for one in _ACCOUNTS),
    ]
    for who, act, body in acts:
        answered = house[who].post(act, json=body)
        assert answered.status_code < 300, (act, answered.text)
        assert _more_than_the_admin(house)[0] == [], (who, act)


@pytest.mark.parametrize(
    ("asked", "by"),
    [("hers", MEMBER), ("hers", ADMIN), ("his", ADMIN), ("shared", MEMBER), ("shared", ADMIN), ("direct", ADMIN)],
)
def test_a_closure_settled_by_one_is_gone_for_all(house: dict[str, TestClient], asked: str, by: str) -> None:
    """Both ways: whoever it concerns marks it, and nobody has it to handle; its journey stays to be read."""
    journey = f"closed-{asked}"
    readers = [one for one in _ACCOUNTS if journey in _to_handle(house[one])]
    assert set(readers) == {ADMIN, SEER, *({MEMBER} & set(_ASKED[asked]))}

    assert house[by].post(f"/acquisition/journeys/{journey}/closure/seen").status_code == 200

    for one in readers:
        queue = house[one].get("/acquisition/to-handle").json()
        assert journey not in {card["journeyId"] for card in queue["arrivals"]}
        [card] = [card for card in queue["closed"] if card["journeyId"] == journey]
        # WHO MARKED IT is told to who may see others, and to oneself: any other reads when, with no name.
        named = by if one in (ADMIN, SEER, by) else None
        assert card["closure"].get("seenBy", {"id": None})["id"] == named
        assert card["closure"]["seenAt"] is not None
        assert house[one].get(f"/acquisition/journeys/{journey}").status_code == 200
    # Another tap, a moment later, is told it is done.
    assert house[ADMIN].post(f"/acquisition/journeys/{journey}/closure/seen").status_code == 200


def test_a_decision_settled_by_one_is_gone_for_all(house: dict[str, TestClient]) -> None:
    """It stands on one shared row: every account that read it waiting reads it settled."""

    def waiting(client: TestClient) -> bool:
        answered = client.get("/decisions/")
        return answered.status_code == 200 and bool(answered.json()["pending"])

    readers = [one for one in _ACCOUNTS if waiting(house[one])]
    assert ADMIN in readers and len(readers) > 1

    assert house[ADMIN].post("/decisions/1/dismiss").status_code < 300

    assert [waiting(house[one]) for one in readers] == [False] * len(readers)


@pytest.mark.parametrize(
    ("asked", "by"),
    [("hers", SEER), ("his", SEER), ("shared", SEER), ("direct", SEER), ("his", MEMBER), ("direct", MEMBER)],
)
def test_a_closure_is_not_settled_by_who_only_reads_it(house: dict[str, TestClient], asked: str, by: str) -> None:
    """Neither its requester nor a pilot of every acquisition: refused, and it stays to handle."""
    assert house[by].post(f"/acquisition/journeys/closed-{asked}/closure/seen").status_code in (400, 403)

    assert f"closed-{asked}" in _to_handle(house[ADMIN])


def test_what_the_admin_settled_before_comes_back_to_nobody(test_config: Config, house: dict[str, TestClient]) -> None:
    """A store of the version before, whose Admin alone had marked: updated, no account has the card to handle again."""
    with closing(sqlite3.connect(test_config.app_db_path)) as conn:
        for column in ("closure_seen_at", "closure_seen_by"):
            conn.execute(f"ALTER TABLE tunnel DROP COLUMN {column}")
        conn.executemany(
            "INSERT INTO closure_seen (tunnel_id, account_id, seen_at) VALUES (?, ?, 1400)",
            [(f"closed-{name}", ADMIN) for name in ("hers", "his", "direct")],
        )
        conn.commit()
        conn.executescript(next(_MIGRATIONS_DIR.glob("052_*.sql")).read_text())

    # THE SEER is the member just given « see others »: what the Admin had settled came back whole to it.
    assert [_to_handle(house[one]) for one in (ADMIN, SEER, MEMBER)] == [{"closed-shared"}] * 3


def test_the_marks_of_before_settle_for_everybody(tmp_path: Path) -> None:
    """The migration: a closure any account had marked is settled, by the first who did; another stays to read."""
    last = next(_MIGRATIONS_DIR.glob("052_*.sql"))
    before = tmp_path / "migrations"
    before.mkdir()
    for script in _MIGRATIONS_DIR.glob("*.sql"):
        if script.name < last.name:
            (before / script.name).write_text(script.read_text())
    with closing(sqlite3.connect(tmp_path / "app.db")) as conn:
        apply_migrations(conn, before)
        for one in ("first", "second"):
            conn.execute(
                "INSERT INTO account (id, name, email, role_id, created_at, updated_at)"
                " VALUES (?, ?, ?, 'admin', 1, 1)",
                (one, one, f"{one}@example.org"),
            )
        for one in ("seen", "unseen"):
            conn.execute(
                "INSERT INTO tunnel (id, state, closure_reason, closed_at, created_at, updated_at)"
                " VALUES (?, 'closed', 'torrent_removed', 100, 1, 1)",
                (one,),
            )
        conn.executemany(
            "INSERT INTO closure_seen (tunnel_id, account_id, seen_at) VALUES ('seen', ?, ?)",
            [("second", 300), ("first", 200)],
        )
        conn.commit()

        conn.executescript(last.read_text())

        marks = conn.execute("SELECT id, closure_seen_by, closure_seen_at FROM tunnel ORDER BY id").fetchall()
        assert marks == [("seen", "first", 200), ("unseen", None, None)]
        # The former marks stay for the version before; deleting the account brings no closure back.
        assert conn.execute("SELECT count(*) FROM closure_seen").fetchone() == (2,)
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("DELETE FROM account WHERE id = 'first'")
        assert conn.execute("SELECT closure_seen_at FROM tunnel WHERE id = 'seen'").fetchone() == (200,)


def test_a_member_is_named_nobody_else_who_follows(house: dict[str, TestClient]) -> None:
    """A title shared with an account it does not see: no name in any read, before and after its own pause."""
    [shared] = [one for one in house[MEMBER].get("/acquisition/followed").json() if one["title"] == "Show shared"]
    assert [one["id"] for one in shared["requesters"]] == [MEMBER]
    paused = house[MEMBER].put("/acquisition/followed/tvdb:9003/pause", json={"paused": True})
    assert paused.status_code == 200, paused.text
    # AS IF IT WERE ALONE: its pause is the follow's to it, while the others, who read who follows, see it go on.
    assert (paused.json()["paused"], paused.json()["status"]) == (True, "disabled")
    [seen] = [one for one in house[SEER].get("/acquisition/followed").json() if one["title"] == "Show shared"]
    assert seen["paused"] is False
    assert {one["id"] for one in seen["requesters"]} == {MEMBER, ADMIN}
    for operation, (path, parameters) in _reads().items():
        for address, query in _addresses(path, parameters):
            answered = house[MEMBER].get(address, params=query)
            if answered.status_code == 200 and "json" in answered.headers["content-type"]:
                assert f'"{ADMIN}"' not in answered.text, operation


def test_a_member_who_paused_reads_no_search_made_for_another(
    test_config: Config, house: dict[str, TestClient]
) -> None:
    """The follow goes on for the Admin alone: « En cours » and the show's figure say nothing asked to who paused."""
    with closing(build_acquire_store(test_config.acquire)) as store:
        ref = MediaRef(tvdb_id=9003)
        [shared] = store.follow.find_all_by_ref(ref, kind="show")
        store.wanted.add(
            WantedItem(media_ref=ref, kind="season", status="pending", enqueued_at=20, followed_id=shared.id, season=2)
        )
    assert test_config.acquire.db_path is not None
    seed_show(test_config.acquire.db_path, 9003, [(2, 1)])

    def said(name: str) -> tuple[list[int], int]:
        """The seasons « En cours » lists of what is asked, and how many episodes its follow says so."""
        cards = house[name].get("/acquisition/to-handle").json()["inFlight"]
        [follow] = [one for one in house[name].get("/acquisition/followed").json() if one["title"] == "Show shared"]
        return [card["season"] for card in cards if card["title"] == "Show shared"], follow.get("onlyAsked", 0)

    assert [said(one) for one in _ACCOUNTS] == [([2], 1)] * 3
    paused = house[MEMBER].put("/acquisition/followed/tvdb:9003/pause", json={"paused": True})
    assert paused.json()["status"] == "disabled"
    assert [said(one) for one in _ACCOUNTS] == [([2], 1), ([2], 1), ([], 0)]


def test_a_replacement_another_asked_is_offered_and_joined(house: dict[str, TestClient]) -> None:
    """The Admin asks 2160p over the 1080p held: each member is offered the same, accepted, then told it is asked."""
    services: Any = house[ADMIN].app.state.services  # type: ignore[attr-defined]
    film = MediaRef(tmdb_id=603)

    class _Held:
        """The library holds the film in 1080p."""

        def held(self, _ref: MediaRef) -> HeldFilm:
            """The copy."""
            return HeldFilm(folders=(), disk_readable=True, quality="1080p")

    copies = services.acquisition.search._owned_copy.__self__  # noqa: SLF001 — the library index is the test's seam
    services.acquisition.follows._held = copies._held = _Held()  # noqa: SLF001

    def told(name: str) -> bool:
        """Whether the search tells an account that it asks the replacement already."""
        role = services.app_store.roles.role(services.app_store.accounts.account(AccountId(name)).role_id)
        reader = Actor(AccountId(name), name, role.id, role.kind, role.rights, InstanceCeiling(frozenset(), False))
        return copies.owned_copy(reader, film).replacing

    body = {"title": "The Quiet Tin Orchard", "kind": "movie", "year": 2031, "provider": "tmdb", "providerId": 603}
    for name in _ACCOUNTS:
        assert told(name) is False
        asked = house[name].post("/acquisition/replacements", json={**body, "resolution": "2160p"})
        assert (asked.status_code, asked.json().get("replacing")) == (200, True), asked.text
        assert told(name) is True
    assert [one["id"] for one in asked.json()["requesters"]] == [MEMBER]
