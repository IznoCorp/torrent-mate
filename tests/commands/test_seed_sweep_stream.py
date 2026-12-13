"""``seed sweep`` puts its events on the live stream (K5 DESIGN § 2.10).

The publisher is the real one; only its Redis connection is a recorder. The torrent client and the trackers are
fakes.
"""

from __future__ import annotations

import json
import time
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import requests
from typer.testing import CliRunner

from personalscraper.acquire.domain import SeedObligation
from personalscraper.acquire.store import build_acquire_store
from personalscraper.cli_state import AppCtx
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import TrackerConfig, TrackerProviderConfig
from personalscraper.conf.models.config import Config
from personalscraper.core.event_bus import EventBus
from personalscraper.subscribers.redis_stream import RedisEventPublisher
from tests.commands._e2e_helpers import make_synthetic_db, make_test_config_with_db

runner = CliRunner()


class _Redis:
    """Records every stream entry in place of a Redis connection."""

    def __init__(self) -> None:
        """Start with an empty stream."""
        self.entries: list[dict[str, str]] = []

    def xadd(self, stream: str, fields: dict[str, str], **options: Any) -> None:
        """Record one entry.

        Args:
            stream: Ignored.
            fields: The entry's fields.
            **options: Ignored.
        """
        self.entries.append(fields)


class _CapsClient:
    """A tracker client that answers ``t=caps``, or raises."""

    def __init__(self, error: BaseException | None = None) -> None:
        """Hold the error to raise, if any.

        Args:
            error: Raised by ``get_categories`` when set.
        """
        self._error = error

    def get_categories(self) -> dict[str, str]:
        """Answer one ``t=caps``.

        Returns:
            One category.

        Raises:
            BaseException: The error the client was given.
        """
        if self._error is not None:
            raise self._error
        return {"Movies": "2000"}


def test_the_sweep_publishes_its_release_and_tracker_events_on_the_stream(
    tmp_path: Path, test_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One pass releases a gone torrent, switches a silent tracker off and an answering one on: all three stream."""
    db_path = make_synthetic_db(tmp_path)
    config = make_test_config_with_db(test_config, db_path).model_copy(
        update={
            "tracker": TrackerConfig(
                providers={name: TrackerProviderConfig(enabled=True) for name in ("c411", "draupnirr")},
                priority=["c411", "draupnirr"],
            ),
            "web": test_config.web.model_copy(update={"enabled": True}),
        }
    )
    monkeypatch.setenv("C411_API_KEY", "fake-key")
    monkeypatch.setenv("DRAUPNIRR_API_KEY", "fake-key")
    now = int(time.time())
    store = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    # Absent from the client for an hour: this pass releases it.
    store.seed.add(SeedObligation("aaaa", "c411", 3600, 1.0, 5))
    obligation = store.seed.list_unreleased()[0]
    assert obligation.id is not None
    store.seed.mark_absent(obligation.id, now - 3600)
    # c411 has been silent for two hours and stays so; draupnirr was switched off for that and answers again.
    store.tracker_health.record_failure("c411", now - 7200, "timeout", answered=False)
    store.tracker_health.record_failure("draupnirr", now - 7200, "timeout", answered=False)
    store.tracker_health.disable("draupnirr", "unreachable", "silent", now - 3600)
    torrents = MagicMock()
    torrents.get_by_hashes.side_effect = lambda hashes: []
    app_context = SimpleNamespace(torrent_client=torrents, acquire=SimpleNamespace(store=store), event_bus=EventBus())
    clients = {"c411": _CapsClient(requests.ConnectionError()), "draupnirr": _CapsClient()}
    redis = _Redis()
    import personalscraper.cli as _cli  # noqa: F401 — registers the command groups
    from personalscraper.cli_app import app

    with ExitStack() as stack:
        stack.enter_context(patch("personalscraper.conf.loader.load_config", return_value=config))
        stack.enter_context(
            patch(
                "personalscraper.commands.seed.cli_helpers.get_settings",
                return_value=SimpleNamespace(fcm_service_account_file=""),
            )
        )
        boundary = stack.enter_context(patch("personalscraper.commands.seed.per_step_boundary"))
        boundary.return_value.__enter__ = MagicMock(return_value=app_context)
        boundary.return_value.__exit__ = MagicMock(return_value=False)
        stack.enter_context(
            patch("personalscraper.commands.seed.build_tracker_client", side_effect=lambda name, *a, **k: clients[name])
        )
        stack.enter_context(patch.object(RedisEventPublisher, "_get_redis", return_value=redis))
        result = runner.invoke(app, ["seed", "sweep"], obj=AppCtx(config=config, config_override=None))
    store.close()

    assert result.exit_code == 0, result.output
    published = {entry["type"]: json.loads(entry["envelope"])["data"] for entry in redis.entries}
    assert {"SeedObligationReleased", "TrackerDisabled", "TrackerReenabled"} <= published.keys()
    assert published["SeedObligationReleased"]["released_by"] == "goneFromClient"
    assert published["TrackerDisabled"]["tracker"] == "c411"
    assert published["TrackerReenabled"]["tracker"] == "draupnirr"
