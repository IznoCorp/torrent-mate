"""The follows' routes: the nine operations of K3 P12 over the real services, end to end.

Each route parses the wire key and makes ONE call on ``FollowService`` or ``FollowCompleteness``;
the rules (requesters, quality and pause in force, soft removal, restore, the prime) are proved in
``tests/unit/app/acquisition``. These tests hold the wire: the contract's body per operation, the
statuses and ``Problem`` codes it declares, the rights each operation asks, the instance ceiling on
the writes, the own-scope of the acts and the membership filter of the reads.

The services are the composed ones, over the synthetic config: ``acquire.db``, ``app.db`` and the
supervisor's queue live under the test's temporary ``data_dir``, shared by every client of a test,
so two accounts of one test follow and read the same rows.
"""

from __future__ import annotations

import dataclasses
import json
import time
from collections.abc import Callable
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from typing import Any, get_args

import pytest
from _repo_paths import CONTRACT, SERVED_CONTRACT
from fastapi.testclient import TestClient

from personalscraper.acquire.cadence import next_search_at
from personalscraper.acquire.desired import (
    OVERRIDE_CODECS,
    OVERRIDE_PREFERENCES,
    OVERRIDE_RESOLUTIONS,
    OVERRIDE_SOURCES,
    OVERRIDE_TRACKS,
    ProfileOverride,
    cadence_from_config,
)
from personalscraper.acquire.domain import WantedItem
from personalscraper.acquire.store import build_acquire_store
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.rights import WRITE_RIGHTS, Right
from personalscraper.app.acquisition import search as search_module
from personalscraper.app.acquisition.follows import RefusalCause, SearchRefusals
from personalscraper.app.acquisition.held_films import HeldFilm
from personalscraper.app.acquisition.search_schedule import ScheduledPasses
from personalscraper.app.errors import AppUnavailable, RefusalCode
from personalscraper.app.schedulers.scheduler import LiveSchedules
from personalscraper.app.supervisor.model import JobKind, RunTrigger, Settlement
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.schedules import SchedulesConfig
from personalscraper.core.identity import MediaRef
from personalscraper.http_v1.models.acquisition import (
    CodecName,
    PreferencesModel,
    ProfileOverrideModel,
    QualityProfile,
    SourceName,
    TrackName,
)
from personalscraper.http_v1.routes import acquisition as acquisition_routes

ClientFactory = Callable[..., TestClient]

SILO: dict[str, Any] = {"title": "Silo", "kind": "show", "year": 2023, "provider": "tvdb", "providerId": 403245}
SILO_KEY = "tvdb:403245"
HEAT: dict[str, Any] = {"title": "Heat", "kind": "movie", "year": 1995, "provider": "tmdb", "providerId": 949}
HEAT_KEY = "tmdb:949"
#: A film held by a TVDB id only: TVDB numbers shows, so a lookup that takes ``tvdb:`` for a show's never finds it.
ODD: dict[str, Any] = {"title": "Odd", "kind": "movie", "year": 2001, "provider": "tvdb", "providerId": 777}
ODD_KEY = "tvdb:777"

#: The rights of a member who also sets its own quality (the seeded household role has no quality right).
MEMBER_WITH_QUALITY = frozenset(
    {
        Right.ACQUISITION_REQUEST,
        Right.ACQUISITION_FOLLOW,
        Right.ACQUISITION_PILOT_OWN,
        Right.ACQUISITION_QUALITY_OWN,
        Right.ACQUISITION_PAUSE_OWN,
    }
)

#: What a Follow carries whatever its kind: the contract's required properties.
FOLLOW_REQUIRED = {
    "addedAt",
    "ids",
    "kind",
    "nextAirDate",
    "poster",
    "searches",
    "showStatus",
    "status",
    "title",
    "year",
}
FOLLOW_STATUSES = {"disabled", "verifying", "to_grab", "acquiring", "pending", "unverified", "up_to_date", "ended"}


def _account_id(client: TestClient) -> str:
    """The signed-in account's key.

    Args:
        client: A signed-in client.

    Returns:
        Its account id.
    """
    return str(client.get("/auth/me").json()["id"])


def _follow(client: TestClient, body: dict[str, Any] = SILO) -> dict[str, Any]:
    """Follow a medium and return the answer.

    Args:
        client: A signed-in client.
        body: The create body.

    Returns:
        The follow as the contract's ``Follow``.
    """
    response = client.post("/acquisition/followed", json=body)
    assert response.status_code == 200, response.text
    follow: dict[str, Any] = response.json()
    return follow


def _settle_queued_primes(client: TestClient) -> None:
    """Settle every queued acquisition request, as a worker would once done: a later equal ask queues anew.

    Args:
        client: A client of the services whose queue is settled.
    """
    services: Any = client.app.state.services  # type: ignore[attr-defined]
    for request in services.runs.queue_view().acquisition_queued:
        request.admit(None, time.time())
        request.settle(Settlement.SUCCESS, time.time())
        with services.app_store.immediate():
            services.app_store.runs.save(request)


def _titles(client: TestClient) -> list[str]:
    """The titles of the follows the client reads.

    Args:
        client: A signed-in client.

    Returns:
        The titles, in the order served.
    """
    response = client.get("/acquisition/followed")
    assert response.status_code == 200, response.text
    return [one["title"] for one in response.json()]


# ── the nine operations, each as the contract writes it ─────────────────────


def test_a_show_is_followed_and_answers_its_follow(v1_client: ClientFactory) -> None:
    """``createFollow``: 200 and the follow with the caller as its one requester, nothing set yet."""
    client = v1_client()

    follow = _follow(client)

    assert FOLLOW_REQUIRED <= follow.keys()
    assert (follow["title"], follow["kind"], follow["year"]) == ("Silo", "show", 2023)
    assert follow["ids"] == {"tvdb": 403245}
    assert follow["status"] in FOLLOW_STATUSES
    assert follow["searches"] == 0
    assert follow["requesters"] == [{"id": _account_id(client), "name": "Account 1"}]
    assert (follow["ownQuality"], follow["quality"]) == (None, None)
    assert (follow["ownPaused"], follow["paused"]) == (False, False)
    assert isinstance(follow["addedAt"], int | float)


def test_a_show_with_no_cached_catalogue_carries_no_counts_never_a_null(v1_client: ClientFactory) -> None:
    """``aired`` and ``owned`` are integers in the contract: with no aired catalogue they are absent, not ``null``."""
    follow = _follow(v1_client())

    assert "aired" not in follow and "owned" not in follow


def test_a_film_is_followed_and_carries_no_show_block(v1_client: ClientFactory) -> None:
    """A film's follow has no ``aired``, ``owned`` nor a show status: the contract's shows-only properties."""
    follow = _follow(v1_client(), HEAT)

    assert follow["kind"] == "movie"
    assert follow["showStatus"] is None
    assert "aired" not in follow and "owned" not in follow


def test_a_film_held_by_a_tvdb_id_answers_on_every_item_route(v1_client: ClientFactory) -> None:
    """A key carries no kind: a ``tvdb:`` key names a show first and a film when no show holds it, on every route."""
    client = v1_client(rights=MEMBER_WITH_QUALITY)
    _follow(client, ODD)
    item = f"/acquisition/followed/{ODD_KEY}"

    answers = {
        "updateFollow": client.patch(item, json={"status": "disabled"}),
        "setAcquisitionPause": client.put(f"{item}/pause", json={"paused": False}),
        "setAcquisitionProfile": client.put(f"{item}/profile", json={"override": {"sources": ["BluRay"]}}),
        "readFollowCompleteness": client.get(f"{item}/completeness"),
        "deleteFollow": client.delete(item),
        "restoreFollow": client.post(f"{item}/restore"),
    }

    assert {name: response.status_code for name, response in answers.items()} == dict.fromkeys(answers, 200)
    assert answers["readFollowCompleteness"].json()["kind"] == "movie"
    assert answers["restoreFollow"].json()["ids"] == {"tvdb": 777}


def test_following_a_followed_medium_joins_it_never_a_409(v1_client: ClientFactory) -> None:
    """Another account asking for the same medium becomes a second requester of the one follow, told of nobody else."""
    first, second = v1_client(role="admin"), v1_client(role="requester")

    _follow(first)
    joined = _follow(second)

    (seen,) = first.get("/acquisition/followed").json()
    assert {one["id"] for one in seen["requesters"]} == {_account_id(first), _account_id(second)}
    assert [one["id"] for one in joined["requesters"]] == [_account_id(second)]
    assert _titles(first) == ["Silo"]


def test_a_create_without_an_identity_is_a_400_naming_it(v1_client: ClientFactory) -> None:
    """A follow with no identity has no sheet to open: ``request.invalid``, never a row."""
    client = v1_client()

    response = client.post("/acquisition/followed", json={"title": "Silo", "kind": "show"})

    assert response.status_code == 400
    assert response.json()["code"] == "request.invalid"
    assert _titles(client) == []


def test_a_film_created_without_a_year_ends_with_its_year_stored(
    v1_client: ClientFactory, test_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Row 851: the client sends no year; the server reads the film's from the provider and stores it."""

    class _Tmdb:
        """A TMDB fake answering one invented film, with no poster."""

        def get_movie(self, provider_id: int) -> object:
            return SimpleNamespace(title="Invented Saga 5", year=2031, overview=None, images=[])

    monkeypatch.setattr(search_module, "scoped_provider_clients", lambda providers: nullcontext((_Tmdb(), object())))
    client = v1_client()

    _follow(client, {"title": "Invented Saga 5", "kind": "movie", "provider": "tmdb", "providerId": 990020})

    store = build_acquire_store(test_config.acquire)
    try:
        (row,) = store.follow.find_all_by_ref(MediaRef(tmdb_id=990020), kind="movie")
        assert row.id is not None
        whole = store.follow.get(row.id)
    finally:
        store.close()
    assert whole is not None and whole.year == 2031


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"provider": "plex"}, "provider"),
        ({"provider": "imdb", "providerId": 3}, "providerId"),
        ({"kind": "anime"}, "kind"),
        ({"providerId": 0}, "providerId"),
    ],
)
def test_a_create_that_names_no_medium_is_a_400_naming_the_field(
    v1_client: ClientFactory, change: dict[str, Any], field: str
) -> None:
    """A provider, an id or a kind the contract cannot hold: ``request.invalid`` naming the field."""
    response = v1_client().post("/acquisition/followed", json={**SILO, **change})

    assert response.status_code == 400
    assert response.json()["code"] == "request.invalid"
    assert field in response.json()["params"]["fields"]


def _added_at_of(client: TestClient) -> float:
    """The epoch the one follow the client reads was added at.

    Args:
        client: A signed-in client holding one follow.

    Returns:
        Its ``addedAt``.
    """
    return float(client.get("/acquisition/followed").json()[0]["addedAt"])


@pytest.mark.parametrize(
    ("age_seconds", "fresh"),
    [
        (0, True),
        (23 * 3600 + 59 * 60 + 59, True),
        (24 * 3600, False),
        (24 * 3600 + 1, False),
    ],
)
def test_a_follow_is_fresh_for_a_day_less_a_second(
    v1_client: ClientFactory, monkeypatch: pytest.MonkeyPatch, age_seconds: int, fresh: bool
) -> None:
    """``fresh`` is read against the clock: true at 23 h 59 min 59 s, false from 24 h (the bound itself is stale)."""
    client = v1_client()
    _follow(client)
    added_at = _added_at_of(client)
    monkeypatch.setattr(acquisition_routes, "_now", lambda: added_at + age_seconds)

    assert client.get("/acquisition/followed").json()[0]["fresh"] is fresh


def _admits_null(schema: dict[str, Any]) -> bool:
    """Whether a JSON schema accepts ``null``, in any of the forms a contract or a generated document writes.

    Args:
        schema: A schema.

    Returns:
        ``True`` when ``null`` is a declared type or a branch.
    """
    declared = schema.get("type")
    if declared == "null" or (isinstance(declared, list) and "null" in declared):
        return True
    return any(_admits_null(branch) for key in ("anyOf", "oneOf") for branch in schema.get(key, []))


@pytest.mark.parametrize(
    ("document", "schema"), [(CONTRACT, "Follow"), (SERVED_CONTRACT, "FollowModel")], ids=["contract", "served"]
)
def test_follow_year_admits_null_in_the_contract_and_in_the_served_document(document: Any, schema: str) -> None:
    """A follow with no known year is served ``null``: both documents say so, never an integer only."""
    follow = json.loads(document.read_text(encoding="utf-8"))["components"]["schemas"][schema]

    assert "year" in follow["required"]
    assert _admits_null(follow["properties"]["year"])


def test_a_follow_with_no_year_is_served_a_null_year(v1_client: ClientFactory) -> None:
    """``createFollow`` without a year: the follow's ``year`` is present and ``null``, on the create and on the read."""
    client = v1_client()
    without_year = {key: value for key, value in SILO.items() if key != "year"}

    created = _follow(client, without_year)

    assert "year" in created and created["year"] is None
    assert client.get("/acquisition/followed").json()[0]["year"] is None


def _wait_on_a_search(
    config: Config, provider_id: int, *, searched_ago: int, outcome: str | None = None
) -> tuple[int, int]:
    """Write a season row waiting on a search, last searched ``searched_ago`` seconds ago, for a followed show.

    Args:
        config: The configuration the composed services read ``acquire.db`` from.
        provider_id: The show's TVDB id.
        searched_ago: How long ago the pass last searched the row.
        outcome: The named verdict of that search, ``None`` for none.

    Returns:
        The row's ``enqueued_at`` and ``last_search_at``.
    """
    now = int(time.time())
    enqueued_at, last_search_at = now - 5 * 86_400, now - searched_ago
    store = build_acquire_store(config.acquire)
    try:
        ref = MediaRef(tvdb_id=provider_id)
        (followed,) = store.follow.find_all_by_ref(ref, kind="show")
        store.wanted.add(
            WantedItem(
                media_ref=ref,
                kind="season",
                status="pending",
                enqueued_at=enqueued_at,
                last_search_at=last_search_at,
                last_search_outcome=outcome,
                followed_id=followed.id,
                season=1,
                episode=None,
                trigger="automatic",
            )
        )
    finally:
        store.close()
    return enqueued_at, last_search_at


def test_a_follow_waiting_on_a_search_serves_the_date_its_own_back_off_ends(
    v1_client: ClientFactory, test_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``nextSearchAt`` is the pass that finds the row due: composed with the cadence and the schedule, on the wire."""
    # ONE INSTANT for the server and the expected date: a scheduled fire between two readings of the clock split them.
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now)
    monkeypatch.setattr(LiveSchedules, "read", lambda _self: SchedulesConfig(enabled=True))
    client = v1_client()
    _follow(client)
    # THE FOLLOW'S OWN SEARCH OVER: while it waits or runs, no next one is promised.
    _settle_queued_primes(client)
    enqueued_at, last_search_at = _wait_on_a_search(test_config, SILO["providerId"], searched_ago=3_600)

    served = client.get("/acquisition/followed").json()[0]

    due = next_search_at(
        cadence_from_config(test_config.acquire.cadence),
        now=int(now),
        enqueued_at=enqueued_at,
        last_search_at=last_search_at,
    )
    assert served["nextSearchAt"] == ScheduledPasses(lambda: SchedulesConfig(enabled=True)).first_from(due)
    assert served["nextSearchAt"] >= due
    assert served["nextSearchAt"] > last_search_at


def test_a_follow_no_pass_will_search_leaves_next_search_at_out_of_the_answer(
    v1_client: ClientFactory, test_config: Config
) -> None:
    """The scheduler off (this configuration's): a waiting row is searched by nothing, and no date is promised."""
    client = v1_client()
    _follow(client)
    _wait_on_a_search(test_config, SILO["providerId"], searched_ago=3_600)

    assert "nextSearchAt" not in client.get("/acquisition/followed").json()[0]


def test_a_follow_with_no_search_due_leaves_next_search_at_out_of_the_answer(v1_client: ClientFactory) -> None:
    """No waiting row: the key is absent, never ``null`` (the answers are read with ``exclude_unset``)."""
    client = v1_client()
    _follow(client)

    assert "nextSearchAt" not in client.get("/acquisition/followed").json()[0]


def test_a_follow_whose_releases_all_failed_the_profile_serves_all_filtered(
    v1_client: ClientFactory, test_config: Config
) -> None:
    """Review finding 4: the flag reaches the wire as ``allFiltered: true``, and only for an ``all_filtered`` row."""
    client = v1_client()
    _follow(client)
    _wait_on_a_search(test_config, SILO["providerId"], searched_ago=3_600, outcome="all_filtered")

    served = client.get("/acquisition/followed").json()[0]

    assert served["allFiltered"] is True
    assert "searchInconclusive" not in served


@pytest.mark.parametrize("outcome", ["no_candidates", None])
def test_a_follow_whose_search_did_not_reject_everything_leaves_all_filtered_out(
    v1_client: ClientFactory, test_config: Config, outcome: str | None
) -> None:
    """The key is absent, never ``false`` (the answers are read with ``exclude_unset``)."""
    client = v1_client()
    _follow(client)
    _wait_on_a_search(test_config, SILO["providerId"], searched_ago=3_600, outcome=outcome)

    assert "allFiltered" not in client.get("/acquisition/followed").json()[0]


def test_a_follow_whose_search_concluded_nothing_serves_search_inconclusive(
    v1_client: ClientFactory, test_config: Config
) -> None:
    """Review finding 2: an outage is not « nothing found »; the wire says so, left out where the search concluded."""
    client = v1_client()
    _follow(client)
    _wait_on_a_search(test_config, SILO["providerId"], searched_ago=3_600, outcome="trackers_unavailable")

    served = client.get("/acquisition/followed").json()[0]

    assert served["searchInconclusive"] is True
    assert "allFiltered" not in served


def test_a_follow_serves_how_many_of_its_asks_stand_at_each_outcome(
    v1_client: ClientFactory, test_config: Config
) -> None:
    """Row 633: ``askCounts`` reaches the wire as camelCase integers, and is left out where no row waits."""
    client = v1_client()
    _follow(client)
    assert "askCounts" not in client.get("/acquisition/followed").json()[0]
    _wait_on_a_search(test_config, SILO["providerId"], searched_ago=3_600, outcome="no_candidates")

    served = client.get("/acquisition/followed").json()[0]

    assert served["askCounts"] == {"foundNothing": 1, "allFiltered": 0, "inconclusive": 0, "notSearched": 0}


def test_a_follow_whose_trackers_returned_nothing_serves_a_raw_count_of_zero(
    v1_client: ClientFactory, test_config: Config
) -> None:
    """Row 857: a search the trackers answered with nothing serves ``rawCount`` 0 and no cause."""
    client = v1_client()
    _follow(client)
    _, searched_at = _wait_on_a_search(test_config, SILO["providerId"], searched_ago=3_600, outcome="no_candidates")
    store = build_acquire_store(test_config.acquire)
    try:
        (followed,) = store.follow.find_all_by_ref(MediaRef(tvdb_id=SILO["providerId"]), kind="show")
        assert followed.id is not None
        (row,) = store.wanted.list_for_followed(followed.id, kind="season")
        assert row.id is not None
        nothing = SearchRefusals(raw=0, causes={}, accepted_audio=("VF",))
        store.wanted.record_search_outcome(row.id, "no_candidates", 0, refusals=nothing)
    finally:
        store.close()

    served = client.get("/acquisition/followed").json()[0]

    assert served["searchRefusals"] == {
        "rawCount": 0,
        "causes": [],
        "acceptedAudio": ["VF"],
        "season": 1,
        "searchedAt": searched_at,
    }


def test_a_follow_serves_what_refused_its_last_search(v1_client: ClientFactory, test_config: Config) -> None:
    """Row 857: ``searchRefusals`` reaches the wire with the accepted set, its row and hour; left out without one."""
    client = v1_client()
    _follow(client)
    assert "searchRefusals" not in client.get("/acquisition/followed").json()[0]
    _, searched_at = _wait_on_a_search(test_config, SILO["providerId"], searched_ago=3_600, outcome="all_filtered")
    store = build_acquire_store(test_config.acquire)
    try:
        (followed,) = store.follow.find_all_by_ref(MediaRef(tvdb_id=SILO["providerId"]), kind="show")
        assert followed.id is not None
        (row,) = store.wanted.list_for_followed(followed.id, kind="season")
        assert row.id is not None
        refused = SearchRefusals(raw=4, causes={RefusalCause.LANGUAGE: 4}, accepted_audio=("VF",))
        store.wanted.record_search_outcome(row.id, "all_filtered", 0, refusals=refused)
    finally:
        store.close()

    served = client.get("/acquisition/followed").json()[0]

    assert served["searchRefusals"] == {
        "rawCount": 4,
        "causes": [{"cause": "language", "count": 4}],
        "acceptedAudio": ["VF"],
        "season": 1,
        "searchedAt": searched_at,
    }


def test_a_follow_serves_the_title_cause_beside_the_language_one(v1_client: ClientFactory, test_config: Config) -> None:
    """Row 970: a release dropped for naming another film reaches the wire as the cause ``title``."""
    client = v1_client()
    _follow(client)
    _, searched_at = _wait_on_a_search(test_config, SILO["providerId"], searched_ago=3_600, outcome="all_filtered")
    store = build_acquire_store(test_config.acquire)
    try:
        (followed,) = store.follow.find_all_by_ref(MediaRef(tvdb_id=SILO["providerId"]), kind="show")
        assert followed.id is not None
        (row,) = store.wanted.list_for_followed(followed.id, kind="season")
        assert row.id is not None
        refused = SearchRefusals(
            raw=5, causes={RefusalCause.TITLE: 3, RefusalCause.LANGUAGE: 2}, accepted_audio=("VF",)
        )
        store.wanted.record_search_outcome(row.id, "all_filtered", 0, refusals=refused)
    finally:
        store.close()

    served = client.get("/acquisition/followed").json()[0]

    assert served["searchRefusals"]["causes"] == [
        {"cause": "title", "count": 3},
        {"cause": "language", "count": 2},
    ]


def test_a_follow_serves_the_ceiling_and_the_trackers_of_a_cost_refusal(
    v1_client: ClientFactory, test_config: Config
) -> None:
    """The two cost causes reach the wire with what words them: the ceiling in force, the trackers that refused."""
    client = v1_client()
    _follow(client)
    _wait_on_a_search(test_config, SILO["providerId"], searched_ago=3_600, outcome="all_filtered")
    store = build_acquire_store(test_config.acquire)
    try:
        (followed,) = store.follow.find_all_by_ref(MediaRef(tvdb_id=SILO["providerId"]), kind="show")
        assert followed.id is not None
        (row,) = store.wanted.list_for_followed(followed.id, kind="season")
        assert row.id is not None
        refused = SearchRefusals(
            raw=3,
            causes={RefusalCause.OVER_SIZE: 2, RefusalCause.NOT_FREELEECH: 1},
            accepted_audio=("VF",),
            max_release_size_gb=1.5,
            max_release_size_for="season",
            freeleech_only_trackers=("c411",),
        )
        store.wanted.record_search_outcome(row.id, "all_filtered", 0, refusals=refused)
    finally:
        store.close()

    served = client.get("/acquisition/followed").json()[0]["searchRefusals"]

    assert served["causes"] == [{"cause": "over_size", "count": 2}, {"cause": "not_freeleech", "count": 1}]
    # The ceiling is served as it was set, never converted: the person reads the figure they typed.
    assert (served["maxReleaseSizeDecimalGigabytes"], served["maxReleaseSizeFor"]) == (1.5, "season")
    assert served["freeleechOnlyTrackers"] == ["c411"]


def test_the_tracker_silent_at_the_choice_reaches_the_wire(v1_client: ClientFactory, test_config: Config) -> None:
    """``searchSetAside.unansweredTrackers`` names it, for the panel to say."""
    client = v1_client()
    _follow(client)
    _wait_on_a_search(test_config, SILO["providerId"], searched_ago=3_600, outcome="available")
    store = build_acquire_store(test_config.acquire)
    try:
        (followed,) = store.follow.find_all_by_ref(MediaRef(tvdb_id=SILO["providerId"]), kind="show")
        assert followed.id is not None
        (row,) = store.wanted.list_for_followed(followed.id, kind="season")
        assert row.id is not None
        aside = SearchRefusals(raw=1, accepted_audio=("VF",), unanswered_trackers=("v3x",))
        store.wanted.record_search_outcome(row.id, "available", 1, refusals=aside)
        store.wanted.set_status(row.id, "available")
    finally:
        store.close()

    served = client.get("/acquisition/followed").json()[0]["searchSetAside"]

    assert served["unansweredTrackers"] == ["v3x"]
    assert served["causes"] == []


def test_a_refusal_with_no_cost_cause_serves_neither_the_ceiling_nor_a_tracker(
    v1_client: ClientFactory, test_config: Config
) -> None:
    """A search no cost limit refused leaves both out: the body an install with neither setting had."""
    client = v1_client()
    _follow(client)
    _wait_on_a_search(test_config, SILO["providerId"], searched_ago=3_600, outcome="all_filtered")
    store = build_acquire_store(test_config.acquire)
    try:
        (followed,) = store.follow.find_all_by_ref(MediaRef(tvdb_id=SILO["providerId"]), kind="show")
        assert followed.id is not None
        (row,) = store.wanted.list_for_followed(followed.id, kind="season")
        assert row.id is not None
        refused = SearchRefusals(raw=1, causes={RefusalCause.LANGUAGE: 1}, accepted_audio=("VF",))
        store.wanted.record_search_outcome(row.id, "all_filtered", 0, refusals=refused)
    finally:
        store.close()

    served = client.get("/acquisition/followed").json()[0]["searchRefusals"]

    assert "maxReleaseSizeDecimalGigabytes" not in served
    assert "freeleechOnlyTrackers" not in served


@pytest.mark.parametrize("status", ["available", "grabbed"])
def test_a_follow_serves_what_the_search_that_took_a_release_set_aside(
    v1_client: ClientFactory, test_config: Config, status: str
) -> None:
    """A search that kept a release says what it refused beside it, apart from a search that kept none.

    The film journey of 2026-12-26: the one release under the size ceiling was taken, and no screen said the
    ceiling had refused the others.
    """
    client = v1_client()
    _follow(client)
    _wait_on_a_search(test_config, SILO["providerId"], searched_ago=3_600, outcome="all_filtered")
    store = build_acquire_store(test_config.acquire)
    try:
        (followed,) = store.follow.find_all_by_ref(MediaRef(tvdb_id=SILO["providerId"]), kind="show")
        assert followed.id is not None
        (row,) = store.wanted.list_for_followed(followed.id, kind="season")
        assert row.id is not None
        refused = SearchRefusals(
            raw=3, causes={RefusalCause.OVER_SIZE: 2}, accepted_audio=("VF",), max_release_size_gb=1.5
        )
        store.wanted.record_search_outcome(row.id, "available", 1, refusals=refused)
        store.wanted.set_status(row.id, status)  # type: ignore[arg-type]  # the two statuses of a kept release
    finally:
        store.close()

    follow = client.get("/acquisition/followed").json()[0]

    assert "searchRefusals" not in follow, "a search that kept a release is no refused search"
    assert follow["searchSetAside"]["rawCount"] == 3
    assert follow["searchSetAside"]["causes"] == [{"cause": "over_size", "count": 2}]
    assert follow["searchSetAside"]["maxReleaseSizeDecimalGigabytes"] == 1.5
    assert (follow["searchSetAside"]["season"], "episode" in follow["searchSetAside"]) == (1, False)


def test_a_search_that_refused_nothing_beside_its_release_serves_nothing_set_aside(
    v1_client: ClientFactory, test_config: Config
) -> None:
    """No cause, no field: the follow of a search that kept every release reads as before."""
    client = v1_client()
    _follow(client)
    _wait_on_a_search(test_config, SILO["providerId"], searched_ago=3_600, outcome="available")
    store = build_acquire_store(test_config.acquire)
    try:
        (followed,) = store.follow.find_all_by_ref(MediaRef(tvdb_id=SILO["providerId"]), kind="show")
        assert followed.id is not None
        (row,) = store.wanted.list_for_followed(followed.id, kind="season")
        assert row.id is not None
        store.wanted.set_status(row.id, "available")
    finally:
        store.close()

    assert "searchSetAside" not in client.get("/acquisition/followed").json()[0]


def test_the_follows_are_listed_with_the_contracts_shape(v1_client: ClientFactory) -> None:
    """``readFollows``: 200, an array of ``Follow``."""
    client = v1_client()
    _follow(client)
    _follow(client, HEAT)

    response = client.get("/acquisition/followed")

    assert response.status_code == 200
    assert sorted(one["title"] for one in response.json()) == ["Heat", "Silo"]
    assert all(FOLLOW_REQUIRED <= one.keys() for one in response.json())


def test_the_data_dial_of_the_maquette_is_ignored(v1_client: ClientFactory) -> None:
    """``scenario`` is the maquette's dial, not an operation's parameter: v1 answers the one body it holds."""
    client = v1_client()
    _follow(client)

    plain = client.get("/acquisition/followed").json()
    dialled = client.get("/acquisition/followed", params={"scenario": "loaded"}).json()

    assert dialled == plain


def test_the_follow_is_paused_by_its_generic_pause_and_resumed(v1_client: ClientFactory) -> None:
    """``updateFollow``: ``disabled`` pauses the sole requester's follow, ``up_to_date`` resumes it."""
    client = v1_client()
    _follow(client)

    paused = client.patch(f"/acquisition/followed/{SILO_KEY}", json={"status": "disabled"})
    resumed = client.patch(f"/acquisition/followed/{SILO_KEY}", json={"status": "up_to_date"})

    assert (paused.status_code, paused.json()["paused"], paused.json()["ownPaused"]) == (200, True, True)
    assert (resumed.status_code, resumed.json()["paused"]) == (200, False)


def test_a_status_outside_the_enum_is_a_400(v1_client: ClientFactory) -> None:
    """``updateFollow``'s status is the contract's enum, never a free string (K3-G10)."""
    client = v1_client()
    _follow(client)

    response = client.patch(f"/acquisition/followed/{SILO_KEY}", json={"status": "acquiring"})

    assert response.status_code == 400
    assert response.json()["code"] == "request.invalid"


def test_the_generic_pause_of_a_shared_follow_is_refused_with_its_code(v1_client: ClientFactory) -> None:
    """Others asked for it too: 403 ``acquisition.follow_shared`` (each pauses it for itself)."""
    first, second = v1_client(), v1_client(role="requester")
    _follow(first)
    _follow(second)

    response = first.patch(f"/acquisition/followed/{SILO_KEY}", json={"status": "disabled"})

    assert response.status_code == 403
    assert response.json()["code"] == "acquisition.follow_shared"
    assert response.json()["params"] == {"followedId": SILO_KEY}


def test_a_follow_is_left_and_the_last_to_leave_removes_it(v1_client: ClientFactory) -> None:
    """``deleteFollow``: 200 ``{ok: true}``; the follow leaves the listing; a second delete is a 404."""
    client = v1_client()
    _follow(client)

    deleted = client.delete(f"/acquisition/followed/{SILO_KEY}")
    again = client.delete(f"/acquisition/followed/{SILO_KEY}")

    assert (deleted.status_code, deleted.json()) == (200, {"ok": True})
    assert _titles(client) == []
    assert (again.status_code, again.json()["code"]) == (404, "acquisition.not_found")


def test_dropping_a_request_never_ends_a_follow(v1_client: ClientFactory) -> None:
    """``requestOnly=1`` on a followed medium: 409 ``acquisition.now_followed``, and the follow stands."""
    client = v1_client()
    _follow(client)

    refused = client.delete(f"/acquisition/followed/{SILO_KEY}", params={"requestOnly": "1"})

    assert (refused.status_code, refused.json()["code"]) == (409, "acquisition.now_followed")
    assert len(_titles(client)) == 1


def test_a_removed_follow_comes_back_as_it_was(v1_client: ClientFactory) -> None:
    """``restoreFollow``: the year, the date it was followed since and the searches survive the removal."""
    client = v1_client()
    before = _follow(client)
    client.delete(f"/acquisition/followed/{SILO_KEY}")

    restored = client.post(f"/acquisition/followed/{SILO_KEY}/restore")

    assert restored.status_code == 200
    body = restored.json()
    assert (body["title"], body["year"], body["addedAt"], body["searches"]) == (
        before["title"],
        before["year"],
        before["addedAt"],
        before["searches"],
    )
    assert _titles(client) == ["Silo"]


def test_nothing_removed_under_a_key_is_not_restorable(v1_client: ClientFactory) -> None:
    """``restoreFollow`` of a medium never followed: 404 ``follow.not_restorable``."""
    response = v1_client().post("/acquisition/followed/tvdb:1/restore")

    assert response.status_code == 404
    assert response.json()["code"] == "follow.not_restorable"
    assert response.json()["params"] == {"followedId": "tvdb:1"}


def test_the_quality_floor_the_caller_sets_is_in_force(v1_client: ClientFactory) -> None:
    """``setAcquisitionProfile``: the caller's floor is its own and, alone, the one in force; ``null`` clears it."""
    client = v1_client(rights=MEMBER_WITH_QUALITY)
    _follow(client)

    set_floor = client.put(f"/acquisition/followed/{SILO_KEY}/profile", json={"floor": "1080p"})
    cleared = client.put(f"/acquisition/followed/{SILO_KEY}/profile", json={"floor": None})

    assert (set_floor.status_code, set_floor.json()["ownQuality"], set_floor.json()["quality"]) == (
        200,
        "1080p",
        "1080p",
    )
    assert (cleared.json()["ownQuality"], cleared.json()["quality"]) == (None, None)


def test_the_general_profile_is_served_to_whoever_may_ask_for_a_medium(v1_client: ClientFactory) -> None:
    """``readGeneralProfile``: what every acquisition starts from, as the settings hold it."""
    answered = v1_client(role="requester").get("/acquisition/general-profile")

    assert answered.status_code == 200, answered.text
    assert answered.json() == {
        "minResolution": "1080p",
        "audio": ["VF"],
        "sources": ["BluRay", "WEB-DL", "WEBRip", "HDTV", "DVDRip"],
        "codecs": ["x265", "x264"],
        "preferredSource": "ranking",
        "preferredCodec": "x265",
    }


def test_the_general_profile_without_the_right_to_ask_is_403(v1_client: ClientFactory) -> None:
    """A role holding only ``library.read`` does not read it: ``right.missing``."""
    refused = v1_client(rights=frozenset({Right.LIBRARY_READ})).get("/acquisition/general-profile")

    assert (refused.status_code, refused.json()["code"]) == (403, "right.missing")


@pytest.mark.parametrize("floor", ["any", "720p"])
def test_a_follow_says_its_quality_only_where_it_is_not_the_general_one(v1_client: ClientFactory, floor: str) -> None:
    """``quality`` is ``null`` while the general profile's applies; a floor under it is served as chosen."""
    client = v1_client(rights=MEMBER_WITH_QUALITY)
    general = _follow(client)

    chosen = client.put(f"/acquisition/followed/{SILO_KEY}/profile", json={"floor": floor}).json()

    assert (general["ownQuality"], general["quality"]) == (None, None)
    assert (chosen["ownQuality"], chosen["quality"]) == (floor, floor)


def test_a_floor_under_the_general_one_is_beaten_by_a_requester_who_chose_none(v1_client: ClientFactory) -> None:
    """The higher applies: ``quality`` is ``null`` to who reads the others' asks, who still reads its own."""
    first = v1_client(role="admin")
    _follow(first, {**SILO, "profile": {"floor": "720p"}})
    second = v1_client(rights=MEMBER_WITH_QUALITY)

    _follow(second)
    (seen,) = first.get("/acquisition/followed").json()

    assert (seen["ownQuality"], seen["quality"]) == ("720p", None)


def test_an_acquisition_overrides_the_profile_for_itself(v1_client: ClientFactory) -> None:
    """``setAcquisitionProfile``: the follow says what it changes and nothing else, and nothing once it is cleared."""
    client = v1_client(rights=MEMBER_WITH_QUALITY)
    _follow(client)
    address = f"/acquisition/followed/{SILO_KEY}/profile"
    override = {"sources": ["BluRay", "WEB-DL"], "tracks": ["MULTI"], "prefers": {"resolution": "1080p"}}

    written = client.put(address, json={"override": override})
    cleared = client.put(address, json={"override": {}})

    assert (written.status_code, written.json()["profileOverride"]) == (200, override)
    assert "profileOverride" not in cleared.json()


@pytest.mark.parametrize("override", [{"sources": ["VHS"]}, {"codecs": []}, {"prefers": {"seeders": "x"}}, None])
def test_an_override_the_contract_does_not_offer_is_refused(v1_client: ClientFactory, override: Any) -> None:
    """A hard rule has no field here, and no value outside the lists is written."""
    client = v1_client(rights=MEMBER_WITH_QUALITY)
    _follow(client)

    answered = client.put(f"/acquisition/followed/{SILO_KEY}/profile", json={"override": override})

    assert answered.status_code == 400
    assert "profileOverride" not in client.get("/acquisition/followed").json()[0]


def test_a_medium_is_added_with_the_profile_chosen_for_it(v1_client: ClientFactory) -> None:
    """``createFollow`` writes the profile with the follow, under the right that settles it afterwards."""
    chosen = {"floor": "1080p", "subtitlesAccepted": True, "override": {"codecs": ["x264"]}}
    follow = _follow(v1_client(rights=MEMBER_WITH_QUALITY), {**SILO, "profile": chosen})
    refused = v1_client(role="requester").post("/acquisition/followed", json={**HEAT, "profile": chosen})

    assert (follow["ownQuality"], follow["quality"], follow["subtitlesAccepted"]) == ("1080p", "1080p", True)
    assert follow["profileOverride"] == {"codecs": ["x264"]}
    assert (refused.status_code, refused.json()["code"]) == (403, "right.missing")


def test_a_part_left_out_changes_nothing_and_one_emptied_does(v1_client: ClientFactory) -> None:
    """One write for the three parts: absent is not ``null``, nor an empty override."""
    client = v1_client(rights=MEMBER_WITH_QUALITY)
    _follow(client)
    address = f"/acquisition/followed/{SILO_KEY}/profile"

    all_three = client.put(
        address, json={"floor": "1080p", "subtitlesAccepted": True, "override": {"codecs": ["x264"]}}
    ).json()
    untouched = client.put(address, json={}).json()
    emptied = client.put(address, json={"floor": None, "override": {}}).json()

    assert (all_three["quality"], all_three["subtitlesAccepted"]) == ("1080p", True)
    assert all_three["profileOverride"] == {"codecs": ["x264"]}
    assert untouched == all_three
    assert (emptied["quality"], emptied["subtitlesAccepted"], "profileOverride" in emptied) == (None, True, False)


def test_an_account_that_joins_reads_the_profile_in_force_attributed_to_nobody(v1_client: ClientFactory) -> None:
    """The first requester's override stands; it is named alone, and nobody with what each chose."""
    first, second = v1_client(role="admin"), v1_client(rights=MEMBER_WITH_QUALITY)
    _follow(first, {**SILO, "profile": {"override": {"codecs": ["x264"]}}})

    joined = _follow(second, {**SILO, "profile": {"override": {"codecs": ["x265"]}}})

    assert joined["profileOverride"] == {"codecs": ["x264"]}
    assert [set(one) for one in joined["requesters"]] == [{"id", "name"}]


def test_the_vostfr_exception_is_served_while_it_holds(v1_client: ClientFactory) -> None:
    """``setAcquisitionProfile``: the follow says the exception, and says nothing once it is withdrawn."""
    client = v1_client(rights=MEMBER_WITH_QUALITY)
    _follow(client)

    asked = client.put(f"/acquisition/followed/{SILO_KEY}/profile", json={"subtitlesAccepted": True})
    withdrawn = client.put(f"/acquisition/followed/{SILO_KEY}/profile", json={"subtitlesAccepted": False})

    assert (asked.status_code, asked.json()["subtitlesAccepted"]) == (200, True)
    assert "subtitlesAccepted" not in withdrawn.json()


def test_a_floor_outside_the_enum_is_a_400(v1_client: ClientFactory) -> None:
    """The floor is the whole of the operation: ``480p`` is no profile (K3-G3)."""
    client = v1_client(rights=MEMBER_WITH_QUALITY)
    _follow(client)

    response = client.put(f"/acquisition/followed/{SILO_KEY}/profile", json={"floor": "480p"})

    assert response.status_code == 400
    assert response.json()["code"] == "request.invalid"


def test_the_pause_the_caller_sets_is_its_own_and_pauses_the_follow_when_alone(v1_client: ClientFactory) -> None:
    """``setAcquisitionPause``: its own ask paused, and the follow paused once every holder asked."""
    client = v1_client()
    _follow(client)

    response = client.put(f"/acquisition/followed/{SILO_KEY}/pause", json={"paused": True})

    assert response.status_code == 200
    assert (response.json()["ownPaused"], response.json()["paused"]) == (True, True)


def test_a_co_requesters_pause_leaves_the_follow_running(v1_client: ClientFactory) -> None:
    """Two ask, one pauses: its own ask is paused, the follow is not (round 10 Q6)."""
    first, second = v1_client(role="admin"), v1_client(role="requester")
    _follow(first)
    _follow(second)

    response = first.put(f"/acquisition/followed/{SILO_KEY}/pause", json={"paused": True})

    assert (response.json()["ownPaused"], response.json()["paused"]) == (True, False)


def test_a_requester_is_moved_to_another_account(v1_client: ClientFactory) -> None:
    """``reassignRequester``: 200 and the acquisition's requesters after the move."""
    owner, target, admin = v1_client(), v1_client(role="requester"), v1_client(role="admin")
    _follow(owner)

    response = admin.post(
        "/acquisition/requesters/reassign",
        json={"kind": "follow", "acquisition": SILO_KEY, "from": _account_id(owner), "to": _account_id(target)},
    )

    assert response.status_code == 200
    assert response.json()["requesters"] == [{"id": _account_id(target), "name": "Account 2"}]


def test_a_reassign_to_an_unknown_account_is_a_404(v1_client: ClientFactory) -> None:
    """The target must be an account of the roster: 404 ``account.unknown``."""
    owner, admin = v1_client(), v1_client(role="admin")
    _follow(owner)

    response = admin.post(
        "/acquisition/requesters/reassign",
        json={"kind": "follow", "acquisition": SILO_KEY, "from": _account_id(owner), "to": "account-nobody"},
    )

    assert response.status_code == 404
    assert response.json()["code"] == "account.unknown"


def test_a_reassign_of_a_card_names_the_same_acquisition(v1_client: ClientFactory) -> None:
    """``kind: card`` names the subject by its key as a follow does; a follow's card is its follow."""
    owner, target, admin = v1_client(), v1_client(role="requester"), v1_client(role="admin")
    _follow(owner)

    response = admin.post(
        "/acquisition/requesters/reassign",
        json={"kind": "card", "acquisition": SILO_KEY, "from": _account_id(owner), "to": _account_id(target)},
    )

    assert response.status_code == 200
    assert [one["id"] for one in response.json()["requesters"]] == [_account_id(target)]


def test_a_reassign_that_turns_the_follow_on_is_primed_under_the_system_trigger(v1_client: ClientFactory) -> None:
    """The prime a reassign leaves in the queue is the system's: it carries the system trigger, not the web's.

    Who asks it is proved in ``tests/unit/app/acquisition``: here the system actor is attributed to the
    first Admin, which is the reassigning one.
    """
    owner, target, admin = v1_client(), v1_client(role="requester"), v1_client(role="admin")
    _follow(owner)
    _settle_queued_primes(owner)
    owner.put(f"/acquisition/followed/{SILO_KEY}/pause", json={"paused": True})
    services: Any = admin.app.state.services  # type: ignore[attr-defined]
    before = {r.uid for r in services.runs.queue_view().acquisition_queued}

    admin.post(
        "/acquisition/requesters/reassign",
        json={"kind": "follow", "acquisition": SILO_KEY, "from": _account_id(owner), "to": _account_id(target)},
    )

    fresh = [
        r for r in services.runs.queue_view().acquisition_queued if r.uid not in before and r.job.kind is JobKind.PRIME
    ]
    assert [r.trigger for r in fresh] == [RunTrigger.SYSTEM]


def test_the_completeness_of_a_follow_without_a_catalogue_is_unknown(v1_client: ClientFactory) -> None:
    """``readFollowCompleteness``: no aired catalogue cached, so no seasons and ``source: unknown``."""
    client = v1_client()
    follow = _follow(client)

    response = client.get(f"/acquisition/followed/{SILO_KEY}/completeness")

    assert response.status_code == 200
    body = response.json()
    assert body["title"] == follow["title"] and body["kind"] == "show"
    assert (body["seasons"], body["source"], body["providerCatalogEmpty"]) == ([], "unknown", False)
    assert body["followedId"] == SILO_KEY


def test_the_completeness_names_the_follow_by_its_key(v1_client: ClientFactory) -> None:
    """K3-G15: ``followedId`` is the follow's key, as every follow operation names it, never the store's row."""
    client = v1_client()
    _follow(client)

    response = client.get(f"/acquisition/followed/{SILO_KEY}/completeness")

    assert response.json()["followedId"] == SILO_KEY


def test_a_reassign_of_a_key_nothing_holds_is_a_404(v1_client: ClientFactory) -> None:
    """K3-G16: the second 404 the contract declares on ``reassignRequester``, ``acquisition.not_found``."""
    owner, target, admin = v1_client(), v1_client(role="requester"), v1_client(role="admin")

    response = admin.post(
        "/acquisition/requesters/reassign",
        json={"kind": "follow", "acquisition": "tvdb:1", "from": _account_id(owner), "to": _account_id(target)},
    )

    assert (response.status_code, response.json()["code"]) == (404, "acquisition.not_found")


# ── what is refused, and to whom ────────────────────────────────────────────

_CALLS: list[tuple[str, str, dict[str, Any] | None]] = [
    ("GET", "/acquisition/followed", None),
    ("POST", "/acquisition/followed", SILO),
    ("PATCH", f"/acquisition/followed/{SILO_KEY}", {"status": "disabled"}),
    ("DELETE", f"/acquisition/followed/{SILO_KEY}", None),
    ("POST", f"/acquisition/followed/{SILO_KEY}/restore", None),
    ("POST", f"/acquisition/followed/{SILO_KEY}/keep", None),
    ("PUT", f"/acquisition/followed/{SILO_KEY}/profile", {"floor": "720p"}),
    ("PUT", f"/acquisition/followed/{SILO_KEY}/pause", {"paused": True}),
    ("POST", "/acquisition/requesters/reassign", {"kind": "follow", "acquisition": SILO_KEY, "from": "a", "to": "b"}),
    ("GET", f"/acquisition/followed/{SILO_KEY}/completeness", None),
]
_WRITES = [call for call in _CALLS if call[0] != "GET"]


@pytest.mark.parametrize(("method", "path", "body"), _CALLS)
def test_without_a_session_every_operation_is_401(
    v1_client: ClientFactory, method: str, path: str, body: dict[str, Any] | None
) -> None:
    """No session: 401 ``auth.required``, before any rule is looked at."""
    response = v1_client(role=None).request(method, path, json=body)

    assert response.status_code == 401
    assert response.json()["code"] == "auth.required"


@pytest.mark.parametrize(("method", "path", "body"), _WRITES)
def test_without_its_right_a_write_is_403_naming_the_right(
    v1_client: ClientFactory, method: str, path: str, body: dict[str, Any] | None
) -> None:
    """A role holding only ``library.read`` is refused every write: ``right.missing``."""
    response = v1_client(rights=frozenset({Right.LIBRARY_READ})).request(method, path, json=body)

    assert response.status_code == 403
    assert response.json()["code"] == "right.missing"


@pytest.mark.parametrize(
    ("method", "path", "body", "right"),
    [
        ("POST", "/acquisition/followed", SILO, "acquisition.request"),
        ("PATCH", f"/acquisition/followed/{SILO_KEY}", {"status": "disabled"}, "acquisition.follow"),
        ("DELETE", f"/acquisition/followed/{SILO_KEY}", None, "acquisition.follow"),
        ("POST", f"/acquisition/followed/{SILO_KEY}/restore", None, "acquisition.follow"),
        ("POST", f"/acquisition/followed/{SILO_KEY}/keep", None, "acquisition.follow"),
        ("PUT", f"/acquisition/followed/{SILO_KEY}/profile", {"floor": "720p"}, "acquisition.quality.own"),
        ("PUT", f"/acquisition/followed/{SILO_KEY}/pause", {"paused": True}, "acquisition.pause.own"),
        (
            "POST",
            "/acquisition/requesters/reassign",
            {"kind": "follow", "acquisition": SILO_KEY, "from": "a", "to": "b"},
            "acquisition.reassign",
        ),
    ],
)
def test_the_read_only_instance_refuses_every_write_even_to_an_admin(
    v1_client: ClientFactory, method: str, path: str, body: dict[str, Any] | None, right: str
) -> None:
    """Under the read-only ceiling: 403 ``instance.forbidden_write`` naming the right, and nothing written."""
    ceiling = InstanceCeiling(forbidden=WRITE_RIGHTS, read_only=True)
    client = v1_client(role="admin", ceiling=ceiling)

    response = client.request(method, path, json=body)

    assert response.status_code == 403
    assert response.json()["code"] == "instance.forbidden_write"
    assert response.json()["params"]["right"] == right
    assert _titles(client) == []


@pytest.mark.parametrize(
    ("method", "suffix", "body"),
    [
        ("DELETE", "", None),
        ("PATCH", "", {"status": "disabled"}),
        ("PUT", "/profile", {"floor": "720p"}),
        ("PUT", "/pause", {"paused": True}),
    ],
)
def test_an_act_on_a_follow_the_caller_did_not_ask_for_is_refused(
    v1_client: ClientFactory, method: str, suffix: str, body: dict[str, Any] | None
) -> None:
    """Own-scoped, on a follow it sees: 403 ``acquisition.not_requester``, and the follow is untouched."""
    owner, stranger = v1_client(), v1_client(rights=MEMBER_WITH_QUALITY | {Right.ACQUISITION_SEE_OTHERS})
    _follow(owner)

    response = stranger.request(method, f"/acquisition/followed/{SILO_KEY}{suffix}", json=body)

    assert response.status_code == 403
    assert response.json()["code"] == "acquisition.not_requester"
    assert response.json()["params"] == {"followedId": SILO_KEY}
    assert _titles(owner) == ["Silo"]


@pytest.mark.parametrize(
    ("method", "suffix", "body"),
    [
        ("PATCH", "", {"status": "disabled"}),
        ("DELETE", "", None),
        ("PUT", "/pause", {"paused": True}),
        ("GET", "/completeness", None),
    ],
)
def test_an_unknown_follow_is_a_404(
    v1_client: ClientFactory, method: str, suffix: str, body: dict[str, Any] | None
) -> None:
    """No follow answers the key: 404 ``acquisition.not_found`` naming it."""
    response = v1_client(role="admin").request(method, f"/acquisition/followed/tvdb:99{suffix}", json=body)

    assert response.status_code == 404
    assert response.json()["code"] == "acquisition.not_found"
    assert response.json()["params"] == {"followedId": "tvdb:99"}


@pytest.mark.parametrize("key", ["silo", "plex:1", "tvdb:abc", "tvdb:", "tvdb:0"])
def test_a_malformed_key_is_a_400_naming_the_field(v1_client: ClientFactory, key: str) -> None:
    """The path's key is ``<provider>:<providerId>``: anything else is ``request.invalid`` on ``followedId``."""
    response = v1_client().delete(f"/acquisition/followed/{key}")

    assert response.status_code == 400
    assert response.json()["code"] == "request.invalid"
    assert response.json()["params"]["fields"] == ["followedId"]


def test_a_body_that_is_not_the_contracts_is_a_400(v1_client: ClientFactory) -> None:
    """A missing required field or a property the contract does not name: ``request.invalid``."""
    client = v1_client()

    missing = client.put(f"/acquisition/followed/{SILO_KEY}/pause", json={})
    extra = client.put(f"/acquisition/followed/{SILO_KEY}/pause", json={"paused": True, "since": "hier"})

    assert (missing.status_code, extra.status_code) == (400, 400)


# ── who reads what ──────────────────────────────────────────────────────────


def test_a_read_is_filtered_on_membership_never_refused(v1_client: ClientFactory) -> None:
    """An account that did not ask for a follow reads a 200 without it: the follow is not its to see."""
    owner, stranger = v1_client(), v1_client(role="requester")
    _follow(owner)

    assert _titles(stranger) == []
    assert _titles(owner) == ["Silo"]


def test_the_right_to_see_others_lifts_the_filter(v1_client: ClientFactory) -> None:
    """``acquisition.see.others`` (the Admin holds it) reads every follow, requesters included."""
    owner, admin = v1_client(), v1_client(role="admin")
    followed = _follow(owner)

    follows = admin.get("/acquisition/followed").json()

    assert [one["title"] for one in follows] == ["Silo"]
    assert follows[0]["requesters"] == followed["requesters"]
    assert follows[0]["ownPaused"] is False


def test_pilot_any_does_not_lift_the_filter(v1_client: ClientFactory) -> None:
    """``acquisition.pilot.any`` is the acts' scope, not the reads': a pilot reads only what it asked for."""
    owner = v1_client()
    pilot = v1_client(
        rights=frozenset({Right.ACQUISITION_REQUEST, Right.ACQUISITION_FOLLOW, Right.ACQUISITION_PILOT_ANY})
    )
    _follow(owner)

    assert _titles(pilot) == []


def test_the_completeness_of_a_follow_that_is_not_the_callers_is_a_404(v1_client: ClientFactory) -> None:
    """A filtered read: the follow another account asked for does not exist for the caller."""
    owner, stranger = v1_client(), v1_client(role="requester")
    _follow(owner)

    response = stranger.get(f"/acquisition/followed/{SILO_KEY}/completeness")

    assert response.status_code == 404
    assert response.json()["code"] == "acquisition.not_found"


def test_the_readers_own_settings_are_its_own(v1_client: ClientFactory) -> None:
    """``ownPaused`` and ``ownQuality`` are the caller's: a see-others reader that asked for nothing reads none."""
    owner, admin = v1_client(), v1_client(role="admin")
    _follow(owner)
    owner.put(f"/acquisition/followed/{SILO_KEY}/pause", json={"paused": True})

    (as_admin,) = admin.get("/acquisition/followed").json()
    (as_owner,) = owner.get("/acquisition/followed").json()

    assert (as_owner["ownPaused"], as_owner["paused"]) == (True, True)
    assert (as_admin["ownPaused"], as_admin["paused"]) == (False, True)


# ── askReplacement (row 1012) ───────────────────────────────────────────────

HEAT_REPLACEMENT: dict[str, Any] = {
    "title": "Heat",
    "kind": "movie",
    "year": 1995,
    "provider": "tmdb",
    "providerId": 949,
}


class _HeldHeat:
    """The library holds Heat, in one readable folder, and nothing else."""

    def held(self, ref: MediaRef) -> HeldFilm | None:
        """The held film under the ref.

        Args:
            ref: The film's ids.

        Returns:
            Heat's copy, else ``None``.
        """
        if ref.tmdb_id != 949:
            return None
        return HeldFilm(folders=(Path("/library/Heat (1995)"),), disk_readable=True, quality="2160p", source="BluRay")


def _holding_heat(client: TestClient) -> TestClient:
    """Make the client's library hold Heat.

    Args:
        client: A client of the composed services.

    Returns:
        The same client.
    """
    services: Any = client.app.state.services  # type: ignore[attr-defined]
    services.acquisition.follows._held = _HeldHeat()  # noqa: SLF001 — the library index is the test's seam
    return client


def test_a_replacement_answers_the_films_follow_replacing(v1_client: ClientFactory) -> None:
    """``askReplacement``: 200 and the film's follow, ``replacing`` true; « Suivis » reads it back."""
    client = _holding_heat(v1_client(rights=MEMBER_WITH_QUALITY | {Right.LIBRARY_DELETE}))

    response = client.post("/acquisition/replacements", json=HEAT_REPLACEMENT)

    assert response.status_code == 200, response.text
    assert response.json()["replacing"] is True
    assert set(response.json()) >= FOLLOW_REQUIRED
    listed = client.get("/acquisition/followed").json()
    assert [(one["title"], one.get("replacing")) for one in listed] == [("Heat", True)]


def test_the_follow_serves_how_many_requests_the_profile_refused(v1_client: ClientFactory, test_config: Config) -> None:
    """``refusedByProfile`` counts a better copy the profile set aside, and never « none better »."""
    client = _holding_heat(v1_client(rights=MEMBER_WITH_QUALITY | {Right.LIBRARY_DELETE}))
    assert "refusedByProfile" not in _follow(client, SILO)
    asked = client.post("/acquisition/replacements", json=HEAT_REPLACEMENT)
    assert asked.status_code == 200, asked.text

    def served_after(cause: RefusalCause) -> int | None:
        """What Heat's follow serves once a search refused its one release.

        Args:
            cause: Why.

        Returns:
            Its ``refusedByProfile``; ``None`` when left out.
        """
        store = build_acquire_store(test_config.acquire)
        try:
            (follow,) = store.follow.find_all_by_ref(MediaRef(tmdb_id=949), kind="movie")
            assert follow.id is not None
            (want,) = store.wanted.list_for_followed(follow.id, kind="movie")
            assert want.id is not None
            store.wanted.claim_for_search(want.id, 10)
            store.wanted.record_search_outcome(
                want.id, "all_filtered", 0, refusals=SearchRefusals(raw=1, causes={cause: 1})
            )
            store.wanted.set_status(want.id, "pending")
        finally:
            store.close()
        (heat,) = [one for one in client.get("/acquisition/followed").json() if one["title"] == "Heat"]
        return heat.get("refusedByProfile")

    assert served_after(RefusalCause.NOT_BETTER) is None
    assert served_after(RefusalCause.BETTER_OFF_PROFILE) == 1


def test_what_an_acquisition_may_choose_is_what_the_engine_reads() -> None:
    """The wire's lists are the engine's, in its order: a value offered on one side alone is refused or dropped."""
    assert get_args(SourceName) == OVERRIDE_SOURCES
    assert get_args(CodecName) == OVERRIDE_CODECS
    assert get_args(TrackName) == OVERRIDE_TRACKS
    assert set(get_args(QualityProfile)) == {"any", *OVERRIDE_RESOLUTIONS}
    assert set(PreferencesModel.model_fields) == set(OVERRIDE_PREFERENCES)
    assert set(ProfileOverrideModel.model_fields) == {
        one.name for one in dataclasses.fields(ProfileOverride) if one.name != "inherited"
    }, "what the general profile lends is worked out at each search, never chosen"


def test_a_follow_with_no_replacement_leaves_replacing_out(v1_client: ClientFactory) -> None:
    """A follow with no replacement asked carries no ``replacing`` key."""
    client = v1_client()

    assert "replacing" not in _follow(client, HEAT)


def test_a_show_is_refused_a_replacement_and_nothing_is_written(v1_client: ClientFactory) -> None:
    """CONDITION 4: a show's identity is 400 ``replacement.film_only`` naming ``kind``; no follow is written."""
    client = _holding_heat(v1_client(rights=MEMBER_WITH_QUALITY | {Right.LIBRARY_DELETE}))

    response = client.post("/acquisition/replacements", json=SILO)

    assert response.status_code == 400
    assert response.json()["code"] == "replacement.film_only"
    assert response.json()["params"] == {"fields": ["kind"]}
    assert _titles(client) == []


def test_a_film_the_library_does_not_hold_is_a_409(v1_client: ClientFactory) -> None:
    """No live file holds the film: 409 ``replacement.not_held``, nothing written."""
    client = _holding_heat(v1_client(rights=MEMBER_WITH_QUALITY | {Right.LIBRARY_DELETE}))

    response = client.post("/acquisition/replacements", json={**HEAT_REPLACEMENT, "providerId": 950})

    assert response.status_code == 409
    assert response.json()["code"] == "replacement.not_held"
    assert _titles(client) == []


def test_a_better_copy_is_asked_over_the_wire_and_a_held_film_is_not_followed(v1_client: ClientFactory) -> None:
    """``resolution`` is read: not above the 2160p in place, it is refused; ``createFollow`` is ``acquisition.held``."""
    client = _holding_heat(v1_client(rights=MEMBER_WITH_QUALITY))

    better = client.post("/acquisition/replacements", json={**HEAT_REPLACEMENT, "resolution": "2160p"})
    followed = client.post("/acquisition/followed", json=HEAT_REPLACEMENT)

    assert (better.status_code, better.json()["code"]) == (409, "replacement.not_better")
    assert better.json()["params"]["held"] == "2160p"
    assert (followed.status_code, followed.json()["code"]) == (409, "acquisition.held")


def test_a_replacement_asked_twice_is_a_409_already_asked(v1_client: ClientFactory) -> None:
    """One replacement of a film at a time: the second ask is 409 ``replacement.already_asked``, one follow stands."""
    client = _holding_heat(v1_client(rights=MEMBER_WITH_QUALITY | {Right.LIBRARY_DELETE}))
    assert client.post("/acquisition/replacements", json=HEAT_REPLACEMENT).status_code == 200

    response = client.post("/acquisition/replacements", json=HEAT_REPLACEMENT)

    assert response.status_code == 409
    assert response.json()["code"] == "replacement.already_asked"
    assert _titles(client) == ["Heat"]


def test_a_replacement_over_an_unreadable_library_is_a_503_ownership_unknown(v1_client: ClientFactory) -> None:
    """The library index cannot say whether it holds the film: 503 ``replacement.ownership_unknown``, nothing asked."""
    client = v1_client(rights=MEMBER_WITH_QUALITY | {Right.LIBRARY_DELETE})
    services: Any = client.app.state.services  # type: ignore[attr-defined]
    services.acquisition.follows._held = _UnreadableLibrary()  # noqa: SLF001 — the library index is the test's seam

    response = client.post("/acquisition/replacements", json=HEAT_REPLACEMENT)

    assert response.status_code == 503
    assert response.json()["code"] == "replacement.ownership_unknown"
    assert _titles(client) == []


class _UnreadableLibrary:
    """A library index that cannot be read."""

    def held(self, ref: MediaRef) -> HeldFilm | None:
        """Refuse the read.

        Args:
            ref: The film's ids.

        Raises:
            AppUnavailable: ``library.unavailable``, always.
        """
        raise AppUnavailable("The library index cannot be read.", code=RefusalCode.LIBRARY_UNAVAILABLE)


def test_a_replacement_without_library_delete_is_403_naming_it(v1_client: ClientFactory) -> None:
    """Replacing deletes the copy held: the right is ``library.delete`` (auditor's Q1), whatever else is held."""
    client = _holding_heat(v1_client(rights=MEMBER_WITH_QUALITY))

    response = client.post("/acquisition/replacements", json=HEAT_REPLACEMENT)

    assert response.status_code == 403
    assert response.json()["code"] == "right.missing"
    assert response.json()["params"]["rights"] == ["library.delete"]
    assert _titles(client) == []


def test_a_replacement_without_a_session_is_401(v1_client: ClientFactory) -> None:
    """No session: 401 ``auth.required``."""
    response = v1_client(role=None).post("/acquisition/replacements", json=HEAT_REPLACEMENT)

    assert (response.status_code, response.json()["code"]) == (401, "auth.required")


def test_following_a_show_over_and_held_whole_is_refused_by_its_own_code(
    v1_client: ClientFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The answer is a 409 the interface has words for, never a follow that leaves by itself."""
    client = v1_client()
    services: Any = client.app.state.services  # type: ignore[attr-defined]
    monkeypatch.setattr(services.acquisition.follows, "_already_whole", lambda key, title, until: True)

    response = client.post("/acquisition/followed", json=SILO)

    assert (response.status_code, response.json()["code"]) == (409, "follow.complete")
    assert client.get("/acquisition/followed").json() == []
