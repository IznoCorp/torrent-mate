"""Tests for ``run_enforce(item=…)`` — the enforce step on one medium (K4b P5b).

With ``item`` set, each sub-component (sanitize, structure, coherence) works on
that one folder; ``None`` keeps today's whole staging. The batch run calls the
per-folder kernels once per medium.
"""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.core.event_bus import EventBus
from personalscraper.enforce import coherence_checker, structure_validator
from personalscraper.enforce.run import run_enforce
from personalscraper.pipeline_events import ItemProgressed
from tests._destruction_journal import RecordingJournal
from tests.fixtures.config import CANONICAL_STAGING_DIRS


@pytest.fixture
def enforce_config(tmp_path: Path, test_config: MagicMock) -> MagicMock:
    """Config mock whose staging is ``tmp_path``, with the real classifier rules.

    Args:
        tmp_path: Staging root.
        test_config: Full Config fixture from tests/fixtures/config.py.

    Returns:
        The config mock.
    """
    config = MagicMock()
    config.staging_dirs = CANONICAL_STAGING_DIRS
    config.paths.staging_dir = tmp_path
    config.category_rules = test_config.category_rules
    config.genre_mapping = test_config.genre_mapping
    config.anime_rule = test_config.anime_rule
    config.categories = test_config.categories
    return config


def _movie(tmp_path: Path, title: str) -> Path:
    """Create a staged movie with a .DS_Store and a residual NFO for enforce to fix.

    Args:
        tmp_path: Staging root.
        title: The movie's title (its folder is ``<title> (2025)``).

    Returns:
        The movie folder.
    """
    folder = tmp_path / "001-MOVIES" / f"{title} (2025)"
    folder.mkdir(parents=True)
    (folder / f"{title}.nfo").write_text('<movie><uniqueid type="tmdb">1</uniqueid></movie>')
    (folder / f"{title}.mkv").write_bytes(b"\x00")
    (folder / ".DS_Store").write_bytes(b"\x00")
    (folder / f"{title}.MULTI.nfo").write_text("<movie/>")
    return folder


@pytest.mark.usefixtures("all_ours")
def test_enforce_on_one_medium_leaves_the_other_untouched(tmp_path: Path, enforce_config: MagicMock) -> None:
    """``item=A`` fixes A's junk and residual NFO; B keeps both."""
    first = _movie(tmp_path, "Alpha")
    second = _movie(tmp_path, "Beta")
    bus = EventBus()
    items: list[str] = []
    bus.subscribe(ItemProgressed, lambda event: items.append(event.item))

    report = run_enforce(
        MagicMock(), enforce_config, dry_run=False, event_bus=bus, item=first, destruction=RecordingJournal()
    )

    assert not (first / ".DS_Store").exists()
    assert not (first / "Alpha.MULTI.nfo").exists()
    assert (second / ".DS_Store").exists()
    assert (second / "Beta.MULTI.nfo").exists()
    assert report.success_count > 0
    assert second.name not in items


def test_the_batch_calls_the_kernels_once_per_medium(tmp_path: Path, enforce_config: MagicMock) -> None:
    """The batch over two media validates and checks each one once."""
    first = _movie(tmp_path, "Alpha")
    second = _movie(tmp_path, "Beta")

    with (
        patch.object(structure_validator, "_validate_movie", wraps=structure_validator._validate_movie) as validate,
        patch.object(coherence_checker, "_coherence_for", wraps=coherence_checker._coherence_for) as coherence,
    ):
        run_enforce(MagicMock(), enforce_config, dry_run=False, event_bus=EventBus(), destruction=RecordingJournal())

    assert [call.args[0] for call in validate.call_args_list] == [first, second]
    assert [call.args[0] for call in coherence.call_args_list] == [first, second]


def test_an_item_outside_the_staging_categories_is_refused(tmp_path: Path, enforce_config: MagicMock) -> None:
    """A folder under no movie or TV category has no enforce rules: refused, nothing touched."""
    stray = tmp_path / "elsewhere" / "Stray"
    stray.mkdir(parents=True)
    (stray / ".DS_Store").write_bytes(b"\x00")

    with pytest.raises(ValueError, match="Stray"):
        run_enforce(
            MagicMock(), enforce_config, dry_run=False, event_bus=EventBus(), item=stray, destruction=RecordingJournal()
        )

    assert (stray / ".DS_Store").exists()
