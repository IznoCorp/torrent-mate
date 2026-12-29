"""What the trailers lack is said once, when the supervisor starts."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path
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


def _library(db: Path, videos: list[tuple[str, str, int, int]]) -> None:
    """Make a library index holding the videos given (folder, name, width, height)."""
    from personalscraper.indexer.db import apply_migrations

    migrations = Path(lacking.__file__).parents[1] / "indexer" / "migrations"
    with closing(sqlite3.connect(db)) as conn:
        apply_migrations(conn, migrations)
        conn.execute("INSERT INTO disk (id, uuid, label, mount_path, is_mounted) VALUES (1, 'u', 'd', '/disk', 1)")
        for number, (folder, name, width, height) in enumerate(videos, start=1):
            conn.execute("INSERT INTO path (id, disk_id, rel_path) VALUES (?, 1, ?)", (number, folder))
            conn.execute(
                "INSERT INTO media_file (id, path_id, filename, size_bytes, mtime_ns, scan_generation, "
                "last_verified_at) VALUES (?, ?, ?, 1, 0, 1, 0)",
                (number, number, name),
            )
            conn.execute(
                "INSERT INTO media_stream (file_id, idx, kind, width, height) VALUES (?, 0, 'video', ?, ?)",
                (number, width, height),
            )
        conn.commit()


def test_a_vertical_trailer_of_the_library_is_named_and_left(tmp_path: Path) -> None:
    """A film's and a show's are said in one line; an upright one and a vertical film are not."""
    db = tmp_path / "library.db"
    _library(
        db,
        [
            ("films/Rebecca (1940)", "Rebecca (1940)-trailer.mp4", 608, 1080),
            ("series/Show (2026)/Trailers", "Show (2026).mp4", 608, 1080),
            ("films/Heat (1995)", "Heat (1995)-trailer.mp4", 1920, 1080),
            ("films/Tall (2020)", "Tall (2020).mkv", 608, 1080),
        ],
    )
    with patch.object(lacking, "log") as log:
        lacking.log_vertical_trailers(db)
    log.warning.assert_called_once()
    log.error.assert_not_called()
    assert log.warning.call_args.kwargs["paths"] == [
        "/disk/films/Rebecca (1940)/Rebecca (1940)-trailer.mp4",
        "/disk/series/Show (2026)/Trailers/Show (2026).mp4",
    ]


@pytest.mark.parametrize("name", [None, "absent.db"])
def test_without_an_index_nothing_is_created_nor_raised(tmp_path: Path, name: str | None) -> None:
    """The supervisor starts whatever the index is."""
    lacking.log_vertical_trailers(None if name is None else tmp_path / name)
    assert list(tmp_path.iterdir()) == []
