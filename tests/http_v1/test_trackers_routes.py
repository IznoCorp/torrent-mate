"""``readTrackers`` and ``markBrokenObligationSeen`` over HTTP (K5 P17; § 18, DOIT-13, NE-DOIT-PAS-1).

Each tracker says its OWN figures, or that they are unknown — never a sum and never a zero. A broken
obligation marked seen stays listed. The read asks ``trackers.view``, the write ``trackers.control``,
which a read-only instance refuses.

``acquire.db`` is the synthetic configuration's, on the test's directory; the download client is a fake
holding fixed entries. No tracker, client or provider is reached.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator

import pytest
from fastapi.testclient import TestClient

from personalscraper.acquire.domain import SeedObligation, TrackerObservation
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.app import torrent_session
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.rights import WRITE_RIGHTS, Right
from personalscraper.conf.models.config import Config
from tests.unit.app.trackers.read_fixtures import (
    HASH_A,
    HASH_B,
    NOW,
    FakeClient,
    Session,
    config_with,
)

#: The roster's trackers with a client, in the configuration's order (``read_fixtures.trackers_config``).
LISTED = ["c411", "tr4ker", "v3x", "draupnirr"]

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


@pytest.fixture(autouse=True)
def _client(monkeypatch: pytest.MonkeyPatch) -> None:
    """A production instance whose download client answers and holds nothing.

    Args:
        monkeypatch: Pytest's monkeypatch fixture.
    """
    monkeypatch.delenv("PERSONALSCRAPER_WEB_ROLE", raising=False)
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "prod")
    session = Session(FakeClient([]))
    monkeypatch.setattr(torrent_session, "shared_torrent_client", lambda torrent: session())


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
        assert c411["crossSeed"] == {
            "enabled": False,
            "acceptsUploads": False,
            "engineEnabled": False,
            "active": 0,
            "failed": 0,
            "lastInjectedAt": None,
        }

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
            )
        )
        client = v1_client(rights=VIEW)

        assert _tracker(client, "v3x")["figures"] == {
            "ratio": 1.5,
            "ratioInfinite": False,
            "downloadedBytes": 2_000,
            "uploadedBytes": 3_000,
            "observedAt": NOW,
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
            "message": "refused",
            "since": NOW,
        }

    def test_a_tracker_switched_off_by_the_operator_says_so(self, v1_client: Callable[..., TestClient]) -> None:
        """``enabled: false`` in the configuration: off by the operator, no reason."""
        draupnirr = _tracker(v1_client(rights=VIEW), "draupnirr")

        assert draupnirr["enabled"] is False
        assert draupnirr["disabled"] == {"by": "operator", "reason": None, "message": None, "since": None}

    def test_without_trackers_view_it_is_refused(self, v1_client: Callable[..., TestClient]) -> None:
        """403 ``right.missing`` for an account holding no tracker right."""
        response = v1_client(rights=frozenset({Right.LIBRARY_READ})).get("/trackers")

        assert response.status_code == 403
        assert response.json()["code"] == "right.missing"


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
            f"/trackers/tr4ker/broken-obligations/{HASH_A}/seen",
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
