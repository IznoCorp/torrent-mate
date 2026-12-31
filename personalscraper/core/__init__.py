"""Core layer: neutral contracts and machinery shared by every other package.

Public API (resolved lazily, so importing ``personalscraper.core`` pulls nothing):
  AUTH_HTTP_STATUSES — the statuses by which a service refuses a key
  ApiError — the base of every provider-call failure
  CircuitOpenError — a call refused while its provider's circuit is open
  MediaType — a film or a show, as a provider lists it
  refuses_key — whether a failure is a service refusing the key it was given
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from personalscraper.core._contracts import AUTH_HTTP_STATUSES as AUTH_HTTP_STATUSES
    from personalscraper.core._contracts import ApiError as ApiError
    from personalscraper.core._contracts import CircuitOpenError as CircuitOpenError
    from personalscraper.core._contracts import MediaType as MediaType
    from personalscraper.core._contracts import refuses_key as refuses_key

#: Public name -> the module that defines it, imported on first access: an eager import here would
#: pull that module's tree into every ``import`` of the package (``--help`` included).
_LAZY: dict[str, str] = {
    "AUTH_HTTP_STATUSES": "personalscraper.core._contracts",
    "ApiError": "personalscraper.core._contracts",
    "CircuitOpenError": "personalscraper.core._contracts",
    "MediaType": "personalscraper.core._contracts",
    "refuses_key": "personalscraper.core._contracts",
}

__all__ = [
    "AUTH_HTTP_STATUSES",
    "ApiError",
    "CircuitOpenError",
    "MediaType",
    "refuses_key",
]


def __getattr__(name: str) -> Any:
    """Resolve a public name on first access (PEP 562).

    Args:
        name: The attribute looked up on the package.

    Returns:
        The object the name stands for.

    Raises:
        AttributeError: ``name`` is not one of this package's public names.
    """
    module = _LAZY.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return getattr(import_module(module), name)
