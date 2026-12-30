"""The publication sheet (``acquire.publication_sheet``): what a publication would send.

Real files of a few bytes under ``tmp_path``; fake media port, fake stream reader and fake
publisher. One test reads a real file through ``MediaInfoWrapper``, for the paths libmediainfo
writes.
"""

from __future__ import annotations

import wave
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, fields, replace
from pathlib import Path
from typing import Any, get_args

import pytest
import responses

from personalscraper.acquire.domain import CrossSeedUploadIssue
from personalscraper.acquire.publication_sheet import (
    UPLOAD_ISSUES,
    PublicationSheet,
    SheetMedium,
    as_draft,
    build_sheet,
    draft_issues,
)
from personalscraper.api.torrent._base import TorrentItem
from personalscraper.api.tracker._publish import AudioTrack, Publication, PublicationRules, Published
from personalscraper.api.tracker.c411_publish import C411Publisher
from personalscraper.conf import ids as CID
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef

_HASH = "a" * 40
_FILM = "Great.Film.2024.MULTi.1080p.BluRay.x264-GRP"
_EPISODES = "Some.Show.S02.FRENCH.720p.WEB-DL.x264-GRP"


@dataclass(frozen=True)
class FakeTrack:
    """One stream of a file."""

    kind: str
    lang: str | None = None
    codec: str | None = None
    channels: int | None = None
    width: int | None = None
    height: int | None = None
    forced: bool | None = None
    title: str | None = None


_VIDEO = FakeTrack("video", codec="AVC", width=1920, height=1080)
_FRENCH = FakeTrack("audio", lang="fre", channels=6)
_ENGLISH = FakeTrack("audio", lang="en", channels=2)
_VIDEO_720 = FakeTrack("video", codec="AVC", width=1280, height=720)
_TRACKS_720 = (_VIDEO_720, _FRENCH, _ENGLISH)


class FakeStreams:
    """Tracks for every file or per file name, and a report naming the file and its folder as MediaInfo does."""

    def __init__(
        self,
        tracks: Sequence[FakeTrack] = (_VIDEO, _FRENCH, _ENGLISH),
        *,
        error: bool = False,
        by_name: Mapping[str, Sequence[FakeTrack] | None] | None = None,
    ) -> None:
        """Keep the tracks, or make every read fail; a name in *by_name* has its own, ``None`` unreadable."""
        self.tracks = list(tracks)
        self.error = error
        self.by_name = by_name or {}

    def extract_streams(self, path: Path) -> list[FakeTrack]:
        """Return the file's tracks."""
        tracks = self.by_name.get(path.name, self.tracks)
        if self.error or tracks is None:
            raise OSError("unreadable")
        return list(tracks)

    def text_report(self, path: Path) -> str:
        """Return a report holding the file's full path, its folder and the folder above."""
        if self.error:
            raise OSError("unreadable")
        return (
            "General\n"
            f"Complete name                            : {path}\n"
            f"Folder name                              : {path.parent}\n"
            f"Movie name                               : muxed from {path.parent.parent}/source.mkv\n"
            "Format                                   : Matroska\n"
        )


class FakeMedia:
    """The media port: one medium, or none."""

    def __init__(self, medium: SheetMedium | None) -> None:
        """Keep the medium."""
        self.medium = medium

    def medium_of(self, info_hash: str) -> SheetMedium | None:
        """Return the medium."""
        return self.medium


class FakePublisher:
    """A publisher whose sending, fetching and announce URL are never to be reached."""

    def __init__(self, *, issues: tuple[str, ...] = (), max_nfo_bytes: int = 3_000_000, language: str = "fr") -> None:
        """Keep what the tracker's rules and check answer."""
        self.issues = issues
        self.checked: list[Publication] = []
        self._rules = PublicationRules(
            source_tag="TEST",
            piece_sizes=((None, 1 << 20),),
            max_torrent_bytes=10_000_000,
            max_nfo_bytes=max_nfo_bytes,
            seeds_first=False,
            description_language=language,
        )

    @property
    def rules(self) -> PublicationRules:
        """Return the rules."""
        return self._rules

    def announce_url(self) -> str:
        """Fail: a sheet needs no announce URL."""
        raise AssertionError("announce_url")

    def check(self, publication: Publication, *, read_rules: bool = True) -> tuple[str, ...]:
        """Record the publication and return the canned issues."""
        self.checked.append(publication)
        return self.issues

    def send(self, publication: Publication) -> Published:
        """Fail: a sheet sends nothing."""
        raise AssertionError("send")

    def fetch(self, published: Published) -> bytes:
        """Fail: a sheet fetches nothing."""
        raise AssertionError("fetch")


def _medium(category: str | None = CID.MOVIES, title: str = "Great Film") -> SheetMedium:
    return SheetMedium(
        media_ref=MediaRef(tmdb_id=42),
        title=title,
        category=category,
        year=2024,
        synopsis="A film about a film.",
    )


def _seed(tmp_path: Path, entries: Sequence[tuple[str, bytes]]) -> tuple[TorrentItem, list[tuple[str, int]]]:
    """Write the entries under a save folder; return the origin and what ``list_files`` would say."""
    save = tmp_path / "torrents" / "complete"
    for name, content in entries:
        path = save / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    origin = TorrentItem(
        hash=_HASH, name="renamed by hand", size_bytes=1, progress=1.0, state="uploading", save_path=str(save)
    )
    return origin, [(name, len(content)) for name, content in entries]


def _sheet(
    tmp_path: Path,
    names: Sequence[str] = (f"{_FILM}.mkv",),
    *,
    medium: SheetMedium | None = None,
    unidentified: bool = False,
    streams: FakeStreams | None = None,
    publisher: FakePublisher | C411Publisher | None = None,
) -> PublicationSheet:
    """Seed one byte-sized file per name and build the sheet, with a publisher unless one is given."""
    origin, files = _seed(tmp_path, [(name, b"x") for name in names])
    return build_sheet(
        origin,
        FakeMedia(None if unidentified else medium or _medium()),
        files,
        streams or FakeStreams(),
        publisher or FakePublisher(),
    )


def _lines(sheet: PublicationSheet) -> list[str]:
    publication = sheet.publication
    return publication.nfo.decode().splitlines() + publication.description.splitlines()


@pytest.mark.parametrize(
    ("release", "changes", "named"),
    [
        ("Casino.1995", {"title": "Heat", "year": 1995, "former_titles": ("Casino",)}, True),
        ("Heat.1995", {"title": "Heat", "year": 1995, "former_titles": ("Casino",)}, False),
        ("Heat.1995", {"title": "Coup", "other_titles": ("Heat",), "year": 1995, "former_titles": ("Heat",)}, False),
        ("Dune.2021", {"title": "Dune : Un", "year": 2021, "former_titles": ("Dune",)}, False),
        ("Dune.1984", {"title": "Dune : Un", "year": 2021, "former_titles": ("Dune",)}, True),
        ("Avatar.2009", {"title": "Avatar 5", "year": 2031}, True),
        ("Some.Release.1995", {"title": "Heat", "year": 1995}, False),
        ("Casino.S01E02.1995", {"title": "Casino", "year": 1995}, True),
        ("Great.Film.2024", {"other_taken": True}, True),
    ],
)
def test_a_release_that_names_another_film_is_refused(
    tmp_path: Path, release: str, changes: dict[str, Any], named: bool
) -> None:
    """The name is what the tracker reads: it never leaves beside another film's presentation."""
    name = f"{release}.FRENCH.1080p.WEB-DL.x264-GRP"

    sheet = _sheet(tmp_path, [f"{name}.mkv"], medium=replace(_medium(), film=True, **changes))

    assert ("other_medium_named" in sheet.issues) is named
    assert ("other_medium_named" in draft_issues(sheet.issues)) is named


@pytest.mark.parametrize("title", ["Great Film", ""])
def test_a_medium_being_corrected_is_neither_published_nor_drafted(tmp_path: Path, title: str) -> None:
    """Even one no title is known of."""
    sheet = _sheet(tmp_path, medium=replace(_medium(title=title), correcting=True))

    assert sheet.issues == ("correction_unfinished",)
    assert draft_issues(sheet.issues) == ("correction_unfinished",)


def test_a_film_with_nothing_wrong_has_no_issue(tmp_path: Path) -> None:
    """The whole sheet of a well-named film."""
    sheet = _sheet(tmp_path)

    publication = sheet.publication
    assert sheet.issues == ()
    assert publication.title == _FILM
    assert (publication.language, publication.source, publication.resolution) == ("MULTI", "BluRay", "1080p")
    assert publication.category == CID.MOVIES
    assert publication.files == ((f"{_FILM}.mkv", 1),)
    assert (publication.season, publication.episode, publication.torrent) == (None, None, None)
    assert sheet.total_size == 1
    assert sheet.media_ref == MediaRef(tmdb_id=42)


def test_the_sheet_carries_the_medium_s_ids_for_a_tracker_that_asks_a_link(tmp_path: Path) -> None:
    """A tracker asks the medium's TMDB or IMDb page: the publication holds the library's ids, none made up."""
    both = _sheet(tmp_path / "a", medium=replace(_medium(), media_ref=MediaRef(tmdb_id=42, imdb_id="tt0133093")))
    none = _sheet(tmp_path / "b", unidentified=True)

    assert (both.publication.tmdb_id, both.publication.imdb_id) == (42, "tt0133093")
    assert (none.publication.tmdb_id, none.publication.imdb_id) == (None, None)


def test_no_line_of_a_generated_nfo_or_description_holds_a_folder_of_the_machine(tmp_path: Path) -> None:
    """MediaInfo's text gives full paths (F9): the sheet keeps the file's name."""
    sheet = _sheet(tmp_path, [f"{_FILM}/{_FILM}.mkv", f"{_FILM}/poster.jpg"])

    assert all(str(tmp_path) not in line and "torrents/complete" not in line for line in _lines(sheet))
    assert f"Complete name                            : {_FILM}.mkv" in _lines(sheet)


def test_the_real_report_of_a_file_holds_no_folder_either(tmp_path: Path) -> None:
    """The same, through libmediainfo itself."""
    from personalscraper.indexer.mediainfo import MediaInfoWrapper

    origin, _ = _seed(tmp_path, [(f"{_FILM}/{_FILM}.avi", b"")])
    path = Path(origin.save_path) / _FILM / f"{_FILM}.avi"
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(8000)
        handle.writeframes(b"\0" * 16000)
    reader = MediaInfoWrapper(min_size_mb=0)
    assert str(path) in reader.text_report(path)

    sheet = build_sheet(origin, FakeMedia(_medium()), [(f"{_FILM}/{_FILM}.avi", 16044)], reader, FakePublisher())

    assert any(line.startswith("Complete name") and line.endswith(f": {_FILM}.avi") for line in _lines(sheet))
    assert all(str(tmp_path) not in line for line in _lines(sheet))


def test_the_release_own_nfo_is_taken_as_it_is(tmp_path: Path) -> None:
    """A release that ships an NFO keeps it, bytes and all; the MediaInfo text does not replace it."""
    nfo = "Ripped by GRP – enjoy\r\n".encode("cp1252")
    origin, files = _seed(tmp_path, [(f"{_FILM}/{_FILM}.mkv", b"x"), (f"{_FILM}/{_FILM}.nfo", nfo)])

    sheet = build_sheet(origin, FakeMedia(_medium()), files, FakeStreams(), FakePublisher())

    assert sheet.publication.nfo == nfo
    assert sheet.publication.files == ((f"{_FILM}.mkv", 1), (f"{_FILM}.nfo", len(nfo)))


def test_the_main_video_s_report_goes_beside_the_release_own_nfo(tmp_path: Path) -> None:
    """C411 wants a MediaInfo report beside an NFO that is not one: the main video's, with no folder."""
    nfo = b"Ripped by GRP\r\n"
    origin, files = _seed(tmp_path, [(f"{_FILM}/{_FILM}.mkv", b"x"), (f"{_FILM}/{_FILM}.nfo", nfo)])

    sheet = build_sheet(origin, FakeMedia(_medium()), files, FakeStreams(), FakePublisher())

    report = sheet.publication.mediainfo.splitlines()
    assert sheet.publication.nfo == nfo
    assert f"Complete name                            : {_FILM}.mkv" in report
    assert "Format                                   : Matroska" in report
    assert all(str(tmp_path) not in line and "torrents/complete" not in line for line in report)


def test_no_report_when_the_main_video_cannot_be_read(tmp_path: Path) -> None:
    """A file libmediainfo cannot read gives no report, never a made-up one."""
    origin, files = _seed(tmp_path, [(f"{_FILM}/{_FILM}.mkv", b"x"), (f"{_FILM}/{_FILM}.nfo", b"NFO")])

    sheet = build_sheet(origin, FakeMedia(_medium()), files, FakeStreams(error=True), FakePublisher())

    assert sheet.publication.mediainfo == ""
    assert sheet.publication.nfo == b"NFO"


def test_a_folder_of_the_machine_in_the_release_own_nfo_is_reduced_too(tmp_path: Path) -> None:
    """An NFO made here from these files names the folder: it goes."""
    origin, files = _seed(tmp_path, [(f"{_FILM}/{_FILM}.mkv", b"x"), (f"{_FILM}/{_FILM}.nfo", b"")])
    nfo = Path(origin.save_path) / _FILM / f"{_FILM}.nfo"
    nfo.write_bytes(f"File: {nfo.parent}/{_FILM}.mkv\n".encode())

    sheet = build_sheet(origin, FakeMedia(_medium()), files, FakeStreams(), FakePublisher())

    assert sheet.publication.nfo == f"File: {_FILM}.mkv\n".encode()


def test_an_nfo_that_is_a_link_is_not_read(tmp_path: Path) -> None:
    """A link out of the origin's files is never published: MediaInfo's text stands in."""
    secret = tmp_path / "secret"
    secret.write_text("PLANTED")
    origin, files = _seed(tmp_path, [(f"{_FILM}/{_FILM}.mkv", b"x")])
    (Path(origin.save_path) / _FILM / f"{_FILM}.nfo").symlink_to(secret)

    sheet = build_sheet(
        origin, FakeMedia(_medium()), [*files, (f"{_FILM}/{_FILM}.nfo", 7)], FakeStreams(), FakePublisher()
    )

    assert b"PLANTED" not in sheet.publication.nfo
    assert sheet.publication.nfo.startswith(b"General")


@pytest.mark.parametrize(
    ("tag", "tracks", "issues"),
    [
        ("MULTi", (_VIDEO, _ENGLISH, FakeTrack("audio", lang="de")), ("language_unknown",)),
        ("MULTi", (_VIDEO, _FRENCH), ("language_unknown",)),
        ("FRENCH", (_VIDEO, _ENGLISH), ("language_unknown",)),
        ("TRUEFRENCH", (_VIDEO, _FRENCH), ()),
        ("TRUEFRENCH", (_VIDEO, FakeTrack("audio", lang="Français")), ()),
        ("VO", (_VIDEO, FakeTrack("audio", lang="Français")), ("language_unknown",)),
        ("VO", (_VIDEO, FakeTrack("audio", lang="unknown")), ("language_unknown",)),
        ("VOSTFR", (_VIDEO, _ENGLISH, FakeTrack("subtitle", lang="fra")), ()),
        ("VOSTFR", (_VIDEO, _ENGLISH), ("language_unknown",)),
        ("VOSTFR", (_VIDEO, _FRENCH, FakeTrack("subtitle", lang="fra")), ("language_unknown",)),
        ("VO", (_VIDEO, _ENGLISH), ()),
        ("MULTi", (_VIDEO, FakeTrack("audio"), FakeTrack("audio")), ("language_unknown",)),
        ("", (_VIDEO, _FRENCH), ("language_unknown",)),
        ("MULTi", (_VIDEO, _FRENCH, FakeTrack("audio", lang="fr-CA")), ("language_unknown",)),
        ("MULTi", (_VIDEO, _FRENCH, FakeTrack("audio")), ("language_unknown",)),
        ("VO", (_VIDEO, FakeTrack("audio")), ("language_unknown",)),
        ("VO", (_VIDEO, _ENGLISH, FakeTrack("audio", lang="und")), ("language_unknown",)),
        ("VOSTFR", (_VIDEO, FakeTrack("audio"), FakeTrack("subtitle", lang="fra")), ("language_unknown",)),
        ("SUBFRENCH", (_VIDEO, FakeTrack("audio"), FakeTrack("subtitle", lang="fra")), ("language_unknown",)),
    ],
)
def test_the_language_tag_is_checked_against_the_tracks(
    tmp_path: Path, tag: str, tracks: tuple[FakeTrack, ...], issues: tuple[str, ...]
) -> None:
    """A tag the tracks do not bear out is an issue, never a guess (T-11)."""
    name = ".".join(filter(None, ["Great.Film.2024", tag, "1080p.BluRay.x264-GRP.mkv"]))

    sheet = _sheet(tmp_path, [name], streams=FakeStreams(tracks))

    assert sheet.issues == issues


def test_a_sample_is_not_the_release(tmp_path: Path) -> None:
    """A sample beside the film is neither read nor the NFO's; a film named so is still a video."""
    with_sample = _sheet(tmp_path / "a", [f"{_FILM}/{_FILM}.mkv", f"{_FILM}/Sample/{_FILM}-sample.mkv"])
    named_so = _sheet(tmp_path / "b", ["The.Sample.2024.MULTi.1080p.BluRay.x264-GRP.mkv"])

    assert f"Complete name                            : {_FILM}.mkv" in _lines(with_sample)
    assert named_so.issues == ()


def test_a_french_subtitle_file_of_the_torrent_counts(tmp_path: Path) -> None:
    """VOSTFR with its subtitles beside the video."""
    name = "Great.Film.2024.VOSTFR.1080p.BluRay.x264-GRP"

    sheet = _sheet(tmp_path, [f"{name}/{name}.mkv", f"{name}/{name}.fr.srt"], streams=FakeStreams((_VIDEO, _ENGLISH)))

    assert sheet.issues == ()


_VOSTFR = "Great.Film.2024.VOSTFR.1080p.BluRay.x264-GRP"


@pytest.mark.parametrize(
    ("release", "subtitle", "issues"),
    [
        (_VOSTFR, f"{_VOSTFR}.en.srt", ("language_unknown",)),
        (_VOSTFR, f"{_VOSTFR}.srt", ("language_unknown",)),
        (_VOSTFR, "Great.Film.VOSTFR.en.srt", ("language_unknown",)),
        (_VOSTFR, "Subs/English.srt", ("language_unknown",)),
        (_VOSTFR, "Subs/French.srt", ()),
        (f"Fra.Diavolo.{_VOSTFR}", f"Fra.Diavolo.{_VOSTFR}.srt", ("language_unknown",)),
        (f"Fra.Diavolo.{_VOSTFR}", f"Fra.Diavolo.{_VOSTFR}.fr.srt", ()),
    ],
)
def test_a_subtitle_file_is_french_by_what_its_name_adds(
    tmp_path: Path, release: str, subtitle: str, issues: tuple[str, ...]
) -> None:
    """The release's own tags and title say nothing of a subtitle file's language."""
    sheet = _sheet(
        tmp_path, [f"{release}/{release}.mkv", f"{release}/{subtitle}"], streams=FakeStreams((_VIDEO, _ENGLISH))
    )

    assert sheet.issues == issues


@pytest.mark.parametrize(
    ("subtitles", "issues"),
    [
        (("Some.Show.S02E01.fr.srt", "Some.Show.S02E02.fr.srt"), ()),
        (("Some.Show.S02E01.fr.srt", "Some.Show.S02E01.french.srt"), ("language_unknown",)),
    ],
)
def test_each_episode_needs_its_own_french_subtitle_file(
    tmp_path: Path, subtitles: tuple[str, ...], issues: tuple[str, ...]
) -> None:
    """Two files of one episode do not subtitle the other."""
    root = "Some.Show.S02.VOSTFR.720p.WEB-DL.x264-GRP"
    names = [f"{root}/{name}" for name in ("Some.Show.S02E01.mkv", "Some.Show.S02E02.mkv", *subtitles)]

    sheet = _sheet(tmp_path, names, medium=_medium(category=CID.TV_SHOWS), streams=FakeStreams((_VIDEO_720, _ENGLISH)))

    assert sheet.issues == issues


@pytest.mark.parametrize(
    ("second", "issues"),
    [
        (_TRACKS_720, ()),
        ((_VIDEO_720, _ENGLISH), ("language_unknown",)),
        ((_VIDEO, _FRENCH), ("quality_unknown",)),
        (None, ("language_unknown", "quality_unknown")),
    ],
)
def test_every_episode_bears_the_name_s_tags_out(
    tmp_path: Path, second: tuple[FakeTrack, ...] | None, issues: tuple[str, ...]
) -> None:
    """One episode without French audio, in another resolution or unreadable is enough."""
    names = [f"{_EPISODES}/Some.Show.S02E01.mkv", f"{_EPISODES}/Some.Show.S02E02.mkv"]
    streams = FakeStreams(_TRACKS_720, by_name={"Some.Show.S02E02.mkv": second})

    sheet = _sheet(tmp_path, names, medium=_medium(category=CID.TV_SHOWS), streams=streams)

    assert sheet.issues == issues


@pytest.mark.parametrize(
    ("resolution", "width", "height", "issues"),
    [
        ("2160p", 1920, 1080, ("quality_unknown",)),
        ("2160p", 3840, 1600, ()),
        ("1080p", 1920, 800, ()),
        ("1080p", 1280, 720, ("quality_unknown",)),
        ("1080p", 3840, 2160, ("quality_unknown",)),
        ("720p", 1280, 534, ()),
        ("720p", 1920, 1080, ("quality_unknown",)),
        ("480p", 720, 480, ()),
        ("1080p", None, None, ("quality_unknown",)),
        ("1080p", 1440, 1080, ()),
        ("1080p", 1480, 1080, ()),
        ("1080p", 1792, 1080, ()),
        ("720p", 960, 720, ()),
        ("720p", 1196, 720, ()),
        ("2160p", 3584, 2160, ()),
    ],
)
def test_the_resolution_is_the_one_the_video_bears(
    tmp_path: Path, resolution: str, width: int | None, height: int | None, issues: tuple[str, ...]
) -> None:
    """The width or the height bears the name's resolution: a cropped picture keeps one of them."""
    tracks = (FakeTrack("video", width=width, height=height), _FRENCH)

    sheet = _sheet(tmp_path, [f"Great.Film.2024.FRENCH.{resolution}.BluRay.x265-GRP.mkv"], streams=FakeStreams(tracks))

    assert sheet.issues == issues


@pytest.mark.parametrize(
    ("names", "issues"),
    [
        (("Great.Film.mkv", f"{_VOSTFR}.en.srt"), ("language_unknown",)),
        ((f"{_VOSTFR}.mkv", f"{_VOSTFR}.extras.mkv", f"{_VOSTFR}.extras.fr.srt"), ("language_unknown",)),
        ((f"{_VOSTFR}.mkv", f"{_VOSTFR}.fr.forced.srt"), ("language_unknown",)),
        ((f"{_VOSTFR}.mkv", f"{_VOSTFR}.fr.forced.srt", f"{_VOSTFR}.fr.srt"), ()),
    ],
)
def test_a_subtitle_file_subtitles_its_own_video_in_full(
    tmp_path: Path, names: tuple[str, ...], issues: tuple[str, ...]
) -> None:
    """The longest name a file starts with is read; forced subtitles do not subtitle the dialogue."""
    sheet = _sheet(tmp_path, [f"{_VOSTFR}/{name}" for name in names], streams=FakeStreams((_VIDEO, _ENGLISH)))

    assert sheet.issues == issues


def test_a_subtitle_file_belongs_to_the_longest_name_it_starts_with(tmp_path: Path) -> None:
    """The extras' file subtitles the extras, not the film whose name theirs goes on from."""
    names = [f"{_VOSTFR}/{name}" for name in (f"{_VOSTFR}.mkv", f"{_VOSTFR}.extras.mkv", f"{_VOSTFR}.extras.fr.srt")]
    film = (_VIDEO, _ENGLISH, FakeTrack("subtitle", lang="fra"))
    streams = FakeStreams((_VIDEO, _ENGLISH), by_name={f"{_VOSTFR}.mkv": film})

    sheet = _sheet(tmp_path, names, streams=streams)

    assert sheet.issues == ()


@pytest.mark.parametrize(
    ("subtitles", "issues"),
    [
        ((FakeTrack("subtitle", lang="fra", forced=True),), ("language_unknown",)),
        ((FakeTrack("subtitle", lang="fra", forced=True), FakeTrack("subtitle", lang="fra", forced=False)), ()),
    ],
)
def test_a_forced_french_track_alone_is_not_vostfr(
    tmp_path: Path, subtitles: tuple[FakeTrack, ...], issues: tuple[str, ...]
) -> None:
    """An embedded forced track translates the inserts, not the dialogue."""
    sheet = _sheet(tmp_path, [f"{_VOSTFR}.mkv"], streams=FakeStreams((_VIDEO, _ENGLISH, *subtitles)))

    assert sheet.issues == issues


@pytest.mark.parametrize(
    ("name", "codec"),
    [
        ("Great.Film.1984.FRENCH.4K.Remastered.1080p.BluRay.x264-GRP.mkv", "AVC"),
        ("Great.Film.2024.FRENCH.UHD.BluRay.1080p.x265-GRP.mkv", "HEVC"),
    ],
)
def test_a_line_count_is_the_resolution_over_4k_or_uhd(tmp_path: Path, name: str, codec: str) -> None:
    """``4K`` and ``UHD`` name the master or the disc when the name also counts its lines."""
    sheet = _sheet(tmp_path, [name], streams=FakeStreams((replace(_VIDEO, codec=codec), _FRENCH, _ENGLISH)))

    assert (sheet.publication.resolution, sheet.issues) == ("1080p", ())


def test_a_title_word_is_not_the_language_tag(tmp_path: Path) -> None:
    """« French » in a title does not win over the release's own tag."""
    tracks = (_VIDEO, _ENGLISH, FakeTrack("subtitle", lang="fra"))

    sheet = _sheet(tmp_path, ["The.French.Dispatch.2021.VOSTFR.1080p.BluRay.x264-GRP.mkv"], streams=FakeStreams(tracks))

    assert (sheet.publication.language, sheet.issues) == ("VOSTFR", ())


def test_a_file_that_cannot_be_read_bears_out_neither_language_nor_resolution(tmp_path: Path) -> None:
    """No track is read, so none bears the name's tags out."""
    sheet = _sheet(tmp_path, streams=FakeStreams(error=True))

    assert sheet.issues == ("language_unknown", "quality_unknown")


@pytest.mark.parametrize(
    ("name", "issues"),
    [
        ("Great.Film.2024.FRENCH.1080p.x264-GRP.mkv", ("quality_unknown",)),
        ("Great.Film.2024.FRENCH.1080p.WEB.H264-GRP.mkv", ()),
        ("Great.Film.2024.FRENCH.CAM.x264-GRP.mkv", ("quality_unknown", "forbidden_source")),
        ("Great.Film.2024.FRENCH.HD-TS.x264-GRP.mkv", ("quality_unknown", "forbidden_source")),
        ("Great.Film.2024.FRENCH.DVDSCR.x264-GRP.mkv", ("quality_unknown", "forbidden_source")),
        ("Great.Film.2024.FRENCH.1080p.BluRay.DTS.x264-GRP.ts", ()),
        ("Cam.2018.FRENCH.1080p.BluRay.x264-GRP.mkv", ()),
    ],
)
def test_the_source_is_the_name_s(tmp_path: Path, name: str, issues: tuple[str, ...]) -> None:
    """No source tag is a doubt; a camera, telesync or screener copy is not sent."""
    sheet = _sheet(tmp_path, [name])

    assert sheet.issues == issues


def test_an_unidentified_medium(tmp_path: Path) -> None:
    """No medium, no category."""
    sheet = _sheet(tmp_path, unidentified=True)

    assert sheet.issues == ("medium_unidentified", "category_unknown")
    assert sheet.media_ref is None
    assert sheet.publication.title == _FILM


def test_a_medium_the_library_has_no_category_for(tmp_path: Path) -> None:
    """The medium is known, its category is not."""
    sheet = _sheet(tmp_path, medium=_medium(category=None))

    assert sheet.issues == ("category_unknown",)


@pytest.mark.parametrize("archive", ["film.rar", "film.r00", "film.zip", "film.7z", "film.7z.001"])
def test_an_archive(tmp_path: Path, archive: str) -> None:
    """Archived content is not sent."""
    sheet = _sheet(tmp_path, [f"{_FILM}/{archive}"])

    assert "archive_files" in sheet.issues
    assert "kind_unsupported" not in sheet.issues


def test_a_book(tmp_path: Path) -> None:
    """Only video is published."""
    sheet = _sheet(tmp_path, ["A.Book.2024.FRENCH/book.m4b"], medium=_medium(category=CID.AUDIOBOOKS))

    assert "kind_unsupported" in sheet.issues


def test_two_seasons(tmp_path: Path) -> None:
    """A pack of two seasons is not sent."""
    root = "Some.Show.S01-S02.FRENCH.720p.WEB-DL.x264-GRP"

    sheet = _sheet(
        tmp_path,
        [f"{root}/Some.Show.S01E01.mkv", f"{root}/Some.Show.S02E01.mkv"],
        medium=_medium(category=CID.TV_SHOWS),
        streams=FakeStreams(_TRACKS_720),
    )

    assert sheet.issues == ("several_seasons",)


def test_a_complete_series(tmp_path: Path) -> None:
    """An integral edition holds several seasons."""
    sheet = _sheet(
        tmp_path,
        ["Some.Show.INTEGRALE.FRENCH.720p.WEB-DL.x264-GRP/episode.mkv"],
        medium=_medium(category=CID.TV_SHOWS),
        streams=FakeStreams(_TRACKS_720),
    )

    assert sheet.issues == ("several_seasons",)


@pytest.mark.parametrize(
    ("names", "season", "episode"),
    [
        ([f"{_EPISODES}/Some.Show.S02E01.mkv", f"{_EPISODES}/Some.Show.S02E02.mkv"], 2, None),
        (["Some.Show.S02E03.FRENCH.720p.WEB-DL.x264-GRP.mkv"], 2, 3),
    ],
)
def test_a_season_and_an_episode(tmp_path: Path, names: list[str], season: int, episode: int | None) -> None:
    """A series says its season, and its episode when it is one."""
    sheet = _sheet(tmp_path, names, medium=_medium(category=CID.TV_SHOWS), streams=FakeStreams(_TRACKS_720))

    assert sheet.issues == ()
    assert (sheet.publication.season, sheet.publication.episode) == (season, episode)


@pytest.mark.parametrize(
    "name",
    [
        "Some.Show.S02E01E02.FRENCH.720p.WEB-DL.x264-GRP.mkv",
        "Some Show - 12 FRENCH 720p WEB-DL.mkv",
    ],
)
def test_episodes_that_cannot_be_said_are_not_sent(tmp_path: Path, name: str) -> None:
    """Two episodes in one, or a number with no season, would be published as something else."""
    sheet = _sheet(tmp_path, [name], medium=_medium(category=CID.TV_SHOWS), streams=FakeStreams(_TRACKS_720))

    assert sheet.issues == ("kind_unsupported",)


def test_files_with_no_common_folder_have_no_name(tmp_path: Path) -> None:
    """The torrent's own name is not in the file list, and the client's display name is not it."""
    sheet = _sheet(tmp_path, ["one.mkv", "two.mkv"])

    assert sheet.publication.title == ""
    assert "kind_unsupported" in sheet.issues


def test_without_a_publisher_the_tracker_is_unsupported(tmp_path: Path) -> None:
    """The sheet is still built, for the person to read."""
    origin, files = _seed(tmp_path, [(f"{_FILM}.mkv", b"x")])

    sheet = build_sheet(origin, FakeMedia(_medium()), files, FakeStreams(), None)

    assert sheet.issues == ("tracker_unsupported",)
    assert sheet.publication.description


def test_the_tracker_s_own_issues_are_added_in_the_list_s_order(tmp_path: Path) -> None:
    """The publisher judges its rules on the same publication; one code is said once."""
    publisher = FakePublisher(issues=("upload_key_missing", "banned_team", "language_unknown"))

    sheet = _sheet(tmp_path, streams=FakeStreams(error=True), publisher=publisher)

    assert sheet.issues == ("language_unknown", "quality_unknown", "banned_team", "upload_key_missing")
    assert publisher.checked == [sheet.publication]
    assert list(sheet.issues) == sorted(sheet.issues, key=UPLOAD_ISSUES.index)


def test_an_nfo_larger_than_the_tracker_takes(tmp_path: Path) -> None:
    """The tracker's own limit."""
    sheet = _sheet(tmp_path, publisher=FakePublisher(max_nfo_bytes=10))

    assert sheet.issues == ("file_too_large",)


def test_a_report_larger_than_the_tracker_takes(tmp_path: Path) -> None:
    """A small NFO of the release's own does not hide an oversize report."""
    origin, files = _seed(tmp_path, [(f"{_FILM}/{_FILM}.mkv", b"x"), (f"{_FILM}/{_FILM}.nfo", b"NFO")])

    sheet = build_sheet(origin, FakeMedia(_medium()), files, FakeStreams(), FakePublisher(max_nfo_bytes=10))

    assert sheet.issues == ("file_too_large",)


def test_the_description_says_the_film_in_the_tracker_s_language(tmp_path: Path) -> None:
    """Title, year, synopsis and the technical table, from the language's template."""
    french = _sheet(tmp_path).publication.description
    english = _sheet(tmp_path, publisher=FakePublisher(language="en")).publication.description

    for text in ("Great Film (2024)", "A film about a film.", "1920×1080", "FR 6ch, EN 2ch", "x264", "[table]"):
        assert text in french
        assert text in english
    assert "Sous-titres" in french
    assert "Subtitles" in english
    assert "$" not in french + english
    assert len(french) >= 20


@pytest.mark.parametrize(
    ("named", "shown"),
    [
        ("https://image.tmdb.org/t/p/original/abc123.jpg", "https://image.tmdb.org/t/p/w500/abc123.jpg"),
        ("https://image.tmdb.org/t/p/w342/abc123.jpg", "https://image.tmdb.org/t/p/w342/abc123.jpg"),
        ("https://artworks.thetvdb.com/banners/posters/1-1.jpg", None),
        ("http://image.tmdb.org/t/p/original/abc123.jpg", None),
        ("https://image.tmdb.org/t/p/originalhttps://artworks.thetvdb.com/banners/1.jpg", None),
        ("https://image.example.org/t/p/original/abc123.jpg", None),
        ("https://image.tmdb.org.example.org/t/p/original/abc123.jpg", None),
        (None, None),
    ],
)
def test_the_description_shows_the_poster_the_library_names_when_the_tracker_can_show_it(
    tmp_path: Path, named: str | None, shown: str | None
) -> None:
    """C411's moderators ask the presentation to show the poster: a direct link on TMDB's host, else none."""
    sheet = _sheet(tmp_path, medium=replace(_medium(), poster_url=named))

    publication = sheet.publication
    assert publication.poster_url == shown
    assert ("[img]" in publication.description) is (shown is not None)
    if shown is not None:
        assert f"[img]{shown}[/img]" in publication.description
    assert "$" not in publication.description


def test_the_same_torrent_twice_has_the_same_digest(tmp_path: Path) -> None:
    """What is sent is what was read."""
    first = _sheet(tmp_path)
    second = _sheet(tmp_path)

    assert first.digest == second.digest
    assert len(first.digest) == 64


def test_one_file_more_or_another_category_changes_the_digest(tmp_path: Path) -> None:
    """Every part of the sheet is in its digest."""
    root = _FILM
    base = _sheet(tmp_path / "a", [f"{root}/{root}.mkv"])

    one_more = _sheet(tmp_path / "b", [f"{root}/{root}.mkv", f"{root}/poster.jpg"])
    category = _sheet(tmp_path / "c", [f"{root}/{root}.mkv"], medium=_medium(category=CID.MOVIES_ANIMATION))

    assert len({base.digest, one_more.digest, category.digest}) == 3


_OTHER_PARTS: dict[str, object] = {
    "title": "Other",
    "category": "other",
    "language": "VO",
    "source": "HDTV",
    "resolution": "720p",
    "nfo": b"other",
    "description": "other",
    "files": (("other.mkv", 1),),
    "season": 9,
    "episode": 9,
    "audio": (AudioTrack(lang="en", title=None, codec="A_AC3", channels=2),),
    "mediainfo": "other",
    "poster_url": "https://image.tmdb.org/t/p/w500/other.jpg",
    "tmdb_id": 99,
    "imdb_id": "tt9999999",
}


def test_the_digest_is_tried_on_every_part_of_a_publication() -> None:
    """A field added to a publication is added to the test below; the torrent is not part of the sheet."""
    assert set(_OTHER_PARTS) == {field.name for field in fields(Publication)} - {"torrent"}


@pytest.mark.parametrize("part", [*_OTHER_PARTS, "media_ref"])
def test_each_part_of_the_sheet_changes_its_digest(tmp_path: Path, part: str) -> None:
    """What is not in the digest could be sent without having been read."""
    sheet = _sheet(tmp_path)
    if part == "media_ref":
        changed = replace(sheet, media_ref=MediaRef(tmdb_id=43))
    else:
        changed = replace(sheet, publication=replace(sheet.publication, **{part: _OTHER_PARTS[part]}))

    assert changed.digest != sheet.digest


def test_the_title_is_the_release_s_not_the_client_s_display_name(tmp_path: Path) -> None:
    """The display name qBittorrent shows, changed by hand, changes nothing."""
    origin, files = _seed(tmp_path, [(f"{_FILM}/{_FILM}.mkv", b"x")])
    first = build_sheet(origin, FakeMedia(_medium()), files, FakeStreams(), FakePublisher())
    origin.name = "Something else entirely"

    second = build_sheet(origin, FakeMedia(_medium()), files, FakeStreams(), FakePublisher())

    assert first.publication.title == second.publication.title == _FILM
    assert first.digest == second.digest


@pytest.mark.parametrize(
    ("tag", "codec", "issues"),
    [
        ("x265", "AVC", ("quality_unknown",)),
        ("x265", "V_MPEG4/ISO/AVC", ("quality_unknown",)),
        ("x264", "V_MPEGH/ISO/HEVC", ("quality_unknown",)),
        ("HEVC", "avc1", ("quality_unknown",)),
        ("AV1", "HEVC", ("quality_unknown",)),
        ("x264", "MPEG Video", ("quality_unknown",)),
        ("x265", "V_MPEGH/ISO/HEVC", ()),
        ("H265", "hvc1", ()),
        ("H.265", "36", ()),
        ("x264", "avc1", ()),
        ("H264", "27", ()),
        ("AVC", "avc1", ()),
        ("H 264", "avc1", ()),
        ("H-265", "avc1", ("quality_unknown",)),
        ("AV1", "V_AV1", ()),
        ("AV1", "av01", ()),
        ("XviD", "XVID", ()),
        ("DivX", "DX50", ()),
        ("x265", None, ()),
    ],
)
def test_the_codec_is_the_one_the_video_bears(
    tmp_path: Path, tag: str, codec: str | None, issues: tuple[str, ...]
) -> None:
    """A name saying one codec over a track of another is not published."""
    tracks = (replace(_VIDEO, codec=codec), _FRENCH)

    sheet = _sheet(tmp_path, [f"Great.Film.2024.FRENCH.1080p.BluRay.{tag}-GRP.mkv"], streams=FakeStreams(tracks))

    assert sheet.issues == issues


def test_every_episode_bears_the_codec_out(tmp_path: Path) -> None:
    """One episode of another codec is enough."""
    names = [f"{_EPISODES}/Some.Show.S02E0{number}.mkv" for number in (1, 2)]
    other = (replace(_VIDEO_720, codec="HEVC"), _FRENCH)
    streams = FakeStreams(_TRACKS_720, by_name={"Some.Show.S02E02.mkv": other})

    sheet = _sheet(tmp_path, names, medium=_medium(CID.TV_SHOWS), streams=streams)

    assert sheet.issues == ("quality_unknown",)


@pytest.mark.parametrize("subtitle", ["Sample/sample.fr.srt", f"Sample/{_VOSTFR}-sample.fr.srt", "sample.fr.srt"])
def test_a_sample_s_subtitle_file_does_not_count_for_the_film(tmp_path: Path, subtitle: str) -> None:
    """The sample's subtitles are not the film's."""
    names = [f"{_VOSTFR}/{name}" for name in (f"{_VOSTFR}.mkv", subtitle)]

    sheet = _sheet(tmp_path, names, streams=FakeStreams((_VIDEO, _ENGLISH)))

    assert sheet.issues == ("language_unknown",)


def test_a_film_named_sample_keeps_its_subtitle_file(tmp_path: Path) -> None:
    """The title's own word marks no sample."""
    name = "The.Sample.2024.VOSTFR.1080p.BluRay.x264-GRP"

    sheet = _sheet(tmp_path, [f"{name}/{name}.mkv", f"{name}/{name}.fr.srt"], streams=FakeStreams((_VIDEO, _ENGLISH)))

    assert sheet.issues == ()


@pytest.mark.parametrize("word", ["forces", "forc\u00e9", "force\u0301", "forc\u00e9s"])
def test_a_french_word_for_forced_is_read_too(tmp_path: Path, word: str) -> None:
    """A forced file subtitles no dialogue, whatever the language that says it."""
    names = [f"{_VOSTFR}/{name}" for name in (f"{_VOSTFR}.mkv", f"{_VOSTFR}.fr.{word}.srt")]

    sheet = _sheet(tmp_path, names, streams=FakeStreams((_VIDEO, _ENGLISH)))

    assert sheet.issues == ("language_unknown",)


@pytest.mark.parametrize(("width", "issues"), [(2048, ()), (2049, ("quality_unknown",)), (2560, ("quality_unknown",))])
def test_a_height_does_not_bear_a_wider_picture(tmp_path: Path, width: int, issues: tuple[str, ...]) -> None:
    """A 1080-line picture wider than 1080p's widest is another format."""
    tracks = (replace(_VIDEO, width=width), _FRENCH, _ENGLISH)

    sheet = _sheet(tmp_path, streams=FakeStreams(tracks))

    assert sheet.issues == issues


def test_the_issues_are_the_ones_the_store_holds() -> None:
    """One list: what a sheet says is what the pair's column accepts."""
    assert UPLOAD_ISSUES == get_args(CrossSeedUploadIssue)


_HDLIGHT = "Great.Film.2024.MULTi.VFF.1080p.BluRay.HDLight.AC3.5.1.x264-GRP"


@pytest.mark.parametrize(
    ("extra", "tracks", "issues"),
    [
        (("extras.rar", b"x"), (_VIDEO, _FRENCH, _ENGLISH), ("archive_files",)),
        (None, (replace(_VIDEO, codec="HEVC"), _FRENCH, _ENGLISH), ("quality_unknown",)),
        (None, (_VIDEO, _ENGLISH), ("language_unknown",)),
        ((f"{_HDLIGHT}.nfo", b"x" * 3_000_001), (_VIDEO, _FRENCH, _ENGLISH), ("file_too_large",)),
        (None, (_VIDEO, _FRENCH, _ENGLISH), ("rules_unread",)),
    ],
    ids=["archive", "codec", "tracks-language", "nfo-too-large", "nothing-else"],
)
def test_a_blocked_sheet_asks_c411_nothing(
    tmp_path: Path,
    extra: tuple[str, bytes] | None,
    tracks: tuple[FakeTrack, ...],
    issues: tuple[str, ...],
) -> None:
    """The options are read only for a sheet nothing else stops; unserved here, they then read as unread."""
    entries = [(f"{_HDLIGHT}/{_HDLIGHT}.mkv", b"x")]
    if extra is not None:
        entries.append((f"{_HDLIGHT}/{extra[0]}", extra[1]))
    origin, files = _seed(tmp_path, entries)
    publisher = C411Publisher.from_env(
        {"C411_UPLOAD_API_KEY": "PLANTEDsheetupload5555ffff", "C411_PASSKEY": "PLANTEDsheetpass6666aaaa"},
        event_bus=EventBus(),
    )

    with responses.RequestsMock(assert_all_requests_are_fired=False) as http:
        sheet = build_sheet(origin, FakeMedia(_medium()), files, FakeStreams(tracks), publisher)
        asked = [call.request.method for call in http.calls]

    assert sheet.issues == issues
    assert asked == (["GET"] if issues == ("rules_unread",) else [])


def test_what_stops_a_draft_is_every_issue_but_the_four_filled_in_on_the_site() -> None:
    """O-4: the category, the language, the quality and the name's audio codec are left to him."""
    on_the_site = ("category_unknown", "language_unknown", "quality_unknown", "audio_codec_unknown")
    assert draft_issues(UPLOAD_ISSUES) == tuple(issue for issue in UPLOAD_ISSUES if issue not in on_the_site)
    assert draft_issues(on_the_site) == ()
    assert draft_issues(("archive_files", "language_unknown")) == ("archive_files",)


def test_a_draft_leaves_out_the_fields_in_doubt(tmp_path: Path) -> None:
    """Never defaulted: absent from what is kept."""
    sheet = _sheet(tmp_path, streams=FakeStreams((_VIDEO, _ENGLISH)))
    assert sheet.issues == ("language_unknown",)

    kept = as_draft(sheet)

    assert kept.language == ""
    assert (kept.category, kept.source, kept.resolution) == (
        sheet.publication.category,
        sheet.publication.source,
        sheet.publication.resolution,
    )


def _c411() -> C411Publisher:
    return C411Publisher.from_env(
        {"C411_UPLOAD_API_KEY": "PLANTEDsheetupload5555ffff", "C411_PASSKEY": "PLANTEDsheetpass6666aaaa"},
        event_bus=EventBus(),
    )


_LUPIN = "Lupin.2021.S04.FRENCH.1080p.WEB.H265-SUPPLY"
#: The refused release's tracks (2026-12-10): two E-AC-3 6-channel French tracks of France, one of them AD.
_LUPIN_TRACKS = (
    FakeTrack("video", codec="V_MPEGH/ISO/HEVC", width=1920, height=1080),
    FakeTrack("audio", lang="fr-FR", codec="A_EAC3", channels=6, title="French (France)"),
    FakeTrack("audio", lang="fr-FR", codec="A_EAC3", channels=6, title="French (France) AD"),
    FakeTrack("subtitle", lang="fr-FR", codec="S_TEXT/UTF8", title="French (France) SDH"),
)


def test_the_name_c411_refused_is_proposed_as_it_asks(tmp_path: Path) -> None:
    """The precise tag and the audio codec, read from the tracks; the language follows the new tag."""
    names = [f"{_LUPIN}/Lupin.S04E0{episode}.FRENCH.1080p.WEB.H265-SUPPLY.mkv" for episode in (1, 2)]

    with responses.RequestsMock(assert_all_requests_are_fired=False):
        sheet = _sheet(
            tmp_path,
            names,
            medium=_medium(CID.TV_SHOWS, "Lupin"),
            streams=FakeStreams(_LUPIN_TRACKS),
            publisher=_c411(),
        )

    assert sheet.publication.title == "Lupin.2021.S04.VFF.1080p.WEB.EAC3.5.1.H265-SUPPLY"
    assert sheet.publication.language == "VFF"
    assert [track.title for track in sheet.publication.audio] == ["French (France)", "French (France) AD"]
    assert "language_unknown" not in sheet.issues
    assert "quality_unknown" not in sheet.issues


def test_a_name_the_tracks_cannot_mend_is_stopped_before_anything_is_sent(tmp_path: Path) -> None:
    """French tracks that say no variant and no codec: the name stays, and both faults are issues."""
    names = [f"{_LUPIN}/Lupin.S04E01.FRENCH.1080p.WEB.H265-SUPPLY.mkv"]
    unsaid = (_LUPIN_TRACKS[0], FakeTrack("audio", lang="fre", channels=6))

    with responses.RequestsMock(assert_all_requests_are_fired=False) as http:
        sheet = _sheet(
            tmp_path,
            names,
            medium=_medium(CID.TV_SHOWS, "Lupin"),
            streams=FakeStreams(unsaid),
            publisher=_c411(),
        )
        asked = len(http.calls)

    assert sheet.publication.title == _LUPIN
    assert ("language_unknown", "audio_codec_unknown") == tuple(
        issue for issue in sheet.issues if issue in ("language_unknown", "quality_unknown", "audio_codec_unknown")
    )
    assert asked == 0


def test_a_missing_audio_codec_is_said_and_keeps_the_draft_s_quality(tmp_path: Path) -> None:
    """The name's missing codec is its own issue: a draft may go, its source and resolution kept."""
    name = "Film.2024.VFF.1080p.BluRay.x264-GRP"
    tracks = (_VIDEO, FakeTrack("audio", lang="fr-FR", codec="A_MS/ACM", channels=2))

    with responses.RequestsMock(assert_all_requests_are_fired=False):
        sheet = _sheet(tmp_path, [f"{name}.mkv"], streams=FakeStreams(tracks), publisher=_c411())

    assert sheet.publication.title == name
    assert "audio_codec_unknown" in sheet.issues
    assert "quality_unknown" not in sheet.issues
    assert "audio_codec_unknown" not in draft_issues(sheet.issues)
    kept = as_draft(sheet)
    assert (kept.title, kept.source, kept.resolution) == (name, "BluRay", "1080p")
