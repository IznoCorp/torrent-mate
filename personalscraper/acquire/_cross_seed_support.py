"""Private helpers for :mod:`cross_seed` — dataclasses + pure functions.

Extracted from ``cross_seed.py`` to keep the orchestrator module under the
800-line soft ceiling while remaining importable for tests via the parent
module's re-exports.

Layering: ``acquire/`` imports ``api/`` downward — never ``sorter`` /
``cleaner`` / ``scraper``.  This module imports ``api._contracts``
(:class:`~personalscraper.api._contracts.MediaType`) and the third-party
``guessit`` library.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from guessit import guessit as guess

from personalscraper.api._contracts import MediaType
from personalscraper.api.torrent._layout import TorrentLayout
from personalscraper.core.media_types import VIDEO_EXTENSIONS
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.api.torrent._base import TorrentItem
    from personalscraper.api.torrent._contracts import TorrentInjector

logger = get_logger(__name__)


# ---------------------------------------------------------------------------
# Result dataclasses
# ---------------------------------------------------------------------------


@dataclass
class CrossSeedResult:
    """Result of one :meth:`CrossSeedService.check` call.

    Attributes:
        injected: Info-hashes of successfully injected cross-seeds.
        rejected: ``(candidate_hash_or_id, tracker, reason)`` triples for
            each candidate that was considered but rejected.
        skipped: ``True`` when the entire check was skipped (kill-switch,
            not-found, seed-pure, daily quota spent, etc.).
        skip_reason: Machine-readable reason for the skip, or ``None``.
        searched: The trackers that answered the search and whose candidates led to an outcome.
        same_files: The trackers where a candidate holds the origin's files, names and sizes.
    """

    injected: list[str] = field(default_factory=list)
    rejected: list[tuple[str, str, str]] = field(default_factory=list)
    skipped: bool = False
    skip_reason: str | None = None
    searched: set[str] = field(default_factory=set)
    same_files: set[str] = field(default_factory=set)


@dataclass
class SweepResult:
    """Result of one :meth:`CrossSeedService.sweep` call (X2 — back-catalog).

    Attributes:
        checked: Number of torrents where :meth:`CrossSeedService.check` was
            actually invoked and returned without raising.
        injected: Total number of successfully injected cross-seeds across
            all checked torrents.
        quota_exhausted: ``True`` when the sweep stopped early because the
            daily quota was reached.
        lister_failed: ``True`` when :meth:`TorrentLister.get_completed`
            raised an exception — the sweep could not even enumerate the
            torrent list.  The caller (CLI) should surface this as a hard
            error (exit 1).
        item_errors: Number of per-item :meth:`CrossSeedService.check` calls
            that raised an exception.  The caller (CLI) should emit a warning
            when this is > 0, and exit 1 when this is > 0 and *checked* is 0
            (total failure — every attempted item errored).
    """

    checked: int = 0
    injected: int = 0
    quota_exhausted: bool = False
    lister_failed: bool = False
    item_errors: int = 0


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------


def _media_type_for(name: str) -> MediaType:
    """Derive the :class:`MediaType` from a release name using guessit.

    D6 (back-catalog sweep) requires ALL completed torrents regardless of
    media type.  D7 (strongest signal) mandates searching by release name.
    Hardcoding ``MediaType.MOVIE`` violates D6: TV/anime completions would
    search the movies category and miss candidates.  This helper uses guessit
    to detect episode-style releases and route to the correct tracker endpoint
    (c411 picks its ``t=movie`` / ``t=tvsearch`` endpoint by media_type).

    Args:
        name: Release name (e.g. ``"Show.S01E01.1080p.x264-GROUP"``).

    Returns:
        ``MediaType.TV`` when guessit detects ``type == "episode"``,
        ``MediaType.MOVIE`` otherwise (including on guessit failure).
    """
    try:
        parsed = guess(name)
        if parsed.get("type") == "episode":
            return MediaType.TV
    except Exception as exc:
        logger.warning("acquire.cross_seed.guessit_failed", name=name, error=str(exc))
    return MediaType.MOVIE


def _searched_name(name: str, layout: TorrentLayout) -> str:
    """Return the name a tracker is asked for a torrent: its release's, never its file's.

    A torrent of a single file bears the file's name, its extension included, and a tracker lists the release
    without it. Only such a torrent loses it: a folder ending in ``.TS`` names a source, not a file.

    Args:
        name: The torrent's name in the client.
        layout: Its files.

    Returns:
        The name to search under.
    """
    stem, _, extension = name.rpartition(".")
    if stem and extension.lower() in VIDEO_EXTENSIONS and [path for path, _size in layout.files] == [name]:
        return stem
    return name


def _normalize_qbit_files(
    files: list[tuple[str, int]],
    item_name: str,
) -> tuple[tuple[tuple[str, int], ...], str]:
    """Normalize qBittorrent ``list_files`` output to the candidate frame.

    qBittorrent ``torrents/files`` returns names that INCLUDE the torrent
    root folder for multi-file torrents (``"Root/inner.mkv"``), while
    :func:`~personalscraper.api.torrent._base.parse_torrent_layout` yields
    paths relative to ``info.name`` WITHOUT the root (``"inner.mkv"``).
    This function strips the shared root prefix so the two frames are
    comparable via :func:`~personalscraper.api.torrent._layout.structural_match`.

    Args:
        files: The ``(path, size)`` list from qBittorrent's ``list_files``.
        item_name: The torrent's display name from qBittorrent
            (``item.name``), used as a fallback when no shared root is found.

    Returns:
        A ``(normalized_files, layout_name)`` pair.  *layout_name* is either
        the shared root component stripped from the paths or *item_name* when
        no shared root exists.
    """
    if not files:
        return (), item_name

    # Single-file torrent: the entry name IS the filename, same as info.name
    # from the .torrent.  qBit does not prefix single-file paths with a root
    # component, so the frames already agree — leave as-is.
    if len(files) == 1 and "/" not in files[0][0]:
        return (tuple(files), item_name)

    # Multi-file or path-containing entries: compute the first path component
    # of every entry.  If ALL entries share the same first component, it is
    # the torrent root injected by qBit — strip it and use it as the layout
    # name (more truthful than the renameable qBit display name).
    first_components: list[str | None] = []
    for path, _size in files:
        if "/" in path:
            first_components.append(path.split("/", 1)[0])
        else:
            first_components.append(None)

    unique_roots = {c for c in first_components if c is not None}

    if len(unique_roots) == 1 and None not in first_components:
        # All entries share the same root prefix — strip it.
        root = unique_roots.pop()
        stripped: list[tuple[str, int]] = [(path[len(root) + 1 :], size) for path, size in files]
        return (tuple(stripped), root)

    # Mixed roots (e.g. "DirA/file1" + "DirB/file2") or entries without "/"
    # (e.g. flat multi-file at top level): leave paths as-is, use item.name.
    return (tuple(files), item_name)


def _build_local_layout(injector: TorrentInjector, item: TorrentItem) -> TorrentLayout | None:
    """Build a :class:`TorrentLayout` from the local torrent's metadata.

    Normalizes the qBittorrent :meth:`list_files` output to the same
    root-excluded frame that :func:`~personalscraper.api.torrent._base.parse_torrent_layout`
    produces (see :func:`_normalize_qbit_files` for the convention).

    Args:
        injector: The client's file list and properties.
        item: The source :class:`TorrentItem`.

    Returns:
        A :class:`TorrentLayout` built from the local torrent's file list
        and properties, or ``None`` if ``piece_size`` is missing from
        properties or if the layout construction raises
        :class:`ValueError` (e.g., empty file list or invalid
        ``piece_size``).
    """
    files = injector.list_files(item.hash)
    props = injector.properties(item.hash)
    piece_size_raw = props.get("piece_size")
    if piece_size_raw is None:
        logger.warning(
            "acquire.cross_seed.no_piece_size",
            info_hash=item.hash,
            properties_keys=list(props.keys()),
        )
        return None
    if isinstance(piece_size_raw, int):
        piece_length = piece_size_raw
    elif isinstance(piece_size_raw, str):
        piece_length = int(piece_size_raw)
    else:
        logger.warning(
            "acquire.cross_seed.no_piece_size",
            info_hash=item.hash,
            piece_size_type=type(piece_size_raw).__name__,
        )
        return None
    # Read meta_version from properties when available.
    # qBittorrent does not expose this in ``torrents/properties``, but
    # the fake injector in tests can inject it so the v2/hybrid skip is
    # exercised — and a future qBit API that DOES include it Just Works.
    meta_version_raw = props.get("meta_version")
    if meta_version_raw is not None:
        if isinstance(meta_version_raw, int):
            meta_version = meta_version_raw
        elif isinstance(meta_version_raw, str):
            meta_version = int(meta_version_raw)
        else:
            meta_version = 1
    else:
        meta_version = 1

    # Normalize qBit list_files output to the candidate frame: qBittorrent
    # ``torrents/files`` returns names INCLUDING the root folder for
    # multi-file torrents, while parse_torrent_layout yields root-excluded
    # paths.  Stripping the shared prefix and using it as the layout name
    # makes the two frames comparable.
    normalized_files, layout_name = _normalize_qbit_files(files, item.name)
    total_size = sum(size for _, size in normalized_files)
    try:
        return TorrentLayout(
            name=layout_name,
            piece_length=piece_length,
            files=normalized_files,
            total_size=total_size,
            meta_version=meta_version,
        )
    except ValueError:
        logger.warning(
            "acquire.cross_seed.no_piece_size",
            info_hash=item.hash,
            reason="layout_construction_failed",
            file_count=len(normalized_files),
        )
        return None


def same_files(local: TorrentLayout, candidate: TorrentLayout) -> bool:
    """Say whether two torrents hold the same files: names and sizes, whatever the piece size.

    :func:`~personalscraper.api.torrent._layout.structural_match` cannot answer it: it stops at the
    piece size.

    Args:
        local: The origin's layout.
        candidate: The candidate's layout.

    Returns:
        ``True`` when both list the same files under their root.
    """
    return sorted(local.files) == sorted(candidate.files)


def _candidate_id(candidate: object) -> str:
    """Return a stable identifier string for a tracker search result.

    Prefers ``info_hash`` (hex or base32) when available, then
    ``<provider>:<tracker_id>``.  The download URL is never read: it carries
    the tracker's key, and this identifier goes into ``CrossSeedRejected`` and
    the CLI's output.

    Args:
        candidate: A :class:`~personalscraper.api.tracker._base.TrackerResult`
            or compatible object with ``info_hash``, ``provider`` and
            ``tracker_id`` attributes.

    Returns:
        An identifier string (≤ 80 chars), ``"unknown"`` when the result has
        neither a hash nor an id that is safe to show.
    """
    info_hash = getattr(candidate, "info_hash", None)
    if info_hash:
        return str(info_hash)[:80]
    provider = getattr(candidate, "provider", None)
    tracker_id = getattr(candidate, "tracker_id", None)
    # A Torznab ``<guid>`` may be a permalink, so an id can be a URL holding the key too,
    # absolute or relative.  No tracker's own id holds a ``/`` or a ``?``.
    if provider and tracker_id and not {"/", "?"} & set(str(tracker_id)):
        return f"{provider}:{tracker_id}"[:80]
    return "unknown"
