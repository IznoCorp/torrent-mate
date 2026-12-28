"""A key nothing reads any more is ignored: a file written before its removal still loads.

The overlays of every environment were written from an earlier template and hold these keys. Refused as
unknown, one of them would stop the application from starting.
"""

import shutil
from pathlib import Path
from typing import Any

import json5
import pytest

from personalscraper.conf.loader import ConfigValidationError, load_config_dir

_EXAMPLE = Path(__file__).resolve().parents[2] / "config.example"

_RETIRED: list[tuple[str, dict[str, Any]]] = [
    ("tracker", {"tracker": {"max_total_results": 50, "max_per_tracker": 30, "timeout_per_tracker": 15}}),
    ("metadata", {"metadata": {"priorities": {"movie_scraping": {"tmdb": 1}, "series_scraping": {"tvdb": 1}}}}),
    ("metadata", {"metadata": {"priorities": {"recommendations": {"trakt": 1}, "notations": {"omdb": 1}}}}),
    ("metadata", {"metadata": {"defaults": {"language": "fr-FR", "fallback_language": "en-US"}}}),
    ("metadata", {"metadata": {"providers": {"trakt": {"enabled": False}, "tmdb": {"enabled": True}}}}),
    ("web", {"web": {"session_ttl_hours": 720, "dev_mode": False}}),
    ("indexer", {"indexer": {"spotlight": {"use_when_available": True}}}),
    ("trailers", {"trailers": {"circuit_breakers": {"tmdb_videos": {"errors_threshold": 5}}}}),
    ("notify", {"notify": {"telegram": {"enabled": True}, "acquire_notify_enabled": True}}),
]


def _merged(held: dict[str, Any], added: dict[str, Any]) -> dict[str, Any]:
    """Merge *added* into *held*, key by key.

    Args:
        held: What the file holds.
        added: What it gains.

    Returns:
        The merged content.
    """
    out = dict(held)
    for key, value in added.items():
        out[key] = _merged(out.get(key, {}), value) if isinstance(value, dict) else value
    return out


def _holding(directory: Path, changes: list[tuple[str, dict[str, Any]]]) -> Path:
    """Copy the shipped configuration, its files holding more keys.

    Args:
        directory: Where to copy it.
        changes: ``(file stem, content added)``.

    Returns:
        The copy.
    """
    shutil.copytree(_EXAMPLE, directory)
    for stem, added in changes:
        path = directory / f"{stem}.json5"
        path.write_text(json5.dumps(_merged(json5.loads(path.read_text(encoding="utf-8")), added)), encoding="utf-8")
    return directory


def test_a_configuration_holding_every_retired_key_loads_as_one_that_holds_none(tmp_path: Path) -> None:
    """The keys change nothing: the configuration read is the one of the files without them."""
    held = load_config_dir(_holding(tmp_path / "held", _RETIRED))
    clean = load_config_dir(_holding(tmp_path / "clean", []))

    assert held.model_dump(exclude={"config_dir"}) == clean.model_dump(exclude={"config_dir"})


@pytest.mark.parametrize("section", ["tracker", "web", "indexer", "trailers", "notify"])
def test_a_key_that_never_existed_is_still_refused(tmp_path: Path, section: str) -> None:
    """Ignoring the retired keys does not let a typo through."""
    directory = _holding(tmp_path / "typo", [(section, {section: {"no_such_key": 1}})])

    with pytest.raises(ConfigValidationError, match="no_such_key"):
        load_config_dir(directory)
