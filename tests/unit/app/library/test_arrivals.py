"""« Ajout récent » follows what was filed last, and nothing a rename or a rescrape writes."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from personalscraper.app.composition import AppServices, build_app_services
from personalscraper.app.library.reads import LibrarySort
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.indexer.destructive_journal import (
    FAILED_PREFIX,
    INTENT_PREFIX,
    NOTHING_DESTROYED_PREFIX,
    OP_DELETE,
    OP_METADATA_REFRESH,
    OP_MOVE,
    OP_OVERWRITE,
    PARTIAL_PREFIX,
    UNKNOWN_PREFIX,
    carry_destruction_row,
)
from tests.unit.app.library.world import World

#: 15 March, 15 May and 15 June 2026, noon UTC: the entry of the old title, of the new one, and a later act.
MARCH, MAY, JUNE = 1_773_576_000, 1_778_846_400, 1_781_524_800

_DISK = "/Volumes/Disk/medias"

Line = tuple[str, str, str, str | None]


@pytest.fixture
def services(world: World, test_config: Config) -> Iterator[AppServices]:
    """Build the application over two shows, « Harbour » (March) and « Newer » (May).

    Args:
        world: The fixture index and catalogue.
        test_config: The configuration the services are built from.

    Yields:
        The services, closed after the test.
    """
    config = test_config.model_copy(deep=True)
    config.indexer.db_path = world.index.path
    config.acquire.db_path = world.data_dir / "acquire.db"
    config.paths.data_dir = world.data_dir
    assert config.app_db_path == world.data_dir / "app.db"
    for title, tvdb, created in (("Harbour", "101", MARCH), ("Newer", "102", MAY)):
        show = world.index.item(title, kind="show", tvdb=tvdb, created=created)
        world.index.episodes(show, 1, [1, 2])
        world.index.attribute(show, "dispatch_path", f"{_DISK}/series/{title} (2020)")
    built = build_app_services(config, Settings(_env_file=None), event_bus=EventBus())  # type: ignore[call-arg]
    yield built
    built.close()


@pytest.fixture
def listed(world: World, services: AppServices) -> Callable[[], list[str]]:
    """Read the default listing, and hold the strip and the month index to its order.

    Args:
        world: The test world.
        services: The application.

    Returns:
        Reads the titles.
    """

    def read() -> list[str]:
        """Read the listing."""
        asked = {"category": None, "sort": LibrarySort.RECENT, "reversed_": False, "query": None}
        titles = [one.title for one in services.library.read_items(world.actor, page=0, **asked).items]  # type: ignore[arg-type]
        assert [one.title for one in services.library.read_recent(world.actor)] == titles
        index = services.library.read_index(world.actor, **asked)  # type: ignore[arg-type]
        assert index is not None
        assert [mark.value for mark in index.marks] == (
            ["2026-05", "2026-03"] if titles == ["Newer", "Harbour"] else ["2026-06", "2026-05"]
        )
        return titles

    return read


def _journal(world: World, *lines: Line, at: int = JUNE) -> None:
    """Write lines of the journal of files, one second apart.

    Args:
        world: The test world.
        *lines: Each one's operation, path, actor and sentence.
        at: When the first one happened.
    """
    for second, (op, path, actor, detail) in enumerate(lines):
        carry_destruction_row(
            world.data_dir / "app.db", ts=at + second, op=op, path=path, actor=actor, detail=detail, run_uid=None
        )


def _filed(app_db: Path, key: str, season: int | None, episode: int | None) -> None:
    """Write what a journey filed.

    Args:
        app_db: The application's store.
        key: The medium's key.
        season: The season, ``None`` for a film.
        episode: The episode.
    """
    with sqlite3.connect(app_db) as conn:
        conn.execute(
            "INSERT INTO filed_release VALUES (?, ?, ?, 't-1', NULL, 'Release', ?, ?)",
            (key, season, episode, MAY, JUNE),
        )
    conn.close()


@pytest.mark.parametrize(
    "line",
    [
        (OP_METADATA_REFRESH, f"{_DISK}/series/Harbour (2020)", "dispatch", "MERGE"),
        (OP_OVERWRITE, f"{_DISK}/series/Harbour (2020)", "dispatch", None),
        (OP_OVERWRITE, f"{_DISK}/series/Harbour (2020)", "dispatch", f"{NOTHING_DESTROYED_PREFIX}MERGE"),
        # Filed before the disk was given another name.
        (OP_OVERWRITE, "/Volumes/Former name/medias/series/Harbour (2020)", "dispatch", "MERGE"),
    ],
)
def test_a_title_completed_since_comes_first(world: World, listed: Callable[[], list[str]], line: Line) -> None:
    """The filing of a new season brings the show up, under the month it was filed in."""
    assert listed() == ["Newer", "Harbour"]
    _journal(world, line)
    assert listed() == ["Harbour", "Newer"]


def test_what_a_journey_filed_without_touching_a_file_comes_first(
    world: World, listed: Callable[[], list[str]]
) -> None:
    """New episodes that replaced nothing leave no line in the journal of files: the filing's own record says them."""
    _filed(world.data_dir / "app.db", "tvdb:101", 1, 2)
    assert listed() == ["Harbour", "Newer"]


def test_a_film_of_the_same_number_brings_no_show_up(world: World, listed: Callable[[], list[str]]) -> None:
    """One number names a film and a show."""
    _filed(world.data_dir / "app.db", "tvdb:101", None, None)
    assert listed() == ["Newer", "Harbour"]


def test_a_replaced_film_comes_first(world: World, services: AppServices) -> None:
    """A better copy of an old film is an arrival."""
    film = world.index.item("Harbour film", tmdb="7", created=MARCH - 86_400 * 60)
    world.index.movie_file(film, "films/Harbour film (1999)")
    world.index.attribute(film, "dispatch_path", f"{_DISK}/films/Harbour film (1999)")
    _journal(world, (OP_OVERWRITE, f"{_DISK}/films/Harbour film (1999)", "dispatch", "REPLACE"))

    assert services.library.read_recent(world.actor)[0].title == "Harbour film"


@pytest.mark.parametrize(
    "line",
    [
        (OP_METADATA_REFRESH, f"{_DISK}/series/Harbour (2020)", "library-rescrape", "Rescrape"),
        (OP_METADATA_REFRESH, f"{_DISK}/series/Harbour (2020)/poster.jpg", "scrape", None),
        (OP_MOVE, f"{_DISK}/series/Harbour (2020)/Saison 01/a.mkv", "library-rescrape", "a.mkv -> b.mkv"),
        (OP_MOVE, f"{_DISK}/series/Harbour (2020)", "maintenance", f"{_DISK}/series/Harbour (2020) -> {_DISK}/x"),
        (OP_DELETE, f"{_DISK}/series/Harbour (2020)/trailer.mkv", "dispatch", None),
        (OP_OVERWRITE, f"{_DISK}/series/Harbour (2020)", "dispatch", f"{INTENT_PREFIX}MERGE"),
        (OP_OVERWRITE, f"{_DISK}/series/Harbour (2020)", "dispatch", f"{FAILED_PREFIX}MERGE"),
        (OP_OVERWRITE, f"{_DISK}/series/Harbour (2020)", "dispatch", f"{PARTIAL_PREFIX}MERGE"),
        (OP_OVERWRITE, f"{_DISK}/series/Harbour (2020)", "dispatch", f"{UNKNOWN_PREFIX}MERGE"),
        (OP_OVERWRITE, f"{_DISK}/films/Harbour (2020)", "dispatch", "REPLACE"),
    ],
)
def test_nothing_but_a_filing_brings_an_old_title_up(world: World, listed: Callable[[], list[str]], line: Line) -> None:
    """A rescrape, an image, a rename, a deletion, a filing that did not end or another folder's: the order stays."""
    _journal(world, line)
    assert listed() == ["Newer", "Harbour"]


def test_a_folder_renamed_since_keeps_its_arrival(world: World, listed: Callable[[], list[str]]) -> None:
    """The line of a filing names the folder of that day: the rename says what it is called now."""
    former = f"{_DISK}/series/Harbor (2020)"
    _journal(
        world,
        (OP_OVERWRITE, former, "dispatch", "MERGE"),
        (OP_MOVE, former, "maintenance", f"library-validate: {former} -> {_DISK}/series/Harbour (2020)"),
    )
    assert listed() == ["Harbour", "Newer"]


def test_a_journal_that_cannot_be_read_leaves_the_order_of_entry(
    world: World, listed: Callable[[], list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The library is still listed."""

    def refused(_path: Path) -> sqlite3.Connection:
        """Refuse to open the store."""
        raise sqlite3.OperationalError("unable to open database file")

    monkeypatch.setattr("personalscraper.app.library.arrivals.connect_read_only", refused)
    assert listed() == ["Newer", "Harbour"]
