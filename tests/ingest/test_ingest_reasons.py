"""Every text the ingest step writes comes with its code, one test per code."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from personalscraper.api.torrent._errors import TorrentAuthError, TorrentLockoutError, TorrentUnreachableError
from personalscraper.conf.models.api_config import TorrentClientEntry, TorrentConfig
from personalscraper.core.delete_permit import ObligationState, SeedObligationChecker
from personalscraper.core.event_bus import EventBus
from personalscraper.ingest.ingest import run_ingest
from personalscraper.models import StepReport
from personalscraper.reports.reasons import PROBLEM_CODES, StepReason, StepReasonCode
from tests.ingest.test_ingest import _make_config, _make_torrent

#: An exception message that must reach the text only, never a parameter.
_SECRET = "https://client.invalid/?token=x"


@pytest.fixture
def tracker(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Replace the ingest tracker with one that has ingested nothing.

    Args:
        monkeypatch: Pytest's patcher.

    Returns:
        The tracker the step will use.
    """
    fake = MagicMock()
    fake.is_ingested.return_value = False
    monkeypatch.setattr("personalscraper.ingest.ingest.IngestTracker", lambda *_a: fake)
    return fake


@pytest.fixture
def transfer(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Replace the transfer with one that succeeds.

    Args:
        monkeypatch: Pytest's patcher.

    Returns:
        The transfer the step will call.
    """
    fake = MagicMock(return_value=True)
    monkeypatch.setattr("personalscraper.ingest.ingest.transfer_torrent", fake)
    return fake


def _client(tmp_path: Path, *names: str, seeding: bool = True, missing: tuple[str, ...] = ()) -> MagicMock:
    """Build a client holding one completed torrent per name.

    Args:
        tmp_path: The test's directory.
        names: The torrents' names.
        seeding: Whether the client says they seed (copy) or not (move).
        missing: The names whose content is not on disk.

    Returns:
        The client.
    """
    sources = {}
    for name in names:
        sources[name] = tmp_path / "complete" / name
        if name not in missing:
            sources[name].mkdir(parents=True)
            (sources[name] / "file.mkv").write_bytes(b"\x00" * 100)
    client = MagicMock()
    client.get_completed.return_value = [_make_torrent(name, f"hash-{name}") for name in names]
    client.get_all_hashes.return_value = {f"hash-{name}" for name in names}
    client.get_content_path.side_effect = lambda torrent: sources[torrent.name]
    client.is_seeding.return_value = seeding
    return client


def _run(tmp_path: Path, client: MagicMock | None, seed_checker: SeedObligationChecker | None = None) -> StepReport:
    """Run the ingest step on *client*.

    Args:
        tmp_path: The staging root.
        client: The torrent client, or ``None`` for none configured.
        seed_checker: What is known of each torrent's seed, or ``None`` for nothing known.

    Returns:
        The step's report.
    """
    return run_ingest(
        MagicMock(),
        config=_make_config(tmp_path),
        event_bus=EventBus(),
        torrent_client=client,
        seed_checker=seed_checker,
    )


class _FreeChecker:
    """A seed checker that knows every torrent's obligation is over: ingest moves a torrent not seeding."""

    def obligation_state(self, torrent: object) -> ObligationState:
        """Answer FREE whatever the torrent."""
        return ObligationState.FREE


def test_a_copy_gives_its_code(tmp_path: Path, tracker: MagicMock, transfer: MagicMock) -> None:
    """A seeding torrent's copy."""
    report = _run(tmp_path, _client(tmp_path, "A"))

    assert report.details == []
    assert report.reasons == [StepReason(StepReasonCode.INGEST_COPIED, {"name": "A"})]


def test_a_move_gives_its_code(tmp_path: Path, tracker: MagicMock, transfer: MagicMock) -> None:
    """A stopped torrent's move."""
    report = _run(tmp_path, _client(tmp_path, "A", seeding=False), _FreeChecker())

    assert report.details == []
    assert report.reasons == [StepReason(StepReasonCode.INGEST_MOVED, {"name": "A"})]


def test_a_copy_whose_seed_is_unknown_gives_its_code(tmp_path: Path, tracker: MagicMock, transfer: MagicMock) -> None:
    """Audit A1: a stopped torrent whose obligation nobody can tell is copied, and the reason says why."""
    report = _run(tmp_path, _client(tmp_path, "A", seeding=False))

    assert transfer.call_args[1].get("copy") is True
    assert report.reasons == [StepReason(StepReasonCode.INGEST_COPIED_OBLIGATION_UNKNOWN, {"name": "A"})]


def test_an_orphan_entry_names_its_path_inside_the_staging(tmp_path: Path, tracker: MagicMock) -> None:
    """The recorded destination is gone: the parameter is its path under the staging root."""
    gone = tmp_path / "001-MOVIES" / "Lost (2024)"
    tracker.is_ingested.return_value = True
    tracker.get_entry.return_value = {"dest_path": str(gone)}

    report = _run(tmp_path, _client(tmp_path, "Lost"))

    assert report.warnings == []
    assert report.reasons == [
        StepReason(StepReasonCode.INGEST_ORPHAN_ENTRY, {"name": "Lost", "path": "001-MOVIES/Lost (2024)"})
    ]


def test_a_missing_content_gives_its_code(tmp_path: Path, tracker: MagicMock, transfer: MagicMock) -> None:
    """One of two torrents has no content on disk."""
    report = _run(tmp_path, _client(tmp_path, "A", "Gone", missing=("Gone",)))

    assert report.reasons == [
        StepReason(StepReasonCode.INGEST_COPIED, {"name": "A"}),
        StepReason(StepReasonCode.INGEST_CONTENT_MISSING, {"name": "Gone"}),
    ]


def test_all_contents_missing_gives_its_code(tmp_path: Path, tracker: MagicMock) -> None:
    """Every torrent lacks its content: the escalation says how many."""
    report = _run(tmp_path, _client(tmp_path, "Gone", missing=("Gone",)))

    assert report.reasons == [
        StepReason(StepReasonCode.INGEST_CONTENT_MISSING, {"name": "Gone"}),
        StepReason(StepReasonCode.INGEST_ALL_CONTENT_MISSING, {"count": 1}),
    ]


def test_no_room_gives_its_code(tmp_path: Path, tracker: MagicMock, monkeypatch: pytest.MonkeyPatch) -> None:
    """The staging disk is too full."""
    monkeypatch.setattr("personalscraper.ingest.ingest._check_disk_space", lambda *_a: False)

    report = _run(tmp_path, _client(tmp_path, "A"))

    assert report.warnings == []
    assert report.reasons == [StepReason(StepReasonCode.INGEST_INSUFFICIENT_SPACE, {"name": "A"})]


def test_a_torrent_left_in_the_client_gives_its_code(tmp_path: Path, tracker: MagicMock, transfer: MagicMock) -> None:
    """The move worked, the client's removal did not: the class only."""
    client = _client(tmp_path, "A", seeding=False)
    client.delete.side_effect = RuntimeError(_SECRET)

    report = _run(tmp_path, client, _FreeChecker())

    assert report.warnings == []
    assert _SECRET not in repr(report)
    assert report.reasons == [
        StepReason(StepReasonCode.INGEST_MOVED, {"name": "A"}),
        StepReason(StepReasonCode.INGEST_CLIENT_REMOVAL_FAILED, {"name": "A", "errorClass": "RuntimeError"}),
    ]


def test_a_failed_transfer_gives_its_code(tmp_path: Path, tracker: MagicMock, transfer: MagicMock) -> None:
    """The transfer answers no."""
    transfer.return_value = False

    report = _run(tmp_path, _client(tmp_path, "A"))

    assert report.details == []
    assert report.reasons == [StepReason(StepReasonCode.INGEST_TRANSFER_FAILED, {"name": "A"})]


def test_a_failed_item_gives_its_class(tmp_path: Path, tracker: MagicMock, transfer: MagicMock) -> None:
    """One torrent raises: its message is in the log, never in the report."""
    transfer.side_effect = OSError(_SECRET)

    report = _run(tmp_path, _client(tmp_path, "A"))

    assert report.details == []
    assert _SECRET not in repr(report.reasons)
    assert report.reasons == [StepReason(StepReasonCode.INGEST_ITEM_FAILED, {"name": "A", "errorClass": "OSError"})]


def test_an_abort_gives_its_code(tmp_path: Path, tracker: MagicMock, transfer: MagicMock) -> None:
    """Two identical errors stop the batch."""
    transfer.side_effect = OSError(_SECRET)

    report = _run(tmp_path, _client(tmp_path, "A", "B", "C"))

    assert report.reasons == [
        StepReason(StepReasonCode.INGEST_ITEM_FAILED, {"name": "A", "errorClass": "OSError"}),
        StepReason(StepReasonCode.INGEST_ITEM_FAILED, {"name": "B", "errorClass": "OSError"}),
        StepReason(StepReasonCode.INGEST_ABORTED, {"count": 2, "errorClass": "OSError"}),
    ]


def test_no_torrent_client_gives_its_code(tmp_path: Path) -> None:
    """A client is asked for by the configuration and none was built: an error."""
    report = _run(tmp_path, None)

    assert report.error_count == 1
    assert report.reasons == [StepReason(StepReasonCode.INGEST_NO_TORRENT_CLIENT)]


@pytest.mark.parametrize(
    "torrent",
    [
        TorrentConfig(),
        TorrentConfig(active="qbittorrent", clients={"qbittorrent": TorrentClientEntry(enabled=False)}),
    ],
    ids=["none_active", "active_switched_off"],
)
def test_a_client_switched_off_is_a_state_not_an_error(tmp_path: Path, torrent: TorrentConfig) -> None:
    """Row 1003: nobody asked a client to answer, so a run with none has nothing to ingest and no error."""
    config = _make_config(tmp_path)
    config.torrent = torrent

    report = run_ingest(MagicMock(), config=config, event_bus=EventBus(), torrent_client=None)

    assert (report.error_count, report.success_count, report.skip_count) == (0, 0, 0)
    assert report.reasons == [StepReason(StepReasonCode.INGEST_CLIENT_OFF)]
    assert StepReasonCode.INGEST_CLIENT_OFF not in PROBLEM_CODES


def test_a_client_asked_for_and_not_built_is_still_an_error(tmp_path: Path) -> None:
    """An enabled client the composition did not hand over is a defect to see, never « off »."""
    config = _make_config(tmp_path)
    config.torrent = TorrentConfig(active="qbittorrent", clients={"qbittorrent": TorrentClientEntry()})

    report = run_ingest(MagicMock(), config=config, event_bus=EventBus(), torrent_client=None)

    assert report.error_count == 1
    assert report.reasons == [StepReason(StepReasonCode.INGEST_NO_TORRENT_CLIENT)]


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (
            TorrentLockoutError(provider="qbittorrent", http_status=0, message=_SECRET),
            StepReason(StepReasonCode.INGEST_CLIENT_LOCKED_OUT),
        ),
        (
            TorrentAuthError(provider="qbittorrent", http_status=403, message=_SECRET),
            StepReason(StepReasonCode.INGEST_CLIENT_AUTH_REFUSED, {"status": 403}),
        ),
        (
            TorrentUnreachableError(provider="qbittorrent", http_status=0, message=_SECRET),
            StepReason(StepReasonCode.INGEST_CLIENT_UNREACHABLE),
        ),
        (RuntimeError(_SECRET), StepReason(StepReasonCode.INGEST_FAILED, {"errorClass": "RuntimeError"})),
    ],
    ids=["locked_out", "auth_refused", "unreachable", "unexpected"],
)
def test_a_client_that_does_not_answer_gives_its_code(tmp_path: Path, error: Exception, reason: StepReason) -> None:
    """The listing fails: the code says how, with none of the message."""
    client = MagicMock()
    client.get_completed.side_effect = error

    report = _run(tmp_path, client)

    assert report.error_count == 1
    assert report.details == []
    assert _SECRET not in repr(report)
    assert report.reasons == [reason]
