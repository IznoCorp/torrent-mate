"""The routes are read once per worker: the memory of ``tests/conftest.py`` holds, or every API test pays for them."""

from __future__ import annotations

from collections.abc import Callable
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import TypeAdapter


def _validators_built(app: FastAPI) -> int:
    """How many validators an application's first request builds.

    Args:
        app: The application.

    Returns:
        The count.
    """
    built = 0
    real = TypeAdapter.__init__

    def counting(self: TypeAdapter[object], *args: object, **kwargs: object) -> None:
        """Count one validator, then build it."""
        nonlocal built
        built += 1
        real(self, *args, **kwargs)  # type: ignore[arg-type]

    with patch.object(TypeAdapter, "__init__", counting):
        # An address no route answers: every route is looked at.
        assert TestClient(app).get("/no-such-address").status_code == 404
    return built


def test_a_second_application_reads_almost_nothing_again(make_v1_app: Callable[..., FastAPI]) -> None:
    """FastAPI read about nine hundred answers and parameters again for each application: two thirds of a test file."""
    _validators_built(make_v1_app())

    assert _validators_built(make_v1_app()) < 150
