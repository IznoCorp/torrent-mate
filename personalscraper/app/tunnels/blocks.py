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
(:func:`deferral_block`) and the volume a path lives on (:func:`volume_of`). The ratio floor a torrent is
deferred under is the global ``ingest.min_ratio`` alone, as v0 reads it: a tracker's ``economy.min_ratio`` is
its obligations' floor, never the ingest's (rows 826, 832). The kernels
(:mod:`personalscraper.app.tunnels.kernels`) call them; the rung runner sees only the exceptions.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from pathlib import Path, PurePosixPath
from typing import Final

from personalscraper.app.tunnels.model import BlockDetails, BlockReason, ClosureReason, Tunnel, TunnelState
from personalscraper.core.run_history_port import RunErrorCode
from personalscraper.ingest.outcome import DeferralReason
from personalscraper.reports.reasons import ReasonParam, StepReason, StepReasonCode

__all__ = [
    "DETAIL_ERROR_CODE",
    "DETAIL_ERROR_PARAMS",
    "DETAIL_STEP_REASON",
    "PARAM_STEP_REASON",
    "is_folder_lost",
    "is_no_medium",
    "RungBlocked",
    "RungFolderLost",
    "RungOwned",
    "RungRefused",
    "RungVanished",
    "block_for_removal",
    "deferral_block",
    "lift_step_reason",
    "removal_unfinished",
    "step_reason_from_json",
    "step_reason_json",
    "step_reason_kept",
    "stopped_on_archives",
    "volume_of",
]

#: The details of a ``step_error`` block whose message the engine composed: its :class:`RunErrorCode`
#: and the facts its words name (JSON text), which the passage's run row records beside the message.
DETAIL_ERROR_CODE: Final = "error_code"
DETAIL_ERROR_PARAMS: Final = "error_params"

#: The details of a ``step_error`` block whose step said why in a :class:`StepReason`: its code and facts (JSON text).
DETAIL_STEP_REASON: Final = "step_reason"

#: The one key of a run row's stored ``error_params`` that holds the step's own reason, as the same JSON text the block
#: keeps: no step fact is named so, and the reads lift it out into the run's typed ``failed_reason``.
PARAM_STEP_REASON: Final = "_step_reason"

#: The check a medium that still holds archives fails (``verify/checks/structure.py``).
ARCHIVES_CHECK: Final = "no_archive_files"

#: Where macOS mounts every volume but the system disk.
_VOLUMES: Final = "/Volumes"


class RungRefused(Exception):
    """A rung's step ran on the medium and did not pass it: the tunnel blocks on the rung.

    Attributes:
        code: The code the interface words in the reader's language, when the engine composed the
            message itself; ``None`` for a failure the message alone says.
        params: The facts the code's words name; empty without a code.
        step_reason: Why the step refused, as the step itself said it, when it did (any rung may carry one).
    """

    def __init__(
        self,
        message: str,
        *,
        code: RunErrorCode | None = None,
        params: Mapping[str, str | int] | None = None,
        step_reason: StepReason | None = None,
    ) -> None:
        """Hold the message and, for an engine-composed one, its code.

        Args:
            message: The refusal's English line, kept as the run's ``error``.
            code: The code the interface words.
            params: The facts the code's words name.
            step_reason: The step's own reason, kept beside the code.
        """
        super().__init__(message)
        self.code = code
        self.params = dict(params or {})
        self.step_reason = step_reason


class RungFolderLost(RungRefused):
    """A rung's medium is no longer at its name since a step was cut short, and nothing proves where it is.

    It is not said gone: the step may have renamed it. The tunnel keeps what would prove it, and a relaunch looks again.
    """

    def __init__(self, folder: Path) -> None:
        """Hold the folder looked for.

        Args:
            folder: The folder, by the last name known.
        """
        super().__init__(
            f"a step was cut short and the medium's folder is no longer at its name: {folder}",
            code=RunErrorCode.FOLDER_LOST,
            params={"folder": folder.name},
            step_reason=StepReason(StepReasonCode.FOLDER_LOST, {"name": folder.name}),
        )


class RungNoMedium(RungRefused):
    """A rung's folder is in no film nor show directory: nothing says it is a medium, and nothing touches it."""

    def __init__(self, path: Path, *, movies: str, shows: str) -> None:
        """Hold what was refused and where a film or a show goes.

        Args:
            path: The folder, or the loose file.
            movies: The staging directory of the films.
            shows: The staging directory of the shows.
        """
        where = {"name": path.name, "directory": path.parent.name, "movies": movies, "shows": shows}
        super().__init__(
            f"neither a film nor a show, left where it is: {path}",
            code=RunErrorCode.NOT_A_MEDIUM,
            params=dict(where),
            step_reason=StepReason(StepReasonCode.NOT_A_MEDIUM, dict(where)),
        )


def _stopped_on(tunnel: Tunnel, code: StepReasonCode) -> bool:
    """Whether a tunnel stands blocked on a step error of one reason.

    Args:
        tunnel: The tunnel.
        code: The reason.

    Returns:
        Whether it does.
    """
    if tunnel.state is not TunnelState.BLOCKED or tunnel.block_reason is not BlockReason.STEP_ERROR:
        return False
    reason = step_reason_kept(tunnel.block_details)
    return reason is not None and reason.code is code


def is_no_medium(tunnel: Tunnel) -> bool:
    """Whether a tunnel stands blocked because what it carries is neither a film nor a show (:class:`RungNoMedium`).

    Args:
        tunnel: The tunnel.

    Returns:
        Whether it does.
    """
    return _stopped_on(tunnel, StepReasonCode.NOT_A_MEDIUM)


def waits_for_its_size(tunnel: Tunnel) -> bool:
    """Whether a tunnel stands blocked on a video cut in the download, which the client may make whole again.

    A person sees it, and may give it up; it also resumes by itself once the sizes agree.

    Args:
        tunnel: The tunnel.

    Returns:
        Whether it does.
    """
    return _stopped_on(tunnel, StepReasonCode.INGEST_SIZE_DIFFERS)


def is_folder_lost(tunnel: Tunnel) -> bool:
    """Whether a tunnel stands blocked because nothing proves where its folder is (:class:`RungFolderLost`).

    Args:
        tunnel: The tunnel.

    Returns:
        Whether it does.
    """
    return _stopped_on(tunnel, StepReasonCode.FOLDER_LOST)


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


class RungWithout(Exception):
    """A rung ended without what it fetches, and the tunnel climbs on: the trailer did not come.

    It is no refusal: nothing blocks, and the medium is filed. The stay is left unfinished, never done.
    """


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
    """A rung found nothing left to do for its release: the tunnel ends ``done``.

    Its release is gone and its medium was filed by hand elsewhere (the library owns it by its provider ids), or it is
    a book, an album or an application, which the sort has put in its own directory: no closure, no card (DESIGN
    § 2.6). Being a refusal still, it reads as one wherever a refusal is expected.
    """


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
    mounted: Callable[[str], bool],
) -> RungBlocked | None:
    """Map an ingest deferral onto its block, with BK1's details.

    - ``ratio_below_threshold`` → the same reason: the threshold (the global ``ingest.min_ratio``) and
      the live ratio. ``tracker`` stays in the details, always ``None``: no tracker's own floor
      defers an ingest any more (rows 826, 832), and a block recorded before still reads.
    - ``content_missing`` with the content's volume ABSENT → ``content_missing``: the path and the
      volume. The volume present (or the system disk) with the files gone is a vanished medium,
      not a cause to wait on: no block here (the ingest kernel closes its tunnel, ``files_absent``).
    - ``insufficient_space`` → the same reason: the content's size and the floor the staging keeps,
      and the room a clone takes (``required_bytes``) when the deferral named it.

    Args:
        reason: The deferral's :class:`~personalscraper.ingest.outcome.DeferralReason`.
        details: What the deferral named (``IngestOutcome.details``).
        mounted: Whether a volume is mounted.

    Returns:
        The block, or ``None`` when the deferral waits on no cause that can lift.
    """
    named = dict(details or {})
    message = f"ingest deferred: {reason}"
    if reason == DeferralReason.RATIO_BELOW_THRESHOLD:
        return RungBlocked(
            BlockReason.RATIO_BELOW_THRESHOLD,
            {"tracker": None, "threshold": _number(named.get("min_ratio")), "ratio": _number(named.get("ratio"))},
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


def step_reason_json(reason: StepReason) -> str:
    """Write a step reason as the JSON text a block's details keep.

    Args:
        reason: The step's reason.

    Returns:
        ``{"code": ..., "params": {...}}``.
    """
    return json.dumps({"code": reason.code.value, "params": reason.params})


def step_reason_from_json(raw: object) -> StepReason | None:
    """Parse the JSON text of a step reason: the one decoder of every record that keeps one.

    Args:
        raw: The text :func:`step_reason_json` wrote.

    Returns:
        The reason, or ``None`` when it is no text, does not read, or names a code the engine does not know.
    """
    if not isinstance(raw, str):
        return None
    try:
        kept = json.loads(raw)
        code, params = StepReasonCode(str(kept["code"])), dict(kept["params"])
    except (ValueError, KeyError, TypeError):
        return None
    return StepReason(code, params)


def step_reason_kept(details: Mapping[str, object]) -> StepReason | None:
    """Read the step reason a block's details keep.

    Args:
        details: The block's details.

    Returns:
        The reason, or ``None`` when the block kept none that reads: the step alone is then worded.
    """
    return step_reason_from_json(details.get(DETAIL_STEP_REASON))


def stopped_on_archives(tunnel: Tunnel) -> bool:
    """Whether a verification refused a tunnel's medium for archives: only its clean extracts them.

    Args:
        tunnel: The tunnel.

    Returns:
        Whether it is blocked there.
    """
    if tunnel.state is not TunnelState.BLOCKED or tunnel.filed:
        return False
    reason = step_reason_kept(tunnel.block_details)
    checks = None if reason is None else reason.params.get("checks")
    return isinstance(checks, list) and ARCHIVES_CHECK in checks


def lift_step_reason(
    params: Mapping[str, ReasonParam] | None,
) -> tuple[StepReason | None, dict[str, ReasonParam] | None]:
    """Take the step reason out of a run row's stored ``error_params``, where it rides under one reserved key.

    Args:
        params: The stored facts, or ``None``.

    Returns:
        The reason (``None`` when the row holds none that reads), and the facts without the reserved key.
    """
    if params is None:
        return None, None
    facts = {name: value for name, value in params.items() if name != PARAM_STEP_REASON}
    return step_reason_from_json(params.get(PARAM_STEP_REASON)), facts


def block_for_removal(tunnel: Tunnel, folder: str, now: int) -> None:
    """Block a tunnel whose folder is about to be removed.

    Written before the first file goes: whatever stops the removal, the tunnel still owns what remains and waits for a
    person. Removing the rest, or relaunching it, answers it.

    Args:
        tunnel: It, not running, on its way or left as it is by a person.
        folder: The folder's name.
        now: When.
    """
    if removal_unfinished(tunnel) is not None:
        return
    reason = StepReason(StepReasonCode.DISPATCH_REMOVAL_UNFINISHED, {"name": folder})
    details: BlockDetails = {
        "error": "a removal of its files is not finished",
        DETAIL_STEP_REASON: step_reason_json(reason),
    }
    tunnel.block_at_rest(BlockReason.STEP_ERROR, details, now)


def removal_unfinished(tunnel: Tunnel) -> StepReason | None:
    """Why a tunnel waits when the removal of its folder did not finish.

    Args:
        tunnel: The tunnel.

    Returns:
        The reason; ``None`` when no such removal stands.
    """
    if tunnel.state is not TunnelState.BLOCKED or tunnel.block_reason is not BlockReason.STEP_ERROR:
        return None
    reason = step_reason_kept(tunnel.block_details)
    return reason if reason is not None and reason.code is StepReasonCode.DISPATCH_REMOVAL_UNFINISHED else None
