"""The failures the indexer commands print come from the catalogue, in French and in English."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from personalscraper.core.event_bus import EventBus
from personalscraper.i18n import Language, t, t_code, use_language
from personalscraper.indexer.cli import library_index_command, library_search_command, library_verify_command
from personalscraper.indexer.db import IndexerLockError
from personalscraper.indexer.failures import IndexerFailure
from tests.indexer.test_cli import _PATCH_LOAD_CONFIG, _PATCH_RESOLVE_PATH, _make_config

_LANGUAGES = [Language.FR, Language.EN]


def _config_patches(tmp_path: Path):
    """The two loader patches every indexer command reads its configuration through."""
    cfg = _make_config(tmp_path)
    return (
        patch(_PATCH_RESOLVE_PATH, return_value=Path("/fake/config.json5")),
        patch(_PATCH_LOAD_CONFIG, return_value=cfg),
    )


@pytest.mark.parametrize("language", _LANGUAGES)
def test_index_unknown_disk_is_worded_in_the_language(
    language: Language, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``library-index --disk X`` names the missing label in the catalogue's words, exit 2."""
    resolve, load = _config_patches(tmp_path)
    with resolve, load, use_language(language):
        rc = library_index_command(mode="full", disk="UnknownDisk", event_bus=EventBus())
    assert rc == 2
    expected = t_code("cli_failures", IndexerFailure.NO_SUCH_DISK, language=language, label="UnknownDisk")
    assert expected + "\n" in capsys.readouterr().err


@pytest.mark.parametrize("language", _LANGUAGES)
def test_verify_unknown_disk_is_worded_in_the_language(
    language: Language, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``library-verify --disk X`` words the same failure the same way, exit 2."""
    resolve, load = _config_patches(tmp_path)
    with resolve, load, use_language(language):
        rc = library_verify_command(disk="UnknownDisk", event_bus=EventBus())
    assert rc == 2
    expected = t_code("cli_failures", IndexerFailure.NO_SUCH_DISK, language=language, label="UnknownDisk")
    assert expected + "\n" in capsys.readouterr().err


@pytest.mark.parametrize("language", _LANGUAGES)
def test_index_locked_is_worded_in_the_language(
    language: Language, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A writer lock held by another process prints the lock words, exit 1."""
    resolve, load = _config_patches(tmp_path)
    with (
        resolve,
        load,
        patch("personalscraper.indexer.db.indexer_lock", side_effect=IndexerLockError(pid=12345)),
        use_language(language),
    ):
        rc = library_index_command(mode="quick", event_bus=EventBus())
    assert rc == 1
    expected = t_code("cli_failures", IndexerFailure.LOCK_HELD, language=language, pid=12345)
    assert expected + "\n" in capsys.readouterr().err


@pytest.mark.parametrize("language", _LANGUAGES)
def test_index_corrupt_database_is_worded_in_the_language(
    language: Language, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A malformed library database prints the corrupt words with both paths, exit 1."""
    (tmp_path / "library.db").write_text("this is not a sqlite database")
    resolve, load = _config_patches(tmp_path)
    with resolve, load, use_language(language):
        rc = library_index_command(mode="quick", event_bus=EventBus())
    assert rc == 1
    err = capsys.readouterr().err
    assert str(tmp_path / "library.db") in err
    assert t("cli_failures.corrupt", language=language, db_path="X", quarantine_path="Y").split("X")[0] in err


@pytest.mark.parametrize("language", _LANGUAGES)
def test_search_invalid_query_is_worded_in_the_language(
    language: Language, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A query the parser refuses prints the catalogue's sentence around the parser's diagnostic, exit 2."""
    resolve, load = _config_patches(tmp_path)
    with resolve, load, use_language(language):
        rc, _rows = library_search_command("year:abc", event_bus=EventBus())
    assert rc == 2
    err = capsys.readouterr().err
    assert t("cli_failures.query_invalid", language=language, error="").strip() in err
    assert "year" in err


@pytest.mark.parametrize("language", _LANGUAGES)
def test_info_providers_registry_config_is_worded_in_the_language(
    language: Language, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A provider configuration the registry refuses prints the catalogue's sentence around its issues."""
    from personalscraper.api.metadata.registry import RegistryConfigError
    from tests.commands._e2e_helpers import run_cli

    def _refuse(*_args: object, **_kwargs: object) -> None:
        raise RegistryConfigError([])

    monkeypatch.setattr("personalscraper.api.metadata.registry.ProviderRegistry", _refuse)
    with use_language(language):
        result = run_cli(["info", "providers"])
    assert result.exit_code != 0
    assert t("cli_failures.registry_config", language=language, error="").strip() in result.stderr
