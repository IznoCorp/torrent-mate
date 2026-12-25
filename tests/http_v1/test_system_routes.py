"""The ``system`` routes: ``readHealth`` to anybody, ``readVersion`` to a session; services, dependencies, errors."""

from __future__ import annotations

import dataclasses
import sqlite3
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi import Request
from fastapi.testclient import TestClient

from personalscraper.app import build_info as build_info_module
from personalscraper.app.accounts.actor import Actor, RoleKind
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.rights import Right
from personalscraper.app.build_info import BUILD_INFO, BuildInfo, read_build_commit
from personalscraper.app.composition import build_app_services
from personalscraper.app.services import AppServices
from personalscraper.app.store.component_repository import Component, ComponentKind, ComponentState
from personalscraper.conf.models.api_config import TorrentClientEntry, TorrentConfig
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.app_store import ensure_app_schema
from personalscraper.core.event_bus import EventBus
from personalscraper.http_v1.app import create_v1_app
from personalscraper.http_v1.perimeter import ActorResolver

# An ordinary role holding no right: readVersion asks a session, never a right.
_GUEST = Actor(
    account_id="a3",
    name="Carol",
    role_id="r3",
    role_kind=RoleKind.ORDINARY,
    role_rights=frozenset(),
    ceiling=InstanceCeiling(forbidden=frozenset(), read_only=True),
)


class _StubResolver:
    """A resolver that signs every request in as one actor."""

    def resolve(self, request: Request) -> Actor | None:
        """Answer the guest.

        Args:
            request: The request (unused).

        Returns:
            The guest actor.
        """
        return _GUEST


def _client(config: Config, services: AppServices, resolver: ActorResolver | None) -> TestClient:
    """Build a client on the v1 sub-application.

    Args:
        config: The synthetic config.
        services: The application services the routes call.
        resolver: The actor resolver; ``None`` signs nobody in.

    Returns:
        The test client.
    """
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    return TestClient(create_v1_app(config, settings, services, resolver=resolver), raise_server_exceptions=False)


def test_without_a_session_is_auth_required(test_config: Config, make_v1_services: Callable[[], AppServices]) -> None:
    """No session: 401 ``auth.required``, as a Problem."""
    services = make_v1_services()

    response = _client(test_config, services, None).get("/version")

    assert response.status_code == 401
    assert response.json()["code"] == "auth.required"


def test_signed_in_answers_the_services_build(test_config: Config, make_v1_services: Callable[[], AppServices]) -> None:
    """Any signed-in account, even rightless on a read-only instance, reads the services' build."""
    services = dataclasses.replace(make_v1_services(), build_info=BuildInfo(version="9.9.9", commit="feedbee"))

    response = _client(test_config, services, _StubResolver()).get("/version")

    assert response.status_code == 200
    assert response.json() == {"version": "9.9.9", "commit": "feedbee"}


def test_composition_serves_the_boot_build(test_config: Config) -> None:
    """The composed services answer this package's version and the commit read at boot."""
    services = build_app_services(test_config, Settings(_env_file=None), event_bus=EventBus())  # type: ignore[call-arg]

    response = _client(test_config, services, _StubResolver()).get("/version")

    assert response.json() == {"version": BUILD_INFO.version, "commit": BUILD_INFO.commit}


def test_commit_is_the_boot_value_after_a_redeploy(test_config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """R27: a ``BUILD_COMMIT`` stamped after boot never changes what the running process answers.

    A stale process re-reading the freshly stamped file would pass itself off as the
    new build, and the deploy's post-check could no longer catch a failed restart.
    """
    services = build_app_services(test_config, Settings(_env_file=None), event_bus=EventBus())  # type: ignore[call-arg]
    client = _client(test_config, services, _StubResolver())
    first = client.get("/version").json()["commit"]

    monkeypatch.setattr(build_info_module, "read_build_commit", lambda static_dir: "post-deploy-sha")
    second = client.get("/version").json()["commit"]
    rebuilt = build_app_services(test_config, Settings(_env_file=None), event_bus=EventBus())  # type: ignore[call-arg]

    assert second == first != "post-deploy-sha"
    assert rebuilt.build_info.commit == first


class _NoResolver:
    """A resolver that fails the test when a session is looked for."""

    def resolve(self, request: Request) -> Actor | None:
        """Refuse to be asked.

        Args:
            request: The request (unused).

        Raises:
            AssertionError: Always.
        """
        raise AssertionError("a public operation looked for a session")


def test_health_answers_the_boot_commit_without_a_session_or_a_store(
    test_config: Config, make_v1_services: Callable[[], AppServices], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Anybody reads ``readHealth``: ``200`` and the served commit, no session looked for, no database opened."""
    services = dataclasses.replace(make_v1_services(), build_info=BuildInfo(version="9.9.9", commit="feedbee"))
    client = _client(test_config, services, _NoResolver())

    def _no_store(*args: object, **kwargs: object) -> None:
        """Refuse any database.

        Raises:
            AssertionError: Always.
        """
        raise AssertionError("readHealth opened a store")

    monkeypatch.setattr(sqlite3, "connect", _no_store)

    response = client.get("/health", headers={"Cookie": "tm_v1_session=stale"})

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "buildCommit": "feedbee"}


def test_health_keeps_the_boot_commit_after_a_redeploy(test_config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """A stamp changed after the boot is not read again: the deploy catches a process that did not restart."""
    services = build_app_services(test_config, Settings(_env_file=None), event_bus=EventBus())  # type: ignore[call-arg]
    client = _client(test_config, services, None)

    monkeypatch.setattr(build_info_module, "read_build_commit", lambda stamp_dir: "post-deploy-sha")

    assert client.get("/health").json()["buildCommit"] == BUILD_INFO.commit != "post-deploy-sha"


def test_health_without_a_stamp_is_dev(
    test_config: Config, make_v1_services: Callable[[], AppServices], tmp_path: Path
) -> None:
    """A checkout no deploy stamped answers ``dev``."""
    build = BuildInfo(version="9.9.9", commit=read_build_commit(tmp_path))
    services = dataclasses.replace(make_v1_services(), build_info=build)

    response = _client(test_config, services, None).get("/health")

    assert response.json() == {"status": "ok", "buildCommit": "dev"}


_READS = ("/system/services", "/system/dependencies", "/system/errors")


@pytest.fixture
def reader(v1_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """A signed-in account holding ``system.view`` alone, on a staging instance.

    Args:
        v1_client: The client factory.
        monkeypatch: Names the environment before the services are built.

    Returns:
        The client.
    """
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "staging")
    return v1_client(rights=frozenset({Right.SYSTEM_VIEW}))


def _services_of(client: TestClient) -> AppServices:
    """The services the client's application calls.

    Args:
        client: The test client.

    Returns:
        The services.
    """
    services: AppServices = client.app.state.services  # type: ignore[attr-defined]
    return services


@pytest.mark.parametrize("path", _READS)
def test_each_read_asks_a_session_and_system_view(path: str, v1_client: Callable[..., TestClient]) -> None:
    """401 without a session; 403 ``right.missing`` without ``system.view``."""
    anonymous = v1_client(role=None).get(path)
    stranger = v1_client(rights=frozenset({Right.LIBRARY_READ})).get(path)

    assert (anonymous.status_code, anonymous.json()["code"]) == (401, "auth.required")
    assert (stranger.status_code, stranger.json()["code"]) == (403, "right.missing")


def test_the_services_of_the_site_as_the_watch_saw_them(reader: TestClient) -> None:
    """A live engine: its watch's rows are served; a service never looked at is unknown."""
    store = _services_of(reader).app_store
    store.lease.claim(1, "host", time.time(), 600.0, lambda pid: True)
    store.components.save(Component(ComponentKind.SERVICE, "web", ComponentState.REACHABLE, 10.0, 20.0))

    response = reader.get("/system/services")

    assert response.status_code == 200
    assert response.json() == [
        {"id": "web", "state": "reachable", "since": 10.0, "checkedAt": 20.0},
        {"id": "supervisor", "state": "unknown", "since": None, "checkedAt": None},
        {"id": "autodeploy", "state": "unknown", "since": None, "checkedAt": None},
    ]


def test_with_the_engine_down_a_dependency_is_unknown_since_its_last_look(reader: TestClient) -> None:
    """Not known is not reachable; ``checkedAt`` says when it was last looked at."""
    store = _services_of(reader).app_store
    store.components.save(Component(ComponentKind.DEPENDENCY, "plex", ComponentState.REACHABLE, 10.0, 20.0))

    response = reader.get("/system/dependencies")

    assert response.status_code == 200
    facts = {fact["id"]: fact for fact in response.json()}
    assert list(facts) == ["redis", "qbittorrent", "plex", "tmdb", "tvdb"]
    assert facts["plex"] == {"id": "plex", "state": "unknown", "since": None, "checkedAt": 20.0}


@pytest.fixture
def reader_with_token(v1_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """The same reader, its services built with a ``PLEX_TOKEN`` set: the sign-in door has its server.

    Args:
        v1_client: The client factory.
        monkeypatch: Names the environment and sets the token before the services are built.

    Returns:
        The client.
    """
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "staging")
    monkeypatch.setenv("PLEX_URL", "http://plex.invalid:32400")
    monkeypatch.setenv("PLEX_TOKEN", "test-token")
    return v1_client(rights=frozenset({Right.SYSTEM_VIEW}))


def test_plex_is_said_sign_in_only_where_it_serves_nothing_else(
    test_config: Config, reader_with_token: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``web.plex_sign_in_only`` with a token: Plex says ``restriction`` and no state, whatever its row says."""
    reader = reader_with_token
    # A torrent client that is on: the test config has none, which Système now says « disabled ».
    monkeypatch.setattr(
        test_config, "torrent", TorrentConfig(active="qbit", clients={"qbit": TorrentClientEntry(enabled=True)})
    )
    monkeypatch.setattr(test_config.web, "plex_sign_in_only", True)
    store = _services_of(reader).app_store
    store.components.save(Component(ComponentKind.DEPENDENCY, "plex", ComponentState.REACHABLE, 10.0, 20.0))

    response = reader.get("/system/dependencies")

    assert response.status_code == 200
    facts = {fact["id"]: fact for fact in response.json()}
    assert facts["plex"] == {
        "id": "plex",
        "state": "unknown",
        "since": None,
        "checkedAt": None,
        "restriction": "sign_in_only",
    }
    assert all("restriction" not in fact for key, fact in facts.items() if key != "plex")


def test_plex_is_not_said_sign_in_only_without_a_token(
    test_config: Config, reader: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The switch ON but no ``PLEX_TOKEN``: the door has no server, so the page says no « sign-in only »."""
    monkeypatch.delenv("PLEX_TOKEN", raising=False)
    monkeypatch.setattr(test_config.web, "plex_sign_in_only", True)
    store = _services_of(reader).app_store
    store.components.save(Component(ComponentKind.DEPENDENCY, "plex", ComponentState.REACHABLE, 10.0, 20.0))

    response = reader.get("/system/dependencies")

    assert response.status_code == 200
    plex = {fact["id"]: fact for fact in response.json()}["plex"]
    assert "restriction" not in plex


def test_a_torrent_client_switched_off_is_said_disabled_never_unknown(
    test_config: Config, reader: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A configured client with ``enabled: false`` says ``restriction: disabled``, whatever its old row says."""
    monkeypatch.setattr(
        test_config, "torrent", TorrentConfig(active="qbit", clients={"qbit": TorrentClientEntry(enabled=False)})
    )
    store = _services_of(reader).app_store
    store.components.save(Component(ComponentKind.DEPENDENCY, "qbittorrent", ComponentState.REACHABLE, 10.0, 20.0))

    response = reader.get("/system/dependencies")

    assert response.status_code == 200
    facts = {fact["id"]: fact for fact in response.json()}
    assert facts["qbittorrent"] == {
        "id": "qbittorrent",
        "state": "unknown",
        "since": None,
        "checkedAt": None,
        "restriction": "disabled",
    }
    assert all("restriction" not in fact for key, fact in facts.items() if key != "qbittorrent")


def test_a_torrent_client_never_configured_is_said_disabled_as_a_switched_off_one(
    test_config: Config, reader: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No active client at all is the same off state as a disabled one (``client_off``): never « unknown »."""
    monkeypatch.setattr(test_config, "torrent", TorrentConfig(active="", clients={}))

    response = reader.get("/system/dependencies")

    assert response.status_code == 200
    qbittorrent = {fact["id"]: fact for fact in response.json()}["qbittorrent"]
    assert qbittorrent == {
        "id": "qbittorrent",
        "state": "unknown",
        "since": None,
        "checkedAt": None,
        "restriction": "disabled",
    }


def test_a_torrent_client_switched_on_that_is_silent_stays_unknown_without_restriction(
    test_config: Config, reader: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Configured and enabled but never looked at: ``unknown``, and no restriction is claimed."""
    monkeypatch.setattr(
        test_config, "torrent", TorrentConfig(active="qbit", clients={"qbit": TorrentClientEntry(enabled=True)})
    )

    response = reader.get("/system/dependencies")

    qbittorrent = {fact["id"]: fact for fact in response.json()}["qbittorrent"]
    assert qbittorrent == {"id": "qbittorrent", "state": "unknown", "since": None, "checkedAt": None}


def test_the_errors_of_the_week(test_config: Config, reader: TestClient) -> None:
    """A history with no run: nothing failed out of nothing."""
    test_config.app_db_path.parent.mkdir(parents=True, exist_ok=True)
    ensure_app_schema(test_config.app_db_path)

    response = reader.get("/system/errors")

    assert response.status_code == 200
    assert response.json() == {"total": 0, "outOf": 0, "latest": None}


def test_the_errors_without_an_index_are_a_503(test_config: Config, reader: TestClient) -> None:
    """The run history unreadable (no ``pipeline_run``): ``library.unavailable``, never a week without a fault."""
    with sqlite3.connect(str(test_config.app_db_path)) as conn:
        conn.execute("DROP TABLE pipeline_run")
    conn.close()
    response = reader.get("/system/errors")

    assert (response.status_code, response.json()["code"]) == (503, "library.unavailable")
