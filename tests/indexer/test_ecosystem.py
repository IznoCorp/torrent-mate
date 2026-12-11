"""Static drift guards for PM2 ecosystem.config.js (Phase 8 cutover).

Validates that the PM2 ecosystem file at the repo root stays in sync with the
design: prod's apps (watch daemon + nine scheduled jobs + web + autodeploy) and the preprod's
(its web + its watcher, which runs the supervisor that fires its scheduled jobs: K8, DESIGN § 2.2),
correct ``interpreter`` / ``script`` / ``cwd``, scheduled jobs on the self-managed
``schedule`` loop (never PM2's ``cron_restart``, which fires twice at a boundary and kills
the run it just started), valid cron expressions, and the ENV-SEP invariant that
every daemon/cron runs from the PROD clone — never the dev checkout.

Test strategy:
    Parse ``ecosystem.config.js`` pragmatically from Python — regex-based
    extraction of the ``module.exports = { apps: [...] }`` CommonJS structure.
    No Node dependency.  Then assert each app block's required fields and
    invariants.  All tests that consume parsed apps call
    :func:`_parse_ecosystem_apps` directly so failures in the parse step surface
    as clear assertion errors rather than fixture-setup crashes.
"""

from __future__ import annotations

import re
import shlex
from pathlib import Path

import pytest

from personalscraper.app.schedulers.jobs import JOBS
from personalscraper.conf.models.schedules import JobId
from personalscraper.scheduler import _parse as scheduler_parse

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_ECOSYSTEM_PATH = Path(__file__).parent.parent.parent / "ecosystem.config.js"

#: The home folder the file's ``${HOME}`` stands for: node's ``os.homedir()`` and this read the same ``HOME``.
_HOME = str(Path.home())

_EXPECTED_APP_NAMES = frozenset(
    {
        "personalscraper-watch",
        "personalscraper-index-full",
        "personalscraper-index-enrich",
        "personalscraper-backfill-ids",
        "personalscraper-suggestions-refresh",
        "personalscraper-follow-detect",
        "personalscraper-search",
        "personalscraper-grab",
        "personalscraper-health-check",
        "personalscraper-seed-sweep",
        "torrentmate-web",
        "torrentmate-web-staging",
        "torrentmate-autodeploy",
        "personalscraper-preprod-watch",
        "torrentmate-app",
        "torrentmate-supervisor",
    }
)

#: Apps whose ``script`` is NOT the personalscraper Python CLI (so their
#: ``interpreter`` is not ``"none"``). The autodeploy poller is a bash script.
_NON_PYTHON_APP_NAMES = frozenset({"torrentmate-autodeploy"})

#: ENV-SEP canonical paths — every daemon/cron runs from the PROD clone, decoupled
#: from the dev checkout (so a cron never executes an in-flight feature branch).
_PROD_CLONE = f"{_HOME}/deploy/torrentmate"
_PROD_BIN = f"{_HOME}/deploy/torrentmate-venv/bin/personalscraper"
_CANONICAL_CONFIG = f"{_HOME}/.torrentmate/config"

#: Python daemon/cron apps — all run the prod-clone venv binary from the prod-clone
#: cwd with the canonical config dir passed explicitly (ENV-SEP). The web apps run
#: from their OWN clones (tested in :func:`test_web_apps_run_from_their_deploy_clones`).
_SCHEDULED_JOB_NAMES = frozenset(
    {
        "personalscraper-index-full",
        "personalscraper-index-enrich",
        "personalscraper-backfill-ids",
        "personalscraper-suggestions-refresh",
        "personalscraper-follow-detect",
        "personalscraper-search",
        "personalscraper-grab",
        "personalscraper-health-check",
        "personalscraper-seed-sweep",
    }
)

#: The preprod's watcher daemon: triages the preprod's own grabs, scoped to its qBittorrent category.
_PREPROD_WATCH = "personalscraper-preprod-watch"

#: Every app of the preprod (the ``staging`` environment): its web (the :8711 app, re-pointed) and its
#: watcher. It has no schedule app: the watcher's supervisor fires its scheduled jobs.
_PREPROD_APP_NAMES = frozenset({"torrentmate-web-staging", _PREPROD_WATCH})


#: What the preprod runs from and on: the staging clone and its venv, its own overlay and its
#: own secrets file (never prod's canonical ``.env``, k2-prep DESIGN § 2.2).
_STAGING_CLONE = f"{_HOME}/staging/torrentmate"
_STAGING_BIN = f"{_HOME}/staging/torrentmate-venv/bin/personalscraper"
_PREPROD_CONFIG = f"{_HOME}/.torrentmate/config-staging"
_PREPROD_ENV_FILE = f"{_HOME}/.torrentmate/.env-staging"

_REPO_ROOT = Path(__file__).parent.parent.parent

#: v1's production, beside v0 and never over it (K9 DESIGN § 2.1): its clone, venv, overlay, secrets.
_APP_CLONE = f"{_HOME}/deploy/torrentmate-app"
_APP_BIN = f"{_HOME}/deploy/torrentmate-app-venv/bin/personalscraper"
_APP_CONFIG = f"{_HOME}/.torrentmate/config-prod"
_APP_ENV_FILE = f"{_HOME}/.torrentmate/.env-prod"
_APP_WEB = "torrentmate-app"
_APP_SUPERVISOR = "torrentmate-supervisor"

_PROD_PYTHON_APP_NAMES = frozenset(
    {
        "personalscraper-watch",
        "personalscraper-index-full",
        "personalscraper-index-enrich",
        "personalscraper-backfill-ids",
        "personalscraper-suggestions-refresh",
        "personalscraper-follow-detect",
        "personalscraper-search",
        "personalscraper-grab",
        "personalscraper-health-check",
        "personalscraper-seed-sweep",
    }
)


# ---------------------------------------------------------------------------
# Parsing helpers
# ---------------------------------------------------------------------------


def _strip_js_comments(text: str) -> str:
    """Remove ``//`` and ``/* */`` comments from JavaScript source text.

    Args:
        text: Raw JS source.

    Returns:
        The source text with all comments replaced by empty strings.
    """
    text = re.sub(r"//[^\n]*", "", text)
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)
    return text


def _parse_ecosystem_apps(path: Path) -> list[dict[str, object]]:
    """Parse ``ecosystem.config.js`` and return the list of app dicts.

    Uses regex to extract the ``module.exports = { apps: [...] }`` CommonJS
    structure.  Each app dict contains the keys found in the object literal
    (strings unquoted, a template's ``${HOME}`` replaced by the home folder,
    booleans as Python ``bool``, ``__dirname`` as the string ``"__dirname"``,
    integers as ``int``).

    Args:
        path: Path to ``ecosystem.config.js``.

    Returns:
        List of app dicts.  Empty if the file cannot be parsed.

    Raises:
        FileNotFoundError: If the file does not exist.
    """
    raw = path.read_text()
    clean = _strip_js_comments(raw)

    # Extract the apps array body between apps: [ and the matching ].
    m = re.search(r"apps\s*:\s*\[(.*)\]\s*,?\s*\}", clean, re.DOTALL)
    if not m:
        return []

    apps_text = m.group(1)

    # Split into top-level { ... } blocks (brace-depth tracker).
    app_blocks: list[str] = []
    depth = 0
    buf: list[str] = []
    for ch in apps_text:
        if ch == "{":
            if depth == 0:
                buf = []
            depth += 1
            buf.append(ch)
        elif ch == "}":
            depth -= 1
            buf.append(ch)
            if depth == 0:
                app_blocks.append("".join(buf))
        elif depth > 0:
            buf.append(ch)

    result: list[dict[str, object]] = []
    for block in app_blocks:
        app: dict[str, object] = {}
        for m_kv in re.finditer(
            r"(\w+)\s*:\s*(?:\"([^\"]*)\"|`([^`]*)`|(true|false|\d+|__dirname))\s*,?",
            block,
        ):
            key = m_kv.group(1)
            str_val = m_kv.group(2)
            template = m_kv.group(3)
            lit_val = m_kv.group(4)

            if str_val is not None:
                app[key] = str_val
            elif template is not None:
                app[key] = template.replace("${HOME}", _HOME)
            elif lit_val == "true":
                app[key] = True
            elif lit_val == "false":
                app[key] = False
            elif lit_val == "__dirname":
                app[key] = "__dirname"
            elif lit_val is not None and lit_val.isdigit():
                app[key] = int(lit_val)
            else:
                app[key] = lit_val
        result.append(app)

    return result


def _is_valid_cron_5field(expr: str) -> bool:
    """Return ``True`` if *expr* looks like a valid 5-field cron expression.

    Validates that the expression has exactly 5 space-separated fields and
    each field is a wildcard (``*``), integer, range (``N-M``), step
    (``*/N``), or comma-separated list of the above.

    Args:
        expr: A cron expression string (e.g. ``"30 4 * * 0"``).

    Returns:
        ``True`` if the expression passes structural validation.
    """
    parts = expr.strip().split()
    if len(parts) != 5:
        return False
    field_re = re.compile(r"^(\*|\d+|\d+-\d+|\*/\d+)(,\d+)*$")
    return all(field_re.match(p) for p in parts)


def _get_app_by_name(apps: list[dict[str, object]], name: str) -> dict[str, object]:
    """Return the app dict with the given *name*, or raise ``StopIteration``.

    Args:
        apps: Parsed app list from :func:`_parse_ecosystem_apps`.
        name: App name to look up.

    Returns:
        The matching app dict.

    Raises:
        StopIteration: If no app with *name* is found.
    """
    return next(a for a in apps if a["name"] == name)


def _job_schedule(app: dict[str, object]) -> tuple[str, list[str]]:
    """Split a scheduled job's ``args`` into its cron expression and the CLI job it runs.

    A scheduled job is ``schedule --cron '<expr>' -- <job args>``: the self-managed loop
    (``personalscraper/scheduler.py``) that replaced PM2's ``cron_restart``.

    Args:
        app: A parsed app dict.

    Returns:
        ``(cron expression, job argv)``.

    Raises:
        AssertionError: If the args are not in the ``schedule`` shape.
    """
    argv = shlex.split(str(app.get("args", "")))
    name = app["name"]
    assert argv[:2] == ["schedule", "--cron"], f"{name}: args must start with 'schedule --cron', got {app['args']!r}"
    assert argv[3] == "--", f"{name}: the job must follow '--', got {app.get('args')!r}"
    return argv[2], argv[4:]


# ---------------------------------------------------------------------------
# Tests — file-level existence & structure
# ---------------------------------------------------------------------------


def test_ecosystem_file_exists() -> None:
    """``ecosystem.config.js`` must exist at the repo root."""
    assert _ECOSYSTEM_PATH.is_file(), f"ecosystem.config.js not found at {_ECOSYSTEM_PATH}"


def test_ecosystem_parses_as_valid_module_exports() -> None:
    """The file must parse as a CommonJS module with a non-empty apps array."""
    apps = _parse_ecosystem_apps(_ECOSYSTEM_PATH)
    assert isinstance(apps, list), f"Expected list of apps, got {type(apps)}"
    assert len(apps) >= 1, "Expected at least one app in ecosystem.config.js"


def test_ecosystem_declares_expected_apps() -> None:
    """``ecosystem.config.js`` must declare exactly the expected app names."""
    apps = _parse_ecosystem_apps(_ECOSYSTEM_PATH)
    names = {str(a["name"]) for a in apps}
    assert names == _EXPECTED_APP_NAMES, f"Expected apps {sorted(_EXPECTED_APP_NAMES)}, got {sorted(names)}"


# ---------------------------------------------------------------------------
# Tests — per-app invariants (parametrised over the 3 expected names)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("app_name", sorted(_EXPECTED_APP_NAMES - _NON_PYTHON_APP_NAMES))
def test_every_app_has_interpreter_none(app_name: str) -> None:
    """Every Python-CLI app must use ``interpreter: "none"`` (personalscraper is a Python CLI).

    The autodeploy poller (a bash script) is excluded — see
    :func:`test_autodeploy_app_runs_poller_via_bash`.

    Args:
        app_name: Name of the app under test.
    """
    apps = _parse_ecosystem_apps(_ECOSYSTEM_PATH)
    app = _get_app_by_name(apps, app_name)
    assert app.get("interpreter") == "none", f"{app_name}: interpreter must be 'none', got {app.get('interpreter')!r}"


@pytest.mark.parametrize("app_name", sorted(_PROD_PYTHON_APP_NAMES))
def test_python_daemons_run_from_prod_clone(app_name: str) -> None:
    """ENV-SEP: every python daemon/cron runs the PROD clone's venv binary + cwd.

    The crons/watch used to run from the dev checkout via the pyenv editable install
    (``cwd: __dirname``), so they executed whatever feature branch dev happened to be
    on — a version-skew hazard against the shared ``library.db``. They now run the prod
    clone binary + cwd with the canonical config dir passed explicitly.

    Args:
        app_name: Name of the app under test.
    """
    apps = _parse_ecosystem_apps(_ECOSYSTEM_PATH)
    app = _get_app_by_name(apps, app_name)
    assert app.get("script") == _PROD_BIN, (
        f"{app_name}: script must be the prod-clone venv binary, got {app.get('script')!r}"
    )
    assert app.get("cwd") == _PROD_CLONE, f"{app_name}: cwd must be the prod clone, got {app.get('cwd')!r}"
    assert app.get("PERSONALSCRAPER_CONFIG") == _CANONICAL_CONFIG, (
        f"{app_name}: PERSONALSCRAPER_CONFIG must be the canonical config dir, "
        f"got {app.get('PERSONALSCRAPER_CONFIG')!r}"
    )


def test_no_app_runs_from_the_dev_checkout() -> None:
    """ENV-SEP invariant: no PM2 app runs from the dev checkout.

    Guards against a regression that re-binds any app to the pyenv editable binary
    (``~/.pyenv/.../personalscraper``) or ``cwd: __dirname`` / the dev checkout path —
    which would execute an in-flight feature branch against the shared ``library.db``.
    """
    apps = _parse_ecosystem_apps(_ECOSYSTEM_PATH)
    for app in apps:
        name = app["name"]
        cwd = str(app.get("cwd", ""))
        script = str(app.get("script", ""))
        assert cwd != "__dirname", f"{name}: cwd must not be __dirname (the dev checkout)"
        assert "/dev/PersonalScraper" not in cwd, f"{name}: cwd must not be under the dev checkout, got {cwd!r}"
        assert ".pyenv" not in script, f"{name}: script must not be the pyenv editable binary, got {script!r}"


def test_no_app_config_points_inside_a_git_worktree() -> None:
    """Invariant: no PM2 app's PERSONALSCRAPER_CONFIG may point inside an ANCESTOR git working tree.

    This is the REAL invariant (DESIGN §3.4) — after relocation, the canonical
    config at ~/.torrentmate/config is outside every working tree by construction.
    The canonical dir's OWN .git is the sanctioned mini-repo (D3) and is explicitly
    excluded by the predicate (ancestor-only walk).  If any app still points at a
    path inside a checkout, the pre-relocation boot-break vector is still active
    for that app.
    """
    from personalscraper.verify.config_home import _is_inside_worktree

    apps = _parse_ecosystem_apps(_ECOSYSTEM_PATH)
    violations: list[tuple[str, str]] = []
    for app in apps:
        config_path = app.get("PERSONALSCRAPER_CONFIG")
        if config_path is None:
            continue
        path = Path(str(config_path))
        if _is_inside_worktree(path):
            violations.append((str(app["name"]), str(path)))
    assert violations == [], (
        f"{len(violations)} app(s) have PERSONALSCRAPER_CONFIG inside a git working tree: {violations}"
    )


def test_every_engine_app_names_prod_explicitly() -> None:
    """Invariant: every prod app that runs the ``personalscraper`` binary sets ``PERSONALSCRAPER_ENV=prod``.

    An unset variable is refused (never read as prod), so an app that forgot it would fail
    closed at its next start. The preprod's apps name ``staging`` instead.
    """
    apps = _parse_ecosystem_apps(_ECOSYSTEM_PATH)
    engine_apps = [
        app
        for app in apps
        if str(app.get("script", "")).endswith("/bin/personalscraper") and str(app["name"]) not in _PREPROD_APP_NAMES
    ]
    assert engine_apps, "no app runs the personalscraper binary: the parser drifted"
    missing = [str(app["name"]) for app in engine_apps if app.get("PERSONALSCRAPER_ENV") != "prod"]
    assert missing == [], f"app(s) that do not set PERSONALSCRAPER_ENV=prod: {missing}"


# ---------------------------------------------------------------------------
# Tests — watch daemon specifics
# ---------------------------------------------------------------------------


def test_watch_app_args() -> None:
    """``personalscraper-watch`` must have ``args: "watch"``."""
    apps = _parse_ecosystem_apps(_ECOSYSTEM_PATH)
    watch = _get_app_by_name(apps, "personalscraper-watch")
    assert watch.get("args") == "watch", f"watch app: expected args 'watch', got {watch.get('args')!r}"


def test_watch_app_autorestart_true() -> None:
    """``personalscraper-watch`` must have ``autorestart: true``."""
    apps = _parse_ecosystem_apps(_ECOSYSTEM_PATH)
    watch = _get_app_by_name(apps, "personalscraper-watch")
    assert watch.get("autorestart") is True, f"watch app: expected autorestart=true, got {watch.get('autorestart')!r}"


def test_watch_app_no_cron_restart() -> None:
    """``personalscraper-watch`` must NOT have ``cron_restart`` (it is a daemon)."""
    apps = _parse_ecosystem_apps(_ECOSYSTEM_PATH)
    watch = _get_app_by_name(apps, "personalscraper-watch")
    assert "cron_restart" not in watch, "watch app must not have cron_restart (it is a daemon, not a cron job)"


def test_watch_app_has_kill_timeout_30000() -> None:
    """``personalscraper-watch`` must have ``kill_timeout: 30000`` for graceful SIGTERM shutdown.

    The 30 s grace window covers the 1 s interruptible-sleep slice granularity
    plus the ``finally`` block (context close + shutdown log) before PM2
    escalates to SIGKILL.
    """
    apps = _parse_ecosystem_apps(_ECOSYSTEM_PATH)
    watch = _get_app_by_name(apps, "personalscraper-watch")
    assert watch.get("kill_timeout") == 30000, (
        f"watch app: expected kill_timeout=30000, got {watch.get('kill_timeout')!r}"
    )


# ---------------------------------------------------------------------------
# Tests — full-scan cron specifics
# ---------------------------------------------------------------------------
#
# `full` is the ONLY mode that retires a file the filesystem no longer has: miss
# strikes are raised there alone, and three of them tombstone a row. Nothing
# scheduled it until 2026-09-04, so rows for paths deleted or renamed months ago
# sat in the index indefinitely. Each argument below is a decision, and each is
# pinned because losing it silently un-does the schedule.


@pytest.mark.parametrize("app_name", sorted(_SCHEDULED_JOB_NAMES))
def test_scheduled_job_runs_on_the_self_managed_loop(app_name: str) -> None:
    """A scheduled job never uses PM2's ``cron_restart``: it is one long-lived ``schedule`` loop.

    PM2 6.0.8's ``cron_restart`` ticks twice around a boundary (10:59:59 then 11:00:00)
    and the second tick SIGINT-kills the run the first started — 25 health-check, 4
    search, 4 grab and 1 follow-detect runs were cut on 2026-10-02. The loop
    (``personalscraper schedule``) fires once per boundary and never while a run is going,
    so PM2 only keeps it alive (``autorestart: true``) and must not also schedule it.

    Args:
        app_name: Name of the scheduled app under test.
    """
    apps = _parse_ecosystem_apps(_ECOSYSTEM_PATH)
    app = _get_app_by_name(apps, app_name)
    assert "cron_restart" not in app, f"{app_name}: cron_restart double-ticks and kills the run it started"
    assert app.get("autorestart") is True, f"{app_name}: the loop must be kept alive (autorestart=true)"
    assert app.get("restart_delay") == 60000, f"{app_name}: a loop that dies at start must not spin"
    assert app.get("kill_timeout") == 30000, f"{app_name}: stop must let the running job finish its shutdown"
    cron, job = _job_schedule(app)
    assert _is_valid_cron_5field(cron), f"{app_name}: '{cron}' is not a valid 5-field cron expression"
    assert job, f"{app_name}: no job after '--'"


def test_index_full_app_cron_is_valid_5field_on_monday() -> None:
    """Monday small hours: the walk ends long before 03:00, and 05:00 reclaims its memory.

    Measured 2026-09-04: 22 min 00 over 97 672 files. Starting at 01:00 leaves
    1 h 38 before ``follow-detect``, and the weekly 05:00 reboot reclaims the wired
    memory the walk grows — which is why Monday beats Sunday evening.
    """
    apps = _parse_ecosystem_apps(_ECOSYSTEM_PATH)
    full = _get_app_by_name(apps, "personalscraper-index-full")
    cron, _ = _job_schedule(full)
    assert _is_valid_cron_5field(cron), f"index-full app: cron '{cron}' is not a valid 5-field expression"
    fields = cron.strip().split()
    assert fields[4] == "1", f"index-full app: day-of-week must be Monday (1), got '{fields[4]}'"
    assert fields[1] == "1", f"index-full app: hour must be 01, got '{fields[1]}'"


def test_index_full_app_runs_without_a_time_budget() -> None:
    """``--no-budget`` is load-bearing, not decoration.

    The walk takes 22 min against the 1800 s default — a 27 % margin, and a slower
    night would truncate it. A truncated walk no longer strikes anything (the
    run-level guard in ``library_index_command``), so the failure mode is a wasted
    pass rather than a false tombstone; but a pass that completes is the entire
    point of scheduling one.
    """
    apps = _parse_ecosystem_apps(_ECOSYSTEM_PATH)
    full = _get_app_by_name(apps, "personalscraper-index-full")
    args = " ".join(_job_schedule(full)[1])
    assert isinstance(args, str), f"index-full args must be str, got {type(args)}"
    assert "library-index" in args, f"index-full app: args must contain 'library-index', got {args!r}"
    assert "--mode full" in args, f"index-full app: args must contain '--mode full', got {args!r}"
    assert "--no-budget" in args, (
        f"index-full app: args must contain '--no-budget' — the 1800 s default would "
        f"truncate a 22-minute walk on a slow night. Got {args!r}"
    )


def test_index_full_app_waits_for_the_writer_lock() -> None:
    """The watch daemon's post-dispatch scans hold the indexer lock at unpredictable times.

    With the default ``--wait-for-lock 0`` the weekly run would abandon rather than
    wait, and a week's retirement would be skipped in silence.
    """
    apps = _parse_ecosystem_apps(_ECOSYSTEM_PATH)
    full = _get_app_by_name(apps, "personalscraper-index-full")
    args = " ".join(_job_schedule(full)[1])
    assert "--wait-for-lock" in args, f"index-full app: args must contain '--wait-for-lock', got {args!r}"
    waited = int(args.split("--wait-for-lock", 1)[1].split()[0])
    assert waited > 0, f"index-full app: --wait-for-lock must be > 0 (0 abandons on a busy lock), got {waited}"


# ---------------------------------------------------------------------------
# Tests — enrich cron specifics
# ---------------------------------------------------------------------------


def test_enrich_app_cron_is_valid_5field_with_sunday() -> None:
    """``personalscraper-index-enrich`` cron must be valid 5-field with Sunday (0/7)."""
    apps = _parse_ecosystem_apps(_ECOSYSTEM_PATH)
    enrich = _get_app_by_name(apps, "personalscraper-index-enrich")
    cron, _ = _job_schedule(enrich)
    assert _is_valid_cron_5field(cron), f"enrich app: cron '{cron}' is not a valid 5-field cron expression"
    dow = cron.strip().split()[4]
    assert dow in ("0", "7"), f"enrich app: cron day-of-week must be Sunday (0 or 7), got '{dow}'"


def test_enrich_app_args_contains_mode_enrich() -> None:
    """``personalscraper-index-enrich`` args must contain ``library-index --mode enrich``."""
    apps = _parse_ecosystem_apps(_ECOSYSTEM_PATH)
    enrich = _get_app_by_name(apps, "personalscraper-index-enrich")
    args = " ".join(_job_schedule(enrich)[1])
    assert isinstance(args, str), f"enrich args must be str, got {type(args)}"
    assert "library-index" in args, f"enrich app: args must contain 'library-index', got {args!r}"
    assert "--mode enrich" in args, f"enrich app: args must contain '--mode enrich', got {args!r}"


# ---------------------------------------------------------------------------
# Tests — backfill cron specifics
# ---------------------------------------------------------------------------


def test_backfill_app_cron_is_valid_5field_with_sunday() -> None:
    """``personalscraper-backfill-ids`` cron must be valid 5-field with Sunday (0/7)."""
    apps = _parse_ecosystem_apps(_ECOSYSTEM_PATH)
    backfill = _get_app_by_name(apps, "personalscraper-backfill-ids")
    cron, _ = _job_schedule(backfill)
    assert _is_valid_cron_5field(cron), f"backfill app: cron '{cron}' is not a valid 5-field cron expression"
    dow = cron.strip().split()[4]
    assert dow in ("0", "7"), f"backfill app: cron day-of-week must be Sunday (0 or 7), got '{dow}'"


def test_backfill_app_args_contains_backfill() -> None:
    """``personalscraper-backfill-ids`` args must contain ``library-backfill-ids``."""
    apps = _parse_ecosystem_apps(_ECOSYSTEM_PATH)
    backfill = _get_app_by_name(apps, "personalscraper-backfill-ids")
    args = " ".join(_job_schedule(backfill)[1])
    assert isinstance(args, str), f"backfill args must be str, got {type(args)}"
    assert "library-backfill-ids" in args, f"backfill app: args must contain 'library-backfill-ids', got {args!r}"


# ---------------------------------------------------------------------------
# Tests — follow-detect + grab cron specifics (Follow D3 auto-download)
# ---------------------------------------------------------------------------


def test_follow_detect_app_is_valid_cron_job() -> None:
    """``personalscraper-follow-detect`` runs ``follow detect`` on a valid cron."""
    apps = _parse_ecosystem_apps(_ECOSYSTEM_PATH)
    app = _get_app_by_name(apps, "personalscraper-follow-detect")
    assert _job_schedule(app)[1] == ["follow", "detect"], f"expected job 'follow detect', got {app.get('args')!r}"
    cron, _ = _job_schedule(app)
    assert _is_valid_cron_5field(cron), f"invalid cron {cron!r}"


def test_grab_app_is_valid_cron_job() -> None:
    """``personalscraper-grab`` runs ``grab`` on a valid cron (twice daily)."""
    apps = _parse_ecosystem_apps(_ECOSYSTEM_PATH)
    app = _get_app_by_name(apps, "personalscraper-grab")
    assert _job_schedule(app)[1] == ["grab"], f"expected job 'grab', got {app.get('args')!r}"
    cron, _ = _job_schedule(app)
    assert _is_valid_cron_5field(cron), f"invalid cron {cron!r}"


def test_search_app_is_valid_cron_job() -> None:
    """``personalscraper-search`` runs ``search`` on a valid cron (twice daily, 10 past)."""
    apps = _parse_ecosystem_apps(_ECOSYSTEM_PATH)
    app = _get_app_by_name(apps, "personalscraper-search")
    assert _job_schedule(app)[1] == ["search"], f"expected job 'search', got {app.get('args')!r}"
    cron, _ = _job_schedule(app)
    assert _is_valid_cron_5field(cron), f"invalid cron {cron!r}"


def test_seed_sweep_app_is_hourly_and_off_the_acquisition_window() -> None:
    """``personalscraper-seed-sweep`` runs ``seed sweep`` hourly at :45.

    Hourly because the floors are days long and the release needs the torrent
    absent over two passes; minute 45 because the acquisition crons fire at
    :00/:10/:20 of 03h and 15h and the health check at :15.
    """
    apps = _parse_ecosystem_apps(_ECOSYSTEM_PATH)
    app = _get_app_by_name(apps, "personalscraper-seed-sweep")
    cron, job = _job_schedule(app)
    assert job == ["seed", "sweep"], f"expected job 'seed sweep', got {app.get('args')!r}"
    assert cron == "45 * * * *", f"expected hourly at :45, got {cron!r}"


# ---------------------------------------------------------------------------
# Tests — autodeploy poller (torrentmate-autodeploy)
# ---------------------------------------------------------------------------


def test_autodeploy_app_runs_poller_via_bash() -> None:
    """``torrentmate-autodeploy`` runs the poller under ``/bin/bash``, autorestart, 60 s backoff.

    It is a shell script (not the Python CLI), so its ``interpreter`` is
    ``/bin/bash`` rather than ``none``; it is a resilient daemon (autorestart,
    no cron) with a 60 s ``restart_delay`` so a persistent failure cannot
    hot-loop PM2.
    """
    apps = _parse_ecosystem_apps(_ECOSYSTEM_PATH)
    app = _get_app_by_name(apps, "torrentmate-autodeploy")
    script = app.get("script", "")
    assert isinstance(script, str) and script.endswith("scripts/autodeploy-poll.sh"), (
        f"autodeploy script must be scripts/autodeploy-poll.sh, got {script!r}"
    )
    assert app.get("interpreter") == "/bin/bash", (
        f"autodeploy interpreter must be '/bin/bash', got {app.get('interpreter')!r}"
    )
    assert app.get("cwd") == _APP_CLONE, f"autodeploy cwd must be v1's clone ({_APP_CLONE}), got {app.get('cwd')!r}"
    assert app.get("autorestart") is True, f"autodeploy must have autorestart=true, got {app.get('autorestart')!r}"
    assert app.get("restart_delay") == 60000, (
        f"autodeploy restart_delay must be 60000, got {app.get('restart_delay')!r}"
    )
    assert "cron_restart" not in app, "autodeploy is a daemon, not a cron job"


# ---------------------------------------------------------------------------
# Tests — web apps run from their per-clone deploy checkouts (DESIGN §6)
# ---------------------------------------------------------------------------


def test_web_apps_run_from_their_deploy_clones() -> None:
    """v0's and the preprod's web apps run from their own clone venv + cwd.

    Prod (``torrentmate-web``) serves 8710 from ``~/deploy/torrentmate`` on the canonical
    config dir (DESIGN §6); staging (``torrentmate-web-staging``) serves v1 on 8711
    from ``~/staging/torrentmate`` — the preprod's web, on the
    preprod's own config (:func:`test_preprod_apps_run_in_the_staging_environment`). Each
    uses its OWN venv's ``personalscraper`` binary (per-clone isolation) and a 30 s
    ``kill_timeout`` for graceful uvicorn shutdown.
    """
    apps = _parse_ecosystem_apps(_ECOSYSTEM_PATH)

    prod = _get_app_by_name(apps, "torrentmate-web")
    assert prod.get("script") == _PROD_BIN, (
        f"prod script must be the deploy-clone venv binary, got {prod.get('script')!r}"
    )
    assert prod.get("cwd") == _PROD_CLONE, f"prod cwd must be the deploy clone, got {prod.get('cwd')!r}"
    assert prod.get("args") == "web", f"prod args must be 'web', got {prod.get('args')!r}"
    assert prod.get("autorestart") is True, "prod web app must autorestart"
    assert prod.get("kill_timeout") == 30000, f"prod kill_timeout must be 30000, got {prod.get('kill_timeout')!r}"

    staging = _get_app_by_name(apps, "torrentmate-web-staging")
    assert staging.get("script") == _STAGING_BIN, (
        f"staging script must be the staging-clone venv binary, got {staging.get('script')!r}"
    )
    assert staging.get("cwd") == _STAGING_CLONE, f"staging cwd must be the staging clone, got {staging.get('cwd')!r}"
    served = f"{_STAGING_CLONE}/personalscraper/build_stamp/interface"
    assert staging.get("args") == f"web serve-v1 --port 8711 --interface {served}", (
        f"staging must serve v1 and its published interface on 8711, got {staging.get('args')!r}"
    )
    assert staging.get("autorestart") is True, "staging web app must autorestart"
    assert staging.get("kill_timeout") == 30000, (
        f"staging kill_timeout must be 30000, got {staging.get('kill_timeout')!r}"
    )

    # The parser flattens nested env keys, so PERSONALSCRAPER_CONFIG surfaces as a
    # top-level app key.
    assert prod.get("PERSONALSCRAPER_CONFIG") == _CANONICAL_CONFIG, (
        f"torrentmate-web: PERSONALSCRAPER_CONFIG must point at the canonical config dir, "
        f"got {prod.get('PERSONALSCRAPER_CONFIG')!r}"
    )


@pytest.mark.parametrize("app_name", [_APP_WEB, _APP_SUPERVISOR])
def test_v1_production_apps_run_beside_v0(app_name: str) -> None:
    """v1's production apps share nothing with v0's: their clone, venv, overlay and secrets file.

    Args:
        app_name: The app under test.
    """
    app = _get_app_by_name(_parse_ecosystem_apps(_ECOSYSTEM_PATH), app_name)
    assert app.get("script") == _APP_BIN
    assert app.get("cwd") == _APP_CLONE
    assert app.get("PERSONALSCRAPER_ENV") == "prod"
    assert app.get("PERSONALSCRAPER_CONFIG") == _APP_CONFIG
    assert app.get("PERSONALSCRAPER_ENV_FILE") == _APP_ENV_FILE
    assert app.get("PERSONALSCRAPER_LANG") == "fr"
    assert app.get("autorestart") is True
    assert app.get("kill_timeout") == 30000


def test_v1_production_web_serves_the_published_interface_on_8710() -> None:
    """The web serves v1 and the published application on v0's port; a restart asked there takes both."""
    app = _get_app_by_name(_parse_ecosystem_apps(_ECOSYSTEM_PATH), _APP_WEB)
    served = f"{_APP_CLONE}/personalscraper/build_stamp/interface"
    assert app.get("args") == f"web serve-v1 --port 8710 --interface {served}"
    assert app.get("PERSONALSCRAPER_PM2_NAME") == _APP_WEB
    assert app.get("PERSONALSCRAPER_PM2_SUPERVISOR") == _APP_SUPERVISOR


def test_v1_production_supervisor_is_a_supervise_daemon() -> None:
    """The one authority of v1's production, restarted like the preprod's."""
    app = _get_app_by_name(_parse_ecosystem_apps(_ECOSYSTEM_PATH), _APP_SUPERVISOR)
    assert app.get("args") == "supervise"
    assert app.get("restart_delay") == 5000
    assert app.get("max_restarts") == 10


def test_home_is_the_home_folder() -> None:
    """The ``${HOME}`` the parser fills is node's ``os.homedir()``, bound once."""
    clean = _strip_js_comments(_ECOSYSTEM_PATH.read_text())
    assert re.findall(r"\bHOME\s*=[^=].*", clean) == ['HOME = require("os").homedir();']


# ---------------------------------------------------------------------------
# Tests — language of the engine processes
# ---------------------------------------------------------------------------


def test_engine_apps_speak_french_explicitly() -> None:
    """Every ``personalscraper-*`` app (watch daemon + scheduled jobs) pins ``PERSONALSCRAPER_LANG: "fr"``.

    The operator reads French, but the engine's default language is English
    (``DEFAULT_LANGUAGE`` in ``personalscraper/i18n/__init__.py``). The processes used to
    inherit ``LANG=fr_FR.UTF-8`` from the PM2 daemon; a PM2 started without ``LANG`` would
    have switched his messages to English silently, so the language is set explicitly.

    Out of scope here: ``torrentmate-web`` / ``torrentmate-web-staging`` (the next test pins
    them, for the language a new account starts in) and ``torrentmate-autodeploy`` (a bash
    poller, no engine messages).
    """
    apps = _parse_ecosystem_apps(_ECOSYSTEM_PATH)
    engine_apps = [a for a in apps if str(a["name"]).startswith("personalscraper-")]
    assert engine_apps, "no personalscraper-* app parsed — the guard would pass vacuously"
    offenders = {
        str(a["name"]): a.get("PERSONALSCRAPER_LANG") for a in engine_apps if a.get("PERSONALSCRAPER_LANG") != "fr"
    }
    assert offenders == {}, f'apps without PERSONALSCRAPER_LANG: "fr" in env: {offenders}'


def test_web_apps_create_accounts_in_french_explicitly() -> None:
    """``torrentmate-web`` and ``torrentmate-web-staging`` pin ``PERSONALSCRAPER_LANG: "fr"``.

    The operator, 2026-10-05: a NEW account starts in the project's configured language, French
    here. Accounts are created in the web process (Comptes, a first Plex sign-in), which reads
    that language from ``PERSONALSCRAPER_LANG`` and otherwise from the PM2 daemon's ``LANG`` —
    English the day the daemon starts without it. So the language is set explicitly, as on the
    engine apps.
    """
    apps = {str(a["name"]): a for a in _parse_ecosystem_apps(_ECOSYSTEM_PATH)}
    web_apps = ("torrentmate-web", "torrentmate-web-staging")
    assert all(name in apps for name in web_apps), "a web app is not parsed — the guard would pass vacuously"
    offenders = {name: apps[name].get("PERSONALSCRAPER_LANG") for name in web_apps}
    assert offenders == dict.fromkeys(web_apps, "fr"), f'web apps without PERSONALSCRAPER_LANG: "fr": {offenders}'


def test_the_preprod_web_names_its_own_two_apps_for_a_restart() -> None:
    """The restart asked in the preprod's interface names the preprod's web and supervisor, no other (K8, O-9)."""
    apps = {str(a["name"]): a for a in _parse_ecosystem_apps(_ECOSYSTEM_PATH)}
    web = apps["torrentmate-web-staging"]
    assert web.get("PERSONALSCRAPER_PM2_NAME") == "torrentmate-web-staging"
    supervisor = apps[str(web.get("PERSONALSCRAPER_PM2_SUPERVISOR"))]
    assert supervisor.get("args") == "supervise"
    assert supervisor.get("PERSONALSCRAPER_ENV") == "staging"


# ---------------------------------------------------------------------------
# Tests — cross-cutting invariants (daemon vs cron segregation)
# ---------------------------------------------------------------------------


def test_no_app_uses_pm2_cron_restart() -> None:
    """No app of the file may carry ``cron_restart`` — PM2's cron fires twice and kills the run."""
    apps = _parse_ecosystem_apps(_ECOSYSTEM_PATH)
    offenders = [str(a["name"]) for a in apps if "cron_restart" in a]
    assert offenders == [], f"apps on PM2's double-ticking cron_restart: {offenders}"


def test_scheduled_jobs_are_exactly_the_schedule_apps() -> None:
    """Every app running ``schedule`` is a known job and every known job runs ``schedule``."""
    apps = _parse_ecosystem_apps(_ECOSYSTEM_PATH)
    scheduled = {str(a["name"]) for a in apps if str(a.get("args", "")).startswith("schedule ")}
    assert scheduled == _SCHEDULED_JOB_NAMES, f"scheduled apps drifted: {sorted(scheduled ^ _SCHEDULED_JOB_NAMES)}"


def test_daemon_apps_do_not_have_cron_restart() -> None:
    """Any app with ``autorestart: true`` must NOT have ``cron_restart``."""
    apps = _parse_ecosystem_apps(_ECOSYSTEM_PATH)
    for app in apps:
        if app.get("autorestart") is True:
            name = app["name"]
            assert "cron_restart" not in app, f"{name}: daemon must not have cron_restart"


# ---------------------------------------------------------------------------
# Tests — the preprod (the ``staging`` environment, k2-prep DESIGN § 3.5)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("app_name", sorted(_PREPROD_APP_NAMES))
def test_preprod_apps_run_in_the_staging_environment(app_name: str) -> None:
    """Every preprod app runs the staging clone in ``staging``, on its own overlay and secrets.

    ``PERSONALSCRAPER_ENV=staging`` picks the ``-staging`` stores and arms the isolation
    guard; ``PERSONALSCRAPER_CONFIG`` names the preprod's overlay; ``PERSONALSCRAPER_ENV_FILE``
    keeps the canonical ``.env`` beside prod's overlay — prod's Healthchecks and
    web secret — out of reach (k2-prep DESIGN § 2.2). The read-only role of the retired
    :8711 clone is gone: the preprod writes, inside its own roots.

    Args:
        app_name: Name of the preprod app under test.
    """
    app = _get_app_by_name(_parse_ecosystem_apps(_ECOSYSTEM_PATH), app_name)
    assert app.get("script") == _STAGING_BIN, f"{app_name}: script must be the staging venv binary"
    assert app.get("cwd") == _STAGING_CLONE, f"{app_name}: cwd must be the staging clone"
    assert app.get("PERSONALSCRAPER_ENV") == "staging", f"{app_name}: must run in the staging environment"
    assert app.get("PERSONALSCRAPER_CONFIG") == _PREPROD_CONFIG, f"{app_name}: must read the preprod overlay"
    assert app.get("PERSONALSCRAPER_ENV_FILE") == _PREPROD_ENV_FILE, f"{app_name}: must read the preprod secrets"
    assert "PERSONALSCRAPER_WEB_ROLE" not in app, f"{app_name}: the read-only staging role is retired"
    assert app.get("PERSONALSCRAPER_LANG") == "fr", f"{app_name}: the operator's language is pinned"


def test_preprod_watcher_runs_scoped_from_the_staging_clone() -> None:
    """The preprod's watcher is the ``supervise`` daemon of the staging clone, in ``staging`` on its overlay.

    The supervisor absorbs the watcher (its poll runs inside it), so the preprod runs the
    supervisor alone under the watcher's app name; ``watch`` stays the one-line rollback.
    It reads the preprod overlay's client scope (its own qBittorrent category) and writes into
    the preprod's roots: it must never run on prod's config or from prod's clone, or it would
    triage prod's torrents. Like prod's watcher it is a daemon, not a ``schedule`` loop.
    """
    app = _get_app_by_name(_parse_ecosystem_apps(_ECOSYSTEM_PATH), _PREPROD_WATCH)
    assert app.get("script") == _STAGING_BIN
    assert app.get("args") == "supervise"
    assert app.get("cwd") == _STAGING_CLONE
    assert app.get("PERSONALSCRAPER_ENV") == "staging"
    assert app.get("PERSONALSCRAPER_CONFIG") == _PREPROD_CONFIG
    assert app.get("PERSONALSCRAPER_ENV_FILE") == _PREPROD_ENV_FILE
    assert app.get("autorestart") is True
    assert app.get("restart_delay") == 5000
    assert app.get("max_restarts") == 10
    assert app.get("kill_timeout") == 30000


@pytest.mark.parametrize("app_name", [_PREPROD_WATCH, _APP_SUPERVISOR])
def test_preprod_supervisor_restart_leaves_its_workers_running(app_name: str) -> None:
    """A restart of a supervisor signals the supervisor alone, never the run it started.

    The supervisor starts each run in a detached worker that must outlive it, so that the next
    supervisor adopts the running request. PM2 kills an app's whole process tree by default
    (``treekill``): its stop signal also reached the worker, a child of the supervisor, and a
    ``pm2 restart`` of the preprod's supervisor ended the run it was carrying. Only
    ``treekill: false`` keeps a deploy or a restart from killing the run in flight.

    Args:
        app_name: The supervisor's app.
    """
    app = _get_app_by_name(_parse_ecosystem_apps(_ECOSYSTEM_PATH), app_name)
    assert app.get("treekill") is False


@pytest.mark.parametrize("app_name", [_PREPROD_WATCH, _APP_SUPERVISOR])
def test_preprod_supervisor_is_left_stopped_by_a_refused_library_migration(app_name: str) -> None:
    """PM2 leaves a supervisor stopped on the exit code of a library store that restarting cannot fix.

    A failed script, a newer or a corrupt store makes the supervisor exit with that code at boot;
    restarting it would take a snapshot of the store and restore it over the live file at every try.
    A lock held past the wait exits 1 and stays restarted.

    Args:
        app_name: The supervisor's app.
    """
    from personalscraper.commands.supervise import LIBRARY_REFUSED_EXIT

    block = re.search(
        r'name:\s*"' + re.escape(app_name) + r'".*?\n    \}',
        _strip_js_comments(_ECOSYSTEM_PATH.read_text()),
        re.DOTALL,
    )
    assert block is not None
    stop_codes = re.search(r"stop_exit_codes\s*:\s*\[([\d,\s]*)\]", block.group(0))
    assert stop_codes is not None, "the supervisor's entry lists the exit codes PM2 must not restart"
    assert LIBRARY_REFUSED_EXIT in [int(code) for code in stop_codes.group(1).split(",") if code.strip()]
    assert 1 not in [int(code) for code in stop_codes.group(1).split(",") if code.strip()]


def _week_minutes(cron: str) -> set[tuple[int, int, int]]:
    """List the minutes of a week a cron fires at, expanded by the scheduler's own parser.

    Wildcards, ranges and steps are expanded, so ``15 * * * *`` and ``15 3 * * *`` share
    03:15. Day of month and month are not judged: every job of the file leaves them ``*``
    (asserted), so a clash is a weekday, an hour and a minute in common.

    Args:
        cron: A five-field cron expression.

    Returns:
        Its ``(weekday, hour, minute)`` firings, Sunday = 0.
    """
    minutes, hours, days, months, weekdays = scheduler_parse(cron)
    assert (days, months) == scheduler_parse("* * * * *")[2:4], f"{cron!r}: a day of month or month is set"
    return {(w, h, m) for w in weekdays for h in hours for m in minutes}


@pytest.mark.parametrize(
    ("prod", "preprod"),
    [("15 * * * *", "15 3 * * *"), ("0 1 * * 1", "0 1 * * *"), ("*/15 * * * *", "45 2 * * 3")],
)
def test_a_wildcard_clash_is_seen(prod: str, preprod: str) -> None:
    """Two crons that fire in the same minute clash, whatever wildcard or step either writes.

    Args:
        prod: A prod job's cron.
        preprod: A preprod job's cron firing at one of its minutes.
    """
    assert _week_minutes(prod) & _week_minutes(preprod)


# The jobs whose preprod times k2-prep DESIGN § 3.5 set. The four the preprod gained with the
# application's scheduler run half an hour after prod's (K8, O-10 A) and are not judged here.
_PREPROD_OFFSET_JOBS = (
    JobId.INDEX_FULL,
    JobId.FOLLOW_DETECT,
    JobId.SEARCH,
    JobId.GRAB,
    JobId.HEALTH_CHECK,
    JobId.SEED_SWEEP,
    JobId.SEED_PURGE,
)

# The one preprod/prod coincidence the preprod's schedule (k2-prep DESIGN § 3.5) gives:
# its health check at :20 meets prod's grab at 03:20 and 15:20. A light read-only job,
# accepted as written; any other clash is refused.
_ACCEPTED_CLASHES = {(JobId.HEALTH_CHECK, "personalscraper-grab")}


def test_no_preprod_cron_fires_with_a_prod_cron() -> None:
    """No preprod job shares a firing minute with a prod job — the offsets are the load bound.

    Prod's times are its PM2 apps', the preprod's the job catalogue's. Save the clashes
    ``_ACCEPTED_CLASHES`` names, which must still occur: an allowance that no longer matches
    is stale and fails too.
    """
    apps = _parse_ecosystem_apps(_ECOSYSTEM_PATH)
    prod_fires = {name: _week_minutes(_job_schedule(_get_app_by_name(apps, name))[0]) for name in _SCHEDULED_JOB_NAMES}
    preprod_fires = {job: _week_minutes(JOBS[job].staging_cron) for job in _PREPROD_OFFSET_JOBS}

    clashes = {
        (preprod, prod): sorted(minutes & prod_fires[prod])
        for preprod, minutes in preprod_fires.items()
        for prod in prod_fires
        if minutes & prod_fires[prod]
    }
    unaccepted = {pair: minutes for pair, minutes in clashes.items() if pair not in _ACCEPTED_CLASHES}
    assert unaccepted == {}, f"preprod jobs firing with a prod job: {unaccepted}"
    stale = _ACCEPTED_CLASHES - set(clashes)
    assert stale == set(), f"accepted clashes that no longer occur: {stale}"


def test_only_preprod_apps_name_the_staging_environment() -> None:
    """Prod's apps name ``prod``; only the preprod's say ``staging``."""
    apps = _parse_ecosystem_apps(_ECOSYSTEM_PATH)
    staging = {str(a["name"]) for a in apps if a.get("PERSONALSCRAPER_ENV") == "staging"}
    others = {
        str(a["name"]): a["PERSONALSCRAPER_ENV"]
        for a in apps
        if a.get("PERSONALSCRAPER_ENV") not in (None, "prod", "staging")
    }
    assert staging == _PREPROD_APP_NAMES
    assert others == {}, f"apps naming another environment: {others}"


def _deploy_only_list(script: str) -> set[str]:
    """Read the app names a deploy script passes to its ``pm2 startOrRestart ... --only`` lines.

    Each list is either written on its pm2 line or held in a shell variable the line expands.

    Args:
        script: The script's path, relative to the repository root.

    Returns:
        The app names the script starts or restarts.

    Raises:
        AssertionError: The script has no such pm2 line, or a line's variable is unset.
    """
    text = (_REPO_ROOT / script).read_text()
    lines = re.findall(r"pm2 startOrRestart ecosystem\.config\.js --only (\S+)", text)
    assert lines, f"{script}: no 'pm2 startOrRestart ... --only' line"
    names: set[str] = set()
    for line in lines:
        only = line.strip('"')
        variable = re.fullmatch(r"\$\{?(\w+)\}?", only)
        if variable is not None:
            assignment = re.search(rf'^{variable.group(1)}="([^"]*)"', text, re.MULTILINE)
            assert assignment is not None, f"{script}: {only} is never assigned"
            only = assignment.group(1)
        names |= {name for name in re.split(r"[,\s]+", only) if name}
    return names


def test_prod_deploy_never_starts_a_preprod_app() -> None:
    """``deploy.sh`` (prod) restarts v1's web and supervisor — never v0's, never an app of the preprod."""
    names = _deploy_only_list("scripts/deploy.sh")
    assert names == {_APP_WEB, _APP_SUPERVISOR}
    assert not names & _PREPROD_APP_NAMES


def test_staging_deploy_starts_exactly_the_preprod_apps() -> None:
    """``start-preprod.sh`` (the staging deploy's PM2 step) names every preprod app, and never one of prod's.

    A staging deploy installs new code: the preprod's supervisor must pick it up with its
    web, and nothing of prod may move. Which of them a deploy starts is
    ``tests/scripts/test_start_preprod.py``'s.
    """
    text = (_REPO_ROOT / "scripts" / "start-preprod.sh").read_text()

    def assigned(variable: str) -> set[str]:
        """Read the app names a shell variable of the script holds.

        Args:
            variable: The variable's name.

        Returns:
            The comma-separated names it is assigned.
        """
        assignment = re.search(rf'^{variable}="([^"]*)"', text, re.MULTILINE)
        assert assignment is not None, f"start-preprod.sh: {variable} is never assigned"
        return set(assignment.group(1).split(","))

    web, jobs = assigned("PREPROD_WEB"), assigned("PREPROD_JOBS")
    assert web == {"torrentmate-web-staging"}
    assert jobs == {_PREPROD_WATCH}
    assert web | jobs == _PREPROD_APP_NAMES
