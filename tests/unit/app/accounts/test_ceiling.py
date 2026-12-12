"""Unit tests for ``personalscraper.app.accounts.ceiling`` — the instance's ceiling, read per call."""

from __future__ import annotations

import pytest

from personalscraper.app.accounts.ceiling import InstanceCeiling, current_ceiling


@pytest.mark.parametrize("environment", ["prod", "staging", "dev"])
def test_every_environment_forbids_nothing(monkeypatch: pytest.MonkeyPatch, environment: str) -> None:
    """Prod, the preprod and dev each write only their own stores: no write is forbidden in any.

    Args:
        monkeypatch: The pytest monkeypatch fixture.
        environment: The ``PERSONALSCRAPER_ENV`` value.
    """
    monkeypatch.setenv("PERSONALSCRAPER_ENV", environment)

    assert current_ceiling() == InstanceCeiling(forbidden=frozenset(), read_only=False)


def test_the_retired_read_only_role_no_longer_binds(monkeypatch: pytest.MonkeyPatch) -> None:
    """``PERSONALSCRAPER_WEB_ROLE=staging``, the old read-only clone's variable, makes no instance read-only.

    Args:
        monkeypatch: The pytest monkeypatch fixture.
    """
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "staging")
    monkeypatch.setenv("PERSONALSCRAPER_WEB_ROLE", "staging")

    assert current_ceiling() == InstanceCeiling(forbidden=frozenset(), read_only=False)
