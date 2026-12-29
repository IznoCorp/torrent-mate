"""E2E tests for ``personalscraper library-rescrape`` — CLI-level harness.

Tests --dry-run safety (no FS/DB writes), already-conforming skip behavior,
and --format json output.  Creates real directory structures on tmp_path
since the rescraper walks config.disks (not the indexer DB).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from unittest.mock import patch

import pytest

from tests._images import jpeg
from tests.commands._e2e_helpers import fs_snapshot, run_cli

_PATCH_LOAD_CONFIG = "personalscraper.conf.loader.load_config"

_NFO_XML = """<?xml version="1.0" encoding="UTF-8"?>
<movie>
  <title>Test Movie</title>
  <year>2024</year>
  <uniqueid type="tmdb" default="true">550</uniqueid>
</movie>
"""


def _make_rescrape_item_dir(base: Path, title: str, nfo: bool = False, poster: bool = False) -> Path:
    """Create a media item directory on disk, optionally with NFO and poster.

    Returns the item directory path.
    """
    item_dir = base / title
    item_dir.mkdir(parents=True, exist_ok=True)
    if nfo:
        parsed_title = title.split(" (")[0]
        nfo_path = item_dir / f"{parsed_title}.nfo"
        nfo_path.write_text(_NFO_XML)
    if poster:
        parsed_title = title.split(" (")[0]
        poster_path = item_dir / f"{parsed_title}-poster.jpg"
        poster_path.write_bytes(jpeg())
        (item_dir / f"{parsed_title}-landscape.jpg").write_bytes(jpeg())
    return item_dir


# ── 1. Help ─────────────────────────────────────────────────────────────────────


def test_rescrape_help_exits_zero() -> None:
    """--help exits 0 and shows usage."""
    result = run_cli(["library-rescrape", "--help"])
    assert result.exit_code == 0, result.output
    assert "rescrape" in result.output.lower()


# ── 2. Dry-run safety ───────────────────────────────────────────────────────────


def test_rescrape_dry_run_no_writes(tmp_path, test_config, monkeypatch) -> None:
    """--dry-run previews items needing rescrape without modifying filesystem."""
    from tests.commands._e2e_helpers import mock_tmdb_client, mock_tvdb_client

    mock_tmdb_client(monkeypatch)
    mock_tvdb_client(monkeypatch)

    data_dir = tmp_path / ".data"
    data_dir.mkdir(parents=True, exist_ok=True)

    # Create disk + category + item dirs (no NFO, no poster → needs rescrape).
    disk_base = tmp_path / "drive_a"
    cat_dir = disk_base / "cat_movies"
    cat_dir.mkdir(parents=True, exist_ok=True)
    _make_rescrape_item_dir(cat_dir, "Test Movie (2024)", nfo=False, poster=False)

    # Record pre-run state.
    pre_files = set()
    for root, _dirs, files in os.walk(str(disk_base)):
        for f in files:
            pre_files.add(str(Path(root) / f))

    cfg = test_config
    with patch(_PATCH_LOAD_CONFIG, return_value=cfg):
        result = run_cli(
            [
                "library-rescrape",
                "--dry-run",
            ]
        )

    assert result.exit_code == 0, result.output

    # Post-run: no new files created.
    post_files = set()
    for root, _dirs, files in os.walk(str(disk_base)):
        for f in files:
            post_files.add(str(Path(root) / f))
    new_files = post_files - pre_files
    assert not new_files, f"Dry-run created files: {new_files}"

    # A dry run writes no report either (it would overwrite the last real run's).
    assert not (data_dir / "library_rescrape.json").exists()


# ── 3. Skip already conforming ──────────────────────────────────────────────────


def test_rescrape_skips_already_conforming_items(tmp_path, test_config, monkeypatch) -> None:
    """Item with a valid NFO and its images is skipped without API calls."""
    from tests.commands._e2e_helpers import mock_tmdb_client, mock_tvdb_client

    mock_tmdb_client(monkeypatch)
    mock_tvdb_client(monkeypatch)

    data_dir = tmp_path / ".data"
    data_dir.mkdir(parents=True, exist_ok=True)

    # Create disk + category + item dir WITH valid NFO and poster.
    disk_base = tmp_path / "drive_a"
    cat_dir = disk_base / "cat_movies"
    cat_dir.mkdir(parents=True, exist_ok=True)
    _make_rescrape_item_dir(cat_dir, "Test Movie (2024)", nfo=True, poster=True)

    before = fs_snapshot(disk_base)
    cfg = test_config
    with patch(_PATCH_LOAD_CONFIG, return_value=cfg):
        result = run_cli(
            [
                "library-rescrape",
            ]
        )

    assert result.exit_code == 0, result.output
    assert fs_snapshot(disk_base) == before, "the real run must change nothing on this fixture"
    json_path = data_dir / "library_rescrape.json"
    data = json.loads(json_path.read_text())
    assert data["fixed_count"] == 0, f"Conforming item should not be flagged: {data}"
    assert data["skipped_count"] == 0, "Conforming item should be silently excluded"
    assert data["error_count"] == 0
    assert len(data["items"]) == 0, f"No items expected: {data['items']}"


# ── 4. Format JSON ──────────────────────────────────────────────────────────────


def test_rescrape_format_json(tmp_path, test_config, monkeypatch) -> None:
    """--format json produces readable JSON in library_rescrape.json."""
    from tests.commands._e2e_helpers import mock_tmdb_client, mock_tvdb_client

    mock_tmdb_client(monkeypatch)
    mock_tvdb_client(monkeypatch)

    data_dir = tmp_path / ".data"
    data_dir.mkdir(parents=True, exist_ok=True)

    disk_base = tmp_path / "drive_a"
    cat_dir = disk_base / "cat_movies"
    cat_dir.mkdir(parents=True, exist_ok=True)
    _make_rescrape_item_dir(cat_dir, "Test Movie (2024)", nfo=False, poster=False)

    before = fs_snapshot(disk_base)
    cfg = test_config
    with patch(_PATCH_LOAD_CONFIG, return_value=cfg):
        result = run_cli(
            [
                "--format",
                "json",
                "library-rescrape",
            ]
        )

    assert result.exit_code == 0, result.output
    assert fs_snapshot(disk_base) == before, "the real run must change nothing on this fixture"
    json_path = data_dir / "library_rescrape.json"
    data = json.loads(json_path.read_text())
    assert "rescraped_at" in data
    assert "dry_run" in data
    assert "fixed_count" in data
    assert "skipped_count" in data
    assert "error_count" in data
    assert isinstance(data["items"], list)


# ── 3. Errors ──


def test_rescrape_invalid_arg_exits_nonzero() -> None:
    """Unknown flag → non-zero exit, no Python traceback."""
    from tests.commands._e2e_helpers import assert_no_python_traceback

    result = run_cli(["library-rescrape", "--not-a-real-flag-xyz123"])
    assert result.exit_code != 0
    assert_no_python_traceback(result)


def test_rescrape_db_path_none_handled_gracefully(test_config) -> None:
    """Unconfigured ``indexer.db_path`` → no traceback (rescrape walks config.disks, not DB)."""
    from tests.commands._e2e_helpers import assert_no_python_traceback

    cfg = test_config.model_copy(update={"indexer": test_config.indexer.model_copy(update={"db_path": None})})
    with patch(_PATCH_LOAD_CONFIG, return_value=cfg):
        result = run_cli(["library-rescrape", "--dry-run"])
    assert_no_python_traceback(result)


# ── 6. Output ──


def test_rescrape_json_output_schema_valid(tmp_path, test_config, monkeypatch) -> None:
    """Output JSON file matches expected schema."""
    from tests.commands._e2e_helpers import mock_tmdb_client, mock_tvdb_client

    mock_tmdb_client(monkeypatch)
    mock_tvdb_client(monkeypatch)

    data_dir = tmp_path / ".data"
    data_dir.mkdir(parents=True, exist_ok=True)
    disk_base = tmp_path / "drive_a"
    cat_dir = disk_base / "cat_movies"
    cat_dir.mkdir(parents=True, exist_ok=True)
    _make_rescrape_item_dir(cat_dir, "Test Movie (2024)", nfo=False, poster=False)
    before = fs_snapshot(disk_base)
    cfg = test_config
    with patch(_PATCH_LOAD_CONFIG, return_value=cfg):
        result = run_cli(["--format", "json", "library-rescrape"])
    assert result.exit_code == 0
    assert fs_snapshot(disk_base) == before, "the real run must change nothing on this fixture"
    json_path = data_dir / "library_rescrape.json"
    data = json.loads(json_path.read_text())
    for key in ("rescraped_at", "dry_run", "fixed_count", "skipped_count", "error_count", "items"):
        assert key in data, f"Missing key '{key}' in rescrape output: {sorted(data.keys())}"


def test_rescrape_error_exits_nonzero() -> None:
    """Invalid flag → non-zero exit code."""
    result = run_cli(["library-rescrape", "--not-a-real-flag-xyz123"])
    assert result.exit_code != 0


# ── 7. Events ──


def test_rescrape_dry_run_emits_events(tmp_path, test_config, monkeypatch) -> None:
    """Rescrape ``--dry-run`` runs with an active EventBus (no crash)."""
    from tests.commands._e2e_helpers import capture_event_bus, mock_tmdb_client, mock_tvdb_client

    mock_tmdb_client(monkeypatch)
    mock_tvdb_client(monkeypatch)

    data_dir = tmp_path / ".data"
    data_dir.mkdir(parents=True, exist_ok=True)
    disk_base = tmp_path / "drive_a"
    cat_dir = disk_base / "cat_movies"
    cat_dir.mkdir(parents=True, exist_ok=True)
    _make_rescrape_item_dir(cat_dir, "Test Movie (2024)", nfo=False, poster=False)

    captured = capture_event_bus(monkeypatch)

    cfg = test_config
    with patch(_PATCH_LOAD_CONFIG, return_value=cfg):
        result = run_cli(["--format", "json", "library-rescrape", "--dry-run"])

    assert result.exit_code == 0, result.output
    # Pin contract: dry-run with no API keys emits zero *domain* events.
    # ``ProviderRegistry`` itself emits a ``RegistryBootValidated`` infra
    # event at CLI boot (Phase 15 removed the autouse stub that swallowed
    # it) — filter it out so the assertion stays focused on domain events.
    from personalscraper.api.metadata.registry._events import RegistryBootValidated  # noqa: PLC0415

    domain_events = [e for e in captured if not isinstance(e, RegistryBootValidated)]
    assert len(domain_events) == 0, (
        f"Expected 0 domain events in dry-run, got: {[type(e).__name__ for e in domain_events]}"
    )


# ── 8. Idempotence ──

# N/A: rescrape idempotence is verified by ``test_rescrape_skips_already_conforming_items``
# under §3 — an item with a valid NFO + poster is skipped without API calls.
# The rescraper walks config.disks and generates NFO/poster files only for
# items missing them; once conforming, re-runs are no-ops.  The skip behaviour
# is the idempotence contract.


# ── 9. Closure-of-loop ──

# N/A: ``library-rescrape`` is a filesystem-only operation (NFO + poster file
# generation on disk).  It does not open the indexer DB — no ``open_db`` call,
# no BDD reads or writes.  The output lands in ``library_rescrape.json``
# (a JSON file in the data directory), not in the database.  With no BDD
# interaction there is no BDD ↔ FS loop to close.


# ── 10. Realistic scenarios (mock payload coverage) ───────────────────────────────


def test_rescrape_realistic_movie_payload_well_formed() -> None:
    """The minimal movie fixture is a valid MediaDetails with all mandatory fields."""
    from tests.commands._e2e_helpers import _make_minimal_movie_details  # noqa: PLC0415

    details = _make_minimal_movie_details()
    assert details.provider == "tmdb"
    assert details.provider_id == "550"
    assert details.title == "Fight Club"
    assert details.year == 1999
    assert details.runtime_minutes == 139
    assert isinstance(details.rating, float)
    assert len(details.genres) > 0
    assert len(details.images) >= 2
    assert "imdb" in details.external_ids


def test_rescrape_partial_payload_has_expected_gaps() -> None:
    """The partial fixture mirrors an API response with missing optional fields."""
    from tests.commands._e2e_helpers import _make_partial_movie_details  # noqa: PLC0415

    details = _make_partial_movie_details()
    assert details.title == "Incomplete Movie"
    assert details.genres == []
    assert details.images == []
    assert details.runtime_minutes is None
    assert details.rating is None
    assert details.external_ids == {}


def test_rescrape_dry_run_partial_payload_no_crash(tmp_path, test_config, monkeypatch) -> None:
    """Rescrape ``--dry-run`` with partial API payload does not crash.

    Overrides the minimal-movie default with the partial fixture to
    exercise the "API returns incomplete data" code path.
    """
    from tests.commands._e2e_helpers import (  # noqa: PLC0415
        _make_partial_movie_details,
        mock_tmdb_client,
        mock_tvdb_client,
    )

    tmdb_mock = mock_tmdb_client(monkeypatch)
    tmdb_mock.get_movie.return_value = _make_partial_movie_details()
    mock_tvdb_client(monkeypatch)

    data_dir = tmp_path / ".data"
    data_dir.mkdir(parents=True, exist_ok=True)

    disk_base = tmp_path / "drive_a"
    cat_dir = disk_base / "cat_movies"
    cat_dir.mkdir(parents=True, exist_ok=True)
    _make_rescrape_item_dir(cat_dir, "PartialMovie (2020)", nfo=False, poster=False)

    cfg = test_config
    with patch(_PATCH_LOAD_CONFIG, return_value=cfg):
        result = run_cli(["--format", "json", "library-rescrape", "--dry-run"])

    assert result.exit_code == 0, result.output
    assert "Traceback" not in result.output, result.output


def test_rescrape_partial_payload_nfo_renderer_handles_none_fields(tmp_path: Path) -> None:
    """The NFO renderer (write path) survives a partial MediaDetails payload.

    Exercises the production write-path code that ``rescrape_library``
    actually invokes for a "needs NFO" item:
    ``_coerce_to_movie_data`` → ``NFOGenerator.generate_movie_nfo`` →
    ``NFOGenerator.write_nfo``. The previous coverage
    (``test_rescrape_dry_run_partial_payload_no_crash``) ran the CLI in
    ``--dry-run`` mode, which short-circuits before the renderer is
    invoked. This test feeds the partial fixture (runtime=None,
    images=[], rating=None, external_ids={}) through the actual
    renderer + writer and asserts (a) no exception, (b) the file is
    well-formed XML, (c) the title survives.
    """
    import xml.etree.ElementTree as ET  # noqa: PLC0415

    from personalscraper.scraper._movie_convert import _coerce_to_movie_data  # noqa: PLC0415
    from personalscraper.scraper.nfo_generator import NFOGenerator  # noqa: PLC0415
    from tests.commands._e2e_helpers import _make_partial_movie_details  # noqa: PLC0415

    partial = _make_partial_movie_details()
    movie_data = _coerce_to_movie_data(partial)

    gen = NFOGenerator()
    xml = gen.generate_movie_nfo(movie_data, stream_info=None)

    nfo_path = tmp_path / "Incomplete Movie.nfo"
    gen.write_nfo(xml, nfo_path)

    # Re-parse to prove the renderer emitted well-formed XML.
    assert nfo_path.exists()
    tree = ET.parse(str(nfo_path))
    root = tree.getroot()
    title_el = root.find("title")
    assert title_el is not None, f"NFO missing <title>; xml head: {nfo_path.read_text()[:200]}"
    assert title_el.text == "Incomplete Movie"


# ── 7. A stored id naming another film is worded (row 929) ──────────────────────


_NOTHING_REWRITTEN = "Test Movie (2024): nothing was rewritten — the stored id names"


def _rescrape_stale_id(tmp_path, test_config, monkeypatch, fetched, *, dry_run: bool):
    """Rescrape « Test Movie (2024) », whose NFO id now fetches *fetched*, and return (result, disk, data dir).

    The folder has no poster, so it needs a rescrape; its id comes from its NFO (``id_source`` nfo).
    """
    from tests.commands._e2e_helpers import mock_tmdb_client, mock_tvdb_client

    mock_tmdb_client(monkeypatch).get_movie.return_value = fetched
    mock_tvdb_client(monkeypatch)
    data_dir = tmp_path / ".data"
    data_dir.mkdir(parents=True, exist_ok=True)
    disk_base = tmp_path / "drive_a"
    cat_dir = disk_base / "cat_movies"
    cat_dir.mkdir(parents=True, exist_ok=True)
    _make_rescrape_item_dir(cat_dir, "Test Movie (2024)", nfo=True, poster=False)
    before = fs_snapshot(disk_base)
    with patch(_PATCH_LOAD_CONFIG, return_value=test_config):
        result = run_cli(["library-rescrape", *(["--dry-run"] if dry_run else [])])
    assert result.exit_code == 0, result.output
    assert fs_snapshot(disk_base) == before, "a stored id naming another film writes nothing"
    return result, data_dir


def _fetched(title: str, year: int | None):
    """The provider's answer for the stored id: the minimal movie, renamed and redated."""
    import dataclasses

    from tests.commands._e2e_helpers import _make_minimal_movie_details

    return dataclasses.replace(_make_minimal_movie_details(), title=title, original_title=title, year=year)


@pytest.mark.parametrize(
    ("fetched", "line"),
    [
        (("Brask Harbor", 2011), f"{_NOTHING_REWRITTEN} “Brask Harbor” (2011), not this folder."),
        # A year refusal whose two titles are word for word the same: the two years tell them apart.
        (("Test Movie", 2019), f"{_NOTHING_REWRITTEN} “Test Movie” (2019), not this folder."),
        (("Brask Harbor", None), f"{_NOTHING_REWRITTEN} “Brask Harbor” (year unknown), not this folder."),
        (("", 2024), f"{_NOTHING_REWRITTEN} a record with no readable title, not this folder."),
    ],
    ids=["other-film", "same-title-other-year", "no-fetched-year", "no-fetched-title"],
)
@pytest.mark.parametrize("dry_run", [True, False], ids=["dry-run", "real-run"])
def test_rescrape_words_each_stored_id_naming_another_film(
    tmp_path, test_config, monkeypatch, fetched, line, dry_run
) -> None:
    """One worded line per refused item, on the dry run and the real run; the counts stay the same."""
    result, data_dir = _rescrape_stale_id(tmp_path, test_config, monkeypatch, _fetched(*fetched), dry_run=dry_run)

    worded = [text for text in result.output.splitlines() if _NOTHING_REWRITTEN in text]
    assert worded == [f"{line} Fix its identification from its page."], result.output
    assert "Skipped: 1" in result.output, result.output
    report = data_dir / "library_rescrape.json"
    if dry_run:
        assert not report.exists(), "a dry run writes no report: the printed line is its account"
    else:
        data = json.loads(report.read_text())
        assert (data["fixed_count"], data["skipped_count"], data["error_count"]) == (0, 1, 0)
        assert [item["actions_skipped"] for item in data["items"]] == [["id_mismatch"]]
        assert [(item["fetched_title"], item["fetched_year"]) for item in data["items"]] == [
            (fetched[0] or None, fetched[1])
        ]


def test_rescrape_words_each_show_whose_files_were_left_as_they_are(tmp_path, test_config, monkeypatch) -> None:
    """A show holding files the catalogue has no episode for gets one line naming them (X-2)."""
    from personalscraper.maintenance.rescraper import LibraryRescrapeResult, RescrapeAction
    from tests.commands._e2e_helpers import mock_tmdb_client, mock_tvdb_client

    mock_tmdb_client(monkeypatch)
    mock_tvdb_client(monkeypatch)
    (tmp_path / ".data").mkdir(parents=True, exist_ok=True)
    action = RescrapeAction(
        path=str(tmp_path / "Show (2024)"),
        title="Show",
        media_type="tvshow",
        disk="drive_a",
        category="tv_shows",
        actions_taken=["episodes_renamed"],
        actions_skipped=[],
        errors=[],
        tmdb_id=None,
        id_source="api_match",
        match_confidence=None,
        episodes_kept=["Saison 00/S00E06 - Special.mkv", "Saison 01/Show.S01E14.1080p.mkv"],
    )
    result = LibraryRescrapeResult(
        rescraped_at="2026",
        disk_filter=None,
        category_filter=None,
        only_filter=None,
        dry_run=True,
        fixed_count=1,
        skipped_count=0,
        error_count=0,
        items=[action],
        candidate_count=1,
    )
    with (
        patch(_PATCH_LOAD_CONFIG, return_value=test_config),
        patch("personalscraper.maintenance.rescraper.rescrape_library", return_value=result),
    ):
        run = run_cli(["library-rescrape", "--dry-run"])

    assert run.exit_code == 0, run.output
    worded = [text for text in run.output.splitlines() if "left as they are" in text]
    assert worded == [
        "Show: 2 video file(s) left as they are — the catalogue lists no episode for them: "
        "Saison 00/S00E06 - Special.mkv, Saison 01/Show.S01E14.1080p.mkv. Nothing was renamed or deleted for them."
    ], run.output
