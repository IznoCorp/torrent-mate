"""A maintenance command's result reaches the interface whole, and every one of its fields has words there.

WHAT IT PAYS FOR. « Lancer à blanc » printed ``{"dry_run": true, "older_than_days": 30, …}`` to the operator, and the
commands that go through the Rich console printed a Python representation folded at 80 columns, which nothing can read
back (played on dev, 2026-12-26).

WHAT MAKES IT NON-VACUOUS. The fields are read in the commands themselves: from the statistics they project, and from
the dictionaries their sources print. A field added to a command without its words fails here.
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path
from typing import Any

import pytest

from personalscraper.cli_helpers.output import emit
from personalscraper.cli_state import state
from personalscraper.commands.library._trial import emit_with_trial
from personalscraper.commands.library.dedup_titles import DedupTitlesStats
from personalscraper.commands.library.fix_canonical_provider import FixCanonicalProviderStats
from personalscraper.commands.library.fix_nfo import FixNfoStats
from personalscraper.commands.library.fix_orphan_files import FixOrphanFilesStats
from personalscraper.commands.library.fix_season_counts import FixSeasonCountsStats

ROOT = Path(__file__).resolve().parents[2]
LIBRARY = ROOT / "personalscraper" / "commands" / "library"
INDEXER = ROOT / "personalscraper" / "indexer" / "commands"

#: The sources that print a dictionary of their own as their result.
PRINTED = [
    LIBRARY / "gc.py",
    LIBRARY / "scan.py",
    LIBRARY / "idless.py",
    LIBRARY / "remove_phantom_rows.py",
    LIBRARY / "merge_duplicate_items.py",
    LIBRARY / "retire_ghost_items.py",
    LIBRARY / "duplicates_by_id.py",
    INDEXER / "repair.py",
    INDEXER / "scan.py",
    INDEXER / "query.py",
    LIBRARY / "analyze.py",
    LIBRARY / "audit.py",
    LIBRARY / "maintenance.py",
    LIBRARY / "keep_best_copy.py",
    LIBRARY / "fix_nfo_language.py",
    LIBRARY / "name_subtitles.py",
    LIBRARY / "recategorize.py",
    LIBRARY / "doctor.py",
    ROOT / "personalscraper" / "commands" / "follow_duplicates.py",
    ROOT / "personalscraper" / "commands" / "follows_reproject.py",
]
PRINTERS = {"emit", "emit_with_trial", "dumps", "print_payload"}
#: The functions that build a result for the interface and return it.
BUILDERS = {"_report_facts", "_reconcile_counts", "for_interface"}


def _keys(node: ast.Dict) -> set[str]:
    """Reads the literal keys of a dictionary, both branches of a conditional one.

    Args:
        node: The dictionary.

    Returns:
        Its keys, not those of what it nests.
    """
    found: set[str] = set()
    for key in node.keys:
        branches = [key.body, key.orelse] if isinstance(key, ast.IfExp) else [key]
        found |= {one.value for one in branches if isinstance(one, ast.Constant) and isinstance(one.value, str)}
    return found


def printed_keys(source: Path) -> set[str]:
    """Reads the fields a source prints as a result.

    Args:
        source: The Python file.

    Returns:
        The keys of the dictionaries it hands to a printer, given in place or by a name.
    """
    found: set[str] = set()
    for scope in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
        if not isinstance(scope, ast.FunctionDef):
            continue
        named: dict[str, list[ast.Dict]] = {}
        for node in ast.walk(scope):
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Dict):
                for target in node.targets:
                    named.setdefault(getattr(target, "id", ""), []).append(node.value)
        if scope.name in BUILDERS:
            for node in ast.walk(scope):
                if isinstance(node, ast.Return) and isinstance(node.value, ast.Dict):
                    found |= _keys(node.value)
        for call in ast.walk(scope):
            if not isinstance(call, ast.Call) or not call.args:
                continue
            name = call.func.attr if isinstance(call.func, ast.Attribute) else getattr(call.func, "id", "")
            # A command that hands a renderer words its result itself.
            if name not in PRINTERS or any(one.arg == "rich_renderer" for one in call.keywords):
                continue
            payload = call.args[0]
            for one in [payload] if isinstance(payload, ast.Dict) else named.get(getattr(payload, "id", ""), []):
                found |= _keys(one)
    return found


def every_field() -> set[str]:
    """Reads every field a maintenance command prints without wording it.

    Returns:
        The fields.
    """
    fields: set[str] = set()
    for source in PRINTED:
        fields |= printed_keys(source)
    for apply in (True, False):
        for stats in (
            DedupTitlesStats(),
            FixCanonicalProviderStats(),
            FixNfoStats(),
            FixOrphanFilesStats(),
            FixSeasonCountsStats(),
        ):
            fields |= set(stats.to_cli_json(apply=apply))
    # The counts `library-backfill-ids` and `library-catalogue-refresh` copy from their app service's result.
    fields |= {"items_scanned", "items_updated", "items_skipped", "items_failed", "ids_added_count"}
    fields |= {"ratings_added_count", "refreshed", "failed", "skipped", "remaining"}
    return fields


#: The fields the interface reads and never prints: the outcome, or the run's page, already says them.
UNSAID = {"dry_run", "apply", "status", "mode", "scan_run_id", "rebuild", "no_enqueue"}
#: The one field drawn as a list of its own, each check by its name.
UNSAID |= {"checks"}


@pytest.mark.parametrize("language", ["fr", "en"])
def test_every_field_a_command_prints_has_words(language: str) -> None:
    """No field of a result reaches a person by its name in the code."""
    resource = json.loads((ROOT / f"webui/design/src/i18n/{language}.json").read_text(encoding="utf-8"))
    words = resource["panels"]["maintenance"]["result"]["fields"]
    fields = every_field()
    assert {"checks", "recommendations", "files_not_found", "problems", "would_link", "largest"} <= fields
    assert {"rows_to_delete", "repair_would_drain", "ghost_items", "would_retire", "nfo_unreadable"} <= fields
    assert fields - UNSAID - set(words) == set()
    trial = resource["panels"]["maintenance"]["result"]["trial"]
    assert set(trial) <= fields, "a trial's words name a field no command prints"


@pytest.fixture
def console(monkeypatch: pytest.MonkeyPatch) -> None:
    """The readable format on an 80-column Rich console, as the worker's child holds it."""
    from rich.console import Console

    monkeypatch.setitem(state, "format", "rich")
    monkeypatch.setitem(state, "console", Console(width=80))


PAYLOAD: dict[str, Any] = {"apply": False, "rows": [{"title": f"Un titre assez long {n}", "id": n} for n in range(9)]}


@pytest.mark.usefixtures("console")
@pytest.mark.parametrize("printer", [emit, lambda payload: emit_with_trial(payload, [])], ids=["emit", "trial"])
def test_the_interface_receives_the_result_on_one_line(
    printer: Any, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A run asked from the interface prints what a reader can parse; the terminal keeps its rendering."""
    monkeypatch.setenv("PERSONALSCRAPER_RUN_UID", "run-1")
    printer(PAYLOAD)
    line, rest = capsys.readouterr().out.split("\n", 1)
    assert (json.loads(line), rest) == (PAYLOAD, "")

    monkeypatch.delenv("PERSONALSCRAPER_RUN_UID")
    printer(PAYLOAD)
    assert len(capsys.readouterr().out.splitlines()) > 1


@pytest.mark.parametrize("language", ["fr", "en"])
def test_every_check_of_the_diagnosis_has_words(language: str) -> None:
    """A check is named and its finding said, never its code nor the server's own sentence."""
    source = (LIBRARY / "doctor.py").read_text(encoding="utf-8")
    checks = set(re.findall(r'name="(\w+)"', source))
    resource = json.loads((ROOT / f"webui/design/src/i18n/{language}.json").read_text(encoding="utf-8"))
    words = resource["panels"]["maintenance"]["result"]["check"]
    assert len(checks) == 16
    assert set(words) == checks
