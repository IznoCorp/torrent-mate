"""The code of a failure recorded before the engine stored one.

A run that failed before its failure was coded holds only the English line of the log in ``error``
(« the job exited 1 », « RegistryConfigError — provider config is invalid: … », « scrape failed: … »).
Those rows stay in the history for as long as it is kept, and a screen that printed them showed the log's
line to its reader. The line's shape names the failure: this module reads the code and the facts from it,
so the reads answer every stored failure the way they answer a coded one. Nothing is written back.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import Final

from personalscraper.core.run_history_port import RunErrorCode

__all__ = ["HEALTH_COMMAND", "UNRECORDED", "uncoded_failure"]

#: The command of the health check, whose bare exit code meant « anomalies found ».
HEALTH_COMMAND: Final[str] = "health-check"

#: The fact a health check's failure carries when the row kept the count of its findings and not which.
UNRECORDED: Final[str] = "unrecorded"

_Facts = dict[str, str | int]

_EXITED: Final[re.Pattern[str]] = re.compile(r"the (?:job|pass) exited (\d+)")
_EXCEPTION: Final[re.Pattern[str]] = re.compile(
    r"([A-Za-z_][A-Za-z0-9_.]*(?:Error|Exception|Exit|Interrupt|Warning)) — ", re.S
)


def _facts(*names: str) -> Callable[[re.Match[str]], _Facts]:
    """Name a pattern's groups, in order.

    Args:
        *names: The fact each group is.

    Returns:
        A reader of a match's groups as facts.
    """
    return lambda match: {name: match.group(index + 1) for index, name in enumerate(names)}


# Each line a tunnel's rung composed (``app/tunnels/kernels.py``, ``plex.py``), most specific first.
_TUNNEL_LINES: Final[tuple[tuple[re.Pattern[str], RunErrorCode, Callable[[re.Match[str]], _Facts]], ...]] = (
    (
        re.compile(r"the NFO of (.+) names no id to compare with Plex's match", re.S),
        RunErrorCode.NFO_NO_ID,
        _facts("folder"),
    ),
    (re.compile(r"the tunnel has no filed folder to check in Plex"), RunErrorCode.NO_FILED_FOLDER, _facts()),
    (re.compile(r"no torrent client configured"), RunErrorCode.NO_TORRENT_CLIENT, _facts()),
    (re.compile(r"torrent (\S+) is not completed in the client"), RunErrorCode.TORRENT_NOT_COMPLETED, _facts("hash")),
    (re.compile(r"the tunnel has no medium in the staging"), RunErrorCode.NO_MEDIUM, _facts()),
    (re.compile(r"clean failed: (.*)", re.S), RunErrorCode.CLEAN_FAILED, _facts("problems")),
    (re.compile(r"scrape failed: (.*)", re.S), RunErrorCode.SCRAPE_FAILED, _facts("error")),
    (re.compile(r"enforce failed: (.*)", re.S), RunErrorCode.ENFORCE_FAILED, _facts("problems")),
    (
        re.compile(r"verify (\S+) at dispatch: (.*)", re.S),
        RunErrorCode.VERIFY_BLOCKED_AT_DISPATCH,
        _facts("status", "checks"),
    ),
    (re.compile(r"verify (\S+): (.*)", re.S), RunErrorCode.VERIFY_BLOCKED, _facts("status", "checks")),
    (re.compile(r"ingest (\S+): (.*)", re.S), RunErrorCode.INGEST_REFUSED, _facts("kind", "reason")),
    (re.compile(r"sort (\S+): (.*)", re.S), RunErrorCode.SORT_REFUSED, _facts("status", "detail")),
    (re.compile(r"dispatch (\S+): (.*)", re.S), RunErrorCode.DISPATCH_REFUSED, _facts("action", "reason")),
)


def uncoded_failure(
    error: str | None, *, kind: str, command: str | None, anomalies: int | None = None
) -> tuple[RunErrorCode, Mapping[str, str | int]] | None:
    """Read the code of a failure whose row holds its English line alone.

    Args:
        error: The row's ``error``.
        kind: The row's kind, ``pipeline`` or ``maintenance``.
        command: The row's command.
        anomalies: The findings a health check counted in its step, when the row holds them.

    Returns:
        The code and its facts; ``None`` for no error and for a line no shape names (a child's output, a
        text the engine never composed), which stays the row's verbatim error.
    """
    if not error:
        return None
    exited = _EXITED.fullmatch(error.strip())
    if exited is not None:
        if command == HEALTH_COMMAND:
            # The check's only failing exit was « anomalies found »; which ones went to the log, not to the row.
            return RunErrorCode.HEALTH_ANOMALIES, {"count": anomalies or 0, UNRECORDED: 1}
        return RunErrorCode.JOB_FAILED, {"code": int(exited.group(1))}
    raised = _EXCEPTION.match(error)
    if raised is not None:
        name = raised.group(1).rsplit(".", 1)[-1]
        if name == "RegistryConfigError":
            return RunErrorCode.CONFIG_INVALID, {}
        return RunErrorCode.ENGINE_ERROR, {"kind": name}
    if kind == "pipeline":
        for pattern, code, facts in _TUNNEL_LINES:
            matched = pattern.fullmatch(error)
            if matched is not None:
                return code, facts(matched)
    return None
