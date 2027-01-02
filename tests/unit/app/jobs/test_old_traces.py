"""What leaves by itself after 90 days, and everything beside it that stays.

Real stores under ``tmp_path`` and an invented home folder: no file of the machine is read.
"""

from __future__ import annotations

import os
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from typer.testing import CliRunner

from personalscraper.app.history.printed_text import text_left
from personalscraper.app.jobs import old_traces
from personalscraper.app.store.store import build_app_store
from personalscraper.cli import app
from personalscraper.conf.models.config import Config
from personalscraper.core.event_bus import EventBus

_NOW = 1_800_000_000.0
_DAY = 86_400.0


@pytest.fixture
def config(tmp_path: Path, test_config: Config, monkeypatch: pytest.MonkeyPatch) -> Config:
    """A configuration whose three stores are in one data folder, and a home folder holding nothing.

    Args:
        tmp_path: The test's directory.
        test_config: The configuration to start from.
        monkeypatch: Names the configuration in use.

    Returns:
        The configuration.
    """
    data = tmp_path / "data"
    data.mkdir()
    (tmp_path / "home").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PERSONALSCRAPER_CONFIG", str(tmp_path / "home" / ".torrentmate" / "config-prod"))
    made = test_config.model_copy(
        update={
            "paths": test_config.paths.model_copy(update={"data_dir": data}),
            "indexer": test_config.indexer.model_copy(update={"db_path": data / "library.db"}),
            "acquire": test_config.acquire.model_copy(update={"db_path": data / "acquire.db"}),
        }
    )
    assert made.app_db_path.parent == data
    return made


def _ran(config: Config, uid: str, outcome: str, days: float, text: str | None = "what it printed") -> None:
    """Write one ended pass.

    Args:
        config: The configuration.
        uid: Its uid.
        outcome: How it ended.
        days: How many days ago.
        text: What it printed.
    """
    with closing(build_app_store(config)) as store:
        store.printed_text.old(0)  # opens, and migrates
    with closing(sqlite3.connect(config.app_db_path)) as conn:
        conn.execute(
            "INSERT INTO pipeline_run (run_uid, trigger, started_at, ended_at, outcome, output_tail)"
            " VALUES (?, 'schedule', ?, ?, ?, ?)",
            (uid, _NOW - days * _DAY - 5, _NOW - days * _DAY, outcome, text),
        )
        conn.commit()


def _copy(config: Config, name: str, days: float) -> Path:
    """Write one file of the data folder.

    Args:
        config: The configuration.
        name: Its name.
        days: How many days old it is.

    Returns:
        It.
    """
    path = config.paths.data_dir / name
    path.write_bytes(b"a store")
    os.utime(path, (_NOW - days * _DAY, _NOW - days * _DAY))
    return path


def _clear(config: Config) -> dict[str, int]:
    """Run the pass.

    Args:
        config: The configuration.

    Returns:
        Its figures.
    """
    result = old_traces.run(
        config,
        None,  # type: ignore[arg-type]
        event_bus=EventBus(),
        row=None,
        clock=lambda: _NOW,
    )
    assert result.code == 0
    return result.counts


def test_only_the_text_of_an_old_successful_pass_leaves(config: Config) -> None:
    """Every line stays in the history; what did not go well keeps its text for good."""
    _ran(config, "old", "success", 91)
    _ran(config, "recent", "success", 89)
    others = ("error", "killed", "incomplete", "warned", "refused")
    for outcome in others:
        _ran(config, outcome, outcome, 400)

    assert _clear(config)["texts_removed"] == 1

    with closing(sqlite3.connect(config.app_db_path)) as conn:
        texts = dict(conn.execute("SELECT run_uid, output_tail FROM pipeline_run"))
    assert texts == {"old": None, "recent": "what it printed", **dict.fromkeys(others, "what it printed")}


def test_a_pass_that_left_items_in_error_keeps_its_text(config: Config) -> None:
    """Recorded a success since it did not crash, it is shown incomplete: what it printed says which items."""
    _ran(config, "whole", "success", 400)
    _ran(config, "left", "success", 400)
    _ran(config, "command", "success", 400)
    steps = {
        "whole": '[{"name": "scrape", "status": "success", "success_count": 3, "error_count": 0}]',
        "left": '[{"name": "scrape", "status": "success", "success_count": 3, "error_count": 2}]',
        "command": '[{"name": "plex", "status": "success", "counts": {"errors": 1}}]',
    }
    with closing(sqlite3.connect(config.app_db_path)) as conn:
        conn.executemany("UPDATE pipeline_run SET steps_json = ? WHERE run_uid = ?", [(j, u) for u, j in steps.items()])
        conn.commit()

    assert old_traces.find(config, now=_NOW).texts == 1
    assert _clear(config)["texts_removed"] == 1

    with closing(sqlite3.connect(config.app_db_path)) as conn:
        texts = dict(conn.execute("SELECT run_uid, output_tail FROM pipeline_run"))
    assert texts == {"whole": None, "left": "what it printed", "command": "what it printed"}


def test_more_old_passes_than_one_statement_empties_all_leave(config: Config) -> None:
    """The first pass meets a year of them."""
    _ran(config, "first", "success", 200)
    with closing(sqlite3.connect(config.app_db_path)) as conn:
        conn.executemany(
            "INSERT INTO pipeline_run (run_uid, trigger, started_at, ended_at, outcome, output_tail)"
            " VALUES (?, 'schedule', 1, 2, 'success', 'x')",
            [(f"run-{n}",) for n in range(450)],
        )
        conn.commit()

    assert _clear(config)["texts_removed"] == 451
    assert _clear(config)["texts_removed"] == 0


@pytest.mark.parametrize(
    ("outcome", "days", "text", "left"),
    [
        ("success", 91, None, True),
        ("success", 89, None, False),
        ("success", 91, "x", False),
        ("error", 91, None, False),
    ],
)
def test_a_page_says_that_the_text_left_only_when_it_did(
    outcome: str, days: float, text: str | None, left: bool
) -> None:
    """A pass that never had one says so, as before."""
    assert text_left(outcome, _NOW - days * _DAY, text, _NOW) is left


def test_the_old_copies_leave_and_the_latest_of_each_store_stays(config: Config) -> None:
    """By version, not by name: 9 comes before 10."""
    gone = [_copy(config, f"app.db.pre-migration-{n}.bak", 100) for n in (9, 10)]
    kept = [
        _copy(config, "app.db.pre-migration-58.bak", 50),
        _copy(config, "app.db.pre-migration-59.bak", 400),
        _copy(config, "acquire.db.pre-migration-62.bak", 400),
    ]

    assert _clear(config)["copies_removed"] == 2

    assert not any(path.exists() for path in gone)
    assert all(path.exists() for path in kept)


@pytest.mark.parametrize("what", ["folder", "link"])
def test_the_latest_copy_kept_is_a_real_one(config: Config, tmp_path: Path, what: str) -> None:
    """A folder or a broken link of a later version is no copy: the only real one stays."""
    real = _copy(config, "app.db.pre-migration-59.bak", 400)
    later = config.paths.data_dir / "app.db.pre-migration-60.bak"
    if what == "folder":
        later.mkdir()
    else:
        later.symlink_to(tmp_path / "gone")

    assert _clear(config)["copies_removed"] == 0
    assert real.exists()


def test_nothing_but_a_migration_s_copy_is_ever_removed(config: Config, tmp_path: Path) -> None:
    """The stores, a named copy, another store's, a link, a folder, one of another place: all stay."""
    _copy(config, "app.db.pre-migration-59.bak", 1)
    names = (
        "library.db",
        "acquire.db",
        "app.db.corrupt-1",
        "app.db.pre-migration-7.bak.gz",
        "app.db.pre-migration-7.bak-journal",
        "app.db.pre-migration-.bak",
        "app.db.pre-migration-07.bak",
        "my-app.db.pre-migration-7.bak",
        "app-staging.db.pre-migration-7.bak",
        "appXdb.pre-migration-7.bak",
        "app.db.before-the-change.bak",
    )
    kept = [_copy(config, name, 400) for name in names]
    target = tmp_path / "elsewhere.bak"
    target.write_bytes(b"x")
    os.utime(target, (1, 1))
    link = config.paths.data_dir / "app.db.pre-migration-5.bak"
    link.symlink_to(target)
    folder = config.paths.data_dir / "app.db.pre-migration-6.bak"
    folder.mkdir()
    os.utime(folder, (1, 1))
    below = config.paths.data_dir / "deeper"
    below.mkdir()
    (below / "app.db.pre-migration-7.bak").write_bytes(b"x")
    os.utime(below / "app.db.pre-migration-7.bak", (1, 1))

    assert _clear(config)["copies_removed"] == 0

    assert all(path.exists() for path in [*kept, target, folder, below / "app.db.pre-migration-7.bak"])
    assert link.is_symlink()


def test_a_store_kept_out_of_the_data_folder_has_none_of_its_copies_removed(config: Config, tmp_path: Path) -> None:
    """Only the environment's own folder is ever looked at."""
    other = tmp_path / "other"
    other.mkdir()
    for n in (1, 2):
        (other / f"library.db.pre-migration-{n}.bak").write_bytes(b"x")
        os.utime(other / f"library.db.pre-migration-{n}.bak", (1, 1))
    away = config.model_copy(update={"indexer": config.indexer.model_copy(update={"db_path": other / "library.db"})})

    assert _clear(away)["copies_removed"] == 0
    assert len(list(other.iterdir())) == 2


@pytest.mark.parametrize("mark", old_traces.WAY_BACK)
def test_no_copy_leaves_while_the_previous_version_may_be_put_back(config: Config, tmp_path: Path, mark: str) -> None:
    """Its texts leave all the same: it never reads them."""
    _ran(config, "old", "success", 91)
    old = _copy(config, "app.db.pre-migration-9.bak", 400)
    _copy(config, "app.db.pre-migration-59.bak", 1)
    stands = tmp_path / "home" / mark
    stands.parent.mkdir(parents=True, exist_ok=True)
    stands.write_text("x", encoding="utf-8")

    assert _clear(config) == {"texts_removed": 1, "copies_removed": 0}
    assert old.exists()

    stands.unlink()
    assert _clear(config)["copies_removed"] == 1


def test_an_installation_that_never_had_a_previous_version_is_not_held_by_its_own_settings(
    config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The folder of the previous version's settings may be the one in use."""
    own = tmp_path / "home" / ".torrentmate" / "config"
    own.mkdir(parents=True)
    monkeypatch.setenv("PERSONALSCRAPER_CONFIG", str(own))

    assert old_traces.way_back(tmp_path / "home", own) is None


def test_the_settings_in_use_are_those_the_command_line_names(
    config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A shell that still names the previous version's folder does not lift what that folder holds."""
    former = tmp_path / "home" / ".torrentmate" / "config"
    former.mkdir(parents=True)
    monkeypatch.setenv("PERSONALSCRAPER_CONFIG", str(former))
    old = _copy(config, "app.db.pre-migration-9.bak", 400)
    _copy(config, "app.db.pre-migration-59.bak", 1)
    monkeypatch.setattr("personalscraper.conf.loader.load_config", lambda *_args, **_kwargs: config)
    monkeypatch.setattr("personalscraper.cli.load_config", lambda *_args, **_kwargs: config, raising=False)
    monkeypatch.setattr("personalscraper.commands.old_traces.time.time", lambda: _NOW)
    named = str(former.parent / "config-prod")

    for asked in (["old-traces", "--dry-run"], ["old-traces"]):
        ran = CliRunner().invoke(app, ["--config", named, *asked])
        assert ran.exit_code == 0, ran.output
        assert old.name not in "".join(ran.output.split())
    assert old.exists()


def test_a_copy_that_cannot_be_removed_fails_the_pass_and_stops_no_other(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Told by the pass, and named in the log."""
    stuck = _copy(config, "app.db.pre-migration-8.bak", 400)
    gone = _copy(config, "app.db.pre-migration-9.bak", 400)
    _copy(config, "app.db.pre-migration-59.bak", 1)
    real = Path.unlink

    def unlink(path: Path, missing_ok: bool = False) -> None:
        if path == stuck:
            raise PermissionError("no")
        real(path, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink)

    result = old_traces.run(config, None, event_bus=EventBus(), row=None, clock=lambda: _NOW)  # type: ignore[arg-type]

    assert result.code == 1
    assert result.counts == {"texts_removed": 0, "copies_removed": 1, "copies_not_removed": 1}
    assert stuck.exists() and not gone.exists()


def test_a_dry_run_names_what_would_leave_and_removes_nothing(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """The command by hand, then for good."""
    _ran(config, "old", "success", 91)
    old = _copy(config, "app.db.pre-migration-9.bak", 400)
    _copy(config, "app.db.pre-migration-59.bak", 1)
    monkeypatch.setattr("personalscraper.conf.loader.load_config", lambda *_args, **_kwargs: config)
    monkeypatch.setattr("personalscraper.cli.load_config", lambda *_args, **_kwargs: config, raising=False)
    monkeypatch.setattr("personalscraper.commands.old_traces.time.time", lambda: _NOW)

    tried = CliRunner().invoke(app, ["old-traces", "--dry-run"])

    assert tried.exit_code == 0, tried.output
    assert old.name in "".join(tried.output.split())
    assert old.exists()
    with closing(build_app_store(config)) as store:
        assert store.printed_text.old(_NOW) == 1

    assert CliRunner().invoke(app, ["old-traces"]).exit_code == 0
    assert not old.exists()
