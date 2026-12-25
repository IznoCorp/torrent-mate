"""Which recommendation source the suggestions deck lacks, and why (dev audit D25).

The deck is refilled from the providers that recommend (the registry's ``RecommendationProvider``: Trakt), asked
by the weekly refresh. With none of them listed under ``providers.RecommendationProvider`` the
refresh asks nobody and the deck stays empty for good; the reader was told « Aucune suggestion pour le
moment », which promises what cannot come. This module names what is missing, in codes the interface words.

It also serves how the last refresh's ask of each source ended (:class:`RecommendationSources`, row 916): a source
listed and keyed that refuses our key left the deck empty and the screens silent. The outcome is derived once, by
the refresh (``acquire.suggestions_refresh``), and stored in ``suggestion_source``; this read only serves it.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Collection, Mapping
from contextlib import closing
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Literal

from personalscraper.app.accounts.authorise import requires

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.domain import SourceOutcomeRow
    from personalscraper.app.accounts.actor import Actor
    from personalscraper.conf.models.config import Config

__all__ = [
    "RECOMMENDER_SECRETS",
    "MissingSource",
    "RecommendationSources",
    "SourceCause",
    "SourceFact",
    "SourceState",
    "missing_sources",
    "recommendation_sources_missing",
    "source_facts",
]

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


#: How the last refresh's ask of a source ended, as served: ``never_asked`` when no refresh asked it.
SourceState = Literal["answered", "refused", "unreachable", "never_asked"]


@dataclass(frozen=True)
class SourceFact:
    """How the last refresh's ask of one recommendation source ended (row 916).

    Attributes:
        provider: The source's name.
        outcome: ``answered``, ``refused`` (it refuses our key), ``unreachable`` (an outage) or ``never_asked``.
        http_status: The refusal's status, or the outage's last one; ``None`` when none came or none applies.
        asked_at: The refresh's unix time, ``None`` when never asked.
    """

    provider: str
    outcome: SourceState
    http_status: int | None
    asked_at: int | None


def source_facts(*, sources: Collection[str], stored: Mapping[str, SourceOutcomeRow]) -> tuple[SourceFact, ...]:
    """Serve the stored outcome of each source the refresh asks today, in the order they are shown.

    A recommender that is not a source today (not listed, or listed without its key) is not served, whatever a
    refresh stored of it before: the deck's ``no_source`` says what it lacks.

    Args:
        sources: The recommenders listed under ``RecommendationProvider`` with their secret set.
        stored: What the last refreshes stored, by provider.

    Returns:
        One fact per source, ``never_asked`` when no refresh stored its outcome.
    """
    facts: list[SourceFact] = []
    for provider in RECOMMENDER_SECRETS:
        if provider not in sources:
            continue
        row = stored.get(provider)
        if row is None:
            facts.append(SourceFact(provider, "never_asked", None, None))
        else:
            facts.append(SourceFact(provider, row.outcome, row.http_status, row.asked_at))
    return tuple(facts)


def _active_sources(config: Config) -> tuple[str, ...]:
    """Name the recommenders the refresh asks: listed under ``RecommendationProvider`` and keyed.

    Args:
        config: The typed configuration.

    Returns:
        The providers' names; only presence of a key is read, never a value.
    """
    listed = config.providers.RecommendationProvider
    return tuple(name for name, secret in RECOMMENDER_SECRETS.items() if name in listed and os.environ.get(secret))


class RecommendationSources:
    """Serve how the last suggestions refresh's ask of each recommendation source ended (row 916)."""

    def __init__(self, *, config: Config, open_store: Callable[[], AcquireStore]) -> None:
        """Hold the seams; nothing is opened yet.

        Args:
            config: The typed configuration: which recommenders are listed.
            open_store: Opens the acquire store for one call (closed after it).
        """
        self._config = config
        self._open_store = open_store

    @requires("readRecommendationSources")
    def read(self, actor: Actor) -> tuple[SourceFact, ...]:
        """Read each source's last outcome.

        Args:
            actor: Who reads; authorised by ``@requires``.

        Returns:
            One fact per source the refresh asks today.
        """
        del actor  # authorised by the decorator; the facts are the same for every reader
        with closing(self._open_store()) as store:
            stored = store.suggestions.outcomes()
        return source_facts(sources=_active_sources(self._config), stored=stored)
