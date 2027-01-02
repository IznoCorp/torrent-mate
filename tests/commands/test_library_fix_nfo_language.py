"""``library-fix-nfo-language``: a dry run unless asked, its lines in words, and the last run taken back."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from personalscraper.commands.library import fix_nfo_language
from personalscraper.conf.models.config import Config
from tests._doubles.write_hold import free_hold
from tests.commands._e2e_helpers import run_cli
from tests.maintenance.test_nfo_language import _Catalogue, _tree, show

__all__ = ["show"]


@pytest.fixture
def run(monkeypatch: pytest.MonkeyPatch, test_config: Config) -> Callable[..., dict[str, Any]]:
    """Run the command over the invented library, the provider a double.

    Args:
        monkeypatch: The test's patcher.
        test_config: The configuration.

    Returns:
        What runs it with some arguments.
    """
    monkeypatch.setattr(fix_nfo_language, "_catalogue", lambda _config: _Catalogue())
    monkeypatch.setattr("personalscraper.conf.loader.load_config", lambda *_a, **_k: test_config)
    monkeypatch.setattr("personalscraper.cli_helpers.catalogue_hold.write_hold", free_hold())

    def call(*args: str) -> dict[str, Any]:
        """Run it and decode what it prints.

        Args:
            *args: The arguments.

        Returns:
            The result.
        """
        result = run_cli(["--format", "json", "library-fix-nfo-language", *args])
        assert result.exit_code == 0, result.output
        raw = re.sub(r"\x1b\[[0-9;]*m", "", result.stdout)
        return json.loads(raw[raw.index("{\n") :])

    return call


def test_the_command_lists_rewrites_and_takes_back(run: Callable[..., dict[str, Any]], show: Path) -> None:
    """Without ``--apply`` nothing is written, and ``--undo --apply`` restores every byte."""
    before = _tree(show)

    trial = run()

    assert trial["apply"] is False
    assert (trial["texts_to_rewrite"], trial["texts_left"], trial["shows_not_read"]) == (8, 1, 0)
    [group] = trial["nfo_groups"]
    assert group["title"] == show.name
    assert "tvshow.nfo: to rewrite (title, summary)" in group["notes"]
    assert "Saison 01/S01E02.nfo: left as it is, someone's own text (summary)" in group["notes"]
    assert _tree(show) == before

    assert run("--apply")["texts_rewritten"] == 8
    assert run("--undo")["files_to_restore"] == 4
    assert run("--undo", "--apply")["files_restored"] == 4
    assert _tree(show) == before


def test_a_silent_provider_is_counted_and_named(
    run: Callable[..., dict[str, Any]], monkeypatch: pytest.MonkeyPatch, show: Path
) -> None:
    """Nothing to rewrite is never what a provider that did not answer reads as."""
    monkeypatch.setattr(fix_nfo_language, "_catalogue", lambda _config: _Catalogue(silent=True))

    result = run()

    assert (result["texts_to_rewrite"], result["shows_compared"], result["shows_not_read"]) == (0, 0, 1)
    assert {"entry": show.name, "reason": "catalogue"} in result["unread"]
