"""`.github/review-required.txt` lists the files whose pull request keeps its review.

The list holds every line of `.github/screen-lane.txt` (the maquette files that call a destroying
operation), and each of its globs still covers a tracked file: a glob left behind by a rename would
silently stop asking for the review of the file it named.
"""

from __future__ import annotations

import fnmatch
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LIST = ROOT / ".github" / "review-required.txt"
SCREEN_LANE = ROOT / ".github" / "screen-lane.txt"


def _globs(path: Path) -> list[str]:
    """Read the globs of a list file, comments and blank lines left out.

    Args:
        path: The list file.

    Returns:
        Its globs, in the file's order.
    """
    lines = (line.strip() for line in path.read_text(encoding="utf-8").splitlines())
    return [line for line in lines if line and not line.startswith("#")]


def _tracked() -> list[str]:
    """List the files git tracks.

    Returns:
        Their repository-relative paths.
    """
    listed = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True)  # noqa: S603, S607
    return listed.stdout.splitlines()


def test_the_list_holds_every_line_of_the_screen_lane_list() -> None:
    """A maquette file that keeps its review in the screen lane keeps it under the repository's exemption."""
    missing = sorted(set(_globs(SCREEN_LANE)) - set(_globs(LIST)))
    assert missing == []


def test_every_glob_still_covers_a_tracked_file() -> None:
    """A glob that covers no file names a file that moved: its review would no longer be asked."""
    tracked = _tracked()
    dead = [glob for glob in _globs(LIST) if not any(fnmatch.fnmatch(path, glob) for path in tracked)]
    assert dead == []
