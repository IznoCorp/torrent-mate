"""A grab pass refused by its scope, or facing an unreadable client, ends the job in error (audit SV-5, V-6).

The pass skips every row and returns zero counts. Read as « nothing to grab », it exited 0 and its run
row closed ``success``: the preprod or dev grab sat idle, each row « À récupérer » with no reason on it.
The job now says the pass did not run, and why, in the run row's error.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from personalscraper.acquire.domain import WantedItem
from personalscraper.acquire.service import AcquisitionService
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api._contracts import ApiError
from personalscraper.app.supervisor.acquisition_execution import (
    AcquisitionEngine,
    AcquisitionUnavailable,
    run_acquisition_job,
)
from personalscraper.app.supervisor.model import AcquisitionJob, JobKind
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.identity import MediaRef
from tests._follows import seeded
from tests.acquire.test_chosen_release import _last_grab
from tests.acquire.test_grab_scope import SCOPE, _CategoryClient, _orchestrator


class _Unreadable(_CategoryClient):
    """A client whose category read fails, like one that cannot be reached."""

    def get_categories(self) -> dict[str, str]:
        """Fail like a client that cannot be reached."""
        raise ApiError("qbit unreachable", http_status=None)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """A real acquire store holding one available row."""
    opened = seeded(build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db")))
    opened.wanted.add(
        WantedItem(
            media_ref=MediaRef(tvdb_id=11111),
            kind="movie",
            status="available",
            enqueued_at=int(time.time()),
            followed_id=1,
        )
    )
    try:
        yield opened
    finally:
        opened.close()


def _engine(store: ConcreteAcquireStore, client: _CategoryClient) -> AcquisitionEngine:
    """An engine whose grab pass is the real service over a scoped orchestrator on *client*."""
    config = MagicMock()
    config.acquire = AcquireConfig()
    service = AcquisitionService(
        store=store,
        orchestrator=_orchestrator(client, scope=SCOPE, candidates=[]),
        event_bus=MagicMock(),
        config=config,
    )
    return AcquisitionEngine(grab=service)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("client", "reason"),
    [
        (_CategoryClient({"prod": "/downloads/complete"}), "category_missing"),
        (_CategoryClient({"tm-preprod": "/elsewhere/complete"}), "category_save_path"),
        (_Unreadable({}), "category_check_failed"),
    ],
    ids=["category-missing", "save-path-outside-root", "client-unreadable"],
)
def test_a_grab_pass_refused_by_its_scope_ends_the_job_in_error_with_its_reason(
    store: ConcreteAcquireStore, client: _CategoryClient, reason: str
) -> None:
    """The row closes ``error`` and names why, never ``success`` with zero counts."""
    with pytest.raises(AcquisitionUnavailable, match=reason):
        run_acquisition_job(AcquisitionJob(JobKind.GRAB), _engine(store, client), run_uid="uid")  # type: ignore[arg-type]


def test_a_grab_pass_the_scope_allows_still_ends_in_success(store: ConcreteAcquireStore) -> None:
    """Control: a category that exists under the scope's root lets the pass run and the job exit 0."""
    client = _CategoryClient({"tm-preprod": "/downloads/preprod/complete"})

    assert run_acquisition_job(AcquisitionJob(JobKind.GRAB), _engine(store, client), run_uid="uid") == 0  # type: ignore[arg-type]


def test_a_refused_pass_records_its_counts_before_the_job_ends_in_error(store: ConcreteAcquireStore) -> None:
    """The reconcile before the pass really ran: its numbers reach the row, then the error."""
    recorded: list[str] = []

    with pytest.raises(AcquisitionUnavailable):
        run_acquisition_job(
            AcquisitionJob(JobKind.GRAB),
            _engine(store, _Unreadable({})),
            run_uid="uid",  # type: ignore[arg-type]
            record=lambda command, counts, status="success", **_: recorded.append(command),
        )

    assert recorded == ["grab"]


def test_an_unnamed_refused_pass_leaves_every_row_as_it_was(store: ConcreteAcquireStore) -> None:
    """The refusal writes nothing on the rows: still available, no failed grab on them."""
    with pytest.raises(AcquisitionUnavailable):
        run_acquisition_job(AcquisitionJob(JobKind.GRAB), _engine(store, _Unreadable({})), run_uid="uid")  # type: ignore[arg-type]

    rows = store.wanted.list_available()
    assert [row.status for row in rows] == ["available"]
    assert _last_grab(store, rows[0].id) == (None, None)  # type: ignore[arg-type]


def test_a_named_pick_on_an_unreadable_client_ends_in_error_with_the_reason_and_stays_held(
    store: ConcreteAcquireStore,
) -> None:
    """The error names the refusal, not « the pass exited 1 »; the hold that keeps a substitute out is still written."""
    wanted_id = store.wanted.list_available()[0].id
    assert wanted_id is not None
    job = AcquisitionJob(JobKind.GRAB, followed_id=1, release="Some.Release.1080p", wanted_id=wanted_id)

    with pytest.raises(AcquisitionUnavailable, match="category_check_failed"):
        run_acquisition_job(job, _engine(store, _Unreadable({})), run_uid="uid")  # type: ignore[arg-type]

    assert _last_grab(store, wanted_id)[0] == "chosen_release_failed"


def test_the_reason_of_a_refusal_does_not_outlive_the_next_check() -> None:
    """A client that comes back lets the next pass run: its check leaves no stale reason behind."""
    client = _CategoryClient({})
    orchestrator = _orchestrator(client, scope=SCOPE)

    assert orchestrator.scope_allows_grab() is False
    assert orchestrator.scope_refusal == "category_missing"

    client.categories["tm-preprod"] = "/downloads/preprod/complete"

    assert orchestrator.scope_allows_grab() is True
    assert orchestrator.scope_refusal is None


@pytest.mark.parametrize(
    ("categories", "code", "params"),
    [
        ({}, "torrent_category_missing", {"category": "tm-preprod"}),
        ({"tm-preprod": "/elsewhere"}, "torrent_category_misplaced", {"category": "tm-preprod"}),
        (None, "torrent_client_unread", {}),
    ],
)
def test_a_refused_pass_names_its_obstacle_for_the_interface(
    store: ConcreteAcquireStore, categories: dict[str, str] | None, code: str, params: dict[str, str]
) -> None:
    """A run of the preprod read « le moteur a rencontré une erreur inattendue » for a category to create (12-29)."""
    client = _Unreadable({}) if categories is None else _CategoryClient(categories)

    with pytest.raises(AcquisitionUnavailable) as refused:
        run_acquisition_job(AcquisitionJob(JobKind.GRAB), _engine(store, client), run_uid="uid")  # type: ignore[arg-type]

    assert (refused.value.code, refused.value.params) == (code, params)  # type: ignore[attr-defined]
