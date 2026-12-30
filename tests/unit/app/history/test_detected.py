"""What a detection's step says of the media it detected: how many were found available, how many were taken.

The detection records the wanted rows it opened; the figures are read from those rows, so they say what the
search and the grab passes did for these very media since, whenever they ran.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest

from personalscraper.acquire.domain import FollowedSeries, WantedItem
from personalscraper.acquire.refusals import RefusalCause, SearchRefusals
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.app.history.detected import with_what_became
from personalscraper.app.history.run_reader import PipelineStepRecord, RunRow, _step_records
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.identity import MediaRef

_REF = MediaRef(tvdb_id=4242)


@pytest.fixture
def acquire(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """A fresh ``acquire.db``.

    Args:
        tmp_path: The test's directory.

    Yields:
        The store.
    """
    store = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield store
    finally:
        store.close()


def _episodes(store: ConcreteAcquireStore, count: int) -> tuple[int, list[int]]:
    """Want the first episodes of a followed show.

    Args:
        store: The acquire store.
        count: How many.

    Returns:
        The follow, and the rows.
    """
    followed = store.follow.add(FollowedSeries(media_ref=_REF, title="Nebula", added_at=1))
    rows = [
        store.wanted.add(
            WantedItem(
                media_ref=_REF,
                kind="episode",
                status="pending",
                enqueued_at=1,
                followed_id=followed,
                season=1,
                episode=number,
            )
        )
        for number in range(1, count + 1)
    ]
    return followed, rows


def _left(tmp_path: Path, wanted_id: int, **values: object) -> None:
    """Leave a row as a pass leaves it.

    Args:
        tmp_path: The test's directory.
        wanted_id: The row.
        **values: Its columns.
    """
    sets = ", ".join(f"{column} = ?" for column in values)
    with closing(sqlite3.connect(tmp_path / "acquire.db")) as conn, conn:
        conn.execute(f"UPDATE wanted SET {sets} WHERE id = ?", (*values.values(), wanted_id))


def _detection(wanted_ids: list[int]) -> RunRow:
    """A detection's run, as ``pipeline_run`` holds it.

    Args:
        wanted_ids: The rows it opened.

    Returns:
        The run.
    """
    step = PipelineStepRecord(
        name="follow-detect", status="success", counts={"enqueued": len(wanted_ids)}, wanted_ids=tuple(wanted_ids)
    )
    return RunRow(
        run_uid="detection",
        trigger="web",
        dry_run=False,
        started_at=1.0,
        ended_at=2.0,
        outcome="success",
        kind="maintenance",
        command="follow-detect",
        options_json=None,
        steps=(step,),
    )


def test_the_figures_follow_the_search_and_the_grab(acquire: ConcreteAcquireStore, tmp_path: Path) -> None:
    """Four episodes detected: one taken, one found and waiting, one searched in vain, one not searched yet."""
    _, (taken, found, in_vain, untouched) = _episodes(acquire, 4)
    row = _detection([taken, found, in_vain, untouched])
    db = tmp_path / "acquire.db"

    before = with_what_became(db, row).steps[0].counts
    assert before is not None
    assert (before["available"], before["grabbed"], before["unsearched"]) == (0, 0, 4)

    _left(tmp_path, taken, status="grabbed", grabbed_hash="a" * 40, last_search_at=5)
    _left(tmp_path, found, status="available", last_search_at=5)
    _left(tmp_path, in_vain, last_search_at=5)

    after = with_what_became(db, row).steps[0].counts
    assert after is not None
    assert (after["enqueued"], after["available"], after["grabbed"], after["unsearched"]) == (4, 2, 1, 1)


def test_a_verdict_kept_with_no_date_is_a_search_made(acquire: ConcreteAcquireStore, tmp_path: Path) -> None:
    """A request made due again keeps what its last search concluded: it is not one no search reached."""
    _, (carried, untouched) = _episodes(acquire, 2)
    _left(tmp_path, carried, last_search_at=None, last_search_outcome="no_candidates")

    counts = with_what_became(tmp_path / "acquire.db", _detection([carried, untouched])).steps[0].counts

    assert counts is not None
    assert counts["unsearched"] == 1


def test_a_search_that_concluded_nothing_says_so_whatever_an_earlier_one_kept(
    acquire: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """The releases kept for a person's pick stay on the row: the run's line says what its last search met."""
    _, (silent, starved) = _episodes(acquire, 2)
    kept = SearchRefusals(raw=2, causes={RefusalCause.YEAR: 2}, accepted_audio=("VF",))
    for wanted_id in (silent, starved):
        acquire.wanted.record_search_outcome(wanted_id, "all_filtered", 0, refusals=kept)
        _left(tmp_path, wanted_id, last_search_at=5)
    acquire.wanted.record_search_outcome(silent, "trackers_unavailable", None)
    dead = SearchRefusals(raw=1, causes={RefusalCause.SEEDERS: 1}, accepted_audio=("VF",))
    acquire.wanted.record_search_outcome(starved, "no_seeders", None, refusals=dead)

    causes = with_what_became(tmp_path / "acquire.db", _detection([silent, starved])).steps[0].not_taken

    assert causes is not None
    assert {(one.inconclusive, one.refusals) for one in causes if one.refusals is None} == {(True, None)}
    assert [one.refusals for one in causes if one.refusals is not None] == [dead]


def test_an_episode_its_season_absorbed_is_read_from_the_season(acquire: ConcreteAcquireStore, tmp_path: Path) -> None:
    """The season's release brings the episode: the episode's figure is the season row's."""
    followed, (episode,) = _episodes(acquire, 1)
    season = acquire.wanted.add(
        WantedItem(media_ref=_REF, kind="season", status="pending", enqueued_at=1, followed_id=followed, season=1)
    )
    _left(tmp_path, season, status="grabbed", grabbed_hash="b" * 40, last_search_at=5)
    _left(tmp_path, episode, status="absorbed", absorbed_by=season)

    counts = with_what_became(tmp_path / "acquire.db", _detection([episode])).steps[0].counts

    assert counts is not None
    assert (counts["available"], counts["grabbed"], counts["unsearched"]) == (1, 1, 0)


def test_a_store_that_cannot_be_read_adds_no_figure(tmp_path: Path) -> None:
    """No figure is invented: a detection whose rows cannot be read keeps what it recorded."""
    row = _detection([1])

    assert with_what_became(tmp_path / "absent.db", row) == row


def test_a_detection_that_opened_nothing_says_nothing_of_a_search(tmp_path: Path) -> None:
    """« Rien de neuf » carries no « 0 disponible »: there was nothing to search."""  # french-ok: what the screen says
    row = _detection([])

    assert with_what_became(tmp_path / "acquire.db", row) == row


def test_the_recorded_rows_are_read_back_and_a_malformed_one_is_left_out() -> None:
    """The step's ``wanted_ids`` are read as integers; anything else is absent, an older step names none."""
    read = _step_records('[{"name": "follow-detect", "wanted_ids": [4, "x", true, 9]}, {"name": "search"}]')

    assert [step.wanted_ids for step in read] == [(4, 9), ()]
