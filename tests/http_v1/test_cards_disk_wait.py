"""A journey waiting on a disk serves its name and its state; one waiting on the client, a refused sign-in."""

from __future__ import annotations

import pytest

from personalscraper.app.tunnels.model import BlockReason, LiftedBlock, Rung
from personalscraper.http_v1.models.cards import JourneyStageModel, LiftedBlockModel, _details


@pytest.mark.parametrize(
    ("details", "disk", "state"),
    [
        ({"disk": "disk_b", "disk_state": "read_only", "failed_copies": 1}, "disk_b", "read_only"),
        ({"path": "/Volumes/Invented/x", "volume": "/Volumes/Invented"}, "Invented", "absent"),
        # A full library names a disk for its room: no disk is waited on for its state.
        ({"disk": "disk_a", "needed_gb": 60.0}, None, None),
    ],
)
def test_the_disk_waited_on_is_named(
    details: dict[str, str | int | float | None], disk: str | None, state: str | None
) -> None:
    """The card says « the disk X is absent » from these two fields."""
    body = JourneyStageModel(rung="shelved", state="blocked", **_details(details)).model_dump(by_alias=True)

    assert (body["disk"], body["diskState"]) == (disk, state)


def test_a_lifted_wait_keeps_what_was_wrong_with_its_disk() -> None:
    """The journey's history says « read-only » of a disk that was, and nothing of a disk for another cause."""
    read_only = LiftedBlock(Rung.DISPATCH, BlockReason.CONTENT_MISSING, {"disk": "a", "disk_state": "read_only"}, 1, 2)
    silent = LiftedBlock(Rung.INGEST, BlockReason.CLIENT_UNREACHABLE, {"client": "qbittorrent"}, 1, 2)

    assert LiftedBlockModel.from_block(read_only).disk_state == "read_only"
    assert LiftedBlockModel.from_block(silent).disk_state is None


@pytest.mark.parametrize("refusal", ["login", "banned"])
def test_how_the_client_refuses_the_engine_is_served(refusal: str) -> None:
    """A client that does not answer serves nothing of the kind."""
    assert _details({"client": "qbittorrent", "client_refusal": refusal}) == {"client_refusal": refusal}
    assert _details({"client": "qbittorrent"}) == {}
