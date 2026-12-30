"""A library's film or episode is replaced only by a whole copy of it: played on real trees, read back byte by byte.

On 2026-12-30 a bonus disc, a making-of, a trailer and one disc of two each took the place of the film they are of,
their ids being really the film's. The scrape tells them by their name (``tests/scraper/test_only_whole_works.py``);
here nothing of the name is left, as for a folder scraped before, and the length alone keeps the library's copy.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from personalscraper.conf import ids as CID
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.core.video_length import Damage
from personalscraper.dispatch.run import replacing_library_videos
from personalscraper.reports.reason_words import reason_in_words
from personalscraper.reports.reasons import StepReasonCode
from tests._fake_lengths import BROKEN, UNKNOWN, fake_ffprobe, video
from tests._provider_ids import write_id_nfo
from tests.dispatch.test_filing_precedence import _dispatch, _folder, _on_disk, config, disk

__all__ = ["config", "disk"]

_FILM = "1917 (2019)"
_SHOW = "Luther (2010)"
_ONE = "Saison 01/S01E01 - Pilot.mkv"


def _runtime(monkeypatch: pytest.MonkeyPatch, minutes: int) -> None:
    """Give the sheets the dispatch helper writes the film's runtime.

    Args:
        monkeypatch: The patcher.
        minutes: It.
    """

    def write(folder: Path, kind: str) -> None:
        """Write the sheet as the helper does, the runtime added.

        Args:
            folder: The medium's folder.
            kind: Its kind.
        """
        write_id_nfo(folder, kind)
        for sheet in folder.glob("*.nfo"):
            text = sheet.read_text(encoding="utf-8")
            sheet.write_text(text.replace("</movie>", f"<runtime>{minutes}</runtime></movie>"), encoding="utf-8")

    monkeypatch.setattr("tests.dispatch.test_filing_precedence.write_id_nfo", write)


def _tree(folder: Path) -> dict[str, bytes]:
    """Read every file of a folder.

    Args:
        folder: It.

    Returns:
        Their bytes, by path below it.
    """
    return {str(one.relative_to(folder)): one.read_bytes() for one in folder.rglob("*") if one.is_file()}


@pytest.mark.parametrize(
    ("arriving", "minutes"),
    [
        ({"1917.mkv": video(24, "bonus")}, 24),
        ({"1917.avi": video(59, "one disc")}, 59),
        ({"1917 - cd1.avi": video(60, "disc 1"), "1917 - cd2.avi": video(25, "disc 2, cut")}, 85),
        ({"1917.mkv": video(BROKEN, "no video")}, None),
        ({"1917.mkv": video(119, "cut off", stops_at=12)}, None),
        ({"1917.mkv": video(UNKNOWN, "no ffprobe")}, None),
    ],
    ids=["a-bonus", "one-disc-of-two", "one-disc-cut", "no-video", "cut-off", "no-ffprobe"],
)
def test_a_film_is_not_replaced_by_a_shorter_video(
    config: Config,
    disk: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    arriving: dict[str, bytes],
    minutes: int | None,
) -> None:
    """Both stay, whole, and the card gives the library's file and both lengths, or the file nothing could read."""
    _runtime(monkeypatch, 119)
    library = _on_disk(config, disk, CID.MOVIES, _FILM, {"1917.mkv": video(119, "film"), "1917.fr.srt": b"subtitles"})
    before = _tree(library)
    staged = _folder(tmp_path / "staging", _FILM, arriving)

    result = _dispatch(config, staged, CID.MOVIES, None)

    assert _tree(library) == before
    assert {n: d for n, d in _tree(staged).items() if not n.endswith(".nfo")} == arriving
    assert result.action == "skipped"
    reason = result.step_reason
    assert reason is not None
    if minutes is None:
        assert reason.code is StepReasonCode.DISPATCH_LENGTH_UNREAD
        cause = "arrival_unmeasured" if arriving == {"1917.mkv": video(UNKNOWN, "no ffprobe")} else "arrival"
        assert reason.params == {"name": _FILM, "file": "1917.mkv", "cause": cause}
        assert "1917.mkv" in reason_in_words(reason)
    else:
        assert reason.code is StepReasonCode.DISPATCH_SHORTER_KEPT
        assert reason.params == {"name": _FILM, "file": "1917.mkv", "minutes": minutes, "expected": 119}


@pytest.mark.parametrize(
    ("held", "arriving", "runtime", "replaced"),
    [
        (UNKNOWN, 119, 0, False),
        (UNKNOWN, 119, 119, True),
        (UNKNOWN, 24, 119, False),
        (BROKEN, 24, 119, False),
        (BROKEN, 119, 0, True),
    ],
    ids=["nothing-says", "the-runtime-says-whole", "the-runtime-says-short", "broken-but-short", "broken"],
)
def test_a_held_film_nothing_measures(
    config: Config,
    disk: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    held: int,
    arriving: int,
    runtime: int,
    replaced: bool,
) -> None:
    """No ffprobe is our failure, not a fact about the film: it goes only when it is known to be broken, or short."""
    _runtime(monkeypatch, runtime)
    library = _on_disk(config, disk, CID.MOVIES, _FILM, {"1917.mkv": video(held, "held")})
    staged = _folder(tmp_path / "staging", _FILM, {"1917.mkv": video(arriving, "arriving")})

    result = _dispatch(config, staged, CID.MOVIES, None)

    assert (library / "1917.mkv").read_bytes() == (video(arriving, "arriving") if replaced else video(held, "held"))
    assert result.action == ("replaced" if replaced else "skipped")
    if held == UNKNOWN and not runtime:
        assert result.step_reason is not None
        assert result.step_reason.code is StepReasonCode.DISPATCH_LENGTH_UNREAD
        assert result.step_reason.params["cause"] == "held"


def test_a_disc_alone_never_takes_the_place_of_the_film(config: Config, disk: Path, tmp_path: Path) -> None:
    """Named by the scrape as a disc, long as it is: the other disc is not there."""
    held = {"1917 - cd1.avi": video(60, "1"), "1917 - cd2.avi": video(20, "2")}
    library = _on_disk(config, disk, CID.MOVIES, _FILM, held)
    staged = _folder(tmp_path / "staging", _FILM, {"1917 - cd1.avi": video(60, "again")})

    assert _dispatch(config, staged, CID.MOVIES, None).action == "skipped"
    assert {n: d for n, d in _tree(library).items() if n.endswith(".avi")} == held


@pytest.mark.parametrize(
    ("held", "arriving", "runtime"),
    [
        ({"1917.mkv": video(119, "film")}, {"1917.mkv": video(119, "worse quality")}, 119),
        ({"1917.mkv": video(228, "extended")}, {"1917.mkv": video(178, "theatrical")}, 178),
        ({"1917.mkv": video(119, "film")}, {"1917.mkv": video(114, "PAL")}, 119),
        ({"1917.mkv": video(24, "a bonus held")}, {"1917.mkv": video(119, "film")}, 119),
        ({"1917.mkv": video(300, "a wrong length held")}, {"1917.mkv": video(119, "film")}, 119),
        ({"1917.mkv": video(119, "film")}, {"1917 - cd1.avi": video(60, "1"), "1917 - cd2.avi": video(58, "2")}, 119),
    ],
    ids=["last-arrival", "theatrical", "pal", "over-a-bonus", "runtime-says-so", "both-discs"],
)
def test_a_whole_film_replaces_the_one_held(
    config: Config,
    disk: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    held: dict[str, bytes],
    arriving: dict[str, bytes],
    runtime: int,
) -> None:
    """The last arrival is kept, whatever its quality, its cut or its number of files."""
    _runtime(monkeypatch, runtime)
    library = _on_disk(config, disk, CID.MOVIES, _FILM, held)
    staged = _folder(tmp_path / "staging", _FILM, arriving)

    result = _dispatch(config, staged, CID.MOVIES, None)

    assert result.action == "replaced"
    assert {name: data for name, data in _tree(library).items() if not name.endswith(".nfo")} == arriving


def test_an_episode_is_not_replaced_by_a_shorter_video(config: Config, disk: Path, tmp_path: Path) -> None:
    """One part of an episode: the library's stays with its subtitles, and nothing of the show is filed."""
    held = {_ONE: video(52, "episode"), "Saison 01/S01E01 - Pilot.fr.srt": b"subtitles"}
    library = _on_disk(config, disk, CID.TV_SHOWS, _SHOW, held)
    staged = _folder(tmp_path / "staging", _SHOW, {"tvshow.nfo": b"<tvshow/>", _ONE: video(26, "part 1")})

    result = _dispatch(config, staged, CID.TV_SHOWS, None)

    assert {name: data for name, data in _tree(library).items() if name != "tvshow.nfo"} == held
    assert result.action == "skipped"
    assert result.step_reason is not None
    assert result.step_reason.params == {"name": _SHOW, "file": "S01E01 - Pilot.mkv", "minutes": 26, "expected": 52}


_DOUBLE = "Saison 01/S01E01-E02 - Both.mkv"
_TWO = "Saison 01/S01E02 - Next.mkv"


@pytest.mark.parametrize(
    ("held", "arriving"),
    [
        ({_DOUBLE: video(90, "both")}, {_ONE: video(45, "1"), _TWO: video(20, "2, cut")}),
        ({_DOUBLE: video(90, "both")}, {_ONE: video(45, "1"), _TWO: video(45, "2, cut", stops_at=20)}),
        ({_ONE: video(45, "1"), _TWO: video(45, "2")}, {_ONE: video(80, "longer"), _TWO: video(12, "cut")}),
        ({_ONE: video(45, "1")}, {_ONE: video(UNKNOWN, "no ffprobe")}),
        ({_ONE: video(UNKNOWN, "no ffprobe")}, {_ONE: video(8, "short")}),
        ({_ONE: video(52, "whole")}, {"Saison 01/S01E01 - Pilot - pt1.mkv": video(40, "part 1")}),
        (
            {
                "Saison 01/S01E01 - Pilot - pt1.mkv": video(26, "1"),
                "Saison 01/S01E01 - Pilot - pt2.mkv": video(26, "2"),
            },
            {"Saison 01/S01E01 - Pilot - pt1.mkv": video(50, "part 1 again")},
        ),
    ],
    ids=[
        "one-of-two-cut",
        "one-of-two-stops",
        "a-long-one-hides-none",
        "arrival-unknown",
        "held-unknown",
        "a-part-over-the-whole",
        "a-part-over-both",
    ],
)
def test_one_bad_file_holds_the_show(
    config: Config, disk: Path, tmp_path: Path, held: dict[str, bytes], arriving: dict[str, bytes]
) -> None:
    """Each file is judged against what it takes the place of: a whole one beside it says nothing for it."""
    library = _on_disk(config, disk, CID.TV_SHOWS, _SHOW, held)
    staged = _folder(tmp_path / "staging", _SHOW, {"tvshow.nfo": b"<tvshow/>", **arriving})

    result = _dispatch(config, staged, CID.TV_SHOWS, None)

    assert {name: data for name, data in _tree(library).items() if name.startswith("Saison")} == held
    assert result.action == "skipped"


@pytest.mark.parametrize(
    ("held", "arriving"),
    [
        ({_ONE: video(52, "old")}, {_ONE: video(50, "the last to arrive")}),
        ({_ONE: video(52, "old")}, {"Saison 01/S01E01 - Pilote.mkv": video(52, "another title")}),
        (
            {_ONE: video(52, "old")},
            {
                "Saison 01/S01E01 - Pilot - pt1.mkv": video(26, "1"),
                "Saison 01/S01E01 - Pilot - pt2.mkv": video(26, "2"),
            },
        ),
        (
            {"Saison 01/S01E05-E06 - Both.mkv": video(52, "both")},
            {"Saison 01/S01E05 - Five.mkv": video(26, "5"), "Saison 01/S01E06 - Six.mkv": video(26, "6")},
        ),
        ({_DOUBLE: video(90, "both"), _ONE: video(45, "1")}, {"Saison 01/S01E01-E02 - Deux.mkv": video(90, "new")}),
        ({_ONE: video(45, "1"), _TWO: video(45, "2")}, {_ONE: video(44, "1 new"), _TWO: video(80, "2 longer")}),
        (
            {
                "Saison 01/S01E01 - Pilot - pt1.mkv": video(26, "1"),
                "Saison 01/S01E01 - Pilot - pt2.mkv": video(26, "2"),
            },
            {_ONE: video(52, "whole")},
        ),
        ({_ONE: video(70, "1"), _TWO: video(20, "2")}, {_ONE: video(68, "1 new"), _TWO: video(21, "2 new")}),
        (
            {"Saison 01/S01E01 - Part 1.mkv": video(52, "old")},
            {"Saison 01/S01E01 - Part 1.mkv": video(50, "the new one")},
        ),
        ({_ONE: video(BROKEN, "no video")}, {_ONE: video(52, "whole")}),
    ],
    ids=[
        "last-arrival",
        "another-title",
        "both-parts",
        "two-for-a-double",
        "a-double-over-a-double-and-a-single",
        "one-far-longer",
        "over-both-parts",
        "each-its-own",
        "titled-part-1",
        "over-a-broken-one",
    ],
)
def test_a_whole_episode_replaces_the_one_held(
    config: Config, disk: Path, tmp_path: Path, held: dict[str, bytes], arriving: dict[str, bytes]
) -> None:
    """One file or two: what counts is that the episodes are whole."""
    library = _on_disk(config, disk, CID.TV_SHOWS, _SHOW, held)
    staged = _folder(tmp_path / "staging", _SHOW, {"tvshow.nfo": b"<tvshow/>", **arriving})

    result = _dispatch(config, staged, CID.TV_SHOWS, None)

    assert result.action == "merged"
    assert {name: data for name, data in _tree(library).items() if name.startswith("Saison")} == arriving


@pytest.mark.parametrize(
    "both",
    [video(50, "both"), video(90, "both", stops_at=50), video(UNKNOWN, "both")],
    ids=["too-short", "cut-off", "read-once-failed"],
)
def test_a_double_not_known_to_hold_its_singles_is_filed_beside_them(
    config: Config, disk: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, both: bytes
) -> None:
    """It destroys nothing, so it is not refused. A length that fails once is not read again before the removal."""
    asked: list[tuple[Path, tuple[str, ...]]] = []

    def ask(path: Path, *question: str) -> str | None:
        """Fail the first read of the double, when that is the case, and answer a whole one after."""
        first = (path, question) not in asked
        asked.append((path, question))
        return f"{90 * 60}" if both == video(UNKNOWN, "both") and not first else fake_ffprobe(path, *question)

    monkeypatch.setattr("personalscraper.core.video_length._ask", ask)
    held = {_ONE: video(45, "1"), _TWO: video(45, "2")}
    library = _on_disk(config, disk, CID.TV_SHOWS, _SHOW, held)
    staged = _folder(tmp_path / "staging", _SHOW, {"tvshow.nfo": b"<tvshow/>", _DOUBLE: both})

    assert _dispatch(config, staged, CID.TV_SHOWS, None).action == "merged"
    assert {n: d for n, d in _tree(library).items() if n.startswith("Saison")} == {**held, _DOUBLE: both}
    assert len(asked) == len(set(asked))


def test_a_single_leaves_a_held_double_whatever_its_length(config: Config, disk: Path, tmp_path: Path) -> None:
    """A library double holds more than the single that arrives: it is not in question, both are kept as before."""
    held = {"Saison 01/S01E05-E06 - Both.mkv": video(52, "both")}
    library = _on_disk(config, disk, CID.TV_SHOWS, _SHOW, held)
    arriving = {"Saison 01/S01E05 - Five.mkv": video(26, "5")}
    staged = _folder(tmp_path / "staging", _SHOW, {"tvshow.nfo": b"<tvshow/>", **arriving})

    assert _dispatch(config, staged, CID.TV_SHOWS, None).action == "merged"
    assert {n: d for n, d in _tree(library).items() if n.startswith("Saison")} == {**held, **arriving}


def test_the_refusal_says_that_the_copy_held_has_an_empty_part(
    config: Config, disk: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its header still gives the film's length: both are kept, and the words lead to a whole one."""
    _runtime(monkeypatch, 119)
    block = 1024 * 1024
    damaged = video(119, "film") + b"\7" * block + bytes(block) + b"\7" * block
    library = _on_disk(config, disk, CID.MOVIES, _FILM, {"1917.mkv": damaged})
    staged = _folder(tmp_path / "staging", _FILM, {"1917.mkv": video(50, "shorter")})

    reason = _dispatch(config, staged, CID.MOVIES, None).step_reason

    assert reason is not None and reason.code is StepReasonCode.DISPATCH_SHORTER_KEPT
    assert reason.params["held"] == "damaged"
    said = reason_in_words(reason)
    assert "a part of its file is empty" in said and "Look for another version" in said
    assert (library / "1917.mkv").read_bytes() == damaged


def test_a_picture_that_stops_long_before_the_sound_replaces_nothing_and_is_not_said_cut(
    config: Config, disk: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The end of the pictures may be missing: the library's film stays, and the words say what is seen."""
    _runtime(monkeypatch, 119)
    monkeypatch.setattr("personalscraper.core.video_length._ends_early", lambda *_video: Damage.OUTLASTED)
    held = {"1917.mkv": video(119, "film")}
    library = _on_disk(config, disk, CID.MOVIES, _FILM, held)
    staged = _folder(tmp_path / "staging", _FILM, {"1917.mkv": video(119, "its sound goes on")})

    reason = _dispatch(config, staged, CID.MOVIES, None).step_reason

    assert reason is not None and reason.params["cause"] == "arrival_outlasted"
    assert "long before the sound" in reason_in_words(reason)
    assert (library / "1917.mkv").read_bytes() == held["1917.mkv"]


@pytest.mark.parametrize(("held", "filed"), [(119, False), (117, True)])
@pytest.mark.parametrize("show", [False, True])
def test_a_video_whose_sound_goes_on_replaces_no_copy_whose_pictures_go_further(
    config: Config, disk: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, show: bool, held: int, filed: bool
) -> None:
    """Within every bound of a whole file: only the copy held can say that pictures are missing."""
    _runtime(monkeypatch, 119)
    category, name, below = (CID.TV_SHOWS, _SHOW, _ONE) if show else (CID.MOVIES, _FILM, "1917.mkv")
    library = _on_disk(config, disk, category, name, {below: video(held, "held")})
    arriving = video(119, "its sound goes on", stops_at=117)
    staged = _folder(tmp_path / "staging", name, {**({"tvshow.nfo": b"<tvshow/>"} if show else {}), below: arriving})

    result = _dispatch(config, staged, category, None)

    assert (library / below).read_bytes() == (arriving if filed else video(held, "held"))
    if not filed:
        reason = result.step_reason
        assert reason is not None and reason.code is StepReasonCode.DISPATCH_LENGTH_UNREAD
        assert (reason.params["cause"], reason.params["file"]) == ("arrival_outlasted", Path(below).name)


def test_what_a_filing_would_replace_is_told_before_it(config: Config, disk: Path, tmp_path: Path) -> None:
    """The film the library holds, the episode it holds; nothing for a new one, and nothing moves."""
    _on_disk(config, disk, CID.MOVIES, _FILM, {"1917.mkv": video(119, "film")})
    show = _on_disk(config, disk, CID.TV_SHOWS, _SHOW, {_ONE: video(55, "one")})
    before = _tree(disk)
    two = "Saison 01/S01E02 - Two.mkv"
    film = _folder(tmp_path / "staging", _FILM, {"1917.avi": video(BROKEN, "cut")})
    episodes = _folder(tmp_path / "staging", _SHOW, {"Saison 01/S01E01 - Other.mkv": video(BROKEN, "cut"), two: b"2"})
    new = _folder(tmp_path / "staging", "Basalt (2021)", {"Basalt.mkv": video(BROKEN, "cut")})
    for folder, kind in ((film, "movie"), (episodes, "show"), (new, "movie")):
        write_id_nfo(folder, kind)
    assert show.is_dir()

    def told(folder: Path) -> set[str]:
        """What would replace a library video, of a staged folder."""
        said = replacing_library_videos(folder, Settings(), config, event_bus=EventBus())
        return {str(one) for one in said}

    assert (told(film), told(episodes), told(new)) == ({"1917.avi"}, {"Saison 01/S01E01 - Other.mkv"}, set())
    assert _tree(disk) == before
