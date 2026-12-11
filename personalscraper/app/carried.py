"""The refusals the carried writes share with the API.

A carried write refuses a value the API would refuse, with the API's own code: ``request.invalid``
naming the field, as a route answers a malformed body.
"""

from __future__ import annotations

from personalscraper.app.errors import AppBadRequest, RefusalCode

__all__ = ["invalid", "require_text"]


def invalid(field: str, detail: str) -> AppBadRequest:
    """The refusal of one field.

    Args:
        field: The field at fault, as the wire would name it.
        detail: The developer line.

    Returns:
        The ``400 request.invalid`` refusal.
    """
    return AppBadRequest(detail, code=RefusalCode.REQUEST_INVALID, params={"fields": [field]})


def require_text(value: str, field: str) -> None:
    """Refuse a blank value.

    Args:
        value: The text.
        field: Its field.

    Raises:
        AppBadRequest: ``request.invalid`` naming *field*.
    """
    if not value.strip():
        raise invalid(field, f"{field} is blank.")
