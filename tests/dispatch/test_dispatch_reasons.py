"""Every text the dispatch step writes comes with its code, one test per code.

The sites that decide are driven through the real dispatch template over fake disks; the
report is the one ``record`` builds from the result.
"""

# ruff: noqa: F811 — an imported fixture is a test's parameter of the same name

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.conf import ids as CID
from personalscraper.conf import sandbox_guard
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.dispatch._identity import merge_identity_conflict, replace_identity_conflict
from personalscraper.dispatch._item import DispatchSpec, _dispatch_item
from personalscraper.dispatch._movie import _replace_guard
from personalscraper.dispatch._types import DispatchResult
from personalscraper.dispatch.dispatcher import Dispatcher
from personalscraper.dispatch.media_index import MediaIndex
from personalscraper.dispatch.run import _record_dispatch_terminal, run_dispatch
from personalscraper.models import StepReport
from personalscraper.reports.reasons import StepReason, StepReasonCode
from personalscraper.verify.verifier import VerifyResult
from tests.dispatch.test_dispatch_item import (  # noqa: F401 — fixtures
    _FakeTransfer,
    _make_media_dir,
    _rsync_available,
    _seed_existing_movie,
    _spec,
    char_config,
    char_db_path,
    char_disks,
)

_NAME = "Dune (2021)"


@pytest.fixture()
def dispatcher(char_config: Config, char_db_path: Path, _rsync_available: None) -> Iterator[Dispatcher]:
    """A dispatcher over the fake disks and their index.

    Args:
        char_config: The dispatch config.
        char_db_path: The index database.
        _rsync_available: Skips without rsync.

    Yields:
        The dispatcher.
    """
    index = MediaIndex(char_db_path, event_bus=EventBus())
    try:
        yield Dispatcher(char_config, Settings(), index, event_bus=EventBus())
    finally:
        index.close()


@pytest.fixture()
def source(tmp_path: Path) -> Path:
    """A staged movie.

    Args:
        tmp_path: The test's directory.

    Returns:
        Its folder.
    """
    return _make_media_dir(tmp_path / "staging_src", _NAME, {"new.mkv": b"y" * 16})


def _report(result: DispatchResult) -> StepReport:
    """Record one dispatch result into a fresh report.

    Args:
        result: The medium's result.

    Returns:
        The step's report.
    """
    report = StepReport(name="dispatch")
    _record_dispatch_terminal(report, EventBus(), result)
    return report


def _filed(dispatcher: Dispatcher, source: Path, spec: DispatchSpec) -> list[StepReason]:
    """File the movie and give the report's codes.

    Args:
        dispatcher: The dispatcher.
        source: The staged movie.
        spec: The family's rules.

    Returns:
        The reasons.
    """
    return _report(_dispatch_item(dispatcher, source, CID.MOVIES, spec)).reasons


@pytest.fixture()
def existing(char_config: Config, char_db_path: Path, char_disks: list[Path]) -> Path:
    """The same movie already on the first disk.

    Args:
        char_config: The dispatch config.
        char_db_path: The index database.
        char_disks: The fake disks.

    Returns:
        Its folder there.
    """
    return _seed_existing_movie(char_config, char_db_path, char_disks, _NAME)


@pytest.mark.parametrize(
    ("action", "code"),
    [("replaced", StepReasonCode.DISPATCH_REPLACED), ("merged", StepReasonCode.DISPATCH_MERGED)],
)
def test_a_filed_over_copy_names_its_disk(
    dispatcher: Dispatcher, source: Path, existing: Path, action: Any, code: StepReasonCode
) -> None:
    """A supersede."""
    spec = _spec(existing_action=action, transfer_fn=_FakeTransfer(success=True, destroyed=False))

    assert _filed(dispatcher, source, spec) == [StepReason(code, {"name": _NAME, "disk": "disk1"})]


def test_a_new_medium_names_its_disk(dispatcher: Dispatcher, source: Path) -> None:
    """A move to the most free disk."""
    with patch.object(dispatcher, "_move_new", return_value=True):
        result = _dispatch_item(dispatcher, source, CID.MOVIES, _spec(transfer_fn=MagicMock()))

    assert _report(result).reasons == [StepReason(StepReasonCode.DISPATCH_MOVED, {"name": _NAME, "disk": result.disk})]


def test_a_failed_transfer_gives_its_code(dispatcher: Dispatcher, source: Path, existing: Path) -> None:
    """A supersede whose transfer did not succeed."""
    spec = _spec(transfer_fn=_FakeTransfer(success=False, destroyed=False))

    assert _filed(dispatcher, source, spec) == [StepReason(StepReasonCode.DISPATCH_FAILED, {"name": _NAME})]


def test_a_failed_move_gives_its_code(dispatcher: Dispatcher, source: Path) -> None:
    """A new medium whose move did not succeed."""
    with patch.object(dispatcher, "_move_new", return_value=False):
        reasons = _filed(dispatcher, source, _spec(transfer_fn=MagicMock()))

    assert reasons == [StepReason(StepReasonCode.DISPATCH_FAILED, {"name": _NAME})]


def test_a_full_disk_is_named(dispatcher: Dispatcher, source: Path, existing: Path) -> None:
    """The disk of the copy in place has no room."""
    dispatcher.config.thresholds.min_free_space_disk_gb = 10**9

    assert _filed(dispatcher, source, _spec(transfer_fn=MagicMock())) == [
        StepReason(StepReasonCode.DISPATCH_DISK_FULL, {"name": _NAME, "disk": "disk1"})
    ]


def test_no_disk_with_room_names_the_category(dispatcher: Dispatcher, source: Path) -> None:
    """A new medium no disk may take."""
    dispatcher.config.thresholds.min_free_space_disk_gb = 10**9

    assert _filed(dispatcher, source, _spec(transfer_fn=MagicMock())) == [
        StepReason(StepReasonCode.DISPATCH_NO_DISK_WITH_ROOM, {"name": _NAME, "category": CID.MOVIES})
    ]


def test_illegal_names_give_their_code(dispatcher: Dispatcher, source: Path) -> None:
    """The destination's filesystem refuses a file name."""
    with patch("personalscraper.dispatch._transfer.has_ntfs_illegal_names", return_value=True):
        reasons = _filed(dispatcher, source, _spec(transfer_fn=MagicMock()))

    assert reasons == [StepReason(StepReasonCode.DISPATCH_ILLEGAL_NAMES, {"name": _NAME})]


def test_a_refused_destination_gives_its_code(dispatcher: Dispatcher, source: Path, existing: Path) -> None:
    """The sandbox guard refused."""
    with patch(
        "personalscraper.dispatch._item.assert_all_within_sandbox",
        side_effect=sandbox_guard.SandboxGuardError("outside"),
    ):
        reasons = _filed(dispatcher, source, _spec(transfer_fn=MagicMock()))

    assert reasons == [StepReason(StepReasonCode.DISPATCH_DESTINATION_REFUSED, {"name": _NAME})]


@pytest.mark.parametrize(
    ("guard", "nfo", "tag", "action", "code"),
    [
        (
            replace_identity_conflict,
            "Dune.nfo",
            "movie",
            "replaced",
            StepReasonCode.DISPATCH_REPLACE_IDENTITY_CONFLICT,
        ),
        (merge_identity_conflict, "tvshow.nfo", "tvshow", "merged", StepReasonCode.DISPATCH_MERGE_IDENTITY_CONFLICT),
    ],
)
def test_another_medium_in_place_names_both_ids(
    dispatcher: Dispatcher,
    source: Path,
    existing: Path,
    guard: Any,
    nfo: str,
    tag: str,
    action: Any,
    code: StepReasonCode,
) -> None:
    """The real guards: the provider and the two ids that differ."""
    (source / nfo).write_text(f'<{tag}><uniqueid type="tmdb">11</uniqueid></{tag}>')
    (existing / nfo).write_text(f'<{tag}><uniqueid type="tmdb">22</uniqueid></{tag}>')
    spec = _spec(existing_action=action, transfer_fn=MagicMock(), identity_guard=guard)

    assert _filed(dispatcher, source, spec) == [
        StepReason(code, {"name": _NAME, "provider": "tmdb", "sourceId": "11", "targetId": "22"})
    ]


@pytest.mark.parametrize(
    ("staged", "in_place", "cause"),
    [
        ('<movie><uniqueid type="tmdb">11</uniqueid></movie>', "<movie><id>tt0000001</id></movie>", "old_style_nfo"),
        ('<movie><uniqueid type="tmdb">11</uniqueid></movie>', None, "no_id"),
        ("<movie><title>Dune</title></movie>", '<movie><uniqueid type="tmdb">11</uniqueid></movie>', "staged_no_id"),
        (
            '<movie><uniqueid type="tmdb">11</uniqueid></movie>',
            '<movie><uniqueid type="imdb">tt0000001</uniqueid></movie>',
            "no_common_provider",
        ),
    ],
)
def test_an_unproven_identity_names_its_cause(
    dispatcher: Dispatcher, source: Path, existing: Path, staged: str, in_place: str | None, cause: str
) -> None:
    """The real guard vetoes for want of proof: the reason carries what lacked (row 949)."""
    (source / "Dune.nfo").write_text(staged)
    for old in existing.glob("*.nfo"):
        old.unlink()
    if in_place is not None:
        (existing / "Dune.nfo").write_text(in_place)
    spec = _spec(existing_action="replaced", transfer_fn=MagicMock(), identity_guard=replace_identity_conflict)

    assert _filed(dispatcher, source, spec) == [
        StepReason(StepReasonCode.DISPATCH_IDENTITY_UNVERIFIED, {"name": _NAME, "cause": cause})
    ]


@pytest.mark.parametrize(
    ("staged", "in_place", "cause"),
    [
        ('<tvshow><uniqueid type="tvdb">11</uniqueid></tvshow>', None, "no_id"),
        (
            "<tvshow><title>Dune</title></tvshow>",
            '<tvshow><uniqueid type="tvdb">11</uniqueid></tvshow>',
            "staged_no_id",
        ),
        (
            '<tvshow><uniqueid type="tvdb">11</uniqueid></tvshow>',
            '<tvshow><uniqueid type="imdb">tt0000001</uniqueid></tvshow>',
            "no_common_provider",
        ),
        ('<tvshow><uniqueid type="tvdb">11</uniqueid></tvshow>', "DIRECTORY", "unreadable"),
    ],
)
def test_an_unproven_show_identity_names_its_cause(
    dispatcher: Dispatcher, source: Path, existing: Path, staged: str, in_place: str | None, cause: str
) -> None:
    """The real merge guard vetoes for want of proof: the reason carries what lacked in ``tvshow.nfo`` (row 949)."""
    (source / "tvshow.nfo").write_text(staged)
    if in_place == "DIRECTORY":
        (existing / "tvshow.nfo").mkdir()  # reading it raises IsADirectoryError
    elif in_place is not None:
        (existing / "tvshow.nfo").write_text(in_place)
    spec = _spec(existing_action="merged", transfer_fn=MagicMock(), identity_guard=merge_identity_conflict)

    assert _filed(dispatcher, source, spec) == [
        StepReason(StepReasonCode.DISPATCH_IDENTITY_UNVERIFIED, {"name": _NAME, "cause": cause})
    ]


def test_a_merge_landing_veto_says_its_own_code_never_an_identity_cause(
    dispatcher: Dispatcher, source: Path, existing: Path
) -> None:
    """A merge landing in place vetoes while both NFOs agree: the landing's own code, never ``no_id`` (row 949).

    The guard's veto carries its own reason (a GuardVeto), answered before the ids and the cause are read.
    """
    nfo = '<movie><uniqueid type="tmdb">11</uniqueid></movie>'
    (source / "Dune.nfo").write_text(nfo)
    (existing / "Dune.nfo").write_text(nfo)
    (existing / ".merging-Dune.mkv").write_bytes(b"landing")
    spec = _spec(existing_action="replaced", transfer_fn=MagicMock(), identity_guard=_replace_guard)

    assert _filed(dispatcher, source, spec) == [
        StepReason(StepReasonCode.DISPATCH_MERGE_LANDING_KEPT, {"name": _NAME, "path": str(existing)})
    ]


def test_a_plain_veto_over_two_provable_sides_claims_no_cause(
    dispatcher: Dispatcher, source: Path, existing: Path
) -> None:
    """A veto without its own reason, both NFOs agreeing: unverified with the name alone, no cause claimed (row 949).

    No real guard vetoes two provable sides with a plain refusal any more (the landing and unlisted vetoes carry their
    own reason): a stand-in guard drives the branch that writes the cause only when one is told.
    """
    nfo = '<movie><uniqueid type="tmdb">11</uniqueid></movie>'
    (source / "Dune.nfo").write_text(nfo)
    (existing / "Dune.nfo").write_text(nfo)
    spec = _spec(existing_action="replaced", transfer_fn=MagicMock(), identity_guard=lambda _src, _dest: "refused")

    assert _filed(dispatcher, source, spec) == [
        StepReason(StepReasonCode.DISPATCH_IDENTITY_UNVERIFIED, {"name": _NAME})
    ]


def test_a_failure_telling_the_cause_never_turns_the_veto_into_a_filing(
    dispatcher: Dispatcher, source: Path, existing: Path
) -> None:
    """Telling the cause breaks: the medium is still not filed, and the reason claims no cause (row 949)."""
    (source / "Dune.nfo").write_text('<movie><uniqueid type="tmdb">11</uniqueid></movie>')
    for old in existing.glob("*.nfo"):
        old.unlink()
    spec = _spec(existing_action="replaced", transfer_fn=MagicMock(), identity_guard=replace_identity_conflict)

    with patch("personalscraper.dispatch._identity._unverified_cause", side_effect=RuntimeError("broken")):
        result = _dispatch_item(dispatcher, source, CID.MOVIES, spec)

    assert result.action == "skipped"
    assert result.step_reason == StepReason(StepReasonCode.DISPATCH_IDENTITY_UNVERIFIED, {"name": _NAME})
    assert source.exists()


def test_a_superseded_medium_names_the_winner(dispatcher: Dispatcher, source: Path, existing: Path) -> None:
    """A later choice holds the place."""
    precedence = MagicMock()
    precedence.held_by.return_value = "Dune.2021.2160p"

    result = _dispatch_item(dispatcher, source, CID.MOVIES, _spec(transfer_fn=MagicMock()), precedence=precedence)

    assert _report(result).reasons == [
        StepReason(StepReasonCode.DISPATCH_SUPERSEDED, {"name": _NAME, "winner": "Dune.2021.2160p"})
    ]


def test_no_category_gives_its_code(dispatcher: Dispatcher, source: Path) -> None:
    """The batch leaves it in staging."""
    [result] = dispatcher.process([VerifyResult(media_path=source, media_type="movie", status="valid")])

    assert _report(result).reasons == [StepReason(StepReasonCode.DISPATCH_NO_CATEGORY, {"name": _NAME})]


@pytest.mark.parametrize(
    ("dry_run", "code"),
    [(False, StepReasonCode.DISPATCH_ORPHANS_CLEANED), (True, StepReasonCode.DISPATCH_WOULD_CLEAN_ORPHANS)],
)
def test_swept_orphans_are_counted_first(
    char_config: Config,
    _rsync_available: None,
    dry_run: bool,
    code: StepReasonCode,
) -> None:
    """The sweep's code heads the codes."""
    with patch("personalscraper.dispatch.run._sweep_dispatch_orphans", return_value=2):
        report, _ = run_dispatch(Settings(), char_config, dry_run=dry_run, verified=[], event_bus=EventBus())

    assert report.details == []
    assert report.reasons == [StepReason(code, {"count": 2})]


@pytest.mark.parametrize("copier", ["deepcopy", "pickle"])
def test_a_guard_veto_keeps_its_text_and_reason_through_a_copy(copier: str) -> None:
    """A deep copy (``dataclasses.asdict`` makes one) or a pickle of a guard's veto keeps both parts (row 933)."""
    import copy
    import pickle

    from personalscraper.dispatch._types import GuardVeto

    reason = StepReason(StepReasonCode.DISPATCH_FOLDER_UNLISTED, {"name": "Invented Show (2024)", "path": "/disk/x"})
    veto = GuardVeto("Not merged: /disk/x cannot be listed whole, what it holds is unknown", reason)

    copied = copy.deepcopy(veto) if copier == "deepcopy" else pickle.loads(pickle.dumps(veto))

    assert isinstance(copied, GuardVeto)
    assert (str(copied), copied.step_reason) == (str(veto), reason)
