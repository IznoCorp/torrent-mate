"""NFO presence, validity, and IDs checks (DISPATCH stage).

Movies resolve the NFO via
``patterns.format("movie_nfo", Title=parsed_title)`` (NOT a glob), TV shows
via ``patterns.tvshow_nfo``.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Mapping
from typing import TYPE_CHECKING

from personalscraper.i18n import t
from personalscraper.logger import get_logger
from personalscraper.nfo_utils import provider_ids, read_nfo_roots
from personalscraper.verify.checks.base import CheckResult, CheckStage, Severity
from personalscraper.verify.checks.registry import register_check

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Any

    from personalscraper.naming_patterns import NamingPatterns
    from personalscraper.verify.checks.base import CheckContext, IndexContext

log = get_logger("verify.checks.nfo")


def movie_nfo_of(folder: Path, patterns: NamingPatterns) -> Path:
    """The NFO a film's folder is expected to hold.

    Args:
        folder: The film's folder.
        patterns: The naming patterns.

    Returns:
        Its path (may not exist).
    """
    return folder / patterns.format("movie_nfo", Title=_extract_title_from_dir(folder.name))


def _movie_nfo_path(ctx: CheckContext) -> Path:
    """Resolve the movie NFO path exactly as ``checker.py`` does.

    Mirrors ``MediaChecker.check_movie`` : parses the title from the
    directory name (stripping the ``(Year)`` suffix) and formats the
    ``movie_nfo`` pattern. Does NOT glob.

    Args:
        ctx: Shared check context.

    Returns:
        Path to the expected movie NFO (may not exist).
    """
    return movie_nfo_of(ctx.media_dir, ctx.patterns)


def _tvshow_nfo_path(ctx: CheckContext) -> Path:
    """Resolve the tvshow NFO path exactly as ``checker.py`` does.

    Args:
        ctx: Shared check context.

    Returns:
        Path to ``show_dir/tvshow.nfo`` (may not exist).
    """
    return ctx.media_dir / ctx.patterns.tvshow_nfo


@register_check
class NfoPresent:
    """Check that the expected NFO file exists."""

    name = "nfo_present"
    group = "nfo"
    stages = frozenset({CheckStage.DISPATCH})
    media_types = frozenset({"movie", "tvshow"})
    default_severity = Severity.ERROR
    description = "NFO file must be present"

    def run(self, ctx: CheckContext) -> list[CheckResult]:
        """Return ``[CheckResult]`` — passed=False if NFO absent.

        Args:
            ctx: Shared check context.

        Returns:
            Single-element list with the ``nfo_present`` result.
        """
        if ctx.media_type == "movie":
            nfo_path = _movie_nfo_path(ctx)
            nfo_name = nfo_path.name
            nfo_exists = nfo_path.exists()
            message = t("cli_verify.nfo_present.not_found_movie", name=nfo_name) if not nfo_exists else ""
        else:
            nfo_path = _tvshow_nfo_path(ctx)
            nfo_exists = nfo_path.exists()
            message = t("cli_verify.nfo_present.not_found_tvshow") if not nfo_exists else ""
        return [
            CheckResult(
                name="nfo_present",
                passed=nfo_exists,
                severity=Severity.ERROR,
                message=message,
            )
        ]

    def from_index(self, row: Mapping[str, Any], ctx: IndexContext) -> list[CheckResult] | None:
        """Derive nfo_present result from DB row.

        Args:
            row: DB row with nfo_status field.
            ctx: IndexContext with media_type and category.

        Returns:
            [failed CheckResult] if nfo_status=="missing"; [] otherwise; None never.
        """
        nfo_status = row["nfo_status"] if hasattr(row, "__getitem__") else getattr(row, "nfo_status", None)
        if nfo_status == "missing":
            return [
                CheckResult(
                    name="nfo_present",
                    passed=False,
                    severity=Severity.ERROR,
                    message=t("cli_verify.nfo_present.missing_from_index"),
                )
            ]
        return []  # "valid", "invalid", or NULL → not flagged by this check


@register_check
class NfoValid:
    """Check that the NFO has required fields (title + year for movies; title for TV)."""

    name = "nfo_valid"
    group = "nfo"
    stages = frozenset({CheckStage.DISPATCH})
    media_types = frozenset({"movie", "tvshow"})
    default_severity = Severity.ERROR
    description = "NFO must contain required fields"

    def run(self, ctx: CheckContext) -> list[CheckResult]:
        """Return ``[]`` if NFO absent; ``[CheckResult]`` otherwise.

        Args:
            ctx: Shared check context.

        Returns:
            Empty list when the NFO file is absent, else a single result.
        """
        if ctx.media_type == "movie":
            nfo_path = _movie_nfo_path(ctx)
            if not nfo_path.exists():
                return []
            nfo_root = nfo_root_of(nfo_path)
            has_title = nfo_root is not None and nfo_root.findtext("title")
            has_year = nfo_root is not None and nfo_root.findtext("year")
            nfo_valid = has_title and has_year
            return [
                CheckResult(
                    name="nfo_valid",
                    passed=bool(nfo_valid),
                    severity=Severity.ERROR,
                    message=""
                    if nfo_valid
                    else t("cli_verify.nfo_valid.movie_incomplete", title_tag="<title>", year_tag="<year>"),
                )
            ]
        else:
            nfo_path = _tvshow_nfo_path(ctx)
            if not nfo_path.exists():
                return []
            nfo_root = nfo_root_of(nfo_path)
            tv_has_title = nfo_root is not None and nfo_root.findtext("title")
            tv_valid = bool(tv_has_title)
            return [
                CheckResult(
                    name="nfo_valid",
                    passed=tv_valid,
                    severity=Severity.ERROR,
                    message="" if tv_valid else t("cli_verify.nfo_valid.tvshow_invalid", title_tag="<title>"),
                )
            ]

    def from_index(self, row: Mapping[str, Any], ctx: IndexContext) -> list[CheckResult] | None:
        """Derive nfo_valid result from DB row.

        Args:
            row: DB row with nfo_status field.
            ctx: IndexContext.

        Returns:
            [failed CheckResult] if nfo_status=="invalid"; [] otherwise.
        """
        nfo_status = row["nfo_status"] if hasattr(row, "__getitem__") else getattr(row, "nfo_status", None)
        if nfo_status == "invalid":
            return [
                CheckResult(
                    name="nfo_valid",
                    passed=False,
                    severity=Severity.ERROR,
                    message=t("cli_verify.nfo_valid.invalid_from_index"),
                )
            ]
        return []


@register_check
class NfoIds:
    """Check NFO external IDs (dynamic severity for movies — DISPATCH stage)."""

    name = "nfo_ids"
    group = "nfo"
    stages = frozenset({CheckStage.DISPATCH})
    media_types = frozenset({"movie", "tvshow"})
    default_severity = Severity.ERROR
    description = "NFO must contain required external IDs"

    def run(self, ctx: CheckContext) -> list[CheckResult]:
        """Return ``[]`` if NFO root is None; severity dynamic for movies.

        Args:
            ctx: Shared check context.

        Returns:
            Empty list when the NFO cannot be parsed, else a single result.
        """
        if ctx.media_type == "movie":
            nfo_path = _movie_nfo_path(ctx)
            nfo_root = nfo_root_of(nfo_path) if nfo_path.exists() else None
            if nfo_root is None:
                return []
            ids = provider_ids(nfo_root)
            has_tmdb = bool(ids.get("tmdb"))
            has_imdb = bool(ids.get("imdb"))
            has_both = has_tmdb and has_imdb
            has_any = has_tmdb or has_imdb
            return [
                CheckResult(
                    name="nfo_ids",
                    passed=has_both,
                    severity=Severity.ERROR if not has_any else Severity.WARNING,
                    message=""
                    if has_both
                    else t("cli_verify.nfo_ids.movie_missing", tmdb=str(has_tmdb), imdb=str(has_imdb)),
                )
            ]
        else:
            nfo_path = _tvshow_nfo_path(ctx)
            nfo_root = nfo_root_of(nfo_path) if nfo_path.exists() else None
            if nfo_root is None:
                return []
            ids = provider_ids(nfo_root)
            has_tvdb = bool(ids.get("tvdb")) or bool(ids.get("tmdb"))
            return [
                CheckResult(
                    name="nfo_ids",
                    passed=has_tvdb,
                    severity=Severity.ERROR,
                    message="" if has_tvdb else t("cli_verify.nfo_ids.tvshow_missing"),
                )
            ]


# --- module-level NFO helpers ---


def nfo_roots_of(nfo_path: Path) -> list[ET.Element]:
    """Read a sheet for a check, by the one reader (:func:`personalscraper.nfo_utils.read_nfo_roots`).

    Args:
        nfo_path: The sheet.

    Returns:
        What it describes, several episodes included; empty when it cannot be read, which is logged.
    """
    try:
        return read_nfo_roots(nfo_path)
    except (ET.ParseError, OSError) as exc:
        log.warning("verify_nfo_parse_failed", nfo=nfo_path.name, exc_info=True, error=str(exc))
        return []


def nfo_root_of(nfo_path: Path) -> ET.Element | None:
    """Read the sheet of one medium for a check.

    Args:
        nfo_path: The sheet.

    Returns:
        Its root; ``None`` when it cannot be read or holds nothing.
    """
    return next(iter(nfo_roots_of(nfo_path)), None)


def _extract_title_from_dir(dir_name: str) -> str:
    """Extract title from a directory name, stripping ``(Year)`` suffix.

    Args:
        dir_name: Directory name, possibly ``"Title (2024)"``.

    Returns:
        Title portion, or the full name if no year found.
    """
    m = re.match(r"^(.+?)\s*\(\d{4}\)$", dir_name)
    return m.group(1).strip() if m else dir_name
