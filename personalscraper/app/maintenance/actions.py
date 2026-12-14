"""v1's maintenance catalogue (K8), and the dry run a destructive action asks for first.

The catalogue is v0's :data:`~personalscraper.app.maintenance.registry.REGISTRY` less the actions with a
mandatory option, which no v1 request carries, plus two acquisition commands. Those two stay out of the
registry: there they would appear at once on v0's Maintenance page. An entry carries no word — the
interface words the id.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from types import MappingProxyType
from typing import Final, Literal

from personalscraper.app.history.run_reader import RunHistoryIndex
from personalscraper.app.maintenance.registry import REGISTRY, MaintenanceAction, canonical_options_json

#: How long a successful dry run opens the real run of its destructive action, in seconds.
DRY_RUN_VALID_S: Final = 30 * 60.0


class ActionGroup(StrEnum):
    """The topic an action belongs to."""

    QUERY = "query"
    SCAN = "scan"
    REPAIR = "repair"
    CLEAN = "clean"
    FIX = "fix"
    ANALYZE = "analyze"


class ActionRisk(StrEnum):
    """What an action may change."""

    RO = "ro"
    WRITE = "write"
    DESTRUCTIVE = "destructive"


@dataclass(frozen=True)
class CatalogueAction:
    """One maintenance action as v1 knows it.

    Attributes:
        id: The CLI command it runs.
        group: The topic it belongs to.
        risk: What it may change.
        long: Whether it runs long enough to need progress.
        dry_run: Whether it offers a dry run.
        command: The registry-shaped entry its command line is built from.
    """

    id: str
    group: ActionGroup
    risk: ActionRisk
    long: bool
    dry_run: bool
    command: MaintenanceAction = field(repr=False)


def _v1_only(command: str, category: Literal["query", "fix"], risk: Literal["ro", "write"]) -> MaintenanceAction:
    """An action of v1's catalogue that the shared registry does not hold: no option, no dry run, no word.

    Args:
        command: The CLI command.
        category: Its group.
        risk: Its risk.

    Returns:
        The registry-shaped entry.
    """
    return MaintenanceAction(
        id=command,
        title="",
        description="",
        category=category,
        risk=risk,
        long_running=False,
        dry_run="unsupported",
        options=[],
    )


_V1_ONLY: Final = (
    _v1_only("acquisition-follow-duplicates", "query", "ro"),
    _v1_only("acquisition-follows-reproject", "fix", "write"),
)

#: The registry actions v1 only reads with: it sends no option, so a writing flag the registry's
#: ``write`` stands for is never passed, and a dry run would simulate nothing. v0 can pass them.
_V1_READ_ONLY: Final = frozenset({"library-reconcile"})

#: v1's actions by id, in the registry's order.
CATALOGUE: Final[Mapping[str, CatalogueAction]] = MappingProxyType(
    {
        entry.id: CatalogueAction(
            id=entry.id,
            group=ActionGroup(entry.category),
            risk=ActionRisk.RO if entry.id in _V1_READ_ONLY else ActionRisk(entry.risk),
            long=entry.long_running,
            dry_run=entry.dry_run == "supported" and entry.id not in _V1_READ_ONLY,
            command=entry,
        )
        for entry in (*REGISTRY, *_V1_ONLY)
        if not any(option.required for option in entry.options)
    }
)


def dry_run_succeeded(db_path: Path, action_id: str, *, asked_at: float) -> bool:
    """Whether a dry run of the whole action succeeded within :data:`DRY_RUN_VALID_S` of an ask.

    The ask's service and the worker that runs it both read it against the moment of the ask, so a run
    that waited in the queue is not refused for its wait. A dry run narrowed by an option (v0's) opens
    nothing: v1 runs the whole action.

    Args:
        db_path: ``app.db``, where the runs' history is.
        action_id: The action.
        asked_at: The moment of the ask (epoch).

    Returns:
        ``True`` when such a dry run ended at most that long before the ask, or after it.

    Raises:
        RunHistoryUnavailable: The history cannot be read.
    """
    with RunHistoryIndex(db_path).reader() as reader:
        return reader.dry_run_succeeded_since(action_id, canonical_options_json({}), asked_at - DRY_RUN_VALID_S)
