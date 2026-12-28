"""``seed sweep`` looks after the trackers' health at its pass (K5 P11, O-7 A).

The sweep's own assertions stay in ``test_seed.py``, unedited. Here: the bounded probe runs after the obligation
sweep, once per idle tracker, and a probe that raises never changes the sweep's report or exit code.
"""

from __future__ import annotations

import json
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from typer.testing import CliRunner

from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.cli_state import AppCtx
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import TrackerConfig, TrackerProviderConfig
from personalscraper.conf.models.config import Config
from personalscraper.core.event_bus import EventBus
from tests.commands._e2e_helpers import make_synthetic_db, make_test_config_with_db

runner = CliRunner()


class _CapsClient:
    """A tracker client that answers ``t=caps`` and counts its calls."""

    def __init__(self, error: BaseException | None = None) -> None:
        """Hold the error to raise, if any.

        Args:
            error: Raised by ``get_categories`` when set.
        """
        self.calls = 0
        self._error = error

    def get_categories(self) -> dict[str, str]:
        """Answer one ``t=caps``.

        Returns:
            One category.

        Raises:
            BaseException: The error the client was given.
        """
        self.calls += 1
        if self._error is not None:
            raise self._error
        return {"Movies": "2000"}


def _invoke_sweep(
    tmp_path: Path,
    test_config: Config,
    monkeypatch: pytest.MonkeyPatch,
    *,
    enabled: tuple[str, ...] = ("c411",),
    client_for: Any = None,
    probe_raises: bool = False,
) -> tuple[Any, ConcreteAcquireStore, EventBus]:
    """Run ``seed sweep`` over a tmp ``acquire.db`` and a fake torrent client, with trackers configured.

    Args:
        tmp_path: Directory of ``acquire.db`` and the run-journal ``library.db``.
        test_config: The ``test_config`` fixture.
        monkeypatch: To set the tracker credentials in the environment.
        enabled: The trackers enabled in ``tracker.providers`` (their key is set in the environment).
        client_for: Builds the fresh client of a tracker (replaces ``build_tracker_client``).
        probe_raises: Make the tracker pass raise as a whole.

    Returns:
        ``(result, store, bus)``.
    """
    db_path = make_synthetic_db(tmp_path)
    config = make_test_config_with_db(test_config, db_path).model_copy(
        update={
            "tracker": TrackerConfig(
                providers={name: TrackerProviderConfig(enabled=True) for name in enabled}, priority=list(enabled)
            )
        }
    )
    monkeypatch.setenv("C411_API_KEY", "fake-key")
    monkeypatch.setenv("DRAUPNIRR_API_KEY", "fake-key")
    store = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    bus = EventBus()
    client = MagicMock()
    client.get_by_hashes.side_effect = lambda hashes: []
    app_context = SimpleNamespace(torrent_client=client, acquire=SimpleNamespace(store=store), event_bus=bus)
    import personalscraper.cli as _cli  # noqa: F401 — registers the command groups
    from personalscraper.cli_app import app

    with ExitStack() as stack:
        stack.enter_context(patch("personalscraper.conf.loader.load_config", return_value=config))
        stack.enter_context(patch("personalscraper.commands.seed.cli_helpers.get_settings", return_value=MagicMock()))
        boundary = stack.enter_context(patch("personalscraper.commands.seed.per_step_boundary"))
        boundary.return_value.__enter__ = MagicMock(return_value=app_context)
        boundary.return_value.__exit__ = MagicMock(return_value=False)
        if client_for is not None:
            stack.enter_context(patch("personalscraper.commands.seed.build_tracker_client", side_effect=client_for))
        if probe_raises:
            stack.enter_context(
                patch("personalscraper.commands.seed.TrackerActivation.probe_idle", side_effect=RuntimeError("bug"))
            )
        result = runner.invoke(app, ["seed", "sweep"], obj=AppCtx(config=config, config_override=None))
    return result, store, bus


def test_the_sweep_probes_an_idle_tracker_once_and_keeps_its_report(
    tmp_path: Path, test_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An enabled tracker no real call touched gets one ``t=caps`` after the sweep; the report line is the sweep's."""
    clients = {"c411": _CapsClient()}

    result, store, _ = _invoke_sweep(tmp_path, test_config, monkeypatch, client_for=lambda name, *a, **k: clients[name])
    try:
        assert result.exit_code == 0, result.output
        assert json.loads(result.output.strip().splitlines()[-1]) == {
            "open": 0,
            "satisfied": 0,
            "marked_absent": 0,
            "released": 0,
            "client_error": False,
            "backfilled": 0,
            "written_absent": 0,
            "backfill_skipped": 0,
            "backfill_error": False,
            "files_unknown": 0,
        }
        assert clients["c411"].calls == 1
        row = store.tracker_health.get("c411")
        assert row is not None
        assert row.reachable is True
        assert row.last_ok_at is not None
    finally:
        store.close()


def test_a_tracker_a_real_call_touched_lately_is_not_probed(
    tmp_path: Path, test_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The counting fake sees no call for a tracker answered within the half hour."""
    import time

    seed_store = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    seed_store.tracker_health.record_ok("c411", int(time.time()) - 60)
    seed_store.close()
    clients = {"c411": _CapsClient()}

    result, store, _ = _invoke_sweep(tmp_path, test_config, monkeypatch, client_for=lambda name, *a, **k: clients[name])
    store.close()

    assert result.exit_code == 0, result.output
    assert clients["c411"].calls == 0


def test_no_enabled_tracker_means_no_probe(
    tmp_path: Path, test_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no tracker enabled nothing is built and no health row is written."""
    built: list[str] = []

    def client_for(name: str, *args: object, **kwargs: object) -> _CapsClient:
        built.append(name)
        return _CapsClient()

    result, store, _ = _invoke_sweep(tmp_path, test_config, monkeypatch, enabled=(), client_for=client_for)
    try:
        assert result.exit_code == 0, result.output
        assert built == []
        assert store.tracker_health.get("c411") is None
    finally:
        store.close()


def test_a_raising_probe_still_exits_zero_with_the_sweep_report(
    tmp_path: Path, test_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The tracker pass is a side job: a bug in it never changes the sweep's report or exit code."""
    result, store, _ = _invoke_sweep(tmp_path, test_config, monkeypatch, probe_raises=True)
    store.close()

    assert result.exit_code == 0, result.output
    assert json.loads(result.output.strip().splitlines()[-1])["client_error"] is False


def test_a_client_that_cannot_be_built_still_exits_zero_with_the_sweep_report(
    tmp_path: Path, test_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A tracker whose client raises on build is logged, the sweep's report and exit code stand."""

    def client_for(name: str, *args: object, **kwargs: object) -> _CapsClient:
        raise RuntimeError("cannot build")

    result, store, _ = _invoke_sweep(tmp_path, test_config, monkeypatch, client_for=client_for)
    store.close()

    assert result.exit_code == 0, result.output
    assert json.loads(result.output.strip().splitlines()[-1])["open"] == 0
