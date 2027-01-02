"""Maintenance's actions as the wire carries them (K8-G4): ids and facts, no word."""

from __future__ import annotations

from typing import Literal

from personalscraper.app.library.checks import CheckReport, CheckState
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
        check: One check of ``library-validate`` to run alone, always as a blank run; absent, the whole action.
    """

    dry_run: bool | None = None
    check: str | None = None


class MaintenanceCheckModel(ContractModel):
    """One check of the library (the contract's ``MaintenanceCheck``).

    Attributes:
        check: The check; the interface words it.
        checked_at: When it last ran over the whole library, epoch seconds; ``None`` when it never did.
        findings: How many media it found fault with then.
        unread: How many disks and folders that run could not read.
        running: Whether a run of it waits or runs now.
    """

    check: str
    checked_at: float | None
    findings: int
    unread: int
    running: bool

    @classmethod
    def of(cls, state: CheckState) -> MaintenanceCheckModel:
        """The wire of one check.

        Args:
            state: The check as it stands.

        Returns:
            The body.
        """
        return cls(
            check=state.name,
            checked_at=state.checked_at,
            findings=state.findings,
            unread=state.unread,
            running=state.running,
        )


class CheckFindingRef(ContractModel):
    """The id a finding's sheet is read at.

    Attributes:
        provider: Whose id it is.
        provider_id: The id there.
    """

    provider: str
    provider_id: str


class CheckFindingModel(ContractModel):
    """One medium a check found fault with.

    Attributes:
        title: Its title.
        year: Its year, when known.
        kind: A film or a show.
        ref: Where its sheet is read; ``None`` for a folder no provider id names.
    """

    title: str
    year: int | None
    kind: Literal["movie", "show"]
    ref: CheckFindingRef | None


class MaintenanceCheckReportModel(MaintenanceCheckModel):
    """One check with what it found (the contract's ``MaintenanceCheckReport``).

    Attributes:
        media: The media it found fault with, by title.
    """

    media: list[CheckFindingModel]

    @classmethod
    def of(cls, report: CheckReport) -> MaintenanceCheckReportModel:  # type: ignore[override]
        """The wire of one report.

        Args:
            report: The check with its findings.

        Returns:
            The body.
        """
        return cls(
            **MaintenanceCheckModel.of(report.state).model_dump(),
            media=[
                CheckFindingModel(
                    title=one.title,
                    year=one.year,
                    kind=one.kind,
                    ref=None if one.ref is None else CheckFindingRef(provider=one.ref[0].value, provider_id=one.ref[1]),
                )
                for one in report.findings
            ],
        )
