"""One fake device by family of televisions, one unknown, and two of different abilities: what each announces rules."""

from __future__ import annotations

import pytest

from personalscraper.app.accounts.rights import Right
from personalscraper.app.store.store import AppStore
from tests._doubles.plex_server import FakePlex
from tests.unit.app.remote.test_service import _NOW, _actor, _remote, server, store

__all__ = ["server", "store"]

_HOUSEHOLD = (Right.PLAYBACK_COMMAND,)

#: Platform and application as announced, an older application's version, and the version then needed.
_FAMILIES = [
    ("tvOS", "Plex for Apple TV", "2026.24.1", "2027.0"),
    ("webOS", "Plex for LG", "2026.20.0", "2027.0"),
    ("Tizen", "Plex for Samsung", "2026.20.0", "2027.0"),
    ("Android", "Plex for Android (TV)", "2026.20.0", "2027.0"),
    ("FireTV", "Plex for Android (TV)", "2026.20.0", "2027.0"),
    ("VIDAA", "Plex for Vidaa", "2026.20.0", None),
    ("Roku", "Plex for Roku", "2026.20.0", None),
    ("PlayStation", "Plex for PlayStation", "2026.20.0", None),
    ("Xbox", "Plex for Xbox", "2026.20.0", None),
    ("Linux", "Plex HTPC", "1.71.1", None),
    ("SomethingNew", "A player of tomorrow", "2026.1.0", None),
    # The applications before the rewrite number otherwise, and announced themselves.
    ("tvOS", "Plex for Apple TV", "8.45", None),
]


def _client(machine: str, platform: str, product: str, version: str, capabilities: str = "playback") -> dict[str, str]:
    """One entry of ``/clients``."""
    return {
        "machineIdentifier": machine,
        "platform": platform,
        "product": product,
        "version": version,
        "protocolCapabilities": capabilities,
    }


@pytest.mark.parametrize(("platform", "product", "version", "needed"), _FAMILIES)
def test_a_television_of_any_family_is_ready_when_it_announces_itself(
    server: FakePlex, store: AppStore, platform: str, product: str, version: str, needed: str | None
) -> None:
    """Known model or not; no name of a product is looked at."""
    server.json("/clients", {"Server": [_client("box-1", platform, product, version)]})
    service = _remote(server, store, listed=("box-1",))

    assert [one.state for one in service.read_devices(_actor(*_HOUSEHOLD))] == ["ready"]


@pytest.mark.parametrize(("platform", "product", "version", "needed"), _FAMILIES)
def test_an_older_application_is_said_outdated_only_where_the_table_says_so(
    server: FakePlex, store: AppStore, platform: str, product: str, version: str, needed: str | None
) -> None:
    """A family without a figure, and an unknown one, fall back on what is announced: nothing."""
    server.json("/clients", {"size": 0})
    number = store.playback.put_device("box-1", seen_at=_NOW, platform=platform, product=product, version=version)
    [alex] = store.playback.people()
    store.playback.add_viewing(
        {
            "person_id": alex.id,
            "device_id": number,
            "source": "heard",
            "kind": "movie",
            "ended_at": _NOW - 5,
            "at_home": True,
            "finished": True,
        }
    )
    service = _remote(server, store, listed=("box-1",))

    found = [(one.state, one.required_version) for one in service.read_devices(_actor(*_HOUSEHOLD))]

    assert found == ([] if needed is None else [("outdated", needed)])


def test_two_televisions_of_different_abilities_are_each_drawn_as_announced(server: FakePlex, store: AppStore) -> None:
    """One takes volume and follows its queue, the other only pauses."""
    server.json(
        "/clients",
        {
            "Server": [
                _client("rich", "webOS", "Plex for LG", "2027.0.0", "timeline,playback,playqueues"),
                _client("poor", "SomethingNew", "A box", "1.0", "timeline,playback"),
            ]
        },
    )
    controls = {"rich": "playPause,stop,seekTo,volume", "poor": "playPause"}

    for machine, version in (("rich", "2027.0.0"), ("poor", "1.0")):
        store.playback.put_device(machine, seen_at=_NOW, version=version)
    service = _remote(server, store, listed=("rich", "poor"))
    ids = {one.machine_id: one.id for one in store.playback.devices()}
    drawn = {}
    for machine, announced in controls.items():
        server.raw(
            "/player/timeline/poll",
            f'<MediaContainer><Timeline type="video" state="playing" ratingKey="901" controllable="{announced}"'
            f"/></MediaContainer>".encode(),
        )
        drawn[machine] = service.read_remote(_actor(*_HOUSEHOLD), ids[machine]).controls

    assert drawn == {"rich": ("play", "pause", "stop", "seek", "volume"), "poor": ("play", "pause")}
