"""C411's naming rules: the precise French tag and the audio codec, read from the audio tracks.

The refusal of 2026-12-10 is the first case: C411 refused ``Lupin.2021.S04.FRENCH.1080p.WEB.H265-SUPPLY``
for its ``FRENCH`` tag and its missing audio codec. Its files hold two E-AC-3 6-channel tracks tagged
``fr-FR``, one titled « French (France) AD ».
"""

from __future__ import annotations

import pytest

from personalscraper.api.tracker._publish import AudioTrack
from personalscraper.api.tracker.c411_naming import c411_name, name_faults

LUPIN = "Lupin.2021.S04.FRENCH.1080p.WEB.H265-SUPPLY"
LUPIN_TRACKS = (
    AudioTrack(lang="fr-FR", title="French (France)", codec="A_EAC3", channels=6),
    AudioTrack(lang="fr-FR", title="French (France) AD", codec="A_EAC3", channels=6),
)


def _track(
    lang: str | None, title: str | None = None, codec: str | None = "A_AC3", channels: int | None = 6
) -> AudioTrack:
    return AudioTrack(lang=lang, title=title, codec=codec, channels=channels)


def test_the_refused_name_is_named_as_c411_asks() -> None:
    """The precise tag from the tracks' region, the codec and its channels before the video codec."""
    assert c411_name(LUPIN, LUPIN_TRACKS) == "Lupin.2021.S04.VFF.1080p.WEB.EAC3.5.1.H265-SUPPLY"


def test_the_refused_name_has_both_faults() -> None:
    """What C411 answered, said before anything is sent."""
    assert name_faults(LUPIN) == ("language_unknown", "audio_codec_unknown")
    assert name_faults("Lupin.2021.S04.VFF.1080p.WEB.EAC3.5.1.H265-SUPPLY") == ()


@pytest.mark.parametrize(
    ("name", "faults"),
    [
        ("Film.2024.VF.1080p.WEB.AAC.x264-GRP", ("language_unknown",)),
        ("Film.2024.MULTi.1080p.WEB.AAC.x264-GRP", ("language_unknown",)),
        ("Film.2024.SUBFRENCH.1080p.WEB.AAC.x264-GRP", ("language_unknown",)),
        ("Film.2024.MULTi.VFQ.1080p.WEB.AAC.x264-GRP", ()),
        ("Film.2024.TRUEFRENCH.1080p.WEB.DTS.x264-GRP", ()),
        ("Film.2024.VOSTFR.1080p.WEB.x264-GRP", ("audio_codec_unknown",)),
        ("Film.2024.VFF.1080p.WEB.DDP5.1.x264-GRP", ("audio_codec_unknown",)),
        ("Film.2024.VFF.1080p.WEB.ATMOS.x264-GRP", ("audio_codec_unknown",)),
        ("Film.2024.MULTi.TRUEFRENCH.1080p.WEB.AAC.x264-GRP", ("language_unknown",)),
        ("Film.2024.MULTi.VFB.1080p.WEB.AAC.x264-GRP", ("language_unknown",)),
        ("Film.2024.MULTi.VOF.1080p.WEB.AAC.x264-GRP", ("language_unknown",)),
        ("Film.2024.MULTi.VFI.1080p.WEB.AAC.x264-GRP", ()),
        ("Film.2024.MULTi.VF2.1080p.WEB.AAC.x264-GRP", ()),
        ("Film.2024.VFB.1080p.WEB.AAC.x264-GRP", ()),
    ],
)
def test_each_fault_is_read_as_c411_reads_the_tokens(name: str, faults: tuple[str, ...]) -> None:
    """``VF`` is imprecise, ``MULTI`` needs ``VFF``, ``VFQ``, ``VFI`` or ``VF2``; ``DDP5``, ``ATMOS`` are no codec."""
    assert name_faults(name) == faults


@pytest.mark.parametrize(
    ("tracks", "tag"),
    [
        ((_track("fr-CA"),), "VFQ"),
        ((_track("fr-BE"),), "VFB"),
        ((_track("fre", "VFQ"),), "VFQ"),
        ((_track("fre", "French (France)"), _track("fre", "French (France) AD")), "VFF"),
        ((_track("fra", "Canadian French"),), "VFQ"),
        ((_track("fr", "VFI"),), "VFI"),
        ((_track("fr", "TrueFrench"),), "VFF"),
        ((_track("Français", "VFQ"),), "VFQ"),
    ],
)
def test_the_french_tag_is_read_from_the_tag_s_region_then_the_title(tracks: tuple[AudioTrack, ...], tag: str) -> None:
    """The region subtag first; a bare ``fr`` is said by the track's title."""
    assert (
        c411_name("Film.2024.FRENCH.1080p.WEB.AC3.5.1.x264-GRP", tracks)
        == f"Film.2024.{tag}.1080p.WEB.AC3.5.1.x264-GRP"
    )


@pytest.mark.parametrize(
    "tracks",
    [
        (),
        (_track("fre"),),
        (_track("fr-FR"), _track("fre", "Audio Description")),
        (_track("fr-FR"), _track("fr-CA")),
        (_track("fr", "VFF VFQ"),),
        (_track("en"),),
    ],
    ids=["no-track", "bare-fr", "one-unsaid", "two-dubs-without-multi", "two-words", "no-french"],
)
def test_a_french_tag_the_tracks_do_not_say_is_left_and_stays_a_fault(tracks: tuple[AudioTrack, ...]) -> None:
    """Never guessed: the name keeps its tag, and C411 would refuse it."""
    named = c411_name("Film.2024.FRENCH.1080p.WEB.AC3.5.1.x264-GRP", tracks)

    assert named == "Film.2024.FRENCH.1080p.WEB.AC3.5.1.x264-GRP"
    assert name_faults(named) == ("language_unknown",)


@pytest.mark.parametrize(
    "name",
    [
        "The.French.Dispatch.2021.MULTi.VFF.1080p.WEB.AC3.5.1.x264-GRP",
        "Vf.Story.2021.VFQ.1080p.WEB.AC3.5.1.x264-GRP",
        "Flac.2021.VFF.1080p.WEB.x264-GRP",
    ],
)
def test_the_medium_s_title_words_are_not_read_as_tags(name: str) -> None:
    """``French`` or ``Vf`` in the title is no imprecise tag, ``Flac`` no audio codec."""
    expected = ("audio_codec_unknown",) if name.startswith("Flac") else ()

    assert name_faults(name) == expected


def test_a_codec_word_of_the_title_does_not_stop_the_codec_being_written() -> None:
    """``Flac`` is the medium's title, not its audio codec."""
    named = c411_name("Flac.2021.VFF.1080p.WEB.x264-GRP", (_track("fr-FR", codec="A_EAC3"),))

    assert named == "Flac.2021.VFF.1080p.WEB.EAC3.5.1.x264-GRP"
    assert name_faults(named) == ()


def test_a_multi_with_a_tag_c411_does_not_take_after_it_gets_the_tracks_tag() -> None:
    """``MULTI.TRUEFRENCH`` is refused: the tag the tracks say takes its place."""
    tracks = (_track("en"), _track("fr-FR"))

    named = c411_name("Film.2024.MULTi.TRUEFRENCH.1080p.BluRay.AC3.5.1.x264-GRP", tracks)

    assert named == "Film.2024.MULTi.VFF.1080p.BluRay.AC3.5.1.x264-GRP"
    assert name_faults(named) == ()


def test_a_multi_whose_tracks_say_a_tag_c411_does_not_take_after_it_is_left() -> None:
    """Belgian French has no tag after ``MULTI``: the name stays, and C411 would refuse it."""
    named = c411_name("Film.2024.MULTi.1080p.BluRay.AC3.5.1.x264-GRP", (_track("en"), _track("fr-BE")))

    assert named == "Film.2024.MULTi.1080p.BluRay.AC3.5.1.x264-GRP"
    assert name_faults(named) == ("language_unknown",)


def test_a_bare_multi_gets_its_french_tag_after_it() -> None:
    """``MULTI`` alone is refused: the tag follows it."""
    tracks = (_track("en"), _track("fr-FR"))

    assert c411_name("Film.2024.MULTi.1080p.BluRay.AC3.5.1.x264-GRP", tracks) == (
        "Film.2024.MULTi.VFF.1080p.BluRay.AC3.5.1.x264-GRP"
    )


def test_a_multi_with_both_dubs_is_vf2() -> None:
    """France and Quebec together."""
    tracks = (_track("en"), _track("fr-FR"), _track("fr-CA"))

    assert c411_name("Film.2024.MULTi.1080p.BluRay.AC3.5.1.x264-GRP", tracks) == (
        "Film.2024.MULTi.VF2.1080p.BluRay.AC3.5.1.x264-GRP"
    )


def test_a_precise_tag_and_a_named_codec_are_left_as_they_are() -> None:
    """Nothing to write: the name is the release's."""
    name = "Film.2024.MULTi.VFQ.1080p.BluRay.DTS.x264-GRP"

    assert c411_name(name, (_track("fr-FR", codec="A_EAC3"),)) == name


def test_a_title_word_is_not_the_language_tag() -> None:
    """``French`` in the medium's title is not rewritten."""
    tracks = (_track("en"), _track("fr-FR"))

    assert c411_name("The.French.Dispatch.2021.MULTi.1080p.WEB.AC3.5.1.x264-GRP", tracks) == (
        "The.French.Dispatch.2021.MULTi.VFF.1080p.WEB.AC3.5.1.x264-GRP"
    )


def test_subfrench_is_vostfr() -> None:
    """C411 refuses ``SUBFRENCH`` and names the same release ``VOSTFR``."""
    named = c411_name("Show.S01.SUBFRENCH.720p.WEB.AAC.2.0.x264-GRP", (_track("en"),))

    assert named == "Show.S01.VOSTFR.720p.WEB.AAC.2.0.x264-GRP"


@pytest.mark.parametrize(
    ("codec", "channels", "written"),
    [
        ("A_EAC3", 6, "EAC3.5.1"),
        ("E-AC-3", 8, "EAC3.7.1"),
        ("ec-3", 2, "EAC3.2.0"),
        ("A_AC3", 6, "AC3.5.1"),
        ("A_AAC-2", 2, "AAC.2.0"),
        ("mp4a-40-2", 1, "AAC.1.0"),
        ("A_DTS", 6, "DTS.5.1"),
        ("A_TRUEHD", 8, "TrueHD.7.1"),
        ("A_FLAC", 2, "FLAC.2.0"),
        ("A_OPUS", 2, "OPUS.2.0"),
        ("A_MPEG/L3", 2, "MP3.2.0"),
        ("A_PCM/INT/LIT", 2, "PCM.2.0"),
        ("A_EAC3", 3, "EAC3"),
        ("A_EAC3", None, "EAC3"),
    ],
)
def test_the_codec_and_its_channels_come_from_the_first_track(codec: str, channels: int | None, written: str) -> None:
    """Before the video codec; channels only when their layout is sure."""
    tracks = (_track("fr-FR", codec=codec, channels=channels), _track("en", codec="A_DTS", channels=8))

    assert c411_name("Film.2024.VFF.1080p.WEB.x264-GRP", tracks) == f"Film.2024.VFF.1080p.WEB.{written}.x264-GRP"


def test_a_codec_glued_to_its_channels_is_parted() -> None:
    """``DDP5.1`` names no codec C411 reads; ``DDP.5.1`` does."""
    named = c411_name("Film.2024.VFF.1080p.WEB.DDP5.1.H264-GRP", (_track("fr-FR", codec="A_EAC3"),))

    assert named == "Film.2024.VFF.1080p.WEB.DDP.5.1.H264-GRP"
    assert name_faults(named) == ()


def test_a_name_without_a_video_codec_gets_the_audio_codec_before_its_team() -> None:
    """The last place left before the team."""
    assert c411_name("Film.2024.VFF.1080p.WEB-GRP", (_track("fr-FR"),)) == "Film.2024.VFF.1080p.WEB.AC3.5.1-GRP"


@pytest.mark.parametrize("tracks", [(), (_track("fr-FR", codec=None),), (_track("fr-FR", codec="A_MS/ACM"),)])
def test_a_codec_the_tracks_do_not_say_is_left_and_stays_a_fault(tracks: tuple[AudioTrack, ...]) -> None:
    """Never guessed: no codec is written, and C411 would refuse the name."""
    named = c411_name("Film.2024.VFF.1080p.WEB.x264-GRP", tracks)

    assert named == "Film.2024.VFF.1080p.WEB.x264-GRP"
    assert name_faults(named) == ("audio_codec_unknown",)
