"""The ``owed-retry`` job over the real services: one pass, its figures on the row, nothing without an index."""

from __future__ import annotations

from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from personalscraper.app.jobs import owed_retry
from personalscraper.app.owed import kinds
from personalscraper.app.owed.model import Attempt, Outcome
from personalscraper.app.tunnels.model import Rung, RungEntry, RungState, Tunnel, TunnelId, TunnelState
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


def _pass(library: Library) -> None:  # noqa: F811 — the fixture
    """One pass of the job.

    Args:
        library: The library.
    """
    bus = EventBus()
    owed_retry.run(
        library.config,
        Settings(_env_file=None),  # type: ignore[call-arg]
        event_bus=bus,
        row=None,
        step_boundary=lambda *_args, **_kwargs: nullcontext(
            SimpleNamespace(provider_registry=MagicMock(), event_bus=bus)
        ),
        clock=lambda: library.now,
        sleep=lambda _seconds: None,
    )


def _journey(library: Library, folder: Path, state: TunnelState = TunnelState.DONE) -> None:  # noqa: F811 — idem
    """A journey that filed its film without the trailer.

    Args:
        library: The library.
        folder: Where.
        state: How it stands.
    """
    library.store.tunnels.save(
        Tunnel(
            id=TunnelId(folder.name),
            created_at=1,
            updated_at=5,
            filed_path=str(folder),
            rung=Rung.PLEX,
            state=state,
            rungs=[
                RungEntry(Rung.TRAILERS, RungState.RUNNING, 1, 2),
                RungEntry(Rung.DISPATCH, RungState.DONE, 2, 3),
            ],
        )
    )


def _without(library: Library, folder: Path) -> bool:  # noqa: F811 — idem
    """Whether the film's journey still says its trailer is to come."""
    tunnel = library.store.tunnels.get(TunnelId(folder.name))
    assert tunnel is not None
    assert [stay.left_at for stay in tunnel.rungs] == [2, 3]
    return tunnel.without_trailer


def test_a_trailer_that_comes_closes_its_line_of_the_journey(
    library: Library,  # noqa: F811 — the fixture
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The journey said « bande-annonce : en attente » for good; one still without it goes on saying so."""
    monkeypatch.setattr(kinds, "KINDS", (library.kind(),))
    _item, came = library.movie("Solaris", "593", age=30 * DAY)
    _other, still = library.movie("Stalker", "1398", age=30 * DAY)
    library.answers["Stalker"] = Attempt(Outcome.NOTHING)
    _journey(library, came)
    _journey(library, still)

    _pass(library)

    assert (_without(library, came), _without(library, still)) == (False, True)


def test_a_trailer_a_person_put_there_closes_it_too_and_an_open_journey_keeps_its_own(
    library: Library,  # noqa: F811 — the fixture
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Nothing was owed: the daily look reads the folder. A journey opened again writes its own stays."""
    monkeypatch.setattr(kinds, "KINDS", (library.kind(),))
    folders = [library.movie(title, tmdb)[1] for title, tmdb in (("Solaris", "593"), ("Stalker", "1398"))]
    for folder in folders:
        (folder / f"{folder.name}-trailer.mp4").write_bytes(b"trailer")
    _journey(library, folders[0])
    _journey(library, folders[1], TunnelState.QUEUED)

    _pass(library)

    assert [_without(library, folder) for folder in folders] == [False, True]
