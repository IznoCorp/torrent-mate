"""Scraper runtime config models (scraper, ingest, sort, process_clean, thresholds)."""

from typing import Final

from pydantic import Field, field_validator

from personalscraper.conf.models._base import _StrictModel
from personalscraper.conf.models._refusals import refused_value

__all__ = [
    "ORIGINAL_ARTWORK",
    "IngestConfig",
    "ProcessCleanConfig",
    "ScraperConfig",
    "SortConfig",
    "ThresholdsConfig",
]

#: The value of ``scraper.artwork_language`` that names no language: each medium's own.
ORIGINAL_ARTWORK: Final = "original"


class ScraperConfig(_StrictModel):
    """Scraper runtime tunables.

    Attributes:
        language: Primary metadata language for titles and episode names.
            Uses TMDB BCP-47 format (e.g. ``"fr-FR"``). TVDB calls are mapped
            to their 3-letter language codes internally.
        fallback_language: Fallback metadata language when ``language`` has no
            translation.
        prefer_local_title: Prefer the configured-language title over the API
            match title when available.
        episode_default_name: Prefix for the synthetic episode title used when
            the provider lacks the episode and no phantom-season remap was
            found (``"{episode_default_name} {N}"``). Default ``"Episode"``
            gives ``"Episode 8"`` for an E08 fallback.
        artwork_language: Preferred language for artwork selection (ISO 639-1), or ``original``: the poster of a
            film, a show or a season is taken in the medium's own language first. What has none in it, a medium
            whose language no provider says and the backgrounds go by English, French, then no text.
    """

    language: str = Field(default="fr-FR", min_length=2)
    fallback_language: str = Field(default="en-US", min_length=2)
    prefer_local_title: bool = Field(default=True)
    episode_default_name: str = Field(default="Episode", min_length=1)
    artwork_language: str = Field(
        default=ORIGINAL_ARTWORK, min_length=2, json_schema_extra={"choices": [ORIGINAL_ARTWORK, "fr", "en"]}
    )


class IngestConfig(_StrictModel):
    """Ingest step runtime tunables.

    Attributes:
        min_ratio: Minimum seeding ratio required before a completed torrent
            is eligible for ingest. Torrents whose ratio is below this
            threshold are skipped (left in qBittorrent for continued seeding).
            Default ``0.0`` disables the threshold (all completed torrents
            are eligible regardless of ratio).
        force_copy: When ``True``, ingest ALWAYS copies (never moves) — the
            torrent-client payload is always preserved regardless of seeding /
            obligation state. Default ``False`` keeps the fail-safe behaviour:
            copy when seeding OR when a live seed obligation exists, move
            (and remove the torrent from the client) otherwise. Set ``True`` on
            a host where staging has abundant space and you never want a move
            to touch a client payload.
    """

    min_ratio: float = Field(
        default=0.0,
        ge=0.0,
        description=("Minimum seeding ratio for ingest eligibility. 0.0 (default) disables the guard."),
    )
    force_copy: bool = Field(
        default=False,
        description=("Always copy (never move) on ingest, preserving every client payload. Default False."),
    )


class SortConfig(_StrictModel):
    """Sort step runtime tunables.

    Attributes:
        verify_seed_pure: Opt-in seed-pure sort guard. When ``True``, the sort
            step asks the torrent client for the set of completed torrents
            the triage leaves alone (``seed-pure`` unscoped; under a scope, the
            torrents that are not the instance's own and its ``seed-only``
            cross-seeds) and genuinely excludes any staging item whose
            name matches one of them (reported as a ``skipped`` result, never
            moved into the library). Enforced (the sort guard is active). The
            always-on ingest skip (phase 3) remains the primary guardrail; this
            opt-in guard is a defense-in-depth layer for items that bypassed
            ingest. Default ``False`` (guard inactive).
    """

    verify_seed_pure: bool = Field(
        default=False,
        description=(
            "Opt-in seed-pure sort guard. Enforced: when True, the completed torrents the "
            "triage leaves alone are genuinely excluded from the sort (skipped, not moved)."
        ),
    )


class ProcessCleanConfig(_StrictModel):
    """Process clean sub-step runtime tunables.

    Attributes:
        verify_seed_pure: Reserved — not yet enforced; the clean-side guard is
            intentionally not implemented (post-sort name-matching is
            unreliable). The active guardrails are the always-on ingest skip +
            the opt-in sort guard. Default ``False``.
    """

    verify_seed_pure: bool = Field(
        default=False,
        description=(
            "Reserved — not yet enforced. The clean-side seed-pure guard is intentionally "
            "not implemented (post-sort name-matching is unreliable). The active guardrails "
            "are the always-on ingest skip + the opt-in sort guard."
        ),
        # NEVER OFFERED: a switch whose one other side its own validator refuses.
        json_schema_extra={"offered": False},
    )

    @field_validator("verify_seed_pure")
    @classmethod
    def _reject_reserved_flag(cls, value: bool) -> bool:  # pydantic validator signature
        """Reject ``verify_seed_pure=True`` — the clean-side guard is reserved.

        The flag is intentionally not wired (the post-sort clean-side guard is
        not implemented; see DESIGN §4.2). Accepting ``True`` would silently
        promise enforcement that does not exist, so the model raises instead of
        building. Default ``False`` (and explicit ``False``) build normally.

        Args:
            value: Candidate value for ``verify_seed_pure``.

        Returns:
            ``value`` unchanged when it is ``False``.

        Raises:
            ValueError: When ``value`` is ``True`` (reserved flag, not enforced).
        """
        if value is True:
            raise refused_value(
                "reserved",
                "process_clean.verify_seed_pure is reserved and not yet enforced "
                "(clean-side guard intentionally not implemented — see DESIGN §4.2). "
                "Active guardrails: the always-on ingest skip + the opt-in sort guard "
                "(config.sort.verify_seed_pure).",
            )
        return value


class ThresholdsConfig(_StrictModel):
    """Operational thresholds for the pipeline.

    Attributes:
        min_free_space_staging_gb: Minimum free space on staging drive (GB)
            before ingest.
        min_free_space_disk_gb: Minimum free space on storage disks (GB)
            before dispatch.
        circuit_breaker_threshold: Consecutive errors before opening circuit
            breaker for API clients.
        circuit_breaker_cooldown: Seconds to wait before retrying after
            circuit breaker opens.
    """

    min_free_space_staging_gb: int = Field(default=20, ge=0)
    min_free_space_disk_gb: float = Field(default=100, ge=0)
    circuit_breaker_threshold: int = Field(default=5, ge=1)
    circuit_breaker_cooldown: int = Field(default=300, ge=0)
