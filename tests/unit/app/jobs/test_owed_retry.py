"""The ``owed-retry`` job over the real services: one pass, its figures on the row, nothing without an index."""

from __future__ import annotations

from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from personalscraper.app.jobs import owed_retry
from personalscraper.app.owed import kinds
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from tests.unit.app.owed.conftest import DAY, Library, library  # noqa: F401 — the fixture


def test_a_pass_obtains_what_a_film_misses_and_counts_it(
    library: Library,  # noqa: F811 — the fixture
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The trailer kind is a fake one: no test reaches a provider nor YouTube."""
    monkeypatch.setattr(kinds, "KINDS", (library.kind(),))
    _item, folder = library.movie("Solaris", "593", age=30 * DAY)
    bus, row = EventBus(), MagicMock()

    result = owed_retry.run(
        library.config,
        Settings(_env_file=None),  # type: ignore[call-arg]
        event_bus=bus,
        row=row,
        step_boundary=lambda *_args, **_kwargs: nullcontext(
            SimpleNamespace(provider_registry=MagicMock(), event_bus=bus)
        ),
        clock=lambda: library.now,
        sleep=lambda _seconds: None,
    )

    assert (folder / "Solaris-trailer.mp4").exists()
    assert (result.code, result.counts) == (0, {"found": 1, "tried": 1, "obtained": 1, "still_owed": 0})
    row.record_counts.assert_called_once_with(result.counts)


def test_an_instance_without_an_index_has_nothing_to_do(test_config: Config) -> None:
    """Before the first scan of the library."""
    result = owed_retry.run(
        test_config,
        Settings(_env_file=None),  # type: ignore[call-arg]
        event_bus=EventBus(),
        row=None,
    )

    assert (result.code, result.counts) == (0, {})
