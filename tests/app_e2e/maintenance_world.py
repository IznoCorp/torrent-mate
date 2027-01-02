"""What a maintenance command is played over: a real configuration, real processes, invented stores.

A tap on a command queues a request; here the real supervisor admits it (:meth:`Supervisor.tick_admission`), starts
the real worker process, and the worker starts the real command. All three read one configuration directory of the
test's own, and tell the page through a Redis the test serves itself (``fakeredis`` over TCP). The child processes
carry the tests' network guard: nothing outside this machine, nor any port the test does not serve, is reached.

Every title and file is invented.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import sqlite3
import threading
import time
from collections.abc import Iterator, Mapping
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final

import pytest
from fakeredis import TcpFakeServer

from personalscraper.acquire.store import build_acquire_store
from personalscraper.app import torrent_session
from personalscraper.app.accounts.credentials import OwnerPlexIdentity
from personalscraper.app.composition import build_app_services
from personalscraper.app.services import AppServices
from personalscraper.app.supervisor.launcher import ProcessWorkerLauncher
from personalscraper.app.supervisor.supervisor import Supervisor
from personalscraper.conf.loader import load_config
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.app_store import ensure_app_schema
from personalscraper.core.event_bus import EventBus
from personalscraper.http_v1.session_cookie import SESSION_COOKIE
from personalscraper.http_v1.standalone import build_standalone_v1_app
from personalscraper.indexer.db import ensure_library_schema
from personalscraper.indexer.merkle import SENTINEL_FILENAME
from personalscraper.subscribers.redis_stream import build_redis_publisher
from tests.app_e2e import conftest as lane
from tests.app_e2e.several_world import Downloads

if TYPE_CHECKING:
    from playwright.sync_api import Browser, Page

#: What every child process of a play reads before its code.
_CHILD: Final = Path(__file__).resolve().parent / "maintenance_child"

_EXAMPLE_CONFIG: Final = Path(__file__).resolve().parents[2] / "config.example"

#: The categories the one disk holds, and their folders.
FOLDERS: Final = {
    "movies": "movies",
    "movies_animation": "movies animation",
    "tv_shows": "tv shows",
    "anime": "anime",
    "audiobooks": "audiobooks",
}


def _configuration(root: Path, redis_url: str, files: Mapping[str, object]) -> Path:
    """A configuration directory whose every path is under *root*, streaming to the test's Redis.

    Args:
        root: The folder everything stands under.
        redis_url: The test's own Redis.
        files: Configuration files written over the example's, by name.

    Returns:
        The configuration directory.
    """
    config_dir = root / "config"
    shutil.copytree(_EXAMPLE_CONFIG, config_dir)
    paths = {
        "torrent_complete_dir": str(root / "complete"),
        "staging_dir": str(root / "staging"),
        "data_dir": str(root / "data"),
    }
    disks = [{"id": "drive_a", "path": str(root / "disk"), "categories": list(FOLDERS)}]
    web = {"enabled": True, "redis_url": redis_url, "cookie_secure": False}
    (config_dir / "paths.json5").write_text(json.dumps({"paths": paths}))
    (config_dir / "disks.json5").write_text(json.dumps({"disks": disks}))
    (config_dir / "web.json5").write_text(json.dumps({"web": web}))
    # Production's share of a client it shares with sandboxes: without it the worker refuses every run.
    share = {"sandbox_categories": ["tm-preprod", "tm-dev"], "instance_tags": ["tm-prod"], "ratio_tag": "rwk-prod"}
    client = {"enabled": True, "host": "localhost", "port": 8080, "production_scope": share}
    torrent = {"active": "qbittorrent", "clients": {"qbittorrent": client}}
    (config_dir / "torrent.json5").write_text(json.dumps({"torrent": torrent}))
    for name, content in files.items():
        (config_dir / name).write_text(json.dumps(content))
    for folder in ("disk", "complete", "staging", "data"):
        (root / folder).mkdir()
    for folder in FOLDERS.values():
        (root / "disk" / folder).mkdir()
    return config_dir


@dataclass
class Library:
    """The stores and the disk a command works on.

    Attributes:
        config: The configuration every process of the play reads.
        disk: The disk's folder.
    """

    config: Config
    disk: Path

    def index(self) -> sqlite3.Connection:
        """Open ``library.db``, each statement committed."""
        assert self.config.indexer.db_path is not None
        return sqlite3.connect(str(self.config.indexer.db_path), isolation_level=None)

    def read(self, sql: str, *args: object) -> list[tuple[object, ...]]:
        """Read rows of ``library.db``.

        Args:
            sql: The query.
            *args: Its parameters.

        Returns:
            The rows.
        """
        with closing(self.index()) as conn:
            return conn.execute(sql, args).fetchall()

    def app_read(self, sql: str, *args: object) -> list[tuple[object, ...]]:
        """Read rows of ``app.db``.

        Args:
            sql: The query.
            *args: Its parameters.

        Returns:
            The rows.
        """
        with closing(sqlite3.connect(str(self.config.app_db_path))) as conn:
            return conn.execute(sql, args).fetchall()

    def item(
        self,
        title: str,
        *,
        kind: str = "movie",
        year: int | None = 2011,
        category: str | None = None,
        ids: dict[str, str] | None = None,
        canonical: str | None = None,
        folder: Path | None = None,
    ) -> int:
        """Insert one ``media_item`` row.

        Args:
            title: Its title.
            kind: ``"movie"`` or ``"show"``.
            year: Its year.
            category: Its category; by its kind when absent.
            ids: Its provider ids.
            canonical: Its canonical provider.
            folder: The folder the application filed it in.

        Returns:
            The row id.
        """
        external = {provider: {"series_id": value, "episode_id": None} for provider, value in (ids or {}).items()}
        with closing(self.index()) as conn:
            row = conn.execute(
                "INSERT INTO media_item(kind, title, title_sort, year, category_id, date_created, date_modified,"
                " external_ids_json, canonical_provider) VALUES (?,?,?,?,?,1,1,?,?)",
                (
                    kind,
                    title,
                    title,
                    year,
                    category or ("tv_shows" if kind == "show" else "movies"),
                    json.dumps(external),
                    canonical,
                ),
            ).lastrowid
            assert row is not None
            if folder is not None:
                conn.execute(
                    "INSERT INTO item_attribute(item_id, key, value) VALUES (?, 'dispatch_path', ?), (?,"
                    " 'dispatch_disk', 'drive_a')",
                    (row, str(folder), row),
                )
        return row

    def release(self, item: int) -> int:
        """Give a movie row a release, and answer its id."""
        with closing(self.index()) as conn:
            row = conn.execute("INSERT INTO media_release(item_id) VALUES (?)", (item,)).lastrowid
        assert row is not None
        return row

    def episode_release(self, item: int, season: int, number: int) -> int:
        """Give a show row one episode of one season with a release, and answer the release's id."""
        with closing(self.index()) as conn:
            found = conn.execute("SELECT id FROM season WHERE item_id = ? AND number = ?", (item, season)).fetchone()
            season_id = (
                found[0]
                if found
                else conn.execute("INSERT INTO season(item_id, number) VALUES (?, ?)", (item, season)).lastrowid
            )
            episode = conn.execute(
                "INSERT INTO episode(season_id, number) VALUES (?, ?)", (season_id, number)
            ).lastrowid
            row = conn.execute("INSERT INTO media_release(episode_id) VALUES (?)", (episode,)).lastrowid
        assert row is not None
        return row

    def file(self, release: int | None, path: Path, content: bytes | None = None) -> int:
        """Write one file on the disk (unless it is there already) and index it as it stands.

        Args:
            release: Its release; ``None`` for a file no medium holds.
            path: The file.
            content: What it holds; ``None`` keeps what is there.

        Returns:
            The file's row id.
        """
        if content is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        stat = path.stat()
        rel = str(path.parent.relative_to(self.disk))
        with closing(self.index()) as conn:
            conn.execute("INSERT OR IGNORE INTO path(disk_id, rel_path) VALUES (1, ?)", (rel,))
            (path_id,) = conn.execute("SELECT id FROM path WHERE disk_id = 1 AND rel_path = ?", (rel,)).fetchone()
            row = conn.execute(
                "INSERT INTO media_file(release_id, path_id, filename, size_bytes, mtime_ns, oshash,"
                " scan_generation, last_verified_at, enriched_at) VALUES (?,?,?,?,?,'0',1,?,?)",
                (release, path_id, path.name, stat.st_size, stat.st_mtime_ns, int(time.time()), int(time.time()) + 60),
            ).lastrowid
        assert row is not None
        return row


@dataclass
class Play:
    """A running server over one library, and the supervisor that runs what its page asks.

    Attributes:
        server: The server, as the lane's surfaces read it.
        library: The stores.
        supervisor: The real supervisor, ticked by the test.
    """

    server: lane.AppServer
    library: Library
    supervisor: Supervisor
    services: AppServices

    def open_requests(self) -> list[tuple[object, ...]]:
        """The requests the queue still holds."""
        return self.library.app_read("SELECT uid FROM run_request WHERE state != 'settled'")

    def runs(self, command: str) -> list[tuple[str, int, str | None, str | None]]:
        """The maintenance runs of one command, oldest first: uid, dry run, outcome, error."""
        rows = self.library.app_read(
            "SELECT run_uid, dry_run, outcome, error FROM pipeline_run WHERE command = ? ORDER BY rowid", command
        )
        return [
            (str(uid), int(str(dry)), None if outcome is None else str(outcome), None if error is None else str(error))
            for uid, dry, outcome, error in rows
        ]


@pytest.fixture
def redis_url() -> Iterator[str]:
    """A Redis of the test's own, which the child processes may reach.

    Yields:
        Its URL.
    """
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = TcpFakeServer(("127.0.0.1", port), server_type="redis")
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, name="app-e2e-redis", daemon=True)
    thread.start()
    try:
        yield f"redis://127.0.0.1:{port}/0"
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def config_files() -> Mapping[str, object]:
    """The configuration files a play writes over the example's; none by default."""
    return {}


@pytest.fixture
def play(
    tmp_path: Path,
    redis_url: str,
    published_client: Path,
    config_files: Mapping[str, object],
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[Play]:
    """A library of one disk, a server serving the built application over it, and its supervisor.

    Args:
        tmp_path: The test's folder; everything a command may move or delete is under it.
        redis_url: The test's Redis.
        config_files: The configuration of the play's own.
        published_client: The built application.
        monkeypatch: Pytest's monkeypatch fixture.

    Yields:
        The play.
    """
    root = (tmp_path / "play").resolve()
    root.mkdir()
    config_dir = _configuration(root, redis_url, config_files)
    # What the worker and the command read, as a deploy's environment gives it: this configuration, and no secret.
    monkeypatch.setenv("PERSONALSCRAPER_CONFIG", str(config_dir))
    monkeypatch.setenv("PERSONALSCRAPER_ENV_FILE", str(root / "no.env"))
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "prod")
    # The providers answer from the child's own table; these keys are no keys.
    for key in ("TMDB_API_KEY", "TVDB_API_KEY"):
        monkeypatch.setenv(key, "an-invented-key")
    for secret in ("PLEX_TOKEN", "OMDB_API_KEY"):
        monkeypatch.setenv(secret, "")
    # The torrent client of the example configuration, answered by the children's table: it holds nothing.
    for key in ("QBIT_USERNAME", "QBIT_PASSWORD"):
        monkeypatch.setenv(key, "invented")
    # A temporary folder is no volume: the disk is taken for one, here and in the children.
    disk = str(root / "disk")
    monkeypatch.setenv("TM_E2E_MOUNTED", disk)
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join([str(_CHILD), os.environ.get("PYTHONPATH", "")]))
    # The server's own reading of the client: one that holds nothing, as the children's does.
    monkeypatch.setattr(torrent_session, "build_active_torrent_client", lambda _config: Downloads())
    ismount = os.path.ismount
    monkeypatch.setattr(os.path, "ismount", lambda path: os.fspath(path) == disk or ismount(path))
    config = load_config(config_dir)
    assert config.indexer.db_path is not None
    ensure_library_schema(config.indexer.db_path)
    ensure_app_schema(config.app_db_path)
    # The acquisition store holds what a deletion must not break: a deletion is refused without it.
    # It was read against the client, as the first sweep of a running instance leaves it.
    with closing(build_acquire_store(config.acquire)) as acquired:
        acquired.mark_compared()
    # The disk bears its identity at its root, as the first scan leaves it: without it a disk is frozen.
    (root / "disk" / SENTINEL_FILENAME).write_text("uuid-a", encoding="utf-8")
    library = Library(config=config, disk=root / "disk")
    with closing(library.index()) as conn:
        conn.execute(
            "INSERT INTO disk(id, uuid, label, mount_path, is_mounted) VALUES (1, 'uuid-a', 'drive_a', ?, 1)",
            (str(library.disk),),
        )

    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    services = build_app_services(config, settings, event_bus=EventBus())
    try:
        services.credentials.create_owner(
            email=lane.OWNER_EMAIL,
            name=lane.OWNER_NAME,
            password=lane.OWNER_PASSWORD,
            plex=OwnerPlexIdentity(plex_id=1, plex_uuid="lane-owner", plex_username="lane-owner"),
        )
        owner = services.credentials.owner_account_id()
        assert owner is not None
        token = services.credentials.open_proven_session(owner, user_agent="app-e2e").session_token
        assert build_redis_publisher(services.event_bus, config.web, origin="supervisor") is not None
        supervisor = Supervisor.from_services(services, config, ProcessWorkerLauncher(), watcher=None)
        app = build_standalone_v1_app(
            config,
            settings,
            event_bus=EventBus(),
            interface=published_client,
            providers=lane.OfflineProviders(),  # type: ignore[arg-type]
        )
        with lane.running(app) as origin:
            seeded = lane.AppServer(origin=origin, owner_session=token, library=lane.SeededLibrary())
            try:
                yield Play(server=seeded, library=library, supervisor=supervisor, services=services)
            finally:
                supervisor.stop()
    finally:
        services.close()


@pytest.fixture
def signed_in_page_of_the_play(play: Play, browser: Browser) -> Iterator[Page]:
    """A phone signed in as the Admin on the play's server; a script error fails the test.

    Args:
        play: The play.
        browser: The lane's browser.

    Yields:
        The page.
    """
    context = browser.new_context(locale="en-US", viewport={"width": 390, "height": 844})
    context.set_default_timeout(lane.PAGE_TIMEOUT_MS)
    context.add_cookies([{"name": SESSION_COOKIE, "value": play.server.owner_session, "url": play.server.origin}])
    try:
        page = context.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        yield page
        assert errors == []
    finally:
        context.close()
