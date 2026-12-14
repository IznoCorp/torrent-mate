"""The verify checks word their messages, and ``library-validate --list-checks`` its descriptions, in both languages.

The English column is what the checks said before they went through the catalogue (the verify golden
files and the other check tests pin the same bytes); the French column is the translation.
"""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from collections.abc import Callable
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import personalscraper.verify.checks  # noqa: F401 — trigger plugin registration
from personalscraper.i18n import Language, use_language
from personalscraper.naming_patterns import PATTERNS, NamingPatterns
from personalscraper.verify.checker import MediaChecker
from personalscraper.verify.checks import (
    artwork,
    category,
    dedup,
    naming,
    nfo,
    ntfs,
    provider_ids,
    streams,
    structure,
)
from personalscraper.verify.checks.base import CheckContext, CheckName, CheckResult, CheckStage, IndexContext
from personalscraper.verify.checks.catalog import list_checks
from personalscraper.verify.verifier import Verifier
from tests._media_files import write_placeholder_media
from tests.commands._e2e_helpers import run_cli
from tests.fixtures.settings_stub import make_typed_settings_stub

_PATCH_LOAD_CONFIG = "personalscraper.conf.loader.load_config"
_LANGUAGES = pytest.mark.parametrize("language", [Language.EN, Language.FR])
_MOVIE = "Fight Club (1999)"
_SHOW = "Fallout (2024)"


def _ctx(media_dir: Path, media_type: str, config: object | None = None) -> CheckContext:
    """A DISPATCH check context over ``media_dir``.

    Args:
        media_dir: The medium's folder.
        media_type: ``"movie"`` or ``"tvshow"``.
        config: The configuration the check reads; a mock when the check does not read it.

    Returns:
        The context.
    """
    return CheckContext(
        media_dir=media_dir,
        media_type=media_type,
        stage=CheckStage.DISPATCH,
        config=config or MagicMock(),
        patterns=NamingPatterns(),
    )


def _movie(tmp_path: Path) -> Path:
    """An empty movie folder."""
    folder = tmp_path / _MOVIE
    folder.mkdir()
    return folder


def _show(tmp_path: Path) -> Path:
    """An empty TV show folder."""
    folder = tmp_path / _SHOW
    folder.mkdir()
    return folder


def _nfo(
    path: Path, root_tag: str, *, title: bool = True, year: bool = False, ids: dict[str, str] | None = None
) -> None:
    """Write an NFO file.

    Args:
        path: Where to write it.
        root_tag: The root element (``movie``, ``tvshow``, ``episodedetails``).
        title: Whether it carries a ``<title>``.
        year: Whether it carries a ``<year>``.
        ids: The ``<uniqueid type=...>`` rows; the first is the default one.
    """
    root = ET.Element(root_tag)
    if title:
        ET.SubElement(root, "title").text = "Some Title"
    if year:
        ET.SubElement(root, "year").text = "1999"
    for index, (kind, value) in enumerate((ids or {}).items()):
        uid = ET.SubElement(root, "uniqueid", {"type": kind})
        if index == 0:
            uid.set("default", "true")
        uid.text = value
    ET.ElementTree(root).write(path, encoding="unicode")


def _only(results: list[CheckResult]) -> str:
    """The message of the one failing result of a check run."""
    failing = [r for r in results if not r.passed]
    assert len(failing) == 1, results
    return failing[0].message


def _index_row(**fields: str) -> dict[str, str]:
    """A DB row as the from-index checks read it."""
    return dict(fields)


def _index_ctx(media_type: str = "movie") -> IndexContext:
    """An index context for ``media_type``."""
    return IndexContext(row={}, media_type=media_type, category="movies")


# Each case builds a failing situation in ``tmp_path`` and returns the message the check gave for it.
Case = Callable[[Path, object], str]


def _nfo_present_movie(tmp_path: Path, config: object) -> str:
    return _only(nfo.NfoPresent().run(_ctx(_movie(tmp_path), "movie")))


def _nfo_present_tvshow(tmp_path: Path, config: object) -> str:
    return _only(nfo.NfoPresent().run(_ctx(_show(tmp_path), "tvshow")))


def _nfo_present_index(tmp_path: Path, config: object) -> str:
    results = nfo.NfoPresent().from_index(_index_row(nfo_status="missing"), _index_ctx())
    return _only(results or [])


def _nfo_valid_movie(tmp_path: Path, config: object) -> str:
    folder = _movie(tmp_path)
    _nfo(folder / "Fight Club.nfo", "movie", title=True, year=False)
    return _only(nfo.NfoValid().run(_ctx(folder, "movie")))


def _nfo_valid_tvshow(tmp_path: Path, config: object) -> str:
    folder = _show(tmp_path)
    _nfo(folder / "tvshow.nfo", "tvshow", title=False)
    return _only(nfo.NfoValid().run(_ctx(folder, "tvshow")))


def _nfo_valid_index(tmp_path: Path, config: object) -> str:
    results = nfo.NfoValid().from_index(_index_row(nfo_status="invalid"), _index_ctx())
    return _only(results or [])


def _nfo_ids_movie(tmp_path: Path, config: object) -> str:
    folder = _movie(tmp_path)
    _nfo(folder / "Fight Club.nfo", "movie", year=True, ids={"tmdb": "550"})
    return _only(nfo.NfoIds().run(_ctx(folder, "movie")))


def _nfo_ids_tvshow(tmp_path: Path, config: object) -> str:
    folder = _show(tmp_path)
    _nfo(folder / "tvshow.nfo", "tvshow")
    return _only(nfo.NfoIds().run(_ctx(folder, "tvshow")))


def _show_with_episode_nfo(tmp_path: Path, episode_ids: dict[str, str]) -> Path:
    """A TV show whose ``tvshow.nfo`` is TVDB-canonical and holds one episode NFO carrying ``episode_ids``."""
    folder = _show(tmp_path)
    _nfo(folder / "tvshow.nfo", "tvshow", ids={"tvdb": "1", "tmdb": "2"})
    season = folder / "Saison 01"
    season.mkdir()
    _nfo(season / "S01E01.nfo", "episodedetails", ids=episode_ids)
    return folder


def _episode_nfo_none(tmp_path: Path, config: object) -> str:
    return _only(provider_ids.EpisodeNfo().run(_ctx(_show(tmp_path), "tvshow")))


def _episode_canonical(tmp_path: Path, config: object) -> str:
    folder = _show_with_episode_nfo(tmp_path, {"tmdb": "7"})
    return _only(provider_ids.EpisodeCanonicalUniqueidPresent().run(_ctx(folder, "tvshow")))


def _episode_secondary(tmp_path: Path, config: object) -> str:
    folder = _show_with_episode_nfo(tmp_path, {"tvdb": "7"})
    return _only(provider_ids.EpisodeXrefSecondaryIdPresent().run(_ctx(folder, "tvshow")))


def _episode_imdb(tmp_path: Path, config: object) -> str:
    folder = _show_with_episode_nfo(tmp_path, {"tvdb": "7"})
    return _only(provider_ids.EpisodeXrefImdbIdPresent().run(_ctx(folder, "tvshow")))


def _streamdetails(tmp_path: Path, config: object) -> str:
    folder = _movie(tmp_path)
    _nfo(folder / "Fight Club.nfo", "movie", year=True, ids={"tmdb": "550"})
    return _only(streams.Streamdetails().run(_ctx(folder, "movie")))


def _poster_movie(tmp_path: Path, config: object) -> str:
    return _only(artwork.PosterPresent().run(_ctx(_movie(tmp_path), "movie")))


def _poster_tvshow(tmp_path: Path, config: object) -> str:
    return _only(artwork.PosterPresent().run(_ctx(_show(tmp_path), "tvshow")))


def _poster_index(tmp_path: Path, config: object) -> str:
    results = artwork.PosterPresent().from_index(_index_row(artwork_json=json.dumps({})), _index_ctx())
    return _only(results or [])


def _landscape_movie(tmp_path: Path, config: object) -> str:
    return _only(artwork.ArtworkLandscape().run(_ctx(_movie(tmp_path), "movie")))


def _landscape_tvshow(tmp_path: Path, config: object) -> str:
    return _only(artwork.ArtworkLandscape().run(_ctx(_show(tmp_path), "tvshow")))


def _landscape_index(tmp_path: Path, config: object) -> str:
    results = artwork.ArtworkLandscape().from_index(_index_row(artwork_json=json.dumps({})), _index_ctx())
    return _only(results or [])


def _season_poster(tmp_path: Path, config: object) -> str:
    folder = _show(tmp_path)
    (folder / "Saison 01").mkdir()
    return _only(artwork.SeasonPosters().run(_ctx(folder, "tvshow")))


def _duplicate_videos(tmp_path: Path, config: object) -> str:
    folder = _movie(tmp_path)
    write_placeholder_media(folder / "a.mkv", 1024)
    write_placeholder_media(folder / "b.mkv", 1024)
    return _only(dedup.NoDuplicateVideos().run(_ctx(folder, "movie")))


def _dir_naming_movie(tmp_path: Path, config: object) -> str:
    folder = tmp_path / "Fight Club"
    folder.mkdir()
    return _only(naming.DirNaming().run(_ctx(folder, "movie")))


def _dir_naming_tvshow(tmp_path: Path, config: object) -> str:
    folder = tmp_path / "Fallout"
    folder.mkdir()
    return _only(naming.DirNaming().run(_ctx(folder, "tvshow")))


def _category(tmp_path: Path, config: object) -> str:
    folder = _movie(tmp_path)
    _nfo(folder / "Fight Club.nfo", "movie", year=True)
    with patch.object(category, "classify_from_nfo", return_value=(None, "no rule")):
        return _only(category.Category().run(_ctx(folder, "movie", config)))


def _ntfs(tmp_path: Path, config: object) -> str:
    folder = _movie(tmp_path)
    for name in ("a?.mkv", "b?.mkv"):
        write_placeholder_media(folder / name, 1024)
    return _only(ntfs.NtfsSafeNames().run(_ctx(folder, "movie")))


def _ntfs_more(tmp_path: Path, config: object) -> str:
    folder = _movie(tmp_path)
    for name in ("a?.mkv", "b?.mkv", "c?.mkv", "d?.mkv", "e?.mkv"):
        write_placeholder_media(folder / name, 1024)
    return _only(ntfs.NtfsSafeNames().run(_ctx(folder, "movie")))


def _video_present_movie(tmp_path: Path, config: object) -> str:
    return _only(structure.VideoPresent().run(_ctx(_movie(tmp_path), "movie")))


def _video_present_tvshow(tmp_path: Path, config: object) -> str:
    return _only(structure.VideoPresent().run(_ctx(_show(tmp_path), "tvshow")))


def _not_sample(tmp_path: Path, config: object) -> str:
    folder = _movie(tmp_path)
    write_placeholder_media(folder / "Fight Club.mkv", 5 * 1024 * 1024)
    return _only(structure.NotSample().run(_ctx(folder, "movie")))


def _empty_dirs(tmp_path: Path, config: object) -> str:
    folder = _movie(tmp_path)
    (folder / "Extras").mkdir()
    return _only(structure.NoEmptyDirs().run(_ctx(folder, "movie")))


def _season_structure(tmp_path: Path, config: object) -> str:
    folder = _show(tmp_path)
    (folder / "Saison 01").mkdir()
    return _only(structure.SeasonStructure().run(_ctx(folder, "tvshow")))


def _episode_renamed(tmp_path: Path, config: object) -> str:
    folder = _show(tmp_path)
    season = folder / "Saison 01"
    season.mkdir()
    write_placeholder_media(season / "random.mkv", 1024)
    return _only(structure.EpisodeRenamed().run(_ctx(folder, "tvshow")))


def _movie_video_renamed(tmp_path: Path, config: object) -> str:
    folder = _movie(tmp_path)
    write_placeholder_media(folder / "release.mkv", 200 * 1024 * 1024)
    return _only(structure.MovieVideoRenamed().run(_ctx(folder, "movie")))


def _root_videos(tmp_path: Path, config: object) -> str:
    folder = _show(tmp_path)
    _nfo(folder / "tvshow.nfo", "tvshow")
    write_placeholder_media(folder / "a.mkv", 1024)
    return _only(structure.RootVideoFiles().run(_ctx(folder, "tvshow")))


def _root_videos_more(tmp_path: Path, config: object) -> str:
    folder = _show(tmp_path)
    _nfo(folder / "tvshow.nfo", "tvshow")
    for name in ("a.mkv", "b.mkv", "c.mkv", "d.mkv"):
        write_placeholder_media(folder / name, 1024)
    return _only(structure.RootVideoFiles().run(_ctx(folder, "tvshow")))


def _archives(tmp_path: Path, config: object) -> str:
    folder = _movie(tmp_path)
    write_placeholder_media(folder / "a.rar", 1024)
    return _only(structure.NoArchiveFiles().run(_ctx(folder, "movie")))


def _archives_more(tmp_path: Path, config: object) -> str:
    folder = _movie(tmp_path)
    for name in ("a.rar", "b.rar", "c.rar", "d.rar"):
        write_placeholder_media(folder / name, 1024)
    return _only(structure.NoArchiveFiles().run(_ctx(folder, "movie")))


def _legacy_checker(tmp_path: Path, config: object) -> MediaChecker:
    """The legacy checker whose private checks hold the same sentences as the plugins."""
    return MediaChecker(NamingPatterns(), config)  # type: ignore[arg-type]


def _legacy_duplicates(tmp_path: Path, config: object) -> str:
    folder = _movie(tmp_path)
    write_placeholder_media(folder / "a.mkv", 1024)
    write_placeholder_media(folder / "b.mkv", 1024)
    return _only([_legacy_checker(tmp_path, config)._check_no_duplicate_videos(folder)])


def _legacy_ntfs(tmp_path: Path, config: object) -> str:
    folder = _movie(tmp_path)
    write_placeholder_media(folder / "a?.mkv", 1024)
    return _only([_legacy_checker(tmp_path, config)._check_ntfs_safe_names(folder)])


def _legacy_ntfs_more(tmp_path: Path, config: object) -> str:
    folder = _movie(tmp_path)
    files = [write_placeholder_media(folder / f"{letter}?.mkv", 1024) for letter in "abcde"]
    # ``rglob`` lists in the filesystem's order, which differs between machines: pin it.
    with patch.object(Path, "rglob", return_value=files):
        return _only([_legacy_checker(tmp_path, config)._check_ntfs_safe_names(folder)])


def _legacy_canonical(tmp_path: Path, config: object) -> str:
    folder = _show_with_episode_nfo(tmp_path, {"tmdb": "7"})
    return _only([_legacy_checker(tmp_path, config)._check_episode_canonical_uniqueid_present(folder, "tvdb")])


def _legacy_secondary(tmp_path: Path, config: object) -> str:
    folder = _show_with_episode_nfo(tmp_path, {"tvdb": "7"})
    return _only([_legacy_checker(tmp_path, config)._check_episode_xref_secondary_id_present(folder, "tvdb")])


def _legacy_imdb(tmp_path: Path, config: object) -> str:
    folder = _show_with_episode_nfo(tmp_path, {"tvdb": "7"})
    return _only([_legacy_checker(tmp_path, config)._check_episode_xref_imdb_id_present(folder)])


_BACKFILL = "personalscraper indexer backfill-ids"

_CASES: dict[str, tuple[Case, str, str]] = {
    "nfo_present.not_found_movie": (
        _nfo_present_movie,
        "NFO not found: Fight Club.nfo",
        "NFO introuvable : Fight Club.nfo",
    ),
    "nfo_present.not_found_tvshow": (_nfo_present_tvshow, "tvshow.nfo not found", "tvshow.nfo introuvable"),
    "nfo_present.missing_from_index": (
        _nfo_present_index,
        "NFO missing (from index)",
        "NFO manquant (d'après l'index)",
    ),
    "nfo_valid.movie_incomplete": (
        _nfo_valid_movie,
        "NFO missing <title> or <year>",
        "NFO sans <title> ou sans <year>",
    ),
    "nfo_valid.tvshow_invalid": (
        _nfo_valid_tvshow,
        "tvshow.nfo invalid or missing <title>",
        "tvshow.nfo invalide ou sans <title>",
    ),
    "nfo_valid.invalid_from_index": (
        _nfo_valid_index,
        "NFO invalid (from index)",
        "NFO invalide (d'après l'index)",
    ),
    "nfo_ids.movie_missing": (
        _nfo_ids_movie,
        "Missing IDs: tmdb=True, imdb=False",
        "Identifiants manquants : tmdb=True, imdb=False",
    ),
    "nfo_ids.tvshow_missing": (_nfo_ids_tvshow, "No TVDB or TMDB uniqueid", "Aucun uniqueid TVDB ni TMDB"),
    "episode_nfo.none_found": (
        _episode_nfo_none,
        "No episode NFO files found",
        "Aucun fichier NFO d'épisode trouvé",
    ),
    "episode_canonical_uniqueid_present.missing": (
        _episode_canonical,
        'Missing <uniqueid type="tvdb"> on: S01E01.nfo',
        '<uniqueid type="tvdb"> manquant sur : S01E01.nfo',
    ),
    "episode_xref_secondary_id_present.missing": (
        _episode_secondary,
        f"Missing xref <uniqueid type=\"tmdb\"> on: S01E01.nfo; consider '{_BACKFILL}'",
        f"<uniqueid type=\"tmdb\"> de référence croisée manquant sur : S01E01.nfo ; envisagez '{_BACKFILL}'",
    ),
    "episode_xref_imdb_id_present.missing": (
        _episode_imdb,
        "Missing IMDb uniqueid on: S01E01.nfo",
        "uniqueid IMDb manquant sur : S01E01.nfo",
    ),
    "streamdetails.missing": (_streamdetails, "No <streamdetails> in NFO", "Aucun <streamdetails> dans le NFO"),
    "poster_present.not_found_movie": (
        _poster_movie,
        "Poster not found: Fight Club-poster.jpg",
        "Affiche introuvable : Fight Club-poster.jpg",
    ),
    "poster_present.not_found_tvshow": (_poster_tvshow, "poster.jpg not found", "poster.jpg introuvable"),
    "poster_present.missing_from_index": (
        _poster_index,
        "Poster missing (from index)",
        "Affiche manquante (d'après l'index)",
    ),
    "artwork_landscape.not_found_movie": (
        _landscape_movie,
        "Landscape not found: Fight Club-landscape.jpg",
        "Visuel horizontal introuvable : Fight Club-landscape.jpg",
    ),
    "artwork_landscape.not_found_tvshow": (_landscape_tvshow, "landscape.jpg not found", "landscape.jpg introuvable"),
    "artwork_landscape.missing_from_index": (
        _landscape_index,
        "Landscape missing (from index)",
        "Visuel horizontal manquant (d'après l'index)",
    ),
    "season_posters.missing": (_season_poster, "Missing season01-poster.jpg", "season01-poster.jpg manquant"),
    "no_duplicate_videos.several": (
        _duplicate_videos,
        "Multiple video files at root: ['a.mkv', 'b.mkv']",
        "Plusieurs fichiers vidéo à la racine : ['a.mkv', 'b.mkv']",
    ),
    "dir_naming.movie_mismatch": (
        _dir_naming_movie,
        "Directory name 'Fight Club' doesn't match 'Title (Year)' format",
        "Le nom de dossier 'Fight Club' ne respecte pas le format 'Title (Year)'",
    ),
    "dir_naming.tvshow_mismatch": (
        _dir_naming_tvshow,
        "'Fallout' doesn't match 'Title (Year)'",
        "'Fallout' ne respecte pas le format 'Title (Year)'",
    ),
    "category.undetermined": (
        _category,
        "Cannot determine category from genres",
        "Impossible de déterminer la catégorie à partir des genres",
    ),
    "ntfs_safe_names.found": (
        _ntfs,
        "NTFS-illegal filenames: a?.mkv, b?.mkv",
        "Noms de fichiers interdits sur NTFS : a?.mkv, b?.mkv",
    ),
    "ntfs_safe_names.found_more": (
        _ntfs_more,
        "NTFS-illegal filenames: a?.mkv, b?.mkv, c?.mkv (+2 more)",
        "Noms de fichiers interdits sur NTFS : a?.mkv, b?.mkv, c?.mkv (+2 de plus)",
    ),
    "video_present.none_movie": (_video_present_movie, "No video file found", "Aucun fichier vidéo trouvé"),
    "video_present.none_tvshow": (
        _video_present_tvshow,
        "No video files found",
        "Aucun fichier vidéo trouvé dans la série",
    ),
    "not_sample.possible_sample": (
        _not_sample,
        "Largest video is 5 MB (possible sample)",
        "La plus grosse vidéo fait 5 Mo (échantillon possible)",
    ),
    "no_empty_dirs.found": (_empty_dirs, "Empty subdirs: Extras", "Sous-dossiers vides : Extras"),
    "season_structure.none": (
        _season_structure,
        "No Saison XX/ with properly named episodes",
        "Aucun dossier Saison XX/ avec des épisodes correctement nommés",
    ),
    "episode_renamed.found": (_episode_renamed, "Unrenamed episodes: random.mkv", "Épisodes non renommés : random.mkv"),
    "movie_video_renamed.not_renamed": (
        _movie_video_renamed,
        "Movie video not renamed to canonical 'Fight Club' stem",
        "La vidéo du film n'est pas renommée selon le nom canonique 'Fight Club'",
    ),
    "root_video_files.found": (
        _root_videos,
        "Unprocessed video files at root: a.mkv",
        "Fichiers vidéo non traités à la racine : a.mkv",
    ),
    "root_video_files.found_more": (
        _root_videos_more,
        "Unprocessed video files at root: a.mkv, b.mkv, c.mkv (+1 more)",
        "Fichiers vidéo non traités à la racine : a.mkv, b.mkv, c.mkv (+1 de plus)",
    ),
    "no_archive_files.found": (
        _archives,
        "Un-extracted archives present: a.rar",
        "Archives non extraites présentes : a.rar",
    ),
    "no_archive_files.found_more": (
        _archives_more,
        "Un-extracted archives present: a.rar, b.rar, c.rar (+1 more)",
        "Archives non extraites présentes : a.rar, b.rar, c.rar (+1 de plus)",
    ),
}

# The legacy ``MediaChecker`` private checks say the same sentences as the plugins: same keys, same bytes.
_LEGACY_CASES: dict[str, tuple[Case, str, str]] = {
    "legacy no_duplicate_videos": (
        _legacy_duplicates,
        "Multiple video files at root: ['a.mkv', 'b.mkv']",
        "Plusieurs fichiers vidéo à la racine : ['a.mkv', 'b.mkv']",
    ),
    "legacy ntfs_safe_names": (
        _legacy_ntfs,
        "NTFS-illegal filenames: a?.mkv",
        "Noms de fichiers interdits sur NTFS : a?.mkv",
    ),
    "legacy ntfs_safe_names more": (
        _legacy_ntfs_more,
        "NTFS-illegal filenames: a?.mkv, b?.mkv, c?.mkv (+2 more)",
        "Noms de fichiers interdits sur NTFS : a?.mkv, b?.mkv, c?.mkv (+2 de plus)",
    ),
    "legacy episode_canonical_uniqueid_present": (
        _legacy_canonical,
        'Missing <uniqueid type="tvdb"> on: S01E01.nfo',
        '<uniqueid type="tvdb"> manquant sur : S01E01.nfo',
    ),
    "legacy episode_xref_secondary_id_present": (
        _legacy_secondary,
        f"Missing xref <uniqueid type=\"tmdb\"> on: S01E01.nfo; consider '{_BACKFILL}'",
        f"<uniqueid type=\"tmdb\"> de référence croisée manquant sur : S01E01.nfo ; envisagez '{_BACKFILL}'",
    ),
    "legacy episode_xref_imdb_id_present": (
        _legacy_imdb,
        "Missing IMDb uniqueid on: S01E01.nfo",
        "uniqueid IMDb manquant sur : S01E01.nfo",
    ),
}


@_LANGUAGES
@pytest.mark.parametrize("case_id", [*_CASES, *_LEGACY_CASES])
def test_a_check_words_its_message_in_the_language(case_id, language, tmp_path, test_config) -> None:
    """Each failing check says its message in the language the process speaks.

    Args:
        case_id: The check and its outcome.
        language: The language the process speaks.
        tmp_path: The test's folder.
        test_config: The shared test configuration.
    """
    build, english, french = {**_CASES, **_LEGACY_CASES}[case_id]
    with use_language(language):
        message = build(tmp_path, test_config)
    assert message == (english if language is Language.EN else french)


def test_every_outcome_key_of_the_catalogue_is_driven_by_a_case() -> None:
    """The table above covers every message key of ``cli_verify``: a new outcome comes with its test."""
    from importlib import resources

    catalogue = json.loads(resources.files("personalscraper.i18n").joinpath("en", "cli_verify.json").read_text("utf-8"))
    keys = {
        f"{check}.{outcome}" for check, outcomes in catalogue.items() if check != "description" for outcome in outcomes
    }
    assert keys == set(_CASES)


# ── library-validate --list-checks ──


def _row(output: str, name: str) -> str:
    """The ``--list-checks`` row of check ``name``."""
    return next(line for line in output.splitlines() if line.strip().startswith(name + " "))


@_LANGUAGES
def test_list_checks_words_each_description_in_the_language(language, test_config, monkeypatch) -> None:
    """``library-validate --list-checks`` prints each description in the process's language.

    Args:
        language: The language the process speaks.
        test_config: The shared test configuration.
        monkeypatch: Pytest's patcher.
    """
    monkeypatch.setenv("COLUMNS", "300")  # a description must stay on its row
    with use_language(language), patch(_PATCH_LOAD_CONFIG, return_value=test_config):
        result = run_cli(["library-validate", "--list-checks"])

    assert result.exit_code == 0, result.output
    expected = {
        Language.EN: "NFO file must be present",
        Language.FR: "Le fichier NFO doit être présent",
    }[language]
    assert _row(result.output, "nfo_present").endswith(expected)
    streamdetails = {
        Language.EN: "NFO should contain a <streamdetails> block",
        Language.FR: "Le NFO devrait contenir un bloc <streamdetails>",
    }[language]
    assert _row(result.output, "streamdetails").endswith(streamdetails)


@_LANGUAGES
def test_list_checks_keeps_the_columns_in_both_languages(language, test_config, monkeypatch) -> None:
    """Only the description changes language: name, group, severity and the flags stay as they are.

    Args:
        language: The language the process speaks.
        test_config: The shared test configuration.
        monkeypatch: Pytest's patcher.
    """
    monkeypatch.setenv("COLUMNS", "300")  # a description must stay on its row
    with use_language(language), patch(_PATCH_LOAD_CONFIG, return_value=test_config):
        result = run_cli(["library-validate", "--list-checks"])

    row = _row(result.output, "no_empty_dirs")
    assert "[structure]" in row
    assert "error" in row


def test_every_dispatch_check_has_a_name_in_the_code_set() -> None:
    """``CheckName`` is the closed set the descriptions are looked up by: it equals the DISPATCH roster."""
    roster = {spec.name for spec in list_checks() if spec.stage == CheckStage.DISPATCH}
    assert {member.value for member in CheckName} == roster


def test_the_registry_description_stays_english_for_the_web_surface() -> None:
    """The web enumeration serves ``CheckSpec.description`` as the developer's English line, whatever the language."""
    with use_language(Language.FR):
        spec = next(s for s in list_checks() if s.stage == CheckStage.DISPATCH and s.name == "nfo_present")
    assert spec.description == "NFO file must be present"


@_LANGUAGES
def test_the_verify_step_carries_the_message_in_the_language_and_the_code_unchanged(
    language, tmp_path, test_config
) -> None:
    """A blocked item's error is worded in the process's language; its machine code does not move.

    Args:
        language: The language the process speaks.
        tmp_path: The test's folder.
        test_config: The shared test configuration.
    """
    movie = tmp_path / "Fight Club"  # no NFO, no video, no poster, and a name that is not « Title (Year) »
    movie.mkdir()
    with use_language(language):
        result = Verifier(make_typed_settings_stub(), PATTERNS, test_config, dry_run=True, fix=False).verify_movie(
            movie
        )

    assert result.status == "blocked"
    assert "dir_naming" in result.error_codes and "video_present" in result.error_codes
    video = result.errors[result.error_codes.index("video_present")]
    assert video == ("No video file found" if language is Language.EN else "Aucun fichier vidéo trouvé")


def test_list_checks_in_english_reads_as_the_registry_describes_it(test_config, monkeypatch) -> None:
    """The English column is the registry's own description, so the conversion changed no byte of it.

    Args:
        test_config: The shared test configuration.
        monkeypatch: Pytest's patcher.
    """
    monkeypatch.setenv("COLUMNS", "300")
    with use_language(Language.EN), patch(_PATCH_LOAD_CONFIG, return_value=test_config):
        result = run_cli(["library-validate", "--list-checks"])

    for spec in (s for s in list_checks() if s.stage == CheckStage.DISPATCH):
        assert _row(result.output, spec.name).endswith(spec.description), spec.name
