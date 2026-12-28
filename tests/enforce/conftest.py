"""What the tests of the enforce step share."""

from __future__ import annotations

import pytest

from tests._written_files import AllOurs


@pytest.fixture
def all_ours(monkeypatch: pytest.MonkeyPatch) -> None:
    """Take every sheet and image for the application's own: the test is of what is a leftover, not of whose it is.

    Args:
        monkeypatch: The pytest monkeypatch.
    """
    monkeypatch.setattr("personalscraper.enforce.structure_validator.WrittenFiles", AllOurs)
