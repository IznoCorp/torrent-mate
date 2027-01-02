"""Tests for the engine's rung kernels — each rung run by the engine's step on one medium (K4b P7).

Each kernel is checked on a staging under ``tmp_path``: the engine's one-medium step is run for
real where it needs no network, no torrent daemon and no provider (sort, clean, cleanup, verify),
and faked at its module where it does (ingest, scrape, enforce, trailers, dispatch). A step that
ran and did not pass raises :class:`RungRefused`, which the rung runner blocks ``step_error`` on.
"""

from __future__ import annotations

import contextlib
import logging
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.api.torrent import TorrentAuthError
from personalscraper.app.store.store import AppStore
from personalscraper.app.tunnels.blocks import RungWithout
from personalscraper.app.tunnels.kernels import (
    EngineKernels,
    RungBlocked,
    RungRefused,
    RungVanished,
    open_engine_kernels,
)
from personalscraper.app.tunnels.model import (
    BlockReason,
    ClosureReason,
    FiledRelease,
    FilingUnit,
    ReleasePrecedence,
    Rung,
    Tunnel,
    TunnelId,
    TunnelKind,
)
from personalscraper.app.tunnels.plex import PlexMatchRung
from personalscraper.app.tunnels.remarks import keep_remarks, remarks_of, trailer_remark_of
from personalscraper.app.tunnels.steps import PlacedKernel, PlacementChanged, RungSuperseded
from personalscraper.app.tunnels.video_owners import videos_brought
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.app_store import ensure_app_schema
from personalscraper.core.destruction_port import DestructionPort
from personalscraper.core.event_bus import EventBus
from personalscraper.core.run_history_port import RunErrorCode
from personalscraper.dispatch._types import DispatchResult
from personalscraper.dispatch.filing_progress import announce_destination, following_item
from personalscraper.dispatch.post_maintenance import collect_touched_destinations
from personalscraper.ingest.outcome import DeferralReason, IngestOutcome, OutcomeKind
from personalscraper.models import StepReport
from personalscraper.reports.reasons import StepReason, StepReasonCode
from personalscraper.scraper.scraper import ScrapeResult
from personalscraper.verify.verifier import VerifyResult
from tests._destruction_journal import RecordingJournal
from tests._images import jpeg, stand_in
from tests.fixtures.config import CANONICAL_STAGING_DIRS

#: The tunnel's own torrent.
_HASH = "a" * 40


@pytest.fixture
def config(tmp_path: Path) -> Config:
    """A config whose staging is under ``tmp_path``.

    Args:
        tmp_path: The test's directory.

    Returns:
        The config.
    """
    return Config.model_validate(
        {
            "paths": {
                "torrent_complete_dir": str(tmp_path / "torrents"),
                "staging_dir": str(tmp_path / "staging"),
                "data_dir": str(tmp_path / ".data"),
            },
            "disks": [{"id": "disk_a", "path": str(tmp_path / "disk_a"), "categories": ["movies"]}],
            "staging_dirs": [s.model_dump() for s in CANONICAL_STAGING_DIRS],
        }
    )


@pytest.fixture
def store_for_runs(tmp_path: Path, config: Config) -> Iterator[tuple[AppStore, Path]]:
    """An ``app.db`` on ``tmp_path`` and the config's data directory, for the rung runner.

    Args:
        tmp_path: The test's directory.
        config: The test's config.

    Yields:
        The store and the data directory.
    """
    app_store = AppStore(tmp_path / "app.db")
    try:
        yield app_store, config.paths.data_dir
    finally:
        app_store.close()


def _kernels(config: Config, client: object | None = None) -> EngineKernels:
    """The engine's kernels over *config*, a mock registry and no acquire lobe.

    Args:
        config: The test's config.
        client: The torrent client, if any.

    Returns:
        The kernels.
    """
    return EngineKernels(
        config=config,
        settings=Settings(),
        event_bus=EventBus(),
        registry=MagicMock(),
        torrent_client=client,  # type: ignore[arg-type]  # a fake listing completed torrents
        acquire=None,
        destruction=RecordingJournal(),  # row 660: the clean and cleanup steps require a journal
    )


def _tunnel(info_hash: str | None = _HASH) -> Tunnel:
    """A tunnel on its own release.

    Args:
        info_hash: Its torrent; ``None`` for a folder dropped by hand.

    Returns:
        The tunnel.
    """
    return Tunnel(id=TunnelId("tunnel-1"), created_at=900, updated_at=900, info_hash=info_hash)


def _folder(config: Config, category: str, name: str) -> Path:
    """Stage one folder holding a video.

    Args:
        config: The test's config.
        category: Its category folder.
        name: Its name.

    Returns:
        The folder.
    """
    folder = config.paths.staging_dir / category / name
    folder.mkdir(parents=True)
    (folder / f"{name}.mkv").write_bytes(b"\x00" * 1024)
    return folder


def _client(*hashes: str) -> MagicMock:
    """A torrent client whose completed torrents carry *hashes*.

    Args:
        *hashes: The completed torrents' hashes.

    Returns:
        The client.
    """
    client = MagicMock()
    client.get_completed.return_value = [
        SimpleNamespace(hash=h, name=f"release-{h[:4]}", category=None) for h in hashes
    ]
    return client


def test_every_rung_but_plex_has_a_kernel(config: Config) -> None:
    """Without a Plex token there is no server to check: every rung but Plex's has a kernel."""
    assert set(_kernels(config).by_rung()) == set(Rung) - {Rung.PLEX}


# ---------------------------------------------------------------------------
# ingest
# ---------------------------------------------------------------------------


def test_a_folder_dropped_by_hand_passes_the_ingest(config: Config) -> None:
    """No torrent: the folder is the medium already."""
    assert _kernels(config).ingest(_tunnel(info_hash=None), None) is None


def test_the_ingest_is_refused_without_a_torrent_client(config: Config) -> None:
    """A tunnel's torrent cannot be ingested with no client configured."""
    with pytest.raises(RungRefused, match="no torrent client"):
        _kernels(config).ingest(_tunnel(), None)


def test_the_ingest_is_refused_when_the_torrent_is_not_completed(config: Config) -> None:
    """The tunnel's torrent missing from the client's completed ones refuses the ingest."""
    with pytest.raises(RungRefused, match="not completed"):
        _kernels(config, _client("b" * 40)).ingest(_tunnel(), None)


@pytest.mark.parametrize("look", ["get_completed", "get_by_hashes"])
@pytest.mark.parametrize(("status", "refusal"), [(401, "login"), (403, "banned")])
def test_the_ingest_waits_for_a_client_that_refuses_the_engine(
    config: Config, look: str, status: int, refusal: str
) -> None:
    """The stored password is refused, or the address banned: the journey waits for the client, the refusal said."""
    client = MagicMock()
    client.get_completed.return_value = []
    getattr(client, look).side_effect = TorrentAuthError(provider="qbittorrent", http_status=status, message="no")

    with pytest.raises(RungBlocked) as raised:
        _kernels(config, client).ingest(_tunnel(), None)

    assert raised.value.reason is BlockReason.CLIENT_UNREACHABLE
    assert raised.value.details["client_refusal"] == refusal


def test_the_ingest_runs_on_the_tunnels_own_torrent(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """Of the completed torrents, the tunnel's alone is ingested; the kernel returns where it landed."""
    landed = config.paths.staging_dir / "097-TEMP" / "release-aaaa"
    ingested: list[str] = []

    def _ingest_one(torrent: Any, ctx: Any) -> IngestOutcome:
        ingested.append(torrent.hash)
        return IngestOutcome(OutcomeKind.TRANSFERRED, dest=landed, action="copied")

    monkeypatch.setattr("personalscraper.ingest.ingest.ingest_one", _ingest_one)

    assert _kernels(config, _client("b" * 40, _HASH)).ingest(_tunnel(), None) == landed
    assert ingested == [_HASH]


def test_a_deferred_ingest_is_refused_with_its_cause(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """A deferral is not a pass: the refusal names its cause."""
    deferred = IngestOutcome(OutcomeKind.DEFERRED, reason=DeferralReason.INSUFFICIENT_SPACE)
    monkeypatch.setattr("personalscraper.ingest.ingest.ingest_one", lambda torrent, ctx: deferred)

    with pytest.raises(RungRefused, match="insufficient_space"):
        _kernels(config, _client(_HASH)).ingest(_tunnel(), None)


def test_a_torrent_ingested_before_the_interruption_keeps_its_medium(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An execution resumed on the ingest finds its torrent ingested: the medium stays where it was."""
    skipped = IngestOutcome(OutcomeKind.SKIPPED, reason="already_ingested")
    monkeypatch.setattr("personalscraper.ingest.ingest.ingest_one", lambda torrent, ctx: skipped)
    medium = _folder(config, "097-TEMP", "release-aaaa")

    assert _kernels(config, _client(_HASH)).ingest(_tunnel(), medium) is None


@pytest.mark.parametrize(
    ("skip_reason", "closure"),
    [
        ("seed_only", ClosureReason.KEPT_FOR_SEEDING),
        ("seed_pure", ClosureReason.KEPT_FOR_SEEDING),
        ("ratio", ClosureReason.KEPT_FOR_SEEDING),
        ("not_own", ClosureReason.NOT_OWN),
    ],
)
def test_an_ingest_the_triage_skips_closes_the_tunnel_on_its_reason(
    config: Config, monkeypatch: pytest.MonkeyPatch, skip_reason: str, closure: ClosureReason
) -> None:
    """Row 866: a torrent its own triage leaves alone for good closes its tunnel, never a step error to resume."""
    skipped = IngestOutcome(OutcomeKind.SKIPPED, reason=skip_reason)
    monkeypatch.setattr("personalscraper.ingest.ingest.ingest_one", lambda torrent, ctx: skipped)

    with pytest.raises(RungVanished) as vanished:
        _kernels(config, _client(_HASH)).ingest(_tunnel(), None)

    assert vanished.value.reason is closure


@pytest.mark.parametrize("skip_reason", ["seed_only", "not_own"])
def test_a_tunnel_whose_torrent_the_triage_skips_is_saved_closed_not_blocked(
    config: Config, store_for_runs: tuple[AppStore, Path], monkeypatch: pytest.MonkeyPatch, skip_reason: str
) -> None:
    """Row 866, through the runner and the store: closed on the triage's reason, no block, no failed step."""
    from personalscraper.app.tunnels.model import TunnelState
    from personalscraper.app.tunnels.steps import TunnelRunContext, TunnelRunOutcome, run_tunnel

    store, data_dir = store_for_runs
    skipped = IngestOutcome(OutcomeKind.SKIPPED, reason=skip_reason)
    monkeypatch.setattr("personalscraper.ingest.ingest.ingest_one", lambda torrent, ctx: skipped)
    store.tunnels.save(_tunnel())
    context = TunnelRunContext(
        tunnels=store.tunnels,
        kernels={Rung.INGEST: _kernels(config, _client(_HASH)).by_rung()[Rung.INGEST]},
        data_dir=data_dir,
        event_bus=EventBus(),
        writer_running=lambda: False,
    )

    assert run_tunnel(TunnelId("tunnel-1"), context) is TunnelRunOutcome.CLOSED

    closed = store.tunnels.get(TunnelId("tunnel-1"))
    assert closed is not None
    assert closed.state is TunnelState.CLOSED
    assert closed.closure_reason is _CLOSURE_OF[skip_reason]
    assert (closed.block_reason, closed.failed_step) == (None, None)


_CLOSURE_OF = {"seed_only": ClosureReason.KEPT_FOR_SEEDING, "not_own": ClosureReason.NOT_OWN}


@pytest.mark.parametrize(
    ("code", "params"),
    [
        (StepReasonCode.INGEST_TRANSFER_REFUSED, {"name": "Invented.Film", "path": "/downloads/Invented.Film/a.mkv"}),
        (StepReasonCode.INGEST_TRANSFER_FAILED, {"name": "Invented.Film"}),
        # Its link's ``kind`` keeps its name: it travels in the step reason, never mixed with the refusal's ``kind``.
        (
            StepReasonCode.INGEST_SYMLINK_REFUSED,
            {"name": "Invented.Film", "path": "/downloads/Invented.Film/a.mkv", "kind": "file"},
        ),
    ],
)
def test_a_failed_ingest_names_its_own_reason_and_facts(
    config: Config, monkeypatch: pytest.MonkeyPatch, code: StepReasonCode, params: dict[str, str]
) -> None:
    """Row 864: the refusal carries the reason the ingest recorded (its code, its path) as its step reason (row 949)."""

    def _ingest_one(torrent: Any, ctx: Any) -> IngestOutcome:
        ctx.tally.report.reasons.append(StepReason(code, dict(params)))
        return IngestOutcome(OutcomeKind.FAILED, reason="transfer failed")

    monkeypatch.setattr("personalscraper.ingest.ingest.ingest_one", _ingest_one)

    with pytest.raises(RungRefused) as refused:
        _kernels(config, _client(_HASH)).ingest(_tunnel(), None)

    assert refused.value.code is RunErrorCode.INGEST_REFUSED
    assert refused.value.params == {"kind": "failed", "reason": "transfer failed"}
    assert refused.value.step_reason == StepReason(code, params)


def test_an_ingest_failure_recording_no_reason_carries_none(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """A failure with nothing in its tally words its bare outcome: no step reason."""
    monkeypatch.setattr(
        "personalscraper.ingest.ingest.ingest_one",
        lambda torrent, ctx: IngestOutcome(OutcomeKind.FAILED, reason="transfer failed"),
    )

    with pytest.raises(RungRefused) as refused:
        _kernels(config, _client(_HASH)).ingest(_tunnel(), None)

    assert refused.value.params == {"kind": "failed", "reason": "transfer failed"}
    assert refused.value.step_reason is None


# ---------------------------------------------------------------------------
# sort, clean, cleanup — the engine's steps run for real
# ---------------------------------------------------------------------------


def test_the_sort_files_the_ingested_medium_under_its_category(config: Config) -> None:
    """The medium leaves the ingest directory for its category's folder."""
    medium = _folder(config, "097-TEMP", "Inception.2010.1080p.BluRay.x264")

    sorted_to = _kernels(config).sort(_tunnel(), medium)

    assert sorted_to is not None
    assert sorted_to.parent == config.paths.staging_dir / "001-MOVIES"
    assert sorted_to.is_dir()
    assert not medium.exists()


def test_the_sort_says_where_it_files_the_medium_before_it_moves_it(config: Config) -> None:
    """The placement is the folder the sort then files into, and it moves nothing (P7 review, 1)."""
    medium = _folder(config, "097-TEMP", "Inception.2010.1080p.BluRay.x264")
    kernels = _kernels(config)
    sort = kernels.by_rung()[Rung.SORT]
    assert isinstance(sort, PlacedKernel)

    placed = sort.placement(_tunnel(), medium)

    assert medium.is_dir(), "the placement moved the medium"
    assert placed is not None
    assert sort(_tunnel(), medium) == placed


def test_the_sort_placement_files_a_grab_by_the_kind_it_recorded(config: Config) -> None:
    """The dry-run plan agrees with the sort: a movie grab named like a season goes to the movies.

    A plan that types the name alone would announce the shows' folder, and the real sort then
    files elsewhere.
    """
    ingest = config.paths.staging_dir / "097-TEMP"
    ingest.mkdir(parents=True, exist_ok=True)
    medium = ingest / "S1m0ne.2002.1080p.WEB.h264-GRP.mkv"
    medium.write_bytes(b"\x00" * 1024)
    provenance = MagicMock()
    provenance.kinds_under.return_value = frozenset({"movie"})
    kernels = replace(_kernels(config), acquire=SimpleNamespace(store=SimpleNamespace(provenance=provenance)))  # type: ignore[arg-type]

    placed = kernels.sort_placement(_tunnel(), medium)

    assert placed is not None
    assert placed.parent == config.paths.staging_dir / "001-MOVIES"


def _episode(config: Config, name: str) -> Path:
    """Put one episode FILE in the ingest directory, as a single-file release lands there.

    Args:
        config: The test's config.
        name: Its file name.

    Returns:
        The file.
    """
    ingest = config.paths.staging_dir / "097-TEMP"
    ingest.mkdir(parents=True, exist_ok=True)
    episode = ingest / name
    episode.write_bytes(b"\x00" * 1024)
    return episode


def test_an_episode_is_placed_in_its_show_s_folder_and_filed_there(config: Config) -> None:
    """An episode file is placed in its show's folder (not the file), moving nothing, then filed there (P7, 1)."""
    show = config.paths.staging_dir / "002-TVSHOWS" / "Silo"
    show.mkdir(parents=True)
    (show / "Silo.S01E01.1080p.WEB.mkv").write_bytes(b"\x00" * 1024)
    episode = _episode(config, "Silo.S01E02.1080p.WEB.mkv")
    sort = _kernels(config).by_rung()[Rung.SORT]
    assert isinstance(sort, PlacedKernel)

    placed = sort.placement(_tunnel(), episode)

    assert placed == show
    assert episode.is_file(), "the placement moved the episode"
    assert sort.run_into(_tunnel(), episode, show) == show
    assert (show / episode.name).is_file()


def test_the_sort_tells_the_tunnel_the_episodes_its_season_pack_carries(config: Config) -> None:
    """A pack's name covers no episode: the names of its files, read before they move, say what it carries (K4b)."""
    pack = _folder(config, "097-TEMP", "Silo.S01.1080p.WEB")
    (pack / "Silo.S01E01.mkv").write_bytes(b"\x00" * 1024)
    (pack / "Silo.S01E02.mkv").write_bytes(b"\x00" * 1024)
    (pack / "Silo.S01E02.fr.srt").write_bytes(b"\x00")
    (pack / "sample.mkv").write_bytes(b"\x00")
    tunnel = _tunnel()

    assert _kernels(config).sort(tunnel, pack) is not None

    assert (tunnel.carried, tunnel.kind, tunnel.season, tunnel.episode) == (
        ((1, 1), (1, 2)),
        TunnelKind.SEASON,
        1,
        None,
    )


def test_the_sort_keeps_what_the_disk_knows_its_videos_by(config: Config) -> None:
    """Whose file a video is, is read off the file, wherever the staging renames it: never off its episode's number."""
    pack = _folder(config, "097-TEMP", "Drift.S01.1080p.WEB-GRP")
    for name in ("Drift.S01E01.mkv", "Drift.S01E02.mkv", "Drift.S01E01.srt", "sample.mkv"):
        (pack / name).write_bytes(name.encode())
    tunnel = _tunnel()

    folder = _kernels(config).sort(tunnel, pack)

    assert folder is not None and len(tunnel.brought_files) == 3  # the one `_folder` puts there too
    first = next(folder.rglob("*E01.mkv"))
    renamed = first.rename(folder / "Renamed.mkv")
    assert set(videos_brought(renamed)) < set(tunnel.brought_files)


def test_a_release_still_in_an_archive_keeps_no_identity(tmp_path: Path) -> None:
    """Its videos are not all there yet: a list that lacks one would give that one to another journey."""
    for name in ("Drift.S01E01.mkv", "Drift.S01E02.rar"):
        (tmp_path / name).write_bytes(name.encode())

    assert videos_brought(tmp_path) == ()


def test_the_sort_of_a_film_tells_the_tunnel_nothing_it_carries(config: Config) -> None:
    """A film's files cover no episode: nothing is learned."""
    medium = _folder(config, "097-TEMP", "Inception.2010.1080p.BluRay.x264")
    tunnel = _tunnel()

    assert _kernels(config).sort(tunnel, medium) is not None

    assert (tunnel.carried, tunnel.kind, tunnel.season) == ((), None, None)


def test_the_sort_of_a_film_whose_files_name_a_resolution_tells_the_tunnel_nothing(config: Config) -> None:
    """``1920x1080`` is no season and episode: only the ``SxxExx`` marker the filing accepts is read at the sort."""
    medium = _folder(config, "097-TEMP", "Inception.2010.BluRay")
    (medium / "Inception.2010.1920x1080.mkv").write_bytes(b"\x00" * 1024)
    tunnel = _tunnel()

    assert _kernels(config).sort(tunnel, medium) is not None

    assert (tunnel.carried, tunnel.kind, tunnel.season, tunnel.episode) == ((), None, None, None)


def _pack(config: Config, *names: str) -> Path:
    """Put a season pack in the ingest directory, holding one file per name.

    Args:
        config: The test's config.
        *names: The files' names.

    Returns:
        The release folder.
    """
    pack = config.paths.staging_dir / "097-TEMP" / "Silo.S01.1080p.WEB"
    pack.mkdir(parents=True)
    for name in names:
        (pack / name).write_bytes(b"\x00" * 1024)
    return pack


def test_the_sort_into_a_held_folder_tells_the_tunnel_what_its_pack_carries(config: Config) -> None:
    """The placed path, the one a sibling joining a shared folder takes, learns as the plain sort does."""
    show = config.paths.staging_dir / "002-TVSHOWS" / "Silo"
    show.mkdir(parents=True)
    pack = _pack(config, "Silo.S01E01.mkv", "Silo.S01E02.mkv")
    sort = _kernels(config).by_rung()[Rung.SORT]
    assert isinstance(sort, PlacedKernel)
    tunnel = _tunnel()

    assert sort.run_into(tunnel, pack, show) == show

    assert (tunnel.carried, tunnel.kind, tunnel.season) == (((1, 1), (1, 2)), TunnelKind.SEASON, 1)


def test_a_sort_into_another_folder_than_the_one_held_tells_the_tunnel_nothing(config: Config) -> None:
    """The sorter now files the pack elsewhere: nothing moved, nothing learned."""
    held = config.paths.staging_dir / "002-TVSHOWS" / "Elsewhere"
    held.mkdir(parents=True)
    pack = _pack(config, "Silo.S01E01.mkv")
    sort = _kernels(config).by_rung()[Rung.SORT]
    assert isinstance(sort, PlacedKernel)
    tunnel = _tunnel()

    with pytest.raises(PlacementChanged):
        sort.run_into(tunnel, pack, held)

    assert pack.is_dir()
    assert (tunnel.carried, tunnel.kind, tunnel.season) == ((), None, None)


def test_a_sort_the_sorter_fails_tells_the_tunnel_nothing(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """A sort that does not move the medium refuses the rung, and the tunnel learns nothing from it."""
    pack = _pack(config, "Silo.S01E01.mkv")
    failed = SimpleNamespace(status="failed", message="disk full", source=pack, destination=None, code=None)
    monkeypatch.setattr("personalscraper.sorter.run.sort_one", lambda *args, **kwargs: failed)
    tunnel = _tunnel()

    with pytest.raises(RungRefused):
        _kernels(config).sort(tunnel, pack)

    assert (tunnel.carried, tunnel.kind, tunnel.season) == ((), None, None)


def test_the_sort_of_a_lone_episode_file_tells_the_tunnel_its_episode(config: Config) -> None:
    """A single-file release carries the episode its own name covers."""
    episode = _episode(config, "Silo.S01E02.1080p.WEB.mkv")
    tunnel = _tunnel()

    assert _kernels(config).sort(tunnel, episode) is not None

    assert (tunnel.carried, tunnel.kind, tunnel.season, tunnel.episode) == (
        ((1, 2),),
        TunnelKind.EPISODE,
        1,
        2,
    )


def test_the_sort_of_a_two_season_pack_keeps_its_episodes_and_names_no_season(config: Config) -> None:
    """A pack over two seasons carries both, and has no one season or kind to be given."""
    pack = _pack(config, "Silo.S01E01.mkv", "Silo.S02E01.mkv")
    tunnel = _tunnel()

    assert _kernels(config).sort(tunnel, pack) is not None

    assert (tunnel.carried, tunnel.kind, tunnel.season, tunnel.episode) == (((1, 1), (2, 1)), None, None, None)


def test_a_held_show_folder_keeps_a_second_episode_in_the_ingest(
    config: Config, store_for_runs: tuple[AppStore, Path]
) -> None:
    """The show folder held by a first tunnel: the second's real sort is refused LOCKED, its episode unmoved."""
    from personalscraper.app.tunnels.steps import TunnelRunContext, TunnelRunOutcome, run_tunnel
    from personalscraper.lock import acquire_tunnel_lock, release_tunnel_lock, tunnel_locks_dir_for

    store, data_dir = store_for_runs
    show = config.paths.staging_dir / "002-TVSHOWS" / "Silo"
    show.mkdir(parents=True)
    (show / "Silo.S01E01.1080p.WEB.mkv").write_bytes(b"\x00" * 1024)
    episode = _episode(config, "Silo.S01E02.1080p.WEB.mkv")
    store.tunnels.save(Tunnel(id=TunnelId("tunnel-b"), created_at=1, updated_at=1, staging_path=str(episode)))
    context = TunnelRunContext(
        tunnels=store.tunnels,
        kernels={Rung.SORT: _kernels(config).by_rung()[Rung.SORT]},
        data_dir=data_dir,
        event_bus=EventBus(),
        writer_running=lambda: False,
    )
    held = acquire_tunnel_lock(show, lambda: False, tunnel_locks_dir_for(data_dir))
    assert held is not None
    try:
        assert run_tunnel(TunnelId("tunnel-b"), context) is TunnelRunOutcome.LOCKED
    finally:
        release_tunnel_lock(held)

    assert episode.is_file()
    assert not (show / episode.name).exists()


def test_a_real_destination_other_than_the_folder_held_moves_nothing(config: Config) -> None:
    """The fuzzy match now names another folder than the one locked: refused, the episode unmoved (P8 review, 8)."""
    from personalscraper.app.tunnels.steps import PlacementChanged

    episode = _episode(config, "The.Expanse.S01E01.1080p.WEB.mkv")
    sort = _kernels(config).by_rung()[Rung.SORT]
    assert isinstance(sort, PlacedKernel)
    locked = sort.placement(_tunnel(), episode)
    assert locked is not None
    # Another tunnel files The Expanse (2015) meanwhile: the real sort's fuzzy match now picks that folder.
    other = config.paths.staging_dir / "002-TVSHOWS" / "The Expanse (2015)"
    other.mkdir(parents=True)
    assert sort.placement(_tunnel(), episode) == other, "the race needs the fuzzy match to pick the new folder"

    with pytest.raises(PlacementChanged) as refused:
        sort.run_into(_tunnel(), episode, locked)

    assert refused.value.folder == other
    assert episode.is_file()
    assert list(other.iterdir()) == []


def test_a_medium_the_sort_does_not_move_has_no_placement(config: Config) -> None:
    """Already in its category, or none: the sort will not move it, so there is no folder to lock first."""
    medium = _folder(config, "001-MOVIES", "Inception (2010)")
    sort = _kernels(config).by_rung()[Rung.SORT]
    assert isinstance(sort, PlacedKernel)

    assert sort.placement(_tunnel(), medium) is None
    assert sort.placement(_tunnel(), None) is None


def test_a_medium_already_in_its_category_passes_the_sort(config: Config) -> None:
    """A folder dropped in its category by hand is not sorted again."""
    medium = _folder(config, "001-MOVIES", "Inception (2010)")

    assert _kernels(config).sort(_tunnel(), medium) is None
    assert medium.is_dir()


def test_the_sort_is_refused_on_a_medium_it_cannot_place(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """A sort that does not move the medium refuses the rung."""
    medium = _folder(config, "097-TEMP", "Inception.2010.1080p.BluRay.x264")
    failed = MagicMock(status="error", message="disk read failed", source=medium, error_class="OSError")
    monkeypatch.setattr("personalscraper.sorter.run.sort_one", lambda *args, **kwargs: failed)

    with pytest.raises(RungRefused, match="sort error: disk read failed"):
        _kernels(config).sort(_tunnel(), medium)


def test_the_clean_keeps_a_clean_named_medium_where_it_is(config: Config) -> None:
    """A folder with a clean name and nothing to extract is left where it is."""
    medium = _folder(config, "001-MOVIES", "Inception (2010)")

    assert _kernels(config).clean(_tunnel(), medium) == medium


def test_the_cleanup_removes_the_empty_directories_under_the_medium(config: Config) -> None:
    """The empty directories under the medium go; the medium stays."""
    medium = _folder(config, "001-MOVIES", "Inception (2010)")
    (medium / "Sample").mkdir()

    assert _kernels(config).cleanup(_tunnel(), medium) is None
    assert not (medium / "Sample").exists()
    assert medium.is_dir()


def test_a_rung_past_the_ingest_is_refused_with_no_medium(config: Config) -> None:
    """A tunnel with no medium in the staging cannot climb past the ingest."""
    with pytest.raises(RungRefused, match="no medium"):
        _kernels(config).clean(_tunnel(), None)


#: The rungs past the sort whose kernel runs on the medium in the staging.
_STAGED_RUNGS = [Rung.CLEAN, Rung.SCRAPE, Rung.CLEANUP, Rung.ENFORCE, Rung.VERIFY, Rung.TRAILERS, Rung.DISPATCH]


@pytest.mark.parametrize("rung", _STAGED_RUNGS, ids=lambda rung: rung.value)
def test_a_medium_whose_folder_is_gone_closes_its_tunnel_files_absent(config: Config, rung: Rung) -> None:
    """Row 529 (D6): a staging folder that left the disk is a vanished release, not a step error.

    The kernel's own step would fail on the missing folder with an error text (``No such file or
    directory``) that blocks the tunnel ``step_error`` again at each « Relancer »; the staging's volume
    being there, nothing will bring the folder back, and the tunnel closes.
    """
    gone = config.paths.staging_dir / "002-TVSHOWS" / "Env100 Proof S04"

    with pytest.raises(RungVanished) as vanished:
        _kernels(config).by_rung()[rung](_tunnel(None), gone)

    assert vanished.value.reason is ClosureReason.FILES_ABSENT


def test_a_medium_whose_volume_is_gone_blocks_its_tunnel_content_missing(config: Config) -> None:
    """Row 529 (D6): a folder missing from a volume that is not mounted waits for the remount, as the ingest's does."""
    gone = Path("/Volumes/TMScratch-absent/staging/002-TVSHOWS/Env100 Proof S04")
    kernels = replace(_kernels(config), mounted=lambda volume: False)

    with pytest.raises(RungBlocked) as blocked:
        kernels.scrape(_tunnel(None), gone)

    assert blocked.value.reason is BlockReason.CONTENT_MISSING
    assert blocked.value.details == {"path": str(gone), "volume": "/Volumes/TMScratch-absent"}


@pytest.mark.parametrize("staged", [True, False], ids=["still staged", "no more staged"])
def test_a_film_filed_onto_a_disk_pulled_out_waits_for_it(config: Config, staged: bool) -> None:
    """Cut once its film was in the library, the disk away: it waits for that disk, whatever its staging holds.

    Its folder gone it was closed; its folder whole it was refused, and never started again at the disk's return.
    """
    from personalscraper.dispatch.commit_record import Commit, Filing, facts_of

    medium = config.paths.staging_dir / "001-MOVIES" / "Inception (2010)"
    dest = Path("/Volumes/TMScratch-absent/films/Inception (2010)")
    if staged:
        medium.mkdir(parents=True)
        (medium / "f.mkv").write_bytes(b"\x00" * 9)
    cut = Filing(config.paths.data_dir, "tunnel-1")
    origin = facts_of(medium) or {"f.mkv": [9, 1, 2]}
    cut.write(Commit("new", medium, dest, dest.parent.parent / ".stage", None, {"f.mkv": 9}, origin=origin))
    cut.close()  # as its worker's death does

    with pytest.raises(RungBlocked) as blocked:
        _kernels(config).by_rung()[Rung.DISPATCH](_tunnel(None), medium)

    assert blocked.value.reason is BlockReason.CONTENT_MISSING
    assert blocked.value.details == {"path": str(dest), "volume": "/Volumes/TMScratch-absent"}


def test_a_relaunched_arrival_whose_folder_is_gone_ends_closed_not_blocked_again(
    config: Config, store_for_runs: tuple[AppStore, Path]
) -> None:
    """Row 529 (D6), through the runner: the second look at a vanished folder closes the tunnel, once."""
    from personalscraper.app.tunnels.model import TunnelState
    from personalscraper.app.tunnels.steps import TunnelRunContext, TunnelRunOutcome, run_tunnel

    store, data_dir = store_for_runs
    gone = config.paths.staging_dir / "002-TVSHOWS" / "Env100 Proof S04"
    store.tunnels.save(
        Tunnel(id=TunnelId("tunnel-gone"), created_at=1, updated_at=1, staging_path=str(gone), rung=Rung.SCRAPE)
    )
    context = TunnelRunContext(
        tunnels=store.tunnels,
        kernels={Rung.SCRAPE: _kernels(config).by_rung()[Rung.SCRAPE]},
        data_dir=data_dir,
        event_bus=EventBus(),
        writer_running=lambda: False,
    )

    assert run_tunnel(TunnelId("tunnel-gone"), context) is TunnelRunOutcome.CLOSED

    closed = store.tunnels.get(TunnelId("tunnel-gone"))
    assert closed is not None
    assert (closed.state, closed.closure_reason) == (TunnelState.CLOSED, ClosureReason.FILES_ABSENT)


def test_a_filed_medium_is_checked_for_a_missing_folder(config: Config) -> None:
    """K-9: a filed tunnel's library folder is checked as the staging's is: gone on a mounted volume, it closes."""
    filed = _tunnel(None)
    filed.filed_path = str(config.paths.staging_dir / "library" / "Gone (2010)")

    with pytest.raises(RungVanished) as vanished:
        _kernels(config).scrape(filed, Path(filed.filed_path))

    assert vanished.value.reason is ClosureReason.FILES_ABSENT


# ---------------------------------------------------------------------------
# scrape
# ---------------------------------------------------------------------------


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


def _scraped(monkeypatch: pytest.MonkeyPatch, result: ScrapeResult) -> None:
    """Make the scrape kernel's step return *result*.

    Args:
        monkeypatch: The test's monkeypatch.
        result: What ``scrape_item`` returns.
    """
    monkeypatch.setattr("personalscraper.scraper.run.open_scrape_context", _scrape_context)
    monkeypatch.setattr("personalscraper.scraper.run.scrape_item", lambda path, ctx: result)


@pytest.mark.parametrize("status", ["dismissed", "pending", None])
def test_a_folder_left_as_it_is_is_asked_afresh_once_a_journey_takes_it_up(
    config: Config, monkeypatch: pytest.MonkeyPatch, status: str | None
) -> None:
    """A dismissed decision is put again by the scrape a person asked for, and by no other.

    Args:
        config: The test's config.
        monkeypatch: The test's monkeypatch.
        status: Where the folder's decision stands; ``None`` for a folder with none.
    """
    medium = _folder(config, "001-MOVIES", "Unknown Film (2020)")
    contexts: list[MagicMock] = []

    def scraped(path: Path, ctx: MagicMock) -> ScrapeResult:
        """Keep the context the scrape was given.

        Args:
            path: The folder.
            ctx: The scrape's context.

        Returns:
            A scrape that ended well.
        """
        contexts.append(ctx)
        return ScrapeResult(media_path=path, media_type="movie", action="scraped")

    _scraped(monkeypatch, ScrapeResult(media_path=medium, media_type="movie", action="scraped"))
    monkeypatch.setattr("personalscraper.scraper.run.scrape_item", scraped)
    records = MagicMock()
    records.operator_choice.return_value = None
    records.of_folder.return_value = None if status is None else MagicMock(status=status, awaits_a_person=False)
    monkeypatch.setattr(EngineKernels, "_decisions", lambda self: records)

    _kernels(config).scrape(_tunnel(), medium)

    assert [context.reopens for context in contexts] == [status == "dismissed"]


def test_the_scrape_returns_the_renamed_medium(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """A scrape that renamed the folder hands the next rungs its new path."""
    medium = _folder(config, "001-MOVIES", "Inception 2010")
    renamed = medium.with_name("Inception (2010)")
    _scraped(monkeypatch, ScrapeResult(media_path=renamed, media_type="movie", action="scraped"))

    assert _kernels(config).scrape(_tunnel(), medium) == renamed


def test_what_a_passing_scrape_lacks_is_kept_on_its_journey(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """The medium goes on, and its journey keeps what was not put in place: it was dropped, and nobody knew."""
    medium = _folder(config, "001-MOVIES", "Inception (2010)")
    missing = StepReason(StepReasonCode.SCRAPE_IMAGE_MISSING, {"part": "landscape", "cause": "none"})
    stands_in = StepReason(StepReasonCode.SCRAPE_IMAGE_STAND_IN, {"part": "poster", "cause": "none"})
    result = ScrapeResult(media_path=medium, media_type="movie", action="scraped", reasons=[missing, stands_in])
    _scraped(monkeypatch, result)
    tunnel = _tunnel()

    assert _kernels(config).scrape(tunnel, medium) == medium
    assert [(one.code, one.params["name"], one.params["part"]) for one in tunnel.lacks] == [
        (StepReasonCode.SCRAPE_IMAGE_MISSING, "Inception (2010)", "landscape"),
        (StepReasonCode.SCRAPE_IMAGE_STAND_IN, "Inception (2010)", "poster"),
    ]

    result.reasons = []
    _kernels(config).scrape(tunnel, medium)
    assert tunnel.lacks == (), "the next scrape found all of it"


def test_an_image_not_put_in_place_is_said_by_the_card_and_never_hides_a_remark(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A season's thirty missing images are the card's; its unread season and its default category reach the history."""
    medium = _folder(config, "002-TVSHOWS", "Silo (2023)")
    images = [
        StepReason(StepReasonCode.SCRAPE_IMAGE_MISSING, {"part": "episode_image", "season": 1, "episode": number})
        for number in range(1, 31)
    ]
    others = [
        StepReason(StepReasonCode.SCRAPE_SEASON_UNREAD, {"season": 2}),
        StepReason(StepReasonCode.SCRAPE_CATEGORY_DEFAULTED, {"folder": "series"}),
    ]
    reasons = [*images, *others]
    _scraped(monkeypatch, ScrapeResult(media_path=medium, media_type="tvshow", action="scraped", reasons=reasons))
    monkeypatch.setattr(EngineKernels, "_keyed", lambda self, result: None)
    tunnel = _tunnel()

    _kernels(config).scrape(tunnel, medium)

    assert [one.code for one in tunnel.lacks] == [one.code for one in images]
    assert [one.code for one in remarks_of(config.paths.data_dir, tunnel.id)] == [one.code for one in others]


def test_a_failed_scrape_is_refused(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """A scrape error refuses the rung with the error."""
    medium = _folder(config, "001-MOVIES", "Inception (2010)")
    _scraped(monkeypatch, ScrapeResult(media_path=medium, media_type="movie", action="error", error="TMDB down"))

    with pytest.raises(RungRefused, match="TMDB down"):
        _kernels(config).scrape(_tunnel(), medium)


def test_a_special_filed_beside_another_is_said_in_the_history_once(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The library holds two specials of one number: the journey says it, beside what its scrape said, once."""
    medium = _folder(config, "002-TVSHOWS", "Silo (2023)")
    tunnel = _tunnel()
    unread = StepReason(StepReasonCode.SCRAPE_SEASON_UNREAD, {"season": 2})
    keep_remarks(config.paths.data_dir, tunnel.id, medium.name, [unread])
    beside = (("S00E02 - Opening.mkv", ("S00E02 - The Bride.mkv",)),)
    _filing(monkeypatch, DispatchResult(source=medium, action="merged", disk="disk_a", specials_kept=beside))

    _kernels(config).dispatch(tunnel, medium)
    _kernels(config).dispatch(tunnel, medium)

    [first, said] = remarks_of(config.paths.data_dir, tunnel.id)
    assert (first.code, said.code) == (unread.code, StepReasonCode.DISPATCH_SPECIAL_KEPT)
    assert (said.params["file"], said.params["files"]) == (beside[0][0], list(beside[0][1]))


def test_a_scrape_awaiting_a_decision_is_refused(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """A medium whose identity a decision must settle does not climb past the scrape."""
    medium = _folder(config, "001-MOVIES", "Inception (2010)")
    awaiting = ScrapeResult(
        media_path=medium, media_type="movie", action="queued_for_decision", decision_trigger="ambiguous"
    )
    _scraped(monkeypatch, awaiting)

    with pytest.raises(RungRefused, match="awaits a decision: ambiguous"):
        _kernels(config).scrape(_tunnel(), medium)


def test_a_scrape_that_passed_keeps_what_it_left_for_a_person(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """A subtitle it could not place is said of the journey; the next scrape's remarks replace it."""
    medium = _folder(config, "001-MOVIES", "Inception (2010)")
    left = StepReason(StepReasonCode.SCRAPE_SUBTITLE_LEFT, {"files": ["Subs/eng.srt"]})
    done = StepReason(StepReasonCode.SCRAPE_REPAIRED, {})
    tunnel = _tunnel()
    said = []
    for reasons in ([left, done], []):
        _scraped(monkeypatch, ScrapeResult(media_path=medium, media_type="movie", action="scraped", reasons=reasons))
        _kernels(config).scrape(tunnel, medium)
        said.append(remarks_of(config.paths.data_dir, tunnel.id))
    params = {"name": "Inception (2010)", "files": ["Subs/eng.srt"]}
    assert said == [(StepReason(left.code, params),), ()]


@pytest.mark.parametrize(
    ("category", "media_type", "nfo_name", "ids", "expected"),
    [
        ("001-MOVIES", "movie", "Dune (2021).nfo", {"tvdb": "290", "tmdb": "438631"}, "tmdb:438631"),
        ("002-TVSHOWS", "tvshow", "tvshow.nfo", {"tmdb": "125988", "tvdb": "403245"}, "tvdb:403245"),
        ("001-MOVIES", "movie", "Dune (2021).nfo", {"imdb": "tt1160419"}, "imdb:tt1160419"),
        ("001-MOVIES", "movie", "Dune (2021).nfo", {"imdb": "not-an-id"}, None),
        ("001-MOVIES", "movie", None, {}, None),
    ],
    ids=["film-by-tmdb", "show-by-tvdb", "imdb-alone", "no-key-from-a-malformed-id", "no-nfo"],
)
def test_the_scrape_names_the_tunnel_s_medium_from_the_nfo_it_left(
    config: Config,
    monkeypatch: pytest.MonkeyPatch,
    category: str,
    media_type: str,
    nfo_name: str | None,
    ids: dict[str, str],
    expected: str | None,
) -> None:
    """The tunnel's key is the wire form of the NFO's ids, a film's and a show's read by their own rule.

    Args:
        config: The test's config.
        monkeypatch: The test's monkeypatch.
        category: The medium's category folder.
        media_type: The scrape's media type.
        nfo_name: The NFO the scrape leaves, if any.
        ids: Its ids by provider.
        expected: The tunnel's key.
    """
    medium = _folder(config, category, "Dune (2021)")
    if nfo_name is not None:
        rows = "".join(f'<uniqueid type="{provider}">{value}</uniqueid>' for provider, value in ids.items())
        (medium / nfo_name).write_text(f"<nfo>{rows}</nfo>")
    _scraped(monkeypatch, ScrapeResult(media_path=medium, media_type=media_type, action="skipped_already_done"))
    tunnel = _tunnel()

    _kernels(config).scrape(tunnel, medium)

    assert tunnel.media_key == expected


def test_a_scrape_awaiting_a_decision_leaves_the_tunnel_unidentified(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An identity a decision has yet to settle is no identity: whatever NFO is there names nothing."""
    medium = _folder(config, "001-MOVIES", "Dune (2021)")
    (medium / "Dune (2021).nfo").write_text('<movie><uniqueid type="tmdb">438631</uniqueid></movie>')
    awaiting = ScrapeResult(
        media_path=medium, media_type="movie", action="queued_for_decision", decision_trigger="ambiguous"
    )
    _scraped(monkeypatch, awaiting)
    tunnel = _tunnel()

    with pytest.raises(RungRefused):
        _kernels(config).scrape(tunnel, medium)

    assert tunnel.media_key is None


# ---------------------------------------------------------------------------
# enforce, verify, trailers
# ---------------------------------------------------------------------------


def test_the_enforce_runs_on_the_medium_alone(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """The enforce is handed the medium as its one item, and the journal its removals are recorded in."""
    medium = _folder(config, "001-MOVIES", "Inception (2010)")
    items: list[Path | None] = []

    journals: list[DestructionPort | None] = []

    def _run_enforce(
        settings: Settings,
        cfg: Config,
        *,
        event_bus: EventBus,
        item: Path | None,
        destruction: DestructionPort | None,
    ) -> StepReport:
        items.append(item)
        journals.append(destruction)
        return StepReport(name="enforce")

    monkeypatch.setattr("personalscraper.enforce.run.run_enforce", _run_enforce)

    kernels = _kernels(config)
    assert kernels.enforce(_tunnel(), medium) is None
    assert items == [medium]
    assert journals == [kernels.destruction] and kernels.destruction is not None


def test_a_failed_enforce_is_refused(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """An enforce that failed on the medium refuses the rung."""
    medium = _folder(config, "001-MOVIES", "Inception (2010)")
    failed = StepReport(
        name="enforce",
        error_count=1,
        reasons=[
            StepReason(StepReasonCode.ENFORCE_NAME_SANITIZED, {"name": "a", "newName": "b"}),
            StepReason(StepReasonCode.ENFORCE_SANITIZE_FAILED, {"name": "a"}),
        ],
    )
    monkeypatch.setattr("personalscraper.enforce.run.run_enforce", lambda *args, **kwargs: failed)

    with pytest.raises(RungRefused, match=r"enforce failed: step\.enforce\.sanitize_failed$"):
        _kernels(config).enforce(_tunnel(), medium)


def test_a_blocked_medium_is_refused_at_the_verify(config: Config) -> None:
    """An unscraped movie (no NFO) does not verify: the rung is refused with its errors."""
    medium = _folder(config, "001-MOVIES", "Inception (2010)")

    with pytest.raises(RungRefused, match="verify blocked"):
        _kernels(config).verify(_tunnel(), medium)


def test_the_trailers_step_is_restricted_to_the_medium(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """The trailers step is handed the medium alone, as the one item it keeps."""
    medium = _folder(config, "001-MOVIES", "Inception (2010)")
    handed: list[list[Any]] = []

    def _run_trailers(cfg: Config, staging_dir: Path, verified: list[Any], **kwargs: object) -> StepReport:
        handed.append(verified)
        return StepReport(name="trailers")

    monkeypatch.setattr("personalscraper.trailers.step.run_trailers", _run_trailers)

    assert _kernels(config).trailers(_tunnel(), medium) is None
    assert [(item.path, item.status) for item in handed[0]] == [(medium, "success")]


@pytest.mark.parametrize(
    ("report", "obtained"),
    [
        (StepReport(name="trailers", counts={"downloaded": 1}), True),
        (StepReport(name="trailers", counts={"already_present": 1}), True),
        (StepReport(name="trailers", counts={"downloaded": 0}), True),  # nothing owed: it has its trailer
        (StepReport(name="trailers", status="skipped"), True),
        (StepReport(name="trailers", counts={"downloaded": 0, "no_trailer": 1}), False),
        (StepReport(name="trailers", counts={"deferred": 1}, status="partial"), False),
        (StepReport(name="trailers", status="error"), False),
    ],
)
def test_the_trailers_outcome_reaches_the_journey(
    config: Config, monkeypatch: pytest.MonkeyPatch, report: StepReport, obtained: bool
) -> None:
    """The report was thrown away, and the rung always said the trailer fetched."""
    medium = _folder(config, "001-MOVIES", "Inception (2010)")
    monkeypatch.setattr("personalscraper.trailers.step.run_trailers", lambda *_args, **_kwargs: report)

    with contextlib.nullcontext() if obtained else pytest.raises(RungWithout):
        _kernels(config).trailers(_tunnel(), medium)


def test_why_the_trailer_did_not_come_is_kept_until_the_next_look(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The report was thrown away with its reasons: the run page could not say them."""
    medium = _folder(config, "001-MOVIES", "Inception (2010)")
    why = StepReason(StepReasonCode.TRAILERS_MISSING, {"name": "Inception", "cause": "refused"})
    reports = [
        StepReport(name="trailers", counts={"deferred": 1}, reasons=[why]),
        StepReport(name="trailers", counts={"downloaded": 1}),
    ]
    monkeypatch.setattr("personalscraper.trailers.step.run_trailers", lambda *_args, **_kwargs: reports.pop(0))

    with pytest.raises(RungWithout):
        _kernels(config).trailers(_tunnel(), medium)
    assert trailer_remark_of(config.paths.data_dir, _tunnel().id) == (why,)

    _kernels(config).trailers(_tunnel(), medium)
    assert trailer_remark_of(config.paths.data_dir, _tunnel().id) == ()


# ---------------------------------------------------------------------------
# dispatch
# ---------------------------------------------------------------------------


class _Dispatched:
    """What the dispatch kernel's fakes saw."""

    def __init__(self) -> None:
        """Start empty."""
        self.verified_fix: list[bool] = []
        self.disk_lock: list[bool] = []
        self.maintained: list[list[DispatchResult]] = []


def _dispatching(
    monkeypatch: pytest.MonkeyPatch, medium: Path, *, status: str = "valid", action: str = "moved"
) -> _Dispatched:
    """Fake the verify, the dispatch and the post-dispatch maintenance the dispatch kernel runs.

    Args:
        monkeypatch: The test's monkeypatch.
        medium: The medium.
        status: The verify status at dispatch.
        action: The dispatch's action.

    Returns:
        What the fakes saw.
    """
    seen = _Dispatched()

    def _verify_one(path: Path, settings: Settings, cfg: Config, *, fix: bool, event_bus: EventBus) -> VerifyResult:
        seen.verified_fix.append(fix)
        return VerifyResult(media_path=path, media_type="movie", category="movies", status=status)

    def _dispatch_one(verified: VerifyResult, *args: object, disk_lock: bool, **kwargs: object) -> DispatchResult:
        seen.disk_lock.append(disk_lock)
        return DispatchResult(source=verified.media_path, action=action, disk="disk_a", reason="disk full")

    def _maintain(cfg: Config, results: list[DispatchResult], **kwargs: object) -> None:
        seen.maintained.append(results)

    monkeypatch.setattr("personalscraper.verify.run.verify_one", _verify_one)
    monkeypatch.setattr("personalscraper.dispatch.run.dispatch_one", _dispatch_one)
    monkeypatch.setattr("personalscraper.dispatch.post_maintenance.maybe_run_post_dispatch_maintenance", _maintain)
    return seen


def test_the_dispatch_files_the_medium_under_its_disk_lock(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """The medium is verified again without fixes, filed under its disk's lock, then maintained after."""
    medium = _folder(config, "001-MOVIES", "Inception (2010)")
    seen = _dispatching(monkeypatch, medium)

    assert _kernels(config).dispatch(_tunnel(), medium) is None
    assert seen.verified_fix == [False]
    assert seen.disk_lock == [True]
    assert [[r.action for r in results] for results in seen.maintained] == [["moved"]]


def test_the_dispatch_keeps_its_copy_s_progress_under_its_tunnel_and_none_after(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What the copy says is in ``app.db`` under the tunnel's id while it runs, and gone once it is filed."""
    medium = _folder(config, "001-MOVIES", "Inception (2010)")
    _dispatching(monkeypatch, medium)
    ensure_app_schema(config.app_db_path)

    def _rows() -> list[tuple[str, str, int]]:
        with sqlite3.connect(config.app_db_path) as conn:
            return conn.execute("SELECT owner, disk, bytes_total FROM filing_progress").fetchall()

    during: list[list[tuple[str, str, int]]] = []

    def _dispatch_one(verified: VerifyResult, *args: object, **kwargs: object) -> DispatchResult:
        with following_item(medium.name, EventBus()) as keep:
            announce_destination("disk_a", "movies/Inception (2010)", total=7, waits=lambda: False)
            during.append(_rows())
            keep()
        return DispatchResult(source=verified.media_path, action="moved", disk="disk_a")

    monkeypatch.setattr("personalscraper.dispatch.run.dispatch_one", _dispatch_one)
    tunnel = _tunnel()

    _kernels(config).dispatch(tunnel, medium)

    assert during == [[(str(tunnel.id), "disk_a", 7)]]
    assert _rows() == []


def test_a_medium_that_no_longer_verifies_is_not_dispatched(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """A medium blocked at the moment it would be filed is refused before any dispatch."""
    medium = _folder(config, "001-MOVIES", "Inception (2010)")
    seen = _dispatching(monkeypatch, medium, status="blocked")

    with pytest.raises(RungRefused, match="verify blocked at dispatch"):
        _kernels(config).dispatch(_tunnel(), medium)
    assert seen.disk_lock == []


def test_a_skipped_dispatch_is_refused_with_its_reason(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """A dispatch that filed nothing refuses the rung, and nothing is maintained after."""
    medium = _folder(config, "001-MOVIES", "Inception (2010)")
    seen = _dispatching(monkeypatch, medium, action="skipped")

    with pytest.raises(RungRefused, match="dispatch skipped: disk full"):
        _kernels(config).dispatch(_tunnel(), medium)
    assert seen.maintained == []


def test_a_filed_medium_passes_the_dispatch_when_its_maintenance_raises(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Filed, then the maintenance after raises: the rung still passes, so no resume re-dispatches it."""
    medium = _folder(config, "001-MOVIES", "Inception (2010)")
    seen = _dispatching(monkeypatch, medium)

    def _maintain(cfg: Config, results: list[DispatchResult], **kwargs: object) -> None:
        raise OSError("the library index is unreachable")

    monkeypatch.setattr("personalscraper.dispatch.post_maintenance.maybe_run_post_dispatch_maintenance", _maintain)

    assert _kernels(config).dispatch(_tunnel(), medium) is None
    assert seen.disk_lock == [True]


def test_a_filed_medium_has_its_catalogue_filled_after_its_maintenance(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The tunnel's dispatch asks for the filed show's catalogue, with what it filed, once maintained."""
    medium = _folder(config, "001-MOVIES", "Inception (2010)")
    seen = _dispatching(monkeypatch, medium)
    filled: list[tuple[tuple[object, ...], dict[str, object]]] = []

    def _fill(*args: object, **kwargs: object) -> None:
        filled.append((args, kwargs))

    monkeypatch.setattr("personalscraper.app.jobs.catalogue.fill_after_dispatch", _fill)
    kernels = _kernels(config)

    assert kernels.dispatch(_tunnel(), medium) is None
    assert len(filled) == 1
    args, kwargs = filled[0]
    assert args[:2] == (config, kernels.registry)
    assert args[2] == seen.maintained[0]
    assert kwargs == {"dry_run": False}


def test_a_filed_medium_has_its_quality_read_after_its_maintenance(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What was filed is read at once, the maintenance having put it in the index: not at the week's end."""
    medium = _folder(config, "001-MOVIES", "Inception (2010)")
    seen = _dispatching(monkeypatch, medium)
    read: list[tuple[object, int]] = []

    def _read(cfg: Config, destinations: object, **_: object) -> None:
        read.append((destinations, len(seen.maintained)))

    monkeypatch.setattr("personalscraper.dispatch.post_maintenance.read_filed_files", _read)

    assert _kernels(config).dispatch(_tunnel(), medium) is None
    assert read == [(collect_touched_destinations(seen.maintained[0]), 1)]


class _Filings:
    """The records of what is in place, in memory: read by the precedence, written per filed unit."""

    def __init__(self, *records: FiledRelease) -> None:
        """Hold *records*.

        Args:
            *records: The releases in place.
        """
        self.by_unit = {record.unit: record for record in records}
        self.recorded: list[FiledRelease] = []

    def filed(self, unit: FilingUnit) -> FiledRelease | None:
        """Read the release in place for a unit.

        Args:
            unit: The film or episode.

        Returns:
            Its record, or ``None``.
        """
        return self.by_unit.get(unit)

    def record_filed(self, release: FiledRelease) -> None:
        """Record a filing.

        Args:
            release: The record.
        """
        self.recorded.append(release)
        self.by_unit[release.unit] = release


def _filing(
    monkeypatch: pytest.MonkeyPatch, result: DispatchResult, *, media_type: str = "movie"
) -> tuple[list[object], _Dispatched]:
    """Fake the dispatch kernel's steps, the dispatch answering *result*, its precedence kept.

    A filed result is handed to the precedence, as the real dispatch hands it under the disk lock.

    Args:
        monkeypatch: The test's monkeypatch.
        result: What the dispatch answers.
        media_type: The medium's type as the verify reads it.

    Returns:
        The precedences the dispatch was handed, and what the other fakes saw.
    """
    seen = _dispatching(monkeypatch, result.source)
    handed: list[object] = []

    def _verify_one(path: Path, settings: Settings, cfg: Config, *, fix: bool, event_bus: EventBus) -> VerifyResult:
        return VerifyResult(media_path=path, media_type=media_type, category="movies", status="valid")

    def _dispatch_one(
        verified: VerifyResult, *args: object, precedence: object = None, **kwargs: object
    ) -> DispatchResult:
        handed.append(precedence)
        if isinstance(precedence, ReleasePrecedence) and result.action in {"moved", "replaced", "merged"}:
            precedence.filed(result)  # as the dispatch does, under the disk lock
        return result

    monkeypatch.setattr("personalscraper.verify.run.verify_one", _verify_one)
    monkeypatch.setattr("personalscraper.dispatch.run.dispatch_one", _dispatch_one)
    return handed, seen


def _chosen(**fields: object) -> Tunnel:
    """A tunnel identified, its release chosen at 100.

    Args:
        **fields: The fields that differ.

    Returns:
        The tunnel.
    """
    values: dict[str, object] = {
        "id": TunnelId("tunnel-1"),
        "created_at": 900,
        "updated_at": 900,
        "info_hash": _HASH,
        "media_key": "tmdb:438631",
        "release_name": "Dune.2021.1080p",
        "chosen_at": 100,
    }
    values.update(fields)
    return Tunnel(**values)  # type: ignore[arg-type]


def test_the_dispatch_hands_the_rule_bound_to_the_tunnels_release_and_records_the_film(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The dispatch gets the rule bound to the tunnel's key and choice date; the film filed is recorded."""
    medium = _folder(config, "001-MOVIES", "Dune (2021)")
    filings = _Filings(FiledRelease(FilingUnit("tvdb:1", 1, 1), TunnelId("t-other"), None, "Other.S01E01", 200, 210))
    handed, _ = _filing(monkeypatch, DispatchResult(source=medium, action="replaced", disk="disk_a"))
    kernels = replace(_kernels(config), filings=filings)

    assert kernels.dispatch(_chosen(), medium) is None

    (precedence,) = handed
    assert isinstance(precedence, ReleasePrecedence)
    assert (precedence.media_key, precedence.chosen_at) == ("tmdb:438631", 100)
    assert [
        (record.unit, record.tunnel_id, record.info_hash, record.release_name, record.chosen_at)
        for record in filings.recorded
    ] == [(FilingUnit("tmdb:438631"), TunnelId("tunnel-1"), _HASH, "Dune.2021.1080p", 100)]


def test_a_pack_records_every_episode_it_filed_and_none_it_left(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A show's filing is recorded per episode filed; the episode a later choice holds keeps its record."""
    medium = _folder(config, "001-MOVIES", "Silo (2023)")
    result = DispatchResult(
        source=medium, action="merged", disk="disk_a", episodes_filed=((1, 1), (1, 3)), kept_newer=((1, 2),)
    )
    filings = _Filings()
    _filing(monkeypatch, result, media_type="tvshow")
    tunnel = _chosen(media_key="tvdb:403245", release_name="Silo.S01.1080p")

    replace(_kernels(config), filings=filings).dispatch(tunnel, medium)

    assert [record.unit for record in filings.recorded] == [
        FilingUnit("tvdb:403245", 1, 1),
        FilingUnit("tvdb:403245", 1, 3),
    ]


@pytest.mark.parametrize(
    ("media_type", "result", "expected"),
    [
        pytest.param(
            "tvshow",
            DispatchResult(source=Path("Silo"), action="merged", episodes_filed=((1, 2), (1, 3)), kept_newer=((1, 1),)),
            (TunnelKind.SEASON, 1, None),
            id="pack-that-left-an-episode-to-a-later-choice",
        ),
        pytest.param(
            "tvshow",
            DispatchResult(source=Path("Silo"), action="merged", episodes_filed=((2, 4),)),
            (TunnelKind.EPISODE, 2, 4),
            id="episode",
        ),
        pytest.param(
            "movie", DispatchResult(source=Path("Dune"), action="replaced"), (TunnelKind.MOVIE, None, None), id="film"
        ),
    ],
)
def test_the_filing_tells_the_tunnel_what_its_release_carried(
    config: Config,
    monkeypatch: pytest.MonkeyPatch,
    media_type: str,
    result: DispatchResult,
    expected: tuple[TunnelKind, int | None, int | None],
) -> None:
    """A tunnel opened with no kind (a direct add) learns it from its filing: the card's « rangé » reads it (BK4)."""
    medium = _folder(config, "001-MOVIES", "Silo (2023)")
    _filing(monkeypatch, replace(result, source=medium), media_type=media_type)
    tunnel = _chosen(media_key="tvdb:403245" if media_type == "tvshow" else "tmdb:438631")
    assert (tunnel.kind, tunnel.season, tunnel.episode) == (None, None, None)

    replace(_kernels(config), filings=_Filings()).dispatch(tunnel, medium)

    assert (tunnel.kind, tunnel.season, tunnel.episode) == expected


@pytest.mark.parametrize(
    ("held", "media_type", "result", "expected"),
    [
        pytest.param(
            {"kind": TunnelKind.SEASON, "season": 7},
            "tvshow",
            DispatchResult(source=Path("Silo"), action="merged", episodes_filed=((1, 5),)),
            (TunnelKind.SEASON, 7, None),
            id="a-season-held-is-kept-over-one-episode-filed",
        ),
        pytest.param(
            {"kind": TunnelKind.EPISODE, "season": 3, "episode": 9},
            "tvshow",
            DispatchResult(source=Path("Silo"), action="merged", episodes_filed=((1, 5),)),
            (TunnelKind.EPISODE, 3, 9),
            id="an-episode-held-is-kept",
        ),
        pytest.param(
            {"kind": TunnelKind.EPISODE},
            "movie",
            DispatchResult(source=Path("Dune"), action="replaced"),
            (TunnelKind.EPISODE, None, None),
            id="a-kind-held-is-kept-for-a-film",
        ),
        pytest.param(
            {},
            "tvshow",
            DispatchResult(source=Path("Silo"), action="merged", episodes_filed=((1, 1),), kept_newer=((2, 1),)),
            (None, None, None),
            id="a-pack-over-several-seasons-names-none",
        ),
    ],
)
def test_the_filing_keeps_what_the_tunnel_holds_and_names_no_season_over_several(
    config: Config,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    held: dict[str, object],
    media_type: str,
    result: DispatchResult,
    expected: tuple[TunnelKind | None, int | None, int | None],
) -> None:
    """A kind, season or episode the tunnel already holds is kept; a filing over several seasons leaves it intact."""
    medium = _folder(config, "001-MOVIES", "Silo (2023)")
    _filing(monkeypatch, replace(result, source=medium), media_type=media_type)
    key = "tvdb:403245" if media_type == "tvshow" else "tmdb:438631"
    tunnel = _chosen(media_key=key, **held)

    with caplog.at_level(logging.ERROR, logger="app.tunnels.kernels"):
        replace(_kernels(config), filings=_Filings()).dispatch(tunnel, medium)

    assert (tunnel.kind, tunnel.season, tunnel.episode) == expected
    # A learning that raised would be swallowed as an unrecorded filing: it must not have run into an error.
    assert [record for record in caplog.records if record.name == "app.tunnels.kernels"] == []


def test_a_superseded_dispatch_ends_the_rung_with_its_winner_and_records_nothing(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A later choice holds the place: the rung is superseded by its winner, nothing recorded, nothing maintained."""
    medium = _folder(config, "001-MOVIES", "Dune (2021)")
    filings = _Filings()
    _, seen = _filing(monkeypatch, DispatchResult(source=medium, action="superseded", winner="Dune.2021.2160p.WEB"))

    with pytest.raises(RungSuperseded) as superseded:
        replace(_kernels(config), filings=filings).dispatch(_chosen(), medium)

    assert superseded.value.winner == "Dune.2021.2160p.WEB"
    assert filings.recorded == []
    assert seen.maintained == []


class _FailingFilings(_Filings):
    """Records that cannot be written: ``app.db`` busy or its disk full."""

    def record_filed(self, release: FiledRelease) -> None:
        """Refuse the write.

        Args:
            release: The record.

        Raises:
            sqlite3.OperationalError: Always.
        """
        raise sqlite3.OperationalError("database is locked")


def test_a_filed_medium_passes_the_dispatch_when_its_record_cannot_be_written(
    config: Config, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Filed, then the record write fails: the rung passes, the failure logged, the maintenance still runs."""
    medium = _folder(config, "001-MOVIES", "Dune (2021)")
    _, seen = _filing(monkeypatch, DispatchResult(source=medium, action="replaced", disk="disk_a"))

    with caplog.at_level(logging.ERROR, logger="app.tunnels.kernels"):
        assert replace(_kernels(config), filings=_FailingFilings()).dispatch(_chosen(), medium) is None

    assert [
        dict(record.msg)["event"]
        for record in caplog.records
        if record.name == "app.tunnels.kernels" and isinstance(record.msg, dict)
    ] == ["tunnel.filed_record_failed"]
    assert [[result.action for result in results] for results in seen.maintained] == [["replaced"]]


@pytest.mark.parametrize(
    ("tunnel", "with_filings"),
    [(_chosen(), False), (_chosen(media_key=None), True), (_chosen(chosen_at=None), True)],
    ids=["no-records", "not-identified", "no-choice-date"],
)
def test_without_its_records_key_or_date_the_dispatch_files_as_today(
    config: Config, monkeypatch: pytest.MonkeyPatch, tunnel: Tunnel, with_filings: bool
) -> None:
    """No records, or a tunnel with no key or no choice date: no precedence handed, nothing recorded.

    Args:
        config: The test's config.
        monkeypatch: The test's monkeypatch.
        tunnel: The tunnel.
        with_filings: Whether the kernels hold the records.
    """
    medium = _folder(config, "001-MOVIES", "Dune (2021)")
    filings = _Filings()
    handed, _ = _filing(monkeypatch, DispatchResult(source=medium, action="moved", disk="disk_a"))
    kernels = replace(_kernels(config), filings=filings if with_filings else None)

    kernels.dispatch(tunnel, medium)

    assert handed == [None]
    assert filings.recorded == []


# ---------------------------------------------------------------------------
# open_engine_kernels
# ---------------------------------------------------------------------------


def test_the_kernels_open_over_the_step_boundary_and_close_with_it(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The boundary is opened with the torrent client and the live feed, and closed once the block ends."""
    opened: list[dict[str, object]] = []
    closed: list[bool] = []
    app = SimpleNamespace(
        config=config,
        settings=Settings(),
        event_bus=EventBus(),
        provider_registry=MagicMock(),
        torrent_client=None,
        acquire=None,
        decisions=None,
        destruction=None,
    )

    @contextmanager
    def _boundary(cfg: Config, settings: Settings, **kwargs: object) -> Iterator[SimpleNamespace]:
        opened.append(kwargs)
        yield app
        closed.append(True)

    monkeypatch.setattr("personalscraper.cli_helpers.per_step_boundary", _boundary)

    with open_engine_kernels(config, Settings()) as kernels:
        assert set(kernels) == set(Rung) - {Rung.PLEX}
        assert closed == []

    assert opened == [{"build_torrent_client": True, "torrent_client_awaited": True, "stream_events": True}]
    assert closed == [True]


def test_with_a_plex_token_the_plex_rung_has_a_kernel(config: Config) -> None:
    """With a server to check, every rung has a kernel, the last one Plex's."""
    kernels = replace(_kernels(config), settings=Settings(plex_token="token"))

    assert set(kernels.by_rung()) == set(Rung)
    assert isinstance(kernels.by_rung()[Rung.PLEX], PlexMatchRung)


def test_the_dispatch_keeps_the_folder_it_filed_into(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """The Plex check reads the filed folder: the dispatch keeps it on the tunnel."""
    medium = _folder(config, "001-MOVIES", "Dune (2021)")
    filed = config.paths.staging_dir.parent / "disk_a" / "movies" / "Dune (2021)"
    _filing(monkeypatch, DispatchResult(source=medium, destination=filed, action="moved", disk="disk_a"))
    tunnel = _chosen()

    _kernels(config).dispatch(tunnel, medium)

    assert tunnel.filed_path == str(filed)


def test_a_filed_journey_lacks_only_what_its_library_folder_lacks(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The filing kept the library's real poster: the card said it was missing."""
    medium = _folder(config, "001-MOVIES", "Dune (2021)")
    filed = config.paths.staging_dir.parent / "disk_a" / "movies" / "Dune (2021)"
    filed.mkdir(parents=True)
    (filed / "Dune.mkv").write_bytes(b"video")
    (filed / "folder.jpg").write_bytes(jpeg())
    (filed / "Dune-landscape.jpg").write_bytes(stand_in())
    _filing(monkeypatch, DispatchResult(source=medium, destination=filed, action="moved", disk="disk_a"))
    tunnel = _chosen()
    named = {"name": "Dune (2021)", "cause": "none"}
    other = StepReason(StepReasonCode.SCRAPE_NFO_FAILED, {"name": "Dune (2021)", "errorClass": "OSError"})
    tunnel.lacks = (
        StepReason(StepReasonCode.SCRAPE_IMAGE_MISSING, {**named, "part": "poster"}),
        StepReason(StepReasonCode.SCRAPE_IMAGE_MISSING, {**named, "part": "landscape"}),
        other,
    )

    _kernels(config).dispatch(tunnel, medium)

    assert tunnel.lacks == (
        StepReason(StepReasonCode.SCRAPE_IMAGE_STAND_IN, {**named, "part": "landscape"}),
        other,
    )


def test_the_kernels_events_are_pushed_while_they_are_open(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """The tunnel worker's bus carries the push relay (K5), closed with the kernels."""
    client = MagicMock()
    app = SimpleNamespace(
        config=config,
        settings=Settings(),
        event_bus=EventBus(),
        provider_registry=MagicMock(),
        torrent_client=client,
        acquire=None,
        decisions=None,
        destruction=None,
    )
    attached: list[object] = []
    handle = MagicMock()
    monkeypatch.setattr(
        "personalscraper.app.notifications.wiring.attach_push_relay",
        lambda config, settings, bus, **kw: attached.append((bus, kw["torrent_client"])) or handle,
    )

    @contextmanager
    def _boundary(cfg: Config, settings: Settings, **kwargs: object) -> Iterator[SimpleNamespace]:
        yield app

    monkeypatch.setattr("personalscraper.cli_helpers.per_step_boundary", _boundary)

    with open_engine_kernels(config, Settings()):
        assert attached == [(app.event_bus, client)]
        handle.close.assert_not_called()

    handle.close.assert_called_once_with()


# ---------------------------------------------------------------------------
# the refusals the engine composed carry a code the interface words
# ---------------------------------------------------------------------------


def _refusing_a_torrent_still_downloading(config: Config, monkeypatch: pytest.MonkeyPatch) -> Callable[[], object]:
    """A torrent the client holds, not completed: not removed, so the ingest refuses rather than closes.

    Args:
        config: The test's config.
        monkeypatch: The test's monkeypatch.

    Returns:
        The call that refuses.
    """
    client = _client("b" * 40)
    client.get_by_hashes.return_value = [SimpleNamespace(hash=_HASH)]
    return lambda: _kernels(config, client).ingest(_tunnel(), None)


def _refusing_ingest_of_a_failed_transfer(config: Config, monkeypatch: pytest.MonkeyPatch) -> Callable[[], object]:
    """A torrent whose transfer failed.

    Args:
        config: The test's config.
        monkeypatch: The test's monkeypatch.

    Returns:
        The call that refuses.
    """
    failed = IngestOutcome(OutcomeKind.FAILED, reason="copy failed")
    monkeypatch.setattr("personalscraper.ingest.ingest.ingest_one", lambda torrent, ctx: failed)
    return lambda: _kernels(config, _client(_HASH)).ingest(_tunnel(), None)


def _refusing_sort(config: Config, monkeypatch: pytest.MonkeyPatch) -> Callable[[], object]:
    """A medium the sorter does not move.

    Args:
        config: The test's config.
        monkeypatch: The test's monkeypatch.

    Returns:
        The call that refuses.
    """
    medium = _folder(config, "097-TEMP", "Inception.2010.1080p.BluRay.x264")
    failed = MagicMock(status="error", message="disk read failed", source=medium, error_class="OSError")
    monkeypatch.setattr("personalscraper.sorter.run.sort_one", lambda *args, **kwargs: failed)
    return lambda: _kernels(config).sort(_tunnel(), medium)


def _refusing_clean(config: Config, monkeypatch: pytest.MonkeyPatch) -> Callable[[], object]:
    """A medium whose clean reports a problem.

    Args:
        config: The test's config.
        monkeypatch: The test's monkeypatch.

    Returns:
        The call that refuses.
    """
    medium = _folder(config, "001-MOVIES", "Inception (2010)")
    report = StepReport(
        name="clean", error_count=1, reasons=[StepReason(StepReasonCode.ENFORCE_SANITIZE_FAILED, {"name": "a"})]
    )
    cleaned = SimpleNamespace(report=report, folder=medium)
    monkeypatch.setattr("personalscraper.process.run.clean_item", lambda *args, **kwargs: cleaned)
    return lambda: _kernels(config).clean(_tunnel(), medium)


def _refusing_scrape(config: Config, monkeypatch: pytest.MonkeyPatch) -> Callable[[], object]:
    """A scrape that ended in error.

    Args:
        config: The test's config.
        monkeypatch: The test's monkeypatch.

    Returns:
        The call that refuses.
    """
    medium = _folder(config, "001-MOVIES", "Inception (2010)")
    _scraped(monkeypatch, ScrapeResult(media_path=medium, media_type="movie", action="error", error="TMDB down"))
    return lambda: _kernels(config).scrape(_tunnel(), medium)


def _refusing_enforce(config: Config, monkeypatch: pytest.MonkeyPatch) -> Callable[[], object]:
    """An enforce that failed on the medium.

    Args:
        config: The test's config.
        monkeypatch: The test's monkeypatch.

    Returns:
        The call that refuses.
    """
    medium = _folder(config, "001-MOVIES", "Inception (2010)")
    failed = StepReport(
        name="enforce",
        error_count=1,
        reasons=[StepReason(StepReasonCode.ENFORCE_SANITIZE_FAILED, {"name": "a"})],
    )
    monkeypatch.setattr("personalscraper.enforce.run.run_enforce", lambda *args, **kwargs: failed)
    return lambda: _kernels(config).enforce(_tunnel(), medium)


def _refusing_verify(config: Config, monkeypatch: pytest.MonkeyPatch) -> Callable[[], object]:
    """A medium that does not verify.

    Args:
        config: The test's config.
        monkeypatch: The test's monkeypatch.

    Returns:
        The call that refuses.
    """
    medium = _folder(config, "001-MOVIES", "Inception (2010)")
    blocked = VerifyResult(
        media_path=medium, media_type="movie", category="movies", status="blocked", error_codes=["no_empty_dirs"]
    )
    monkeypatch.setattr("personalscraper.verify.run.verify_one", lambda *args, **kwargs: blocked)
    return lambda: _kernels(config).verify(_tunnel(), medium)


def _refusing_verify_at_dispatch(config: Config, monkeypatch: pytest.MonkeyPatch) -> Callable[[], object]:
    """A medium that no longer verifies when it would be filed.

    Args:
        config: The test's config.
        monkeypatch: The test's monkeypatch.

    Returns:
        The call that refuses.
    """
    medium = _folder(config, "001-MOVIES", "Inception (2010)")
    blocked = VerifyResult(
        media_path=medium, media_type="movie", category="movies", status="blocked", error_codes=["no_empty_dirs"]
    )
    monkeypatch.setattr("personalscraper.verify.run.verify_one", lambda *args, **kwargs: blocked)
    return lambda: _kernels(config).dispatch(_tunnel(), medium)


def _refusing_dispatch(config: Config, monkeypatch: pytest.MonkeyPatch) -> Callable[[], object]:
    """A dispatch that filed nothing.

    Args:
        config: The test's config.
        monkeypatch: The test's monkeypatch.

    Returns:
        The call that refuses.
    """
    medium = _folder(config, "001-MOVIES", "Inception (2010)")
    _dispatching(monkeypatch, medium, action="skipped")
    return lambda: _kernels(config).dispatch(_tunnel(), medium)


def _refusing_plex(config: Config, monkeypatch: pytest.MonkeyPatch) -> Callable[[], object]:
    """A tunnel with no filed folder to check in Plex.

    Args:
        config: The test's config.
        monkeypatch: The test's monkeypatch.

    Returns:
        The call that refuses.
    """
    return lambda: PlexMatchRung(MagicMock())(_tunnel(), None)


_REFUSALS = [
    (_refusing_plex, RunErrorCode.NO_FILED_FOLDER, {}),
    (lambda config, mp: lambda: _kernels(config).ingest(_tunnel(), None), RunErrorCode.NO_TORRENT_CLIENT, {}),
    (
        _refusing_a_torrent_still_downloading,
        RunErrorCode.TORRENT_NOT_COMPLETED,
        {"hash": _HASH},
    ),
    (
        _refusing_ingest_of_a_failed_transfer,
        RunErrorCode.INGEST_REFUSED,
        {"kind": "failed", "reason": "copy failed"},
    ),
    (_refusing_sort, RunErrorCode.SORT_REFUSED, {"status": "error", "detail": "disk read failed"}),
    (_refusing_clean, RunErrorCode.CLEAN_FAILED, {"problems": "step.enforce.sanitize_failed"}),
    (_refusing_scrape, RunErrorCode.SCRAPE_FAILED, {"error": "TMDB down"}),
    (_refusing_enforce, RunErrorCode.ENFORCE_FAILED, {"problems": "step.enforce.sanitize_failed"}),
    (_refusing_verify, RunErrorCode.VERIFY_BLOCKED, {"status": "blocked", "checks": "no_empty_dirs"}),
    (
        _refusing_verify_at_dispatch,
        RunErrorCode.VERIFY_BLOCKED_AT_DISPATCH,
        {"status": "blocked", "checks": "no_empty_dirs"},
    ),
    (_refusing_dispatch, RunErrorCode.DISPATCH_REFUSED, {"action": "skipped", "reason": "disk full"}),
    (lambda config, mp: lambda: _kernels(config).clean(_tunnel(), None), RunErrorCode.NO_MEDIUM, {}),
]


@pytest.mark.parametrize(("scenario", "code", "params"), _REFUSALS, ids=[case[1].value for case in _REFUSALS])
def test_each_refusal_the_engine_composed_carries_its_code_and_facts(
    config: Config,
    monkeypatch: pytest.MonkeyPatch,
    scenario: Callable[[Config, pytest.MonkeyPatch], Callable[[], object]],
    code: RunErrorCode,
    params: dict[str, str | int],
) -> None:
    """The refusals the run page printed in English carry the code its words are keyed by, with their facts."""
    refuse = scenario(config, monkeypatch)

    with pytest.raises(RungRefused) as refused:
        refuse()

    assert (refused.value.code, refused.value.params) == (code, params)


@pytest.mark.parametrize(
    ("scenario", "reason"),
    [
        (lambda config, mp: lambda: _kernels(config).ingest(_tunnel(), None), StepReasonCode.INGEST_NO_TORRENT_CLIENT),
        (_refusing_a_torrent_still_downloading, StepReasonCode.INGEST_TORRENT_NOT_COMPLETED),
    ],
)
def test_a_refused_ingest_says_why_where_the_journey_is_read(
    config: Config,
    monkeypatch: pytest.MonkeyPatch,
    scenario: Callable[[Config, pytest.MonkeyPatch], Callable[[], object]],
    reason: StepReasonCode,
) -> None:
    """The run's page named the cause, and the card of the same medium said only that the step failed.

    Args:
        config: The test's config.
        monkeypatch: The test's monkeypatch.
        scenario: The refusal.
        reason: What the card words.
    """
    refuse = scenario(config, monkeypatch)

    with pytest.raises(RungRefused) as refused:
        refuse()

    assert refused.value.step_reason == StepReason(reason)


@pytest.mark.parametrize(
    ("status", "fields", "reason"),
    [
        (
            "error",
            {"error_class": "PermissionError", "code": None},
            StepReason(StepReasonCode.SORT_FAILED, {"name": "Inception.2010", "errorClass": "PermissionError"}),
        ),
        (
            "skipped",
            {"error_class": None, "code": StepReasonCode.SORT_ALREADY_EXISTS},
            StepReason(StepReasonCode.SORT_ALREADY_EXISTS, {"name": "Inception.2010"}),
        ),
    ],
)
def test_a_refused_sort_says_why_where_the_journey_is_read(
    config: Config,
    monkeypatch: pytest.MonkeyPatch,
    status: str,
    fields: dict[str, object],
    reason: StepReason,
) -> None:
    """The sorter knew why, and the card said only that the step failed.

    Args:
        config: The test's config.
        monkeypatch: The test's monkeypatch.
        status: What the sorter answered.
        fields: What it said beside.
        reason: What the card words.
    """
    medium = _folder(config, "097-TEMP", "Inception.2010")
    answer = MagicMock(status=status, message="refused", source=medium, **fields)
    monkeypatch.setattr("personalscraper.sorter.run.sort_one", lambda *args, **kwargs: answer)

    with pytest.raises(RungRefused) as refused:
        _kernels(config).sort(_tunnel(), medium)

    assert refused.value.step_reason == reason


def test_a_failed_enforce_says_its_first_problem_where_the_journey_is_read(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its report named the file, and the card said only that the step failed."""
    refuse = _refusing_enforce(config, monkeypatch)

    with pytest.raises(RungRefused) as refused:
        refuse()

    assert refused.value.step_reason == StepReason(StepReasonCode.ENFORCE_SANITIZE_FAILED, {"name": "a"})


@pytest.mark.parametrize("scenario", [_refusing_verify, _refusing_verify_at_dispatch])
def test_a_verification_that_refuses_names_the_checks_it_failed_as_the_journey_reads_them(
    config: Config,
    monkeypatch: pytest.MonkeyPatch,
    scenario: Callable[[Config, pytest.MonkeyPatch], Callable[[], object]],
) -> None:
    """The card said « Vérification a échoué » and no reason: the refusal carried none it could word.

    Args:
        config: The test's config.
        monkeypatch: The test's monkeypatch.
        scenario: The refusal.
    """
    refuse = scenario(config, monkeypatch)

    with pytest.raises(RungRefused) as refused:
        refuse()

    assert refused.value.step_reason == StepReason(
        StepReasonCode.VERIFY_BLOCKED, {"name": "Inception (2010)", "checks": ["no_empty_dirs"]}
    )


def test_a_destination_the_sandbox_guard_refused_is_marked_beside_its_reason(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The sandbox guard's refusal adds ``refusal: outside_sandbox`` beside the raw reason, kept as it is (row 718)."""
    medium = _folder(config, "001-MOVIES", "Invented Film (2031)")
    _dispatching(monkeypatch, medium)
    monkeypatch.setattr(
        "personalscraper.dispatch.run.dispatch_one",
        lambda verified, *args, **kwargs: DispatchResult(
            source=verified.media_path,
            action="error",
            reason="Sandbox guard refused the destination: outside",
            step_reason=StepReason(StepReasonCode.DISPATCH_DESTINATION_REFUSED, {"name": "Invented Film (2031)"}),
        ),
    )

    with pytest.raises(RungRefused) as refused:
        _kernels(config).dispatch(_tunnel(), medium)

    assert refused.value.code is RunErrorCode.DISPATCH_REFUSED
    assert refused.value.params == {
        "action": "error",
        "reason": "Sandbox guard refused the destination: outside",
        "refusal": "outside_sandbox",
    }


def test_a_disk_pulled_out_in_the_middle_of_the_copy_is_waited_for(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The copy failed because its disk went: the journey waits for it by its name, and is not a person's to lift."""
    medium = _folder(config, "001-MOVIES", "Inception (2010)")
    _dispatching(monkeypatch, medium)
    disk = config.disks[0]
    dest = disk.path / "films" / "Inception (2010)"
    monkeypatch.setattr("personalscraper.dispatch.disk_scanner._volume_is_mounted", lambda path: path != disk.path)
    monkeypatch.setattr(
        "personalscraper.dispatch.run.dispatch_one",
        lambda verified, *args, **kwargs: DispatchResult(
            source=verified.media_path, destination=dest, disk=disk.id, action="error"
        ),
    )

    with pytest.raises(RungBlocked) as blocked:
        _kernels(config).dispatch(_tunnel(), medium)

    assert blocked.value.reason is BlockReason.CONTENT_MISSING
    assert blocked.value.details == {"disk": disk.id, "disk_state": "absent", "failed_copies": 1}


def test_a_filing_whose_disk_came_back_already_is_queued_again(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """Its renames failed half way, the record there: the next execution finishes them, no person has to."""
    from personalscraper.app.tunnels.steps import PlacementChanged
    from personalscraper.dispatch.commit_record import Commit, Filing

    medium = _folder(config, "001-MOVIES", "Inception (2010)")
    _dispatching(monkeypatch, medium)
    monkeypatch.setattr("personalscraper.dispatch.disk_scanner._volume_is_mounted", lambda path: True)
    disk = config.disks[0].path
    disk.mkdir(parents=True, exist_ok=True)
    dest = disk / "films" / "Inception (2010)"

    def failing(verified: object, *args: object, **kwargs: object) -> DispatchResult:
        """Write the filing down, then fail among its renames."""
        filing = Filing(config.paths.data_dir, "tunnel-1")
        filing.write(Commit("new", medium, dest, disk / ".stage", None, {"f.mkv": 9}))
        filing.close()
        return DispatchResult(source=medium, destination=dest, action="error")

    monkeypatch.setattr("personalscraper.dispatch.run.dispatch_one", failing)

    with pytest.raises(PlacementChanged) as waits:
        _kernels(config).dispatch(_tunnel(), medium)

    assert waits.value.folder == dest


def test_a_cut_filing_another_worker_has_leaves_the_journey_queued(config: Config) -> None:
    """The execution stops on the held folder, tried again: the tunnel is neither closed nor blocked."""
    from personalscraper.app.tunnels.steps import PlacementChanged
    from personalscraper.dispatch.commit_record import Commit, Filing

    disk = config.disks[0].path
    disk.mkdir(parents=True, exist_ok=True)
    medium, dest = config.paths.staging_dir / "001-MOVIES" / "Inception (2010)", disk / "films" / "Inception (2010)"
    held = Filing(config.paths.data_dir, "tunnel-1")
    held.write(Commit("new", medium, dest, disk / ".stage", None, {"f.mkv": 9}))
    try:
        with (
            patch("personalscraper.dispatch.commit_record.is_mounted", return_value=True),
            pytest.raises(PlacementChanged) as waits,
        ):
            _kernels(config).by_rung()[Rung.DISPATCH](_tunnel(None), medium)
    finally:
        held.forget()

    assert waits.value.folder == dest


def test_a_dispatch_refused_with_no_reason_never_words_none(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """A dispatch that filed nothing and gave no reason hands the sentence a worded fact, not « None »."""
    medium = _folder(config, "001-MOVIES", "Inception (2010)")
    _dispatching(monkeypatch, medium)
    monkeypatch.setattr(
        "personalscraper.dispatch.run.dispatch_one",
        lambda verified, *args, **kwargs: DispatchResult(source=verified.media_path, action="error", reason=None),
    )

    with pytest.raises(RungRefused) as refused:
        _kernels(config).dispatch(_tunnel(), medium)

    assert refused.value.code is RunErrorCode.DISPATCH_REFUSED
    assert refused.value.params == {"action": "error", "reason": "unspecified"}


def test_a_dispatch_skip_keeps_the_step_reason_it_gave(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """The refusal carries the dispatch's own reason beside the raw line, its facts and its cause (row 949)."""
    medium = _folder(config, "001-MOVIES", "Inception (2010)")
    _dispatching(monkeypatch, medium)
    said = StepReason(StepReasonCode.DISPATCH_IDENTITY_UNVERIFIED, {"name": "Inception (2010)", "cause": "no_id"})
    monkeypatch.setattr(
        "personalscraper.dispatch.run.dispatch_one",
        lambda verified, *args, **kwargs: DispatchResult(
            source=verified.media_path, action="skipped", reason="Replace blocked: raw English", step_reason=said
        ),
    )

    with pytest.raises(RungRefused) as refused:
        _kernels(config).dispatch(_tunnel(), medium)

    assert refused.value.step_reason == said
    assert refused.value.params == {"action": "skipped", "reason": "Replace blocked: raw English"}


def test_a_dispatch_that_gave_no_step_reason_says_the_filing_failed(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no reason of its own, the refusal says the batch's « filing failed » for the folder (row 949)."""
    medium = _folder(config, "001-MOVIES", "Inception (2010)")
    _dispatching(monkeypatch, medium)
    monkeypatch.setattr(
        "personalscraper.dispatch.run.dispatch_one",
        lambda verified, *args, **kwargs: DispatchResult(
            source=verified.media_path, action="error", reason="rsync died"
        ),
    )

    with pytest.raises(RungRefused) as refused:
        _kernels(config).dispatch(_tunnel(), medium)

    assert refused.value.step_reason == StepReason(StepReasonCode.DISPATCH_FAILED, {"name": "Inception (2010)"})


def _filed_tunnel(path: Path) -> Tunnel:
    """A tunnel whose dispatch filed its medium at *path*.

    Args:
        path: The library folder.

    Returns:
        The tunnel.
    """
    return Tunnel(id=TunnelId("tunnel-filed"), created_at=900, updated_at=900, info_hash=_HASH, filed_path=str(path))


def test_a_filed_medium_on_a_volume_not_mounted_blocks_content_missing(config: Config) -> None:
    """K-9: « Corriger » on a filed medium whose disk is not mounted waits for the remount; nothing is written.

    Before: a filed medium was never checked, and the forced scrape recreated its folder under the mount point.
    """
    library = Path("/Volumes/TMScratch-absent/Films/Monster (2023)")
    kernels = replace(_kernels(config), mounted=lambda volume: False)

    with pytest.raises(RungBlocked) as blocked:
        kernels.scrape(_filed_tunnel(library), library)

    assert blocked.value.reason is BlockReason.CONTENT_MISSING
    assert blocked.value.details == {"path": str(library), "volume": "/Volumes/TMScratch-absent"}


def test_a_filed_medium_whose_folder_is_gone_closes_files_absent(config: Config, tmp_path: Path) -> None:
    """K-9: the filed medium's library folder gone from a volume that is there: the same answer as the staged case."""
    gone = tmp_path / "disk_a" / "Films" / "Monster (2023)"

    with pytest.raises(RungVanished) as vanished:
        _kernels(config).scrape(_filed_tunnel(gone), gone)

    assert vanished.value.reason is ClosureReason.FILES_ABSENT
    assert not gone.exists()
