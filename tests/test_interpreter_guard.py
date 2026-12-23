"""The guard that refuses a session testing another checkout's code or on another environment."""

from __future__ import annotations

from pathlib import Path

from tests._interpreter_guard import refusal


def _checkout(tmp_path: Path) -> Path:
    """Build a checkout with its package and its own environment.

    Args:
        tmp_path: Where to build it.

    Returns:
        The checkout.
    """
    checkout = tmp_path / "checkout"
    (checkout / "personalscraper").mkdir(parents=True)
    (checkout / "personalscraper" / "__init__.py").write_text("")
    (checkout / ".venv").mkdir()
    return checkout


def test_a_session_on_the_checkouts_own_code_and_environment_runs(tmp_path: Path) -> None:
    """The package and the interpreter both belong to the checkout: nothing is refused."""
    checkout = _checkout(tmp_path)

    assert refusal(checkout, str(checkout / "personalscraper" / "__init__.py"), checkout / ".venv") is None


def test_a_package_imported_from_another_checkout_is_refused(tmp_path: Path) -> None:
    """A global interpreter's editable install of another checkout tests code the session never collected."""
    checkout = _checkout(tmp_path)
    other = _checkout(tmp_path / "main")

    answer = refusal(checkout, str(other / "personalscraper" / "__init__.py"), checkout / ".venv")

    assert answer is not None
    assert "outside" in answer
    assert "uv sync --locked --extra dev" in answer
    assert refusal(checkout, None, checkout / ".venv") is not None


def test_an_interpreter_outside_the_checkouts_environment_is_refused(tmp_path: Path) -> None:
    """The checkout's code on a global interpreter runs other dependency versions than the lock."""
    checkout = _checkout(tmp_path)

    answer = refusal(checkout, str(checkout / "personalscraper" / "__init__.py"), tmp_path / "pyenv" / "3.12.4")

    assert answer is not None
    assert "environment" in answer
    assert "uv sync --locked --extra dev" in answer
