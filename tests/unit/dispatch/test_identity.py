"""Unit tests for the §7 provider-ID identity guard (dispatch/_identity.py).

A destructive dispatch verifies the target by provider-ID before overwriting
it: a same-named DIFFERENT media must never be destroyed. These tests exercise
:func:`replace_identity_conflict` (movie REPLACE, ``<title>.nfo``) and
:func:`merge_identity_conflict` (TV MERGE, ``tvshow.nfo``) directly with on-disk
NFO fixtures.
"""

from __future__ import annotations

from pathlib import Path
from xml.etree import ElementTree as ET

from personalscraper.dispatch._identity import merge_identity_conflict, replace_identity_conflict


def _write_movie_nfo(
    movie_dir: Path, *, tmdb: str | None = None, imdb: str | None = None, tvdb: str | None = None
) -> None:
    """Write a minimal but complete movie NFO with the given provider IDs.

    Args:
        movie_dir: The movie folder (created if absent).
        tmdb: TMDB id, or ``None`` to omit.
        imdb: IMDB id, or ``None`` to omit.
        tvdb: TVDB id, or ``None`` to omit.
    """
    movie_dir.mkdir(parents=True, exist_ok=True)
    root = ET.Element("movie")
    ET.SubElement(root, "title").text = movie_dir.name
    for provider, value in (("tmdb", tmdb), ("imdb", imdb), ("tvdb", tvdb)):
        if value is not None:
            uid = ET.SubElement(root, "uniqueid")
            uid.set("type", provider)
            uid.text = value
    ET.ElementTree(root).write(movie_dir / f"{movie_dir.name}.nfo", encoding="utf-8", xml_declaration=True)


def test_same_tmdb_id_allows_replace(tmp_path: Path) -> None:
    """Matching TMDB id on both sides → no conflict (allow)."""
    staging = tmp_path / "staging" / "Le Robot sauvage (2024)"
    target = tmp_path / "disk" / "Le Robot sauvage (2024)"
    _write_movie_nfo(staging, tmdb="1184918")
    _write_movie_nfo(target, tmdb="1184918")
    assert replace_identity_conflict(staging, target) is None


def test_different_tmdb_id_blocks_replace(tmp_path: Path) -> None:
    """Different TMDB id (same-named different movie) → block (§7).

    Red-on-old: the movie replace path resolved the target by NAME and
    overwrote it with zero identity check — a same-named different film would
    be destroyed. The guard now blocks with a French reason.
    """
    staging = tmp_path / "staging" / "Ferrari (2023)"
    target = tmp_path / "disk" / "Ferrari (2023)"
    _write_movie_nfo(staging, tmdb="1000000")  # Michael Mann's Ferrari
    _write_movie_nfo(target, tmdb="999999")  # a DIFFERENT Ferrari
    reason = replace_identity_conflict(staging, target)
    assert reason is not None
    assert "TMDB" in reason
    assert "999999" in reason and "1000000" in reason


def test_conflict_on_any_shared_provider(tmp_path: Path) -> None:
    """A mismatch on IMDB blocks even when TMDB is absent on one side."""
    staging = tmp_path / "staging" / "X (2024)"
    target = tmp_path / "disk" / "X (2024)"
    _write_movie_nfo(staging, imdb="tt1111111")
    _write_movie_nfo(target, imdb="tt2222222")
    assert replace_identity_conflict(staging, target) is not None


def _write_tvshow_nfo(
    show_dir: Path, *, tvdb: str | None = None, tmdb: str | None = None, imdb: str | None = None
) -> None:
    """Write a minimal but complete ``tvshow.nfo`` with the given provider IDs.

    A TV show's identity lives in the show-root ``tvshow.nfo`` (Kodi
    convention), a ``<tvshow>`` root with one ``<uniqueid>`` per provider —
    unlike a movie's ``<title>.nfo``.

    Args:
        show_dir: The show folder (created if absent).
        tvdb: TVDB id, or ``None`` to omit.
        tmdb: TMDB id, or ``None`` to omit.
        imdb: IMDB id, or ``None`` to omit.
    """
    show_dir.mkdir(parents=True, exist_ok=True)
    root = ET.Element("tvshow")
    ET.SubElement(root, "title").text = show_dir.name
    for provider, value in (("tvdb", tvdb), ("tmdb", tmdb), ("imdb", imdb)):
        if value is not None:
            uid = ET.SubElement(root, "uniqueid")
            uid.set("type", provider)
            uid.text = value
    ET.ElementTree(root).write(show_dir / "tvshow.nfo", encoding="utf-8", xml_declaration=True)


def test_merge_same_tvdb_id_allows(tmp_path: Path) -> None:
    """Matching TVDB id on both sides → no conflict (allow)."""
    staging = tmp_path / "staging" / "Fallout (2024)"
    target = tmp_path / "disk" / "Fallout (2024)"
    _write_tvshow_nfo(staging, tvdb="106011")
    _write_tvshow_nfo(target, tvdb="106011")
    assert merge_identity_conflict(staging, target) is None


def test_merge_different_tvdb_id_blocks(tmp_path: Path) -> None:
    """Different TVDB id (same-named different show) → block (§7).

    The TV merge path resolved the target by NAME and overwrote its episodes
    with zero identity check — a same-named different series would be destroyed.
    The guard now blocks with a French reason naming the TVDB mismatch.
    """
    staging = tmp_path / "staging" / "The Office (2005)"
    target = tmp_path / "disk" / "The Office (2005)"
    _write_tvshow_nfo(staging, tvdb="73244")  # The Office (US)
    _write_tvshow_nfo(target, tvdb="78107")  # The Office (UK) — DIFFERENT show
    reason = merge_identity_conflict(staging, target)
    assert reason is not None
    assert "TVDB" in reason
    assert "73244" in reason and "78107" in reason


def test_merge_conflict_on_any_shared_provider(tmp_path: Path) -> None:
    """A mismatch on TMDB blocks even when TVDB is absent on one side."""
    staging = tmp_path / "staging" / "X (2024)"
    target = tmp_path / "disk" / "X (2024)"
    _write_tvshow_nfo(staging, tmdb="111111")
    _write_tvshow_nfo(target, tmdb="222222")
    assert merge_identity_conflict(staging, target) is not None


# ---------------------------------------------------------------------------
# v0 never-lose, wave 3 (row 645): only a PROVEN identity allows a replace or a merge. These replace the
# four fail-open tests (missing target NFO, disjoint providers, for a replace and a merge), reversed.
# ---------------------------------------------------------------------------


def test_replace_is_blocked_when_the_library_folder_has_no_id(tmp_path: Path) -> None:
    """A library folder with no NFO is not proven the same film: the replace is blocked, with a reason.

    On origin/prod the guard was fail-open: it allowed the replace, which destroys the folder in place.
    """
    staging = tmp_path / "staging" / "Film (1976)"
    target = tmp_path / "disk" / "Film (1976)"
    _write_movie_nfo(staging, tmdb="12345")
    target.mkdir(parents=True, exist_ok=True)

    reason = replace_identity_conflict(staging, target)

    assert reason is not None and "library folder" in reason and "identity unverified" in reason


def test_replace_is_blocked_when_the_staged_film_has_no_id(tmp_path: Path) -> None:
    """A staged film with no NFO is not proven the film in place: the replace is blocked."""
    staging = tmp_path / "staging" / "Film (1976)"
    target = tmp_path / "disk" / "Film (1976)"
    staging.mkdir(parents=True, exist_ok=True)
    _write_movie_nfo(target, tmdb="12345")

    reason = replace_identity_conflict(staging, target)

    assert reason is not None and "staged medium" in reason


def test_replace_is_blocked_when_the_two_nfos_share_no_provider(tmp_path: Path) -> None:
    """Two NFOs with no provider in common prove nothing: the replace is blocked."""
    staging = tmp_path / "staging" / "Film (2024)"
    target = tmp_path / "disk" / "Film (2024)"
    _write_movie_nfo(staging, tmdb="555")
    _write_movie_nfo(target, imdb="tt0000555")

    reason = replace_identity_conflict(staging, target)

    assert reason is not None and "no provider in common" in reason


def test_replace_is_blocked_when_the_library_nfo_cannot_be_read(tmp_path: Path) -> None:
    """A library NFO that cannot be read is never taken for an allowed replace."""
    staging = tmp_path / "staging" / "Film (2024)"
    target = tmp_path / "disk" / "Film (2024)"
    _write_movie_nfo(staging, tmdb="555")
    _write_movie_nfo(target, tmdb="555")
    nfo = target / f"{target.name}.nfo"
    nfo.chmod(0)
    try:
        reason = replace_identity_conflict(staging, target)
    finally:
        nfo.chmod(0o644)

    assert reason is not None and "identity unverified" in reason


def test_merge_is_blocked_when_the_library_show_has_no_id(tmp_path: Path) -> None:
    """A library show with no ``tvshow.nfo`` is not proven the same series: the merge is blocked.

    On origin/prod the guard was fail-open and the merge wrote over its episodes.
    """
    staging = tmp_path / "staging" / "Show (2024)"
    target = tmp_path / "disk" / "Show (2024)"
    _write_tvshow_nfo(staging, tvdb="81189")
    target.mkdir(parents=True, exist_ok=True)

    reason = merge_identity_conflict(staging, target)

    assert reason is not None and reason.startswith("Merge blocked") and "library folder" in reason


def test_merge_is_blocked_when_the_two_nfos_share_no_provider(tmp_path: Path) -> None:
    """Two ``tvshow.nfo`` with no provider in common prove nothing: the merge is blocked."""
    staging = tmp_path / "staging" / "Show (2024)"
    target = tmp_path / "disk" / "Show (2024)"
    _write_tvshow_nfo(staging, tvdb="81189")
    _write_tvshow_nfo(target, imdb="tt0903747")

    reason = merge_identity_conflict(staging, target)

    assert reason is not None and "no provider in common" in reason
