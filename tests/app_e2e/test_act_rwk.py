"""RWK played whole at a phone's width: from the switch to the end of a take's seeding, by hand and by itself.

The taps are made on the built application over the real v1 server; the requests they queue are admitted by the real
supervisor and run by the real worker body, in this process, over a stand-in tracker and torrent client (those of
``tests/unit/app/trackers/test_ratio_pass.py``). THE CLOCK IS MOVED BY THE TEST: the take is made a day ago, and the
client then says how long the torrent has seeded. Every title is invented.
"""

from __future__ import annotations

import dataclasses
import os
import time
from collections.abc import Collection, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Final

import json5
import pytest

from personalscraper import cli_helpers
from personalscraper.acquire.store import build_acquire_store
from personalscraper.api.torrent._base import TorrentItem
from personalscraper.app import torrent_session
from personalscraper.app.jobs import seed_sweep
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor import ratio_execution, worker
from personalscraper.app.supervisor.model import AcquisitionJob, JobKind, RunTrigger
from personalscraper.app.trackers.ratio_pass import RatioDeps
from personalscraper.app.trackers.ratio_rules import Titles
from personalscraper.conf.loader import load_config, resolve_config_path
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.subscribers.redis_stream import build_redis_publisher
from tests.app_e2e.maintenance_world import Play, play, redis_url, signed_in_page_of_the_play
from tests.unit.app.trackers.test_ratio_pass import Client, Listing, release

if TYPE_CHECKING:
    from playwright.sync_api import Page

pytestmark = [pytest.mark.app_e2e, pytest.mark.real_redis]

__all__ = ["play", "redis_url", "signed_in_page_of_the_play"]

_HOUR: Final = 3600
_GIB: Final = 1024**3
_EXAMPLE_TRACKERS: Final = Path(__file__).resolve().parents[2] / "config.example" / "tracker.json5"
_READ_MS: Final = 1_000
_TITLE: Final = "Invented.Lantern.7.1080p"
_SCREEN: Final = '[data-part="screen"]'


@pytest.fixture(name="config_files")
def rwk_config_files(tmp_path: Path) -> Mapping[str, object]:
    """RWK off with its folder and its room set, and one tracker whose seeding rule is written: 48 hours."""
    tracker = json5.loads(_EXAMPLE_TRACKERS.read_text(encoding="utf-8"))["tracker"]
    tracker["providers"]["v3x"] = {
        "enabled": True,
        "cross_seed": False,
        "accepts_uploads": False,
        "economy": {"target_ratio": 2.0, "min_ratio": 1.0, "seed_time_only": True, "min_seed_time": "48h"},
    }
    rwk = {"disk_ceiling_gb": 100, "free_space_floor_gb": 1, "download_dir": str(tmp_path / "play" / "rwk")}
    return {
        "tracker.json5": {"tracker": tracker},
        "watch_seed.json5": {"cross_seed": {"enabled": False}, "rwk": rwk, "watch": {"enabled": False}},
    }


class SharedClient(Client):
    """The stand-in client, answering what the server and the sweep read of it too."""

    def __init__(self) -> None:
        """Hold nothing."""
        super().__init__()

    def get_all_hashes(self) -> set[str]:
        """List every hash."""
        return {item.hash for item in self.items}

    def get_by_hashes(self, hashes: Collection[str]) -> list[TorrentItem]:
        """Answer the torrents held among some hashes."""
        return [item for item in self.items if item.hash in {one.lower() for one in hashes}]

    def get_completed(self) -> list[TorrentItem]:
        """List what is complete."""
        return [item for item in self.items if item.progress >= 1]

    def seeded(self, hours: int) -> None:
        """Say every torrent has seeded that long."""
        self.items = [dataclasses.replace(item, seeding_time_s=hours * _HOUR, ratio=0.4) for item in self.items]


class InProcessWorker:
    """The supervisor's launcher, its worker run in this process so that it meets the stand-ins."""

    def __init__(self, play: Play) -> None:
        """Hold the play."""
        self.play = play
        self.codes: dict[int, int] = {}
        self.uids: list[str] = []

    def start(self, uid: str) -> int:
        """Run the request's worker to its end."""
        # Read as a worker process reads it: as the files say it now, a switch just saved included.
        config = load_config(resolve_config_path())
        store = AppStore(config.app_db_path)
        try:
            code = worker.run_request(uid, config=config, settings=Settings(_env_file=None), store=store)  # type: ignore[arg-type,call-arg]
        finally:
            store.close()
        pid = os.getpid()
        self.codes[len(self.uids)] = code
        self.uids.append(uid)
        return pid

    def exit_code(self, pid: int) -> int | None:
        """The last worker's code."""
        return self.codes.get(len(self.uids) - 1)

    def reap(self, keep: Collection[int]) -> None:
        """Forget nothing."""


@dataclasses.dataclass
class Engine:
    """What the worker meets in place of the machine.

    Attributes:
        client: The torrent client.
        tracker: The tracker.
        now: The clock RWK takes by.
    """

    client: SharedClient
    tracker: Listing
    now: float


@pytest.fixture
def engine(play: Play, monkeypatch: pytest.MonkeyPatch) -> Engine:
    """Put the stand-ins in the worker's hands and the server's, and the clock a day back."""
    (Path(str(play.library.disk)).parent / "rwk").mkdir()
    client = SharedClient()
    found = Engine(client=client, tracker=Listing([release(7, size=_GIB)]), now=time.time() - 24 * _HOUR)
    monkeypatch.setenv("V3X_API_KEY", "an-invented-key")
    monkeypatch.setattr(torrent_session, "build_active_torrent_client", lambda _config: client)
    play.supervisor._launcher = InProcessWorker(play)  # noqa: SLF001 — the launcher is the supervisor's one port

    @contextmanager
    def boundary(*_: object, **__: object) -> Iterator[Any]:
        """Open the engine's context over the stand-ins."""
        yield SimpleNamespace(event_bus=EventBus(), acquire=None, torrent_client=client)

    monkeypatch.setattr(cli_helpers, "per_step_boundary", boundary)
    store = build_acquire_store(play.library.config.acquire)

    def deps(config: Any, _acquire: object, _client: object, bus: EventBus, switches: Any) -> RatioDeps:
        """Give a pass the stand-ins and the test's clock."""
        from personalscraper.acquire.events import RatioPassChanged  # noqa: PLC0415

        return RatioDeps(
            config=switches,
            store=store,
            client=client,
            trackers={"v3x": found.tracker},
            transports={},
            library=lambda: Titles.of(()),
            publish=lambda run_uid: bus.emit(RatioPassChanged(run_uid=run_uid)),
            clock=lambda: found.now,
            free_bytes=lambda _folder: 500 * _GIB,
            sleep=lambda _seconds: None,
        )

    monkeypatch.setattr(ratio_execution, "ratio_deps", deps)
    return found


def _plain(text: str) -> str:
    """One line of what a screen says."""
    return " ".join(text.split())


def _until(page: Page, play: Play, *texts: str, gone: tuple[str, ...] = ()) -> str:
    """Tick the supervisor until the page says some texts, and none of the others; answer what it says."""
    until = time.monotonic() + 30
    said = ""
    while time.monotonic() < until:
        play.supervisor.tick_admission()
        said = _plain(page.locator("body").inner_text())
        if all(one in said for one in texts) and not any(one in said for one in gone):
            return said
        page.wait_for_timeout(150)
    raise AssertionError(f"never said {texts} without {gone}:\n{said}")


def _keep(page: Page, step: str) -> None:
    """Keep a picture where ``APP_E2E_SCREENS`` names a folder."""
    folder = os.environ.get("APP_E2E_SCREENS")
    if folder:
        page.wait_for_timeout(600)
        page.screenshot(path=f"{folder}/rwk-{step}.png", full_page=True)


def _sweep(play: Play, engine: Engine) -> None:
    """Run the obligations' sweep, the real job, over the stand-in client."""
    config = play.library.config
    store = build_acquire_store(config.acquire)
    bus = EventBus()
    publisher = build_redis_publisher(bus, config.web, origin="supervisor")
    assert publisher is not None

    @contextmanager
    def boundary(*_: object, **__: object) -> Iterator[Any]:
        """Open the engine's context over the stand-ins."""
        yield SimpleNamespace(event_bus=bus, acquire=SimpleNamespace(store=store), torrent_client=engine.client)

    try:
        result = seed_sweep.run(
            config,
            Settings(_env_file=None),  # type: ignore[call-arg]
            event_bus=bus,
            row=None,
            step_boundary=boundary,  # type: ignore[arg-type]
            poll=lambda *_: {},
            probe=lambda *_: None,
        )
    finally:
        publisher.close()
        store.close()
    assert result.code == 0, result


@pytest.mark.parametrize("mode", ["trial", "on"])
def test_a_take_from_the_switch_to_the_end_of_its_seeding(
    play: Play, engine: Engine, signed_in_page_of_the_play: Page, mode: str
) -> None:
    """Off, then one tracker on, a take, a day of seeding, then the full 48 hours.

    On trial the take is made by hand from what a search named; in automatic mode the scheduled pass takes by itself.
    """
    page = signed_in_page_of_the_play
    page.goto(f"{play.server.origin}/trackers?list=rwk")
    _until(page, play, "RWK is off: it looks for nothing")
    _keep(page, "0-off")

    page.locator(f'[data-rwk-mode="{mode}"]').click()
    page.wait_for_timeout(_READ_MS)
    switched = "Switch to trial" if mode == "trial" else "Switch to automatic"
    page.locator('[data-part="dialog"]').get_by_role("button", name=switched).click()
    _until(page, play, "RWK is on trial" if mode == "trial" else "RWK is automatic")
    page.locator('[data-rwk-tracker="v3x"]').first.click()
    _until(page, play, "RWK now takes V3X in.")
    if mode == "trial":
        page.wait_for_timeout(_READ_MS)
        page.locator("[data-rwk-search]").first.click()
        _until(page, play, _TITLE, "Not grabbed: on trial, RWK takes nothing by itself", "9.37 bonus points a day")
        _keep(page, "1-searched")
        assert engine.client.added == []
        page.locator("[data-rwk-take]").first.click()
        page.wait_for_timeout(_READ_MS)
        page.locator('[data-part="dialog"]').get_by_role("button", name="Take").click()
    else:
        # THE SCHEDULED PASS, asked as the scheduler asks it: nobody taps.
        play.services.runs.ask_acquisition(
            play.services.credentials.system_actor(), AcquisitionJob(JobKind.RATIO), trigger=RunTrigger.SCHEDULE
        )
    said = _until(page, play, "Space used 1.0 GiB", "1 still owes seeding", "Kept by RWK for the ratio", "Grabbed")
    assert ("asked by hand" if mode == "trial" else "scheduled") in said, said
    assert [one["hash"] for one in engine.client.added] == [f"{7:040x}"]
    _keep(page, f"2-taken-{mode}")

    engine.client.seeded(24)
    _sweep(play, engine)
    page.reload()
    _until(page, play, "1 still owes seeding", "Obligation in progress", "Seeding time will be reached on")
    _keep(page, "3-halfway")
    page.goto(f"{play.server.origin}/trackers?list=trackers")
    _until(page, play, "V3X")
    page.goto(f"{play.server.origin}/trackers?list=torrents")
    # THE TORRENTS TAB LEAVES IT OUT: RWK's torrents are read on RWK's own tab.
    assert _TITLE not in _until(page, play, "Nothing in progress on any tracker")

    engine.client.seeded(49)
    _sweep(play, engine)
    page.goto(f"{play.server.origin}/trackers?list=rwk")
    _until(page, play, "no seeding owed any more", "Obligation fulfilled")
    _keep(page, "4-met")
    # MET, AND KEPT: nothing removes a torrent RWK keeps, and no acquisition nor library knows it.
    assert [item.hash for item in engine.client.items] == [f"{7:040x}"]
    assert play.library.read("SELECT count(*) FROM media_item") == [(0,)]
    for address, empty in (("/acquisition?tab=now", "Nothing in progress"), ("/acquisition?tab=follows", "No follows")):
        page.goto(play.server.origin + address)
        assert _TITLE not in _until(page, play, empty)
