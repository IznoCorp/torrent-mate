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
from personalscraper.dispatch import _tv
from personalscraper.reports.reasons import StepReasonCode
from tests._fake_lengths import say_lengths, video
from tests._provider_ids import write_id_nfo
from tests.dispatch.test_filing_precedence import _dispatch, _folder, _on_disk, config, disk

__all__ = ["config", "disk"]

_FILM = "1917 (2019)"
_SHOW = "Luther (2010)"
_ONE = "Saison 01/S01E01 - Pilot.mkv"


@pytest.fixture(autouse=True)
def _lengths(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fake videos say their length.

    Args:
        monkeypatch: The patcher.
    """
    say_lengths(monkeypatch)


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
    "arriving",
    [
        {"1917.mkv": video(24, "bonus")},
        {"1917.avi": video(59, "one disc")},
        {"1917.mkv": video(0, "unreadable")},
    ],
    ids=["a-bonus", "one-disc-of-two", "a-length-nobody-reads"],
)
def test_a_film_is_not_replaced_by_a_shorter_video(
    config: Config, disk: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, arriving: dict[str, bytes]
) -> None:
    """Both stay, whole, and the card gives the library's file and both lengths."""
    _runtime(monkeypatch, 119)
    library = _on_disk(config, disk, CID.MOVIES, _FILM, {"1917.mkv": video(119, "film"), "1917.fr.srt": b"subtitles"})
    before = _tree(library)
    staged = _folder(tmp_path / "staging", _FILM, arriving)

    result = _dispatch(config, staged, CID.MOVIES, None)

    assert _tree(library) == before
    assert {n: d for n, d in _tree(staged).items() if not n.endswith(".nfo")} == arriving
    assert result.action == "skipped"
    assert result.step_reason is not None and result.step_reason.code is StepReasonCode.DISPATCH_SHORTER_KEPT
    assert (result.step_reason.params["file"], result.step_reason.params["expected"]) == ("1917.mkv", 119)


@pytest.mark.parametrize(
    ("held", "arriving", "runtime"),
    [
        ({"1917.mkv": video(119, "film")}, {"1917.mkv": video(119, "worse quality")}, 119),
        ({"1917.mkv": video(228, "extended")}, {"1917.mkv": video(178, "theatrical")}, 178),
        ({"1917.mkv": video(119, "film")}, {"1917.mkv": video(114, "PAL")}, 119),
        ({"1917.mkv": video(24, "a bonus held")}, {"1917.mkv": video(119, "film")}, 119),
        ({"1917.mkv": video(0, "unreadable")}, {"1917.mkv": video(119, "film")}, 0),
        ({"1917.mkv": video(300, "a wrong length held")}, {"1917.mkv": video(119, "film")}, 119),
        ({"1917.mkv": video(119, "film")}, {"1917 - cd1.avi": video(60, "1"), "1917 - cd2.avi": video(58, "2")}, 119),
    ],
    ids=["last-arrival", "theatrical", "pal", "over-a-bonus", "held-unreadable", "runtime-says-so", "both-discs"],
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
            {"Saison 01/S01E05 - Five.mkv": video(26, "5"), "Saison 01/S01E06 - Six.mkv": video(26, "6")},
            {"Saison 01/S01E05-E06 - Both.mkv": video(52, "both")},
        ),
        (
            {"Saison 01/S01E05-E06 - Both.mkv": video(52, "both")},
            {"Saison 01/S01E05 - Five.mkv": video(26, "5"), "Saison 01/S01E06 - Six.mkv": video(26, "6")},
        ),
    ],
    ids=["last-arrival", "another-title", "both-parts", "a-double-for-two", "two-for-a-double"],
)
def test_a_whole_episode_replaces_the_one_held(
    config: Config, disk: Path, tmp_path: Path, held: dict[str, bytes], arriving: dict[str, bytes]
) -> None:
    """A double is as long as the two it replaces, and takes the place of BOTH: the second stayed beside it."""
    library = _on_disk(config, disk, CID.TV_SHOWS, _SHOW, held)
    staged = _folder(tmp_path / "staging", _SHOW, {"tvshow.nfo": b"<tvshow/>", **arriving})

    result = _dispatch(config, staged, CID.TV_SHOWS, None)

    assert result.action == "merged"
    assert {name: data for name, data in _tree(library).items() if name.startswith("Saison")} == arriving


def test_a_single_leaves_a_held_double_whatever_its_length(config: Config, disk: Path, tmp_path: Path) -> None:
    """A library double holds more than the single that arrives: it is not in question, both are kept as before."""
    held = {"Saison 01/S01E05-E06 - Both.mkv": video(52, "both")}
    library = _on_disk(config, disk, CID.TV_SHOWS, _SHOW, held)
    arriving = {"Saison 01/S01E05 - Five.mkv": video(26, "5")}
    staged = _folder(tmp_path / "staging", _SHOW, {"tvshow.nfo": b"<tvshow/>", **arriving})

    assert _dispatch(config, staged, CID.TV_SHOWS, None).action == "merged"
    assert {n: d for n, d in _tree(library).items() if n.startswith("Saison")} == {**held, **arriving}


def test_the_purge_takes_both_episodes_a_double_replaces(tmp_path: Path) -> None:
    """The library's second episode went nowhere: it stayed beside the double, held twice."""
    source = _folder(tmp_path / "staging", _SHOW, {"Saison 01/S01E05-E06 - Both.mkv": b"both"})
    library = _folder(
        tmp_path / "disk", _SHOW, {f"Saison 01/S01E0{n} - {n}.mkv": str(n).encode() for n in (4, 5, 6, 7)}
    )

    _tv.purge_episode_conflicts(source, library, library / ".backup")

    assert sorted(one.name for one in (library / "Saison 01").iterdir()) == ["S01E04 - 4.mkv", "S01E07 - 7.mkv"]
