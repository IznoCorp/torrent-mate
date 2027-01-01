"""``readTrackers`` and ``markBrokenObligationSeen`` over HTTP (K5 P17; § 18, DOIT-13, NE-DOIT-PAS-1).

Each tracker says its OWN figures, or that they are unknown — never a sum and never a zero. A broken
obligation marked seen stays listed. The read asks ``trackers.view``, the write ``trackers.control``,
which a read-only instance refuses.

``acquire.db`` is the synthetic configuration's, on the test's directory; the download client is a fake
holding fixed entries. No tracker, client or provider is reached.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator

import pytest
from fastapi.testclient import TestClient

from personalscraper.acquire.domain import SeedObligation, TrackerObservation
from personalscraper.acquire.events import BrokenObligationSeen
from personalscraper.acquire.ratio_cost import GrabCost, RatioCost, UploadReading
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.app import torrent_session
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.rights import WRITE_RIGHTS, Right
from personalscraper.conf.models.api_config import (
    TorrentConfig,
    TrackerConfig,
    TrackerEconomyConfig,
    TrackerProviderConfig,
)
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.watch_seed import CrossSeedConfig
from tests.fixtures.torrent_scope import PRODUCTION
from tests.unit.app.trackers.read_fixtures import (
    HASH_A,
    HASH_B,
    HASH_C,
    HASH_D,
    NOW,
    FakeClient,
    Session,
    UnreachableClient,
    config_with,
    entry,
)

#: The roster's trackers with a client, in the configuration's order (``read_fixtures.trackers_config``).
LISTED = ["c411", "digitalcore", "v3x", "draupnirr", "lacale"]

VIEW = frozenset({Right.TRACKERS_VIEW})
CONTROL = frozenset({Right.TRACKERS_VIEW, Right.TRACKERS_CONTROL})

SEEN = f"/trackers/c411/broken-obligations/{HASH_A}/seen"


@pytest.fixture
def test_config(test_config: Config) -> Config:
    """The synthetic configuration with the trackers and a torrent client.

    Args:
        test_config: Synthetic ``Config`` fixture from ``tests/fixtures/config.py``.

    Returns:
        The configuration every service below is built over.
    """
    return config_with(test_config)


def _client_holds(monkeypatch: pytest.MonkeyPatch, *items: object) -> None:
    """Make the download client answer with these entries.

    Args:
        monkeypatch: Pytest's monkeypatch fixture.
        *items: The client's torrents.
    """
    session = Session(FakeClient(list(items)))  # type: ignore[arg-type]
    monkeypatch.setattr(torrent_session, "shared_torrent_client", lambda torrent: session())


@pytest.fixture(autouse=True)
def _client(monkeypatch: pytest.MonkeyPatch) -> None:
    """A production instance whose download client answers and holds nothing.

    Args:
        monkeypatch: Pytest's monkeypatch fixture.
    """
    monkeypatch.delenv("PERSONALSCRAPER_WEB_ROLE", raising=False)
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "prod")
    _client_holds(monkeypatch)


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


def _broken(store: ConcreteAcquireStore, info_hash: str, tracker: str = "c411") -> None:
    """Add a breached obligation whose torrent the client does not hold.

    Args:
        store: The seeding store.
        info_hash: The torrent's hash.
        tracker: Who it is owed to.
    """
    obligation_id = store.seed.add(
        SeedObligation(
            info_hash=info_hash,
            source_tracker=tracker,
            min_seed_time_s=259_200,
            min_ratio=1.0,
            added_at=NOW - 1_000,
            dispatched_path="/library/Show/Season 01/episode.mkv",
        )
    )
    store.seed.mark_breached(obligation_id, NOW - 500)


def _tracker(client: TestClient, name: str) -> dict[str, object]:
    """Read one tracker of the roster.

    Args:
        client: A signed-in client holding ``trackers.view``.
        name: The tracker.

    Returns:
        Its body.
    """
    response = client.get("/trackers")
    assert response.status_code == 200, response.text
    return next(one for one in response.json() if one["name"] == name)


class TestReadTrackers:
    """``GET /trackers`` — ``readTrackers``."""

    def test_an_account_never_read_is_served_unknown(self, v1_client: Callable[..., TestClient]) -> None:
        """No reading: ``figures`` and ``trend`` are null, never a zero."""
        client = v1_client(rights=VIEW)

        response = client.get("/trackers")

        assert response.status_code == 200, response.text
        assert [one["name"] for one in response.json()] == LISTED
        c411 = response.json()[0]
        assert c411["figures"] is None
        assert c411["trend"] is None
        assert c411["enabled"] is True
        assert c411["disabled"] is None
        assert c411["brokenObligations"] == []
        assert c411["reachable"] is True
        assert c411["unreachableSince"] is None
        # ``lacale`` is configured and has no client: listed, off, and the contract says why.
        assert response.json()[-1]["disabled"] == {"by": "noClient", "reason": None, "since": None}
        assert c411["crossSeed"] == {
            "enabled": False,
            "acceptsUploads": False,
            "engineEnabled": False,
            "active": 0,
            "failed": 0,
            "lastInjectedAt": None,
        }

    def test_an_unknown_ratio_is_served_with_its_reason(
        self, v1_client: Callable[..., TestClient], store: ConcreteAcquireStore
    ) -> None:
        """Row 535: c411's refused profile read and digitalcore's missing endpoint are each said by code."""
        store.tracker_health.record_stats_refusal("c411", NOW, "scope")
        client = v1_client(rights=VIEW)

        assert _tracker(client, "c411")["ratioUnknownReason"] == "keyLacksScope"
        assert _tracker(client, "digitalcore")["ratioUnknownReason"] == "notPublished"
        assert _tracker(client, "v3x")["ratioUnknownReason"] == "notReadYet"

    def test_a_reading_is_the_trackers_own(
        self, v1_client: Callable[..., TestClient], store: ConcreteAcquireStore
    ) -> None:
        """The latest reading is served as the tracker published it, on that tracker alone."""
        store.tracker_observations.append(
            TrackerObservation(
                tracker="v3x",
                observed_at=NOW,
                uploaded_bytes=3_000,
                downloaded_bytes=2_000,
                ratio=1.5,
                ratio_infinite=False,
                bonus=640.0,
                bonus_per_hour=4.25,
            )
        )
        client = v1_client(rights=VIEW)

        assert _tracker(client, "v3x")["figures"] == {
            "ratio": 1.5,
            "ratioInfinite": False,
            "downloadedBytes": 2_000,
            "uploadedBytes": 3_000,
            "observedAt": NOW,
            "points": {"unit": "tokens", "balance": 640.0, "perHour": 4.25, "earned": None},
        }
        assert _tracker(client, "c411")["figures"] is None

    def test_a_tracker_off_by_failure_says_why(
        self, v1_client: Callable[..., TestClient], store: ConcreteAcquireStore
    ) -> None:
        """Switched off by the engine: the setting still reads on, ``disabled`` says who and why."""
        store.tracker_health.record_failure("c411", NOW, "auth", answered=True)
        assert store.tracker_health.disable("c411", "identifierRefused", "refused", NOW)
        client = v1_client(rights=VIEW)

        c411 = _tracker(client, "c411")

        assert c411["enabled"] is True
        assert c411["disabled"] == {
            "by": "failure",
            "reason": "identifierRefused",
            "since": NOW,
        }

    def test_a_tracker_switched_off_by_the_operator_says_so(self, v1_client: Callable[..., TestClient]) -> None:
        """``enabled: false`` in the configuration: off by the operator, no reason."""
        draupnirr = _tracker(v1_client(rights=VIEW), "draupnirr")

        assert draupnirr["enabled"] is False
        assert draupnirr["disabled"] == {"by": "operator", "reason": None, "since": None}

    def test_without_trackers_view_it_is_refused(self, v1_client: Callable[..., TestClient]) -> None:
        """403 ``right.missing`` for an account holding no tracker right."""
        response = v1_client(rights=frozenset({Right.LIBRARY_READ})).get("/trackers")

        assert response.status_code == 403
        assert response.json()["code"] == "right.missing"


class TestEveryServedField:
    """Each field of a tracker's body carries its own value: a constant or a swap would show."""

    @pytest.fixture
    def test_config(self, test_config: Config) -> Config:
        """Trackers whose thresholds and cross-seed switches all differ, the engine's cross-seed on.

        Args:
            test_config: The module's configuration.

        Returns:
            The configuration.
        """
        economy = {"target_ratio": 2.0, "min_ratio": 1.0, "min_seed_time": 259_200}
        providers = {
            "c411": TrackerProviderConfig(
                enabled=True,
                cross_seed=True,
                accepts_uploads=False,
                economy=TrackerEconomyConfig(**economy, alert_threshold=1.7),
            ),
            "digitalcore": TrackerProviderConfig(enabled=True, accepts_uploads=False),
            "v3x": TrackerProviderConfig(
                enabled=True,
                cross_seed=False,
                accepts_uploads=True,
                economy=TrackerEconomyConfig(**economy, alert_threshold=None),
            ),
        }
        return test_config.model_copy(
            update={"tracker": TrackerConfig(providers=providers), "cross_seed": CrossSeedConfig(enabled=True)}
        )

    def test_each_tracker_is_served_whole(
        self,
        v1_client: Callable[..., TestClient],
        store: ConcreteAcquireStore,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Figures, trend, threshold, broken row, switches, counts and health, tracker by tracker."""
        day_before = NOW - 90_000
        for tracker, observed_at, uploaded, downloaded, ratio, infinite in (
            ("c411", day_before, 1_000, 900, 1.0, False),
            ("c411", NOW, 5_000, 2_000, 2.5, False),
            ("digitalcore", day_before, 600, 300, 2.0, False),
            ("digitalcore", NOW - 10, 700, 800, 0.9, False),
            ("v3x", NOW - 20, 40, 0, None, True),
        ):
            store.tracker_observations.append(
                TrackerObservation(
                    tracker=tracker,
                    observed_at=observed_at,
                    uploaded_bytes=uploaded,
                    downloaded_bytes=downloaded,
                    ratio=ratio,
                    ratio_infinite=infinite,
                )
            )
        store.tracker_health.record_failure("digitalcore", NOW - 30, "timeout", answered=False)
        _broken(store, HASH_A)
        pairs = store.cross_seed_pairs
        pairs.write_outcome(HASH_B, "c411", state="active", at=NOW - 40, entry_hash="e" * 40)
        pairs.write_outcome(HASH_C, "c411", state="active", at=NOW - 60, entry_hash="f" * 40)
        pairs.write_outcome(HASH_D, "c411", state="error", at=NOW - 5, reason="fetch_failed")
        _client_holds(monkeypatch, entry(HASH_B), entry(HASH_C), entry(HASH_D))

        response = v1_client(rights=VIEW).get("/trackers")

        assert response.status_code == 200, response.text
        c411, digitalcore, v3x = response.json()
        assert c411 == {
            "name": "c411",
            "figures": {
                "ratio": 2.5,
                "ratioInfinite": False,
                "downloadedBytes": 2_000,
                "uploadedBytes": 5_000,
                "observedAt": NOW,
                "points": {"unit": "zen", "balance": None, "perHour": None, "earned": None},
            },
            "trend": "up",
            "alertThreshold": 1.7,
            "releaseRatio": 1.1,
            "brokenObligations": [{"infoHash": HASH_A, "title": "episode", "brokenAt": NOW - 500, "seen": False}],
            "enabled": True,
            "disabled": None,
            "crossSeed": {
                "enabled": True,
                "acceptsUploads": False,
                "engineEnabled": True,
                "active": 2,
                "failed": 1,
                "lastInjectedAt": NOW - 40,
            },
            "reachable": True,
            "unreachableSince": None,
            "ratioUnknownReason": None,
        }
        assert digitalcore == {
            "name": "digitalcore",
            "figures": {
                "ratio": 0.9,
                "ratioInfinite": False,
                "downloadedBytes": 800,
                "uploadedBytes": 700,
                "observedAt": NOW - 10,
                "points": None,
            },
            "trend": "down",
            "alertThreshold": 1.2,
            "releaseRatio": None,
            "brokenObligations": [],
            "enabled": True,
            "disabled": None,
            "crossSeed": {
                "enabled": False,
                "acceptsUploads": False,
                "engineEnabled": True,
                "active": 0,
                "failed": 0,
                "lastInjectedAt": None,
            },
            "reachable": False,
            "unreachableSince": NOW - 30,
            "ratioUnknownReason": None,
        }
        assert v3x == {
            "name": "v3x",
            "figures": {
                "ratio": None,
                "ratioInfinite": True,
                "downloadedBytes": 0,
                "uploadedBytes": 40,
                "observedAt": NOW - 20,
                "points": {"unit": "tokens", "balance": None, "perHour": None, "earned": None},
            },
            "trend": None,
            "alertThreshold": None,
            "releaseRatio": 1.1,
            "brokenObligations": [],
            "enabled": True,
            "disabled": None,
            "crossSeed": {
                "enabled": False,
                "acceptsUploads": True,
                "engineEnabled": True,
                "active": 0,
                "failed": 0,
                "lastInjectedAt": None,
            },
            "reachable": True,
            "unreachableSince": None,
            "ratioUnknownReason": None,
        }


class TestMarkBrokenObligationSeen:
    """``POST /trackers/{tracker}/broken-obligations/{infoHash}/seen`` — ``markBrokenObligationSeen``."""

    def test_a_seen_mark_is_kept_and_the_row_stays(
        self, v1_client: Callable[..., TestClient], store: ConcreteAcquireStore
    ) -> None:
        """Answered seen, still listed on the next read, and marked in the database."""
        _broken(store, HASH_A)
        client = v1_client(rights=CONTROL)
        assert _tracker(client, "c411")["brokenObligations"][0]["seen"] is False  # type: ignore[index]

        response = client.post(SEEN)

        assert response.status_code == 200, response.text
        assert response.json()["infoHash"] == HASH_A
        assert response.json()["seen"] is True
        assert response.json()["brokenAt"] == NOW - 500
        (listed,) = _tracker(client, "c411")["brokenObligations"]  # type: ignore[misc]
        assert listed["seen"] is True
        assert store.seed.list_records()[0].breach_seen_at is not None

    def test_a_second_mark_answers_the_same_row_and_keeps_the_first_date(
        self, v1_client: Callable[..., TestClient], store: ConcreteAcquireStore
    ) -> None:
        """Seen twice: 200 both times, the first date kept."""
        _broken(store, HASH_A)
        client = v1_client(rights=CONTROL)
        assert client.post(SEEN).status_code == 200
        first = store.seed.list_records()[0].breach_seen_at

        response = client.post(SEEN)

        assert response.status_code == 200
        assert response.json()["seen"] is True
        assert store.seed.list_records()[0].breach_seen_at == first

    def test_a_first_mark_is_announced_and_a_second_one_is_not(
        self, v1_client: Callable[..., TestClient], store: ConcreteAcquireStore
    ) -> None:
        """``BrokenObligationSeen`` once, so another screen's tracker stops counting it new."""
        _broken(store, HASH_A)
        client = v1_client(rights=CONTROL)
        said: list[BrokenObligationSeen] = []
        client.app.state.services.event_bus.subscribe(BrokenObligationSeen, said.append)  # type: ignore[attr-defined]

        assert client.post(SEEN).status_code == 200
        assert client.post(SEEN).status_code == 200

        assert [(one.source_tracker, one.info_hash) for one in said] == [("c411", HASH_A)]

    def test_the_hash_is_matched_whatever_its_letter_case(
        self, v1_client: Callable[..., TestClient], store: ConcreteAcquireStore
    ) -> None:
        """A row recorded upper case is marked by the lower-case hash the read serves."""
        _broken(store, HASH_A.upper())
        client = v1_client(rights=CONTROL)

        response = client.post(SEEN)

        assert response.status_code == 200, response.text
        assert store.seed.list_records()[0].breach_seen_at is not None

    @pytest.mark.parametrize(
        "path",
        [
            f"/trackers/c411/broken-obligations/{HASH_B}/seen",
            f"/trackers/digitalcore/broken-obligations/{HASH_A}/seen",
            f"/trackers/nobody/broken-obligations/{HASH_A}/seen",
        ],
        ids=["unknown-hash", "another-tracker", "unknown-tracker"],
    )
    def test_nothing_broken_there_is_404(
        self, v1_client: Callable[..., TestClient], store: ConcreteAcquireStore, path: str
    ) -> None:
        """404 when that tracker owes no broken obligation on that hash; nothing is marked."""
        _broken(store, HASH_A)

        response = v1_client(rights=CONTROL).post(path)

        assert response.status_code == 404, response.text
        assert response.json()["code"] == "tracker.broken_obligation_not_found"
        assert store.seed.list_records()[0].breach_seen_at is None

    def test_a_torrent_still_in_the_client_is_404(
        self,
        v1_client: Callable[..., TestClient],
        store: ConcreteAcquireStore,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Breached but still held: not yet a broken obligation, and nothing is marked."""
        _broken(store, HASH_A)
        _client_holds(monkeypatch, entry(HASH_A))

        response = v1_client(rights=CONTROL).post(SEEN)

        assert response.status_code == 404, response.text
        assert response.json()["code"] == "tracker.broken_obligation_not_found"
        assert store.seed.list_records()[0].breach_seen_at is None

    def test_a_tracker_the_roster_does_not_list_is_404(
        self, v1_client: Callable[..., TestClient], store: ConcreteAcquireStore
    ) -> None:
        """A configured tracker with no client is not listed: its breached row is not marked either."""
        _broken(store, HASH_A, tracker="lacale")

        response = v1_client(rights=CONTROL).post(f"/trackers/lacale/broken-obligations/{HASH_A}/seen")

        assert response.status_code == 404, response.text
        assert store.seed.list_records()[0].breach_seen_at is None

    def test_without_trackers_control_it_is_refused(
        self, v1_client: Callable[..., TestClient], store: ConcreteAcquireStore
    ) -> None:
        """403 for an account that may only see the trackers; nothing is marked."""
        _broken(store, HASH_A)

        response = v1_client(rights=VIEW).post(SEEN)

        assert response.status_code == 403
        assert response.json()["code"] == "right.missing"
        assert store.seed.list_records()[0].breach_seen_at is None

    def test_a_read_only_instance_refuses_the_write(
        self, v1_client: Callable[..., TestClient], store: ConcreteAcquireStore
    ) -> None:
        """Staging's role: 403 ``instance.forbidden_write``, nothing is marked."""
        _broken(store, HASH_A)
        client = v1_client(rights=CONTROL, ceiling=InstanceCeiling(forbidden=WRITE_RIGHTS, read_only=True))

        response = client.post(SEEN)

        assert response.status_code == 403
        assert response.json()["code"] == "instance.forbidden_write"
        assert store.seed.list_records()[0].breach_seen_at is None


class TestReadTrackerLedger:
    """``GET /trackers/{tracker}/ledger`` — ``readTrackerLedger``."""

    def test_an_account_never_read_is_served_unknown_not_zero(self, v1_client: Callable[..., TestClient]) -> None:
        """Fourteen unread days, no rate, thresholds with no room and the reason."""
        response = v1_client(rights=VIEW).get("/trackers/c411/ledger")

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["observedAt"] is None and body["trend"] is None
        assert body["roomUnknownReason"] == "notRead"
        assert len(body["days"]) == 14
        assert {(day["uploadedBytes"], day["downloadedBytes"], day["state"]) for day in body["days"]} == {
            (None, None, "unread")
        }
        assert body["thresholds"][0] == {
            "kind": "alert",
            "ratio": 1.2,
            "below": None,
            "downloadRoomBytes": None,
            "uploadMissingBytes": None,
            "outlook": "unknown",
            "crossesAt": None,
        }

    def test_the_account_s_readings_are_served_by_day_with_the_rate_and_the_room(
        self, v1_client: Callable[..., TestClient], store: ConcreteAcquireStore
    ) -> None:
        """Five days at 10 up and 1 down an hour."""
        now = int(time.time())
        for hour in range(121):
            up, down = 9_000 + 10 * hour, 3_000 + hour
            store.tracker_observations.append(
                TrackerObservation("c411", now - 3600 * (120 - hour), up, down, ratio=up / down)
            )

        body = v1_client(rights=VIEW).get("/trackers/c411/ledger").json()

        assert body["observedAt"] == now and body["roomUnknownReason"] is None
        assert (body["trend"]["uploadedPerDay"], body["trend"]["downloadedPerDay"]) == (240, 24)
        assert body["days"][-3]["state"] == "whole"
        target = body["thresholds"][-1]
        assert (target["kind"], target["below"], target["outlook"]) == ("target", False, "never")
        assert target["downloadRoomBytes"] == (10_200 - 2 * 3_120) // 2

    def test_a_tracker_not_configured_is_not_found(self, v1_client: Callable[..., TestClient]) -> None:
        """404 with its own code."""
        response = v1_client(rights=VIEW).get("/trackers/elsewhere/ledger")

        assert response.status_code == 404
        assert response.json()["code"] == "tracker.not_found"

    def test_it_needs_the_trackers_right(self, v1_client: Callable[..., TestClient]) -> None:
        """The right every read of the Trackers page asks."""
        assert v1_client(rights=frozenset({Right.LIBRARY_READ})).get("/trackers/c411/ledger").status_code == 403


class TestRatioMeasures:
    """``readRatioCosts`` and ``readTorrentYields``: this environment's own measures, unknown said unknown."""

    def test_the_counted_downloads_are_served_by_period(
        self, v1_client: Callable[..., TestClient], store: ConcreteAcquireStore
    ) -> None:
        """A grab of unknown cost is counted apart, and an empty period lists no tracker."""
        now = int(time.time())
        store.grab_costs.record(GrabCost(HASH_A, now, "c411", RatioCost(4_000, 0.5)))
        store.grab_costs.record(GrabCost(HASH_B, now, "c411", RatioCost(1_000, None)))

        response = v1_client(rights=VIEW).get("/trackers/ratio-costs")

        assert response.status_code == 200, response.text
        body = response.json()
        assert [period["days"] for period in body["periods"]] == [7, 30, None]
        assert body["periods"][0]["startsAt"] == body["since"], "nothing is said of what was not recorded"
        assert body["periods"][2]["trackers"] == [
            {"tracker": "c411", "grabs": 2, "takenBytes": 5_000, "countedBytes": 2_000, "unknownGrabs": 1}
        ]

    def test_the_yields_are_served(self, v1_client: Callable[..., TestClient], store: ConcreteAcquireStore) -> None:
        """GiB sent per GiB kept, with its days; a torrent too young has no recent figure."""
        now = int(time.time())
        old = UploadReading(HASH_A, "Invented", "c411", 1_000, now - 4 * 86_400, 500)
        store.torrent_uploads.sample([old, UploadReading(HASH_B, "Young", None, 1_000, now - 60, 0)], now)

        response = v1_client(rights=VIEW).get("/trackers/yields")

        assert response.status_code == 200, response.text
        first, young = response.json()
        assert first == {
            "infoHash": HASH_A,
            "tracker": "c411",
            "sizeBytes": 1_000,
            "uploadedBytes": 500,
            "ratio": 0.5,
            "addedAt": now - 4 * 86_400,
            "sampledAt": now,
            "recent": {"days": 4.0, "uploadedBytes": 500, "ratio": 0.5},
        }
        assert (young["tracker"], young["ratio"], young["recent"]) == (None, 0, None)

    @pytest.mark.parametrize("path", ["/trackers/ratio-costs", "/trackers/yields"])
    def test_they_ask_the_trackers_right(self, v1_client: Callable[..., TestClient], path: str) -> None:
        """The right every read of Trackers asks."""
        assert v1_client(rights=frozenset({Right.LIBRARY_READ})).get(path).status_code == 403


class TestRatioKeeper:
    """``readRatioKeeper``: RWK's room, every environment's torrents in one figure, unknown said unknown."""

    GIB = 1024**3

    def test_the_room_counts_every_environments_ratio_torrents(
        self, v1_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Those of a sandbox sharing the client take of the same ceiling; an ordinary torrent takes none."""
        monkeypatch.setattr(TorrentConfig, "active_scope", lambda _self: PRODUCTION)
        _client_holds(
            monkeypatch,
            entry(HASH_A, tags=["tm-prod", "rwk-prod"], size_bytes=3_000),
            entry(HASH_B, category="tm-preprod", tags=["tm-preprod", "rwk-preprod"], size_bytes=500, progress=0.1),
            entry(HASH_C, tags=["tm-prod"], size_bytes=70_000),
        )

        response = v1_client(rights=VIEW).get("/trackers/ratio-keeper")

        assert response.status_code == 200, response.text
        assert response.json() == {
            "clientAvailable": True,
            "clientOff": False,
            "tag": None,
            "ceilingBytes": 100 * self.GIB,
            "usedBytes": 3_500,
            "othersBytes": 500,
            "freeSpaceFloorBytes": 150 * self.GIB,
            "freeSpaceBytes": None,
            "folderSet": False,
            "mode": "off",
            "trackers": [
                {"name": name, "enabled": False, "batch": 10, "takenToday": 0} for name in ("v3x", "draupnirr", "c411")
            ],
            "engineRunning": False,
        }

    def test_a_silent_client_leaves_the_room_unknown(
        self, v1_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Never « 0 used », which would read as room left."""
        silent = Session(UnreachableClient([]))
        monkeypatch.setattr(torrent_session, "shared_torrent_client", lambda torrent: silent())

        body = v1_client(rights=VIEW).get("/trackers/ratio-keeper").json()

        assert (body["clientAvailable"], body["usedBytes"], body["othersBytes"]) == (False, None, None)

    def test_a_torrent_of_unknown_size_leaves_the_room_unknown(
        self, v1_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A magnet still reading its files has no size: the sum without it would be too low."""
        _client_holds(
            monkeypatch,
            entry(HASH_A, tags=["rwk-prod"], size_bytes=3_000),
            entry(HASH_B, tags=["rwk-prod"], size_bytes=0),
        )

        assert v1_client(rights=VIEW).get("/trackers/ratio-keeper").json()["usedBytes"] is None

    def test_it_needs_the_trackers_right(self, v1_client: Callable[..., TestClient]) -> None:
        """The right every read of the Trackers page asks."""
        assert v1_client(rights=frozenset({Right.LIBRARY_READ})).get("/trackers/ratio-keeper").status_code == 403
