"""Every maintenance command run from the interface hands it facts it words, never its terminal's sentences.

WHAT IT PAYS FOR. « would link=0, unmatched=1 », « total_findings », « add --apply », a file's path on the server and a
UTC time reached the page (played on dev, 2026-12-27). Each command of the catalogue is run as v1's worker runs it, over
a temporary library, and what the history keeps of it is read.
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

import pytest

from personalscraper.app.maintenance import execution
from personalscraper.app.maintenance.actions import CATALOGUE
from personalscraper.app.supervisor.model import Lane
from personalscraper.conf.loader import load_config
from personalscraper.conf.models.config import Config
from personalscraper.indexer.db import ensure_library_schema
from tests.unit.app.supervisor.test_maintenance_body import _real_config

#: What a terminal says and a page must not: a flag, a log line's time, a colour, a table's rules, a JSON file of the
#: server's, a counter named as the code names it.
TERMINAL = re.compile(r"--\w|\x1b|\d{4}-\d\d-\d\d[T ]\d\d:|[│┃┏━]|\.json\b|\b[a-z]+_[a-z_]+\b|\w=\d")

#: What no test over a temporary folder can run: a provider's answer, a volume of its own, the worker's hold.
_ELSEWHERE = {
    "library-catalogue-refresh",
    "library-index",
    "library-scan",
    "library-verify",
    "acquisition-follow-duplicates",
    "acquisition-follows-reproject",
}


def _library(root: Path, monkeypatch: pytest.MonkeyPatch) -> Config:
    """A configuration over a temporary library, and the environment its child reads.

    Args:
        root: The folder everything stands under.
        monkeypatch: The test's patcher.

    Returns:
        The configuration.
    """
    root.mkdir()
    config_dir = _real_config(root)
    monkeypatch.setenv("PERSONALSCRAPER_CONFIG", str(config_dir))
    monkeypatch.setenv("PERSONALSCRAPER_ENV_FILE", str(root / "no.env"))
    monkeypatch.setenv("PERSONALSCRAPER_LANG", "fr")
    config = load_config(config_dir)
    config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    assert config.indexer.db_path is not None
    ensure_library_schema(config.indexer.db_path)
    return config


def _kept(config: Config, action_id: str, *, dry_run: bool) -> tuple[str, str]:
    """Run an action as v1's worker does, the real command as its child.

    Args:
        config: The configuration.
        action_id: The action.
        dry_run: The mode.

    Returns:
        The outcome and the output the history keeps.
    """
    uid = "a" * 32
    execution.run_action(
        config, run_uid=uid, action_id=action_id, dry_run=dry_run, trigger="web", lane=Lane.JOBS, asked_at=0.0
    )
    conn = sqlite3.connect(str(config.app_db_path))
    try:
        row = conn.execute("SELECT outcome, output_tail FROM pipeline_run WHERE run_uid = ?", (uid,)).fetchone()
    finally:
        conn.close()
    return str(row[0]), str(row[1])


def _said(output: str) -> str:
    """What the page prints as it came: the output less its log lines and its one line of facts."""
    lines = [line for line in output.splitlines() if not re.match(r"\d{4}-\d\d-\d\d[T ]\S+ \[\w+ *\]", line)]
    # The disk's name is the configuration's, which a person wrote.
    return "\n".join(line for line in lines if not line.startswith('{"')).replace("drive_a", "Disque")


@pytest.mark.parametrize("action_id", sorted(set(CATALOGUE) - _ELSEWHERE))
def test_a_command_hands_the_page_facts_and_no_terminal_words(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, action_id: str
) -> None:
    """What is not the one line of facts is a sentence a person reads."""
    config = _library(tmp_path / "real", monkeypatch)
    disk = config.disks[0]
    movie = disk.path / config.category(disk.categories[0]).folder_name / "Un film (2001)"
    movie.mkdir(parents=True, exist_ok=True)
    (movie / "film.mkv").write_bytes(b"x" * 2048)

    outcome, output = _kept(config, action_id, dry_run=CATALOGUE[action_id].dry_run)

    assert outcome in {"success", "warned"}, output
    assert output.strip(), "the command says nothing"
    assert not TERMINAL.search(_said(output)), _said(output)


def test_a_diagnosis_that_warns_is_warned_and_hands_its_checks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A check that finds something ran to its end: never a failure, no error, its findings counted."""
    config = _library(tmp_path / "real", monkeypatch)
    conn = sqlite3.connect(str(config.indexer.db_path))
    conn.execute("INSERT INTO scan_run (generation, mode, started_at, status) VALUES (1, 'full', 1, 'running')")
    conn.commit()
    conn.close()

    outcome, output = _kept(config, "library-doctor", dry_run=False)

    assert outcome == "warned", output
    facts = json.loads(next(line for line in output.splitlines() if line.startswith('{"')))
    assert {"check": "no_stuck_scan_run", "status": "warn", "count": 1} in facts["checks"]


def test_a_check_that_could_not_read_says_so_and_names_the_disk() -> None:
    """A disk away and an unreadable store are told apart from a count of zero."""
    from personalscraper.commands.library.doctor import CheckResult, CheckStatus, DoctorReport

    facts = DoctorReport(
        checks=[
            CheckResult(name="phantom_paths", status=CheckStatus.WARN, message="", count=0, disks=("Films",)),
            CheckResult(name="index_outbox_failed", status=CheckStatus.WARN, message="", unread=True),
        ]
    ).for_interface()
    assert facts["checks"] == [
        {"check": "phantom_paths", "status": "warn", "count": 0, "disks": ["Films"]},
        {"check": "index_outbox_failed", "status": "warn", "count": None, "unread": True},
    ]


def test_the_diagnosis_hands_the_disk_away_and_the_store_unread(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The two checks fill what the page words."""
    from unittest.mock import patch

    from personalscraper.commands.library.doctor import _check_index_outbox_failed, _check_phantom_paths
    from personalscraper.indexer.reconcile import PathMissingScan

    conn = sqlite3.connect(":memory:")
    away = PathMissingScan(missing=[], unverified_disks=["Films"])
    with patch("personalscraper.indexer.reconcile.scan_path_missing", return_value=away):
        assert _check_phantom_paths(conn).disks == ("Films",)
    locked = sqlite3.OperationalError("database is locked")
    with patch("personalscraper.indexer.outbox._drain.lost_failed_rows", side_effect=locked):
        assert _check_index_outbox_failed(conn).unread
    conn.close()


@pytest.mark.parametrize("interface", [True, False], ids=["interface", "terminal"])
def test_the_subtitles_left_and_the_folders_unread_are_said(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], interface: bool
) -> None:
    """What the pass left, or could not read, was in the technical log alone."""
    from personalscraper.commands.library.name_subtitles import _print
    from personalscraper.core.unread import Unread, UnreadReason
    from personalscraper.i18n import Language, use_language
    from personalscraper.maintenance.subtitle_names import MediumNames, NotNamed, SubtitleName, SubtitleNames

    names = [
        SubtitleName("Subs/2.srt", "Alien.srt", silent=True),
        SubtitleName("CD2.srt", None, NotNamed.OWNER_UNKNOWN),
        SubtitleName("Alien.fre.idx", None, NotNamed.LANGUAGE_UNKNOWN),
    ]
    found = SubtitleNames([MediumNames(Path("/disk/Alien (1979)"), names)], 1, [Unread("Un/Subs", UnreadReason.FOLDER)])
    if interface:
        monkeypatch.setenv("PERSONALSCRAPER_RUN_UID", "run")
    else:
        monkeypatch.delenv("PERSONALSCRAPER_RUN_UID", raising=False)

    with use_language(Language("en")):
        _print(found, apply=True, named=1, untold=["Alien (1979)"])

    said = capsys.readouterr().out
    if interface:
        facts, *others = said.splitlines()
        assert json.loads(facts)["plex_untold"] == ["Alien (1979)"]
        assert [len(one["notes"]) for one in json.loads(facts)["subtitle_groups"]] == [3]
        assert others == ["Not read: Un/Subs (folder cannot be read)"]
        said = "\n".join(json.loads(facts)["subtitle_groups"][0]["notes"])
    else:
        assert "Un/Subs" in said and "Plex could not be told" in said
    assert "its language could not be read" in said.splitlines()[0 if interface else 1]
    assert "CD2.srt" in said and "which video it goes with is unknown" in said
    assert "Alien.fre.idx" in said and "it is beside its video" in said
