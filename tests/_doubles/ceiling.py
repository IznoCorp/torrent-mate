"""A read-only instance ceiling, installed where every reader of the ceiling looks it up.

No environment is read-only any more (operator, 2026-12-12): the read-only ceiling stays part of
the rights model, and a test that exercises it installs it with :func:`make_read_only`.
"""

from __future__ import annotations

import pytest

from personalscraper.app.accounts import ceiling
from personalscraper.app.accounts.rights import WRITE_RIGHTS

READ_ONLY = ceiling.InstanceCeiling(forbidden=WRITE_RIGHTS, read_only=True)


def make_read_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make this instance read-only for the rest of the test.

    Args:
        monkeypatch: The pytest monkeypatch fixture; it restores the ceiling after the test.
    """
    monkeypatch.setattr(ceiling, "current_ceiling", lambda: READ_ONLY)
