"""Tests for `scripts/start-preprod.sh`, the PM2 step of a staging deploy.

The real script runs in a copy of the repository's `scripts/` with a FAKE `pm2` first on
`PATH` (it logs its arguments and answers `jlist` from a file) and a stub precondition
check (it prints what the test says is missing). Nothing reaches the machine's PM2.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from tests.indexer.test_ecosystem import _PREPROD_APP_NAMES

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "start-preprod.sh"
WEB = "torrentmate-web-staging"

_FAKE_PM2 = """#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$PM2_LOG"
if [ "$1" = "jlist" ]; then cat "$PM2_JLIST"; exit 0; fi
if [ "$1" = "startOrRestart" ] && [ -n "${PM2_FAIL_START:-}" ]; then
  echo "[PM2][ERROR] File ecosystem.config.js malformated" >&2
  exit 1
fi
exit 0
"""

# Stands in for scripts/preprod_preconditions.py: prints the lines PREPROD_MISSING holds.
_STUB_CHECK = """import os, sys
missing = [line for line in os.environ.get("PREPROD_MISSING", "").split("|") if line]
for line in missing:
    print(line)
sys.exit(1 if missing else 0)
"""

# Stands in for scripts/supervisor_watch.py: logs its call among pm2's, and fails where told.
_STUB_WATCH = """import os, sys
with open(os.environ["PM2_LOG"], "a") as log:
    log.write("watch " + " ".join(sys.argv[1:]) + "\\n")
if sys.argv[1] in os.environ.get("WATCH_FAILS", "").split(","):
    sys.exit(1)
if sys.argv[1] == "pid":
    print(4242)
if sys.argv[1] == "data-dir":
    print(os.environ["DATA_DIR"])
"""


def _jlist(web_env: dict[str, str] | None) -> str:
    """Render what `pm2 jlist` prints.

    Args:
        web_env: The stored env of the staging web; ``None`` when it is not registered.

    Returns:
        The JSON list of processes.
    """
    apps = [{"name": "torrentmate-web", "pm2_env": {"env": {"PERSONALSCRAPER_CONFIG": "/x"}}}]
    if web_env is not None:
        apps.append({"name": WEB, "pm2_env": {"env": web_env}})
    return json.dumps(apps)


def _run(
    tmp_path: Path,
    *,
    missing: tuple[str, ...] = (),
    web_env: dict[str, str] | None = None,
    fail_start: bool = False,
    watch_fails: str = "",
    marker: bool = False,
    marker_age_s: int = 0,
    dangling_marker: bool = False,
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    """Run the real script against a fake pm2 and a stub precondition check.

    Args:
        tmp_path: Pytest tmp_path fixture value.
        missing: The preconditions the stub reports missing.
        web_env: The staging web's stored env in `pm2 jlist`; ``None`` when unregistered.
        fail_start: Make `pm2 startOrRestart` fail.
        watch_fails: The supervisor watch's commands that fail (comma-separated).
        marker: Put the supervisor-held marker in the data dir the stub watch names.
        marker_age_s: How old the marker's mtime is made, in seconds.
        dangling_marker: Make the marker a symbolic link to nothing (a hold whose target is gone).

    Returns:
        The completed run and the pm2 command lines it issued, in order.
    """
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    shutil.copy(SCRIPT, repo / "scripts" / SCRIPT.name)
    (repo / "scripts" / "preprod_preconditions.py").write_text(_STUB_CHECK, encoding="utf-8")
    (repo / "scripts" / "supervisor_watch.py").write_text(_STUB_WATCH, encoding="utf-8")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    pm2 = bin_dir / "pm2"
    pm2.write_text(_FAKE_PM2, encoding="utf-8")
    pm2.chmod(0o755)
    jlist = tmp_path / "jlist.json"
    jlist.write_text(_jlist(web_env), encoding="utf-8")
    log = tmp_path / "pm2.log"
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    if marker:
        held = data_dir / ".supervisor-held"
        held.write_text("", encoding="utf-8")
        if marker_age_s:
            then = time.time() - marker_age_s
            os.utime(held, (then, then))
    if dangling_marker:
        (data_dir / ".supervisor-held").symlink_to(data_dir / "nowhere")
    env = {
        "DATA_DIR": str(data_dir),
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "HOME": str(tmp_path / "home"),
        "PM2_LOG": str(log),
        "PM2_JLIST": str(jlist),
        "PREPROD_MISSING": "|".join(missing),
        "WATCH_FAILS": watch_fails,
    }
    if fail_start:
        env["PM2_FAIL_START"] = "1"
    done = subprocess.run(
        ["bash", str(repo / "scripts" / SCRIPT.name), sys.executable],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return done, calls


def _started(calls: list[str]) -> set[str]:
    """Read the app names the run passed to its `pm2 startOrRestart ... --only` calls.

    Args:
        calls: The pm2 command lines of a run.

    Returns:
        The app names started or restarted.
    """
    starts = [c.split() for c in calls if c.startswith("startOrRestart ")]
    assert starts, calls
    return {name for words in starts for name in words[words.index("--only") + 1].split(",")}


def test_every_preprod_app_starts_when_the_preprod_is_set_up(tmp_path: Path) -> None:
    """Every precondition holds: the web and the supervisor start, nothing of prod's."""
    done, calls = _run(tmp_path)
    assert done.returncode == 0, done.stderr
    assert _started(calls) == _PREPROD_APP_NAMES
    assert "--update-env" in next(c for c in calls if c.startswith("startOrRestart "))


@pytest.mark.parametrize(
    "missing",
    [
        "the preprod overlay /h/.torrentmate/config-staging does not exist",
        "the preprod secrets file /h/.torrentmate/.env-staging does not exist",
        "the preprod overlay /h/c does not load in 'staging': /h/d/.tm-environment names 'dev'",
        "sandbox root /Volumes/Disk3/tm-preprod has no .tm-preprod-root marker",
    ],
)
def test_a_missing_precondition_starts_the_web_alone_and_says_which(tmp_path: Path, missing: str) -> None:
    """A precondition missing: only the web restarts, and the deploy says loudly which.

    Args:
        tmp_path: Pytest tmp_path fixture value.
        missing: The precondition the check reports missing.
    """
    done, calls = _run(tmp_path, missing=(missing,))
    assert done.returncode == 0, done.stderr
    assert _started(calls) == {WEB}
    assert missing in done.stderr
    assert "NOT STARTED" in done.stderr


def test_a_failed_start_is_reported_with_pm2s_own_words(tmp_path: Path) -> None:
    """`pm2 startOrRestart` failing is reported with its output, never swallowed."""
    done, _ = _run(tmp_path, fail_start=True)
    assert "malformated" in done.stderr
    assert "startOrRestart" in done.stderr


def test_a_stored_read_only_role_deletes_the_web_before_it_starts(tmp_path: Path) -> None:
    """The web's stored env still carries PERSONALSCRAPER_WEB_ROLE: it is deleted, then started.

    PM2 merges the file's env into the stored one on `--update-env`, so a key the file no
    longer sets survives a restart; only a delete clears it.
    """
    done, calls = _run(tmp_path, web_env={"PERSONALSCRAPER_WEB_ROLE": "staging", "PERSONALSCRAPER_CONFIG": "/x"})
    assert done.returncode == 0, done.stderr
    assert f"delete {WEB}" in calls
    assert calls.index(f"delete {WEB}") < next(i for i, c in enumerate(calls) if c.startswith("startOrRestart "))
    assert "PERSONALSCRAPER_WEB_ROLE" in done.stdout + done.stderr


@pytest.mark.parametrize("web_env", [None, {"PERSONALSCRAPER_ENV": "staging"}])
def test_a_web_without_the_role_is_never_deleted(tmp_path: Path, web_env: dict[str, str] | None) -> None:
    """An unregistered web, or one already re-pointed, is restarted in place — never deleted.

    Args:
        tmp_path: Pytest tmp_path fixture value.
        web_env: The web's stored env; ``None`` when it is not registered.
    """
    done, calls = _run(tmp_path, web_env=web_env)
    assert done.returncode == 0, done.stderr
    assert not [c for c in calls if c.startswith("delete")]


def test_the_supervisor_is_restarted_between_two_works_and_checked(tmp_path: Path) -> None:
    """The web restarts at once; the supervisor after the work in progress, then waited for."""
    done, calls = _run(tmp_path)
    assert done.returncode == 0, done.stderr
    web = calls.index(f"startOrRestart ecosystem.config.js --only {WEB} --update-env")
    restart = calls.index("startOrRestart ecosystem.config.js --only personalscraper-preprod-watch --update-env")
    assert web < calls.index("watch idle --timeout 1800") < restart
    assert calls.index("watch back personalscraper-preprod-watch --old-pid 4242 --timeout 120") > restart


def test_a_work_still_running_does_not_hold_the_deploy_for_ever(tmp_path: Path) -> None:
    """Past the wait the restart is made, and said: the work goes on and is adopted."""
    done, calls = _run(tmp_path, watch_fails="idle")
    assert done.returncode == 0, done.stderr
    assert _started(calls) == _PREPROD_APP_NAMES
    assert "still running" in done.stderr


def test_a_supervisor_that_does_not_come_back_fails_the_step(tmp_path: Path) -> None:
    """The deploy is told: the step exits non-zero and names the app."""
    done, _ = _run(tmp_path, watch_fails="back")
    assert done.returncode != 0
    assert "personalscraper-preprod-watch did not come back" in done.stderr


def test_a_web_alone_asks_nothing_of_the_supervisor(tmp_path: Path) -> None:
    """The jobs are not started: nothing is waited for."""
    done, calls = _run(tmp_path, missing=("the preprod secrets file /h/.env does not exist",))
    assert done.returncode == 0, done.stderr
    assert not [c for c in calls if c.startswith("watch ")]


def test_the_supervisor_held_marker_holds_the_supervisor_and_says_how_to_end_the_hold(tmp_path: Path) -> None:
    """The marker: the web restarts as today, the supervisor is asked nothing, status 3 says « held »."""
    done, calls = _run(tmp_path, marker=True)
    assert done.returncode == 3, done.stderr
    assert _started(calls) == {WEB}
    assert not [c for c in calls if "personalscraper-preprod-watch" in c], calls
    assert not [c for c in calls if c.startswith(("watch idle", "watch pid", "watch back"))], calls
    marker = tmp_path / "data" / ".supervisor-held"
    assert "PREPROD SUPERVISOR HELD" in done.stderr
    assert f"rm {marker}" in done.stderr
    assert "pm2 startOrRestart ecosystem.config.js --only personalscraper-preprod-watch --update-env" in done.stderr


@pytest.mark.parametrize(("age_s", "said"), [(0, "0 d 0 h"), (3 * 86400 + 4 * 3600 + 120, "3 d 4 h 2 min")])
def test_a_hold_says_how_old_its_marker_is(tmp_path: Path, age_s: int, said: str) -> None:
    """A forgotten hold is seen at every deploy: the marker's age, from its mtime, is said."""
    done, _ = _run(tmp_path, marker=True, marker_age_s=age_s)
    assert done.returncode == 3, done.stderr
    assert f"held for {said}" in done.stderr, done.stderr


def test_a_marker_that_is_a_dangling_link_still_holds_the_supervisor(tmp_path: Path) -> None:
    """A link to nothing is still a marker someone wrote: the hold stands, the supervisor is left alone."""
    done, calls = _run(tmp_path, dangling_marker=True)
    assert done.returncode == 3, done.stderr
    assert _started(calls) == {WEB}
    assert not [c for c in calls if c.startswith(("watch idle", "watch pid", "watch back"))], calls
    assert not [c for c in calls if "personalscraper-preprod-watch" in c], calls


def test_a_marker_whose_age_cannot_be_read_says_unknown(tmp_path: Path) -> None:
    """A link to nothing has no mtime to read: the hold is said, its age is « unknown », the step ends held."""
    done, _ = _run(tmp_path, dangling_marker=True)
    assert done.returncode == 3, done.stderr
    assert "held for unknown" in done.stderr, done.stderr


def test_a_held_step_that_fails_to_start_the_web_is_a_failure_not_a_hold(tmp_path: Path) -> None:
    """Status 1 wins over 3: the web did not start."""
    done, _ = _run(tmp_path, marker=True, fail_start=True)
    assert done.returncode == 1


def test_without_the_marker_the_step_ends_0_and_starts_the_supervisor(tmp_path: Path) -> None:
    """Nothing changes with no marker: status 0, the supervisor restarted."""
    done, calls = _run(tmp_path)
    assert done.returncode == 0, done.stderr
    assert _started(calls) == _PREPROD_APP_NAMES
    assert "HELD" not in done.stderr


def test_a_data_dir_that_cannot_be_read_touches_no_supervisor(tmp_path: Path) -> None:
    """The marker cannot be looked for: the supervisor is left alone (fail closed) and the step fails."""
    done, calls = _run(tmp_path, watch_fails="data-dir")
    assert done.returncode == 1
    assert _started(calls) == {WEB}
    assert not [c for c in calls if c.startswith(("watch idle", "watch pid", "watch back"))], calls
    assert "data dir cannot be read" in done.stderr


def test_the_staging_deploy_runs_this_step_with_its_venv() -> None:
    """`deploy-staging.sh` hands the PM2 step to this script, with the staging venv's python."""
    text = (ROOT / "scripts" / "deploy-staging.sh").read_text(encoding="utf-8")
    assert 'scripts/start-preprod.sh "$VENV/bin/python"' in text
    assert "pm2 startOrRestart" not in text
