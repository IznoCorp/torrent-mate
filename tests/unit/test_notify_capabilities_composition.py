"""``HealthcheckClient`` satisfies the :class:`HealthChecker` capability by structural subtyping."""

from __future__ import annotations

from unittest.mock import MagicMock

from personalscraper.api.notify._contracts import HealthChecker
from personalscraper.api.notify.healthchecks import HealthcheckClient


def _healthcheck() -> HealthcheckClient:
    """Build a :class:`HealthcheckClient` with a mock HTTP transport."""
    transport = MagicMock()
    return HealthcheckClient(transport=transport)


def test_healthcheck_client_is_health_checker_isinstance() -> None:
    """``HealthcheckClient`` satisfies :class:`HealthChecker`."""
    assert isinstance(_healthcheck(), HealthChecker)
