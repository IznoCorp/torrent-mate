"""The queue and journey routes (K4b P18): each operation's answer, its refusals and its right.

The services are the process's own (``build_app_services``) over the synthetic config, its ``library.db``
migrated (the acquisitions) and its ``app.db`` (the tunnels) on ``tmp_path``. A tunnel is stored as the
engine leaves it; no worker runs, so a request asked stays queued.
"""

from __future__ import annotations

import os
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Final

import pytest
from fastapi.testclient import TestClient

import personalscraper.indexer.migrations as _migrations_pkg
from personalscraper.acquire.domain import FollowedSeries, SeedObligation, WantedItem
from personalscraper.acquire.lost_files import BACK_MARK, BROKEN_MARK, DOUBTED_MARK
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.accounts.requirements import OPERATION_RIGHTS
from personalscraper.app.accounts.rights import WRITE_RIGHTS, Right, SignedIn
from personalscraper.app.services import AppServices
from personalscraper.app.supervisor.model import RunKind, RunOptions, RunRequest, RunTrigger, TunnelAction, TunnelJob
from personalscraper.app.supervisor.service import RunService
from personalscraper.app.tunnels.blocks import DETAIL_STEP_REASON, step_reason_json
from personalscraper.app.tunnels.facts import SharedTorrentClient
from personalscraper.app.tunnels.model import (
    AudioVerdict,
    BlockReason,
    ClosureReason,
    Rung,
    TracksRead,
    Tunnel,
    TunnelId,
    TunnelState,
)
from personalscraper.app.tunnels.plex import CAUSE_NOT_FOUND, DETAIL_CAUSE, DETAIL_HELD_KEY, DETAIL_RATING_KEY
from personalscraper.app.tunnels.real_audio import AudioAnswer, SearchAsked, answer_given, keep_search, search_owed
from personalscraper.app.tunnels.service import TunnelService
from personalscraper.app.tunnels.typed_year import typed_year, year_details
from personalscraper.conf.models.api_config import TrackerProviderConfig
from personalscraper.conf.models.config import Config
from personalscraper.core import ApiError
from personalscraper.core.identity import MediaRef
from personalscraper.indexer.db import apply_migrations
from personalscraper.lock import acquire_tunnel_lock, record_tunnel_wait, tunnel_locks_dir_for
from personalscraper.reports.reasons import ReasonParam, StepReason, StepReasonCode
from tests._aired import seed_aired, seed_status

_READER: Final = frozenset({Right.ACQUISITION_SEE_OTHERS})
_PILOT: Final = frozenset({Right.ACQUISITION_PILOT_ANY, Right.ACQUISITION_SEE_OTHERS})
_CONTROL: Final = frozenset({Right.PIPELINE_CONTROL, Right.ACQUISITION_SEE_OTHERS})
_HASH: Final = "d" * 40
_HELD: Final = "tmdb:603"
_POSTER: Final = "https://artworks.thetvdb.com/banners/the-rookie.jpg"


@pytest.fixture
def test_config(test_config: Config) -> Config:
    """The synthetic config, its ``library.db`` migrated (the acquisitions the queue reads).

    Args:
        test_config: The synthetic config.

    Returns:
        The same config.
    """
    library = test_config.indexer.db_path
    assert library is not None
    library.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(library))
    try:
        apply_migrations(conn, Path(_migrations_pkg.__file__).parent)
    finally:
        conn.close()
    return test_config


def _services(client: TestClient) -> AppServices:
    """The services behind a client.

    Args:
        client: The client.

    Returns:
        Its application's services.
    """
    return client.app.state.services  # type: ignore[attr-defined,no-any-return]


@pytest.fixture
def tunnels_on(test_config: Config) -> None:
    """Turn the tunnels on, as an environment whose journeys run has them; the shipped default is off.

    Args:
        test_config: The configuration the client is built on.
    """
    test_config.pipeline.tunnels.enabled = True


def _supervised(client: TestClient) -> None:
    """Hold the supervisor's lease, live.

    Args:
        client: The client.
    """
    _services(client).app_store.lease.claim(4242, "host-a", 10**10, 60.0, lambda _pid: True)


def _asked(client: TestClient, kind: RunKind, options: RunOptions | TunnelJob, *, running: bool) -> None:
    """Store a request asked before the relaunch.

    Args:
        client: The client.
        kind: Its kind.
        options: Its options.
        running: Whether it is admitted, by this live process.
    """
    now = time.time() - 5
    request = RunRequest.ask(kind, RunTrigger.SYSTEM, options, AccountId("account-admin"), now)
    runs = _services(client).app_store.runs
    runs.insert(request)
    if running:
        request.admit(os.getpid(), now)
        runs.save(request)


def _stored(client: TestClient, tunnel_id: str = "tunnel-1", **fields: Any) -> Tunnel:
    """Store a tunnel at its scrape, from a torrent: blocked on a step error unless moved after.

    Args:
        client: The client whose ``app.db`` holds it.
        tunnel_id: Its id.
        **fields: The tunnel's other fields (``wanted_id``, ``info_hash``…).

    Returns:
        The tunnel, saved.
    """
    values: dict[str, Any] = {"info_hash": _HASH, "release_name": "The.Matrix.1999.1080p", **fields}
    tunnel = Tunnel(id=TunnelId(tunnel_id), created_at=1000, updated_at=1000, **values)
    tunnel.advance(Rung.SCRAPE, 1100)
    tunnel.block(BlockReason.STEP_ERROR, {"error": "boom"}, 1200)
    _services(client).app_store.tunnels.save(tunnel)
    return tunnel


def _at_plex(client: TestClient, details: dict[str, Any]) -> Tunnel:
    """Store a filed tunnel blocked on its Plex match.

    Args:
        client: The client whose ``app.db`` holds it.
        details: The block's details.

    Returns:
        The tunnel, saved.
    """
    tunnel = Tunnel(id=TunnelId("tunnel-plex"), created_at=1000, updated_at=1000, info_hash=_HASH, media_key=_HELD)
    tunnel.advance(Rung.PLEX, 1100)
    tunnel.block(BlockReason.PLEX_MATCH, details, 1200)
    _services(client).app_store.tunnels.save(tunnel)
    return tunnel


def _moved(client: TestClient, tunnel: Tunnel, move: Callable[[Tunnel], None]) -> Tunnel:
    """Move a stored tunnel and save it again.

    Args:
        client: The client whose ``app.db`` holds it.
        tunnel: The tunnel.
        move: The move.

    Returns:
        The tunnel, saved.
    """
    move(tunnel)
    _services(client).app_store.tunnels.save(tunnel)
    return tunnel


def _problem(response: Any) -> tuple[int, str]:
    """A refusal's status and code.

    Args:
        response: The answer.

    Returns:
        ``(status, code)``.
    """
    return response.status_code, response.json()["code"]


class TestReadAcquisitionQueue:
    """``readAcquisitionQueue``: the four buckets, each card the contract's ``QueueCard``."""

    def test_an_open_tunnel_is_an_arrival_card_keyed_by_its_journey(self, v1_client: Callable[..., TestClient]) -> None:
        """A tunnel's card is in ``arrivals``, its ``journeyId`` the tunnel's id; K3's buckets stay empty."""
        client = v1_client(rights=_READER)
        _stored(client)

        response = client.get("/acquisition/to-handle")

        assert response.status_code == 200
        body = response.json()
        assert (body["takeable"], body["blocked"], body["inFlight"]) == ([], [], [])
        [card] = body["arrivals"]
        assert (card["journeyId"], card["title"]) == ("tunnel-1", "The.Matrix.1999.1080p")

    def test_a_tracker_that_does_not_answer_is_one_outage(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """Ruling A (2026-12-10): an enabled tracker whose last call went unanswered is ONE outage.

        It is dated from its first unanswered call; a tracker the config does not enable is none.
        """
        test_config.tracker.providers["c411"] = TrackerProviderConfig(enabled=True)
        test_config.tracker.providers["off"] = TrackerProviderConfig(enabled=False)
        with closing(build_acquire_store(test_config.acquire)) as store:
            store.tracker_health.record_failure("c411", 500, "timeout", answered=False)
            store.tracker_health.record_failure("off", 500, "timeout", answered=False)
        client = v1_client(rights=_READER)

        outages = client.get("/acquisition/to-handle").json()["outages"]

        assert outages == [{"tracker": "c411", "since": 500, "waiting": 0}]

    def test_a_torrent_whose_files_are_gone_is_one_lost_seed(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """A row the sweep broke for its lost files is served under ``trackers.view``, and to nobody else.

        No card for a row whose files are doubted and not yet judged, nor for one broken any other way.
        """
        with closing(build_acquire_store(test_config.acquire)) as store:
            lost, back, doubted, other = (
                store.seed.add(
                    SeedObligation(
                        info_hash=letter * 40,
                        source_tracker="c411",
                        min_seed_time_s=259_200,
                        min_ratio=1.0,
                        added_at=100,
                        dispatched_path="/library/Ronin (1998)/Ronin.mkv",
                    )
                )
                for letter in "Abcd"
            )
            for obligation_id in (lost, back, other):
                store.seed.mark_breached(obligation_id, 500)
            store.watch.set_marks(DOUBTED_MARK, {str(doubted): 400.0})
            store.watch.set_marks(BROKEN_MARK, {str(lost): 500.0, str(back): 500.0, str(other): 300.0})
            store.watch.set_marks(BACK_MARK, {str(back): 600.0})

        seen = v1_client(rights=_READER | {Right.TRACKERS_VIEW}).get("/acquisition/to-handle").json()["lostSeeds"]
        unseen = v1_client(role="household").get("/acquisition/to-handle").json()["lostSeeds"]

        card = {"tracker": "c411", "title": "Ronin", "since": 500}
        assert seen == [
            {**card, "infoHash": "a" * 40, "filesBack": False},
            {**card, "infoHash": "b" * 40, "filesBack": True},
        ]
        assert unseen == []

    def test_a_show_silent_for_two_years_is_proposed_until_it_is_kept(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """Served under ``acquisition.follow`` to who follows it; « Garder » takes it out of that account's queue."""
        client = v1_client()
        show = {"title": "Glass Harbour", "kind": "show", "provider": "tvdb", "providerId": 990072}
        assert client.post("/acquisition/followed", json=show).status_code in (200, 201)
        last = date.today() - timedelta(days=1000)
        with closing(build_acquire_store(test_config.acquire)) as store:
            [row] = store.follow.find_all_by_ref(MediaRef(tvdb_id=990072), kind="show")
            assert row.id is not None
            seed_status(store, row.id, "Continuing")
            seed_aired(store, row.id, [(1, 1, "One", last.isoformat())], now=int(time.time()))
        with closing(sqlite3.connect(str(test_config.acquire.db_path))) as conn, conn:
            conn.execute("UPDATE acquisition_requester SET since = since - ?", (1000 * 86_400,))

        def proposed(one: TestClient) -> list[dict[str, Any]]:
            served: list[dict[str, Any]] = one.get("/acquisition/to-handle").json()["longWaits"]
            return served

        card = {"key": "tvdb:990072", "title": "Glass Harbour", "year": None, "poster": None}
        assert proposed(client) == [{**card, "lastAired": last.isoformat()}]
        assert proposed(v1_client(rights=_READER)) == []
        assert client.post("/acquisition/followed/tvdb:990072/keep").json() == {"ok": True}
        assert proposed(client) == []

    def test_a_direct_add_names_no_acquisition_and_an_engine_grab_names_its_own(
        self, v1_client: Callable[..., TestClient]
    ) -> None:
        """``acquisitionId`` is null for a torrent added in the download client, the wanted row's for a grab.

        The review of torrent-mate#963 r3, finding 1: a direct add has no wanted row (row 100 links a grab).
        """
        client = v1_client(rights=_READER)
        _stored(client, "tunnel-direct")
        _stored(client, "tunnel-grab", info_hash="e" * 40, wanted_id=42)

        arrivals = client.get("/acquisition/to-handle").json()["arrivals"]

        by_journey = {card["journeyId"]: card for card in arrivals}
        assert by_journey["tunnel-direct"]["acquisitionId"] is None
        assert by_journey["tunnel-direct"]["requester"]["via"] == "qbittorrent"
        assert by_journey["tunnel-grab"]["acquisitionId"] == "42"

    def test_an_acquisition_s_card_carries_its_follow_s_poster(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """A season grabbed for a follow draws the follow's poster, never the monogram (row 396)."""
        client = v1_client(rights=_READER)
        store = build_acquire_store(test_config.acquire)
        try:
            followed = store.follow.add(
                FollowedSeries(media_ref=MediaRef(tvdb_id=350665), title="The Rookie", added_at=10)
            )
            store.follow.merge_metadata(followed, poster_url=_POSTER, overview=None, year=None)
            wanted = store.wanted.add(
                WantedItem(
                    media_ref=MediaRef(tvdb_id=350665),
                    kind="season",
                    status="grabbed",
                    enqueued_at=20,
                    followed_id=followed,
                    season=3,
                )
            )
        finally:
            store.close()
        _stored(client, wanted_id=wanted)

        [card] = client.get("/acquisition/to-handle").json()["arrivals"]

        assert (card["poster"], card.get("withoutPoster")) == (_POSTER, None)

    def test_a_closure_marked_seen_leaves_what_is_to_handle_and_says_who(
        self, v1_client: Callable[..., TestClient]
    ) -> None:
        """Once ``dismissClosure`` answered, ``closed`` alone carries the card, with who marked it and when."""
        client = v1_client(rights=_PILOT)
        tunnel = _stored(client)
        _moved(client, tunnel, lambda one: one.close(ClosureReason.TORRENT_REMOVED, None, 1300))
        assert [card["closure"]["reason"] for card in client.get("/acquisition/to-handle").json()["arrivals"]] == [
            "torrent_removed"
        ]

        assert client.post("/acquisition/journeys/tunnel-1/closure/seen").status_code == 200

        queue = client.get("/acquisition/to-handle").json()
        assert queue["arrivals"] == []
        [card] = queue["closed"]
        assert (card["journeyId"], card["closure"]["seenBy"]) == ("tunnel-1", {"id": "account-1", "name": "Account 1"})
        assert card["closure"]["seenAt"] >= card["closure"]["at"]

    def test_the_maquette_s_dial_is_ignored(self, v1_client: Callable[..., TestClient]) -> None:
        """``scenario`` is the maquette's data dial: v1 answers its one body of data whatever it says."""
        client = v1_client(rights=_READER)
        _stored(client)

        assert client.get("/acquisition/to-handle", params={"scenario": "loaded"}).json() == (
            client.get("/acquisition/to-handle").json()
        )


class TestReadJourney:
    """``readJourney``: the ladder the journey's card carries."""

    def test_answers_the_card_s_own_ladder(self, v1_client: Callable[..., TestClient]) -> None:
        """The journey asked by the key its card serves is that card's ``ladder``."""
        client = v1_client(rights=_READER)
        _stored(client)
        [card] = client.get("/acquisition/to-handle").json()["arrivals"]

        response = client.get(f"/acquisition/journeys/{card['journeyId']}")

        assert response.status_code == 200
        assert response.json() == card["ladder"]
        assert {"arrived", "identified"} <= {rung["rung"] for rung in response.json()}

    def test_an_unknown_journey_is_an_invalid_request(self, v1_client: Callable[..., TestClient]) -> None:
        """A key no tunnel has is 400 ``request.invalid`` naming ``journeyId``: the contract declares no 404."""
        response = v1_client(rights=_READER).get("/acquisition/journeys/nothing")

        assert _problem(response) == (400, "request.invalid")
        assert response.json()["params"]["fields"] == ["journeyId"]

    def test_a_journey_the_reader_may_not_see_answers_as_unknown(self, v1_client: Callable[..., TestClient]) -> None:
        """Without ``acquisition.see.others``, another account's journey is answered as no journey at all."""
        client = v1_client(rights=frozenset())
        _stored(client, wanted_id=7)

        assert _problem(client.get("/acquisition/journeys/tunnel-1")) == (400, "request.invalid")


class TestRequeueJourney:
    """``requeueJourney``: relaunch a tunnel from the rung it stopped on."""

    def test_a_blocked_journey_is_queued_and_a_second_ask_joins_it(self, v1_client: Callable[..., TestClient]) -> None:
        """202 ``{queued, runUid}``; asked again while queued, the same request answers (a join)."""
        client = v1_client(rights=_PILOT)
        _stored(client)

        first = client.post("/acquisition/journeys/tunnel-1/requeue")
        second = client.post("/acquisition/journeys/tunnel-1/requeue")

        assert first.status_code == 202
        assert isinstance(first.json()["runUid"], str)
        assert second.status_code == 202
        assert second.json() == first.json()
        stored = _services(client).app_store.tunnels.get(TunnelId("tunnel-1"))
        assert stored is not None
        assert stored.state is TunnelState.QUEUED


@pytest.mark.parametrize("verb", ["requeue", "rescrape"])
class TestRelaunchRefusals:
    """``requeueJourney`` and ``rescrapeJourney`` alike: each is its own service method, gated on its own."""

    def test_an_ended_journey_is_refused(self, v1_client: Callable[..., TestClient], verb: str) -> None:
        """A closed tunnel moves no more: 409 ``journey.ended``, and no request is asked."""
        client = v1_client(rights=_PILOT)
        tunnel = _stored(client)
        _moved(client, tunnel, lambda one: one.close(ClosureReason.FILES_ABSENT, None, 1300))

        assert _problem(client.post(f"/acquisition/journeys/tunnel-1/{verb}")) == (409, "journey.ended")
        assert _services(client).app_store.runs.open_for_tunnel(TunnelId("tunnel-1")) == ()

    def test_an_unknown_journey_is_an_invalid_request(self, v1_client: Callable[..., TestClient], verb: str) -> None:
        """A key no tunnel has is 400 ``request.invalid`` naming ``journeyId``, as the maquette answers."""
        response = v1_client(rights=_PILOT).post(f"/acquisition/journeys/nothing/{verb}")

        assert _problem(response) == (400, "request.invalid")
        assert response.json()["params"]["fields"] == ["journeyId"]

    def test_a_journey_not_its_own_is_refused_without_pilot_any(
        self, v1_client: Callable[..., TestClient], verb: str
    ) -> None:
        """``acquisition.pilot.own`` acts on the actor's own tunnels only: 403 ``right.missing``, nothing asked."""
        client = v1_client(rights=frozenset({Right.ACQUISITION_PILOT_OWN, Right.ACQUISITION_SEE_OTHERS}))
        _stored(client)

        assert _problem(client.post(f"/acquisition/journeys/tunnel-1/{verb}")) == (403, "right.missing")
        assert _services(client).app_store.runs.open_for_tunnel(TunnelId("tunnel-1")) == ()

    def test_an_unknown_journey_tells_pilot_own_nothing(self, v1_client: Callable[..., TestClient], verb: str) -> None:
        """Under ``acquisition.pilot.own`` an unknown key is refused as one not its own: 403, never 400."""
        client = v1_client(rights=frozenset({Right.ACQUISITION_PILOT_OWN, Right.ACQUISITION_SEE_OTHERS}))

        assert _problem(client.post(f"/acquisition/journeys/nothing/{verb}")) == (403, "right.missing")

    def test_no_pilot_right_is_refused_at_the_perimeter(self, v1_client: Callable[..., TestClient], verb: str) -> None:
        """Without either pilot right the perimeter refuses before anything is read."""
        client = v1_client(rights=_READER)
        _stored(client)

        assert _problem(client.post(f"/acquisition/journeys/tunnel-1/{verb}")) == (403, "right.missing")


@pytest.mark.usefixtures("tunnels_on")
@pytest.mark.parametrize("verb", ["requeue", "rescrape"])
class TestRelaunchWaits:
    """``queued`` says something keeps the relaunch from starting, not that every ask goes through the queue."""

    def test_alone_under_a_supervisor_it_does_not_wait(self, v1_client: Callable[..., TestClient], verb: str) -> None:
        """Nothing else runs: said « en file, pipeline en cours », the page named a run there was not."""
        client = v1_client(rights=_PILOT)
        _stored(client)
        _supervised(client)

        assert client.post(f"/acquisition/journeys/tunnel-1/{verb}").json()["queued"] is False

    @pytest.mark.parametrize(
        "held_by", ["no-supervisor", "tunnels-off", "pause", "pipeline-run", "pipeline-asked", "tunnels", "folder"]
    )
    def test_what_the_admission_waits_for_is_waited_for(
        self, v1_client: Callable[..., TestClient], test_config: Config, verb: str, held_by: str
    ) -> None:
        """Each thing that keeps the tunnel lane from starting it makes the answer « queued »."""
        if held_by == "tunnels-off":
            test_config.pipeline.tunnels.enabled = False
        client = v1_client(rights=_PILOT)
        _stored(client)
        if held_by != "no-supervisor":
            _supervised(client)
        data_dir = test_config.paths.data_dir
        if held_by == "pause":
            (data_dir / "pipeline.pause").touch()
        elif held_by == "pipeline-run":
            _asked(client, RunKind.PIPELINE, RunOptions(), running=True)
        elif held_by == "pipeline-asked":
            _asked(client, RunKind.PIPELINE, RunOptions(), running=False)
        elif held_by == "tunnels":
            for number in range(test_config.pipeline.tunnels.max_parallel):
                _asked(client, RunKind.TUNNEL, TunnelJob(TunnelAction.START, f"other-{number}"), running=number == 0)
        elif held_by == "folder":
            folder = test_config.paths.staging_dir / "Held"
            locks = tunnel_locks_dir_for(data_dir)
            assert acquire_tunnel_lock(folder, lambda: False, locks)
            record_tunnel_wait("tunnel-1", folder, locks)

        assert client.post(f"/acquisition/journeys/tunnel-1/{verb}").json()["queued"] is True

    def test_a_request_the_admission_passes_over_is_not_before_it(
        self, v1_client: Callable[..., TestClient], verb: str
    ) -> None:
        """Another journey runs and has its re-scrape queued: that one waits for its own run, this one starts."""
        client = v1_client(rights=_PILOT)
        _stored(client)
        _supervised(client)
        _asked(client, RunKind.TUNNEL, TunnelJob(TunnelAction.START, "other"), running=True)
        _asked(client, RunKind.TUNNEL, TunnelJob(TunnelAction.RESCRAPE, "other"), running=False)

        assert client.post(f"/acquisition/journeys/tunnel-1/{verb}").json()["queued"] is False

    def test_a_tunnel_beside_it_leaves_it_room(
        self, v1_client: Callable[..., TestClient], test_config: Config, verb: str
    ) -> None:
        """Two tunnels run at once: one running keeps this one from nothing."""
        client = v1_client(rights=_PILOT)
        _stored(client)
        _supervised(client)
        assert test_config.pipeline.tunnels.max_parallel == 2
        _asked(client, RunKind.TUNNEL, TunnelJob(TunnelAction.START, "other"), running=True)

        assert client.post(f"/acquisition/journeys/tunnel-1/{verb}").json()["queued"] is False


def _awaiting_year(client: TestClient, missing: str | None = "year") -> Tunnel:
    """Store a tunnel its verification refused.

    Args:
        client: The client whose ``app.db`` holds it.
        missing: What the refusal says is missing; ``None`` for another cause.

    Returns:
        The tunnel, saved.
    """
    facts: dict[str, Any] = {"name": "A Quiet Quarry", "checks": ["nfo_valid"]}
    reason = StepReason(StepReasonCode.VERIFY_BLOCKED, facts if missing is None else {**facts, "missing": missing})
    tunnel = Tunnel(id=TunnelId("tunnel-1"), created_at=1000, updated_at=1000, info_hash=_HASH)
    tunnel.advance(Rung.VERIFY, 1100)
    tunnel.block(BlockReason.STEP_ERROR, {DETAIL_STEP_REASON: step_reason_json(reason)}, 1200)
    _services(client).app_store.tunnels.save(tunnel)
    return tunnel


def _awaiting_audio(
    client: TestClient,
    *,
    closed: bool = False,
    code: StepReasonCode | None = None,
    bare: bool = False,
    **more: ReasonParam,
) -> None:
    """Store a tunnel whose files hold none of the audio asked.

    Args:
        client: The client whose ``app.db`` holds it.
        closed: Its request is closed: no other release can be looked for.
        code: Another reason it stopped for, if any.
        bare: Its question says nothing but what is given.
        **more: What its question says besides.
    """
    said = {} if bare else {"name": "A Quiet Quarry", "release": "r", "accepted": ["VF"], "found": ["en"]}
    facts: dict[str, Any] = {**said, **more}
    reason = StepReason(code or StepReasonCode.VERIFY_AUDIO_MISSING, facts | ({"request": "closed"} if closed else {}))
    tunnel = Tunnel(id=TunnelId("tunnel-1"), created_at=1000, updated_at=1000, info_hash=_HASH)
    tunnel.tracks_read = TracksRead(
        audio=AudioVerdict.ABSENT,
        accepted=("VF",),
        found=("en",),
        episodes=(),
        announced_resolution="1080p",
        real_resolution="720p",
    )
    tunnel.advance(Rung.VERIFY, 1100)
    tunnel.block(BlockReason.STEP_ERROR, {DETAIL_STEP_REASON: step_reason_json(reason)}, 1200)
    _services(client).app_store.tunnels.save(tunnel)


class TestAnswerJourneyAudio:
    """``answerJourneyAudio``: keep a medium without the audio asked, or look for another release."""

    _ADDRESS = "/acquisition/journeys/tunnel-1/audio"

    @pytest.mark.usefixtures("tunnels_on")
    @pytest.mark.parametrize("answer", [AudioAnswer.KEEP, AudioAnswer.REPLACE])
    def test_the_answer_is_kept_and_the_journey_goes_on(
        self, v1_client: Callable[..., TestClient], answer: AudioAnswer
    ) -> None:
        """202; the answer stands in the block it lifted, and a second one finds nothing to answer."""
        client = v1_client(rights=_PILOT)
        _supervised(client)
        _awaiting_audio(client)

        response = client.post(self._ADDRESS, json={"answer": answer.value})

        assert (response.status_code, response.json()["queued"]) == (202, False)
        stored = _services(client).app_store.tunnels.get(TunnelId("tunnel-1"))
        assert stored is not None
        assert (stored.state, answer_given(stored, StepReasonCode.VERIFY_AUDIO_MISSING)) == (TunnelState.QUEUED, answer)
        assert _problem(client.post(self._ADDRESS, json={"answer": "keep"})) == (409, "journey.audio_not_awaited")

    def test_a_journey_that_asks_nothing_is_refused(self, v1_client: Callable[..., TestClient]) -> None:
        """Another cause blocks it: 409, and it stays blocked."""
        client = v1_client(rights=_PILOT)
        _awaiting_audio(client, code=StepReasonCode.VERIFY_BLOCKED)

        assert _problem(client.post(self._ADDRESS, json={"answer": "keep"})) == (409, "journey.audio_not_awaited")
        assert _services(client).app_store.runs.open_for_tunnel(TunnelId("tunnel-1")) == ()

    def test_the_others_are_filed_only_where_the_question_counts_some(
        self, v1_client: Callable[..., TestClient]
    ) -> None:
        """A question of audio names none: 409."""
        client = v1_client(rights=_PILOT)
        _awaiting_audio(client, closed=True)

        assert _problem(client.post(self._ADDRESS, json={"answer": "leave"})) == (409, "journey.audio_not_awaited")

    @pytest.mark.usefixtures("tunnels_on")
    def test_the_others_of_a_pack_are_filed_when_asked(self, v1_client: Callable[..., TestClient]) -> None:
        """Some are whole and no other release can be looked for: 202, the answer kept."""
        client = v1_client(rights=_PILOT)
        _supervised(client)
        _awaiting_audio(client, closed=True, code=StepReasonCode.VERIFY_VIDEO_BROKEN, others=2)

        assert client.post(self._ADDRESS, json={"answer": "leave"}).status_code == 202
        stored = _services(client).app_store.tunnels.get(TunnelId("tunnel-1"))
        assert stored is not None
        assert answer_given(stored, StepReasonCode.VERIFY_VIDEO_BROKEN) is AudioAnswer.LEAVE

    def test_a_broken_video_the_library_holds_is_never_kept(self, v1_client: Callable[..., TestClient]) -> None:
        """The filing would refuse it: 409, and the other answers are taken."""
        client = v1_client(rights=_PILOT)
        _awaiting_audio(client, code=StepReasonCode.VERIFY_VIDEO_BROKEN, held="library")

        assert _problem(client.post(self._ADDRESS, json={"answer": "keep"})) == (409, "journey.audio_not_awaited")
        assert client.post(self._ADDRESS, json={"answer": "replace"}).status_code == 202

    @pytest.mark.parametrize(
        ("facts", "taken"),
        [
            ({"cause": "short", "release": "r"}, {"replace"}),
            ({"cause": "short"}, set()),
            ({"cause": "part"}, set()),
        ],
        ids=["another-can-be-looked-for", "none-can", "one-disc-of-two"],
    )
    @pytest.mark.parametrize("answer", ["keep", "leave", "replace"])
    def test_a_film_too_short_takes_the_one_answer_its_reason_offers(
        self, v1_client: Callable[..., TestClient], facts: dict[str, str], taken: set[str], answer: str
    ) -> None:
        """« Look for another », once, and only where the reason names the release: 409 else, a second tap included."""
        client = v1_client(rights=_PILOT)
        _awaiting_audio(client, code=StepReasonCode.SCRAPE_PIECE_HELD, bare=True, name="Glass Harbour", **facts)

        first = client.post(self._ADDRESS, json={"answer": answer})

        assert first.status_code == (202 if answer in taken else 409)
        assert _problem(client.post(self._ADDRESS, json={"answer": answer})) == (409, "journey.audio_not_awaited")

    def test_no_other_release_is_asked_for_a_closed_request(self, v1_client: Callable[..., TestClient]) -> None:
        """Nothing would be searched: 409; the file can still be kept."""
        client = v1_client(rights=_PILOT)
        _awaiting_audio(client, closed=True)

        assert _problem(client.post(self._ADDRESS, json={"answer": "replace"})) == (409, "journey.audio_not_awaited")
        assert client.post(self._ADDRESS, json={"answer": "keep"}).status_code == 202

    @pytest.mark.usefixtures("tunnels_on")
    @pytest.mark.parametrize("ended", [False, True])
    @pytest.mark.parametrize("asked", [SearchAsked("run-9", None), SearchAsked(None, "follow.paused")])
    def test_the_journey_serves_the_search_its_answer_asked(
        self, v1_client: Callable[..., TestClient], asked: SearchAsked, ended: bool
    ) -> None:
        """Its run, or why none started, beside the block answered: read from the journey, over or not."""
        client = v1_client(rights=_PILOT)
        _supervised(client)
        _awaiting_audio(client)
        assert client.post(self._ADDRESS, json={"answer": "replace"}).status_code == 202
        tunnels = _services(client).app_store.tunnels
        tunnel = tunnels.get(TunnelId("tunnel-1"))
        assert tunnel is not None and search_owed(tunnel) == "account-1"

        def served() -> list[object]:
            """The searches the journey's rungs serve.

            Returns:
                Them.
            """
            rungs = client.get("/acquisition/journeys/tunnel-1").json()
            return [block["search"] for rung in rungs for block in rung.get("blocks", []) if "search" in block]

        assert served() == []
        keep_search(tunnel, asked)
        if ended:
            tunnel.done(1300)
        tunnels.save(tunnel)

        assert served() == [{"runUid": asked.run_uid, "refused": asked.refused}]

    def test_an_answer_that_is_none_is_refused(self, v1_client: Callable[..., TestClient]) -> None:
        """400: nothing is guessed."""
        client = v1_client(rights=_PILOT)
        _awaiting_audio(client)

        assert client.post(self._ADDRESS, json={"answer": "maybe"}).status_code == 400

    def test_the_card_serves_the_question_and_what_the_files_hold(self, v1_client: Callable[..., TestClient]) -> None:
        """The reason with its facts, and the tracks read; a journey with nothing to say serves none."""
        client = v1_client(rights=_PILOT)
        _awaiting_audio(client)

        [card] = client.get("/acquisition/to-handle").json()["arrivals"]

        assert card["failedReason"]["code"] == "step.verify.audio_missing"
        assert card["failedReason"]["params"]["found"] == ["en"]
        assert card["tracksRead"] == {
            "audio": "absent",
            "accepted": ["VF"],
            "found": ["en"],
            "episodes": [],
            "announcedResolution": "1080p",
            "realResolution": "720p",
        }
        _awaiting_year(client)
        [card] = client.get("/acquisition/to-handle").json()["arrivals"]
        assert "tracksRead" not in card


class TestSetJourneyYear:
    """``setJourneyYear``: date a film no source dates, and send it on."""

    _ADDRESS = "/acquisition/journeys/tunnel-1/year"

    @pytest.mark.usefixtures("tunnels_on")
    def test_the_year_typed_is_kept_and_the_journey_goes_on(self, v1_client: Callable[..., TestClient]) -> None:
        """202, nothing in its way; the year stands in the block it lifted, where the verification reads it."""
        client = v1_client(rights=_PILOT)
        _supervised(client)
        _awaiting_year(client)

        response = client.post(self._ADDRESS, json={"year": 2019})

        assert response.status_code == 202
        assert response.json()["queued"] is False
        stored = _services(client).app_store.tunnels.get(TunnelId("tunnel-1"))
        assert stored is not None
        assert (stored.state, typed_year(stored)) == (TunnelState.QUEUED, 2019)

    def test_the_year_typed_sends_on_every_release_the_card_says(self, v1_client: Callable[..., TestClient]) -> None:
        """Two releases of the film stopped alike on one folder: one card asked for both, one year answers both."""
        client = v1_client(rights=_PILOT)
        tunnels = _services(client).app_store.tunnels
        asked = _awaiting_year(client)
        for tunnel_id, info_hash in (("tunnel-1", _HASH), ("tunnel-2", "b" * 40)):
            tunnel = replace(asked, id=TunnelId(tunnel_id), info_hash=info_hash)
            tunnel.staging_path = "/staging/001-MOVIES/A Quiet Quarry"
            tunnels.save(tunnel)

        assert client.post(self._ADDRESS, json={"year": 2019}).status_code == 202

        both = [tunnels.get(TunnelId(one)) for one in ("tunnel-1", "tunnel-2")]
        assert [(one.state, typed_year(one)) for one in both if one is not None] == [(TunnelState.QUEUED, 2019)] * 2

    @pytest.mark.parametrize("year", [1887, 0, -2019, 99999, "next"])
    def test_a_year_no_film_can_have_is_refused(self, v1_client: Callable[..., TestClient], year: int | str) -> None:
        """Before 1888 or after next year: 400 naming ``year``, the journey still blocked."""
        client = v1_client(rights=_PILOT)
        _awaiting_year(client)
        asked = time.gmtime().tm_year + 2 if year == "next" else year

        response = client.post(self._ADDRESS, json={"year": asked})

        assert _problem(response) == (400, "request.invalid")
        assert response.json()["params"]["fields"] == ["year"]
        assert _services(client).app_store.runs.open_for_tunnel(TunnelId("tunnel-1")) == ()

    @pytest.mark.parametrize("next_year", [False, True])
    def test_the_first_and_the_last_year_are_taken(self, v1_client: Callable[..., TestClient], next_year: bool) -> None:
        """1888, the first film, and next year, one announced."""
        client = v1_client(rights=_PILOT)
        _awaiting_year(client)

        year = time.gmtime().tm_year + 1 if next_year else 1888

        assert client.post(self._ADDRESS, json={"year": year}).status_code == 202

    def test_a_journey_that_waits_on_no_year_is_refused(self, v1_client: Callable[..., TestClient]) -> None:
        """Another cause, or the year sent twice: 409, never a year dropped in silence."""
        client = v1_client(rights=_PILOT)
        _awaiting_year(client, missing=None)
        assert _problem(client.post(self._ADDRESS, json={"year": 2019})) == (409, "journey.year_not_awaited")

        _awaiting_year(client)
        assert client.post(self._ADDRESS, json={"year": 2019}).status_code == 202
        assert _problem(client.post(self._ADDRESS, json={"year": 2020})) == (409, "journey.year_not_awaited")

    def _dated_wrong(self, client: TestClient, folder: Path, *names: str) -> list[Tunnel]:
        """Store releases of one film dated 2091 by hand, then stopped by their dispatch.

        Args:
            client: The client whose ``app.db`` holds them.
            folder: Their folder, whose sheet says that year.
            *names: Their ids.

        Returns:
            Them, saved.
        """
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "A Quiet Quarry.nfo").write_text("<movie><title>A Quiet Quarry</title><year>2091</year></movie>")
        tunnels, asked = [], _awaiting_year(client)
        for name, info_hash in zip(names, (_HASH, "b" * 40), strict=False):
            tunnel = replace(
                asked, id=TunnelId(name), info_hash=info_hash, staging_path=str(folder), rungs=[], blocks=[]
            )
            tunnel.block_details = {**tunnel.block_details, **year_details(tunnel, 2091)}
            tunnel.resume(1300)
            tunnel.advance(Rung.DISPATCH, 1400)
            tunnel.block(BlockReason.STEP_ERROR, {"error": "refused"}, 1500)
            _services(client).app_store.tunnels.save(tunnel)
            tunnels.append(tunnel)
        return tunnels

    def test_a_wrong_year_is_corrected_on_every_release_of_the_folder(
        self, v1_client: Callable[..., TestClient], tmp_path: Path
    ) -> None:
        """202: each goes back to its verification with the right year, once."""
        client = v1_client(rights=_PILOT)
        self._dated_wrong(client, tmp_path / "A Quiet Quarry (2091)", "tunnel-1", "tunnel-2")

        assert client.post(self._ADDRESS, json={"year": 2019}).status_code == 202

        store = _services(client).app_store
        for name in ("tunnel-1", "tunnel-2"):
            stored = store.tunnels.get(TunnelId(name))
            assert stored is not None
            assert (stored.state, stored.rung, typed_year(stored)) == (TunnelState.QUEUED, Rung.VERIFY, 2019)
            assert len(store.runs.open_for_tunnel(TunnelId(name))) == 1

    @pytest.mark.parametrize("cause", ["a-worker-on-another-release", "a-source-s-year"])
    def test_a_year_that_cannot_be_corrected_now_is_refused_and_nothing_moves(
        self, v1_client: Callable[..., TestClient], tmp_path: Path, cause: str
    ) -> None:
        """409: half a folder corrected, or a provider's year overwritten, would be worse than none."""
        client = v1_client(rights=_PILOT)
        folder = tmp_path / "A Quiet Quarry (2091)"
        _first, second = self._dated_wrong(client, folder, "tunnel-1", "tunnel-2")
        if cause == "a-source-s-year":
            (folder / "A Quiet Quarry.nfo").write_text("<movie><title>A Quiet Quarry</title><year>2001</year></movie>")
        else:
            second.resume(1600)
            _moved(client, second, lambda one: one.advance(Rung.DISPATCH, 1700))

        assert _problem(client.post(self._ADDRESS, json={"year": 2019})) == (409, "journey.year_not_awaited")

        stored = _services(client).app_store.tunnels.get(TunnelId("tunnel-1"))
        assert stored is not None and (stored.rung, typed_year(stored)) == (Rung.DISPATCH, 2091)

    def test_the_card_serves_the_year_that_can_be_corrected(
        self, v1_client: Callable[..., TestClient], tmp_path: Path
    ) -> None:
        """``typedYear``, and nothing for a film no year was typed for."""
        client = v1_client(rights=_PILOT)
        self._dated_wrong(client, tmp_path / "A Quiet Quarry (2091)", "tunnel-1")

        [card] = client.get("/acquisition/to-handle").json()["arrivals"]
        assert card["typedYear"] == 2091

        _awaiting_year(client)
        [card] = client.get("/acquisition/to-handle").json()["arrivals"]
        assert "typedYear" not in card

    def test_an_ended_journey_is_refused(self, v1_client: Callable[..., TestClient]) -> None:
        """A closed tunnel moves no more: 409 ``journey.ended``."""
        client = v1_client(rights=_PILOT)
        _moved(client, _awaiting_year(client), lambda one: one.close(ClosureReason.FILES_ABSENT, None, 1300))

        assert _problem(client.post(self._ADDRESS, json={"year": 2019})) == (409, "journey.ended")

    def test_a_journey_not_its_own_is_refused_without_pilot_any(self, v1_client: Callable[..., TestClient]) -> None:
        """``acquisition.pilot.own`` acts on the actor's own tunnels only: 403, nothing asked."""
        client = v1_client(rights=frozenset({Right.ACQUISITION_PILOT_OWN, Right.ACQUISITION_SEE_OTHERS}))
        _awaiting_year(client)

        assert _problem(client.post(self._ADDRESS, json={"year": 2019})) == (403, "right.missing")


class TestRescrapeJourney:
    """``rescrapeJourney``: relaunch a tunnel back from its scrape."""

    def test_a_blocked_journey_is_queued_as_a_rescrape(self, v1_client: Callable[..., TestClient]) -> None:
        """202, queued; the request asks a rescrape of that tunnel."""
        client = v1_client(rights=_PILOT)
        _stored(client)

        response = client.post("/acquisition/journeys/tunnel-1/rescrape")

        assert response.status_code == 202
        [request] = _services(client).app_store.runs.open_for_tunnel(TunnelId("tunnel-1"))
        assert request.uid == response.json()["runUid"]

    def test_a_requeue_then_a_rescrape_is_one_request(self, v1_client: Callable[..., TestClient]) -> None:
        """A rescrape over a queued resume takes its place: the same ``runUid``, never a second request."""
        client = v1_client(rights=_PILOT)
        _stored(client)

        requeued = client.post("/acquisition/journeys/tunnel-1/requeue").json()
        rescraped = client.post("/acquisition/journeys/tunnel-1/rescrape").json()

        assert rescraped["runUid"] == requeued["runUid"]
        assert len(_services(client).app_store.runs.open_for_tunnel(TunnelId("tunnel-1"))) == 1

    def test_a_filed_journey_is_refused(self, v1_client: Callable[..., TestClient]) -> None:
        """A filed medium left the staging: 409 ``journey.filed``."""
        client = v1_client(rights=_PILOT)
        _at_plex(client, {DETAIL_HELD_KEY: _HELD, DETAIL_RATING_KEY: "77"})
        tunnel = _services(client).app_store.tunnels.get(TunnelId("tunnel-plex"))
        assert tunnel is not None and tunnel.filed

        assert _problem(client.post("/acquisition/journeys/tunnel-plex/rescrape")) == (409, "journey.filed")


class TestResolvePlexMatch:
    """``resolvePlexMatch``: confirm or correct the match a filed tunnel waits on."""

    def test_a_confirmation_ends_the_journey(self, v1_client: Callable[..., TestClient]) -> None:
        """200 ``{ok, outcome: confirm}``; the tunnel is done."""
        client = v1_client(rights=_CONTROL)
        _at_plex(client, {DETAIL_HELD_KEY: _HELD, DETAIL_RATING_KEY: "77"})

        response = client.post("/acquisition/journeys/tunnel-plex/plex-match", json={"outcome": "confirm"})

        assert response.status_code == 200
        assert response.json() == {"ok": True, "outcome": "confirm"}
        stored = _services(client).app_store.tunnels.get(TunnelId("tunnel-plex"))
        assert stored is not None
        assert stored.state is TunnelState.DONE

    def test_a_confirmation_of_nothing_found_is_refused(self, v1_client: Callable[..., TestClient]) -> None:
        """Plex showed no item: nothing to confirm, 409 ``journey.nothing_to_confirm`` — no correction's code."""
        client = v1_client(rights=_CONTROL)
        _at_plex(client, {DETAIL_HELD_KEY: _HELD, DETAIL_CAUSE: CAUSE_NOT_FOUND})

        response = client.post("/acquisition/journeys/tunnel-plex/plex-match", json={"outcome": "confirm"})

        assert _problem(response) == (409, "journey.nothing_to_confirm")

    def test_a_correction_tries_each_id_until_the_held_one(self, v1_client: Callable[..., TestClient]) -> None:
        """Ids not held are passed over; the held one reaches Plex, which this process has none of.

        So the answer is ``plex_unreachable``, not ``identity_not_held``: the held ``tmdb`` id was found
        after the ``tvdb`` one was refused.
        """
        client = v1_client(rights=_CONTROL)
        _at_plex(client, {DETAIL_HELD_KEY: _HELD, DETAIL_RATING_KEY: "77"})
        identity = {"title": "The Matrix", "ids": {"tvdb": 1, "tmdb": 603}}

        response = client.post(
            "/acquisition/journeys/tunnel-plex/plex-match", json={"outcome": "correct", "identity": identity}
        )

        assert _problem(response) == (409, "plex_correction.plex_unreachable")

    def test_a_malformed_id_is_passed_over_for_the_held_one(self, v1_client: Callable[..., TestClient]) -> None:
        """An id its provider cannot hold is skipped, as an id not held is: the held ``tmdb`` one reaches Plex."""
        client = v1_client(rights=_CONTROL)
        _at_plex(client, {DETAIL_HELD_KEY: _HELD, DETAIL_RATING_KEY: "77"})
        identity = {"title": "The Matrix", "ids": {"tvdb": "abc", "tmdb": 603}}

        response = client.post(
            "/acquisition/journeys/tunnel-plex/plex-match", json={"outcome": "correct", "identity": identity}
        )

        assert _problem(response) == (409, "plex_correction.plex_unreachable")

    def test_an_identity_of_malformed_ids_only_is_an_invalid_identity(
        self, v1_client: Callable[..., TestClient]
    ) -> None:
        """No id parses: 400 ``request.invalid`` naming ``identity``, the field the body carries."""
        client = v1_client(rights=_CONTROL)
        _at_plex(client, {DETAIL_HELD_KEY: _HELD, DETAIL_RATING_KEY: "77"})
        identity = {"title": "The Matrix", "ids": {"tvdb": "abc", "imdb": "603"}}

        response = client.post(
            "/acquisition/journeys/tunnel-plex/plex-match", json={"outcome": "correct", "identity": identity}
        )

        assert _problem(response) == (400, "request.invalid")
        assert response.json()["params"]["fields"] == ["identity"]

    def test_a_correction_to_another_identity_is_refused(self, v1_client: Callable[..., TestClient]) -> None:
        """No id of the identity sent is the one held: 409 ``plex_correction.identity_not_held``."""
        client = v1_client(rights=_CONTROL)
        _at_plex(client, {DETAIL_HELD_KEY: _HELD, DETAIL_RATING_KEY: "77"})
        identity = {"title": "Other", "ids": {"tvdb": 1, "tmdb": 2}}

        response = client.post(
            "/acquisition/journeys/tunnel-plex/plex-match", json={"outcome": "correct", "identity": identity}
        )

        assert _problem(response) == (409, "plex_correction.identity_not_held")

    @pytest.mark.parametrize("identity", [None, {"title": "The Matrix", "ids": None}])
    def test_a_correction_with_no_identity_is_an_invalid_request(
        self, v1_client: Callable[..., TestClient], identity: dict[str, Any] | None
    ) -> None:
        """A correction carries the identity held, by its ids: 400 ``request.invalid`` naming ``identity``."""
        client = v1_client(rights=_CONTROL)
        _at_plex(client, {DETAIL_HELD_KEY: _HELD, DETAIL_RATING_KEY: "77"})
        body: dict[str, Any] = (
            {"outcome": "correct"} if identity is None else {"outcome": "correct", "identity": identity}
        )

        response = client.post("/acquisition/journeys/tunnel-plex/plex-match", json=body)

        assert _problem(response) == (400, "request.invalid")
        assert response.json()["params"]["fields"] == ["identity"]

    def test_a_journey_not_at_its_plex_match_is_refused(self, v1_client: Callable[..., TestClient]) -> None:
        """A tunnel blocked elsewhere waits on no match: 409 ``journey.not_at_plex``."""
        client = v1_client(rights=_CONTROL)
        _stored(client)

        response = client.post("/acquisition/journeys/tunnel-1/plex-match", json={"outcome": "confirm"})

        assert _problem(response) == (409, "journey.not_at_plex")

    def test_an_ended_journey_is_refused(self, v1_client: Callable[..., TestClient]) -> None:
        """A closed tunnel answers no match: 409 ``journey.ended``."""
        client = v1_client(rights=_CONTROL)
        tunnel = _at_plex(client, {DETAIL_HELD_KEY: _HELD, DETAIL_RATING_KEY: "77"})
        _moved(client, tunnel, lambda one: one.close(ClosureReason.FILES_ABSENT, None, 1300))

        response = client.post("/acquisition/journeys/tunnel-plex/plex-match", json={"outcome": "confirm"})

        assert _problem(response) == (409, "journey.ended")

    def test_an_unknown_journey_is_an_invalid_request(self, v1_client: Callable[..., TestClient]) -> None:
        """A key no tunnel has: 400 ``request.invalid`` naming ``journeyId``."""
        response = v1_client(rights=_CONTROL).post(
            "/acquisition/journeys/nothing/plex-match", json={"outcome": "confirm"}
        )

        assert _problem(response) == (400, "request.invalid")
        assert response.json()["params"]["fields"] == ["journeyId"]

    def test_it_asks_pipeline_control(self, v1_client: Callable[..., TestClient]) -> None:
        """Without ``pipeline.control``: 403 ``right.missing``."""
        client = v1_client(rights=_PILOT)
        _at_plex(client, {DETAIL_HELD_KEY: _HELD, DETAIL_RATING_KEY: "77"})

        response = client.post("/acquisition/journeys/tunnel-plex/plex-match", json={"outcome": "confirm"})

        assert _problem(response) == (403, "right.missing")


class TestAbandonJourney:
    """``abandonJourney``: end a journey whose medium is filed; nothing on disk moves."""

    def test_a_filed_journey_ends(self, v1_client: Callable[..., TestClient]) -> None:
        """200 ``{ok: true}``; the tunnel is done, its card off « À traiter »."""
        client = v1_client(rights=_CONTROL)
        _at_plex(client, {DETAIL_HELD_KEY: _HELD, DETAIL_CAUSE: CAUSE_NOT_FOUND})

        response = client.post("/acquisition/journeys/tunnel-plex/abandon")

        assert (response.status_code, response.json()) == (200, {"ok": True})
        stored = _services(client).app_store.tunnels.get(TunnelId("tunnel-plex"))
        assert stored is not None
        assert stored.state is TunnelState.DONE

    def test_a_journey_not_filed_is_refused(self, v1_client: Callable[..., TestClient]) -> None:
        """A medium still in the staging is abandoned by its folder: 409 ``journey.not_filed``, nothing moves."""
        client = v1_client(rights=_CONTROL)
        _stored(client)

        response = client.post("/acquisition/journeys/tunnel-1/abandon")

        assert _problem(response) == (409, "journey.not_filed")
        stored = _services(client).app_store.tunnels.get(TunnelId("tunnel-1"))
        assert stored is not None
        assert stored.state is TunnelState.BLOCKED

    def test_journeys_whose_folder_is_not_found_end_together(self, v1_client: Callable[..., TestClient]) -> None:
        """The only way out of a folder truly gone: 200; the one beside it that lost it too ends, a third does not."""
        client = v1_client(rights=_CONTROL)
        store = _services(client).app_store.tunnels
        lost = {DETAIL_STEP_REASON: step_reason_json(StepReason(StepReasonCode.FOLDER_LOST, {"name": "Drift"}))}
        for name, letter, details in (("lost", "a", lost), ("beside", "b", lost), ("other", "c", {"error": "boom"})):
            tunnel = Tunnel(
                id=TunnelId(name), created_at=1000, updated_at=1000, info_hash=letter * 40, staging_path="/s/Drift"
            )
            tunnel.folder_mark = "1/2:3:4"
            tunnel.advance(Rung.VERIFY, 1100)
            tunnel.block(BlockReason.STEP_ERROR, details, 1200)
            store.save(tunnel)

        assert client.post("/acquisition/journeys/other/abandon").status_code == 409
        assert client.post("/acquisition/journeys/lost/abandon").json() == {"ok": True}

        states = {one.id: one.state for one in store.on_staging_path("/s/Drift")}
        assert states == {"lost": TunnelState.DONE, "beside": TunnelState.DONE, "other": TunnelState.BLOCKED}

    @pytest.mark.parametrize("code", [StepReasonCode.NOT_A_MEDIUM, StepReasonCode.INGEST_SIZE_DIFFERS])
    def test_the_request_of_a_release_with_nothing_to_set_aside_is_searched_again(
        self, v1_client: Callable[..., TestClient], test_config: Config, code: StepReasonCode
    ) -> None:
        """200, for no medium and for a video cut in the download, held before its copy: the journey is over.

        The acquisition it answered waits for its next search, the release given up among those tried.
        """
        with closing(build_acquire_store(test_config.acquire)) as store:
            film = MediaRef(tmdb_id=949)
            followed = store.follow.add(FollowedSeries(media_ref=film, title="Heat", added_at=1, kind="movie"))
            wanted = store.wanted.add(
                WantedItem(media_ref=film, kind="movie", status="grabbed", enqueued_at=1, followed_id=followed)
            )
            store.wanted.set_carried_grabbed_hash(wanted, "e" * 40)
        client = v1_client(rights=_CONTROL)
        tunnel = _stored(client, info_hash="e" * 40, wanted_id=wanted)
        stray = StepReason(code, {"name": "Install Disc.iso", "directory": "098-AUTRES", "file": "film.mkv"})
        tunnel.block_details = {DETAIL_STEP_REASON: step_reason_json(stray)}
        _services(client).app_store.tunnels.save(tunnel)

        assert client.post("/acquisition/journeys/tunnel-1/abandon").json() == {"ok": True}

        with closing(build_acquire_store(test_config.acquire)) as store:
            assert [one.id for one in store.wanted.list_pending()] == [wanted]
            assert store.wanted.list_tried_hashes(wanted) == ("e" * 40,)

    def test_a_running_journey_not_filed_is_refused(self, v1_client: Callable[..., TestClient]) -> None:
        """A worker is on it and its medium is in the staging: 409 ``journey.not_filed``, nothing is queued."""
        client = v1_client(rights=_CONTROL)
        tunnel = Tunnel(id=TunnelId("tunnel-plex"), created_at=1000, updated_at=1000, info_hash=_HASH, media_key=_HELD)
        tunnel.advance(Rung.PLEX, 1100)
        _services(client).app_store.tunnels.save(tunnel)

        assert _problem(client.post("/acquisition/journeys/tunnel-plex/abandon")) == (409, "journey.not_filed")
        assert client.get("/acts").json() == {"acts": []}

    def test_a_running_check_makes_the_abandon_wait(self, v1_client: Callable[..., TestClient]) -> None:
        """Its medium filed, its Plex check running: 202, the act is in the queue; the same ask is the same act."""
        client = v1_client(rights=_CONTROL)
        tunnel = Tunnel(id=TunnelId("tunnel-plex"), created_at=1000, updated_at=1000, info_hash=_HASH, media_key=_HELD)
        tunnel.advance(Rung.PLEX, 1100)
        tunnel.filed_path = "/disk/films/Dune (2021)"
        _services(client).app_store.tunnels.save(tunnel)

        first = client.post("/acquisition/journeys/tunnel-plex/abandon")
        second = client.post("/acquisition/journeys/tunnel-plex/abandon")

        assert (first.status_code, second.status_code) == (202, 202)
        assert first.json() == second.json()
        [act] = client.get("/acts").json()["acts"]
        assert (act["verb"], act["title"], act["state"]) == ("abandon_journey", "Dune (2021)", "queued")

    def test_an_ended_journey_is_refused(self, v1_client: Callable[..., TestClient]) -> None:
        """A closed tunnel: 409 ``journey.ended``."""
        client = v1_client(rights=_CONTROL)
        tunnel = _at_plex(client, {DETAIL_HELD_KEY: _HELD, DETAIL_CAUSE: CAUSE_NOT_FOUND})
        _moved(client, tunnel, lambda one: one.close(ClosureReason.FILES_ABSENT, None, 1300))

        assert _problem(client.post("/acquisition/journeys/tunnel-plex/abandon")) == (409, "journey.ended")

    def test_an_unknown_journey_is_an_invalid_request(self, v1_client: Callable[..., TestClient]) -> None:
        """A key no tunnel has: 400 ``request.invalid`` naming ``journeyId``."""
        response = v1_client(rights=_CONTROL).post("/acquisition/journeys/nothing/abandon")

        assert _problem(response) == (400, "request.invalid")
        assert response.json()["params"]["fields"] == ["journeyId"]

    def test_it_asks_pipeline_control(self, v1_client: Callable[..., TestClient]) -> None:
        """Its own right, not ``discardStagedMedia``'s gate borrowed: without ``pipeline.control``, 403."""
        client = v1_client(rights=_PILOT)
        _at_plex(client, {DETAIL_HELD_KEY: _HELD, DETAIL_CAUSE: CAUSE_NOT_FOUND})

        response = client.post("/acquisition/journeys/tunnel-plex/abandon")

        assert _problem(response) == (403, "right.missing")
        assert TunnelService.abandon_filed.__requires__ == "abandonJourney"  # type: ignore[attr-defined]


class TestDismissClosure:
    """``dismissClosure``: the seen mark of a closed tunnel, one for everybody."""

    def test_a_mere_reader_is_refused(self, v1_client: Callable[..., TestClient]) -> None:
        """An account that sees the others' acquisitions reads the closure and settles nothing: 403."""
        client = v1_client(rights=_READER)
        _closed(client)

        response = client.post("/acquisition/journeys/tunnel-1/closure/seen")

        assert _problem(response) == (403, "right.missing")
        assert len(client.get("/acquisition/to-handle").json()["arrivals"]) == 1

    def test_a_closure_is_marked_seen_twice_alike(self, v1_client: Callable[..., TestClient]) -> None:
        """Seen again, the same answer."""
        client = v1_client(rights=_PILOT)
        tunnel = _stored(client)
        _moved(client, tunnel, lambda one: one.close(ClosureReason.SUPERSEDED, "The.Matrix.2160p", 1300))

        first = client.post("/acquisition/journeys/tunnel-1/closure/seen")
        second = client.post("/acquisition/journeys/tunnel-1/closure/seen")

        assert (first.status_code, first.json()) == (200, {"ok": True})
        assert (second.status_code, second.json()) == (200, {"ok": True})

    def test_a_journey_not_closed_is_refused(self, v1_client: Callable[..., TestClient]) -> None:
        """No closure to see: 409 ``journey.not_closed``."""
        client = v1_client(rights=_PILOT)
        _stored(client)

        assert _problem(client.post("/acquisition/journeys/tunnel-1/closure/seen")) == (409, "journey.not_closed")

    def test_a_closure_the_reader_has_no_card_of_answers_as_an_unknown_one(
        self, v1_client: Callable[..., TestClient]
    ) -> None:
        """An account that reads its own cards only marks none of another's, and learns nothing of it."""
        client = v1_client(rights=frozenset())
        _closed(client)

        response = client.post("/acquisition/journeys/tunnel-1/closure/seen")

        assert _problem(response) == (400, "request.invalid")
        assert response.json()["params"]["fields"] == ["journeyId"]

    def test_an_unknown_journey_is_an_invalid_request(self, v1_client: Callable[..., TestClient]) -> None:
        """A key no tunnel has: 400 ``request.invalid`` naming ``journeyId``."""
        response = v1_client(rights=frozenset()).post("/acquisition/journeys/nothing/closure/seen")

        assert _problem(response) == (400, "request.invalid")
        assert response.json()["params"]["fields"] == ["journeyId"]


def _closed(client: TestClient) -> Tunnel:
    """Store a tunnel closed, its release removed: the closure a reader may mark seen.

    Args:
        client: The client whose ``app.db`` holds it.

    Returns:
        The tunnel, saved.
    """
    return _moved(client, _stored(client), lambda one: one.close(ClosureReason.TORRENT_REMOVED, None, 1300))


@pytest.mark.parametrize(
    ("verb", "pose", "body", "code", "right"),
    [
        ("requeue", _stored, None, "instance.forbidden_write", "acquisition.pilot.any"),
        ("rescrape", _stored, None, "instance.forbidden_write", "acquisition.pilot.any"),
        (
            "plex-match",
            lambda client: _at_plex(client, {DETAIL_HELD_KEY: _HELD, DETAIL_RATING_KEY: "77"}),
            {"outcome": "confirm"},
            "instance.forbidden_write",
            "pipeline.control",
        ),
        (
            "abandon",
            lambda client: _at_plex(client, {DETAIL_HELD_KEY: _HELD, DETAIL_CAUSE: CAUSE_NOT_FOUND}),
            None,
            "instance.forbidden_write",
            "pipeline.control",
        ),
        ("closure/seen", _closed, None, "instance.read_only", None),
    ],
)
def test_the_read_only_instance_refuses_every_journey_write_even_to_an_admin(
    v1_client: Callable[..., TestClient],
    verb: str,
    pose: Callable[[TestClient], Tunnel],
    body: dict[str, Any] | None,
    code: str,
    right: str | None,
) -> None:
    """Under the read-only ceiling: 403 under the instance's code, the journey untouched and its card still served."""
    client = v1_client(role="admin", ceiling=InstanceCeiling(forbidden=WRITE_RIGHTS, read_only=True))
    tunnel = pose(client)
    before = client.get("/acquisition/to-handle").json()

    response = client.post(f"/acquisition/journeys/{tunnel.id}/{verb}", json=body)

    assert _problem(response) == (403, code)
    assert response.json().get("params", {}).get("right") == right
    stored = _services(client).app_store.tunnels.get(tunnel.id)
    assert stored is not None
    assert (stored.state, stored.updated_at) == (tunnel.state, tunnel.updated_at)
    assert _services(client).app_store.runs.open_for_tunnel(tunnel.id) == ()
    assert client.get("/acquisition/to-handle").json() == before


def test_ask_acquisition_still_borrows_dismiss_closure_s_session_write_gate() -> None:
    """Serving ``dismissClosure`` keeps the gate ``ask_acquisition`` borrows: a session write (DESIGN § 4).

    ``RunService.ask_acquisition`` is decorated ``@requires("dismissClosure")`` for want of an id of
    its own; a right given to ``dismissClosure`` would gate every acquisition pass behind it.
    """
    assert OPERATION_RIGHTS["dismissClosure"] == SignedIn(write=True)
    assert RunService.ask_acquisition.__requires__ == "dismissClosure"  # type: ignore[attr-defined]


def test_one_reading_of_the_queue_opens_the_acquire_store_once(
    v1_client: Callable[..., TestClient], test_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whatever the number of torrents, one reading opens ``acquire.db`` once: each opening is a cost paid in line."""
    hashes = ("a" * 40, "b" * 40, "c" * 40)
    with closing(build_acquire_store(test_config.acquire)) as store:
        follow = store.follow.add(
            FollowedSeries(media_ref=MediaRef(tmdb_id=603), title="The Matrix", kind="movie", added_at=100)
        )
        row = store.wanted.add(
            WantedItem(
                followed_id=follow, media_ref=MediaRef(tmdb_id=603), kind="movie", status="pending", enqueued_at=100
            )
        )
        store.wanted.mark_grabbed(row, hashes[0])

    def _silent(self: SharedTorrentClient, wanted: set[str]) -> dict[str, object]:
        """Answer as a client that does not: each torrent is then read from the store.

        Args:
            self: The client.
            wanted: The hashes asked.

        Raises:
            ApiError: Always.
        """
        raise ApiError(provider="qbittorrent", http_status=0, message="silent")

    monkeypatch.setattr(SharedTorrentClient, "read_downloads", _silent)
    client = v1_client(rights=_READER)
    for number, info_hash in enumerate(hashes):
        _stored(client, f"tunnel-{number}", info_hash=info_hash)
    opened: list[int] = []
    real = ConcreteAcquireStore._ensure_open

    def _counted(self: ConcreteAcquireStore) -> sqlite3.Connection:
        """Count the openings, then open.

        Args:
            self: The store.

        Returns:
            The connection.
        """
        if self._conn is None:
            opened.append(1)
        return real(self)

    monkeypatch.setattr(ConcreteAcquireStore, "_ensure_open", _counted)

    response = client.get("/acquisition/to-handle")

    assert response.status_code == 200
    assert len(response.json()["arrivals"]) == 3
    assert len(opened) == 1


def test_one_reading_of_the_queue_builds_no_journey_at_its_end(
    v1_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A journey at its end costs a reading nothing: the history grows and never falls."""
    client = v1_client(rights=_READER)
    _stored(client, "tunnel-open")
    for number in range(20):
        _moved(
            client,
            _stored(client, f"tunnel-done-{number}", info_hash=f"{number:040d}"),
            lambda tunnel: tunnel.done(1300),
        )
    built: list[str] = []
    real = Tunnel.__init__

    def _counted(self: Tunnel, *args: Any, **kwargs: Any) -> None:
        """Count the tunnels built.

        Args:
            self: The tunnel.
            *args: Its own.
            **kwargs: Its own.
        """
        real(self, *args, **kwargs)
        built.append(self.id)

    monkeypatch.setattr(Tunnel, "__init__", _counted)

    response = client.get("/acquisition/to-handle")

    assert [card["journeyId"] for card in response.json()["arrivals"]] == ["tunnel-open"]
    assert built == ["tunnel-open"]
