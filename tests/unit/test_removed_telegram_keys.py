"""Overlays and ``.env`` files outlive the pipeline's Telegram channel.

The channel is gone: its client, its subscribers, its ``ProviderName`` member, its activation entry and
its configuration keys. The files written for it are not: prod's, the preprod's and the dev overlay still
hold ``notify.telegram`` (and may hold ``notify.acquire_notify_enabled``), and their ``.env`` still names
``TELEGRAM_BOT_TOKEN`` and ``TELEGRAM_CHAT_ID``. All of them must keep loading.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from pydantic import ValidationError

from personalscraper.api._activation import PROVIDER_CREDS
from personalscraper.api._contracts import ProviderName
from personalscraper.conf.loader import load_config
from personalscraper.conf.models.api_config import NotifyConfig
from personalscraper.config import Settings

_EXAMPLE_CONFIG = Path(__file__).resolve().parents[2] / "config.example"


def test_the_channel_is_gone() -> None:
    """No provider, activation entry, setting or configuration field is left of it."""
    assert not hasattr(ProviderName, "TELEGRAM")
    assert "telegram" not in PROVIDER_CREDS
    assert not {name for name in Settings.model_fields if name.startswith("telegram")}
    assert set(NotifyConfig.model_fields) == {"healthchecks"}


def test_an_overlay_still_holding_its_keys_loads(tmp_path: Path) -> None:
    """The retired keys are dropped and the notifier that remains is read."""
    config_dir = tmp_path / "config"
    shutil.copytree(_EXAMPLE_CONFIG, config_dir)
    notify = {
        "telegram": {"enabled": True},
        "healthchecks": {"enabled": True},
        "acquire_notify_enabled": False,
    }
    (config_dir / "notify.json5").write_text(json.dumps({"notify": notify}), encoding="utf-8")

    config = load_config(config_dir)

    assert config.notify.healthchecks.enabled is True
    assert config.notify.model_dump() == {"healthchecks": {"enabled": True}}


def test_a_mistyped_key_is_still_refused() -> None:
    """Dropping the retired keys opens the model to no other unknown one."""
    with pytest.raises(ValidationError, match="telegramm"):
        NotifyConfig.model_validate({"telegramm": {"enabled": True}})


def test_an_env_file_still_naming_its_secrets_loads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The stale lines are ignored and the credentials around them are read."""
    for name in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "HEALTHCHECK_URL"):
        monkeypatch.delenv(name, raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text(
        "TELEGRAM_BOT_TOKEN=stale\nTELEGRAM_CHAT_ID=stale\nHEALTHCHECK_URL=https://example.invalid/ping\n",
        encoding="utf-8",
    )

    settings = Settings(_env_file=env_file)  # type: ignore[call-arg]

    assert settings.healthcheck_url == "https://example.invalid/ping"
    assert "stale" not in repr(settings)
