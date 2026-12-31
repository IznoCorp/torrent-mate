"""What the library is owed of a filing: each part apart, tried again until done, counted when it waits too long.

A scan holding the index, a provider down or a worker killed left the library page stale until the weekly jobs.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import time
import unicodedata
from collections.abc import Callable
from contextlib import closing, nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import DEFAULT, MagicMock
from uuid import uuid4

import pytest

from personalscraper._fs_utils import NTFS_QUESTION_MARK
from personalscraper.acquire.catalogue import CatalogueRefreshReport
from personalscraper.app.tunnels import corrected_index, filed_index
from personalscraper.app.tunnels.corrected_index import OwedIndex
from personalscraper.app.tunnels.filed_index import (
    index_owed,
    overdue,
    owe_again,
    owe_written,
    owing_filings,
    settle_filing,
    settle_owed,
    tell_at_once,
)
from personalscraper.app.tunnels.kernels import EngineKernels
from personalscraper.app.tunnels.model import Tunnel, TunnelId
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.dispatch._types import DispatchResult
from personalscraper.dispatch.filing_signal import announce_filing_begins
from personalscraper.dispatch.post_maintenance import run_scoped_refresh
from personalscraper.indexer.db import indexer_lock
from personalscraper.indexer.merkle import DiskMountStatus
from personalscraper.indexer.reidentify import missing_of, stage_unknown_folder
from personalscraper.indexer.scanner import ScanMode, _walker, scan
from personalscraper.pipeline_protocol import StepContext
from personalscraper.pipeline_steps import DispatchStep
from personalscraper.verify.verifier import VerifyResult
from tests.commands._e2e_helpers import make_synthetic_db, make_test_config_with_db, seed_disk

_HOUR = 3600.0


@pytest.fixture
def config(tmp_path: Path, test_config: Config, monkeypatch: pytest.MonkeyPatch) -> Config:
    """A configuration whose first disk is a temporary folder the index knows, held mounted.

    Args:
        tmp_path: The test's folder.
        test_config: The suite's configuration.
        monkeypatch: The test's patches.

    Returns:
        The configuration.
    """
    db_path = make_synthetic_db(tmp_path)
    cfg = make_test_config_with_db(test_config, db_path)
    mount = Path(cfg.disks[0].path)
    mount.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(db_path)) as conn:
        seed_disk(conn, cfg.disks[0].id, mount)
    monkeypatch.setattr(filed_index, "is_mounted", lambda _path: True)
    monkeypatch.setattr("personalscraper.dispatch.post_maintenance.is_mounted", lambda _path: True)
    monkeypatch.setattr("personalscraper.app.jobs.catalogue.fill_after_dispatch", lambda *_a, **_k: None)
    return cfg


def _film(config: Config, name: str = "Amélie (2001)", tmdb: str = "194") -> Path:
    """File a film: its folder, its video and its NFO.

    Args:
        config: The configuration.
        name: The folder's name.
        tmdb: The id its NFO names.

    Returns:
        The folder.
    """
    folder = Path(config.disks[0].path) / config.category("movies").folder_name / name
    folder.mkdir(parents=True)
    (folder / f"{name}.mkv").write_bytes(name.encode() * 4096)
    title, year = name[:-1].split(" (")
    (folder / f"{title}.nfo").write_text(
        f'<?xml version="1.0"?><movie><title>{title}</title><year>{year}</year>'
        f'<uniqueid type="tmdb" default="true">{tmdb}</uniqueid></movie>',
        encoding="utf-8",
    )
    return folder


def _filed(config: Config, folder: Path) -> list[DispatchResult]:
    """What the dispatch says of a film it filed.

    Args:
        config: The configuration.
        folder: The folder.

    Returns:
        Its results.
    """
    return [DispatchResult(source=folder, destination=folder, disk=config.disks[0].id, action="moved")]


def _records(config: Config) -> list[dict[str, object]]:
    """What is written down.

    Args:
        config: The configuration.

    Returns:
        The records.
    """
    return [json.loads(one.read_text()) for one in (config.paths.data_dir / "filed-refreshes").glob("*.json")]


def _titles(config: Config) -> list[tuple[str, int]]:
    """The media of the library page, with how many live videos each holds.

    Args:
        config: The configuration.

    Returns:
        ``(title, videos)``.
    """
    with closing(sqlite3.connect(str(config.indexer.db_path))) as conn:
        return conn.execute(
            "SELECT m.title, COUNT(f.id) FROM media_item m LEFT JOIN media_release r ON r.item_id = m.id"
            " LEFT JOIN media_file f ON f.release_id = r.id AND f.deleted_at IS NULL"
            " AND f.filename LIKE '%.mkv' GROUP BY m.id"
        ).fetchall()


@pytest.fixture
def parts(config: Config, monkeypatch: pytest.MonkeyPatch) -> dict[str, MagicMock]:
    """Stand in for the parts of a filing, all done: the index part reads the folder, and answers what a test says.

    Args:
        config: The configuration.
        monkeypatch: The test's patches.

    Returns:
        Each by its name.
    """
    maintenance = "personalscraper.dispatch.post_maintenance"

    def told(_config: Config, results: list[DispatchResult], **_options: object) -> object:
        """Read the folders filed, as the maintenance does.

        Args:
            _config: The configuration.
            results: What the dispatch filed.
            _options: What the caller asks.

        Returns:
            What leaves the answer to the stand-in.
        """
        run_scoped_refresh(config, config.disks[0].id, [Path(str(one.destination)) for one in results])
        return DEFAULT

    fakes = {
        "index": MagicMock(return_value=True, side_effect=told),
        "catalogue": MagicMock(return_value=None),
        "acquisition": MagicMock(return_value=True),
        "quality": MagicMock(return_value=True),
    }
    monkeypatch.setattr(f"{maintenance}.maybe_run_post_dispatch_maintenance", fakes["index"])
    monkeypatch.setattr("personalscraper.app.jobs.catalogue.fill_after_dispatch", fakes["catalogue"])
    monkeypatch.setattr(f"{maintenance}.read_filed_files", fakes["quality"])
    return fakes


def _settle(config: Config, folder: Path, parts: dict[str, MagicMock], **options: bool) -> None:
    """Run what follows a filing.

    Args:
        config: The configuration.
        folder: The folder filed into.
        parts: The stand-ins.
        options: What the caller asks.
    """
    settle_filing(
        config,
        _filed(config, folder),
        event_bus=EventBus(),
        registry=MagicMock(),
        reconcile=parts["acquisition"],
        **options,
    )


@pytest.mark.parametrize("failing", ["index", "catalogue", "acquisition", "quality"])
@pytest.mark.parametrize("how", ["raises", "says"])
def test_a_part_that_fails_costs_none_of_the_others(
    config: Config, parts: dict[str, MagicMock], failing: str, how: str
) -> None:
    """Every part runs, and what failed is written down; the index failing, all are, since they read it."""
    if how == "raises":
        parts[failing].side_effect = RuntimeError("down")
    else:
        parts[failing].return_value = CatalogueRefreshReport(failed=1) if failing == "catalogue" else False

    _settle(config, _film(config), parts)

    assert [name for name, fake in parts.items() if fake.call_count == 1] == list(parts)
    (record,) = _records(config)
    assert record["parts"] == (list(parts) if failing == "index" else [failing])


def test_a_filing_told_whole_leaves_nothing(config: Config, parts: dict[str, MagicMock]) -> None:
    """All done: no record stays."""
    _settle(config, _film(config), parts)

    assert _records(config) == []


@pytest.mark.parametrize("option", ["dry_run", "no_post_maintenance"])
def test_what_was_not_asked_is_not_owed(config: Config, parts: dict[str, MagicMock], option: str) -> None:
    """A preview, or a person who wants no refresh of the index, owes the library nothing."""
    parts["index"].return_value = False

    _settle(config, _film(config), parts, **{option: True})

    assert _records(config) == []
    assert _titles(config) == [], "no medium is written either"
    parts["quality"].assert_not_called()


def test_a_worker_killed_while_it_told_the_library_is_taken_up(
    config: Config, parts: dict[str, MagicMock], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The record is there before the first part starts, and left to its worker while that one lives."""
    folder = _film(config)
    parts["index"].side_effect = KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        _settle(config, folder, parts)

    (record,) = _records(config)
    assert record["parts"] == ["index", "catalogue", "acquisition", "quality"]
    ask = {"event_bus": EventBus(), "registry": None, "reconcile": None}
    assert settle_owed(config, now=time.time() + _HOUR, **ask) == 0
    monkeypatch.setattr(filed_index, "pid_alive", lambda _pid: False)
    assert settle_owed(config, **ask) == 1
    assert _titles(config) == [("Amélie", 1)]


def test_a_filing_cut_short_after_its_move_is_owed(config: Config) -> None:
    """Stopped anywhere after the copy began, before anything was told: the page has the film at the next cycle.

    Killed by: writing down what a filing owes only once the whole dispatch had returned.

    Design: docs/reference/indexer.md#what-a-filing-is-owed
    Contract: what a filing owes is written down before its copy, and the supervisor settles what is left of it.
    """
    disk, name = config.disks[0], "Amélie (2001)"
    folder = Path(disk.path) / config.category("movies").folder_name / name
    ask = {"event_bus": EventBus(), "registry": None, "reconcile": None}

    with pytest.raises(KeyboardInterrupt), owing_filings(config):
        announce_filing_begins(disk.id, folder)
        (record,) = _records(config)
        assert (record["folder"], record["filed"]) == (str(folder), False), "written before the copy"
        assert settle_owed(config, now=time.time() + _HOUR, **ask) == 0, "its process still copies"
        _film(config, name)
        raise KeyboardInterrupt

    assert settle_owed(config, **ask) == 1
    assert (_titles(config), _records(config)) == ([("Amélie", 1)], [])


def test_a_filing_told_whole_takes_its_own_record_away(config: Config, parts: dict[str, MagicMock]) -> None:
    """Begun, filed and told: the record written before the copy goes with the last part, and no second one is made."""
    folder = _film(config)
    parts["quality"].side_effect = lambda *_a, **_k: len(_records(config)) == 1

    with owing_filings(config):
        announce_filing_begins(config.disks[0].id, folder)
        _settle(config, folder, parts)

    assert _records(config) == []


def test_a_second_filing_of_a_folder_is_owed_since_the_first(config: Config, parts: dict[str, MagicMock]) -> None:
    """Two seasons of one show filed while a scan holds the index: what the first put there is not known either."""
    folder = _film(config)
    parts["index"].side_effect = OSError("held")
    since = []
    for _ in range(2):
        with owing_filings(config):
            announce_filing_begins(config.disks[0].id, folder)
            _settle(config, folder, parts)
        since.append(index_owed(config.paths.data_dir))
        time.sleep(0.01)

    assert since[0].keys() == {str(folder)}
    assert since[1] == since[0]


@pytest.mark.parametrize("there", [True, False], ids=["folder there", "folder not there yet"])
def test_a_filing_at_work_is_left_alone_however_old_what_the_folder_is_owed(
    config: Config, parts: dict[str, MagicMock], there: bool
) -> None:
    """Its copy just began: the days an earlier filing has been owed for are not its own."""
    folder = _film(config)
    parts["index"].side_effect = OSError("held")
    with owing_filings(config):
        announce_filing_begins(config.disks[0].id, folder)
        _settle(config, folder, parts)
    (record,) = (config.paths.data_dir / "filed-refreshes").glob("*.json")
    two_days_ago = time.time() - 48 * _HOUR
    record.write_text(json.dumps({**json.loads(record.read_text()), "filed_at": two_days_ago, "since": None}))
    if not there:
        folder.rename(folder.with_name("elsewhere"))

    with owing_filings(config):
        announce_filing_begins(config.disks[0].id, folder)
        assert settle_owed(config, event_bus=EventBus(), registry=None, reconcile=None) == 0
        assert [one["pid"] for one in _records(config)] == [os.getpid()]
        assert index_owed(config.paths.data_dir) == {str(folder): two_days_ago}


def test_a_filing_cut_short_whose_folder_is_not_there_is_waited_for_a_day(config: Config) -> None:
    """Its copy may never have ended, or the crash recovery may put it back: nothing says so before a day."""
    folder = Path(config.disks[0].path) / "films" / "Heat (1995)"
    folder.parent.mkdir(parents=True, exist_ok=True)
    with pytest.raises(KeyboardInterrupt), owing_filings(config):
        announce_filing_begins(config.disks[0].id, folder)
        raise KeyboardInterrupt
    ask = {"event_bus": EventBus(), "registry": None, "reconcile": None}

    assert (settle_owed(config, **ask), len(_records(config))) == (0, 1)
    assert (settle_owed(config, now=time.time() + 25 * _HOUR, **ask), _records(config)) == (1, [])


def test_a_folder_owed_again_is_owed_whole_or_what_it_already_was(config: Config, parts: dict[str, MagicMock]) -> None:
    """A tunnel resumed past its filing: due at once, one record a folder."""
    folder = _film(config)
    owe_again(config, folder)
    (record,) = _records(config)
    assert (record["parts"], record["disk"]) == (list(filed_index.PARTS), config.disks[0].id)

    parts["quality"].return_value = False
    _settle(config, _film(config, "Heat (1995)", "949"), parts)
    owe_again(config, folder.with_name("Heat (1995)"))
    (heat,) = [one for one in _records(config) if one["folder"] != str(folder)]
    assert heat["parts"] == ["quality"]
    assert float(str(heat["next_at"])) <= time.time()


@pytest.mark.parametrize("held", [False, True])
def test_a_tunnel_resumed_past_its_filing_tells_the_index_at_once(config: Config, held: bool) -> None:
    """Its arrival was announced, and its sheet said « not in the library » until the supervisor's next cycle."""
    folder = _film(config)
    with pytest.raises(KeyboardInterrupt), owing_filings(config):
        announce_filing_begins(config.disks[0].id, folder)
        raise KeyboardInterrupt

    with indexer_lock(Path(config.indexer.db_path)) if held else nullcontext():
        tell_at_once(config, EventBus(), folder)

    with closing(sqlite3.connect(config.indexer.db_path)) as conn:
        files = conn.execute("SELECT filename FROM media_file WHERE filename LIKE '%.mkv'").fetchall()
    (record,) = _records(config)
    if held:
        assert (files, record["parts"]) == ([], list(filed_index.PARTS)), "owed as before"
    else:
        assert files == [("Amélie (2001).mkv",)]
        assert record["parts"] == [part for part in filed_index.PARTS if part != "index"]
    assert float(str(record["next_at"])) <= time.time()


def test_files_put_in_a_filed_folder_owe_the_index_alone(config: Config, parts: dict[str, MagicMock]) -> None:
    """No provider is asked again for an image; a folder owed already keeps the rest of it, in one record."""
    folder, heat = _film(config), _film(config, "Heat (1995)", "949")
    parts["catalogue"].return_value = CatalogueRefreshReport(failed=1)
    _settle(config, heat, parts)

    owe_written(config, [folder, folder, heat, Path(config.paths.staging_dir) / "Ran (1985)"])

    records = {Path(str(one["folder"])): one for one in _records(config)}
    assert len(_records(config)) == 2
    assert {one: said["parts"] for one, said in records.items()} == {
        folder: ["index", "quality"],
        heat: ["index", "catalogue", "quality"],
    }
    assert all(float(str(one["next_at"])) <= time.time() for one in records.values())


def test_files_put_beside_a_filing_at_work_are_owed_apart(config: Config, parts: dict[str, MagicMock]) -> None:
    """The filing takes its own record away once it told the index, which may be before the act wrote."""
    folder = _film(config)
    parts["quality"].side_effect = lambda *_a, **_k: owe_written(config, [folder]) is None

    with owing_filings(config):
        announce_filing_begins(config.disks[0].id, folder)
        _settle(config, folder, parts)

    assert [one["parts"] for one in _records(config)] == [["index", "quality"]]


def test_files_put_while_the_supervisor_reads_the_folder_are_owed_still(
    config: Config, parts: dict[str, MagicMock]
) -> None:
    """The cycle took the record away once done: what came after its reading waited for the weekly scan."""
    folder = _film(config)
    owe_written(config, [folder])
    parts["quality"].side_effect = lambda *_a, **_k: owe_written(config, [folder]) is None
    ask = {"event_bus": EventBus(), "registry": None, "reconcile": None}

    assert settle_owed(config, **ask) == 0
    parts["quality"].side_effect = None
    assert (settle_owed(config, **ask), _records(config)) == (1, [])


def test_a_cycle_settles_for_a_minute_and_the_next_goes_on(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """A rescrape of a whole disk owes hundreds of folders: the supervisor starts runs meanwhile."""
    owe_written(config, [_film(config), _film(config, "Heat (1995)", "949")])
    seconds = iter(range(0, 1000, 40))
    monkeypatch.setattr(filed_index, "time", SimpleNamespace(time=time.time, monotonic=lambda: float(next(seconds))))
    ask = {"event_bus": EventBus(), "registry": None, "reconcile": None}

    assert [settle_owed(config, **ask), settle_owed(config, **ask)] == [1, 1]


@pytest.mark.parametrize("entry", ["tunnel", "run"])
def test_every_way_to_file_writes_down_what_it_owes_before_the_copy(
    config: Config, monkeypatch: pytest.MonkeyPatch, entry: str
) -> None:
    """An error after the move leaves the filing owed. The command's own is in ``test_dispatch_permit_parity``."""
    folder = _film(config)

    def files_then_fails(*_a: object, **_k: object) -> None:
        announce_filing_begins(config.disks[0].id, folder)
        raise RuntimeError("the index raised after the move")

    monkeypatch.setattr("personalscraper.dispatch.run.run_dispatch", files_then_fails)
    monkeypatch.setattr("personalscraper.dispatch.run.dispatch_one", files_then_fails)
    verified = VerifyResult(media_path=folder, media_type="movie", category="movies", status="valid")
    monkeypatch.setattr("personalscraper.verify.run.verify_one", lambda *_a, **_k: verified)
    app = SimpleNamespace(
        settings=Settings(), config=config, event_bus=EventBus(), acquire=None, destruction=None, provider_registry=None
    )
    with pytest.raises(RuntimeError, match="after the move"):
        if entry == "tunnel":
            kernels = EngineKernels(
                config=config,
                settings=Settings(),
                event_bus=EventBus(),
                registry=MagicMock(),
                torrent_client=None,
                acquire=None,
                destruction=MagicMock(),
            )
            kernels.dispatch(Tunnel(id=TunnelId("tunnel-1"), created_at=900, updated_at=900, info_hash=None), folder)
        else:
            DispatchStep()(
                StepContext(
                    app=app,  # type: ignore[arg-type]  # a stand-in for the process's context
                    run_id=uuid4(),
                    dry_run=False,
                    interactive=False,
                    verbose=False,
                    upstream={},
                    extras={},
                )
            )

    (record,) = _records(config)
    assert (record["folder"], record["pid"]) == (str(folder), 0)


def test_a_filing_the_index_was_held_for_is_told_once_it_is_free(config: Config) -> None:
    """A scan holds the index as the film is filed: the page has it at the cycle after the scan, by itself.

    Killed by: only logging the scan refused, which left the film out until the weekly pass.
    """
    folder = _film(config)
    db_path = config.indexer.db_path
    assert db_path is not None
    reconciled: list[bool] = []

    def reconcile() -> bool:
        reconciled.append(True)
        return True

    # A supervisor started since: it knows the records alone.
    owed = OwedIndex(config, EventBus(), reconcile=reconcile, clock=lambda: time.time() + _HOUR)
    with indexer_lock(db_path):
        settle_filing(
            config, _filed(config, folder), event_bus=EventBus(), registry=MagicMock(), reconcile=lambda: True
        )
        (record,) = _records(config)
        owed.tell()
        assert _records(config) == [record], "the index held is no failure"

    owed.tell()

    assert (_records(config), reconciled) == ([], [True])
    assert _titles(config) == [("Amélie", 1)]


def test_what_keeps_failing_is_tried_less_and_less_and_never_lost(config: Config, parts: dict[str, MagicMock]) -> None:
    """Minutes, then hours, then a day apart; past a day it is counted, and it ends when the cause does."""
    folder = _film(config)
    parts["acquisition"].return_value = False
    _settle(config, folder, parts)
    filed_at = time.time()
    now, waits = filed_at + 61, []
    for _ in range(14):
        assert settle_owed(config, event_bus=EventBus(), registry=None, reconcile=parts["acquisition"], now=now) == 0
        next_at = float(str(_records(config)[0]["next_at"]))
        waits.append(next_at - now)
        now = next_at

    assert waits == sorted(waits)
    assert (round(waits[0]), round(waits[10]), round(waits[-1])) == (120, 6 * 3600, 86_400)
    assert overdue(config.paths.data_dir, filed_at) == []
    assert overdue(config.paths.data_dir, now) == [folder.name]
    parts["acquisition"].return_value = True
    assert settle_owed(config, event_bus=EventBus(), registry=None, reconcile=parts["acquisition"], now=now) == 1
    assert overdue(config.paths.data_dir, now) == []


def test_a_folder_gone_is_owed_nothing_and_an_absent_disk_is_waited_for(
    config: Config, parts: dict[str, MagicMock], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The disk away, its folder would read as gone: it is asked once the disk is back."""
    folder = _film(config)
    parts["quality"].return_value = False
    _settle(config, folder, parts)
    folder.rename(folder.with_name("Heat (1995)"))
    ask = {"event_bus": EventBus(), "registry": None, "reconcile": None, "now": time.time() + _HOUR}

    monkeypatch.setattr(filed_index, "is_mounted", lambda _path: False)
    assert (settle_owed(config, **ask), len(_records(config))) == (0, 1)
    monkeypatch.setattr(filed_index, "is_mounted", lambda _path: True)
    assert (settle_owed(config, **ask), _records(config)) == (1, [])


def test_a_record_that_cannot_be_read_is_counted(config: Config) -> None:
    """Broken, it stops no other and is not passed over in silence."""
    folder = config.paths.data_dir / "filed-refreshes"
    folder.mkdir(parents=True)
    (folder / "x.json").write_text("{")

    assert settle_owed(config, event_bus=EventBus(), registry=None, reconcile=None) == 0
    assert overdue(config.paths.data_dir, time.time()) == ["x.json"]


class _Reader:
    """A media reader that finds no track, and remembers what it opened."""

    def __init__(self) -> None:
        """Start with nothing opened."""
        self.read: list[str] = []

    def extract_streams(self, path: Path) -> list[object]:
        """Read a file.

        Args:
            path: The file.

        Returns:
            No track.
        """
        self.read.append(path.name)
        return []


def test_files_no_pass_read_are_read_each_day_and_never_beside_a_filing(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A film filed before its quality was read at once waited for the weekly job."""
    reader = _Reader()
    monkeypatch.setattr("personalscraper.indexer.scanner._modes.MediaInfoWrapper", lambda **_: reader)
    run_scoped_refresh(config, config.disks[0].id, [_film(config)])
    clock, filing = [time.time()], [True]
    owed = OwedIndex(config, EventBus(), filing=lambda: filing[-1], clock=lambda: clock[-1])

    owed.tell()
    assert reader.read == []
    filing.append(False)
    owed.tell()
    assert reader.read == ["Amélie (2001).mkv"]

    run_scoped_refresh(config, config.disks[0].id, [_film(config, "Heat (1995)", "949")])
    owed.tell()
    assert len(reader.read) == 1, "once a day"
    clock.append(clock[-1] + 86_401)
    owed.tell()
    assert reader.read[1:] == ["Amélie (2001).mkv", "Heat (1995).mkv"], "no track was read of the first: again"


def test_a_reading_its_budget_stopped_goes_on_within_the_hour(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """More to read than a pass may: the next hour takes it up, not the next day."""
    passes: list[bool] = []

    def read(_config: Config, *, event_bus: EventBus) -> bool:
        passes.append(True)
        return len(passes) == 1

    monkeypatch.setattr("personalscraper.dispatch.post_maintenance.read_unread_files", read)
    clock = [time.time()]
    owed = OwedIndex(config, EventBus(), clock=lambda: clock[-1])
    for after in (0, 60, 3601, 7300):
        clock.append(clock[0] + after)
        owed.tell()

    assert len(passes) == 2


def test_a_folder_gone_leaves_the_index_without_a_full_scan(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """A deletion leaves the folder's row: library-doctor counted it until the weekly scan.

    Killed by: leaving it to the full scan. The index held, the next cycle looks again.
    """
    folder = _film(config)
    run_scoped_refresh(config, config.disks[0].id, [folder])
    for file in folder.iterdir():
        file.unlink()
    folder.rmdir()
    run_scoped_refresh(config, config.disks[0].id, [folder])
    (Path(config.disks[0].path) / "films" / "kept").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(
        "personalscraper.indexer.merkle.verify_disk_mounted", lambda _disk: DiskMountStatus.MOUNTED_AND_VERIFIED
    )
    db_path = config.indexer.db_path
    assert db_path is not None

    def named() -> int:
        with closing(sqlite3.connect(db_path)) as conn:
            return int(conn.execute("SELECT COUNT(*) FROM path WHERE rel_path LIKE '%2001%'").fetchone()[0])

    assert named() == 1
    owed = OwedIndex(config, EventBus())
    with indexer_lock(db_path):
        owed.tell()
        assert named() == 1

    owed.tell()

    assert named() == 0


def test_a_correction_that_keeps_failing_is_counted_though_it_is_tried_again(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``library-doctor`` counts it after a day, each failure writing its record again.

    Killed by: dating what is owed by its file, which the last failure made young.
    """
    folder = _film(config)
    monkeypatch.setattr(corrected_index, "is_mounted", lambda _path: True)

    def unreadable(*_a: object, **_k: object) -> None:
        raise OSError("unreadable")

    monkeypatch.setattr("personalscraper.dispatch.post_maintenance.run_scoped_refresh", unreadable)
    began = time.time()
    with monkeypatch.context() as earlier:
        earlier.setattr(corrected_index.time, "time", lambda: began - 2 * filed_index.OVERDUE_S)
        corrected_index.refresh_corrected(config, folder, folder, "movie", event_bus=EventBus())
    corrected_index.tell_owed(config, event_bus=EventBus())

    assert overdue(config.paths.data_dir, began) == [folder.name]


def test_a_catalogue_that_never_answers_is_left_to_its_daily_job(config: Config, parts: dict[str, MagicMock]) -> None:
    """The daily refresh asks for a show without a catalogue first: the filing stops asking after a day."""
    parts["catalogue"].return_value = CatalogueRefreshReport(failed=1)
    _settle(config, _film(config), parts)
    now = time.time()
    for _ in range(filed_index.ATTEMPTS):
        now += 86_401
        settle_owed(config, event_bus=EventBus(), registry=MagicMock(), reconcile=None, now=now)

    assert _records(config) == []


def _show(config: Config, name: str = "Dark (2017)", tvdb: str = "334824") -> Path:
    """File a show's new folder: its sheet and one episode.

    Args:
        config: The configuration.
        name: The folder's name.
        tvdb: The id its NFO names.

    Returns:
        The folder.
    """
    folder = Path(config.disks[0].path) / config.category("tv_shows").folder_name / name
    (folder / "Saison 01").mkdir(parents=True)
    (folder / "Saison 01" / "S01E01 - Pilot.mkv").write_bytes(name.encode() * 4096)
    title, year = name[:-1].split(" (")
    (folder / "tvshow.nfo").write_text(
        f'<?xml version="1.0"?><tvshow><title>{title}</title><year>{year}</year>'
        f'<uniqueid type="tvdb" default="true">{tvdb}</uniqueid></tvshow>',
        encoding="utf-8",
    )
    return folder


def _held(config: Config, folder: Path) -> tuple[int, int, int]:
    """What the index holds of a folder.

    Args:
        config: The configuration.
        folder: The media folder.

    Returns:
        How many media record it as their own, how many live files it has there, how many of those are no one's.
    """
    with closing(sqlite3.connect(str(config.indexer.db_path))) as conn:
        media = conn.execute(
            "SELECT COUNT(*) FROM item_attribute WHERE key = 'dispatch_path' AND value = ?", (str(folder),)
        ).fetchone()[0]
        files, alone = conn.execute(
            "SELECT COUNT(*), COUNT(*) - COUNT(f.release_id) FROM media_file f JOIN path p ON p.id = f.path_id"
            " WHERE f.deleted_at IS NULL AND (p.rel_path LIKE ? OR p.rel_path LIKE ?)",
            (f"%{folder.name}", f"%{folder.name}/%"),
        ).fetchone()
    return int(media), int(files), int(alone)


@pytest.fixture
def scanned(config: Config, monkeypatch: pytest.MonkeyPatch) -> Config:
    """The configuration, the maintenance after a filing being the real one on it.

    Args:
        config: The configuration.
        monkeypatch: The test's patches.

    Returns:
        It.
    """

    def scan_disk(_config: Config, disk: str, *, event_bus: EventBus) -> int:
        """Scan as the command does, which reads the configuration from its own file.

        Args:
            _config: The configuration.
            disk: The label of the disk.
            event_bus: The bus.

        Returns:
            The command's exit code.
        """
        for folder in Path(config.disks[0].path).glob("*/*"):
            run_scoped_refresh(config, disk, [folder])
        return 0

    monkeypatch.setattr("personalscraper.dispatch.post_maintenance._scan_disk_incremental", scan_disk)
    monkeypatch.setattr("personalscraper.dispatch.post_maintenance.read_filed_files", lambda *_a, **_k: True)
    return config


@pytest.mark.parametrize("make", [_film, _show])
def test_a_filing_whose_row_the_index_refused_has_it_by_the_refresh(
    scanned: Config, make: Callable[[Config], Path]
) -> None:
    """The index held at the instant of the filing, free after it: the page has the new medium, its files with it.

    Killed by: a refresh that scans and links only. It answered « done » with every file no one's, and nothing owed it.
    """
    folder = make(scanned)

    settle_filing(scanned, _filed(scanned, folder), event_bus=EventBus(), registry=MagicMock(), reconcile=lambda: True)

    assert _held(scanned, folder) == (1, 2, 0)
    assert _records(scanned) == []


@pytest.mark.parametrize("make", [_film, _show])
def test_a_filing_the_index_still_refuses_is_owed_until_it_has_its_row(
    scanned: Config, monkeypatch: pytest.MonkeyPatch, make: Callable[[Config], Path]
) -> None:
    """Held longer still: the record stays, and the supervisor's cycle gives the folder its row."""
    folder = make(scanned)
    with monkeypatch.context() as held:
        held.setattr(
            "personalscraper.indexer.reidentify.scan_and_stage_dir",
            MagicMock(side_effect=sqlite3.OperationalError("database is locked")),
        )
        settle_filing(
            scanned, _filed(scanned, folder), event_bus=EventBus(), registry=MagicMock(), reconcile=lambda: True
        )
        (record,) = _records(scanned)
    assert record["parts"] == list(filed_index.PARTS)

    ask = {"event_bus": EventBus(), "registry": None, "reconcile": None}
    assert settle_owed(scanned, now=time.time() + _HOUR, **ask) == 1

    assert (_held(scanned, folder), _records(scanned)) == ((1, 2, 0), [])


@pytest.mark.parametrize("path", ["filing", "retry"])
@pytest.mark.parametrize("missing", ["the row", "the link", "the files"])
def test_a_refresh_is_done_only_once_the_folder_has_its_row_and_its_files(
    scanned: Config, monkeypatch: pytest.MonkeyPatch, path: str, missing: str
) -> None:
    """Whatever the refresh answers, the filing and the retry judge by what the index holds.

    Killed by: either path believing its scan, which counts no failure when a file finds no medium.
    """
    folder = _film(scanned)
    if missing == "the row":
        monkeypatch.setattr("personalscraper.indexer.reidentify.stage_unknown_folder", lambda *_a: None)
    elif missing == "the link":
        monkeypatch.setattr("personalscraper.dispatch.post_maintenance._run_relink", lambda *_a, **_k: {"unmatched": 2})
    else:
        report = SimpleNamespace(files_scanned=0, failed_steps=[], unreadable=[])
        monkeypatch.setattr("personalscraper.dispatch.post_maintenance.run_scoped_refresh", lambda *_a, **_k: report)
        monkeypatch.setattr("personalscraper.dispatch.post_maintenance._scan_disk_incremental", lambda *_a, **_k: 0)

    if path == "filing":
        settle_filing(
            scanned, _filed(scanned, folder), event_bus=EventBus(), registry=MagicMock(), reconcile=lambda: True
        )
    else:
        owe_written(scanned, [folder])
        assert settle_owed(scanned, event_bus=EventBus(), registry=None, reconcile=None) == 0

    (record,) = _records(scanned)
    assert "index" in record["parts"]


@pytest.mark.parametrize("path", ["filing", "retry"])
def test_a_folder_no_id_names_is_left_to_a_person_and_not_tried_for_ever(scanned: Config, path: str) -> None:
    """No pass can give it a row: the library lists it as unidentified: a person says what it is."""
    folder = _film(scanned)
    (folder / "Amélie.nfo").write_text("<movie><title>Amélie</title></movie>", encoding="utf-8")

    if path == "filing":
        settle_filing(
            scanned, _filed(scanned, folder), event_bus=EventBus(), registry=MagicMock(), reconcile=lambda: True
        )
    else:
        owe_written(scanned, [folder])
        assert settle_owed(scanned, event_bus=EventBus(), registry=None, reconcile=None) == 1

    assert _records(scanned) == []
    with closing(sqlite3.connect(str(scanned.indexer.db_path))) as conn:
        assert conn.execute("SELECT path FROM unidentified_folder").fetchall() == [(str(folder),)]


def test_a_folder_whose_sheet_cannot_be_read_now_is_tried_again(scanned: Config) -> None:
    """A disk that answers badly passes: the sheet may name an id at the next try."""
    folder = _film(scanned)
    sheet = folder / "Amélie.nfo"
    whole = sheet.read_text(encoding="utf-8")
    sheet.write_text("<movie", encoding="utf-8")
    owe_written(scanned, [folder])
    ask = {"event_bus": EventBus(), "registry": None, "reconcile": None}
    assert (settle_owed(scanned, **ask), len(_records(scanned))) == (0, 1)

    sheet.write_text(whole, encoding="utf-8")
    assert (settle_owed(scanned, now=time.time() + _HOUR, **ask), _records(scanned)) == (1, [])
    assert _held(scanned, folder) == (1, 2, 0)


@pytest.mark.parametrize("make", [_film, _show])
def test_files_already_no_ones_have_their_medium_by_the_weekly_scan(
    config: Config, monkeypatch: pytest.MonkeyPatch, make: Callable[[Config], Path]
) -> None:
    """Left so before the refresh judged by the row, nothing owed: the full scan stages the folder and links them."""
    folder = make(config)
    run_scoped_refresh(config, config.disks[0].id, [folder])
    assert _held(config, folder) == (0, 2, 2)
    mounted = DiskMountStatus.MOUNTED_AND_VERIFIED
    monkeypatch.setattr("personalscraper.indexer.scanner.verify_disk_mounted", lambda _disk: mounted)
    monkeypatch.setattr("personalscraper.indexer.scanner.guard_disk_mounted", lambda _disk: None)

    with closing(sqlite3.connect(str(config.indexer.db_path), isolation_level=None)) as conn:
        disks = [disk for disk in corrected_index._disk_rows(conn) if disk.label == config.disks[0].id]
        scan(disks, ScanMode.full, generation=2, conn=conn, config=config, event_bus=EventBus())

    assert _held(config, folder) == (1, 2, 0)


def test_a_folder_emptied_of_its_videos_is_owed_nothing(scanned: Config) -> None:
    """Its medium is recorded and the disk has no video left: there is no file to wait for."""
    folder = _film(scanned)
    run_scoped_refresh(scanned, scanned.disks[0].id, [folder])
    stage_unknown_folder(scanned, scanned.disks[0], folder)
    for one in folder.iterdir():
        one.unlink()
    owe_written(scanned, [folder])

    assert settle_owed(scanned, event_bus=EventBus(), registry=None, reconcile=None) == 1
    assert missing_of(scanned, folder) is None


def test_files_another_medium_holds_are_not_the_folders(scanned: Config) -> None:
    """Linked by their title to a homonym, the page shows the new film without them."""
    folder, heat = _film(scanned), _film(scanned, "Heat (1995)", "949")
    for one in (folder, heat):
        stage_unknown_folder(scanned, scanned.disks[0], one)
        run_scoped_refresh(scanned, scanned.disks[0].id, [one])
    assert (missing_of(scanned, folder), missing_of(scanned, heat)) == (None, None)

    with closing(sqlite3.connect(str(scanned.indexer.db_path))) as conn, conn:
        conn.execute("UPDATE media_file SET release_id = (SELECT MIN(release_id) FROM media_file)")

    assert {missing_of(scanned, folder), missing_of(scanned, heat)} == {None, "links"}


def test_the_second_folder_of_a_medium_has_its_row(scanned: Config) -> None:
    """One film in two folders: the second is its medium's as surely, and is not owed for ever."""
    first, second = _film(scanned), _film(scanned, "Amelie (2001)")
    stage_unknown_folder(scanned, scanned.disks[0], first)
    owe_written(scanned, [first, second])

    assert settle_owed(scanned, event_bus=EventBus(), registry=None, reconcile=None) == 2
    assert _records(scanned) == []


def _staged(config: Config, folder: Path) -> Path:
    """Have the index hold a folder: its row, and its files linked.

    Args:
        config: The configuration.
        folder: The media folder.

    Returns:
        It.
    """
    stage_unknown_folder(config, config.disks[0], folder)
    run_scoped_refresh(config, config.disks[0].id, [folder])
    assert missing_of(config, folder) is None
    return folder


@pytest.mark.parametrize("path", ["filing", "retry"])
def test_an_episode_the_refresh_missed_keeps_the_show_owed(
    scanned: Config, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    """The show is held with one episode, and the new one is on the disk alone: it is not told yet.

    Killed by: looking at the disk only when the index holds no file of the folder.
    """
    folder = _staged(scanned, _show(scanned))
    (folder / "Saison 01" / "S01E02 - Lies.mkv").write_bytes(b"lies" * 4096)
    with monkeypatch.context() as missed:
        report = SimpleNamespace(files_scanned=0, failed_steps=[], unreadable=[])
        missed.setattr("personalscraper.dispatch.post_maintenance.run_scoped_refresh", lambda *_a, **_k: report)
        missed.setattr("personalscraper.dispatch.post_maintenance._scan_disk_incremental", lambda *_a, **_k: 0)
        if path == "filing":
            settle_filing(
                scanned, _filed(scanned, folder), event_bus=EventBus(), registry=MagicMock(), reconcile=lambda: True
            )
        else:
            owe_written(scanned, [folder])
            assert settle_owed(scanned, event_bus=EventBus(), registry=None, reconcile=None) == 0
        assert missing_of(scanned, folder) == "files"
    assert len(_records(scanned)) == 1

    assert settle_owed(scanned, now=time.time() + _HOUR, event_bus=EventBus(), registry=None, reconcile=None) == 1
    assert _held(scanned, folder) == (1, 3, 0)


def test_what_the_scanner_never_records_is_not_missed(scanned: Config) -> None:
    """It would be owed for ever: the names it leaves out, and an entry listed that has no file behind it."""
    folder = _staged(scanned, _show(scanned))
    season = folder / "Saison 01"
    (season / "._S01E02 - Lies.mkv").write_bytes(b"x")
    (folder / "poster.jpg").write_bytes(b"x")  # no video: the act that puts it owes the index by itself
    for stage in (".merge_backup", ".tmp_merge_S01E02"):
        (folder / stage).mkdir()
        (folder / stage / "S01E02 - Lies.mkv").write_bytes(b"x")

    assert missing_of(scanned, folder) is None


def test_what_the_scanner_records_is_missed_until_it_did(scanned: Config) -> None:
    """A hidden video and an empty one have their row like any other: the next refresh gives it."""
    folder = _staged(scanned, _film(scanned))
    for name in (".hidden.mkv", "empty.mkv"):
        (folder / name).touch()
        assert missing_of(scanned, folder) == "files"
        run_scoped_refresh(scanned, scanned.disks[0].id, [folder])
        assert missing_of(scanned, folder) is None


def test_a_video_that_goes_or_cannot_be_read_while_it_is_looked_for_raises_nothing(
    scanned: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The refresh itself says what it could not read: this only compares what is there."""
    folder = _staged(scanned, _show(scanned))
    season = folder / "Saison 01"
    listed = _walker._list_dir_entries

    def lists(path: str) -> list[os.DirEntry[str]]:
        """List a folder whose season goes, and which has an entry with no file behind it.

        Args:
            path: The folder.

        Returns:
            Its entries.
        """
        if path == str(season):
            shutil.rmtree(season)
        entries = listed(path)
        if path == str(folder):
            (folder / "ghost.mkv").unlink()
        return entries

    (folder / "ghost.mkv").write_bytes(b"x")
    monkeypatch.setattr(_walker, "_list_dir_entries", lists)

    assert missing_of(scanned, folder) is None
    assert not season.exists()


@pytest.mark.parametrize(
    "spelt",
    [
        lambda text: unicodedata.normalize("NFC", text),
        lambda text: unicodedata.normalize("NFD", text),
        lambda text: text.replace("?", NTFS_QUESTION_MARK),
    ],
    ids=["NFC", "NFD", "U+F025"],
)
def test_a_name_spelt_otherwise_is_the_same_video(scanned: Config, spelt: Callable[[str], str]) -> None:
    """The index may hold the name as the disk lists it, and the folder be named as the scrape wrote it."""
    folder = _staged(scanned, _film(scanned, "Où es-tu ? (2001)"))
    with closing(sqlite3.connect(str(scanned.indexer.db_path))) as conn, conn:
        conn.create_function("spelt", 1, spelt)
        conn.execute("UPDATE media_file SET filename = spelt(filename)")
        conn.execute("UPDATE path SET rel_path = spelt(rel_path)")

    assert missing_of(scanned, folder) is None
