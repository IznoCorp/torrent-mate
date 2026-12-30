"""Unit tests for the engine's lift probes, :class:`EngineLiftProbes` (K4b P9).

Fakes for the torrent client, the provider registry and the disks: each probe is one read of the
world, and a service that does not answer reads « not lifted ».
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import requests

from personalscraper.api.metadata.registry._errors import UnknownProviderError
from personalscraper.api.torrent._errors import TorrentUnreachableError
from personalscraper.app.tunnels.model import BlockReason
from personalscraper.app.tunnels.probes import PROBE_TITLE, EngineLiftProbes
from personalscraper.conf.models.config import Config
from personalscraper.core._contracts import ApiError, CircuitOpenError
from personalscraper.dispatch.disk_scanner import DiskStatus
from tests.fixtures.config import CANONICAL_STAGING_DIRS


@pytest.fixture
def config(tmp_path: Path) -> Config:
    """A config with its staging and two disks under ``tmp_path``.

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
            "disks": [
                {"id": "disk_a", "path": str(tmp_path / "disk_a"), "categories": ["movies"]},
                {"id": "disk_b", "path": str(tmp_path / "disk_b"), "categories": ["movies", "tv_shows"]},
            ],
            "staging_dirs": [s.model_dump() for s in CANONICAL_STAGING_DIRS],
        }
    )


def _probes(config: Config, *, client: object | None = None, registry: object | None = None) -> EngineLiftProbes:
    """The probes over fakes.

    Args:
        config: The test's config.
        client: The torrent client.
        registry: The provider registry.

    Returns:
        The probes.
    """
    return EngineLiftProbes(
        config,
        torrent_client=client,  # type: ignore[arg-type]
        registry=registry,  # type: ignore[arg-type]
        mounted=lambda volume: volume == "/Volumes/A",
    )


def test_the_client_answers_when_it_lists_its_hashes(config: Config) -> None:
    """One listing: answered, the client is back."""
    client = MagicMock()
    client.get_all_hashes.return_value = set()

    assert _probes(config, client=client).answering(BlockReason.CLIENT_UNREACHABLE, None) is True
    client.get_all_hashes.assert_called_once_with()


def test_the_client_does_not_answer_when_unreachable_or_absent(config: Config) -> None:
    """The client raising its unreachable error, or no client built: not answering."""
    client = MagicMock()
    client.get_all_hashes.side_effect = TorrentUnreachableError(provider="qbittorrent", http_status=0, message="x")

    assert _probes(config, client=client).answering(BlockReason.CLIENT_UNREACHABLE, None) is False
    assert _probes(config).answering(BlockReason.CLIENT_UNREACHABLE, None) is False


def test_a_provider_answers_when_one_search_returns(config: Config) -> None:
    """The provider's one search returns: it answers."""
    provider = MagicMock()
    registry = MagicMock()
    registry.get.return_value = provider

    assert _probes(config, registry=registry).answering(BlockReason.PROVIDER_UNREACHABLE, "tmdb") is True
    registry.get.assert_called_once_with("tmdb")
    provider.search.assert_called_once_with(PROBE_TITLE)


@pytest.mark.parametrize(
    "error",
    [
        ApiError(provider="tmdb", http_status=503, message="unavailable"),
        ApiError(provider="tmdb", http_status=429, message="too many"),
        requests.exceptions.JSONDecodeError("Expecting value", "<html>", 0),
        ApiError(provider="tmdb", http_status=0, message="timed out"),
        CircuitOpenError("tmdb", 30.0),
        OSError("connection refused"),
    ],
)
def test_a_provider_whose_search_fails_does_not_answer(config: Config, error: Exception) -> None:
    """A timeout, an open circuit, a refused connection: not answering.

    Args:
        config: The test's config.
        error: What the search raises.
    """
    registry = MagicMock()
    registry.get.return_value.search.side_effect = error

    assert _probes(config, registry=registry).answering(BlockReason.PROVIDER_UNREACHABLE, "tmdb") is False


def test_a_provider_the_registry_does_not_hold_does_not_answer(config: Config) -> None:
    """An unknown provider, or no registry: not answering."""
    registry = MagicMock()
    registry.get.side_effect = UnknownProviderError("nope")

    assert _probes(config, registry=registry).answering(BlockReason.PROVIDER_UNREACHABLE, "nope") is False
    assert _probes(config).answering(BlockReason.PROVIDER_UNREACHABLE, "tmdb") is False


def test_a_tracker_answering_lifts_tracker_unreachable(config: Config) -> None:
    """``tracker_unreachable`` lifts when the engine's health record says the tracker answers (K5 P11)."""
    asked: list[str] = []

    def answering(name: str) -> bool:
        asked.append(name)
        return name == "c411"

    probes = EngineLiftProbes(
        config,
        torrent_client=None,
        registry=None,
        tracker_answering=answering,
    )

    assert probes.answering(BlockReason.TRACKER_UNREACHABLE, "c411") is True
    assert probes.answering(BlockReason.TRACKER_UNREACHABLE, "draupnirr") is False
    assert asked == ["c411", "draupnirr"]


def test_a_tracker_block_with_no_subject_or_no_health_reads_not_lifted(config: Config) -> None:
    """No tracker named, or no health record to read: the block waits rather than resuming blind."""
    probes = EngineLiftProbes(config, torrent_client=None, registry=None, tracker_answering=lambda name: True)

    assert probes.answering(BlockReason.TRACKER_UNREACHABLE, None) is False
    assert _probes(config).answering(BlockReason.TRACKER_UNREACHABLE, "c411") is False


def test_a_service_with_no_probe_yet_reads_not_lifted(config: Config) -> None:
    """No rung blocks on a tracker yet, and Plex has no probe without a token: neither resumes blind."""
    probes = _probes(config, client=MagicMock(), registry=MagicMock())

    assert probes.answering(BlockReason.TRACKER_UNREACHABLE, "c411") is False
    assert probes.answering(BlockReason.PLEX_UNREACHABLE, None) is False


def test_a_volume_is_read_on_the_mount_probe(config: Config) -> None:
    """The mount probe answers per volume."""
    probes = _probes(config)

    assert probes.mounted("/Volumes/A") is True
    assert probes.mounted("/Volumes/B") is False


def test_the_space_reading_holds_the_staging_and_each_disk(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """The staging's free bytes, each disk's free GB (an unmounted one at 0), and each category's disks."""
    config.paths.staging_dir.mkdir(parents=True)
    statuses = {"disk_a": (120.0, True), "disk_b": (900.0, False)}

    def _status(disk: object) -> DiskStatus:
        free, mounted = statuses[disk.id]  # type: ignore[attr-defined]
        return DiskStatus(config=disk, free_space_gb=free, is_mounted=mounted)  # type: ignore[arg-type]

    monkeypatch.setattr("personalscraper.dispatch.disk_scanner.get_disk_status", _status)

    reading = _probes(config).space()

    assert reading.staging_free_bytes > 0
    assert reading.disk_free_gb == {"disk_a": 120.0, "disk_b": 0.0}
    assert reading.category_disks == {"movies": ("disk_a", "disk_b"), "tv_shows": ("disk_b",)}


def test_the_space_reading_carries_the_floors_the_config_holds_now(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The lift compares the room with these floors, not with the need a block recorded when it was set."""
    config.paths.staging_dir.mkdir(parents=True)
    config.thresholds.min_free_space_disk_gb = 42.5
    config.thresholds.min_free_space_staging_gb = 7
    monkeypatch.setattr(
        "personalscraper.dispatch.disk_scanner.get_disk_status",
        lambda disk: DiskStatus(config=disk, free_space_gb=1.0, is_mounted=True),  # type: ignore[arg-type]
    )

    reading = _probes(config).space()

    assert reading.min_free_disk_gb == 42.5
    assert reading.min_free_staging_gb == 7


def test_the_ratio_floor_is_the_global_one_the_config_holds_now_whatever_the_tracker(tmp_path: Path) -> None:
    """Every lift reads ``ingest.min_ratio`` alone: a tracker's ``min_ratio`` is its obligations' floor (826/832)."""
    config = Config.model_validate(
        {
            "paths": {
                "torrent_complete_dir": str(tmp_path / "torrents"),
                "staging_dir": str(tmp_path / "staging"),
                "data_dir": str(tmp_path / ".data"),
            },
            "disks": [{"id": "disk_a", "path": str(tmp_path / "disk_a"), "categories": ["movies"]}],
            "staging_dirs": [s.model_dump() for s in CANONICAL_STAGING_DIRS],
            "ingest": {"min_ratio": 0.25},
            "tracker": {
                "providers": {
                    "own": {
                        "enabled": True,
                        "economy": {"target_ratio": 3.0, "min_ratio": 2.0, "min_seed_time": "72h"},
                    },
                    "default": {"enabled": True, "economy": {"target_ratio": 3.0, "min_seed_time": "72h"}},
                }
            },
        }
    )
    probes = _probes(config)

    assert probes.ratio_floor("own") == 0.25
    assert probes.ratio_floor("default") == 0.25
    assert probes.ratio_floor("gone") == 0.25
    assert probes.ratio_floor(None) == 0.25


def test_the_ratios_are_one_client_call(config: Config) -> None:
    """Every waiting torrent's ratio from one ``get_by_hashes``; a ratio never read reads 0."""
    client = MagicMock()
    client.get_by_hashes.return_value = [SimpleNamespace(hash="h1", ratio=1.5), SimpleNamespace(hash="h2", ratio=None)]

    assert _probes(config, client=client).ratios(frozenset({"h1", "h2", "h3"})) == {"h1": 1.5, "h2": 0.0}
    client.get_by_hashes.assert_called_once_with({"h1", "h2", "h3"})


def test_the_ratios_cannot_be_read_without_a_client(config: Config) -> None:
    """No client: the ratio probe fails, so the lift watch keeps the blocks."""
    with pytest.raises(RuntimeError):
        _probes(config).ratios(frozenset({"h1"}))


def test_the_torrents_still_held_are_one_client_call(config: Config) -> None:
    """The torrents the client holds, whatever their category, from one ``get_by_hashes``."""
    client = MagicMock()
    client.get_by_hashes.return_value = [SimpleNamespace(hash="h1", ratio=1.5)]

    assert _probes(config, client=client).held(frozenset({"h1", "h2"})) == frozenset({"h1"})
    client.get_by_hashes.assert_called_once_with({"h1", "h2"})


def test_the_torrents_held_cannot_be_read_without_a_client(config: Config) -> None:
    """No client: nothing can be known gone, so the lift watch ends no hand block."""
    with pytest.raises(RuntimeError):
        _probes(config).held(frozenset({"h1"}))


@pytest.mark.parametrize(("sections", "answers"), [([MagicMock()], True), ([], False)])
def test_plex_answers_when_a_fresh_client_lists_its_sections(
    config: Config, sections: list[object], answers: bool
) -> None:
    """Each probe builds its own client: one kept would answer from its section cache.

    Args:
        config: The test's config.
        sections: What the server lists.
        answers: Whether it reads as answering.
    """
    built: list[MagicMock] = []

    def plex() -> MagicMock:
        """Build a client.

        Returns:
            It.
        """
        client = MagicMock()
        client.sections.return_value = sections
        built.append(client)
        return client

    probes = EngineLiftProbes(config, torrent_client=None, registry=None, plex=plex)

    assert [probes.answering(BlockReason.PLEX_UNREACHABLE, None) for _ in range(2)] == [answers, answers]
    assert len(built) == 2
