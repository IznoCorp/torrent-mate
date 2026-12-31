"""A configuration that still names the removed torrent client: told what to do, never a crash."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from personalscraper.app.accounts.actor import Actor, RoleKind
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId, RoleId
from personalscraper.app.accounts.rights import Right
from personalscraper.app.configuration.catalogue import SettingsCatalogue
from personalscraper.conf.environment import Environment
from personalscraper.conf.loader import ConfigValidationError, validate_candidate

_EXAMPLE = Path(__file__).resolve().parents[2] / "config.example"


def _overlay(tmp_path: Path, active: str) -> Path:
    """Copy the example configuration with a torrent overlay as the environments still hold one.

    Args:
        tmp_path: Pytest temp directory.
        active: The client the overlay names as the active one.

    Returns:
        The configuration directory.
    """
    target = tmp_path / "config"
    shutil.copytree(_EXAMPLE, target)
    (target / "torrent.json5").write_text(
        f"""{{ torrent: {{ active: "{active}", clients: {{
            qbittorrent: {{ enabled: true, host: "localhost", port: 8081 }},
            transmission: {{ enabled: false, host: "localhost", port: 9091 }},
        }} }} }}""",
        encoding="utf-8",
    )
    return target


def test_a_leftover_entry_loads_and_is_told_to_be_deleted(tmp_path: Path) -> None:
    """The entry every environment holds today keeps loading, with one warning naming what to delete."""
    _, warnings = validate_candidate(_overlay(tmp_path, "qbittorrent"), {})

    told = [one for one in warnings if "transmission" in one.lower()]
    assert len(told) == 1
    assert "torrent.clients.transmission" in told[0]


def test_an_overlay_still_choosing_it_is_refused_with_what_to_do(tmp_path: Path) -> None:
    """Chosen as the active client, the load says it was removed and what to set instead."""
    with pytest.raises(ConfigValidationError, match='Transmission was removed.*set torrent.active to "qbittorrent"'):
        validate_candidate(_overlay(tmp_path, "transmission"), {})


def test_the_settings_screen_offers_none_of_it(tmp_path: Path) -> None:
    """The leftover entry is no setting anybody can change."""
    admin = Actor(
        account_id=AccountId("account-someone"),
        name="Someone",
        role_id=RoleId("role-member"),
        role_kind=RoleKind.ORDINARY,
        role_rights=frozenset({Right.CONFIGURATION_VIEW}),
        ceiling=InstanceCeiling(forbidden=frozenset(), read_only=False),
    )
    topics = SettingsCatalogue(_overlay(tmp_path, "qbittorrent"), Environment.DEV).topics(admin)
    keys = [setting.key for topic in topics for setting in topic.settings]

    assert "torrent.clients.qbittorrent.port" in keys
    assert not [key for key in keys if "transmission" in key]
