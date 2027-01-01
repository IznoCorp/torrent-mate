"""The follow rules' routes: the bodies on the wire, the refusals, and the rights."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient

from personalscraper.acquire.follow_rules import Found, RuleMatch
from personalscraper.app.accounts.rights import Right
from personalscraper.app.acquisition import follow_rules
from tests.acquire.test_follow_rules import PosedCatalogue

_ALL = frozenset({Right.ACQUISITION_REQUEST, Right.ACQUISITION_FOLLOW})
_BODY = {"criterion": "studio", "value": "41077", "label": "A24", "kinds": "movie"}


@pytest.fixture(autouse=True)
def _posed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pose the provider's answers: no network is asked.

    Args:
        monkeypatch: Pytest's monkeypatch fixture.
    """
    monkeypatch.delenv("PERSONALSCRAPER_WEB_ROLE", raising=False)
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "prod")
    films = tuple(RuleMatch("movie", n, f"Film {n}", release_date="2020-01-01") for n in (1, 2))
    monkeypatch.setattr(follow_rules, "find_matches", lambda *_a, **_k: Found(films, 40))
    monkeypatch.setattr(follow_rules.FollowRules, "_client", lambda _self: PosedCatalogue())


def _created(client: TestClient, **more: object) -> dict[str, Any]:
    """Create a rule and return its body."""
    answer = client.post("/acquisition/rules", json={**_BODY, **more})
    assert answer.status_code == 200, answer.text
    return answer.json()  # type: ignore[no-any-return]


def test_a_rule_s_life_on_the_wire(v1_client: Callable[..., TestClient]) -> None:
    """Preview, create, read, ask, refuse, take back, edit, delete."""
    client = v1_client(rights=_ALL)
    preview = client.get("/acquisition/rules/preview", params={"criterion": "studio", "value": "41077"}).json()
    assert (len(preview["matches"]), preview["existingRuleId"]) == (4, None)
    rule = _created(client)
    assert (rule["autoPerWeek"], rule["total"], rule["counts"]["proposed"]) == (None, 40, 2)
    path = f"/acquisition/rules/{rule['id']}"
    asked = client.post(f"{path}/requests", json={"matchIds": ["movie:tmdb:1"]})
    assert asked.json() == [{"id": "movie:tmdb:1", "result": "requested"}]
    (follow,) = client.get("/acquisition/followed").json()
    assert follow["rule"] == {"label": "A24", "automatic": False}
    refusal = f"{path}/matches/movie:tmdb:2/refusal"
    assert client.post(refusal).status_code == 200
    states = {one["id"]: one["state"] for one in client.get(f"{path}/matches").json()["matches"]}
    assert states == {"movie:tmdb:1": "requested", "movie:tmdb:2": "refused"}
    assert client.delete(refusal).status_code == 200
    edited = client.patch(path, json={"autoPerWeek": 2, "paused": True}).json()
    assert (edited["autoPerWeek"], edited["paused"], edited["kinds"]) == (2, True, "movie")
    assert client.patch(path, json={"autoPerWeek": None}).json()["autoPerWeek"] is None
    assert client.delete(path).json() == {"ok": True}
    assert client.get("/acquisition/rules").json() == []
    assert client.get("/acquisition/followed").json()[0]["rule"]["label"] == "A24"


def test_the_refusals(v1_client: Callable[..., TestClient]) -> None:
    """A second rule on the same thing, a rule nobody has, more than ten titles, a bound out of range."""
    client = v1_client(rights=_ALL)
    rule = _created(client)
    twice = client.post("/acquisition/rules", json=_BODY)
    assert (twice.status_code, twice.json()["code"], twice.json()["params"]) == (
        409,
        "rule.already_exists",
        {"label": "A24"},
    )
    absent = client.get("/acquisition/rules/999/matches")
    assert (absent.status_code, absent.json()["code"]) == (404, "rule.not_found")
    many = [f"movie:tmdb:{n}" for n in range(1, 12)]
    assert client.post(f"/acquisition/rules/{rule['id']}/requests", json={"matchIds": many}).status_code == 400
    assert client.post("/acquisition/rules", json={**_BODY, "autoPerWeek": 500}).status_code == 400


def test_the_subjects_of_a_name(v1_client: Callable[..., TestClient]) -> None:
    """The provider id travels as the rule's value."""
    client = v1_client(rights=_ALL)
    found = client.get("/acquisition/rules/subjects", params={"criterion": "studio", "query": "A24"})
    assert found.json() == [{"value": "1", "name": "A24", "detail": "", "image": None}]
    assert client.get("/acquisition/rules/subjects", params={"criterion": "imdb", "query": "A24"}).status_code == 400


def test_each_act_asks_its_right(v1_client: Callable[..., TestClient]) -> None:
    """Reading and asking want the request's right, stating a rule the follow's."""
    asks_only = v1_client(rights=frozenset({Right.ACQUISITION_REQUEST}))
    assert asks_only.get("/acquisition/rules").status_code == 200
    assert asks_only.post("/acquisition/rules", json=_BODY).status_code == 403
    assert v1_client(role=None).get("/acquisition/rules").status_code == 401


def test_a_reader_of_the_library_reads_no_rule(v1_client: Callable[..., TestClient]) -> None:
    """The rules are an asker's."""
    reader = v1_client(rights=frozenset({Right.LIBRARY_READ}))
    assert reader.get("/acquisition/rules").status_code == 403


def test_what_could_not_be_read_or_asked_for_is_on_the_wire(
    v1_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The preview and the rule count the shows left out; a title that has nothing against it says so."""
    shows = (RuleMatch("show", 1, "Show 1", release_date="2020-01-01"),)
    monkeypatch.setattr(follow_rules, "find_matches", lambda *_a, **_k: Found(shows, 40, unread=3))
    client = v1_client(rights=_ALL)
    preview = client.get("/acquisition/rules/preview", params={"criterion": "studio", "value": "1", "kinds": "show"})
    assert preview.json()["unread"] == 3
    rule = _created(client, kinds="show")
    assert rule["unread"] == 3
    (match,) = client.get(f"/acquisition/rules/{rule['id']}/matches").json()["matches"]
    assert match["autoFailure"] is None


def test_an_account_holds_only_so_many_rules(
    v1_client: Callable[..., TestClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """One more is refused with the number."""
    monkeypatch.setattr(follow_rules, "MAX_RULES", 1)
    client = v1_client(rights=_ALL)
    _created(client)
    more = client.post("/acquisition/rules", json={**_BODY, "value": "2"})
    assert (more.status_code, more.json()["code"], more.json()["params"]) == (409, "rule.too_many", {"count": 1})


def test_a_selection_and_a_show_say_what_following_would_ask_for(v1_client: Callable[..., TestClient]) -> None:
    """A show counts its seasons already out; one the provider cannot answer for is said unknown."""
    client = v1_client(rights=_ALL)
    asked = ["movie:tmdb:1", "show:tmdb:2", "show:tmdb:500"]
    answer = client.get("/acquisition/followed/estimate", params={"medium": asked}).json()
    assert [(one["seasons"], one["episodes"]) for one in answer["items"]] == [(None, None), (2, 18), (None, None)]
    assert answer["estimate"]["unknown"] >= 1
    assert client.get("/acquisition/followed/estimate", params={"medium": ["movie:tmdb:1"] * 11}).status_code == 400
    assert client.get("/acquisition/followed/estimate", params={"medium": "movie:tvdb:1"}).status_code == 400
