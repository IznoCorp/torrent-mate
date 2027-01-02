"""The ``coherence-check`` job over invented stores: clean, holding an anomaly, and with the client silent."""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from personalscraper.api.torrent import _factory
from personalscraper.app.jobs import coherence
from personalscraper.conf.models.config import Config
from personalscraper.core.app_store import ensure_app_schema
from personalscraper.core.event_bus import EventBus
from personalscraper.core.run_history_port import RunErrorCode
from personalscraper.core.sqlite import apply_migrations as apply_acquire_migrations
from personalscraper.indexer.db import apply_migrations as apply_indexer_migrations

_ROOT = Path(__file__).resolve().parents[4]


class _Client:
    """A torrent client that holds nothing."""

    def get_all_hashes(self) -> set[str]:
        """Answer no torrent.

        Returns:
            The empty set.
        """
        return set()


@pytest.fixture
def config(test_config: Config) -> Config:
    """The synthetic configuration over three empty, migrated stores.

    Args:
        test_config: The synthetic configuration.

    Returns:
        The configuration.
    """
    acquire, library = test_config.acquire.db_path, test_config.indexer.db_path
    assert acquire is not None and library is not None
    for path in (acquire, library, test_config.app_db_path):
        path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(acquire)) as conn:
        apply_acquire_migrations(conn, _ROOT / "personalscraper" / "acquire" / "migrations")
        conn.commit()
    with closing(sqlite3.connect(library)) as conn:
        apply_indexer_migrations(conn, _ROOT / "personalscraper" / "indexer" / "migrations")
        conn.commit()
    ensure_app_schema(test_config.app_db_path)
    return test_config


def _client(monkeypatch: pytest.MonkeyPatch, *, answers: bool) -> None:
    """Put an invented torrent client in the place of the configured one.

    Args:
        monkeypatch: The test's patcher.
        answers: Whether it answers.
    """

    def build(*_args: object, **_kwargs: object) -> _Client:
        if not answers:
            raise ConnectionError("silent")
        return _Client()

    monkeypatch.setattr(_factory, "build_active_torrent_client", build)


def _follow_without_id(config: Config) -> None:
    """Follow an invented show that no provider identifies.

    Args:
        config: The configuration.
    """
    with closing(sqlite3.connect(str(config.acquire.db_path))) as conn:
        conn.execute(
            "INSERT INTO followed_series (id, media_ref_json, title, active, kind, added_at, poster_url) "
            "VALUES (1, ?, 'Invented Show', 1, 'movie', 0, 'https://example.invalid/p.jpg')",
            (json.dumps({}),),
        )
        conn.commit()


def _run(config: Config) -> coherence.JobResult:
    """Run the job.

    Args:
        config: The configuration.

    Returns:
        Its result.
    """
    return coherence.run(config, object(), event_bus=EventBus(), row=None)  # type: ignore[arg-type]


def test_clean_stores_find_nothing(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """Nothing found: a success that says so."""
    _client(monkeypatch, answers=True)
    result = _run(config)
    assert (result.code, result.warned, result.incomplete) == (0, False, False)
    assert result.error_code is RunErrorCode.COHERENCE_CHECKED
    assert result.error_params == {"count": 0}
    assert result.error is None


def test_an_anomaly_is_found_and_named_without_failing(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """An anomaly warns, with its rule, its title and its line; the job did not fail."""
    _client(monkeypatch, answers=True)
    _follow_without_id(config)
    result = _run(config)
    assert (result.code, result.warned) == (0, True)
    assert result.error_params == {"count": 1, "FOLLOW_NO_REF": 1, "FOLLOW_NO_REF_titles": "Invented Show"}
    assert result.error is not None and "[FOLLOW_NO_REF] Invented Show" in result.error


def test_a_silent_client_is_not_read_and_is_no_anomaly(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """The client could not be read: incomplete, never a warning nor a failure."""
    _client(monkeypatch, answers=False)
    result = _run(config)
    assert (result.code, result.warned, result.incomplete) == (0, False, True)
    assert result.error_params == {"count": 0, "client_unread": 1}


def test_the_library_disks_are_not_read(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """A file the index holds on a disk that does not have it is not looked for at night."""
    _client(monkeypatch, answers=True)
    module = coherence.script("check-library-coherence")
    seen: list[str] = []
    monkeypatch.setattr(module, "_names_in", seen.append)
    with closing(sqlite3.connect(str(config.indexer.db_path))) as conn:
        conn.execute("INSERT INTO disk(uuid, label, mount_path, is_mounted) VALUES ('u', 'D', '/nowhere', 1)")
        conn.execute("INSERT INTO path(disk_id, rel_path) VALUES (1, 'films/Invented (2020)')")
        conn.execute(
            "INSERT INTO media_file(path_id, filename, size_bytes, mtime_ns, oshash, scan_generation, "
            "last_verified_at) VALUES (1, 'a.mkv', 1, 0, 'x', 1, 0)"
        )
        conn.commit()
    result = _run(config)
    assert result.error_params == {"count": 0}
    assert seen == []


def test_a_missing_store_is_a_failure(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """A check that could not run raises: the run closes ``error``, never « nothing found »."""
    _client(monkeypatch, answers=True)
    assert config.indexer.db_path is not None
    config.indexer.db_path.unlink()
    with pytest.raises(Exception, match="library.db not found"):
        _run(config)


@pytest.mark.parametrize("catalogue", ["en", "fr"])
def test_every_rule_has_its_words(catalogue: str) -> None:
    """Each rule the checks can count has a sentence in both languages."""
    rules: set[str] = set()
    for name in ("check-acquisition-coherence", "check-library-coherence"):
        source = (_ROOT / "scripts" / f"{name}.py").read_text(encoding="utf-8")
        rules |= set(re.findall(r'(?:rule=|Anomaly\(\s*)"([A-Z_]+)"', source))
    words = json.loads((_ROOT / "webui" / "design" / "src" / "i18n" / f"{catalogue}.json").read_text("utf-8"))
    said = words["screens"]["run"]["coherence"]["rules"]
    assert len(rules) > 20
    assert rules - {"DISK_NOT_READ"} <= set(said)
