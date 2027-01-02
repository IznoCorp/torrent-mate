"""The quarantine emptied and given back from the screen, each line read against the disk.

The built client, the real server and real files in a temporary directory: staged media abandoned by the real route,
a folder put there by hand, and the files a correction moved out of a library folder, kept on its disk. Every title
and hash below is invented.
"""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path
from typing import TYPE_CHECKING, Final

import pytest

from personalscraper.api.torrent._base import TorrentItem
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.model import RunKind, RunOptions, RunRequest, RunTrigger, Settlement
from personalscraper.app.tunnels.blocks import RungBlocked
from personalscraper.app.tunnels.model import BlockReason, Rung, Tunnel, TunnelId
from personalscraper.app.tunnels.read_model import media_id_for
from personalscraper.app.tunnels.steps import TunnelRunContext, run_tunnel
from personalscraper.conf.models.config import Config
from personalscraper.conf.staging import folder_name
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.core.sqlite import _fs_probe
from personalscraper.former_files import KEPT_DIR, RECORD
from personalscraper.http_v1.standalone import build_standalone_v1_app
from personalscraper.indexer.destructive_journal import list_recent
from personalscraper.subscribers.redis_stream import build_redis_publisher
from tests.app_e2e.acts_world import Screen, downloads_fixture
from tests.app_e2e.conftest import AppServer, OfflineProviders, SeededLibrary, running, seed
from tests.app_e2e.several_world import Downloads

if TYPE_CHECKING:
    from playwright.sync_api import Locator, Page, Request

__all__ = ["downloads_fixture"]

pytestmark = pytest.mark.app_e2e

_WIDTHS: Final = [390, 1440]

#: How long the interface lets what it has just drawn settle before it takes a tap there.
_SETTLED_MS: Final = 800

_ADDRESS: Final = "/api/v1/staging/quarantine"

_FERRY: Final = "Night Ferry (2019)"
_LANTERNS: Final = "Paper Lanterns (2024)"
_ORCHARD: Final = "Glass Orchard (2020)"
_BY_HAND: Final = "Found By Hand"
_KEPT: Final = "0123456789ab-Heat (1995)"

_MIB: Final = 1024 * 1024


def _sized(path: Path, size: int) -> Path:
    """Write a file of a size, its bytes left as holes.

    Args:
        path: The file.
        size: Its size.

    Returns:
        It.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as opened:
        opened.truncate(size)
    return path


def _files(root: Path) -> dict[str, int]:
    """Read what stands below a folder.

    Args:
        root: The folder.

    Returns:
        Each file's size, by its path below it.
    """
    return {str(one.relative_to(root)): one.lstat().st_size for one in root.rglob("*") if not one.is_dir()}


class _World:
    """The quarantine of one server, and the page that reads it."""

    def __init__(self, server: AppServer, config: Config, page: Page, width: int) -> None:
        """Lay the staging's directories and a library folder.

        Args:
            server: The server.
            config: Its configuration.
            page: The owner's page.
            width: The viewport's.
        """
        self.server = server
        self.config = config
        self.page = page
        page.set_viewport_size({"width": width, "height": 844 if width < 600 else 900})
        self.screen = Screen(page, server.origin, f"quarantine-{width}")
        self.quarantine = config.paths.staging_dir / "_quarantine"
        disk = config.disks[0].path
        config.paths.staging_dir.mkdir(parents=True, exist_ok=True)
        self.folder = disk / config.category("movies").folder_name / "Heat (1995)"
        self.place = disk / KEPT_DIR / _KEPT
        #: The methods and addresses of the writes the page sent to the quarantine.
        self.writes: list[str] = []
        self.errors: list[str] = []
        page.on("request", self._heard)
        page.on("pageerror", lambda error: self.errors.append(str(error)))

    def _heard(self, request: Request) -> None:
        """Keep a write sent to the quarantine.

        Args:
            request: The request.
        """
        if request.method != "GET" and _ADDRESS in request.url:
            self.writes.append(request.method)

    def abandon(self, kind: str, name: str, files: dict[str, int], journeys: list[str] | None = None) -> Path:
        """Stage a medium and abandon it by the server's own route.

        Args:
            kind: ``movie`` or ``tvshow``.
            name: Its folder.
            files: The size of each of its files.
            journeys: The journeys of the folder.

        Returns:
            Its folder in the quarantine.
        """
        staged = self.stage(kind, name, files)
        category = staged.parent.name
        address = f"{self.server.origin}/api/v1/staging/media/{media_id_for(f'{category}/{name}')}"
        copies = self.page.context.request.get(f"{address}/copies")
        assert copies.ok, copies.text()
        answer = self.page.context.request.post(
            f"{address}/discard",
            data={"videos": copies.json()["videos"], "journeys": journeys},
            headers={"Origin": self.server.origin},
        )
        assert answer.ok, answer.text()
        return Path(answer.json()["quarantine_path"])

    def category_of(self, kind: str) -> str:
        """The staging's directory of a kind.

        Args:
            kind: ``movie`` or ``tvshow``.

        Returns:
            Its name.
        """
        entry = next(one for one in self.config.staging_dirs if one.file_type == kind and one.role is None)
        return folder_name(entry)

    def stage(self, kind: str, name: str, files: dict[str, int]) -> Path:
        """Put a medium in the staging.

        Args:
            kind: ``movie`` or ``tvshow``.
            name: Its folder.
            files: The size of each of its files.

        Returns:
            Its folder.
        """
        folder = self.config.paths.staging_dir / self.category_of(kind) / name
        for file, size in files.items():
            _sized(folder / file, size)
        return folder

    def keep_apart(self, files: dict[str, bytes]) -> None:
        """Have the library disk keep what a correction moved out of the film's folder.

        Args:
            files: Each kept file and its bytes.
        """
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / "Heat.mkv").write_bytes(b"x" * 1000)
        self.place.mkdir(parents=True)
        for name, content in files.items():
            (self.place / name).write_bytes(content)
        told = {
            "folder": str(self.folder),
            "title": "Heat (1995)",
            "decision": 1,
            "named": [],
            "at": time.time(),
            "done": True,
        }
        (self.place / RECORD).write_text(json.dumps(told))

    def open(self) -> None:
        """Open « Maintenance » and wait for the quarantine to be read."""
        self.screen.go("/maintenance")
        self.page.locator('[data-part="quarantine"]').wait_for()
        self.page.wait_for_timeout(_SETTLED_MS)

    def entry(self, entry_id: str) -> Locator:
        """The line of one entry.

        Args:
            entry_id: Its name.

        Returns:
            It.
        """
        return self.page.locator(f'[data-part="quarantine/entry"][data-fact="{entry_id}"]')

    def line(self, entry_id: str) -> str:
        """What one line says, on one line.

        Args:
            entry_id: Its entry.

        Returns:
            Its text.
        """
        return " ".join(self.entry(entry_id).inner_text().split())

    def listed(self) -> list[str]:
        """The entries the page lists.

        Returns:
            Their ids.
        """
        return [
            str(one.get_attribute("data-fact")) for one in self.page.locator('[data-part="quarantine/entry"]').all()
        ]

    def gone(self, entry_id: str) -> None:
        """Wait for an entry to leave the page.

        Args:
            entry_id: Its name.
        """
        self.entry(entry_id).wait_for(state="detached")

    def back_button(self) -> Locator:
        """The act that gives the film's folder its files back.

        Returns:
            It.
        """
        return self.page.locator('[data-part="quarantine/return"]')

    def ask_deletion(self, *entry_ids: str) -> Locator:
        """Choose entries and open the confirmation.

        Args:
            *entry_ids: Them.

        Returns:
            The dialog, which names nothing yet deleted.
        """
        for entry_id in entry_ids:
            self.entry(entry_id).click()
        self.page.locator('[data-part="quarantine/delete"]').click()
        dialog = self.page.get_by_role("dialog")
        dialog.get_by_text("Nothing will bring them back.").wait_for()
        self.page.wait_for_timeout(_SETTLED_MS)
        return dialog

    def confirm_deletion(self, dialog: Locator) -> None:
        """Confirm the deletion and wait for its answer.

        Args:
            dialog: The confirmation.
        """
        with self.page.expect_response(lambda one: one.request.method == "DELETE" and _ADDRESS in one.url):
            dialog.get_by_role("button", name="Delete for good").click()

    def ask_return(self) -> Locator:
        """Open the confirmation of a return.

        Returns:
            The dialog.
        """
        self.back_button().click()
        dialog = self.page.get_by_role("dialog")
        dialog.get_by_text("Each takes its place again").wait_for()
        self.page.wait_for_timeout(_SETTLED_MS)
        return dialog

    def confirm_return(self, dialog: Locator) -> None:
        """Confirm the return and wait for its answer.

        Args:
            dialog: The confirmation.
        """
        with self.page.expect_response(lambda one: one.request.method == "POST" and _ADDRESS in one.url):
            dialog.get_by_role("button").filter(has_text="files back").click()

    def card(self, title: str, *, there: bool) -> None:
        """Read whether a medium has its card in « À traiter ».

        Args:
            title: The medium's.
            there: Whether it has.
        """
        other = self.page.context.new_page()
        try:
            other.goto(f"{self.server.origin}/acquisition?tab=todo")
            other.locator('[data-part="tabs"], [role="tab"]').first.wait_for()
            card = other.locator('[data-part="card"]', has_text=title)
            if there:
                card.first.wait_for()
            else:
                other.wait_for_timeout(_SETTLED_MS)
                assert card.count() == 0
        finally:
            other.close()

    def sheet_reads(self) -> None:
        """Read the film's card in the library: its sheet opens, and says nothing of the quarantine."""
        other = self.page.context.new_page()
        try:
            other.goto(f"{self.server.origin}/media/tmdb/949?kind=movie")
            other.get_by_text("Provider synopsis.").first.wait_for()
            assert "quarantine" not in other.locator("body").inner_text().lower()
        finally:
            other.close()


@pytest.fixture
def app_server(test_config: Config, published_client: Path) -> Iterator[AppServer]:
    """The lane's server, its bus streamed as ``web serve`` streams it: a page hears what it did not ask itself.

    Args:
        test_config: The configuration.
        published_client: The served folder.

    Yields:
        The running server.
    """
    config = test_config.model_copy(update={"web": test_config.web.model_copy(update={"cookie_secure": False})})
    library = SeededLibrary()
    token = seed(config, library)
    bus = EventBus()
    publisher = build_redis_publisher(bus, config.web, origin="web")
    assert publisher is not None
    app = build_standalone_v1_app(
        config,
        Settings(_env_file=None),  # type: ignore[call-arg]
        event_bus=bus,
        interface=published_client,
        providers=OfflineProviders(),  # type: ignore[arg-type]
    )
    try:
        with running(app) as origin:
            yield AppServer(origin=origin, owner_session=token, library=library)
    finally:
        publisher.close()


@pytest.fixture
def a_mounted_disk(test_config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """Say the library's first disk is a volume: a temporary directory is none.

    Args:
        test_config: The configuration.
        monkeypatch: The test's monkeypatch.
    """
    disks = {str(disk.path) for disk in test_config.disks}
    for disk in test_config.disks:
        disk.path.mkdir(parents=True, exist_ok=True)
    probed = _fs_probe._is_mount_root
    monkeypatch.setattr(_fs_probe, "_is_mount_root", lambda path: path in disks or probed(path))


@pytest.fixture(params=_WIDTHS)
def world(
    a_mounted_disk: None,
    downloads: Downloads,
    app_server: AppServer,
    test_config: Config,
    signed_in_page: Page,
    request: pytest.FixtureRequest,
) -> Iterator[_World]:
    """A server whose quarantine is played at one width; a script error fails the test.

    Args:
        a_mounted_disk: The library's disk is there.
        downloads: The download client.
        app_server: The server.
        test_config: Its configuration.
        signed_in_page: The owner's page.
        request: The width.

    Yields:
        The world.
    """
    played = _World(app_server, test_config, signed_in_page, request.param)
    yield played
    assert played.errors == []


def _stopped_journey(config: Config, folder: Path) -> None:
    """Leave a journey waiting for a person on a staged folder, as a full library leaves it.

    Args:
        config: The server's configuration.
        folder: The staged folder.
    """

    def held(_tunnel: Tunnel, _medium: Path | None) -> Path | None:
        """Stop the journey where it is."""
        raise RungBlocked(BlockReason.LIBRARY_FULL, {}, "held")

    with closing(AppStore(config.app_db_path)) as store:
        tunnel = Tunnel(id=TunnelId("a"), created_at=900, updated_at=900, info_hash="ab" * 20)
        tunnel.release_name, tunnel.rung, tunnel.staging_path = "Night.Ferry.2019.1080p", Rung.SCRAPE, str(folder)
        store.tunnels.save(tunnel)
        context = TunnelRunContext(
            tunnels=store.tunnels,
            kernels={Rung.SCRAPE: held},
            data_dir=config.paths.data_dir,
            event_bus=EventBus(),
            writer_running=lambda: False,
        )
        run_tunnel(TunnelId("a"), context)


def test_each_line_says_what_the_disk_holds_then_one_goes_and_one_is_given_back(world: _World) -> None:
    """Several origins, one kept; a second tap sends nothing more, and disk, page and card agree after each act."""
    staged = world.stage("movie", _FERRY, {"ferry.mkv": 3 * _MIB})
    _stopped_journey(world.config, staged)
    world.card("Night.Ferry", there=True)
    ferry = world.abandon("movie", _FERRY, {}, journeys=["a"])
    world.card("Night.Ferry", there=False)
    lanterns = world.abandon("tvshow", _LANTERNS, {"s01e01.mkv": 2 * _MIB, "s01e02.mkv": 2 * _MIB})
    orchard = world.abandon("movie", _ORCHARD, {"orchard.mkv": _MIB})
    seeding = world.config.paths.staging_dir.parent / "seeding.mkv"
    os.link(orchard / "orchard.mkv", seeding)
    _sized(world.quarantine / _BY_HAND / "note.txt", 10)
    world.keep_apart({"Heat-poster.jpg": b"mine"})

    world.open()

    assert set(world.listed()) == {ferry.name, lanterns.name, orchard.name, _BY_HAND, _KEPT}
    movies, shows = world.category_of("movie"), world.category_of("tvshow")
    said = {
        ferry.name: ("3.0 MiB, 1 file", f"came from {movies}/{_FERRY}", _files(ferry), {"ferry.mkv": 3 * _MIB}),
        lanterns.name: (
            "4.0 MiB, 2 files",
            f"came from {shows}/{_LANTERNS}",
            _files(lanterns),
            {"s01e01.mkv": 2 * _MIB, "s01e02.mkv": 2 * _MIB},
        ),
        orchard.name: ("1.0 MiB, 1 file", f"came from {movies}/{_ORCHARD}", _files(orchard), {"orchard.mkv": _MIB}),
        _BY_HAND: ("10 B, 1 file", "unknown origin", _files(world.quarantine / _BY_HAND), {"note.txt": 10}),
    }
    for entry_id, (holds, origin, on_disk, laid) in said.items():
        assert on_disk == laid
        line = world.line(entry_id)
        assert holds in line and origin in line, line
    assert all("set aside: " in world.line(one.name) for one in (ferry, lanterns, orchard))
    assert "set aside: " not in world.line(_BY_HAND)
    kept_line = world.line(_KEPT)
    assert "4 B, 1 file" in kept_line, kept_line
    assert f"came from Heat (1995) ({world.folder.parent.name}, {world.config.disks[0].id})" in kept_line, kept_line
    assert world.entry(orchard.name).is_disabled()
    assert "also kept elsewhere" in world.line(orchard.name)
    assert world.back_button().count() == 1
    world.screen.keep("listed", at="Quarantine")

    dialog = world.ask_deletion(ferry.name)
    assert _FERRY in dialog.inner_text() and "3.0 MiB" in dialog.inner_text()
    world.screen.keep("confirm-deletion")
    with world.page.expect_response(lambda one: one.request.method == "DELETE" and _ADDRESS in one.url):
        dialog.get_by_role("button", name="Delete for good").dblclick()
    world.gone(ferry.name)
    world.page.get_by_text(f"“{_FERRY}” deleted from the quarantine").first.wait_for()
    world.screen.keep("deleted")

    assert world.writes == ["DELETE"]
    assert not ferry.exists() and not staged.exists()
    assert _files(lanterns) and seeding.stat().st_size == _MIB
    assert any(
        row["path"] == str(ferry) and str(row["detail"]).startswith("Delete quarantined medium: ")
        for row in list_recent(world.config.app_db_path)
    )
    world.card("Night.Ferry", there=False)

    dialog = world.ask_return()
    world.screen.keep("confirm-return")
    with world.page.expect_response(lambda one: one.request.method == "POST" and _ADDRESS in one.url):
        dialog.get_by_role("button").filter(has_text="files back").dblclick()
    world.gone(_KEPT)
    world.page.get_by_text("1 file of “Heat (1995)” is back in its folder.").first.wait_for()
    world.screen.keep("given-back")

    assert world.writes == ["DELETE", "POST"]
    assert (world.folder / "Heat-poster.jpg").read_bytes() == b"mine"
    assert not world.place.exists()
    assert set(world.listed()) == {lanterns.name, orchard.name, _BY_HAND}
    world.sheet_reads()


def _torrent_takes(world: _World, downloads: Downloads, entry: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Have a torrent with its files in an entry.

    Args:
        world: The world.
        downloads: The client.
        entry: The entry.
        monkeypatch: The test's monkeypatch.
    """
    info_hash = "c3" * 20
    downloads.progress[info_hash] = 1.0

    def held(hashes: object) -> list[TorrentItem]:
        """List the one torrent."""
        return [
            TorrentItem(hash=info_hash, name="x", size_bytes=1, progress=1.0, state="uploading", content_path=entry)
        ]

    monkeypatch.setattr(downloads, "get_by_hashes", held)


def _client_goes_quiet(world: _World, downloads: Downloads, entry: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Have the download client stop answering.

    Args:
        world: The world.
        downloads: The client.
        entry: The entry.
        monkeypatch: The test's monkeypatch.
    """

    def silent() -> set[str]:
        """Answer nothing."""
        raise ConnectionError("no answer")

    monkeypatch.setattr(downloads, "get_all_hashes", silent)


def _linked(world: _World, downloads: Downloads, entry: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Give one of the entry's files a second name elsewhere.

    Args:
        world: The world.
        downloads: The client.
        entry: The entry.
        monkeypatch: The test's monkeypatch.
    """
    os.link(entry / "ferry.mkv", world.config.paths.staging_dir.parent / "seeding.mkv")


def _unreadable(world: _World, downloads: Downloads, entry: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Make a folder of the entry impossible to list.

    Args:
        world: The world.
        downloads: The client.
        entry: The entry.
        monkeypatch: The test's monkeypatch.
    """
    (entry / "extras").chmod(0)


def _changed(world: _World, downloads: Downloads, entry: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Have a file arrive in the entry.

    Args:
        world: The world.
        downloads: The client.
        entry: The entry.
        monkeypatch: The test's monkeypatch.
    """
    (entry / "added.srt").write_text("kept by hand")


def _refuses_removal(world: _World, downloads: Downloads, entry: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the entry's folder refuse the removal of its files.

    Args:
        world: The world.
        downloads: The client.
        entry: The entry.
        monkeypatch: The test's monkeypatch.
    """
    entry.chmod(0o555)


@pytest.mark.parametrize(
    ("happens", "says", "reason"),
    [
        (_torrent_takes, "has files in this folder|has its files in this folder", "torrent_held"),
        (_client_goes_quiet, "does not answer", "client_unreadable"),
        (_linked, "also kept elsewhere", "linked_elsewhere"),
        (_unreadable, "could not be read", "unreadable"),
        (_changed, "has changed since it was shown", "changed"),
        (_refuses_removal, "deletion stopped", "failed"),
    ],
    ids=["torrent", "client quiet", "linked", "unreadable", "changed", "failed"],
)
def test_an_entry_something_keeps_at_the_act_stays_and_says_why(
    world: _World,
    downloads: Downloads,
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
    happens: Callable[[_World, Downloads, Path, pytest.MonkeyPatch], None],
    says: str,
    reason: str,
) -> None:
    """Shown free, then kept: the dialog names the entry and the reason, and every file is still there."""
    ferry = world.abandon("movie", _FERRY, {"ferry.mkv": _MIB, "extras/making-of.mkv": 10})
    world.open()
    shown = world.line(ferry.name)
    assert "1.0 MiB, 2 files" in shown and world.entry(ferry.name).is_enabled(), shown
    dialog = world.ask_deletion(ferry.name)
    request.addfinalizer(lambda: [one.chmod(0o755) for one in (ferry, ferry / "extras") if one.exists()])
    happens(world, downloads, ferry, monkeypatch)

    world.confirm_deletion(dialog)

    said = world.page.get_by_role("dialog")
    said.get_by_text(f"“{_FERRY}” stays in the quarantine").wait_for()
    assert re.search(says, said.inner_text()), said.inner_text()
    world.screen.keep(f"kept-{reason}")
    for one in (ferry, ferry / "extras"):
        one.chmod(0o755)
    # A REMOVAL STOPPED ON THE WAY took what it could: the sentence says so, and the list what is left.
    left = {"ferry.mkv": _MIB} if reason == "failed" else {"ferry.mkv": _MIB, "extras/making-of.mkv": 10}
    assert left.items() <= _files(ferry).items()
    assert reason != "failed" or "extras/making-of.mkv" not in _files(ferry)
    said.get_by_role("button", name="Close").click()
    world.open()
    assert world.listed() == [ferry.name]
    assert (f"{len(_files(ferry))} file" in world.line(ferry.name)) or reason == "unreadable", world.line(ferry.name)


def _folder_goes(world: _World) -> None:
    """Move the film's folder away.

    Args:
        world: The world.
    """
    world.folder.rename(world.folder.with_name("Elsewhere (1995)"))


def _place_changes(world: _World) -> None:
    """Have a file arrive in what is kept.

    Args:
        world: The world.
    """
    (world.place / "Heat-fanart.jpg").write_bytes(b"later")


def _place_goes(world: _World) -> None:
    """Have what is kept leave the disk.

    Args:
        world: The world.
    """
    for one in world.place.iterdir():
        one.unlink()
    world.place.rmdir()


@pytest.mark.parametrize(
    ("happens", "says"),
    [
        (_folder_goes, "no longer in its place"),
        (_place_changes, "changed since"),
        (_place_goes, "Already out of the quarantine"),
    ],
    ids=["folder gone", "changed", "entry gone"],
)
def test_a_return_refused_says_why_and_moves_nothing(
    world: _World, happens: Callable[[_World], None], says: str
) -> None:
    """The disk changed since the page was read: a sentence says it, and the list is read again."""
    world.keep_apart({"Heat-poster.jpg": b"mine"})
    world.open()
    dialog = world.ask_return()
    happens(world)
    before = _files(world.config.disks[0].path)

    world.confirm_return(dialog)

    world.page.get_by_text(re.compile(says)).first.wait_for()
    world.screen.keep(f"return-{happens.__name__.strip('_')}")
    assert _files(world.config.disks[0].path) == before
    if happens is _place_goes:
        world.gone(_KEPT)
    else:
        assert world.line(_KEPT).count("Heat (1995)") >= 1
    world.sheet_reads()


def test_a_place_already_taken_is_exchanged_and_the_page_says_what_is_still_kept(world: _World) -> None:
    """A file of the person's bears the name: it is kept in the other's stead, and the entry stays listed."""
    world.keep_apart({"Heat-poster.jpg": b"mine"})
    (world.folder / "Heat-poster.jpg").write_bytes(b"theirs!")
    world.open()
    assert "4 B, 1 file" in world.line(_KEPT)

    world.confirm_return(world.ask_return())

    world.page.get_by_text("1 file of “Heat (1995)” is back in its folder.").first.wait_for()
    assert (world.folder / "Heat-poster.jpg").read_bytes() == b"mine"
    assert (world.place / "Heat-poster.jpg").read_bytes() == b"theirs!"
    world.entry(_KEPT).filter(has_text="7 B, 1 file").wait_for()
    world.screen.keep("place-taken")


def test_an_entry_gone_from_the_disk_since_it_was_read_is_said_gone(world: _World) -> None:
    """Nothing to delete: a sentence says it, and the line leaves."""
    ferry = world.abandon("movie", _FERRY, {"ferry.mkv": _MIB})
    world.open()
    dialog = world.ask_deletion(ferry.name)
    (ferry / "ferry.mkv").unlink()
    ferry.rmdir()

    world.confirm_deletion(dialog)

    world.page.get_by_text(f"“{_FERRY}” was no longer in the quarantine").first.wait_for()
    world.page.get_by_text("The quarantine is empty").wait_for()
    world.screen.keep("already-gone")


def test_what_waits_behind_a_run_is_said_waiting_then_taken_back(world: _World) -> None:
    """« En file »: the line says its act waits and cannot be asked twice; taken back, nothing moved."""
    ferry = world.abandon("movie", _FERRY, {"ferry.mkv": _MIB})
    world.keep_apart({"Heat-poster.jpg": b"mine"})
    world.open()
    with closing(AppStore(world.config.app_db_path)) as store:
        batch = RunRequest.ask(RunKind.PIPELINE, RunTrigger.WEB, RunOptions(), AccountId("account-1"), 1000.0)
        batch.admit(os.getpid(), time.time())
        store.runs.insert(batch)

        world.confirm_deletion(world.ask_deletion(ferry.name))
        world.confirm_return(world.ask_return())

        queued = world.page.locator('[data-part="quarantine/queued"]')
        queued.nth(1).wait_for()
        assert world.entry(ferry.name).is_disabled() and world.entry(_KEPT).is_disabled()
        assert world.back_button().count() == 0
        acts = world.page.locator('[data-part="queued-acts/act"][data-act-state="queued"]')
        assert acts.count() == 2
        world.screen.keep("queued", at="Quarantine")
        for left in (1, 0):
            world.page.wait_for_timeout(_SETTLED_MS)
            acts.first.locator("[data-queued-act-cancel]").click()
            try:
                world.page.wait_for_function(
                    """(left) => document.querySelectorAll('[data-part="quarantine/queued"]').length === left""",
                    arg=left,
                )
            except Exception:
                print("WRITES", world.writes, "BODY", world.page.locator("body").inner_text())
                raise
        batch.settle(Settlement.SUCCESS, time.time())
        store.runs.save(batch)

    assert _files(ferry) == {"ferry.mkv": _MIB}
    assert (world.place / "Heat-poster.jpg").read_bytes() == b"mine"
    assert not (world.folder / "Heat-poster.jpg").exists()
    world.open()
    assert set(world.listed()) == {ferry.name, _KEPT}
    assert world.entry(ferry.name).is_enabled() and world.back_button().count() == 1
    world.screen.keep("taken-back", at="Quarantine")
    world.sheet_reads()


def test_a_quarantine_that_cannot_be_read_any_more_refuses_the_whole_deletion(world: _World) -> None:
    """The staging left since the page was read: a sentence says so, nothing is said gone, nothing moved."""
    ferry = world.abandon("movie", _FERRY, {"ferry.mkv": _MIB})
    world.open()
    dialog = world.ask_deletion(ferry.name)
    staging = world.config.paths.staging_dir
    away = staging.with_name("staging-away")
    staging.rename(away)

    world.confirm_deletion(dialog)

    world.page.get_by_text("The quarantine could not be read").first.wait_for()
    world.screen.keep("unread")
    assert _files(away / ferry.relative_to(staging)) == {"ferry.mkv": _MIB}


def test_what_names_no_folder_offers_no_return_and_a_disk_away_is_said(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A record that cannot be read is shown without « give back »; its disk away, the list says it is not whole."""
    world.abandon("movie", _FERRY, {"ferry.mkv": _MIB})
    world.keep_apart({"Heat-poster.jpg": b"mine"})
    (world.place / RECORD).write_text("cut sho")
    world.open()

    assert "unknown origin" in world.line(_KEPT) and world.back_button().count() == 0

    monkeypatch.setattr(_fs_probe, "_is_mount_root", lambda path: False)
    world.open()
    away = world.page.locator('[data-part="quarantine/away"]')
    away.wait_for()
    assert world.config.disks[0].id in away.inner_text()
    assert _KEPT not in world.listed()
    world.screen.keep("disk-away", at="Quarantine")
