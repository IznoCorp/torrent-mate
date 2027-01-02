"""``readDownloads``, ``readObligations`` and ``removeDownload`` over HTTP (K5 P18; § 18, NE-DOIT-PAS-5, 6).

The reads ask ``trackers.view``, the removal ``trackers.control``, which a read-only instance refuses.
A removal takes the entry's siblings with it, releases the running obligations ``removedHere``, keeps
the files under a library disk and says which; a replay of its ``Idempotency-Key`` answers the same
and removes nothing again.

``acquire.db`` is the synthetic configuration's, on the test's directory; the download client is a fake
holding fixed entries and recording every delete. No tracker, client or provider is reached.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from personalscraper.acquire._stall_watch import ReplacementWithheld
from personalscraper.acquire.client_comparison import mark_path
from personalscraper.acquire.domain import SeedObligation
from personalscraper.acquire.events import TorrentRemoved
from personalscraper.acquire.ratio_cost import RatioCost
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.torrent._base import TorrentErrorCode
from personalscraper.app import torrent_session
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.accounts.rights import WRITE_RIGHTS, Right
from personalscraper.app.composition import build_app_services
from personalscraper.app.services import AppServices
from personalscraper.app.supervisor import cross_seed_execution
from personalscraper.app.supervisor.model import CrossSeedJob, RunKind, RunRequest, RunTrigger
from personalscraper.app.trackers.downloads import (
    CrossSeedQuota,
    Download,
    DownloadDeferral,
    Downloads,
    DownloadState,
)
from personalscraper.app.trackers.obligations import CrossSeedOrigin, Obligation, ObligationRule
from personalscraper.app.trackers.service import DownloadService
from personalscraper.conf.models.api_config import TrackerEconomyConfig, TrackerProviderConfig
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.app_store import ensure_app_schema
from personalscraper.core.event_bus import Event, EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.tags import SEED_PURE
from personalscraper.indexer.destructive_journal import INTENT_PREFIX, list_recent
from tests.unit.app.trackers.read_fixtures import (
    FLOOR_S,
    HASH_A,
    HASH_B,
    HASH_C,
    NOW,
    FakeClient,
    KeeperFake,
    Session,
    UnreachableClient,
    config_with,
    entry,
)

VIEW = frozenset({Right.TRACKERS_VIEW})
CONTROL = frozenset({Right.TRACKERS_VIEW, Right.TRACKERS_CONTROL})


class DeletingClient(FakeClient):
    """The fake client that also deletes, recording every call."""

    def __init__(self, items: list[object], files: dict[str, list[str]] | None = None) -> None:
        """Hold the entries and their files.

        Args:
            items: The torrents the client holds.
            files: Each hash's files, as ``torrents/files`` lists them; a hash it does not hold lists none.
        """
        super().__init__(items)  # type: ignore[arg-type]
        self.files = files or {}
        self.deletes: list[tuple[str, bool]] = []

    def list_files(self, info_hash: str) -> list[tuple[str, int]]:
        """Return the entry's files, each one byte; refuse an entry with none, as an unknown hash is.

        Args:
            info_hash: The entry's hash.

        Returns:
            Its files.

        Raises:
            LookupError: The entry lists no files here.
        """
        if info_hash not in self.files:
            raise LookupError(info_hash)
        return [(name, 1) for name in self.files[info_hash]]

    def delete(self, hash: str, *, delete_files: bool = False) -> None:
        """Record the call and drop the entry.

        Args:
            hash: The entry's hash.
            delete_files: Whether its files go.
        """
        self.deletes.append((hash, delete_files))
        self.items = [item for item in self.items if item.hash != hash]


def _pair(tracker: str, **facts: object) -> dict[str, object]:
    """A served pair, every field null or false but those given.

    Args:
        tracker: The pair's tracker.
        **facts: The fields that say something, by their wire names.

    Returns:
        The body.
    """
    return {
        "tracker": tracker,
        "state": "notSearched",
        "reason": None,
        "candidate": None,
        "via": None,
        "trackerReason": None,
        "uploadIssue": None,
        "publication": None,
        "waitReason": None,
        "at": None,
        "stoppedAt": None,
        "stopCause": None,
        "entryHash": None,
        "adopted": False,
        "entryShared": False,
        "excluded": False,
        "searching": False,
        "uploading": False,
        **facts,
    }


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


@pytest.fixture
def test_config(test_config: Config) -> Config:
    """The synthetic configuration with the trackers and a torrent client.

    Args:
        test_config: Synthetic ``Config`` fixture from ``tests/fixtures/config.py``.

    Returns:
        The configuration every service below is built over.
    """
    return config_with(test_config)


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
    """A production instance whose download client answers and holds nothing.

    Args:
        monkeypatch: Pytest's monkeypatch fixture.
    """
    monkeypatch.delenv("PERSONALSCRAPER_WEB_ROLE", raising=False)
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "prod")
    _lend(monkeypatch, DeletingClient([]))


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


@pytest.fixture
def content(tmp_path: Path) -> Path:
    """A downloaded folder outside every library disk.

    Args:
        tmp_path: The test's directory.

    Returns:
        The folder.
    """
    folder = tmp_path / "torrents" / "Release.2026.1080p"
    folder.mkdir(parents=True)
    return folder


def _owe(store: ConcreteAcquireStore, info_hash: str, tracker: str = "c411", origin: str | None = None) -> int:
    """Add a running obligation.

    Args:
        store: The seeding store.
        info_hash: The torrent's hash.
        tracker: Who it is owed to.
        origin: The origin, for a cross-seed's obligation.

    Returns:
        The row id.
    """
    return store.seed.add(
        SeedObligation(
            info_hash=info_hash,
            source_tracker=tracker,
            min_seed_time_s=FLOOR_S,
            min_ratio=1.0,
            added_at=NOW - 1_000,
            cross_seed_of=origin,
        )
    )


def _remove(client: TestClient, info_hash: str, delete_files: bool, key: str | None = None) -> object:
    """Send ``removeDownload``.

    Args:
        client: A signed-in client.
        info_hash: The entry's hash.
        delete_files: The body's ``deleteFiles``.
        key: The ``Idempotency-Key``, if any.

    Returns:
        The response.
    """
    return client.request(
        "DELETE",
        f"/acquisition/downloads/{info_hash}",
        json={"deleteFiles": delete_files},
        headers={} if key is None else {"Idempotency-Key": key},
    )


class TestReadDownloads:
    """``GET /acquisition/downloads`` — ``readDownloads``."""

    def test_an_entry_is_served_whole(
        self, v1_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch, content: Path
    ) -> None:
        """Every field of the contract, the client's own figures among them."""
        item = entry(HASH_A, name="Release.2026.1080p", tags=["c411"], ratio=0.42, progress=0.5, state="stalledDL")
        item.content_path = content
        item.uploaded_bytes, item.downloaded_bytes = 10, 20
        item.upload_speed, item.download_speed = 30, 40
        item.swarm_seeds, item.swarm_leechers = 5, 6
        item.eta_seconds = 70
        _lend(monkeypatch, DeletingClient([item]))

        response = v1_client(rights=VIEW).get("/acquisition/downloads")

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["clientAvailable"] is True
        assert body["crossSeedQuota"] == {"used": 0, "perDay": 250, "delaySeconds": 30}
        assert body["downloads"] == [
            {
                "infoHash": HASH_A,
                "name": "Release.2026.1080p",
                "title": "Release.2026.1080p",
                "kind": "movie",
                "season": None,
                "episode": None,
                "state": "stalled",
                "progress": 0.5,
                "sizeBytes": 1_000,
                "etaSeconds": 70,
                "errorCode": None,
                "ids": None,
                "tracker": "c411",
                "provenance": "downloaded",
                "ratio": 0.42,
                "deadline": None,
                "deadlineState": "owedUndated",
                "rulesTracker": None,
                "deferral": None,
                "addedAt": None,
                "swarmSeeds": 5,
                "swarmLeechers": 6,
                "downloadedBytes": 20,
                "uploadedBytes": 10,
                "downloadRate": 40,
                "uploadRate": 30,
                "poster": None,
                "folder": None,
                "crossSeed": {
                    "pairs": [_pair("v3x", state="trackerWithout")],
                    "titleExcluded": False,
                },
                "replacementWithheld": None,
                "freeleech": None,
                "ratioCost": None,
                "askedFor": None,
            }
        ]

    def test_a_stored_pair_and_a_queued_hand_search_are_served(
        self,
        v1_client: Callable[..., TestClient],
        make_v1_services: Callable[[], AppServices],
        store: ConcreteAcquireStore,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The pair's stored facts reach the body, and the queue of ``app.db`` says a search waits."""
        store.cross_seed_pairs.write_outcome(
            HASH_A, "v3x", state="error", at=NOW, reason="inject_failed", candidate="Copy", via="search"
        )
        app_store = make_v1_services().app_store
        app_store.runs.insert(
            RunRequest.ask(
                RunKind.CROSS_SEED,
                RunTrigger.WEB,
                CrossSeedJob(HASH_A, "v3x", by_hand=True),
                AccountId("account-someone"),
                float(NOW),
            )
        )
        _lend(monkeypatch, DeletingClient([entry(HASH_A, tags=["c411"])]))

        response = v1_client(rights=VIEW).get("/acquisition/downloads")

        assert response.status_code == 200, response.text
        [download] = response.json()["downloads"]
        assert download["crossSeed"]["pairs"] == [
            _pair(
                "v3x",
                state="error",
                reason="inject_failed",
                candidate="Copy",
                via="search",
                at=NOW,
                searching=True,
            )
        ]

    def test_a_publication_is_served_with_its_pair_and_marks_its_entry(
        self,
        v1_client: Callable[..., TestClient],
        store: ConcreteAcquireStore,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A publication left waiting: the pair says so, and its torrent reads « published »."""
        rows = store.publications
        assert rows.prepare(
            HASH_A, "v3x", title="Release", sheet_digest="digest", asked_by="account", at=NOW - 20, act="publication"
        )
        assert rows.built(HASH_A, "v3x", HASH_B)
        assert rows.claim_sending(HASH_A, "v3x", NOW - 10)
        assert rows.answered_sent(HASH_A, "v3x", NOW - 5, site_hash=None)
        store.cross_seed_pairs.write_outcome(HASH_A, "v3x", state="active", at=NOW, via="upload", entry_hash=HASH_B)
        _lend(monkeypatch, DeletingClient([entry(HASH_A, tags=["c411"]), entry(HASH_B)]))

        response = v1_client(rights=VIEW).get("/acquisition/downloads")

        assert response.status_code == 200, response.text
        origin, copy = response.json()["downloads"]
        [pair] = origin["crossSeed"]["pairs"]
        assert pair["publication"] == {
            "status": "pending",
            "sentAt": NOW - 10,
            "draftAt": None,
            "draftUrl": None,
            "discardable": False,
            "correctedSince": False,
        }
        assert (origin["provenance"], copy["provenance"]) == ("downloaded", "published")

    def test_a_drafts_page_is_served_as_its_publisher_names_it(
        self,
        v1_client: Callable[..., TestClient],
        store: ConcreteAcquireStore,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The composed read asks the publisher table of the worker for a draft's page."""
        rows = store.publications
        assert rows.prepare(
            HASH_A, "v3x", title="Release", sheet_digest="digest", asked_by="account", at=NOW - 20, act="draft"
        )
        assert rows.built(HASH_A, "v3x", HASH_B)
        assert rows.claim_sending(HASH_A, "v3x", NOW - 10)
        assert rows.drafted(HASH_A, "v3x", draft_id="d1")
        # Replaced before the services are built: they take the table at their composition.
        monkeypatch.setattr(cross_seed_execution, "publishers_of", lambda bus: {"v3x": KeeperFake()})
        _lend(monkeypatch, DeletingClient([entry(HASH_A, tags=["c411"])]))

        response = v1_client(rights=VIEW).get("/acquisition/downloads")

        assert response.status_code == 200, response.text
        [download] = response.json()["downloads"]
        [pair] = download["crossSeed"]["pairs"]
        assert pair["publication"] == {
            "status": "draft",
            "sentAt": None,
            "draftAt": NOW - 10,
            "draftUrl": "https://tracker.invalid/drafts/d1",
            "discardable": True,
            "correctedSince": False,
        }

    def test_a_hand_search_being_run_still_reads_searching(
        self,
        v1_client: Callable[..., TestClient],
        make_v1_services: Callable[[], AppServices],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A request admitted by the supervisor is open as a queued one is."""
        app_store = make_v1_services().app_store
        request = RunRequest.ask(
            RunKind.CROSS_SEED,
            RunTrigger.WEB,
            CrossSeedJob(HASH_A, "v3x", by_hand=True),
            AccountId("account-someone"),
            float(NOW),
        )
        app_store.runs.insert(request)
        request.admit(None, float(NOW))
        assert app_store.runs.save(request)
        _lend(monkeypatch, DeletingClient([entry(HASH_A, tags=["c411"])]))

        response = v1_client(rights=VIEW).get("/acquisition/downloads")

        assert response.status_code == 200, response.text
        [download] = response.json()["downloads"]
        assert [(pair["tracker"], pair["searching"]) for pair in download["crossSeed"]["pairs"]] == [("v3x", True)]

    def test_an_entry_on_no_configured_tracker_is_served_with_a_null_tracker(
        self, v1_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An unknown announce host names none: ``tracker`` is null, never ``""``, and the entry is listed."""
        _lend(monkeypatch, DeletingClient([entry(HASH_A, tracker_url="https://elsewhere.test/announce")]))

        response = v1_client(rights=VIEW).get("/acquisition/downloads")

        assert response.status_code == 200, response.text
        [download] = response.json()["downloads"]
        assert download["tracker"] is None

    def test_a_client_that_does_not_answer_is_said(
        self, v1_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """No client answer: ``clientAvailable`` false and no entry, never a refusal."""
        _lend(monkeypatch, UnreachableClient([]))

        response = v1_client(rights=VIEW).get("/acquisition/downloads")

        assert response.status_code == 200, response.text
        assert response.json()["clientAvailable"] is False
        assert response.json()["downloads"] == []

    def test_without_trackers_view_it_is_refused(self, v1_client: Callable[..., TestClient]) -> None:
        """403 ``right.missing``."""
        response = v1_client(rights=frozenset({Right.LIBRARY_READ})).get("/acquisition/downloads")

        assert (response.status_code, response.json()["code"]) == (403, "right.missing")


class TestReadObligations:
    """``GET /acquisition/obligations`` — ``readObligations``."""

    def test_a_row_recording_no_rule_is_read_against_its_trackers_economy_now(
        self,
        v1_client: Callable[..., TestClient],
        store: ConcreteAcquireStore,
        test_config: Config,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The composition wires the trackers' economies into the read: a NULL row reads its tracker's rule.

        A row written before migration 041 records no rule; its tracker's economy, written seed time
        only, names it. Built with no economies, the read would serve ``unknown`` (round 1, finding 1).
        """
        economy = TrackerEconomyConfig(target_ratio=2.0, min_seed_time=FLOOR_S, seed_time_only=True)
        monkeypatch.setitem(test_config.tracker.providers, "c411", TrackerProviderConfig(enabled=True, economy=economy))
        _owe(store, HASH_B, "c411")

        response = v1_client(rights=VIEW).get("/acquisition/obligations")

        assert response.status_code == 200, response.text
        assert [row["seedRule"] for row in response.json()["items"]] == ["time_only"]

    def test_an_obligation_is_served_whole(
        self, v1_client: Callable[..., TestClient], store: ConcreteAcquireStore
    ) -> None:
        """Every field of the contract, a cross-seed's origin among them; an origin nothing names is its hash."""
        _owe(store, HASH_B, "v3x", HASH_A)

        response = v1_client(rights=VIEW).get("/acquisition/obligations")

        assert response.status_code == 200, response.text
        assert response.json() == {
            "items": [
                {
                    "infoHash": HASH_B,
                    "sourceTracker": "v3x",
                    "title": None,
                    "dispatchedPath": None,
                    "minimumRatio": 1.0,
                    # Its rules are not written: no ratio frees it, none is served (row 907).
                    "requiredRatio": None,
                    # A row recording no rule, whose tracker declares no economy here: its rules are not written.
                    "seedRule": "unknown",
                    "minimumSeedTimeSeconds": FLOOR_S,
                    # No economy today: nothing to compare the written rule with (row 960).
                    "ruleShown": "same",
                    "writtenRule": {"seedRule": "unknown", "minimumRatio": 1.0, "minimumSeedTimeSeconds": FLOOR_S},
                    "todayRule": None,
                    "metEarlierAt": None,
                    "observedRatio": None,
                    "accumulatedSeedTimeSeconds": None,
                    "hitAndRunCount": None,
                    "addedAt": NOW - 1_000,
                    "satisfiedAt": None,
                    "satisfiedBy": None,
                    "breachedAt": None,
                    "releasedAt": None,
                    "releasedBy": None,
                    "crossSeedOf": {"infoHash": HASH_A, "title": HASH_A, "media": None, "tracker": None},
                }
            ]
        }

    @pytest.mark.parametrize("removed", ["torr9", "lacale", "tr4ker"])
    def test_an_obligation_to_a_removed_tracker_is_served_verbatim(
        self, v1_client: Callable[..., TestClient], store: ConcreteAcquireStore, removed: str
    ) -> None:
        """A decommissioned tracker's historical obligation reads back as its plain name, never refused.

        ``sourceTracker`` is a string, never the live provider enum: a ``seed_obligation`` row left
        by a removed tracker still flows through ``readObligations``.
        """
        _owe(store, HASH_B, removed)

        response = v1_client(rights=VIEW).get("/acquisition/obligations")

        assert response.status_code == 200, response.text
        assert [item["sourceTracker"] for item in response.json()["items"]] == [removed]

    def test_without_trackers_view_it_is_refused(self, v1_client: Callable[..., TestClient]) -> None:
        """403 ``right.missing``."""
        response = v1_client(rights=frozenset({Right.LIBRARY_READ})).get("/acquisition/obligations")

        assert (response.status_code, response.json()["code"]) == (403, "right.missing")


class TestRemoveDownload:
    """``DELETE /acquisition/downloads/{infoHash}`` — ``removeDownload``."""

    @pytest.fixture(autouse=True)
    def compared(self, store: ConcreteAcquireStore) -> None:
        """Have the client read against the store, as the hourly sweep does.

        Args:
            store: The store.
        """
        store.mark_compared()

    def test_on_a_store_put_back_from_a_backup_nothing_leaves(
        self, v1_client: Callable[..., TestClient], store: ConcreteAcquireStore, client_holds: DeletingClient
    ) -> None:
        """What the torrent still owes cannot be said before it goes."""
        mark_path(store.db_path).unlink()

        response = _remove(v1_client(rights=CONTROL), HASH_C, False)

        assert (response.status_code, response.json()["code"]) == (503, "library.obligations_unreadable")
        assert client_holds.deletes == []

    @pytest.fixture
    def client_holds(self, monkeypatch: pytest.MonkeyPatch, content: Path) -> DeletingClient:
        """An entry and its cross-seed sharing the same files, and an unrelated entry.

        Args:
            monkeypatch: Pytest's monkeypatch fixture.
            content: The shared folder.

        Returns:
            The client.
        """
        client = DeletingClient(
            [
                # THE ORIGIN HAS SEEDED AN HOUR at a ratio under its floor: what the removal judges it on.
                entry(HASH_A, tags=["c411"], content_path=content, ratio=0.2, seeding_time_s=3_600),
                entry(HASH_B, tags=[SEED_PURE], tracker_url="https://v3x.example/announce", content_path=content),
                entry(HASH_C, content_path=content.parent / "Other.Release"),
            ],
            # THE CROSS-SEED LISTS THE SAME FILES as its origin: that, under one path, makes them siblings.
            files={HASH_A: ["Release/e01.mkv"], HASH_B: ["Release/e01.mkv"], HASH_C: ["Other/x.mkv"]},
        )
        _lend(monkeypatch, client)
        return client

    def test_a_removal_answers_its_siblings_and_releases_what_was_owed(
        self,
        v1_client: Callable[..., TestClient],
        store: ConcreteAcquireStore,
        client_holds: DeletingClient,
    ) -> None:
        """The sibling leaves too; the obligation still owed reads ``removedHere`` and is stamped broken."""
        _owe(store, HASH_A)
        client = v1_client(rights=CONTROL)

        response = _remove(client, HASH_A, True)

        assert response.status_code == 200, response.text
        assert sorted(response.json()["removed"]) == [HASH_A, HASH_B]
        assert response.json()["releasedOn"] == ["c411"]
        assert response.json()["filesKept"] == []
        assert [item.hash for item in client_holds.items] == [HASH_C]
        [obligation] = client.get("/acquisition/obligations").json()["items"]
        assert obligation["releasedBy"] == "removedHere"
        assert obligation["releasedAt"] is not None
        # Removed while its seeding was still owed: the break is stamped, never silent.
        assert obligation["breachedAt"] is not None

    def test_files_under_a_library_disk_are_kept_and_named(
        self,
        v1_client: Callable[..., TestClient],
        test_config: Config,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The entry leaves, its files stay, and ``filesKept`` says it."""
        filed = test_config.disks[0].path / "cat_movies" / "Movie (2026)"
        client = DeletingClient([entry(HASH_A, tags=["c411"], content_path=filed)])
        _lend(monkeypatch, client)

        response = _remove(v1_client(rights=CONTROL), HASH_A, True)

        assert response.status_code == 200, response.text
        assert response.json() == {
            "removed": [HASH_A],
            "releasedOn": [],
            "filesKept": [HASH_A],
            "filesKeptBecause": ["library"],
        }
        assert client.deletes == [(HASH_A, False)]

    def test_a_replay_with_the_same_key_answers_the_same_and_removes_nothing_again(
        self, v1_client: Callable[..., TestClient], client_holds: DeletingClient
    ) -> None:
        """The first answer is answered again; the client is asked to delete once per entry."""
        client = v1_client(rights=CONTROL)

        first = _remove(client, HASH_A, False, key="remove-1")
        again = _remove(client, HASH_A, False, key="remove-1")

        assert first.status_code == 200, first.text
        assert (again.status_code, again.json()) == (200, first.json())
        assert len(client_holds.deletes) == 2

    def test_a_hash_the_client_does_not_hold_is_404(
        self, v1_client: Callable[..., TestClient], client_holds: DeletingClient
    ) -> None:
        """404 ``download.not_found``; nothing is deleted."""
        response = _remove(v1_client(rights=CONTROL), "f" * 40, True)

        assert (response.status_code, response.json()["code"]) == (404, "download.not_found")
        assert client_holds.deletes == []

    @pytest.mark.parametrize("client", [None, UnreachableClient([])], ids=["not_configured", "unreachable"])
    def test_without_a_client_that_answers_it_is_503(
        self,
        v1_client: Callable[..., TestClient],
        monkeypatch: pytest.MonkeyPatch,
        client: FakeClient | None,
    ) -> None:
        """503 ``download.client_unavailable``, never an ``internal`` defect."""
        _lend(monkeypatch, client)

        response = _remove(v1_client(rights=CONTROL), HASH_A, True)

        assert (response.status_code, response.json()["code"]) == (503, "download.client_unavailable")

    def test_without_trackers_control_it_is_refused(
        self, v1_client: Callable[..., TestClient], client_holds: DeletingClient
    ) -> None:
        """403 for an account that may only see the trackers; nothing is deleted."""
        response = _remove(v1_client(rights=VIEW), HASH_A, True)

        assert (response.status_code, response.json()["code"]) == (403, "right.missing")
        assert client_holds.deletes == []

    def test_a_read_only_instance_refuses_the_write(
        self, v1_client: Callable[..., TestClient], client_holds: DeletingClient
    ) -> None:
        """Staging's role: 403 ``instance.forbidden_write``; nothing is deleted."""
        client = v1_client(rights=CONTROL, ceiling=InstanceCeiling(forbidden=WRITE_RIGHTS, read_only=True))

        response = _remove(client, HASH_A, True)

        assert (response.status_code, response.json()["code"]) == (403, "instance.forbidden_write")
        assert client_holds.deletes == []

    def test_a_removal_without_delete_files_in_the_body_is_refused(
        self, v1_client: Callable[..., TestClient], client_holds: DeletingClient
    ) -> None:
        """``deleteFiles`` is required: 400, nothing deleted."""
        response = v1_client(rights=CONTROL).request("DELETE", f"/acquisition/downloads/{HASH_A}", json={})

        assert (response.status_code, response.json()["code"]) == (400, "request.invalid")
        assert client_holds.deletes == []

    def test_delete_files_false_never_asks_the_client_to_delete_a_file(
        self, v1_client: Callable[..., TestClient], client_holds: DeletingClient
    ) -> None:
        """Review 1042 r1 finding 9: ``deleteFiles: false`` reaches the client as no file deleted, sibling included."""
        response = _remove(v1_client(rights=CONTROL), HASH_A, False)

        assert response.status_code == 200, response.text
        assert sorted(client_holds.deletes) == [(HASH_A, False), (HASH_B, False)]
        assert response.json()["filesKept"] == []
        assert response.json()["filesKeptBecause"] == []

    def test_a_removal_reaches_the_process_bus_and_the_destructive_journal_with_its_actor(
        self,
        v1_client: Callable[..., TestClient],
        bus: EventBus,
        test_config: Config,
        client_holds: DeletingClient,
        content: Path,
    ) -> None:
        """Review 1042 r1 finding 11: the app's own bus carries ``TorrentRemoved``; the journal names the account."""
        journal_db = test_config.app_db_path
        journal_db.parent.mkdir(parents=True, exist_ok=True)
        ensure_app_schema(journal_db)
        seen: list[Event] = []
        bus.subscribe(TorrentRemoved, seen.append)
        client = v1_client(rights=CONTROL)
        account = client.get("/auth/me").json()["id"]

        response = _remove(client, HASH_A, True)

        assert response.status_code == 200, response.text
        assert sorted(e.info_hash for e in seen if isinstance(e, TorrentRemoved)) == [HASH_A, HASH_B]
        rows = list_recent(journal_db)
        # The intent row is written before the files are deleted, the act's own row after.
        assert {(row["op"], row["path"], row["actor"]) for row in rows} == {("delete", str(content), f"web:{account}")}
        assert sorted(str(row["detail"]).startswith(INTENT_PREFIX) for row in rows) == [False, True]


class TestServedWhole:
    """Review 1042 r1 finding 12: every optional field of an entry and an obligation, held, is served."""

    def test_an_entry_with_every_field_held_is_served_whole(
        self, v1_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """No held value is dropped on the way to the body."""
        download = Download(
            info_hash=HASH_A,
            name="Show.S01E02.1080p",
            title="Show",
            kind="episode",
            season=1,
            episode=2,
            state=DownloadState.SEEDING,
            progress=1.0,
            size_bytes=1_000,
            eta_seconds=60,
            error_code=TorrentErrorCode.TRACKER_ERROR,
            ids=MediaRef(tvdb_id=81189, tmdb_id=1396, imdb_id="tt0903747"),
            tracker="c411",
            provenance="crossSeed",
            ratio=0.5,
            deadline=NOW + 3_600,
            deadline_state="dated",
            rules_tracker=None,
            deferral=DownloadDeferral(reason="ratio_below_threshold", tracker="c411", minimum_ratio=0.8),
            added_at=NOW - 60.0,
            swarm_seeds=5,
            swarm_leechers=6,
            downloaded_bytes=20,
            uploaded_bytes=10,
            download_rate=40,
            upload_rate=30,
            poster="https://image.test/poster.jpg",
            folder="Show (2008)",
            replacement_withheld=ReplacementWithheld(
                info_hash=HASH_A, reason="all_stalled", since=NOW - 600, read_at=NOW, progress=0.2
            ),
            freeleech=True,
            ratio_cost=RatioCost(4_000, 0.5),
            asked_for="Avatar 5",
        )
        held = Downloads(
            client_available=True,
            downloads=(download,),
            cross_seed_quota=CrossSeedQuota(used=1, per_day=2, delay_seconds=3),
        )
        monkeypatch.setattr(DownloadService, "read", lambda self, actor: held)

        response = v1_client(rights=VIEW).get("/acquisition/downloads")

        assert response.status_code == 200, response.text
        [served] = response.json()["downloads"]
        assert served == {
            "infoHash": HASH_A,
            "name": "Show.S01E02.1080p",
            "title": "Show",
            "kind": "episode",
            "season": 1,
            "episode": 2,
            "state": "seeding",
            "progress": 1.0,
            "sizeBytes": 1_000,
            "etaSeconds": 60,
            "errorCode": "tracker_error",
            "ids": {"tvdb": 81189, "tmdb": 1396, "imdb": "tt0903747"},
            "tracker": "c411",
            "provenance": "crossSeed",
            "ratio": 0.5,
            "deadline": NOW + 3_600,
            "deadlineState": "dated",
            "rulesTracker": None,
            "deferral": {"reason": "ratio_below_threshold", "tracker": "c411", "minimumRatio": 0.8},
            "addedAt": NOW - 60.0,
            "swarmSeeds": 5,
            "swarmLeechers": 6,
            "downloadedBytes": 20,
            "uploadedBytes": 10,
            "downloadRate": 40,
            "uploadRate": 30,
            "poster": "https://image.test/poster.jpg",
            "folder": "Show (2008)",
            "crossSeed": None,
            "replacementWithheld": {"reason": "all_stalled", "since": NOW - 600, "readAt": NOW},
            "freeleech": True,
            "ratioCost": {"sizeBytes": 4_000, "downloadFactor": 0.5, "costBytes": 2_000},
            "askedFor": "Avatar 5",
        }
        assert response.json()["crossSeedQuota"] == {"used": 1, "perDay": 2, "delaySeconds": 3}

    def test_an_obligation_with_every_field_held_is_served_whole(
        self, v1_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """No held value is dropped on the way to the body."""
        obligation = Obligation(
            info_hash=HASH_B,
            source_tracker="v3x",
            title="Show",
            dispatched_path="/library/Show (2008)",
            minimum_ratio=1.0,
            required_ratio=1.1,
            seed_rule="time_only",
            minimum_seed_time_seconds=FLOOR_S,
            rule_shown="mixed",
            written_rule=ObligationRule(
                seed_rule="time_or_ratio", minimum_ratio=0.5, minimum_seed_time_seconds=FLOOR_S
            ),
            today_rule=ObligationRule(seed_rule="time_only", minimum_ratio=1.0, minimum_seed_time_seconds=FLOOR_S),
            met_earlier_at=NOW - 600,
            observed_ratio=1.3,
            accumulated_seed_time_s=FLOOR_S + 5,
            hit_and_run_count=2,
            added_at=NOW - 1_000,
            satisfied_at=NOW - 500,
            satisfied_by="ratio",
            breached_at=NOW - 400,
            released_at=NOW - 300,
            released_by="removedHere",
            cross_seed_of=CrossSeedOrigin(
                info_hash=HASH_A, title="Show", media=MediaRef(tvdb_id=81189), tracker="c411"
            ),
        )
        monkeypatch.setattr(DownloadService, "read_obligations", lambda self, actor: (obligation,))

        response = v1_client(rights=VIEW).get("/acquisition/obligations")

        assert response.status_code == 200, response.text
        assert response.json() == {
            "items": [
                {
                    "infoHash": HASH_B,
                    "sourceTracker": "v3x",
                    "title": "Show",
                    "dispatchedPath": "/library/Show (2008)",
                    "minimumRatio": 1.0,
                    "requiredRatio": 1.1,
                    "seedRule": "time_only",
                    "minimumSeedTimeSeconds": FLOOR_S,
                    "ruleShown": "mixed",
                    "writtenRule": {
                        "seedRule": "time_or_ratio",
                        "minimumRatio": 0.5,
                        "minimumSeedTimeSeconds": FLOOR_S,
                    },
                    "todayRule": {"seedRule": "time_only", "minimumRatio": 1.0, "minimumSeedTimeSeconds": FLOOR_S},
                    "metEarlierAt": NOW - 600,
                    "observedRatio": 1.3,
                    "accumulatedSeedTimeSeconds": FLOOR_S + 5,
                    "hitAndRunCount": 2,
                    "addedAt": NOW - 1_000,
                    "satisfiedAt": NOW - 500,
                    "satisfiedBy": "ratio",
                    "breachedAt": NOW - 400,
                    "releasedAt": NOW - 300,
                    "releasedBy": "removedHere",
                    "crossSeedOf": {"infoHash": HASH_A, "title": "Show", "media": {"tvdb": 81189}, "tracker": "c411"},
                }
            ]
        }
