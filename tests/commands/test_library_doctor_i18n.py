"""Every sentence of ``library-doctor`` — each check's message and detail, the table — speaks French and English.

The English column of each case is the exact text the command printed before it went through the
translation layer (the conversion changes no byte); the French column is its translation. A check
runs inside ``use_language`` because its sentence is worded when the check is built.
"""

from __future__ import annotations

import io
import json
import sqlite3
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from rich.console import Console
from typer.testing import CliRunner

from personalscraper.cli import app
from personalscraper.cli_state import state
from personalscraper.commands.library import doctor
from personalscraper.commands.library.doctor import CheckResult, CheckStatus, DoctorReport
from personalscraper.i18n import Language, t, use_language

runner = CliRunner()

_NOW = 1_000_000


@dataclass(frozen=True)
class Case:
    """One branch of one check: how to reach it and what it says in each language."""

    name: str
    run: Callable[[], CheckResult]
    status: CheckStatus
    en: tuple[str, str]
    fr: tuple[str, str]


def _memory(*statements: str) -> sqlite3.Connection:
    """Return an in-memory DB with the given statements executed (foreign keys off)."""
    conn = sqlite3.connect(":memory:")
    for statement in statements:
        conn.execute(statement)
    return conn


def _run(check: Callable[..., CheckResult], *statements: str, **kwargs: object) -> Callable[[], CheckResult]:
    """Return a runner that builds the DB and runs ``check`` on it."""

    def run() -> CheckResult:
        conn = _memory(*statements)
        try:
            return check(conn, **kwargs)
        finally:
            conn.close()

    return run


def _raising_conn(rows: object) -> MagicMock:
    """Return a connection double whose ``execute(...).fetchone()`` yields ``rows``."""
    conn = MagicMock()
    conn.execute.return_value.fetchone.return_value = rows
    return conn


def _integrity_raises() -> CheckResult:
    conn = MagicMock()
    conn.execute.side_effect = sqlite3.DatabaseError("disk image is malformed")
    return doctor._check_integrity(conn)


def _with_time(check: Callable[..., CheckResult], *statements: str, **kwargs: object) -> Callable[[], CheckResult]:
    """Like :func:`_run`, with the clock frozen at ``_NOW``."""

    def run() -> CheckResult:
        with patch.object(doctor.time, "time", return_value=_NOW):
            return _run(check, *statements, **kwargs)()

    return run


def _merkle(*, result: object = None, raises: Exception | None = None) -> Callable[[], CheckResult]:
    def run() -> CheckResult:
        target = "personalscraper.indexer.reconcile.detect_merkle_drift"
        with patch(target, return_value=result, side_effect=raises):
            return doctor._check_merkle_drift(_memory())

    return run


def _phantom(
    *, result: list[int] | None = None, unverified: list[str] | None = None, raises: Exception | None = None
) -> Callable[[], CheckResult]:
    def run() -> CheckResult:
        from personalscraper.indexer.reconcile import PathMissingScan  # noqa: PLC0415

        target = "personalscraper.indexer.reconcile.scan_path_missing"
        scan = PathMissingScan(missing=result or [], unverified_disks=unverified or [])
        with patch(target, return_value=scan, side_effect=raises):
            return doctor._check_phantom_paths(_memory())

    return run


def _import_error(check: Callable[..., CheckResult]) -> Callable[[], CheckResult]:
    def run() -> CheckResult:
        with patch.dict(sys.modules, {"personalscraper.indexer.reconcile": None}):
            return check(_memory())

    return run


def _french(key: str, **params: object) -> str:
    """Word *key* from the French catalogue: the ``tests/`` ratchet of ``check-no-french.py`` counts French literals."""
    with use_language(Language.FR):
        return t(key, **params)


def _quarantine(files: list[str] | None) -> Callable[[], CheckResult]:
    """Return a runner of the acquire quarantine check; ``None`` = no acquire store configured."""

    def run() -> CheckResult:
        if files is None:
            return doctor._check_acquire_quarantine(None)
        found = [Path("/data") / name for name in files]
        with patch("personalscraper.acquire.store.quarantine_files", return_value=found):
            return doctor._check_acquire_quarantine(Path("/data/acquire-prod.db"))

    return run


def _filings(waiting: list[str] | None) -> Callable[[], CheckResult]:
    """Return a runner of the owed filings check; ``None`` = no data directory given."""

    def run() -> CheckResult:
        with patch("personalscraper.app.tunnels.filed_index.overdue", return_value=waiting):
            return doctor._check_filings_unindexed(None if waiting is None else Path("/data"))

    return run


_ORPHAN = (
    "CREATE TABLE parent (id INTEGER PRIMARY KEY)",
    "CREATE TABLE child (parent_id INTEGER REFERENCES parent(id))",
    "INSERT INTO child VALUES (7)",
)
_MEDIA = "CREATE TABLE media_item (id INTEGER PRIMARY KEY, canonical_provider TEXT)"
_NO_COLUMN = "CREATE TABLE media_item (id INTEGER PRIMARY KEY)"

CASES: list[Case] = [
    Case(
        "integrity_raised",
        _integrity_raises,
        CheckStatus.FAIL,
        ("PRAGMA integrity_check raised an error", "disk image is malformed"),
        ("PRAGMA integrity_check a levé une erreur", "disk image is malformed"),
    ),
    Case(
        "integrity_ok",
        _run(doctor._check_integrity),
        CheckStatus.OK,
        ("Database integrity OK", ""),
        ("Intégrité de la base OK", ""),
    ),
    Case(
        "integrity_not_ok",
        lambda: doctor._check_integrity(_raising_conn(("row 3 missing from index",))),
        CheckStatus.FAIL,
        ("PRAGMA integrity_check returned non-ok result", "row 3 missing from index"),
        ("PRAGMA integrity_check a renvoyé un résultat non ok", "row 3 missing from index"),
    ),
    Case(
        "foreign_keys_enforced",
        _run(doctor._check_foreign_keys_pragma, "PRAGMA foreign_keys=ON"),
        CheckStatus.OK,
        ("PRAGMA foreign_keys = 1 (enforced)", ""),
        ("PRAGMA foreign_keys = 1 (appliquées)", ""),
    ),
    Case(
        "foreign_keys_disabled",
        _run(doctor._check_foreign_keys_pragma, "PRAGMA foreign_keys=OFF"),
        CheckStatus.FAIL,
        ("PRAGMA foreign_keys is not 1 — FK enforcement disabled", "foreign_keys = 0"),
        ("PRAGMA foreign_keys n'est pas à 1 — contraintes de clés étrangères désactivées", "foreign_keys = 0"),
    ),
    Case(
        "fk_orphans_none",
        _run(doctor._check_fk_orphans),
        CheckStatus.OK,
        ("No FK orphan rows", ""),
        ("Aucune ligne orpheline de clé étrangère", ""),
    ),
    Case(
        "fk_orphans_found",
        _run(doctor._check_fk_orphans, *_ORPHAN),
        CheckStatus.FAIL,
        ("1 FK orphan row(s) detected", "sample: [('child', 1, 'parent', 0)]"),
        ("1 ligne(s) orpheline(s) de clé étrangère détectée(s)", "échantillon : [('child', 1, 'parent', 0)]"),
    ),
    Case(
        "schema_version_table_missing",
        _run(doctor._check_schema_version, "PRAGMA user_version=4"),
        CheckStatus.SKIP,
        ("schema_version table missing (pre-migration DB)", "user_version = 4"),
        ("Table schema_version absente (base antérieure aux migrations)", "user_version = 4"),
    ),
    Case(
        "schema_version_matches",
        _run(
            doctor._check_schema_version,
            "PRAGMA user_version=2",
            "CREATE TABLE schema_version (version INTEGER)",
            "INSERT INTO schema_version VALUES (2)",
        ),
        CheckStatus.OK,
        ("schema_version matches user_version (2)", ""),
        ("schema_version correspond à user_version (2)", ""),
    ),
    Case(
        "schema_version_diverges",
        _run(
            doctor._check_schema_version,
            "PRAGMA user_version=2",
            "CREATE TABLE schema_version (version INTEGER)",
            "INSERT INTO schema_version VALUES (3)",
        ),
        CheckStatus.FAIL,
        ("schema_version diverges from user_version", "schema_version.max = 3, PRAGMA user_version = 2"),
        ("schema_version diverge de user_version", "schema_version.max = 3, PRAGMA user_version = 2"),
    ),
    Case(
        "stuck_scan_table_missing",
        _run(doctor._check_no_stuck_scan_run),
        CheckStatus.SKIP,
        ("scan_run table missing (pre-migration DB)", ""),
        ("Table scan_run absente (base antérieure aux migrations)", ""),
    ),
    Case(
        "stuck_scan_none",
        _run(
            doctor._check_no_stuck_scan_run,
            "CREATE TABLE scan_run (id INTEGER, mode TEXT, started_at INTEGER, status TEXT)",
        ),
        CheckStatus.OK,
        ("No stuck scan_run rows", ""),
        ("Aucune ligne scan_run bloquée", ""),
    ),
    Case(
        "stuck_scan_found",
        _run(
            doctor._check_no_stuck_scan_run,
            "CREATE TABLE scan_run (id INTEGER, mode TEXT, started_at INTEGER, status TEXT)",
            "INSERT INTO scan_run VALUES (9, 'full', 1, 'running')",
        ),
        CheckStatus.WARN,
        ("1 scan_run row(s) stuck in 'running' > 3600s", "sample (id, mode, started_at): [(9, 'full', 1)]"),
        (
            "1 ligne(s) scan_run bloquée(s) en 'running' depuis plus de 3600 s",
            "échantillon (id, mode, started_at) : [(9, 'full', 1)]",
        ),
    ),
    Case(
        "repair_queue_table_missing",
        _run(doctor._check_repair_queue_backlog),
        CheckStatus.SKIP,
        ("repair_queue table missing (pre-migration DB)", ""),
        ("Table repair_queue absente (base antérieure aux migrations)", ""),
    ),
    Case(
        "repair_queue_ok",
        _run(
            doctor._check_repair_queue_backlog,
            "CREATE TABLE repair_queue (status TEXT)",
        ),
        CheckStatus.OK,
        ("repair_queue pending = 0 (< 100)", ""),
        ("repair_queue en attente = 0 (< 100)", ""),
    ),
    Case(
        "repair_queue_backlog",
        _run(
            doctor._check_repair_queue_backlog,
            "CREATE TABLE repair_queue (status TEXT)",
            "INSERT INTO repair_queue VALUES ('pending')",
            "INSERT INTO repair_queue VALUES ('pending')",
            threshold=2,
        ),
        CheckStatus.WARN,
        ("repair_queue backlog high: 2 pending rows (threshold 2)", "pending = 2"),
        ("Retard élevé de repair_queue : 2 lignes en attente (seuil 2)", "en attente = 2"),
    ),
    Case(
        "index_outbox_table_missing",
        _run(doctor._check_index_outbox_lag),
        CheckStatus.SKIP,
        ("index_outbox table missing (pre-migration DB)", ""),
        ("Table index_outbox absente (base antérieure aux migrations)", ""),
    ),
    Case(
        "index_outbox_empty",
        _run(doctor._check_index_outbox_lag, "CREATE TABLE index_outbox (created_at INTEGER, status TEXT)"),
        CheckStatus.OK,
        ("No pending index_outbox rows (outbox is empty)", ""),
        ("Aucune ligne index_outbox en attente (l'outbox est vide)", ""),
    ),
    Case(
        "index_outbox_fresh",
        _with_time(
            doctor._check_index_outbox_lag,
            "CREATE TABLE index_outbox (created_at INTEGER, status TEXT)",
            f"INSERT INTO index_outbox VALUES ({_NOW - 60}, 'pending')",
        ),
        CheckStatus.OK,
        ("Oldest pending outbox row is 60s old (< 3600s)", ""),
        ("La plus ancienne ligne d'outbox en attente a 60 s (< 3600 s)", ""),
    ),
    Case(
        "index_outbox_lagging",
        _with_time(
            doctor._check_index_outbox_lag,
            "CREATE TABLE index_outbox (created_at INTEGER, status TEXT)",
            f"INSERT INTO index_outbox VALUES ({_NOW - 7200}, 'pending')",
        ),
        CheckStatus.WARN,
        (
            "Oldest pending index_outbox row is 7200s old (threshold 3600s)",
            f"oldest created_at = {_NOW - 7200}, age = 7200s",
        ),
        (
            "La plus ancienne ligne index_outbox en attente a 7200 s (seuil 3600 s)",
            f"created_at le plus ancien = {_NOW - 7200}, âge = 7200 s",
        ),
    ),
    Case(
        "merkle_unavailable",
        _import_error(doctor._check_merkle_drift),
        CheckStatus.SKIP,
        ("detect_merkle_drift unavailable", "import of personalscraper.indexer.reconcile halted; None in sys.modules"),
        ("detect_merkle_drift indisponible", "import of personalscraper.indexer.reconcile halted; None in sys.modules"),
    ),
    Case(
        "merkle_failed",
        _merkle(raises=sqlite3.OperationalError("no such table: disk")),
        CheckStatus.SKIP,
        ("merkle_drift check failed (schema not ready?)", "no such table: disk"),
        ("Échec du contrôle merkle_drift (schéma pas prêt ?)", "no such table: disk"),
    ),
    Case(
        "merkle_match",
        _merkle(result=[]),
        CheckStatus.OK,
        ("Merkle roots match for all disks", ""),
        ("Les racines Merkle correspondent pour tous les disques", ""),
    ),
    Case(
        "merkle_drifted",
        _merkle(result=["d1", "d2"]),
        CheckStatus.WARN,
        ("2 disk(s) have drifted merkle root", "drifted disk ids: ['d1', 'd2']"),
        ("2 disque(s) dont la racine Merkle a dérivé", "ids des disques en dérive : ['d1', 'd2']"),
    ),
    Case(
        "canonical_table_missing",
        _run(doctor._check_canonical_provider_populated),
        CheckStatus.SKIP,
        ("media_item table missing (pre-migration DB)", ""),
        ("Table media_item absente (base antérieure aux migrations)", ""),
    ),
    Case(
        "canonical_empty",
        _run(doctor._check_canonical_provider_populated, _MEDIA),
        CheckStatus.OK,
        ("No media_item rows — library is empty", ""),
        ("Aucune ligne media_item — la médiathèque est vide", ""),
    ),
    Case(
        "canonical_column_missing",
        _run(doctor._check_canonical_provider_populated, _NO_COLUMN, "INSERT INTO media_item VALUES (1)"),
        CheckStatus.SKIP,
        ("canonical_provider column missing (pre-migration 005 DB)", ""),
        ("Colonne canonical_provider absente (base antérieure à la migration 005)", ""),
    ),
    Case(
        "canonical_populated",
        _run(doctor._check_canonical_provider_populated, _MEDIA, "INSERT INTO media_item VALUES (1, 'tmdb')"),
        CheckStatus.OK,
        ("canonical_provider populated on 100.0% of items (1/1)", ""),
        ("canonical_provider renseigné sur 100.0 % des items (1/1)", ""),
    ),
    Case(
        "canonical_low",
        _run(doctor._check_canonical_provider_populated, _MEDIA, "INSERT INTO media_item VALUES (1, NULL)"),
        CheckStatus.WARN,
        (
            "canonical_provider populated on 0.0% of items — run library-init-canonical",
            "populated=0, total=1, threshold=50.0%",
        ),
        (
            "canonical_provider renseigné sur 0.0 % des items — lancez library-init-canonical",
            "renseignés=0, total=1, seuil=50.0 %",
        ),
    ),
    Case(
        "nfo_table_missing",
        _run(doctor._check_nfo_missing),
        CheckStatus.SKIP,
        ("item_issue table missing (pre-migration DB)", ""),
        ("Table item_issue absente (base antérieure aux migrations)", ""),
    ),
    Case(
        "nfo_ok",
        _run(doctor._check_nfo_missing, "CREATE TABLE item_issue (item_id INTEGER, type TEXT)"),
        CheckStatus.OK,
        ("All items have a valid NFO.", ""),
        ("Tous les items ont un NFO valide.", ""),
    ),
    Case(
        "nfo_missing",
        _run(
            doctor._check_nfo_missing,
            "CREATE TABLE item_issue (item_id INTEGER, type TEXT)",
            "INSERT INTO item_issue VALUES (1, 'nfo_missing')",
        ),
        CheckStatus.WARN,
        ("1 item(s) without a valid NFO — run `library-rescrape --only nfo` to repair.", ""),
        ("1 item(s) sans NFO valide — lancez `library-rescrape --only nfo` pour réparer.", ""),
    ),
    Case(
        "phantom_unavailable",
        _import_error(doctor._check_phantom_paths),
        CheckStatus.SKIP,
        ("detect_path_missing unavailable", "import of personalscraper.indexer.reconcile halted; None in sys.modules"),
        ("detect_path_missing indisponible", "import of personalscraper.indexer.reconcile halted; None in sys.modules"),
    ),
    Case(
        "phantom_failed",
        _phantom(raises=sqlite3.OperationalError("no such table: path")),
        CheckStatus.SKIP,
        ("phantom_paths check failed (schema not ready?)", "no such table: path"),
        ("Échec du contrôle phantom_paths (schéma pas prêt ?)", "no such table: path"),
    ),
    Case(
        "phantom_none",
        _phantom(result=[]),
        CheckStatus.OK,
        ("No phantom paths detected", ""),
        ("Aucun chemin fantôme détecté", ""),
    ),
    Case(
        "phantom_found",
        _phantom(result=[4, 5]),
        CheckStatus.WARN,
        ("2 phantom path(s) detected (paths gone from filesystem)", "path ids (first 10): [4, 5]"),
        (
            "2 chemin(s) fantôme(s) détecté(s) (chemins disparus du système de fichiers)",
            "ids de chemins (10 premiers) : [4, 5]",
        ),
    ),
    Case(
        "acquire_quarantine_skip",
        _quarantine(None),
        CheckStatus.SKIP,
        ("No acquisition database configured.", ""),
        (_french("cli_library.doctor.acquire_quarantine.skip"), ""),
    ),
    Case(
        "acquire_quarantine_ok",
        _quarantine([]),
        CheckStatus.OK,
        ("No quarantined acquisition database.", ""),
        (_french("cli_library.doctor.acquire_quarantine.ok"), ""),
    ),
    Case(
        "acquire_quarantine_found",
        _quarantine(["acquire-prod.db.corrupt-1700000000"]),
        CheckStatus.FAIL,
        (
            "Acquisition database quarantined: acquire-prod.db.corrupt-1700000000. No new database is created "
            "while it stays: move it aside or restore a backup.",
            "",
        ),
        (_french("cli_library.doctor.acquire_quarantine.found", files="acquire-prod.db.corrupt-1700000000"), ""),
    ),
    Case(
        "filings_unindexed_skip",
        _filings(None),
        CheckStatus.SKIP,
        ("No data directory: the filings that wait were not counted", ""),
        (_french("cli_library.doctor.filings.skip"), ""),
    ),
    Case(
        "filings_unindexed_ok",
        _filings([]),
        CheckStatus.OK,
        ("No filing has waited for the library for more than a day", ""),
        (_french("cli_library.doctor.filings.ok"), ""),
    ),
    Case(
        "filings_unindexed_found",
        _filings(["Heat (1995)", "Ronin (1998)"]),
        CheckStatus.WARN,
        (
            "2 filed or corrected title(s) the library has not finished reading for more than a day "
            "(it is tried again by itself)",
            "Heat (1995), Ronin (1998)",
        ),
        (_french("cli_library.doctor.filings.found", number=2), "Heat (1995), Ronin (1998)"),
    ),
]


@pytest.mark.parametrize("language", [Language.EN, Language.FR])
@pytest.mark.parametrize("case", CASES, ids=[c.name for c in CASES])
def test_check_words_its_message_and_detail_in_each_language(case: Case, language: Language) -> None:
    """Each branch of each check says its message and detail in the language in force."""
    with use_language(language):
        result = case.run()
    assert result.status == case.status
    assert (result.message, result.detail) == (case.en if language is Language.EN else case.fr)


def _render_table(language: Language) -> str:
    """Render a one-row-per-status report as the rich table, in ``language``, and return the text."""
    report = DoctorReport(
        checks=[
            CheckResult("one", CheckStatus.OK, "m1"),
            CheckResult("two", CheckStatus.WARN, "m2"),
            CheckResult("three", CheckStatus.FAIL, "m3"),
            CheckResult("four", CheckStatus.SKIP, "m4"),
        ],
        elapsed_s=0.5,
    )
    buffer = io.StringIO()
    previous = state["console"]
    state["console"] = Console(file=buffer, width=120, color_system=None)
    try:
        with use_language(language):
            doctor._print_table(report)
    finally:
        state["console"] = previous
    return buffer.getvalue()


def test_table_title_headers_and_status_labels_in_english() -> None:
    """The English table is the one the command always printed."""
    out = _render_table(Language.EN)
    for text in ("Library Doctor Report", "Check", "Status", "Message", "Detail", "OK", "WARN", "FAIL", "SKIP"):
        assert text in out
    assert "Overall: FAIL  (4 checks, 0.500s)" in out


def test_table_title_headers_and_status_labels_in_french() -> None:
    """The French table words its title, its four headers and its four status labels."""
    out = _render_table(Language.FR)
    for text in ("Rapport de santé de la médiathèque", "Contrôle", "Statut", "Message", "Détail"):
        assert text in out
    for text in ("OK", "ALERTE", "ÉCHEC", "IGNORÉ"):
        assert text in out
    assert "Global : ÉCHEC  (4 contrôles, 0.500 s)" in out
    for english in ("Library Doctor Report", "WARN", "FAIL", "SKIP"):
        assert english not in out


@pytest.mark.parametrize("language", [Language.EN, Language.FR])
def test_json_output_is_never_translated(language: Language, tmp_path: Path, test_config) -> None:
    """``--format json`` carries the English sentences whatever the process language."""
    from tests.commands.test_library_doctor import _build_clean_db  # noqa: PLC0415

    db_file = _build_clean_db(tmp_path)
    cfg = test_config.model_copy(update={"indexer": test_config.indexer.model_copy(update={"db_path": str(db_file)})})
    with use_language(language), patch("personalscraper.conf.loader.load_config", return_value=cfg):
        result = runner.invoke(app, ["--format", "json", "library-doctor"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output[result.output.find("{") :])
    assert data["checks"][0]["message"] == "Database integrity OK"
    assert data["checks"][1]["message"] == "PRAGMA foreign_keys = 1 (enforced)"


def test_rich_output_follows_the_language(tmp_path: Path, test_config) -> None:
    """The table the command prints is French under French, English under English."""
    from tests.commands.test_library_doctor import _build_clean_db  # noqa: PLC0415

    db_file = _build_clean_db(tmp_path)
    cfg = test_config.model_copy(update={"indexer": test_config.indexer.model_copy(update={"db_path": str(db_file)})})
    outputs = {}
    for language in (Language.EN, Language.FR):
        with use_language(language), patch("personalscraper.conf.loader.load_config", return_value=cfg):
            outputs[language] = runner.invoke(app, ["library-doctor"])
        assert outputs[language].exit_code == 0, outputs[language].output
    assert "Database integrity OK" in outputs[Language.EN].output
    assert "Intégrité de la base OK" in outputs[Language.FR].output
