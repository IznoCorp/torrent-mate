"""The write of the secrets: no value is ever read back, in no answer, log, event or commit."""

from __future__ import annotations

import json
import subprocess
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from dotenv import dotenv_values

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.rights import Right
from personalscraper.app.configuration.events import ConfigurationChanged
from personalscraper.app.configuration.secrets import ConfigurationSecrets
from personalscraper.app.errors import AppForbidden, AppValidationError, RefusalCode
from personalscraper.app.idempotency.service import Claimed, IdempotencyService
from personalscraper.app.store.store import AppStore
from personalscraper.conf import envfile
from personalscraper.conf.config_git import commit_config_dir, ensure_config_repo
from personalscraper.core.event_bus import Event, EventBus

#: A value that must appear nowhere but in the env file.
CANARY = "s3cr3t-canary-4b7e"

_EXAMPLE = "TMDB_API_KEY=\nC411_API_KEY=\nWEB_PASSWORD_HASH=\nWEB_JWT_SECRET=\nPLEX_TOKEN_KEYS=\n"
_HELD = "# kept as it is\nTMDB_API_KEY=held\nUNRELATED=1\n"


@pytest.fixture
def env_path(tmp_path: Path) -> Path:
    """Give an env file holding one secret and a comment.

    Args:
        tmp_path: Pytest temp directory.

    Returns:
        Its path.
    """
    path = tmp_path / "env-file"
    path.write_text(_HELD, encoding="utf-8")
    return path


@pytest.fixture
def bus() -> EventBus:
    """Give the bus the secrets are said on.

    Returns:
        A fresh bus.
    """
    return EventBus()


@pytest.fixture
def secrets(tmp_path: Path, env_path: Path, bus: EventBus) -> ConfigurationSecrets:
    """Give the secrets over the test's example and env file.

    Args:
        tmp_path: Pytest temp directory.
        env_path: The env file.
        bus: The bus.

    Returns:
        The service.
    """
    example = tmp_path / "env.example"
    example.write_text(_EXAMPLE, encoding="utf-8")
    return ConfigurationSecrets(example_path=example, env_path=env_path, event_bus=bus, restart_owed=lambda: True)


@pytest.fixture
def writer(actor_with: Callable[..., Actor]) -> Actor:
    """Give an actor who may write the configuration.

    Args:
        actor_with: The actor builder.

    Returns:
        The actor.
    """
    return actor_with(Right.CONFIGURATION_VIEW, Right.CONFIGURATION_WRITE)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[AppStore]:
    """Give a fresh ``app.db``.

    Args:
        tmp_path: Pytest temp directory.

    Yields:
        The store.
    """
    app_store = AppStore(tmp_path / "app.db")
    try:
        yield app_store
    finally:
        app_store.close()


def test_a_value_is_written_and_the_other_lines_are_kept(
    secrets: ConfigurationSecrets, env_path: Path, writer: Actor
) -> None:
    """The named line is written, owner-only; comments and other keys stay."""
    owed = secrets.update(writer, {"C411_API_KEY": CANARY})

    assert owed is True
    assert env_path.read_text(encoding="utf-8") == f"{_HELD}C411_API_KEY={CANARY}\n"
    assert env_path.stat().st_mode & 0o777 == 0o600


def test_a_write_is_said_and_names_nothing(secrets: ConfigurationSecrets, writer: Actor, bus: EventBus) -> None:
    """Another screen reads the secrets again; the event holds no value and no name. A refusal says nothing."""
    said: list[Event] = []
    bus.subscribe(Event, said.append)

    with pytest.raises(AppValidationError):
        secrets.update(writer, {"NOT_A_SECRET": CANARY})
    assert said == []
    secrets.update(writer, {"C411_API_KEY": CANARY})

    (event,) = said
    assert isinstance(event, ConfigurationChanged)
    assert event.file is None
    assert "C411" not in repr(event) and CANARY not in repr(event)


def test_an_empty_value_clears_one(secrets: ConfigurationSecrets, env_path: Path, writer: Actor) -> None:
    """Cleared, the secret reads as not defined, and no empty ``NAME=`` line stays behind."""
    secrets.update(writer, {"TMDB_API_KEY": "", "C411_API_KEY": ""})

    assert env_path.read_text(encoding="utf-8") == "# kept as it is\nUNRELATED=1\n"
    assert "TMDB_API_KEY" not in dotenv_values(env_path)
    assert [state.defined for state in secrets.read(writer) if state.key == "TMDB_API_KEY"] == [False]


@pytest.mark.parametrize("name", ["NOT_A_SECRET", "WEB_JWT_SECRET", "WEB_PASSWORD_HASH", "PLEX_TOKEN_KEYS", CANARY])
def test_a_name_that_is_not_offered_is_refused(
    secrets: ConfigurationSecrets, env_path: Path, writer: Actor, name: str
) -> None:
    """422 ``secret.unknown``, nothing written, the name not echoed: it may be a value typed in the wrong box."""
    with pytest.raises(AppValidationError) as refused:
        secrets.update(writer, {"TMDB_API_KEY": "new", name: CANARY})

    assert refused.value.code is RefusalCode.SECRET_UNKNOWN
    assert refused.value.params == {}
    assert CANARY not in refused.value.detail
    assert env_path.read_text(encoding="utf-8") == _HELD


@pytest.mark.parametrize(
    "value",
    [
        f"{CANARY}\nWEB_JWT_SECRET=forged",
        f"{CANARY}\r",
        f"{CANARY}\x00",
        f" {CANARY}",
        f"{CANARY} # comment",
        f'"{CANARY}"',
        f"'{CANARY}",
        f"{CANARY}${{HOME}}",
        # A lone surrogate is valid JSON and cannot be encoded: the write's error would hold the whole file.
        f"{CANARY}\ud800",
    ],
)
def test_a_value_the_env_file_cannot_hold_as_typed_is_refused(
    secrets: ConfigurationSecrets, env_path: Path, writer: Actor, value: str
) -> None:
    """422 ``secret.invalid`` for a control character, or a value that would be read back otherwise."""
    with pytest.raises(AppValidationError) as refused:
        secrets.update(writer, {"C411_API_KEY": value})

    assert refused.value.code is RefusalCode.SECRET_INVALID
    assert refused.value.params == {"key": "C411_API_KEY"}
    assert CANARY not in refused.value.detail
    assert env_path.read_text(encoding="utf-8") == _HELD


def test_a_value_with_punctuation_is_read_back_as_typed(
    secrets: ConfigurationSecrets, env_path: Path, writer: Actor
) -> None:
    """A password's punctuation is not a reason to refuse it."""
    value = "p#ss=w$rd!&%/\\ two words"

    secrets.update(writer, {"C411_API_KEY": value})

    assert dotenv_values(env_path)["C411_API_KEY"] == value


def test_two_writes_at_once_keep_both_keys(
    secrets: ConfigurationSecrets, env_path: Path, writer: Actor, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each write rewrites the whole file: one at a time, or one drops the other's key."""
    write = envfile.atomic_write_text

    def slow(*args: Any, **kwargs: Any) -> None:
        # Held between the read of the file and its replacement.
        time.sleep(0.2)
        write(*args, **kwargs)

    monkeypatch.setattr(envfile, "atomic_write_text", slow)
    with ThreadPoolExecutor(max_workers=2) as pool:
        writes = [
            pool.submit(secrets.update, writer, {key: value})
            for key, value in (("C411_API_KEY", "one"), ("TMDB_API_KEY", "two"))
        ]
        # Read each outcome: without the lock the two share a temporary file, and one write can
        # fail while the other leaves both keys behind.
        for write_done in writes:
            write_done.result()

    held = dotenv_values(env_path)
    assert (held.get("C411_API_KEY"), held.get("TMDB_API_KEY")) == ("one", "two")


def test_the_value_is_nowhere_but_in_the_env_file(
    secrets: ConfigurationSecrets,
    writer: Actor,
    config_dir: Path,
    store: AppStore,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The canary is searched in the answers, the log, the idempotency store and the directory's git."""
    for variable in ("GIT_AUTHOR_NAME", "GIT_COMMITTER_NAME"):
        monkeypatch.setenv(variable, "Test")
    for variable in ("GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL"):
        monkeypatch.setenv(variable, "test@example.invalid")
    caplog.set_level("DEBUG")
    idempotency = IdempotencyService(store, key_path=tmp_path / "idempotency.key")
    body = json.dumps({"C411_API_KEY": CANARY}).encode()
    claim = idempotency.claim(
        writer.account_id, "k1", "PUT /config/secrets", idempotency.fingerprint("PUT", "/config/secrets", "", body)
    )
    assert isinstance(claim, Claimed)

    owed = secrets.update(writer, {"C411_API_KEY": CANARY})
    answer = json.dumps({"restartRequired": owed}).encode()
    idempotency.complete(claim, 200, answer, "application/json")
    read = secrets.read(writer)
    assert ensure_config_repo(config_dir) and commit_config_dir(config_dir, writer.account_id)

    assert CANARY not in answer.decode()
    assert CANARY not in repr(read)
    assert CANARY not in caplog.text
    assert not any(CANARY.encode() in path.read_bytes() for path in tmp_path.glob("app.db*"))
    history = subprocess.run(
        ["git", "-C", str(config_dir), "log", "-p"], capture_output=True, text=True, check=True
    ).stdout
    assert history
    assert CANARY not in history


def test_a_reader_cannot_write_a_secret(
    secrets: ConfigurationSecrets, env_path: Path, actor_with: Callable[..., Actor]
) -> None:
    """``configuration.view`` writes nothing."""
    with pytest.raises(AppForbidden):
        secrets.update(actor_with(Right.CONFIGURATION_VIEW), {"C411_API_KEY": CANARY})

    assert env_path.read_text(encoding="utf-8") == _HELD
