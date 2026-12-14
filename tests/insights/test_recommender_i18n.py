"""The recommender words its reasons through the translation layer, in French and in English.

The English column is today's text, byte for byte; the French column is the catalogue's own.
"""

from __future__ import annotations

import pytest

from personalscraper.conf.models.preferences import EncodingRule, LibraryPrefs, RuleCriteria, VideoPrefs
from personalscraper.i18n import Language, use_language
from personalscraper.insights.models import LibraryAnalysisItem, MediaFileAnalysis, VideoInfo
from personalscraper.insights.recommender import generate_recommendations
from personalscraper.insights.reporter import LibraryReport, format_report_text
from tests.insights.test_recommender import _make_movie


def _episode(codec: str, size_gb: float, number: int) -> MediaFileAnalysis:
    """One analysed episode file.

    Args:
        codec: Its video codec.
        size_gb: Its size in GB.
        number: Its episode number, for the path.

    Returns:
        The analysed file.
    """
    return MediaFileAnalysis(
        path=f"/tmp/Show (2024)/Saison 01/S01E{number:02d}.mkv",
        size_gb=size_gb,
        duration_seconds=3600,
        video=VideoInfo(codec=codec, width=1920, height=1080, bitrate_kbps=5000, hdr=False, hdr_type=None),
        audio_tracks=[],
        subtitle_tracks=[],
        audio_profile="multi",
        subtitle_languages=[],
        analyzed_at="2026-04-15T12:00:00",
    )


def _show(*files: MediaFileAnalysis) -> LibraryAnalysisItem:
    """A TV show holding ``files``.

    Args:
        *files: The analysed episode files.

    Returns:
        The analysis item.
    """
    return LibraryAnalysisItem(
        path="/tmp/Show (2024)",
        disk="Disk1",
        category="series",
        media_type="tvshow",
        title="Show",
        year=2024,
        files=list(files),
    )


def _reasons(item: LibraryAnalysisItem, prefs: LibraryPrefs, ids: tuple[str | None, str | None] = (None, None)):
    """The reasons of the one recommendation ``item`` gets.

    Args:
        item: The analysed item.
        prefs: The preferences it is judged against.
        ids: Its (tmdb id, imdb id), when a rule matches by id.

    Returns:
        Its reasons, in the current language.
    """
    result = generate_recommendations([item], prefs, id_lookup={item.path: ids})
    assert result.total_recommendations == 1
    return result.items[0].reasons


_RULE_MOVIE = _make_movie(codec="hevc", size_gb=9.0, tmdb_id="12345", audio_profile="vo", sub_languages=[])
_RULES = LibraryPrefs(
    encoding_rules=[
        EncodingRule(criteria=RuleCriteria(tmdb_id="12345"), resolution="2160p", codec="av1", max_size_gb=3.0)
    ]
)

# (scenario id, item, prefs, ids, English reasons, French reasons)
_SCENARIOS = [
    (
        "override_rule_and_audio_and_subtitles",
        _RULE_MOVIE,
        _RULES,
        ("12345", None),
        [
            "Override rule: want 2160p, have 1080p",
            "Override rule: want av1, have hevc",
            "Override rule: 9.0 GB > 3.0 GB max",
            "Audio vo (preferred: multi)",
            "Missing required subtitles: fra",
        ],
        [
            "Règle imposée : 2160p attendu, 1080p présent",
            "Règle imposée : av1 attendu, hevc présent",
            "Règle imposée : 9,0 Go > 3,0 Go maximum",
            "Audio vo (préféré : multi)",
            "Sous-titres requis manquants : fra",
        ],
    ),
    (
        "rejected_codec",
        _make_movie(codec="mpeg2", audio_profile="multi", sub_languages=["fra"]),
        LibraryPrefs(),
        (None, None),
        ["Rejected codec mpeg2"],
        ["Codec rejeté mpeg2"],
    ),
    (
        "non_preferred_codec",
        _make_movie(codec="h264", audio_profile="multi", sub_languages=["fra"]),
        LibraryPrefs(),
        (None, None),
        ["Non-preferred codec h264 → hevc"],
        ["Codec non préféré h264 → hevc"],
    ),
    (
        "very_oversized",
        _make_movie(codec="hevc", size_gb=9.0, audio_profile="multi", sub_languages=["fra"]),
        LibraryPrefs(),
        (None, None),
        ["Very oversized: 9.0 GB > 2x4.0 GB"],
        ["Très volumineux : 9,0 Go > 2x4,0 Go"],
    ),
    (
        "oversized",
        _make_movie(codec="hevc", size_gb=6.0, audio_profile="multi", sub_languages=["fra"]),
        LibraryPrefs(),
        (None, None),
        ["Oversized: 6.0 GB > 4.0 GB"],
        ["Volumineux : 6,0 Go > 4,0 Go"],
    ),
    (
        "disparate_codecs",
        _show(_episode("h264", 1.0, 1), _episode("hevc", 0.5, 2)),
        LibraryPrefs(),
        (None, None),
        ["Disparate codecs in series: h264, hevc", "1/2 episodes with non-preferred codec"],
        ["Codecs disparates dans la série : h264, hevc", "1/2 épisodes avec un codec non préféré"],
    ),
    (
        "rejected_episodes_plural",
        _show(_episode("mpeg2", 1.0, 1), _episode("mpeg2", 1.0, 2), _episode("hevc", 1.0, 3)),
        LibraryPrefs(),
        (None, None),
        ["Disparate codecs in series: hevc, mpeg2", "2 episodes with rejected codec"],
        ["Codecs disparates dans la série : hevc, mpeg2", "2 épisodes avec un codec rejeté"],
    ),
    (
        "rejected_episode_singular",
        _show(_episode("mpeg2", 1.0, 1), _episode("hevc", 1.0, 2)),
        LibraryPrefs(),
        (None, None),
        ["Disparate codecs in series: hevc, mpeg2", "1 episode with rejected codec"],
        ["Codecs disparates dans la série : hevc, mpeg2", "1 épisode avec un codec rejeté"],
    ),
    (
        "oversized_episodes_plural",
        _show(_episode("hevc", 3.0, 1), _episode("hevc", 3.5, 2)),
        LibraryPrefs(video=VideoPrefs(max_size_episode_gb=2.0)),
        (None, None),
        ["2 oversized episodes (>2.0 GB)"],
        ["2 épisodes volumineux (>2,0 Go)"],
    ),
    (
        "oversized_episode_singular",
        _show(_episode("hevc", 3.0, 1), _episode("hevc", 1.0, 2)),
        LibraryPrefs(video=VideoPrefs(max_size_episode_gb=2.0)),
        (None, None),
        ["1 oversized episode (>2.0 GB)"],
        ["1 épisode volumineux (>2,0 Go)"],
    ),
]


@pytest.mark.parametrize("language", [Language.EN, Language.FR])
@pytest.mark.parametrize(
    ("item", "prefs", "ids", "english", "french"),
    [pytest.param(*row[1:], id=row[0]) for row in _SCENARIOS],
)
def test_a_reason_is_worded_in_the_language_of_the_process(item, prefs, ids, english, french, language) -> None:
    """Each of the recommender's reasons reads as the catalogue words it, in either language.

    Args:
        item: The analysed item.
        prefs: The preferences it is judged against.
        ids: Its (tmdb id, imdb id).
        english: The reasons in English.
        french: The reasons in French.
        language: The language the process speaks.
    """
    with use_language(language):
        reasons = _reasons(item, prefs, ids)
    assert reasons == (english if language is Language.EN else french)


@pytest.mark.parametrize(("language", "unit"), [(Language.EN, "GB"), (Language.FR, "Go")])
def test_the_report_words_the_size_unit_of_its_recommendations_and_its_top(language, unit) -> None:
    """The report's recommendation lines and its largest-items list write the size unit the language uses.

    Args:
        language: The language the process speaks.
        unit: The unit the language writes.
    """
    report = LibraryReport(
        generated_at="2026-01-01T00:00:00+00:00",
        recommendation_count=1,
        recommendation_details=[
            {
                "title": "Big (2020)",
                "priority": "high",
                "codec": "h264",
                "resolution": "1080p",
                "size_gb": 9.0,
                "audio_profile": "vo",
                "reasons": ["why"],
                "savings_gb": 5.0,
            }
        ],
        top_largest=[("Big (2020)", 9.0)],
    )
    with use_language(language):
        text = format_report_text(report)
    assert f"h264 1080p 9.0{unit} vo" in text
    assert f"   9.0 {unit}  Big (2020)" in text
