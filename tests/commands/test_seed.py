"""Tests for ``personalscraper seed`` CLI group (seed-pure feature, criterion 4).

Verifies that mark/unmark call add_tags/remove_tags with [SEED_PURE] for the
given hash, and that list filters completed torrents by the SEED_PURE tag.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from typer.testing import CliRunner

runner = CliRunner()


def _make_app():
    """Import the root CLI app (triggers seed registration)."""
    # Import cli.py which registers all command groups as side-effects.
    import personalscraper.cli as _cli  # noqa: F401
    from personalscraper.cli_app import app

    return app


def _make_torrent_item(name: str, hash_: str, tags: list[str]):
    """Build a minimal TorrentItem for use in list tests."""
    from personalscraper.api.torrent._base import TorrentItem

    return TorrentItem(
        hash=hash_,
        name=name,
        size_bytes=1024,
        progress=1.0,
        state="uploading",
        tags=tags,
    )


# ---------------------------------------------------------------------------
# mark
# ---------------------------------------------------------------------------


def _invoke_seed(app, args: list[str], torrent_client=None):
    """Invoke a seed sub-command with a mocked per_step_boundary and app_context.

    Patches ``per_step_boundary`` so no real config/client is needed.
    The ``ctx.obj`` is set to a MagicMock with a ``config`` attribute so
    Typer's callback injects it correctly.

    Args:
        app: The root Typer app.
        args: CLI args (e.g. ``["seed", "mark", "deadbeef"]``).
        torrent_client: The mock torrent client to inject into app_context
            (None simulates "not configured").

    Returns:
        The typer.testing.Result.
    """
    from personalscraper.cli_state import AppCtx

    mock_app_context = MagicMock()
    mock_app_context.torrent_client = torrent_client

    with (
        patch("personalscraper.commands.seed.per_step_boundary") as mock_boundary,
        patch("personalscraper.commands.seed.cli_helpers.get_settings", return_value=MagicMock()),
    ):
        mock_boundary.return_value.__enter__ = MagicMock(return_value=mock_app_context)
        mock_boundary.return_value.__exit__ = MagicMock(return_value=False)

        obj = AppCtx(config=MagicMock(), config_override=None)
        result = runner.invoke(app, args, obj=obj)

    return result, mock_app_context


def test_seed_mark_calls_add_tags():
    """Seed mark <hash> calls torrent_client.add_tags(hash, [SEED_PURE])."""
    from personalscraper.core.tags import SEED_PURE

    mock_client = MagicMock()
    app = _make_app()
    result, _ = _invoke_seed(app, ["seed", "mark", "deadbeef"], torrent_client=mock_client)

    assert result.exit_code == 0, result.output
    mock_client.add_tags.assert_called_once_with("deadbeef", [SEED_PURE])


def test_seed_mark_no_client_exits_nonzero():
    """Seed mark exits 1 when torrent_client is None (not configured)."""
    app = _make_app()
    result, _ = _invoke_seed(app, ["seed", "mark", "deadbeef"], torrent_client=None)

    assert result.exit_code == 1


# ---------------------------------------------------------------------------
# unmark
# ---------------------------------------------------------------------------


def test_seed_unmark_calls_remove_tags():
    """Seed unmark <hash> calls torrent_client.remove_tags(hash, [SEED_PURE])."""
    from personalscraper.core.tags import SEED_PURE

    mock_client = MagicMock()
    app = _make_app()
    result, _ = _invoke_seed(app, ["seed", "unmark", "deadbeef"], torrent_client=mock_client)

    assert result.exit_code == 0, result.output
    mock_client.remove_tags.assert_called_once_with("deadbeef", [SEED_PURE])


# ---------------------------------------------------------------------------
# list
# ---------------------------------------------------------------------------


def test_seed_list_filters_by_seed_pure_tag():
    """Seed list shows only torrents whose tags contain SEED_PURE."""
    from personalscraper.core.tags import SEED_PURE

    tagged = _make_torrent_item("Movie.2024", "aaaa", [SEED_PURE])
    untagged = _make_torrent_item("Show.S01", "bbbb", [])

    mock_client = MagicMock()
    mock_client.get_completed.return_value = [tagged, untagged]

    app = _make_app()
    result, _ = _invoke_seed(app, ["seed", "list"], torrent_client=mock_client)

    assert result.exit_code == 0, result.output
    assert "Movie.2024" in result.output
    assert "Show.S01" not in result.output
    # Verify the client was queried exactly once
    mock_client.get_completed.assert_called_once()


def test_seed_list_no_tagged_torrents_shows_empty():
    """Seed list with no seed-pure torrents prints a message and exits 0."""
    mock_client = MagicMock()
    mock_client.get_completed.return_value = []

    app = _make_app()
    result, _ = _invoke_seed(app, ["seed", "list"], torrent_client=mock_client)

    assert result.exit_code == 0


# ---------------------------------------------------------------------------
# Layering guard
# ---------------------------------------------------------------------------


def test_seed_module_does_not_import_indexer():
    """commands/seed.py must not import indexer or pipeline internals."""
    import importlib
    import sys

    # Remove cached module if already imported
    for key in list(sys.modules.keys()):
        if "commands.seed" in key:
            del sys.modules[key]

    mod = importlib.import_module("personalscraper.commands.seed")
    src = mod.__file__ or ""
    import ast
    import pathlib

    tree = ast.parse(pathlib.Path(src).read_text())
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            module = getattr(node, "module", "") or ""
            assert "indexer" not in module, f"Forbidden import of indexer in {module}"
            assert "pipeline" not in module, f"Forbidden import of pipeline in {module}"


# ---------------------------------------------------------------------------
# sweep
# ---------------------------------------------------------------------------

_PIPELINE_RUN_DDL = """
CREATE TABLE pipeline_run (
    id INTEGER PRIMARY KEY AUTOINCREMENT, run_uid TEXT UNIQUE NOT NULL, trigger TEXT NOT NULL,
    dry_run INTEGER NOT NULL DEFAULT 0, started_at REAL NOT NULL, ended_at REAL, outcome TEXT,
    steps_json TEXT, error TEXT, pid INTEGER, kind TEXT NOT NULL DEFAULT 'pipeline',
    command TEXT NULL, options_json TEXT NULL, output_tail TEXT NULL
)
"""


class _SweepClient:
    """A torrent client holding a fixed set of torrents, or failing on every call."""

    def __init__(self, items: list, *, fail: bool = False) -> None:
        """Hold *items*.

        Args:
            items: The torrents the client holds.
            fail: Raise on every call instead.
        """
        self.items = items
        self.fail = fail

    def get_by_hashes(self, hashes: set[str]) -> list:
        """Return the held torrents among *hashes*.

        Args:
            hashes: Info hashes asked for.

        Returns:
            The held torrents asked for.

        Raises:
            ConnectionError: When built with ``fail``.
        """
        if self.fail:
            raise ConnectionError("qBittorrent unreachable")
        return [i for i in self.items if i.hash in hashes]


@pytest.fixture
def sweep_env(tmp_path, monkeypatch):
    """A temp acquire store with two C411 obligations and a config whose indexer DB holds pipeline_run.

    Yields:
        ``(store, config, acquire_db, library_db)``.
    """
    import sqlite3
    from types import SimpleNamespace

    from personalscraper.acquire.domain import SeedObligation
    from personalscraper.acquire.store import build_acquire_store
    from personalscraper.conf.models.acquire import AcquireConfig

    monkeypatch.delenv("PERSONALSCRAPER_RUN_UID", raising=False)
    monkeypatch.delenv("PM2_HOME", raising=False)
    library_db = tmp_path / "library.db"
    conn = sqlite3.connect(str(library_db))
    conn.executescript(_PIPELINE_RUN_DDL)
    conn.close()
    acquire_db = tmp_path / "acquire.db"
    store = build_acquire_store(AcquireConfig(db_path=acquire_db))
    for h in ("met", "gone"):
        store.seed.add(
            SeedObligation(info_hash=h, source_tracker="c411", min_seed_time_s=259_200, min_ratio=1.0, added_at=1)
        )
    config = SimpleNamespace(indexer=SimpleNamespace(db_path=library_db))
    try:
        yield store, config, acquire_db, library_db
    finally:
        store.close()


def _invoke_sweep(args: list[str], store, config, client):
    """Invoke ``seed sweep`` with *client* and *store* behind a patched per_step_boundary.

    Args:
        args: Extra CLI args after ``seed sweep``.
        store: The acquire store the command sweeps.
        config: The config handed through ``ctx.obj``.
        client: The torrent client, or ``None`` for « not configured ».

    Returns:
        The typer.testing.Result.
    """
    from personalscraper.cli_state import AppCtx

    app_context = MagicMock()
    app_context.torrent_client = client
    app_context.acquire.store = store
    # The root callback reloads the config from disk over ``obj``: hand it ours.
    with (
        patch("personalscraper.conf.loader.resolve_config_path", return_value=None),
        patch("personalscraper.conf.loader.load_config", return_value=config),
        patch("personalscraper.commands.seed.per_step_boundary") as mock_boundary,
        patch("personalscraper.commands.seed.cli_helpers.get_settings", return_value=MagicMock()),
    ):
        mock_boundary.return_value.__enter__ = MagicMock(return_value=app_context)
        mock_boundary.return_value.__exit__ = MagicMock(return_value=False)
        return runner.invoke(_make_app(), ["seed", "sweep", *args], obj=AppCtx(config=config, config_override=None))


def _seed_rows(acquire_db) -> dict:
    """Read ``(satisfied_at, absent_since, released_at)`` per info hash."""
    import sqlite3

    with sqlite3.connect(acquire_db) as conn:
        rows = conn.execute("SELECT info_hash, satisfied_at, absent_since, released_at FROM seed_obligation")
        return {r[0]: r[1:] for r in rows}


def _run_rows(library_db) -> list:
    """Read the pipeline_run rows as dicts."""
    import sqlite3

    conn = sqlite3.connect(library_db)
    conn.row_factory = sqlite3.Row
    rows = [dict(r) for r in conn.execute("SELECT * FROM pipeline_run")]
    conn.close()
    return rows


def _met_item():
    """The ``met`` torrent, seeded 72 h."""
    from personalscraper.api.torrent._base import TorrentItem

    return TorrentItem(hash="met", name="met", size_bytes=1, progress=1.0, state="stalledUP", seeding_time_s=259_200)


def test_seed_sweep_prints_its_report_and_records_its_run(sweep_env):
    """Exit 0, one JSON line, the ledger stamped, and a success pipeline_run row carrying the counts."""
    import json

    store, config, acquire_db, library_db = sweep_env
    result = _invoke_sweep([], store, config, _SweepClient([_met_item()]))
    assert result.exit_code == 0, result.output
    report = json.loads(result.output.strip().splitlines()[-1])
    assert report == {
        "open": 2,
        "satisfied": 1,
        "marked_absent": 1,
        "released": 0,
        "client_error": False,
        "dry_run": False,
    }
    rows = _seed_rows(acquire_db)
    assert rows["met"][0] is not None and rows["gone"][1] is not None
    (run,) = _run_rows(library_db)
    assert (run["command"], run["outcome"], run["trigger"]) == ("seed-sweep", "success", "cli")
    counts = json.loads(run["steps_json"])[0]["counts"]
    assert counts == {"open": 2, "satisfied": 1, "marked_absent": 1, "released": 0}


def test_seed_sweep_client_error_exits_1_and_records_the_error(sweep_env):
    """A failing client: exit 1, nothing written, the run row closed ``error`` with its reason."""
    store, config, acquire_db, library_db = sweep_env
    result = _invoke_sweep([], store, config, _SweepClient([], fail=True))
    assert result.exit_code == 1
    assert _seed_rows(acquire_db) == {"met": (None, None, None), "gone": (None, None, None)}
    (run,) = _run_rows(library_db)
    assert (run["outcome"], run["error"]) == ("error", "torrent client error, nothing written")


def test_seed_sweep_without_client_exits_1(sweep_env):
    """No torrent client configured: exit 1 and an error run row."""
    store, config, _acquire_db, library_db = sweep_env
    result = _invoke_sweep([], store, config, None)
    assert result.exit_code == 1
    (run,) = _run_rows(library_db)
    assert run["outcome"] == "error"


def test_seed_sweep_dry_run_writes_nothing(sweep_env):
    """--dry-run counts, writes no ledger column and no run row."""
    import json

    store, config, acquire_db, library_db = sweep_env
    result = _invoke_sweep(["--dry-run"], store, config, _SweepClient([_met_item()]))
    assert result.exit_code == 0, result.output
    assert json.loads(result.output.strip().splitlines()[-1])["satisfied"] == 1
    assert _seed_rows(acquire_db) == {"met": (None, None, None), "gone": (None, None, None)}
    assert _run_rows(library_db) == []


def test_seed_sweep_confirm_absent_after_is_wired(sweep_env):
    """The default delay keeps a just-absent torrent; --confirm-absent-after 0 releases it."""
    store, config, acquire_db, _library_db = sweep_env
    client = _SweepClient([_met_item()])
    assert _invoke_sweep([], store, config, client).exit_code == 0
    assert _invoke_sweep([], store, config, client).exit_code == 0
    assert _seed_rows(acquire_db)["gone"][2] is None
    assert _invoke_sweep(["--confirm-absent-after", "0"], store, config, client).exit_code == 0
    assert _seed_rows(acquire_db)["gone"][2] is not None
