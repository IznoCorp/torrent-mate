"""« Relancer » on a journey archives stop: it extracts them again, and its card says why they were kept."""

from __future__ import annotations

import errno
from collections.abc import Callable
from pathlib import Path

import pytest

from personalscraper.app.accounts.rights import Right
from personalscraper.app.tunnels.blocks import step_reason_kept
from personalscraper.app.tunnels.model import BlockReason, Rung, Tunnel, TunnelId, TunnelState
from personalscraper.app.tunnels.service import TunnelService
from personalscraper.app.tunnels.steps import TunnelRunOutcome
from personalscraper.app.tunnels.typed_year import typed_year
from personalscraper.core.event_bus import EventBus
from personalscraper.process import extract
from personalscraper.reports.reasons import StepReason, StepReasonCode
from tests._real_archives import E02, LOCKED, damaged_at, rar3
from tests.unit.app.tunnels.test_corrected_identity import _CHOSEN, _Chain, chain, config, disk
from tests.unit.app.tunnels.test_service import _pilot

__all__ = ["chain", "config", "disk"]  # the fixtures these tests ask for

_OPERATOR = _pilot("operator", Right.ACQUISITION_PILOT_ANY)
_VIDEO = "Working.Title.1080p.WEB-GRP.mkv"
_WHOLE = rar3([(_VIDEO, E02)])


def _relaunch(film: _Chain) -> None:
    """A person taps « Relancer » on the journey's card."""
    TunnelService(store=film.store, event_bus=EventBus(), clock=lambda: 5000.0).requeue(_OPERATOR, TunnelId("a"))


def _archived(film: _Chain, archives: dict[str, bytes]) -> Path:
    """Stage the film as archives alone, its journey about to clean them."""
    (folder := film.folder).joinpath(_VIDEO).unlink()
    for name, content in archives.items():
        (folder / name).write_bytes(content)
    tunnel = Tunnel(id=TunnelId("a"), created_at=900, updated_at=900)
    tunnel.info_hash, tunnel.release_name, tunnel.chosen_at = film.tunnel.info_hash, film.tunnel.release_name, 100
    tunnel.rung, tunnel.staging_path = Rung.CLEAN, str(folder)
    film.store.tunnels.save(tunnel)
    return folder


def _said(film: _Chain) -> StepReason | None:
    """What the card says of the step that failed."""
    return step_reason_kept(film.tunnel.block_details)


def test_a_disk_that_was_full_costs_one_tap(chain: Callable[[str], _Chain], monkeypatch: pytest.MonkeyPatch) -> None:
    """The disk had no room: the card says so and names the archive; room made, one tap files the film."""
    film = chain("movie")
    folder = _archived(film, {"film.rar": _WHOLE})
    film.identify(_CHOSEN, "Harbour", "2021-05-04")

    def full(_descriptor: int) -> None:
        """Fail as a full disk does."""
        raise OSError(errno.ENOSPC, "No space left on device")

    with monkeypatch.context() as patched:
        patched.setattr(extract.os, "fsync", full)
        assert film.climb() is TunnelRunOutcome.BLOCKED

    assert (film.tunnel.rung, film.tunnel.block_reason) == (Rung.CLEAN, BlockReason.STEP_ERROR)
    assert _said(film) == StepReason(
        StepReasonCode.CLEAN_EXTRACT_FAILED, {"name": "film.rar", "errorClass": "OSError", "cause": "disk"}
    )
    assert (folder / "film.rar").read_bytes() == _WHOLE

    _relaunch(film)

    assert film.climb() is TunnelRunOutcome.DONE, film.tunnel.block_details
    assert film.folder.name == "Harbour (2021)"
    assert [one.read_bytes() for one in film.folder.glob("*.mkv")] == [E02]
    assert not list(film.folder.rglob("*.rar"))


@pytest.mark.parametrize("rescraped", [False, True], ids=["relaunched", "scraped-again"])
def test_a_journey_its_verification_stopped_goes_back_to_its_clean_and_asks_nothing_again(
    chain: Callable[[str], _Chain], monkeypatch: pytest.MonkeyPatch, rescraped: bool
) -> None:
    """Identified and dated by a person, then stopped at its verification by an archive its clean had left.

    The archive reads by now: the relaunch brings the film out, and neither its identity nor its year is asked again.
    """
    film = chain("movie")
    film.identify(_CHOSEN, "Harbour")
    assert film.climb() is TunnelRunOutcome.BLOCKED
    film.type_year(1999)
    film.climb(stopped=True)
    folder = film.folder
    assert folder.name == "Harbour (1999)"
    for video in folder.glob("*.mkv"):
        video.unlink()
    (folder / "film.rar").write_bytes(_WHOLE)
    tunnel = film.tunnel
    tunnel.resume(3000)
    tunnel.climb_back_to(Rung.VERIFY, 3000)
    film.store.tunnels.save(tunnel)
    assert film.climb() is TunnelRunOutcome.BLOCKED
    assert film.tunnel.rung is Rung.VERIFY
    before = film.tunnel.blocks

    if rescraped:
        TunnelService(store=film.store, event_bus=EventBus(), clock=lambda: 5000.0).rescrape(_OPERATOR, TunnelId("a"))
    else:
        _relaunch(film)

    assert (film.tunnel.rung, film.tunnel.state) == (Rung.CLEAN, TunnelState.QUEUED)
    assert film.climb() is TunnelRunOutcome.DONE, film.tunnel.block_details
    assert film.folder.name == "Harbour (1999)"
    assert [one.read_bytes() for one in film.folder.glob("*.mkv")] == [E02]
    assert (film.tunnel.media_key, typed_year(film.tunnel)) == (f"tmdb:{_CHOSEN}", 1999)
    assert film.tunnel.blocks[: len(before)] == before, "every answer kept"


def test_a_stop_that_is_not_about_archives_starts_again_where_it_was(chain: Callable[[str], _Chain]) -> None:
    """A film stopped for its year alone is verified again, not cleaned and scraped again."""
    film = chain("movie")
    film.identify(_CHOSEN, "Harbour")
    assert film.climb() is TunnelRunOutcome.BLOCKED

    _relaunch(film)

    assert film.tunnel.rung is Rung.VERIFY


@pytest.mark.parametrize(
    ("archives", "code", "facts"),
    [
        (
            {"film.rar": damaged_at(_WHOLE, _VIDEO)},
            StepReasonCode.CLEAN_EXTRACT_FAILED,
            {"name": "film.rar", "cause": "damaged"},
        ),
        ({"film.rar": LOCKED}, StepReasonCode.CLEAN_EXTRACT_FAILED, {"name": "film.rar", "cause": "password"}),
        (
            {f"cd{number}.rar": damaged_at(_WHOLE, _VIDEO) for number in range(1, 6)},
            StepReasonCode.CLEAN_EXTRACT_FAILED,
            {"name": "cd1.rar, cd2.rar, cd3.rar, …", "cause": "damaged"},
        ),
        ({"film.rar": rar3([("read.me", b"words")])}, StepReasonCode.CLEAN_EXTRACT_NO_VIDEO, {"name": "film.rar"}),
        ({"film.zip": b"PK"}, StepReasonCode.CLEAN_ARCHIVES_LEFT, {"name": "film.zip"}),
    ],
    ids=["damaged", "password", "several", "no-video", "not-a-rar"],
)
def test_the_card_says_why_and_names_the_archives(
    chain: Callable[[str], _Chain], archives: dict[str, bytes], code: StepReasonCode, facts: dict[str, str]
) -> None:
    """Each archive left stops the journey at its clean, with its own cause; nothing is removed."""
    film = chain("movie")
    folder = _archived(film, archives)

    assert film.climb() is TunnelRunOutcome.BLOCKED

    said = _said(film)
    assert film.tunnel.rung is Rung.CLEAN
    assert said is not None and said.code is code
    assert facts.items() <= said.params.items()
    assert {one.name: one.read_bytes() for one in folder.glob("film.*")} == {
        name: content for name, content in archives.items() if name.startswith("film")
    }
