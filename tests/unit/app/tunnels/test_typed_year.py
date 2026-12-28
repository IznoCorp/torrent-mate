"""A film no source dates is dated by the year a person typed: its sheet, its folder, and the refusal that asks it."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from personalscraper.app.tunnels.blocks import RungRefused
from personalscraper.app.tunnels.model import BlockReason, Rung, Tunnel, TunnelId
from personalscraper.app.tunnels.typed_year import DETAIL_TYPED_YEAR
from personalscraper.conf.models.config import Config
from tests.unit.app.tunnels.test_kernels import _kernels, config

__all__ = ["config"]  # the fixture the tests below ask for


def _film(config: Config, title: str, year: str = "", folder: str | None = None) -> Path:
    """Stage a film with its sheet.

    Args:
        config: The test's config.
        title: The sheet's title.
        year: The year the sheet says; empty for none.
        folder: The folder's name; the title when left out.

    Returns:
        The folder.
    """
    name = folder or title
    medium = config.paths.staging_dir / "001-MOVIES" / name
    medium.mkdir(parents=True)
    (medium / f"{name}.mkv").write_bytes(b"\x00" * 1024)
    (medium / f"{name}.nfo").write_text(
        f"<movie><title>{title}</title><year>{year}</year><uniqueid type='tmdb'>900001</uniqueid></movie>",
        encoding="utf-8",
    )
    return medium


def _tunnel(typed: int | None = None) -> Tunnel:
    """A tunnel at its verification, resumed with a year when one was typed.

    Args:
        typed: The year typed on its card.

    Returns:
        The tunnel.
    """
    tunnel = Tunnel(id=TunnelId("tunnel-1"), created_at=1000, updated_at=1000)
    tunnel.advance(Rung.VERIFY, 1100)
    tunnel.block(BlockReason.STEP_ERROR, {"error": "no year"}, 1200)
    if typed is not None:
        tunnel.block_details = {**tunnel.block_details, DETAIL_TYPED_YEAR: typed}
        tunnel.resume(1300)
    return tunnel


def _refused(config: Config, tunnel: Tunnel, medium: Path) -> dict[str, object]:
    """The facts a refused verification says.

    Args:
        config: The test's config.
        tunnel: The tunnel.
        medium: The film's folder.

    Returns:
        The facts of its reason.
    """
    with pytest.raises(RungRefused) as refused:
        _kernels(config).verify(tunnel, medium)
    assert refused.value.step_reason is not None
    return dict(refused.value.step_reason.params)


def _year_said(medium: Path) -> str | None:
    """The year the film's sheet says.

    Args:
        medium: The film's folder.

    Returns:
        The year; ``None`` where it has no sheet or no year.
    """
    [nfo] = medium.glob("*.nfo")
    return ET.parse(nfo).getroot().findtext("year")


def test_a_film_nobody_dates_says_the_year_is_what_it_lacks(config: Config) -> None:
    """The card offers to type it only where the year alone is missing."""
    medium = _film(config, "A Quiet Quarry")

    assert _refused(config, _tunnel(), medium)["missing"] == "year"


@pytest.mark.parametrize("content", ["", "<movie><title></title></movie>", "not a sheet"])
def test_a_film_without_a_readable_titled_sheet_does_not_ask_its_year(config: Config, content: str) -> None:
    """A year typed there would change nothing: no act is offered that cannot work.

    Args:
        config: The test's config.
        content: What the sheet holds; empty for no sheet.
    """
    medium = _film(config, "A Quiet Quarry")
    nfo = medium / "A Quiet Quarry.nfo"
    nfo.write_text(content, encoding="utf-8") if content else nfo.unlink()

    assert "missing" not in _refused(config, _tunnel(), medium)


@pytest.mark.parametrize(
    ("title", "folder", "named"),
    [
        ("A Quiet Quarry", "A Quiet Quarry", "A Quiet Quarry (2019)"),
        ("Quarry: Part Two", "Quarry Part Two", "Quarry Part Two (2019)"),
    ],
)
def test_the_year_typed_dates_the_sheet_and_the_folder(config: Config, title: str, folder: str, named: str) -> None:
    """The film leaves the refusal: its folder carries the year, its files are kept.

    Args:
        config: The test's config.
        title: The film's title.
        folder: Its folder before.
        named: Its folder after.
    """
    medium = _film(config, title, folder=folder)

    try:
        _kernels(config).verify(_tunnel(typed=2019), medium)
    except RungRefused as refused:  # the artwork checks are not this test's: the year is no longer what is missing
        assert refused.step_reason is not None
        assert "missing" not in refused.step_reason.params
        assert not {"nfo_valid", "dir_naming"} & set(refused.step_reason.params["checks"])  # type: ignore[arg-type]

    after = medium.parent / named
    assert [one.name for one in medium.parent.iterdir()] == [named]
    assert _year_said(after) == "2019"
    assert (after / f"{folder}.mkv").stat().st_size == 1024


def test_a_year_the_sheet_already_says_is_kept(config: Config) -> None:
    """A source that dated the film meanwhile is worth more than what was typed."""
    medium = _film(config, "A Quiet Quarry", year="2018", folder="A Quiet Quarry (2018)")
    nfo = medium / "A Quiet Quarry (2018).nfo"
    nfo.rename(medium / "A Quiet Quarry.nfo")

    try:
        _kernels(config).verify(_tunnel(typed=2019), medium)
    except RungRefused:
        pass  # its artwork is not this test's subject

    assert _year_said(medium) == "2018"
