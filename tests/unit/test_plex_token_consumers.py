"""Every reader of ``PLEX_TOKEN`` is known, and goes through ``library_settings`` (row 741).

``web.plex_sign_in_only`` keeps the token to the sign-in door: each consumer reads its settings through
:func:`personalscraper.conf.plex_scope.library_settings`. A new consumer that reads
``settings.plex_token`` on its own would write into the shared Plex server of a rehearsal, so this
tripwire lists the files that may name it, and the callers of the one builder that takes already-filtered settings.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

PACKAGE = Path(__file__).resolve().parents[2] / "personalscraper"

#: The files that read ``settings.plex_token``, and why each may.
_READERS = {
    "app/composition.py": "the door's own client and server token, and the library's, after ``library_settings``",
    "commands/plex_guard.py": "reads the settings ``library_settings`` returned",
    "commands/remote_devices.py": "reads the settings ``library_settings`` returned",
    "subscribers/plex.py": "``build_plex_subscriber`` takes the settings its callers filtered",
}


def _sources() -> dict[str, str]:
    """The package's Python sources, by path under it.

    Returns:
        Path → text.
    """
    return {str(path.relative_to(PACKAGE)): path.read_text(encoding="utf-8") for path in PACKAGE.rglob("*.py")}


def test_only_the_known_files_read_the_plex_token() -> None:
    """A file that reads ``settings.plex_token`` is one of those above; another must be added here, on purpose."""
    readers = {path for path, text in _sources().items() if re.search(r"\bsettings\.plex_token\b", text)}

    assert readers == set(_READERS)


@pytest.mark.parametrize(
    "path", ["app/tunnels/kernels.py", "commands/supervise.py", "commands/plex_guard.py", "commands/remote_devices.py"]
)
def test_the_other_consumers_read_the_library_settings(path: str) -> None:
    """The kernels, the supervisor's probes, ``plex-guard`` and ``remote-devices`` get their token from ``library_settings``."""
    assert "library_settings(" in _sources()[path]


def test_every_caller_of_the_refresh_builder_hands_it_the_library_settings() -> None:
    """``build_plex_subscriber(bus, settings)`` builds a client from what it is given: its callers filter."""
    callers = {
        path: re.findall(r"build_plex_subscriber\(([^\n]*)\)", text)
        for path, text in _sources().items()
        if "build_plex_subscriber(" in text and path != "subscribers/plex.py"
    }

    assert set(callers) == {"app/supervisor/execution.py", "commands/pipeline.py"}
    assert all("library_settings(" in call for calls in callers.values() for call in calls)


def test_the_only_clients_of_the_plex_server_are_built_where_the_switch_is_read() -> None:
    """``PlexClient(``, or its ``PlexImages(``, is built in the places known, each beside ``library_settings``."""
    builders = {
        path
        for path, text in _sources().items()
        if re.search(r"\bPlex(?:Client|Images)\(|partial\(PlexClient", text) and not path.startswith("api/")
    }

    assert builders == {
        "app/composition.py",
        "app/jobs/owed_retry.py",
        "app/tunnels/kernels.py",
        "app/tunnels/show_ending.py",
        "commands/library/name_subtitles.py",
        "commands/library/recategorize.py",
        "commands/plex_guard.py",
        "commands/supervise.py",
        "maintenance/rescraper.py",
        "subscribers/plex.py",
    }
    sources = _sources()
    assert all("library_settings" in sources[path] for path in builders - {"subscribers/plex.py"})
