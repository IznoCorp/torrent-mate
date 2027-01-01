"""The write hold of the catalogue's commands (``cli_helpers.catalogue_hold``, DESIGN § 2.5, Question 3).

Every write or destructive action of the catalogue is guarded once, from the registry, when typed for real.
Typed under a supervisor's lease, a real run of an action that can be queued is asked of the queue with its
options and followed; typed as a dry run, it takes nothing and runs beside the supervisor.
"""

from __future__ import annotations

import inspect
import os
import sqlite3
import time
from collections.abc import Iterator
from unittest.mock import patch

import pytest
import typer
from typer.testing import CliRunner

from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.errors import RefusalCode
from personalscraper.app.maintenance.actions import CATALOGUE, ActionRisk
from personalscraper.app.maintenance.execution import _DRY_RUN_STYLE
from personalscraper.app.maintenance.registry import REGISTRY
from personalscraper.app.store.store import AppStore, build_app_store
from personalscraper.app.supervisor.ids import RunUid
from personalscraper.app.supervisor.model import (
    COMMAND_HOLDER,
    MaintenanceJob,
    RequestState,
    RunKind,
    RunRequest,
    RunTrigger,
    Settlement,
)
from personalscraper.cli import app
from personalscraper.cli_app import app as cli_app
from personalscraper.cli_helpers import catalogue_hold
from personalscraper.cli_helpers.catalogue_hold import GUARDED, typed_for_real, typed_options
from personalscraper.conf.environment import StoreName, store_path
from personalscraper.conf.models.config import Config
from personalscraper.i18n import t, t_code

runner = CliRunner()

_HOLD = "personalscraper.cli_helpers.catalogue_hold.write_hold"
_SLEEP = "personalscraper.commands.run_follow.time.sleep"


def _command(name: str):
    """The registered Typer command of an action.

    Args:
        name: The action's id.

    Returns:
        Its ``CommandInfo``.
    """
    for info in cli_app.registered_commands:
        if (info.name or info.callback.__name__.replace("_", "-")) == name:
            return info
    raise AssertionError(f"no command {name}")


# --- The registry says what is guarded, and how ------------------------------------------------------------------


def test_every_write_or_destructive_action_of_the_registry_is_guarded_once() -> None:
    """The guard is derived from the registry: an action added to it is guarded with no edit of its command."""
    expected = {entry.id for entry in REGISTRY if entry.risk != "ro"} | {
        action.id for action in CATALOGUE.values() if action.risk is not ActionRisk.RO
    }

    assert set(GUARDED) == expected
    for name in GUARDED:
        assert getattr(_command(name).callback, "__write_hold__", False), name
    # Called twice (two imports of the CLI), a command is not wrapped twice.
    assert catalogue_hold.guard_catalogue(cli_app) == []


def test_a_read_only_action_is_not_guarded() -> None:
    """A listing takes nothing, whatever it is typed with."""
    for entry in REGISTRY:
        if entry.risk == "ro":
            assert not getattr(_command(entry.id).callback, "__write_hold__", False), entry.id


@pytest.mark.parametrize("name", sorted(GUARDED))
def test_the_flag_the_registry_says_writes_is_a_parameter_of_the_command(name: str) -> None:
    """``--dry-run`` for the ``flag`` style, ``--apply`` for the ``apply`` style: the guard reads them by name."""
    parameters = inspect.signature(_command(name).callback).parameters
    action = GUARDED[name]
    if action.dry_run != "supported":
        return
    if _DRY_RUN_STYLE.get(name, "flag") == "apply":
        assert "apply" in parameters
        assert ("fix" in parameters) == (name == "library-validate")
    else:
        assert "dry_run" in parameters


@pytest.mark.parametrize("name", sorted(GUARDED))
def test_every_option_the_registry_declares_is_an_option_of_the_command(name: str) -> None:
    """The options a request carries are the registry's: each one names a flag of the command."""
    flags = catalogue_hold._option_params(_command(name).callback)
    for option in GUARDED[name].options:
        if not option.required:
            assert option.name in flags, f"{name}: --{option.name}"


@pytest.mark.parametrize(
    ("name", "params", "expected"),
    [
        ("library-clean", {}, False),
        ("library-clean", {"apply": True}, True),
        ("library-clean", {"apply": True, "dry_run": True}, False),
        ("library-validate", {"apply": True}, False),
        ("library-validate", {"apply": True, "fix": True}, True),
        ("library-gc", {"dry_run": True}, False),
        ("library-gc", {"dry_run": False}, True),
        ("library-rescrape-item", {}, True),
        ("library-verify", {}, True),
        ("library-reconcile", {}, False),
        ("library-reconcile", {"read_only": True}, False),
        ("library-reconcile", {"dry_run": True, "clean_fk_orphans": True}, False),
        ("library-reconcile", {"read_only": True, "clean_fk_orphans": True}, False),
        ("library-reconcile", {"enqueue_repairs": True}, True),
        ("library-reconcile", {"clean_fk_orphans": True}, True),
    ],
)
def test_typed_for_real_follows_the_registrys_dry_run_style(name: str, params: dict[str, bool], expected: bool) -> None:
    """``flag``: real unless ``--dry-run``; ``apply``: real only with ``--apply``; no dry run: always real.

    ``library-reconcile`` reads unless a flag asks it to write.
    """
    assert typed_for_real(GUARDED[name], params) is expected


def test_typed_options_are_the_registrys_flags_that_differ_from_the_default() -> None:
    """The options a request carries: the flags typed, named as the registry does, none at their default."""
    info = _command("library-catalogue-refresh")
    action = GUARDED["library-catalogue-refresh"]

    assert typed_options(action, info.callback, {"max_shows": 7}) == {"max": 7}
    default = catalogue_hold._option_params(info.callback)["max"][1]
    assert typed_options(action, info.callback, {"max_shows": default}) == {}
    clean = _command("library-clean")
    assert typed_options(
        GUARDED["library-clean"], clean.callback, {"apply": True, "only": "junk", "disk": None, "category": None}
    ) == {"only": "junk"}
    # A repeated option travels as one comma-separated value: a request's options hold no list.
    move = _command("library-recategorize")
    assert typed_options(
        GUARDED["library-recategorize"], move.callback, {"only": ["tvdb:1", "tmdb:2"], "apply": True, "undo": False}
    ) == {"only": "tvdb:1,tmdb:2"}


# --- What the guard does to a typed command -----------------------------------------------------------------------


@pytest.fixture
def store(test_config: Config) -> Iterator[AppStore]:
    """The environment's ``app.db``.

    Args:
        test_config: The synthetic configuration.

    Yields:
        The store.
    """
    app_store = build_app_store(test_config)
    try:
        yield app_store
    finally:
        app_store.close()


def _supervisor(store: AppStore) -> None:
    """Hold the lease as a running supervisor.

    Args:
        store: The store.
    """
    claimed = store.lease.claim(os.getpid(), os.uname().nodename, time.time(), 3600.0, lambda _pid: True)
    assert claimed is not None


def _dry_run_succeeded(config: Config, action: str) -> None:
    """Write the ``pipeline_run`` row of a successful dry run of the whole action, ended a minute ago.

    Args:
        config: The configuration.
        action: The action's id.
    """
    conn = sqlite3.connect(str(config.app_db_path))
    try:
        conn.execute(
            "INSERT INTO pipeline_run (run_uid, pid, trigger, dry_run, started_at, ended_at, outcome, kind, command,"
            " options_json) VALUES (?, 1, 'web', 1, ?, ?, 'success', 'maintenance', ?, '{}')",
            (os.urandom(16).hex(), time.time() - 61, time.time() - 60, action),
        )
        conn.commit()
    finally:
        conn.close()


def test_a_dry_run_takes_nothing_and_runs_beside_a_supervisor(store: AppStore) -> None:
    """``library-gc --dry-run`` is never held, nor refused, while a supervisor runs."""
    _supervisor(store)

    with patch(_HOLD) as held:
        result = runner.invoke(app, ["library-gc", "--dry-run"])

    held.assert_not_called()
    assert "does not write beside it" not in " ".join(result.output.split())
    lease = store.lease.read()
    assert lease is not None and lease.holder_kind != COMMAND_HOLDER


@pytest.mark.parametrize("typed", [[], ["--read-only"], ["--dry-run"]])
def test_a_reading_reconcile_is_not_refused_beside_a_supervisor(store: AppStore, typed: list[str]) -> None:
    """``library-reconcile --read-only`` writes nothing: nothing is held, and it runs beside a supervisor."""
    _supervisor(store)

    with patch(_HOLD) as held:
        runner.invoke(app, ["library-reconcile", *typed])

    held.assert_not_called()


def test_a_real_run_is_held_under_its_own_name_with_the_exit_busy_of_a_library_command() -> None:
    """The guard is entered with the command's id, exit 3 for ``library-*`` (the runner re-queues on it)."""
    with patch(_HOLD, side_effect=SystemExit(99)) as held:
        runner.invoke(app, ["library-gc"])

    held.assert_called_once()
    assert held.call_args.args[1] == "library-gc"
    assert held.call_args.kwargs["exit_busy"] == catalogue_hold.LIBRARY_BUSY_EXIT == 3


def _the_request(config: Config, store: AppStore) -> RunRequest:
    """The one request the store holds.

    Args:
        config: The configuration.
        store: The store.

    Returns:
        The request.
    """
    with sqlite3.connect(str(store_path(config.paths.data_dir, StoreName.APP))) as conn:
        (uid,) = conn.execute("SELECT uid FROM run_request").fetchone()
    request = store.runs.get(RunUid(uid))
    assert request is not None
    return request


def test_a_real_run_beside_a_supervisor_is_asked_of_the_queue_with_its_options(
    store: AppStore, test_config: Config
) -> None:
    """Question 1: the command asks the run with the options typed, and follows it to its end."""
    _supervisor(store)
    _dry_run_succeeded(test_config, "library-clean")

    def settle(_seconds: float) -> None:
        """What the supervisor does while the command waits: run the request and settle it."""
        (request,) = store.runs.queued()
        request.admit(os.getpid(), time.time())
        request.settle(Settlement.SUCCESS, time.time())
        assert store.runs.save(request)

    with patch(_SLEEP, settle):
        result = runner.invoke(app, ["library-clean", "--apply", "--only", "junk"])

    assert result.exit_code == 0, result.output
    request = _the_request(test_config, store)
    assert request.kind is RunKind.MAINTENANCE and request.trigger is RunTrigger.CLI
    assert isinstance(request.asked_job, MaintenanceJob)
    assert (request.asked_job.action, request.asked_job.dry_run, request.asked_job.options) == (
        "library-clean",
        False,
        (("only", "junk"),),
    )
    assert request.state is RequestState.SETTLED


def test_a_destructive_run_beside_a_supervisor_is_refused_without_a_fresh_dry_run(store: AppStore) -> None:
    """The action's own guard applies to the ask as to the interface's: nothing is queued, exit 1, the reason said."""
    _supervisor(store)

    result = runner.invoke(app, ["library-clean", "--apply"])

    assert result.exit_code == 1, result.output
    assert t_code("cli_refusals", RefusalCode.MAINTENANCE_DRY_RUN_FIRST) in " ".join(result.output.split())
    assert store.runs.queued() == ()


def test_an_action_that_needs_an_option_a_request_does_not_carry_is_refused_with_the_sentence(
    store: AppStore,
) -> None:
    """``library-rescrape-item`` cannot be queued: the hand command is refused, naming ``run`` and the interface."""
    _supervisor(store)

    result = runner.invoke(app, ["library-rescrape-item", "3"])

    assert result.exit_code == 1, result.output
    assert " ".join(t("cli_core.write_hold.refused", command="library-rescrape-item").split()) in " ".join(
        result.output.split()
    )
    assert store.runs.queued() == ()


def test_keep_best_copy_typed_beside_a_pipeline_request_is_busy_with_exit_3(store: AppStore) -> None:
    """No supervisor lease, a pipeline-lane request with a live worker: the command is busy, nothing is deleted."""
    request = RunRequest.ask(
        RunKind.MAINTENANCE,
        RunTrigger.WEB,
        MaintenanceJob(action="library-gc", dry_run=False),
        AccountId("account-a"),
        time.time() - 1,
    )
    request.admit(os.getppid(), time.time())
    store.runs.insert(request)

    result = runner.invoke(app, ["library-keep-best-copy", "--apply"])

    assert result.exit_code == 3, result.output
    assert "Another instance is running" in result.output
    assert store.lease.read() is None


def _never_waits(_seconds: float) -> None:
    """Stand in for the follower's sleep where no request should be followed: a wait is a queued request."""
    raise AssertionError("a request was queued and followed")


@pytest.mark.parametrize(
    ("argv", "flag"),
    [
        (["library-rescrape", "--interactive"], "--interactive"),
        (["library-fix-orphan-files", "--apply", "--db", "other.db"], "--db"),
        (["library-fix-orphan-files", "--apply", "--purge-unrecoverable"], "--purge-unrecoverable"),
    ],
)
def test_a_typed_flag_the_request_cannot_carry_refuses_the_queue_naming_it(
    store: AppStore, test_config: Config, argv: list[str], flag: str
) -> None:
    """Queued, the flag would be dropped and the run would differ from what was typed: it is refused instead."""
    _supervisor(store)
    _dry_run_succeeded(test_config, argv[0])

    with patch(_SLEEP, side_effect=_never_waits):
        result = runner.invoke(app, argv)

    assert result.exit_code == 1, result.output
    assert flag in " ".join(result.output.split())
    assert store.runs.queued() == ()


def test_an_invalid_value_takes_nothing_under_a_supervisor(store: AppStore, test_config: Config) -> None:
    """``--only bogus`` is refused before the hold: no request is queued for a run that would fail in its child."""
    _supervisor(store)
    _dry_run_succeeded(test_config, "library-clean")

    with patch(_SLEEP, side_effect=_never_waits):
        result = runner.invoke(app, ["library-clean", "--apply", "--only", "bogus"])

    assert result.exit_code != 0, result.output
    assert "bogus" in " ".join(result.output.split())
    assert store.runs.queued() == ()


def test_an_invalid_value_claims_no_lease_without_a_supervisor(store: AppStore, test_config: Config) -> None:
    """With no lease, the refused argument never takes one: the lease is not even written."""
    seen: list[bool] = []

    def spy(*_args: object, **_kwargs: object) -> None:
        """Record that the hold was entered."""
        seen.append(True)
        raise AssertionError("the hold must not be entered for a refused argument")

    with patch(_HOLD, side_effect=spy):
        result = runner.invoke(app, ["library-clean", "--apply", "--only", "bogus"])

    assert result.exit_code != 0, result.output
    assert seen == []
    assert store.lease.read() is None


def test_an_unknown_category_takes_nothing(store: AppStore, test_config: Config) -> None:
    """``--category nope`` is refused as the command refuses it, before any hold."""
    with patch(_HOLD, side_effect=AssertionError("the hold must not be entered")):
        result = runner.invoke(app, ["library-clean", "--apply", "--category", "nope"])

    assert result.exit_code == 2, result.output
    assert store.lease.read() is None


@pytest.mark.parametrize("name", sorted(set(GUARDED) & set(CATALOGUE)))
def test_every_option_the_registry_declares_is_carried_by_the_queue(name: str) -> None:
    """Typing all the registry's options at once leaves nothing the request would drop."""
    action = GUARDED[name]
    callback = _command(name).callback
    declared = catalogue_hold._option_params(callback)
    values = {"str": "x", "int": 7, "bool": True}
    params: dict[str, object] = {}
    for option in action.options:
        if option.required or option.name not in declared:
            continue
        value = (
            next(v for v in option.enum_values or () if v != option.default)
            if option.type == "enum"
            else values[option.type]
        )
        params[declared[option.name][0]] = value

    assert catalogue_hold._uncarried(action, callback, params) is None


def _stand_in(calls: list[tuple[object, bool, bool]], *, refuses: bool):
    """A command with library-clean's options that records how it is called, and may refuse its argument.

    Args:
        calls: Where each call's ``(only, dry_run, apply)`` is recorded.
        refuses: Whether it refuses as the real command refuses a bad ``--only``.

    Returns:
        The function.
    """

    def command(
        ctx: object,
        only: str | None = typer.Option(None, "--only"),
        dry_run: bool = typer.Option(False, "--dry-run"),
        apply: bool = typer.Option(False, "--apply"),
    ) -> None:
        calls.append((only, dry_run, apply))
        if refuses:
            raise typer.Exit(1)

    return command


def test_a_value_the_registry_rules_out_is_handed_to_the_command_as_a_trial_only() -> None:
    """The command validates first and refuses with its own sentence, while nothing can write."""
    action = GUARDED["library-clean"]
    typed = {"ctx": None, "only": "bogus", "dry_run": False, "apply": True}
    calls: list[tuple[object, bool, bool]] = []

    with pytest.raises(typer.Exit):
        catalogue_hold._refuse_invalid(action, _stand_in(calls, refuses=True), (), typed)
    assert calls == [("bogus", True, False)]

    # A command that accepts the value (the registry is the stricter): the trial ran, the real run goes on.
    calls.clear()
    catalogue_hold._refuse_invalid(action, _stand_in(calls, refuses=False), (), typed)
    assert calls == [("bogus", True, False)]

    # A value in the registry's set is never tried.
    calls.clear()
    catalogue_hold._refuse_invalid(action, _stand_in(calls, refuses=True), (), {**typed, "only": "junk"})
    assert calls == []


def test_an_apply_command_refused_beside_a_supervisor_advises_no_flag_it_does_not_have(store: AppStore) -> None:
    """``library-keep-best-copy`` has no ``--dry-run``: its trial is the command typed without ``--apply``."""
    _supervisor(store)

    result = runner.invoke(app, ["library-keep-best-copy", "--in-folder", "--apply"])

    said = " ".join(result.output.split())
    assert result.exit_code == 1, result.output
    assert "--dry-run" not in said and "--apply" in said, result.output
    told = t("cli_core.write_hold.refused_flag_apply", command="library-keep-best-copy", flag="in-folder")
    assert " ".join(told.split()) in said, result.output
