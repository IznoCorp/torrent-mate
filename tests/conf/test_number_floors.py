"""Sizes, delays and counts refuse a value that means nothing; the zeros that mean « none » stay taken."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from pydantic import ValidationError

from personalscraper.conf.models._ranking import RankingConfig
from personalscraper.conf.models.api_config import TrackerConfig
from personalscraper.conf.models.preferences import EncodingRule, RuleCriteria, VideoPrefs
from personalscraper.conf.models.web import WebConfig


def _rule(size: float) -> EncodingRule:
    """Build an override rule whose size alone varies.

    Args:
        size: Its ``max_size_gb``.

    Returns:
        The rule.
    """
    return EncodingRule(criteria=RuleCriteria(title="x"), codec="hevc", max_size_gb=size)


@pytest.mark.parametrize(
    "build",
    [
        pytest.param(lambda: VideoPrefs(max_size_movie_gb=-3), id="film"),
        pytest.param(lambda: VideoPrefs(max_size_movie_gb=0), id="film of nothing"),
        pytest.param(lambda: VideoPrefs(max_size_episode_gb=-0.5), id="episode"),
        pytest.param(lambda: _rule(-1), id="override"),
        pytest.param(lambda: WebConfig(stream_maxlen=-1), id="stream"),
        pytest.param(lambda: TrackerConfig(max_total_results=-1), id="results"),
        pytest.param(lambda: TrackerConfig(max_per_tracker=-1), id="results per tracker"),
        pytest.param(lambda: TrackerConfig(timeout_per_tracker=0), id="timeout"),
        pytest.param(lambda: RankingConfig(min_seeders=-1), id="seeders"),
    ],
)
def test_a_value_that_means_nothing_is_refused(build: Callable[[], Any]) -> None:
    """Each was taken, saved, and read by the engine as it stood."""
    with pytest.raises(ValidationError):
        build()


@pytest.mark.parametrize(
    "build",
    [
        pytest.param(lambda: RankingConfig(min_seeders=0), id="a release nobody seeds"),
        pytest.param(lambda: _rule(0), id="no override of the size"),
        pytest.param(lambda: VideoPrefs(max_size_movie_gb=0.5), id="under one gigabyte"),
    ],
)
def test_a_value_that_has_a_meaning_is_still_taken(build: Callable[[], Any]) -> None:
    """A configuration that works today goes on loading."""
    build()
