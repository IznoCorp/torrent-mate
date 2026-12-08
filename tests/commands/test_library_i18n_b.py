"""The library analysis and maintenance commands word their output through the translation layer.

Each representative line is the catalogue's, looked up per language, not an inline literal, and the two
languages read differently.
"""

from __future__ import annotations

import re
from pathlib import Path
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from personalscraper.cli import app
from personalscraper.conf.models.config import Config
from personalscraper.i18n import Language, format_decimal, t, use_language
from personalscraper.maintenance.disk_cleaner import CleanResult
from tests.commands._e2e_helpers import make_synthetic_db, make_test_config_with_db, run_cli

runner = CliRunner()


@pytest.mark.parametrize("language", [Language.FR, Language.EN])
def test_analyze_invalid_sort_line_comes_from_the_catalogue(language: Language) -> None:
    """``library-recommend --sort bogus`` prints ``analyze.invalid_sort`` in the current language."""
    with use_language(language):
        result = runner.invoke(app, ["library-recommend", "--sort", "bogus"])
        expected = t("cli_library.analyze.invalid_sort", value="bogus", valid="codec, priority, size")
    assert result.exit_code == 1
    assert expected in result.output


@pytest.mark.parametrize("language", [Language.FR, Language.EN])
def test_maintenance_clean_exclusive_line_comes_from_the_catalogue(language: Language) -> None:
    """``library-clean --dry-run --apply`` prints ``maintenance.clean_exclusive`` in the current language."""
    with use_language(language):
        result = runner.invoke(app, ["library-clean", "--dry-run", "--apply"])
        expected = t("cli_library.maintenance.clean_exclusive")
    assert result.exit_code == 1
    assert expected in result.output


@pytest.mark.parametrize(
    ("language", "size"),
    [
        (Language.FR, "(0,0 Mo"),  # french-ok: rendered output
        (Language.EN, "(0.0 MB"),
    ],
)
@pytest.mark.parametrize("argv", [["library-clean"], ["library-clean", "--apply"]])
def test_maintenance_clean_size_takes_the_languages_decimal_mark(
    argv: list[str], language: Language, size: str, tmp_path: Path, test_config: Config
) -> None:
    """The size ``library-clean`` frees, or would, is written with the language's decimal mark."""
    cfg = make_test_config_with_db(test_config, make_synthetic_db(tmp_path))
    with use_language(language), patch("personalscraper.conf.loader.load_config", return_value=cfg):
        result = run_cli(argv)
    assert result.exit_code == 0, result.output
    assert size in re.sub(r"\x1b\[[0-9;]*m", "", result.output)


@pytest.mark.parametrize("language", [Language.FR, Language.EN])
@pytest.mark.parametrize(("count", "form", "wrong_form"), [(1, "one", "other"), (2, "other", "one")])
@pytest.mark.parametrize(
    ("argv", "key", "label"),
    [(["library-clean"], "would_delete", "dry_run_label"), (["library-clean", "--apply"], "deleted", "deleted_label")],
)
def test_maintenance_clean_counts_one_entry_in_the_singular(
    argv: list[str],
    key: str,
    label: str,
    count: int,
    form: str,
    wrong_form: str,
    language: Language,
    tmp_path: Path,
    test_config: Config,
) -> None:
    """The summary of ``library-clean`` agrees with the number of entries it deletes, or would."""
    cfg = make_test_config_with_db(test_config, make_synthetic_db(tmp_path))
    cleaned = CleanResult(dry_run="--apply" not in argv, deleted_count=count)
    with (
        use_language(language),
        patch("personalscraper.conf.loader.load_config", return_value=cfg),
        patch("personalscraper.maintenance.disk_cleaner.clean_library", return_value=cleaned),
    ):
        result = run_cli(argv)
        words = {"label": t(f"cli_library.maintenance.{label}"), "count": count, "size": format_decimal(0)}
        expected = t(f"cli_library.maintenance.{key}_{form}", **words)
        refused = t(f"cli_library.maintenance.{key}_{wrong_form}", **words)
    assert result.exit_code == 0, result.output
    output = re.sub(r"\x1b\[[0-9;]*m", "", result.output)
    assert expected in output
    assert refused not in output


def test_analyze_and_maintenance_lines_differ_between_the_languages() -> None:
    """The same invocations print French text under FR and English text under EN."""
    invocations = [
        (["library-recommend", "--sort", "bogus"], "cli_library.analyze.invalid_sort"),
        (["library-clean", "--dry-run", "--apply"], "cli_library.maintenance.clean_exclusive"),
    ]
    for argv, key in invocations:
        printed = {}
        for language in (Language.FR, Language.EN):
            with use_language(language):
                printed[language] = runner.invoke(app, argv).output
        assert printed[Language.FR] != printed[Language.EN], key
        for language in (Language.FR, Language.EN):
            line = t(key, language=language, value="bogus", valid="codec, priority, size")
            assert line in printed[language], (key, language)
