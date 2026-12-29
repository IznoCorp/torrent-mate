"""What the sheet, the maintenance page and the health check read of what is owed."""

from __future__ import annotations

from dataclasses import replace

import pytest

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.jobs.health_check import check_media_owed, found_in_facts
from personalscraper.app.owed.reads import OwedThing
from personalscraper.app.store.owed_repository import ClosedLane, OwedRow
from personalscraper.owed import OwedKindId

from .conftest import DAY, HOUR, Library

_ADMIN = Actor.system(InstanceCeiling(forbidden=frozenset(), read_only=False), account_id="owner", name="Owner")


def _failing(library: Library, **changes: object) -> OwedRow:
    """A trailer failing for two days.

    Args:
        library: The library.
        **changes: What differs.

    Returns:
        Its row.
    """
    since = library.now - 2 * DAY
    row = OwedRow(
        "movie:tmdb:1",
        "trailer",
        since,
        cause="failed",
        attempts=2,
        next_try=library.now + HOUR,
        failing_since=since,
    )
    return replace(row, **changes)  # type: ignore[arg-type]


def test_a_medium_says_when_it_is_tried_again_the_closed_lane_included(library: Library) -> None:
    """Nothing is tried before the lane opens: the date said is that one."""
    library.store.owed.save(_failing(library))
    before = library.reads().of(["movie:tvdb:7", "movie:tmdb:1"])
    library.store.owed.close_lane(ClosedLane("youtube", library.now, 1, library.now + 6 * HOUR))

    assert before == (OwedThing(OwedKindId.TRAILER, "failed", library.now + HOUR),)  # type: ignore[arg-type]
    assert library.reads().of(["movie:tmdb:1"])[0].next_try_at == library.now + 6 * HOUR
    assert library.reads().of(["movie:tmdb:2"]) == ()


def test_the_list_names_the_media_of_the_library_alone(library: Library) -> None:
    """By title; what a filing noted of a medium not filed yet is not in it."""
    library.movie("Zeta", "1")
    library.movie("Alpha", "2")
    library.store.owed.save(_failing(library))
    library.store.owed.save(_failing(library, medium="movie:tmdb:2", next_try=None))
    library.store.owed.save(_failing(library, medium="movie:tmdb:3"))

    found = library.reads().read(_ADMIN)

    assert [(one.item.title, one.things[0].next_try_at) for one in found] == [
        ("Alpha", None),
        ("Zeta", library.now + HOUR),
    ]


@pytest.mark.parametrize(
    ("changes", "alerts"),
    [
        pytest.param({}, True, id="failing for two days"),
        pytest.param({"failing_since": "just now"}, False, id="failing for an hour"),
        pytest.param({"cause": "none_found", "failing_since": None}, False, id="exists nowhere"),
        pytest.param({"cause": None, "failing_since": None, "attempts": 0}, False, id="backlog never tried"),
        pytest.param({"next_try": None}, False, id="tried no more"),
    ],
)
def test_what_fails_for_a_day_alerts_and_what_exists_nowhere_does_not(
    library: Library, changes: dict[str, object], alerts: bool
) -> None:
    """The alert ends by itself: what exists nowhere would ring for ever."""
    if changes.get("failing_since") == "just now":
        changes = {**changes, "failing_since": library.now - HOUR}
    library.store.owed.save(_failing(library, **changes))

    assert library.reads().overdue() == int(alerts)


def test_a_lane_refused_for_a_day_alerts(library: Library) -> None:
    """A refusal spends no try: it would otherwise never be told."""
    library.store.owed.save(_failing(library, cause=None, failing_since=None, attempts=0))
    library.store.owed.close_lane(ClosedLane("youtube", library.now - 2 * DAY, 5, library.now + DAY))

    assert library.reads().overdue() == 1


def test_the_health_check_counts_them_and_pushes_no_number(library: Library) -> None:
    """A number in the push would send it again each time one more fails or comes."""
    assert check_media_owed(library.config) == []
    library.store.owed.save(_failing(library, since=1.0, failing_since=1.0))
    library.store.owed.save(_failing(library, medium="movie:tmdb:2", since=1.0, failing_since=1.0))

    [anomaly] = check_media_owed(library.config)

    assert (anomaly.code, anomaly.params) == ("system.service_down.media_owed", {})  # type: ignore[attr-defined]
    assert found_in_facts([anomaly]) == {"count": 1, "media_owed": 2}
