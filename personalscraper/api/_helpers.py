"""The typed exception of a metadata client that cannot fulfil a capability it declares.

:exc:`ProviderFeatureUnavailable` is raised for a specific request (e.g. OMDb returns
a payload with no Rotten Tomatoes entry for a given movie). Callers catch it and
continue; ``None`` already covers the absence-of-data case at the protocol level
(DESIGN §4).
"""

from __future__ import annotations


class ProviderFeatureUnavailable(Exception):
    """Raised when a provider declares a capability but cannot fulfil this call.

    Distinct from ``return None`` semantics : a ``None`` rating means
    the provider was queried successfully and reported no score, while
    ``ProviderFeatureUnavailable`` means the provider cannot answer
    this specific request at all (missing field in the upstream
    payload, deprecated endpoint, …). Callers may swallow the
    exception and move on without treating it as a hard failure.

    Attributes:
        provider: Provider identifier (``"omdb"``, ``"tmdb"``, …).
        feature: Capability name or method name that was attempted.
        reason: Human-readable cause for logging / telemetry.
    """

    def __init__(self, provider: str, feature: str, reason: str) -> None:
        self.provider = provider
        self.feature = feature
        self.reason = reason
        super().__init__(f"{provider} cannot fulfil {feature}: {reason}")


__all__ = [
    "ProviderFeatureUnavailable",
]
