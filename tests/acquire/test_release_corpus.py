"""Every release name a real search met, with what the filters must say of it.

``tests/fixtures/acquire/release_corpus.json`` holds the names four trackers answered on 2026-12-29 for
twenty-five media (recent and old films, a remake and its original, accents, numbers, seasons, episodes, anime,
namesakes), each with its verdict, read one by one that day. A change that lets a wrong release in, or a right one
out, turns the case of that medium red and names the release.

A medium carries what the providers answered of it: the other titles it is known by (``other_titles``) and the
titles that are another film's (``other_films``). Each release is ``[name, tracker, the tracker's language label,
its category, verdict]``. The verdict is ``kept``, ``other`` (another medium, season or episode), or the
:class:`RefusalCause` that refuses it. Size, seeders and freeleech are not judged here: they are the settings', not
the name's.

To add a name met in production: append it to its medium with the verdict it MUST have, and see it red first.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from personalscraper.acquire._filters import (
    _screen_one,
    filter_to_episode,
    filter_to_movie,
    filter_to_season,
    without_shows,
)
from personalscraper.acquire.desired import QualityProfile
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._quality import parse_title_quality
from personalscraper.core.units import ByteSize

_CORPUS: list[dict[str, Any]] = json.loads(
    (Path(__file__).parent.parent / "fixtures/acquire/release_corpus.json").read_text(encoding="utf-8")
)


def _result(name: str, tracker: str, label: str | None, category: str | None) -> TrackerResult:
    """Build the result a tracker's client makes of a name.

    Args:
        name: The release's name.
        tracker: The tracker.
        label: Its language label, or ``None``.
        category: Its category, or ``None``.

    Returns:
        The result, its quality read from the name.
    """
    read = parse_title_quality(name)
    return TrackerResult(
        provider=tracker,
        tracker_id=name,
        title=name,
        size=ByteSize(bytes=1_000_000_000),
        seeders=10,
        leechers=0,
        codec=read.get("codec"),
        source=read.get("source"),
        resolution=read.get("resolution"),
        audio=read.get("audio"),
        language=read.get("language"),
        tracker_language=label,
        category=category,
    )


def _of_the_medium(asked: dict[str, Any], results: list[TrackerResult]) -> list[TrackerResult]:
    """Keep the releases that are the asked medium's, as the search does.

    Args:
        asked: The corpus' medium.
        results: Its releases.

    Returns:
        The ones its identity filter keeps.
    """
    titles = [asked["title"], asked["original_title"]]
    if asked["kind"] == "movie":
        return filter_to_movie(
            without_shows(results, titles),
            titles,
            asked["year"],
            other_titles=lambda: asked["other_titles"],
            other_film=lambda title: title in asked["other_films"],
        )
    window = tuple(asked["year_window"]) if asked["year_window"] else None
    known: dict[str, Any] = {"titles": titles, "year_window": window, "other_titles": lambda: asked["other_titles"]}
    if asked["kind"] == "season":
        return filter_to_season(results, asked["season"], **known)
    return filter_to_episode(results, asked["season"], asked["episode"], **known)


@pytest.mark.parametrize(
    "asked", _CORPUS, ids=lambda one: f"{one['title']}-{one['year']}-{one['season'] or ''}-{one['episode'] or ''}"
)
def test_every_release_met_is_judged_as_it_must_be(asked: dict[str, Any]) -> None:
    """Each release of the medium gets its verdict: kept, another medium's, or refused for its named cause."""
    results = [_result(*release[:4]) for release in asked["releases"]]
    own = {id(one) for one in _of_the_medium(asked, results)}
    wrong = []
    for release, result in zip(asked["releases"], results, strict=True):
        if id(result) not in own:
            verdict = "other"
        else:
            kept, cause = _screen_one(result, QualityProfile(), None, asked["original_language"], frozenset({"VF"}))
            verdict = "kept" if kept or cause is None else cause.value
        if verdict != release[4]:
            wrong.append(f"{release[0]} [{release[1]}]: {verdict}, must be {release[4]}")
    assert not wrong, "\n".join(wrong)
