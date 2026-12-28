"""Tests for the pipeline protocol primitives."""

# ruff: noqa: D103

from __future__ import annotations

from unittest.mock import MagicMock, Mock
from uuid import uuid4

import pytest

from personalscraper.api.metadata.registry import ProviderRegistry
from personalscraper.core.app_context import AppContext
from personalscraper.core.event_bus import EventBus
from personalscraper.models import StepReport
from personalscraper.pipeline_protocol import StepContext


def _make_app() -> AppContext:
    """Build a synthetic AppContext for protocol-shape tests."""
    return AppContext(
        config=Mock(),
        settings=Mock(),
        event_bus=EventBus(),
        provider_registry=MagicMock(spec=ProviderRegistry),
    )


def test_step_context_is_frozen() -> None:
    ctx = StepContext(
        app=_make_app(),
        run_id=uuid4(),
        dry_run=False,
        interactive=False,
        verbose=False,
        upstream={},
        extras={},
    )
    with pytest.raises((AttributeError, TypeError)):
        ctx.dry_run = True  # type: ignore[misc]


def test_step_context_upstream_mapping() -> None:
    prior = StepReport(name="ingest", success_count=3)
    ctx = StepContext(
        app=_make_app(),
        run_id=uuid4(),
        dry_run=False,
        interactive=False,
        verbose=False,
        upstream={"ingest": prior},
        extras={},
    )
    assert ctx.upstream["ingest"].success_count == 3


def test_step_context_app_is_required_field() -> None:
    """Sub-phase 2.2c: app is the only source for config/settings now.

    The legacy mirrors were dropped — callers MUST read via ctx.app.config
    and ctx.app.settings.
    """
    app = _make_app()
    ctx = StepContext(
        app=app,
        run_id=uuid4(),
        dry_run=False,
        interactive=False,
        verbose=False,
        upstream={},
        extras={},
    )
    assert ctx.app is app
    # Legacy mirrors are GONE — Sub-phase 2.2c removed them.
    assert not hasattr(ctx, "config")
    assert not hasattr(ctx, "settings")
