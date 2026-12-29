"""Every subtitle a release brings ends beside its video under the name Plex reads, or is kept and said.

The layouts are those of real releases, written to a temporary folder: ``Subs/2_English.srt``, a folder per episode
under ``Subs/``, a ``Subs/`` in each episode's own folder, a language as a folder, an index with its images.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.conf.models.config import Config
from personalscraper.core.event_bus import EventBus
from personalscraper.core.filing_port import NoFiledRecords
from personalscraper.core.media_types import SUBTITLE_EXTENSIONS
from personalscraper.naming_patterns import NamingPatterns
from personalscraper.reports.reasons import StepReasonCode
from personalscraper.scraper._film_subtitles import name_film_subtitles
from personalscraper.scraper._loose_subtitles import attach_episode_subtitles, attach_film_subtitles
from personalscraper.scraper._shared import ScrapeResult
from personalscraper.scraper._subtitle_text import languages_said
from personalscraper.scraper.confidence import MatchResult
from personalscraper.scraper.episode_manager import rename_episodes
from personalscraper.scraper.orchestrator import Scraper
from tests._destruction_journal import RecordingJournal

_ENGLISH = "I told you that we were not going to do this, and you said it was fine with them. What are they here for?"
# french-ok: the text of an invented subtitle, whose language is what is read
_FRENCH = "Je ne sais pas ce que vous voulez, mais il est dans la maison avec nous. Qu'est-ce que tu fais pour elle ?"
_SPANISH = "No sé lo que quieres, pero él está en la casa con nosotros. ¿Por qué no me lo has dicho y qué es eso?"
_DUTCH = "Ik weet niet wat je wilt, maar hij is in het huis met ons. Waarom heb je dat niet gezegd en wat is er?"


def _srt(text: str) -> bytes:
    """An invented subtitle of three lines.

    Args:
        text: What it says.

    Returns:
        The file's content.
    """
    one = "{n}\n00:00:0{n},000 --> 00:00:0{n},900\n<i>{text}</i>\n\n"
    return "".join(one.format(n=number, text=text) for number in (1, 2, 3)).encode()


def _write(root: Path, files: dict[str, bytes]) -> None:
    """Write a release.

    Args:
        root: Where.
        files: What each file holds, by its path.
    """
    for name, content in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(content)


def _subtitles(root: Path) -> dict[str, bytes]:
    """Every subtitle under a folder.

    Args:
        root: The folder.

    Returns:
        What each holds, by its path.
    """
    return {
        str(one.relative_to(root)): one.read_bytes()
        for one in root.rglob("*")
        if one.is_file() and one.suffix.lstrip(".").lower() in SUBTITLE_EXTENSIONS
    }


def _said(result: ScrapeResult) -> dict[StepReasonCode, Any]:
    """The reasons of a scrape.

    Args:
        result: The scrape's result.

    Returns:
        The files each names, by its code.
    """
    return {one.code: one.params.get("files") for one in result.reasons}


def _film(root: Path, files: dict[str, bytes], *, former: str = "Copper.Meridian.1950.1080p.x264-SBH") -> ScrapeResult:
    """Attach the subtitles of a film whose video is named already.

    Args:
        root: Its folder, made here.
        files: Its subtitles, by path.
        former: The name its video was found under.

    Returns:
        The result.
    """
    _write(root, {"Copper Meridian.mkv": b"video", **files})
    result = ScrapeResult(media_path=root, media_type="movie")
    attach_film_subtitles(
        root,
        root / "Copper Meridian.mkv",
        result,
        former=root / f"{former}.mkv",
        titles=("Copper Meridian",),
        years=(1950,),
        dry_run=False,
    )
    return result


@pytest.mark.parametrize(
    ("found", "named"),
    [
        ("Subs/2_English.srt", "Copper Meridian.en.srt"),
        ("Subs/English.srt", "Copper Meridian.en.srt"),
        ("Subtitles/fre.srt", "Copper Meridian.fre.srt"),
        ("subs/VFF.ass", "Copper Meridian.fr.ass"),
        ("Subs/French (Forced).srt", "Copper Meridian.fr.forced.srt"),
        ("Subs/Français forcés.srt", "Copper Meridian.fr.forced.srt"),  # french-ok: a release's own file name
        ("Subs/SDH.eng.HI.srt", "Copper Meridian.sdh.hi.eng.srt"),
        ("Subs/4_English_SDH_Track.srt", "Copper Meridian.Track.sdh.en.srt"),
        ("Subs/Latin American.spa.srt", "Copper Meridian.Latin.American.spa.srt"),
        ("Subs/pt-BR.srt", "Copper Meridian.pt-BR.srt"),
        ("Subs/French/Copper.Meridian.1950.1080p.x264-SBH.srt", "Copper Meridian.fr.srt"),
        ("Subs/Forced/eng.srt", "Copper Meridian.eng.forced.srt"),
        ("Subs/Copper.Meridian.1950.1080p.x264-SBH/3_French.srt", "Copper Meridian.fr.srt"),
        ("Copper.Meridian.1950.1080p.x264-SBH/Subs/eng.srt", "Copper Meridian.eng.srt"),
        ("French/subtitle.sup", "Copper Meridian.subtitle.fr.sup"),
    ],
)
def test_a_films_subtitle_ends_beside_its_video(tmp_path: Path, found: str, named: str) -> None:
    """A subtitle of a folder of the release is named as Plex reads it, and its emptied folder goes."""
    result = _film(tmp_path, {found: b"\x00images"})
    assert _subtitles(tmp_path) == {named: b"\x00images"}
    assert result.reasons == []
    assert [one.name for one in tmp_path.iterdir() if one.is_dir()] == []


def test_a_word_kept_in_a_films_subtitle_is_no_trouble_afterwards(tmp_path: Path) -> None:
    """« Film.Latin.American.spa.srt », named here, is read again by the next scrape: nothing to do nor to say."""
    _film(tmp_path, {"Subs/Latin American.spa.srt": b"lines"})
    video = tmp_path / "Copper Meridian.mkv"
    again = ScrapeResult(media_path=tmp_path, media_type="movie")
    known: dict[str, Any] = {"former": video, "titles": ("Copper Meridian",), "years": (1950,), "dry_run": False}
    assert name_film_subtitles(tmp_path, video, again, **known) is False
    assert attach_film_subtitles(tmp_path, video, again, **known) is False
    assert again.reasons == []


def test_two_of_one_language_are_both_kept(tmp_path: Path) -> None:
    """The second is numbered, one filed beside the video already is never written over."""
    _film(
        tmp_path,
        {
            "Copper Meridian.en.srt": b"beside",
            "Subs/2_English.srt": b"two",
            "Subs/3_English.srt": b"three",
            "Subs/10_English.srt": b"ten",
        },
    )
    assert _subtitles(tmp_path) == {
        "Copper Meridian.en.srt": b"beside",
        "Copper Meridian.2.en.srt": b"two",
        "Copper Meridian.3.en.srt": b"three",
        "Copper Meridian.4.en.srt": b"ten",
    }


def test_an_index_and_its_images_go_together(tmp_path: Path) -> None:
    """An index says its language, and one that holds several is no unknown."""
    result = _film(
        tmp_path,
        {
            "Subs/one.idx": b"# VobSub index file, v7\nid: fr, index: 0\ntimestamp: 00:00:01:000, filepos: 0\n",
            "Subs/one.sub": b"\x00images",
            "Subs/several.idx": b"id: fr, index: 0\ntimestamp: 00:00:01:000\nid: en, index: 1\n",
            "Subs/several.sub": b"\x00others",
        },
    )
    assert sorted(_subtitles(tmp_path)) == [
        "Copper Meridian.one.fr.idx",
        "Copper Meridian.one.fr.sub",
        "Copper Meridian.several.idx",
        "Copper Meridian.several.sub",
    ]
    assert result.reasons == []


def test_a_name_that_says_nothing_is_read_inside(tmp_path: Path) -> None:
    """The text tells the language; where it does not, the subtitle is attached without one and said."""
    result = _film(
        tmp_path,
        {
            "Subs/Copper.Meridian.1950.1080p.x264-SBH.srt": _srt(_FRENCH),
            "Subs/1.srt": _srt(_ENGLISH),
            "Subs/2.sup": b"\x00\x01PG",
        },
    )
    assert sorted(_subtitles(tmp_path)) == [
        "Copper Meridian.en.srt",
        "Copper Meridian.fr.srt",
        "Copper Meridian.sup",
    ]
    assert _said(result) == {StepReasonCode.SCRAPE_SUBTITLE_LANGUAGE_UNKNOWN: ["Copper Meridian.sup"]}


@pytest.mark.parametrize(
    "found",
    [
        "Subs/Copper.Meridian.1950.EXTENDED.1080p.x264-SBH.eng.srt",
        "Subs/Extended/eng.srt",
        "Subs/Another.Film.1997.1080p.eng.srt",
        "Notes/eng.srt",
    ],
)
def test_a_subtitle_of_something_else_is_kept_and_said(tmp_path: Path, found: str) -> None:
    """Another cut's lines come at the wrong moment: it stays where it was, and the scrape says so."""
    result = _film(tmp_path, {found: b"lines"})
    assert _subtitles(tmp_path) == {found: b"lines"}
    assert _said(result) == {StepReasonCode.SCRAPE_SUBTITLE_LEFT: [found]}


def test_the_plain_cuts_subtitle_is_not_the_extended_films(tmp_path: Path) -> None:
    """A release's name without the cut the video bears is another version's; a bare language is this release's."""
    files = {"Subs/Copper.Meridian.1950.1080p.x264-SBH.eng.srt": b"plain", "Subs/French.srt": b"lines"}
    result = _film(tmp_path, files, former="Copper.Meridian.1950.EXTENDED.1080p.x264-SBH")
    assert _said(result) == {StepReasonCode.SCRAPE_SUBTITLE_LEFT: ["Subs/Copper.Meridian.1950.1080p.x264-SBH.eng.srt"]}
    assert _subtitles(tmp_path)["Copper Meridian.fr.srt"] == b"lines"


def test_a_folder_that_cannot_be_read_is_said(tmp_path: Path) -> None:
    """What it holds is unknown: it is never « no subtitle »."""
    (tmp_path / "Subs").mkdir()
    (tmp_path / "Subs").chmod(0)
    try:
        result = _film(tmp_path, {})
    finally:
        (tmp_path / "Subs").chmod(0o755)
    assert _said(result) == {StepReasonCode.SCRAPE_SUBTITLE_LEFT: ["Subs"]}


def test_a_film_named_already_has_its_silent_subtitle_read(tmp_path: Path) -> None:
    """« Film.srt », beside « Film.mkv », gets the language its text is in."""
    _write(tmp_path, {"Copper Meridian.mkv": b"video", "Copper Meridian.srt": _srt(_FRENCH)})
    video = tmp_path / "Copper Meridian.mkv"
    result = ScrapeResult(media_path=tmp_path, media_type="movie")
    known: dict[str, Any] = {"former": video, "titles": ("Copper Meridian",), "years": (1950,), "dry_run": False}
    assert name_film_subtitles(tmp_path, video, result, **known) is True
    assert list(_subtitles(tmp_path)) == ["Copper Meridian.fr.srt"]
    assert result.reasons == []


def test_nothing_is_guessed_between_two_videos(tmp_path: Path) -> None:
    """Of two films in one folder, whose a subtitle is cannot be told."""
    result = _film(tmp_path, {"Other Film.mkv": b"video", "Subs/eng.srt": b"lines"})
    assert _subtitles(tmp_path) == {"Subs/eng.srt": b"lines"}
    assert _said(result) == {StepReasonCode.SCRAPE_SUBTITLE_LEFT: ["Subs/eng.srt"]}


def test_what_belongs_to_an_extra_is_not_the_films(tmp_path: Path) -> None:
    """A subtitle of a featurette or of a sample stays with it, and is no trouble to say."""
    files = {"Featurettes/Making.mkv": b"v", "Featurettes/Making.en.srt": b"m", "Sample/eng.srt": b"s"}
    result = _film(tmp_path, files)
    assert sorted(_subtitles(tmp_path)) == ["Featurettes/Making.en.srt", "Sample/eng.srt"]
    assert result.reasons == []


def test_a_link_is_never_moved(tmp_path: Path) -> None:
    """A link moved would point nowhere: it is kept where it is, and said."""
    (tmp_path / "Subs").mkdir()
    (tmp_path / "elsewhere.txt").write_bytes(b"x")
    (tmp_path / "Subs" / "eng.srt").symlink_to("../elsewhere.txt")
    result = _film(tmp_path, {})
    assert (tmp_path / "Subs" / "eng.srt").is_symlink()
    assert _said(result) == {StepReasonCode.SCRAPE_SUBTITLE_LEFT: ["Subs/eng.srt"]}


def test_a_rename_refused_is_said_and_keeps_the_subtitle(tmp_path: Path) -> None:
    """The disk refuses: the subtitle is where it was, and the reason names it."""
    with patch.object(Path, "rename", side_effect=PermissionError("held")):
        result = _film(tmp_path, {"Subs/eng.srt": b"lines"})
    assert _subtitles(tmp_path) == {"Subs/eng.srt": b"lines"}
    assert [one.code for one in result.reasons] == [StepReasonCode.SCRAPE_VIDEO_RENAME_FAILED]


def _show(root: Path, videos: dict[str, tuple[int, int, str]], subtitles: dict[str, bytes]) -> ScrapeResult:
    """Place a show's episodes as the scrape does, then attach their subtitles.

    Args:
        root: The show's folder.
        videos: The season, the number and the title of each video found, by its path.
        subtitles: The subtitles, by path.

    Returns:
        The result.
    """
    _write(root, {**dict.fromkeys(videos, b"video"), **subtitles})
    matched = {
        root / path: {"season": season, "episode": number, "api_title": title}
        for path, (season, number, title) in videos.items()
    }
    rename_episodes(matched, root, NamingPatterns())
    result = ScrapeResult(media_path=root, media_type="tvshow")
    attach_episode_subtitles(root, result, found=list(matched))
    return result


_PACK = "Ashen.Harbour.S01E0{n}.1080p.WEB.x264-SBH"


@pytest.mark.parametrize(
    ("video", "found", "named"),
    [
        (_PACK, "Subs/{rel}/2_English.srt", "en.srt"),
        (_PACK, "Season 1/Subs/{rel}/3_French.srt", "fr.srt"),
        (_PACK, "Subs/{rel}.fre.srt", "fre.srt"),
        (_PACK, "Subs/French/{rel}.srt", "fr.srt"),
        (_PACK, "Subs/Ashen Harbour 1x0{n} French (Forced).srt", "fr.forced.srt"),
        (_PACK, "Subs/E0{n}.eng.srt", "eng.srt"),
        ("{rel}/{rel}", "{rel}/Subs/SDH.eng.HI.srt", "sdh.hi.eng.srt"),
        ("{rel}/{rel}", "{rel}/ashen.harbour.s01e0{n}.eng.ass", "eng.ass"),
        (_PACK, "{rel}.English.srt", "en.srt"),
        (_PACK, "{rel}.fr.sup", "fr.sup"),
        (_PACK, "Ashen.Harbour.S01E0{n}.VOSTFR.srt", "fr.srt"),
    ],
)
def test_an_episodes_subtitle_ends_beside_its_video(tmp_path: Path, video: str, found: str, named: str) -> None:
    """In a season pack, each subtitle goes to its own episode, under the name Plex reads."""

    def path(form: str, number: int) -> str:
        return form.format(rel=_PACK.format(n=number), n=number)

    result = _show(
        tmp_path,
        {f"{path(video, n)}.mkv": (1, n, f"Part {n}") for n in (1, 2)},
        {path(found, n): b"\x00%d" % n for n in (1, 2)},
    )
    assert _subtitles(tmp_path) == {f"Saison 01/S01E0{n} - Part {n}.{named}": b"\x00%d" % n for n in (1, 2)}
    assert result.reasons == []


def test_a_show_of_one_episode_needs_no_number(tmp_path: Path) -> None:
    """« Subs/2_English.srt » beside a single episode is that episode's."""
    _show(tmp_path, {f"{_PACK.format(n=1)}.mkv": (1, 1, "Part 1")}, {"Subs/2_English.srt": b"lines"})
    assert _subtitles(tmp_path) == {"Saison 01/S01E01 - Part 1.en.srt": b"lines"}


def test_a_subtitle_of_no_known_episode_is_kept_and_said(tmp_path: Path) -> None:
    """With several episodes and no number, or the number of an absent one, whose it is cannot be told."""
    files = {"Subs/2_English.srt": b"one", "Subs/Ashen.Harbour.S01E07.eng.srt": b"seven"}
    result = _show(tmp_path, {f"{_PACK.format(n=n)}.mkv": (1, n, f"Part {n}") for n in (1, 2)}, files)
    assert _subtitles(tmp_path) == files
    assert _said(result) == {StepReasonCode.SCRAPE_SUBTITLE_LEFT: sorted(files)}


def test_a_subtitle_without_a_number_is_not_the_placed_episodes_when_another_waits(tmp_path: Path) -> None:
    """Of the episode placed and of the one that is not, whose « 2_English.srt » is cannot be told."""
    _write(tmp_path, {"Ashen.Harbour.S01E09.1080p-SBH.mkv": b"video"})
    result = _show(tmp_path, {f"{_PACK.format(n=1)}.mkv": (1, 1, "Part 1")}, {"Subs/2_English.srt": b"lines"})
    assert _said(result) == {StepReasonCode.SCRAPE_SUBTITLE_LEFT: ["Subs/2_English.srt"]}


def test_episode_a_hundred_is_not_episode_ten(tmp_path: Path) -> None:
    """« S01E100.en.srt » begins by « S01E10 », and stays."""
    files = {"Saison 01/S01E100.en.srt": b"lines"}
    _write(tmp_path, {"Saison 01/S01E10.mkv": b"video", **files})
    result = ScrapeResult(media_path=tmp_path, media_type="tvshow")
    attach_episode_subtitles(tmp_path, result, found=[])
    assert _subtitles(tmp_path) == files
    assert _said(result) == {StepReasonCode.SCRAPE_SUBTITLE_LEFT: list(files)}


def test_an_episode_left_as_named_keeps_its_subtitles(tmp_path: Path) -> None:
    """What came with a video the scrape did not place waits with it; the one Plex cannot attach is said."""
    release = "Ashen.Harbour.S01E09.1080p-SBH"
    files = {f"{release}/Subs/eng.srt": b"nine", f"{release}/{release}.fr.srt": b"nine too"}
    _write(tmp_path, {f"{release}/{release}.mkv": b"video"})
    result = _show(tmp_path, {f"{_PACK.format(n=1)}.mkv": (1, 1, "Part 1")}, files)
    assert _subtitles(tmp_path) == files
    assert _said(result) == {StepReasonCode.SCRAPE_SUBTITLE_LEFT: [f"{release}/Subs/eng.srt"]}


def test_an_episode_s_subtitle_is_read_inside_and_a_second_is_kept(tmp_path: Path) -> None:
    """Without a language in its name the text tells it; the words shared with the video's name tell none."""
    release = "Ashen.Harbour.S01E01.The.Italian.1080p"
    result = _show(
        tmp_path,
        {f"{release}.mkv": (1, 1, "The Italian")},
        {
            f"{release}.srt": _srt(_FRENCH),
            "Subs/Ashen.Harbour.S01E01.The.Italian.srt": _srt(_ENGLISH),
            "Subs/2_French.srt": b"second",
        },
    )
    assert sorted(_subtitles(tmp_path)) == [
        "Saison 01/S01E01 - The Italian.2.fr.srt",
        "Saison 01/S01E01 - The Italian.en.srt",
        "Saison 01/S01E01 - The Italian.fr.srt",
    ]
    assert result.reasons == []


def test_episode_ten_never_gives_its_subtitle_to_episode_one(tmp_path: Path) -> None:
    """« Show.1x10.srt » begins by the name of « Show.1x1.mkv », and is not its subtitle."""
    _show(
        tmp_path,
        {"Show.1x1.mkv": (1, 1, "One"), "Show.1x10.mkv": (1, 10, "Ten")},
        {"Show.1x1.en.srt": b"one", "Show.1x10.en.srt": b"ten"},
    )
    assert _subtitles(tmp_path) == {
        "Saison 01/S01E01 - One.en.srt": b"one",
        "Saison 01/S01E10 - Ten.en.srt": b"ten",
    }


def test_attaching_twice_changes_nothing(tmp_path: Path) -> None:
    """A second scrape finds every subtitle named, and says again only what is still unknown."""
    _show(
        tmp_path,
        {f"{_PACK.format(n=1)}.mkv": (1, 1, "Part 1")},
        {
            "Subs/2_English.srt": b"a",
            "Subs/3_English.srt": b"b",
            "Subs/Latin American.spa.srt": b"c",
            "Subs/x.sup": b"",
        },
    )
    before = _subtitles(tmp_path)
    again = ScrapeResult(media_path=tmp_path, media_type="tvshow")
    assert attach_episode_subtitles(tmp_path, again, found=[]) is False
    assert _subtitles(tmp_path) == before
    assert list(_said(again)) == [StepReasonCode.SCRAPE_SUBTITLE_LANGUAGE_UNKNOWN]


@pytest.mark.parametrize(
    ("content", "languages"),
    [
        (_srt(_ENGLISH), ("en",)),
        (_srt(_FRENCH), ("fr",)),
        (_srt(_FRENCH).decode().encode("cp1252"), ("fr",)),
        (b"\xff\xfe" + _srt(_SPANISH).decode().encode("utf-16-le"), ("es",)),
        (_srt(_DUTCH), ("nl",)),
        ("これは何ですか。私はそれを知りません。あなたはどこへ行くのですか。".encode() * 3, ("ja",)),
        (b"[Script Info]\nDialogue: 0,0:00:01.00,0:00:02.00,D,,0,0,0,," + _ENGLISH.encode() * 3, ("en",)),
        (_srt("Yes. No. Stop!"), ()),
        # french-ok: Danish, which two languages write alike, then invented words among which three are English
        (_srt("Jeg er ikke her, og det er på en til i den for vi har du et med som skal"), ()),
        (_srt("Zorb quell vantu the mirrel oskav pellin dronta wixel. Farn obbet luzka trennim yolp hask."), ()),
        (b"", ()),
    ],
)
def test_the_language_of_a_text(tmp_path: Path, content: bytes, languages: tuple[str, ...]) -> None:
    """Whatever its encoding, a text tells its language, and too short a one tells none."""
    (tmp_path / "one.srt").write_bytes(content)
    assert languages_said([tmp_path / "one.srt"]) == languages


@pytest.mark.parametrize("done", [False, True])
def test_the_scrape_attaches_a_films_folder_of_subtitles(mock_registry: Any, test_config: Config, done: bool) -> None:
    """The scrape itself does it, on a film it names and on one scraped already."""
    folder = test_config.paths.staging_dir / "001-MOVIES" / "Copper Meridian (1950)"
    video = "Copper Meridian.mkv" if done else "Copper.Meridian.1950.1080p.x264-SBH.mkv"
    _write(folder, {video: b"video", "Subs/2_English.srt": b"lines"})
    scraper = _scraper(mock_registry, test_config)
    film = {
        "id": 900001,
        "title": "Copper Meridian",
        "original_title": "Copper Meridian",
        "overview": "Plot.",
        "genres": [],
        "release_date": "1950-08-25",
        "credits": {"cast": [], "crew": []},
        "images": {"posters": [], "backdrops": []},
        "external_ids": {},
        "release_dates": {"results": []},
    }
    with (
        patch.object(scraper._registry.get("tmdb"), "get_movie", return_value=film),
        patch("personalscraper.scraper.scraper.extract_stream_info", return_value=None),
        patch("personalscraper.scraper.movie_service._is_nfo_complete", return_value=done),
        patch.object(scraper._artwork, "download_movie_artwork", return_value=[]),
        patch.object(scraper, "_check_missing_movie_artwork", return_value=[]),
        patch.object(scraper, "_classify_item", return_value="movies"),
        patch.object(scraper._nfo, "write_nfo"),
    ):
        if done:
            result = scraper.scrape_movie(folder)
        else:
            result = scraper.scrape_movie_forced(folder, 900001)
    assert result.error is None
    assert _subtitles(folder) == {"Copper Meridian.en.srt": b"lines"}


def test_a_show_scraped_already_has_a_new_release_s_subtitles_attached(mock_registry: Any, test_config: Config) -> None:
    """The repair of a staged show attaches them too, and a library show is never touched."""
    scraper = _scraper(mock_registry, test_config)
    files = {"Saison 01/S01E01 - One.mkv": b"video", "Subs/Show.S01E01.x264/2_English.srt": b"lines"}
    staged = test_config.paths.staging_dir / "002-TVSHOWS" / "Show (2020)"
    filed = test_config.paths.staging_dir.parent / "library" / "Show (2020)"
    for show in (staged, filed):
        _write(show, files)
        scraper._repair_tvshow_dir(show, ScrapeResult(media_path=show, media_type="tvshow"))
    assert _subtitles(staged) == {"Saison 01/S01E01 - One.en.srt": b"lines"}
    assert _subtitles(filed) == {"Subs/Show.S01E01.x264/2_English.srt": b"lines"}


@pytest.mark.parametrize("sheet", [True, False], ids=["complete", "to write again"])
def test_an_automatic_scrape_of_a_show_placed_already(mock_registry: Any, test_config: Config, sheet: bool) -> None:
    """Whether its sheet is whole or written again, with no video to place, what a release brought is attached."""
    show = test_config.paths.staging_dir / "002-TVSHOWS" / "Show (2020)"
    _write(show, {"Saison 01/S01E01 - One.mkv": b"video", "Subs/Show.S01E01.eng.srt": b"lines"})
    scraper = _scraper(mock_registry, test_config)
    data = {"id": 7, "name": "Show", "first_air_date": "2020-01-01", "genres": [], "seasons": [], "external_ids": {}}
    match = MatchResult(api_id=7, api_title="Show", api_year=2020, confidence=1.0, source="tmdb")
    with (
        patch("personalscraper.scraper.tv_service._is_nfo_complete", return_value=sheet),
        patch.object(scraper, "_verify_existing_scrape", return_value=(True, "")),
        patch.object(scraper, "_check_missing_tvshow_artwork", return_value=[]),
        patch.object(scraper, "_lookup_series", return_value=(match, data, 7, "Show")),
        patch.object(scraper, "_classify_item", return_value="tv_shows"),
        patch.object(scraper, "_apply_external_ids"),
        patch.object(scraper._artwork, "download_tvshow_artwork", return_value=[]),
    ):
        result = scraper.scrape_tvshow(show)
    assert result.error is None
    assert _subtitles(show) == {"Saison 01/S01E01 - One.eng.srt": b"lines"}


def _scraper(registry: Any, config: Config) -> Scraper:
    """A scraper over the tests' configuration.

    Args:
        registry: The providers.
        config: The configuration.

    Returns:
        It.
    """
    with patch("personalscraper.api.metadata.tmdb.TMDBClient"):
        return Scraper(
            MagicMock(tmdb_api_key="fake-key", tvdb_api_key="fake-key"),
            NamingPatterns(),
            event_bus=EventBus(),
            registry=registry,
            journal=RecordingJournal(),
            config=config,
            dry_run=False,
            filings=NoFiledRecords(),
        )
