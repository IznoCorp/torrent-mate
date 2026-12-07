"""A configuration directory of the example files, and the actors that read it."""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path

import pytest

from personalscraper.app.accounts.actor import Actor, RoleKind
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId, RoleId
from personalscraper.app.accounts.rights import Right

#: The example configuration the repository ships.
EXAMPLE_DIR = Path(__file__).resolve().parents[4] / "config.example"


@pytest.fixture
def config_dir(tmp_path: Path) -> Path:
    """Copy the example configuration into a directory of the test's own.

    Args:
        tmp_path: Pytest temp directory.

    Returns:
        The copied configuration directory.
    """
    target = tmp_path / "config"
    shutil.copytree(EXAMPLE_DIR, target)
    return target


@pytest.fixture
def actor_with() -> Callable[..., Actor]:
    """Give the builder of an ordinary actor holding the given rights.

    Returns:
        A function of the rights, answering the actor.
    """

    def build(*rights: Right) -> Actor:
        """Build the actor.

        Args:
            *rights: The rights its role carries.

        Returns:
            The actor, on an instance that forbids nothing.
        """
        return Actor(
            account_id=AccountId("account-someone"),
            name="Someone",
            role_id=RoleId("role-member"),
            role_kind=RoleKind.ORDINARY,
            role_rights=frozenset(rights),
            ceiling=InstanceCeiling(forbidden=frozenset(), read_only=False),
        )

    return build
