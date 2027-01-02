"""What a person types or sends to v1 is bounded before it is kept, logged or handed on.

A request body has a ceiling, refused before any of it is read as JSON; the one-line texts an account
keeps (names, e-mails, titles, search words) are bounded in length and hold no control character.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

_PASSWORD = "A provisional one 1!"

#: Over the ceiling of any request body v1 takes.
_TOO_MUCH = "x" * (5 * 1024 * 1024)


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


class TestBodyCeiling:
    """A body larger than v1 takes is refused, signed in or not."""

    def test_an_anonymous_sign_in_with_a_huge_body_is_413(self, v1_client: Callable[..., TestClient]) -> None:
        """The public door buffers no more than the ceiling."""
        answer = v1_client(role=None).post("/auth/login", json={"email": _TOO_MUCH, "password": "p"})

        assert answer.status_code == 413
        assert answer.json()["code"] == "request.invalid"

    def test_a_body_with_no_declared_length_is_counted_as_it_comes(self, v1_client: Callable[..., TestClient]) -> None:
        """A chunked body carries no ``Content-Length``: its bytes are counted."""

        def chunks() -> Iterator[bytes]:
            """Send the body in pieces.

            Yields:
                Them.
            """
            yield b'{"email": "'
            for _ in range(5):
                yield b"x" * (1024 * 1024)
            yield b'", "password": "p"}'

        answer = v1_client(role=None).post(
            "/auth/login", content=chunks(), headers={"Content-Type": "application/json"}
        )

        assert answer.status_code == 413

    def test_an_ordinary_body_is_read_whole(self, v1_client: Callable[..., TestClient]) -> None:
        """The ceiling changes nothing under it."""
        answer = v1_client(role="admin").post(
            "/accounts",
            json={"name": "Ana", "email": "ana@example.org", "role": "household", "password": _PASSWORD},
        )

        assert answer.status_code == 201, answer.text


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

    def test_a_setting_holds_no_nul(self, v1_client: Callable[..., TestClient]) -> None:
        """A NUL written into a settings file would reach a path or a process environment."""
        answer = v1_client(role="admin").put(
            "/config/files/torrent", json={"digest": "", "edits": {"torrent.active": ["a\x00b"]}}
        )

        _refused(answer, "body.edits")
