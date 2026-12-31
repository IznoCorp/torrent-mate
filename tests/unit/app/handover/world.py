"""A preprod and a production side by side on small folders, with a double of qBittorrent and of Plex."""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Sequence
from contextlib import closing
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from personalscraper.acquire.store import build_acquire_store
from personalscraper.api.torrent._base import TorrentItem
from personalscraper.app.accounts.ids import AccountId, RoleId
from personalscraper.app.accounts.model import Account, PlexLink
from personalscraper.app.handover.carry import Report, apply_handover, preview_handover, verify_handover
from personalscraper.app.handover.selection import Selection, Side, select
from personalscraper.app.reprise.target import StorePaths
from personalscraper.app.store.store import AppStore
from personalscraper.conf.ids import MOVIES, TV_SHOWS
from personalscraper.conf.models.api_config import ProductionScope, TorrentClientEntry, TorrentConfig, TorrentScope
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.disks import DiskConfig
from personalscraper.config import get_settings
from personalscraper.core.event_bus import EventBus
from personalscraper.dispatch.media_index import MediaIndex

#: The cut: what was followed from this instant on leaves.
CUT = 2_000_000
BEFORE, AFTER = CUT - 1000, CUT + 1000

OWNER_PLEX, GUEST_PLEX = 11, 22


def film(root: Path, title: str, tmdb: int, *, size: int = 4096) -> Path:
    """A film's folder as the scrape leaves it.

    Args:
        root: The disk.
        title: ``Name (Year)``.
        tmdb: Its id.
        size: Its video's size.

    Returns:
        The folder.
    """
    folder = root / f"cat_{MOVIES}" / title
    folder.mkdir(parents=True)
    (folder / f"{title}.mkv").write_bytes(os.urandom(size))
    name, year = title[:-7], title[-5:-1]
    (folder / f"{title}.nfo").write_text(
        f'<movie><title>{name}</title><year>{year}</year><uniqueid type="tmdb" default="true">{tmdb}</uniqueid></movie>'
    )
    (folder / "poster.jpg").write_bytes(b"p")
    (folder / f"{title}.fr.srt").write_text("sous-titre")
    return folder


def show(root: Path, title: str, tvdb: int, episodes: Sequence[tuple[int, int]]) -> Path:
    """A show's folder as the scrape leaves it.

    Args:
        root: The disk.
        title: ``Name (Year)``.
        tvdb: Its id.
        episodes: ``(season, episode)`` pairs.

    Returns:
        The folder.
    """
    folder = root / f"cat_{TV_SHOWS}" / title
    folder.mkdir(parents=True, exist_ok=True)
    name, year = title[:-7], title[-5:-1]
    (folder / "tvshow.nfo").write_text(
        f"<tvshow><title>{name}</title><year>{year}</year>"
        f'<uniqueid type="tvdb" default="true">{tvdb}</uniqueid></tvshow>'
    )
    for season, episode in episodes:
        season_dir = folder / f"Saison {season:02d}"
        season_dir.mkdir(exist_ok=True)
        (season_dir / f"S{season:02d}E{episode:02d} - Episode.mkv").write_bytes(os.urandom(4096))
    return folder


class Client:
    """The shared torrent client as the preprod's scoped one sees and moves it."""

    def __init__(self, category: str) -> None:
        """Hold no torrent.

        Args:
            category: The preprod's category.
        """
        self.category = category
        self.items: dict[str, TorrentItem] = {}
        self.moves: list[tuple[tuple[str, ...], Path]] = []
        self.refuse_move = False
        #: Torrents whose client entry keeps its old place after a move.
        self.stalled: set[str] = set()

    def add(self, info_hash: str, content: Path, *, progress: float = 1.0, size: int = 4096) -> None:
        """Add a torrent with its file on the disk.

        Args:
            info_hash: Its hash.
            content: Its file, written here.
            progress: How far it is.
            size: Its size.
        """
        content.parent.mkdir(parents=True, exist_ok=True)
        content.write_bytes(os.urandom(size))
        self.items[info_hash] = TorrentItem(
            hash=info_hash,
            name=content.name,
            size_bytes=size,
            progress=progress,
            state="uploading",
            category=self.category,
            tags=["tm-preprod", "c411"],
            content_path=content,
            save_path=str(content.parent),
        )

    def get_completed(self) -> list[TorrentItem]:
        """The preprod's completed torrents."""
        return [one for one in self.items.values() if one.category == self.category and one.progress == 1.0]

    def get_by_hashes_whole(self, hashes: set[str]) -> list[TorrentItem]:
        """The torrents of these hashes."""
        return [self.items[one] for one in hashes if one in self.items]

    def set_location(self, hashes: Sequence[str], location: Path) -> None:
        """Move the files, as qBittorrent does."""
        self.moves.append((tuple(hashes), location))
        if self.refuse_move:
            raise OSError("403: no right on the folder")
        location.mkdir(parents=True, exist_ok=True)
        for one in hashes:
            item = self.items[one]
            assert item.content_path is not None
            target = location / item.content_path.name
            if item.content_path.exists():
                os.rename(item.content_path, target)
            if one not in self.stalled:
                self.items[one] = _with(item, content_path=target, save_path=str(location))

    def add_tags(self, info_hash: str, tags: Sequence[str]) -> None:
        """Add tags."""
        item = self.items[info_hash]
        self.items[info_hash] = _with(item, tags=[*item.tags, *(t for t in tags if t not in item.tags)])

    def remove_tags(self, info_hash: str, tags: Sequence[str]) -> None:
        """Remove tags."""
        item = self.items[info_hash]
        self.items[info_hash] = _with(item, tags=[t for t in item.tags if t not in tags])

    def set_category(self, info_hash: str, category: str) -> None:
        """Set the category."""
        self.items[info_hash] = _with(self.items[info_hash], category=category)


def _with(item: TorrentItem, **changes: Any) -> TorrentItem:
    """A torrent with fields changed.

    Args:
        item: The torrent.
        **changes: The fields.

    Returns:
        The new one.
    """
    return replace(item, **changes)


def index_videos(config: Config, results: Sequence[Any], **_kwargs: Any) -> bool:
    """Index the videos of the folders filed, as the maintenance's scan does.

    Args:
        config: The configuration.
        results: The filings.
        **_kwargs: The maintenance's other arguments.

    Returns:
        ``True``, the maintenance done.
    """
    assert config.indexer.db_path is not None
    with closing(sqlite3.connect(config.indexer.db_path, isolation_level=None)) as conn:
        for result in results:
            disk = next(one for one in config.disks if result.destination.is_relative_to(one.path))
            conn.execute(
                "INSERT OR IGNORE INTO disk (uuid, label, mount_path, is_mounted) VALUES (?, ?, ?, 1)",
                (disk.id, disk.id, str(disk.path)),
            )
            conn.execute("UPDATE disk SET mount_path = ?, is_mounted = 1 WHERE uuid = ?", (str(disk.path), disk.id))
            disk_id = conn.execute("SELECT id FROM disk WHERE uuid = ?", (disk.id,)).fetchone()[0]
            for video in result.destination.rglob("*.mkv"):
                rel = str(video.parent.relative_to(disk.path))
                conn.execute("INSERT OR IGNORE INTO path (disk_id, rel_path) VALUES (?, ?)", (disk_id, rel))
                path_id = conn.execute(
                    "SELECT id FROM path WHERE disk_id = ? AND rel_path = ?", (disk_id, rel)
                ).fetchone()[0]
                if not conn.execute(
                    "SELECT 1 FROM media_file WHERE path_id = ? AND filename = ?", (path_id, video.name)
                ).fetchone():
                    conn.execute(
                        "INSERT INTO media_file (path_id, filename, size_bytes, mtime_ns, scan_generation,"
                        " last_verified_at) VALUES (?, ?, ?, 0, 1, 0)",
                        (path_id, video.name, video.stat().st_size),
                    )
    return True


class Plex:
    """Plex, keeping the folders it was asked to scan."""

    def __init__(self) -> None:
        """Scan nothing yet."""
        self.scanned: list[Path] = []

    def refresh(self, target: Path) -> bool:
        """Take the scan."""
        self.scanned.append(target)
        return True


@dataclass
class World:
    """The two environments."""

    preprod: Side
    prod: Side
    client: Client
    plex: Plex = field(default_factory=Plex)
    lines: list[str] = field(default_factory=list)

    @property
    def pre_disk(self) -> Path:
        """The preprod's library disk."""
        return self.preprod.config.disks[0].path

    @property
    def prod_disk(self) -> Path:
        """Production's library disk."""
        return self.prod.config.disks[0].path

    @property
    def downloads(self) -> Path:
        """The preprod's complete folder."""
        return self.preprod.config.paths.torrent_complete_dir

    def sign_in_to_production(self, account_id: str, name: str, email: str, plex_id: int) -> None:
        """Give production an account it lacked.

        Args:
            account_id: Its key.
            name: Its name.
            email: Its e-mail.
            plex_id: Its Plex id.
        """
        app = AppStore(self.prod.stores.app_db)
        _account(app, account_id, name, email, plex_id)
        app.close()

    def indexed(self) -> set[str]:
        """The video files production's index holds.

        Returns:
            Their names.
        """
        with closing(sqlite3.connect(self.prod.stores.library_db)) as conn:
            return {row[0] for row in conn.execute("SELECT filename FROM media_file WHERE deleted_at IS NULL")}

    def index(self) -> None:
        """Index both libraries, as each environment's scan did."""
        for side in (self.preprod, self.prod):
            path = side.stores.library_db
            with MediaIndex(path, config=side.config, auto_rebuild=False, event_bus=EventBus()) as index:
                index.rebuild(list(side.config.disks), categories=side.config.categories)

    def sql(self, side: Side, store: str, statement: str, *params: object) -> list[tuple[Any, ...]]:
        """Run one statement on a store.

        Args:
            side: The environment.
            store: ``acquire`` or ``app``.
            statement: The SQL.
            *params: Its values.

        Returns:
            The rows.
        """
        path = side.stores.acquire_db if store == "acquire" else side.stores.app_db
        with closing(sqlite3.connect(path, isolation_level=None)) as conn:
            return conn.execute(statement, params).fetchall()

    def follow(
        self,
        followed_id: int,
        title: str,
        ref: str,
        *,
        added_at: int = AFTER,
        kind: str = "show",
        asks: Sequence[str] = ("account-owner",),
        removed: bool = False,
        active: int = 1,
    ) -> None:
        """Write a follow of the preprod and who asks for it.

        Args:
            followed_id: Its id.
            title: Its title.
            ref: Its ids, as JSON.
            added_at: When it was followed.
            kind: ``show`` or ``movie``.
            asks: The preprod accounts that ask.
            removed: Whether it was removed or retired.
            active: Its pause.
        """
        self.sql(
            self.preprod,
            "acquire",
            "INSERT INTO followed_series (id, media_ref_json, title, active, added_at, kind, removed_at,"
            " quality_profile_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            followed_id,
            ref,
            title,
            active,
            added_at,
            kind,
            added_at + 1 if removed else None,
            '{"min_resolution": 1080}',
        )
        for account in asks:
            self.sql(
                self.preprod,
                "acquire",
                "INSERT INTO acquisition_requester (followed_id, account_id, via, floor, paused, since)"
                " VALUES (?, ?, 'follow', 1080, 0, ?)",
                followed_id,
                account,
                added_at,
            )

    def filed(self, info_hash: str, folder: Path, followed_id: int | None, *, at: int = AFTER) -> None:
        """Record a torrent the preprod filed, its debt and its file.

        Args:
            info_hash: The torrent.
            folder: Where it filed it.
            followed_id: Its follow.
            at: When.
        """
        self.sql(
            self.preprod,
            "acquire",
            "INSERT INTO staging_provenance (info_hash, followed_id, dispatch_path, grabbed_at, dispatched_at,"
            " status, kind) VALUES (?, ?, ?, ?, ?, 'dispatched', 'season')",
            info_hash,
            followed_id,
            str(folder),
            at,
            at + 1,
        )
        self.sql(
            self.preprod,
            "acquire",
            "INSERT INTO seed_obligation (info_hash, source_tracker, dispatched_path, min_seed_time_s, min_ratio,"
            " added_at, seed_rule, observed_ratio, observed_seed_time_s, observed_at, seeding_since)"
            " VALUES (?, 'c411', ?, 259200, 1.0, ?, 'time_or_ratio', 0.4, 3600, ?, ?)",
            info_hash,
            str(folder),
            at,
            at + 3600,
            at,
        )
        self.client.add(info_hash, self.downloads / f"{info_hash}.mkv")

    def select(self, since: str = str(CUT), include: Sequence[str] = ()) -> Selection:
        """Read what leaves.

        Args:
            since: The cut, an ISO date here unless a follow's id.
            include: Folders taken whatever their date.

        Returns:
            The selection.
        """
        from datetime import datetime

        from personalscraper.app.handover.carry import read_journal

        if since == str(CUT):
            since = datetime.fromtimestamp(CUT).isoformat()
        return select(
            self.preprod, self.prod, since=since, include=include, moved=list(read_journal(self.prod)["titles"])
        )

    def run(self, selection: Selection | None = None, **options: Any) -> Report:
        """Apply the handover.

        Args:
            selection: What leaves; read now by default.
            **options: Passed to the run.

        Returns:
            What it said.
        """
        report = Report(say=self.lines.append)
        apply_handover(
            self.preprod,
            self.prod,
            selection or self.select(),
            client=self.client,
            plex=self.plex,
            settings=get_settings(),
            report=report,
            sleep=lambda _seconds: None,
            move_timeout=0.0,
            **options,
        )
        return report

    def preview(self) -> Report:
        """The dry run.

        Returns:
            What it said.
        """
        report = Report(say=self.lines.append)
        preview_handover(
            self.preprod, self.prod, self.select(), client=self.client, settings=get_settings(), report=report
        )
        return report

    def verify(self) -> list[str]:
        """The check.

        Returns:
            What is wrong.
        """
        return verify_handover(self.preprod, self.prod, self.select(), client=self.client)


def _account(store: AppStore, account_id: str, name: str, email: str, plex_id: int | None) -> None:
    """Write one account.

    Args:
        store: ``app.db``.
        account_id: Its key.
        name: Its name.
        email: Its e-mail.
        plex_id: Its Plex id, ``None`` for a local account.
    """
    repository = store.accounts
    repository.insert_account(
        Account(
            id=AccountId(account_id),
            name=name,
            email=email,
            avatar="",
            role_id=RoleId("household"),
            password_hash=None,
            created_at=1.0,
            updated_at=1.0,
        )
    )
    if plex_id is not None:
        repository.upsert_plex_link(
            PlexLink(
                account_id=AccountId(account_id),
                plex_id=plex_id,
                plex_uuid=f"uuid-{plex_id}",
                plex_username=name,
                server_access="owner" if plex_id == OWNER_PLEX else "shared",
                token_ciphertext=None,
                token_stored_at=None,
                linked_at=1.0,
                last_sign_in_at=None,
            )
        )


def _side(base: Config, root: Path, scope: TorrentScope | ProductionScope, complete: Path) -> Side:
    """One environment under a folder.

    Args:
        base: The test configuration.
        root: Its folder.
        scope: Its part of the client.
        complete: Its complete folder.

    Returns:
        The side, its stores created.
    """
    data = root / "data"
    data.mkdir(parents=True)
    disk = root / "medias"
    disk.mkdir()
    complete.mkdir(parents=True)
    entry = TorrentClientEntry(
        enabled=True,
        host="localhost",
        port=8081,
        **({"production_scope": scope} if isinstance(scope, ProductionScope) else {"scope": scope}),
    )
    config = base.model_copy(
        update={
            "paths": base.paths.model_copy(
                update={"data_dir": data, "torrent_complete_dir": complete, "staging_dir": root / "staging"}
            ),
            "disks": [DiskConfig(id="medias1", path=disk, categories=[MOVIES, TV_SHOWS])],
            "thresholds": base.thresholds.model_copy(update={"min_free_space_disk_gb": 0}),
            "torrent": TorrentConfig(active="qbittorrent", clients={"qbittorrent": entry}),
            "indexer": base.indexer.model_copy(update={"db_path": data / "library.db"}),
            "acquire": base.acquire.model_copy(update={"db_path": data / "acquire.db"}),
        }
    )
    stores = StorePaths(data / "acquire.db", data / "library.db", data / "app.db", data / "ingested_torrents.json")
    with closing(build_acquire_store(config.acquire)) as store:
        store.follow.list_active()
    AppStore(stores.app_db).close()
    return Side(config, stores)


def build(tmp_path: Path, base: Config) -> World:
    """Make the two environments: the owner in both, a household member in the preprod alone.

    Args:
        tmp_path: Where.
        base: The test configuration.

    Returns:
        The world.
    """
    preprod_scope = TorrentScope(
        category="tm-preprod", download_root=tmp_path / "torrents" / "tm-preprod", instance_tags=("tm-preprod",)
    )
    preprod = _side(base, tmp_path / "preprod", preprod_scope, preprod_scope.download_root / "complete")
    prod = _side(
        base, tmp_path / "prod", ProductionScope(sandbox_categories=("tm-preprod",)), tmp_path / "torrents" / "complete"
    )
    for side, members in (
        (
            preprod,
            [
                ("account-owner", "Owner", "owner@x.test", OWNER_PLEX),
                ("account-guest", "Guest", "g@x.test", GUEST_PLEX),
            ],
        ),
        (prod, [("account-prod-owner", "Owner", "owner@x.test", OWNER_PLEX)]),
    ):
        app = AppStore(side.stores.app_db)
        for member in members:
            _account(app, *member)
        app.close()
    return World(preprod, prod, Client("tm-preprod"))


__all__ = ["AFTER", "BEFORE", "CUT", "Client", "World", "build", "film", "index_videos", "show"]
