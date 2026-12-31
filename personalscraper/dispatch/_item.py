"""Shared dispatch-item template (T3).

``dispatch_movie`` (replace) and ``dispatch_tvshow`` (merge) share ~85 % of
their scaffold: existing-folder detection, free-space gating, per-disk
capability + illegal-name gating, the §7.3 seed-obligation permit consult, the
transfer, the index/outbox write-through, and the ``ItemDispatched`` emit. The
only genuine divergences are *how* an existing copy is superseded (a 3-phase
crash-safe replace vs a backup/restore merge) and the family-specific labels
and hooks around it.

This module extracts that shared scaffold into a single
:func:`_dispatch_item` template parameterised by a per-family
:class:`DispatchSpec`. The divergent behaviour lives in the spec:

- ``transfer_fn`` — the strategy that supersedes an existing on-disk copy and
  reports, via :class:`TransferOutcome`, whether it *genuinely destroyed*
  existing library content (an overwrite / purge) so the template can journal
  the destruction exactly once (**F1**, DESIGN §6/§7).
- ``identity_guard`` — the §7 provider-ID overwrite guard (movie replace via
  ``<title>.nfo``; TV merge via ``tvshow.nfo``), or ``None`` for a family that
  applies no identity check.
- ``canonical_name_rule`` — how the index title is derived after the transfer.
- ``media_type`` / ``existing_action`` / ``journal_op`` / ``journal_detail`` /
  ``bus_source`` — the family-specific labels threaded through the scaffold.

The two concrete transfer strategies (:func:`replace_transfer`,
:func:`merge_transfer`) are thin adapters that REUSE the existing
``_movie.replace`` / ``_tv.merge`` / ``_transfer`` internals unchanged — they
add only the destroyed-content signal, never a second implementation of the
crash-safe transfer primitives.

The concrete movie / TV specs and the rewiring of the two entry points onto
this template land in the next sub-phase (plan phase-02 P2.3); this module is
self-contained and imports nothing from ``_movie`` / ``_tv`` at module scope so
that later rewiring cannot form an import cycle.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Callable, Iterator
from contextlib import ExitStack, suppress
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from personalscraper.conf import resolver
from personalscraper.conf.sandbox_guard import SandboxGuardError, assert_all_within_sandbox
from personalscraper.core.delete_permit import ALLOW, FilingBreak, ObligationsUnreadable, PermitDecision
from personalscraper.core.event_bus import current_correlation_id
from personalscraper.core.listed_absent import listed_absent
from personalscraper.core.video_length import each_length_read_once
from personalscraper.dispatch import _transfer
from personalscraper.dispatch._identity import conflicting_ids, media_ref_from_nfo, unverified_cause
from personalscraper.dispatch._types import (
    DispatchResult,
    EpisodeKey,
    ExistingCopyUnknown,
    FilingPrecedencePort,
    GuardVeto,
)
from personalscraper.dispatch.begun_copies import begun_on
from personalscraper.dispatch.commit_record import (
    NOT_MERGED_MARK,
    Commit,
    CutFilingWaits,
    current_filing,
    following_commit,
    held_by_commits,
    is_filed,
    is_video,
    remove_origin,
)
from personalscraper.dispatch.crash_recovery import give_back_parked, merge_tmp_dir, replace_tmp_dirs
from personalscraper.dispatch.disk_scanner import get_disk_status
from personalscraper.dispatch.events import ItemDispatched
from personalscraper.dispatch.filing_progress import announce_destination, following_item
from personalscraper.dispatch.filing_signal import (
    announce_filed,
    announce_filing_begins,
    announce_filing_complete,
    stop_if_asked,
)
from personalscraper.dispatch.media_index import IndexEntry
from personalscraper.indexer._fs_capability import NTFS_MACFUSE, FilesystemCapability
from personalscraper.indexer.destructive_journal import (
    FAILED_PREFIX,
    INTENT_PREFIX,
    NOTHING_DESTROYED_PREFIX,
    OP_DELETE,
    OP_METADATA_REFRESH,
    RewrittenKind,
    rewritten_kind,
    with_rewritten,
)
from personalscraper.lock import dispatch_disk_lock, library_folder_lock
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import MAX_BARE_SPAN, PATTERNS, is_frame_size
from personalscraper.reports.reasons import ReasonParam, StepReason, StepReasonCode
from personalscraper.verify.unplaced import is_unplaced, releases_left, unplaced_entries

if TYPE_CHECKING:
    from personalscraper.core.destruction_port import DestructionPort
    from personalscraper.core.event_bus import Event
    from personalscraper.dispatch.dispatcher import Dispatcher
    from personalscraper.dispatch.doubles import Singles

log = get_logger("dispatcher.item")


@dataclass(frozen=True)
class TransferOutcome:
    """Outcome of a dispatch transfer strategy (the destroyed-content contract).

    A :func:`_dispatch_item` transfer strategy returns this instead of a bare
    ``bool`` so the template knows not only whether the transfer *succeeded* but
    whether it *genuinely destroyed* pre-existing library content — the single
    fact that gates the destructive-journal write (**F1**). An add-only TV merge
    succeeds while destroying nothing, so it reports ``destroyed=False`` and the
    template journals nothing; a movie replace or a TV merge-overwrite reports
    ``destroyed=True`` on success and the template appends exactly one row.

    Attributes:
        success: True when the transfer completed and verified (bytes landed).
        destroyed: True when existing on-disk **media content** was genuinely
            superseded (an episode/movie overwrite or a re-scrape-rename purge).
            Always ``False`` when ``success`` is ``False`` (a failed transfer
            restores the original).
        metadata_refreshed: True when the transfer rewrote pre-existing
            metadata/artwork sidecars WITHOUT superseding any media content.
            Mutually exclusive with ``destroyed`` — a genuine destruction is
            reported as such and subsumes the sidecar rewrite that came with it.
        rewritten: What the sidecars written over were, when ``metadata_refreshed``: the journal says them.
    """

    success: bool
    destroyed: bool
    metadata_refreshed: bool = False
    rewritten: frozenset[RewrittenKind] = frozenset()


def _refused_by_sandbox_guard(dispatcher: Dispatcher, result: DispatchResult, dest: Path) -> bool:
    """Refuse a destination or source outside the sandbox's marked, mounted roots (a no-op in prod).

    Args:
        dispatcher: The owning dispatcher (its config names the roots).
        result: The result to mark as an error when the destination is refused.
        dest: The destination folder about to receive the transfer. The staging
            source (``result.source``), purged once the transfer lands, is judged too.

    Returns:
        True when the guard refused (``result`` is then final), False otherwise —
        always False in prod.
    """
    try:
        # The transfer purges the staging source on success: judge both ends.
        assert_all_within_sandbox(dispatcher.config, dest, result.source)
    except SandboxGuardError as exc:
        log.error("preprod_destination_refused", destination=str(dest), error=str(exc))
        result.action = "error"
        result.reason = f"Sandbox guard refused the destination: {exc}"
        result.step_reason = StepReason(StepReasonCode.DISPATCH_DESTINATION_REFUSED, {"name": result.source.name})
        return True
    return False


#: A transfer strategy: supersede ``dest`` with ``source`` on the ``dest`` disk,
#: returning the destroyed-content outcome. Called only on the existing-copy
#: branch (a new-media move never destroys anything).
TransferFn = Callable[[Path, Path, FilesystemCapability], TransferOutcome]

#: A §7 identity guard: return a French block reason when superseding ``dest``
#: with ``source`` would overwrite a DIFFERENT media, else ``None`` (allow).
IdentityGuard = Callable[[Path, Path], "str | None"]

#: Derives the index title after a transfer from the (mutated) result + source.
CanonicalNameRule = Callable[[DispatchResult, Path], str]

#: Builds the French destructive-journal detail string from the source folder.
JournalDetail = Callable[[Path], str]


@dataclass(frozen=True)
class DispatchSpec:
    """Per-family parameters that specialise the shared dispatch template.

    Everything that differs between the movie *replace* path and the TV *merge*
    path is captured here; :func:`_dispatch_item` holds the shared scaffold.

    Attributes:
        media_type: ``"movie"`` or ``"tvshow"`` — threaded through
            ``_resolve_existing_on_filesystem`` and the ``IndexEntry`` write.
        existing_action: The :class:`DispatchResult` action reported when an
            existing copy is superseded (``"replaced"`` for movies, ``"merged"``
            for TV). Also drives the derived skip / dry-run verb.
        transfer_fn: The existing-copy transfer strategy (see :data:`TransferFn`).
        identity_guard: The §7 provider-ID overwrite guard (movie replace and TV
            merge both wire one), or ``None`` when a family applies no identity
            check.
        canonical_name_rule: Derives the index title after the transfer.
        journal_op: The destructive-journal op recorded on a genuine destruction
            (:data:`personalscraper.indexer.destructive_journal.OP_OVERWRITE`).
        journal_detail: Builds the French journal detail string from the source.
        bus_source: The ``ItemDispatched.source`` label for this family
            (``"dispatch.movie"`` / ``"dispatch.tv"``).
        metadata_journal_detail: Builds the French detail for a NON-destructive
            ``metadata-refresh`` row, or ``None`` for a family that never
            reports one (a movie replace always destroys, so it has no use for
            this hook).
    """

    media_type: str
    existing_action: Literal["replaced", "merged"]
    transfer_fn: TransferFn
    identity_guard: IdentityGuard | None
    canonical_name_rule: CanonicalNameRule
    journal_op: str
    journal_detail: JournalDetail
    bus_source: str
    metadata_journal_detail: JournalDetail | None = None


def canonical_name_from_destination(result: DispatchResult, source_dir: Path) -> str:
    """Return the canonical index title for a completed dispatch.

    Shared by both families (their canonical-name rule is identical): a
    ``"moved"`` (new-media) action writes a brand-new folder, so the staging
    ``source_dir`` name is canonical; a supersede action (``"replaced"`` /
    ``"merged"``) writes into an existing on-disk folder whose casing is
    canonical (NTFS is case-insensitive, so rsync resolves to the pre-existing
    folder), so the destination's basename is recorded instead — otherwise the
    indexer title would drift to the staging spelling on every dispatch.

    Args:
        result: The DispatchResult with ``action`` and ``destination`` set.
        source_dir: The staging source directory being dispatched.

    Returns:
        The folder basename to persist as the index title.
    """
    if result.action != "moved" and result.destination is not None:
        return result.destination.name
    return source_dir.name


def replace_transfer(source: Path, dest: Path, capability: FilesystemCapability) -> TransferOutcome:
    """Movie transfer strategy: 3-phase crash-safe replace (REUSES ``_movie.replace``).

    A replace always supersedes the pre-existing on-disk folder in place, so a
    successful replace is, by definition, a destruction of the previous content
    (Phase 3 of :func:`personalscraper.dispatch._movie.replace` removes the
    backup copy). The underlying transfer primitive is unchanged; this adapter
    only maps its ``bool`` return onto the destroyed-content contract.

    Args:
        source: Staging movie directory (the new version).
        dest: Existing on-disk folder to replace.
        capability: Filesystem capability of the destination volume.

    Returns:
        A :class:`TransferOutcome`; ``destroyed`` mirrors ``success`` (a
        completed replace destroyed the previous folder).
    """
    from personalscraper.dispatch._movie import replace  # noqa: PLC0415  (lazy: avoid import cycle after P2.3 rewiring)

    success = replace(source, dest, capability=capability)
    return TransferOutcome(success=success, destroyed=success)


def merge_transfer(
    source: Path,
    dest: Path,
    capability: FilesystemCapability,
    leave: frozenset[Path] = frozenset(),
    singles: Singles | None = None,
) -> TransferOutcome:
    """TV transfer strategy: backup/restore merge (REUSES ``_tv.merge``).

    A merge only destroys content when it supersedes an existing **episode** — a
    same-filename rsync overwrite of a video, or a re-scrape rename whose
    ``(season, episode)`` key collides with an on-disk video under a different
    filename (purged by ``purge_episode_conflicts``). An add-only merge (source
    episodes the destination lacks) destroys nothing; when it nonetheless
    rewrites the regenerated metadata sidecars it reports
    ``metadata_refreshed``. The impact is classified BEFORE the merge (which
    consumes the source) and confirmed only if the merge succeeds — a failed
    merge restores every original, so nothing is net-changed. The underlying
    :func:`personalscraper.dispatch._tv.merge` transfer is unchanged.

    Args:
        source: Staging show directory (the new version).
        dest: Existing on-disk show directory to merge into.
        capability: Filesystem capability of the destination volume.
        leave: What stays in the staging, by path below *source*.
        singles: What the staged doubles replace, as this filing decided it; read here when ``None``.

    Returns:
        A :class:`TransferOutcome`; ``destroyed`` is True only when the merge
        succeeded AND superseded at least one existing episode,
        ``metadata_refreshed`` only when it succeeded and rewrote sidecars
        without touching any episode.
    """
    from personalscraper.dispatch._tv import merge  # noqa: PLC0415  (lazy: avoid import cycle after P2.3 rewiring)

    if singles is None:
        singles = _singles_met(source, dest, leave)
    destroyed, rewritten = _merge_impact(source, dest, leave, singles)
    success = merge(source, dest, capability=capability, leave=leave, singles=singles)
    return TransferOutcome(
        success=success,
        destroyed=success and bool(destroyed),
        metadata_refreshed=success and not destroyed and bool(rewritten),
        rewritten=rewritten if success and not destroyed else frozenset(),
    )


def _singles_met(source: Path, dest: Path, leave: frozenset[Path]) -> Singles:
    """What the staged doubles of a show replace in its library folder (:mod:`personalscraper.dispatch.doubles`).

    Args:
        source: The staged show.
        dest: Its library folder.
        leave: What stays in the staging, by path below *source*.

    Returns:
        It.
    """
    from personalscraper.dispatch.doubles import singles_met  # noqa: PLC0415 — it reads this module

    return singles_met(source, dest, leave)


def _destroyed_payload(
    spec: DispatchSpec,
    source: Path,
    dest: Path,
    leave: frozenset[Path] = frozenset(),
    singles: Singles | None = None,
) -> tuple[Path, ...]:
    """Name the library paths filing ``source`` over ``dest`` deletes or replaces, where a seed may be owed.

    A replace (a movie) supersedes the whole folder in place: the folder is destroyed. A merge destroys
    only the episode videos it overwrites or purges (:func:`_merge_impact`, the same reading that decides
    the ``overwrite`` journal row): a season added beside the ones in place, or a sidecar rewritten,
    destroys nothing. A filing waits only for a torrent whose content is one of these (row 1013).

    Args:
        spec: The family being dispatched.
        source: Staging directory (the new version).
        dest: Existing on-disk directory.
        leave: What stays in the staging, by path below *source*.
        singles: What the staged doubles replace, as this filing decided it.

    Returns:
        The destroyed paths; empty when the filing deletes or replaces no library content under ``dest``.
    """
    if spec.existing_action == "replaced":
        return (dest,)
    return tuple(_merge_impact(source, dest, leave, singles)[0])


def _what_arrives(
    spec: DispatchSpec,
    source: Path,
    dest: Path | None,
    held: frozenset[EpisodeKey] = frozenset(),
    leave: frozenset[Path] = frozenset(),
) -> tuple[bool, tuple[EpisodeKey, ...]]:
    """Tell whether filing ``source`` over ``dest`` puts in the library media it did not hold (row 820), and which.

    A replace (a movie) puts back the film already filed: nothing arrives. A merge adds an episode
    when the staged show carries one its folder in the library does not; a merge of episodes already
    there (a re-dispatch, an upgrade) or of sidecars alone adds nothing. The episodes a later choice
    holds (``held``) are set aside before the merge and never filed by it: they are not counted.
    Read before the intent row and the transfer.

    Args:
        spec: The family being dispatched.
        source: Staging directory (the new version).
        dest: Existing on-disk directory; ``None`` when the library holds none, and every episode arrives.
        held: The staged episodes a later choice holds, which the merge leaves out (``kept_newer``).
        leave: What stays in the staging, by path below *source*.

    Returns:
        Whether the filing brings media the library did not hold, then its episodes, in order. True with no
        episode when a folder cannot be read or parsed: the reading never raises into the filing, and an
        arrival is not silenced on a guess.
    """
    if spec.existing_action == "replaced":
        return dest is None, ()
    from personalscraper.dispatch.specials import holds_copy, specials_beside  # noqa: PLC0415 — it imports this module

    try:
        staged = set(_episodes_of(source, leave)) - held
        if dest is None:
            return True, tuple(sorted(staged))
        # A special kept beside another of its number is another episode, though that number is in place.
        others = [one for one, _others in specials_beside(source, dest, leave) if not holds_copy(dest, one)]
        added = staged - set(_episodes_of(dest))
        added |= {key for one in others for key in _covered_episodes(one) or ()}
        return bool(added or others), tuple(sorted(added))
    except Exception as exc:
        # Any fault, not only an unreadable folder: the library folder may hold names nothing parses,
        # and this reading must never stand between the filing and its transfer.
        log.warning("dispatch.adds_media_unread", item=source.name, error=str(exc), error_type=type(exc).__name__)
        return True, ()


def _is_library_content(rel: Path) -> bool:
    """Return True when ``rel`` is collected media, not a derived asset.

    Library content is what the operator actually collected and cannot get back:
    the episode / movie videos. Everything the app can re-download or regenerate
    on its own — NFO, artwork, and the **trailers** under
    :data:`personalscraper.core.media_types.TV_TRAILER_SUBFOLDER` — is a derived
    asset. Trailers matter here because they ARE videos by extension: without
    this exclusion a re-downloaded trailer reads as a destroyed episode.

    Args:
        rel: The file path relative to its show/movie folder.

    Returns:
        True for a video that is not a trailer.
    """
    return is_video(str(rel))


def _merge_impact(
    source: Path, dest: Path, leave: frozenset[Path] = frozenset(), singles: Singles | None = None
) -> tuple[list[Path], frozenset[RewrittenKind]]:
    """Walk what merging ``source`` into ``dest`` touches: the library files it destroys, and the sidecars.

    Reuses the same ``_extract_season_episode`` key parser the purge step uses,
    so the two stay in lock-step, and :func:`_is_library_content` to decide what
    counts as collected media rather than a re-downloadable asset.

    Args:
        source: Staging show directory (the new version).
        dest: Existing on-disk show directory.
        leave: What stays in the staging, by path below *source*.
        singles: What the staged doubles replace, as this filing decided it; read here when ``None``.

    Returns:
        The on-disk library files the merge overwrites (same relative path) or purges (same
        ``(season, episode)`` under another name), each once, and what kinds of pre-existing sidecar are
        rewritten, a trailer included.
    """
    # Lazy-import mirrors purge_episode_conflicts (avoids a package-init cycle
    # between dispatcher and scraper).
    from personalscraper.scraper.episode_manager import (  # noqa: PLC0415
        _extract_season_episode,
        may_be_another_special,
    )

    if not dest.is_dir():
        return [], frozenset()

    destroyed: dict[Path, None] = {}
    rewritten: set[RewrittenKind] = set()
    for src_file in source.rglob("*"):
        if not src_file.is_file():
            continue
        rel = src_file.relative_to(source)
        if is_unplaced(rel, leave):
            continue
        source_is_content = _is_library_content(rel)
        # (1) Same relative path already on disk → rsync overwrites it. Only
        # library content is a destruction; rewriting a sidecar or a trailer is
        # a metadata refresh.
        if (dest / rel).exists():
            if source_is_content:
                destroyed[dest / rel] = None
            else:
                rewritten.add(rewritten_kind(rel))
        if not source_is_content:
            # Rule (2) is about episode identity — only episode videos carry it.
            # A renamed sidecar is swept along with the episode it belongs to.
            continue
        # (2) Same (season, episode) key under a different filename in the same
        # season subdir → the purge step destroys the on-disk episode.
        season, episode = _extract_season_episode(src_file.name)
        if season is None or episode is None:
            continue
        dest_season = dest / rel.parent
        if not dest_season.is_dir():
            continue
        for dest_file in dest_season.iterdir():
            if not dest_file.is_file() or not _is_library_content(dest_file.relative_to(dest)):
                continue
            d_season, d_episode = _extract_season_episode(dest_file.name)
            if (d_season, d_episode) == (season, episode) and not may_be_another_special(src_file.name, dest_file.name):
                destroyed[dest_file] = None
    singles = _singles_met(source, dest, leave) if singles is None else singles
    for single in singles.apart:
        destroyed.pop(single, None)
    destroyed.update(
        dict.fromkeys(f for f in sorted(singles.held) if singles.go(f) and _is_library_content(f.relative_to(dest)))
    )
    return list(destroyed), frozenset(rewritten)


#: What a filing held by a veto waits on, by what it would break: the log event, the words of the result's
#: reason, and its code. A torrent whose seeding state is not recorded is the folder's obligation unread.
_SEED_WAITS: dict[FilingBreak, tuple[str, str, StepReasonCode]] = {
    FilingBreak.OWED: (
        "dispatch.seed_owed_waits",
        "still seeds an owed torrent from its files",
        StepReasonCode.DISPATCH_SEED_OWED,
    ),
    FilingBreak.RULES_UNWRITTEN: (
        "dispatch.seed_rules_unwritten_waits",
        "seeds from its files a torrent whose tracker's rules are not written",
        StepReasonCode.DISPATCH_SEED_RULES_UNWRITTEN,
    ),
    FilingBreak.STATE_UNRECORDED: (
        "dispatch.seed_unknown_waits",
        "seeds from its files a torrent whose seeding state is not recorded",
        StepReasonCode.DISPATCH_SEED_OBLIGATIONS_UNKNOWN,
    ),
    FilingBreak.UNREADABLE: (
        "dispatch.seed_unknown_waits",
        "may still seed an owed torrent from its files, the download client could not be read",
        StepReasonCode.DISPATCH_SEED_CLIENT_UNREAD,
    ),
}

#: The actions of a dispatch that filed its medium, whose records a filing precedence is handed.
_FILED_ACTIONS = frozenset({"moved", "replaced", "merged"})

#: Where a show's episodes a later choice holds wait while the rest of it is merged: a hidden sibling of
#: the staged show (every step skips a dot folder), so the merge never sees them.
_KEPT_NEWER_PREFIX = ".kept-newer-"

#: The proof, at the root of an aside folder, that the merge its episodes were set aside for has not filed: written
#: before the first episode is set aside, gone with the aside once the show is filed. A merge cut in its commit is
#: brought to its end by its record before this proof is read. Only an aside carrying it is put back.
_NOT_MERGED_MARK = NOT_MERGED_MARK

#: The journal's detail for the removal of an aside folder once its show is filed, followed by the show's name.
_ASIDE_JOURNAL_DETAIL = "kept-newer aside removed after filing"

#: The journal's detail for the removal of an aside folder emptied back into its show, followed by the show's name.
_PUT_BACK_JOURNAL_DETAIL = "kept-newer aside removed once put back"

#: An ``SxxEyy`` marker with its chained episodes (``S01E01E02``) and an optional span suffix that follows
#: the last one at once: ``-Ezz`` (the scraper's ``S02E01-E151`` season-pack name) or ``-zz``
#: (``S09E23-24``). A spaced `` - `` separates the marker from the title, never a span. The season has one
#: or two digits, or four for a show its provider numbers by year (``S1946E14``), as verify accepts.
#: Each number has four digits at most and is read whole: the first three of ``E1015`` name another episode, whose
#: place in the library the file would take. A bare end that a ``p`` or an ``i`` follows is a resolution.
_COVERED_RE = re.compile(
    r"[Ss](\d{1,2}|\d{4})((?:[Ee]\d{1,4}(?!\d))+)(?:[-–](?:[Ee](\d{1,4})(?!\d)|(\d{1,4})(?![\dpiPI])))?"
)
_EPISODE_NUMBER_RE = re.compile(r"[Ee](\d{1,4})")

#: Another episode marker after the ones read, whatever joins them (``-S01E02``, ``.E02``, `` & E02``,
#: ``+E02``, ``,E02``, ``-1x02``): coverage the name holds but no parser here reads (v0's purge rule).
#: ``[Ee]\d+`` also finds a full ``SxxEyy``. An ``E`` that ends a word (a release group, ``-FLEE2``,
#: ``-ZONE7``) is no marker: a letter before it refuses it. The ``NxM`` arm starts at the head of its
#: number, so a search resumed inside one (``19|20x1080``) reads no tail of it.
# A letter-glued ``E`` with two digits or more (``S01E01andE02``) stays a marker: reading a double
# episode as its first half would let a merge send the second half to the backup. Only a single digit
# after a word (``-FLEE2``, ``-ZONE7``) is taken for a release group; a false unknown is the safe side.
_FURTHER_MARKER_RE = re.compile(r"(?<![A-Za-z])[Ee]\d+|[Ee]\d{2,}|(?<!\d)\d+x\d+")
#: The bare ``NxM`` marker the scraper's fallback reads (``1x04``), a frame size included: each match is
#: asked :func:`personalscraper.naming_patterns.is_frame_size` before it counts.
_BARE_MARKER_RE = re.compile(r"(?<!\d)\d+x\d+")


def _bare_marker(name: str) -> re.Match[str] | None:
    """The first bare ``NxM`` marker of a name, a resolution not counted.

    Args:
        name: The file's name.

    Returns:
        The marker's match (``1x04`` in ``Show [1920x1080] 1x04``), or ``None`` when the name holds none.
    """
    for marker in _BARE_MARKER_RE.finditer(name):
        if not is_frame_size(marker.group(0)):
            return marker
    return None


def _further_marker(name: str, start: int) -> bool:
    """Tell whether another episode marker follows *start* in *name*, a resolution not counted.

    Args:
        name: The file's name.
        start: Where the episodes already read end.

    Returns:
        True when a further marker is found; a resolution is skipped and the search goes on after it
        (``S01E04.1920x1080.E05`` still holds one).
    """
    position = start
    while (marker := _FURTHER_MARKER_RE.search(name, position)) is not None:
        if not is_frame_size(marker.group(0)):
            return True
        position = marker.end()
    return False


def _covered_episodes(name: str, *, marked_only: bool = False) -> tuple[EpisodeKey, ...] | None:
    """Every episode one file covers, read from its name.

    A single episode (``S01E04``, ``1x04``) covers one; a double (``S01E01E02``) both; a span
    (``S02E01-E151``, ``S09E23-24``) each episode of it. The first one is the key
    :func:`personalscraper.scraper.episode_manager._extract_season_episode` reads.

    Args:
        name: The file's name.
        marked_only: Read only the ``SxxExx`` marker, never the scraper's bare ``NxM`` fallback.

    Returns:
        The episodes, in order; empty when the name carries no episode; ``None`` when what it covers is
        unknown, and no step may take it as covered by the episodes read: only the spelled-out pattern
        reads it (« Saison 1 Episode 1 & Episode 2 », which names its first episode only), or a further
        episode marker follows the ones read (``S01E01 & E02``, ``S01E01.E02``, ``S01E01-S01E02``,
        ``1x01-1x02``), or the span is reversed or equal (``S01E10-05``), as v0's purge reads it. A
        resolution is no marker wherever it stands: after an ``SxxEyy`` (``S01E04.1920x1080``) it is no
        further one, and alone (``Show - 04 [1920x1080]``) the name carries no episode. With
        ``marked_only`` the answer is never ``None``.
    """
    from personalscraper.scraper.episode_manager import (  # noqa: PLC0415 — as the purge
        _SPELLED_SE_RE,
        _extract_season_episode,
    )

    match = _COVERED_RE.search(name)
    if match is None:
        if marked_only:
            return ()
        if _SPELLED_SE_RE.search(name) is not None:
            return None
        season, episode = _extract_season_episode(name)
        if season is None or episode is None:
            return ()
        bare = _bare_marker(name)
        if bare is not None and _further_marker(name, bare.end()):
            return None
        return ((season, episode),)
    if not marked_only and _further_marker(name, match.end()):
        return None
    season = int(match.group(1))
    numbers = [int(number) for number in _EPISODE_NUMBER_RE.findall(match.group(2))]
    last = numbers[-1]
    span_end = match.group(3) or match.group(4)
    if not marked_only and span_end is not None and int(span_end) <= last:
        # A reversed or equal span (``S01E10-05``, ``S01E05-E05``) is no span any parser reads: what the
        # file covers is unknown, as v0's purge reads it.
        return None
    if match.group(3) is not None and int(match.group(3)) > last:
        numbers += range(last + 1, int(match.group(3)) + 1)
    elif match.group(4) is not None and last < int(match.group(4)) <= last + MAX_BARE_SPAN:
        numbers += range(last + 1, int(match.group(4)) + 1)
    return tuple((season, episode) for episode in sorted(set(numbers)))


def _episode_files(
    show: Path, leave: frozenset[Path] = frozenset()
) -> Iterator[tuple[tuple[EpisodeKey, ...] | None, Path]]:
    """Walk a show's episode files, as the merge's conflict purge reads them.

    Only the files directly under a season folder carry an episode: the video and its sidecars
    (``.nfo``, ``-thumb.jpg``), which share its name and so its episodes.

    Args:
        show: The show's folder.
        leave: What of a staged show its filing leaves there, by path below it: not walked.

    Yields:
        Each episode file with every episode it covers, or ``None`` for a file whose name holds an episode
        but whose coverage is unknown: never « no episode », and never a reason to move it.
    """
    for season_dir in sorted(show.iterdir()):
        if not season_dir.is_dir():
            continue
        for file in sorted(season_dir.iterdir()):
            if not file.is_file() or is_unplaced(file.relative_to(show), leave):
                continue
            covered = _covered_episodes(file.name)
            if covered is None or covered:
                yield covered, file


def _first_episode(name: str) -> tuple[EpisodeKey, ...]:
    """The first episode a name of unknown coverage reads: what it is known to cover at least.

    Args:
        name: The file's name.

    Returns:
        That episode, or nothing when none reads.
    """
    from personalscraper.scraper.episode_manager import _extract_season_episode  # noqa: PLC0415 — as the purge

    marked = _covered_episodes(name, marked_only=True)
    if marked:
        return marked[:1]
    season, episode = _extract_season_episode(name)
    return () if season is None or episode is None else ((season, episode),)


def _episodes_of(show: Path, leave: frozenset[Path] = frozenset()) -> tuple[EpisodeKey, ...]:
    """The episodes a staged show carries: every one its episode videos cover.

    Args:
        show: The staged show's folder.
        leave: What its filing leaves in the staging, by path below it: not counted.

    Returns:
        Their keys, sorted.
    """
    return tuple(
        sorted(
            {
                key
                for covered, file in _episode_files(show, leave)
                if _is_library_content(file.relative_to(show))
                # A file of unknown coverage files its first episode at least.
                for key in (covered if covered is not None else _first_episode(file.name))
            }
        )
    )


def _aside_of(show: Path) -> Path:
    """The aside folder of a staged show.

    Args:
        show: The staged show's folder.

    Returns:
        Its hidden sibling.
    """
    return show.parent / f"{_KEPT_NEWER_PREFIX}{show.name}"


def _put_back(aside: Path, show: Path, journal: DestructionPort | None = None) -> None:
    """Move the episodes set aside back into the staged show, then remove the emptied aside folder.

    The aside may hold the only copy of an episode: an entry whose place in the show is taken stays
    in the aside, and a folder of the aside that cannot be listed counts as left, so the aside is then
    kept and reported. An emptied aside is removed with ``rmdir`` alone, journaled intent first, then
    its act or its failure (row 659).

    Args:
        aside: The aside folder.
        show: The staged show's folder.
        journal: The destructive journal, or ``None``.
    """
    entries, left = _transfer.list_tree_entries(aside)
    for entry in sorted(entries):
        target = show / entry.relative_to(aside)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() or target.is_symlink():
            left += 1
            continue
        entry.rename(target)
    if left:
        log.error("dispatch.kept_newer_aside_left", item=show.name, aside=str(aside), left=left)
        return
    detail = f"{_PUT_BACK_JOURNAL_DETAIL} {show.name}"
    if journal is not None:
        journal.record(op=OP_DELETE, path=aside, actor="dispatch", detail=f"{INTENT_PREFIX}{detail}")
    if not _transfer.remove_emptied_tree(aside):
        log.error("dispatch.kept_newer_aside_left", item=show.name, aside=str(aside), left=0)
        if journal is not None:
            journal.record(op=OP_DELETE, path=aside, actor="dispatch", detail=f"{FAILED_PREFIX}{detail}")
        return
    if journal is not None:
        journal.record(op=OP_DELETE, path=aside, actor="dispatch", detail=detail)


def _recover_aside(show: Path, journal: DestructionPort | None = None) -> None:
    """Put back an aside folder a stopped worker left, so the show is whole before anything reads it.

    Only an aside proven unmerged (:data:`_NOT_MERGED_MARK`) goes back: one whose merge may have filed holds
    copies a later choice superseded, and stays where it is (row 677).

    Args:
        show: The staged show's folder.
        journal: The destructive journal, or ``None``.
    """
    aside = _aside_of(show)
    mark = aside / _NOT_MERGED_MARK
    if mark.is_file() and show.is_dir():
        log.warning("dispatch.kept_newer_aside_recovered", item=show.name, aside=str(aside))
        # Removed first: a stop during the put-back leaves an aside without proof, which holds its show.
        mark.unlink()
        _put_back(aside, show, journal)


def _set_aside(show: Path, dest: Path, held: frozenset[EpisodeKey], leave: frozenset[Path] = frozenset()) -> Path:
    """Move the files covering an episode a later choice holds out of the staged show, before its merge.

    The aside is created with its :data:`_NOT_MERGED_MARK` before any file moves into it.

    Args:
        show: The staged show's folder, whole (:func:`_recover_aside` ran).
        dest: Its library folder: a special of which it holds no copy is never set aside.
        held: The episodes a later choice holds.
        leave: What the filing leaves in the staging, by path below *show*: never set aside, the aside goes.

    Returns:
        The aside folder, holding their files under their relative paths.
    """
    from personalscraper.dispatch.specials import goes_with, holds_copy, videos_of  # noqa: PLC0415 — idem

    files = list(_episode_files(show, leave))
    another = set()
    for covered, file in files:
        if covered is not None and covered[0][0] == 0:
            video = goes_with(file.name, videos_of(one for _, one in files if one.parent == file.parent))
            if video is None or not holds_copy(dest, video):
                another.add(file)
    aside = _aside_of(show)
    aside.mkdir()
    (aside / _NOT_MERGED_MARK).touch()
    for covered, file in files:
        if file in another:
            continue
        # A file of unknown coverage never goes aside: the aside is removed once the show is filed, and the
        # episodes the name holds beyond the ones read would go with it.
        if covered is not None and held.intersection(covered):
            target = aside / file.relative_to(show)
            target.parent.mkdir(parents=True, exist_ok=True)
            file.rename(target)
    return aside


def _superseded_reason(src: Path, winner: str) -> StepReason:
    """Give the code of a medium a later choice holds the place of.

    Args:
        src: The staged medium.
        winner: The release line in place.

    Returns:
        The reason.
    """
    return StepReason(StepReasonCode.DISPATCH_SUPERSEDED, {"name": src.name, "winner": winner})


def _disk_full_reason(src: Path, disk_id: str) -> StepReason:
    """Give the code of a destination disk without room.

    Args:
        src: The staged medium.
        disk_id: The disk.

    Returns:
        The reason.
    """
    return StepReason(StepReasonCode.DISPATCH_DISK_FULL, {"name": src.name, "disk": disk_id})


def _identity_conflict_reason(src: Path, dest: Path, spec: DispatchSpec, veto: str) -> StepReason:
    """Give the code of a §7 guard's veto.

    A veto that carries its own reason (a :class:`GuardVeto`: a merge landing, a folder that cannot be listed
    whole) says it; the ids are read only for the others.

    Args:
        src: The staged medium.
        dest: The folder in place.
        spec: Its family: a replace or a merge.
        veto: The guard's refusal.

    Returns:
        The reason naming the ids that differ when the two NFOs show them; when they show none, the
        identity was unproven (an NFO unreadable or without id, no provider in common) and the reason
        carries the ``cause`` when one can be told (a veto that is not about identity, a merge landing to check by
        hand, carries none).
    """
    if isinstance(veto, GuardVeto):
        return veto.step_reason
    replacing = spec.existing_action == "replaced"
    code = (
        StepReasonCode.DISPATCH_REPLACE_IDENTITY_CONFLICT
        if replacing
        else StepReasonCode.DISPATCH_MERGE_IDENTITY_CONFLICT
    )
    params: dict[str, ReasonParam] = {"name": src.name}
    media_type = "movie" if replacing else "tvshow"
    ids = conflicting_ids(media_type, src, dest)
    if ids is None:
        cause = unverified_cause(media_type, src, dest)
        if cause is not None:
            params["cause"] = cause.value
        return StepReason(StepReasonCode.DISPATCH_IDENTITY_UNVERIFIED, params)
    params["provider"], params["sourceId"], params["targetId"] = ids
    return StepReason(code, params)


def _is_another_medium(result: DispatchResult, src: Path, dest: Path, spec: DispatchSpec) -> bool:
    """Ask the family's identity guard whether the folder in place may be superseded, read as it stands now.

    Args:
        result: The dispatch's result, said skipped with its reason when it may not.
        src: The staged medium.
        dest: The folder in place.
        spec: The family.

    Returns:
        ``True`` when the filing must not go on.
    """
    conflict = spec.identity_guard(src, dest) if spec.identity_guard is not None else None
    if conflict is None:
        return False
    result.action = "skipped"
    result.reason = conflict
    result.step_reason = _identity_conflict_reason(src, dest, spec, conflict)
    return True


def _record_dispatch(
    dispatcher: Dispatcher, src: Path, dest: Path, leave: frozenset[Path], precedence: FilingPrecedencePort | None
) -> list[Event]:
    """Record what a filing owes to the torrents it files, before it moves anything.

    Args:
        dispatcher: The dispatcher.
        src: The staged medium.
        dest: Its folder in the library.
        leave: What the filing leaves in the staging, by path below *src*.
        precedence: The rule of the journey that files, which knows what each release brought, if any.

    Returns:
        The events to emit once it is filed.
    """
    if not leave:
        return dispatcher._recorder.record_dispatch(staging_source=src, dispatched_dest=dest)
    left = releases_left(src, {} if precedence is None else precedence.brought_by)
    return dispatcher._recorder.record_dispatch(staging_source=src, dispatched_dest=dest, left=left)


def _filed_as_new(dispatcher: Dispatcher, spec: DispatchSpec, leave: frozenset[Path] = frozenset()) -> DispatchSpec:
    """Give a family the transfer of a new medium: its folder in place was deleted while the dispatch waited for it.

    Args:
        dispatcher: The dispatcher, whose staged move files a new medium.
        spec: The family.
        leave: What the filing leaves in the staging, by path below the staged medium.

    Returns:
        The family, whose transfer destroys nothing and makes the category folder again when it went too.
    """

    def move(source: Path, dest: Path, capability: FilesystemCapability) -> TransferOutcome:
        """Move the staged medium as a new one.

        Args:
            source: The staged folder.
            dest: Its folder in the library, gone.
            capability: The destination volume's.

        Returns:
            Whether it landed; nothing is ever destroyed.
        """
        return TransferOutcome(
            success=dispatcher._move_new(source, dest, capability=capability, leave=leave), destroyed=False
        )

    return replace(spec, transfer_fn=move)


def _apply_precedence(
    result: DispatchResult,
    src: Path,
    dest: Path,
    spec: DispatchSpec,
    precedence: FilingPrecedencePort,
    leave: frozenset[Path] = frozenset(),
) -> frozenset[EpisodeKey] | None:
    """Ask the filing precedence what of the staged medium files over the copy in place (DESIGN § 2.8).

    A film a later choice holds is ``superseded`` by it. A show asks for every episode each of its
    videos covers: a video covering one a later choice holds is left whole, so ``kept_newer`` names
    every episode such a video covers and ``episodes_filed`` the episodes of the others. When it
    would file none, it is ``superseded`` by the first held episode's release.

    A later choice holds a NUMBER: for a special, that is no proof it is this one. One of which the library holds no
    copy (:func:`~personalscraper.dispatch.specials.holds_copy`) is filed, or its only copy would go with the staging.

    Args:
        result: The result, filled with what the precedence says.
        src: The staged medium.
        dest: Its folder in the library.
        spec: Its family.
        precedence: The rule bound to the release being filed.
        leave: What the filing leaves in the staging, by path below *src*: not asked.

    Returns:
        The episodes a later choice holds (possibly none); ``None`` when the medium is superseded.
    """
    if spec.media_type == "movie":
        winner = precedence.held_by(None, None)
        if winner is None:
            return frozenset()
        result.action = "superseded"
        result.winner = winner
        result.reason = f"Superseded by {winner}"
        result.step_reason = _superseded_reason(src, winner)
        return None
    files = [
        (covered, file) for covered, file in _episode_files(src, leave) if _is_library_content(file.relative_to(src))
    ]
    from personalscraper.dispatch.specials import holds_copy  # noqa: PLC0415 — it imports this module

    videos = [covered for covered, _ in files if covered is not None]
    # A video of unknown coverage is filed by its first episode, never left, and keeps the show filed.
    unknown = sorted({key for covered, file in files if covered is None for key in _first_episode(file.name)})
    episodes = sorted({key for covered in videos for key in covered})
    # File by file: two specials of one number may be staged, one a copy of the library's and the other not.
    ours: list[tuple[EpisodeKey, ...]] = []
    others: list[tuple[EpisodeKey, ...]] = []
    for covered, file in files:
        if covered:
            (ours if covered[0][0] != 0 or holds_copy(dest, file.name) else others).append(covered)
    asked = sorted({key for covered in ours for key in covered})
    holders = {key: winner for key in asked if (winner := precedence.held_by(*key)) is not None}
    left = {key for covered in ours if holders.keys() & set(covered) for key in covered}
    filed = {key for key in episodes if key not in left} | {key for covered in others for key in covered}
    result.kept_newer = tuple(sorted(left))
    result.episodes_filed = tuple(sorted(filed | set(unknown)))
    if holders and not result.episodes_filed and not any(covered is None for covered, _ in files):
        result.action = "superseded"
        result.winner = holders[min(holders)]
        result.reason = f"Superseded by {result.winner}"
        result.step_reason = _superseded_reason(src, result.winner)
        return None
    return frozenset(holders)


def _merge_beside(
    spec: DispatchSpec,
    src: Path,
    dest: Path,
    cap: FilesystemCapability,
    aside: Path,
    journal: DestructionPort | None = None,
) -> TransferOutcome:
    """Run the family's transfer while the held episodes wait aside, then settle the aside.

    Filed, the aside goes with the staged show (:func:`_drop_aside`). Not filed (the transfer returned a failure, the
    library as it was), the episodes go back into the show. A transfer that raised, or that its disk left among its
    renames, leaves the aside: the record of its commit says whether it filed, and the next pass removes the aside or
    puts it back (:func:`_recover_aside`).

    Args:
        spec: The family.
        src: The staged show, its held episodes set aside.
        dest: The copy in place.
        cap: The destination disk's capability.
        aside: The aside folder.
        journal: The destructive journal, or ``None``.

    Returns:
        The transfer's outcome.

    Raises:
        BaseException: Whatever the transfer raised, noted with the aside left in place.
    """
    current_filing().say(aside=str(aside))
    try:
        outcome = spec.transfer_fn(src, dest, cap)
    except BaseException as transfer_error:
        transfer_error.add_note(f"the episodes set aside in {aside} were left there: the merge may have filed")
        raise
    if not outcome.success and current_filing().waits:
        return outcome  # its renames could not be undone: its record says which way the episodes set aside go
    if not outcome.success:
        with suppress(OSError):
            # As in the recovery: a stop during the put-back leaves an aside without proof, which holds its show.
            (aside / _NOT_MERGED_MARK).unlink()
        _put_back(aside, src, journal)
        return outcome
    _drop_aside(aside, src, journal)
    return outcome


def _drop_aside(aside: Path, src: Path, journal: DestructionPort | None) -> None:
    """Remove the episodes a later choice holds, once the rest of their show is filed.

    The aside holds the only copy of them: its removal is journaled, an intent row before and its closing row after
    (row 645). One that fails is logged with the folder, never raised: the medium is filed.

    Args:
        aside: The aside folder.
        src: The staged show.
        journal: The destructive journal, or ``None``.
    """
    with suppress(OSError):
        # First: an aside the disk refuses to remove is never taken for one to put back.
        (aside / _NOT_MERGED_MARK).unlink()
    detail = f"{_ASIDE_JOURNAL_DETAIL} {src.name}"
    if journal is not None:
        journal.record(op=OP_DELETE, path=aside, actor="dispatch", detail=f"{INTENT_PREFIX}{detail}")
    try:
        _transfer.force_rmtree(aside)
    except OSError:
        log.error("dispatch.kept_newer_aside_left", item=src.name, aside=str(aside), exc_info=True)
        if journal is not None:
            journal.record(op=OP_DELETE, path=aside, actor="dispatch", detail=f"{FAILED_PREFIX}{detail}")
        return
    if journal is not None:
        journal.record(op=OP_DELETE, path=aside, actor="dispatch", detail=detail)


def _superseded_without_room(
    result: DispatchResult,
    src: Path,
    dest: Path,
    spec: DispatchSpec,
    precedence: FilingPrecedencePort | None,
    leave: frozenset[Path] = frozenset(),
) -> bool:
    """Tell whether a medium skipped for lack of room is in fact wholly superseded (DESIGN § 2.8).

    A superseded medium files nothing, so the room it lacks does not refuse it. Asked only where the
    room is short, so every other refusal keeps its order; a medium only partly held stays skipped,
    the result cleared of what the precedence said of its episodes.

    Args:
        result: The result, filled as superseded when it is.
        src: The staged medium.
        dest: Its folder in the library.
        spec: Its family.
        precedence: The rule bound to the release being filed; ``None`` for the batch.
        leave: What the filing leaves in the staging, by path below *src*.

    Returns:
        ``True`` when the medium is superseded.
    """
    if precedence is None:
        return False
    if _apply_precedence(result, src, dest, spec, precedence, leave) is None:
        return True
    result.episodes_filed = ()
    result.kept_newer = ()
    return False


def _lacks_room(result: DispatchResult, item_size_gb: float, needed_gb: float, disk_id: str | None) -> None:
    """Name, on a result skipped for lack of room, the item's size and the room it needed.

    The batch reads only the skip's reason; a tunnel blocks ``library_full`` on these (K4b P9).

    Args:
        result: The skipped result.
        item_size_gb: The item's size.
        needed_gb: The free space the filing needed.
        disk_id: The one disk that must have it (a supersede's); ``None`` for any disk of the category.
    """
    result.item_size_gb = item_size_gb
    result.needed_gb = needed_gb
    result.needed_disk = disk_id


def _free_space_gb_now(dispatcher: Dispatcher, disk_id: str) -> float:
    """Read one disk's free space again, as the template's gate reads it.

    Args:
        dispatcher: The dispatcher whose configured disks are read.
        disk_id: The disk.

    Returns:
        Its free space in GB; ``0.0`` when it is unmounted or not configured.
    """
    for disk_config in dispatcher._disk_configs:
        if disk_config.id == disk_id:
            status = get_disk_status(disk_config)
            return status.free_space_gb if status.is_mounted else 0.0
    return 0.0


def _copied_gb(spec: DispatchSpec, dest: Path) -> float:
    """What an interrupted attempt already copied of a medium onto the disk that holds it, waiting in its stage.

    Args:
        spec: The family, which supersedes the folder in place.
        dest: The library folder.

    Returns:
        Its size in GB; ``0.0`` without a stage.
    """
    stage = replace_tmp_dirs(dest)[0] if spec.existing_action == "replaced" else merge_tmp_dir(dest)
    return _transfer.dir_size_gb(stage) if stage.is_dir() else 0.0


def _hold_destination(
    dispatcher: Dispatcher,
    disk_id: str,
    dest: Path,
    item_size_gb: float,
    hold_disk: Callable[[str, Callable[[], None]], None] | None,
    hold_folder: Callable[[Path], None] | None,
) -> None:
    """Take the destination's locks, saying where the item goes to whoever follows its filing.

    Said by what finds the disk's lock held or free: a lock probed beforehand may be taken in between, and the
    item that waits would then read as one that copies.

    Args:
        dispatcher: The dispatcher.
        disk_id: The destination disk's id.
        dest: The destination folder.
        item_size_gb: The item's size.
        hold_disk: Takes the disk's lock, calling what it is given if it has to wait; ``None`` for a filing
            that takes none.
        hold_folder: Takes the folder's lock, inside the disk's; ``None`` for a filing that takes none.

    Raises:
        FilingStopped: A stop was asked while a lock was waited for: nothing was written.
    """
    from personalscraper.dispatch._movie import _disk_root_for  # noqa: PLC0415 — idem _dispatch_item_holding

    root = _disk_root_for(dispatcher, disk_id)
    folder = str(dest.relative_to(root)) if dest.is_relative_to(root) else dest.name
    total = round(item_size_gb * 1024**3)
    if hold_disk is not None:
        hold_disk(disk_id, lambda: announce_destination(disk_id, folder, total=total, waits=True))
        # The wait may last as long as another medium's copy: what was asked meanwhile keeps this one unfiled.
        stop_if_asked()
    announce_destination(disk_id, folder, total=total, waits=False)
    if hold_folder is not None:
        hold_folder(dest)
        stop_if_asked()


def _dispatch_item(
    dispatcher: Dispatcher,
    src: Path,
    category_id: str,
    spec: DispatchSpec,
    *,
    disk_lock: bool = False,
    precedence: FilingPrecedencePort | None = None,
) -> DispatchResult:
    """Dispatch one media item via the shared template, specialised by ``spec``.

    Shared scaffold for both families: resolve an existing on-disk copy
    (index + filesystem, year/external-id aware), and either supersede it in
    place (``spec.transfer_fn``, gated by free space, per-disk illegal-name
    capability, the optional §7 identity guard, and the §7.3 seed-obligation
    permit consult) or move new media to the most-free eligible disk. On a
    genuine destruction (``TransferOutcome.destroyed``) the template appends
    exactly one destructive-journal row (**F1**); an add-only merge journals
    nothing. Index write-through, best-effort outbox publish, and the
    ``ItemDispatched`` emit close the flow.

    Args:
        dispatcher: Dispatcher providing config, index, disks, permit/recorder,
            and the event bus.
        src: Source (staging) media directory to dispatch.
        category_id: Category ID from the classifier (e.g. ``"movies"``).
        spec: Per-family :class:`DispatchSpec` selecting replace vs merge.
        disk_lock: Hold the destination disk's :func:`~personalscraper.lock.dispatch_disk_lock`
            from the moment the disk is known (past the dry-run preview) until the item's
            index write, outbox publish and emit are done — and, with a precedence, until the
            filing is recorded (:meth:`FilingPrecedencePort.filed`), and, inside it, the lock of the
            destination folder (:func:`~personalscraper.lock.library_folder_lock`), taken before the
            copy and held as long. A tunnel worker hands it, since several file at once; the
            batch never does — it runs alone, in a pipeline-lane request, and its path stays as it was.
        precedence: The last chosen wins (K4b DESIGN § 2.8), bound to the release being filed — a
            tunnel's dispatch. Over a copy in place, a film a later choice holds is not filed
            (``superseded``, its ``winner`` named) and a show leaves the episodes a later choice
            holds where they are (``kept_newer``), filing the rest (``episodes_filed``). ``None`` — the
            batch's — files as it always did.

    Returns:
        A :class:`DispatchResult` describing the operation.
    """
    with ExitStack() as held:
        # The guard, the seeding, the journal and the removal go by the same lengths.
        held.enter_context(each_length_read_once())
        hold_disk: Callable[[str, Callable[[], None]], None] | None = None
        hold_folder: Callable[[Path], None] | None = None
        if disk_lock:
            data_dir = dispatcher.config.paths.data_dir

            def hold_disk(disk_id: str, on_wait: Callable[[], None]) -> None:
                held.enter_context(dispatch_disk_lock(disk_id, data_dir, on_wait=on_wait))

            def hold_folder(folder: Path) -> None:
                # Waits as long as its holder lasts: a deletion lasts seconds plus Plex's bound.
                held.enter_context(library_folder_lock(folder, data_dir, timeout=math.inf))
                log.info("dispatch.library_folder_locked", folder=str(folder))

        # The commit's record outlives a cut, and goes once the journey knows its medium filed: a preview writes none.
        filing = held.enter_context(following_commit(None if dispatcher.dry_run else dispatcher.config.paths.data_dir))
        with following_item(src.name, dispatcher._event_bus) as keep_report:
            try:
                cut = filing.taken_up(src, precedence)
            except CutFilingWaits as waits:
                if filing.journey is not None:
                    raise  # its kernel has it wait
                return _cut_filing_waits(dispatcher, src, waits)
            if cut is not None:
                result = _finish_cut_filing(dispatcher, src, spec, cut, hold_disk, hold_folder, precedence)
                if result.action not in _FILED_ACTIONS:
                    filing.forget()
            else:
                result = _dispatch_item_holding(dispatcher, src, category_id, spec, hold_disk, precedence, hold_folder)
            if result.action in _FILED_ACTIONS:
                keep_report()
        if not dispatcher.dry_run and result.action in _FILED_ACTIONS:
            if precedence is not None:
                # Recorded before the disk lock is released: a later dispatch of the same medium
                # waiting on it asks the precedence once this filing's record is in place.
                precedence.filed(result)
            # Moved and recorded: from here the medium is never filed again from the staging.
            filing.ending()
            try:
                if result.destination is not None:
                    announce_filing_complete(result.destination)
            finally:
                # A stop held since the commit is raised here, the folder being saved.
                filing.known()
        return result


def _finish_cut_filing(
    dispatcher: Dispatcher,
    src: Path,
    spec: DispatchSpec,
    cut: Commit,
    hold_disk: Callable[[str, Callable[[], None]], None] | None,
    hold_folder: Callable[[Path], None] | None,
    precedence: FilingPrecedencePort | None,
) -> DispatchResult:
    """Say filed, once, a medium whose dispatch was cut after its commit: nothing is copied again.

    The cut may have come at any point between the commit's first rename and the save of the journey: what is left of
    the staged medium goes, the journal's open row is closed, the index and the bus are told as they would have been,
    under the correlation id of the dispatch that was cut, so that a notice already sent is not sent again.

    Args:
        dispatcher: The dispatcher.
        src: The staged medium.
        spec: Its family.
        cut: Its commit, settled.
        hold_disk: Takes the disk's lock, or ``None``.
        hold_folder: Takes the folder's lock, or ``None``.
        precedence: The last chosen wins, bound to the release being filed; ``None`` for the batch.

    Returns:
        The result the dispatch would have given; ``superseded`` when a later choice has taken its whole place since.

    Raises:
        CutFilingWaits: The library's folder changed while its lock was waited for: nothing was said nor removed.
    """
    facts = cut.facts
    result = DispatchResult(
        source=src,
        destination=cut.dest,
        disk=facts["disk"],
        action=facts["action"],
        episodes_filed=tuple((season, episode) for season, episode in facts["episodes_filed"]),
        kept_newer=tuple((season, episode) for season, episode in facts["kept_newer"]),
        specials_kept=tuple((file, tuple(others)) for file, others in facts["specials_kept"]),
    )
    _hold_destination(dispatcher, facts["disk"], cut.dest, 0.0, hold_disk, hold_folder)
    # Read again now that nobody else may touch it: what follows removes the staged copy.
    try:
        if not is_filed(cut, precedence):
            raise CutFilingWaits(cut.dest)
    except OSError as exc:
        raise CutFilingWaits(cut.dest) from exc
    if precedence is not None and _left_to_later_choices(result, src, spec, precedence):
        log.info("dispatch.superseded", item=src.name, winner=result.winner, destination=str(cut.dest))
        return result
    log.warning("dispatch.cut_filing_taken_up", item=src.name, destination=str(cut.dest), action=result.action)
    announce_filing_begins(facts["disk"], cut.dest)
    announce_filed()
    remove_origin(cut)
    journal = dispatcher._destruction
    if (aside := facts.get("aside")) is not None and Path(aside).exists():
        _drop_aside(Path(aside), src, journal)
    # A commit cut before its end never wrote its row: what the medium replaced is written as it would have been.
    outcome = TransferOutcome(
        success=True,
        destroyed=facts["supersedes"],
        metadata_refreshed=cut.kind == "merge" and not facts["supersedes"] and bool(cut.olds),
        rewritten=frozenset(rewritten_kind(Path(rel)) for rel in cut.olds if not is_video(rel)),
    )
    _journal_outcome(journal, spec, src, cut.dest, outcome, supersedes=facts["supersedes"])
    arriving = tuple(one for one in map(tuple, facts["arriving"]) if one not in result.kept_newer)
    _tell_filed(
        dispatcher,
        spec,
        result,
        src,
        facts["category"],
        facts["adds_media"],
        arriving,
        correlation_id=cut.correlation_id,
    )
    return result


def _left_to_later_choices(
    result: DispatchResult, src: Path, spec: DispatchSpec, precedence: FilingPrecedencePort
) -> bool:
    """Take out of a cut filing's result what a release chosen later has filed since: its record stays the one in place.

    Args:
        result: The result, as the dispatch that was cut would have given it.
        src: The staged medium.
        spec: Its family.
        precedence: The last chosen wins, bound to its release.

    Returns:
        Whether nothing is left of it: the result is then ``superseded``.
    """
    if spec.media_type == "movie":
        winner = precedence.held_by(None, None)
    else:
        holders = {one: name for one in result.episodes_filed if (name := precedence.held_by(*one)) is not None}
        result.kept_newer = tuple(sorted({*result.kept_newer, *holders}))
        result.episodes_filed = tuple(one for one in result.episodes_filed if one not in holders)
        winner = None if result.episodes_filed else next(iter(holders.values()), None)
    if winner is None:
        return False
    result.action, result.winner, result.reason = "superseded", winner, f"Superseded by {winner}"
    result.step_reason = _superseded_reason(src, winner)
    return True


def _cut_filing_waits(dispatcher: Dispatcher, src: Path, waits: CutFilingWaits) -> DispatchResult:
    """The result of the batch for a medium whose cut filing cannot be read yet: skipped, tried again by the next run.

    Args:
        dispatcher: The dispatcher.
        src: The staged medium.
        waits: What it waits for.

    Returns:
        It.
    """
    disk = next((one.id for one in dispatcher._disk_configs if waits.folder.is_relative_to(one.path)), "?")
    log.warning("dispatch.cut_filing_waits", item=src.name, error=str(waits))
    return DispatchResult(
        source=src,
        destination=waits.folder,
        action="skipped",
        reason=str(waits),
        step_reason=StepReason(StepReasonCode.DISPATCH_EXISTING_COPY_UNKNOWN, {"name": src.name, "disk": disk}),
    )


def _journal_outcome(
    journal: DestructionPort | None,
    spec: DispatchSpec,
    src: Path,
    dest: Path,
    outcome: TransferOutcome,
    *,
    supersedes: bool,
) -> None:
    """Journal what a supersede did, and close the intent row written before it.

    A genuine destruction (F1) records the family's destructive op; a merge that only rewrote regenerated metadata
    sidecars records the NON-destructive ``metadata-refresh`` kind instead, so ``overwrite`` keeps meaning « library
    content was lost ». An add-only merge touched nothing pre-existing and journals nothing. Best-effort (never breaks
    the dispatch); the journal is the environment's ``app.db``.

    Args:
        journal: The destructive journal, or ``None``.
        spec: The family.
        src: The staged medium.
        dest: Its library folder.
        outcome: What the transfer did.
        supersedes: Whether an intent row was written.
    """
    if journal is None:
        return
    if outcome.success and outcome.destroyed:
        journal.record(op=spec.journal_op, path=dest, actor="dispatch", detail=spec.journal_detail(src))
    elif outcome.success and outcome.metadata_refreshed and spec.metadata_journal_detail is not None:
        journal.record(
            op=OP_METADATA_REFRESH,
            path=dest,
            actor="dispatch",
            detail=with_rewritten(spec.metadata_journal_detail(src), outcome.rewritten),
        )
    # Close an intent no destruction closed: the act failed, or overwrote nothing once done.
    if supersedes and not outcome.destroyed:
        closing = NOTHING_DESTROYED_PREFIX if outcome.success else FAILED_PREFIX
        journal.record(op=spec.journal_op, path=dest, actor="dispatch", detail=f"{closing}{spec.journal_detail(src)}")


def _category_held(dispatcher: Dispatcher, dest: Path, category_id: str) -> str:
    """The category a medium already in the library is filed in, told by the folder that holds it.

    Args:
        dispatcher: Dispatcher providing the config, which names each category's folder.
        dest: The medium's library folder.
        category_id: The category the medium takes today, kept when its folder is the one, or when no category's is.

    Returns:
        The id of the category whose folder holds *dest*.
    """
    held = unicodedata.normalize("NFC", dest.parent.name).casefold()
    config = dispatcher.config
    for one in (category_id, *sorted(config.all_category_ids)):
        if unicodedata.normalize("NFC", config.category(one).folder_name).casefold() == held:
            if one != category_id:
                log.info("dispatch.category_held", item=dest.name, held=one, today=category_id)
            return one
    return category_id


def _specials_unparted(
    dispatcher: Dispatcher, result: DispatchResult, src: Path, dest: Path, spec: DispatchSpec, leave: frozenset[Path]
) -> bool:
    """Part the staged specials and bonuses from others in place that bear their name; a failure holds the show, said.

    Args:
        dispatcher: The dispatcher; a dry run renames nothing.
        result: Given why the show is not filed.
        src: The staged show.
        dest: Its library folder.
        spec: The family being dispatched; a film has no special.
        leave: What stays in the staging, by path below *src*.

    Returns:
        Whether it could not be done: filing the show might replace another special.
    """
    if spec.media_type == "movie" or dispatcher.dry_run:
        return False
    from personalscraper.dispatch.bonuses import part_bonuses  # noqa: PLC0415 — only a merge meets others
    from personalscraper.dispatch.specials import SpecialNotRenamed, part_doubtful_specials  # noqa: PLC0415 — it imports this module

    try:
        part_bonuses(src, dest, leave)
        part_doubtful_specials(src, dest, leave, PATTERNS)
    except SpecialNotRenamed as exc:
        log.warning("dispatch.special_not_renamed", item=src.name, error=str(exc))
        result.action = "skipped"
        result.reason = f"Not filed: {exc.file} could not take a name of its own ({exc.cause})"
        result.step_reason = StepReason(
            StepReasonCode.DISPATCH_SPECIAL_NOT_RENAMED, {"name": src.name, "file": exc.file}
        )
        return True
    except OSError as exc:
        log.warning("dispatch.specials_not_parted", item=src.name, error=str(exc))
        result.action = "skipped"
        result.reason = f"Not filed: specials or bonuses of {src.name} could not be told from those in place ({exc})"
        result.step_reason = StepReason(
            StepReasonCode.DISPATCH_FOLDER_UNLISTED, {"name": src.name, "path": str(exc.filename or src)}
        )
        return True
    return False


def _dispatch_item_holding(
    dispatcher: Dispatcher,
    src: Path,
    category_id: str,
    spec: DispatchSpec,
    hold_disk: Callable[[str, Callable[[], None]], None] | None,
    precedence: FilingPrecedencePort | None = None,
    hold_folder: Callable[[Path], None] | None = None,
) -> DispatchResult:
    """Run the :func:`_dispatch_item` template, taking the disk lock through *hold_disk*.

    Args:
        dispatcher: Dispatcher providing config, index, disks, permit/recorder,
            and the event bus.
        src: Source (staging) media directory to dispatch.
        category_id: Category ID from the classifier (e.g. ``"movies"``).
        spec: Per-family :class:`DispatchSpec` selecting replace vs merge.
        hold_disk: Called once with the destination disk's id, and what to call if it has to wait,
            before anything on it is written, its lock then held by the caller until this returns; ``None``
            takes no lock.
        precedence: The filing precedence bound to the release being filed; ``None`` files as
            the batch always did.
        hold_folder: Called once with the destination folder, right after *hold_disk* and before
            anything is read again under the lock or written, its lock then held by the caller
            until this returns; ``None`` takes no folder lock.

    Returns:
        A :class:`DispatchResult` describing the operation.
    """
    # Lazy-import the two shared helpers that live in ``_movie`` so this module
    # stays free of a module-scope ``_movie`` import (which would cycle once
    # ``_movie`` is rewired onto this template in P2.3).
    from personalscraper.dispatch._movie import (  # noqa: PLC0415
        _disk_root_for,
        _is_skipped_for_illegal_names,
    )
    from personalscraper.dispatch.specials import specials_beside  # noqa: PLC0415 — it imports this module

    result = DispatchResult(source=src)
    # A medium moved new adds itself; a supersede says below what it adds (row 820).
    adds_media = True
    arriving: tuple[EpisodeKey, ...] = ()

    if spec.media_type != "movie" and not dispatcher.dry_run:
        # Episodes set aside for a merge that never began go back first, whatever this dispatch then does.
        _recover_aside(src, dispatcher._destruction)
    aside = _aside_of(src)
    if aside.exists():
        # What a put-back left may be the only copy of an episode, and an aside not proven unmerged may hold
        # copies a filed merge superseded: merging the show would set aside over it, put it back over a later
        # choice, remove it with the aside or hide it for good once the show is gone (row 677).
        result.action = "skipped"
        result.reason = f"Not filed: the folder {aside.name} an earlier pass set aside is still there"
        result.step_reason = StepReason(StepReasonCode.DISPATCH_ASIDE_LEFT, {"name": src.name, "aside": aside.name})
        return result

    # The episodes the scrape did not place stay in the staging, each with its journey: read once, before anything
    # moves, so that every step below files and removes the same files.
    leave: frozenset[Path] = frozenset()
    if spec.media_type != "movie":
        try:
            leave = unplaced_entries(src)
        except OSError as exc:
            result.action = "skipped"
            result.reason = f"Not filed: {src} cannot be listed whole, what it holds is unknown ({exc})"
            result.step_reason = StepReason(
                StepReasonCode.DISPATCH_FOLDER_UNLISTED, {"name": src.name, "path": str(src)}
            )
            return result
    if leave:
        log.warning("dispatch.unplaced_left", item=src.name, left=sorted(map(str, leave)))
        if spec.transfer_fn is merge_transfer:
            spec = replace(spec, transfer_fn=partial(merge_transfer, leave=leave))

    # Disk statuses keyed by disk ID for the resolver / free-space gate.
    disk_statuses = [get_disk_status(c) for c in dispatcher._disk_configs]
    free_space_by_id = {s.config.id: s.free_space_gb if s.is_mounted else 0.0 for s in disk_statuses}
    item_size_gb = _transfer.dir_size_gb(src, leave)
    if spec.media_type == "movie" and not dispatcher.dry_run:
        # A film a cut replacement parked is in no index and under no category: it would be filed again as a new one.
        held = held_by_commits(dispatcher.config.paths.data_dir)
        for status in disk_statuses:
            if status.is_mounted:
                give_back_parked(status.config.path, held, name=src.name, destruction=dispatcher._destruction)

    # Existing-copy detection, validated against the filesystem (index can drift
    # when folders are moved manually; the resolver is year/external-id aware so
    # remakes/revivals do not collide — do not regress the dispatch_path fix).
    try:
        existing = dispatcher._resolve_existing_on_filesystem(src.name, spec.media_type, media_dir=src)
    except ExistingCopyUnknown as exc:
        # A disk that cannot be read may hold the medium: filing it as new would put a
        # second copy on another disk. The medium waits, staged, for the disk to be read.
        disks = ", ".join(exc.disks)
        result.action = "skipped"
        result.reason = f"Not filed: disk {disks} could not be read, an existing copy may live there"
        result.step_reason = StepReason(
            StepReasonCode.DISPATCH_EXISTING_COPY_UNKNOWN, {"name": src.name, "disk": disks}
        )
        return result

    # Family verb for the skip / dry-run reason strings (derived, not stored).
    verb = "replace" if spec.existing_action == "replaced" else "merge"

    if existing:
        dest = Path(existing.path)
        # A medium held joins its folder, whatever category it would take today: it is recorded where it is.
        category_id = _category_held(dispatcher, dest, category_id)
        result.disk = existing.disk
        result.destination = dest
        if _refused_by_sandbox_guard(dispatcher, result, dest):
            return result

        # Free-space gate for the in-place supersede.
        threshold = max(
            dispatcher.config.thresholds.min_free_space_disk_gb,
            item_size_gb * 1.5,
        )
        # What an interrupted attempt copied already is room this one has: it goes on from there.
        copied_gb = _copied_gb(spec, dest)
        disk_free = free_space_by_id.get(existing.disk, 0.0) + copied_gb
        if disk_free < threshold:
            # A medium a later choice wholly supersedes files nothing, so it needs no room.
            if _specials_unparted(dispatcher, result, src, dest, spec, leave):
                return result
            if _superseded_without_room(result, src, dest, spec, precedence, leave):
                log.info("dispatch.superseded", item=src.name, winner=result.winner, destination=str(dest))
                return result
            result.action = "skipped"
            result.reason = f"Disk {existing.disk} full, cannot {verb}"
            result.step_reason = _disk_full_reason(src, existing.disk)
            _lacks_room(result, item_size_gb, threshold, existing.disk)
            return result

        # Resolve the destination disk capability, then gate illegal filenames
        # against THAT capability (None on POSIX → no restriction). Resolved
        # before the dry-run branch so dry-run is a faithful preview.
        cap = dispatcher._disk_capabilities.get(existing.disk, NTFS_MACFUSE)
        if _is_skipped_for_illegal_names(result, src, cap):
            return result

        # §7 identity guard — a supersede destroys the on-disk target, so verify
        # by provider-ID that it is the SAME media before touching it. Movie
        # replace and TV merge each wire a guard; a family with ``None`` skips
        # the check. Checked before the dry-run branch so the preview reports
        # the block too.
        if _is_another_medium(result, src, dest, spec):
            return result

        # Before anything asks which special is a copy: the precedence, what is destroyed, the merge.
        if _specials_unparted(dispatcher, result, src, dest, spec, leave):
            return result

        # The last chosen wins (K4b DESIGN § 2.8): only a tunnel's dispatch hands a precedence. Asked
        # before the dry-run branch so the preview says what the filing would leave.
        kept_newer: frozenset[EpisodeKey] = frozenset()
        if precedence is not None:
            to_leave = _apply_precedence(result, src, dest, spec, precedence, leave)
            if to_leave is None:
                log.info("dispatch.superseded", item=src.name, winner=result.winner, destination=str(dest))
                return result
            kept_newer = to_leave

        if dispatcher.dry_run:
            result.action = spec.existing_action
            result.reason = f"[DRY RUN] Would {verb} on {existing.disk}"
            return result

        gone = False
        _hold_destination(dispatcher, existing.disk, dest, item_size_gb, hold_disk, hold_folder)
        if hold_disk is not None:
            # The wait for the locks is not bounded. A deletion may have held the folder: gone, it is no other medium
            # and nothing is superseded, the staged medium is filed as a new one. Still there, its NFO may have been
            # corrected meanwhile: the folder about to be superseded is asked what it is again.
            gone = listed_absent(dest, _disk_root_for(dispatcher, existing.disk))
            if gone:
                log.info("dispatch.folder_gone_while_waiting", item=src.name, destination=str(dest))
                spec = _filed_as_new(dispatcher, spec, leave)
            elif _is_another_medium(result, src, dest, spec):
                return result
            # Another special of that title may have been filed meanwhile.
            elif _specials_unparted(dispatcher, result, src, dest, spec, leave):
                return result
            if precedence is not None:
                # A later choice of the same medium may have filed while this one waited: ask again
                # under the lock, which every tunnel's filing onto this disk holds. Asked before the
                # room, which a superseded medium does not need.
                to_leave = _apply_precedence(result, src, dest, spec, precedence, leave)
                if to_leave is None:
                    log.info("dispatch.superseded", item=src.name, winner=result.winner, destination=str(dest))
                    return result
                kept_newer = to_leave
            # Another tunnel may have filed onto the disk while this one waited for its lock.
            if _free_space_gb_now(dispatcher, existing.disk) + copied_gb < threshold:
                result.action = "skipped"
                result.reason = f"Disk {existing.disk} full, cannot {verb}"
                result.step_reason = _disk_full_reason(src, existing.disk)
                _lacks_room(result, item_size_gb, threshold, existing.disk)
                return result

        # Three-state seedtime-aware policy (DESIGN §7.3): the supersede deletes
        # OLD on-disk content. A live seed obligation on it unmet (a VETO) is one of two
        # cases. The torrent seeds its own copy elsewhere (the usual one: the ingest copies
        # a torrent that is not free): the library is a copy, the filing breaks nothing and
        # goes on, nothing stamped. The torrent seeds from the very files the filing would
        # destroy: the filing waits, nothing destroyed and nothing stamped, the staged
        # medium stays in staging and is filed by a later run once the seeding is met (or,
        # for a tracker whose rules are not written, once they are or the torrent leaves).
        # Where the torrent seeds from cannot be read: the filing waits as well.
        #
        # F2: the consult is fail-open. A permit whose may_delete raises must NOT
        # crash the dispatch — treat the error as ALLOW. Save the
        # typed unknown (row 696): a permit that says it cannot read what the folder's
        # seeding owes keeps the folder in place — unknown ⇒ keep — and the staged medium
        # stays in staging (a batch run meets it again; a tunnel refuses its rung).
        #
        # A merge that brings only new episodes (and, at most, regenerated sidecars) deletes and
        # replaces nothing a seed owes: the seasons already in the folder are untouched, so their
        # obligations are not consulted (row 528). Only a torrent whose content lies in what the
        # filing destroys makes it wait (row 1013).
        decision: PermitDecision = ALLOW
        # What a staged double replaces is decided here, once: what the seeding is asked, what the journal says and what
        # the merge removes are the same files.
        singles = None if gone or spec.media_type == "movie" else _singles_met(src, dest, leave)
        if singles:
            spec = replace(spec, transfer_fn=partial(merge_transfer, leave=leave, singles=singles))
        destroyed = () if gone else _destroyed_payload(spec, src, dest, leave, singles)
        supersedes = bool(destroyed)
        if supersedes:
            try:
                decision = dispatcher._permit.may_delete(dest)
            except ObligationsUnreadable as exc:
                log.warning("dispatch.permit_unreadable", path=str(dest), error=str(exc), action=verb)
                result.action = "skipped"
                result.reason = f"Seed obligations of {dest.name} unreadable, cannot {verb}"
                result.step_reason = StepReason(StepReasonCode.DISPATCH_SEED_OBLIGATIONS_UNKNOWN, {"name": src.name})
                return result
            except Exception as exc:
                log.warning("dispatch.permit_error", path=str(dest), error=str(exc), action=verb)
        if decision is not ALLOW:
            # After a veto the filing goes on only on the known fact that nothing it destroys is seeded
            # from: unknown is never free (the client unread, a torrent it does not list), it waits too.
            broken = dispatcher._recorder.filing_break(dest, destroyed)
            if broken is not FilingBreak.NONE:
                event, why, code = _SEED_WAITS[broken]
                log.warning(event, path=str(dest), reason=str(decision), action=verb)
                result.action = "skipped"
                result.reason = f"{dest.name} {why}, cannot {verb}"
                result.step_reason = StepReason(code, {"name": src.name})
                return result
            log.info("dispatch.supersede_over_copy", path=str(dest), reason=str(decision), action=verb)

        # Write-before-move (DESIGN §7.2): record the obligation for the NEWLY
        # dispatched media BEFORE the FS move, so a crash mid-move never loses
        # the safety constraint. Fail-soft (never raises).
        acquired_events = _record_dispatch(dispatcher, src, dest, leave, precedence)
        announce_filing_begins(existing.disk, dest)
        # Row 820: what the filing adds, the episodes held aside left out. Read before the intent row, so
        # nothing new stands between the intent and the transfer; the reading never raises.
        adds_media, arriving = _what_arrives(spec, src, None if gone else dest, kept_newer, leave)
        # §7 / row 645 — the intent row BEFORE the destructive call: a stop mid-transfer leaves it open,
        # the trace of an act begun. The act's own row (below), or a row saying it destroyed nothing, closes it.
        journal = dispatcher._destruction
        if journal is not None and supersedes:
            journal.record(
                op=spec.journal_op, path=dest, actor="dispatch", detail=f"{INTENT_PREFIX}{spec.journal_detail(src)}"
            )
        filed_as = "moved" if gone else spec.existing_action
        beside = () if spec.media_type == "movie" or gone else specials_beside(src, dest, leave)
        _say_filing(
            result,
            existing.disk,
            category_id,
            filed_as,
            adds_media,
            arriving,
            is_show=spec.media_type != "movie",
            supersedes=supersedes,
            beside=beside,
        )
        if kept_newer:
            # The episodes a later choice holds wait beside the show while the rest is merged: gone with
            # the staged show once it is filed, back in it only if the merge returns a failure; a raise
            # leaves them aside, and the next pass holds the show.
            aside = _set_aside(src, dest, kept_newer, leave)
            beside = () if spec.media_type == "movie" or gone else specials_beside(src, dest, leave)
            current_filing().say(specials_kept=beside)
            outcome = _merge_beside(spec, src, dest, cap, aside, journal)
            log.info("dispatch.kept_newer", item=src.name, episodes=sorted(kept_newer), filed=outcome.success)
        else:
            outcome = spec.transfer_fn(src, dest, cap)
        result.action = filed_as if outcome.success else "error"
        if outcome.success:
            result.specials_kept = beside
            # D2-A — announce the media retired at dispatch on the live feed once
            # it has actually landed. The events are opaque here (the recorder
            # built them, dispatch just emits them).
            for _evt in acquired_events:
                dispatcher._event_bus.emit(_evt)
        # §7 / Star City — append-only trail: journal ONCE.
        _journal_outcome(journal, spec, src, dest, outcome, supersedes=supersedes)
    else:
        if precedence is not None and spec.media_type != "movie":
            # No copy in place: nothing a later choice holds is here, every episode files.
            result.episodes_filed = _episodes_of(src, leave)
        # New media — move to the most-free eligible disk via the resolver.
        pick_threshold = max(dispatcher.config.thresholds.min_free_space_disk_gb, item_size_gb * 1.5)
        # The disk an attempt that was cut had begun to copy it onto comes first: what is there is not copied again.
        begun = begun_on(dispatcher.config, src, category_id, free_space_by_id, pick_threshold)
        copied_gb = 0.0 if begun is None else begun[1]
        target_disk = (
            begun[0]
            if begun is not None
            else resolver.pick_disk_for(
                dispatcher.config,
                category_id,
                free_space_by_id,
                dispatcher.config.thresholds.min_free_space_disk_gb,
                item_size_gb,
            )
        )
        if not target_disk:
            result.action = "skipped"
            result.reason = f"No disk with enough space for category '{category_id}'"
            result.step_reason = StepReason(
                StepReasonCode.DISPATCH_NO_DISK_WITH_ROOM, {"name": src.name, "category": category_id}
            )
            _lacks_room(result, item_size_gb, pick_threshold, None)
            return result

        dest = resolver.folder_for(dispatcher.config, target_disk, category_id) / src.name
        result.disk = target_disk.id
        result.destination = dest
        if _refused_by_sandbox_guard(dispatcher, result, dest):
            return result

        cap = dispatcher._disk_capabilities.get(target_disk.id, NTFS_MACFUSE)
        if _is_skipped_for_illegal_names(result, src, cap):
            return result

        if dispatcher.dry_run:
            result.action = "moved"
            result.reason = f"[DRY RUN] Would move to {target_disk.id}"
            return result

        _hold_destination(dispatcher, target_disk.id, dest, item_size_gb, hold_disk, hold_folder)
        if hold_disk is not None:
            # The disk was picked on free space read before its lock: another tunnel may have
            # filed onto it meanwhile. The pick's own threshold, read again under the lock.
            if _free_space_gb_now(dispatcher, target_disk.id) + copied_gb < pick_threshold:
                result.action = "skipped"
                result.reason = f"Disk {target_disk.id} full, cannot move"
                result.step_reason = _disk_full_reason(src, target_disk.id)
                # New media: any disk of the category may take it, not only the one picked.
                _lacks_room(result, item_size_gb, pick_threshold, None)
                return result

        # Write-before-move (DESIGN §7.2): the new media may itself be a live
        # seed, so record its obligation BEFORE the FS move. No permit consult
        # here — there is no pre-existing library content to delete.
        acquired_events = _record_dispatch(dispatcher, src, dest, leave, precedence)
        announce_filing_begins(target_disk.id, dest)
        adds_media, arriving = _what_arrives(spec, src, None, leave=leave)
        _say_filing(
            result,
            target_disk.id,
            category_id,
            "moved",
            adds_media,
            arriving,
            is_show=spec.media_type != "movie",
            supersedes=False,
            beside=(),
        )
        success = dispatcher._move_new(src, dest, capability=cap, leave=leave)
        result.action = "moved" if success else "error"
        if success:
            for _evt in acquired_events:
                dispatcher._event_bus.emit(_evt)

    if not dispatcher.dry_run and result.action in _FILED_ACTIONS:
        _tell_filed(dispatcher, spec, result, src, category_id, adds_media, arriving)
    return result


def _say_filing(
    result: DispatchResult,
    disk: str,
    category_id: str,
    action: str,
    adds_media: bool,
    arriving: tuple[EpisodeKey, ...],
    *,
    is_show: bool,
    supersedes: bool,
    beside: tuple[tuple[str, tuple[str, ...]], ...],
) -> None:
    """Hand the commit's record what this dispatch will have to tell once its medium is filed.

    Args:
        result: The dispatch's result so far.
        disk: The destination disk's id.
        category_id: The category the medium is filed in.
        action: What the filing will be called.
        adds_media: Whether it adds to the library what it did not hold.
        arriving: Which episodes that is.
        is_show: Whether it is a show.
        supersedes: Whether an intent row was journaled.
        beside: The specials it files beside others of their number.
    """
    current_filing().say(
        is_show=is_show,
        disk=disk,
        category=category_id,
        action=action,
        adds_media=adds_media,
        arriving=arriving,
        episodes_filed=result.episodes_filed,
        kept_newer=result.kept_newer,
        specials_kept=beside,
        supersedes=supersedes,
    )


def _tell_filed(
    dispatcher: Dispatcher,
    spec: DispatchSpec,
    result: DispatchResult,
    src: Path,
    category_id: str,
    adds_media: bool,
    arriving: tuple[EpisodeKey, ...],
    *,
    correlation_id: str | None = None,
) -> None:
    """Tell the index and the bus that a medium is filed; an index that cannot be written stops nothing.

    Args:
        dispatcher: The dispatcher.
        spec: The family.
        result: The filed dispatch's result.
        src: The staged medium.
        category_id: The category it is filed in.
        adds_media: Whether it adds to the library what it did not hold.
        arriving: Which episodes that is.
        correlation_id: The one of the dispatch that was cut, when this one says its filing; ``None`` for its own.
    """
    from personalscraper.dispatch._movie import _disk_root_for  # noqa: PLC0415 — idem _dispatch_item_holding

    # Index write-through (canonical casing rule per family; identical today).
    if result.action in (spec.existing_action, "moved") and result.destination:
        try:
            canonical_name = spec.canonical_name_rule(result, src)
            dispatcher.index.add(
                IndexEntry(
                    name=canonical_name,
                    disk=result.disk or "",
                    category=category_id,
                    path=str(result.destination),
                    media_type=spec.media_type,
                )
            )
        except Exception:  # the medium is filed whatever the index answers, and the refresh that follows is owed it
            log.error("dispatch.index_not_told", item=src.name, destination=str(result.destination), exc_info=True)

    # No outbox row for the indexer here. The ``move`` op keys a ``media_file`` row — a
    # FILE — while a dispatch hands a FOLDER: filled with the folder's sizes it
    # materialised 46 phantom rows in production, and published without them its apply
    # wrote nothing and the row was marked done (a treatment that did nothing, the X-7
    # family). The dispatched FILES are indexed by the post-dispatch incremental scan.
    # A folder's deletion keeps its own ``move`` row (indexer/deletion.py).

    # Bus emit — only on real completed transfers. Dry-run is excluded because
    # the catalog defines ItemDispatched as the record of completed transfers;
    # the action enum has no "skipped" value so dry-run logically cannot emit.
    if result.action in ("moved", spec.existing_action) and result.destination is not None:
        target_disk_path = _disk_root_for(dispatcher, result.disk)
        # ``result.action`` is typed ``str`` on DispatchResult; the guard above
        # restricts it to the three ItemDispatched literals, but narrowing a
        # ``str`` through ``in`` with a non-literal tuple element
        # (``spec.existing_action``) is not portable across mypy versions.
        # Re-derive the literal explicitly instead of casting: the value is
        # ``"moved"`` iff it is not the family's ``existing_action``. The result
        # is a genuine literal join every mypy computes identically — no cast,
        # no ignore directive. Behaviour is identical to passing ``result.action``.
        dispatched_action: Literal["moved", "merged", "replaced"] = (
            "moved" if result.action == "moved" else spec.existing_action
        )
        dispatcher._event_bus.emit(
            ItemDispatched(
                source=spec.bus_source,
                correlation_id=correlation_id or current_correlation_id.get(),
                item=src.name,
                target_disk=target_disk_path,
                category_id=category_id,
                action=dispatched_action,
                # D1 — the exact destination folder. The guard above already
                # proved ``result.destination`` is not None on this branch, and
                # it is the same path the index write-through and the outbox
                # publish just used, so the three records agree by construction.
                target_path=result.destination,
                # Which medium, by provider id: the destination's NFO
                # first (what the index will see), the staging source's second.
                media_ref=media_ref_from_nfo(spec.media_type, result.destination, src),
                adds_media=adds_media,
                episodes=arriving,
            ),
        )
