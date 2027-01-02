"""What one reading of the screens' heaviest reads costs: it does not grow with what it lists.

While several seasons are downloaded and filed at once, every open screen reads the queue, the follows and the
incomplete shows again at each step: a reading that opens a store per card, asks the queue's table per follow or
parses every film makes each screen late.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from contextlib import closing
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

import personalscraper.acquire.catalogue as catalogue_module
import personalscraper.indexer.library_view as library_view_module
import personalscraper.indexer.migrations as _migrations_pkg
from personalscraper.acquire.catalogue import air_date_of
from personalscraper.acquire.domain import FollowedSeries, FollowRequester, WantedItem
from personalscraper.acquire.store import AcquireStore, build_acquire_store
from personalscraper.app.accounts.account_repository import AccountRepository
from personalscraper.app.accounts.role_repository import RoleRepository
from personalscraper.app.tunnels.model import Rung, Tunnel, TunnelId, TunnelKind
from personalscraper.conf.models.config import Config
from personalscraper.core.identity import MediaRef
from personalscraper.indexer.db import apply_migrations


@pytest.fixture
def test_config(test_config: Config) -> Config:
    """The synthetic config, its ``library.db`` migrated.

    Args:
        test_config: The synthetic config.

    Returns:
        The same config.
    """
    library = test_config.indexer.db_path
    assert library is not None
    library.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(str(library))) as conn:
        apply_migrations(conn, Path(_migrations_pkg.__file__).parent)
    return test_config


def _asked_seasons(config: Config, client: TestClient, first: int, count: int) -> None:
    """Follow shows, each with a season taken and its journey under way.

    Args:
        config: The config whose ``acquire.db`` holds them.
        client: The client whose application holds the journeys.
        first: The first show's number.
        count: How many.
    """
    services: Any = client.app.state.services  # type: ignore[attr-defined]
    with closing(build_acquire_store(config.acquire)) as store:
        for number in range(first, first + count):
            ref = MediaRef(tvdb_id=7000 + number)
            followed = store.follow.add(FollowedSeries(media_ref=ref, title=f"Show {number}", added_at=10))
            wanted = store.wanted.add(
                WantedItem(
                    media_ref=ref, kind="season", status="grabbed", enqueued_at=20, followed_id=followed, season=1
                )
            )
            tunnel = Tunnel(
                id=TunnelId(f"tunnel-{number}"),
                created_at=1000,
                updated_at=1000,
                info_hash=f"{number:040x}",
                release_name=f"Show.{number}.S01",
                followed_id=followed,
                wanted_id=wanted,
                kind=TunnelKind.SEASON,
                season=1,
            )
            tunnel.advance(Rung.SCRAPE, 1100)
            services.app_store.tunnels.save(tunnel)


def _cost_of(client: TestClient, address: str, monkeypatch: pytest.MonkeyPatch) -> tuple[int, list[str], int]:
    """Read an address once, counting what it costs.

    Args:
        client: The client.
        address: The address.
        monkeypatch: pytest's.

    Returns:
        The ``acquire.db`` stores that opened a connection, the statements run, and the items listed.
    """
    opened: list[AcquireStore] = []
    statements: list[str] = []
    real_open = AcquireStore._ensure_open
    real_connect = sqlite3.connect

    def counting_open(store: AcquireStore) -> sqlite3.Connection:
        """Note a store's first connection, then open it."""
        if store._conn is None:
            opened.append(store)
        return real_open(store)

    def traced_connect(*args: Any, **kwargs: Any) -> sqlite3.Connection:
        """Open a connection whose statements are noted."""
        conn: sqlite3.Connection = real_connect(*args, **kwargs)
        conn.set_trace_callback(statements.append)
        return conn

    with monkeypatch.context() as patched:
        patched.setattr(AcquireStore, "_ensure_open", counting_open)
        patched.setattr(sqlite3, "connect", traced_connect)
        response = client.get(address)
    assert response.status_code == 200, response.text
    body = response.json()
    return len(opened), statements, len(body if isinstance(body, list) else body["arrivals"])


def test_the_queue_opens_no_more_stores_for_more_cards(
    test_config: Config, v1_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A store opened per card checked the whole of ``acquire.db`` once for each journey listed."""
    client = v1_client(role="admin")
    _asked_seasons(test_config, client, 1, 2)
    few, _, listed = _cost_of(client, "/acquisition/to-handle", monkeypatch)
    assert listed == 2
    _asked_seasons(test_config, client, 3, 6)

    many, _, listed = _cost_of(client, "/acquisition/to-handle", monkeypatch)

    assert listed == 8
    assert many == few


def test_the_follows_read_the_queue_s_rows_once(
    test_config: Config, v1_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each follow's rows were asked of ``wanted`` about thirty times over."""
    client = v1_client(role="admin")
    _asked_seasons(test_config, client, 1, 8)

    _, statements, listed = _cost_of(client, "/acquisition/followed", monkeypatch)

    assert listed == 8
    assert sum("absorbed_by, trigger FROM wanted WHERE followed_id" in " ".join(one.split()) for one in statements) == 1
    assert sum(one.startswith("SELECT id FROM wanted WHERE last_grab_reason") for one in statements) == 2


def test_the_incomplete_shows_read_no_film(
    test_config: Config, v1_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every film's row was read and parsed for a list of shows."""
    library = test_config.indexer.db_path
    with closing(sqlite3.connect(str(library))) as conn:
        for number, kind in enumerate(("movie", "movie", "show"), start=1):
            conn.execute(
                "INSERT INTO media_item(id,kind,title,title_sort,year,category_id,external_ids_json,date_created,"
                "date_modified) VALUES (?,?,'T','T',2020,'x',?,1,1)",
                (number, kind, f'{{"tvdb": {{"series_id": "{number}", "episode_id": null}}}}'),
            )
            conn.execute("INSERT INTO media_release(item_id) VALUES (?)", (number,))
        conn.execute("INSERT INTO disk(uuid,label,mount_path,is_mounted) VALUES ('u','D','/nowhere',1)")
        conn.execute("INSERT INTO path(disk_id,rel_path) VALUES (1,'x')")
        for number in (1, 2, 3):
            conn.execute(
                "INSERT INTO media_file(release_id,path_id,filename,size_bytes,mtime_ns,oshash,scan_generation,"
                "last_verified_at) VALUES (?,1,?,1000000000,1,'a',1,1)",
                (number, f"{number}.mkv"),
            )
        conn.commit()
    client = v1_client(role="admin")
    read: list[str] = []
    real = library_view_module._to_item

    def counting(row: Any) -> Any:
        """Note a row's kind, then parse it."""
        item = real(row)
        read.append(item.kind)
        return item

    monkeypatch.setattr(library_view_module, "_to_item", counting)

    assert client.get("/library/incomplete").status_code == 200

    assert "show" in read
    assert "movie" not in read


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2020-01-31", date(2020, 1, 31)),
        ("2020-1-5", date(2020, 1, 5)),
        ("2020-02-30", None),
        ("2020-W01-1", None),
        ("20200105", None),
        ("", None),
    ],
)
def test_an_air_date_reads_as_it_did(raw: str, expected: date | None) -> None:
    """The faster parse takes what the former one took."""
    assert air_date_of(raw) == expected


def test_a_stored_air_date_is_not_parsed_by_strptime(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every episode of every show went through ``strptime``, a third of what the incomplete list took."""

    class _NoStrptime:
        """A ``datetime`` that refuses the slow parse."""

        @staticmethod
        def strptime(raw: str, form: str) -> None:
            """Refuse."""
            raise AssertionError(f"strptime({raw!r}, {form!r})")

    monkeypatch.setattr(catalogue_module, "datetime", _NoStrptime)

    assert air_date_of("2020-01-31") == date(2020, 1, 31)


def _waiting_episodes(config: Config, first: int, count: int) -> None:
    """Ask for a show's episodes, each searched in vain: one card each.

    Args:
        config: The config whose ``acquire.db`` holds them.
        first: The first episode's number.
        count: How many.
    """
    ref = MediaRef(tvdb_id=7900)
    with closing(build_acquire_store(config.acquire)) as store:
        known = store.follow.find_all_by_ref(ref, kind="show")
        followed = known[0].id if known else store.follow.add(FollowedSeries(media_ref=ref, title="Show", added_at=10))
        assert followed is not None
        store.requesters.upsert(
            FollowRequester(
                followed_id=followed, account_id="account-1", via="follow", floor=None, paused=False, since=10
            )
        )
        for number in range(first, first + count):
            store.wanted.add(
                WantedItem(
                    media_ref=ref,
                    kind="episode",
                    status="pending",
                    enqueued_at=20,
                    followed_id=followed,
                    season=1,
                    episode=number,
                    last_search_at=30,
                    last_search_outcome="no_results",
                )
            )


def _asked_of(statements: list[str], table: str) -> int:
    """How many statements read a table."""
    return sum(f"FROM {table} " in f"{' '.join(one.split())} " for one in statements)


def test_the_queue_reads_a_follow_and_its_people_once_for_all_its_cards(
    test_config: Config, v1_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each card read its follow, its show's whole catalogue and its requesters' accounts again: 12,000 statements."""
    client = v1_client(role="admin")
    people: list[str] = []
    real_account, real_role = AccountRepository.account, RoleRepository.role
    monkeypatch.setattr(
        AccountRepository, "account", lambda self, one: (people.append("account"), real_account(self, one))[1]
    )
    monkeypatch.setattr(RoleRepository, "role", lambda self, one: (people.append("role"), real_role(self, one))[1])
    _waiting_episodes(test_config, 1, 2)
    _, few, _ = _cost_of(client, "/acquisition/to-handle", monkeypatch)
    asked_few = len(people)
    people.clear()
    _waiting_episodes(test_config, 3, 6)

    _, many, _ = _cost_of(client, "/acquisition/to-handle", monkeypatch)

    assert len(people) == asked_few
    for table in ("followed_series", "catalogue_show", "catalogue_episode", "acquisition_requester"):
        assert _asked_of(many, table) == _asked_of(few, table), table


def test_the_queue_asks_who_owns_the_environment_once(
    test_config: Config, v1_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A card nobody asked for is the owner's: each of them read the owner's account and role again."""
    client = v1_client(role="admin")
    people: list[str] = []
    real = AccountRepository.account
    monkeypatch.setattr(AccountRepository, "account", lambda self, one: (people.append(one), real(self, one))[1])
    _asked_seasons(test_config, client, 1, 2)
    _cost_of(client, "/acquisition/to-handle", monkeypatch)
    few = len(people)
    people.clear()
    _asked_seasons(test_config, client, 3, 6)

    _cost_of(client, "/acquisition/to-handle", monkeypatch)

    assert len(people) == few


def test_the_deck_reads_the_follows_once_for_all_its_cards(
    test_config: Config, v1_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each card of the deck searched the follows table again."""
    client = v1_client(role="admin")

    def deck(first: int, count: int) -> None:
        """Add cards to the deck."""
        with closing(build_acquire_store(test_config.acquire)) as store:
            conn = store._ensure_open()  # type: ignore[attr-defined]
            conn.executemany(
                "INSERT INTO suggestion (provider, provider_id, kind, title, reason, seed_key, refreshed_at)"
                " VALUES ('tmdb', ?, 'movie', ?, 'popular_now', 'movie:tmdb:1', 1)",
                [(str(number), f"Film {number}") for number in range(first, first + count)],
            )

    def cost() -> int:
        """Read the deck, counting what it asks of the follows."""
        statements: list[str] = []
        real_connect = sqlite3.connect

        def traced_connect(*args: Any, **kwargs: Any) -> sqlite3.Connection:
            """Open a connection whose statements are noted."""
            conn: sqlite3.Connection = real_connect(*args, **kwargs)
            conn.set_trace_callback(statements.append)
            return conn

        with monkeypatch.context() as patched:
            patched.setattr(sqlite3, "connect", traced_connect)
            response = client.get("/acquisition/suggestions")
        assert response.status_code == 200, response.text
        assert response.json()["suggestions"]
        return _asked_of(statements, "followed_series")

    deck(1, 2)
    few = cost()
    deck(3, 9)
    assert cost() == few


def test_an_incomplete_show_something_comes_for_reads_its_catalogue_once(
    test_config: Config, v1_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its catalogue and its held episodes were read again to count what is on its way."""
    client = v1_client(role="admin")
    _asked_seasons(test_config, client, 1, 1)
    with closing(sqlite3.connect(str(test_config.indexer.db_path))) as conn:
        conn.execute(
            "INSERT INTO media_item(id,kind,title,title_sort,year,category_id,external_ids_json,date_created,"
            "date_modified) VALUES (1,'show','T','T',2020,'x','{\"tvdb\": {\"series_id\": \"7001\"}}',1,1)"
        )
        conn.execute("INSERT INTO season(id,item_id,number) VALUES (1,1,1)")
        conn.execute("INSERT INTO episode(id,season_id,number) VALUES (1,1,1)")
        conn.execute("INSERT INTO media_release(id,episode_id) VALUES (1,1)")
        conn.execute("INSERT INTO disk(uuid,label,mount_path,is_mounted) VALUES ('u','D','/nowhere',1)")
        conn.execute("INSERT INTO path(disk_id,rel_path) VALUES (1,'x')")
        conn.execute(
            "INSERT INTO media_file(release_id,path_id,filename,size_bytes,mtime_ns,oshash,scan_generation,"
            "last_verified_at) VALUES (1,1,'a.mkv',1000000000,1,'a',1,1)"
        )
        conn.commit()
    with closing(build_acquire_store(test_config.acquire)) as store:
        conn = store._ensure_open()
        conn.execute(
            "INSERT INTO catalogue_show(provider,provider_id,fetched_at,last_attempt_at) VALUES ('tvdb','7001',1,1)"
        )
        conn.executemany(
            "INSERT INTO catalogue_episode(provider,provider_id,season,episode,air_date) VALUES ('tvdb','7001',1,?,?)",
            [(1, "2020-01-01"), (2, "2020-01-08")],
        )

    _, statements, listed = _cost_of(client, "/library/incomplete", monkeypatch)
    asked = sum("FROM catalogue_episode" in one and "'7001'" in one for one in statements)

    assert (listed, asked) == (1, 1)
    assert client.get("/library/incomplete").json()[0]["onItsWay"] == 1
