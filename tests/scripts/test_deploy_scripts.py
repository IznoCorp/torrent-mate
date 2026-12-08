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
from pathlib import Path

import pytest

from personalscraper.app.store.store import AppStore
from personalscraper.conf import ids as CID
from tests.fixtures.config import CANONICAL_STAGING_DIRS

ROOT = Path(__file__).resolve().parents[2]

#: The files of the repository a deploy runs.
_SCRIPTS = ("deploy.sh", "deploy-staging.sh", "start-preprod.sh", "build-app.sh", "publish-interface.py",
            "supervisor_watch.py")  # fmt: skip

#: `npm`: writes what `build:app` writes, as far as the publication reads it.
_NPM = """#!/usr/bin/env bash
printf '%s\\n' "npm $*" >> "$TM_CALLS"
if [ "$*" = "run build:app" ]; then
  mkdir -p dist/gate
  echo '<html><head></head></html>' > dist/index.html
  echo '{}' > dist/addresses.json
  echo '{}' > dist/gate/gate.json
fi
"""

_UV = """#!/usr/bin/env bash
printf '%s\\n' "uv $*" >> "$TM_CALLS"
"""

#: `pm2`: lists the supervisor under the pid the state file holds; a start gives it a new one and,
#: unless the test says it does not come back, hands that process the lease.
_PM2 = """#!{python}
import json, os, sqlite3, sys, time
from pathlib import Path

calls, state = Path(os.environ["TM_CALLS"]), Path(os.environ["TM_PM2_PID"])
with calls.open("a") as log:
    log.write("pm2 " + " ".join(sys.argv[1:]) + "\\n")
if sys.argv[1] == "jlist":
    pid = int(state.read_text()) if state.exists() else 0
    print(json.dumps([{{"name": os.environ["TM_SUPERVISOR_APP"], "pid": pid,
                       "pm2_env": {{"status": "online" if pid else "stopped", "env": {{}}}}}}]))
elif sys.argv[1] == "startOrRestart":
    if os.environ.get("TM_SUPERVISOR_GONE"):
        state.write_text("0")
    else:
        state.write_text("4343")
        now = time.time()
        with sqlite3.connect(os.environ["TM_APP_DB"]) as conn:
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
        self._executable(bin_dir / "pm2", _PM2.format(python=sys.executable))
        self._executable(bin_dir / "curl", _CURL)
        self._executable(venv_bin / "python", f'#!/usr/bin/env bash\nexec "{sys.executable}" "$@"\n')

        suffix = "prod" if environment == "prod" else environment
        overlay = self.home / ".torrentmate" / f"config-{suffix}"
        data = tmp_path / "data"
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

    def run(self, script: str, *, serves: str, **extra: str) -> subprocess.CompletedProcess[str]:
        """Run a deploy script.

        Args:
            script: `deploy.sh` or `deploy-staging.sh`.
            serves: The commit the stand-in health route answers.
            **extra: Variables added to the run.

        Returns:
            The finished process.
        """
        self.served.write_text(serves, encoding="utf-8")
        return subprocess.run(
            ["bash", str(self.clone / "scripts" / script)],
            cwd=self.clone,
            env={**self.env, **extra},
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )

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
    restart = "pm2 startOrRestart ecosystem.config.js --only torrentmate-app,torrentmate-supervisor --update-env"
    assert restart in calls
    assert calls.index("npm run build:app") < calls.index(restart)
    assert "curl http://127.0.0.1:8710/api/v1/health" in calls
    # The tree stays clean: the next deploy's guard accepts it.
    assert prod._git(prod.clone, "status", "--porcelain") == ""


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
