"""What the engine writes alone is what the application's three reads serve (k9 P17a, PLAN red line 1).

A process that never imports ``personalscraper.app`` writes a run, a decision and a destruction in the
environment's ``app.db``. The application's own routes (the run history, the decisions, the destructive
log), built over the same configuration, read them: a reader that looked in another store would serve
nothing and fail here, whatever path a test handed it.
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from collections.abc import Callable
from pathlib import Path
from typing import Final

from fastapi.testclient import TestClient

from personalscraper.app.accounts.rights import Right
from personalscraper.conf.models.config import Config
from personalscraper.conf.staging import folder_name
from personalscraper.indexer.db import ensure_library_schema

_RIGHTS: Final = frozenset({Right.SYSTEM_VIEW, Right.ACQUISITION_SEE_OTHERS})

# The child writes through the engine's own writers and reports the application modules it loaded.
_ENGINE_ONLY: Final = textwrap.dedent(
    """
    import json, sys
    from pathlib import Path

    from personalscraper.indexer.destructive_journal import record_destruction
    from personalscraper.pipeline_history import PipelineRunWriter
    from personalscraper.scraper.decision_writer import DecisionWriter

    db, folder = Path(sys.argv[1]), sys.argv[2]
    writer = PipelineRunWriter(db)
    writer.insert("run-engine", trigger="cli", dry_run=False, pid=1, kind="pipeline")
    writer.finalize("run-engine", "success")
    DecisionWriter(db).upsert(folder, "movie", "Engine", 2020, "ambiguous", "[]", "run-engine")
    record_destruction(db, op="delete", path="/disk/Engine (2020)", actor="engine", run_uid="run-engine")
    print(json.dumps(sorted(name for name in sys.modules if name.startswith("personalscraper.app."))))
    """
)


def test_the_run_the_decision_and_the_destruction_of_the_engine_alone_are_served(
    v1_client: Callable[..., TestClient], test_config: Config, tmp_path: Path
) -> None:
    """Each of the three routes serves the line the engine wrote, and the engine loaded no application module.

    The folder is served by its name alone: the reader may not act on it (``pipeline.control``).
    """
    category = folder_name(next(one for one in test_config.staging_dirs if one.file_type == "movie"))
    folder = test_config.paths.staging_dir / category / "Engine (2020)"
    folder.mkdir(parents=True)
    (folder / "video.mkv").write_bytes(b"x")
    assert test_config.indexer.db_path is not None
    ensure_library_schema(Path(test_config.indexer.db_path))  # the log route asks the index too
    client = v1_client(rights=_RIGHTS)

    done = subprocess.run(  # noqa: S603 — fixed interpreter and script
        [sys.executable, "-c", _ENGINE_ONLY, str(test_config.app_db_path), str(folder)],
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ},
        timeout=120,
    )

    assert done.stdout.strip().splitlines()[-1] == "[]", "the engine loaded the application layer"
    history = client.get("/pipeline/history")
    assert history.status_code == 200 and [run["runUid"] for run in history.json()["runs"]] == ["run-engine"]
    decisions = client.get("/decisions/")
    assert decisions.status_code == 200
    assert [(one["folder"], one["reason"]) for one in decisions.json()["pending"]] == [(folder.name, "ambiguous")]
    log = client.get("/maintenance/destructive-log")
    assert log.status_code == 200
    assert [(row["op"], row["path"], row["runUid"]) for row in log.json()["rows"]] == [
        ("delete", "/disk/Engine (2020)", "run-engine")
    ]
