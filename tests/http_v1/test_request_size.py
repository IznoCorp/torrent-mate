"""A request's body has a ceiling: 4 MiB, answered 413 past it."""

from __future__ import annotations

from collections.abc import Callable, Iterator

from fastapi.testclient import TestClient

_PASSWORD = "A provisional one 1!"

#: Over the ceiling of any request body v1 takes.
_TOO_MUCH = "x" * (5 * 1024 * 1024)


class TestBodyCeiling:
    """A body larger than v1 takes is refused before a byte of it is read as JSON."""

    def test_a_declared_length_over_the_ceiling_is_413(self, v1_client: Callable[..., TestClient]) -> None:
        """The length announced is enough to refuse."""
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
