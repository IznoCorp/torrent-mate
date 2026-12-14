"""A blocked item's machine channels carry check codes, never a sentence worded in the process's language.

Under ``PERSONALSCRAPER_LANG=fr`` the checks' messages are French (they are read by a person in the CLI
table and in enforce's printed warnings). The channels read by a machine or a developer (the
``verify_item_done`` log line, the ``VerifyItemDone`` event, the blocked ``ItemProgressed`` details,
the step's ``VerifyIssue`` rows and the rung's refusal text) name the failed checks by their code.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from personalscraper.app.tunnels.kernels import RungRefused
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.event_bus import Event, EventBus
from personalscraper.i18n import Language, t, use_language
from personalscraper.pipeline_events import ItemProgressed
from personalscraper.verify import run as verify_run
from personalscraper.verify.events import VerifyItemDone
from personalscraper.verify.run import run_verify, verify_one
from tests.fixtures.config import CANONICAL_STAGING_DIRS
from tests.unit.app.tunnels.test_kernels import _kernels, _tunnel

# What the French catalogue says of a missing video and of a folder not named « Title (Year) »,
# read from it so the test retypes no French.
_FRENCH = (
    t("cli_verify.video_present.none_movie", language=Language.FR),
    t("cli_verify.dir_naming.movie_mismatch", name="Inception", language=Language.FR),
)


@pytest.fixture
def config(tmp_path: Path) -> Config:
    """A config whose staging is under ``tmp_path``.

    Args:
        tmp_path: The test's directory.

    Returns:
        The config.
    """
    return Config.model_validate(
        {
            "paths": {
                "torrent_complete_dir": str(tmp_path / "torrents"),
                "staging_dir": str(tmp_path / "staging"),
                "data_dir": str(tmp_path / ".data"),
            },
            "disks": [{"id": "disk_a", "path": str(tmp_path / "disk_a"), "categories": ["movies"]}],
            "staging_dirs": [s.model_dump() for s in CANONICAL_STAGING_DIRS],
        }
    )


def _blocked_movie(config: Config) -> Path:
    """An unscraped movie folder with no video and a name that is not « Title (Year) »: blocked by several checks.

    Args:
        config: The test's config.

    Returns:
        The folder.
    """
    folder = config.paths.staging_dir / "001-MOVIES" / "Inception"
    folder.mkdir(parents=True)
    return folder


class _LogRecorder:
    """Stands in for the module's structured logger and keeps each call's event and fields."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def info(self, event: str, **fields: Any) -> None:
        """Record an info line.

        Args:
            event: The event name.
            **fields: The line's fields.
        """
        self.calls.append((event, fields))


def _events(bus: EventBus) -> list[Event]:
    """Subscribe a list to the verify events of ``bus``.

    Args:
        bus: The bus.

    Returns:
        The list the events are appended to.
    """
    events: list[Event] = []
    bus.subscribe(VerifyItemDone, events.append)
    bus.subscribe(ItemProgressed, events.append)
    return events


def _assert_no_french(value: object) -> None:
    """Fail when ``value``'s text holds a French check sentence.

    Args:
        value: What a channel carries.
    """
    text = str(value)
    assert not any(fragment in text for fragment in _FRENCH), text


@pytest.mark.parametrize("path", ["verify_one", "run_verify"])
def test_the_log_line_the_event_and_the_blocked_details_carry_codes(
    path: str, config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ``verify_item_done`` line, ``VerifyItemDone`` and the blocked progress event name the failed checks.

    Args:
        path: Which entry point is driven: the tunnel's one-medium kernel or the step.
        config: The test's config.
        monkeypatch: Pytest's patcher.
    """
    folder = _blocked_movie(config)
    log = _LogRecorder()
    monkeypatch.setattr(verify_run, "log", log)
    bus = EventBus()
    events = _events(bus)

    with use_language(Language.FR):
        if path == "verify_one":
            verify_one(folder, Settings(), config, dry_run=True, fix=False, event_bus=bus)
        else:
            run_verify(Settings(), config, dry_run=True, fix=False, event_bus=bus)

    (_, line) = next(call for call in log.calls if call[0] == "verify_item_done")
    assert "dir_naming" in line["error_codes"] and "video_present" in line["error_codes"]
    assert "errors" not in line
    _assert_no_french(line)

    done = next(e for e in events if isinstance(e, VerifyItemDone))
    assert done.error_codes == line["error_codes"]
    assert done.errors == done.error_codes
    _assert_no_french(done)

    blocked = next(e for e in events if isinstance(e, ItemProgressed) and e.status == "blocked")
    assert blocked.details == {"error_codes": line["error_codes"]}
    _assert_no_french(blocked.details)


def test_the_step_issues_name_the_check_and_carry_no_sentence(config: Config) -> None:
    """A blocked item's ``VerifyIssue`` rows hold the check's code and no message.

    Args:
        config: The test's config.
    """
    folder = _blocked_movie(config)

    with use_language(Language.FR):
        report, _ = run_verify(Settings(), config, dry_run=True, fix=False, event_bus=EventBus())

    issues = report.details_payload["issues"]
    assert {issue["code"] for issue in issues} >= {"dir_naming", "video_present"}
    assert all(issue["path"] == folder.name and not issue["message"] for issue in issues)
    _assert_no_french(report.details_payload)


def test_the_rung_refusal_names_the_codes(config: Config) -> None:
    """A blocked medium's refusal text, kept in the tunnel's block details, names the failed checks by code.

    Args:
        config: The test's config.
    """
    folder = _blocked_movie(config)

    with use_language(Language.FR), pytest.raises(RungRefused) as refused:
        _kernels(config).verify(_tunnel(), folder)

    text = str(refused.value)
    assert text.startswith("verify blocked: ")
    assert "dir_naming" in text and "video_present" in text
    _assert_no_french(text)


def test_the_dispatch_rung_refusal_names_the_codes(config: Config) -> None:
    """A medium that no longer verifies when it would be filed is refused with the failed checks' codes.

    Args:
        config: The test's config.
    """
    folder = _blocked_movie(config)

    with use_language(Language.FR), pytest.raises(RungRefused) as refused:
        _kernels(config).dispatch(_tunnel(), folder)

    text = str(refused.value)
    assert text.startswith("verify blocked at dispatch: ")
    assert "dir_naming" in text and "video_present" in text
    _assert_no_french(text)
