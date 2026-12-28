"""``seed sweep`` reads the trackers' account statistics at its pass (K5 P10, O-2 A).

The sweep's own assertions stay in ``test_seed.py`` and ``test_seed_sweep_tracker_probe.py``, unedited. Here: the
poll runs after the obligation sweep and adds its counts to the report line, a claiming tracker is called once per
pass (the health probe does not call it again), and a poll that raises leaves the report and exit code as before.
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
from personalscraper.api.tracker._base import TrackerAccountStats
from personalscraper.api.tracker._registry import TrackerRegistry
from personalscraper.cli_state import AppCtx
from personalscraper.conf.models._ranking import RankingConfig
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import TrackerConfig, TrackerProviderConfig
from personalscraper.conf.models.config import Config
from personalscraper.core.event_bus import EventBus
from personalscraper.core.units import ByteSize
from tests.commands._e2e_helpers import make_synthetic_db, make_test_config_with_db

runner = CliRunner()

_SWEEP_REPORT = {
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


class _AccountClient:
    """A tracker client that claims ``account_stats`` and counts its calls."""

    def __init__(self) -> None:
        """Start with no call made."""
        self.calls = 0

    def search(self, query: str, media_type: object = None, year: int | None = None) -> list[Any]:
        """Find nothing.

        Args:
            query: Ignored.
            media_type: Ignored.
            year: Ignored.

        Returns:
            No result.
        """
        return []

    def account_stats(self) -> TrackerAccountStats:
        """Answer one statistics call.

        Returns:
            The account's figures.
        """
        self.calls += 1
        return TrackerAccountStats(
            provider="v3x",
            uploaded=ByteSize(3_000),
            downloaded=ByteSize(2_000),
            ratio=1.5,
            bonus=None,
            observed_at=2_000_000_000.0,
        )


def _invoke_sweep(
    tmp_path: Path,
    test_config: Config,
    monkeypatch: pytest.MonkeyPatch,
    *,
    client: _AccountClient,
    probe_client: _AccountClient,
    poll_raises: bool = False,
    client_error: BaseException | None = None,
) -> tuple[Any, ConcreteAcquireStore]:
    """Run ``seed sweep`` with one claiming tracker, ``v3x``, over a tmp ``acquire.db``.

    Args:
        tmp_path: Directory of ``acquire.db`` and the run-journal ``library.db``.
        test_config: The ``test_config`` fixture.
        monkeypatch: To set the tracker credential in the environment.
        client: The registry's client.
        probe_client: The fresh client the health probe would build.
        poll_raises: Make the poll raise as a whole.
        client_error: Raised by the torrent client when set.

    Returns:
        ``(result, store)``.
    """
    db_path = make_synthetic_db(tmp_path)
    config = make_test_config_with_db(test_config, db_path).model_copy(
        update={"tracker": TrackerConfig(providers={"v3x": TrackerProviderConfig(enabled=True)}, priority=["v3x"])}
    )
    monkeypatch.setenv("V3X_API_KEY", "fake-key")
    store = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    torrents = MagicMock()
    torrents.get_by_hashes.side_effect = client_error if client_error is not None else lambda hashes: []
    if client_error is not None:
        from personalscraper.acquire.domain import SeedObligation

        store.seed.add(SeedObligation("aaaa", "v3x", 3600, 1.0, 5))
    registry = TrackerRegistry(trackers={"v3x": client}, priority=["v3x"], ranking=RankingConfig())
    app_context = SimpleNamespace(
        torrent_client=torrents,
        acquire=SimpleNamespace(store=store, tracker_registry=registry),
        event_bus=EventBus(),
    )
    import personalscraper.cli as _cli  # noqa: F401 — registers the command groups
    from personalscraper.cli_app import app

    with ExitStack() as stack:
        stack.enter_context(patch("personalscraper.conf.loader.load_config", return_value=config))
        stack.enter_context(patch("personalscraper.commands.seed.cli_helpers.get_settings", return_value=MagicMock()))
        boundary = stack.enter_context(patch("personalscraper.commands.seed.per_step_boundary"))
        boundary.return_value.__enter__ = MagicMock(return_value=app_context)
        boundary.return_value.__exit__ = MagicMock(return_value=False)
        stack.enter_context(
            patch("personalscraper.commands.seed.build_tracker_client", side_effect=lambda *a, **k: probe_client)
        )
        if poll_raises:
            stack.enter_context(
                patch("personalscraper.commands.seed.AccountStatsPoll.run", side_effect=RuntimeError("bug"))
            )
        result = runner.invoke(app, ["seed", "sweep"], obj=AppCtx(config=config, config_override=None))
    return result, store


def test_the_report_line_gains_the_poll_counts_and_the_tracker_is_called_once(
    tmp_path: Path, test_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The poll reads the account; the probe that follows finds the tracker just called and leaves it alone."""
    client, probe_client = _AccountClient(), _AccountClient()

    result, store = _invoke_sweep(tmp_path, test_config, monkeypatch, client=client, probe_client=probe_client)
    try:
        assert result.exit_code == 0, result.output
        assert json.loads(result.output.strip().splitlines()[-1]) == {
            **_SWEEP_REPORT,
            "observed": 1,
            "unknown": 0,
            "failed": 0,
        }
        assert (client.calls, probe_client.calls) == (1, 0)
        assert store.tracker_observations.latest("v3x") is not None
        state = store.ratio.get("v3x")
        assert state is not None
        assert state.observed_ratio == 1.5
    finally:
        store.close()


def test_a_raising_poll_still_exits_zero_with_the_sweep_report(
    tmp_path: Path, test_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The poll is a side job: a bug in it never changes the sweep's report or exit code."""
    result, store = _invoke_sweep(
        tmp_path, test_config, monkeypatch, client=_AccountClient(), probe_client=_AccountClient(), poll_raises=True
    )
    store.close()

    assert result.exit_code == 0, result.output
    assert json.loads(result.output.strip().splitlines()[-1]) == _SWEEP_REPORT


def test_a_failed_torrent_client_still_exits_one_and_the_account_is_still_read(
    tmp_path: Path, test_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The account statistics do not depend on the torrent client."""
    client = _AccountClient()

    result, store = _invoke_sweep(
        tmp_path,
        test_config,
        monkeypatch,
        client=client,
        probe_client=_AccountClient(),
        client_error=RuntimeError("client down"),
    )
    store.close()

    assert result.exit_code == 1, result.output
    assert json.loads(result.output.strip().splitlines()[-1])["observed"] == 1
    assert client.calls == 1
