"""A codec has one name, whatever the container calls it.

WHAT IT PAYS FOR. The index holds « V_MPEGH/ISO/HEVC » where the preferences say « hevc »: every HEVC episode was
recommended for a re-download as a codec to replace (dev, 2026-12-27).
"""

from __future__ import annotations

import pytest

from personalscraper.core.video_codecs import video_codec_name


@pytest.mark.parametrize(
    ("raw", "name"),
    [
        ("V_MPEGH/ISO/HEVC", "hevc"),
        ("hvc1", "hevc"),
        ("V_MPEG4/ISO/AVC", "h264"),
        ("avc1", "h264"),
        ("av01", "av1"),
        ("7", "h264"),
        ("V_MPEG4/ISO/AVC\0", "h264"),
        ("V_THEORA\0", "V_THEORA"),
        ("V_MS/VFW/FOURCC / XVID", "mpeg4"),
        ("hevc", "hevc"),
        ("HEVC", "hevc"),
        ("theora", "theora"),
        ("", ""),
    ],
)
def test_a_codec_reads_as_the_preferences_name_it(raw: str, name: str) -> None:
    """Known identifiers take the preferences' name; an unknown one is left as it came."""
    assert video_codec_name(raw) == name
