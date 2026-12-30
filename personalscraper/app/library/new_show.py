"""The folder of a show the library does not hold yet, made for a file said to belong to it.

Nothing of a filing is said twice: the scraper names the folder, classifies the show and writes its sheet and its
images; the dispatch's rule picks the disk. The folder is written under a hidden name on that disk and takes its own
only once whole. What it then holds is listed, so that it can be taken back, and only that.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import threading
import time
import uuid
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager, closing
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Final, cast

from personalscraper.acquire.catalogue import CatalogueEpisode, ProviderLookup
from personalscraper.app.library.provider_episodes import ProviderEpisodes
from personalscraper.conf import resolver
from personalscraper.core.identity import ItemId
from personalscraper.core.sqlite import connect_read_only
from personalscraper.indexer.repos.item_repo import _ATTR_DISPATCH_PATH
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import NamingPatterns

if TYPE_CHECKING:
    from personalscraper.api.metadata.registry import ProviderRegistry
    from personalscraper.conf.models.config import Config
    from personalscraper.config import Settings
    from personalscraper.core.event_bus import EventBus
    from personalscraper.scraper.orchestrator import Scraper
    from personalscraper.written_files import WrittenFiles

log = get_logger("app.library.new_show")

__all__ = ["DescribedShow", "NewShows", "ShowFolders", "take_back"]

_GIB: Final[int] = 1024**3
#: How long what a provider said of a show is kept: the preview, then the act, ask the same.
_KEPT_S: Final[float] = 600.0
_STAGE: Final[str] = ".tm-new-show-"
#: A show's folder name, its category and its episodes by season and number.
_Facts = tuple[str, str, dict[tuple[int, int], CatalogueEpisode]]


@dataclass(frozen=True, slots=True)
class DescribedShow:
    """A show the library does not hold, and where its folder would be made.

    Attributes:
        title: Its title, the folder's.
        catalogue: Its episodes, by season and number.
        root: The root of the disk chosen, as the index spells it.
        disk_id: The index's disk.
        disk: Its label.
        folder: ``<category>/<name>`` below the root.
    """

    title: str
    catalogue: Mapping[tuple[int, int], CatalogueEpisode]
    root: Path
    disk_id: int
    disk: str
    folder: str


class ShowFolders:
    """What an episode correction asks of a show the library does not hold."""

    def describe(self, provider: str, provider_id: str, size: int) -> DescribedShow | None:
        """Say what folder a show would get.

        Args:
            provider: ``"tvdb"`` or ``"tmdb"``.
            provider_id: Its id there.
            size: The bytes that are to arrive.

        Returns:
            It; ``None`` when it cannot be made.
        """
        raise NotImplementedError

    def make(
        self, show: DescribedShow, provider: str, provider_id: str, season: int, keep: Callable[[dict[str, str]], None]
    ) -> None:
        """Make the folder a described show would get.

        Args:
            show: It.
            provider: Its provider.
            provider_id: Its id there.
            season: The season a file is to enter.
            keep: Given what the folder holds, each file by its place below the folder and its digest, BEFORE the
                folder takes its name.

        Raises:
            OSError: It could not be made; nothing bears its name that did not before.
        """
        raise NotImplementedError

    def index(self, disk_id: int, folder: Path) -> None:
        """Have the library's index read a folder, as after a filing. It never raises.

        Args:
            disk_id: The index's disk.
            folder: The folder, there or gone.
        """
        raise NotImplementedError


class NewShows(ShowFolders):
    """The folders made by the filing's own functions."""

    def __init__(
        self,
        config: Config,
        settings: Settings,
        *,
        registry: Callable[[], AbstractContextManager[ProviderRegistry]],
        event_bus: EventBus,
        written: WrittenFiles,
    ) -> None:
        """Hold what a folder is made from; nothing is opened yet.

        Args:
            config: The configuration: disks, categories, the floor.
            settings: The env-var settings.
            registry: Opens the metadata providers for one reading.
            event_bus: The process's bus.
            written: The record of the files the application writes.
        """
        self._config = config
        self._settings = settings
        self._registry = registry
        self._bus = event_bus
        self._written = written
        self._said: dict[tuple[str, str], tuple[float, _Facts]] = {}
        self._lock = threading.Lock()

    def _scraper(self, registry: ProviderRegistry) -> Scraper:
        """Build the scraper a filing uses.

        Args:
            registry: The providers.

        Returns:
            It.
        """
        from personalscraper.indexer.destructive_journal import AppDestructionJournal  # noqa: PLC0415 — idem below
        from personalscraper.naming_patterns import PATTERNS  # noqa: PLC0415 — idem
        from personalscraper.scraper.orchestrator import Scraper  # noqa: PLC0415 — the scraping tree loads here

        return Scraper(
            settings=self._settings,
            patterns=PATTERNS,
            config=self._config,
            event_bus=self._bus,
            registry=registry,
            journal=AppDestructionJournal(self._config.app_db_path),
        )

    def _facts(self, provider: str, provider_id: str) -> _Facts | None:
        """Read a show's folder name, category and episodes, kept for a while.

        Args:
            provider: The provider.
            provider_id: The show's id there.

        Returns:
            Them; ``None`` when the provider does not answer, or the show can get no folder.
        """
        with self._lock:
            kept = self._said.get((provider, provider_id))
            if kept is not None and kept[0] > time.monotonic():
                return kept[1]
        if not provider_id.isdigit() or provider not in ("tvdb", "tmdb"):
            return None
        with self._registry() as registry:
            described = self._scraper(registry).describe_show(provider, int(provider_id))
            if described is None:
                return None
            name, category, details = described
            seasons = [int(one.get("season_number", 0)) for one in details.get("seasons") or []]
            episodes = ProviderEpisodes(cast("ProviderLookup", registry), time.time).read(
                provider, provider_id, seasons
            )
        if not episodes:
            return None
        facts = (name, category, {(one.season, one.episode): one for one in episodes})
        with self._lock:
            self._said[(provider, provider_id)] = (time.monotonic() + _KEPT_S, facts)
        return facts

    def describe(self, provider: str, provider_id: str, size: int) -> DescribedShow | None:
        """Say what folder a show would get (:meth:`ShowFolders.describe`).

        Args:
            provider: ``"tvdb"`` or ``"tmdb"``.
            provider_id: Its id there.
            size: The bytes that are to arrive.

        Returns:
            It; ``None`` when the provider does not answer, no category takes it, no disk has room, or a folder of
            its name stands already on a disk.
        """
        facts = self._facts(provider, provider_id)
        if facts is None:
            return None
        name, category, catalogue = facts
        free: dict[str, float] = {}
        for disk in self._config.disks:
            if disk.path.is_dir():
                if os.path.lexists(resolver.folder_for(self._config, disk, category) / name):
                    return None
                free[disk.id] = shutil.disk_usage(disk.path).free / _GIB
        chosen = resolver.pick_disk_for(
            self._config, category, free, self._config.thresholds.min_free_space_disk_gb, size / _GIB
        )
        indexed = None if chosen is None else self._indexed(chosen.id)
        if chosen is None or indexed is None:
            return None
        disk_id, root = indexed
        folder = resolver.folder_for(self._config, chosen, category) / name
        if not folder.is_relative_to(root):
            return None
        title = name.rsplit(" (", 1)[0]
        return DescribedShow(title, catalogue, root, disk_id, chosen.id, folder.relative_to(root).as_posix())

    def _indexed(self, label: str) -> tuple[int, Path] | None:
        """Read the index's row of a disk.

        Args:
            label: The disk's label.

        Returns:
            Its id and root; ``None`` when the index holds none.
        """
        db_path = self._config.indexer.db_path
        assert db_path is not None  # resolved by the config loader
        with closing(connect_read_only(db_path)) as conn:
            row = conn.execute("SELECT id, mount_path FROM disk WHERE label = ?", (label,)).fetchone()
        return None if row is None or row[1] is None else (int(row[0]), Path(row[1]))

    def make(
        self, show: DescribedShow, provider: str, provider_id: str, season: int, keep: Callable[[dict[str, str]], None]
    ) -> None:
        """Write the folder under a hidden name, then give it its own (:meth:`ShowFolders.make`).

        Args:
            show: The show described.
            provider: Its provider.
            provider_id: Its id there.
            season: The season a file is to enter.
            keep: Given what the folder holds before it takes its name.

        Raises:
            OSError: It could not be made.
        """
        final = show.root / show.folder
        stage = show.root / f"{_STAGE}{uuid.uuid4().hex}"
        work = stage / final.name
        try:
            # The season's folder first: the images of a filing include the poster of each season it has.
            (work / NamingPatterns().format("season_dir", Season=season)).mkdir(parents=True)
            with self._registry() as registry:
                result = self._scraper(registry).scrape_tvshow_forced(work, provider, int(provider_id))
            if result.error is not None or not result.nfo_written or not work.is_dir():
                raise OSError(result.error or "the show's sheet was not written")
            holds = _listed(work)
            keep(holds)
            final.parent.mkdir(exist_ok=True)
            if os.path.lexists(final):
                raise FileExistsError(str(final))
            os.rename(work, final)
        finally:
            # The hidden folder is this very call's: nothing of another is in it.
            shutil.rmtree(stage, ignore_errors=True)
        for name in holds:
            self._written.note(final / name)

    def _enter(self, disk: str, folder: Path) -> None:
        """Give the index the medium's row, as a filing does; a scan's refresh then links its files.

        Args:
            disk: The disk's label.
            folder: The folder.
        """
        from personalscraper.dispatch.media_index import IndexEntry, MediaIndex  # noqa: PLC0415 — the indexer loads here

        category = next(
            one
            for one in sorted(self._config.all_category_ids)
            if self._config.category(one).folder_name == folder.parent.name
        )
        db_path = self._config.indexer.db_path
        assert db_path is not None  # resolved by the config loader
        with MediaIndex(db_path, config=self._config, auto_rebuild=False, event_bus=self._bus) as index:
            index.add(IndexEntry(folder.name, disk, category, str(folder), "tvshow"))

    def _forget(self, folder: Path) -> None:
        """Remove the row of a folder taken back, when no file is filed under it any more.

        Args:
            folder: The folder, gone.
        """
        from personalscraper.indexer.deletion import remove_items  # noqa: PLC0415 — the indexer loads here

        db_path = self._config.indexer.db_path
        assert db_path is not None  # resolved by the config loader
        with closing(connect_read_only(db_path)) as conn:
            # The rows of what was in the folder stay until a scan strikes them: only a file filed elsewhere counts.
            below = f"{folder}/"
            rows = conn.execute(
                "SELECT a.item_id FROM item_attribute a WHERE a.key = ? AND a.value = ? AND NOT EXISTS"
                " (SELECT 1 FROM media_release r JOIN media_file f ON f.release_id = r.id"
                " JOIN path p ON p.id = f.path_id JOIN disk d ON d.id = p.disk_id"
                " LEFT JOIN episode e ON e.id = r.episode_id LEFT JOIN season s ON s.id = e.season_id"
                " WHERE f.deleted_at IS NULL AND (r.item_id = a.item_id OR s.item_id = a.item_id)"
                " AND substr(d.mount_path || '/' || p.rel_path || '/', 1, ?) != ?)",
                (_ATTR_DISPATCH_PATH, str(folder), len(below), below),
            ).fetchall()
        remove_items(db_path, [ItemId(row[0]) for row in rows], journal=None, actor="correction", reason="user_removed")

    def index(self, disk_id: int, folder: Path) -> None:
        """Run the maintenance a filing runs over the folder (:meth:`ShowFolders.index`).

        Args:
            disk_id: The index's disk.
            folder: The folder.
        """
        from personalscraper.dispatch.post_maintenance import (  # noqa: PLC0415 — the indexer's scan loads here
            run_post_dispatch_maintenance,
        )

        db_path = self._config.indexer.db_path
        assert db_path is not None  # resolved by the config loader
        with closing(connect_read_only(db_path)) as conn:
            [disk] = conn.execute("SELECT label FROM disk WHERE id = ?", (disk_id,)).fetchone()
        if folder.is_dir():
            self._enter(disk, folder)
        else:
            self._forget(folder)
        run_post_dispatch_maintenance(
            self._config,
            {disk},
            event_bus=self._bus,
            destinations={disk: {folder}},
            enabled=self._config.indexer.post_dispatch_maintenance.enabled,
        )


def _digest(file: Path) -> str:
    """Name what a file holds.

    Args:
        file: The file.

    Returns:
        Its SHA-256.
    """
    with file.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _listed(folder: Path) -> dict[str, str]:
    """List every file of a folder.

    Args:
        folder: The folder.

    Returns:
        Each by its place below it, with its digest.
    """
    return {
        PurePosixPath(one.relative_to(folder)).as_posix(): _digest(one) for one in folder.rglob("*") if one.is_file()
    }


def take_back(folder: Path, made: Mapping[str, str], *, record: Callable[[Path], None]) -> bool:
    """Remove a folder an act made, only when it holds nothing but what the act put there.

    Args:
        folder: The folder.
        made: What the act put there, each by its place and its digest.
        record: Writes the intent of one removal before it; it raises when it cannot.

    Returns:
        Whether the folder is gone. One that holds anything else, or a file changed since, stays whole.

    Raises:
        OSError: It cannot be read or removed.
    """
    if not os.path.lexists(folder):
        return True
    for one in folder.rglob("*"):
        if one.is_symlink():
            return False
        if one.is_dir() or one.name == ".DS_Store" or one.name.startswith("._"):
            continue
        name = PurePosixPath(one.relative_to(folder)).as_posix()
        if made.get(name) != _digest(one):
            return False
    record(folder)
    shutil.rmtree(folder)
    return True
