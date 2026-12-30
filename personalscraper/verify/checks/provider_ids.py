"""Per-episode NFO provider-ids checks (DISPATCH stage, TV-only).

The three provider-ids checks derive ``canonical_family`` from the
``tvshow.nfo`` root (``nfo_utils.canonical_family``); when the show NFO is
absent or unparseable, ``canonical_family`` is None and the canonical /
secondary checks are no-ops (``passed=True``).
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from typing import TYPE_CHECKING

from personalscraper._fs_utils import name_key
from personalscraper.core.media_types import VIDEO_EXTENSIONS
from personalscraper.i18n import t
from personalscraper.logger import get_logger
from personalscraper.nfo_utils import canonical_family, provider_ids
from personalscraper.verify.checks.base import CheckResult, CheckStage, Severity
from personalscraper.verify.checks.nfo import nfo_root_of, nfo_roots_of
from personalscraper.verify.checks.registry import register_check
from personalscraper.verify.episode_names import episode_nfo_paths

if TYPE_CHECKING:
    from pathlib import Path

    from personalscraper.verify.checks.base import CheckContext

log = get_logger("verify.checks.provider_ids")


# The command the secondary-id warning suggests; one name for both languages' sentences.
BACKFILL_COMMAND = "personalscraper indexer backfill-ids"


@register_check
class EpisodeNfo:
    """Spot-check that at least some episodes have NFO files (TV-only)."""

    name = "episode_nfo"
    group = "provider_ids"
    stages = frozenset({CheckStage.DISPATCH})
    media_types = frozenset({"tvshow"})
    default_severity = Severity.WARNING
    description = "At least some episodes should have NFO files"

    def run(self, ctx: CheckContext) -> list[CheckResult]:
        """Return ``[CheckResult]`` for the ``episode_nfo`` check.

        Args:
            ctx: Shared check context.

        Returns:
            Single-element list with the ``episode_nfo`` result.
        """
        episode_nfos = episode_nfo_paths(ctx.media_dir)
        return [
            CheckResult(
                name="episode_nfo",
                passed=len(episode_nfos) > 0,
                severity=Severity.WARNING,
                message="" if episode_nfos else t("cli_verify.episode_nfo.none_found"),
            )
        ]


@register_check
class EpisodeCanonicalUniqueidPresent:
    """ERROR: every episode NFO must carry the canonical ``<uniqueid>`` (TV-only)."""

    name = "episode_canonical_uniqueid_present"
    group = "provider_ids"
    stages = frozenset({CheckStage.DISPATCH})
    media_types = frozenset({"tvshow"})
    default_severity = Severity.ERROR
    description = "Every episode NFO must carry the canonical uniqueid"

    # A sheet with no video of its name describes no episode filed (the episode was renamed beside it, and the
    # application removes only its own): nothing reads it, and it does not keep the show from being filed.

    def run(self, ctx: CheckContext) -> list[CheckResult]:
        """Return ``[CheckResult]``; no-op (``passed=True``) when nothing to inspect.

        Passes silently when no canonical family can be derived from the
        show NFO, or when no episode NFO is on disk yet.

        Args:
            ctx: Shared check context.

        Returns:
            Single-element list with the result.
        """
        show_dir = ctx.media_dir
        canonical_family = _canonical_family(show_dir, ctx)
        if canonical_family is None:
            return [
                CheckResult(
                    name="episode_canonical_uniqueid_present",
                    passed=True,
                    severity=Severity.ERROR,
                    message="",
                )
            ]
        episode_nfos = [nfo for nfo in _episode_nfo_paths(show_dir) if _has_its_video(nfo)]
        if not episode_nfos:
            return [
                CheckResult(
                    name="episode_canonical_uniqueid_present",
                    passed=True,
                    severity=Severity.ERROR,
                    message="",
                )
            ]
        missing: list[str] = []
        for nfo_path in episode_nfos:
            roots = nfo_roots_of(nfo_path)
            if not roots:
                # Unparseable NFO ≡ missing canonical uniqueid for dispatch readiness.
                missing.append(f"{nfo_path.name} (unparseable)")
                continue
            if not _all_name(roots, canonical_family):
                missing.append(nfo_path.name)
        return [
            CheckResult(
                name="episode_canonical_uniqueid_present",
                passed=not missing,
                severity=Severity.ERROR,
                message=(
                    t(
                        "cli_verify.episode_canonical_uniqueid_present.missing",
                        tag=f'<uniqueid type="{canonical_family}">',
                        names=", ".join(missing[:3]),
                    )
                    if missing
                    else ""
                ),
            )
        ]


@register_check
class EpisodeXrefSecondaryIdPresent:
    """WARNING: episodes should carry the non-canonical xref ID (TV-only)."""

    name = "episode_xref_secondary_id_present"
    group = "provider_ids"
    stages = frozenset({CheckStage.DISPATCH})
    media_types = frozenset({"tvshow"})
    default_severity = Severity.WARNING
    description = "Episodes should carry the secondary (xref) uniqueid"

    def run(self, ctx: CheckContext) -> list[CheckResult]:
        """Return ``[CheckResult]``; no-op (``passed=True``) when not applicable.

        Args:
            ctx: Shared check context.

        Returns:
            Single-element list with the result.
        """
        show_dir = ctx.media_dir
        canonical_family = _canonical_family(show_dir, ctx)
        if canonical_family not in ("tvdb", "tmdb"):
            return [
                CheckResult(
                    name="episode_xref_secondary_id_present",
                    passed=True,
                    severity=Severity.WARNING,
                    message="",
                )
            ]
        secondary = "tmdb" if canonical_family == "tvdb" else "tvdb"
        episode_nfos = _episode_nfo_paths(show_dir)
        if not episode_nfos:
            return [
                CheckResult(
                    name="episode_xref_secondary_id_present",
                    passed=True,
                    severity=Severity.WARNING,
                    message="",
                )
            ]
        missing: list[str] = []
        for nfo_path in episode_nfos:
            roots = nfo_roots_of(nfo_path)
            if not roots:
                continue
            if not _all_name(roots, secondary):
                missing.append(nfo_path.name)
        return [
            CheckResult(
                name="episode_xref_secondary_id_present",
                passed=not missing,
                severity=Severity.WARNING,
                message=(
                    t(
                        "cli_verify.episode_xref_secondary_id_present.missing",
                        tag=f'<uniqueid type="{secondary}">',
                        names=", ".join(missing[:3]),
                        command=BACKFILL_COMMAND,
                    )
                    if missing
                    else ""
                ),
            )
        ]


@register_check
class EpisodeXrefImdbIdPresent:
    """WARNING: episodes should carry an IMDb ``<uniqueid>`` (TV-only)."""

    name = "episode_xref_imdb_id_present"
    group = "provider_ids"
    stages = frozenset({CheckStage.DISPATCH})
    media_types = frozenset({"tvshow"})
    default_severity = Severity.WARNING
    description = "Episodes should carry an IMDb uniqueid"

    def run(self, ctx: CheckContext) -> list[CheckResult]:
        """Return ``[CheckResult]``; no-op (``passed=True``) when no episode NFOs.

        Args:
            ctx: Shared check context.

        Returns:
            Single-element list with the result.
        """
        show_dir = ctx.media_dir
        episode_nfos = _episode_nfo_paths(show_dir)
        if not episode_nfos:
            return [
                CheckResult(
                    name="episode_xref_imdb_id_present",
                    passed=True,
                    severity=Severity.WARNING,
                    message="",
                )
            ]
        missing: list[str] = []
        for nfo_path in episode_nfos:
            roots = nfo_roots_of(nfo_path)
            if not roots:
                continue
            if not _all_name(roots, "imdb"):
                missing.append(nfo_path.name)
        return [
            CheckResult(
                name="episode_xref_imdb_id_present",
                passed=not missing,
                severity=Severity.WARNING,
                message=(
                    t("cli_verify.episode_xref_imdb_id_present.missing", names=", ".join(missing[:3]))
                    if missing
                    else ""
                ),
            )
        ]


# --- module-level helpers ---


def _canonical_family(show_dir: Path, ctx: CheckContext) -> str | None:
    """Derive the canonical family from ``show_dir/tvshow.nfo``.

    Mirrors ``check_tvshow``: parse the show NFO (None when absent or
    unparseable) and pull the canonical family from it.

    Args:
        show_dir: Path to the TV show directory.
        ctx: Shared check context (for the tvshow_nfo pattern).

    Returns:
        Canonical family string (e.g. ``"tvdb"``), or None.
    """
    nfo_path = show_dir / ctx.patterns.tvshow_nfo
    nfo_root = nfo_root_of(nfo_path) if nfo_path.exists() else None
    return canonical_family(nfo_root) if nfo_root is not None else None


def _episode_nfo_paths(show_dir: Path) -> list[Path]:
    """Return every sibling episode NFO under ``show_dir/Saison NN/``.

    Args:
        show_dir: Path to the TV show directory.

    Returns:
        List of episode NFO paths, sorted by path for deterministic order.
    """
    return episode_nfo_paths(show_dir)


def _all_name(roots: list[ET.Element], family: str) -> bool:
    """Whether every episode of a sheet names itself at a provider.

    Args:
        roots: The sheet's episodes, one or several.
        family: The provider.

    Returns:
        It.
    """
    return all(family in provider_ids(root) for root in roots)


def _has_its_video(nfo_path: Path) -> bool:
    """Whether a video of an episode sheet's own name stands beside it.

    Args:
        nfo_path: The sheet.

    Returns:
        ``False`` when the sheet is left alone.
    """
    stem = name_key(nfo_path.stem)
    return any(
        name_key(one.stem) == stem and one.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS
        for one in nfo_path.parent.iterdir()
    )
