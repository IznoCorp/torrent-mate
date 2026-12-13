"""K6 P7 — the title keys of a caller holding ``app.db``: ``acquire.db``'s, and the tunnel's."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from personalscraper.acquire._title_keys import title_keys
from personalscraper.app.trackers.title_ids import TunnelTitleIds
from personalscraper.app.tunnels.model import TunnelKind

_HASH = "a" * 40


class _Known:
    """What ``acquire.db`` gives: the hash alone, as for a torrent added by hand."""

    def keys_of(self, info_hash: str) -> tuple[str, ...]:
        """Name the torrent by its hash only."""
        return title_keys(info_hash)


class _Tunnels:
    """One tunnel, or none."""

    def __init__(self, tunnel: Any) -> None:
        """Hold what :meth:`by_hash` answers."""
        self.tunnel = tunnel

    def by_hash(self, info_hash: str) -> Any:
        """Answer it."""
        return self.tunnel


@pytest.mark.parametrize(
    ("kind", "media_key", "added"),
    [
        (TunnelKind.MOVIE, "tmdb:603", ["movie:tmdb:603"]),
        (TunnelKind.SEASON, "tvdb:7", ["show:tvdb:7"]),
        (TunnelKind.EPISODE, "tvdb:7", ["show:tvdb:7"]),
        (TunnelKind.MOVIE, None, []),
        (None, "tmdb:603", []),
    ],
)
def test_the_tunnel_s_ids_are_added(kind: TunnelKind | None, media_key: str | None, added: list[str]) -> None:
    """A tunnel that identified the medium names its title; a season's or episode's is its show's."""
    ids = TunnelTitleIds(_Known(), _Tunnels(SimpleNamespace(kind=kind, media_key=media_key)))

    assert list(ids.keys_of(_HASH)) == [f"hash:{_HASH}", *added]


def test_a_torrent_with_no_tunnel_keeps_what_acquire_knows() -> None:
    """Nothing to add."""
    assert TunnelTitleIds(_Known(), _Tunnels(None)).keys_of(_HASH) == (f"hash:{_HASH}",)
