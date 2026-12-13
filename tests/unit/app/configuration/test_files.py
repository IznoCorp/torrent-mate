"""The configuration files read: the list, one file's content, and the names that are refused."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from pathlib import Path

import json5
import pytest

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.rights import Right
from personalscraper.app.configuration.catalogue import SettingsCatalogue
from personalscraper.app.configuration.files import ConfigurationFiles, FileEntry
from personalscraper.app.errors import AppForbidden
from personalscraper.conf.environment import Environment
from personalscraper.conf.loader import ConfigConflictError, ConfigLoadError, ConfigValidationError


def _files(config_dir: Path, changed: frozenset[str] = frozenset()) -> ConfigurationFiles:
    """Build the reader over one directory.

    Args:
        config_dir: The configuration directory.
        changed: The files a restart is owed for.

    Returns:
        The reader.
    """
    return ConfigurationFiles(config_dir, changed=lambda: changed)


def test_the_list_names_the_master_the_overlays_and_local(config_dir: Path, actor_with: Callable[..., Actor]) -> None:
    """Every file the loader reads, by its name without extension, with whether it changed."""
    (config_dir / "local.json5").write_text("{ web: { port: 9000 } }", encoding="utf-8")

    entries = _files(config_dir, frozenset({"tracker"})).listing(actor_with(Right.CONFIGURATION_VIEW))

    names = [entry.name for entry in entries]
    assert names[0] == "config"
    assert names[-1] == "local"
    assert len(names) == len(list(config_dir.glob("*.json5")))
    assert FileEntry(name="tracker", changed=True) in entries
    assert FileEntry(name="paths", changed=False) in entries


@pytest.mark.parametrize("name", ["web", "web.json5"])
def test_one_file_answers_its_values_digest_and_shadowed_keys(
    config_dir: Path, actor_with: Callable[..., Actor], name: str
) -> None:
    """A file is named with or without its extension, and answered under the name asked."""
    (config_dir / "local.json5").write_text("{ web: { port: 9000 } }", encoding="utf-8")

    content = _files(config_dir).read(actor_with(Right.CONFIGURATION_VIEW), name)

    assert content is not None
    assert content.name == name
    assert content.values["web"]["port"] != 9000
    assert content.digest == hashlib.sha256((config_dir / "web.json5").read_bytes()).hexdigest()
    assert content.shadowed_keys == ("web",)


@pytest.mark.parametrize("name", ["../config/paths", "/etc/hosts", "stray", "stray.json5", ".env", ""])
def test_a_name_the_environment_does_not_declare_answers_nothing(
    config_dir: Path, actor_with: Callable[..., Actor], name: str
) -> None:
    """No path comes from the request: a file outside the declared ones is not read."""
    (config_dir / "stray.json5").write_text("{ stray: 1 }", encoding="utf-8")

    assert _files(config_dir).read(actor_with(Right.CONFIGURATION_VIEW), name) is None


def test_the_files_ask_for_configuration_view(config_dir: Path, actor_with: Callable[..., Actor]) -> None:
    """The narrow rights of ``readSettings`` do not open the files."""
    actor = actor_with(Right.TRACKERS_VIEW, Right.SYSTEM_VIEW)

    with pytest.raises(AppForbidden):
        _files(config_dir).listing(actor)
    with pytest.raises(AppForbidden):
        _files(config_dir).read(actor, "paths")


def _as_a_directory(path: Path) -> None:
    """Replace a file by a directory of its name.

    Args:
        path: The file.
    """
    path.unlink()
    path.mkdir()


@pytest.mark.parametrize(
    ("damage", "error"),
    [
        pytest.param(lambda path: path.unlink(), ConfigLoadError, id="missing"),
        pytest.param(_as_a_directory, ConfigLoadError, id="a directory"),
        pytest.param(lambda path: path.write_text("{ tracker: "), ConfigValidationError, id="broken"),
        pytest.param(lambda path: path.write_text("{ web: {} }"), ConfigConflictError, id="a key held twice"),
    ],
)
def test_a_directory_the_loader_refuses_is_refused_by_every_read(
    config_dir: Path,
    actor_with: Callable[..., Actor],
    damage: Callable[[Path], object],
    error: type[Exception],
) -> None:
    """A declared overlay is not optional: no read answers defaults in its place."""
    damage(config_dir / "tracker.json5")
    actor = actor_with(Right.CONFIGURATION_VIEW)

    with pytest.raises(error):
        SettingsCatalogue(config_dir, Environment.DEV).topics(actor)
    with pytest.raises(error):
        _files(config_dir).listing(actor)
    with pytest.raises(error):
        _files(config_dir).read(actor, "paths")


def test_the_digest_is_of_the_bytes_the_values_came_from(
    config_dir: Path, actor_with: Callable[..., Actor], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A write landing right after the parse changes neither the values nor their digest."""
    path = config_dir / "web.json5"
    path.write_text("{ web: { port: 1111 } }", encoding="utf-8")
    first = path.read_bytes()

    def rewriting(parse: Callable[..., object]) -> Callable[..., object]:
        """Wrap a JSON5 parser so the file is rewritten as soon as it was parsed.

        Args:
            parse: The parser.

        Returns:
            The wrapper.
        """

        def parsed(*args: object, **kwargs: object) -> object:
            """Parse, then write over ``web.json5`` when it was the one parsed.

            Args:
                *args: The parser's arguments.
                **kwargs: The parser's keyword arguments.

            Returns:
                What the parser answered.
            """
            answer = parse(*args, **kwargs)
            if isinstance(answer, dict) and "web" in answer:
                path.write_text("{ web: { port: 2222 } }", encoding="utf-8")
            return answer

        return parsed

    monkeypatch.setattr(json5, "load", rewriting(json5.load))
    monkeypatch.setattr(json5, "loads", rewriting(json5.loads))

    content = _files(config_dir).read(actor_with(Right.CONFIGURATION_VIEW), "web")

    assert content is not None
    assert content.values == {"web": {"port": 1111}}
    assert content.digest == hashlib.sha256(first).hexdigest()
