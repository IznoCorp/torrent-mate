"""A filing stopped by the state of a disk waits for that disk, and starts again a bounded number of times.

The dispatch itself is the real one where its judgement is what is proved (the disk absent while the medium may
be there, the medium held elsewhere); its result is given where only what follows is.
"""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from personalscraper.api.torrent._errors import TorrentAuthError, TorrentUnreachableError
from personalscraper.app.tunnels import disk_waits
from personalscraper.app.tunnels.blocks import RungBlocked, RungRefused
from personalscraper.app.tunnels.disk_waits import MAX_FAILED_COPIES, library_away, library_wait, staging_wait
from personalscraper.app.tunnels.kernels import EngineKernels
from personalscraper.app.tunnels.model import BlockDetails, BlockReason, LiftedBlock, Rung, Tunnel, TunnelId
from personalscraper.app.tunnels.probes import EngineLiftProbes
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.dispatch_marks import MERGE_BACKUP_NAME
from personalscraper.core.event_bus import EventBus
from personalscraper.dispatch import commit_record, disk_scanner
from personalscraper.dispatch._types import DispatchResult
from personalscraper.dispatch.crash_recovery import dispatch_tmp_dir
from personalscraper.reports.reasons import StepReason, StepReasonCode
from personalscraper.verify.verifier import VerifyResult
from tests._provider_ids import write_id_nfo
from tests.fixtures.config import CANONICAL_STAGING_DIRS

_NAME = "An Invented Film (2021)"


@pytest.fixture
def config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Config:
    """Two library disks, a floor of 0 GB, and a mount table the test holds: a disk is mounted when its folder is.

    Args:
        tmp_path: The test's directory.
        monkeypatch: The test's monkeypatch.

    Returns:
        The config.
    """
    for name in ("disk_a", "disk_b", ".data", "staging"):
        (tmp_path / name).mkdir()
    (tmp_path / "disk_a" / "movies").mkdir()
    monkeypatch.setattr(disk_scanner, "_volume_is_mounted", lambda path: Path(path).exists())
    monkeypatch.setattr("personalscraper.dispatch.dispatcher.is_mounted", lambda path: Path(path).exists())
    return Config.model_validate(
        {
            "paths": {
                "torrent_complete_dir": str(tmp_path / "torrents"),
                "staging_dir": str(tmp_path / "staging"),
                "data_dir": str(tmp_path / ".data"),
            },
            "disks": [
                {"id": disk, "path": str(tmp_path / disk), "categories": ["movies"]} for disk in ("disk_a", "disk_b")
            ],
            "staging_dirs": [s.model_dump() for s in CANONICAL_STAGING_DIRS],
            "thresholds": {"min_free_space_disk_gb": 0},
        }
    )


def _with_room(monkeypatch: pytest.MonkeyPatch, free: int) -> None:
    """Make every disk say it has that many bytes free."""
    usage = SimpleNamespace(total=10**12, used=0, free=free)
    monkeypatch.setattr("shutil.disk_usage", lambda _path: usage)


@pytest.fixture
def staged(config: Config) -> Path:
    """A film in the staging.

    Args:
        config: The test's config.

    Returns:
        Its folder.
    """
    folder = config.paths.staging_dir / "001-MOVIES" / _NAME
    folder.mkdir(parents=True)
    (folder / f"{_NAME}.mkv").write_bytes(b"video" * 100)
    return folder


def _tunnel(*lifted: tuple[Rung, BlockReason, BlockDetails]) -> Tunnel:
    """A tunnel resumed from some blocks, oldest first.

    Args:
        *lifted: Each block's rung, cause and details.

    Returns:
        The tunnel.
    """
    blocks = [
        LiftedBlock(rung, reason, details, 1000 + n, 1001 + n) for n, (rung, reason, details) in enumerate(lifted)
    ]
    return Tunnel(id=TunnelId("tunnel-1"), created_at=900, updated_at=900, blocks=blocks)


def _failed(staged: Path, disk: str = "disk_a") -> DispatchResult:
    """A copy begun on a disk, and failed.

    Args:
        staged: The staged folder.
        disk: The disk's id.

    Returns:
        The dispatch's result.
    """
    root = staged.parents[2] / disk
    return DispatchResult(source=staged, destination=root / "movies" / _NAME, disk=disk, action="error")


def _dispatch(
    config: Config,
    staged: Path,
    monkeypatch: pytest.MonkeyPatch,
    result: DispatchResult | None = None,
    client: object = None,
    *,
    media_type: str = "movie",
    category: str = "movies",
) -> None:
    """Run the filing's kernel: the real dispatch, or one answering *result*.

    Args:
        config: The test's config.
        staged: The staged folder.
        monkeypatch: The test's monkeypatch.
        result: What the dispatch answers; ``None`` runs the real one.
        client: The torrent client.
        media_type: The medium's type, as its verification says it.
        category: Its category.
    """
    monkeypatch.setattr(
        "personalscraper.verify.run.verify_one",
        lambda path, *a, **k: VerifyResult(media_path=path, media_type=media_type, category=category, status="valid"),
    )
    if result is not None:
        monkeypatch.setattr("personalscraper.dispatch.run.dispatch_one", lambda *a, **k: result)
    EngineKernels(
        config=config,
        settings=Settings(),
        event_bus=EventBus(),
        registry=MagicMock(),
        torrent_client=client,  # type: ignore[arg-type]  # a fake
        acquire=None,
    ).dispatch(_tunnel(), staged)


def test_a_medium_that_may_be_on_an_absent_disk_waits_for_that_disk(
    config: Config, staged: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The other disk has the room: filed there, the film could be held twice. It waits, the disk named."""
    config.disks[1].path.rmdir()

    with pytest.raises(RungBlocked) as raised:
        _dispatch(config, staged, monkeypatch)

    assert raised.value.reason is BlockReason.CONTENT_MISSING
    assert (raised.value.details["disk"], raised.value.details["disk_state"]) == ("disk_b", "absent")
    assert staged.exists() and list((config.disks[0].path / "movies").iterdir()) == []


def test_a_filing_told_its_disk_is_not_connected_waits_for_that_disk(config: Config, staged: Path) -> None:
    """The existing folder is on a disk that is away: the journey waits for it, never for room."""
    config.disks[1].path.rmdir()
    refused = DispatchResult(
        source=staged,
        disk="disk_b",
        action="skipped",
        step_reason=StepReason(StepReasonCode.DISPATCH_DISK_NOT_CONNECTED, {"name": _NAME, "disk": "disk_b"}),
    )

    block = library_wait(config, _tunnel(), staged, refused, "movies")

    assert block is not None and block.reason is BlockReason.CONTENT_MISSING
    assert (block.details["disk"], block.details["disk_state"]) == ("disk_b", "absent")


def test_a_read_only_disk_hides_no_absent_one(config: Config, staged: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The first disk takes no write and is read: only the absent one, that may hold the medium, is waited on."""
    config.disks[1].path.rmdir()
    fault = disk_scanner.disk_fault
    monkeypatch.setattr(
        disk_scanner, "disk_fault", lambda d: disk_scanner.DiskFault.READ_ONLY if d.id == "disk_a" else fault(d)
    )

    with pytest.raises(RungBlocked) as raised:
        _dispatch(config, staged, monkeypatch)

    assert (raised.value.details["disk"], raised.value.details["disk_state"]) == ("disk_b", "absent")


def test_both_disks_absent_are_both_named(config: Config, staged: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """One sentence names the two disks waited on."""
    (config.disks[0].path / "movies").rmdir()
    for disk in config.disks:
        disk.path.rmdir()

    with pytest.raises(RungBlocked) as raised:
        _dispatch(config, staged, monkeypatch)

    assert raised.value.details["disk"] == "disk_a, disk_b"


def test_a_medium_refused_by_a_judgement_waits_for_no_disk(config: Config, staged: Path) -> None:
    """Refused for its identity while a disk is away: the disk explains nothing, a person looks at it."""
    config.disks[1].path.rmdir()
    refused = DispatchResult(
        source=staged,
        disk="disk_b",
        action="skipped",
        step_reason=StepReason(StepReasonCode.DISPATCH_IDENTITY_UNVERIFIED, {"name": _NAME}),
    )

    assert library_wait(config, _tunnel(), staged, refused, "movies") is None


def test_a_copy_failed_with_nothing_wrong_on_the_disk_is_a_person_s(config: Config, staged: Path) -> None:
    """The disk is there, writable and roomy: the failure is not explained by it."""
    assert library_wait(config, _tunnel(), staged, _failed(staged), "movies") is None


@pytest.mark.parametrize("fault", [disk_scanner.DiskFault.READ_ONLY, disk_scanner.DiskFault.UNREADABLE])
def test_a_copy_failed_on_a_faulty_disk_waits_for_it_and_is_counted(
    config: Config, staged: Path, monkeypatch: pytest.MonkeyPatch, fault: disk_scanner.DiskFault
) -> None:
    """The disk the copy went to is read-only, or unreadable: the block says so and counts the copy."""
    monkeypatch.setattr(disk_scanner, "disk_fault", lambda disk: fault if disk.id == "disk_a" else None)

    wait = library_wait(config, _tunnel(), staged, _failed(staged), "movies")

    assert isinstance(wait, RungBlocked)
    assert wait.details == {"disk": "disk_a", "disk_state": fault.value, "failed_copies": 1}


def test_a_copy_failed_for_want_of_room_waits_for_the_room(config: Config, staged: Path) -> None:
    """The disk filled in mid-copy: the wait is the one a full library already has, the room any disk may give."""
    config.thresholds.min_free_space_disk_gb = 10**9

    wait = library_wait(config, _tunnel(), staged, _failed(staged), "movies")

    assert isinstance(wait, RungBlocked)
    assert wait.reason is BlockReason.LIBRARY_FULL
    assert (wait.details["disk"], wait.details["category"], wait.details["size_gb"]) == (None, "movies", 500 / 1024**3)


def test_what_is_copied_already_is_room_the_medium_has(
    config: Config, staged: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """500 bytes to file, 400 copied, 400 left: the filing goes on from there, so no room is waited for.

    Before, the wait asked for the whole room again, and the medium waited for a place it did not need.
    """
    result = _failed(staged)
    assert result.destination is not None
    stage = dispatch_tmp_dir(result.destination)
    stage.mkdir(parents=True)
    (stage / "film.mkv").write_bytes(b"x" * 400)

    _with_room(monkeypatch, 400)
    assert library_wait(config, _tunnel(), staged, result, "movies") is None

    _with_room(monkeypatch, 300)
    wait = library_wait(config, _tunnel(), staged, result, "movies")
    assert isinstance(wait, RungBlocked)
    assert (wait.details["copied_gb"], wait.details["copied_disk"]) == (400 / 1024**3, "disk_a")


def test_the_copies_of_a_disk_that_fails_again_and_again_stop(config: Config, staged: Path) -> None:
    """The third failure still waits; the fourth is a person's, the disk and the count said."""
    config.disks[1].path.rmdir()
    waited: tuple[tuple[Rung, BlockReason, BlockDetails], ...] = ()
    for count in range(1, MAX_FAILED_COPIES + 1):
        wait = library_wait(config, _tunnel(*waited), staged, _failed(staged, "disk_b"), "movies")
        assert isinstance(wait, RungBlocked)
        assert wait.details["failed_copies"] == count
        waited = (*waited, (Rung.DISPATCH, wait.reason, wait.details))

    last = library_wait(config, _tunnel(*waited), staged, _failed(staged, "disk_b"), "movies")

    assert isinstance(last, RungRefused) and not isinstance(last, RungBlocked)
    assert last.step_reason == StepReason(
        StepReasonCode.DISPATCH_DISK_FAILING, {"name": _NAME, "disk": "disk_b", "count": MAX_FAILED_COPIES + 1}
    )


def test_a_wait_with_no_copy_keeps_the_count_and_a_person_s_relaunch_starts_it_again(
    config: Config, staged: Path
) -> None:
    """An absent disk waited on for months costs no copy; a relaunch by hand gives the journey its tries back."""
    config.disks[1].path.rmdir()
    unknown = DispatchResult(
        source=staged,
        action="skipped",
        step_reason=StepReason(StepReasonCode.DISPATCH_EXISTING_COPY_UNKNOWN, {"name": _NAME, "disk": "disk_b"}),
    )
    before: BlockDetails = {"disk": "disk_b", "disk_state": "absent", "failed_copies": MAX_FAILED_COPIES}

    waits = library_wait(
        config, _tunnel((Rung.DISPATCH, BlockReason.CONTENT_MISSING, before)), staged, unknown, "movies"
    )
    relaunched = library_wait(
        config, _tunnel((Rung.DISPATCH, BlockReason.STEP_ERROR, {})), staged, _failed(staged, "disk_b"), "movies"
    )

    assert isinstance(waits, RungBlocked) and waits.details["failed_copies"] == MAX_FAILED_COPIES
    assert isinstance(relaunched, RungBlocked) and relaunched.details["failed_copies"] == 1


def test_a_step_failed_while_the_staging_s_disk_is_gone_waits_for_it(monkeypatch: pytest.MonkeyPatch) -> None:
    """Its disk back, or its steps failed too often on it: the failure is a person's."""
    monkeypatch.setattr(disk_waits, "is_mounted", lambda volume: False)
    tunnel = _tunnel()
    tunnel.staging_path = "/Volumes/Invented/staging/001-MOVIES/A Film (2021)"

    gone = staging_wait(tunnel, Rung.DISPATCH, OSError("gone"))

    assert gone is not None and gone.reason is BlockReason.CONTENT_MISSING
    assert gone.details["volume"] == "/Volumes/Invented"
    too_many: BlockDetails = {"volume": "/Volumes/Invented", "failed_copies": MAX_FAILED_COPIES}
    tunnel.blocks = [LiftedBlock(Rung.DISPATCH, BlockReason.CONTENT_MISSING, too_many, 1, 2)]
    assert staging_wait(tunnel, Rung.DISPATCH, OSError("gone")) is None
    tunnel.blocks = []
    monkeypatch.setattr(disk_waits, "is_mounted", lambda volume: True)
    assert staging_wait(tunnel, Rung.DISPATCH, OSError("broken")) is None


@pytest.mark.parametrize(("status", "refusal"), [(0, None), (401, "login"), (403, "banned")])
def test_a_filing_that_cannot_ask_what_seeds_waits_for_the_client(
    config: Config, staged: Path, monkeypatch: pytest.MonkeyPatch, status: int, refusal: str | None
) -> None:
    """The client does not answer, refuses the sign-in, or bans the address: the journey waits, each said as it is."""
    error = TorrentAuthError if refusal else TorrentUnreachableError
    client = MagicMock()
    client.get_all_hashes.side_effect = error(provider="qbittorrent", http_status=status, message="no")
    unread = DispatchResult(
        source=staged,
        action="skipped",
        step_reason=StepReason(StepReasonCode.DISPATCH_SEED_CLIENT_UNREAD, {"name": _NAME}),
    )

    with pytest.raises(RungBlocked) as raised:
        _dispatch(config, staged, monkeypatch, unread, client)

    assert raised.value.reason is BlockReason.CLIENT_UNREACHABLE
    assert raised.value.details.get("client_refusal") == refusal

    # It answers: what it does not know is a person's to look at.
    client.get_all_hashes.side_effect = None
    with pytest.raises(RungRefused) as judged:
        _dispatch(config, staged, monkeypatch, unread, client)
    assert not isinstance(judged.value, RungBlocked)


def test_a_disk_s_fault_is_what_the_probe_waits_out(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """Writable: received. Read-only, unlistable, absent: each its own fault. Unconfigured: nothing waits for it."""
    disk = config.disks[0]
    probes = EngineLiftProbes(config, torrent_client=None, registry=None)
    assert disk_scanner.disk_fault(disk) is None
    assert probes.receives("disk_a") and probes.receives("disk_gone")

    with monkeypatch.context() as patched:
        read_only = SimpleNamespace(f_flag=os.ST_RDONLY, f_bavail=1, f_blocks=2, f_bfree=1, f_frsize=1)
        patched.setattr(os, "statvfs", lambda path: read_only)
        assert disk_scanner.disk_fault(disk) is disk_scanner.DiskFault.READ_ONLY
        assert not probes.receives("disk_a")
    with monkeypatch.context() as patched:
        patched.setattr(os, "listdir", MagicMock(side_effect=PermissionError("no")))
        assert disk_scanner.disk_fault(disk) is disk_scanner.DiskFault.UNREADABLE
    config.disks[1].path.rmdir()
    assert disk_scanner.disk_fault(config.disks[1]) is disk_scanner.DiskFault.ABSENT


def test_a_show_cut_with_files_set_aside_waits_for_its_disk_and_is_finished_at_its_return(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The disk goes among the renames: the wait is this module's, its end is the commit record's, and no hand."""
    disk = config.disks[1]
    disk.categories.append("tv_shows")
    away = disk.path.with_name("away")
    files = {"Saison 01/S01E01 - Un.mkv": b"better one" * 999, "Saison 01/S01E02 - Deux.mkv": b"two" * 999}
    staged = config.paths.staging_dir / "002-TVSHOWS" / "An Invented Show (2021)"
    filed = disk.path / config.category("tv_shows").folder_name / staged.name
    for folder, held in ((staged, files), (filed, {"Saison 01/S01E01 - Un.mkv": b"old one" * 999})):
        for rel, data in held.items():
            (folder / rel).parent.mkdir(parents=True, exist_ok=True)
            (folder / rel).write_bytes(data)
        write_id_nfo(folder, "show")
    monkeypatch.setattr(commit_record, "is_mounted", lambda path: Path(path).exists())
    rename, met = os.rename, []

    def _lost_after_one(old: str | Path, new: str | Path, **kwargs: int) -> None:
        if str(new).startswith(str(filed)):
            met.append(str(new))
            if len(met) == 2:
                rename(disk.path, away)
        rename(old, new, **kwargs)

    monkeypatch.setattr(os, "rename", _lost_after_one)
    probes = EngineLiftProbes(config, torrent_client=None, registry=None)

    waits: list[BlockDetails] = []
    for _ in ("cut", "still away"):
        with pytest.raises(RungBlocked) as raised:
            _dispatch(config, staged, monkeypatch, media_type="tvshow", category="tv_shows")
        assert raised.value.reason is BlockReason.CONTENT_MISSING
        waits.append(raised.value.details)
    # The copy that failed and, after it, the record of the cut filing name the same disk.
    assert [(wait["disk"], wait["disk_state"]) for wait in waits] == [("disk_b", "absent")] * 2
    assert not probes.receives("disk_b")
    assert MERGE_BACKUP_NAME in met[0] and (away / filed.relative_to(disk.path) / MERGE_BACKUP_NAME).is_dir()

    rename(away, disk.path)
    assert probes.receives("disk_b")
    _dispatch(config, staged, monkeypatch, media_type="tvshow", category="tv_shows")

    assert {str(f.relative_to(filed)): f.read_bytes() for f in filed.rglob("*.mkv")} == files
    assert not (filed / MERGE_BACKUP_NAME).exists() and not staged.exists()
    assert [p.name for p in disk.path.iterdir() if p.name.startswith(".tmp")] == []


@pytest.mark.parametrize(("mounted", "named"), [(False, "/Volumes/Gone"), (True, None)])
def test_a_filing_cut_on_a_disk_no_longer_configured_waits_for_its_volume(
    config: Config, mounted: bool, named: str | None
) -> None:
    """No disk of the configuration holds its folder: it waits for the volume by its mount point, while it is away."""
    block = library_away(config, Path("/Volumes/Gone/films/Inception (2010)"), lambda _volume: mounted)

    assert (None if block is None else block.details["volume"]) == named


def test_a_filing_cut_whose_disk_came_back_read_only_waits_for_it(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its renames cannot be finished there: queued again at once, it would start over without end."""
    monkeypatch.setattr(disk_scanner, "disk_fault", lambda _disk: disk_scanner.DiskFault.READ_ONLY)
    disk = config.disks[0]

    block = library_away(config, disk.path / "films" / "Inception (2010)", lambda _volume: True)

    assert block is not None
    assert (block.reason, block.details["disk"], block.details["disk_state"]) == (
        BlockReason.CONTENT_MISSING,
        disk.id,
        "read_only",
    )
