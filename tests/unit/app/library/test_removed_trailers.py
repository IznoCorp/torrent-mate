"""A sheet never offers a trailer YouTube removed: the next one in order takes its place, or none."""

from __future__ import annotations

from pathlib import Path

import pytest

from personalscraper.api.metadata import MediaDetails
from personalscraper.api.metadata._base import TrailerRef
from personalscraper.app.library.sheets import MediaSheets
from personalscraper.core.identity import MediaRef
from personalscraper.indexer.library_view import LibraryIndex
from tests.unit.app.library.world import World, world  # noqa: F401 — the fixture

_DUBBED, _SUBTITLED, _ENGLISH = "dubbed00001", "subtitled01", "english0001"


def _address(key: str) -> str:
    """The address of a video."""
    return f"https://www.youtube.com/watch?v={key}"


@pytest.mark.parametrize(
    ("gone", "offered"),
    [
        (set(), (_DUBBED, "Dubbed", "fr")),
        ({_DUBBED}, (_SUBTITLED, "Subtitled", "fr")),
        ({_DUBBED, _SUBTITLED}, (_ENGLISH, None, "en")),
        ({_DUBBED, _SUBTITLED, _ENGLISH}, (None, None, None)),
    ],
)
@pytest.mark.parametrize("crossed", [False, True], ids=["a film", "a show crossed with TMDB"])
def test_a_removed_trailer_gives_way_to_the_next(
    world: World,  # noqa: F811
    gone: set[str],
    offered: tuple[str | None, str | None, str | None],
    crossed: bool,
) -> None:
    """The provider still lists the French one, and its page says the video is no longer available."""
    details = MediaDetails(
        provider="tmdb",
        provider_id="949",
        title="Heat",
        trailer_url=_address(_DUBBED),
        trailer_name="Dubbed",
        trailer_language="fr",
        next_trailers=[TrailerRef(_address(_SUBTITLED), "Subtitled", "fr"), TrailerRef(_address(_ENGLISH), None, "en")],
    )
    if crossed:
        world.tvdb.shows["11"] = MediaDetails(
            provider="tvdb", provider_id="11", title="Heat", external_ids={"tmdb": "949"}
        )
        world.tmdb.shows["949"] = details
    else:
        world.tmdb.movies["949"] = details
    sheets = MediaSheets(
        index=LibraryIndex(world.index.path),
        view=world.sheets._view,
        providers=world.sheets._providers,
        trailer_gone=gone.__contains__,
    )

    ref = MediaRef(tvdb_id=11) if crossed else MediaRef(tmdb_id=949)
    sheet = sheets.read_sheet(world.actor, ref, "show" if crossed else "movie")

    assert (sheet.trailer_key, sheet.trailer_name, sheet.trailer_language) == offered


@pytest.mark.parametrize(("gone", "offered"), [(set(), "filed000001"), ({"filed000001"}, _ENGLISH)])
def test_the_filed_trailer_s_address_is_passed_over_once_removed(
    world: World,  # noqa: F811
    tmp_path: Path,
    gone: set[str],
    offered: str,
) -> None:
    """The file on the disk plays still; the address it came from leads nowhere."""
    world.index.mount(1, tmp_path / "disk1")
    show = world.index.item("Outer Range", kind="show", tmdb="949")
    world.index.episodes(show, 1, [1], folder="series/Outer Range (2022)/Saison 01")
    folder = tmp_path / "disk1" / "series" / "Outer Range (2022)"
    (folder / "Trailers").mkdir(parents=True)
    (folder / "Trailers" / "Outer Range (2022).mp4").write_bytes(b"trailer")
    (folder / "tvshow.nfo").write_text(f"<tvshow><trailer>{_address('filed000001')}</trailer></tvshow>", "utf-8")
    world.tmdb.shows["949"] = MediaDetails(
        provider="tmdb", provider_id="949", title="Outer Range", trailer_url=_address(_ENGLISH), trailer_language="en"
    )
    sheets = MediaSheets(
        index=LibraryIndex(world.index.path),
        view=world.sheets._view,
        providers=world.sheets._providers,
        trailer_gone=gone.__contains__,
    )

    assert sheets.read_sheet(world.actor, MediaRef(tmdb_id=949), "show").trailer_key == offered
