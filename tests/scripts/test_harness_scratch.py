"""Where the harness writes its waste: the scratch volume, never the system disk.

WHAT IT PAID FOR. Every harness Chrome is a throw-away profile of about two
hundred files, written under the system disk's `$TMPDIR`, that nobody reads.
The operator made an APFS volume for that waste, `/Volumes/TMScratch`, with its
event log switched off — as prevention: the `fseventsd` load of 2026-10-01 came
from its own event history, purged since, not from the harness. These tests
hold that the harness writes there when the volume is mounted, falls back to
`/tmp` when it is not (CI), never mistakes a bare directory at the volume's path
for the volume, and launches every Chrome with the switches that stop it caching
and fetching.
"""

from __future__ import annotations

import importlib.util
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest
from _repo_paths import HARNESS

ROOT = Path(__file__).resolve().parents[2]


def load(name: str):
    """Imports one harness module from its file, without running its command line.

    Args:
        name: The module's name beside `run.sh`.

    Returns:
        The imported module.
    """
    sys.path.insert(0, str(HARNESS))
    spec = importlib.util.spec_from_file_location(name, HARNESS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


served_copy = load("served_copy")


@pytest.fixture
def mounted(tmp_path, monkeypatch):
    """A scratch volume the module believes mounted, in a private directory.

    Returns:
        The directory standing for the volume.
    """
    volume = tmp_path / "TMScratch"
    volume.mkdir()
    monkeypatch.setattr(served_copy, "SCRATCH_VOLUME", volume)
    real_ismount = os.path.ismount
    monkeypatch.setattr(served_copy.os.path, "ismount", lambda path: Path(path) == volume or real_ismount(path))
    return volume


def test_every_chrome_launch_neither_caches_nor_fetches(tmp_path, monkeypatch) -> None:
    """Each launch wrote a disk cache, a shader cache and component downloads.

    No rule reads any of those files back.
    """
    # `common` moves TMPDIR at import; without a volume it leaves this process's alone.
    monkeypatch.setenv("TM_SCRATCH_VOLUME", str(tmp_path / "absent"))
    monkeypatch.delitem(sys.modules, "served_copy", raising=False)
    common = load("common")

    arguments = common.chrome_launch_args(["--extra-for-this-rule"])

    for switch in (
        "--use-mock-keychain",
        "--disk-cache-size=1",
        "--disable-gpu-shader-disk-cache",
        "--disable-component-update",
        "--no-first-run",
        "--disable-background-networking",
    ):
        assert switch in arguments, switch
    assert arguments[-1] == "--extra-for-this-rule"


def test_without_the_volume_everything_stays_in_tmp(tmp_path, monkeypatch) -> None:
    """CI has no scratch volume: the served copy is `/tmp`'s, and TMPDIR is left alone."""
    monkeypatch.setattr(served_copy, "SCRATCH_VOLUME", tmp_path / "absent")

    assert served_copy.scratch_volume() is None
    assert served_copy.default_root() == Path("/tmp/tm-refonte")
    assert served_copy.worktree_scratch() is None
    assert served_copy.redirect_tmpdir() is None


def test_a_bare_directory_at_the_volume_s_path_is_not_the_volume(tmp_path, monkeypatch) -> None:
    """An unmounted volume can leave its mount point behind as a plain directory.

    Writing there would put the waste back on the system disk under a name that
    says it is not, which is worse than `/tmp`.
    """
    monkeypatch.setattr(served_copy, "SCRATCH_VOLUME", tmp_path)

    assert served_copy.scratch_volume() is None
    assert served_copy.default_root() == Path("/tmp/tm-refonte")


def test_the_volume_takes_the_served_copy_and_the_checkout_s_scratch(mounted) -> None:
    """The served copy is the machine's one copy; the profiles and logs are this checkout's."""
    assert served_copy.scratch_volume() == mounted
    assert served_copy.default_root() == mounted / "tm-refonte"
    assert served_copy.worktree_scratch() == mounted / ROOT.name


def test_a_rule_s_chrome_profile_is_made_on_the_volume(mounted, monkeypatch) -> None:
    """Playwright makes each profile under its driver's TMPDIR, inherited from the rule.

    So the rule's own process environment is what moves the profile: the driver
    starts after `common` is imported, and inherits it.
    """
    monkeypatch.setenv("TMPDIR", tempfile.gettempdir())
    monkeypatch.setattr(tempfile, "tempdir", None)

    moved = served_copy.redirect_tmpdir()

    assert moved == mounted / ROOT.name / "tmp"
    assert moved.is_dir()
    assert os.environ["TMPDIR"] == str(moved)
    assert Path(tempfile.gettempdir()) == moved


def test_no_harness_file_names_the_served_copy_by_a_literal_path() -> None:
    """Eight files carried `/tmp/tm-refonte` and would have read a copy nobody builds."""
    literal = re.compile(r"/tmp/tm-refonte")
    offenders = [
        path.name
        for path in sorted(HARNESS.iterdir())
        if path.suffix in {".py", ".sh"} and literal.search(path.read_text(encoding="utf-8"))
    ]

    assert offenders == [], offenders


def test_run_sh_takes_its_directories_from_served_copy() -> None:
    """`run.sh` asks the one module that decides, for the copy, the profiles and the logs."""
    run_sh = (HARNESS / "run.sh").read_text(encoding="utf-8")

    assert 'SERVED="$(python3 "$HERE/served_copy.py" --root)"' in run_sh
    assert 'SCRATCH="$(python3 "$HERE/served_copy.py" --scratch)"' in run_sh
    assert 'export TMPDIR="$SCRATCH/tmp"' in run_sh


def _make_scratch(volume: Path, name: str, age_days: float) -> Path:
    """Makes one checkout's scratch folder, `tmp/` and `logs/` with a file each, aged.

    Args:
        volume: The directory standing for the volume.
        name: The checkout's folder name.
        age_days: How long ago every entry of it was last written.

    Returns:
        The checkout's scratch folder.
    """
    folder = volume / name
    stamp = time.time() - age_days * 86400
    for part in ("tmp", "logs"):
        (folder / part).mkdir(parents=True)
        (folder / part / "profile").write_text("x")
        os.utime(folder / part / "profile", (stamp, stamp))
    for path in (folder / "tmp", folder / "logs", folder):
        os.utime(path, (stamp, stamp))
    return folder


def test_the_run_prunes_the_idle_scratch_folders_of_other_checkouts(mounted) -> None:
    """357 folders piled up on the volume: nothing removed a checkout's when it went (row 556).

    Only an idle one goes: a sibling written within three days is a live checkout,
    `tm-refonte` is the machine's served copy, and the checkout's own is the run's.
    """
    own = _make_scratch(mounted, ROOT.name, age_days=10)
    idle = _make_scratch(mounted, "gone-checkout", age_days=4)
    live = _make_scratch(mounted, "live-checkout", age_days=1)
    served = _make_scratch(mounted, "tm-refonte", age_days=30)
    stranger = mounted / "someone-else"
    (stranger / "documents").mkdir(parents=True)
    os.utime(stranger / "documents", (0, 0))
    os.utime(stranger, (0, 0))

    removed = served_copy.prune_idle_scratch()

    assert removed == [idle]
    assert not idle.exists()
    assert own.is_dir() and live.is_dir() and served.is_dir()
    assert (stranger / "documents").is_dir()


def test_the_run_s_end_empties_only_its_own_profiles(mounted) -> None:
    """A hand-run rule of the same checkout holds a live profile in `tmp/`: it must survive.

    The run's profiles are in `tmp/run.<pid>`, the only folder its trap removes.
    """
    own = _make_scratch(mounted, ROOT.name, age_days=0)
    (own / "tmp" / "run.4242").mkdir()
    (own / "tmp" / "run.4242" / "profile").write_text("x")
    foreign = own / "tmp" / "playwright_chromiumdev_profile-abc"
    foreign.mkdir()
    (foreign / "Cookies").write_text("x")

    served_copy.empty_own_tmp("4242")

    assert not (own / "tmp" / "run.4242").exists()
    assert (foreign / "Cookies").is_file()
    assert (own / "tmp" / "profile").is_file()
    assert (own / "logs" / "profile").is_file()


def test_a_rule_keeps_the_run_s_profile_folder_as_its_tmpdir(mounted, monkeypatch) -> None:
    """`common` imports `redirect_tmpdir` in every rule: it must not move TMPDIR off the run's folder."""
    run_folder = mounted / ROOT.name / "tmp" / "run.4242"
    run_folder.mkdir(parents=True)
    monkeypatch.setenv("TMPDIR", str(run_folder))
    monkeypatch.setattr(tempfile, "tempdir", None)

    assert served_copy.redirect_tmpdir() == run_folder
    assert os.environ["TMPDIR"] == str(run_folder)


def test_a_checkout_that_starts_a_run_is_no_longer_idle(mounted) -> None:
    """A checkout idle over 3 days started a run while a sibling's prune was about to look (row 556).

    Its folder is claimed before any prune runs, or the sibling removes it during
    the first run's build.
    """
    stale = _make_scratch(mounted, "idle-checkout", age_days=10)

    served_copy.claim_scratch(stale)

    assert served_copy.prune_idle_scratch() == []
    assert stale.is_dir()


def test_a_checkout_s_served_copy_does_not_keep_its_idle_folder(mounted) -> None:
    """A folder holding `served/` beside `tmp/` and `logs/` was never pruned (2 of 18 on the volume).

    `served/` is a copy a run published into its checkout's folder (`TM_SERVED_COPY`
    pointing there). Its symlinks lead into the checkout: removing the folder must
    remove the links, never what they point to.
    """
    idle = _make_scratch(mounted, "gone-with-served", age_days=4)
    served_dir = idle / "served"
    served_dir.mkdir()
    target = ROOT / "tests" / "scripts" / "test_harness_scratch.py"
    (served_dir / "assets").symlink_to(target.parent, target_is_directory=True)
    (served_dir / "build-stamp.json").write_text("{}")
    stamp = time.time() - 4 * 86400
    for path in (served_dir / "build-stamp.json", served_dir, idle):
        os.utime(path, (stamp, stamp))

    assert served_copy.prune_idle_scratch() == [idle]
    assert not idle.exists()
    assert target.is_file()


def test_a_run_started_here_empties_the_profiles_of_the_runs_that_died(mounted) -> None:
    """A SIGKILLed run leaves `tmp/run.<pid>` behind until the checkout idles for days.

    Its pid is gone, so nothing owns the folder; a live run's folder is kept.
    """
    own = _make_scratch(mounted, ROOT.name, age_days=0)
    dead_process = subprocess.Popen([sys.executable, "-c", "pass"])
    dead_process.wait()
    dead = own / "tmp" / f"run.{dead_process.pid}"
    dead.mkdir()
    (dead / "profile").write_text("x")
    live = own / "tmp" / f"run.{os.getpid()}"
    live.mkdir()

    assert served_copy.empty_dead_runs() == [dead]
    assert not dead.exists()
    assert live.is_dir()


def test_run_sh_prunes_at_its_start_and_empties_the_profiles_at_its_end() -> None:
    """The functions above do nothing for the volume unless `run.sh` calls them."""
    run_sh = (HARNESS / "run.sh").read_text(encoding="utf-8")
    cleanup = run_sh[run_sh.index("cleanup() {") : run_sh.index("trap cleanup EXIT")]

    assert 'python3 "$HERE/served_copy.py" --prune' in run_sh
    assert run_sh.index("--prune") < run_sh.index("npm run build")
    assert 'python3 "$HERE/served_copy.py" --empty-tmp "$$"' in cleanup
    assert run_sh.index("--claim") < run_sh.index("--prune")
    assert 'export TMPDIR="$SCRATCH/tmp/run.$$"' in run_sh
