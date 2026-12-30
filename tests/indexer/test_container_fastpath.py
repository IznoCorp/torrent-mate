"""Tests for the container fast-path (DESIGN §11.4 implementation).

Covers:
- ``is_fastpath_supported`` accepts ``.mkv`` / ``.webm`` only.
- ``needs_pymediainfo_fallback`` triggers on HDR-capable + 4 K and on
  Atmos-capable + ≥ 8 channels; stays silent on SD content and stereo
  audio.
- ``extract_via_enzyme`` returns ``None`` for non-Matroska inputs.
- ``merge_hdr_atmos`` overlays pymediainfo's ``hdr_format`` and
  ``is_atmos`` onto the fast-path rows while preserving everything else.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from personalscraper.indexer._container_fastpath import (
    extract_via_enzyme,
    is_fastpath_supported,
    merge_hdr_atmos,
    needs_pymediainfo_fallback,
)
from personalscraper.indexer.schema import MediaStreamRow


def _row(
    *,
    kind: str,
    idx: int = 0,
    codec: str | None = None,
    height: int | None = None,
    channels: int | None = None,
    hdr_format: str | None = None,
    is_atmos: bool | None = None,
    is_default: bool | None = None,
    forced: bool | None = None,
    format: str | None = None,
) -> MediaStreamRow:
    return MediaStreamRow(
        id=0,
        file_id=0,
        idx=idx,
        kind=kind,  # type: ignore[arg-type]
        codec=codec,
        lang=None,
        channels=channels,
        width=None,
        height=height,
        duration_ms=None,
        bitrate=None,
        hdr_format=hdr_format,
        is_atmos=is_atmos,
        is_default=is_default,
        forced=forced,
        format=format,
    )


@pytest.mark.parametrize(
    "name,expected",
    [
        ("movie.mkv", True),
        ("movie.MKV", True),
        ("clip.webm", True),
        ("movie.mp4", False),
        ("clip.avi", False),
        ("subs.srt", False),
        ("poster.jpg", False),
    ],
)
def test_is_fastpath_supported(name: str, expected: bool) -> None:
    """Fast path accepts MKV / WebM and rejects every other container."""
    assert is_fastpath_supported(Path(name)) is expected


def test_needs_fallback_4k_hevc_triggers() -> None:
    """4 K HEVC video → fall back to pymediainfo for HDR detection."""
    rows = [_row(kind="video", codec="V_MPEGH/ISO/HEVC", height=2160)]
    assert needs_pymediainfo_fallback(rows) is True


def test_needs_fallback_4k_av1_triggers() -> None:
    """4 K AV1 video → fall back to pymediainfo for HDR detection."""
    rows = [_row(kind="video", codec="V_AV1", height=2160)]
    assert needs_pymediainfo_fallback(rows) is True


def test_needs_fallback_1080p_hevc_no_trigger() -> None:
    """1080p HEVC stays on fast path; modern HDR is rare below 4 K."""
    rows = [_row(kind="video", codec="V_MPEGH/ISO/HEVC", height=1080)]
    assert needs_pymediainfo_fallback(rows) is False


def test_needs_fallback_truehd_8ch_triggers() -> None:
    """TrueHD with ≥ 8 channels → fall back for Atmos detection."""
    rows = [_row(kind="audio", codec="A_TRUEHD", channels=8)]
    assert needs_pymediainfo_fallback(rows) is True


def test_needs_fallback_truehd_6ch_no_trigger() -> None:
    """TrueHD 5.1 (6 ch) is not Atmos — stay on fast path."""
    rows = [_row(kind="audio", codec="A_TRUEHD", channels=6)]
    assert needs_pymediainfo_fallback(rows) is False


def test_needs_fallback_eac3_8ch_triggers() -> None:
    """E-AC-3 with 8 channels → likely Atmos via JOC."""
    rows = [_row(kind="audio", codec="A_EAC3", channels=8)]
    assert needs_pymediainfo_fallback(rows) is True


def test_needs_fallback_aac_stereo_no_trigger() -> None:
    """Plain AAC stereo: nothing to fall back for."""
    rows = [_row(kind="audio", codec="A_AAC", channels=2)]
    assert needs_pymediainfo_fallback(rows) is False


def test_needs_fallback_empty_no_trigger() -> None:
    """No streams → no fallback."""
    assert needs_pymediainfo_fallback([]) is False


def test_extract_via_enzyme_returns_none_on_non_mkv(tmp_path: Path) -> None:
    """Non-Matroska inputs immediately return ``None``."""
    p = tmp_path / "movie.mp4"
    p.write_bytes(b"not really an mp4")
    assert extract_via_enzyme(p) is None


def test_extract_via_enzyme_returns_none_on_garbage_mkv(tmp_path: Path) -> None:
    """A file with the right extension but invalid contents returns ``None``."""
    p = tmp_path / "broken.mkv"
    p.write_bytes(b"definitely not an EBML stream")
    assert extract_via_enzyme(p) is None


def test_merge_hdr_atmos_overlays_only_two_fields() -> None:
    """``merge_hdr_atmos`` copies ``hdr_format`` + ``is_atmos`` and nothing else."""
    fast_video = _row(kind="video", idx=0, codec="V_MPEGH/ISO/HEVC", height=2160, is_default=True)
    fast_audio = _row(kind="audio", idx=0, codec="A_TRUEHD", channels=8, is_default=True)
    rich_video = _row(kind="video", idx=0, codec="HEVC", height=2160, hdr_format="Dolby Vision")
    rich_audio = _row(kind="audio", idx=0, codec="TrueHD", channels=8, is_atmos=True)

    merged = merge_hdr_atmos([fast_video, fast_audio], [rich_video, rich_audio])
    by_kind = {r.kind: r for r in merged}

    # HDR / Atmos overlaid from rich rows.
    assert by_kind["video"].hdr_format == "Dolby Vision"
    assert by_kind["audio"].is_atmos is True
    # Codec / dimensions / default flag preserved from fast rows.
    assert by_kind["video"].codec == "V_MPEGH/ISO/HEVC"
    assert by_kind["video"].is_default is True
    assert by_kind["audio"].codec == "A_TRUEHD"
    assert by_kind["audio"].is_default is True


def test_merge_hdr_atmos_keeps_unmatched_rows_as_is() -> None:
    """Rows that exist on only one side survive unchanged."""
    fast = _row(kind="video", idx=0, codec="V_MPEGH/ISO/HEVC", height=1080)
    rich = _row(kind="audio", idx=0, codec="EAC3", is_atmos=True)
    merged = merge_hdr_atmos([fast], [rich])
    assert len(merged) == 1
    assert merged[0].kind == "video"
    assert merged[0].codec == "V_MPEGH/ISO/HEVC"


def test_extract_via_enzyme_keeps_each_track_s_title(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The track's name is its title: « French (France) AD » tells a French dub of France (C411's VFF)."""
    import personalscraper.indexer._container_fastpath as fastpath

    def track(name: str | None, **fields: object) -> SimpleNamespace:
        return SimpleNamespace(
            codec_id="A_EAC3", number=1, language="fre", name=name, default=False, forced=False, **fields
        )

    mkv = SimpleNamespace(
        info=None,
        video_tracks=[track(None, width=1920, height=1080)],
        audio_tracks=[track("French (France)", channels=6), track("French (France) AD", channels=6)],
        subtitle_tracks=[track("")],
    )
    monkeypatch.setattr(fastpath, "MKV", lambda _handle: mkv)
    path = tmp_path / "episode.mkv"
    path.write_bytes(b"x")

    rows = extract_via_enzyme(path)

    assert rows is not None
    assert [(row.kind, row.title) for row in rows] == [
        ("video", None),
        ("audio", "French (France)"),
        ("audio", "French (France) AD"),
        ("subtitle", None),
    ]


def _element(tag: str, content: bytes | str | int) -> bytes:
    """One EBML element: its id in hexadecimal, its size on eight bytes, its content."""
    data = content.encode() if isinstance(content, str) else content
    data = data.to_bytes(1, "big") if isinstance(data, int) else data
    return bytes.fromhex(tag) + b"\x01" + len(data).to_bytes(7, "big") + data


def _track(number: int, kind: int, codec: str, *said: bytes) -> bytes:
    """One ``TrackEntry``."""
    sound = _element("E1", _element("9F", 6)) if kind == 2 else b""
    return _element(
        "AE", _element("D7", number) + _element("83", kind) + _element("86", codec) + sound + b"".join(said)
    )


def test_the_newer_language_field_is_read_where_the_older_one_is_left_out(tmp_path: Path) -> None:
    """On 751 real files, 413 of 757 unnamed audio tracks hold « en » in ``LanguageIETF`` alone: enzyme skips it."""
    language, ietf = "22B59C", "22B59D"
    tracks = _element(
        "1654AE6B",
        _track(1, 2, "A_AC3", _element(language, "fre"), _element(ietf, "fr-CA"))
        + _track(2, 2, "A_AC3", _element(ietf, "en-US"))
        + _track(3, 2, "A_AC3", _element("536E", "Anglais"))
        + _track(4, 17, "S_TEXT/UTF8", _element(ietf, "en"))
        + _track(5, 2, "A_AC3", _element(language, "en"))
        + _track(6, 2, "A_AC3", _element(language, "unknown"), _element(ietf, "fr-FR")),
    )
    seek = _element("53AB", bytes.fromhex("1654AE6B"))
    at = len(_element("114D9B74", _element("4DBB", seek + _element("53AC", 0))))
    head = _element("114D9B74", _element("4DBB", seek + _element("53AC", at)))
    path = tmp_path / "film.mkv"
    path.write_bytes(_element("1A45DFA3", _element("4282", "matroska")) + _element("18538067", head + tracks))

    rows = extract_via_enzyme(path)

    assert rows is not None
    assert [(row.kind, row.lang, row.lang_ietf, row.title) for row in rows] == [
        ("audio", "fre", None, None),
        ("audio", None, "en-US", None),
        ("audio", None, None, "Anglais"),
        ("audio", "en", "en", None),  # written, where MediaInfo makes the same one up
        ("audio", "unknown", "fr-FR", None),
        ("subtitle", None, "en", None),
    ]


def test_a_video_wrapped_as_an_avi_s_takes_the_codec_mediainfo_reads_inside() -> None:
    """348 videos of production read « V_MS/VFW/FOURCC » on their sheet: the wrapper's name, never the codec."""
    wrapped = _row(kind="video", codec="V_MS/VFW/FOURCC", height=480)
    inside = _row(kind="video", codec="V_MS/VFW/FOURCC / XVID", height=480)

    assert needs_pymediainfo_fallback([wrapped]) is True
    assert [row.codec for row in merge_hdr_atmos([wrapped], [inside])] == ["V_MS/VFW/FOURCC / XVID"]
    assert [row.codec for row in merge_hdr_atmos([wrapped], [])] == ["V_MS/VFW/FOURCC"]


def test_merge_hdr_atmos_keeps_the_title() -> None:
    """The fast path's title stays; pymediainfo's fills a missing one."""
    fast = replace(_row(kind="audio", idx=0, codec="A_EAC3"), title="French (France)")
    rich = replace(_row(kind="audio", idx=0, codec="E-AC-3", is_atmos=True), title="Other")
    untitled = _row(kind="audio", idx=1, codec="A_EAC3")
    rich_titled = replace(_row(kind="audio", idx=1, codec="E-AC-3"), title="French (France) AD")

    merged = merge_hdr_atmos([fast, untitled], [rich, rich_titled])

    assert [row.title for row in merged] == ["French (France)", "French (France) AD"]
