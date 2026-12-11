"""C411's naming rules for a video release: the precise French tag and the audio codec.

C411's upload page checks a release's name before it takes it, and its API refuses the same names
(« Erreur de nommage », a 4xx, read live on 2026-12-10). The rules are those of the page's own
validator, as ``docs/reference/c411-api.md`` « Naming » records them. Two of them are enforced here,
the two a release made elsewhere most often breaks:

* the French audio is said by a precise tag: ``FRENCH`` and ``VF`` alone are refused, and ``MULTI``
  needs ``VFF``, ``VFQ``, ``VFI`` or ``VF2`` after it;
* the audio codec is named (``EAC3``, ``AC3``, ``AAC``, ``DTS``, ``TrueHD``…), its channels after it.

The name TorrentMate proposes is the release's own with only those tokens written in, read from the
audio tracks of its files. What the tracks do not say is never guessed: that part of the name is left as
it is, and :func:`name_faults` says what C411 would refuse in it.

The tags are read after the medium's title, as the sheet reads them: a title word (``The French
Dispatch``) is neither a language tag nor a codec.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from typing import Final

from personalscraper.api.tracker._publish import AudioTrack
from personalscraper.api.tracker._quality import after_title
from personalscraper.core.languages import language_code

__all__ = ["c411_name", "name_faults"]

#: The precise French tags C411 takes (its validator's list).
_PRECISE: Final = frozenset({"TRUEFRENCH", "VFF", "VFI", "VFQ", "VF2", "VFB", "VOF"})
#: The precise French tags C411 takes after ``MULTI`` (``multi_requires_vf_type``).
_AFTER_MULTI: Final = frozenset({"VFF", "VFQ", "VFI", "VF2"})
#: The French tags C411 refuses for being imprecise, and the tag that replaces ``SUBFRENCH``.
_IMPRECISE: Final = frozenset({"FRENCH", "VF"})
_SUBFRENCH: Final = "SUBFRENCH"
_VOSTFR: Final = "VOSTFR"
_MULTI: Final = "MULTI"
#: Every language tag C411's validator knows.
_LANGUAGE_TAGS: Final = _PRECISE | _IMPRECISE | {_MULTI, _SUBFRENCH, _VOSTFR, "VO", "ENGLISH", "MUET"}
#: The audio codec tokens C411 recognises in a name.
_AUDIO_CODECS: Final = frozenset(
    {"AAC", "AC3", "EAC3", "DDP", "DTS", "DTSHD", "DTS-HD", "DTS-HDMA", "DTS-X", "DTSX", "TRUEHD", "FLAC"}
    | {"MP3", "OPUS", "VORBIS", "PCM", "LPCM"}
)
#: An audio codec glued to its channels (``DDP5.1``): C411 reads no codec in ``DDP5``.
_GLUED_CODEC: Final = re.compile(r"^(AAC|AC3|EAC3|DDP|DTS|TRUEHD|FLAC|OPUS)(\d)$", re.IGNORECASE)
#: The video codec tokens C411 recognises: the audio codec stands just before the first of them.
_VIDEO_CODECS: Final = frozenset(
    {"X264", "X265", "H264", "H265", "HEVC", "AVC", "AV1", "XVID", "DIVX", "VP9", "MPEG2", "VC-1", "VC1"}
)
#: The team that closes a name, as C411's validator splits it.
_TEAM: Final = re.compile(r"^(.+)-([A-Za-z0-9]+(?:\.[A-Za-z0-9]+)?)$")
#: A track's codec, as MediaInfo names it in Matroska, MP4 or by its format, to the token C411 reads.
_CODEC_TOKENS: Final = (
    (re.compile(r"^(?:a_eac3|e-ac-3|ec-3|eac3)\b"), "EAC3"),
    (re.compile(r"^(?:a_ac3|ac-3|ac3)\b"), "AC3"),
    (re.compile(r"^(?:a_aac|aac|mp4a-40)"), "AAC"),
    (re.compile(r"^(?:a_dts|dts)\b"), "DTS"),
    (re.compile(r"^(?:a_truehd|truehd|mlp fba)\b"), "TrueHD"),
    (re.compile(r"^(?:a_flac|flac)\b"), "FLAC"),
    (re.compile(r"^(?:a_opus|opus)\b"), "OPUS"),
    (re.compile(r"^(?:a_mpeg/l3|mpeg audio|mp3|mp4a-6b)\b"), "MP3"),
    (re.compile(r"^(?:a_pcm|pcm|lpcm)"), "PCM"),
    (re.compile(r"^(?:a_vorbis|vorbis)\b"), "VORBIS"),
)
#: The channel layouts a channel count names without doubt.
_CHANNELS: Final = {1: "1.0", 2: "2.0", 6: "5.1", 8: "7.1"}
#: The French variant a language tag's region says.
_REGIONS: Final = {"FR": "VFF", "CA": "VFQ", "BE": "VFB"}
#: The French variant a word of a track's title says.
_TITLE_WORDS: Final = {
    "vff": "VFF",
    "truefrench": "VFF",
    "france": "VFF",
    "vfq": "VFQ",
    "quebec": "VFQ",
    "quebecois": "VFQ",
    "canada": "VFQ",
    "canadian": "VFQ",
    "vfi": "VFI",
    "international": "VFI",
    "vfb": "VFB",
    "belgique": "VFB",
}


def _split(title: str) -> tuple[list[str], str]:
    """Split a name into its dot-separated tokens and its team, the ``-`` kept with the team."""
    team = _TEAM.match(title)
    main, tail = (team.group(1), f"-{team.group(2)}") if team else (title, "")
    return main.split("."), tail


def _tags(title: str) -> list[str]:
    """Return a name's tags, upper-cased: its tokens after the medium's title, the team left out."""
    tokens = _split(title)[0]
    return [token.upper() for token in tokens[_tags_start(tokens) :]]


def _imprecise(tags: Sequence[str]) -> bool:
    """Say whether a name's French tag is one C411 refuses: ``FRENCH``, ``VF``, ``SUBFRENCH``, a bare ``MULTI``."""
    if set(tags) & (_IMPRECISE | {_SUBFRENCH}):
        return True
    return _MULTI in tags and not set(tags[tags.index(_MULTI) + 1 :]) & _AFTER_MULTI


def name_faults(title: str) -> tuple[str, ...]:
    """Return what C411 refuses in a video release's name, as the sheet's issue codes.

    The tags after the medium's title are read; a title word is not one.

    Args:
        title: The name.

    Returns:
        ``language_unknown`` when the French tag is not a precise one (``MULTI`` needs ``VFF``, ``VFQ``,
        ``VFI`` or ``VF2`` after it), ``audio_codec_unknown`` when no audio codec is named; empty when
        neither is found.
    """
    tags = _tags(title)
    faults = {"language_unknown": _imprecise(tags), "audio_codec_unknown": not set(tags) & _AUDIO_CODECS}
    return tuple(code for code, present in faults.items() if present)


def _variant(track: AudioTrack) -> str | None:
    """Return the French variant one French track is, ``None`` when neither its tag nor its title says it."""
    lang = track.lang or ""
    region = re.split(r"[-_]", lang, maxsplit=1)[1].upper() if re.search(r"[-_]", lang) else ""
    if region:
        return _REGIONS.get(region)
    plain = unicodedata.normalize("NFKD", track.title or "").encode("ascii", "ignore").decode("ascii").lower()
    said = {_TITLE_WORDS[word] for word in re.findall(r"[a-z]+", plain) if word in _TITLE_WORDS}
    return said.pop() if len(said) == 1 else None


def _french_tag(audio: Sequence[AudioTrack], multi: bool) -> str | None:
    """Return the precise French tag the French tracks say together, ``None`` when it is not sure.

    Args:
        audio: The audio tracks.
        multi: The name says ``MULTI``: two French dubs are then ``VF2``.

    Returns:
        ``VFF``, ``VFQ``, ``VFI``, ``VFB`` or ``VF2``; ``None`` when there is no French track, one says no
        variant, or they say a pair C411 has no tag for.
    """
    variants = [_variant(track) for track in audio if language_code(track.lang) == "fr"]
    if not variants or None in variants:
        return None
    found = set(variants)
    if len(found) == 1:
        return found.pop()
    return "VF2" if multi and found == {"VFF", "VFQ"} else None


def _audio_token(audio: Sequence[AudioTrack]) -> str | None:
    """Return the first track's codec as C411 names it, its channels after it when they are sure."""
    if not audio:
        return None
    first = audio[0]
    codec = (first.codec or "").strip().lower()
    token = next((name for pattern, name in _CODEC_TOKENS if pattern.search(codec)), None)
    if token is None:
        return None
    channels = _CHANNELS.get(first.channels or 0)
    return f"{token}.{channels}" if channels else token


def _tags_start(tokens: Sequence[str]) -> int:
    """Return the index of the first tag of a name's tokens, the medium's title words left before it."""
    main = ".".join(tokens)
    tail = after_title(main)
    start = len(tokens) - len(tail.split(".")) if tail and main.endswith(tail) else 0
    # A name with no year nor season may put its language tag just before the resolution.
    if start > 0 and tokens[start - 1].upper() in _LANGUAGE_TAGS:
        start -= 1
    return start


def _write_language(tokens: list[str], start: int, audio: Sequence[AudioTrack]) -> None:
    """Write a precise French tag where C411 refuses the name's, when the tracks say it.

    The tag takes the place of an imprecise one (``FRENCH``, ``VF``), or of one ``MULTI`` does not take
    after it (``MULTI.TRUEFRENCH``); after a bare ``MULTI`` it is written next to it. Behind ``MULTI``, only
    a tag C411 takes there is written.
    """
    tags = [token.upper() for token in tokens[start:]]
    if _SUBFRENCH in tags:
        tokens[start + tags.index(_SUBFRENCH)] = _VOSTFR
        tags = [token.upper() for token in tokens[start:]]
    if not _imprecise(tags):
        return
    multi = tags.index(_MULTI) if _MULTI in tags else None
    french = _french_tag(audio, multi is not None)
    if french is None or (multi is not None and french not in _AFTER_MULTI):
        return
    # Behind MULTI, a precise tag it does not take is replaced as an imprecise one is.
    refused = _IMPRECISE | (_PRECISE if multi is not None else frozenset())
    replaced = next((index for index, tag in enumerate(tags) if tag in refused), None)
    if replaced is not None:
        tokens[start + replaced] = french
    elif multi is not None:
        tokens.insert(start + multi + 1, french)


def _write_audio(tokens: list[str], start: int, audio: Sequence[AudioTrack]) -> None:
    """Write the audio codec before the video codec when the name has none, or part it from its channels."""
    upper = [token.upper() for token in tokens]
    if set(upper[start:]) & _AUDIO_CODECS:
        return
    for index in range(start, len(tokens)):
        glued = _GLUED_CODEC.match(tokens[index])
        if glued is not None:
            tokens[index : index + 1] = list(glued.groups())
            return
    sound = _audio_token(audio)
    if sound is None:
        return
    video = next((index for index in range(start, len(upper)) if upper[index] in _VIDEO_CODECS), len(tokens))
    tokens.insert(video, sound)


def c411_name(title: str, audio: Sequence[AudioTrack]) -> str:
    """Write the precise French tag and the audio codec into a release's name, from its audio tracks.

    Only what is missing or refused is written; every other token stays where it is. A codec glued to
    its channels (``DDP5.1``) is written apart (``DDP.5.1``), the way C411 reads it. What the tracks do not
    say is left as it is: :func:`name_faults` then names it.

    Args:
        title: The release's name.
        audio: The audio tracks of its main video, in the container's order.

    Returns:
        The name with what the tracks say written in; the same name when nothing was to change or could be.
    """
    tokens, team = _split(title)
    start = _tags_start(tokens)
    _write_language(tokens, start, audio)
    _write_audio(tokens, start, audio)
    return ".".join(tokens) + team
