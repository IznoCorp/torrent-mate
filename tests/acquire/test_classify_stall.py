"""reswitch Phase 2 — classify_stall_reason verdict matrix.

The auto-reswitch acts ONLY on a ``STALLED_DEAD`` verdict, so the boundary
between dead / recoverable / healthy must be exact: a false ``STALLED_DEAD``
throws away a download that would have resumed; a missed one leaves a silent
« en cours » lie. This exercises every branch.
"""

from __future__ import annotations

import pytest

from personalscraper.acquire._stall import DEAD_SWARM_MIN_AGE_S, StallVerdict, classify_stall_reason
from personalscraper.api.torrent._base import TorrentErrorCode, TorrentItem

_DEAD_AFTER = 3600.0  # 1 h hard deadline for these cases.
_PAST_GRACE = DEAD_SWARM_MIN_AGE_S + 300.0  # old enough for a confirmed 0 to count, young enough for the deadline.


def _item(
    *,
    state: str,
    progress: float = 0.0,
    swarm_seeds: int | None = None,
    error_code: TorrentErrorCode | None = None,
) -> TorrentItem:
    """A TorrentItem carrying only the fields classify_stall_reason reads."""
    return TorrentItem(
        hash="h",
        name="n",
        size_bytes=1,
        progress=progress,
        state=state,
        swarm_seeds=swarm_seeds,
        error_code=error_code,
    )


class TestBroken:
    """A broken INCOMPLETE torrent is dead; a COMPLETE one is left alone (review M2)."""

    def test_error_code_is_dead_when_incomplete(self) -> None:
        """An error_code on an unfinished download ⇒ dead (switch it)."""
        item = _item(state="downloading", progress=0.5, swarm_seeds=50, error_code=TorrentErrorCode.CLIENT_ERROR)
        # Audits A2 and [d95a32] 1: an earlier reading saw it broken, longer than the deadline ago.
        verdict, _reason = classify_stall_reason(item, 1.0, dead_after_s=_DEAD_AFTER, stalled_for_s=_DEAD_AFTER + 1)
        assert verdict is StallVerdict.STALLED_DEAD

    def test_complete_errored_torrent_is_not_dead(self) -> None:
        """A 100 %-done torrent is never reswitched — its files/seed must not be deleted.

        Review M2: reswitch deletes files, so a complete download (possibly
        seeding under an obligation) that transiently errors must fall through to
        HEALTHY, not STALLED_DEAD.
        """
        item = _item(state="error", progress=1.0, swarm_seeds=0, error_code=TorrentErrorCode.MISSING_FILES)
        assert classify_stall_reason(item, 1.0, dead_after_s=_DEAD_AFTER)[0] is StallVerdict.HEALTHY


class TestHealthy:
    """Non-stalled states are healthy regardless of progress/swarm."""

    @pytest.mark.parametrize("state", ["downloading", "uploading", "forcedDL", "stalledUP", "checkingDL"])
    def test_non_stalled_states_are_healthy(self, state: str) -> None:
        """Any non-stalled download/seed state is HEALTHY, even with 0 swarm."""
        item = _item(state=state, progress=0.0, swarm_seeds=0)
        assert classify_stall_reason(item, 999_999.0, dead_after_s=_DEAD_AFTER)[0] is StallVerdict.HEALTHY


class TestComplete:
    """A torrent the client reads complete is HEALTHY whatever its state (auditor F1)."""

    @pytest.mark.parametrize("state", ["stalledDL", "metaDL"])
    @pytest.mark.parametrize("swarm_seeds", [0, None])
    def test_complete_torrent_in_a_stalled_state_is_healthy(self, state: str, swarm_seeds: int | None) -> None:
        """Progress 1.0 in stalledDL or metaDL, past the deadline and with a dead swarm, is never stalled."""
        item = _item(state=state, progress=1.0, swarm_seeds=swarm_seeds)
        verdict, _reason = classify_stall_reason(
            item, 999_999.0, dead_after_s=_DEAD_AFTER, stalled_for_s=_DEAD_AFTER + 1
        )
        assert verdict is StallVerdict.HEALTHY


class TestStalledDead:
    """Stalled + (dead swarm | past deadline) ⇒ dead."""

    def test_stalled_zero_progress_dead_swarm_is_dead(self) -> None:
        """StalledDL + 0 % + 0 known seeds ⇒ dead now (never started, no swarm)."""
        item = _item(state="stalledDL", progress=0.0, swarm_seeds=0)
        assert classify_stall_reason(item, _PAST_GRACE, dead_after_s=_DEAD_AFTER)[0] is StallVerdict.STALLED_DEAD

    def test_metadl_zero_progress_dead_swarm_is_dead(self) -> None:
        """A metaDL magnet with a dead swarm never resolves ⇒ dead."""
        item = _item(state="metaDL", progress=0.0, swarm_seeds=0)
        assert classify_stall_reason(item, _PAST_GRACE, dead_after_s=_DEAD_AFTER)[0] is StallVerdict.STALLED_DEAD

    def test_stalled_past_deadline_is_dead_even_with_unknown_swarm(self) -> None:
        """Past the hard deadline ⇒ dead even when swarm health is unknown."""
        item = _item(state="stalledDL", progress=0.0, swarm_seeds=None)
        # Audit A2: the deadline is read on the stall's duration, not on the age since the grab.
        verdict, _reason = classify_stall_reason(
            item, _DEAD_AFTER + 1, dead_after_s=_DEAD_AFTER, stalled_for_s=_DEAD_AFTER + 1
        )[0]
        assert verdict is StallVerdict.STALLED_DEAD

    def test_stalled_past_deadline_is_dead_even_with_live_swarm(self) -> None:
        """Stuck past the deadline despite a 'live' swarm that never delivers ⇒ dead."""
        item = _item(state="stalledDL", progress=0.0, swarm_seeds=30)
        # Audit A2: the deadline is read on the stall's duration, not on the age since the grab.
        verdict, _reason = classify_stall_reason(
            item, _DEAD_AFTER + 1, dead_after_s=_DEAD_AFTER, stalled_for_s=_DEAD_AFTER + 1
        )[0]
        assert verdict is StallVerdict.STALLED_DEAD


class TestStalledRecoverable:
    """Stalled but young and swarm alive-or-unknown ⇒ wait, do not switch."""

    def test_stalled_young_live_swarm_is_recoverable(self) -> None:
        """Young stall + a live swarm ⇒ give it time (recoverable)."""
        item = _item(state="stalledDL", progress=0.0, swarm_seeds=10)
        assert classify_stall_reason(item, 60.0, dead_after_s=_DEAD_AFTER)[0] is StallVerdict.STALLED_RECOVERABLE

    def test_stalled_young_unknown_swarm_is_recoverable(self) -> None:
        """Unknown (None) swarm must NOT trigger an early switch — only a hard 0."""
        item = _item(state="stalledDL", progress=0.0, swarm_seeds=None)
        assert classify_stall_reason(item, 60.0, dead_after_s=_DEAD_AFTER)[0] is StallVerdict.STALLED_RECOVERABLE

    def test_stalled_with_partial_progress_is_recoverable_while_young(self) -> None:
        """Progress > 0 means bytes flowed; a young partial stall may still resume."""
        item = _item(state="stalledDL", progress=0.4, swarm_seeds=0)
        assert classify_stall_reason(item, 60.0, dead_after_s=_DEAD_AFTER)[0] is StallVerdict.STALLED_RECOVERABLE


class TestDeadSwarmGrace:
    """A confirmed 0 only counts once the torrent is old enough (row 452).

    A fresh upload whose uploader has not announced yet answers ``complete=0``
    for a while: the tracker is right, the swarm is not dead, it is not born.
    Switching on that 0 deleted the download of a release seconds after its
    grab. The 0 counts from :data:`DEAD_SWARM_MIN_AGE_S`; before it the torrent
    waits, whatever the tracker says, until the hard deadline.
    """

    def test_fresh_torrent_with_zero_seeds_is_recoverable(self) -> None:
        """Seconds old + a tracker 0 ⇒ wait (never delete a torrent seconds after its grab)."""
        item = _item(state="stalledDL", progress=0.0, swarm_seeds=0)
        assert classify_stall_reason(item, 5.0, dead_after_s=_DEAD_AFTER)[0] is StallVerdict.STALLED_RECOVERABLE

    def test_fresh_metadata_fetch_with_zero_seeds_is_recoverable(self) -> None:
        """A magnet still resolving its metadata gets the same grace."""
        item = _item(state="metaDL", progress=0.0, swarm_seeds=0)
        assert classify_stall_reason(item, 5.0, dead_after_s=_DEAD_AFTER)[0] is StallVerdict.STALLED_RECOVERABLE

    def test_just_under_the_grace_is_recoverable(self) -> None:
        """One second short of the grace the 0 still does not count."""
        item = _item(state="stalledDL", progress=0.0, swarm_seeds=0)
        verdict, _reason = classify_stall_reason(item, DEAD_SWARM_MIN_AGE_S - 1, dead_after_s=_DEAD_AFTER)
        assert verdict is StallVerdict.STALLED_RECOVERABLE

    def test_at_the_grace_the_zero_counts(self) -> None:
        """From the grace on, a confirmed 0 at 0 % is a dead swarm again."""
        item = _item(state="stalledDL", progress=0.0, swarm_seeds=0)
        assert (
            classify_stall_reason(item, DEAD_SWARM_MIN_AGE_S, dead_after_s=_DEAD_AFTER)[0] is StallVerdict.STALLED_DEAD
        )

    def test_broken_torrent_is_dead_whatever_its_age(self) -> None:
        """The grace is for the swarm count only: an error state seen at a second reading switches, however young."""
        item = _item(state="error", progress=0.0, swarm_seeds=0, error_code=TorrentErrorCode.CLIENT_ERROR)
        # Audits A2 and [d95a32] 1: an earlier reading saw it broken, longer than the deadline ago.
        verdict, _reason = classify_stall_reason(item, 5.0, dead_after_s=_DEAD_AFTER, stalled_for_s=_DEAD_AFTER + 1)
        assert verdict is StallVerdict.STALLED_DEAD

    def test_grace_is_a_parameter(self) -> None:
        """The grace can be shortened by the caller (tests, a tuned deployment)."""
        item = _item(state="stalledDL", progress=0.0, swarm_seeds=0)
        verdict, _reason = classify_stall_reason(item, 30.0, dead_after_s=_DEAD_AFTER, dead_swarm_min_age_s=10.0)
        assert verdict is StallVerdict.STALLED_DEAD
