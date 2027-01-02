"""What the acts that search and take stand on: the worker run for what a tap queued, over invented releases.

No supervisor runs in this lane, so the play admits each queued request, runs the supervisor worker's own body on it
and settles it, telling each on the stream. The engine under that body is the one of
``tests/integration/acquire/test_check_now.py``: the real detection, search and grab over the server's stores, the
catalogue, the tracker and the torrent client faked. Every title and hash is invented.
"""

from __future__ import annotations

import os
import sqlite3
import time
from collections.abc import Iterator, Sequence
from contextlib import closing, contextmanager
from dataclasses import replace
from types import SimpleNamespace
from typing import Any, Final
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.acquire.cost_limits import NO_COST_LIMITS, CostLimits
from personalscraper.acquire.detect import DetectService
from personalscraper.acquire.store import build_acquire_store
from personalscraper.api.metadata._base import MediaDetails
from personalscraper.api.torrent._base import TorrentItem, TorrentSource
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.app import torrent_session
from personalscraper.app.composition import build_ownership_checker
from personalscraper.app.supervisor.events import RunAdmitted, RunProgressed, RunSettled
from personalscraper.app.supervisor.model import Lane, Settlement
from personalscraper.app.supervisor.worker import acquisition_body
from personalscraper.conf.models.acquire import AcquireConfig, CadenceConfig
from personalscraper.conf.models.api_config import TorrentClientEntry, TrackerConfig
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.units import ByteSize
from tests._torrent_payloads import payload
from tests.app_e2e import conftest as lane
from tests.app_e2e.several_world import Downloads, Several
from tests.integration.acquire import test_check_now as check_now

#: The film the acts ask for.
FILM_ID: Final = 910_001
FILM: Final = "Paper Lanterns"
FILM_YEAR: Final = 2024


class Client(Downloads):
    """The download client, which also lists itself whole and removes what is asked of it."""

    def __init__(self) -> None:
        """Hold nothing."""
        super().__init__()
        self.deleted: list[tuple[str, bool]] = []

    def every_torrent(self) -> list[TorrentItem]:
        """List every torrent."""
        return [self._item(one) for one in self.progress]

    def delete(self, hash: str, *, delete_files: bool = False) -> None:
        """Let a torrent go, as the client does."""
        self.deleted.append((hash.lower(), delete_files))
        del self.progress[hash.lower()]


@pytest.fixture
def client(test_config: Config, monkeypatch: pytest.MonkeyPatch) -> Client:
    """Give the server a download client this test holds, and a provider that knows the film.

    Args:
        test_config: The configuration the server is built on.
        monkeypatch: Pytest's monkeypatch fixture.

    Returns:
        The client.
    """
    held = Client()
    monkeypatch.setattr(test_config.torrent, "active", "qbittorrent")
    monkeypatch.setitem(test_config.torrent.clients, "qbittorrent", TorrentClientEntry())
    monkeypatch.setattr(torrent_session, "build_active_torrent_client", lambda _config: held)
    empty = lane.OfflineProviders.__init__

    def knowing(self: lane.OfflineProviders) -> None:
        """Build the lane's providers, and teach them the film."""
        empty(self)
        self._clients["tmdb"].movies[str(FILM_ID)] = MediaDetails(
            provider="tmdb",
            provider_id=str(FILM_ID),
            title=FILM,
            year=FILM_YEAR,
            overview="Invented.",
            external_ids={},
        )

    monkeypatch.setattr(lane.OfflineProviders, "__init__", knowing)
    return held


def film_release(*, size_gb: float, freeleech: bool | None, key: str = "film") -> TrackerResult:
    """One release of the film, as a tracker client builds it.

    Args:
        size_gb: Its size, in decimal gigabytes.
        freeleech: What the tracker states; ``None`` when it does not say.
        key: What tells it apart.

    Returns:
        The release.
    """
    name = FILM.replace(" ", ".")
    return TrackerResult(
        provider="c411",
        tracker_id=key,
        title=f"{name}.{FILM_YEAR}.MULTi.1080p.WEB.x264-DEMO",
        size=ByteSize(int(size_gb * 1_000_000_000)),
        seeders=20,
        leechers=0,
        resolution="1080p",
        language="MULTI",
        info_hash=payload(f"hash-{key}").info_hash,
        download_url=f"https://c411.test/torrent/{key}",
        is_freeleech=freeleech is True,
        freeleech_stated=freeleech is not None,
    )


def _resolved(result: Any, *_: object, **__: object) -> TorrentSource:
    """Fetch a release's torrent file."""
    return payload(f"hash-{result.tracker_id}")


def work(
    play: Several,
    releases: Sequence[TrackerResult] = (),
    *,
    limits: CostLimits = NO_COST_LIMITS,
) -> list[int]:
    """Run every queued acquisition request as the supervisor and its worker do.

    Args:
        play: The stores and the stream.
        releases: What the tracker offers.
        limits: The cost limits of the configuration.

    Returns:
        Each request's exit code.
    """

    @contextmanager
    def opener(config: Config, _settings: Any, _job: Any) -> Iterator[Any]:
        """Open the integration test's engine over the server's stores."""
        with closing(build_acquire_store(config.acquire)) as store:
            world = check_now._World(store=store, db=config.acquire.db_path)  # type: ignore[arg-type]  # noqa: SLF001
            world.releases, world.limits = list(releases), limits
            world.now = int(time.time())
            with (
                patch.object(check_now, "EventBus", lambda: play.bus),
                patch("personalscraper.acquire.detect.poll_catalog", return_value=[]),
                patch("personalscraper.acquire._resolve_walk.resolve_source", side_effect=_resolved),
            ):
                engine = world.engine()
                detect = DetectService(
                    store=store,
                    ownership=build_ownership_checker(config),
                    registry=MagicMock(),
                    event_bus=play.bus,
                    config=SimpleNamespace(  # type: ignore[arg-type]
                        acquire=AcquireConfig(cadence=CadenceConfig()), tracker=TrackerConfig()
                    ),
                )

                def progressed(uid: Any) -> None:
                    """Say the figures moved."""
                    play.tell(RunProgressed(uid=uid, kind=request.kind))

                yield replace(engine, detect=detect, progressed=progressed)

    codes = []
    with play.app() as app:
        # THE TAP'S ASK IS ON ITS WAY: the play waits for the request it queues.
        until = time.monotonic() + 10
        while not app.runs.queued(Lane.ACQUISITION) and time.monotonic() < until:
            time.sleep(0.05)
        queued = app.runs.queued(Lane.ACQUISITION)
        assert queued, "nothing was queued"
        for request in queued:
            request.admit(os.getpid(), time.time())
            app.runs.save(request)
            play.tell(RunAdmitted(uid=request.uid, kind=request.kind))
            code = acquisition_body(opener)(play.config, Settings(_env_file=None), request)  # type: ignore[call-arg]
            # WHAT WAS TAKEN IS IN THE CLIENT, part way down.
            for row in wanted(play):
                if row["status"] == "grabbed" and row["grabbed_hash"]:
                    play.downloads.progress.setdefault(row["grabbed_hash"].lower(), 0.4)
            ended = app.runs.get(request.uid)
            assert ended is not None
            settlement = Settlement.SUCCESS if code == 0 else Settlement.ERROR
            ended.settle(settlement, time.time())
            app.runs.save(ended)
            play.tell(RunSettled(uid=ended.uid, kind=ended.kind, settlement=settlement))
            codes.append(code)
    return codes


def wanted(play: Several) -> list[dict[str, Any]]:
    """Every request the store holds, as rows.

    Args:
        play: The stores.

    Returns:
        Them, oldest first.
    """
    with closing(sqlite3.connect(play.config.acquire.db_path)) as conn:  # type: ignore[arg-type]
        conn.row_factory = sqlite3.Row
        return [dict(row) for row in conn.execute("SELECT * FROM wanted ORDER BY id")]
