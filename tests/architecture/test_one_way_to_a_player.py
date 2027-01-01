"""One module alone speaks the addresses that act on a Plex player, so the guard cannot be gone round."""

from __future__ import annotations

from pathlib import Path

_PACKAGE = Path(__file__).resolve().parents[2] / "personalscraper"
_ACTING = ("/player/", "/playQueues", "/status/sessions/terminate", "/security/token")
_ALONE = _PACKAGE / "api" / "plex_remote.py"


def test_no_other_module_names_an_address_that_acts() -> None:
    """A second way to a player would be one the guard does not see."""
    offenders = {
        f"{path.relative_to(_PACKAGE)}: {address}"
        for path in _PACKAGE.rglob("*.py")
        if path != _ALONE
        for address in _ACTING
        if address in path.read_text(encoding="utf-8")
    }

    assert offenders == set()
    assert all(address in _ALONE.read_text(encoding="utf-8") for address in _ACTING)
