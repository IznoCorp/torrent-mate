"""The two deploy scripts run to their end against throwaway folders.

Each test builds a clone on its branch (with a bare origin), a home holding the environment's
overlay and a venv whose `python` is this suite's, and puts stand-ins for `npm`, `uv`, `pm2` and
`curl` first on `PATH`. The scripts, the publication of the build and the watch of the supervisor
are the real ones. Nothing reaches the machine's PM2, network or disks.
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

from personalscraper.app.store.store import AppStore
from personalscraper.conf import ids as CID
from tests.fixtures.config import CANONICAL_STAGING_DIRS
from tests.scripts.test_supervisor_watch import _lease, _running_work

ROOT = Path(__file__).resolve().parents[2]

#: The files of the repository a deploy runs.
_SCRIPTS = ("deploy.sh", "deploy-staging.sh", "start-preprod.sh", "build-app.sh", "publish-interface.py",
            "supervisor_watch.py")  # fmt: skip

#: `npm`: writes what `build:app` writes, as far as the publication reads it; fails where told.
_NPM = """#!/usr/bin/env bash
printf '%s\\n' "npm $*" >> "$TM_CALLS"
[ "npm $*" = "${TM_FAILS:-}" ] && exit 1
if [ "$1" = "ci" ]; then
  rm -rf node_modules
  mkdir node_modules
fi
if [ "$*" = "run build:app" ]; then
  mkdir -p dist/gate
  echo '<html><head></head></html>' > dist/index.html
  echo '{}' > dist/addresses.json
  echo '{}' > dist/gate/gate.json
fi
exit 0
"""

_UV = """#!/usr/bin/env bash
printf '%s\\n' "uv $*" >> "$TM_CALLS"
[ "uv $1" = "${TM_FAILS:-}" ] && exit 1
exit 0
"""

#: `pm2`: holds the supervisor under the pid the state file holds (4242 before any start). Its start
#: gives it a new one and, unless the test says it does not come back, hands that process the lease,
#: and notes how many works were running then. The web's start may, later, end the work in progress,
#: or stop the supervisor and take its lease away. Its listing holds the environment's web too, online
#: from the clone unless the test says otherwise.
_PM2 = """#!@PYTHON@
import json, os, sqlite3, subprocess, sys, time
from pathlib import Path

calls, state = Path(os.environ["TM_CALLS"]), Path(os.environ["TM_PM2_PID"])
supervisor, app_db = os.environ["TM_SUPERVISOR_APP"], os.environ["TM_APP_DB"]


def note(line):
    with calls.open("a") as log:
        log.write(line + "\\n")


note("pm2 " + " ".join(sys.argv[1:]))
if sys.argv[1] == "jlist":
    if os.environ.get("TM_PM2_UNREADABLE"):
        sys.exit("[PM2][ERROR] connect EPERM")
    if os.environ.get("TM_NOT_HELD") and not state.exists():
        print("[]")
        sys.exit(0)
    pid = int(state.read_text()) if state.exists() else 4242
    status = os.environ.get("TM_SUPERVISOR_STATUS") or ("online" if pid else "stopped")
    if state.with_suffix(".stopped").exists():
        status = "stopped"
    pm2_env = {"status": status, "pm_cwd": os.environ["TM_SUPERVISOR_CWD"], "env": {}}
    web_env = dict(pm2_env, status=os.environ.get("TM_WEB_STATUS", "online"))
    print(json.dumps([
        {"name": os.environ["TM_WEB_APP"], "pid": 5151, "pm2_env": web_env},
        {"name": supervisor, "pid": pid if status == "online" else 0, "pm2_env": pm2_env},
    ]))
elif sys.argv[1] == "startOrRestart":
    only = sys.argv[sys.argv.index("--only") + 1].split(",")
    if os.environ["TM_WEB_APP"] in only and os.environ.get("TM_WORK_ENDS"):
        end = "import sqlite3, sys, time; time.sleep(float(sys.argv[2])); c = sqlite3.connect(sys.argv[1]); "
        end += "c.execute(\\"UPDATE run_request SET state = 'settled'\\"); c.commit()"
        quiet = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "start_new_session": True}
        subprocess.Popen([sys.executable, "-c", end, app_db, os.environ["TM_WORK_ENDS"]], **quiet)
    if os.environ["TM_WEB_APP"] in only and os.environ.get("TM_STOPPED_AFTER"):
        stop = "import sqlite3, sys, time; time.sleep(float(sys.argv[3])); open(sys.argv[2], 'w').close(); "
        stop += "c = sqlite3.connect(sys.argv[1]); c.execute('DELETE FROM run_lease'); c.commit()"
        quiet = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "start_new_session": True}
        flag = str(state.with_suffix(".stopped"))
        subprocess.Popen([sys.executable, "-c", stop, app_db, flag, os.environ["TM_STOPPED_AFTER"]], **quiet)
    if supervisor not in only:
        sys.exit(0)
    with sqlite3.connect(app_db) as conn:
        (running,) = conn.execute("SELECT COUNT(*) FROM run_request WHERE state = 'running'").fetchone()
    note(f"works running at the supervisor's restart: {running}")
    state.with_suffix(".stopped").unlink(missing_ok=True)  # a start brings a stopped app back
    if os.environ.get("TM_SUPERVISOR_GONE"):
        state.write_text("0")
    else:
        state.write_text("4343")
        now = time.time()
        with sqlite3.connect(app_db) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO run_lease (id, holder_pid, holder_host, taken_at, renewed_at, expires_at)"
                " VALUES (1, 4343, 'host', ?, ?, ?)", (now, now, now + 3600))
"""

_CURL = """#!/usr/bin/env bash
printf '%s\\n' "curl ${@: -1}" >> "$TM_CALLS"
printf '{"status": "ok", "buildCommit": "%s"}' "$(cat "$TM_SERVED")"
"""


class Deploy:
    """One environment's clone, home and stand-in tools."""

    def __init__(self, tmp_path: Path, *, branch: str, environment: str, supervisor: str) -> None:
        """Lay the environment out.

        Args:
            tmp_path: The test's directory.
            branch: The branch the clone stands on, equal to its origin's.
            environment: The environment whose overlay is written.
            supervisor: The PM2 app of that environment's supervisor.
        """
        self.root = tmp_path
        self.home = tmp_path / "home"
        self.clone = tmp_path / "clone"
        self.calls = tmp_path / "calls.log"
        self.served = tmp_path / "served-commit"
        self.environment = environment
        bin_dir = tmp_path / "bin"
        venv_bin = tmp_path / "venv" / "bin"
        for folder in (bin_dir, venv_bin, self.home / ".torrentmate", self.clone / "scripts"):
            folder.mkdir(parents=True)
        self._executable(bin_dir / "npm", _NPM)
        self._executable(bin_dir / "uv", _UV)
        self._executable(bin_dir / "pm2", _PM2.replace("@PYTHON@", sys.executable))
        self._executable(bin_dir / "curl", _CURL)
        self._executable(venv_bin / "python", f'#!/usr/bin/env bash\nexec "{sys.executable}" "$@"\n')

        suffix = "prod" if environment == "prod" else environment
        overlay = self.home / ".torrentmate" / f"config-{suffix}"
        data = self.data = tmp_path / "data"
        overlay.mkdir()
        data.mkdir()
        (data / ".tm-environment").write_text(f"{environment}\n", encoding="utf-8")
        (self.home / ".torrentmate" / f".env-{suffix}").write_text("", encoding="utf-8")
        master = {
            "paths": {
                "torrent_complete_dir": str(tmp_path / "complete"),
                "staging_dir": str(tmp_path / "staging-dir"),
                "data_dir": str(data),
            },
            "disks": [{"id": "disk_1", "path": str(tmp_path / "disk"), "categories": list(CID.BUILTIN_CATEGORY_IDS)}],
            "staging_dirs": [entry.model_dump(mode="json") for entry in CANONICAL_STAGING_DIRS],
            "web": {"stream_key": f"personalscraper:events:{environment}"},
        }
        (overlay / "config.json5").write_text(json.dumps(master), encoding="utf-8")
        self.app_db = data / ("app.db" if environment == "prod" else f"app-{environment}.db")
        store = AppStore(self.app_db)
        with store.immediate():
            pass
        store.close()

        for name in _SCRIPTS:
            shutil.copy(ROOT / "scripts" / name, self.clone / "scripts" / name)
        # The preprod's preconditions are another test's: here they always hold.
        (self.clone / "scripts" / "preprod_preconditions.py").write_text("", encoding="utf-8")
        for name in ("ecosystem.config.js", ".gitignore"):
            shutil.copy(ROOT / name, self.clone / name)
        (self.clone / "uv.lock").write_text("", encoding="utf-8")
        (self.clone / "webui" / "design").mkdir(parents=True)
        (self.clone / "webui" / ".gitignore").write_text("dist/\nnode_modules/\n", encoding="utf-8")
        (self.clone / "webui" / "design" / "package.json").write_text("{}", encoding="utf-8")
        (self.clone / "webui" / "design" / "package-lock.json").write_text("{}", encoding="utf-8")

        self.env = {
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            "HOME": str(self.home),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "t",
            "GIT_AUTHOR_EMAIL": "t@t",
            "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@t",
            "TM_VENV": str(venv_bin.parent),
            "TM_STAGING_VENV": str(venv_bin.parent),
            "TM_UV": str(bin_dir / "uv"),
            "TM_CALLS": str(self.calls),
            "TM_SERVED": str(self.served),
            "TM_PM2_PID": str(tmp_path / "pm2.pid"),
            "TM_APP_DB": str(self.app_db),
            "TM_SUPERVISOR_APP": supervisor,
            "TM_SUPERVISOR_CWD": str(self.clone),
            "TM_WEB_APP": "torrentmate-app" if environment == "prod" else "torrentmate-web-staging",
            "TM_HEALTH_TRIES": "2",
            "TM_SUPERVISOR_BACK_WAIT": "3",
            "TM_SUPERVISOR_IDLE_WAIT": "3",
        }
        origin = tmp_path / "origin.git"
        self._git(tmp_path, "init", "-q", "--bare", str(origin))
        self._git(self.clone, "init", "-q", "-b", branch)
        self._git(self.clone, "add", "-A")
        self._git(self.clone, "commit", "-q", "-m", "the clone")
        self._git(self.clone, "remote", "add", "origin", str(origin))
        self._git(self.clone, "push", "-q", "origin", branch)
        self.sha = self._git(self.clone, "rev-parse", "HEAD")

    @staticmethod
    def _executable(path: Path, text: str) -> None:
        """Write a stand-in tool.

        Args:
            path: Where.
            text: Its source.
        """
        path.write_text(text, encoding="utf-8")
        path.chmod(0o755)

    def _git(self, cwd: Path, *args: str) -> str:
        """Run git.

        Args:
            cwd: The repository.
            *args: The arguments.

        Returns:
            Its output, stripped.
        """
        return subprocess.run(
            ["git", *args], cwd=cwd, env=self.env, check=True, capture_output=True, text=True
        ).stdout.strip()

    def run(self, script: str, *flags: str, serves: str, **extra: str) -> subprocess.CompletedProcess[str]:
        """Run a deploy script.

        Args:
            script: `deploy.sh` or `deploy-staging.sh`.
            *flags: The script's arguments.
            serves: The commit the stand-in health route answers.
            **extra: Variables added to the run.

        Returns:
            The finished process.
        """
        self.served.write_text(serves, encoding="utf-8")
        return subprocess.run(
            ["bash", str(self.clone / "scripts" / script), *flags],
            cwd=self.clone,
            env={**self.env, **extra},
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )

    def work_in_progress(self) -> None:
        """Give the supervisor PM2 holds a live lease, and one work being run."""
        _lease(self.app_db, 4242, expires_at=time.time() + 3600)
        _running_work(self.app_db)

    def started(self) -> list[str]:
        """The apps PM2 was asked to start or restart, in order.

        Returns:
            The ``--only`` value of each call.
        """
        calls = [line.split() for line in self.called() if line.startswith("pm2 startOrRestart ")]
        return [words[words.index("--only") + 1] for words in calls]

    def called(self) -> list[str]:
        """What the stand-in tools were asked.

        Returns:
            One line per call.
        """
        return self.calls.read_text(encoding="utf-8").splitlines()


@pytest.fixture
def prod(tmp_path: Path) -> Deploy:
    """Production's throwaway layout."""
    return Deploy(tmp_path, branch="prod", environment="prod", supervisor="torrentmate-supervisor")


@pytest.fixture
def preprod(tmp_path: Path) -> Deploy:
    """The preprod's throwaway layout."""
    return Deploy(tmp_path, branch="staging", environment="staging", supervisor="personalscraper-preprod-watch")


def test_the_prod_deploy_builds_publishes_stamps_and_restarts_the_two_apps(prod: Deploy) -> None:
    """A deploy that goes well: the build published, the commit stamped, both apps restarted."""
    done = prod.run("deploy.sh", serves=prod.sha)
    assert done.returncode == 0, done.stdout + done.stderr
    stamp = prod.clone / "personalscraper" / "build_stamp"
    assert (stamp / "BUILD_COMMIT").read_text(encoding="utf-8") == f"{prod.sha}\n"
    assert (stamp / "interface" / "index.html").is_file()
    calls = prod.called()
    assert "npm run build:app" in calls
    assert "npm run check:app-bundle" in calls
    assert prod.started() == ["torrentmate-app", "torrentmate-supervisor"]
    web = "pm2 startOrRestart ecosystem.config.js --only torrentmate-app --update-env"
    assert calls.index("npm run build:app") < calls.index(web)
    assert "curl http://127.0.0.1:8710/api/v1/health" in calls
    # The tree stays clean: the next deploy's guard accepts it.
    assert prod._git(prod.clone, "status", "--porcelain") == ""


def _deploys_again(deploy: Deploy, sha: str) -> subprocess.CompletedProcess[str]:
    """Run a further production deploy, the stand-in supervisor held under its first pid again.

    Args:
        deploy: The environment.
        sha: The commit the health route answers.

    Returns:
        The finished process.
    """
    (deploy.root / "pm2.pid").unlink(missing_ok=True)  # a restart is seen by a new pid
    return deploy.run("deploy.sh", serves=sha)


def _installs(deploy: Deploy) -> int:
    """How many times the deploys so far installed the application's dependencies.

    Args:
        deploy: The environment.

    Returns:
        The count of `npm ci` calls.
    """
    return sum(1 for line in deploy.called() if line.startswith("npm ci "))


def test_a_second_deploy_with_the_same_lockfile_reinstalls_nothing(prod: Deploy) -> None:
    """The dependencies on disk are those the lockfile names: they are not removed and written again."""
    for _ in range(2):
        done = _deploys_again(prod, prod.sha)
        assert done.returncode == 0, done.stdout + done.stderr

    assert _installs(prod) == 1
    assert prod.called().count("npm run build:app") == 2


@pytest.mark.parametrize("changed", ["package-lock.json", "package.json"])
def test_a_deploy_reinstalls_when_the_dependencies_named_change(prod: Deploy, changed: str) -> None:
    """A changed lockfile, or a manifest the lockfile may no longer match, is installed again."""
    assert prod.run("deploy.sh", serves=prod.sha).returncode == 0
    (prod.clone / "webui" / "design" / changed).write_text('{"changed": true}', encoding="utf-8")
    prod._git(prod.clone, "add", "-A")
    prod._git(prod.clone, "commit", "-q", "-m", "a dependency")
    prod._git(prod.clone, "push", "-q", "origin", "prod")
    sha = prod._git(prod.clone, "rev-parse", "HEAD")

    done = _deploys_again(prod, sha)

    assert done.returncode == 0, done.stdout + done.stderr
    assert _installs(prod) == 2


def test_a_deploy_after_a_failed_install_installs_again(prod: Deploy) -> None:
    """An install that failed leaves nothing that reads as installed."""
    failed = prod.run("deploy.sh", serves=prod.sha, TM_FAILS="npm ci --no-audit --no-fund")
    assert failed.returncode != 0

    done = prod.run("deploy.sh", serves=prod.sha)

    assert done.returncode == 0, done.stdout + done.stderr
    assert _installs(prod) == 2


def test_the_prod_deploy_fails_when_the_supervisor_does_not_come_back(prod: Deploy) -> None:
    """The web answers the right commit and the supervisor is not back: the deploy fails and says it."""
    done = prod.run("deploy.sh", serves=prod.sha, TM_SUPERVISOR_GONE="1")
    assert done.returncode != 0, done.stdout
    assert "torrentmate-supervisor did not come back" in done.stderr, done.stderr
    assert "✅" not in done.stdout


def test_the_prod_deploy_fails_when_the_web_serves_another_commit(prod: Deploy) -> None:
    """A web process that did not restart answers the former commit: the deploy fails."""
    done = prod.run("deploy.sh", serves="0" * 40)
    assert done.returncode != 0, done.stdout
    assert "0" * 40 in done.stderr, done.stderr


def test_the_prod_deploy_says_the_web_did_not_answer_when_no_commit_is_served(prod: Deploy) -> None:
    """A web that serves no commit within the tries is said down, never « another commit »."""
    done = prod.run("deploy.sh", serves="")
    assert done.returncode != 0, done.stdout
    assert "the web did not answer within 4 s" in done.stderr
    assert "answers buildCommit" not in done.stderr


def test_the_prod_deploy_names_the_other_commit_the_web_serves(prod: Deploy) -> None:
    """Another commit served keeps its own sentence, with the commit read."""
    done = prod.run("deploy.sh", serves="0" * 40)
    assert done.returncode != 0, done.stdout
    assert f'answers buildCommit="{"0" * 40}"' in done.stderr
    assert "did not answer" not in done.stderr


def test_the_staging_deploy_says_the_web_did_not_answer_when_no_commit_is_served(preprod: Deploy) -> None:
    """The preprod's deploy tells a silent web from another build the same way."""
    done = preprod.run("deploy-staging.sh", serves="")
    assert done.returncode != 0, done.stdout
    assert "the web did not answer within 4 s" in done.stderr
    assert "answers buildCommit" not in done.stderr


def test_the_web_restarts_at_once_and_the_supervisor_waits_for_the_work(prod: Deploy) -> None:
    """The web reads the published files at every request: its restart waits for no work.

    The work in progress ends two seconds after the web's restart: a deploy that waited before
    restarting the web would wait in vain, and one that did not wait would cut in on the work.
    """
    prod.work_in_progress()
    done = prod.run("deploy.sh", serves=prod.sha, TM_WORK_ENDS="2", TM_SUPERVISOR_IDLE_WAIT="20")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "still running" not in done.stderr, done.stderr
    assert "works running at the supervisor's restart: 0" in prod.called()


def test_past_the_wait_the_supervisor_is_restarted_and_it_is_said(prod: Deploy) -> None:
    """A work that outlasts the wait: the deploy says it, and restarts the supervisor under it."""
    prod.work_in_progress()
    done = prod.run("deploy.sh", serves=prod.sha, TM_SUPERVISOR_IDLE_WAIT="2")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "still running" in done.stderr
    assert "works running at the supervisor's restart: 1" in prod.called()


@pytest.mark.parametrize("fails", ["npm run build:app", "npm run check:app-bundle", "uv sync"])
def test_a_failed_build_restarts_nothing_and_leaves_what_is_served(prod: Deploy, fails: str) -> None:
    """The former build stays published and stamped, and no process is restarted.

    Args:
        prod: Production's layout.
        fails: The step of the build that fails.
    """
    served = prod.clone / "personalscraper" / "build_stamp"
    (served / "interface").mkdir(parents=True)
    (served / "BUILD_COMMIT").write_text("former\n", encoding="utf-8")
    (served / "interface" / "index.html").write_text("former\n", encoding="utf-8")
    done = prod.run("deploy.sh", serves=prod.sha, TM_FAILS=fails)
    assert done.returncode != 0, done.stdout
    assert "nothing was restarted" in done.stderr, done.stderr
    assert prod.started() == []
    assert (served / "BUILD_COMMIT").read_text(encoding="utf-8") == "former\n"
    assert (served / "interface" / "index.html").read_text(encoding="utf-8") == "former\n"


@pytest.mark.parametrize(
    "held",
    [
        {"TM_NOT_HELD": "1"},  # before the day's step D12
        {"TM_SUPERVISOR_STATUS": "stopped"},  # after a way back
        {"TM_SUPERVISOR_STATUS": "errored"},
        {"TM_SUPERVISOR_CWD": "/"},  # running from another folder than v1's clone
    ],
)
def test_the_prod_deploy_starts_no_supervisor_pm2_is_not_running_from_this_clone(
    prod: Deploy, held: dict[str, str]
) -> None:
    """Its first start is the day's, by hand: the deploy says so, restarts the web and ends well.

    Args:
        prod: Production's layout.
        held: What PM2 holds of the supervisor.
    """
    done = prod.run("deploy.sh", "--first-run", serves=prod.sha, **held)
    assert done.returncode == 0, done.stdout + done.stderr
    assert prod.started() == ["torrentmate-app"]
    assert "D12" in done.stdout, done.stdout + done.stderr
    assert "holds its lease" not in done.stdout


def test_a_supervisor_stopped_during_the_wait_is_not_started_again(prod: Deploy) -> None:
    """A stop made while the deploy waits (a way back) ends the wait: nothing starts it again."""
    prod.work_in_progress()
    done = prod.run("deploy.sh", "--first-run", serves=prod.sha, TM_STOPPED_AFTER="3", TM_SUPERVISOR_IDLE_WAIT="20")
    assert done.returncode == 0, done.stdout + done.stderr
    assert prod.started() == ["torrentmate-app"]
    assert "D12" in done.stdout, done.stdout + done.stderr
    assert "holds its lease" not in done.stdout
    assert "still running" not in done.stderr


@pytest.mark.parametrize(
    ("held", "named"),
    [
        ({"TM_NOT_HELD": "1"}, "torrentmate-supervisor"),  # before the day's step D12
        ({"TM_SUPERVISOR_STATUS": "stopped"}, "torrentmate-supervisor"),  # after a way back
        ({"TM_SUPERVISOR_STATUS": "errored"}, "torrentmate-supervisor"),
        ({"TM_SUPERVISOR_CWD": "/"}, "torrentmate-supervisor"),  # running from another folder than v1's clone
        ({"TM_WEB_STATUS": "errored"}, "torrentmate-app"),  # every other long-lived app is held too
    ],
)
def test_the_prod_deploy_ends_red_naming_an_app_that_is_not_online_from_this_clone(
    prod: Deploy, held: dict[str, str], named: str
) -> None:
    """An app the ecosystem declares for prod and PM2 does not keep online from the clone: red, no green line.

    Args:
        prod: Production's layout.
        held: What PM2 holds.
        named: The app the deploy must name.
    """
    done = prod.run("deploy.sh", serves=prod.sha, **held)
    assert done.returncode != 0, done.stdout + done.stderr
    assert f"{named}:" in done.stderr, done.stderr
    assert "✅" not in done.stdout


def test_the_cutovers_first_run_skips_the_check_and_says_so(prod: Deploy) -> None:
    """Only the explicit flag skips it, and the deploy prints that it did."""
    done = prod.run("deploy.sh", "--first-run", serves=prod.sha, TM_NOT_HELD="1")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "--first-run" in done.stdout and "SKIPPED" in done.stdout, done.stdout


def test_the_staging_deploy_ends_red_when_the_preprod_jobs_are_not_started(preprod: Deploy) -> None:
    """A preprod whose preconditions fail starts no supervisor: that is a red deploy, not a warning."""
    (preprod.clone / "scripts" / "preprod_preconditions.py").write_text("raise SystemExit('a root is missing')\n")
    preprod._git(preprod.clone, "commit", "-q", "-am", "a root is missing")
    preprod._git(preprod.clone, "push", "-q", "origin", "staging")
    # The health route serves the commit this deploy builds (the one just committed), so the only
    # thing that can end the deploy red is the check that every app is online: the exit status alone
    # falls when that check does.
    new_sha = preprod._git(preprod.clone, "rev-parse", "HEAD")
    done = preprod.run("deploy-staging.sh", serves=f"staging @ {new_sha}", TM_NOT_HELD="1")
    assert done.returncode != 0, done.stdout + done.stderr
    assert "personalscraper-preprod-watch:" in done.stderr, done.stderr
    assert "✅" not in done.stdout


_JOBS = "personalscraper-preprod-watch"


def _hold(preprod: Deploy) -> Path:
    """Put the supervisor-held marker in the preprod's data dir, as the operator does by hand.

    Args:
        preprod: The preprod's layout.

    Returns:
        The marker's path.
    """
    marker = preprod.data / ".supervisor-held"
    marker.write_text("", encoding="utf-8")
    return marker


def test_the_supervisor_held_marker_holds_the_supervisor_and_the_deploy_ends_green_saying_so(preprod: Deploy) -> None:
    """With the marker: the web alone is restarted, no call names the jobs app, the hold is said loudly.

    The supervisor is `stopped` under the stand-in PM2: the deploy ends green only because its last
    word excuses it, for this run.
    """
    marker = _hold(preprod)
    preprod.work_in_progress()  # a held deploy does not even wait for it: no `idle`
    done = preprod.run("deploy-staging.sh", serves=f"staging @ {preprod.sha}", TM_SUPERVISOR_STATUS="stopped")
    assert done.returncode == 0, done.stdout + done.stderr
    assert preprod.started() == ["torrentmate-web-staging"]
    assert not any(_JOBS in call for call in preprod.called()), preprod.called()
    assert "still running" not in done.stderr, done.stderr
    assert "PREPROD SUPERVISOR HELD" in done.stderr, done.stderr
    assert str(marker) in done.stderr, done.stderr
    assert f"rm {marker}" in done.stderr, done.stderr
    assert f"pm2 startOrRestart ecosystem.config.js --only {_JOBS} --update-env" in done.stderr, done.stderr
    assert "did not come back" not in done.stderr
    assert "EXCUSED" in done.stdout and "for this run only" in done.stdout, done.stdout
    assert "✅" in done.stdout
    assert marker.exists(), "the deploy never removes the marker: ending the hold is a hand's"


def test_a_marker_that_is_a_dangling_link_holds_the_deploy_too(preprod: Deploy) -> None:
    """A link to nothing is still a marker: the supervisor is not started and the deploy ends green, saying it."""
    (preprod.data / ".supervisor-held").symlink_to(preprod.data / "nowhere")
    done = preprod.run("deploy-staging.sh", serves=f"staging @ {preprod.sha}", TM_SUPERVISOR_STATUS="stopped")
    assert done.returncode == 0, done.stdout + done.stderr
    assert preprod.started() == ["torrentmate-web-staging"]
    assert "PREPROD SUPERVISOR HELD" in done.stderr, done.stderr
    assert "EXCUSED" in done.stdout, done.stdout


def test_the_supervisor_held_marker_excuses_the_supervisor_and_nothing_else(preprod: Deploy) -> None:
    """The web is still held to the last word: an errored web ends the held deploy red."""
    _hold(preprod)
    done = preprod.run(
        "deploy-staging.sh", serves=f"staging @ {preprod.sha}", TM_SUPERVISOR_STATUS="stopped", TM_WEB_STATUS="errored"
    )
    assert done.returncode != 0, done.stdout + done.stderr
    assert "torrentmate-web-staging:" in done.stderr, done.stderr
    assert "✅" not in done.stdout


def test_a_held_deploy_still_checks_the_web_answers_this_build(preprod: Deploy) -> None:
    """The hold is of the supervisor alone: a web that serves another commit is red as today."""
    _hold(preprod)
    done = preprod.run("deploy-staging.sh", serves="staging @ " + "0" * 40, TM_SUPERVISOR_STATUS="stopped")
    assert done.returncode != 0, done.stdout + done.stderr
    assert "0" * 40 in done.stderr, done.stderr
    assert "✅" not in done.stdout


def test_a_data_dir_that_does_not_resolve_leaves_the_supervisor_alone(preprod: Deploy) -> None:
    """Without the data dir the marker cannot be read: the supervisor is not touched, the deploy is red."""
    (preprod.home / ".torrentmate" / "config-staging" / "config.json5").write_text("{", encoding="utf-8")
    done = preprod.run("deploy-staging.sh", serves=f"staging @ {preprod.sha}")
    assert done.returncode != 0, done.stdout + done.stderr
    assert "data dir cannot be read" in done.stderr, done.stderr
    assert preprod.started() == ["torrentmate-web-staging"]
    assert "✅" not in done.stdout


def test_with_no_marker_the_staging_deploy_starts_a_supervisor_that_was_stopped(preprod: Deploy) -> None:
    """The marker is the one declared way to hold the supervisor: a stop by hand alone does not survive."""
    preprod.root.joinpath("pm2.stopped").touch()  # the stand-in PM2 holds it stopped until a start
    done = preprod.run("deploy-staging.sh", serves=f"staging @ {preprod.sha}")
    assert done.returncode == 0, done.stdout + done.stderr
    assert preprod.started() == ["torrentmate-web-staging", _JOBS]
    assert "HELD" not in done.stderr
    assert "EXCUSED" not in done.stdout


def test_a_pm2_that_cannot_be_read_fails_the_deploy(prod: Deploy) -> None:
    """Not knowing whether PM2 holds the supervisor is no ground to leave it and end well."""
    done = prod.run("deploy.sh", serves=prod.sha, TM_PM2_UNREADABLE="1")
    assert done.returncode != 0, done.stdout
    assert prod.started() == ["torrentmate-app"]
    assert "torrentmate-supervisor was not restarted" in done.stderr, done.stderr


def test_the_staging_deploy_starts_a_supervisor_pm2_does_not_hold(preprod: Deploy) -> None:
    """The preprod keeps starting its own."""
    done = preprod.run("deploy-staging.sh", serves=f"staging @ {preprod.sha}", TM_NOT_HELD="1")
    assert done.returncode == 0, done.stdout + done.stderr
    assert preprod.started() == ["torrentmate-web-staging", "personalscraper-preprod-watch"]


def test_the_staging_deploy_expects_its_branch_and_commit(preprod: Deploy) -> None:
    """The preprod's stamp reads `staging @ <sha>`, and the health route is compared with that form."""
    done = preprod.run("deploy-staging.sh", serves=f"staging @ {preprod.sha}")
    assert done.returncode == 0, done.stdout + done.stderr
    stamp = preprod.clone / "personalscraper" / "build_stamp" / "BUILD_COMMIT"
    assert stamp.read_text(encoding="utf-8") == f"staging @ {preprod.sha}\n"
    assert "curl http://127.0.0.1:8711/api/v1/health" in preprod.called()


def test_the_staging_deploy_refuses_a_bare_sha(preprod: Deploy) -> None:
    """A process serving the sha without the branch is not this build."""
    done = preprod.run("deploy-staging.sh", serves=preprod.sha)
    assert done.returncode != 0, done.stdout


def test_the_staging_deploy_fails_when_the_supervisor_does_not_come_back(preprod: Deploy) -> None:
    """The preprod's deploy is held to its supervisor too."""
    done = preprod.run("deploy-staging.sh", serves=f"staging @ {preprod.sha}", TM_SUPERVISOR_GONE="1")
    assert done.returncode != 0, done.stdout
    assert "personalscraper-preprod-watch did not come back" in done.stderr, done.stderr


@pytest.mark.parametrize(
    "written",
    [
        "personalscraper/build_stamp/BUILD_COMMIT",
        "personalscraper/build_stamp/interface/index.html",
        "personalscraper/build_stamp/interface.incoming/index.html",
        "personalscraper/build_stamp/interface.outgoing/index.html",
    ],
)
def test_what_a_deploy_writes_is_ignored(written: str) -> None:
    """Without the ignore line, the clean-tree guard would refuse the next deploy.

    Args:
        written: A path a deploy writes in its clone.
    """
    ignored = subprocess.run(["git", "check-ignore", "-q", "--no-index", written], cwd=ROOT, check=False)
    assert ignored.returncode == 0, f"{written} is not ignored by git"
