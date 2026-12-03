"""``seed sweep`` raises the ratio alert and pushes it, once per crossing (K5 P12)."""

from __future__ import annotations

from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from typer.testing import CliRunner

from personalscraper.acquire.store import build_acquire_store
from personalscraper.api.notify.fcm import PushMessage
from personalscraper.api.tracker._base import TrackerAccountStats
from personalscraper.api.tracker._registry import TrackerRegistry
from personalscraper.app.accounts.actor import SYSTEM_ROLE_ID
from personalscraper.app.accounts.model import Account
from personalscraper.app.notifications import wiring
from personalscraper.app.store.store import build_app_store
from personalscraper.cli_state import AppCtx
from personalscraper.conf.models._ranking import RankingConfig
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import TrackerConfig, TrackerProviderConfig
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.core.units import ByteSize
from personalscraper.i18n import Language
from personalscraper.push.dispatch import DispatchReport
from tests.commands._e2e_helpers import make_synthetic_db, make_test_config_with_db

runner = CliRunner()


class _AccountClient:
    """A tracker client publishing a ratio under the default threshold."""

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
        return TrackerAccountStats(
            provider="v3x",
            uploaded=ByteSize(1_000),
            downloaded=ByteSize(2_000),
            ratio=0.5,
            bonus=None,
            observed_at=2_000_000_000.0,
        )


class _Push:
    """Records each fan-out.

    Attributes:
        sent: ``(account_id, message)`` per call.
    """

    def __init__(self) -> None:
        """Start with nothing sent."""
        self.sent: list[tuple[str, PushMessage]] = []

    def notify_account(self, account_id: str, message: PushMessage) -> DispatchReport:
        """Record the fan-out.

        Args:
            account_id: The account.
            message: The message.

        Returns:
            An empty report.
        """
        self.sent.append((account_id, message))
        return DispatchReport()


def test_two_sweeps_under_the_threshold_push_the_ratio_alert_once(
    tmp_path: Path, test_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first pass crosses and pushes; the second finds the alert marked and stays quiet."""
    db_path = make_synthetic_db(tmp_path)
    config = make_test_config_with_db(test_config, db_path).model_copy(
        update={"tracker": TrackerConfig(providers={"v3x": TrackerProviderConfig(enabled=True)}, priority=["v3x"])}
    )
    monkeypatch.setenv("V3X_API_KEY", "fake-key")
    app_store = build_app_store(config)
    app_store.accounts.insert_account(
        Account(
            id="account-admin",
            name="admin",
            email="admin@example.org",
            avatar="",
            role_id=SYSTEM_ROLE_ID,
            password_hash=None,
            created_at=1.0,
            updated_at=1.0,
            language=Language.FR,
        )
    )
    app_store.close()
    push = _Push()
    monkeypatch.setattr(wiring, "build_push_channel", lambda subscriptions, service_account_file: push)
    settings = Settings(_env_file=None, fcm_service_account_file="/k/sa.json")  # type: ignore[call-arg]
    registry = TrackerRegistry(trackers={"v3x": _AccountClient()}, priority=["v3x"], ranking=RankingConfig())
    import personalscraper.cli as _cli  # noqa: F401 — registers the command groups
    from personalscraper.cli_app import app

    for _pass in range(2):
        store = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
        torrents = MagicMock()
        torrents.get_by_hashes.return_value = []
        app_context = SimpleNamespace(
            torrent_client=torrents,
            acquire=SimpleNamespace(store=store, tracker_registry=registry),
            event_bus=EventBus(),
        )
        with ExitStack() as stack:
            stack.enter_context(patch("personalscraper.conf.loader.load_config", return_value=config))
            stack.enter_context(patch("personalscraper.commands.seed.cli_helpers.get_settings", return_value=settings))
            boundary = stack.enter_context(patch("personalscraper.commands.seed.per_step_boundary"))
            boundary.return_value.__enter__ = MagicMock(return_value=app_context)
            boundary.return_value.__exit__ = MagicMock(return_value=False)
            stack.enter_context(patch("personalscraper.commands.seed.build_tracker_client"))
            result = runner.invoke(app, ["seed", "sweep"], obj=AppCtx(config=config, config_override=None))
        store.close()
        assert result.exit_code == 0, result.output

    assert [(account, m.code, dict(m.params), m.link, m.language) for account, m in push.sent] == [
        (
            "account-admin",
            "tracker.ratio_low",
            {"tracker": "v3x", "ratio": 0.5, "threshold": 1.2},
            "/trackers?list=trackers",
            "fr",
        )
    ]
