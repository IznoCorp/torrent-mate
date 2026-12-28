"""Web-UI enumeration API: list_checks().

Read-only, JSON-serializable surface consumed by the future Web Management UI.
Imports verify/checks/__init__.py to trigger plugin registration before listing.
"""

from __future__ import annotations

from personalscraper.verify.checks.base import (
    CheckSpec,
)
from personalscraper.verify.checks.registry import registry


def list_checks() -> list[CheckSpec]:
    """Return CheckSpec for all registered checks across both stages.

    Returns:
        List of CheckSpec sorted by (stage.value, name).
    """
    # Import __init__ to ensure all plugin modules have registered
    import personalscraper.verify.checks  # noqa: F401

    return registry.list_specs()
