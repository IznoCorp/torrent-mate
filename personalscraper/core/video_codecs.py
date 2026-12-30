"""A video codec's one name, whatever a container calls it.

A Matroska file says ``V_MPEGH/ISO/HEVC`` and an MP4 ``hvc1`` where the library preferences say ``hevc``. Compared
as they come, every HEVC episode read as a codec to replace and was recommended for a re-download (dev, 2026-12-27).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

#: What a Matroska file writes ahead of the FourCC it wraps.
_WRAPPER: Final = "v_ms/vfw/fourcc / "

_NAMES: Final[Mapping[str, str]] = {
    **dict.fromkeys(("v_mpegh/iso/hevc", "hvc1", "hev1", "dvh1", "dvhe", "h265", "x265", "36"), "hevc"),
    **dict.fromkeys(("v_mpeg4/iso/avc", "avc", "avc1", "avc3", "x264", "27", "7"), "h264"),
    **dict.fromkeys(("v_av1", "av01"), "av1"),
    **dict.fromkeys(("v_vp9", "vp09"), "vp9"),
    **dict.fromkeys(("v_vp8", "vp08"), "vp8"),
    **dict.fromkeys(("wvc1", "vc-1"), "vc1"),
    **dict.fromkeys(("v_mpeg2", "mpeg2video", "mpeg-2 video", "2"), "mpeg2"),
    **dict.fromkeys(
        ("v_mpeg4/iso/sp", "v_mpeg4/iso/asp", "v_mpeg4/iso/ap", "mp4v-20", "xvid", "divx", "dx50"),
        "mpeg4",
    ),
}


def written_codec(codec: str | None) -> str | None:
    """A codec id as its container means it: some files end theirs with a null byte, and the index keeps it.

    Args:
        codec: The id as the index stores it.

    Returns:
        The id without it.
    """
    return codec.rstrip("\0") if codec is not None else None


def video_codec_name(codec: str) -> str:
    """Name a codec as the library preferences do.

    Args:
        codec: The codec as the index stores it, a container's identifier or already a name.

    Returns:
        One of the preferences' names when it is known, else *codec* as it came.
    """
    codec = codec.rstrip("\0")
    raw = codec.casefold().removeprefix(_WRAPPER)
    if raw in _NAMES:
        return _NAMES[raw]
    return raw if raw in _NAMES.values() else codec
