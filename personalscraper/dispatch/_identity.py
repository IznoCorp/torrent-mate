"""Provider-ID identity guard for destructive dispatch overwrites (§7).

Constitution §7 (Media integrity): a REPLACE is permitted only after an
identity check by provider-ID — the right film by its ID, not by its name. A
same-named different movie on disk must NEVER be overwritten.

Before a destructive dispatch overwrites existing library content — a movie
REPLACE that destroys a folder in place, or a TV MERGE that supersedes existing
episodes — this module compares the incoming staging item's provider IDs (from
its NFO) against the target on-disk folder's own NFO IDs. The movie side reads
the ``<title>.nfo`` (:func:`replace_identity_conflict`); the TV side reads the
show-root ``tvshow.nfo`` (:func:`merge_identity_conflict`, TVDB primary). Both
share the same comparison.

The guard allows only a PROVEN identity: at least one provider on both sides,
equal on every provider the two share. It BLOCKS, with a reason, when a shared
provider's IDs differ, and also when the identity cannot be proven (row 645,
closing the former fail-open): a side with no provider ID, an NFO that cannot be
read (a read error is never taken for « no id »), or no provider in common. The
blocked medium stays staged and asks; nothing is overwritten.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from enum import StrEnum
from pathlib import Path
from typing import Any

from personalscraper.core.identity import MediaRef
from personalscraper.core.provenance_port import StagingProvenanceWriter
from personalscraper.indexer.scanner._modes._item_stage import nfo_metadata_for_dir
from personalscraper.logger import get_logger
from personalscraper.nfo_utils import extract_nfo_metadata, is_nfo_complete, own_sheet_first, parse_title_year

log = get_logger(__name__)

#: Providers compared for identity, in canonical confidence order.
_PROVIDERS: tuple[str, ...] = ("tvdb_id", "tmdb_id", "imdb_id")

#: Human labels for the reason string.
_PROVIDER_LABELS: dict[str, str] = {"tvdb_id": "TVDB", "tmdb_id": "TMDB", "imdb_id": "IMDB"}


class UnverifiedCause(StrEnum):
    """Why a guard could not prove the identity, as the reason's parameter ``cause`` says it.

    The values are the keys of the interface's ``reasons.identityCause`` words.
    """

    #: An NFO, the staged one or the one in place, cannot be read.
    UNREADABLE = "unreadable"
    #: The folder in place holds an old-style NFO the scanner reads an id from: its sheet can be rescraped.
    OLD_STYLE_NFO = "old_style_nfo"
    #: The folder in place holds no NFO with an id (missing, malformed, no ``uniqueid``).
    NO_ID = "no_id"
    #: The staged medium holds no NFO with an id.
    STAGED_NO_ID = "staged_no_id"
    #: Both sides hold ids, of no provider in common.
    NO_COMMON_PROVIDER = "no_common_provider"


def _movie_nfo_ids(movie_dir: Path) -> dict[str, Any] | None:
    """Return the provider IDs from a movie folder's NFO, or ``None``.

    The movie NFO is ``<title>.nfo`` (Kodi convention); the folder may hold
    other ``.nfo`` files, so we read every non-``tvshow.nfo`` NFO, the folder's own
    first, and take the first COMPLETE one that carries at least one provider ID.

    Args:
        movie_dir: Path to the movie folder.

    Returns:
        A dict with ``tmdb_id`` / ``imdb_id`` / ``tvdb_id`` (any may be
        ``None``) when a valid NFO with at least one ID exists, else ``None``.

    Raises:
        OSError: The folder or one of its NFOs cannot be read.
    """
    # ``os.scandir`` raises on a folder it cannot list; ``Path.glob`` would yield nothing, read as no id.
    with os.scandir(movie_dir) as entries:
        names = [e.name for e in entries if e.name.lower().endswith(".nfo") and e.name.lower() != "tvshow.nfo"]
    candidates = [movie_dir / name for name in own_sheet_first(movie_dir, names)]
    for nfo_path in candidates:
        nfo_path.read_bytes()  # a read error raises here, never read as an NFO with no id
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

    Raises:
        OSError: ``tvshow.nfo`` exists but cannot be read.
    """
    nfo_path = show_dir / "tvshow.nfo"
    if nfo_path.exists() or nfo_path.is_symlink():
        nfo_path.read_bytes()  # a read error raises here, never read as an NFO with no id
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


def _unproven_identity(
    read: Callable[[Path], dict[str, Any] | None],
    verb: str,
    staging_dir: Path,
    target_dir: Path,
    chosen: Mapping[str, Any] | None = None,
) -> tuple[str | None, dict[str, Any] | None, dict[str, Any] | None]:
    """Read both sides' provider IDs and say why their identity cannot be proven, if it cannot.

    Args:
        read: The family's NFO reader.
        verb: ``"Replace"`` or ``"Merge"``, for the reason.
        staging_dir: The incoming staging folder.
        target_dir: The library folder.
        chosen: The ids a person gave the incoming folder, read when its own NFO carries none.

    Returns:
        ``(reason, staging ids, target ids)``: a block reason when a side's NFO cannot be read, a side
        has no provider ID or the two share no provider, else ``None`` with both sides' IDs.
    """
    sides: list[dict[str, Any] | None] = []
    for side, folder in (("staged medium", staging_dir), ("library folder", target_dir)):
        try:
            sides.append(read(folder))
        except OSError as exc:
            return f"{verb} blocked: the {side}'s NFO cannot be read ({exc}) - identity unverified (§7).", None, None
    staging_ids, target_ids = sides
    if staging_ids is None and chosen is not None:
        staging_ids = dict(chosen)
    why = None
    if target_ids is None:
        why = "the library folder carries no provider id"
    elif staging_ids is None:
        why = "the staged medium carries no provider id"
    elif not any(staging_ids.get(p) and target_ids.get(p) for p in _PROVIDERS):
        why = "the two NFOs have no provider in common"
    if why is not None:
        return f"{verb} blocked: {why} - identity unverified (§7).", None, None
    return None, staging_ids, target_ids


def _old_style_ids_in(movie_dir: Path) -> bool:
    """Tell whether the scanner reads a provider id from a movie folder's old-style NFO.

    The scanner's own rule (:func:`~personalscraper.indexer.scanner._modes._item_stage.nfo_metadata_for_dir`):
    the folder gets an item from those ids, so its sheet exists and can be rescraped.

    Args:
        movie_dir: The movie folder in place.

    Returns:
        True when the scanner finds a TMDB or IMDB id in its old-style NFOs.
    """
    meta, _status = nfo_metadata_for_dir(movie_dir, parse_title_year(movie_dir.name)[0], False)
    return bool(meta.get("tmdb_id") or meta.get("imdb_id"))


def _unverified_cause(media_type: str, staging_dir: Path, target_dir: Path) -> UnverifiedCause | None:
    """Tell why the identity of two folders is unproven, in the order the guards decide it.

    Args:
        media_type: ``"movie"`` or ``"tvshow"``.
        staging_dir: The incoming staging folder.
        target_dir: The folder in place.

    Returns:
        The cause; ``None`` when the two sides turn out provable after all (the guard vetoed for a reason that is not
        about identity, a merge landing to check by hand for one): no cause is claimed.

    Raises:
        OSError: An NFO or a folder cannot be read.
    """
    read = _tvshow_nfo_ids if media_type == "tvshow" else _movie_nfo_ids
    staging_ids, target_ids = read(staging_dir), read(target_dir)
    if target_ids is None:
        if media_type == "movie" and _old_style_ids_in(target_dir):
            return UnverifiedCause.OLD_STYLE_NFO
        return UnverifiedCause.NO_ID
    if staging_ids is None:
        return UnverifiedCause.STAGED_NO_ID
    if not any(staging_ids.get(p) and target_ids.get(p) for p in _PROVIDERS):
        return UnverifiedCause.NO_COMMON_PROVIDER
    return None


def unverified_cause(media_type: str, staging_dir: Path, target_dir: Path) -> UnverifiedCause | None:
    """Tell why a guard vetoed for want of proof, for the reason's words; it never raises.

    Called only AFTER a guard vetoed: it decides nothing, so a failure here never turns a veto into a pass. A read
    error says ``UNREADABLE``, any other failure no cause: a claim nobody read is never made.

    Args:
        media_type: ``"movie"`` or ``"tvshow"``.
        staging_dir: The incoming staging folder.
        target_dir: The folder in place.

    Returns:
        The cause, or ``None`` when none can be told (both sides provable, or the telling failed).
    """
    try:
        return _unverified_cause(media_type, staging_dir, target_dir)
    except OSError:
        return UnverifiedCause.UNREADABLE
    except Exception:  # the cause only words a veto already given: any failure here says the least
        log.warning("dispatch.unverified_cause_failed", staging=str(staging_dir), target=str(target_dir), exc_info=True)
        return None


def replace_identity_conflict(staging_dir: Path, target_dir: Path) -> str | None:
    """Return a reason when a REPLACE would overwrite a DIFFERENT media, or one not proven the same.

    Compares the staging item's provider IDs against the on-disk target's NFO
    IDs. Returns a reason string on a positive mismatch (a provider on both
    sides with differing IDs) and when the identity cannot be proven (an NFO
    that cannot be read, a side with no ID, no provider in common — see module
    docstring); returns ``None`` (allow) only when the folders share at least
    one provider and agree on every shared one.

    Args:
        staging_dir: The incoming staging movie folder (source of truth for the
            new media's identity).
        target_dir: The existing library folder the replace would destroy.

    Returns:
        A block reason for the log and the event payload (the report carries its
        code, ``DISPATCH_REPLACE_IDENTITY_CONFLICT``, or ``DISPATCH_IDENTITY_UNVERIFIED``
        when the identity was unproven), or ``None`` to allow the replace.
    """
    unproven, staging_ids, target_ids = _unproven_identity(_movie_nfo_ids, "Replace", staging_dir, target_dir)
    if staging_ids is None or target_ids is None:
        log.warning(
            "dispatch.replace_identity_unverifiable", staging=str(staging_dir), target=str(target_dir), reason=unproven
        )
        return unproven

    conflict = _first_provider_conflict(staging_ids, target_ids)
    if conflict is not None:
        provider, s_val, t_val = conflict
        label = _PROVIDER_LABELS[provider]
        reason = (
            f"Replace blocked: the target folder is another medium "
            f"({label} {t_val} != {s_val}) - overwrite refused for safety (§7)."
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


def merge_identity_conflict(staging_dir: Path, target_dir: Path, chosen: Mapping[str, Any] | None = None) -> str | None:
    """Return a reason when a MERGE would write into a DIFFERENT show, or one not proven the same.

    TV counterpart of :func:`replace_identity_conflict`. A merge writes the
    staging show's episodes into an existing on-disk folder resolved by NAME
    (an exact-name hit or a name-based disk-scan fallback), which can match a
    same-named but DIFFERENT series and overwrite its episodes (§7). Compares
    the two shows' ``tvshow.nfo`` provider IDs (TVDB primary, then TMDB, IMDB)
    and returns a reason on a positive mismatch and when the identity cannot be
    proven (same doctrine as the movie guard, see module docstring); returns
    ``None`` (allow) only when the shows share at least one provider and agree
    on every shared one.

    Args:
        staging_dir: The incoming staging show folder (source of truth for the
            new media's identity).
        target_dir: The existing library show folder the merge would write into.
        chosen: The provider ids a person identified the incoming folder by, which has no sheet yet; the target's
            are only ever read from its own.

    Returns:
        A block reason for the log and the event payload (the report carries its
        code, ``DISPATCH_MERGE_IDENTITY_CONFLICT``, or ``DISPATCH_IDENTITY_UNVERIFIED``
        when the identity was unproven), or ``None`` to allow the merge.
    """
    unproven, staging_ids, target_ids = _unproven_identity(_tvshow_nfo_ids, "Merge", staging_dir, target_dir, chosen)
    if staging_ids is None or target_ids is None:
        log.warning(
            "dispatch.merge_identity_unverifiable", staging=str(staging_dir), target=str(target_dir), reason=unproven
        )
        return unproven

    conflict = _first_provider_conflict(staging_ids, target_ids)
    if conflict is not None:
        provider, s_val, t_val = conflict
        label = _PROVIDER_LABELS[provider]
        reason = (
            f"Merge blocked: the target folder is another series "
            f"({label} {t_val} != {s_val}) - overwrite refused for safety (§7)."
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


def conflicting_ids(media_type: str, staging_dir: Path, target_dir: Path) -> tuple[str, str, str] | None:
    """Return the mismatch a guard vetoed on, as the facts of its step code.

    Read again from the NFOs, on the veto path only: a guard answers with its sentence.

    Args:
        media_type: ``"movie"`` or ``"tvshow"``.
        staging_dir: The incoming staging folder.
        target_dir: The folder in place.

    Returns:
        ``(provider, source id, target id)``, the provider ``tvdb``, ``tmdb`` or ``imdb``;
        ``None`` when the NFOs show no mismatch, or one cannot be read (the identity was unproven).
    """
    read = _tvshow_nfo_ids if media_type == "tvshow" else _movie_nfo_ids
    try:
        staging_ids, target_ids = read(staging_dir), read(target_dir)
    except OSError:
        return None
    if staging_ids is None or target_ids is None:
        return None
    conflict = _first_provider_conflict(staging_ids, target_ids)
    if conflict is None:
        return None
    provider, source_id, target_id = conflict
    return provider.removesuffix("_id"), source_id, target_id


def _as_int(value: Any) -> int | None:
    """Return ``value`` as a positive ``int`` when it is an ASCII decimal string, else ``None``.

    Total: never raises. ``str.isdigit()`` is not enough here — it accepts
    characters such as ``"²"`` or Arabic-Indic digits that ``int()`` rejects or
    that are not provider ids — so the text is checked as ASCII decimal first.

    Args:
        value: A raw NFO id (usually a string, possibly ``None`` or blank).

    Returns:
        The id as a strictly positive ``int``, or ``None`` when ``value`` is
        absent, blank, non-decimal, non-ASCII or zero.
    """
    text = str(value).strip() if value is not None else ""
    if not (text.isascii() and text.isdigit()):
        return None
    number = int(text)
    return number if number > 0 else None


def media_ref_from_nfo(media_type: str, *folders: Path) -> MediaRef | None:
    """Return the provider ids of a dispatched medium, read from its NFO, for what only tells of it.

    Never raises: a sheet that cannot be read is said by a log line and is ``None``, the event simply carries
    no reference. What decides on the medium asks :func:`read_media_ref`, which tells the two apart.

    Args:
        media_type: ``"movie"`` or ``"tvshow"`` (``DispatchSpec.media_type``).
        *folders: Candidate folders, most authoritative first.

    Returns:
        A :class:`MediaRef`, or ``None`` when no folder yields an id.
    """
    try:
        return read_media_ref(media_type, *folders)
    except OSError as exc:
        log.warning("dispatch.sheet_unread", folders=[str(one) for one in folders], error=str(exc))
        return None


def read_media_ref(media_type: str, *folders: Path) -> MediaRef | None:
    """Read the provider ids a medium's own sheet names.

    Tries each folder in order (the destination first — it holds the NFO the
    index will see — then the staging source) and returns the first that carries
    at least one usable id. A movie reads ``<title>.nfo``; a show reads
    ``tvshow.nfo``.

    Args:
        media_type: ``"movie"`` or ``"tvshow"``.
        *folders: Candidate folders, most authoritative first.

    Returns:
        A :class:`MediaRef`, or ``None`` when no folder there names an id: one with no sheet names none.

    Raises:
        OSError: No folder names an id and one of them could not be read, or not one of them is there
            (``FileNotFoundError``: a disk unmounted, a folder moved): nothing says the medium names none.
    """
    read = _tvshow_nfo_ids if media_type == "tvshow" else _movie_nfo_ids
    unread: OSError | None = None
    gone: FileNotFoundError | None = None
    there = False
    for folder in folders:
        try:
            folder.stat()  # a show's reader answers « no sheet » of a folder that is not there
        except FileNotFoundError as exc:
            gone = gone or exc
            continue
        except OSError as exc:
            unread = unread or exc
            continue
        there = True
        try:
            ids = read(folder)
        except OSError as exc:
            unread = unread or exc
            continue
        if ids is None:
            continue
        imdb = str(ids["imdb_id"]).strip() if ids.get("imdb_id") else None
        tvdb, tmdb = _as_int(ids.get("tvdb_id")), _as_int(ids.get("tmdb_id"))
        if tvdb is not None or tmdb is not None or imdb:
            return MediaRef(tvdb_id=tvdb, tmdb_id=tmdb, imdb_id=imdb or None)
    if unread is not None:
        raise unread
    if gone is not None and not there:
        raise gone
    return None


def record_folder_medium(
    provenance: StagingProvenanceWriter, media_type: str, folder: Path, provider: str, provider_id: int
) -> None:
    """Say on the provenance of a staged folder's torrents which medium a person said it holds.

    Read again from what the torrent was grabbed for, a later scrape would give the folder its former identity, and
    remove the files written for the chosen one.

    Args:
        provenance: The provenance.
        media_type: ``"movie"`` or ``"tvshow"``.
        folder: The folder, scraped with the identity chosen.
        provider: The provider chosen.
        provider_id: Its id of the medium.
    """
    chosen = MediaRef(tvdb_id=provider_id) if provider == "tvdb" else MediaRef(tmdb_id=provider_id)
    # The sheet says the medium's other ids too, unless it is still another medium's.
    said = media_ref_from_nfo(media_type, folder)
    same = said is not None and provider_id == (said.tvdb_id if provider == "tvdb" else said.tmdb_id)
    provenance.set_scraped_ref(str(folder), said if said is not None and same else chosen)


__all__ = [
    "UnverifiedCause",
    "conflicting_ids",
    "media_ref_from_nfo",
    "merge_identity_conflict",
    "read_media_ref",
    "record_folder_medium",
    "replace_identity_conflict",
    "unverified_cause",
]
