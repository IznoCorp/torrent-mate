"""Regression test for per_step_boundary close-on-exit (sub-phase 5.6)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.cli_helpers import per_step_boundary
from personalscraper.core.event_bus import current_correlation_id


def test_per_step_boundary_closes_registry_on_exit(test_config, mock_settings):
    """per_step_boundary calls provider_registry.close() on normal exit."""
    with patch("personalscraper.app.composition.build_app_context") as mock_build:
        mock_app_ctx = MagicMock()
        mock_build.return_value = mock_app_ctx

        with per_step_boundary(test_config, mock_settings) as ctx:
            assert ctx is mock_app_ctx

        mock_app_ctx.provider_registry.close.assert_called_once()


def test_per_step_boundary_closes_registry_on_exception(test_config, mock_settings):
    """per_step_boundary calls close() even when body raises."""
    with patch("personalscraper.app.composition.build_app_context") as mock_build:
        mock_app_ctx = MagicMock()
        mock_build.return_value = mock_app_ctx

        with pytest.raises(RuntimeError, match="body fail"):
            with per_step_boundary(test_config, mock_settings):
                raise RuntimeError("body fail")

        mock_app_ctx.provider_registry.close.assert_called_once()


def test_a_stop_while_the_pushes_are_sent_leaves_nothing_open(test_config, mock_settings):
    """The id is reset, the registry and the store are closed after the pushes, and the stop still leaves.

    The registry failing in its turn takes the place of nothing: the first error is the one that leaves.
    """
    order: list[str] = []

    def closing(name: str, error: type[BaseException] | None = None):
        """Give what notes that it was closed, then fails when it is told to."""

        def close() -> None:
            order.append(name)
            if error is not None:
                raise error

        return close

    context = MagicMock()
    context.provider_registry.close = closing("registry", RuntimeError)
    context.acquire.close = closing("store")
    relay = SimpleNamespace(close=closing("pushes", KeyboardInterrupt))
    try:
        with (
            patch("personalscraper.app.composition.build_app_context", return_value=context),
            patch("personalscraper.app.notifications.wiring.attach_push_relay", return_value=relay),
            pytest.raises(KeyboardInterrupt),
            per_step_boundary(test_config, mock_settings),
        ):
            pass

        assert order == ["pushes", "registry", "store"]
        assert current_correlation_id.get() is None
    finally:
        current_correlation_id.set(None)


def test_a_live_feed_that_cannot_be_built_leaves_nothing_open(test_config, mock_settings):
    """The feed is built once the id is bound: its error resets the id and closes the context."""
    context = MagicMock()
    try:
        with (
            patch("personalscraper.app.composition.build_app_context", return_value=context),
            patch("personalscraper.cli_helpers.build_redis_publisher", side_effect=RuntimeError("no feed")),
            pytest.raises(RuntimeError, match="no feed"),
            per_step_boundary(test_config, mock_settings, stream_events=True),
        ):
            pass

        assert current_correlation_id.get() is None
        context.provider_registry.close.assert_called_once()
        context.acquire.close.assert_called_once()
    finally:
        current_correlation_id.set(None)
