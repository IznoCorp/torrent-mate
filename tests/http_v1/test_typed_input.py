"""What a person types or sends to v1 is bounded before it is kept, logged or handed on.

The one-line texts an account
keeps (names, e-mails, titles, search words) are bounded in length and hold no control character.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient

_PASSWORD = "A provisional one 1!"


@pytest.fixture(autouse=True)
def _production(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every test starts on a production instance: no ceiling from the environment.

    Args:
        monkeypatch: Pytest's monkeypatch fixture.
    """
    monkeypatch.delenv("PERSONALSCRAPER_WEB_ROLE", raising=False)
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "prod")


def _refused(answer: Any, field: str) -> None:
    """Hold a 400 ``request.invalid`` naming one field.

    Args:
        answer: The response.
        field: The dotted location it must name.
    """
    assert answer.status_code == 400, answer.text
    assert answer.json()["code"] == "request.invalid"
    assert answer.json()["params"]["fields"] == [field]


class TestOneLineTexts:
    """Names, e-mails, titles and search words."""

    @pytest.mark.parametrize("name", ["Ana\x00", "Ana\nOwner", "Ana\x1b[2J", "a" * 101])
    def test_an_account_name_is_a_bounded_line(self, v1_client: Callable[..., TestClient], name: str) -> None:
        """Nothing that would break a log line is kept as a name."""
        body = {"name": name, "email": "ana@example.org", "role": "household", "password": _PASSWORD}

        _refused(v1_client(role="admin").post("/accounts", json=body), "body.name")

    @pytest.mark.parametrize("email", ["ana\x00@example.org", "a" * 250 + "@example.org"])
    def test_an_email_is_a_bounded_line(self, v1_client: Callable[..., TestClient], email: str) -> None:
        """An address is at most the 254 characters mail takes."""
        body = {"name": "Ana", "email": email, "role": "household", "password": _PASSWORD}

        _refused(v1_client(role="admin").post("/accounts", json=body), "body.email")

    @pytest.mark.parametrize("name", ["Kids\x00", "a" * 101])
    def test_a_role_name_is_a_bounded_line(self, v1_client: Callable[..., TestClient], name: str) -> None:
        """A role's name is kept and shown as an account's is."""
        client = v1_client(role="admin")

        _refused(client.post("/roles", json={"name": name, "rights": []}), "body.name")
        _refused(client.patch("/roles/household", json={"name": name}), "body.name")

    @pytest.mark.parametrize("title", ["Title\x00", "a" * 501])
    def test_a_follow_title_is_a_bounded_line(self, v1_client: Callable[..., TestClient], title: str) -> None:
        """A follow's title is kept, logged and searched for."""
        body = {"title": title, "kind": "movie", "year": 2000, "provider": "tmdb", "providerId": 1}

        _refused(v1_client(role="admin").post("/acquisition/followed", json=body), "body.title")

    @pytest.mark.parametrize("typed", ["a%00b", "a%1Bb", "a" * 201])
    def test_search_words_are_a_bounded_line(self, v1_client: Callable[..., TestClient], typed: str) -> None:
        """What is typed in a search is sent to providers and logged."""
        client = v1_client(role="admin")

        _refused(client.get(f"/acquisition/search?query={typed}"), "query.query")
        _refused(client.get(f"/library/items?query={typed}"), "query.query")

    def test_a_setting_holds_no_zero_byte(self, v1_client: Callable[..., TestClient]) -> None:
        """A NUL written into a settings file would reach a path or a process environment."""
        answer = v1_client(role="admin").put(
            "/config/files/torrent", json={"digest": "", "edits": {"torrent.active": ["a\x00b"]}}
        )

        _refused(answer, "body.edits")


class TestUnreadableBodies:
    """A body nobody can read is the sender's mistake, never a failure of the server."""

    @pytest.mark.parametrize(
        "body",
        [
            b'{"email": "\xff\xfe", "password": "p"}',
            b'{"email": ' + b"9" * 6000 + b', "password": "p"}',
            b"[" * 100_000,
            b'{"email": "a@example.org", "password": "\\ud800"}',
            b'{"email": "a@example.org", "password": "' + b"a" * 1025 + b'"}',
        ],
        ids=["not-utf-8", "endless-number", "endless-nesting", "half-a-character", "endless-password"],
    )
    def test_is_answered_400(self, v1_client: Callable[..., TestClient], body: bytes) -> None:
        """The refusal is the contract's, whatever the reader of JSON raised."""
        answer = v1_client(role=None).post("/auth/login", content=body, headers={"Content-Type": "application/json"})

        assert answer.status_code == 400, answer.text
        assert answer.json()["code"] == "request.invalid"
