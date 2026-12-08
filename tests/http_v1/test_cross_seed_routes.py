"""``readMediaCrossSeed``, ``cutCrossSeed``, ``searchCrossSeed`` and the exclusion's two writes over HTTP (K6 P17).

The read asks ``trackers.view``, the four writes ``trackers.control``, which a read-only instance refuses.
Each refusal answers its code, each write replays its ``Idempotency-Key``, and the services are the ones
the composition builds, so a title is known by what its tunnel says too.

``acquire.db`` and ``app.db`` are the synthetic configuration's, on the test's directory; the download
client is a fake holding fixed entries and recording every delete. No tracker, client or provider is
reached.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator

import pytest
from fastapi.testclient import TestClient

from personalscraper.acquire.domain import SeedObligation, WantedItem
from personalscraper.acquire.events import CrossSeedExclusionChanged
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.app import torrent_session
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.rights import WRITE_RIGHTS, Right
from personalscraper.app.composition import build_app_services
from personalscraper.app.services import AppServices
from personalscraper.app.supervisor.model import CrossSeedJob, Lane
from personalscraper.app.tunnels.model import Tunnel, TunnelId, TunnelKind
from personalscraper.conf.models.api_config import TrackerConfig, TrackerProviderConfig
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.watch_seed import CrossSeedConfig
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from tests.unit.app.trackers.read_fixtures import (
    FLOOR_S,
    HASH_A,
    HASH_B,
    HASH_C,
    NOW,
    FakeClient,
    Session,
    UnreachableClient,
    config_with,
    entry,
)

VIEW = frozenset({Right.TRACKERS_VIEW})
CONTROL = frozenset({Right.TRACKERS_VIEW, Right.TRACKERS_CONTROL})

#: The origin's release name: a film, which both trackers take.
FILM = "Film.2020.1080p.BluRay.x264-GROUP"

#: The medium the origin carries.
REF = MediaRef(tmdb_id=603)


class DeletingClient(FakeClient):
    """The fake client that also deletes, recording every call."""

    def __init__(self, *items: object) -> None:
        """Hold the entries.

        Args:
            items: The torrents the client holds.
        """
        super().__init__(list(items))  # type: ignore[arg-type]
        self.deletes: list[tuple[str, bool]] = []

    def delete(self, hash: str, *, delete_files: bool = False) -> None:
        """Record the call and drop the entry.

        Args:
            hash: The entry's hash.
            delete_files: Whether its files go.
        """
        self.deletes.append((hash, delete_files))
        self.items = [item for item in self.items if item.hash != hash]


@pytest.fixture
def test_config(test_config: Config) -> Config:
    """The synthetic configuration with the engine on, a C411 origin and ``v3x`` to cross-seed on.

    Args:
        test_config: Synthetic ``Config`` fixture from ``tests/fixtures/config.py``.

    Returns:
        The configuration every service below is built over.
    """
    trackers = TrackerConfig(
        providers={
            "c411": TrackerProviderConfig(enabled=True),
            "v3x": TrackerProviderConfig(enabled=True, cross_seed=True),
        },
        priority=["c411", "v3x"],
    )
    return config_with(test_config, cross_seed=CrossSeedConfig(enabled=True)).model_copy(update={"tracker": trackers})


@pytest.fixture
def bus() -> EventBus:
    """The process's bus the services below are built with.

    Returns:
        The bus.
    """
    return EventBus()


@pytest.fixture
def make_v1_services(test_config: Config, bus: EventBus) -> Iterator[Callable[[], AppServices]]:
    """The services factory of ``conftest``, built on :func:`bus` so a test can listen to the process's bus.

    Args:
        test_config: The configuration.
        bus: The process's bus.

    Yields:
        A callable returning ``build_app_services``'s services.
    """
    built: list[AppServices] = []

    def _make() -> AppServices:
        """Build the services.

        Returns:
            The services, inert until first use.
        """
        services = build_app_services(test_config, Settings(_env_file=None), event_bus=bus)  # type: ignore[call-arg]
        built.append(services)
        return services

    yield _make
    for services in built:
        services.close()


def _lend(monkeypatch: pytest.MonkeyPatch, client: FakeClient | None) -> None:
    """Make the download client session lend this client.

    Args:
        monkeypatch: Pytest's monkeypatch fixture.
        client: The client, ``None`` for none configured.
    """
    session = Session(client)
    monkeypatch.setattr(torrent_session, "shared_torrent_client", lambda torrent: session())


@pytest.fixture(autouse=True)
def _prod(monkeypatch: pytest.MonkeyPatch) -> None:
    """A production instance.

    Args:
        monkeypatch: Pytest's monkeypatch fixture.
    """
    monkeypatch.delenv("PERSONALSCRAPER_WEB_ROLE", raising=False)
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "prod")


@pytest.fixture
def client_holds(monkeypatch: pytest.MonkeyPatch) -> DeletingClient:
    """The origin from C411 and its cross-seed on ``v3x``.

    Args:
        monkeypatch: Pytest's monkeypatch fixture.

    Returns:
        The client.
    """
    client = DeletingClient(
        entry(HASH_A, name=FILM, tags=["c411"]),
        entry(HASH_B, name=FILM, tracker_url="https://v3x.example/announce"),
    )
    _lend(monkeypatch, client)
    return client


@pytest.fixture
def origin_alone(monkeypatch: pytest.MonkeyPatch) -> DeletingClient:
    """The origin with no cross-seed yet.

    Args:
        monkeypatch: Pytest's monkeypatch fixture.

    Returns:
        The client.
    """
    client = DeletingClient(entry(HASH_A, name=FILM, tags=["c411"]))
    _lend(monkeypatch, client)
    return client


@pytest.fixture
def store(test_config: Config) -> Iterator[ConcreteAcquireStore]:
    """The configuration's ``acquire.db``, to seed and to read back.

    Args:
        test_config: The configuration.

    Yields:
        The store.
    """
    seeding = build_acquire_store(test_config.acquire)
    try:
        yield seeding
    finally:
        seeding.close()


def _running(store: ConcreteAcquireStore) -> None:
    """Write the origin's cross-seed running on ``v3x`` as ``HASH_B``, with its obligation.

    Args:
        store: The seeding store.
    """
    store.cross_seed_pairs.write_outcome(HASH_A, "v3x", state="active", at=NOW, entry_hash=HASH_B, via="search")
    store.seed.add(
        SeedObligation(
            info_hash=HASH_B,
            source_tracker="v3x",
            min_seed_time_s=FLOOR_S,
            min_ratio=1.0,
            added_at=NOW - 1_000,
            cross_seed_of=HASH_A,
        )
    )


def _grabbed(store: ConcreteAcquireStore) -> None:
    """Record that the origin was grabbed for the medium :data:`REF`.

    Args:
        store: The seeding store.
    """
    wanted_id = store.wanted.add(WantedItem(media_ref=REF, kind="movie", status="pending", enqueued_at=NOW))
    store.wanted.mark_grabbed(wanted_id, HASH_A)


def _origin_row(client: TestClient, info_hash: str = HASH_A) -> dict[str, object]:
    """Read one origin's cross-seed as ``readDownloads`` serves it.

    Args:
        client: A signed-in client.
        info_hash: The origin's hash.

    Returns:
        Its ``crossSeed``.
    """
    rows = client.get("/acquisition/downloads").json()["downloads"]
    [row] = [one for one in rows if one["infoHash"] == info_hash]
    return row["crossSeed"]  # type: ignore[no-any-return]


def _queued(make_v1_services: Callable[[], AppServices]) -> list[CrossSeedJob]:
    """Read what the cross-seed lane holds.

    Args:
        make_v1_services: The services factory.

    Returns:
        The queued jobs.
    """
    return [request.cross_seed_job for request in make_v1_services().app_store.runs.queued(Lane.CROSS_SEED)]


def _headers(key: str | None) -> dict[str, str]:
    """Return the request's headers.

    Args:
        key: The ``Idempotency-Key``, if any.

    Returns:
        The headers.
    """
    return {} if key is None else {"Idempotency-Key": key}


def _cut(client: TestClient, info_hash: str = HASH_A, tracker: str = "v3x", key: str | None = None) -> object:
    """Send ``cutCrossSeed``."""
    return client.post(f"/torrents/{info_hash}/cross-seed/{tracker}/cut", headers=_headers(key))


def _search(client: TestClient, tracker: str | None = "v3x", info_hash: str = HASH_A, key: str | None = None) -> object:
    """Send ``searchCrossSeed``."""
    return client.post(f"/torrents/{info_hash}/cross-seed/search", json={"tracker": tracker}, headers=_headers(key))


def _exclude(
    client: TestClient, tracker: str | None = "v3x", info_hash: str = HASH_A, key: str | None = None
) -> object:
    """Send ``writeCrossSeedExclusion``."""
    return client.put(f"/torrents/{info_hash}/cross-seed/exclusions", json={"tracker": tracker}, headers=_headers(key))


def _undo(client: TestClient, tracker: str | None = "v3x", info_hash: str = HASH_A, key: str | None = None) -> object:
    """Send ``undoCrossSeedExclusion``."""
    return client.request(
        "DELETE",
        f"/torrents/{info_hash}/cross-seed/exclusions",
        json={"tracker": tracker},
        headers=_headers(key),
    )


def _refusal(response: object) -> tuple[int, str]:
    """Read a refusal as its status and code."""
    return response.status_code, response.json()["code"]  # type: ignore[attr-defined]


#: The four writes, each as a call on a signed-in client.
WRITES: dict[str, Callable[[TestClient], object]] = {
    "cut": _cut,
    "search": _search,
    "exclude": _exclude,
    "undo": _undo,
}


class TestRightsAndReadOnly:
    """The right each write asks, and the read-only clone."""

    @pytest.mark.parametrize("write", WRITES.values(), ids=WRITES.keys())
    def test_without_trackers_control_a_write_is_refused(
        self,
        write: Callable[[TestClient], object],
        v1_client: Callable[..., TestClient],
        client_holds: DeletingClient,
        store: ConcreteAcquireStore,
        make_v1_services: Callable[[], AppServices],
    ) -> None:
        """403 ``right.missing``; nothing is deleted, excluded or queued."""
        _running(store)

        response = write(v1_client(rights=VIEW))

        assert _refusal(response) == (403, "right.missing")
        assert client_holds.deletes == []
        assert not store.cross_seed_pairs.is_excluded(HASH_A, "v3x", ())
        assert _queued(make_v1_services) == []

    @pytest.mark.parametrize("write", WRITES.values(), ids=WRITES.keys())
    def test_the_read_only_instance_refuses_a_write(
        self,
        write: Callable[[TestClient], object],
        v1_client: Callable[..., TestClient],
        client_holds: DeletingClient,
        store: ConcreteAcquireStore,
        make_v1_services: Callable[[], AppServices],
    ) -> None:
        """Staging's role: 403 ``instance.forbidden_write``; nothing is deleted, excluded or queued."""
        _running(store)
        client = v1_client(rights=CONTROL, ceiling=InstanceCeiling(forbidden=WRITE_RIGHTS, read_only=True))

        response = write(client)

        assert _refusal(response) == (403, "instance.forbidden_write")
        assert client_holds.deletes == []
        assert not store.cross_seed_pairs.is_excluded(HASH_A, "v3x", ())
        assert _queued(make_v1_services) == []

    @pytest.mark.parametrize("write", WRITES.values(), ids=WRITES.keys())
    @pytest.mark.parametrize("client", [None, UnreachableClient([])], ids=["not_configured", "unreachable"])
    def test_without_a_client_that_answers_a_write_is_503(
        self,
        client: FakeClient | None,
        write: Callable[[TestClient], object],
        v1_client: Callable[..., TestClient],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """503 ``download.client_unavailable``."""
        _lend(monkeypatch, client)

        response = write(v1_client(rights=CONTROL))

        assert _refusal(response) == (503, "download.client_unavailable")

    @pytest.mark.parametrize("write", WRITES.values(), ids=WRITES.keys())
    def test_an_origin_the_client_does_not_hold_is_404(
        self,
        write: Callable[[TestClient], object],
        v1_client: Callable[..., TestClient],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """404 ``download.not_found``."""
        _lend(monkeypatch, DeletingClient(entry(HASH_C)))

        response = write(v1_client(rights=CONTROL))

        assert _refusal(response) == (404, "download.not_found")


class TestCut:
    """``POST /torrents/{infoHash}/cross-seed/{tracker}/cut`` — ``cutCrossSeed``."""

    def test_a_cut_answers_what_left_and_what_was_released(
        self, v1_client: Callable[..., TestClient], client_holds: DeletingClient, store: ConcreteAcquireStore
    ) -> None:
        """The cross-seed's entry leaves without its files, its obligation is released, the pair stopped."""
        _running(store)
        client = v1_client(rights=CONTROL)

        response = _cut(client)

        assert response.status_code == 200, response.text
        assert response.json() == {"removed": [HASH_B], "released": [HASH_B]}
        assert client_holds.deletes == [(HASH_B, False)]
        [pair] = _origin_row(client)["pairs"]
        assert (pair["state"], pair["stopCause"], pair["excluded"]) == ("stopped", "removed", True)
        [obligation] = client.get("/acquisition/obligations").json()["items"]
        assert obligation["releasedBy"] == "removedHere"

    def test_a_pair_that_does_not_run_is_409(
        self, v1_client: Callable[..., TestClient], client_holds: DeletingClient
    ) -> None:
        """409 ``cross_seed.not_running``; nothing is deleted."""
        response = _cut(v1_client(rights=CONTROL))

        assert _refusal(response) == (409, "cross_seed.not_running")
        assert client_holds.deletes == []

    def test_a_replay_answers_the_same_and_cuts_nothing_again(
        self, v1_client: Callable[..., TestClient], client_holds: DeletingClient, store: ConcreteAcquireStore
    ) -> None:
        """The first answer again; applied a second time it would be ``cross_seed.not_running``."""
        _running(store)
        client = v1_client(rights=CONTROL)

        first = _cut(client, key="cut-1")
        again = _cut(client, key="cut-1")

        assert first.status_code == 200, first.text
        assert (again.status_code, again.json()) == (200, first.json())
        assert client_holds.deletes == [(HASH_B, False)]


class TestSearch:
    """``POST /torrents/{infoHash}/cross-seed/search`` — ``searchCrossSeed``."""

    @pytest.mark.parametrize("tracker", ["v3x", None], ids=["one-pair", "every-pair"])
    def test_a_search_is_accepted_and_queued(
        self,
        tracker: str | None,
        v1_client: Callable[..., TestClient],
        origin_alone: DeletingClient,
        make_v1_services: Callable[[], AppServices],
    ) -> None:
        """202, naming the pairs it covers; the lane holds one hand search."""
        client = v1_client(rights=CONTROL)

        response = _search(client, tracker)

        assert response.status_code == 202, response.text
        assert response.json() == {"queued": True, "trackers": ["v3x"], "startsAt": None}
        assert _queued(make_v1_services) == [CrossSeedJob(HASH_A, tracker, by_hand=True)]
        assert _origin_row(client)["pairs"][0]["searching"] is True

    def test_a_second_ask_is_a_duplicate(
        self, v1_client: Callable[..., TestClient], origin_alone: DeletingClient
    ) -> None:
        """409 ``cross_seed.duplicate``."""
        client = v1_client(rights=CONTROL)
        _search(client)

        response = _search(client)

        assert _refusal(response) == (409, "cross_seed.duplicate")

    def test_an_excluded_pair_is_not_searchable(
        self,
        v1_client: Callable[..., TestClient],
        origin_alone: DeletingClient,
        store: ConcreteAcquireStore,
        make_v1_services: Callable[[], AppServices],
    ) -> None:
        """409 ``cross_seed.not_searchable``; nothing is queued."""
        store.cross_seed_pairs.exclude_pair(HASH_A, "v3x")

        response = _search(v1_client(rights=CONTROL))

        assert _refusal(response) == (409, "cross_seed.not_searchable")
        assert _queued(make_v1_services) == []

    def test_the_engine_off_is_said(
        self,
        test_config: Config,
        v1_client: Callable[..., TestClient],
        origin_alone: DeletingClient,
        make_v1_services: Callable[[], AppServices],
    ) -> None:
        """409 ``cross_seed.engine_off``; nothing is queued."""
        test_config.cross_seed.enabled = False

        response = _search(v1_client(rights=CONTROL))

        assert _refusal(response) == (409, "cross_seed.engine_off")
        assert _queued(make_v1_services) == []

    def test_an_unknown_tracker_is_invalid(
        self, v1_client: Callable[..., TestClient], origin_alone: DeletingClient
    ) -> None:
        """400 ``request.invalid``."""
        response = _search(v1_client(rights=CONTROL), "nowhere")

        assert _refusal(response) == (400, "request.invalid")

    def test_a_body_without_a_tracker_is_invalid(
        self, v1_client: Callable[..., TestClient], origin_alone: DeletingClient
    ) -> None:
        """``tracker`` is required, ``null`` included: 400."""
        response = v1_client(rights=CONTROL).post(f"/torrents/{HASH_A}/cross-seed/search", json={})

        assert _refusal(response) == (400, "request.invalid")

    def test_a_replay_answers_the_same_and_queues_once(
        self,
        v1_client: Callable[..., TestClient],
        origin_alone: DeletingClient,
        make_v1_services: Callable[[], AppServices],
    ) -> None:
        """The first 202 again; applied a second time it would be ``cross_seed.duplicate``."""
        client = v1_client(rights=CONTROL)

        first = _search(client, key="search-1")
        again = _search(client, key="search-1")

        assert first.status_code == 202, first.text
        assert (again.status_code, again.json()) == (202, first.json())
        assert len(_queued(make_v1_services)) == 1


class TestExclusion:
    """``PUT`` and ``DELETE /torrents/{infoHash}/cross-seed/exclusions``."""

    def test_a_pair_is_excluded_and_lifted(
        self,
        v1_client: Callable[..., TestClient],
        origin_alone: DeletingClient,
        bus: EventBus,
    ) -> None:
        """Each answers the exclusion as it now reads, the read shows it, and each is published."""
        published: list[CrossSeedExclusionChanged] = []
        bus.subscribe(CrossSeedExclusionChanged, published.append)
        client = v1_client(rights=CONTROL)

        written = _exclude(client)

        assert written.status_code == 200, written.text
        assert written.json() == {"infoHash": HASH_A, "tracker": "v3x", "excluded": True}
        assert _origin_row(client)["pairs"][0]["excluded"] is True

        lifted = _undo(client)

        assert lifted.status_code == 200, lifted.text
        assert lifted.json() == {"infoHash": HASH_A, "tracker": "v3x", "excluded": False}
        assert _origin_row(client)["pairs"][0]["excluded"] is False
        assert [(event.info_hash, event.tracker) for event in published] == [(HASH_A, "v3x"), (HASH_A, "v3x")]

    def test_a_title_cuts_its_running_pairs(
        self, v1_client: Callable[..., TestClient], client_holds: DeletingClient, store: ConcreteAcquireStore
    ) -> None:
        """``tracker`` null: the running pair is cut without its files, the title excluded."""
        _grabbed(store)
        _running(store)
        client = v1_client(rights=CONTROL)

        response = _exclude(client, None)

        assert response.status_code == 200, response.text
        assert response.json() == {"infoHash": HASH_A, "tracker": None, "excluded": True}
        assert client_holds.deletes == [(HASH_B, False)]
        assert _origin_row(client)["titleExcluded"] is True

    def test_an_exclusion_on_an_unknown_tracker_is_invalid(
        self, v1_client: Callable[..., TestClient], origin_alone: DeletingClient
    ) -> None:
        """400 ``request.invalid``: a tracker neither configured nor holding a pair."""
        response = _exclude(v1_client(rights=CONTROL), "nowhere")

        assert _refusal(response) == (400, "request.invalid")

    @pytest.mark.parametrize("write", [_exclude, _undo], ids=["exclude", "undo"])
    def test_a_replay_applies_nothing_again(
        self,
        write: Callable[..., object],
        v1_client: Callable[..., TestClient],
        origin_alone: DeletingClient,
        store: ConcreteAcquireStore,
    ) -> None:
        """The first answer again, and what was done since is left as it is."""
        client = v1_client(rights=CONTROL)
        first = write(client, key="once")
        reverse = _undo if write is _exclude else _exclude
        reverse(client)
        stands = store.cross_seed_pairs.is_excluded(HASH_A, "v3x", ())

        again = write(client, key="once")

        assert first.status_code == 200, first.text
        assert (again.status_code, again.json()) == (200, first.json())
        assert store.cross_seed_pairs.is_excluded(HASH_A, "v3x", ()) is stands


def test_the_three_gestures_end_to_end_on_a_title_its_tunnels_name(
    v1_client: Callable[..., TestClient],
    make_v1_services: Callable[[], AppServices],
    store: ConcreteAcquireStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cut, then exclude the title from one release, read it on another, undo it from there.

    Nothing but the tunnels says the two releases carry one title: the composition's wiring of the
    gestures' title ids is what excludes the second one.
    """
    holding = DeletingClient(
        entry(HASH_A, name=FILM, tags=["c411"]),
        entry(HASH_B, name=FILM, tracker_url="https://v3x.example/announce"),
        entry(HASH_C, name="Film.2020.2160p.WEB.x265-OTHER", tags=["c411"]),
    )
    _lend(monkeypatch, holding)
    _running(store)
    tunnels = make_v1_services().app_store.tunnels
    for number, info_hash in enumerate((HASH_A, HASH_C)):
        tunnels.save(
            Tunnel(
                id=TunnelId(f"tunnel-{number}"),
                created_at=NOW,
                updated_at=NOW,
                info_hash=info_hash,
                media_key="tmdb:603",
                kind=TunnelKind.MOVIE,
            )
        )
    client = v1_client(rights=CONTROL)

    assert _cut(client).status_code == 200
    assert _exclude(client, None).status_code == 200

    assert _origin_row(client, HASH_C)["titleExcluded"] is True
    assert _refusal(_search(client, info_hash=HASH_C)) == (409, "cross_seed.not_searchable")
    sheet = client.get("/media/tmdb/603/cross-seed").json()["torrents"]
    assert [(one["infoHash"], one["titleExcluded"]) for one in sheet] == [(HASH_A, True), (HASH_C, True)]

    assert _undo(client, None, info_hash=HASH_C).status_code == 200

    assert _origin_row(client)["titleExcluded"] is False
    assert _search(client, info_hash=HASH_C).status_code == 202
    assert holding.deletes == [(HASH_B, False)]


class TestReadMediaCrossSeed:
    """``GET /media/{provider}/{providerId}/cross-seed`` — ``readMediaCrossSeed``."""

    def test_a_medium_s_origins_are_served_with_their_pairs(
        self, v1_client: Callable[..., TestClient], origin_alone: DeletingClient, store: ConcreteAcquireStore
    ) -> None:
        """The contract's shape, the same pairs the downloads read carries."""
        _grabbed(store)
        client = v1_client(rights=VIEW)

        response = client.get("/media/tmdb/603/cross-seed")

        assert response.status_code == 200, response.text
        assert response.json() == {
            "torrents": [
                {
                    "infoHash": HASH_A,
                    "name": FILM,
                    "tracker": "c411",
                    "pairs": _origin_row(client)["pairs"],
                    "titleExcluded": False,
                }
            ]
        }
        assert [pair["tracker"] for pair in response.json()["torrents"][0]["pairs"]] == ["v3x"]

    def test_a_medium_with_no_torrent_answers_an_empty_list(
        self, v1_client: Callable[..., TestClient], origin_alone: DeletingClient
    ) -> None:
        """200 and no torrent, never a 404."""
        response = v1_client(rights=VIEW).get("/media/tvdb/81189/cross-seed")

        assert (response.status_code, response.json()) == (200, {"torrents": []})

    @pytest.mark.parametrize("client", [None, UnreachableClient([])], ids=["not_configured", "unreachable"])
    def test_without_a_client_that_answers_it_is_503(
        self,
        client: FakeClient | None,
        v1_client: Callable[..., TestClient],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """503 ``download.client_unavailable``."""
        _lend(monkeypatch, client)

        response = v1_client(rights=VIEW).get("/media/tmdb/603/cross-seed")

        assert _refusal(response) == (503, "download.client_unavailable")

    def test_without_trackers_view_it_is_refused(self, v1_client: Callable[..., TestClient]) -> None:
        """403 ``right.missing``."""
        response = v1_client(rights=frozenset({Right.LIBRARY_READ})).get("/media/tmdb/603/cross-seed")

        assert _refusal(response) == (403, "right.missing")

    def test_a_malformed_identifier_is_invalid(self, v1_client: Callable[..., TestClient]) -> None:
        """400 ``request.invalid``."""
        response = v1_client(rights=VIEW).get("/media/tmdb/abc/cross-seed")

        assert _refusal(response) == (400, "request.invalid")

    def test_the_read_only_instance_serves_it(
        self, v1_client: Callable[..., TestClient], origin_alone: DeletingClient
    ) -> None:
        """A read changes nothing."""
        client = v1_client(rights=VIEW, ceiling=InstanceCeiling(forbidden=WRITE_RIGHTS, read_only=True))

        assert client.get("/media/tmdb/603/cross-seed").status_code == 200
