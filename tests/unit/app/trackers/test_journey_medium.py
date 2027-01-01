"""A torrent no acquisition grabbed is named by what its own journey made of it, the same on every screen."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import AbstractContextManager, nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import personalscraper.app.store as app_store_package
from personalscraper.app.library.one_title import OneTitle
from personalscraper.app.notifications.wiring import build_push_relay
from personalscraper.app.trackers.corrected import CorrectedMediaRead
from personalscraper.app.trackers.downloads import Download, DownloadsRead
from personalscraper.app.trackers.media import say_library_titles
from personalscraper.app.trackers.obligations import ObligationsRead
from personalscraper.app.trackers.pairs import PairsRead
from personalscraper.app.tunnels.model import FiledRelease, FilingUnit, Tunnel, TunnelId, TunnelKind, TunnelState
from personalscraper.app.tunnels.repository import TunnelRepository
from personalscraper.conf.models.config import Config
from personalscraper.core.identity import MediaRef
from personalscraper.core.sqlite import apply_migrations, open_db
from tests.unit.app.trackers.read_fixtures import HASH_A, NOW, FakeClient, Session, Stores, config_with, entry

_MIGRATIONS = Path(app_store_package.__file__).parent / "migrations"
_RELEASE = "Harbour.Lights.2026.S02E06.MULTi.1080p.WEB"


class _Index:
    """A library holding one show and one film."""

    def reader(self) -> AbstractContextManager[_Index]:
        """Open a reader."""
        return nullcontext(self)

    def live_items(self) -> list[SimpleNamespace]:
        """Return its rows."""
        return [
            SimpleNamespace(
                kind="show", title="Harbour Lights", ids={"tvdb": 465690}, has_local_poster=False, year=None
            ),
            SimpleNamespace(kind="movie", title="Winter Harbour", ids={"tmdb": 603}, has_local_poster=False, year=None),
        ]


class _World:
    """The stores of one torrent added by hand, and what the screens read of it."""

    def __init__(self, tmp_path: Path, config: Config, conn: sqlite3.Connection) -> None:
        """Open the stores.

        Args:
            tmp_path: The test's directory.
            config: The configuration.
            conn: ``app.db``.
        """
        self.stores, self.tunnels, self.config = Stores(tmp_path), TunnelRepository(conn), config

    def journey(self, **fields: object) -> TunnelId:
        """Save the torrent's journey, ended.

        Args:
            **fields: The fields that differ.

        Returns:
            Its id.
        """
        values: dict[str, object] = {
            "id": TunnelId("t-1"),
            "created_at": NOW,
            "updated_at": NOW,
            "info_hash": HASH_A,
            "media_key": "tvdb:465690",
            "kind": TunnelKind.EPISODE,
            "season": 2,
            "episode": 6,
            "state": TunnelState.DONE,
            "filed_path": "/library/series/Harbour Lights (2026)",
        }
        values.update(fields)
        self.tunnels.save(Tunnel(**values))  # type: ignore[arg-type]
        return TunnelId(str(values["id"]))

    def card(self) -> Download:
        """Read its row of « Téléchargements ».

        Returns:
            It.
        """
        return (
            DownloadsRead(
                self.config,
                self.stores.open,
                self.tunnels,
                Session(FakeClient([entry(HASH_A, name=_RELEASE)])),
                pairs=PairsRead(self.tunnels, lambda: ()),
                switches=lambda: self.config,
                clock=lambda: float(NOW),
            )
            .read()
            .downloads[0]
        )

    def owed(self) -> str | None:
        """Read the title of what is owed on it.

        Returns:
            It.
        """
        corrected = CorrectedMediaRead(self.tunnels, lambda _folder, key: key)
        (row,) = ObligationsRead(self.stores.open, economies={}, corrected=corrected).read()
        return row.title

    def pushed(self) -> str | None:
        """Ask the title of a push about it, as a process composes the relay.

        Returns:
            It.
        """
        config = self.config.model_copy(update={"acquire": self.stores._config})
        relay = build_push_relay(config, SimpleNamespace(tunnels=self.tunnels), MagicMock())  # type: ignore[arg-type]
        return relay._title_of(HASH_A, None)


@pytest.fixture
def world(tmp_path: Path, test_config: Config) -> Iterator[_World]:
    """The stores, and the library's titles.

    Args:
        tmp_path: The test's directory.
        test_config: The synthetic configuration.

    Yields:
        The world.
    """
    conn = open_db(tmp_path / "app.db")
    apply_migrations(conn, _MIGRATIONS)
    built = _World(tmp_path, config_with(test_config), conn)
    built.stores.obligation(HASH_A, dispatched_path="/library/series/Harbour Lights (2026)")
    say_library_titles(OneTitle(_Index(), kept_s=0))  # type: ignore[arg-type]
    try:
        yield built
    finally:
        say_library_titles(None)
        built.stores.close()
        conn.close()


def test_an_episode_added_by_hand_is_named_alike_once_filed(world: _World) -> None:
    """The row kept its raw file name, while what it owed said the show."""
    world.journey()

    row = world.card()

    assert (row.title, row.season, row.episode, row.ids) == ("Harbour Lights", 2, 6, MediaRef(tvdb_id=465690))
    assert world.owed() == "Harbour Lights S02E06"
    assert world.pushed() == "Harbour Lights S02E06"


def test_a_film_added_by_hand_is_named_by_the_library(world: _World) -> None:
    """A film numbers nothing."""
    world.journey(media_key="tmdb:603", kind=TunnelKind.MOVIE, season=None, episode=None)

    assert (world.card().title, world.owed(), world.pushed()) == ("Winter Harbour",) * 3


def test_a_season_added_by_hand_and_followed_is_named_by_its_follow(world: _World) -> None:
    """A follow's medium the library does not hold yet is said with the follow's title."""
    followed = world.stores.follow("Quiet Quarry", ref=MediaRef(tvdb_id=999))
    world.journey(followed_id=followed, media_key="tvdb:999", kind=TunnelKind.SEASON, episode=None)

    assert (world.card().title, world.owed(), world.pushed()) == (
        "Quiet Quarry",
        "Quiet Quarry S02",
        "Quiet Quarry S02",
    )


def test_one_the_library_does_not_hold_yet_is_named_by_the_folder_it_was_filed_in(world: _World) -> None:
    """Filed a moment ago: the index does not say it yet, its folder does."""
    world.journey(media_key="tvdb:1", filed_path="/library/series/New Harbour (2027)")

    assert (world.card().title, world.owed()) == ("New Harbour", "New Harbour S02E06")


def test_a_journey_another_filing_ended_with_no_medium_is_named_by_what_was_recorded(world: _World) -> None:
    """Ended before it was given its medium: the record of its release still says it."""
    tunnel_id = world.journey(media_key=None, kind=None, season=None, episode=None, filed_path=None)
    unit = FilingUnit("tvdb:465690", 2, 6)
    world.tunnels.record_filed(FiledRelease(unit, tunnel_id, HASH_A, _RELEASE, chosen_at=NOW, filed_at=NOW))

    row = world.card()

    assert (row.title, row.ids) == ("Harbour Lights", MediaRef(tvdb_id=465690))
    assert world.owed() == "Harbour Lights S02E06"
    assert world.pushed() == "Harbour Lights S02E06"
