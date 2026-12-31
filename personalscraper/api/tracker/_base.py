"""Tracker family base — TrackerClient Protocol and TrackerResult model.

Implements DESIGN §6.1: TrackerClient Protocol and TrackerResult dataclass.
"""

import math
from collections.abc import Callable, Hashable
from dataclasses import dataclass
from datetime import datetime
from typing import TypeVar

from personalscraper.api._contracts import ApiError
from personalscraper.core.units import ByteSize

T = TypeVar("T")

# Exceptions that indicate operational schema-drift in a tracker payload
# (vs a programming error in the surrounding code). Centralised here so
# tracker implementations can reuse ``wrap_parser_drift`` without each
# duplicating the tuple — drift in one would otherwise diverge from the
# others.
_DRIFT_EXCEPTIONS = (KeyError, IndexError, TypeError, AttributeError, ValueError)


def wrap_parser_drift(provider: str, parse: Callable[[], T]) -> T:
    """Run ``parse()`` and re-raise schema-drift errors as ``ApiError``.

    Trackers receive untyped data (XML / JSON) and parse it into
    ``TrackerResult``. A field rename or shape change in the upstream
    payload would otherwise raise ``KeyError`` / ``IndexError`` /
    ``TypeError`` / ``AttributeError`` / ``ValueError`` — bare programming
    exceptions that the registry's narrowed ``except`` correctly does NOT
    swallow. Wrap parse code with this helper so drift surfaces as an
    operational ``ApiError`` (the registry logs it and the surviving
    trackers' results are still ranked).

    Args:
        provider: Provider identifier embedded in the resulting ``ApiError``.
        parse: Zero-arg callable that produces the parsed payload.

    Returns:
        The value returned by ``parse()``.

    Raises:
        ApiError: ``parse()`` raised one of the schema-drift exceptions.
        Exception: Any other exception is left to propagate (programming bug).
    """
    try:
        return parse()
    except _DRIFT_EXCEPTIONS as exc:
        raise ApiError(
            provider=provider,
            http_status=0,
            message=f"{provider} response shape drift while parsing the response: {exc!r}",
        ) from exc


def parse_download_factor(raw: object) -> float | None:
    """Read the share of a torrent's size its tracker counts as downloaded.

    Args:
        raw: The row's own value, a number or its text; ``None`` when the row carries none.

    Returns:
        The factor (0 freeleech, 0.5 silverleech, 1 whole); ``None``, unknown, for a value that is absent
        or is not a positive number. Never 0 for want of an answer.
    """
    if not isinstance(raw, (int, float, str)) or isinstance(raw, bool):
        return None
    try:
        factor = float(raw)
    except ValueError:
        return None
    return factor if math.isfinite(factor) and factor >= 0 else None


@dataclass
class TrackerResult:
    """A single search result from a tracker.

    Attributes:
        provider: Tracker provider name as the lowercase wire value
            (e.g. "c411", "v3x"). This is the key used to look up the
            matching transport in ``resolve_source``'s ``transports`` map.
        tracker_id: Provider-specific identifier for this torrent.
        title: Human-readable torrent title.
        size: Torrent size as a typed ByteSize.
        seeders: Number of seeders.
        leechers: Number of leechers.
        category: Tracker-specific category name, if any.
        download_url: Direct download URL, if available.
        info_hash: Torrent info hash, if available.
        source_url: URL of the torrent detail page.
        is_freeleech: Whether this torrent is freeleech.
        freeleech_stated: Whether the tracker's answer said if this torrent is freeleech (its
            row carried the field ``is_freeleech`` is read from). ``False`` when it did not:
            ``is_freeleech`` is then ``False`` for want of an answer, which :attr:`freeleech`
            reads as unknown, never as « counted ».
        is_silverleech: Whether this torrent is partial freeleech.
        download_factor: The share of the size the tracker counts as downloaded (0 freeleech, 0.5
            silverleech, 1 whole), as its row states it; ``None`` when it states none. Shown and
            recorded only: no filter and no ranking criterion reads it.
        upload_date: Upload timestamp, if known.
        format: Container format (MKV, MP4, AVI...).
        codec: Video codec (x265, HEVC, x264...).
        source: Media source (BluRay, WEB-DL, WEBRip...).
        resolution: Video resolution (2160p, 1080p, 720p...).
        audio: Audio codec info (DTS, AAC, TrueHD, AC3, ...).
            NOTE: this field is codec-only — it never contains language
            markers (VF/VOSTFR/VO). Those live in ``language`` (below).
        language: Language / audio-track marker parsed from the title by the one
            language parser (:func:`personalscraper.api.tracker._language.parse_language`),
            as an UPPERCASE token of its list: ``MULTI`` (several audio tracks), the
            French VF variants (``VFF`` / ``VFQ`` / ``VFI`` / ``VF2`` / ``VOF`` /
            ``TRUEFRENCH`` / ``FRENCH`` / ``VF``), the subtitle marks (``VOSTFR`` /
            ``SUBFRENCH``) or the original version (``VOST`` / ``VO``). ``None`` when
            the title carries no marker.
            A SEPARATE axis from ``audio`` (the codec): a ranking criterion can
            score ``field: "language"`` to prefer ``MULTI`` releases — a
            preference the codec-only ``audio`` field could never serve.
        tracker_language: The language label the tracker's own row states beside the
            name, verbatim (v3x ``Multi (FR inclus)``, digitalcore ``french``), or
            ``None`` when the tracker states none. Positive evidence only, read by
            :func:`personalscraper.api.tracker._language.label_tier` (row 857).
        tmdb_id: TMDB id when the tracker exposes it, else None. The generic
            Torznab client maps the ``tmdbid`` attr (2026-07-28), so every Torznab
            client populates this whenever its indexer publishes it —
            which restores the TMDB identity hard-filter (the anti-remake
            guard) that lost its only producer when a legacy tracker was
            decommissioned. A
            missing or non-numeric attr yields ``None``. The filter engages
            ONLY when the result AND the wanted item's ``media_ref`` both
            carry a TMDB id; either side ``None`` makes it a no-op, so an
            un-tagged release is never dropped for lack of an id.
        tracker_ratio_state: Where this release's tracker's ratio stands against that
            tracker's own economy — ``under_floor`` (below ``min_ratio``), ``under_target``
            (below ``target_ratio``) or ``comfortable``; ``None`` when the tracker declares
            no economy or no ratio was ever observed. Never set by a tracker client: the
            grab orchestrator fills it before ``dedup()`` and ``rank()``
            (``acquire/standing.py``), so a ranking criterion
            ``{field: "tracker_ratio_state", values: {...}}`` scores it the way
            ``provider`` is scored. ``None`` everywhere until a criterion names it,
            and for a tracker with no ratio read.
        cost_quality: Its quality for the profile, among which cost may order it (``acquire/cost_order.py``).
            Never set by a tracker client: ``rank_candidates`` fills it, with the setting on alone.
        instead_of: The copy of this release the ranking alone would have taken, when cost took this one.
        first_for_cost: Why what it costs in ratio put this release first, where the ranking alone put another
            (``acquire/cost_order.py``): ``freeleech`` or ``tracker``. Never set by a
            tracker client; ``None`` for every release the ranking put where it is.
    """

    provider: str
    tracker_id: str
    title: str
    size: ByteSize
    seeders: int
    leechers: int
    category: str | None = None
    download_url: str | None = None
    info_hash: str | None = None
    source_url: str | None = None
    is_freeleech: bool = False
    freeleech_stated: bool = False
    is_silverleech: bool = False
    download_factor: float | None = None
    upload_date: datetime | None = None
    format: str | None = None
    codec: str | None = None
    source: str | None = None
    resolution: str | None = None
    audio: str | None = None
    language: str | None = None
    tracker_language: str | None = None
    tmdb_id: int | None = None
    tracker_ratio_state: str | None = None
    cost_quality: Hashable | None = None
    instead_of: "TrackerResult | None" = None
    first_for_cost: str | None = None

    @property
    def freeleech(self) -> bool | None:
        """What the tracker said of this torrent's freeleech.

        Returns:
            ``True`` when it is free, ``False`` when the tracker said it is counted, ``None``
            when the tracker did not say. Unknown is never free: a reader that must not spend
            ratio treats ``None`` as counted, and one that shows the fact shows nothing.
        """
        if self.is_freeleech:
            return True
        return False if self.freeleech_stated else None


@dataclass(frozen=True)
class TrackerAccountStats:
    """The account's standing AS THE TRACKER RECOGNISES IT (NE-DOIT-PAS-1) — never a local estimate.

    Read from a tracker's own documented statistics endpoint only; a tracker that
    publishes none shows its ratio as UNKNOWN rather than a figure derived here.
    The one exception is C411, which publishes volumes and no ratio field: its
    client applies the site's own formula to the site's own totals.

    Attributes:
        provider: The tracker's wire name.
        uploaded: Total uploaded, as the tracker counts it.
        downloaded: Total downloaded, as the tracker counts it.
        ratio: The tracker's own ratio figure; ``None`` when it publishes none — an
            absent figure stays absent, and nothing divides the volumes (C411 excepted,
            see above).
        bonus: The balance of the tracker's own points, in its own unit (C411's Zen, v3x's tokens,
            draupnirr's credits), when published.
        observed_at: When the tracker answered (epoch seconds, ``time.time()``).
        infinite: ``True`` when the tracker's ratio is infinite (draupnirr's ``null``, C411's
            total download of 0): ``ratio`` is then ``None``, and it is not an unknown one.
        hnr_count: The account's hit-and-run count, when published.
        bonus_per_hour: What the account earns of those points an hour, when published.
        bonus_earned: What it ever earned of them, spent ones included, when published.
    """

    provider: str
    uploaded: ByteSize
    downloaded: ByteSize
    ratio: float | None
    bonus: float | None
    observed_at: float
    infinite: bool = False
    hnr_count: int | None = None
    bonus_per_hour: float | None = None
    bonus_earned: float | None = None


def points_figure(raw: object) -> float | None:
    """Read a figure of an account's points, which never costs the reading its ratio.

    Args:
        raw: The published value.

    Returns:
        The figure; ``None`` when the tracker gave none, or something that is no finite number.
    """
    if isinstance(raw, bool) or not isinstance(raw, int | float) or not math.isfinite(raw):
        return None
    return float(raw)


# NOTE — provider-ids feature, sub-phase 11.1 :
# The historical monolithic ``TrackerClient(Protocol)`` defined here
# was dropped in favour of the atomic capability protocols hosted in
# ``personalscraper.api.tracker._contracts`` (``TorrentSearchable``,
# ``CategoryListable``, ``AccountStatsReadable``).
# Each concrete client now composes only the capabilities it actually
# implements (DESIGN §4 — Composition par client). The
# :class:`TrackerRegistry` is typed with the minimum needed capability
# (``TorrentSearchable``) and uses ``isinstance`` to widen at the
# specific call sites where a stricter capability is required.
