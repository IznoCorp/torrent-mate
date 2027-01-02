"""The settings on v1 (K8 DESIGN § 2.7): the eight operations of the ``configuration`` tag.

Every test writes a copy of ``config.example`` and an env file of its own: the machine's
configuration and secrets are never read nor written. A restart is never spawned and no
tracker is called.
"""

from __future__ import annotations

import hashlib
import shutil
import sqlite3
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import json5
import pytest
from fastapi.testclient import TestClient

from personalscraper.acquire.domain import SeedObligation
from personalscraper.acquire.store import build_acquire_store
from personalscraper.api.tracker._errors import TrackerAuthError
from personalscraper.app import torrent_session
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.accounts.rights import WRITE_RIGHTS, Right
from personalscraper.app.configuration.events import ConfigurationChanged
from personalscraper.app.configuration.restart import BootProcess, record_boot
from personalscraper.app.services import AppServices
from personalscraper.app.supervisor.model import MaintenanceJob, RunKind, RunRequest, RunTrigger
from personalscraper.conf.environment import StoreName, store_path
from personalscraper.conf.models.config import Config
from tests.unit.app.trackers.read_fixtures import (
    FLOOR_S,
    HASH_A,
    HASH_B,
    NOW,
    FakeClient,
    Session,
    UnreachableClient,
    config_with,
    entry,
)

_EXAMPLE_DIR = Path(__file__).resolve().parents[2] / "config.example"

#: A value that must appear in no answer, no log and no stored answer.
CANARY = "s3cr3t-canary-7d31"

_VIEW = frozenset({Right.CONFIGURATION_VIEW})
_WRITE = frozenset({Right.CONFIGURATION_VIEW, Right.CONFIGURATION_WRITE})
_READ_ONLY = InstanceCeiling(forbidden=WRITE_RIGHTS, read_only=True)
_FREE_SPACE = "thresholds.min_free_space_disk_gb"


class _Probe:
    """A tracker client whose one call answers by the key it was built with."""

    def __init__(self, key: str) -> None:
        self.key = key

    def get_categories(self) -> dict[str, str]:
        """Refuse every key but ``good-key``.

        Returns:
            One category.

        Raises:
            TrackerAuthError: The key is not the good one.
        """
        if self.key != "good-key":
            raise TrackerAuthError(provider="c411", http_status=401, message="bad key")
        return {"Movies": "2000"}


class _Spawned:
    """A restart that still runs."""

    def poll(self) -> int | None:
        """Say it has not ended.

        Returns:
            ``None``.
        """
        return None


@pytest.fixture
def config_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The environment's configuration, a copy of the example one, named as a process names it.

    Args:
        tmp_path: Pytest temp directory.
        monkeypatch: Pytest monkeypatch.

    Returns:
        The directory.
    """
    target = tmp_path / "settings"
    shutil.copytree(_EXAMPLE_DIR, target)
    monkeypatch.setenv("PERSONALSCRAPER_CONFIG", str(target))
    for variable in ("GIT_AUTHOR_NAME", "GIT_COMMITTER_NAME"):
        monkeypatch.setenv(variable, "Test")
    for variable in ("GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL"):
        monkeypatch.setenv(variable, "test@example.invalid")
    monkeypatch.delenv("PERSONALSCRAPER_PM2_NAME", raising=False)
    monkeypatch.delenv("PERSONALSCRAPER_PM2_SUPERVISOR", raising=False)
    return target


@pytest.fixture
def env_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The environment's env file, holding a refused tracker key.

    Args:
        tmp_path: Pytest temp directory.
        monkeypatch: Pytest monkeypatch.

    Returns:
        Its path.
    """
    path = tmp_path / "env-file"
    path.write_text("C411_API_KEY=wrong-key\n", encoding="utf-8")
    monkeypatch.setenv("PERSONALSCRAPER_ENV_FILE", str(path))
    return path


@pytest.fixture
def client_for(config_dir: Path, env_path: Path, v1_client: Callable[..., TestClient]) -> Callable[..., TestClient]:
    """A signed-in client over the test's own configuration.

    Args:
        config_dir: The configuration directory, named before the services are built.
        env_path: The env file, named before the services are built.
        v1_client: The client factory.

    Returns:
        A callable ``make(rights, ceiling=None)``.
    """

    def make(rights: frozenset[Right], ceiling: InstanceCeiling | None = None) -> TestClient:
        """Sign in on a role of exactly these rights.

        Args:
            rights: The role's rights.
            ceiling: The instance ceiling, or the environment's.

        Returns:
            The client.
        """
        return v1_client(rights=rights, ceiling=ceiling)

    return make


def _services(client: TestClient) -> AppServices:
    """The services the client's application runs on.

    Args:
        client: The test client.

    Returns:
        Its services.
    """
    return client.app.state.services  # type: ignore[attr-defined,no-any-return]


def _digest(config_dir: Path, name: str) -> str:
    """Digest a file as a reader of it would.

    Args:
        config_dir: The directory.
        name: The file's name.

    Returns:
        Its SHA-256.
    """
    return hashlib.sha256((config_dir / f"{name}.json5").read_bytes()).hexdigest()


def _values(config_dir: Path, name: str) -> dict[str, Any]:
    """Parse a file.

    Args:
        config_dir: The directory.
        name: The file's name.

    Returns:
        What it holds.
    """
    return dict(json5.loads((config_dir / f"{name}.json5").read_text(encoding="utf-8")))


def _files(config_dir: Path) -> dict[str, bytes]:
    """Every configuration file of the directory.

    Args:
        config_dir: The directory.

    Returns:
        Their bytes by name.
    """
    return {path.name: path.read_bytes() for path in config_dir.glob("*.json5")}


def _save(
    client: TestClient,
    name: str,
    edits: dict[str, Any],
    digest: str,
    *,
    key: str | None = None,
    query: str = "",
) -> Any:
    """Save some of one file's settings.

    Args:
        client: The signed-in client.
        name: The file.
        edits: Each dotted key and its value.
        digest: The digest read.
        key: The ``Idempotency-Key``, if any.
        query: The query string, with its ``?``.

    Returns:
        The response.
    """
    headers = {} if key is None else {"Idempotency-Key": key}
    return client.put(f"/config/files/{name}{query}", json={"edits": edits, "digest": digest}, headers=headers)


def _stored(config: Config) -> str:
    """Everything the idempotency store holds, as text.

    Args:
        config: The configuration naming the ``app`` store.

    Returns:
        Its rows.
    """
    conn = sqlite3.connect(str(store_path(config.paths.data_dir, StoreName.APP)))
    try:
        return repr([tuple(row) for row in conn.execute("SELECT * FROM idempotency_record")])
    finally:
        conn.close()


_WRITES: tuple[tuple[str, str, Any], ...] = (
    ("put", "/config/files/thresholds", {"edits": {_FREE_SPACE: 42}, "digest": ""}),
    ("put", "/config/secrets", {"C411_API_KEY": "new"}),
    ("post", "/config/restart-web", None),
    ("get", "/config/restart-web", None),
)


class TestRights:
    """Who reads, who writes."""

    @pytest.mark.parametrize(("method", "path", "body"), _WRITES)
    def test_a_reader_cannot_write(
        self,
        client_for: Callable[..., TestClient],
        config_dir: Path,
        env_path: Path,
        method: str,
        path: str,
        body: Any,
    ) -> None:
        """403 ``right.missing`` on each write, and on what a restart is asked over; nothing written."""
        before = (_files(config_dir), env_path.read_bytes())

        response = client_for(_VIEW).request(method, path, json=body)

        assert (response.status_code, response.json()["code"]) == (403, "right.missing")
        assert (_files(config_dir), env_path.read_bytes()) == before

    @pytest.mark.parametrize(("method", "path", "body"), _WRITES)
    def test_a_read_only_instance_refuses_every_write(
        self,
        client_for: Callable[..., TestClient],
        config_dir: Path,
        env_path: Path,
        method: str,
        path: str,
        body: Any,
    ) -> None:
        """403 ``instance.forbidden_write`` for an account holding the right."""
        before = (_files(config_dir), env_path.read_bytes())

        response = client_for(_WRITE, ceiling=_READ_ONLY).request(method, path, json=body)

        assert (response.status_code, response.json()["code"]) == (403, "instance.forbidden_write")
        assert (_files(config_dir), env_path.read_bytes()) == before

    def test_a_read_only_instance_still_reads(self, client_for: Callable[..., TestClient]) -> None:
        """The reads answer there."""
        assert client_for(_VIEW, ceiling=_READ_ONLY).get("/config/files").status_code == 200

    @pytest.mark.parametrize(
        "path",
        ["/config/schema", "/config/files", "/config/files/paths", "/config/secrets", "/config/status"],
    )
    def test_a_read_without_a_right_is_refused(self, client_for: Callable[..., TestClient], path: str) -> None:
        """403 ``right.missing`` for an account holding none of the read's rights."""
        response = client_for(frozenset({Right.LIBRARY_READ})).get(path)

        assert (response.status_code, response.json()["code"]) == (403, "right.missing")


class TestReads:
    """The five reads, as the contract shapes them."""

    def test_the_settings_by_topic_with_each_files_digest(
        self, client_for: Callable[..., TestClient], config_dir: Path
    ) -> None:
        """Each topic names its files and their digests; an unset key is ``null``, ``precision`` left out."""
        response = client_for(_VIEW).get("/config/schema")

        assert response.status_code == 200
        topics = {topic["id"]: topic for topic in response.json()}
        acquisition = topics["acquisition"]
        assert acquisition["fileNames"] == [entry["name"] for entry in acquisition["files"]]
        assert {"name": "thresholds", "digest": _digest(config_dir, "thresholds")} in acquisition["files"]
        settings = {setting["key"]: setting for topic in topics.values() for setting in topic["settings"]}
        held = _values(config_dir, "thresholds")["thresholds"]["min_free_space_disk_gb"]
        assert settings[_FREE_SPACE]["file"] == "thresholds"
        assert settings[_FREE_SPACE]["type"] == "number"
        assert settings[_FREE_SPACE]["raw"] == held
        assert settings["acquire.db_path"]["raw"] is None
        assert "precision" not in settings["acquire.db_path"]
        # THE BOUNDS OF A NUMBER ARE SERVED, and left out where the model declares none.
        assert (settings["web.port"]["minimum"], settings["web.port"]["maximum"]) == (1, 65535)
        assert settings[_FREE_SPACE]["minimum"] == 0
        assert "maximum" not in settings[_FREE_SPACE]
        assert "minimum" not in settings["acquire.db_path"]
        # Whether the file writes the key: a default served is not a stored value (preprod reading, 2026-12-26).
        assert settings[_FREE_SPACE]["written"] is True
        assert settings["pipeline.tunnels.max_parallel"]["written"] is False

    def test_a_tracker_viewer_reads_the_tracker_settings_alone(self, client_for: Callable[..., TestClient]) -> None:
        """``trackers.view`` without ``configuration.view``: the trackers' settings, RWK's switches and bounds."""
        response = client_for(frozenset({Right.TRACKERS_VIEW})).get("/config/schema")

        keys = [setting["key"] for topic in response.json() for setting in topic["settings"]]
        assert {key for key in keys if not key.startswith("tracker.")} == {
            "rwk.mode",
            "rwk.disk_ceiling_gb",
            "rwk.free_space_floor_gb",
            *(f"rwk.trackers.{name}.{one}" for name in ("v3x", "draupnirr", "c411") for one in ("enabled", "batch")),
        }
        assert any(key.startswith("tracker.") for key in keys)

    def test_one_file_with_its_digest(self, client_for: Callable[..., TestClient], config_dir: Path) -> None:
        """The content as the file holds it, under the name asked."""
        response = client_for(_VIEW).get("/config/files/thresholds.json5")

        assert response.status_code == 200
        assert response.json() == {
            "name": "thresholds.json5",
            "values": _values(config_dir, "thresholds"),
            "digest": _digest(config_dir, "thresholds"),
            "shadowedKeys": [],
        }

    @pytest.mark.parametrize("name", ["nothing", "..%2Fsettings%2Fpaths"])
    def test_a_file_this_environment_does_not_have(self, client_for: Callable[..., TestClient], name: str) -> None:
        """404, never a path out of the directory."""
        response = client_for(_VIEW).get(f"/config/files/{name}")

        assert response.status_code == 404
        assert response.json()["code"] in {"configuration.file_unknown", "route.unknown"}

    def test_the_secrets_say_whether_each_is_set_and_never_a_value(
        self, client_for: Callable[..., TestClient], env_path: Path
    ) -> None:
        """``{key, defined}`` per name of ``.env.example``, the three kept to their commands left out."""
        env_path.write_text(f"C411_API_KEY={CANARY}\n", encoding="utf-8")

        response = client_for(_VIEW).get("/config/secrets")

        assert response.status_code == 200
        secrets = {entry["key"]: entry["defined"] for entry in response.json()}
        assert secrets["C411_API_KEY"] is True
        assert secrets["TMDB_API_KEY"] is False
        assert "WEB_JWT_SECRET" not in secrets
        assert CANARY not in response.text

    def test_a_process_that_started_before_a_change_owes_a_restart(
        self, client_for: Callable[..., TestClient], config_dir: Path, env_path: Path
    ) -> None:
        """The status names the process, and the list marks the file."""
        client = client_for(_VIEW)
        record_boot(_services(client).app_store.boots, BootProcess.WEB, config_dir=config_dir, env_path=env_path)
        assert client.get("/config/status").json() == {
            "restartRequired": False,
            "processes": [],
            "files": [],
            "restartAvailable": False,
        }

        path = config_dir / "thresholds.json5"
        held = json5.loads(path.read_text(encoding="utf-8"))
        held["thresholds"]["circuit_breaker_threshold"] = 7
        path.write_text(json5.dumps(held), encoding="utf-8")

        assert client.get("/config/status").json() == {
            "restartRequired": True,
            "processes": ["web"],
            "files": ["thresholds"],
            "restartAvailable": False,
        }
        files = {entry["name"]: entry["changed"] for entry in client.get("/config/files").json()}
        assert files["thresholds"] is True
        assert files["paths"] is False


class TestSave:
    """``PUT /config/files/{name}``."""

    def test_a_save_writes_the_file(self, client_for: Callable[..., TestClient], config_dir: Path) -> None:
        """The key is written over the version read."""
        response = _save(client_for(_WRITE), "thresholds", {_FREE_SPACE: 42}, _digest(config_dir, "thresholds"))

        assert (response.status_code, response.json()) == (
            200,
            {"conflict": False, "restartRequired": False, "crossSeedsKeptSeeding": {"owed": 0, "unknown": 0}},
        )
        assert _values(config_dir, "thresholds")["thresholds"]["min_free_space_disk_gb"] == 42

    def test_a_save_keeps_the_comments_of_the_file(
        self, client_for: Callable[..., TestClient], config_dir: Path
    ) -> None:
        """Only the changed value is written: the explanations stay byte for byte."""
        path = config_dir / "tracker.json5"
        before = path.read_bytes()

        edits = {"tracker.providers.c411.accepts_uploads": True}
        response = _save(client_for(_WRITE), "tracker", edits, _digest(config_dir, "tracker"))

        assert response.status_code == 200
        assert path.read_bytes() == before.replace(b"accepts_uploads: false", b"accepts_uploads: true", 1)

    def test_a_save_after_a_start_owes_a_restart_and_is_announced(
        self, client_for: Callable[..., TestClient], config_dir: Path, env_path: Path
    ) -> None:
        """The web started on the earlier file; one ``ConfigurationChanged`` goes out on the process's bus."""
        client = client_for(_WRITE)
        record_boot(_services(client).app_store.boots, BootProcess.WEB, config_dir=config_dir, env_path=env_path)
        announced: list[ConfigurationChanged] = []
        _services(client).event_bus.subscribe(ConfigurationChanged, announced.append)

        response = _save(client, "thresholds", {_FREE_SPACE: 42}, _digest(config_dir, "thresholds"))

        assert response.json() == {
            "conflict": False,
            "restartRequired": True,
            "crossSeedsKeptSeeding": {"owed": 0, "unknown": 0},
        }
        assert [event.file for event in announced] == ["thresholds"]

    def test_a_file_that_moved_is_a_conflict(self, client_for: Callable[..., TestClient], config_dir: Path) -> None:
        """An old digest: ``conflict`` and the bytes unchanged."""
        before = _files(config_dir)

        response = _save(client_for(_WRITE), "thresholds", {_FREE_SPACE: 42}, "0" * 64)

        assert (response.status_code, response.json()["conflict"]) == (200, True)
        assert _files(config_dir) == before

    def test_an_invalid_value_names_its_key(self, client_for: Callable[..., TestClient], config_dir: Path) -> None:
        """422 ``configuration.invalid`` with each key and its code, no value echoed."""
        response = _save(client_for(_WRITE), "thresholds", {_FREE_SPACE: CANARY}, _digest(config_dir, "thresholds"))

        assert response.status_code == 422
        assert response.json()["code"] == "configuration.invalid"
        assert response.json()["params"] == {"keys": [_FREE_SPACE], "codes": ["float_parsing"]}
        assert CANARY not in response.text

    @pytest.mark.parametrize("name", ["config", "local", "nothing"])
    def test_a_file_no_save_names(self, client_for: Callable[..., TestClient], config_dir: Path, name: str) -> None:
        """404 ``configuration.file_unknown``: the master, ``local.json5`` and an unknown name."""
        before = _files(config_dir)

        response = _save(client_for(_WRITE), name, {_FREE_SPACE: 42}, "")

        assert (response.status_code, response.json()["code"]) == (404, "configuration.file_unknown")
        assert _files(config_dir) == before

    def test_a_password_in_an_address_is_refused(self, client_for: Callable[..., TestClient], config_dir: Path) -> None:
        """422 ``configuration.password_in_url``, the password nowhere in the answer."""
        response = _save(
            client_for(_WRITE),
            "web",
            {"web.redis_url": f"redis://:{CANARY}@localhost:6379/0"},
            _digest(config_dir, "web"),
        )

        assert (response.status_code, response.json()["code"]) == (422, "configuration.password_in_url")
        assert CANARY not in response.text

    def test_a_failing_tracker_is_not_switched_on(
        self,
        client_for: Callable[..., TestClient],
        config_dir: Path,
        env_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """422 ``tracker.still_failing`` and the file unchanged; with the key replaced, accepted."""
        client = client_for(_WRITE)
        key = "tracker.providers.c411.enabled"

        def build_client(name: str, tracker_config: Any, *, event_bus: Any, env: Any, retry: Any) -> object:
            return _Probe(env.get("C411_API_KEY", ""))

        monkeypatch.setattr(_services(client).configuration.save, "_build_client", build_client)
        assert _save(client, "tracker", {key: False}, _digest(config_dir, "tracker")).status_code == 200
        before = _files(config_dir)

        refused = _save(client, "tracker", {key: True}, _digest(config_dir, "tracker"))

        assert (refused.status_code, refused.json()["code"]) == (422, "tracker.still_failing")
        assert refused.json()["params"] == {"tracker": "c411", "reason": "key_refused"}
        assert _files(config_dir) == before

        assert client.put("/config/secrets", json={"C411_API_KEY": "good-key"}).status_code == 200
        accepted = _save(client, "tracker", {key: True}, _digest(config_dir, "tracker"))
        assert (accepted.status_code, accepted.json()["conflict"]) == (200, False)
        assert _values(config_dir, "tracker")["tracker"]["providers"]["c411"]["enabled"] is True

    def test_a_body_without_a_digest_is_refused(self, client_for: Callable[..., TestClient]) -> None:
        """400 ``request.invalid``."""
        response = client_for(_WRITE).put("/config/files/thresholds", json={"edits": {}})

        assert (response.status_code, response.json()["code"]) == (400, "request.invalid")

    def test_a_replayed_save_answers_again_and_writes_nothing(
        self, client_for: Callable[..., TestClient], config_dir: Path
    ) -> None:
        """The first answer, even once the file has moved: without the key it would be a conflict."""
        client = client_for(_WRITE)
        digest = _digest(config_dir, "thresholds")
        first = _save(client, "thresholds", {_FREE_SPACE: 42}, digest, key="save-1")
        written = _files(config_dir)

        replayed = _save(client, "thresholds", {_FREE_SPACE: 42}, digest, key="save-1")

        assert (replayed.status_code, replayed.json()) == (200, first.json())
        assert replayed.json()["conflict"] is False
        assert _files(config_dir) == written


class _DeletingClient(FakeClient):
    """The fake client that also deletes, recording every call."""

    def __init__(self) -> None:
        """Hold the cross-seed's entry."""
        super().__init__([entry(HASH_B)])
        self.deletes: list[tuple[str, bool]] = []

    def delete(self, hash: str, *, delete_files: bool = False) -> None:
        """Record the call.

        Args:
            hash: The entry removed.
            delete_files: Whether its files go.
        """
        self.deletes.append((hash, delete_files))


class TestStopRunningCrossSeeds:
    """``updateConfigurationFile?stopRunningCrossSeeds=true`` over the composed application."""

    @pytest.fixture
    def test_config(self, test_config: Config) -> Config:
        """The synthetic configuration with a torrent client.

        Args:
            test_config: Synthetic ``Config`` fixture.

        Returns:
            The configuration the services are built over.
        """
        return config_with(test_config)

    @staticmethod
    def _seed(config: Config, tracker: str = "c411", *, seeding: str = "met") -> None:
        """Write one cross-seed running on a tracker.

        A switch turned off removes only an entry known to owe nothing more: one still owed, or
        unknown, is kept seeding.

        Args:
            config: Names ``acquire.db``.
            tracker: The tracker.
            seeding: ``met`` (its obligation stamped met), ``owed`` (written now, nothing seeded) or
                ``unrecorded`` (no obligation row at all).
        """
        store = build_acquire_store(config.acquire)
        try:
            store.cross_seed_pairs.write_outcome(
                HASH_A, tracker, state="active", at=NOW, via="search", entry_hash=HASH_B
            )
            if seeding == "unrecorded":
                return
            met = seeding == "met"
            store.seed.add(
                SeedObligation(
                    info_hash=HASH_B,
                    source_tracker=tracker,
                    min_seed_time_s=FLOOR_S,
                    min_ratio=1.0,
                    added_at=NOW - 2 * FLOOR_S if met else int(time.time()),
                    satisfied_at=NOW - FLOOR_S if met else None,
                    satisfied_by="seedTime" if met else None,
                )
            )
        finally:
            store.close()

    @staticmethod
    def _stop_cause(config: Config, tracker: str = "c411") -> tuple[str | None, str | None]:
        """Read the seeded pair.

        Args:
            config: Names ``acquire.db``.
            tracker: The tracker.

        Returns:
            Its state and stop cause.
        """
        store = build_acquire_store(config.acquire)
        try:
            pair = store.cross_seed_pairs.get(HASH_A, tracker)
            assert pair is not None
            return pair.state, pair.stop_cause
        finally:
            store.close()

    def _switch_off(
        self,
        monkeypatch: pytest.MonkeyPatch,
        signed_in: TestClient,
        config_dir: Path,
        client: FakeClient,
    ) -> Any:
        """Turn C411's switch on, then off with the flag, the process lending this client.

        Args:
            monkeypatch: Pytest monkeypatch.
            signed_in: The signed-in client.
            config_dir: The configuration directory.
            client: The download client.

        Returns:
            The answer of the second save.
        """
        session = Session(client)
        monkeypatch.setattr(torrent_session, "shared_torrent_client", lambda torrent: session())
        key = "tracker.providers.c411.cross_seed"
        assert _save(signed_in, "tracker", {key: True}, _digest(config_dir, "tracker")).status_code == 200
        return _save(
            signed_in,
            "tracker",
            {key: False},
            _digest(config_dir, "tracker"),
            query="?stopRunningCrossSeeds=true",
        )

    def test_the_running_pairs_are_stopped(
        self,
        client_for: Callable[..., TestClient],
        config_dir: Path,
        test_config: Config,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """200: the switch is off, the entry left without its files, the pair reads ``switch``."""
        self._seed(test_config)
        client = _DeletingClient()

        response = self._switch_off(monkeypatch, client_for(_WRITE), config_dir, client)

        assert response.status_code == 200
        assert response.json()["conflict"] is False
        assert _values(config_dir, "tracker")["tracker"]["providers"]["c411"]["cross_seed"] is False
        assert client.deletes == [(HASH_B, False)]
        assert self._stop_cause(test_config) == ("stopped", "switch")
        assert response.json()["crossSeedsKeptSeeding"] == {"owed": 0, "unknown": 0}

    @pytest.mark.parametrize(
        ("seeding", "kept"),
        [("owed", {"owed": 1, "unknown": 0}), ("unrecorded", {"owed": 0, "unknown": 1})],
    )
    def test_a_cross_seed_kept_seeding_is_said_on_the_answer(
        self,
        client_for: Callable[..., TestClient],
        config_dir: Path,
        test_config: Config,
        monkeypatch: pytest.MonkeyPatch,
        seeding: str,
        kept: dict[str, int],
    ) -> None:
        """200: the switch is off, the entry that still owes (or may) stays, and the answer counts it with its why."""
        self._seed(test_config, seeding=seeding)
        client = _DeletingClient()

        response = self._switch_off(monkeypatch, client_for(_WRITE), config_dir, client)

        assert response.status_code == 200
        assert _values(config_dir, "tracker")["tracker"]["providers"]["c411"]["cross_seed"] is False
        assert client.deletes == []
        assert self._stop_cause(test_config) == ("active", None)
        assert response.json()["crossSeedsKeptSeeding"] == kept

    def test_a_tracker_dropped_since_the_start_keeps_its_cross_seeds(
        self,
        client_for: Callable[..., TestClient],
        config_dir: Path,
        test_config: Config,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The process started with v3x on and the files no longer hold it: a save of another file stops nothing."""
        assert test_config.tracker.providers["v3x"].cross_seed is True
        self._seed(test_config, "v3x")
        client = _DeletingClient()
        session = Session(client)
        monkeypatch.setattr(torrent_session, "shared_torrent_client", lambda torrent: session())
        signed_in = client_for(_WRITE)
        providers = _values(config_dir, "tracker")["tracker"]["providers"]
        del providers["v3x"]
        dropped = {"tracker.providers": providers, "tracker.priority": ["c411", "draupnirr", "digitalcore"]}
        assert _save(signed_in, "tracker", dropped, _digest(config_dir, "tracker")).status_code == 200

        response = _save(
            signed_in,
            "thresholds",
            {_FREE_SPACE: 42},
            _digest(config_dir, "thresholds"),
            query="?stopRunningCrossSeeds=true",
        )

        assert response.status_code == 200
        assert client.deletes == []
        assert self._stop_cause(test_config, "v3x") == ("active", None)

    def test_a_client_that_does_not_answer_writes_nothing(
        self,
        client_for: Callable[..., TestClient],
        config_dir: Path,
        test_config: Config,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """503 ``download.client_unavailable``, the switch still on."""
        self._seed(test_config)

        response = self._switch_off(monkeypatch, client_for(_WRITE), config_dir, UnreachableClient([]))

        assert (response.status_code, response.json()["code"]) == (503, "download.client_unavailable")
        assert _values(config_dir, "tracker")["tracker"]["providers"]["c411"]["cross_seed"] is True
        assert self._stop_cause(test_config) == ("active", None)


class TestSecrets:
    """``PUT /config/secrets``: a value goes one way."""

    def test_a_write_lands_in_the_env_file_and_nowhere_else(
        self,
        client_for: Callable[..., TestClient],
        env_path: Path,
        test_config: Config,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Replayed with its key: the same answer, nothing written again, the canary in no store or log."""
        caplog.set_level("DEBUG")
        client = client_for(_WRITE)
        headers = {"Idempotency-Key": "secret-1"}

        first = client.put("/config/secrets", json={"C411_API_KEY": CANARY}, headers=headers)
        assert (first.status_code, first.json()) == (200, {"restartRequired": False})
        assert f"C411_API_KEY={CANARY}\n" in env_path.read_text(encoding="utf-8")
        env_path.write_text("C411_API_KEY=moved-since\n", encoding="utf-8")

        replayed = client.put("/config/secrets", json={"C411_API_KEY": CANARY}, headers=headers)

        assert (replayed.status_code, replayed.json()) == (200, first.json())
        assert env_path.read_text(encoding="utf-8") == "C411_API_KEY=moved-since\n"
        stored = _stored(test_config)
        assert "secret-1" in stored
        assert CANARY not in stored
        assert CANARY not in first.text + replayed.text + caplog.text

    def test_a_write_after_a_start_owes_a_restart(
        self, client_for: Callable[..., TestClient], config_dir: Path, env_path: Path
    ) -> None:
        """The web started on the earlier env file."""
        client = client_for(_WRITE)
        record_boot(_services(client).app_store.boots, BootProcess.WEB, config_dir=config_dir, env_path=env_path)

        response = client.put("/config/secrets", json={"C411_API_KEY": CANARY})

        assert (response.status_code, response.json()) == (200, {"restartRequired": True})

    @pytest.mark.parametrize(
        ("body", "status", "code"),
        [
            ({"WEB_JWT_SECRET": CANARY}, 422, "secret.unknown"),
            ({CANARY: "value"}, 422, "secret.unknown"),
            ({"C411_API_KEY": f"{CANARY}\n"}, 422, "secret.invalid"),
            ({"C411_API_KEY": [CANARY]}, 400, "request.invalid"),
            (CANARY, 400, "request.invalid"),
        ],
    )
    def test_each_refusal_writes_nothing_and_echoes_no_value(
        self,
        client_for: Callable[..., TestClient],
        env_path: Path,
        caplog: pytest.LogCaptureFixture,
        body: Any,
        status: int,
        code: str,
    ) -> None:
        """A name not offered, a value the file cannot hold, a body of another shape."""
        caplog.set_level("DEBUG")
        before = env_path.read_bytes()

        response = client_for(_WRITE).put("/config/secrets", json=body)

        assert (response.status_code, response.json()["code"]) == (status, code)
        assert env_path.read_bytes() == before
        assert CANARY not in response.text + caplog.text


class TestRestart:
    """``POST /config/restart-web``."""

    def test_an_instance_that_names_no_app_refuses(self, client_for: Callable[..., TestClient]) -> None:
        """409 ``restart.not_configured``."""
        response = client_for(_WRITE).post("/config/restart-web")

        assert (response.status_code, response.json()["code"]) == (409, "restart.not_configured")

    def test_what_a_restart_does_to_the_work_under_way(
        self, client_for: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``GET``: 409 without its two apps, else each run under way and its fate, in the contract's words."""
        client = client_for(_WRITE)
        assert client.get("/config/restart-web").json()["code"] == "restart.not_configured"
        monkeypatch.setenv("PERSONALSCRAPER_PM2_NAME", "stub-web")
        monkeypatch.setenv("PERSONALSCRAPER_PM2_SUPERVISOR", "stub-supervisor")
        restart = _services(client).configuration.restart
        assert client.get("/config/restart-web").json() == {"running": []}
        asked = RunRequest.ask(
            RunKind.MAINTENANCE,
            RunTrigger.WEB,
            MaintenanceJob("library-index", dry_run=False),
            AccountId("a"),
            1.0,
        )
        monkeypatch.setattr(restart, "_running", lambda: (asked,))
        monkeypatch.setattr(restart, "_takes_workers", lambda app: app == "stub-supervisor")

        assert client.get("/config/restart-web").json() == {
            "running": [{"kind": "maintenance", "command": "library-index", "dryRun": False, "fate": "stopped"}]
        }

    def test_an_instance_that_names_its_two_apps_says_a_restart_can_be_asked(
        self, client_for: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """One name alone is not enough: the ask would be refused."""
        client = client_for(_VIEW)
        monkeypatch.setenv("PERSONALSCRAPER_PM2_NAME", "stub-web")
        assert client.get("/config/status").json()["restartAvailable"] is False
        monkeypatch.setenv("PERSONALSCRAPER_PM2_SUPERVISOR", "stub-supervisor")
        assert client.get("/config/status").json()["restartAvailable"] is True

    def test_the_two_apps_of_this_environment_are_asked_once(
        self, client_for: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``{ok: true}``; a second press while one runs starts nothing."""
        client = client_for(_WRITE)
        monkeypatch.setenv("PERSONALSCRAPER_PM2_NAME", "stub-web")
        monkeypatch.setenv("PERSONALSCRAPER_PM2_SUPERVISOR", "stub-supervisor")
        spawned: list[list[str]] = []

        def spawn(command: list[str]) -> _Spawned:
            spawned.append(command)
            return _Spawned()

        monkeypatch.setattr(_services(client).configuration.restart, "_spawn", spawn)

        answers = [client.post("/config/restart-web") for _ in range(2)]

        assert [(answer.status_code, answer.json()) for answer in answers] == [(200, {"ok": True})] * 2
        (command,) = spawned
        assert "pm2 restart stub-supervisor; pm2 restart stub-web" in command[-1]


class TestSwitchesReadAgain:
    """``PATCH /config/files/{name}`` on a cross-seed switch: read again, never owed a restart (K6 DESIGN § 2.7)."""

    @pytest.fixture
    def test_config(self, test_config: Config) -> Config:
        """The synthetic configuration with the trackers the roster lists.

        Args:
            test_config: The synthetic configuration.

        Returns:
            The configuration.
        """
        return config_with(test_config)

    def test_a_saved_cross_seed_switch_shows_at_once_and_owes_no_restart(
        self,
        client_for: Callable[..., TestClient],
        config_dir: Path,
        env_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The roster reads the switches again from the files: the next read says them, no restart asked."""
        session = Session(FakeClient([]))
        monkeypatch.setattr(torrent_session, "shared_torrent_client", lambda torrent: session())
        client = client_for(_WRITE | {Right.TRACKERS_VIEW})
        record_boot(_services(client).app_store.boots, BootProcess.WEB, config_dir=config_dir, env_path=env_path)

        def c411() -> dict[str, Any]:
            return next(one for one in client.get("/trackers").json() if one["name"] == "c411")["crossSeed"]

        assert (c411()["enabled"], c411()["engineEnabled"]) == (False, False)
        switch = {"tracker.providers.c411.cross_seed": True}
        saved = _save(client, "tracker", switch, _digest(config_dir, "tracker"))
        engine = _save(client, "watch_seed", {"cross_seed.enabled": True}, _digest(config_dir, "watch_seed"))

        assert saved.json() == {
            "conflict": False,
            "restartRequired": False,
            "crossSeedsKeptSeeding": {"owed": 0, "unknown": 0},
        }
        assert engine.json() == {
            "conflict": False,
            "restartRequired": False,
            "crossSeedsKeptSeeding": {"owed": 0, "unknown": 0},
        }
        assert (c411()["enabled"], c411()["engineEnabled"]) == (True, True)
