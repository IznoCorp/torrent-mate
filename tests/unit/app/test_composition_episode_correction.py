"""What the corrections know of the torrents: the client's own list, as the composition reads it."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from unittest.mock import MagicMock

import pytest

from personalscraper.api.torrent import TorrentUnreachableError
from personalscraper.api.torrent._base import TorrentItem
from personalscraper.app import torrent_session
from personalscraper.app.composition import _build_off_catalogue
from personalscraper.conf.models.api_config import TorrentClientEntry, TorrentConfig
from personalscraper.conf.models.config import Config


class _Client:
    """A download client shared with another instance, whose category this one does not own."""

    def __init__(self, torrents: Sequence[TorrentItem]) -> None:
        """Hold what the client has.

        Args:
            torrents: Every torrent; the last one is the other instance's.
        """
        self._torrents = {one.hash: one for one in torrents}
        self._own = list(self._torrents)[:-1]

    def get_all_hashes(self) -> set[str]:
        """The torrents of this instance."""
        return set(self._own)

    def get_all_hashes_whole(self) -> set[str]:
        """The torrents of every instance."""
        return set(self._torrents)

    def get_by_hashes(self, hashes: set[str]) -> list[TorrentItem]:
        """This instance's torrents among some."""
        return [self._torrents[one] for one in sorted(hashes) if one in self._own]

    def get_by_hashes_whole(self, hashes: set[str]) -> list[TorrentItem]:
        """The torrents among some."""
        return [self._torrents[one] for one in sorted(hashes)]


def _torrent(name: str) -> TorrentItem:
    """A torrent that seeds.

    Args:
        name: Its hash, and its content below the downloads.

    Returns:
        It.
    """
    return TorrentItem(
        hash=name, name=name, size_bytes=1, progress=1.0, state="uploading", content_path=f"/d/{name}", save_path="/d"
    )


def _reading(config: Config, *, enabled: bool) -> Callable[[], Sequence[TorrentItem] | None]:
    """What the composition gives the corrections to read the torrents with.

    Args:
        config: The configuration.
        enabled: Whether the client is.

    Returns:
        The reading.
    """
    torrent = TorrentConfig(active="qbittorrent", clients={"qbittorrent": TorrentClientEntry(enabled=enabled)})
    config = config.model_copy(update={"torrent": torrent})
    _, corrections = _build_off_catalogue(config, MagicMock(), MagicMock(), MagicMock(), MagicMock(), MagicMock())
    return corrections._torrents


def _session(monkeypatch: pytest.MonkeyPatch, client: _Client | None) -> None:
    """Give the process a session with the client.

    Args:
        monkeypatch: The patcher.
        client: The client; ``None`` gives none.
    """

    @contextmanager
    def shared(_config: TorrentConfig) -> Iterator[_Client | None]:
        """Lend it."""
        yield client

    monkeypatch.setattr(torrent_session, "shared_torrent_client", shared)


def test_every_torrent_of_the_client_is_read_whoever_added_it(
    test_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The client is shared: a torrent of another instance seeds from the same disks."""
    _session(monkeypatch, _Client([_torrent("mine"), _torrent("theirs")]))

    torrents = _reading(test_config, enabled=True)()

    assert torrents is not None
    assert [(one.hash, one.content_path) for one in torrents] == [("mine", "/d/mine"), ("theirs", "/d/theirs")]


def test_a_client_that_gives_no_session_is_no_empty_client(
    test_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """« No torrent » would let the file be renamed: it is raised, and the correction refused."""
    _session(monkeypatch, None)

    with pytest.raises(TorrentUnreachableError):
        _reading(test_config, enabled=True)()


def test_a_client_turned_off_is_never_asked(test_config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """There is no client to ask, which the corrections are told apart from an empty one."""
    monkeypatch.setattr(torrent_session, "shared_torrent_client", MagicMock(side_effect=AssertionError("asked")))

    assert _reading(test_config, enabled=False)() is None
