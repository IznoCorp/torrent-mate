"""Provider-ID identity guard for destructive dispatch overwrites (§7).

Constitution §7 (Intégrité des médias): a REPLACE is permitted only after an
identity check by provider-ID — the right film by its ID, not by its name. A
same-named different movie on disk must NEVER be overwritten.

Before a destructive dispatch overwrites existing library content — a movie
REPLACE that destroys a folder in place, or a TV MERGE that supersedes existing
episodes — this module compares the incoming staging item's provider IDs (from
its NFO) against the target on-disk folder's own NFO IDs. It BLOCKS on a
*positive* mismatch — a provider present on BOTH sides whose IDs differ. The
movie side reads the ``<title>.nfo`` (:func:`replace_identity_conflict`); the TV
side reads the show-root ``tvshow.nfo`` (:func:`merge_identity_conflict`, TVDB
primary). Both share the same comparison.

The guard allows only a PROVEN identity: at least one provider on both sides,
equal on every provider the two share. It also BLOCKS, with a reason, when the
identity cannot be proven (row 645, closing the former fail-open): a side with no
provider ID, an NFO or a folder that cannot be read, or no provider in common.
The blocked medium stays staged; nothing is overwritten.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from personalscraper.logger import get_logger
from personalscraper.nfo_utils import extract_nfo_metadata, is_nfo_complete

log = get_logger(__name__)

#: Providers compared for identity, in canonical confidence order.
_PROVIDERS: tuple[str, ...] = ("tvdb_id", "tmdb_id", "imdb_id")

#: Human labels for the reason string.
_PROVIDER_LABELS: dict[str, str] = {"tvdb_id": "TVDB", "tmdb_id": "TMDB", "imdb_id": "IMDB"}


def _movie_nfo_ids(movie_dir: Path) -> dict[str, Any] | None:
    """Return the provider IDs from a movie folder's NFO, or ``None``.

    The movie NFO is ``<title>.nfo`` (Kodi convention); the folder may hold
    other ``.nfo`` files, so we read every non-``tvshow.nfo`` NFO and take the
    first COMPLETE one that carries at least one provider ID.

    Args:
        movie_dir: Path to the movie folder.

    Returns:
        A dict with ``tmdb_id`` / ``imdb_id`` / ``tvdb_id`` (any may be
        ``None``) when a valid NFO with at least one ID exists, else ``None``.
    """
    try:
        candidates = sorted(p for p in movie_dir.glob("*.nfo") if p.name.lower() != "tvshow.nfo")
    except OSError:
        return None
    for nfo_path in candidates:
        if not is_nfo_complete(nfo_path):
            continue
        meta = extract_nfo_metadata(nfo_path)
        if any(meta.get(p) for p in _PROVIDERS):
            return meta
    return None


def _tvshow_nfo_ids(show_dir: Path) -> dict[str, Any] | None:
    """Return the provider IDs from a show folder's ``tvshow.nfo``, or ``None``.

    A TV show's identity lives in the Kodi-convention ``tvshow.nfo`` at the show
    folder root (unlike a movie, whose NFO is ``<title>.nfo``). Reads that single
    file and returns its provider IDs when it is a COMPLETE NFO carrying at least
    one provider ID.

    Args:
        show_dir: Path to the show folder.

    Returns:
        A dict with ``tvdb_id`` / ``tmdb_id`` / ``imdb_id`` (any may be
        ``None``) when ``tvshow.nfo`` is valid and carries at least one ID, else
        ``None`` (a legacy show scraped before NFOs, or an unscraped staging
        show).
    """
    nfo_path = show_dir / "tvshow.nfo"
    if not is_nfo_complete(nfo_path):
        return None
    meta = extract_nfo_metadata(nfo_path)
    if any(meta.get(p) for p in _PROVIDERS):
        return meta
    return None


def _first_provider_conflict(staging_ids: dict[str, Any], target_ids: dict[str, Any]) -> tuple[str, str, str] | None:
    """Return the first positive provider-ID mismatch, or ``None`` if none.

    Walks :data:`_PROVIDERS` in canonical confidence order and reports the first
    provider present on BOTH sides whose IDs differ — the single fact that makes
    two same-named folders provably DIFFERENT media. Shared by the movie replace
    and TV merge guards so the comparison stays identical across both paths.

    Args:
        staging_ids: Provider IDs from the incoming staging item's NFO.
        target_ids: Provider IDs from the existing on-disk target's NFO.

    Returns:
        A ``(provider, staging_id, target_id)`` tuple (IDs as strings) for the
        first conflicting provider, or ``None`` when the two agree on every
        shared provider.
    """
    for provider in _PROVIDERS:
        s_val = staging_ids.get(provider)
        t_val = target_ids.get(provider)
        if s_val and t_val and str(s_val) != str(t_val):
            return provider, str(s_val), str(t_val)
    return None


def identity_proven(media_type: str, first: Path, second: Path) -> bool:
    """Say whether two folders are PROVEN one medium, for a step that would replace or merge one into the other.

    Strict, as the dispatch guards: a staging step that destroys a folder on a name
    alone has nothing else to go by, so an identity it cannot read is not proven. Both NFOs must be read, share
    at least one provider, and agree on every shared one.

    Args:
        media_type: ``"tvshow"`` reads each ``tvshow.nfo``; anything else reads the movie ``<title>.nfo``.
        first: One folder.
        second: The other folder.

    Returns:
        True only when both folders' provider ids are read and equal on a shared provider, with no conflict.
    """
    reader = _tvshow_nfo_ids if media_type == "tvshow" else _movie_nfo_ids
    first_ids = reader(first)
    second_ids = reader(second)
    if first_ids is None or second_ids is None:
        return False
    shared = [p for p in _PROVIDERS if first_ids.get(p) and second_ids.get(p)]
    return bool(shared) and _first_provider_conflict(first_ids, second_ids) is None


def _unproven(verb: str, staging_ids: dict[str, Any] | None, target_ids: dict[str, Any] | None) -> str | None:
    """Say why two sides' identity cannot be proven, or ``None`` when they share a provider.

    Args:
        verb: ``"Replace"`` or ``"Merge"``, for the reason.
        staging_ids: The staged medium's provider IDs, ``None`` when none was read.
        target_ids: The library folder's provider IDs, ``None`` when none was read.

    Returns:
        A block reason, or ``None`` when both sides carry IDs and share at least one provider.
    """
    if target_ids is None:
        why = "the library folder carries no readable provider id"
    elif staging_ids is None:
        why = "the staged medium carries no readable provider id"
    elif not any(staging_ids.get(p) and target_ids.get(p) for p in _PROVIDERS):
        why = "the two NFOs have no provider in common"
    else:
        return None
    return f"{verb} blocked: {why} - identity unverified (§7)."


def replace_identity_conflict(staging_dir: Path, target_dir: Path) -> str | None:
    """Return a French reason when a REPLACE would overwrite a DIFFERENT media.

    Compares the staging item's provider IDs against the on-disk target's NFO
    IDs. Returns a reason string ONLY on a positive mismatch (a provider on
    both sides with differing IDs) and when the identity cannot be proven (a
    side with no readable ID, no provider in common — see module docstring);
    returns ``None`` (allow) only when the folders share a provider and agree
    on every shared one.

    Args:
        staging_dir: The incoming staging movie folder (source of truth for the
            new media's identity).
        target_dir: The existing library folder the replace would destroy.

    Returns:
        A French block reason, or ``None`` to allow the replace.
    """
    staging_ids = _movie_nfo_ids(staging_dir)
    target_ids = _movie_nfo_ids(target_dir)
    unproven = _unproven("Replace", staging_ids, target_ids)
    if unproven is not None or staging_ids is None or target_ids is None:
        # An identity that cannot be proven is no permission to destroy the folder in place (row 645).
        log.warning(
            "dispatch.replace_identity_unverifiable", staging=str(staging_dir), target=str(target_dir), reason=unproven
        )
        return unproven

    conflict = _first_provider_conflict(staging_ids, target_ids)
    if conflict is not None:
        provider, s_val, t_val = conflict
        label = _PROVIDER_LABELS[provider]
        reason = (
            f"Remplacement bloqué : le dossier cible est un autre média "
            f"({label} {t_val} ≠ {s_val}) — écrasement refusé par sécurité (§7)."
        )
        log.warning(
            "dispatch.replace_identity_conflict",
            staging=str(staging_dir),
            target=str(target_dir),
            provider=provider,
            staging_id=s_val,
            target_id=t_val,
        )
        return reason
    return None


def merge_identity_conflict(staging_dir: Path, target_dir: Path) -> str | None:
    """Return a French reason when a MERGE would write into a DIFFERENT show.

    TV counterpart of :func:`replace_identity_conflict`. A merge writes the
    staging show's episodes into an existing on-disk folder resolved by NAME
    (an exact-name hit or a name-based disk-scan fallback), which can match a
    same-named but DIFFERENT series and overwrite its episodes (§7). Compares
    the two shows' ``tvshow.nfo`` provider IDs (TVDB primary, then TMDB, IMDB)
    and returns a reason ONLY on a positive mismatch (a provider on both sides
    with differing IDs) and when the identity cannot be proven (same doctrine
    as the movie guard, see module docstring); returns ``None`` (allow) only
    when the shows share a provider and agree on every shared one.

    Args:
        staging_dir: The incoming staging show folder (source of truth for the
            new media's identity).
        target_dir: The existing library show folder the merge would write into.

    Returns:
        A French block reason, or ``None`` to allow the merge.
    """
    staging_ids = _tvshow_nfo_ids(staging_dir)
    target_ids = _tvshow_nfo_ids(target_dir)
    unproven = _unproven("Merge", staging_ids, target_ids)
    if unproven is not None or staging_ids is None or target_ids is None:
        # An identity that cannot be proven is no permission to write into the folder in place (row 645).
        log.warning(
            "dispatch.merge_identity_unverifiable", staging=str(staging_dir), target=str(target_dir), reason=unproven
        )
        return unproven

    conflict = _first_provider_conflict(staging_ids, target_ids)
    if conflict is not None:
        provider, s_val, t_val = conflict
        label = _PROVIDER_LABELS[provider]
        reason = (
            f"Fusion bloquée : le dossier cible est une autre série "
            f"({label} {t_val} ≠ {s_val}) — écrasement refusé par sécurité (§7)."
        )
        log.warning(
            "dispatch.merge_identity_conflict",
            staging=str(staging_dir),
            target=str(target_dir),
            provider=provider,
            staging_id=s_val,
            target_id=t_val,
        )
        return reason
    return None


__all__ = ["identity_proven", "merge_identity_conflict", "replace_identity_conflict"]
