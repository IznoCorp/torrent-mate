"""Every notification type offered to an account has a sender, named in ONE table (row 820).

``NOTIFICATION_SENDERS`` names the callable that pushes each type, or ``None`` for a type no code sends yet. The
served switches offer the types it names a sender for, and only those: a switch that commands nothing is never
drawn. The tests below hold every name of the table true, in both directions.
"""

from __future__ import annotations

import importlib
import inspect
from collections.abc import Callable
from pathlib import Path

import pytest

import personalscraper
from personalscraper.app.notifications import types as types_module
from personalscraper.app.notifications.types import NOTIFICATION_SENDERS, OFFERED_TYPES, NotificationType

_PACKAGE = Path(personalscraper.__file__).parent


def _resolve(target: str) -> Callable[..., object]:
    """Import ``module:qualified.name``.

    Args:
        target: The table's entry.

    Returns:
        The callable it names.
    """
    module_name, _, qualified = target.partition(":")
    found: object = importlib.import_module(module_name)
    for part in qualified.split("."):
        found = getattr(found, part)
    assert callable(found), target
    return found


def test_the_table_names_every_type() -> None:
    """A type declared is a row of the table: sent by a named callable, or ``None``."""
    assert list(NOTIFICATION_SENDERS) == list(NotificationType)


@pytest.mark.parametrize("notification_type", [one for one in NotificationType if NOTIFICATION_SENDERS[one]])
def test_a_named_sender_pushes_its_type(notification_type: NotificationType) -> None:
    """The callable named exists and builds its type's push: its body names the type, or a constant holding it."""
    target = NOTIFICATION_SENDERS[notification_type]
    assert target is not None
    sender = _resolve(target)
    module = inspect.getmodule(sender)
    assert module is not None
    names = {
        name
        for name, value in vars(module).items()
        if isinstance(value, str)
        and (value == notification_type.value or value.startswith(f"{notification_type.value}."))
    }
    body = inspect.getsource(sender)
    assert notification_type.value in body or any(name in body for name in names), (
        f"{target} does not name {notification_type.value}"
    )


@pytest.mark.parametrize("notification_type", [one for one in NotificationType if NOTIFICATION_SENDERS[one] is None])
def test_a_type_with_no_sender_is_named_by_no_code(notification_type: NotificationType) -> None:
    """A type the table says nobody sends is named by no module but its declaration.

    A sender written for it fails here until the table names it.
    """
    declaration = Path(types_module.__file__)
    naming = [
        str(path.relative_to(_PACKAGE))
        for path in _PACKAGE.rglob("*.py")
        if path != declaration
        and (notification_type.value in (text := path.read_text(encoding="utf-8")) or notification_type.name in text)
    ]
    assert naming == []


def test_the_offered_types_are_those_with_a_sender() -> None:
    """The served switches offer exactly the types the table names a sender for, in the contract's order."""
    assert list(OFFERED_TYPES) == [one for one in NotificationType if NOTIFICATION_SENDERS[one] is not None]
    assert NotificationType.ACQUISITION_ARRIVED in OFFERED_TYPES
    assert NotificationType.ACQUISITION_TO_HANDLE not in OFFERED_TYPES
