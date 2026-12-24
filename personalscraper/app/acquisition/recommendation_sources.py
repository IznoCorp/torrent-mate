"""Which recommendation source the suggestions deck lacks, and why (dev audit D25).

The deck is refilled from the providers that recommend (the registry's ``RecommendationProvider``: Trakt), asked
by the weekly refresh. With none of them listed under ``providers.RecommendationProvider`` the
refresh asks nobody and the deck stays empty for good; the reader was told « Aucune suggestion pour le
moment », which promises what cannot come. This module names what is missing, in codes the interface words.
"""

from __future__ import annotations

import os
from collections.abc import Collection
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Literal

if TYPE_CHECKING:
    from personalscraper.conf.models.config import Config

__all__ = ["RECOMMENDER_SECRETS", "MissingSource", "SourceCause", "missing_sources", "recommendation_sources_missing"]

#: The secret each provider that recommends needs (the engine's ``PROVIDER_CREDS``), in the order they are shown.
#: OMDb is not one: it implements the capability but answers no recommendation (``OMDbAdapter.get_recommendations``
#: returns none), so naming its key as a remedy would ask for a key that brings nothing (dev audit r874). TMDB is
#: the second source (row 924).
RECOMMENDER_SECRETS: Final[dict[str, str]] = {"trakt": "TRAKT_CLIENT_ID", "tmdb": "TMDB_API_KEY"}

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

    A recommender is a source for the refresh only when it is listed under ``RecommendationProvider`` AND its
    secret is set: the engine builds a provider from its key, so a listed recommender without one is asked by
    nobody.

    Args:
        configured: The providers listed under ``providers.RecommendationProvider``.
        defined_secrets: The keys of the secrets that hold a value.

    Returns:
        Empty when at least one recommender is listed and keyed (the refresh has someone to ask); else every
        recommender with the reason it is no source: ``key_missing`` when its secret is absent (whether or not
        it is listed), ``not_configured`` when the secret is set and the provider is not listed.
    """
    if any(name in configured and secret in defined_secrets for name, secret in RECOMMENDER_SECRETS.items()):
        return ()
    return tuple(
        MissingSource(
            provider=provider,
            secret=secret,
            cause="not_configured" if secret in defined_secrets else "key_missing",
        )
        for provider, secret in RECOMMENDER_SECRETS.items()
    )


def recommendation_sources_missing(config: Config) -> tuple[MissingSource, ...]:
    """Name the recommenders that are no source, read at each call (dev audit D25).

    A key counts as set when the process environment holds a value for it: the one place the engine resolves
    it from (``resolve_active``, the registry's credential check), the env file having been loaded into it at
    start. Only presence leaves this function, never a value.

    Args:
        config: The typed configuration: ``providers.RecommendationProvider`` lists the recommenders.

    Returns:
        Empty when a recommender is listed and keyed; else each recommender with why it is no source.
    """
    defined = {secret for secret in RECOMMENDER_SECRETS.values() if os.environ.get(secret)}
    return missing_sources(configured=tuple(config.providers.RecommendationProvider), defined_secrets=defined)
