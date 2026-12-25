"""``web.plex_sign_in_only``: Plex serves the sign-in and nothing else (row 741).

The K9 rehearsal runs on a copy of the production library while sharing the production Plex server, so
the preprod keeps ``PLEX_TOKEN`` empty: the section refresh, the deletion refresh with its empty-trash and
the match writes must stay off. An empty token also left the sign-in without a server (``plex_sign_in.no_server``,
a 503 on ``POST /auth/plex/start``). The switch gives the sign-in its client and every other consumer none.

Every test composes the REAL services (``build_app_services``, ``EngineKernels``, ``_build_subscribers``,
``SystemReads``): the only fake is plex.tv's PIN, the network edge behind the door. The consumers of the process's
Plex client, each by its entry path:

* the sign-in door (``composition._build_plex_sign_in``);
* the deletion's refresh and empty-trash (``LibraryDeletion._plex``);
* the match correction (``TunnelService._plex``);
* the match rung of the engine's tunnels (``EngineKernels.by_rung``);
* the post-dispatch refresh (``subscribers.plex.build_plex_subscriber``);
* the supervisor's lift and dependency probes (``supervise.library_plex_factory``);
* the hand command ``plex-guard`` (``commands.plex_guard``).
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from personalscraper.api.plex import PlexClient
from personalscraper.api.plex_account import PlexAccountClient, PlexPin
from personalscraper.app.accounts.plex_sign_in import PlexPinStarted
from personalscraper.app.composition import build_app_services
from personalscraper.app.errors import AppUnavailable
from personalscraper.app.services import AppServices
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor import execution
from personalscraper.app.system.components import dependency_probes
from personalscraper.app.system.events import ServiceState
from personalscraper.app.system.reads import SystemReads
from personalscraper.app.tunnels.kernels import EngineKernels
from personalscraper.app.tunnels.model import Rung
from personalscraper.conf.environment import Environment
from personalscraper.conf.models.api_config import TorrentClientEntry, TorrentConfig
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.web import WebConfig
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.subscribers.plex import PlexSubscriber
from tests._destruction_journal import RecordingJournal

_TOKEN = "planted-server-token"
_URL = "http://plex.example.invalid:32400"


def _settings(token: str = _TOKEN) -> Settings:
    """Settings naming a Plex server, with or without its token.

    Args:
        token: The server's token.

    Returns:
        The settings, read from no ``.env``.
    """
    return Settings(_env_file=None, plex_url=_URL, plex_token=token)  # type: ignore[call-arg]


def _config(config: Config, *, sign_in_only: bool) -> Config:
    """The test configuration with the switch set and the door's forward address given.

    Args:
        config: The hermetic test configuration.
        sign_in_only: The switch.

    Returns:
        A copy of it.
    """
    web = config.web.model_copy(update={"plex_sign_in_only": sign_in_only, "plex_forward_url": "https://tm.example/"})
    return config.model_copy(update={"web": web})


@pytest.fixture
def pin(monkeypatch: pytest.MonkeyPatch) -> None:
    """plex.tv answers a PIN: the network edge behind the door, the only thing faked."""
    monkeypatch.setattr(PlexAccountClient, "create_pin", lambda self: PlexPin(id=7, code="abcd", expires_at=None))


@pytest.fixture
def services_on(test_config: Config) -> Iterator[AppServices]:
    """The real services, the switch ON and a token set.

    Args:
        test_config: The hermetic configuration.

    Yields:
        The services; closed afterwards.
    """
    services = build_app_services(_config(test_config, sign_in_only=True), _settings(), event_bus=EventBus())
    try:
        yield services
    finally:
        services.close()


@pytest.fixture
def services_off(test_config: Config) -> Iterator[AppServices]:
    """The real services, the switch OFF and a token set: today's behaviour.

    Args:
        test_config: The hermetic configuration.

    Yields:
        The services; closed afterwards.
    """
    services = build_app_services(_config(test_config, sign_in_only=False), _settings(), event_bus=EventBus())
    try:
        yield services
    finally:
        services.close()


# -- the key --------------------------------------------------------------------------------------------------------


def test_the_switch_is_off_by_default() -> None:
    """No key written: Plex serves every consumer, as before the switch."""
    assert WebConfig().plex_sign_in_only is False


def test_the_example_configuration_carries_the_switch_off() -> None:
    """The overlay the loader seeds from names the key, set to ``false``."""
    from personalscraper.conf.loader import load_config_dir

    example = Path(__file__).resolve().parents[3] / "config.example"

    assert "plex_sign_in_only: false" in (example / "web.json5").read_text(encoding="utf-8")
    assert load_config_dir(example).web.plex_sign_in_only is False


# -- the sign-in ----------------------------------------------------------------------------------------------------


def test_the_sign_in_starts_with_the_switch_on(services_on: AppServices, pin: None) -> None:
    """Switch on, token set: ``PlexSignIn.start`` answers a PIN instead of raising ``no_server``."""
    started = services_on.plex_sign_in.start("client")

    assert isinstance(started, PlexPinStarted)
    assert started.pin_id == 7


def test_the_sign_in_door_holds_the_server_and_its_token_with_the_switch_on(services_on: AppServices) -> None:
    """The door keeps the client the cross-check needs and the server's own token."""
    door = services_on.plex_sign_in

    assert isinstance(door._server, PlexClient)
    assert door._server.base_url == _URL
    assert door._server_token == _TOKEN


def test_without_a_token_the_sign_in_still_has_no_server_with_the_switch_on(test_config: Config) -> None:
    """The switch grants nothing by itself: no ``PLEX_TOKEN``, no server, and the start is refused."""
    services = build_app_services(_config(test_config, sign_in_only=True), _settings(""), event_bus=EventBus())
    try:
        with pytest.raises(AppUnavailable):
            services.plex_sign_in.start("client")
        assert services.deletion._plex is None
    finally:
        services.close()


# -- the library's services -----------------------------------------------------------------------------------------


def test_the_deletion_gets_no_client_with_the_switch_on(services_on: AppServices) -> None:
    """Entry path: the deletion's section refresh and empty-trash. No client, so it reports Plex not configured."""
    assert services_on.deletion._plex is None


def test_the_match_correction_gets_no_client_with_the_switch_on(services_on: AppServices) -> None:
    """Entry path: a tunnel's Plex match correction goes to no server."""
    assert services_on.tunnels.tunnels._plex is None


# -- the other processes' consumers ---------------------------------------------------------------------------------


def _kernels(config: Config, settings: Settings) -> EngineKernels:
    """The engine's kernels over a configuration and its settings.

    Args:
        config: The configuration.
        settings: The settings.

    Returns:
        The kernels, over a mock registry and no acquire lobe.
    """
    return EngineKernels(
        config=config,
        settings=settings,
        event_bus=EventBus(),
        registry=MagicMock(),
        torrent_client=None,
        acquire=None,
        destruction=RecordingJournal(),
    )


def test_the_engine_has_no_match_rung_with_the_switch_on(test_config: Config) -> None:
    """Entry path: the tunnels' Plex rung, which writes the match, is not built."""
    kernels = _kernels(_config(test_config, sign_in_only=True), _settings()).by_rung()

    assert Rung.PLEX not in kernels


def test_the_post_dispatch_refresh_is_not_wired_with_the_switch_on(test_config: Config) -> None:
    """Entry path: a run's subscribers hold no Plex refresh, so a dispatch refreshes no section."""
    subscribers = execution._build_subscribers(
        EventBus(),
        _config(test_config, sign_in_only=True),
        _settings(),
        console=None,
        verbose=False,
        headless=True,
        no_console=True,
        dry_run=True,
        run_id="run",
    )
    try:
        assert subscribers.plex is None
    finally:
        subscribers.close()


@pytest.mark.parametrize(("sign_in_only", "clients"), [(True, 0), (False, 1)])
def test_the_dispatch_command_builds_its_plex_refresh_unless_the_switch_is_on(
    test_config: Config, monkeypatch: pytest.MonkeyPatch, sign_in_only: bool, clients: int
) -> None:
    """Entry path: ``personalscraper dispatch``, the second dispatch root, builds a Plex client only off the switch."""
    import inspect
    from types import SimpleNamespace

    from personalscraper.commands.pipeline import dispatch

    built: list[str] = []
    real_init = PlexClient.__init__

    def counting_init(self: PlexClient, *args: object, **kwargs: object) -> None:
        built.append("client")
        real_init(self, *args, **kwargs)  # type: ignore[arg-type]

    def stop(*args: object, **kwargs: object) -> None:
        raise RuntimeError("the dispatch itself is not under test")

    monkeypatch.setattr(PlexClient, "__init__", counting_init)
    monkeypatch.setattr("personalscraper.dispatch.run.run_dispatch", stop)
    monkeypatch.setattr("personalscraper.pipeline_steps.resolve_dispatch_authority", lambda context: {})
    config = _config(test_config, sign_in_only=sign_in_only)
    app_context = SimpleNamespace(event_bus=EventBus(), acquire=None, destruction=None)
    bundle = SimpleNamespace(app_context=app_context, settings=_settings())

    with pytest.raises(RuntimeError, match="not under test"):
        inspect.unwrap(dispatch)(
            SimpleNamespace(obj=SimpleNamespace(config=config)), dry_run=True, no_post_maintenance=True, bundle=bundle
        )

    assert len(built) == clients


def test_the_supervisor_probes_get_no_plex_client_with_the_switch_on(test_config: Config) -> None:
    """Entry path: the lift probes and the dependency probe are built over no Plex client, so nothing asks it."""
    from personalscraper.commands.supervise import library_plex_factory

    factory = library_plex_factory(_config(test_config, sign_in_only=True), _settings())
    probes = dependency_probes(_config(test_config, sign_in_only=True), registry=None, plex=factory)

    assert factory is None
    assert probes["plex"]() is None


def test_plex_guard_reaches_no_plex_client_with_the_switch_on(
    test_config: Config, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Entry path: the hand command ``plex-guard`` (``--repair`` writes matches) stops before it builds a client."""
    import inspect
    import io
    from types import SimpleNamespace

    from rich.console import Console

    from personalscraper.cli_state import state
    from personalscraper.commands.plex_guard import plex_guard
    from personalscraper.i18n import t

    built: list[str] = []
    monkeypatch.setattr(PlexClient, "__init__", lambda self, *args, **kwargs: built.append("client"))
    buffer = io.StringIO()
    monkeypatch.setitem(state, "console", Console(file=buffer, width=200, color_system=None))
    bundle = SimpleNamespace(
        indexer_conn=object(), config=_config(test_config, sign_in_only=True), settings=_settings()
    )

    with pytest.raises(Exception) as stopped:  # noqa: PT011 — typer.Exit, whose class is the CLI's
        inspect.unwrap(plex_guard)(None, repair=True, item_id=None, bundle=bundle)

    assert getattr(stopped.value, "exit_code", None) == 1
    assert t("cli_acquisition.plex_guard.sign_in_only") in buffer.getvalue()
    assert built == []


# -- what the dependencies page reads -------------------------------------------------------------------------------


def _reads(config: Config, tmp_path: Path, *, token: bool = True) -> tuple[SystemReads, AppStore]:
    """The system reads over *config* and an empty ``app.db``.

    Args:
        config: The configuration (copied with an enabled torrent client).
        tmp_path: A directory.
        token: Whether a ``PLEX_TOKEN`` is set (the door has its server).

    Returns:
        ``(reads, store)``; the caller closes the store.
    """
    # A torrent client that is on: the test config has none, which the dependencies page now says « disabled », and
    # these tests ask whether Plex alone carries a restriction.
    config = config.model_copy(
        update={"torrent": TorrentConfig(active="qbit", clients={"qbit": TorrentClientEntry(enabled=True)})}
    )
    store = AppStore(tmp_path / "app.db")
    reads = SystemReads(
        config, store, library_db=tmp_path / "library.db", environment=Environment.PROD, plex_token_set=token
    )
    return reads, store


def test_the_dependencies_page_says_sign_in_only_for_plex(test_config: Config, tmp_path: Path) -> None:
    """The Plex dependency carries the restriction, never ``reachable`` and never ``offline``; the others none."""
    reads, store = _reads(_config(test_config, sign_in_only=True), tmp_path)
    try:
        facts = {fact.id: fact for fact in reads.dependencies()}
    finally:
        store.close()

    assert facts["plex"].restriction == "sign_in_only"
    assert facts["plex"].state is ServiceState.UNKNOWN
    assert {fact.restriction for fact in facts.values() if fact.id != "plex"} == {None}


def test_the_dependencies_page_reads_no_restriction_without_a_token(test_config: Config, tmp_path: Path) -> None:
    """Switch on but no ``PLEX_TOKEN``: the door has no server, so no dependency is said « sign-in only »."""
    reads, store = _reads(_config(test_config, sign_in_only=True), tmp_path, token=False)
    try:
        facts = reads.dependencies()
    finally:
        store.close()

    assert {fact.restriction for fact in facts} == {None}


def test_the_dependencies_page_reads_no_restriction_with_the_switch_off(test_config: Config, tmp_path: Path) -> None:
    """Switch off: no dependency is restricted."""
    reads, store = _reads(_config(test_config, sign_in_only=False), tmp_path)
    try:
        facts = reads.dependencies()
    finally:
        store.close()

    assert {fact.restriction for fact in facts} == {None}


def test_a_stale_reachable_row_does_not_outlive_the_switch(test_config: Config, tmp_path: Path) -> None:
    """A ``reachable`` Plex row left by a full-token period is not served once the switch is on."""
    from personalscraper.app.store.component_repository import Component, ComponentKind, ComponentState

    reads, store = _reads(_config(test_config, sign_in_only=True), tmp_path)
    try:
        store.components.save(Component(ComponentKind.DEPENDENCY, "plex", ComponentState.REACHABLE, 1.0, 2.0))
        fact = next(f for f in reads.dependencies() if f.id == "plex")
    finally:
        store.close()

    assert fact.state is ServiceState.UNKNOWN
    assert fact.restriction == "sign_in_only"


# -- the switch off: everything as today ----------------------------------------------------------------------------


def test_with_the_switch_off_and_a_token_every_consumer_holds_its_client(
    services_off: AppServices, test_config: Config
) -> None:
    """Switch off, token set: the door, the deletion and the match correction hold the one client; the rung is built."""
    door = services_off.plex_sign_in._server

    assert isinstance(door, PlexClient)
    assert services_off.deletion._plex is door
    assert services_off.tunnels.tunnels._plex is door
    assert Rung.PLEX in _kernels(_config(test_config, sign_in_only=False), _settings()).by_rung()


def test_with_the_switch_off_and_a_token_the_refresh_is_wired(test_config: Config) -> None:
    """Switch off, token set: the run's subscribers hold the Plex refresh."""
    subscribers = execution._build_subscribers(
        EventBus(),
        _config(test_config, sign_in_only=False),
        _settings(),
        console=None,
        verbose=False,
        headless=True,
        no_console=True,
        dry_run=True,
        run_id="run",
    )
    try:
        assert isinstance(subscribers.plex, PlexSubscriber)
    finally:
        subscribers.close()


def test_with_the_switch_off_and_a_token_the_probes_hold_a_plex_client_factory(test_config: Config) -> None:
    """Switch off, token set: the supervisor's probes are built over a factory of the server's client."""
    from personalscraper.commands.supervise import library_plex_factory

    factory = library_plex_factory(_config(test_config, sign_in_only=False), _settings())

    assert factory is not None
    client = factory()
    assert isinstance(client, PlexClient)
    assert client.base_url == _URL


def test_the_library_settings_blank_only_the_token(test_config: Config) -> None:
    """The one gate: switch on, the library settings keep the address and lose the token; off, they are the same."""
    from personalscraper.conf.plex_scope import library_settings

    settings = _settings()
    on = library_settings(_config(test_config, sign_in_only=True), settings)

    assert on.plex_token == ""
    assert on.plex_url == _URL
    assert settings.plex_token == _TOKEN  # the sign-in's own settings are untouched
    assert library_settings(_config(test_config, sign_in_only=False), settings) is settings
