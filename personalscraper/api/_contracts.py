"""Shared contracts for API providers.

Implements DESIGN §3.1: ApiError, CircuitOpenError, MediaType,
ProviderName. ApiError is a unified exception replacing all
provider-specific error types.

``ApiError``, ``CircuitOpenError`` and ``MediaType`` are now defined in the
lowest layer (``personalscraper.core._contracts``) and re-exported here for
backward compatibility (arch-cleanup-2 Phase 2). ``ProviderName``,
``Named`` and ``TVDB_BOOTSTRAP`` remain defined in this module.
"""

from enum import Enum
from typing import Final, Protocol, runtime_checkable

# Re-export from the canonical core-layer home (arch-cleanup-2 Phase 2).
# All 35 downstream importers of personalscraper.api._contracts continue to work
# unchanged — the symbols are still accessible via this path. ``ApiError`` and
# ``CircuitOpenError`` and ``MediaType`` are now defined in core/_contracts.py
# (the lowest layer, no upward dependencies). Identity is preserved: the class
# objects imported here are the *same* objects as in core._contracts.
from personalscraper.core._contracts import (
    ApiError as ApiError,
)
from personalscraper.core._contracts import (
    CircuitOpenError as CircuitOpenError,
)
from personalscraper.core._contracts import (
    MediaType as MediaType,
)


class ProviderName(str, Enum):
    """Canonical lowercase provider identifiers.

    Constants for use in ``provider_name`` ClassVars, ``TransportPolicy``,
    ``ApiError``, and any other site that previously used a magic string.
    Inherits from ``str`` so existing comparisons and dict-key usage keep
    working unchanged. ``__str__`` returns the wire value to preserve
    f-string formatting parity with plain strings.
    """

    TMDB = "tmdb"
    TVDB = "tvdb"
    OMDB = "omdb"
    TRAKT = "trakt"
    QBITTORRENT = "qbittorrent"
    TRANSMISSION = "transmission"
    C411 = "c411"
    DRAUPNIRR = "draupnirr"
    V3X = "v3x"
    DIGITALCORE = "digitalcore"
    HEALTHCHECKS = "healthchecks"

    def __str__(self) -> str:
        return str(self.value)


# Convenience constants for individual provider variants that need a
# distinguishing suffix (e.g. TVDB has a separate bootstrap-login policy).
TVDB_BOOTSTRAP: Final = "tvdb-bootstrap"


@runtime_checkable
class Named(Protocol):
    """Capability marker exposing a stable ``provider_name`` identifier.

    Every API client — metadata, tracker, torrent, notify — declares its
    canonical lowercase name via a class-level ``provider_name`` attribute.
    This protocol lets ``ProviderRegistry.get`` / ``providers_for`` filter
    heterogeneous provider collections without importing concrete client classes.

    The attribute holds the wire string (e.g. ``"tmdb"``) rather than the
    :class:`ProviderName` enum member so that ``Named`` stays agnostic of
    the enum and remains satisfied by both ``str`` and ``ProviderName``
    values — ``ProviderName`` inherits from ``str``.

    Declaring ``provider_name: str`` (not ``ClassVar[str]``) matches both
    instance-attribute and class-attribute providers — class attributes
    structurally satisfy a Protocol that declares an instance attribute.
    """

    provider_name: str
