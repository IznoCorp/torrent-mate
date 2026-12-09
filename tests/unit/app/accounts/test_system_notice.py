"""Unit tests for the refused-boot push of ``personalscraper.app.accounts.system_notice``."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.api.notify.fcm import PushMessage
from personalscraper.app.accounts.model import Account
from personalscraper.app.accounts.system_notice import push_boot_refused
from personalscraper.app.store.store import AppStore
from personalscraper.i18n import Language
from personalscraper.push.dispatch import DispatchReport


class _Push:
    """Records each message of the fan-out.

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
            One device took it.
        """
        self.sent.append((account_id, message))
        return DispatchReport(delivered=1)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[AppStore]:
    """An ``app.db`` holding one Admin.

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The store.
    """
    app_store = AppStore(tmp_path / "app.db")
    app_store.accounts.insert_account(
        Account(
            id="account-admin",
            name="admin",
            email="admin@example.org",
            avatar="",
            role_id="admin",
            password_hash=None,
            created_at=1.0,
            updated_at=1.0,
            language=Language.EN,
        )
    )
    try:
        yield app_store
    finally:
        app_store.close()


def test_the_refused_boot_push_wakes_the_phone_and_is_tagged_by_its_code(store: AppStore) -> None:
    """The supervisor that refuses to boot is the alert the phone matters most for: ``Urgency: high``, tag = code."""
    push = _Push()

    assert push_boot_refused(store, push) is True  # type: ignore[arg-type]

    assert [(account, m.code, m.urgency, m.tag) for account, m in push.sent] == [
        ("account-admin", "system.supervisor_down", "high", "system.supervisor_down")
    ]
