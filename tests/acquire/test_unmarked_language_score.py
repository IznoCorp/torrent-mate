"""Row 863 — a release whose French no mark of its name says still scores its language.

The hard filter keeps a release whose French is said by its tracker's label alone, or by no mark at all
for a French-original medium. The ranking read the name's mark only: such a release scored 0 on the
language, under a subtitled one.
"""

from __future__ import annotations

from personalscraper.acquire.desired import QualityProfile
from personalscraper.acquire.orchestrator import rank_candidates
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._ranking import RankingConfig, RankingCriterion, rank
from personalscraper.core.identity import MediaRef
from personalscraper.core.units import ByteSize

_RANKING = RankingConfig(
    min_seeders=0,
    criteria=[RankingCriterion(field="language", values={"MULTI": 100, "FRENCH": 80, "VOSTFR": 20})],
)
_REF = MediaRef(tvdb_id=990863)


def _result(title: str, *, provider: str = "c411", label: str | None = None, info_hash: str = "aa") -> TrackerResult:
    """A release whose ``language`` is what the one parser reads in its name."""
    from personalscraper.api.tracker._language import parse_language

    return TrackerResult(
        provider=provider,
        tracker_id=title[:12],
        title=title,
        size=ByteSize(10_000_000_000),
        seeders=50,
        leechers=0,
        resolution="1080p",
        info_hash=info_hash,
        download_url="https://tracker.test/torrent/1",
        language=parse_language(title),
        tracker_language=label,
    )


def _scores(results: list[TrackerResult], original_language: str | None) -> dict[str, int]:
    """Rank *results* the way the search and the grab do, by title."""
    profile = QualityProfile(required_audio=("VF", "VOSTFR"))
    _kept, ranked = rank_candidates(results, profile, _REF, _RANKING, original_language=original_language)
    return {result.title: score for result, score in ranked}


def test_french_said_by_the_tracker_s_label_alone_scores_french() -> None:
    """A name with no mark, a label proven French: the map's ``FRENCH`` entry, above a subtitled release."""
    labelled = _result("Invented.Show.S01E03.1080p.WEB.H264-GRP", provider="digitalcore", label="french")
    subtitled = _result("Invented.Show.S01E03.VOSTFR.1080p.WEB.H264-GRP", info_hash="bb")

    scores = _scores([labelled, subtitled], original_language="en")

    assert scores[labelled.title] == 80
    assert scores[subtitled.title] == 20


def test_an_unmarked_release_of_a_french_medium_scores_french() -> None:
    """No mark at all, a French-original medium: French by the hard filter's own reading, and scored so."""
    unmarked = _result("Invented.Show.S01E03.1080p.WEB.H264-GRP")
    subtitled = _result("Invented.Show.S01E03.VOSTFR.1080p.WEB.H264-GRP", info_hash="bb")

    scores = _scores([unmarked, subtitled], original_language="fr")

    assert scores[unmarked.title] == 80 > scores[subtitled.title]


def test_a_mark_in_the_name_is_never_overruled() -> None:
    """The name's mark scores as it did: the label and the original language only fill its absence."""
    multi = _result("Invented.Show.S01E03.MULTi.1080p.WEB.H264-GRP", provider="digitalcore", label="french")

    assert _scores([multi], original_language="fr")[multi.title] == 100


def test_rank_alone_scores_no_language_it_is_not_told() -> None:
    """``rank`` with no reader of the unmarked releases is unchanged."""
    unmarked = _result("Invented.Show.S01E03.1080p.WEB.H264-GRP")

    assert rank([unmarked], _RANKING) == [(unmarked, 0)]
