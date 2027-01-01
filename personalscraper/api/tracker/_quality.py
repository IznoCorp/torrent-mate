"""Shared release-title quality-token parser for the tracker family.

Every tracker receives quality markers (resolution, codec, source, audio,
container format) encoded in the release **title** rather than as structured
JSON/XML fields — so each must regex-extract them from the title. This module
owns the single regex table and the parse function so every tracker extracts
the *same* tokens.

Before this module existed, one tracker client owned ``_TITLE_PATTERNS`` +
``_parse_title``, ``c411.py`` reached across the family boundary to call
that sibling's private method, and a third client parsed nothing at all —
silently dropping the quality signal the ranker relies on
(TORRENT-TRACKERS-03). Every client now calls :func:`parse_title_quality`.
"""

from __future__ import annotations

import re

from personalscraper.api.tracker._language import parse_language

#: Field name → compiled pattern. The captured group 1 is the extracted token.
#: ``resolution``/``codec``/``source``/``audio`` are word-boundary matches that
#: fire anywhere in the title. NO CONTAINER is read: a few names end in ``.mkv``
#: and most releases of one do not say it, so the ranking's ``format`` points went
#: to whoever happened to write the extension.
_TITLE_PATTERNS: dict[str, re.Pattern[str]] = {
    # The number of lines is what the release is; 4K and UHD also name its SOURCE (``1080p.UHD.BluRay``,
    # ``UHD.BluRay.1080p``): see :data:`_FALLBACKS`.
    "resolution": re.compile(r"\b(2160p|1080[pi]|720p|576[pi]|540p|480[pi])\b", re.IGNORECASE),
    # ``H 264``, ``H-265`` and ``AVC`` are written as often as ``H.264``: unread, a release said no codec at all.
    "codec": re.compile(r"\b([xh][-. ]?26[45]|hevc|avc|av1|xvid|divx)\b", re.IGNORECASE),
    # A bare WEB is a source too (``1080p.WEB.H264``): last, so WEB-DL and WEBRip are read first, a
    # WEBRip with its separator too (``WEB.Rip`` read as a bare WEB scored as a WEB-DL).
    "source": re.compile(
        r"\b(uhd[-. ]blu[-. ]?ray|blu[-. ]?ray|bdrip|brrip|web[-. ]?dl|web[-. ]?rip|hdtv|dvdrip|web)\b",
        re.IGNORECASE,
    ),
    # ``DTS.HD.MA`` is DTS-HD: its dot was read as the end of a plain DTS (row 834). E-AC3 is written
    # DDP, DD+ or EAC3, with or without its channels. The channels may be glued to any codec (``AAC2.0``,
    # ``DDP2.0``), a point or a space between their figures (``DDP5 1``). ``DDPA`` is a DDP with Atmos, ``DTS:X`` a
    # DTS-HD with objects (never the ``DTS`` of ``DTS.x264``), ``MLP FBA`` MediaInfo's name for TrueHD, and the D of
    # ``EAC3D`` a German group's « dubbed ». Atmos is no codec: ``Atmos.TrueHD.7.1`` read as « Atmos » scored nothing
    # (:data:`_FALLBACKS`). « True HD » before a number of lines is the picture's.
    "audio": re.compile(
        r"\b(true-?hd|true[. ]hd(?![-. ]?\d{3,4}[pi])|mlp[. ]fba|dts[-. ]?hd"
        r"|dts[-:. ]?x(?=\d[. ]\d|[^a-z0-9]|$)(?![-. ]?26[45])|dts|(?:e-?)?ac-?3"
        r"|ddpa|ddp?\+?(?:[. ]?[57]\.1)?|aac|flac|mp3)"
        r"(?=[. ]?\d[. ]\d|(?<=ddp)[57]1\b|ma\b|(?<=3)d\b|[^a-z0-9]|$)",
        re.IGNORECASE,
    ),
}

#: The 2160-line marks that also name a source, read as the resolution only when no number of lines is written.
_ULTRA_HD = re.compile(r"\b(4k|uhd)\b", re.IGNORECASE)

#: Dolby Atmos, the audio's mark when no codec carries one.
_ATMOS = re.compile(r"\b(atmos)\b", re.IGNORECASE)

#: Opus, a codec and a word of titles (« Mr. Holland's Opus », an episode « Magnum Opus »): the codec comes after a mark
#: of the picture, or before its channels, and is never the group (``x265-OPUS``).
_OPUS = re.compile(
    r"\b(?:(?:\d{3,4}[pi]|[xh][-. ]?26[45]|hevc|av1|blu-?ray|bdrip|dvdrip)\b.*?|(?=opus[-. ]?\d[. ]\d))"
    r"\b(?<!-)(opus)(?=[. ]?\d[. ]\d|[^a-z0-9]|$)",
    re.IGNORECASE,
)

#: The rare codecs, read when no usual one is: ``PCM.TrueHD`` is scored by its TrueHD.
_RARE_SOUND = re.compile(r"\b(l?pcm|alac|vorbis|mp2)(?=[. ]?\d[. ]\d|[^a-z0-9]|$)", re.IGNORECASE)

#: AC-4, which no ranking places near another codec: read last, or it would take the points of the one beside it.
_AC4 = re.compile(r"\b(ac-?4)(?=[. ]?\d[. ]\d|[^a-z0-9]|$)", re.IGNORECASE)

#: What is read, by field and in this order, when the field's own pattern finds nothing.
_FALLBACKS: dict[str, tuple[re.Pattern[str], ...]] = {
    "resolution": (_ULTRA_HD,),
    "audio": (_RARE_SOUND, _OPUS, _ATMOS, _AC4),
}

#: Where a release's name stops being the medium's title: a year, a season or a resolution.
_FIRST_MARKER = re.compile(r"(?<=[\W_])(?:19\d\d|20\d\d|S\d{1,2}(?:E\d{1,4})*|\d{3,4}p)(?=[\W_]|$)", re.IGNORECASE)

#: The channels a name states: a layout (``5.1``, ``DDP5.1``, ``AAC 2 0``) or a count (``6CH``). Only the layouts
#: that exist: ``DV.8.1`` is a profile of Dolby Vision, ``v2.0`` a version. The point is left out after a DDP alone.
#: A Dolby codec's own figure may be glued before the layout (``EAC35.1``): read as one number, it stated no sound.
_LAYOUT = re.compile(
    r"(?:(?<![\dv])|(?<=ac3)|(?<=ac-3))(1[. ]0|[2-5][. ][01]|[67][. ]1|(?<=ddp)[57]1)(?!\d)", re.IGNORECASE
)
_CHANNEL_COUNT = re.compile(r"(?<!\d)([1-9])ch\b", re.IGNORECASE)
_CHANNEL_WORDS = {"stereo": 2, "mono": 1}
_CHANNEL_WORD = re.compile(r"\b(stereo|mono)\b", re.IGNORECASE)


def after_title(title: str) -> str:
    """Return a release's name from where the medium's title stops, the whole of it when unmarked."""
    first = _FIRST_MARKER.search(title)
    return title[first.start() :] if first else title


#: Stereoscopic 3D: Side-By-Side or Over-Under, two half images in one. A bare « SBS » is a broadcaster.
_STEREO_3D = re.compile(r"\b(3D|(?:Full|Half|H)[.\-]?SBS|Over[.\-_]Under)\b", re.IGNORECASE)

#: A high dynamic range: HDR, HDR10, HDR10+ and HLG, which a screen without Dolby Vision also shows.
_HDR = re.compile(r"(?<![0-9A-Za-z])(?:HDR(?:10)?(?:\+|P(?:lus)?)?|HLG)(?![0-9A-Za-z])", re.IGNORECASE)
_DOLBY_VISION = re.compile(r"(?<![0-9A-Za-z])(?:DV|DoVi|Dolby[-. ]?Vision)(?![0-9A-Za-z])", re.IGNORECASE)


def stereo_3d_stated(title: str) -> bool:
    """Tell whether a release's name says it is a stereoscopic 3D."""
    return _STEREO_3D.search(title) is not None


def dynamic_range_stated(title: str) -> str | None:
    """Read the high dynamic range a release's name states.

    Args:
        title: The release's name.

    Returns:
        ``"hdr"``; ``"dv"`` for Dolby Vision with no HDR beside it; ``None`` for one that states neither.
    """
    tags = after_title(title)
    if _HDR.search(tags):
        return "hdr"
    return "dv" if _DOLBY_VISION.search(tags) else None


def channels_stated(title: str) -> int | None:
    """Read how many audio channels a release's name states.

    Args:
        title: The release's name.

    Returns:
        The channels of its largest track (6 for ``5.1``, 2 for ``2.0``); ``None`` when it states none.
    """
    tags = after_title(title)
    counts = [int(layout[0]) + int(layout[-1]) for layout in _LAYOUT.findall(tags)]
    counts += [int(count) for count in _CHANNEL_COUNT.findall(tags)]
    counts += [_CHANNEL_WORDS[word.lower()] for word in _CHANNEL_WORD.findall(tags)]
    return max(counts, default=None)


def parse_title_quality(title: str) -> dict[str, str | None]:
    """Extract quality fields from a release title.

    Args:
        title: Raw release/torrent title.

    Returns:
        Dict with keys ``resolution``, ``codec``, ``source``, ``audio``,
        ``language``, ``format`` (always ``None``: a name states no container).
        Each value is the matched token or ``None`` when
        no pattern matches. ``language`` is normalized to an UPPERCASE canonical
        token (``MULTI`` / ``VFF`` / ``VOSTFR`` / …) so ranking ``values`` lookups
        are case-stable regardless of the release's casing (``MULTi`` / ``MULTI``);
        the other fields keep the matched token as it appears. Freeleech /
        silverleech flags are NOT included — each client reads its own structured
        signal for them.
    """
    out: dict[str, str | None] = {"format": None}
    tags = after_title(title)
    for field, pattern in _TITLE_PATTERNS.items():
        # The source is read after the medium's title first: a title word (« Charlotte's Web ») is no source.
        match = (pattern.search(tags) if field == "source" else None) or pattern.search(title)
        for fallback in _FALLBACKS.get(field, ()):
            match = match or fallback.search(title)
        out[field] = match.group(1) if match else None
    # The language comes from the one parser the hard filter reads too (row 857): read after
    # the medium's title, so a title word (« French ») is no mark.
    out["language"] = parse_language(title)
    return out
