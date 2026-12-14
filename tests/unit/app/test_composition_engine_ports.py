"""The composition root hands the engine its three ``app.db`` ports (k9 P17a, DESIGN § 2.6)."""

from __future__ import annotations

from personalscraper.app.composition import build_engine_ports
from personalscraper.conf.models.config import Config


def test_the_ports_are_built_over_the_environments_app_db(test_config: Config) -> None:
    """Each port writes the environment's ``app.db``: a line it takes is read back from that file."""
    from personalscraper.core.app_store import ensure_app_schema
    from personalscraper.indexer.destructive_journal import list_recent

    config = test_config
    ensure_app_schema(config.app_db_path)

    ports = build_engine_ports(config)

    ports.run_history.insert("run-composed", "cli", False, 4242)
    assert ports.run_history.running_runs() == [("run-composed", 4242)]
    ports.destruction.record(op="delete", path="/disk/Composed (2021)", actor="engine")
    assert [row["path"] for row in list_recent(config.app_db_path)] == ["/disk/Composed (2021)"]
