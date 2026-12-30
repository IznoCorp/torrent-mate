"""Core-layer primitive contracts: errors and media type.

These symbols are defined here (the lowest layer) and re-exported from
``personalscraper.api._contracts`` for backward compatibility. This module
may only import from the Python standard library and ``enum`` — no upward
dependencies on ``api/``, ``conf/``, or any sibling personalscraper package.

Implements arch-cleanup-2 Phase 2 (layering relocation).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Final


class MediaType(str, Enum):  # noqa: UP042 — StrEnum would change str()/format() of every member
    """Canonical media type used across all metadata- and tracker-family APIs.

    Distinct from :class:`personalscraper.core.media_types.FileType`: ``MediaType``
    is the API/metadata kind (2 values — ``tv`` / ``movie``); ``FileType`` is the
    sorter filesystem category (6 values — movie / tvshow / ebook / audio / app /
    other).

    Inherits from ``str`` so existing equality checks (``media_type == "tv"``),
    dict keys, and JSON serialization keep working unchanged — ``MediaType.TV``
    *is* the string ``"tv"``. New code should prefer the enum members for
    nominal typing and exhaustive ``match`` statements.

    The legacy library/dispatch/scraper layers historically used ``"tvshow"``
    instead of ``"tv"``; :meth:`from_legacy` is the single coercion entry
    point that maps both vocabularies into this enum.

    ``__str__`` returns the wire value (``"movie"`` / ``"tv"``) rather than the
    enum repr (``"MediaType.MOVIE"``). This matches Python 3.11+ ``StrEnum``
    semantics and keeps f-string interpolation backward-compatible with the
    previous ``Literal`` alias.
    """

    MOVIE = "movie"
    TV = "tv"

    def __str__(self) -> str:
        """Return the wire value (e.g. ``'movie'``)."""
        return str(self.value)

    @classmethod
    def from_legacy(cls, value: str) -> MediaType:
        """Coerce any historical media-type string into a :class:`MediaType`.

        Accepts the api/ vocabulary (``"movie"``, ``"tv"``) and the legacy
        library/dispatch vocabulary (``"tvshow"``, ``"tvshows"``). Case- and
        whitespace-insensitive.

        Args:
            value: Free-form string from a legacy caller.

        Returns:
            The matching :class:`MediaType` enum member.

        Raises:
            ValueError: ``value`` is not a recognised media-type string.
        """
        normalised = value.strip().lower()
        if normalised == "movie":
            return cls.MOVIE
        if normalised in ("tv", "tvshow", "tvshows"):
            return cls.TV
        raise ValueError(f"Unknown media_type {value!r} — expected one of: 'movie', 'tv', 'tvshow', 'tvshows'.")


#: HTTP statuses that mean « this credential is broken », as opposed to « this service is having a bad day ». The
#: distinction is what separates a PERMANENT failure a person must fix from a transient one worth retrying, so it is
#: defined ONCE and shared by every place that makes the call, a tracker's or a metadata provider's.
AUTH_HTTP_STATUSES: Final = frozenset({401, 403})


@dataclass
class ApiError(Exception):
    """Unified API error raised by every provider on transport or response failure.

    Uses ``@dataclass`` to match the existing definition in ``api/_contracts.py``
    and preserve the auto-generated ``__eq__`` that tests rely on.
    ``dataclasses`` is stdlib — no upward dependency introduced.

    Attributes:
        provider: Provider name (e.g. ``"TMDB"``, ``"TVDB"``).
        http_status: HTTP status code from the response.
        provider_code: Provider-specific error code, if any.
        message: Human-readable error message.
        retry_after: Seconds the provider asked the caller to wait before retrying
            (``Retry-After`` header, or a « Retry in N seconds » body), or ``None``
            when it named no delay.
    """

    provider: str
    http_status: int
    provider_code: int = 0
    message: str = ""
    retry_after: float | None = None

    def __str__(self) -> str:
        """Return a concise error string."""
        code = f" provider_code={self.provider_code}" if self.provider_code else ""
        return f"{self.provider} API {self.http_status}{code}: {self.message}"


class CircuitOpenError(Exception):
    """Raised when a call is attempted on an OPEN circuit.

    Attributes:
        provider: Name of the unavailable provider.
        remaining_seconds: Seconds remaining until cooldown expires.
    """

    def __init__(self, provider: str, remaining_seconds: float) -> None:
        """Initialise CircuitOpenError.

        Args:
            provider: Name of the unavailable provider.
            remaining_seconds: Seconds until the circuit may transition to HALF_OPEN.
        """
        self.provider = provider
        self.remaining_seconds = remaining_seconds
        super().__init__(f"Circuit breaker OPEN for {provider} ({remaining_seconds:.0f}s remaining)")


def refuses_key(failure: BaseException | None) -> bool:
    """Tell whether a failure, or one of its causes, is a provider refusing the key.

    Args:
        failure: What a call raised.

    Returns:
        ``True`` when the failure or a cause carries an ``http_status`` of 401 or 403.
    """
    seen: set[int] = set()
    while failure is not None and id(failure) not in seen:
        seen.add(id(failure))
        if getattr(failure, "http_status", None) in AUTH_HTTP_STATUSES:
            return True
        failure = failure.__cause__ or failure.__context__
    return False
