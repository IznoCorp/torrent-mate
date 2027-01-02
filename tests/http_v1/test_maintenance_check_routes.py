"""The library's checks on v1: each one's last result, its findings, and one run alone.

The results are kept by ``library-validate``, run here on folders of ``tmp_path``. Every title and id is invented.
"""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Callable
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.accounts.rights import Right
from personalscraper.app.library.checks import CHECK_NAMES
from personalscraper.app.supervisor.ids import RunUid
from personalscraper.app.supervisor.model import (
    AcquisitionJob,
    ActVerb,
    CrossSeedJob,
    HandAct,
    JobKind,
    MaintenanceJob,
    RunKind,
    RunOptions,
    RunRequest,
    RunTrigger,
    ScheduledJob,
    TunnelAction,
    TunnelJob,
)
from personalscraper.conf.models.config import Config
from personalscraper.core.app_store import ensure_app_schema
from personalscraper.indexer.db import ensure_library_schema
from tests._media_files import write_placeholder_media
from tests.commands._e2e_helpers import run_cli
from tests.unit.app.library.world import FixtureIndex

_VIEW = frozenset({Right.SYSTEM_VIEW})
_PILOT = frozenset({Right.PIPELINE_CONTROL})
_RUN = "/maintenance/actions/library-validate/run"


@pytest.fixture
def shelves(test_config: Config) -> Path:
    """The stores, and on the first disk a film with a video and no poster.

    Args:
        test_config: The synthetic configuration.

    Returns:
        The film's folder.
    """
    assert test_config.indexer.db_path is not None
    path = Path(test_config.indexer.db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    test_config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    ensure_library_schema(path)
    ensure_app_schema(test_config.app_db_path)
    for disk in test_config.disks:
        disk.path.mkdir(parents=True, exist_ok=True)
    folder = test_config.disks[0].path / test_config.category("movies").folder_name / "The Amber Tide (2019)"
    folder.mkdir(parents=True)
    write_placeholder_media(folder / "The Amber Tide.mkv", 200_000_000)
    index = FixtureIndex(path)
    item = index.item("The Amber Tide", kind="movie", year=2019, tmdb="7700001")
    index.movie_file(item, "movies/The Amber Tide (2019)")
    index.attribute(item, "dispatch_path", str(folder))
    index.conn.close()
    return folder


def _validate(config: Config, *arguments: str) -> None:
    """Run ``library-validate`` over the configuration.

    Args:
        config: The configuration.
        arguments: Its options.
    """
    with patch("personalscraper.conf.loader.load_config", return_value=config):
        result = run_cli(["library-validate", *arguments])
    assert result.exit_code == 0, result.output


def _check(client: TestClient, name: str) -> dict[str, object]:
    """One check of the list.

    Args:
        client: The signed-in client.
        name: The check.

    Returns:
        Its entry.
    """
    return next(one for one in client.get("/maintenance/checks").json() if one["check"] == name)


def test_every_check_is_listed_and_none_has_run(v1_client: Callable[..., TestClient], shelves: Path) -> None:
    """Before any verification, each check says it never ran."""
    body = v1_client(rights=_VIEW).get("/maintenance/checks").json()

    assert [one["check"] for one in body] == list(CHECK_NAMES)
    assert body[0] == {
        "check": CHECK_NAMES[0],
        "checkedAt": None,
        "findings": 0,
        "unread": 0,
        "running": False,
    }


def test_a_check_run_alone_keeps_its_findings_and_touches_no_other(
    v1_client: Callable[..., TestClient], test_config: Config, shelves: Path
) -> None:
    """``--check poster_present`` keeps that check's result, each finding named by its provider id."""
    _validate(test_config, "--check", "poster_present")
    client = v1_client(rights=_VIEW)

    assert _check(client, "poster_present")["findings"] == 1
    assert _check(client, "nfo_present")["checkedAt"] is None
    body = client.get("/maintenance/checks/poster_present").json()
    assert body["media"] == [
        {
            "title": "The Amber Tide",
            "year": 2019,
            "kind": "movie",
            "ref": {"provider": "tmdb", "providerId": "7700001"},
        }
    ]
    assert shelves.is_dir()


def test_a_whole_verification_keeps_every_check_and_a_narrowed_one_keeps_none(
    v1_client: Callable[..., TestClient], test_config: Config, shelves: Path
) -> None:
    """A verification of one disk says nothing of the others: what is kept stays."""
    _validate(test_config, "--disk", test_config.disks[0].id)
    client = v1_client(rights=_VIEW)
    assert _check(client, "poster_present")["checkedAt"] is None

    _validate(test_config)

    assert _check(client, "poster_present")["findings"] == 1
    assert _check(client, "video_present")["findings"] == 0
    assert _check(client, "video_present")["checkedAt"] is not None


def test_a_disk_away_is_counted_unread(
    v1_client: Callable[..., TestClient], test_config: Config, shelves: Path
) -> None:
    """« Nothing found » is never said of a disk that was not read."""
    test_config.disks[1].path.rmdir()

    _validate(test_config, "--check", "video_present")

    assert _check(v1_client(rights=_VIEW), "video_present")["unread"] == 1


def test_one_check_is_asked_as_a_blank_run(v1_client: Callable[..., TestClient], shelves: Path) -> None:
    """The run carries the check as its option, is no writer, and the check says it runs."""
    client = v1_client(rights=_VIEW | _PILOT)

    response = client.post(_RUN, json={"dryRun": True, "check": "poster_present"})

    assert response.status_code == 200
    request = client.app.state.services.app_store.runs.get(RunUid(response.json()["uid"]))  # type: ignore[attr-defined]
    assert (request.kind, request.asked_job) == (
        RunKind.JOB,
        MaintenanceJob("library-validate", True, (("check", "poster_present"),)),
    )
    assert _check(client, "poster_present")["running"] is True
    assert _check(client, "nfo_present")["running"] is False
    again = client.post(_RUN, json={"check": "poster_present"})
    assert (again.status_code, again.json()["code"]) == (409, "maintenance.duplicate")


@pytest.mark.parametrize(
    ("path", "body", "status", "code"),
    [
        (_RUN, {"dryRun": False, "check": "poster_present"}, 400, "request.invalid"),
        ("/maintenance/actions/library-clean/run", {"check": "poster_present"}, 400, "request.invalid"),
        (_RUN, {"check": "no_such_check"}, 404, "maintenance.action_unknown"),
    ],
    ids=["never-for-real", "only-the-verification", "unknown"],
)
def test_a_check_is_refused_outside_its_blank_run(
    v1_client: Callable[..., TestClient], shelves: Path, path: str, body: dict[str, object], status: int, code: str
) -> None:
    """A check alone never fixes, and is no option of another action."""
    response = v1_client(rights=_PILOT | frozenset({Right.LIBRARY_DELETE})).post(path, json=body)

    assert (response.status_code, response.json()["code"]) == (status, code)


def test_the_reads_ask_the_right_to_view_the_system(v1_client: Callable[..., TestClient], shelves: Path) -> None:
    """``pipeline.control`` alone does not read."""
    client = v1_client(rights=_PILOT)

    for path in ("/maintenance/checks", "/maintenance/checks/poster_present"):
        response = client.get(path)
        assert (response.status_code, response.json()["code"]) == (403, "right.missing")


#: One request of every kind that is no run of the verification.
_OTHER_REQUESTS = {
    "pipeline": (RunKind.PIPELINE, RunOptions()),
    "rescrape": (RunKind.RESCRAPE, RunOptions(item_id=1)),
    "acquisition": (RunKind.ACQUISITION, AcquisitionJob(kind=JobKind.DETECT)),
    "tunnel": (RunKind.TUNNEL, TunnelJob(TunnelAction.START, "tunnel-1")),
    "maintenance": (RunKind.MAINTENANCE, MaintenanceJob("library-clean", False)),
    "scheduled-job": (RunKind.JOB, ScheduledJob("owed-retry")),
    "cross-seed": (RunKind.CROSS_SEED, CrossSeedJob(info_hash="a" * 40, tracker=None, by_hand=True)),
    "act": (RunKind.ACT, HandAct(ActVerb.DELETE_LIBRARY, "media:1", "The Amber Tide", {})),
}


@pytest.mark.parametrize("asked", list(_OTHER_REQUESTS))
def test_the_checks_are_read_while_any_other_request_waits(
    v1_client: Callable[..., TestClient], shelves: Path, asked: str
) -> None:
    """A request that is no maintenance action covers no check, and neither read fails on it."""
    client = v1_client(rights=_VIEW)
    kind, options = _OTHER_REQUESTS[asked]
    request = RunRequest.ask(kind, RunTrigger.SYSTEM, options, AccountId("account-admin"), time.time())
    client.app.state.services.app_store.runs.insert(request)  # type: ignore[attr-defined]

    listed = client.get("/maintenance/checks")
    one = client.get("/maintenance/checks/poster_present")

    assert (listed.status_code, one.status_code) == (200, 200)
    assert {check["running"] for check in listed.json()} == {False}
    assert one.json()["running"] is False


def test_a_trial_of_the_fixes_keeps_what_still_stands(
    v1_client: Callable[..., TestClient], test_config: Config, shelves: Path
) -> None:
    """``--fix`` without ``--apply`` renames nothing: the fault it would fix is still a finding."""
    misnamed = shelves.parent / "Paper Lighthouse"
    misnamed.mkdir()
    write_placeholder_media(misnamed / "Paper Lighthouse.mkv", 200_000_000)
    (misnamed / "Paper Lighthouse.nfo").write_text("<movie><title>Paper Lighthouse</title><year>2021</year></movie>")

    _validate(test_config, "--fix", "--check", "dir_naming")

    assert misnamed.is_dir()
    titles = [one["title"] for one in v1_client(rights=_VIEW).get("/maintenance/checks/dir_naming").json()["media"]]
    assert titles == ["Paper Lighthouse"]


def test_a_folder_the_index_spells_in_another_case_is_the_same_medium(
    v1_client: Callable[..., TestClient], test_config: Config, shelves: Path
) -> None:
    """The volume ignores case: the finding keeps its sheet."""
    assert test_config.indexer.db_path is not None
    with sqlite3.connect(str(test_config.indexer.db_path)) as conn:
        conn.execute("UPDATE item_attribute SET value = upper(value) WHERE key = 'dispatch_path'")
    _validate(test_config, "--check", "poster_present")

    body = v1_client(rights=_VIEW).get("/maintenance/checks/poster_present").json()

    assert body["media"][0]["ref"] == {"provider": "tmdb", "providerId": "7700001"}
