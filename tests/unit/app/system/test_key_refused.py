"""A provider that refuses its key is not said silent: the probe, the watch, the fact and the push ([947]).

A metadata provider answering 401 or 403 answers: it refuses the key it is given. The component watch knew
two looks, "answers" and "does not", so the System card and the push said such a provider does not
answer, and sent their reader to wait for what only a new key repairs.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from personalscraper.api.notify.fcm import PushMessage
from personalscraper.app.accounts.actor import SYSTEM_ROLE_ID
from personalscraper.app.accounts.model import Account
from personalscraper.app.notifications.push_events import AppStoreAccounts, AppStoreSwitches, PushRelay
from personalscraper.app.notifications.push_memory import PushMemory
from personalscraper.app.store.component_repository import Component, ComponentKind, ComponentState
from personalscraper.app.store.store import AppStore
from personalscraper.app.system.components import ComponentWatch, SupervisorLooks
from personalscraper.app.system.events import ServiceState, ServiceStateChanged
from personalscraper.app.system.reads import ComponentFact
from personalscraper.app.tunnels.probes import EngineLiftProbes, ProviderLook
from personalscraper.core._contracts import ApiError
from personalscraper.core.event_bus import EventBus
from personalscraper.http_v1.models.system import DependencyFact
from personalscraper.i18n import Language
from personalscraper.push.dispatch import DispatchReport


class _Clock:
    """A clock the test moves."""

    def __init__(self) -> None:
        """Start at 1000."""
        self.now = 1000.0

    def __call__(self) -> float:
        """Read it.

        Returns:
            The epoch.
        """
        return self.now


class _Push:
    """Records each fan-out."""

    def __init__(self) -> None:
        """Start with nothing sent."""
        self.sent: list[tuple[str, PushMessage]] = []

    def notify_account(self, account_id: str, message: PushMessage) -> DispatchReport:
        """Record the fan-out.

        Args:
            account_id: The account.
            message: The message.

        Returns:
            One device took it.
        """
        self.sent.append((account_id, message))
        return DispatchReport(delivered=1)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[AppStore]:
    """An ``app.db``.

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The store.
    """
    app_store = AppStore(tmp_path / "app.db")
    try:
        yield app_store
    finally:
        app_store.close()


def _probes(error: Exception | None) -> EngineLiftProbes:
    """Lift probes over a registry whose one provider's search raises, or returns.

    Args:
        error: What the search raises; ``None`` when it returns.

    Returns:
        The probes.
    """
    registry = MagicMock()
    registry.get.return_value.search.side_effect = error
    return EngineLiftProbes(SimpleNamespace(), torrent_client=None, registry=registry)  # type: ignore[arg-type]


@pytest.mark.parametrize("status", [401, 403])
def test_a_provider_answering_401_or_403_refuses_its_key(status: int) -> None:
    """The look tells a refused key from a silence.

    Args:
        status: What the provider answered.
    """
    refused = ApiError(provider="tvdb", http_status=status, message="Unauthorized")

    assert _probes(refused).provider_look("tvdb") is ProviderLook.KEY_REFUSED


def test_a_refused_key_wrapped_by_the_client_is_still_read() -> None:
    """A client that wraps what the transport raised keeps the refusal as its cause."""
    try:
        try:
            raise ApiError(provider="tmdb", http_status=401, message="Invalid API key")
        except ApiError as inner:
            raise ApiError(provider="tmdb", http_status=0, message="search failed") from inner
    except ApiError as wrapped:
        refused = wrapped

    assert _probes(refused).provider_look("tmdb") is ProviderLook.KEY_REFUSED


def test_a_provider_that_times_out_is_silent_and_one_that_returns_answers() -> None:
    """The two looks the watch already knew are unchanged."""
    silent = ApiError(provider="tmdb", http_status=0, message="timed out")

    assert _probes(silent).provider_look("tmdb") is ProviderLook.SILENT
    assert _probes(None).provider_look("tmdb") is ProviderLook.ANSWERS


def _looks(watch: ComponentWatch, look: ProviderLook) -> SupervisorLooks:
    """The supervisor's looks at TVDB alone, over a probe that answers one look.

    Args:
        watch: The watch.
        look: What the probe answers.

    Returns:
        The looks.
    """
    return SupervisorLooks(watch, services={}, dependencies={"tvdb": lambda: look}, pm2=dict, timeout_s=5.0)


def test_two_looks_refused_make_the_dependency_offline_with_its_key_refused(store: AppStore) -> None:
    """The row keeps why it is offline, and the event says it."""
    clock, bus = _Clock(), EventBus()
    seen: list[ServiceStateChanged] = []
    bus.subscribe(ServiceStateChanged, seen.append)
    looks = _looks(ComponentWatch(store, bus, clock=clock), ProviderLook.KEY_REFUSED)

    for _ in range(3):
        looks.tick(clock.now)
        looks.join()
        clock.now += 300

    row = store.components.get(ComponentKind.DEPENDENCY, "tvdb")
    assert row is not None
    assert (row.state, row.key_refused) == (ComponentState.OFFLINE, True)
    assert [(event.state, event.key_refused) for event in seen] == [(ServiceState.OFFLINE, True)]


def test_a_silence_after_a_refused_key_is_said_and_an_answer_clears_it(store: AppStore) -> None:
    """The cause follows the look: a key refused then a silence is a change, and an answer holds none."""
    clock, bus = _Clock(), EventBus()
    seen: list[ServiceStateChanged] = []
    bus.subscribe(ServiceStateChanged, seen.append)
    watch = ComponentWatch(store, bus, clock=clock)

    for look in (ProviderLook.KEY_REFUSED, ProviderLook.KEY_REFUSED, ProviderLook.SILENT, ProviderLook.ANSWERS):
        looks = _looks(watch, look)
        looks.tick(clock.now)
        looks.join()
        clock.now += 300

    assert [(event.state, event.key_refused) for event in seen] == [
        (ServiceState.OFFLINE, True),
        (ServiceState.OFFLINE, False),
        (ServiceState.REACHABLE, False),
    ]
    row = store.components.get(ComponentKind.DEPENDENCY, "tvdb")
    assert row is not None and row.key_refused is False


def test_the_fact_says_key_refused_only_when_it_is(store: AppStore) -> None:
    """The wire carries ``keyRefused`` for an offline dependency whose key is refused, and leaves it out otherwise."""
    refused = DependencyFact.from_fact(ComponentFact("tvdb", ServiceState.OFFLINE, 6.0, 7.0, key_refused=True))
    silent = DependencyFact.from_fact(ComponentFact("tvdb", ServiceState.OFFLINE, 6.0, 7.0))

    assert refused.model_dump(by_alias=True, exclude_unset=True)["keyRefused"] is True
    assert "keyRefused" not in silent.model_dump(by_alias=True, exclude_unset=True)


def test_a_row_saved_with_its_key_refused_is_read_back(store: AppStore) -> None:
    """The store keeps the cause beside the state."""
    store.components.save(
        Component(ComponentKind.DEPENDENCY, "tmdb", ComponentState.OFFLINE, 6.0, 7.0, 2, key_refused=True)
    )

    row = store.components.get(ComponentKind.DEPENDENCY, "tmdb")

    assert row is not None and row.key_refused is True


def test_the_push_of_a_refused_key_says_so(store: AppStore, tmp_path: Path) -> None:
    """The push carries the refused key's own code, never the outage's."""
    store.accounts.insert_account(
        Account(
            id="account-admin",  # type: ignore[arg-type]
            name="admin",
            email="admin@example.org",
            avatar="",
            role_id=SYSTEM_ROLE_ID,
            password_hash=None,
            created_at=1.0,
            updated_at=1.0,
            language=Language.EN,
        )
    )
    push = _Push()
    relay = PushRelay(
        AppStoreAccounts(store),
        AppStoreSwitches(store),
        push,
        memory=PushMemory(tmp_path / "pushed.json"),
        defer=lambda send: send(),
    )

    relay.on_service_state_changed(
        ServiceStateChanged(
            component="tvdb", kind=ComponentKind.DEPENDENCY, state=ServiceState.OFFLINE, since=6.0, key_refused=True
        )
    )

    assert [(message.code, dict(message.params)) for _, message in push.sent] == [
        ("system.service_down.key_refused", {"service": "tvdb"})
    ]


def test_a_store_at_29_takes_030_and_keeps_its_rows(tmp_path: Path) -> None:
    """The column arrives on a store that holds component rows: each keeps its state, its key not refused."""
    import shutil
    import sqlite3

    from personalscraper.app.store import migrations
    from personalscraper.core.sqlite import apply_migrations

    shipped = Path(migrations.__file__).parent
    upto_29 = tmp_path / "upto-29"
    upto_29.mkdir()
    for script in sorted(shipped.glob("*.sql")):
        if int(script.name.split("_", 1)[0]) <= 29:
            shutil.copy(script, upto_29 / script.name)
    conn = sqlite3.connect(tmp_path / "app.db", isolation_level=None)
    apply_migrations(conn, upto_29)
    conn.execute("INSERT INTO component_state VALUES ('dependency', 'tvdb', 'offline', 6.0, 7.0, 2)")

    apply_migrations(conn, shipped)

    assert conn.execute("PRAGMA user_version").fetchone()[0] >= 30
    assert conn.execute("SELECT * FROM component_state").fetchall() == [
        ("dependency", "tvdb", "offline", 6.0, 7.0, 2, 0, "[]")
    ]
