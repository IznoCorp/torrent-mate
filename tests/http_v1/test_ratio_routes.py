"""RWK's page: the read, « look now » and « take », which queue a request and search nothing themselves."""

from __future__ import annotations

from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient

from personalscraper.acquire.store import build_acquire_store
from personalscraper.app.accounts.rights import Right
from personalscraper.app.trackers.ratio_pass import Candidate, RatioPass
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.rwk import RwkTracker, RwkTrackerConfig
from tests.unit.app.trackers.read_fixtures import NOW, config_with

VIEW = frozenset({Right.TRACKERS_VIEW})
CONTROL = frozenset({Right.TRACKERS_VIEW, Right.TRACKERS_CONTROL})
PASS = "/trackers/ratio-keeper/pass"
TAKE = "/trackers/ratio-keeper/candidates/v3x:1/take"


@pytest.fixture
def mode() -> str:
    """``rwk.mode``, overridden by a test's parameter."""
    return "trial"


@pytest.fixture
def on() -> tuple[str, ...]:
    """The trackers switched on."""
    return ("v3x",)


@pytest.fixture
def test_config(test_config: Config, mode: str, on: tuple[str, ...]) -> Config:
    """The synthetic configuration with RWK's switches."""
    config = config_with(test_config)
    trackers = {name: RwkTrackerConfig(enabled=name.value in on) for name in RwkTracker}
    return config.model_copy(update={"rwk": config.rwk.model_copy(update={"mode": mode, "trackers": trackers})})


@pytest.fixture
def _listed(test_config: Config) -> None:
    """A pass that listed one candidate."""
    candidate = Candidate(
        id="v3x:1",
        tracker="v3x",
        title="Invented.Lantern.1080p",
        size_bytes=1_000,
        seeders=1,
        points_per_gib_day=2.0,
        points_source="published",
        ranked_by="points",
        not_taken="trial",
    )
    said = RatioPass(run_uid="r1", mode="trial", by_hand=True, started_at=NOW, candidates=[candidate])
    store = build_acquire_store(test_config.acquire)
    try:
        store.ratio.save_pass("r1", NOW, said.dump())
    finally:
        store.close()


@pytest.mark.usefixtures("_listed")
def test_the_page_reads_the_last_pass_and_what_is_pending(v1_client: Callable[..., TestClient]) -> None:
    """Nothing pending at first; once asked, the request's uid, and for a take its candidate."""
    client = v1_client(rights=CONTROL)

    first = client.get(PASS).json()
    assert (first["pendingRunUid"], first["pendingCandidateId"]) == (None, None)
    assert first["last"]["candidates"][0]["notTaken"] == "trial"
    assert first["last"]["candidates"][0]["pointsPerGibDay"] == 2.0

    asked = client.post(TAKE)
    assert asked.status_code == 202, asked.text
    after = client.get(PASS).json()
    assert (after["pendingRunUid"], after["pendingCandidateId"]) == (asked.json()["runUid"], "v3x:1")


@pytest.mark.usefixtures("_listed")
def test_a_pass_nobody_is_at_any_more_is_said_interrupted(v1_client: Callable[..., TestClient]) -> None:
    """Its process died before its end: the page said « not finished yet » until the next pass, a day later."""
    last = v1_client(rights=VIEW).get(PASS).json()["last"]

    assert last["endedAt"] is not None
    assert last["stoppedReason"] == "interrupted"


def test_a_pass_under_way_is_not_said_interrupted(v1_client: Callable[..., TestClient], test_config: Config) -> None:
    """Its request is still open."""
    client = v1_client(rights=CONTROL)
    uid = client.post(PASS).json()["runUid"]
    store = build_acquire_store(test_config.acquire)
    try:
        store.ratio.save_pass(uid, NOW, RatioPass(run_uid=uid, mode="on", by_hand=True, started_at=NOW).dump())
    finally:
        store.close()

    last = client.get(PASS).json()["last"]

    assert (last["endedAt"], last["stoppedReason"]) == (None, None)


def test_look_now_queues_one_pass(v1_client: Callable[..., TestClient]) -> None:
    """Two taps are one request."""
    client = v1_client(rights=CONTROL)

    first, second = client.post(PASS), client.post(PASS)

    assert (first.status_code, second.status_code) == (202, 202), first.text
    assert first.json()["runUid"] == second.json()["runUid"]
    assert client.get(PASS).json()["pendingCandidateId"] is None


@pytest.mark.parametrize(("mode", "on", "code"), [("off", ("v3x",), "ratio.off"), ("on", (), "ratio.no_tracker")])
def test_nothing_is_asked_while_off(v1_client: Callable[..., TestClient], code: str) -> None:
    """Off, or with no tracker on, « look now » is refused by code."""
    refused = v1_client(rights=CONTROL).post(PASS)

    assert (refused.status_code, refused.json()["code"]) == (409, code)


def test_a_candidate_the_last_pass_does_not_list_is_not_found(v1_client: Callable[..., TestClient]) -> None:
    """No pass, no candidate."""
    refused = v1_client(rights=CONTROL).post(TAKE)

    assert (refused.status_code, refused.json()["code"]) == (404, "ratio.candidate_not_found")


@pytest.mark.parametrize("path", [PASS, TAKE])
def test_a_reader_of_the_page_cannot_make_it_act(v1_client: Callable[..., TestClient], path: str) -> None:
    """Looking and taking ask ``trackers.control``."""
    assert v1_client(rights=VIEW).post(path).status_code == 403
