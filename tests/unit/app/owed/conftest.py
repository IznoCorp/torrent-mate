"""A library of temporary folders, its index, its ``app.db`` and a clock that only moves when told."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from personalscraper.app.owed.model import Attempt, Outcome, OwedContext, OwedKind, OwedMedium
from personalscraper.app.owed.reads import OwedReads
from personalscraper.app.owed.work import OwedWork
from personalscraper.app.store.owed_repository import OwedRow
from personalscraper.app.store.store import AppStore
from personalscraper.conf.models.config import Config
from personalscraper.core.event_bus import EventBus
from personalscraper.indexer.library_view import LibraryIndex
from personalscraper.owed import OwedKindId
from tests.unit.app.library.world import FixtureIndex

HOUR = 3600.0
DAY = 24 * HOUR
NOW = 1_800_000_000.0


@dataclass
class Library:
    """What one test touches.

    Attributes:
        config: The configuration.
        index: The index.
        store: ``app.db``.
        root: The one disk.
        now: The clock.
        writer: Whether a writer runs.
        plex_answers: Whether Plex answers when a pass begins.
        plex_takes: Whether it takes what it is told after that.
        answers: What the fake kind gives, by folder name; obtained by default.
        asked: The folders the fake kind was tried on.
        slept: The waits between two tries.
        plex: The folders Plex was told of.
        rescrapes: The items a rescrape was asked for.
        bus: Hears what a pass emits.
    """

    config: Config
    index: FixtureIndex
    store: AppStore
    root: Path
    now: float = NOW
    writer: bool = False
    plex_answers: bool = True
    plex_takes: bool = True
    answers: dict[str, Attempt] = field(default_factory=dict)
    asked: list[str] = field(default_factory=list)
    slept: list[float] = field(default_factory=list)
    plex: list[str] = field(default_factory=list)
    rescrapes: list[int] = field(default_factory=list)
    registry: Any = None
    bus: EventBus = field(default_factory=EventBus)

    def movie(self, title: str, tmdb: str, *, age: float = 0.0) -> tuple[int, Path]:
        """File a film, without its trailer.

        Args:
            title: Its title, and its folder's name.
            tmdb: Its id.
            age: How long ago, seconds.

        Returns:
            Its row and its folder.
        """
        item = self.index.item(title, tmdb=tmdb, created=int(self.now - age))
        self.index.movie_file(item, f"films/{title}")
        folder = self.root / "films" / title
        folder.mkdir(parents=True)
        (folder / f"{title}.mkv").write_bytes(b"film")
        self.name(folder, tmdb)
        return item, folder

    @staticmethod
    def name(folder: Path, tmdb: str) -> None:
        """Write a film's own sheet.

        Args:
            folder: Its folder.
            tmdb: The id it names.
        """
        sheet = f'<movie><title>X</title><uniqueid type="tmdb" default="true">{tmdb}</uniqueid></movie>'
        (folder / f"{folder.name}.nfo").write_text(sheet)

    def kind(self, **settings: Any) -> OwedKind:
        """A trailer that comes as the test says.

        Args:
            **settings: What differs from the trailer of a film: a file ``<folder>-trailer.mp4``.

        Returns:
            The kind.
        """

        def obtain(_context: OwedContext, medium: OwedMedium) -> Attempt:
            self.asked.append(medium.folder.name)
            attempt = self.answers.get(medium.folder.name, Attempt(Outcome.OBTAINED))
            if attempt.outcome is Outcome.OBTAINED:
                (medium.folder / f"{medium.folder.name}-trailer.mp4").write_bytes(b"trailer")
            return attempt

        made: dict[str, Any] = {
            "id": OwedKindId.TRAILER,
            "lane": "youtube",
            "obtain": obtain,
            "lacks": lambda _config, medium: not (medium.folder / f"{medium.folder.name}-trailer.mp4").exists(),
            "retries": lambda _config: (3 * HOUR, 12 * HOUR),
            "none_found": lambda _config: (8 * DAY,),
            **settings,
        }
        return OwedKind(**made)

    def work(self, *kinds: OwedKind) -> OwedWork:
        """A pass.

        Args:
            *kinds: The kinds; the fake trailer when none.

        Returns:
            It.
        """
        context = OwedContext(self.config, self.registry, self.bus, self.rescrapes.append, MagicMock())
        return OwedWork(
            owed=self.store.owed,
            index=LibraryIndex(self.index.path),
            kinds=kinds or (self.kind(),),
            context=context,
            writer_runs=lambda: self.writer,
            told_plex=self._told,
            plex_answers=lambda: self.plex_answers,
            clock=lambda: self.now,
            sleep=self.slept.append,
        )

    def _told(self, folder: Path) -> bool:
        """Tell Plex of a folder.

        Args:
            folder: It.

        Returns:
            Whether Plex took it.
        """
        if self.plex_takes:
            self.plex.append(folder.name)
        return self.plex_takes

    def reads(self) -> OwedReads:
        """The reads over the fake trailer.

        Returns:
            Them.
        """
        return OwedReads(
            store=self.store,
            index=LibraryIndex(self.index.path),
            config=self.config,
            kinds=(self.kind(),),
            clock=lambda: self.now,
        )

    def row(self, medium: str) -> OwedRow | None:
        """What a medium is owed.

        Args:
            medium: Its key.

        Returns:
            The one row; ``None`` when nothing.
        """
        return next(iter(self.store.owed.rows([medium])), None)


@pytest.fixture
def library(test_config: Config, tmp_path: Path) -> Iterator[Library]:
    """An empty library of one disk.

    Args:
        test_config: The synthetic configuration.
        tmp_path: The temporary directory.

    Yields:
        The library; its stores are closed after the test.
    """
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    root = tmp_path / "Disk1"
    root.mkdir()
    index = FixtureIndex(data / "library.db")
    index.mount(1, root)
    config = test_config.model_copy(
        update={
            "paths": test_config.paths.model_copy(update={"data_dir": data}),
            "indexer": test_config.indexer.model_copy(update={"db_path": index.path}),
            "trailers": test_config.trailers.model_copy(
                update={
                    "enabled": True,
                    "state_file": str(data / "trailers_state.json"),
                    "retry_after_days": [1, 7, 30],
                }
            ),
        }
    )
    store = AppStore(config.app_db_path)
    yield Library(config, index, store, root)
    store.close()
    index.conn.close()
