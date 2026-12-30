"""A video whose size on the disk is not the one the torrent client lists: held at the ingest, resumed by itself."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import qbittorrentapi

from personalscraper.api._contracts import ApiError
from personalscraper.api.torrent import TorrentAuthError, TorrentClientError, TorrentUnreachableError
from personalscraper.api.torrent.qbittorrent import QBitClient
from personalscraper.app.tunnels.blocks import step_reason_kept
from personalscraper.app.tunnels.lifts import LiftWatch
from personalscraper.app.tunnels.model import BlockReason, Resumes, Rung, TunnelState
from personalscraper.app.tunnels.probes import EngineLiftProbes
from personalscraper.app.tunnels.service import TunnelService
from personalscraper.app.tunnels.steps import TunnelRunOutcome
from personalscraper.core.event_bus import EventBus
from personalscraper.ingest.ingest import cut_video
from personalscraper.reports.reasons import StepReasonCode
from tests.dispatch.test_filing_precedence import config, disk
from tests.unit.app.supervisor.test_tunnel_lane import _ADMIN
from tests.unit.app.tunnels.test_cut_arrivals import _FILM, _World, world

__all__ = ["config", "disk", "world"]

_WHOLE = 4096
_SILENT = TorrentUnreachableError(provider="qbittorrent", http_status=0, message="connection refused")


class _Listing(MagicMock):
    """A client that gives the sizes of its files, as the real one does."""

    def whole_files(self, info_hash: str) -> list[tuple[str, int]]:
        """List what the test said.

        Args:
            info_hash: The torrent.

        Returns:
            Each file's path and size.
        """
        return self.sizes(info_hash)


def _listing(one: _World, *files: tuple[str, int], refused: Exception | None = None) -> None:
    """Have a client that lists these files as whole hold the world's torrent.

    Args:
        one: The world.
        *files: Each file's name and size.
        refused: What it raises instead.
    """
    client = _Listing()
    client.sizes.return_value = list(files)
    client.sizes.side_effect = refused
    for name in ("get_completed", "get_by_hashes", "delete"):
        getattr(client, name).side_effect = getattr(one.client, name).side_effect
    client.get_content_path.return_value = one.download
    client.is_seeding.return_value = True
    one.client = client


@pytest.mark.parametrize("case", ["film-folder", "film-file"])
def test_a_video_cut_on_the_disk_is_held_then_goes_on_by_itself(world: Callable[[str], _World], case: str) -> None:
    """Even by 2 %: nothing is copied nor deleted, its reason is said, and no hand is needed once it is whole."""
    one = world(case)
    [video] = [one.download] if one.download.is_file() else one.download.iterdir()
    video.write_bytes(b"0" * (_WHOLE * 98 // 100))
    _listing(one, (str(video.relative_to(one.download.parent)), _WHOLE))

    assert one.run() is TunnelRunOutcome.BLOCKED

    stopped = one.journey()
    reason = step_reason_kept(stopped.block_details)
    assert reason is not None and reason.code is StepReasonCode.INGEST_SIZE_DIFFERS
    assert (reason.params["file"], stopped.rung) == (video.name, Rung.INGEST)
    assert video.stat().st_size == _WHOLE * 98 // 100
    assert list((one.config.paths.staging_dir / "097-TEMP").iterdir()) == []

    service = TunnelService(store=one.store, event_bus=EventBus(), clock=lambda: 5000.0)
    watch = LiftWatch(one.store.tunnels, resume=lambda tunnel: service.lift(_ADMIN, tunnel))
    probes = EngineLiftProbes(one.config, torrent_client=one.client, registry=None)
    assert watch.tick(probes, 5000) == [], "still cut: it waits"
    video.write_bytes(b"0" * _WHOLE)
    assert watch.tick(probes, 5000) == [stopped.id]
    assert one.journey().state is TunnelState.QUEUED
    assert one.run() is TunnelRunOutcome.DONE
    one.assert_sorted()


def test_a_video_cut_on_the_disk_may_be_given_up(world: Callable[[str], _World]) -> None:
    """« Abandon » ends its journey with nothing moved, and nothing resumes it once the file is whole."""
    one = world("film-folder")
    video = one.download / f"{_FILM}.mkv"
    video.write_bytes(b"0" * 7)
    _listing(one, (f"{_FILM}/{_FILM}.mkv", _WHOLE))
    one.run()
    service = TunnelService(store=one.store, event_bus=EventBus(), clock=lambda: 5000.0)

    assert service.abandon_filed(_ADMIN, one.journey().id).state is TunnelState.DONE

    assert video.read_bytes() == b"0" * 7 and one.listed == [one.torrent]
    video.write_bytes(b"0" * _WHOLE)
    watch = LiftWatch(one.store.tunnels, resume=lambda tunnel: service.lift(_ADMIN, tunnel))
    assert watch.tick(EngineLiftProbes(one.config, torrent_client=one.client, registry=None), 5000) == []


@pytest.mark.parametrize(
    "told", ["not-complete", "checking", "nothing-listed", "not-on-the-disk", "refused", "silent", "silent-after"]
)
def test_a_client_that_checks_the_files_again_lifts_nothing(world: Callable[[str], _World], told: str) -> None:
    """Nothing says the sizes differ, and nothing says the file is whole: the hold waits for that proof.

    Lifted there, the ingest refused a torrent not completed, and nothing ever resumed the journey.
    """
    one = world("film-folder")
    video = one.download / f"{_FILM}.mkv"
    video.write_bytes(b"0" * (_WHOLE // 2))
    listed = (f"{_FILM}/{_FILM}.mkv", _WHOLE)
    _listing(one, listed)
    assert one.run() is TunnelRunOutcome.BLOCKED
    video.write_bytes(b"0" * _WHOLE)
    service = TunnelService(store=one.store, event_bus=EventBus(), clock=lambda: 5000.0)
    watch = LiftWatch(one.store.tunnels, resume=lambda tunnel: service.lift(_ADMIN, tunnel))
    probes = EngineLiftProbes(one.config, torrent_client=one.client, registry=None)
    if told == "not-complete":
        one.client.get_completed.side_effect = lambda: []
        one.client.sizes.return_value = []
    elif told == "checking":
        one.torrent.progress = 0.4
    elif told == "nothing-listed":
        one.client.sizes.return_value = []
    elif told == "not-on-the-disk":
        one.client.sizes.return_value = [listed, (f"{_FILM}/another.mkv", 7)]
    elif told == "silent":
        one.client.get_completed.side_effect = _SILENT
    else:
        gone = ApiError(provider="qbittorrent", http_status=404, message="gone")
        one.client.sizes.side_effect = gone if told == "refused" else _SILENT

    assert watch.tick(probes, 5000) == []
    assert one.journey().state is TunnelState.BLOCKED

    one.torrent.progress = 1.0
    _listing(one, listed)
    probes = EngineLiftProbes(one.config, torrent_client=one.client, registry=None)
    one.client.get_completed.side_effect = lambda: list(one.listed)
    assert watch.tick(probes, 5000) == [one.journey().id]


@pytest.mark.parametrize(
    "listed",
    [
        [(f"{_FILM}/{_FILM}.mkv", _WHOLE)],
        [(f"{_FILM}/{_FILM}.mkv", _WHOLE), (f"{_FILM}/{_FILM}.nfo", 7)],
        [(f"{_FILM}/another.mkv", 7)],
        [],
    ],
    ids=["whole", "a-file-that-is-no-video", "a-file-not-there", "nothing-listed"],
)
def test_nothing_else_is_a_doubt(world: Callable[[str], _World], listed: list[tuple[str, int]]) -> None:
    """The sizes agree, or nothing says they do not: the release goes on."""
    one = world("film-folder")
    (one.download / f"{_FILM}.nfo").write_text("other")
    _listing(one, *listed)

    assert one.run() is TunnelRunOutcome.DONE


def test_a_client_that_does_not_give_the_sizes_concludes_nothing(world: Callable[[str], _World]) -> None:
    """Refused, or a client with no such answer: the release goes on."""
    one = world("film-folder")
    _listing(one, refused=ApiError(provider="qbittorrent", http_status=404, message="gone"))

    assert one.run() is TunnelRunOutcome.DONE


@pytest.mark.parametrize(
    "raised",
    [_SILENT, TorrentAuthError(provider="qbittorrent", http_status=401, message="bad login")],
    ids=["silent", "sign-in-refused"],
)
def test_a_client_silent_when_asked_the_sizes_is_waited_for(
    world: Callable[[str], _World], raised: TorrentClientError
) -> None:
    """A wait on the client, which resumes by itself: never a stop for a hand, and nothing is copied."""
    one = world("film-folder")
    _listing(one, refused=raised)

    assert one.run() is TunnelRunOutcome.BLOCKED

    stopped = one.journey()
    assert (stopped.block_reason, stopped.resumes) == (BlockReason.CLIENT_UNREACHABLE, Resumes.AUTO)
    assert list((one.config.paths.staging_dir / "097-TEMP").iterdir()) == []


def test_a_file_left_out_of_the_download_is_not_listed_as_whole() -> None:
    """One deselected, or still coming, is on the disk with any size."""
    client = QBitClient.__new__(QBitClient)
    client._client = MagicMock()
    client._client.torrents_files.return_value = [
        {"name": "F/film.mkv", "size": 10, "priority": 1, "progress": 1},
        {"name": "F/left-out.mkv", "size": 20, "priority": 0, "progress": 0.4},
        {"name": "F/coming.mkv", "size": 30, "priority": 1, "progress": 0.99},
        {"name": "F/unsaid.mkv", "size": 40},
    ]

    assert client.whole_files("a" * 40) == [("F/film.mkv", 10)]


@pytest.mark.parametrize(
    ("answered", "raised"),
    [
        (qbittorrentapi.APIConnectionError("refused"), TorrentUnreachableError),
        (qbittorrentapi.LoginFailed("bad login"), TorrentAuthError),
        (qbittorrentapi.NotFound404Error("gone"), ApiError),
    ],
    ids=["silent", "sign-in-refused", "torrent-gone"],
)
def test_what_qbittorrent_answers_instead_of_the_files_is_told_apart(
    answered: Exception, raised: type[ApiError]
) -> None:
    """Silent or refusing, it is waited for; a torrent it no longer knows is no silence of its own."""
    client = QBitClient.__new__(QBitClient)
    client._client = MagicMock()
    client._client.torrents_files.side_effect = answered

    with pytest.raises(ApiError) as said:
        client.whole_files("a" * 40)

    assert type(said.value) is raised


@pytest.mark.parametrize("content", ["F/film.mkv", "F", "."], ids=["the-file-itself", "its-folder", "no-folder"])
def test_the_file_is_found_wherever_the_client_says_the_content_is(tmp_path: Path, content: str) -> None:
    """A folder of one file is given as the file itself; a torrent saved with no folder, as its save path."""
    client = _Listing()
    client.sizes.return_value = [("film.mkv" if content == "." else "F/film.mkv", 10)]
    video = tmp_path / client.sizes.return_value[0][0]
    video.parent.mkdir(exist_ok=True)
    video.write_bytes(b"0" * 9)

    assert cut_video(client, "a" * 40, tmp_path / content) == video
    video.write_bytes(b"0" * 10)
    assert cut_video(client, "a" * 40, tmp_path / content) is None
