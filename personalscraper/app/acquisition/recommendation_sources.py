"""Which recommendation source the suggestions deck lacks, and why (dev audit D25).

The deck is refilled from the providers that recommend (the registry's ``RecommendationProvider``: Trakt and
OMDb), asked by the weekly refresh. With none of them listed under ``providers.RecommendationProvider`` the
refresh asks nobody and the deck stays empty for good; the reader was told « Aucune suggestion pour le
moment », which promises what cannot come. This module names what is missing, in codes the interface words.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from typing import Final, Literal

__all__ = ["RECOMMENDER_SECRETS", "MissingSource", "SourceCause", "missing_sources"]

#: The secret each provider that recommends needs (the engine's ``PROVIDER_CREDS``), in the order they are shown.
RECOMMENDER_SECRETS: Final[dict[str, str]] = {"trakt": "TRAKT_CLIENT_ID", "omdb": "OMDB_API_KEY"}

#: Why a recommender is no source: its secret is absent, or it is simply not listed under ``RecommendationProvider``.
SourceCause = Literal["key_missing", "not_configured"]


@dataclass(frozen=True)
class MissingSource:
    """One provider that could recommend and does not.

    Attributes:
        provider: The provider's name.
        secret: The key of the secret it needs.
        cause: Why it is no source: ``key_missing`` (its secret is not set) or ``not_configured`` (the secret is
            set, the provider is not listed).
    """

    provider: str
    secret: str
    cause: SourceCause


def missing_sources(*, configured: Collection[str], defined_secrets: Collection[str]) -> tuple[MissingSource, ...]:
    """Name the recommenders that are no source, when none is.

    Args:
        configured: The providers listed under ``providers.RecommendationProvider``.
        defined_secrets: The keys of the secrets that hold a value.

    Returns:
        Empty when at least one recommender is listed (the refresh has someone to ask); else every recommender
        with the reason it is no source, the absent key first when both apply.
    """
    if any(name in RECOMMENDER_SECRETS for name in configured):
        return ()
    return tuple(
        MissingSource(
            provider=provider,
            secret=secret,
            cause="not_configured" if secret in defined_secrets else "key_missing",
        )
        for provider, secret in RECOMMENDER_SECRETS.items()
    )
