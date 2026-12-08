"""Collecting ``tests/scripts`` leaves the pytest process's temporary directory where it was.

WHAT IT PAID FOR. The harness's ``common`` points TMPDIR at the scratch volume when it is imported,
for the rule that imports it. A test module that imports it at collection moved the temporary
directory of the WHOLE pytest process, and a test elsewhere that needs the system disk
(``test_a_staging_on_the_system_disk_is_read``) then failed on a machine holding the volume, and
passed in CI, which holds none.

Run in a child that believes a private directory to be the mounted volume, so it falls the same way
on a machine with no volume.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from _repo_paths import ROOT

#: Collects the directory in a process that believes ``argv[1]`` mounted, then says where TMPDIR is.
CHILD = """
import json, os, sys, tempfile
volume = sys.argv[1]
real_ismount = os.path.ismount
os.path.ismount = lambda path: str(path) == volume or real_ismount(path)
os.environ["TM_SCRATCH_VOLUME"] = volume
import pytest
before = [os.environ.get("TMPDIR"), tempfile.gettempdir()]
status = pytest.main(["--collect-only", "-qq", "-p", "no:cacheprovider", "tests/scripts"])
print(json.dumps({"status": int(status), "before": before,
                  "after": [os.environ.get("TMPDIR"), tempfile.gettempdir()]}))
"""


def test_collecting_the_scripts_tests_does_not_move_the_temporary_directory(tmp_path: Path) -> None:
    """TMPDIR and ``tempfile``'s directory read the same before and after the collection."""
    volume = tmp_path / "TMScratch"
    volume.mkdir()

    done = subprocess.run(
        [sys.executable, "-c", CHILD, str(volume)],
        capture_output=True,
        text=True,
        cwd=ROOT,
        timeout=300,
        check=True,
    )

    answer = json.loads(done.stdout.strip().splitlines()[-1])
    assert answer["status"] == 0, done.stdout
    assert answer["after"] == answer["before"]
