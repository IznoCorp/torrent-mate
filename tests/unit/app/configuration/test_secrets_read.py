"""The secrets read: the names and whether each is set, never a value."""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Callable
from pathlib import Path

import pytest

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.rights import Right
from personalscraper.app.configuration.catalogue import SettingsCatalogue
from personalscraper.app.configuration.files import ConfigurationFiles
from personalscraper.app.configuration.restart import BootProcess, ConfigurationRestart, boot_digests
from personalscraper.app.configuration.secrets import ConfigurationSecrets, SecretState
from personalscraper.app.errors import AppForbidden
from personalscraper.app.store.boot_repository import ConfigurationBoot
from personalscraper.app.store.store import AppStore
from personalscraper.conf.environment import Environment
from personalscraper.core.event_bus import EventBus

_CANARY = "canary-3f9c1b7e5a"

_EXAMPLE = """# The movie database key.
TMDB_API_KEY=
TVDB_API_KEY=
OMDB_API_KEY=
WEB_PASSWORD_HASH=
WEB_JWT_SECRET=
PLEX_TOKEN_KEYS=
"""


def _secrets(tmp_path: Path, env: str | None) -> ConfigurationSecrets:
    """Build the reader over an example file and an env file of the test's own.

    Args:
        tmp_path: Where both files go.
        env: The env file's content, or ``None`` for no env file.

    Returns:
        The reader.
    """
    example = tmp_path / ".env.example"
    example.write_text(_EXAMPLE, encoding="utf-8")
    env_path = tmp_path / ".env"
    if env is not None:
        env_path.write_text(env, encoding="utf-8")
    return ConfigurationSecrets(example_path=example, env_path=env_path, event_bus=EventBus())


def test_each_offered_name_says_whether_it_is_set(tmp_path: Path, actor_with: Callable[..., Actor]) -> None:
    """A value defines a name; an empty one, a quoted empty one and an absent one do not."""
    secrets = _secrets(tmp_path, f'TMDB_API_KEY={_CANARY}\nTVDB_API_KEY=""\n')

    assert secrets.read(actor_with(Right.CONFIGURATION_VIEW)) == [
        SecretState(key="TMDB_API_KEY", defined=True),
        SecretState(key="TVDB_API_KEY", defined=False),
        SecretState(key="OMDB_API_KEY", defined=False),
    ]


def test_with_no_env_file_nothing_is_set(tmp_path: Path, actor_with: Callable[..., Actor]) -> None:
    """The three names left out stay out, and the rest are unset."""
    states = _secrets(tmp_path, None).read(actor_with(Right.CONFIGURATION_VIEW))

    assert [(state.key, state.defined) for state in states] == [
        ("TMDB_API_KEY", False),
        ("TVDB_API_KEY", False),
        ("OMDB_API_KEY", False),
    ]


def test_a_canary_value_is_in_no_answer(
    tmp_path: Path,
    config_dir: Path,
    actor_with: Callable[..., Actor],
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Every read runs with a set canary: no answer, log line or ``app.db`` byte holds it."""
    actor = actor_with(Right.CONFIGURATION_VIEW)
    secrets = _secrets(tmp_path, f"TMDB_API_KEY={_CANARY}\nWEB_JWT_SECRET={_CANARY}\n")
    env_path = tmp_path / ".env"
    store = AppStore(tmp_path / "app.db")
    store.boots.save(ConfigurationBoot(BootProcess.WEB, 1.0, boot_digests(config_dir, env_path)))
    env_path.write_text(f"TMDB_API_KEY={_CANARY}-changed\n", encoding="utf-8")
    restart = ConfigurationRestart(config_dir, env_path=env_path, boots=store.boots)
    files = ConfigurationFiles(config_dir, changed=restart.stale_files)

    answers = [
        secrets.read(actor),
        SettingsCatalogue(config_dir, Environment.DEV).topics(actor),
        files.listing(actor),
        [files.read(actor, entry.name) for entry in files.listing(actor)],
        restart.status(actor),
    ]
    store.close()
    assert not any(_CANARY.encode() in path.read_bytes() for path in tmp_path.glob("app.db*"))

    said = json.dumps(answers, default=dataclasses.asdict) + caplog.text + "".join(capsys.readouterr())
    assert _CANARY not in said


def test_the_secrets_ask_for_configuration_view(tmp_path: Path, actor_with: Callable[..., Actor]) -> None:
    """The narrow rights of ``readSettings`` do not open the secrets."""
    with pytest.raises(AppForbidden):
        _secrets(tmp_path, None).read(actor_with(Right.TRACKERS_VIEW, Right.SYSTEM_VIEW))
