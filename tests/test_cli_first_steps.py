"""What a person who has nothing yet reads from the command line: a reason, never a traceback."""

from __future__ import annotations

from collections.abc import Callable
from io import StringIO
from pathlib import Path

import pytest
import typer
from rich.console import Console

from personalscraper.api.metadata.registry import ConfigIssue, RegistryConfigError
from personalscraper.api.tracker._errors import TrackerConfigError, TrackerConfigIssue
from personalscraper.cli_helpers import handle_cli_errors
from personalscraper.cli_state import state
from personalscraper.conf.loader import ConfigValidationError, load_config
from personalscraper.core._contracts import ApiError

_EXAMPLE = Path(__file__).resolve().parents[1] / "config.example"


def _missing_key() -> Exception:
    """A metadata provider without its key.

    Returns:
        The refusal.
    """
    issue = ConfigIssue(
        code="missing_credentials",
        section="Searchable",
        provider="tmdb",
        message="Required credential TMDB_API_KEY is not set",
    )
    return RegistryConfigError([issue])


def _missing_tracker_key() -> Exception:
    """A tracker without its key.

    Returns:
        The refusal.
    """
    issue = TrackerConfigIssue(
        severity="error", code="missing_credentials", provider="c411", message="C411_API_KEY is not set"
    )
    return TrackerConfigError([issue])


def _client_away() -> Exception:
    """A torrent client that does not answer.

    Returns:
        The refusal.
    """
    return ApiError(provider="qbittorrent", http_status=0, message="qBittorrent unreachable at localhost:8080")


@pytest.mark.parametrize(
    ("failure", "reason"),
    [
        (_missing_key, "TMDB_API_KEY"),
        (_missing_tracker_key, "C411_API_KEY"),
        (_client_away, "qBittorrent unreachable at localhost:8080"),
    ],
)
def test_what_is_missing_is_said_in_a_line(
    failure: Callable[[], Exception], reason: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The command ends with the reason and code 1."""
    written = StringIO()
    monkeypatch.setitem(state, "console", Console(file=written, width=400))

    @handle_cli_errors
    def command() -> None:
        """Fail as a command does on a fresh machine."""
        raise failure()

    with pytest.raises(typer.Exit) as ended:
        command()

    assert ended.value.exit_code == 1
    assert reason in written.getvalue()


def test_a_refused_configuration_gives_its_reason_alone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Nothing of what the configuration holds is printed beside it."""
    folder = tmp_path / "config"
    folder.mkdir()
    for one in _EXAMPLE.glob("*.json5"):
        (folder / one.name).write_text(one.read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.delenv("PERSONALSCRAPER_ENV", raising=False)

    with pytest.raises(ConfigValidationError) as refused:
        load_config(folder)

    assert "PERSONALSCRAPER_ENV is not set" in str(refused.value)
    assert "input_value" not in str(refused.value)
