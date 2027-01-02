"""An entry whose time is over leaves the file at the next write: nothing else ever took it away."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from personalscraper.core.json_ttl_cache import JsonTTLCache


def test_a_write_takes_away_what_has_expired_and_nothing_else(tmp_path: Path) -> None:
    """Every read and every write goes through the whole file, which held each name it was ever given."""
    path = tmp_path / "cache.json"
    cache = JsonTTLCache(path)
    for name in ("over", "still good", "not readable"):
        cache.set(name, name, 3600)
    held = json.loads(path.read_text(encoding="utf-8"))
    held["over"]["cached_at"] = (datetime.now(UTC) - timedelta(hours=2)).isoformat()
    held["not readable"]["cached_at"] = "yesterday"
    path.write_text(json.dumps(held), encoding="utf-8")

    cache.set("new", "new", 3600)

    assert sorted(json.loads(path.read_text(encoding="utf-8"))) == ["new", "not readable", "still good"]
    assert cache.get("still good") == "still good"
