"""Shared by the account-statistics tests: a capture with its ``DROPPED`` leaves made readable."""

from __future__ import annotations

from typing import Any


def fill_dropped(node: Any, key: str = "") -> Any:
    """Return a copy of a capture where every ``DROPPED`` leaf holds a synthetic value.

    The key set is the capture's own: nothing is added or removed, so a test cannot read a field the
    tracker never sent.

    Args:
        node: A decoded capture, or one of its nodes.
        key: The name *node* sits under, kept in the synthetic value.

    Returns:
        The same shape, ``DROPPED`` replaced by ``"synthetic-<key>"``.
    """
    if isinstance(node, dict):
        return {name: fill_dropped(value, name) for name, value in node.items()}
    if isinstance(node, list):
        return [fill_dropped(value, key) for value in node]
    return f"synthetic-{key}" if node == "DROPPED" else node
