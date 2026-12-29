"""K6 P7 — the title keys of a caller holding ``app.db``: ``acquire.db``'s, and the tunnel's."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from personalscraper.acquire._title_keys import title_keys
from personalscraper.app.trackers.corrected import CorrectedMedia
from personalscraper.app.trackers.title_ids import TunnelTitleIds
from personalscraper.app.tunnels.model import LibraryCorrection, TunnelKind
from personalscraper.core.identity import MediaRef

_HASH = "a" * 40


class _Known:
    """What ``acquire.db`` gives: the hash alone, as for a torrent added by hand."""

    def keys_of(self, info_hash: str) -> tuple[str, ...]:
        """Name the torrent by its hash only."""
        return title_keys(info_hash)


class _Acquired:
    """What ``acquire.db`` gives of a torrent grabbed for a film: the former one's ids too."""

    def keys_of(self, info_hash: str) -> tuple[str, ...]:
        """Name the film it was grabbed for."""
        return title_keys(info_hash, "movie", MediaRef(tmdb_id=1))


class _Tunnels:
    """One tunnel, or none."""

    def __init__(self, tunnel: Any) -> None:
        """Hold what :meth:`by_hash` answers."""
        self.tunnel = tunnel

    def by_hash(self, info_hash: str) -> Any:
        """Answer it."""
        return self.tunnel


def _uncorrected(_info_hash: str) -> CorrectedMedia:
    """No folder was ever corrected."""
    return CorrectedMedia()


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
    ids = TunnelTitleIds(
        _Known(),
        _Tunnels(SimpleNamespace(info_hash=_HASH, chosen_at=None, kind=kind, media_key=media_key)),
        _uncorrected,
    )

    assert list(ids.keys_of(_HASH)) == [f"hash:{_HASH}", *added]


@pytest.mark.parametrize("unfinished", [False, True])
def test_a_corrected_torrent_bears_the_title_the_library_holds(unfinished: bool) -> None:
    """An exclusion of the former film stopped it still, and one of the film held did not."""
    tunnel = SimpleNamespace(info_hash=_HASH, chosen_at=5, release_name="R", kind=TunnelKind.MOVIE, media_key="tmdb:1")
    tunnel.created_at = 10
    correction = LibraryCorrection("/films/Heat (1995)", "tmdb:2", unfinished, 20, "R", 5)
    ids = TunnelTitleIds(
        _Acquired(), _Tunnels(tunnel), lambda _hash: CorrectedMedia([correction], held_key=lambda _f, _k: "tmdb:2")
    )

    assert ids.keys_of(_HASH) == (f"hash:{_HASH}", "movie:tmdb:2")


def test_a_torrent_with_no_tunnel_keeps_what_acquire_knows() -> None:
    """Nothing to add."""
    assert TunnelTitleIds(_Known(), _Tunnels(None), _uncorrected).keys_of(_HASH) == (f"hash:{_HASH}",)
