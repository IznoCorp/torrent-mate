"""The configuration files read: the list, one file's content, and the names that are refused."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from pathlib import Path

import pytest

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.rights import Right
from personalscraper.app.configuration.files import ConfigurationFiles, FileEntry
from personalscraper.app.errors import AppForbidden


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
