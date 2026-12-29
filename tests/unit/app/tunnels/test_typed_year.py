"""A film no source dates is dated by the year a person typed: its sheet, its folder, and the refusal that asks it."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from personalscraper.app.supervisor.model import TunnelAction
from personalscraper.app.tunnels.blocks import RungRefused
from personalscraper.app.tunnels.model import BlockReason, Rung, Tunnel, TunnelId, TunnelState
from personalscraper.app.tunnels.steps import _start_rung
from personalscraper.app.tunnels.typed_year import (
    correct_year,
    correctable_year,
    former_years,
    typed_year,
    year_details,
)
from personalscraper.conf.models.config import Config
from personalscraper.core.folder_renames import rename_folder
from personalscraper.scraper._shared import ScrapeResult
from personalscraper.scraper.run import ScrapeContext
from personalscraper.verify.checks.base import CheckContext, CheckResult
from personalscraper.verify.verifier import Verifier, VerifyResult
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
    # Refused for something else than its year too, whatever is typed.
    (medium / "Another Quarry.mkv").write_bytes(b"\x00" * 1024)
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
        tunnel.block_details = {**tunnel.block_details, **year_details(tunnel, typed)}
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

    tunnel = _tunnel(typed=2019)

    # Its second video stays: refused still, and no longer for its year.
    facts = _refused(config, tunnel, medium)

    assert "missing" not in facts
    assert not {"nfo_valid", "dir_naming"} & set(facts["checks"])  # type: ignore[call-overload]
    assert facts["name"] == named
    after = medium.parent / named
    # THE TUNNEL FOLLOWED: on the old name its next relaunch found nothing, and closed it over a film left in staging.
    assert tunnel.staging_path == str(after)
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
        pass  # its second video is not this test's subject

    assert _year_said(medium) == "2018"


def test_a_show_renamed_then_refused_is_followed(config: Config) -> None:
    """A show the naming fix renames is followed too, whatever refuses it after."""
    show = config.paths.staging_dir / "002-TVSHOWS" / "The Tin Harbour"
    show.mkdir(parents=True)
    (show / "tvshow.nfo").write_text(
        "<tvshow><title>The Tin Harbour</title><year>2031</year></tvshow>", encoding="utf-8"
    )
    tunnel = _tunnel()

    _refused(config, tunnel, show)

    assert tunnel.staging_path == str(show.with_name("The Tin Harbour (2031)"))
    assert Path(tunnel.staging_path).is_dir()


def test_a_verification_that_breaks_after_the_rename_is_followed(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The checks run again after the fix: one that breaks there leaves the tunnel on the folder's new name.

    Args:
        config: The test's config.
        monkeypatch: The test's monkeypatch.
    """
    medium = _film(config, "A Quiet Quarry")
    tunnel = _tunnel(typed=2019)
    run_checks = Verifier._run_checks

    def _breaking(self: Verifier, ctx: CheckContext) -> list[CheckResult]:
        """Run the checks, and break on the renamed folder."""
        if ctx.media_dir != medium:
            raise OSError("the disk went away")
        return run_checks(self, ctx)

    monkeypatch.setattr(Verifier, "_run_checks", _breaking)

    with pytest.raises(OSError, match="went away"):
        _kernels(config).verify(tunnel, medium)

    assert tunnel.staging_path == str(medium.with_name("A Quiet Quarry (2019)"))


def test_a_film_that_lacks_its_year_says_what_else_it_lacks(config: Config) -> None:
    """The year is asked, and the other checks it fails are said beside: typing it is not all."""
    facts = _refused(config, _tunnel(), _film(config, "A Quiet Quarry"))

    assert facts["missing"] == "year"
    assert {"nfo_valid", "no_duplicate_videos"} <= set(facts["checks"])  # type: ignore[call-overload]


def test_a_year_no_check_refused_for_is_not_asked(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """What the verification refused for decides, never the sheet alone.

    Args:
        config: The test's config.
        monkeypatch: The test's monkeypatch.
    """
    medium = _film(config, "A Quiet Quarry")
    blocked = VerifyResult(media_path=medium, media_type="movie", status="blocked", error_codes=["no_duplicate_videos"])
    monkeypatch.setattr("personalscraper.verify.run.verify_one", lambda *args, **kwargs: blocked)

    assert "missing" not in _refused(config, _tunnel(), medium)


def test_a_new_identity_forgets_the_year_typed_for_the_one_before(config: Config) -> None:
    """The year answered for the film it was then: another, undated, asks its own."""
    tunnel = _tunnel()
    tunnel.media_key = "tmdb:900001"
    tunnel.block_details = {**tunnel.block_details, **year_details(tunnel, 2019)}
    tunnel.resume(1300)
    assert typed_year(tunnel) == 2019

    tunnel.media_key = "tmdb:900002"
    medium = _film(config, "Another Quarry")

    assert typed_year(tunnel) is None
    assert _refused(config, tunnel, medium)["missing"] == "year"
    assert not _year_said(medium)


def test_the_scrape_is_told_the_year_typed(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """The folder carries it once dated: the scrape must not take it for what the release says.

    Args:
        config: The test's config.
        monkeypatch: The test's monkeypatch.
    """
    medium = _film(config, "A Quiet Quarry", year="2019", folder="A Quiet Quarry (2019)")
    tunnel = _tunnel(typed=2019)
    tunnel.media_key = "tmdb:900002"
    told: list[int | None] = []

    def _scrape_item(path: Path, ctx: ScrapeContext) -> ScrapeResult:
        """Record what the scraper was told."""
        told.append(ctx.scraper.typed_year)
        return ScrapeResult(media_path=path, media_type="movie", action="skipped_already_done")

    monkeypatch.setattr("personalscraper.scraper.run.scrape_item", _scrape_item)

    _kernels(config).scrape(tunnel, medium)

    assert told == [2019]


def test_a_scrape_that_fails_after_its_rename_is_followed(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """A scrape renames before it writes: refused after, the tunnel is on the folder's new name.

    Args:
        config: The test's config.
        monkeypatch: The test's monkeypatch.
    """
    medium = _film(config, "A Quiet Quarry")
    renamed = medium.with_name("A Quiet Quarry (2019)")

    def _scrape_item(path: Path, ctx: ScrapeContext) -> ScrapeResult:
        """Rename the folder, then fail to write its sheet."""
        rename_folder(path, renamed)
        return ScrapeResult(media_path=renamed, media_type="movie", action="error", error="no sheet")

    monkeypatch.setattr("personalscraper.scraper.run.scrape_item", _scrape_item)
    tunnel = _tunnel()

    with pytest.raises(RungRefused, match="no sheet"):
        _kernels(config).scrape(tunnel, medium)

    assert tunnel.staging_path == str(renamed)


def _dated_wrong(config: Config, sheet: str, folder: str = "2091") -> Path:
    """Stage a film whose folder was already named by a year, its files by its title as the scrape names them.

    Args:
        config: The test's config.
        sheet: The year its sheet says.
        folder: The year its folder carries.

    Returns:
        The folder.
    """
    medium = _film(config, "A Quiet Quarry", year=sheet, folder=f"A Quiet Quarry ({folder})")
    for one in list(medium.iterdir()):
        one.rename(medium / f"A Quiet Quarry{one.suffix}")
    return medium


def _corrected(tunnel: Tunnel, year: int) -> Tunnel:
    """Block the tunnel where it stands, then correct its film's year.

    Args:
        tunnel: The tunnel, queued.
        year: The right year.

    Returns:
        It, queued again.
    """
    tunnel.advance(Rung.DISPATCH, 1400)
    tunnel.block(BlockReason.STEP_ERROR, {"error": "the disk is full"}, 1500)
    assert correctable_year(tunnel) is not None
    correct_year(tunnel, year, 1600)
    return tunnel


def test_a_year_corrected_dates_the_sheet_and_the_folder_again(config: Config) -> None:
    """Twice wrong, then right: each verification leaves one folder, one sheet, and the files they held."""
    medium = _film(config, "A Quiet Quarry")
    tunnel = _tunnel(typed=2091)
    _refused(config, tunnel, medium)
    wrong = medium.with_name("A Quiet Quarry (2091)")
    assert wrong.is_dir()

    _corrected(tunnel, 2050)
    assert (tunnel.rung, tunnel.state, typed_year(tunnel)) == (Rung.VERIFY, TunnelState.QUEUED, 2050)
    _corrected(tunnel, 2019)
    assert former_years(tunnel) == {2091, 2050}
    facts = _refused(config, tunnel, wrong)

    right = medium.with_name("A Quiet Quarry (2019)")
    assert facts["name"] == right.name and tunnel.staging_path == str(right)
    assert [one.name for one in medium.parent.iterdir()] == [right.name]
    assert _year_said(right) == "2019" and (right / "A Quiet Quarry.mkv").stat().st_size == 1024


def test_a_verification_stopped_between_the_sheet_and_the_folder_ends_the_correction(config: Config) -> None:
    """The sheet is right already: the folder is renamed all the same."""
    medium = _dated_wrong(config, "2019")

    _kernels(config).verify(_corrected(_tunnel(typed=2091), 2019), medium)

    assert medium.with_name("A Quiet Quarry (2019)").is_dir() and not medium.exists()


def test_a_correction_never_replaces_a_year_a_source_gave(config: Config) -> None:
    """The sheet says neither the year typed nor one typed before: it is the provider's, and the folder stays."""
    medium = _dated_wrong(config, "2001")

    _kernels(config).verify(_corrected(_tunnel(typed=2091), 2019), medium)

    assert _year_said(medium) == "2001"


def test_a_right_name_another_folder_bears_is_refused_and_nothing_is_merged(config: Config) -> None:
    """Two folders of one film: the card says the name is what blocks it."""
    medium = _dated_wrong(config, "2091")
    other = _dated_wrong(config, "2019", "2019")

    facts = _refused(config, _corrected(_tunnel(typed=2091), 2019), medium)

    assert facts["checks"] == ["dir_naming"]
    assert (medium / "A Quiet Quarry.mkv").exists() and (other / "A Quiet Quarry.mkv").exists()


def test_the_scrape_is_told_the_wrong_year_the_folder_still_carries(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Corrected then identified again before its verification: neither year is a source's."""
    medium = _dated_wrong(config, "2091")
    told: list[int | None] = []

    def _scrape_item(path: Path, ctx: ScrapeContext) -> ScrapeResult:
        """Record what the scraper was told."""
        told.append(ctx.scraper.typed_year)
        return ScrapeResult(media_path=path, media_type="movie", action="skipped_already_done")

    monkeypatch.setattr("personalscraper.scraper.run.scrape_item", _scrape_item)

    _kernels(config).scrape(_corrected(_tunnel(typed=2091), 2019), medium)

    assert told == [2091]


def test_a_year_is_corrected_only_at_rest_in_the_staging_and_for_the_same_film() -> None:
    """Not while a worker is on it, not once filed, not when it is asked again nor for another film."""
    assert correctable_year(_tunnel()) is None
    assert correctable_year(_tunnel(typed=2091)) == 2091
    running, filed, other = (_tunnel(typed=2091) for _one in range(3))
    running.advance(Rung.VERIFY, 1400)
    filed.filed_path = "/library/A Quiet Quarry (2091)"
    other.media_key = "tmdb:900002"

    assert [correctable_year(one) for one in (running, filed, other)] == [None, None, None]


def test_a_corrected_film_that_had_passed_its_verification_passes_it_again() -> None:
    """Whether it stands after it, or left it done with nothing entered since: never taken up at the trailers."""
    after, between = _tunnel(typed=2091), _tunnel(typed=2091)
    after.advance(Rung.TRAILERS, 1400)
    after.wait(1450)
    between.advance(Rung.VERIFY, 1400)
    between.pass_rung(1450)
    between.state = TunnelState.QUEUED

    for one in (after, between):
        correct_year(one, 2019, 1600)

    ladder = list(Rung)
    starts = [_start_rung(one, TunnelAction.RESUME) for one in (after, between)]
    assert all(ladder.index(one) <= ladder.index(Rung.VERIFY) for one in starts)
