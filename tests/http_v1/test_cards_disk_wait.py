"""A journey waiting on a disk serves its name and its state; one waiting on the client, a refused sign-in."""

from __future__ import annotations

import pytest

from personalscraper.http_v1.models.cards import JourneyStageModel, _details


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


def test_a_refused_sign_in_is_served_as_one() -> None:
    """A client that does not answer serves nothing of the kind."""
    assert _details({"client": "qbittorrent", "login_refused": 1}) == {"login_refused": True}
    assert _details({"client": "qbittorrent"}) == {}
