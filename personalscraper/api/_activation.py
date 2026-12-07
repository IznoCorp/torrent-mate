"""Provider activation resolution.

Implements DESIGN S8.7: PROVIDER_CREDS hardcoded credential mapping and
resolve_active() for checking enabled toggles against credential presence.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Any

from personalscraper.logger import get_logger

log = get_logger("api.activation")

PROVIDER_CREDS: dict[str, list[str]] = {
    "tmdb": ["TMDB_API_KEY"],
    "tvdb": ["TVDB_API_KEY"],
    "omdb": ["OMDB_API_KEY"],
    # IMDb + Rotten Tomatoes are *façades* over the OMDb HTTP backend
    # (DESIGN §4). They share the OMDb credential — provisioning either
    # façade is gated on a single ``OMDB_API_KEY``. Both façades
    # consume the same :class:`OMDbAdapter` instance at construction
    # time so the rate-limit / circuit-breaker budget stays shared.
    "imdb": ["OMDB_API_KEY"],
    "rotten_tomatoes": ["OMDB_API_KEY"],
    # Trakt app-only auth (search/details/ratings/related/trending) needs only CLIENT_ID
    # in the trakt-api-key header. CLIENT_SECRET is OAuth-only and out of scope (per
    # DESIGN S1.2): OAuth user endpoints are deliberately not supported here.
    "trakt": ["TRAKT_CLIENT_ID"],
    "qbittorrent": ["QBIT_USERNAME", "QBIT_PASSWORD"],
    "transmission": ["TRANSMISSION_USERNAME", "TRANSMISSION_PASSWORD"],
    "c411": ["C411_API_KEY"],
    # Tr4ker separates its two secrets, like every other api-key tracker here:
    # ``TR4KER_API_KEY`` authenticates API requests (sent as the Torznab
    # ``apikey=`` query param — live-verified against ``t=caps`` 2026-07-28), so
    # it is what gates activation; ``TR4KER_PASSKEY`` is the announce passkey
    # embedded in the .torrent files and identifies the account — it never
    # authenticates the search API and lives in PROVIDER_OPTIONAL_SECRETS. The
    # TR4KER_USERNAME / TR4KER_PASSWORD entries found in older .env files are
    # leftovers from a decommissioned login-style tracker and are deliberately
    # not wired.
    "tr4ker": ["TR4KER_API_KEY"],
    # Draupnirr has ONE secret: the API key IS the personal announce key (the
    # site's profile page shows a single value), sent as the Torznab ``apikey=``
    # query param. No separate passkey exists, hence no optional secret. A
    # tracker without this key never activates, so shipping the client changes
    # nothing until the operator writes the key and sets ``enabled: true``.
    "draupnirr": ["DRAUPNIRR_API_KEY"],
    # v3x has two secrets and only the scoped API key gates: it is sent as the ``apikey=``
    # query param and authenticates every call. The announce passkey (embedded in the
    # .torrent files) authenticates no API call and is deliberately not wired. A tracker
    # without this key never activates, so shipping the client changes nothing until the
    # operator writes the key and sets ``enabled: true``.
    "v3x": ["V3X_API_KEY"],
    # digitalcore has two secrets and only the API key gates: it is sent as the ``X-API-KEY``
    # header (never in a URL) and authenticates every call. The announce passkey authenticates
    # nothing here and lives in PROVIDER_OPTIONAL_SECRETS. A tracker without this key never
    # activates, so shipping the client changes nothing until the operator writes the key and
    # sets ``enabled: true``.
    "digitalcore": ["DIGITALCORE_API_KEY"],
    "telegram": ["TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"],
    "healthchecks": ["HEALTHCHECK_URL"],
}


def resolve_active(
    providers: dict[str, Any],
    family: str,
    env: Mapping[str, str] | None = None,
) -> list[str]:
    """Return names of providers that are enabled AND have all required creds.

    Args:
        providers: Dict of provider_name → config object with ``enabled`` attr.
        family: Logging-only label attached to structured log records
                (e.g. "metadata", "torrent", "tracker", "notify").
        env: Credential source (defaults to os.environ; pass-through for testability).

    Returns:
        Provider names sorted by insertion order in `providers`.
    """
    if env is None:
        env = os.environ

    active: list[str] = []
    for name, cfg in providers.items():
        if not getattr(cfg, "enabled", False):
            continue

        required = PROVIDER_CREDS.get(name, [])
        missing = [k for k in required if not env.get(k)]

        if missing:
            log.warning(
                "provider_disabled",
                family=family,
                provider=name,
                missing=missing,
            )
            continue

        active.append(name)

    return active


# ---------------------------------------------------------------------------
# Optional secrets (non-gating) — tracker-economy RP2
# ---------------------------------------------------------------------------

PROVIDER_OPTIONAL_SECRETS: dict[str, list[str]] = {
    # Announce passkeys — never consulted by resolve_active(); a missing
    # passkey never deactivates a tracker. Consumers (Vague 5 Ratio C1,
    # Seed-Safety O2) decide what to do with a missing value.
    "c411": ["C411_PASSKEY"],
    # Tr4ker's passkey is the announce credential embedded in its .torrent files
    # (it identifies the account, it does NOT authenticate the search API — that
    # is TR4KER_API_KEY in PROVIDER_CREDS). Non-gating: it will feed the RSS
    # freeleech radar R1, and its absence must never deactivate the tracker.
    "tr4ker": ["TR4KER_PASSKEY"],
    # digitalcore's passkey is its announce credential (announce / RSS): it authenticates no API
    # call, and its absence never deactivates the tracker.
    "digitalcore": ["DIGITALCORE_PASSKEY"],
}


def resolve_optional_secret(
    provider: str,
    env: Mapping[str, str] | None = None,
) -> dict[str, str | None]:
    """Resolve a provider's optional, non-activation-gating secrets from the environment.

    Unlike :data:`PROVIDER_CREDS` (consumed by :func:`resolve_active` to gate
    activation), an absent value here returns ``None`` and never deactivates
    the provider nor fails boot. A blank/empty-string value is likewise
    normalized to ``None`` (the load-bearing ``env.get(k) or None``), so a
    future consumer is not surprised by an empty string slipping through.

    Args:
        provider: Provider name (e.g. ``"c411"``, ``"tr4ker"``).
        env: Secret source (defaults to ``os.environ``; injectable for testing).

    Returns:
        Dict mapping each optional secret name to its value or ``None`` if
        absent or blank. Empty dict for providers not in
        ``PROVIDER_OPTIONAL_SECRETS``.
    """
    if env is None:
        env = os.environ

    keys = PROVIDER_OPTIONAL_SECRETS.get(provider, [])
    return {k: env.get(k) or None for k in keys}
