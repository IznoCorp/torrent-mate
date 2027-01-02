"""What a list of the client's torrents costs: as many statements for four hundred as for a few.

Production holds several hundred torrents. Each asked for its own journey, twice over, and its own wanted rows.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

import personalscraper.indexer.migrations as _migrations_pkg
from personalscraper.acquire.store import build_acquire_store
from personalscraper.app import torrent_session
from personalscraper.app.tunnels.model import Rung, Tunnel, TunnelId, TunnelKind
from personalscraper.conf.models.api_config import TorrentClientEntry
from personalscraper.conf.models.config import Config
from personalscraper.indexer.db import apply_migrations
from tests.app_e2e.several_world import Downloads


@pytest.fixture
def downloads(test_config: Config, monkeypatch: pytest.MonkeyPatch) -> Downloads:
    """A client this test fills, over migrated stores.

    Args:
        test_config: The synthetic configuration.
        monkeypatch: pytest's.

    Returns:
        The client.
    """
    client = Downloads()
    library = test_config.indexer.db_path
    assert library is not None
    library.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(str(library))) as conn:
        apply_migrations(conn, Path(_migrations_pkg.__file__).parent)
    monkeypatch.setattr(test_config.torrent, "active", "qbittorrent")
    monkeypatch.setitem(test_config.torrent.clients, "qbittorrent", TorrentClientEntry())
    monkeypatch.setattr(torrent_session, "build_active_torrent_client", lambda _config: client)
    with closing(build_acquire_store(test_config.acquire)) as store:
        store.follow.list_active()
    return client


def _torrents(client: TestClient, downloads: Downloads, count: int) -> None:
    """Give the client torrents, each with its journey done.

    Args:
        client: The client whose application holds the journeys.
        downloads: The download client.
        count: How many it holds in all.
    """
    services: Any = client.app.state.services  # type: ignore[attr-defined]
    for number in range(len(downloads.progress), count):
        info_hash = f"{number:040x}"
        downloads.progress[info_hash] = 1.0
        tunnel = Tunnel(
            id=TunnelId(f"tunnel-{number}"),
            created_at=1000,
            updated_at=1000,
            info_hash=info_hash,
            release_name=f"Paper.Lanterns.{number}",
            media_key=f"tmdb:{9000 + number}",
            kind=TunnelKind.MOVIE,
        )
        tunnel.advance(Rung.SCRAPE, 1100)
        services.app_store.tunnels.save(tunnel)


@pytest.mark.parametrize("address", ["/acquisition/downloads", "/trackers"])
def test_more_torrents_ask_no_more_of_the_stores(
    test_config: Config,
    v1_client: Callable[..., TestClient],
    downloads: Downloads,
    monkeypatch: pytest.MonkeyPatch,
    address: str,
) -> None:
    """The journeys and the wanted rows of a list are read together, whatever its length."""
    from personalscraper.app.tunnels.repository import TunnelRepository

    client = v1_client(role="admin")
    alone: list[str] = []
    real_by_hash = TunnelRepository.by_hash
    monkeypatch.setattr(TunnelRepository, "by_hash", lambda self, one: (alone.append(one), real_by_hash(self, one))[1])

    def cost() -> int:
        """Read the address once, counting the statements on ``acquire.db``'s wanted rows."""
        statements: list[str] = []
        real_connect = sqlite3.connect

        def traced(*args: Any, **kwargs: Any) -> sqlite3.Connection:
            """Open a connection whose statements are noted."""
            conn: sqlite3.Connection = real_connect(*args, **kwargs)
            conn.set_trace_callback(statements.append)
            return conn

        with monkeypatch.context() as patched:
            patched.setattr(sqlite3, "connect", traced)
            response = client.get(address)
        assert response.status_code == 200, response.text
        return sum("FROM wanted" in one for one in statements)

    _torrents(client, downloads, 2)
    few = cost()
    _torrents(client, downloads, 12)
    many = cost()

    assert alone == []
    assert many == few
