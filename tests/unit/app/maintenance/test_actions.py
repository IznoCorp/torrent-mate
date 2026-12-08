"""v1's maintenance catalogue (K8 P12): every maintenance command is in it or left out by name.

The catalogue is v0's registry less the four commands that need a typed detail, plus the two
acquisition commands of row 40, which stay out of the registry: there they would appear at once on
v0's Maintenance page in production.
"""

from __future__ import annotations

import personalscraper.cli  # noqa: F401 — registers every command on the Typer app
from personalscraper.app.maintenance.actions import CATALOGUE, ActionGroup, ActionRisk
from personalscraper.app.maintenance.registry import REGISTRY
from personalscraper.cli_app import app

#: The seven commands v1's catalogue leaves out, by name (DESIGN § 2.4).
_LEFT_OUT = frozenset(
    {
        # They need a detail the interface does not send.
        "library-search",
        "library-show",
        "library-rescrape-item",
        "library-refresh-path",
        # Acts on one acquisition, served by the tunnels' verbs.
        "acquisition-rescrape",
        "acquisition-requeue",
        # A scheduled job.
        "acquisition-suggestions-refresh",
    }
)

#: Row 40's two commands, in v1's catalogue only.
_ROW_40 = ("acquisition-follow-duplicates", "acquisition-follows-reproject")


def _commands() -> set[str]:
    """The ``library-*`` and ``acquisition-*`` commands the CLI registers.

    Returns:
        Their names.
    """
    names = {
        command.name or command.callback.__name__.replace("_", "-")
        for command in app.registered_commands
        if command.callback is not None
    }
    return {name for name in names if name.startswith(("library-", "acquisition-"))}


def test_every_maintenance_command_is_listed_or_left_out_by_name() -> None:
    """A new command must be put in the catalogue or named among the exclusions."""
    commands = _commands()

    assert commands - set(CATALOGUE) == _LEFT_OUT
    assert set(CATALOGUE) <= commands


def test_the_registry_v0_reads_is_left_alone() -> None:
    """v0's page lists the registry: row 40's two commands are not in it."""
    ids = {action.id for action in REGISTRY}

    assert len(REGISTRY) == 34
    assert not ids & set(_ROW_40)


def test_a_registry_action_keeps_its_facts() -> None:
    """The catalogue says of each registry action what the registry says, without words."""
    for entry in REGISTRY:
        if entry.id in _LEFT_OUT:
            continue
        action = CATALOGUE[entry.id]
        assert (action.id, action.group, action.risk, action.long, action.dry_run) == (
            entry.id,
            ActionGroup(entry.category),
            ActionRisk(entry.risk),
            entry.long_running,
            entry.dry_run == "supported",
        )


def test_row_40s_two_commands() -> None:
    """One reads, one writes; neither has a dry run."""
    duplicates, reproject = (CATALOGUE[name] for name in _ROW_40)

    assert (duplicates.group, duplicates.risk, duplicates.long, duplicates.dry_run) == (
        ActionGroup.QUERY,
        ActionRisk.RO,
        False,
        False,
    )
    assert (reproject.group, reproject.risk, reproject.long, reproject.dry_run) == (
        ActionGroup.FIX,
        ActionRisk.WRITE,
        False,
        False,
    )
