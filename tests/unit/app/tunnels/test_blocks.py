"""Unit tests for the classified blocks of a tunnel (K4b P9, DESIGN § 2.5, BK1).

A rung that cannot pass for an external cause blocks its tunnel on that cause, ``resumes`` auto, the
block's details naming what it waits on: an ingest deferral (the ratio under the tracker's own
threshold, else the global one — O-15 A; the content's volume absent; the staging full), a dispatch
with no disk to file on (``library_full``), a client or provider that does not answer. The engine's
steps are faked at their module, as in ``test_kernels.py``; the ratio threshold is read by the real
``ingest_one``.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
import transmission_rpc

from personalscraper.api.metadata.registry._events import ProviderExhaustedEvent
from personalscraper.api.metadata.registry._types import AttemptOutcome
from personalscraper.api.torrent._errors import TorrentUnreachableError
from personalscraper.api.torrent.transmission import TransmissionClient
from personalscraper.app.store.store import AppStore
from personalscraper.app.tunnels.blocks import RungBlocked, ratio_threshold, volume_of
from personalscraper.app.tunnels.events import TunnelBlocked
from personalscraper.app.tunnels.kernels import EngineKernels, RungRefused
from personalscraper.app.tunnels.model import BlockReason, Resumes, Rung, Tunnel, TunnelId, TunnelState
from personalscraper.app.tunnels.steps import TunnelRunContext, TunnelRunOutcome, run_tunnel
from personalscraper.conf.models.api_config import TrackerEconomyConfig
from personalscraper.conf.models.config import Config
from personalscraper.conf.sandbox_guard import SandboxGuardError
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.dispatch._types import DispatchResult
from personalscraper.ingest.outcome import DeferralReason, IngestOutcome, OutcomeKind
from personalscraper.scraper.scraper import ScrapeResult
from personalscraper.verify.verifier import VerifyResult
from tests._destruction_journal import RecordingJournal
from tests.fixtures.config import CANONICAL_STAGING_DIRS

#: The tunnel's own torrent.
_HASH = "a" * 40

#: The tracker the torrent came from, as its tag names it.
_TRACKER = "c411"


def _config(
    tmp_path: Path, *, global_min: float = 0.5, tracker_min: float | None = 2.0, economy_sets_min: bool = True
) -> Config:
    """A config whose staging is under ``tmp_path``, with a global ratio floor and a tracker's own.

    Args:
        tmp_path: The test's directory.
        global_min: ``ingest.min_ratio``.
        tracker_min: The tracker's ``economy.min_ratio``; ``None`` declares no economy.
        economy_sets_min: Whether the tracker's economy sets ``min_ratio``; ``False`` leaves it to
            the schema's default.

    Returns:
        The config.
    """
    tracker: dict[str, Any] = {"enabled": True}
    if tracker_min is not None:
        tracker["economy"] = {"target_ratio": max(tracker_min, 1.0), "min_ratio": tracker_min, "min_seed_time": "72h"}
        if not economy_sets_min:
            del tracker["economy"]["min_ratio"]
    return Config.model_validate(
        {
            "paths": {
                "torrent_complete_dir": str(tmp_path / "torrents"),
                "staging_dir": str(tmp_path / "staging"),
                "data_dir": str(tmp_path / ".data"),
            },
            "disks": [{"id": "disk_a", "path": str(tmp_path / "disk_a"), "categories": ["movies"]}],
            "staging_dirs": [s.model_dump() for s in CANONICAL_STAGING_DIRS],
            "ingest": {"min_ratio": global_min},
            "tracker": {"providers": {_TRACKER: tracker}},
        }
    )


@pytest.fixture
def config(tmp_path: Path) -> Config:
    """The default config: a global floor of 0.5, the tracker's own of 2.0.

    Args:
        tmp_path: The test's directory.

    Returns:
        The config, its data directory created.
    """
    cfg = _config(tmp_path)
    cfg.paths.data_dir.mkdir(parents=True)
    return cfg


def _kernels(
    config: Config, client: object | None = None, *, mounted: bool = True, event_bus: EventBus | None = None
) -> EngineKernels:
    """The engine's kernels over *config*, a mock registry and a fake mount probe.

    Args:
        config: The test's config.
        client: The torrent client, if any.
        mounted: What the mount probe answers for every volume.
        event_bus: The bus; a fresh one when ``None``.

    Returns:
        The kernels.
    """
    return EngineKernels(
        config=config,
        settings=Settings(),
        event_bus=event_bus if event_bus is not None else EventBus(),
        registry=MagicMock(),
        torrent_client=client,  # type: ignore[arg-type]  # a fake listing completed torrents
        acquire=None,
        mounted=lambda volume: mounted,
        destruction=RecordingJournal(),  # the scrape requires a destructive journal (R-5)
    )


def _tunnel() -> Tunnel:
    """A tunnel on its own release.

    Returns:
        The tunnel.
    """
    return Tunnel(id=TunnelId("tunnel-1"), created_at=900, updated_at=900, info_hash=_HASH)


def _client(*, ratio: float = 1.0, tags: tuple[str, ...] = (_TRACKER,)) -> MagicMock:
    """A torrent client whose one completed torrent is the tunnel's.

    Args:
        ratio: Its live ratio.
        tags: Its tags.

    Returns:
        The client.
    """
    client = MagicMock()
    client.get_completed.return_value = [
        SimpleNamespace(hash=_HASH, name="release-aaaa", category=None, tags=list(tags), ratio=ratio)
    ]
    return client


def _deferred(monkeypatch: pytest.MonkeyPatch, outcome: IngestOutcome) -> None:
    """Make the ingest kernel's step return *outcome*.

    Args:
        monkeypatch: The test's monkeypatch.
        outcome: What ``ingest_one`` returns.
    """
    monkeypatch.setattr("personalscraper.ingest.ingest.ingest_one", lambda torrent, ctx: outcome)


def _block(call: Any) -> RungBlocked:
    """Run a kernel call that must block, and hand back its block.

    Args:
        call: The call, no argument.

    Returns:
        The block it raised.
    """
    with pytest.raises(RungBlocked) as raised:
        call()
    return raised.value


# ---------------------------------------------------------------------------
# the ratio threshold (O-15 A)
# ---------------------------------------------------------------------------


def test_the_trackers_own_threshold_is_read_before_the_global_one(config: Config) -> None:
    """A torrent tagged with a tracker that declares an economy waits on that tracker's floor."""
    economy = TrackerEconomyConfig.model_validate({"target_ratio": 2.0, "min_ratio": 2.0, "min_seed_time": "72h"})

    assert ratio_threshold([_TRACKER], {_TRACKER: economy}, 0.5) == (_TRACKER, 2.0)


def test_a_torrent_of_no_tracker_with_an_economy_waits_on_the_global_threshold() -> None:
    """No tag names a tracker with an economy: the global ``ingest.min_ratio`` holds."""
    economy = TrackerEconomyConfig.model_validate({"target_ratio": 2.0, "min_ratio": 2.0, "min_seed_time": "72h"})

    assert ratio_threshold(["manual"], {_TRACKER: economy}, 0.5) == (None, 0.5)


def test_a_sandbox_ingest_creates_no_folder_outside_its_marked_roots(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A sandbox whose staging is a missing folder it never marked (prod's volume) creates nothing there."""
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "staging")

    with pytest.raises(SandboxGuardError):
        _kernels(config, _client()).ingest(_tunnel(), None)

    assert not config.paths.staging_dir.exists()


def test_the_ingest_defers_on_the_trackers_own_threshold(config: Config) -> None:
    """Ratio 1.0, the global floor 0.5, the tracker's 2.0: the real ingest defers, on the tracker's floor."""
    block = _block(lambda: _kernels(config, _client(ratio=1.0)).ingest(_tunnel(), None))

    assert block.reason is BlockReason.RATIO_BELOW_THRESHOLD
    assert block.details == {"tracker": _TRACKER, "threshold": 2.0, "ratio": 1.0}


def test_the_ingest_defers_on_the_global_threshold_for_a_tracker_with_no_economy(tmp_path: Path) -> None:
    """The tracker declares no economy: the real ingest defers on ``ingest.min_ratio``, no tracker named."""
    config = _config(tmp_path, global_min=0.5, tracker_min=None)
    config.paths.data_dir.mkdir(parents=True)

    block = _block(lambda: _kernels(config, _client(ratio=0.2)).ingest(_tunnel(), None))

    assert block.reason is BlockReason.RATIO_BELOW_THRESHOLD
    assert block.details == {"tracker": None, "threshold": 0.5, "ratio": 0.2}


def test_the_trackers_own_threshold_wins_below_the_global_one_too() -> None:
    """The tracker sets 0.3 under a global 1.0: its own floor holds, not the higher of the two."""
    economy = TrackerEconomyConfig.model_validate({"target_ratio": 1.0, "min_ratio": 0.3, "min_seed_time": "72h"})

    assert ratio_threshold([_TRACKER], {_TRACKER: economy}, 1.0) == (_TRACKER, 0.3)


def test_the_ingest_waits_on_the_trackers_floor_under_the_global_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ratio 0.5, the tracker's floor 0.3, the global 1.0: the ingest runs on 0.3, so it is not deferred."""
    config = _config(tmp_path, global_min=1.0, tracker_min=0.3)
    config.paths.data_dir.mkdir(parents=True)
    staged = tmp_path / "staging" / "release-aaaa"
    floors: list[float | None] = []

    def _ingest_one(torrent: object, ctx: Any) -> IngestOutcome:
        floors.append(ctx.min_ratio)
        return IngestOutcome(OutcomeKind.TRANSFERRED, dest=staged)

    monkeypatch.setattr("personalscraper.ingest.ingest.ingest_one", _ingest_one)

    assert _kernels(config, _client(ratio=0.5)).ingest(_tunnel(), None) == staged
    assert floors == [0.3]


def test_a_tracker_economy_with_no_min_ratio_of_its_own_waits_on_the_global_threshold() -> None:
    """The economy leaves ``min_ratio`` to the schema's default: not the tracker's own, the global holds."""
    economy = TrackerEconomyConfig.model_validate({"target_ratio": 2.0, "min_seed_time": "72h"})

    assert ratio_threshold([_TRACKER], {_TRACKER: economy}, 0.0) == (_TRACKER, 0.0)


def test_no_deferral_when_the_tracker_sets_no_min_ratio_and_the_global_floor_is_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The tracker's economy sets no ``min_ratio``, ``ingest.min_ratio`` is 0: the ingest is not deferred."""
    config = _config(tmp_path, global_min=0.0, tracker_min=2.0, economy_sets_min=False)
    config.paths.data_dir.mkdir(parents=True)
    floors: list[float | None] = []

    def _ingest_one(torrent: object, ctx: Any) -> IngestOutcome:
        floors.append(ctx.min_ratio)
        return IngestOutcome(OutcomeKind.TRANSFERRED, dest=tmp_path / "staging" / "release-aaaa")

    monkeypatch.setattr("personalscraper.ingest.ingest.ingest_one", _ingest_one)

    dest = _kernels(config, _client(ratio=0.2)).ingest(_tunnel(), None)

    assert floors == [0.0]
    assert dest == tmp_path / "staging" / "release-aaaa"


# ---------------------------------------------------------------------------
# each deferral → its block
# ---------------------------------------------------------------------------


def test_a_ratio_deferral_blocks_ratio_below_threshold_resuming_on_its_own(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The deferral's ratio and threshold, the torrent's tracker: an external cause, ``resumes`` auto."""
    _deferred(
        monkeypatch,
        IngestOutcome(
            OutcomeKind.DEFERRED,
            reason=DeferralReason.RATIO_BELOW_THRESHOLD,
            details={"ratio": 1.2, "min_ratio": 2.0},
        ),
    )

    block = _block(lambda: _kernels(config, _client()).ingest(_tunnel(), None))

    assert block.reason is BlockReason.RATIO_BELOW_THRESHOLD
    assert block.reason.resumes is Resumes.AUTO
    assert block.details == {"tracker": _TRACKER, "threshold": 2.0, "ratio": 1.2}


def test_content_missing_on_an_absent_volume_blocks_content_missing(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The content's volume is not mounted: the block waits for the volume, named with the path."""
    path = "/Volumes/Downloads/complete/release-aaaa"
    _deferred(
        monkeypatch,
        IngestOutcome(OutcomeKind.DEFERRED, reason=DeferralReason.CONTENT_MISSING, details={"path": path}),
    )

    block = _block(lambda: _kernels(config, _client(), mounted=False).ingest(_tunnel(), None))

    assert block.reason is BlockReason.CONTENT_MISSING
    assert block.reason.resumes is Resumes.AUTO
    assert block.details == {"path": path, "volume": "/Volumes/Downloads"}


def test_content_missing_on_a_mounted_volume_is_no_block(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """The volume is there and the files are gone: no cause to wait on — the vanished medium is P10's."""
    _deferred(
        monkeypatch,
        IngestOutcome(
            OutcomeKind.DEFERRED,
            reason=DeferralReason.CONTENT_MISSING,
            details={"path": "/Volumes/Downloads/complete/release-aaaa"},
        ),
    )

    with pytest.raises(RungRefused) as raised:
        _kernels(config, _client(), mounted=True).ingest(_tunnel(), None)
    assert not isinstance(raised.value, RungBlocked)
    assert "content_missing" in str(raised.value)


def test_a_space_deferral_blocks_insufficient_space(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """The staging lacks room: the block names the content's size and the floor it keeps."""
    _deferred(
        monkeypatch,
        IngestOutcome(
            OutcomeKind.DEFERRED,
            reason=DeferralReason.INSUFFICIENT_SPACE,
            details={"size_bytes": 4_000_000_000, "min_free_gb": 50},
        ),
    )

    block = _block(lambda: _kernels(config, _client()).ingest(_tunnel(), None))

    assert block.reason is BlockReason.INSUFFICIENT_SPACE
    assert block.reason.resumes is Resumes.AUTO
    assert block.details == {"size_bytes": 4_000_000_000, "min_free_gb": 50}


def test_a_clone_space_deferral_carries_the_room_it_takes(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """A same-volume clone deferred on the floor: the block keeps the room it takes, for the space lift."""
    _deferred(
        monkeypatch,
        IngestOutcome(
            OutcomeKind.DEFERRED,
            reason=DeferralReason.INSUFFICIENT_SPACE,
            details={"size_bytes": 162_000_000_000, "min_free_gb": 20, "required_bytes": 0},
        ),
    )

    block = _block(lambda: _kernels(config, _client()).ingest(_tunnel(), None))

    assert block.details == {"size_bytes": 162_000_000_000, "min_free_gb": 20, "required_bytes": 0}


def test_a_deferral_block_is_still_a_refusal_naming_its_cause(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """A block is a refusal of the rung: its message names the deferral's cause."""
    _deferred(monkeypatch, IngestOutcome(OutcomeKind.DEFERRED, reason=DeferralReason.INSUFFICIENT_SPACE))

    with pytest.raises(RungRefused, match="insufficient_space"):
        _kernels(config, _client()).ingest(_tunnel(), None)


def test_the_volume_of_a_path_is_its_mount_under_volumes() -> None:
    """A path under ``/Volumes/<disk>`` lives on that volume; one on the system disk on none."""
    assert volume_of("/Volumes/Downloads/complete/x") == "/Volumes/Downloads"
    assert volume_of("/Users/someone/torrents/x") is None


# ---------------------------------------------------------------------------
# a service that does not answer
# ---------------------------------------------------------------------------


def test_an_unreachable_client_at_the_ingest_blocks_client_unreachable(config: Config) -> None:
    """The client does not answer its listing: the block waits for the client."""
    client = MagicMock()
    client.get_completed.side_effect = TorrentUnreachableError(provider="qbittorrent", http_status=0, message="down")

    block = _block(lambda: _kernels(config, client).ingest(_tunnel(), None))

    assert block.reason is BlockReason.CLIENT_UNREACHABLE
    assert block.reason.resumes is Resumes.AUTO
    assert block.details == {"client": config.torrent.active}


def test_an_unreachable_transmission_at_the_ingest_blocks_client_unreachable(config: Config) -> None:
    """Transmission refusing the connection is classified as qBittorrent's: ``client_unreachable``."""
    client = TransmissionClient.__new__(TransmissionClient)
    client._client = MagicMock()
    client._client.get_torrents.side_effect = transmission_rpc.TransmissionConnectError("refused")

    block = _block(lambda: _kernels(config, client).ingest(_tunnel(), None))

    assert block.reason is BlockReason.CLIENT_UNREACHABLE
    assert block.reason.resumes is Resumes.AUTO


@contextmanager
def _scrape_context(*args: object, **kwargs: object) -> Iterator[MagicMock]:
    """Stand in for ``open_scrape_context``: no store, no provider.

    Args:
        *args: Ignored.
        **kwargs: Ignored.

    Yields:
        A scrape context.
    """
    yield MagicMock()


def _exhausting(monkeypatch: pytest.MonkeyPatch, bus: EventBus, medium: Path, *reasons: str) -> None:
    """Make the scrape exhaust its provider chain on *reasons*, then fail as the scraper does.

    Args:
        monkeypatch: The test's monkeypatch.
        bus: The bus the registry emits on.
        medium: The medium scraped.
        *reasons: Each attempted provider's failure, ``tmdb`` first, as ``reason`` or
            ``reason:detail`` (the exception's class name the chain records).
    """
    names = ["tmdb", "tvdb"]
    attempted = tuple(
        AttemptOutcome(provider=names[i], reason=reason, detail=detail or None)  # type: ignore[arg-type]
        for i, (reason, _, detail) in enumerate(r.partition(":") for r in reasons)
    )

    def _scrape_item(path: Path, ctx: object) -> ScrapeResult:
        bus.emit(ProviderExhaustedEvent(capability="Searchable", attempted=attempted, item={}))
        return ScrapeResult(media_path=path, media_type="movie", action="error", error="Match failed: timed out")

    monkeypatch.setattr("personalscraper.scraper.run.open_scrape_context", _scrape_context)
    monkeypatch.setattr("personalscraper.scraper.run.scrape_item", _scrape_item)


def _medium(config: Config) -> Path:
    """Stage one movie folder.

    Args:
        config: The test's config.

    Returns:
        The folder.
    """
    folder = config.paths.staging_dir / "001-MOVIES" / "Inception (2010)"
    folder.mkdir(parents=True)
    (folder / "Inception (2010).mkv").write_bytes(b"\x00" * 1024)
    return folder


def test_a_scrape_whose_providers_do_not_answer_blocks_provider_unreachable(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every provider of the chain timed out or had its circuit open: the block waits for the first."""
    bus = EventBus()
    medium = _medium(config)
    _exhausting(monkeypatch, bus, medium, "network:ConnectTimeout", "circuit_open")

    block = _block(lambda: _kernels(config, event_bus=bus).scrape(_tunnel(), medium))

    assert block.reason is BlockReason.PROVIDER_UNREACHABLE
    assert block.reason.resumes is Resumes.AUTO
    assert block.details == {"provider": "tmdb"}


@pytest.mark.parametrize("detail", ["ConnectionError", "ReadTimeout", "Timeout", "TimeoutError", "gaierror"])
def test_a_transport_failure_with_no_response_counts_as_unanswered(
    config: Config, monkeypatch: pytest.MonkeyPatch, detail: str
) -> None:
    """A refused connection, a timeout, a name not resolved: no response came, the provider is unreachable."""
    bus = EventBus()
    medium = _medium(config)
    _exhausting(monkeypatch, bus, medium, f"network:{detail}", f"network:{detail}")

    block = _block(lambda: _kernels(config, event_bus=bus).scrape(_tunnel(), medium))

    assert block.reason is BlockReason.PROVIDER_UNREACHABLE


@pytest.mark.parametrize("detail", ["ApiError", "JSONDecodeError", "HTTPError", None])
def test_an_answered_http_error_is_never_unreachable(
    config: Config, monkeypatch: pytest.MonkeyPatch, detail: str | None
) -> None:
    """Every provider answered with an error (a 401, a 404, a body not JSON): ``step_error``, never a lift."""
    bus = EventBus()
    medium = _medium(config)
    reason = "network" if detail is None else f"network:{detail}"
    _exhausting(monkeypatch, bus, medium, reason, reason)

    with pytest.raises(RungRefused) as raised:
        _kernels(config, event_bus=bus).scrape(_tunnel(), medium)
    assert not isinstance(raised.value, RungBlocked)


def test_a_scrape_failing_otherwise_is_no_block(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """A provider that answered with an error is not unreachable: the rung is refused, ``step_error``."""
    bus = EventBus()
    medium = _medium(config)
    _exhausting(monkeypatch, bus, medium, "network", "other")

    with pytest.raises(RungRefused) as raised:
        _kernels(config, event_bus=bus).scrape(_tunnel(), medium)
    assert not isinstance(raised.value, RungBlocked)


# ---------------------------------------------------------------------------
# a dispatch with no disk to file on
# ---------------------------------------------------------------------------


def _dispatching(monkeypatch: pytest.MonkeyPatch, result: DispatchResult) -> None:
    """Fake the verify and the dispatch the dispatch kernel runs.

    Args:
        monkeypatch: The test's monkeypatch.
        result: What ``dispatch_one`` returns.
    """

    def _verify_one(path: Path, *args: object, **kwargs: object) -> VerifyResult:
        return VerifyResult(media_path=path, media_type="movie", category="movies", status="valid")

    monkeypatch.setattr("personalscraper.verify.run.verify_one", _verify_one)
    monkeypatch.setattr("personalscraper.dispatch.run.dispatch_one", lambda verified, *a, **k: result)


def test_a_dispatch_with_no_disk_blocks_library_full_with_its_size(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No disk of the category has the room: the block names the size, the room needed and the category."""
    medium = _medium(config)
    skipped = DispatchResult(
        source=medium,
        action="skipped",
        reason="No disk with enough space for category 'movies'",
        item_size_gb=40.0,
        needed_gb=60.0,
    )
    _dispatching(monkeypatch, skipped)

    block = _block(lambda: _kernels(config).dispatch(_tunnel(), medium))

    assert block.reason is BlockReason.LIBRARY_FULL
    assert block.reason.resumes is Resumes.AUTO
    assert block.details == {"size_gb": 40.0, "needed_gb": 60.0, "disk": None, "category": "movies"}


def test_a_supersede_onto_a_full_disk_names_that_disk(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """The copy in place is on a full disk: only that disk's room lifts the block."""
    medium = _medium(config)
    skipped = DispatchResult(
        source=medium,
        action="skipped",
        disk="disk_a",
        reason="Disk disk_a full, cannot replace",
        item_size_gb=40.0,
        needed_gb=60.0,
        needed_disk="disk_a",
    )
    _dispatching(monkeypatch, skipped)

    block = _block(lambda: _kernels(config).dispatch(_tunnel(), medium))

    assert block.reason is BlockReason.LIBRARY_FULL
    assert block.details == {"size_gb": 40.0, "needed_gb": 60.0, "disk": "disk_a", "category": "movies"}


def test_a_dispatch_skipped_for_another_reason_is_no_block(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """A skip that is not a lack of room stays a refusal of the rung."""
    medium = _medium(config)
    _dispatching(monkeypatch, DispatchResult(source=medium, action="skipped", reason="identity conflict"))

    with pytest.raises(RungRefused) as raised:
        _kernels(config).dispatch(_tunnel(), medium)
    assert not isinstance(raised.value, RungBlocked)


# ---------------------------------------------------------------------------
# the rung runner persists a classified block
# ---------------------------------------------------------------------------


def test_the_runner_persists_a_classified_block_resuming_on_its_own(tmp_path: Path) -> None:
    """A kernel blocking on a cause: the tunnel is blocked on its rung with that cause, ``resumes`` auto."""
    store = AppStore(tmp_path / "app.db")
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    try:
        store.tunnels.save(_tunnel())

        def _ingest(tunnel: Tunnel, medium: Path | None) -> Path | None:
            raise RungBlocked(BlockReason.CLIENT_UNREACHABLE, {"client": "qbittorrent"}, "client down")

        bus = EventBus()
        announced: list[TunnelBlocked] = []
        bus.subscribe(TunnelBlocked, announced.append)
        ctx = TunnelRunContext(
            tunnels=store.tunnels,
            kernels={Rung.INGEST: _ingest},
            data_dir=data_dir,
            event_bus=bus,
            writer_running=lambda: False,
        )
        assert run_tunnel(TunnelId("tunnel-1"), ctx) is TunnelRunOutcome.BLOCKED

        tunnel = store.tunnels.get(TunnelId("tunnel-1"))
        assert tunnel is not None
        assert tunnel.state is TunnelState.BLOCKED
        assert tunnel.rung is Rung.INGEST
        assert tunnel.block_reason is BlockReason.CLIENT_UNREACHABLE
        assert tunnel.resumes is Resumes.AUTO
        assert tunnel.block_details == {"client": "qbittorrent"}
        assert tunnel.failed_step is None
        assert [(e.reason, e.resumes) for e in announced] == [(BlockReason.CLIENT_UNREACHABLE, Resumes.AUTO)]
    finally:
        store.close()
