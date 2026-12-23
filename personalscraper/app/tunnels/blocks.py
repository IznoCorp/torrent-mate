"""A rung's refusal, and the classified block it may carry (K4b DESIGN § 2.5, BK1).

A kernel that ran and did not pass raises :class:`RungRefused`, which the rung runner blocks
``step_error`` on — a judgement, lifted by hand. A refusal whose cause is EXTERNAL and can lift on
its own is a :class:`RungBlocked`: it carries its :class:`~personalscraper.app.tunnels.model.BlockReason`
(``resumes`` auto) and the details BK1 asks the block to name, which the lift watch
(:mod:`personalscraper.app.tunnels.lifts`) probes. Being a refusal still, it reads as one wherever a
refusal is expected. The Plex rung raises one too for its ``plex_match``, a judgement lifted by hand: the
reason says how its block ends. A release that vanished before its ingest — its torrent gone from the
client, or its files gone from a volume still there — is no cause to wait on: a :class:`RungVanished`,
whose tunnel closes (DESIGN § 2.6, BK3) — or a :class:`RungOwned`, whose tunnel ends ``done``, when the
library owns the medium.

The helpers here map what the engine's steps report onto those blocks: an ingest deferral
(:func:`deferral_block`), the ratio floor a torrent is deferred under (:func:`ratio_threshold`,
ruling O-15 A), the volume a path lives on (:func:`volume_of`). The kernels
(:mod:`personalscraper.app.tunnels.kernels`) call them; the rung runner sees only the exceptions.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Final

from personalscraper.app.tunnels.model import BlockDetails, BlockReason, ClosureReason
from personalscraper.core.run_history_port import RunErrorCode
from personalscraper.ingest.outcome import DeferralReason
from personalscraper.reports.reasons import ReasonParam

if TYPE_CHECKING:
    from personalscraper.conf.models.api_config import TrackerEconomyConfig

__all__ = [
    "DETAIL_ERROR_CODE",
    "DETAIL_ERROR_PARAMS",
    "PARAM_REASON_CODE",
    "RungBlocked",
    "RungOwned",
    "RungRefused",
    "RungVanished",
    "deferral_block",
    "ratio_threshold",
    "volume_of",
]

#: The details of a ``step_error`` block whose message the engine composed: its :class:`RunErrorCode`
#: and the facts its words name (JSON text), which the passage's run row records beside the message.
DETAIL_ERROR_CODE: Final = "error_code"
DETAIL_ERROR_PARAMS: Final = "error_params"

#: The fact a refused ingest names its failure's own step reason code by (row 864), beside that reason's facts.
PARAM_REASON_CODE: Final = "reasonCode"

#: Where macOS mounts every volume but the system disk.
_VOLUMES: Final = "/Volumes"


class RungRefused(Exception):
    """A rung's step ran on the medium and did not pass it: the tunnel blocks on the rung.

    Attributes:
        code: The code the interface words in the reader's language, when the engine composed the
            message itself; ``None`` for a failure the message alone says.
        params: The facts the code's words name; empty without a code.
    """

    def __init__(
        self, message: str, *, code: RunErrorCode | None = None, params: Mapping[str, ReasonParam] | None = None
    ) -> None:
        """Hold the message and, for an engine-composed one, its code.

        Args:
            message: The refusal's English line, kept as the run's ``error``.
            code: The code the interface words.
            params: The facts the code's words name; a refused ingest's may carry its failure's own reason's facts,
                a list of names among them (row 864).
        """
        super().__init__(message)
        self.code = code
        self.params = dict(params or {})


class RungBlocked(RungRefused):
    """A rung refused for a classified cause: the tunnel blocks on that cause.

    Attributes:
        reason: The cause: an external one that can lift on its own (``resumes`` auto), or the Plex
            rung's ``plex_match`` (by hand).
        details: What the block names beside it (BK1): the tracker and its threshold, the provider,
            the volume, the size.
    """

    def __init__(self, reason: BlockReason, details: BlockDetails, message: str) -> None:
        """Hold the cause and its details.

        Args:
            reason: The cause.
            details: What the block names beside it.
            message: The refusal's message, as a refusal of the rung reads.
        """
        super().__init__(message)
        self.reason = reason
        self.details = details


class RungVanished(RungRefused):
    """A rung found its release gone: the tunnel closes on that reason, nothing left to wait for.

    Being a refusal still, it reads as one wherever a refusal is expected.

    Attributes:
        reason: ``torrent_removed`` (the torrent left the client), ``files_absent`` (its files left a
            volume still mounted), or the triage's ``kept_for_seeding`` and ``not_own`` (the ingest skips the
            torrent for good: nothing will ever come to file).
    """

    def __init__(self, reason: ClosureReason, message: str) -> None:
        """Hold the reason.

        Args:
            reason: Why the release is gone.
            message: The refusal's message, as a refusal of the rung reads.
        """
        super().__init__(message)
        self.reason = reason


class RungOwned(RungRefused):
    """A rung found its release gone and its medium owned by the library: the tunnel ends ``done``.

    The medium was filed by hand elsewhere (the library owns it by its provider ids): no closure, no
    card (DESIGN § 2.6). Being a refusal still, it reads as one wherever a refusal is expected.
    """


def ratio_threshold(
    tags: Iterable[str], economies: Mapping[str, TrackerEconomyConfig], global_min: float
) -> tuple[str | None, float]:
    """The ratio floor a torrent's ingest waits on: its tracker's own, else the global one (O-15 A).

    The tracker is the first of the torrent's tags that names a tracker declaring an ``economy``,
    as the delete authority resolves it (``DeleteAuthority._resolve_tracker``).

    Args:
        tags: The torrent's tags.
        economies: Each tracker's economy (``tracker_economies``), the trackers declaring none absent.
        global_min: ``ingest.min_ratio``.

    Returns:
        ``(tracker, threshold)``: the tracker and its ``economy.min_ratio`` when its config sets one,
        else the tracker and ``global_min`` — the schema's default is not the tracker's own;
        ``(None, global_min)`` when no tag names a tracker with an economy.
    """
    for tag in tags:
        economy = economies.get(tag)
        if economy is not None:
            own = "min_ratio" in economy.model_fields_set
            return tag, economy.min_ratio if own else global_min
    return None, global_min


def volume_of(path: str | PurePosixPath) -> str | None:
    """The volume a path lives on, when it is not the system disk.

    Args:
        path: An absolute path.

    Returns:
        ``/Volumes/<name>`` for a path under it; ``None`` for a path on the system disk, which is
        always there.
    """
    parts = PurePosixPath(path).parts
    if len(parts) >= 3 and parts[0] == "/" and parts[1] == _VOLUMES.strip("/"):
        return f"{_VOLUMES}/{parts[2]}"
    return None


def deferral_block(
    reason: str | None,
    details: Mapping[str, object] | None,
    *,
    tracker: str | None,
    mounted: Callable[[str], bool],
) -> RungBlocked | None:
    """Map an ingest deferral onto its block, with BK1's details.

    - ``ratio_below_threshold`` → the same reason: the tracker, its threshold and the live ratio.
    - ``content_missing`` with the content's volume ABSENT → ``content_missing``: the path and the
      volume. The volume present (or the system disk) with the files gone is a vanished medium,
      not a cause to wait on: no block here (the ingest kernel closes its tunnel, ``files_absent``).
    - ``insufficient_space`` → the same reason: the content's size and the floor the staging keeps,
      and the room a clone takes (``required_bytes``) when the deferral named it.

    Args:
        reason: The deferral's :class:`~personalscraper.ingest.outcome.DeferralReason`.
        details: What the deferral named (``IngestOutcome.details``).
        tracker: The torrent's tracker, when its threshold was that tracker's own.
        mounted: Whether a volume is mounted.

    Returns:
        The block, or ``None`` when the deferral waits on no cause that can lift.
    """
    named = dict(details or {})
    message = f"ingest deferred: {reason}"
    if reason == DeferralReason.RATIO_BELOW_THRESHOLD:
        return RungBlocked(
            BlockReason.RATIO_BELOW_THRESHOLD,
            {"tracker": tracker, "threshold": _number(named.get("min_ratio")), "ratio": _number(named.get("ratio"))},
            message,
        )
    if reason == DeferralReason.CONTENT_MISSING:
        path = named.get("path")
        volume = volume_of(str(path)) if path is not None else None
        if volume is None or mounted(volume):
            return None
        return RungBlocked(BlockReason.CONTENT_MISSING, {"path": str(path), "volume": volume}, message)
    if reason == DeferralReason.INSUFFICIENT_SPACE:
        space: BlockDetails = {
            "size_bytes": _number(named.get("size_bytes")),
            "min_free_gb": _number(named.get("min_free_gb")),
        }
        if "required_bytes" in named:  # a clone, which takes less room than its size
            space["required_bytes"] = _number(named.get("required_bytes"))
        return RungBlocked(BlockReason.INSUFFICIENT_SPACE, space, message)
    return None


def _number(value: object) -> int | float | None:
    """Keep a detail that is a number; drop anything else, so the block's details stay JSON scalars.

    Args:
        value: The detail.

    Returns:
        The number, or ``None``.
    """
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return value
