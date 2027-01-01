"""The runs' routes: the five operations of K3 P13 over the real services, end to end.

``searchForFollow``, ``grabForFollow`` and ``runDetection`` answer 202 with the queued request's uid —
twice the same, never a 409 for « busy »; ``grabSeasonForFollow`` answers 201, then 200 ``reused``,
and an owned show nobody follows gets a one-off request, never a follow; ``readAcquisitionStatus``
answers the schedule. What each act does is proved in ``tests/unit/app/acquisition``; these tests
hold the wire: the bodies, the statuses and ``Problem`` codes, the rights, the instance ceiling and
the own scope.

The services are the composed ones over the synthetic config, as in ``test_acquisition_routes``; only
the library's owned shows are faked (``IndexedShows.held_show``), so no ``library.db`` is read.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from personalscraper.acquire.domain import WantedCandidate, WantedItem
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.accounts.rights import WRITE_RIGHTS, Right
from personalscraper.app.acquisition.releases import release_handle
from personalscraper.app.acquisition.seasons import HeldShow, IndexedShows
from personalscraper.app.errors import AppConflict, AppForbidden, RefusalCode
from personalscraper.app.history.run_reader import RunHistoryIndex
from personalscraper.app.supervisor import worker
from personalscraper.app.supervisor.model import (
    AcquisitionJob,
    JobKind,
    Lane,
    RunKind,
    RunOptions,
    RunRequest,
    RunTrigger,
    Settlement,
)
from personalscraper.conf.environment import Environment
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.schedules import SchedulesConfig
from personalscraper.config import Settings
from personalscraper.core.identity import MediaRef
from personalscraper.core.run_history_port import RunHistoryUnavailable
from tests._aired import seed_show

ClientFactory = Callable[..., TestClient]

SILO: dict[str, Any] = {"title": "Silo", "kind": "show", "year": 2023, "provider": "tvdb", "providerId": 403245}
SILO_KEY = "tvdb:403245"
OWNED_KEY = "tvdb:4242"

#: The five operations as the interface calls them.
_CALLS: list[tuple[str, str]] = [
    ("POST", "/acquisition/detect"),
    ("POST", f"/acquisition/followed/{SILO_KEY}/search"),
    ("POST", f"/acquisition/followed/{SILO_KEY}/grab"),
    ("POST", f"/acquisition/follows/{SILO_KEY}/seasons/1/grab"),
    ("GET", "/acquisition/status"),
]
_WRITES = [call for call in _CALLS if call[0] != "GET"]


def _services(client: TestClient) -> Any:
    """The services a client's application runs on.

    Args:
        client: A client.

    Returns:
        The ``AppServices``.
    """
    return client.app.state.services  # type: ignore[attr-defined]


def _queued(client: TestClient) -> list[tuple[str, AcquisitionJob]]:
    """The acquisition requests waiting.

    Args:
        client: A client.

    Returns:
        ``(uid, job)`` each, oldest first.
    """
    runs = _services(client).app_store.runs
    return [(str(one.uid), one.job) for one in runs.queued(Lane.ACQUISITION)]


def _jobs(client: TestClient, kind: JobKind) -> list[tuple[str, AcquisitionJob]]:
    """The waiting requests of one pass.

    Args:
        client: A client.
        kind: The pass.

    Returns:
        ``(uid, job)`` each.
    """
    return [one for one in _queued(client) if one[1].kind is kind]


def _follow(client: TestClient) -> None:
    """Follow :data:`SILO`.

    Args:
        client: A signed-in client.
    """
    response = client.post("/acquisition/followed", json=SILO)
    assert response.status_code == 200, response.text


def _offer(client: TestClient, title: str, status: str = "available") -> tuple[int, str]:
    """Store one release found for an episode of the one follow.

    Args:
        client: A client of the services holding the follow.
        title: The release's name.
        status: The status the episode's row stands in.

    Returns:
        The wanted row and the release's handle.
    """
    open_store = _services(client).acquisition.triggers._open_store
    store = open_store()
    try:
        (row,) = store.follow.find_all_by_ref(MediaRef(tvdb_id=403245), kind="show")
        wanted_id = store.wanted.add(
            WantedItem(
                media_ref=row.media_ref,
                kind="episode",
                status=status,  # type: ignore[arg-type]
                enqueued_at=1_700_000_000,
                followed_id=row.id,
                season=1,
                episode=1,
            )
        )
        candidate = WantedCandidate(
            rank=1,
            provider="c411",
            title=title,
            info_hash="a" * 40,
            size_bytes=1,
            seeders=1,
            resolution=None,
            source=None,
            language=None,
            score=1,
            season=1,
            episode=1,
            searched_at=1,
        )
        store.candidates.replace(wanted_id, [candidate])
    finally:
        store.close()
    return wanted_id, release_handle(wanted_id, candidate)


@pytest.fixture
def owned_show(monkeypatch: pytest.MonkeyPatch, test_config: Config) -> None:
    """The library owns :data:`OWNED_KEY` (season 1 aired 1–3, episode 1 held), nobody follows it.

    Args:
        monkeypatch: pytest's patcher.
        test_config: The served configuration.
    """
    assert test_config.acquire.db_path is not None
    seed_show(test_config.acquire.db_path, 4242, [(1, 1), (1, 2), (1, 3)])
    held = HeldShow(
        title="Owned Show",
        year=2020,
        ref=MediaRef(tvdb_id=4242),
        owned=frozenset({(1, 1)}),
    )
    monkeypatch.setattr(IndexedShows, "held_show", lambda self, ref: held if ref.tvdb_id == 4242 else None)


# ── the five operations, each as the contract writes it ─────────────────────


def test_a_detection_is_queued_and_asked_twice_answers_one_run(v1_client: ClientFactory) -> None:
    """``runDetection``: 202 ``{runUid}``, the queued request's uid; asked again, the same, never 409."""
    client = v1_client(role="admin")

    first, second = client.post("/acquisition/detect"), client.post("/acquisition/detect")

    assert (first.status_code, second.status_code) == (202, 202)
    ((uid, job),) = _queued(client)
    assert (first.json(), second.json()) == ({"runUid": uid}, {"runUid": uid})
    assert job == AcquisitionJob(JobKind.CHECK)


def test_a_search_is_answered_en_file_with_the_runs_uid(v1_client: ClientFactory) -> None:
    """``searchForFollow`` (O-6 B): 202 ``{queued: true, runUid}``, no result in the answer; twice, one run."""
    client = v1_client()
    _follow(client)
    _offer(client, "Silo S01E01 1080p-AAA", "pending")
    path = f"/acquisition/followed/{SILO_KEY}/search"

    first, second = client.post(path), client.post(path)

    assert (first.status_code, second.status_code) == (202, 202)
    ((uid, _),) = _jobs(client, JobKind.SEARCH)
    assert first.json() == second.json() == {"queued": True, "runUid": uid}


def test_the_search_an_answer_asks_is_the_one_the_button_asks(v1_client: ClientFactory, test_config: Config) -> None:
    """« Look for another », from the journey's worker: the account's own search of that follow, one run for both.

    Refused as the button is: a paused follow, and an account whose sign-in is cut, start nothing.
    """
    client = v1_client()
    _follow(client)
    _offer(client, "Silo S01E01 1080p-AAA", "pending")
    ask = partial(worker._ask_search, test_config, Settings(_env_file=None))  # type: ignore[call-arg]

    uid = ask("account-1", 1)

    ((queued, job),) = _jobs(client, JobKind.SEARCH)
    assert (queued, job) == (uid, AcquisitionJob(JobKind.SEARCH, followed_id=1))
    assert client.post(f"/acquisition/followed/{SILO_KEY}/search").json()["runUid"] == uid
    with pytest.raises(AppForbidden) as gone:
        ask("account-nobody", 1)
    assert gone.value.code is RefusalCode.RIGHT_MISSING
    assert client.patch(f"/acquisition/followed/{SILO_KEY}", json={"status": "disabled"}).status_code == 200
    with pytest.raises(AppConflict) as paused:
        ask("account-1", 1)
    assert paused.value.code is RefusalCode.FOLLOW_PAUSED


@pytest.mark.parametrize(("paused", "code"), [(True, "follow.paused"), (False, "acquisition.nothing_sought")])
def test_a_search_no_pass_would_act_on_is_a_409_and_queues_nothing(
    v1_client: ClientFactory, paused: bool, code: str
) -> None:
    """A paused follow, or one holding no ask that waits on a search: refused by its own code, never queued."""
    client = v1_client()
    _follow(client)
    if paused:
        _offer(client, "Silo S01E01 1080p-AAA", "pending")
        assert client.patch(f"/acquisition/followed/{SILO_KEY}", json={"status": "disabled"}).status_code == 200

    response = client.post(f"/acquisition/followed/{SILO_KEY}/search")

    assert (response.status_code, response.json().get("code")) == (409, code)
    assert response.json()["params"] == {"followedId": SILO_KEY}
    assert _jobs(client, JobKind.SEARCH) == []


def test_a_search_of_a_film_not_out_is_a_409_and_queues_nothing(v1_client: ClientFactory) -> None:
    """A film announced for 2099 has no release to find: refused by its own code, never queued."""
    client = v1_client()
    asked = {"title": "Avatar 5", "kind": "movie", "year": 2099, "provider": "tmdb", "providerId": 393209}
    assert client.post("/acquisition/followed", json=asked).status_code == 200
    store = _services(client).acquisition.triggers._open_store()
    try:
        (row,) = store.follow.find_all_by_ref(MediaRef(tmdb_id=393209), kind="movie")
        store.wanted.add(
            WantedItem(
                media_ref=row.media_ref, kind="movie", status="pending", enqueued_at=1_700_000_000, followed_id=row.id
            )
        )
    finally:
        store.close()

    response = client.post("/acquisition/followed/tmdb:393209/search")

    assert (response.status_code, response.json().get("code")) == (409, "follow.not_released")
    assert _jobs(client, JobKind.SEARCH) == []


def test_a_grab_is_queued_and_asked_twice_answers_one_run(v1_client: ClientFactory) -> None:
    """``grabForFollow`` with no body: 202 ``{runUid}``, a grab of the follow naming no release."""
    client = v1_client()
    _follow(client)
    path = f"/acquisition/followed/{SILO_KEY}/grab"

    first, second = client.post(path), client.post(path, json={})

    assert (first.status_code, second.status_code) == (202, 202)
    ((uid, job),) = _jobs(client, JobKind.GRAB)
    assert first.json() == second.json() == {"runUid": uid}
    assert (job.release, job.wanted_id) == (None, None)


def test_a_chosen_release_goes_on_the_job_with_its_row(v1_client: ClientFactory) -> None:
    """``releaseId``: the job carries the release's name and the wanted row it was chosen on."""
    client = v1_client()
    _follow(client)
    wanted_id, handle = _offer(client, "Silo S01E01 1080p-AAA")

    response = client.post(f"/acquisition/followed/{SILO_KEY}/grab", json={"releaseId": handle})

    assert response.status_code == 202
    ((uid, job),) = _jobs(client, JobKind.GRAB)
    assert response.json() == {"runUid": uid}
    assert (job.release, job.wanted_id) == ("Silo S01E01 1080p-AAA", wanted_id)


def test_a_release_no_stored_set_holds_is_a_400_naming_it(v1_client: ClientFactory) -> None:
    """A handle that names nothing: ``request.invalid`` on ``releaseId``, nothing queued."""
    client = v1_client()
    _follow(client)

    response = client.post(f"/acquisition/followed/{SILO_KEY}/grab", json={"releaseId": "1:0000000000000000"})

    assert response.status_code == 400
    assert (response.json()["code"], response.json()["params"]) == ("request.invalid", {"fields": ["releaseId"]})
    assert _jobs(client, JobKind.GRAB) == []


@pytest.mark.parametrize("status", ["pending", "searching", "grabbed", "done", "abandoned"])
def test_a_pick_on_an_unavailable_row_is_a_409_and_queues_nothing(v1_client: ClientFactory, status: str) -> None:
    """A pick the row cannot honour is refused at ask time (O-14): ``acquisition.release_unavailable``, never a 202."""
    client = v1_client()
    _follow(client)
    _, handle = _offer(client, "Silo S01E01 1080p-AAA", status)

    response = client.post(f"/acquisition/followed/{SILO_KEY}/grab", json={"releaseId": handle})

    assert (response.status_code, response.json().get("code")) == (409, "acquisition.release_unavailable")
    assert response.json()["params"] == {"followedId": SILO_KEY}
    assert _jobs(client, JobKind.GRAB) == []


@pytest.mark.parametrize("act", ["search", "grab"])
def test_two_rows_under_one_key_are_a_409_and_queue_nothing(v1_client: ClientFactory, act: str) -> None:
    """Two rows hold the key: ``follow.ambiguous``, no pass asked of either."""
    client = v1_client(role="admin")
    _follow(client)
    store = _services(client).acquisition.triggers._open_store()
    try:
        with store.follow._conn as conn:
            conn.execute(
                "INSERT INTO followed_series (media_ref_json, title, active, added_at, kind) VALUES (?, ?, 1, 1, ?)",
                (json.dumps({"tvdb_id": 403245, "tmdb_id": 1, "imdb_id": None}), "Silo again", "show"),
            )
    finally:
        store.close()
    before = _queued(client)

    response = client.post(f"/acquisition/followed/{SILO_KEY}/{act}")

    assert (response.status_code, response.json()["code"]) == (409, "follow.ambiguous")
    assert _queued(client) == before


def test_a_release_named_by_its_name_is_not_the_contracts_body(v1_client: ClientFactory) -> None:
    """``releaseName`` is gone from the contract: the body names a handle."""
    client = v1_client()
    _follow(client)

    response = client.post(f"/acquisition/followed/{SILO_KEY}/grab", json={"releaseName": "Silo"})

    assert response.status_code == 400


def test_taking_a_seasons_episodes_with_none_offered_is_a_409(v1_client: ClientFactory) -> None:
    """``takeSeasonEpisodes``: a season whose search offered no episode is refused by its code."""
    client = v1_client()
    _follow(client)
    assert client.post(f"/acquisition/follows/{SILO_KEY}/seasons/1/grab").status_code == 201

    response = client.post(f"/acquisition/follows/{SILO_KEY}/seasons/1/episodes")

    assert (response.status_code, response.json()["code"]) == (409, "acquisition.nothing_to_take"), response.text


def test_a_season_is_taken_201_then_reused_200(v1_client: ClientFactory) -> None:
    """``grabSeasonForFollow``: 201 with the prime's uid, then 200 ``reused``, nothing more queued."""
    client = v1_client()
    _follow(client)
    path = f"/acquisition/follows/{SILO_KEY}/seasons/1/grab"

    first, second = client.post(path), client.post(path)

    assert first.status_code == 201, first.text
    body = first.json()
    # ``queued`` means WAITING on the pipeline, which no acquisition pass does: its own lane takes no lock.
    assert (body["season"], body["queued"], body["reused"], body["absorbedCount"]) == (1, False, False, 0)
    assert body["runUid"] in [uid for uid, _ in _jobs(client, JobKind.PRIME)]
    assert second.status_code == 200, second.text
    assert second.json() == {"season": 1, "absorbedCount": 0, "queued": False, "runUid": None, "reused": True}


def test_an_owned_unfollowed_show_gets_a_request_never_a_follow(v1_client: ClientFactory, owned_show: None) -> None:
    """A season of an owned show nobody follows: 201, a one-off request, and ``readFollows`` lists nothing."""
    client = v1_client()

    response = client.post(f"/acquisition/follows/{OWNED_KEY}/seasons/1/grab")

    assert response.status_code == 201, response.text
    assert (response.json()["queued"], response.json()["absorbedCount"]) == (False, 2)
    assert client.get("/acquisition/followed").json() == []
    assert len(_jobs(client, JobKind.PRIME)) == 1


def test_a_one_off_season_of_a_show_the_catalogue_ignores_is_a_409(
    v1_client: ClientFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Held, unfollowed, never catalogued: 409 ``acquisition.season_unknown``, no request opened, no prime."""
    held = HeldShow(title="Owned Show", year=2020, ref=MediaRef(tvdb_id=4242), owned=frozenset())
    monkeypatch.setattr(IndexedShows, "held_show", lambda self, ref: held)
    client = v1_client()

    response = client.post(f"/acquisition/follows/{OWNED_KEY}/seasons/1/grab")

    assert response.status_code == 409, response.text
    assert (response.json()["code"], response.json()["params"]) == (
        "acquisition.season_unknown",
        {"followedId": OWNED_KEY},
    )
    assert _queued(client) == []
    store = _services(client).acquisition.triggers._open_store()
    try:
        assert store.follow.list_all() == []
    finally:
        store.close()


def test_a_season_of_a_medium_neither_followed_nor_owned_is_a_404(v1_client: ClientFactory, owned_show: None) -> None:
    """Nothing answers the key: 404 ``acquisition.not_found``."""
    response = v1_client().post("/acquisition/follows/tvdb:99/seasons/1/grab")

    assert (response.status_code, response.json()["code"]) == (404, "acquisition.not_found")


@pytest.mark.parametrize(
    ("season", "field"),
    [("0", "season"), ("-1", "season"), ("deux", "path.season"), ("10000", "season"), (str(2**63), "season")],
)
def test_a_season_that_is_not_one_is_a_400(v1_client: ClientFactory, season: str, field: str) -> None:
    """A season is numbered from 1 to 9999: ``request.invalid`` naming it, as the service or the path's parsing does."""
    response = v1_client().post(f"/acquisition/follows/{SILO_KEY}/seasons/{season}/grab")

    assert (response.status_code, response.json()["code"]) == (400, "request.invalid")
    assert response.json()["params"]["fields"] == [field]


def test_the_status_answers_the_cadence_and_the_next_search(v1_client: ClientFactory) -> None:
    """``readAcquisitionStatus``: 200 ``{cadence, nextSearch, runState, runError}``, for any signed-in account."""
    response = v1_client(rights=frozenset({Right.LIBRARY_READ})).get("/acquisition/status")

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"cadence", "nextSearch", "runState", "runError", "searchCounts"}
    assert len(body["cadence"].split()) == 5


def test_the_status_reads_the_configured_cadence_once_the_scheduler_is_on(
    v1_client: ClientFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``schedules.enabled`` in the configuration directory: the status answers the search cron saved there."""
    config_dir = tmp_path / "scheduled-config"
    config_dir.mkdir()
    (config_dir / "config.json5").write_text('{overlays: ["schedules.json5"]}', encoding="utf-8")
    (config_dir / "schedules.json5").write_text(
        '{schedules: {enabled: true, jobs: {search: {cron: "7 7 * * *"}}}}', encoding="utf-8"
    )
    monkeypatch.setenv("PERSONALSCRAPER_CONFIG", str(config_dir))

    response = v1_client().get("/acquisition/status")

    assert (response.status_code, response.json()["cadence"]) == (200, "7 7 * * *")


def test_the_last_season_number_is_still_a_season(v1_client: ClientFactory) -> None:
    """9999 holds the year-numbered seasons: taken like any other."""
    client = v1_client()
    _follow(client)

    response = client.post(f"/acquisition/follows/{SILO_KEY}/seasons/9999/grab")

    assert response.status_code == 201, response.text


def test_the_status_sends_the_schedule_it_is_given(v1_client: ClientFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    """The whole body, on a pinned environment, clock and scheduler: the cadence AND the next search reach the wire.

    The scheduler fires the search, so it is switched on here: with it off, nothing announces one.
    """
    client = v1_client()
    triggers = _services(client).acquisition.triggers
    monkeypatch.setattr(triggers, "_environment", lambda: Environment.PROD)
    monkeypatch.setattr(triggers, "_schedules", lambda: SchedulesConfig(enabled=True))
    noon = datetime(2026, 11, 27, 12, 0)
    monkeypatch.setattr(triggers, "_clock", noon.timestamp)

    response = client.get("/acquisition/status")

    assert response.json() == {
        "cadence": "10 3,15 * * *",
        "nextSearch": datetime(2026, 11, 27, 15, 10).astimezone().isoformat(),
        "runState": None,
        "runError": None,
        "searchCounts": None,
    }


def test_the_status_follows_the_run_asked_until_it_settles(v1_client: ClientFactory) -> None:
    """``runUid``: queued, then running, then settled, read from the supervisor's queue (O-6 B)."""
    client = v1_client()
    _follow(client)
    _offer(client, "Silo S01E01 1080p-AAA", "pending")
    uid = client.post(f"/acquisition/followed/{SILO_KEY}/search").json()["runUid"]
    runs = _services(client).app_store.runs

    def state() -> str | None:
        """The run's state as the status answers it."""
        answered: str | None = client.get("/acquisition/status", params={"runUid": uid}).json()["runState"]
        return answered

    assert state() == "queued"
    request = runs.get(uid)
    request.admit(None, 1.0)
    with _services(client).app_store.immediate():
        runs.save(request)
    assert state() == "running"
    request.settle(Settlement.SUCCESS, 2.0)
    with _services(client).app_store.immediate():
        runs.save(request)
    assert state() == "settled"


def test_the_status_follows_a_run_where_no_pass_is_scheduled(
    v1_client: ClientFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On the dev environment (tm-design) there is no next search, and the asked run is still followed."""
    client = v1_client()
    monkeypatch.setattr(_services(client).acquisition.triggers, "_environment", lambda: Environment.DEV)
    _follow(client)
    _offer(client, "Silo S01E01 1080p-AAA", "pending")
    uid = client.post(f"/acquisition/followed/{SILO_KEY}/search").json()["runUid"]

    answered = client.get("/acquisition/status", params={"runUid": uid}).json()

    assert (answered["nextSearch"], answered["runState"]) == (None, "queued")


def test_a_uid_naming_no_acquisition_run_has_no_state(v1_client: ClientFactory) -> None:
    """An unknown uid, or the uid of a run that is not an acquisition's: ``runState`` null."""
    client = v1_client(role="admin")
    actor_run = RunRequest.ask(RunKind.PIPELINE, RunTrigger.WEB, RunOptions(), AccountId("someone"), 1.0)
    with _services(client).app_store.immediate():
        _services(client).app_store.runs.insert(actor_run)

    for uid in ("nothing", str(actor_run.uid)):
        response = client.get("/acquisition/status", params={"runUid": uid})
        assert (response.status_code, response.json()["runState"]) == (200, None), uid


def _settle_with_counts(client: TestClient, uid: str, db_path: Path) -> None:
    """Settle the request *uid* and record the run its worker would have: a search that found, and took, one.

    Args:
        client: A client of the services holding the request.
        uid: The request.
        db_path: ``app.db``.
    """
    store = _services(client).app_store
    request = store.runs.get(uid)
    request.admit(None, 1.0)
    request.settle(Settlement.SUCCESS, 2.0)
    with store.immediate():
        store.runs.save(request)
    steps = [
        {"name": "acquire-search", "status": "success", "counts": {"available": 1, "waiting": 2, "unverified": 0}},
        {"name": "acquire-grab", "status": "success", "counts": {"grabbed": 1}},
    ]
    with closing(sqlite3.connect(db_path)) as conn, conn:
        conn.execute(
            "INSERT INTO pipeline_run (run_uid, trigger, dry_run, started_at, ended_at, outcome, steps_json, kind,"
            " command, output_tail) VALUES (?, 'web', 0, 1.0, 2.0, 'success', ?, 'maintenance', 'acquire', 'RAW')",
            (uid, json.dumps(steps)),
        )


def test_how_a_search_ended_is_said_to_who_asked_it_and_to_nobody_else(
    v1_client: ClientFactory, test_config: Config
) -> None:
    """``searchCounts``: to its askers, the one who joined included, and who sees others'; else as an unknown run."""
    asker, joiner, other = v1_client(), v1_client(), v1_client()
    admin = v1_client(role="admin")
    _follow(asker)
    _follow(joiner)
    _offer(asker, "Silo S01E01 1080p-AAA", "pending")
    uid = asker.post(f"/acquisition/followed/{SILO_KEY}/search").json()["runUid"]
    assert joiner.post(f"/acquisition/followed/{SILO_KEY}/search").json()["runUid"] == uid
    _settle_with_counts(asker, uid, test_config.app_db_path)

    def answered(client: TestClient, run_uid: str) -> dict[str, Any]:
        """The status of *run_uid* as *client* reads it."""
        body: dict[str, Any] = client.get("/acquisition/status", params={"runUid": run_uid}).json()
        return body

    counts = {
        "available": 1,
        "waiting": 2,
        "waitingTried": 0,
        "waitingRemoved": 0,
        "unverified": 0,
        "unverifiedNoSeeders": 0,
        "unverifiedKeyRefused": 0,
        "unverifiedNotAsked": 0,
        "unverifiedSilent": 0,
        "unverifiedPartly": 0,
        "unverifiedFailed": 0,
        "grabbed": 1,
    }
    for reader in (asker, joiner, admin):
        body = answered(reader, uid)
        assert (body["runState"], body["searchCounts"]) == ("settled", counts)
    unknown = answered(other, "nothing")
    assert (unknown["runState"], unknown["runError"], unknown["searchCounts"]) == (None, None, None)
    assert answered(other, uid) == unknown


def test_a_search_whose_history_does_not_answer_is_asked_again(
    v1_client: ClientFactory, test_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A history that cannot be read is a 503, which the interface asks again: a null would end what it can say."""
    asker = v1_client()
    _follow(asker)
    _offer(asker, "Silo S01E01 1080p-AAA", "pending")
    uid = asker.post(f"/acquisition/followed/{SILO_KEY}/search").json()["runUid"]
    _settle_with_counts(asker, uid, test_config.app_db_path)

    def silent(self: RunHistoryIndex) -> None:
        """Raise as a locked store does."""
        raise RunHistoryUnavailable("database is locked")

    monkeypatch.setattr(RunHistoryIndex, "reader", silent)
    response = asker.get("/acquisition/status", params={"runUid": uid})
    assert (response.status_code, response.json()["code"]) == (503, "library.unavailable")


# ── what is refused, and to whom ────────────────────────────────────────────


@pytest.mark.parametrize(("method", "path"), _CALLS)
def test_without_a_session_every_operation_is_401(v1_client: ClientFactory, method: str, path: str) -> None:
    """No session: 401 ``auth.required``."""
    response = v1_client(role=None).request(method, path)

    assert (response.status_code, response.json()["code"]) == (401, "auth.required")


@pytest.mark.parametrize(("method", "path"), _WRITES)
def test_without_its_right_an_ask_is_403_naming_the_right(v1_client: ClientFactory, method: str, path: str) -> None:
    """A role holding only ``library.read`` asks no pass: ``right.missing``."""
    client = v1_client(rights=frozenset({Right.LIBRARY_READ}))

    response = client.request(method, path)

    assert (response.status_code, response.json()["code"]) == (403, "right.missing")
    assert _queued(client) == []


@pytest.mark.parametrize(
    ("path", "right"),
    [
        (_WRITES[0][1], "pipeline.control"),
        (_WRITES[1][1], "acquisition.pilot.any"),
        (_WRITES[2][1], "acquisition.pilot.any"),
        (_WRITES[3][1], "acquisition.pilot.any"),
    ],
)
def test_the_read_only_instance_refuses_every_ask_even_to_an_admin(
    v1_client: ClientFactory, path: str, right: str
) -> None:
    """Under the read-only ceiling: 403 ``instance.forbidden_write``, and nothing queued."""
    ceiling = InstanceCeiling(forbidden=WRITE_RIGHTS, read_only=True)
    client = v1_client(role="admin", ceiling=ceiling)

    response = client.post(path)

    assert (response.status_code, response.json()["code"]) == (403, "instance.forbidden_write")
    assert response.json()["params"]["right"] == right
    assert _queued(client) == []


@pytest.mark.parametrize("path", [call[1] for call in _WRITES[1:]])
def test_an_ask_on_a_follow_the_caller_did_not_ask_for_is_refused(v1_client: ClientFactory, path: str) -> None:
    """Own-scoped, on a follow it sees: 403 ``acquisition.not_requester``, and nothing queued beyond its prime."""
    owner = v1_client()
    stranger = v1_client(rights=frozenset({Right.ACQUISITION_PILOT_OWN, Right.ACQUISITION_SEE_OTHERS}))
    _follow(owner)
    before = _queued(owner)

    response = stranger.post(path)

    assert (response.status_code, response.json()["code"]) == (403, "acquisition.not_requester")
    assert response.json()["params"] == {"followedId": SILO_KEY}
    assert _queued(owner) == before


@pytest.mark.parametrize("path", [f"/acquisition/followed/tvdb:99/{act}" for act in ("search", "grab")])
def test_an_unknown_follow_is_a_404(v1_client: ClientFactory, path: str) -> None:
    """No follow answers the key: 404 ``acquisition.not_found``."""
    response = v1_client(role="admin").post(path)

    assert (response.status_code, response.json()["code"]) == (404, "acquisition.not_found")


@pytest.mark.parametrize("suffix", ["followed/silo/search", "followed/silo/grab", "follows/silo/seasons/1/grab"])
def test_a_malformed_key_is_a_400_naming_the_field(v1_client: ClientFactory, suffix: str) -> None:
    """The path's key is ``<provider>:<providerId>``."""
    response = v1_client().post(f"/acquisition/{suffix}")

    assert response.status_code == 400
    assert response.json()["params"]["fields"] == ["followedId"]
