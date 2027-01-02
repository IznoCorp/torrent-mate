"""Maintenance's actions as the wire carries them (K8-G4): ids and facts, no word."""

from __future__ import annotations

from typing import Literal

from pydantic import StrictBool

from personalscraper.app.maintenance.actions import ActionGroup, ActionRisk
from personalscraper.app.maintenance.runs import ListedAction
from personalscraper.http_v1.contract import ContractModel


class ActionUnavailable(ContractModel):
    """Why an action cannot run now.

    Attributes:
        code: An identical one waits or runs, or this instance refuses it.
    """

    code: Literal["maintenance.duplicate", "instance.forbidden_write"]


class MaintenanceActionModel(ContractModel):
    """One maintenance command (the contract's ``MaintenanceAction``).

    Attributes:
        id: The action; the interface words its title and its description.
        group: The topic it belongs to.
        risk: What it may change.
        long: Whether it runs long enough to need progress.
        dry_run: Whether it offers a blank run.
        unavailable: Why it cannot run now; ``None`` when it can.
    """

    id: str
    group: ActionGroup
    risk: ActionRisk
    long: bool
    dry_run: bool
    unavailable: ActionUnavailable | None

    @classmethod
    def of(cls, listed: ListedAction) -> MaintenanceActionModel:
        """The wire of one listed action.

        Args:
            listed: The action as it stands now.

        Returns:
            The body.
        """
        action = listed.action
        return cls(
            id=action.id,
            group=action.group,
            risk=action.risk,
            long=action.long,
            dry_run=action.dry_run,
            unavailable=None
            if listed.unavailable is None
            else ActionUnavailable.model_validate({"code": listed.unavailable.value}),
        )


class RunActionBody(ContractModel):
    """``runMaintenanceAction``'s body.

    Attributes:
        dry_run: Preview the action without modifying anything. Absent, the run is the preview when
            the action has one; a real run is asked by ``false``, never by saying nothing.
    """

    dry_run: StrictBool | None = None
