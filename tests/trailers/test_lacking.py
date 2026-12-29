"""What the trailers lack is said once, when the supervisor starts."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest

from personalscraper.trailers import lacking


def _said(monkeypatch: pytest.MonkeyPatch, *, key: str, solver: str | None, enabled: bool = True) -> list[str]:
    """The lines logged for one machine."""
    monkeypatch.delenv("YOUTUBE_API_KEY", raising=False)
    config: Any = SimpleNamespace(trailers=SimpleNamespace(enabled=enabled))
    settings: Any = SimpleNamespace(youtube_api_key=key)
    with patch.object(lacking, "missing_solver", return_value=solver), patch.object(lacking, "log") as log:
        lacking.log_what_trailers_lack(config, settings)
    return [call.args[0] for call in log.warning.call_args_list]


def test_each_lack_is_one_line(monkeypatch: pytest.MonkeyPatch) -> None:
    """No key and no runtime: a line each; neither with both, nor with the trailers off."""
    both = ["trailers_solver_missing", "trailers_youtube_api_key_missing"]
    assert _said(monkeypatch, key="", solver="javascript runtime") == both
    assert _said(monkeypatch, key="k", solver=None) == []
    assert _said(monkeypatch, key="", solver="yt-dlp-ejs", enabled=False) == []
