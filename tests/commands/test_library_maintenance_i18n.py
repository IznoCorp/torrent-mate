"""The analyze, reconcile and keep-best-copy outputs the maintenance names speak both languages.

The English column is today's text where the site already held words; where it printed an identifier
(a check name, a Plex outcome code) it is the words that replace the identifier.
"""

from __future__ import annotations

import io
import sqlite3
from unittest.mock import patch

import pytest
from rich.console import Console

from personalscraper.app.library.copies import GroupReport, PlexOutcome
from personalscraper.cli_state import state
from personalscraper.commands.library.audit import _print_reconcile_rich
from personalscraper.commands.library.keep_best_copy import _print
from personalscraper.i18n import Language, use_language
from tests.commands._e2e_helpers import make_synthetic_db, make_test_config_with_db, run_cli, seed_disk
from tests.commands.test_library_analyze_e2e import _seed_analyze_item

_PATCH_LOAD_CONFIG = "personalscraper.conf.loader.load_config"
_LANGUAGES = pytest.mark.parametrize("language", [Language.EN, Language.FR])


@_LANGUAGES
def test_analyze_words_a_file_with_no_codec(tmp_path, test_config, language) -> None:
    """A file whose codec the index does not hold is counted under the language's « unknown ».

    Args:
        tmp_path: The test's folder.
        test_config: The shared test configuration.
        language: The language the process speaks.
    """
    db_path = make_synthetic_db(tmp_path)
    cfg = make_test_config_with_db(test_config, db_path)
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA foreign_keys=ON")
    disk_id = seed_disk(conn, "drive_a", tmp_path / "drive_a")
    _seed_analyze_item(
        conn, disk_id, tmp_path / "drive_a", title="No Codec (2024)", category_id="movies", kind="movie", video_codec=""
    )
    conn.close()

    with use_language(language), patch(_PATCH_LOAD_CONFIG, return_value=cfg):
        result = run_cli(["library-analyze", "--from-index"])

    assert result.exit_code == 0, result.output
    assert ("unknown=1" if language is Language.EN else "inconnu=1") in result.output


_SAMPLES = {
    "dispatch_path_missing_sample": ("Items with a missing dispatch path", "Éléments au chemin de dispatch manquant"),
    "release_orphans_sample": ("Orphan releases", "Releases orphelines"),
    "season_count_drift_sample": (
        "Seasons whose episode count drifts",
        "Saisons dont le nombre d'épisodes diverge",
    ),
    "items_without_files_sample": ("Items without files", "Éléments sans fichier"),
    "path_missing_sample": ("Missing paths", "Chemins manquants"),
}


@_LANGUAGES
def test_reconcile_words_each_sample_by_its_check(language) -> None:
    """Each of the five samples is headed by its check's words, not by the check's identifier.

    Args:
        language: The language the process speaks.
    """
    payload: dict[str, object] = {"total_findings": 5, **{key: [1, 2] for key in _SAMPLES}}
    out = io.StringIO()
    with use_language(language), patch.dict(state, {"console": Console(file=out, width=200, markup=True)}):
        _print_reconcile_rich(payload)
    printed = out.getvalue()
    index = 0 if language is Language.EN else 1
    suffix = "(sample 2):" if language is Language.EN else "(échantillon de 2) :"
    for key, words in _SAMPLES.items():
        assert f"{words[index]} {suffix}" in printed, key
        assert key.removesuffix("_sample") + " " + suffix not in printed


_PLEX = {
    PlexOutcome.REFRESHED: ("refreshed", "actualisé"),
    PlexOutcome.FAILED: ("failed", "échec"),
    PlexOutcome.NOT_CONFIGURED: ("not configured", "non configuré"),
    PlexOutcome.NOT_NEEDED: ("not needed", "inutile"),
    PlexOutcome.FOLLOWING: ("told apart", "prévenu à part"),  # french-ok: the command's rendered French
    PlexOutcome.TRASH_KEPT: ("trash kept", "corbeille conservée"),
}


@pytest.mark.parametrize("outcome", list(PlexOutcome))
@_LANGUAGES
def test_keep_best_copy_words_how_plex_was_told(capsys, language, outcome) -> None:
    """The Plex line says the outcome in words, in the process's language.

    Args:
        capsys: The pytest fixture.
        language: The language the process speaks.
        outcome: How Plex was told.
    """
    group = GroupReport(
        provider="tmdb",
        provider_id="1",
        item_id=1,
        title="Title",
        reason=None,
        detail=None,
        copies=(),
        plex=outcome,
    )
    with use_language(language):
        _print([group], apply=True, count=0)
    english, french = _PLEX[outcome]
    expected = f"  Plex: {english}" if language is Language.EN else f"  Plex : {french}"
    assert expected in capsys.readouterr().out.splitlines()
