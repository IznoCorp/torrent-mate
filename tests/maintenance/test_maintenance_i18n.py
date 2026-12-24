"""The rescrape and clean maintenance speak French and English through the translation layer.

The English column is today's text, byte for byte (but for the plural forms, which now agree with
their count); the French column is the catalogue's own.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.i18n import Language, use_language
from personalscraper.maintenance import disk_cleaner as dc
from personalscraper.maintenance.rescraper import _rescrape_episode_nfos, _rescrape_item, _resolve_tmdb_id
from personalscraper.naming_patterns import NamingPatterns
from personalscraper.scraper.confidence import MatchResult
from tests._destruction_journal import RecordingJournal
from tests.maintenance.test_disk_cleaner import _make_v15_config, clean_library
from tests.maintenance.test_rescraper import _mock_registry

_LANGUAGES = pytest.mark.parametrize("language", [Language.EN, Language.FR])


def _movie_dir(tmp_path: Path, *, nfo: bool, poster: bool = False) -> Path:
    """A movie folder with its video, and the NFO and the poster when asked.

    Args:
        tmp_path: The test's folder.
        nfo: Whether the folder holds a valid NFO.
        poster: Whether the folder holds a poster.

    Returns:
        The movie folder.
    """
    movie = tmp_path / "Movie (2024)"
    movie.mkdir()
    (movie / "Movie.mkv").write_bytes(b"\x00" * 1000)
    if nfo:
        (movie / "Movie.nfo").write_text('<movie><uniqueid type="tmdb">42</uniqueid></movie>')
    if poster:
        (movie / "Movie-poster.jpg").write_bytes(b"\x00" * 100)
    return movie


def _rescrape(movie: Path, *, tmdb, nfo_gen=None, artwork_dl=None, only=None, dry_run: bool = True):
    """Rescrape ``movie`` once, the provider and the generators being the doubles given.

    Args:
        movie: The movie folder.
        tmdb: The TMDB client double.
        nfo_gen: The NFO generator double.
        artwork_dl: The artwork downloader double.
        only: The action filter.
        dry_run: Whether nothing is written.

    Returns:
        The item's rescrape action.
    """
    match = MatchResult(api_id=42, api_title="Movie", api_year=2024, confidence=0.95, source="tmdb")
    with (
        patch("personalscraper.maintenance.rescraper.match_movie", return_value=match),
        patch("personalscraper.scraper.mediainfo.extract_stream_info", return_value=None),
    ):
        result = _rescrape_item(
            media_dir=movie,
            media_type="movie",
            disk="Disk1",
            category="films",
            title="Movie",
            year=2024,
            registry=_mock_registry(tmdb=tmdb, tvdb=MagicMock()),
            nfo_gen=nfo_gen or MagicMock(),
            artwork_dl=artwork_dl or MagicMock(),
            patterns=NamingPatterns(),
            only=only,
            interactive=False,
            dry_run=dry_run,
        )
    assert result is not None
    return result


@_LANGUAGES
def test_an_api_error_is_worded(tmp_path: Path, language: Language) -> None:
    """The provider failing gives the one error line, in the process's language.

    Args:
        tmp_path: The test's folder.
        language: The language the process speaks.
    """
    tmdb = MagicMock()
    tmdb.get_movie.side_effect = RuntimeError("boom")
    with use_language(language):
        result = _rescrape(_movie_dir(tmp_path, nfo=True), tmdb=tmdb)
    assert result.errors == ["API error: boom" if language is Language.EN else "Erreur d'API : boom"]


@_LANGUAGES
def test_an_nfo_failure_is_worded(tmp_path: Path, language: Language) -> None:
    """A generator raising gives the NFO error line, in the process's language.

    Args:
        tmp_path: The test's folder.
        language: The language the process speaks.
    """
    tmdb = MagicMock()
    tmdb.get_movie.return_value = {"id": 42, "title": "Movie", "release_date": "2024-01-01"}
    nfo_gen = MagicMock()
    nfo_gen.generate_movie_nfo.side_effect = ValueError("bad nfo")
    with use_language(language):
        result = _rescrape(_movie_dir(tmp_path, nfo=False), tmdb=tmdb, nfo_gen=nfo_gen, only="nfo")
    expected = (
        "NFO generation failed: bad nfo" if language is Language.EN else "Échec de la génération du NFO : bad nfo"
    )
    assert result.errors == [expected]


@_LANGUAGES
def test_an_artwork_failure_is_worded(tmp_path: Path, language: Language) -> None:
    """A downloader raising gives the artwork error line, in the process's language.

    Args:
        tmp_path: The test's folder.
        language: The language the process speaks.
    """
    tmdb = MagicMock()
    tmdb.get_movie.return_value = {"id": 42, "title": "Movie", "release_date": "2024-01-01"}
    artwork_dl = MagicMock()
    artwork_dl.download_movie_artwork.side_effect = OSError("disk full")
    with use_language(language):
        result = _rescrape(_movie_dir(tmp_path, nfo=True), tmdb=tmdb, artwork_dl=artwork_dl, dry_run=False)
    expected = (
        "Artwork download failed: disk full"
        if language is Language.EN
        else "Échec du téléchargement des visuels : disk full"
    )
    assert result.errors == [expected]


@_LANGUAGES
def test_an_empty_artwork_download_is_worded(tmp_path: Path, language: Language) -> None:
    """A provider with no artwork for the id gives its own line, in the process's language.

    Args:
        tmp_path: The test's folder.
        language: The language the process speaks.
    """
    tmdb = MagicMock()
    tmdb.get_movie.return_value = {"id": 42, "title": "Movie", "release_date": "2024-01-01"}
    artwork_dl = MagicMock()
    artwork_dl.download_movie_artwork.return_value = []
    with use_language(language):
        result = _rescrape(_movie_dir(tmp_path, nfo=True), tmdb=tmdb, artwork_dl=artwork_dl, dry_run=False)
    expected = (
        "Artwork download produced no files (provider has no artwork for this ID)"
        if language is Language.EN
        else "Aucun visuel téléchargé (le fournisseur n'en a pas pour cet identifiant)"
    )
    assert result.errors == [expected]


@_LANGUAGES
def test_an_episode_rename_failure_is_worded(tmp_path: Path, language: Language) -> None:
    """The episode pass raising gives the rename error line, in the process's language.

    Args:
        tmp_path: The test's folder.
        language: The language the process speaks.
    """
    show = tmp_path / "Show (2024)"
    (show / "Season 01").mkdir(parents=True)
    (show / "Season 01" / "Show.S01E01.mkv").write_bytes(b"\x00" * 1000)
    (show / "tvshow.nfo").write_text("<tvshow><uniqueid type='tvdb'>1</uniqueid></tvshow>")
    (show / "poster.jpg").write_bytes(b"\x00" * 10)
    match = MatchResult(api_id=7, api_title="Show", api_year=2024, confidence=0.95, source="tmdb")
    with (
        use_language(language),
        patch("personalscraper.maintenance.rescraper.match_tvshow", return_value=match),
        patch("personalscraper.maintenance.rescraper._detect_needs", return_value=(False, False, True)),
        patch("personalscraper.maintenance.rescraper._episodes_needing_nfo", return_value=[]),
        patch("personalscraper.maintenance.rescraper._rescrape_episodes", side_effect=RuntimeError("nope")),
        patch(
            "personalscraper.scraper._tvdb_convert.fetch_show_data",
            return_value=({"id": 7, "name": "Show", "first_air_date": "2024-01-01"}, None),
        ),
    ):
        result = _rescrape_item(
            media_dir=show,
            media_type="tvshow",
            disk="Disk1",
            category="series",
            title="Show",
            year=2024,
            registry=_mock_registry(tmdb=MagicMock(), tvdb=MagicMock()),
            nfo_gen=MagicMock(),
            artwork_dl=MagicMock(),
            patterns=NamingPatterns(),
            only="episodes",
            interactive=False,
            dry_run=False,
        )
    assert result is not None
    expected = "Episode rename failed: nope" if language is Language.EN else "Échec du renommage des épisodes : nope"
    assert result.errors == [expected]


@_LANGUAGES
def test_an_episode_nfo_failure_is_worded(tmp_path: Path, language: Language) -> None:
    """One episode's NFO failing names its file in the error line, in the process's language.

    Args:
        tmp_path: The test's folder.
        language: The language the process speaks.
    """
    show = tmp_path / "Show (2024)"
    video = show / "Season 01" / "Show - S01E01.mkv"
    video.parent.mkdir(parents=True)
    video.write_bytes(b"\x00" * 10)
    nfo_gen = MagicMock()
    nfo_gen.generate_episode_nfo.side_effect = ValueError("bad")
    info = {"api_title": "Pilot", "season": 1, "episode": 1}
    errors: list[str] = []
    with (
        use_language(language),
        patch("personalscraper.maintenance.rescraper._fetch_episodes", return_value={1: [info]}),
        patch("personalscraper.scraper.episode_manager.match_episode_files", return_value={video: info}),
        patch("personalscraper.scraper.mediainfo.extract_stream_info", return_value=None),
    ):
        _rescrape_episode_nfos([video], show, {"name": "Show"}, "tmdb", 7, MagicMock(), nfo_gen, False, [], errors)
    nfo = "Season 01/Show - S01E01.nfo"
    expected = (
        f"Episode NFO generation failed for {nfo}: bad"
        if language is Language.EN
        else f"Échec de la génération du NFO d'épisode pour {nfo} : bad"
    )
    assert errors == [expected]


@pytest.mark.parametrize(
    ("language", "answer", "accepted"),
    [
        (Language.EN, "y", True),
        (Language.EN, "n", False),
        (Language.FR, "o", True),
        (Language.FR, "y", True),
        (Language.FR, "n", False),
    ],
)
def test_the_low_confidence_prompt_is_worded_and_takes_the_languages_yes(
    tmp_path: Path, language: Language, answer: str, accepted: bool
) -> None:
    """The interactive question speaks the process's language, and its « yes » is that language's.

    Args:
        tmp_path: The test's folder.
        language: The language the process speaks.
        answer: What the operator types.
        accepted: Whether the match is then taken.
    """
    movie = tmp_path / "Movie (2024)"
    movie.mkdir()
    match = MatchResult(api_id=7, api_title="Movie?", api_year=2024, confidence=0.5, source="tmdb")
    with (
        use_language(language),
        patch("personalscraper.maintenance.rescraper.match_movie", return_value=match),
        patch("builtins.input", return_value=answer) as ask,
    ):
        provider_id, _source, _confidence, _provider = _resolve_tmdb_id(
            movie,
            "movie",
            "Movie",
            2024,
            registry=_mock_registry(tmdb=MagicMock(), tvdb=MagicMock()),
            interactive=True,
        )
    expected = (
        "  Match: 'Movie' → 'Movie?' (confidence=50%). Accept? [y/N] "
        if language is Language.EN
        else "  Correspondance : 'Movie' → 'Movie?' (confiance=50%). Accepter ? [o/N] "
    )
    ask.assert_called_once_with(expected)
    assert (provider_id == "7") is accepted


@_LANGUAGES
def test_a_real_deletion_is_worded(tmp_path: Path, language: Language) -> None:
    """A folder and a file really deleted are reported in the process's language, like their dry-run lines.

    Args:
        tmp_path: The test's folder.
        language: The language the process speaks.
    """
    folder = tmp_path / ".actors"
    folder.mkdir()
    (folder / "a.jpg").write_bytes(b"\x00" * 100)
    junk = tmp_path / "Thumbs.db"
    junk.write_bytes(b"\x00")
    result = dc.CleanResult(dry_run=False)
    with use_language(language):
        dc._delete_dir(
            folder, result, dry_run=False, label=".actors", db_path=tmp_path / "db.sqlite", journal=RecordingJournal()
        )
        dc._delete_file(
            junk, result, dry_run=False, label="junk file", db_path=tmp_path / "db.sqlite", journal=RecordingJournal()
        )
    if language is Language.EN:
        assert result.details == [f"Deleted .actors: {folder} (100 bytes)", f"Deleted junk file: {junk}"]
    else:
        assert result.details == [
            f"Supprimé (dossier .actors) : {folder} (100 o)",
            f"Supprimé (fichier parasite) : {junk}",
        ]


@_LANGUAGES
def test_a_failed_file_deletion_is_worded(tmp_path: Path, language: Language) -> None:
    """A file that cannot be unlinked gives the failure line, in the process's language.

    Args:
        tmp_path: The test's folder.
        language: The language the process speaks.
    """
    missing = tmp_path / "gone.db"
    result = dc.CleanResult(dry_run=False)
    with use_language(language), patch.object(Path, "unlink", side_effect=OSError("locked")):
        dc._delete_file(
            missing,
            result,
            dry_run=False,
            label="junk file",
            db_path=tmp_path / "db.sqlite",
            journal=RecordingJournal(),
        )
    expected = (
        f"Failed to delete junk file: {missing} — locked"
        if language is Language.EN
        else f"Échec de la suppression (fichier parasite) : {missing} — locked"
    )
    assert result.errors == [expected]


@_LANGUAGES
def test_a_refused_deletion_is_worded(tmp_path: Path, language: Language) -> None:
    """The sandbox guard refusing a folder gives the refusal line, in the process's language.

    Args:
        tmp_path: The test's folder.
        language: The language the process speaks.
    """
    folder = tmp_path / ".actors"
    folder.mkdir()
    result = dc.CleanResult(dry_run=False)
    refusal = dc.SandboxGuardError("outside the roots")
    with use_language(language), patch.object(dc, "delete_media_folder", side_effect=refusal):
        dc._delete_dir(
            folder, result, dry_run=False, label=".actors", db_path=tmp_path / "db.sqlite", journal=RecordingJournal()
        )
    expected = (
        f"Refused to delete .actors: {folder} — outside the roots"
        if language is Language.EN
        else f"Suppression refusée (dossier .actors) : {folder} — outside the roots"
    )
    assert result.errors == [expected]


@pytest.mark.parametrize(
    ("found", "english", "french"),
    [
        (
            ["g1.jpg"],
            "1 ghost dirent blocking rmdir: g1.jpg. NTFS NFC/NFD inconsistency; unmount + fsck required.",
            "1 entrée fantôme bloque rmdir : g1.jpg. Incohérence NTFS NFC/NFD ; démonter le volume puis lancer fsck.",
        ),
        (
            ["g1.jpg", "g2.jpg", "g3.jpg", "g4.jpg"],
            "4 ghost dirents blocking rmdir: g1.jpg, g2.jpg, g3.jpg (1 more). "
            "NTFS NFC/NFD inconsistency; unmount + fsck required.",
            "4 entrées fantômes bloquent rmdir : g1.jpg, g2.jpg, g3.jpg (et 1 autre). "
            "Incohérence NTFS NFC/NFD ; démonter le volume puis lancer fsck.",
        ),
    ],
)
@_LANGUAGES
def test_a_partial_deletion_is_worded(
    tmp_path: Path, monkeypatch, language: Language, found: list[str], english: str, french: str
) -> None:
    """The ghost dirents blocking a removal are counted in the right plural, in the process's language.

    Args:
        tmp_path: The test's folder.
        monkeypatch: The pytest fixture.
        language: The language the process speaks.
        found: The ghost dirents the removal meets.
        english: The English sentence after the label and the path.
        french: The French sentence after the label and the path.
    """
    from personalscraper.indexer import deletion

    folder = tmp_path / "ghosted"
    folder.mkdir()

    def rmtree(path, ghosts=None):  # noqa: ARG001 - the signature of the function it replaces
        """Report the ghost dirents the way ``_scandir_rmtree`` does, then fail."""
        ghosts.extend(found)
        raise OSError("ENOTEMPTY")

    monkeypatch.setattr(deletion, "_scandir_rmtree", rmtree)
    result = dc.CleanResult(dry_run=False)
    with use_language(language):
        dc._delete_dir(
            folder, result, dry_run=False, label=".actors", db_path=tmp_path / "db.sqlite", journal=RecordingJournal()
        )
    if language is Language.EN:
        expected = f"Partial delete of .actors: {folder} — " + english
    else:
        expected = f"Suppression partielle (dossier .actors) : {folder} — " + french
    assert result.errors == [expected]


@_LANGUAGES
def test_an_unlistable_folder_is_worded(tmp_path: Path, monkeypatch, language: Language) -> None:
    """A media folder that cannot be listed gives its error line, in the process's language.

    Args:
        tmp_path: The test's folder.
        monkeypatch: The pytest fixture.
        language: The language the process speaks.
    """
    disk_path = tmp_path / "medias"
    movie = disk_path / "films" / "Movie (2024)"
    movie.mkdir(parents=True)
    original_iterdir = Path.iterdir

    def flaky_iterdir(self):
        if self == movie:
            raise OSError("permission denied")
        return original_iterdir(self)

    monkeypatch.setattr(dc.Path, "iterdir", flaky_iterdir)
    config = _make_v15_config(disk_path, "disk1", "films", "movies", tmp_path)
    with use_language(language):
        result = clean_library(config, apply=True, only="actors")
    expected = (
        f"Cannot list directory: {movie} — permission denied"
        if language is Language.EN
        else f"Impossible de lister le dossier : {movie} — permission denied"
    )
    assert result.errors == [expected]
