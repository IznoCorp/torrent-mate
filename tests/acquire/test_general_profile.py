"""The general quality profile every acquisition starts from, and what a title changes in it for itself.

The operator's words of 2027-01-02: « par défaut, c'est 1080p ou mieux » ; « quand on le règle suivi par suivi, on le
règle que pour le suivi sur lequel on a cliqué ».

Every title and group below is invented.
"""

from __future__ import annotations

import io
import json
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from rich.console import Console

from personalscraper.acquire._dedup import SearchOutcome
from personalscraper.acquire._factory import build_acquire_context
from personalscraper.acquire._filters import refusal_of
from personalscraper.acquire.desired import (
    OVERRIDE_CODECS,
    OVERRIDE_SOURCES,
    ProfileOverride,
    QualityProfile,
    Resolution,
    floor_in_force,
    quality_profile_from_json,
    quality_profile_to_json,
    under_general,
)
from personalscraper.acquire.domain import FollowedSeries, WantedItem
from personalscraper.acquire.general_profile import general_profile
from personalscraper.acquire.refusals import RefusalCause
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._ranking import RankingConfig
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.accounts.rights import Right
from personalscraper.app.acquisition.model import (
    AcquisitionKey,
    Follow,
    FollowId,
    Provider,
    QualityFloor,
    Requester,
    RightCheck,
    Scope,
    Via,
)
from personalscraper.commands.grab import _run_dry
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from tests.acquire.test_profile_override import _best, _named

#: The general profile as a fresh install holds it.
GENERAL = general_profile(AcquireConfig())

#: A ranking that scores no codec: whatever puts one first is the profile.
PLAIN = RankingConfig(min_seeders=0)


def _applied(series: QualityProfile | None = None) -> QualityProfile:
    """The profile that applies to one acquisition under the default general one.

    Args:
        series: What the title chose; nothing by default.

    Returns:
        The effective profile.
    """
    return under_general(series or QualityProfile(), GENERAL)


class TestTheDefaults:
    """What a fresh install accepts."""

    def test_the_configuration_says_1080p_every_source_h265_then_h264(self) -> None:
        """The five keys, as the operator ruled them."""
        config = AcquireConfig()

        assert config.min_resolution == "1080p"
        assert set(config.accepted_sources) == set(OVERRIDE_SOURCES)
        assert set(config.accepted_codecs) == {"x265", "x264"}
        assert (config.preferred_source, config.preferred_codec) == ("ranking", "x265")

    def test_the_profile_read_out_of_it_keeps_no_source_and_puts_x265_first(self) -> None:
        """A list naming every value refuses nothing, and « ranking » prefers nothing."""
        assert GENERAL.min_resolution == Resolution.R1080P
        assert GENERAL.override.sources == frozenset()
        assert GENERAL.override.codecs == {"x265", "x264"}
        assert GENERAL.override.prefers == {"codec": "x265"}

    def test_a_list_naming_every_codec_refuses_nothing(self) -> None:
        """All of them accepted is no restriction."""
        config = AcquireConfig(accepted_codecs=list(OVERRIDE_CODECS))

        assert general_profile(config).override.codecs == frozenset()

    def test_any_is_no_floor(self) -> None:
        """A general profile that takes every resolution has none."""
        assert general_profile(AcquireConfig(min_resolution="any")).min_resolution is None


class TestWithNothingChosen:
    """A title that chose nothing is the general profile."""

    def test_720p_is_refused_and_1080p_taken(self) -> None:
        """The floor is 1080p."""
        assert refusal_of(_named("MULTi.720p.WEB-DL.x265"), _applied()) is not None
        assert refusal_of(_named("MULTi.1080p.WEB-DL.x265"), _applied()) is None

    def test_av1_is_refused(self) -> None:
        """A codec the name states, outside the accepted ones."""
        assert refusal_of(_named("MULTi.1080p.WEB-DL.AV1"), _applied()) is RefusalCause.CODEC

    @pytest.mark.parametrize("tags", ["MULTi.1080p.WEB-DL", "MULTi.1080p.x264"])
    def test_a_name_that_states_no_codec_or_no_source_is_taken(self, tags: str) -> None:
        """The general profile refuses only what a name states otherwise."""
        assert refusal_of(_named(tags), _applied()) is None

    @pytest.mark.parametrize("order", [1, -1])
    def test_x265_ranks_before_x264_at_equal_rest(self, order: int) -> None:
        """Whatever order the trackers answer in."""
        releases = [_named("MULTi.1080p.WEB-DL.x264"), _named("MULTi.1080p.WEB-DL.x265")][::order]

        best = _best(_applied(), *releases, ranking=PLAIN)

        assert best == ["MULTi.1080p.WEB-DL.x265", "MULTi.1080p.WEB-DL.x264"]


class TestWhatATitleChanges:
    """Its own choice replaces the general one's, part by part."""

    @pytest.mark.parametrize("floor", [Resolution.UNKNOWN, Resolution.R720P])
    def test_any_or_720p_takes_720p(self, floor: Resolution) -> None:
        """A title may go under the general floor."""
        profile = _applied(QualityProfile(min_resolution=floor))

        assert refusal_of(_named("MULTi.720p.WEB-DL.x265"), profile) is None

    def test_its_own_codecs_take_av1_and_refuse_an_unstated_one(self) -> None:
        """A title kept to some codecs refuses a name that says none."""
        profile = _applied(QualityProfile(override=ProfileOverride(codecs=frozenset({"AV1"}))))

        assert refusal_of(_named("MULTi.1080p.WEB-DL.AV1"), profile) is None
        assert refusal_of(_named("MULTi.1080p.WEB-DL"), profile) is RefusalCause.CODEC
        assert profile.min_resolution == Resolution.R1080P


def _requester(name: str, floor: QualityFloor | None) -> Requester:
    """One account's ask.

    Args:
        name: The account.
        floor: The floor it chose, ``None`` for the general profile's.

    Returns:
        The requester.
    """
    return Requester(account_id=AccountId(name), via=Via.FOLLOW, floor=floor, paused=False, since=1)


def _follow_of(*requesters: Requester) -> Follow:
    """A standing follow those accounts asked for.

    Args:
        *requesters: They.

    Returns:
        The follow.
    """
    return Follow(
        id=FollowId(1),
        key=AcquisitionKey(Provider.TMDB, "9100001"),
        scope=Scope.FOLLOW,
        requesters=requesters,
        removed_at=None,
    )


def _applies(follow: Follow, holds: RightCheck) -> int | None:
    """The floor a follow's requesters put in force, under the default general profile.

    Args:
        follow: The follow.
        holds: Whether an account's role holds a right.

    Returns:
        The floor that applies.
    """
    in_force = follow.in_force(holds)
    return floor_in_force(in_force.floor, in_force.or_general, Resolution.R1080P)


class TestSeveralRequesters:
    """The highest applies, and who chose none counts for the general profile's."""

    @pytest.mark.parametrize(
        ("floors", "applies"),
        [
            ((QualityFloor.P720,), 720),
            ((QualityFloor.P720, None), 1080),
            ((QualityFloor.P2160, None), 2160),
            ((QualityFloor.ANY, None), 1080),
            ((QualityFloor.ANY, QualityFloor.P720), 720),
            ((None, None), 1080),
        ],
    )
    def test_the_highest_applies(self, floors: tuple[QualityFloor | None, ...], applies: int) -> None:
        """Each requester's floor against the general one's."""
        follow = _follow_of(*(_requester(f"account-{index}", floor) for index, floor in enumerate(floors)))

        assert _applies(follow, lambda _account, _right: True) == applies

    def test_a_requester_without_the_right_counts_for_nothing(self) -> None:
        """Only a role holding ``acquisition.quality.own`` chooses a floor, or leaves it to the general one."""
        follow = _follow_of(_requester("chooser", QualityFloor.P720), _requester("other", None))

        def holds(account: AccountId, right: Right) -> bool:
            """Only the chooser's role sets a quality."""
            return account == "chooser" or right != Right.ACQUISITION_QUALITY_OWN

        assert _applies(follow, holds) == 720

    def test_the_stored_mark_raises_the_floor_to_the_general_one(self) -> None:
        """``or_general`` beside 720p is 1080p, and follows a later general floor."""
        series = QualityProfile(min_resolution=Resolution.R720P, or_general=True)
        higher = replace(GENERAL, min_resolution=Resolution.R2160P)

        assert _applied(series).min_resolution == Resolution.R1080P
        assert under_general(series, higher).min_resolution == Resolution.R2160P


class TestTheStoredProfile:
    """What the follow's row holds of it."""

    def test_or_general_round_trips_and_is_absent_when_unset(self) -> None:
        """An old row keeps its shape."""
        marked = QualityProfile(min_resolution=Resolution.R720P, or_general=True)

        assert quality_profile_from_json(quality_profile_to_json(marked)) == marked
        assert "or_general" not in json.loads(quality_profile_to_json(QualityProfile()))

    def test_any_round_trips_as_a_choice_of_its_own(self) -> None:
        """Every resolution is not « nothing chosen »."""
        chosen = QualityProfile(min_resolution=Resolution.UNKNOWN)

        assert quality_profile_from_json(quality_profile_to_json(chosen)).min_resolution is Resolution.UNKNOWN

    def test_what_is_inherited_is_never_stored(self) -> None:
        """Where a list comes from is read at each pass."""
        applied = _applied()
        assert applied.override.inherited == {"codecs"}

        stored = quality_profile_to_json(applied)

        assert "inherited" not in stored
        assert quality_profile_from_json(stored).override.inherited == frozenset()


def _candidate(tags: str, seeders: int) -> TrackerResult:
    """A release the tracker answers, with somewhere to download it from.

    Args:
        tags: What follows the film's title and year.
        seeders: Its seeders.

    Returns:
        The release.
    """
    release = _named(tags, seeders=seeders)
    return replace(release, download_url=f"https://c411.test/t/{release.info_hash}")


#: The best seeded ones are those the general profile refuses.
_OFFERED = [
    _candidate("MULTi.2160p.WEB-DL.AV1", 900),
    _candidate("MULTi.720p.WEB-DL.x265", 800),
    _candidate("MULTi.1080p.WEB-DL.x264", 300),
    _candidate("MULTi.1080p.WEB-DL.x265", 20),
]


def test_the_dry_run_shows_the_candidate_the_grab_takes(tmp_path: Path) -> None:
    """The preview and the pass read one general profile (``grab --dry-run``)."""
    config = MagicMock()
    config.acquire = AcquireConfig(db_path=tmp_path / "acquire.db")
    config.ranking = RankingConfig(min_seeders=1)
    config.tracker.providers = {}
    config.torrent.active_scope.return_value = None
    config.torrent.active_sandbox_categories.return_value = ()
    registry = MagicMock()
    registry.ranking = config.ranking
    registry.search_candidates.return_value = SearchOutcome(results=_OFFERED, trackers_queried=1, trackers_errored=0)
    with patch("personalscraper.acquire._factory.build_tracker_registry", return_value=registry):
        ctx = build_acquire_context(
            config, MagicMock(), event_bus=EventBus(), cb_policy=MagicMock(), torrent_client=MagicMock()
        )
    taken: list[str] = []

    def _chosen(ranked: Any, transports: Any, *, top: TrackerResult) -> SimpleNamespace:
        """Record the release the grab chose, and download nothing."""
        taken.append(top.title)
        return SimpleNamespace(source=None, chosen=top, error=OSError("nothing downloaded"))

    try:
        assert ctx.store is not None and ctx.grab is not None
        ref = MediaRef(tmdb_id=9_100_001)
        followed_id = ctx.store.follow.add(
            FollowedSeries(
                media_ref=ref, title="Quiet Harbour", added_at=1, kind="movie", year=2021, original_language="en"
            )
        )
        ctx.store.wanted.add(
            WantedItem(
                media_ref=ref, kind="movie", status="available", enqueued_at=int(time.time()), followed_id=followed_id
            )
        )
        out = io.StringIO()
        _run_dry(
            ctx,
            ctx.grab.service,
            Console(file=out, width=300),
            limit=None,
            tracker_providers={},
            general=general_profile(config.acquire),
        )
        with patch("personalscraper.acquire.orchestrator.resolve_first_available", _chosen):
            ctx.grab.service.run()
    finally:
        ctx.close()

    expected = "Quiet.Harbour.2021.MULTi.1080p.WEB-DL.x265-NOGRP"
    assert taken == [expected]
    shown = [release.title for release in _OFFERED if release.title in out.getvalue()]
    assert shown == [expected]
