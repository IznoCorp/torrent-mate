"""The refusal of a value by a model's own rule, under a code of its own.

A ``ValueError`` raised by a validator reaches the settings save as ``value_error`` whatever the rule: the screen
could only say that a value is not accepted. The code travels where the message, which quotes values, never does
(:mod:`personalscraper.app.configuration.save`); the interface words it (``settings.invalidReasons``).
"""

from __future__ import annotations

from typing import LiteralString

from pydantic_core import PydanticCustomError

__all__ = ["refused_value"]


def refused_value(code: LiteralString, message: str) -> PydanticCustomError:
    """Build the refusal of a value, to raise from a validator.

    Args:
        code: The rule that refuses it.
        message: What is wrong, for the log and the command line; it may quote the value.

    Returns:
        The error, a ``ValueError``.
    """
    return PydanticCustomError(code, "{message}", {"message": message})
