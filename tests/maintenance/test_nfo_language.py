"""A show's NFO text an old fault wrote in another language is found, rewritten alone, and can be taken back.

Every show and every text here is invented; the provider is a double holding what TVDB would answer.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.api._contracts import ApiError
from personalscraper.api.metadata._tvdb_texts import EpisodeText, ProviderText
from personalscraper.conf.models.config import Config
from personalscraper.core.unread import UnreadReason
from personalscraper.lock import library_folder_lock
from personalscraper.maintenance.nfo_language import (
    NfoLanguage,
    NotRewritten,
    Undone,
    repair_nfo_language,
    undo_nfo_language,
)

_SERIES = {
    None: ProviderText("The Paper Lantern (2019)", "A lamp maker keeps a secret."),
    "eng": ProviderText("The Paper Lantern", "A lamp maker keeps a secret."),
    "fra": ProviderText("La Lanterne de papier", "Un fabricant de lampes garde un secret."),
}
_EPISODES = {
    None: [
        EpisodeText("901", 1, 1, ProviderText("The Wick", "The first lamp is lit.")),
        EpisodeText("902", 1, 2, ProviderText("The Oil", "The oil runs out.")),
        EpisodeText("903", 1, 3, ProviderText("The Glass", "A pane cracks.")),
    ],
    "fra": [
        EpisodeText("901", 1, 1, ProviderText("La Mèche", "La première lampe s'allume.")),
        EpisodeText("902", 1, 2, ProviderText("L'Huile", "L'huile vient à manquer.")),
        # The third has no French text: nothing is to be done about it.
        EpisodeText("903", 1, 3, ProviderText()),
    ],
}

_SHOW_NFO = """<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>
<!-- kept as it is -->
<tvshow>
    <title>The Paper Lantern</title>
    <originaltitle>The Paper Lantern</originaltitle>
    <uniqueid type="tvdb" default="true">501</uniqueid>
    <plot>A lamp maker keeps a secret.</plot>
    <premiered>2019-03-01</premiered>
    <actor><name>Invented Player</name></actor>
</tvshow>
"""


def _episode(number: int, title: str, plot: str, showtitle: str = "The Paper Lantern") -> str:
    """An episode's NFO.

    Args:
        number: Its number.
        title: Its title.
        plot: Its summary.
        showtitle: Its show's title.

    Returns:
        The XML.
    """
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>\n<episodedetails>\n'
        f"    <title>{title}</title>\n    <showtitle>{showtitle}</showtitle>\n"
        f'    <uniqueid type="tvdb" default="true">{900 + number}</uniqueid>\n'
        f"    <season>1</season>\n    <episode>{number}</episode>\n    <plot>{plot}</plot>\n"
        "</episodedetails>\n"
    )


class _Catalogue:
    """What TVDB would answer."""

    def __init__(self, *, silent: bool = False) -> None:
        """Answer, or not at all.

        Args:
            silent: Every call fails.
        """
        self.silent = silent

    def series_text(self, series_id: int, language: str | None) -> ProviderText:
        """The series' texts.

        Args:
            series_id: Its id.
            language: The language.

        Returns:
            Them.

        Raises:
            ApiError: As asked.
        """
        if self.silent:
            raise ApiError(provider="tvdb", http_status=500, message="down")
        return _SERIES.get(language, ProviderText())

    def episode_texts(self, series_id: int, language: str | None) -> list[EpisodeText]:
        """The episodes' texts.

        Args:
            series_id: The series' id.
            language: The language.

        Returns:
            Them.
        """
        return _EPISODES.get(language, [])


def _tree(show: Path) -> dict[str, bytes]:
    """Every file of a folder and its bytes.

    Args:
        show: The folder.

    Returns:
        Them, by relative path.
    """
    return {str(one.relative_to(show)): one.read_bytes() for one in sorted(show.rglob("*")) if one.is_file()}


def _run(config: Config, *, apply: bool, catalogue: _Catalogue | None = None) -> tuple[NfoLanguage, list[Path]]:
    """Run the pass.

    Args:
        config: The configuration.
        apply: Rewrite.
        catalogue: The provider.

    Returns:
        What it found, and the folders told of.
    """
    told: list[Path] = []
    found = repair_nfo_language(config, apply=apply, catalogue=catalogue or _Catalogue(), on_written=told.append)
    return found, told


def _said(found: NfoLanguage) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """The texts rewritten and left, of the one show.

    Args:
        found: The pass's result.

    Returns:
        ``(rewritten, left)`` as ``(file, element)``.
    """
    return (
        [(one.file, one.element) for show in found.shows for one in show.rewritten],
        [(one.file, one.element) for show in found.shows for one in show.left],
    )


def _unread(found: NfoLanguage) -> list[tuple[str, UnreadReason]]:
    """What was not read, the configuration's disks that are not there set aside.

    Args:
        found: The pass's result.

    Returns:
        ``(entry, reason)``.
    """
    return [(one.entry, one.reason) for one in found.unread if one.reason is not UnreadReason.DISK_NOT_MOUNTED]


@pytest.fixture
def show(test_config: Config) -> Path:
    """An invented show: its file and its episodes' in English, one summary a person wrote.

    Args:
        test_config: The configuration.

    Returns:
        Its folder.
    """
    disk = next(one for one in test_config.disks if "tv_shows" in one.categories)
    folder = Path(disk.path) / test_config.category("tv_shows").folder_name / "La Lanterne de papier (2019)"
    season = folder / "Saison 01"
    season.mkdir(parents=True)
    (folder / "tvshow.nfo").write_text(_SHOW_NFO, encoding="utf-8")
    (season / "S01E01.nfo").write_text(_episode(1, "The Wick", "The first lamp is lit."), encoding="utf-8")
    # CRLF, a byte order mark and a person's own summary.
    own = _episode(2, "The Oil", "My own words &amp; nobody else's.").replace("\n", "\r\n")
    (season / "S01E02.nfo").write_bytes(b"\xef\xbb\xbf" + own.encode("utf-8"))
    (season / "S01E03.nfo").write_text(_episode(3, "The Glass", "A pane cracks."), encoding="utf-8")
    (season / "S01E01.mkv").write_bytes(b"video")
    return folder


_REWRITTEN = [
    ("tvshow.nfo", "title"),
    ("tvshow.nfo", "plot"),
    ("Saison 01/S01E01.nfo", "title"),
    ("Saison 01/S01E01.nfo", "showtitle"),
    ("Saison 01/S01E01.nfo", "plot"),
    ("Saison 01/S01E02.nfo", "title"),
    ("Saison 01/S01E02.nfo", "showtitle"),
    ("Saison 01/S01E03.nfo", "showtitle"),
]


def test_the_trial_lists_the_texts_and_writes_nothing(test_config: Config, show: Path) -> None:
    """Each text of the old fault is named, a person's own is listed as left, and no byte changes."""
    before = _tree(show)

    found, told = _run(test_config, apply=False)

    assert _said(found) == (_REWRITTEN, [("Saison 01/S01E02.nfo", "plot")])
    assert (found.looked_at, found.without_id, _unread(found)) == (1, 0, [])
    assert _tree(show) == before
    assert told == []
    assert not (Path(test_config.paths.data_dir) / "nfo_language").exists()


def test_the_act_rewrites_those_texts_alone_and_a_second_run_changes_nothing(test_config: Config, show: Path) -> None:
    """Everything around the rewritten text stays byte for byte; nothing is moved or renamed."""
    before = _tree(show)

    _, told = _run(test_config, apply=True)

    after = _tree(show)
    assert sorted(after) == sorted(before)
    expected = (
        _SHOW_NFO.replace("<title>The Paper Lantern</title>", "<title>La Lanterne de papier</title>")
        .replace("<plot>A lamp maker keeps a secret.</plot>", "<plot>Un fabricant de lampes garde un secret.</plot>")
        .encode("utf-8")
    )
    assert after["tvshow.nfo"] == expected
    assert after["Saison 01/S01E02.nfo"] == before["Saison 01/S01E02.nfo"].replace(
        b"<title>The Oil</title>", b"<title>L'Huile</title>"
    ).replace(b">The Paper Lantern</showtitle>", b">La Lanterne de papier</showtitle>")
    assert b"<plot>La premi\xc3\xa8re lampe s'allume.</plot>" in after["Saison 01/S01E01.nfo"]
    assert b"<title>The Glass</title>" in after["Saison 01/S01E03.nfo"]
    assert told == [show]

    again, told = _run(test_config, apply=True)

    assert _said(again) == ([], [("Saison 01/S01E02.nfo", "plot")])
    assert _tree(show) == after
    assert told == []


def test_the_last_act_is_taken_back_and_a_file_changed_since_stays(test_config: Config, show: Path) -> None:
    """The previous bytes come back; what was edited after the act is left and said."""
    before = _tree(show)
    _run(test_config, apply=True)
    edited = show / "Saison 01" / "S01E01.nfo"
    edited.write_bytes(edited.read_bytes() + b"<!-- edited -->\n")
    after = _tree(show)

    trial = undo_nfo_language(test_config, apply=False, on_written=lambda _folder: None)
    assert _tree(show) == after
    undone = undo_nfo_language(test_config, apply=True, on_written=lambda _folder: None)

    assert [len(undone.restored), len(trial.restored)] == [3, 3]
    assert [(one.file.name, one.why) for one in undone.kept] == [("S01E01.nfo", NotRewritten.CHANGED)]
    assert _tree(show) == {**before, "Saison 01/S01E01.nfo": after["Saison 01/S01E01.nfo"]}
    assert undo_nfo_language(test_config, apply=True, on_written=lambda _folder: None).nothing


def test_a_provider_that_does_not_answer_is_said(test_config: Config, show: Path) -> None:
    """Not read is not « nothing to repair »."""
    before = _tree(show)

    found, _ = _run(test_config, apply=True, catalogue=_Catalogue(silent=True))

    assert found.looked_at == 0
    assert _unread(found) == [(show.name, UnreadReason.CATALOGUE)]
    assert _tree(show) == before


def test_an_nfo_that_cannot_be_read_is_said_and_left(test_config: Config, show: Path) -> None:
    """A broken file hides no other."""
    broken = show / "Saison 01" / "S01E01.nfo"
    broken.write_bytes(b"<episodedetails><title>The Wick</title>")

    found, _ = _run(test_config, apply=True)

    assert _unread(found) == [(f"{show.name}/Saison 01/S01E01.nfo", UnreadReason.NFO)]
    assert broken.read_bytes() == b"<episodedetails><title>The Wick</title>"
    assert b"La Lanterne de papier" in (show / "tvshow.nfo").read_bytes()


def test_a_multi_episode_file_followed_by_an_address_is_rewritten_in_place(test_config: Config, show: Path) -> None:
    """Every root is read, and what follows the last one stays."""
    double = show / "Saison 01" / "S01E01.nfo"
    first = _episode(1, "The Wick", "The first lamp is lit.")
    second = _episode(2, "The Oil", "The oil runs out.").split("\n", 1)[1]
    double.write_text(first + second + "https://example.invalid/?a=1&b=2\n", encoding="utf-8")

    _run(test_config, apply=True)

    text = double.read_text(encoding="utf-8")
    assert "<title>La Mèche</title>" in text and "<title>L'Huile</title>" in text
    assert text.endswith("https://example.invalid/?a=1&b=2\n")


def test_a_show_without_a_tvdb_id_is_counted_and_left(test_config: Config, show: Path) -> None:
    """Another provider's show is never compared with TVDB."""
    (show / "tvshow.nfo").write_text(_SHOW_NFO.replace('type="tvdb"', 'type="tmdb"'), encoding="utf-8")
    before = _tree(show)

    found, _ = _run(test_config, apply=True)

    assert (found.without_id, found.shows) == (1, [])
    assert _tree(show) == before


@pytest.fixture
def held(test_config: Config, show: Path) -> Iterator[None]:
    """Another operation holds the show's folder.

    Args:
        test_config: The configuration.
        show: The folder.

    Yields:
        While it is held.
    """
    with library_folder_lock(show, test_config.paths.data_dir, timeout=0):
        yield


def test_a_folder_another_operation_holds_is_left(test_config: Config, show: Path, held: None) -> None:
    """It is said busy, and nothing is written."""
    before = _tree(show)

    found, told = _run(test_config, apply=True)

    assert [one.kept for one in found.shows] == [NotRewritten.BUSY]
    assert _tree(show) == before
    assert told == []


def _undo(config: Config) -> Undone:
    """Take the last run back for real.

    Args:
        config: The configuration.

    Returns:
        What was done.
    """
    return undo_nfo_language(config, apply=True, on_written=lambda _folder: None)


def _why(undone: Undone) -> list[tuple[str, NotRewritten]]:
    """The files left, and why.

    Args:
        undone: The result.

    Returns:
        ``(name, reason)`` by name.
    """
    return sorted((one.file.name, one.why) for one in undone.kept)


def test_an_unmounted_disk_loses_no_former_bytes(test_config: Config, show: Path) -> None:
    """A disk that is not there changed nothing: every file is said, and the next taking back restores it."""
    before = _tree(show)
    _run(test_config, apply=True)
    disk = show.parent.parent
    away = disk.with_name(f"{disk.name}.away")
    disk.rename(away)

    undone = _undo(test_config)

    assert (undone.restored, {why for _, why in _why(undone)}) == ([], {NotRewritten.UNMOUNTED})
    assert len(undone.kept) == 4
    away.rename(disk)
    assert len(_undo(test_config).restored) == 4
    assert _tree(show) == before


def test_a_file_missing_or_unreadable_keeps_its_former_bytes(test_config: Config, show: Path) -> None:
    """Only a file that is there and was changed by somebody else is given up."""
    before = _tree(show)
    _run(test_config, apply=True)
    missing = show / "tvshow.nfo"
    aside = show / "aside"
    missing.rename(aside)
    unreadable = show / "Saison 01" / "S01E01.nfo"
    unreadable.chmod(0)

    undone = _undo(test_config)

    assert len(undone.restored) == 2
    assert _why(undone) == [("S01E01.nfo", NotRewritten.REFUSED), ("tvshow.nfo", NotRewritten.MISSING)]
    aside.rename(missing)
    unreadable.chmod(0o644)
    assert len(_undo(test_config).restored) == 2
    assert _tree(show) == before


def test_a_torn_last_line_of_the_record_is_read_as_absent(test_config: Config, show: Path) -> None:
    """A run killed while it kept a file's bytes had not written that file."""
    before = _tree(show)
    _run(test_config, apply=True)
    records = Path(test_config.paths.data_dir) / "nfo_language"
    (record,) = records.iterdir()
    with record.open("ab") as handle:
        handle.write(b'{"path": "/tor')
    (records / f"{int(record.stem) + 1}{record.suffix}").write_bytes(b'{"pa')

    assert len(_undo(test_config).restored) == 4
    assert _tree(show) == before


def test_the_record_costs_what_it_holds_and_not_its_square(
    test_config: Config, show: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each file's bytes are written to the record once."""
    written: list[int] = []
    real = os.write

    def counting(fd: int, data: bytes) -> int:
        written.append(real(fd, data))
        return written[-1]

    monkeypatch.setattr(os, "write", counting)
    _run(test_config, apply=True)
    monkeypatch.undo()

    (record,) = (Path(test_config.paths.data_dir) / "nfo_language").iterdir()
    nfos = sum(one.stat().st_size for one in show.rglob("*.nfo"))
    # The folder lock writes a few bytes of its own.
    assert sum(written) <= record.stat().st_size + nfos + 200


def _twice(text: str) -> str:
    """A double-encoded text, as a provider may serve it.

    Args:
        text: The clean text.

    Returns:
        Its UTF-8 bytes read as cp1252.
    """
    return text.encode("utf-8").decode("cp1252")


def test_a_double_encoded_provider_text_is_no_better(test_config: Config, show: Path) -> None:
    """Neither a title nor a summary the provider holds corrupted is written over a clean one."""

    class _Corrupted(_Catalogue):
        def series_text(self, series_id: int, language: str | None) -> ProviderText:
            if language != "fra":
                return super().series_text(series_id, language)
            return ProviderText(_twice("La Lanterne dorée"), _twice("Un fabricant dévoilé."))

        def episode_texts(self, series_id: int, language: str | None) -> list[EpisodeText]:
            if language != "fra":
                return super().episode_texts(series_id, language)
            return [EpisodeText("901", 1, 1, ProviderText(_twice("La Mèche"), _twice("Allumée.")))]

    before = _tree(show)

    found, _ = _run(test_config, apply=True, catalogue=_Corrupted())

    assert _said(found) == ([], [])
    assert _tree(show) == before
