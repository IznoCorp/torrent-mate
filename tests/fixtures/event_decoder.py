"""Decoder of the event envelopes: the oracle of the round-trip tests.

Production only encodes (``event_to_envelope``); these functions rebuild the event from its
JSON, so a field whose shape cannot be read back turns a test red.
"""

from __future__ import annotations

import dataclasses
import types
import typing
from dataclasses import fields
from datetime import datetime
from enum import Enum
from pathlib import Path, PurePath
from typing import Any, get_args, get_origin
from uuid import UUID

from personalscraper.core.event_bus import _EVENT_CLASS_REGISTRY, Event

# ``typing.Union[X, None]`` and ``X | None`` answer two different origins: both are read.
_UNION_ORIGINS: tuple[Any, ...] = (typing.Union, types.UnionType)


def _decode_sequence(value: Any, origin: Any, annotation: Any) -> Any:
    """Decode a ``list[...]`` / ``tuple[...]`` value against its annotation.

    Args:
    value: The JSON list to decode.
    origin: ``list`` or ``tuple``, the annotation's origin.
    annotation: The full generic annotation.

    Returns:
    A list for ``list[X]``, a tuple for every ``tuple[...]`` form.
    """
    args = get_args(annotation)
    if origin is tuple and len(args) == 2 and args[1] is Ellipsis:
        # Homogeneous variadic tuple ``tuple[X, ...]``: ``get_args`` yields
        # ``(X, Ellipsis)``. Decode every element with the single item type
        # ``X`` and drop the ``Ellipsis`` sentinel.
        decoded = [decode_field_value(item, args[0]) for item in value]
        return tuple(decoded)
    if origin is tuple and len(args) > 1:
        # Heterogeneous fixed-length tuple ``tuple[X, Y, ...]``: decode each
        # position with its own declared type (positional pairing).
        # ``strict=True`` fails loud (``ValueError``) on a length mismatch
        # between the decoded value and the declared positions, rather than
        # silently truncating to the shorter sequence — a malformed envelope
        # must surface, not be partially reconstructed.
        return tuple(decode_field_value(item, arg) for item, arg in zip(value, args, strict=True))
    # ``list[X]`` or single-element ``tuple[X]`` — one item type for all.
    (item_type,) = args or (Any,)
    decoded = [decode_field_value(item, item_type) for item in value]
    return tuple(decoded) if origin is tuple else decoded


def _decode_class_value(value: Any, annotation: type) -> Any:
    """Decode ``value`` against a plain class annotation (path, enum or dataclass).

    Args:
        value: The JSON value to decode.
        annotation: The annotation, already known to be a class.

    Returns:
        The reconstructed object, or ``value`` unchanged for any other class.
    """
    if issubclass(annotation, PurePath):
        # Always reconstruct as Path (OS-aware) regardless of subclass.
        return Path(value)
    if issubclass(annotation, Enum):
        return annotation(value)
    if dataclasses.is_dataclass(annotation):
        sub_hints = typing.get_type_hints(annotation)
        kw = {f.name: decode_field_value(value[f.name], sub_hints[f.name]) for f in fields(annotation)}
        return annotation(**kw)
    return value


def decode_field_value(value: Any, annotation: Any) -> Any:
    """Inverse of ``event_to_dict`` — walk ``annotation`` to coerce ``value``."""
    if value is None:
        return None
    origin = get_origin(annotation)
    if origin in _UNION_ORIGINS:
        # ``X | None`` → pick the non-None member for non-None values.
        # Covers both PEP 484 (``typing.Union[X, None]``) and PEP 604
        # (``X | None``).
        non_none = [a for a in get_args(annotation) if a is not type(None)]
        if len(non_none) == 1:
            return decode_field_value(value, non_none[0])
        return value
    if origin in (list, tuple):
        return _decode_sequence(value, origin, annotation)
    if origin is dict:
        args = get_args(annotation)
        val_type: Any = args[1] if len(args) == 2 else Any
        return {k: decode_field_value(v, val_type) for k, v in value.items()}
    if annotation is datetime:
        return datetime.fromisoformat(value)
    if annotation is UUID:
        return UUID(value)
    if isinstance(annotation, type):
        return _decode_class_value(value, annotation)
    return value  # primitives / Any pass through


def event_from_envelope(envelope: dict[str, Any]) -> Event:
    """Reconstruct an ``Event`` from its tagged envelope.

    Raises ``KeyError`` (fail-loud) if ``envelope["_type"]`` is unknown.
    """
    type_name = envelope["_type"]
    cls = _EVENT_CLASS_REGISTRY.get(type_name)
    if cls is None:
        raise KeyError(f"Unknown event type: {type_name!r}")
    # typing.get_type_hints walks the MRO and uses each class's own module
    # globals, so inherited Event fields resolve correctly (e.g. event_id:
    # UUID resolves via core/event_bus.py even when cls lives in a test).
    hints = typing.get_type_hints(cls)
    data = envelope["data"]
    kwargs = {f.name: decode_field_value(data[f.name], hints[f.name]) for f in fields(cls)}
    instance = cls(**kwargs)
    # Narrow type — the registry only ever stores Event subclasses.
    assert isinstance(instance, Event)
    return instance
