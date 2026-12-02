"""The tracked ``config.example/tracker.json5`` loads, and names the new trackers last.

The three trackers of the trackers-t1 brick ship inert: ``enabled: false``,
``cross_seed: false``, their ``economy`` block commented (the operator fills it
from the site's rules), and their names LAST in ``priority`` (T-4 = A) so that
nothing about the existing ranking of c411 / tr4ker moves. This file pins the
names that have landed so far; the others join it with their own phase.
"""

from __future__ import annotations

from pathlib import Path

import json5
import pytest

from personalscraper.conf.models.api_config import TrackerConfig

_EXAMPLE = Path(__file__).resolve().parents[2] / "config.example" / "tracker.json5"

#: The trackers of the brick that have landed, in the order the example lists them.
_NEW_TRACKERS = ["draupnirr", "v3x", "digitalcore"]


def _raw() -> dict[str, object]:
    """Return the example's ``tracker`` block as parsed JSON5."""
    return json5.loads(_EXAMPLE.read_text(encoding="utf-8"))["tracker"]  # type: ignore[no-any-return]


def test_the_example_validates_as_a_tracker_config() -> None:
    """``TrackerConfig`` accepts the example, which validates ``priority`` against ``providers``."""
    config = TrackerConfig.model_validate(_raw())

    assert {"c411", "tr4ker", *_NEW_TRACKERS} <= set(config.providers)


@pytest.mark.parametrize("name", _NEW_TRACKERS)
def test_a_new_tracker_ships_inert(name: str) -> None:
    """Off, no cross-seed, no economy: nothing changes until the operator writes his key and his switch."""
    config = TrackerConfig.model_validate(_raw())

    provider = config.providers[name]
    assert provider.enabled is False
    assert provider.cross_seed is False
    assert provider.economy is None


def test_the_new_names_come_last_in_the_priority() -> None:
    """The existing trackers keep their ranks: the new names are appended after them."""
    config = TrackerConfig.model_validate(_raw())

    assert config.priority[:2] == ["c411", "tr4ker"]
    assert config.priority[2:] == _NEW_TRACKERS


@pytest.mark.parametrize("name", _NEW_TRACKERS)
def test_the_economy_block_is_commented_not_set(name: str) -> None:
    """The economy stays a comment in the example (T-4 = A): the operator fills it from the site."""
    text = _EXAMPLE.read_text(encoding="utf-8")
    block = text.split(f"{name}: {{", 1)[1].split("},\n", 1)[0]

    assert "// economy: {" in block
    assert "\n        economy:" not in block
