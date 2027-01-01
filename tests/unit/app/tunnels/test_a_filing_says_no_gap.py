"""What the server says of a season at each step of its filing: held, or on its way, and never missing.

Preprod, 2026-12-31: a season just filed read « 0/8 · 8 manquants » for six seconds, its card gone, on the count read
during the copy. A count that is right at each step stays right on a screen that still holds an older one: the screens'
half is ``season-list-filed.test.tsx``, on the same steps.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from personalscraper.app.tunnels.model import Rung, TunnelState
from tests.unit.app.acquisition.follow_world import ALICE, actor
from tests.unit.app.library.world import World, world
from tests.unit.app.tunnels.test_one_instant import SHOW, Screens, screens
from tests.unit.app.tunnels.test_what_was_taken_still_comes import FOLDER, PASSAGES, Taken

__all__ = ["screens", "world"]

LACKED = (6, 7, 8)
CARRIED = tuple((1, number) for number in LACKED)


def _under_way(rung: Rung, **named: object) -> Callable[[Taken], None]:
    """Its journey running on a rung.

    Args:
        rung: It.
        named: What the journey holds by then.

    Returns:
        What puts the season there.
    """

    def put(taken: Taken) -> None:
        """Write it."""
        taken.requests("grabbed")
        taken.journey(TunnelState.RUNNING, rung, **named)

    return put


_NAMED = {"media_key": SHOW.wire, "carried": CARRIED}
#: Each step in its order, and whether the library's index lists the episodes by then.
STEPS: dict[str, tuple[Callable[[Taken], None], bool]] = {
    "copying": (_under_way(Rung.INGEST), False),
    "sorted": (_under_way(Rung.SORT, **_NAMED), False),
    "being filed": (_under_way(Rung.DISPATCH, **_NAMED), False),
    "placed, the index read": (_under_way(Rung.PLEX, **_NAMED, filed_path=FOLDER), True),
    "filed, the index owed": (PASSAGES["filed, the index not told"], False),
    "ended, the index read": (PASSAGES["filed, the index not told"], True),
}


@pytest.mark.parametrize(
    ("step", "indexed", "checking"), [(*one, name.startswith("placed")) for name, one in STEPS.items()], ids=STEPS
)
def test_a_season_being_filed_lacks_nothing_on_any_screen(
    screens: Screens,  # noqa: F811 — the fixture imported above
    world: World,  # noqa: F811 — the fixture imported above
    tmp_path: Path,
    step: Callable[[Taken], None],
    indexed: bool,
    checking: bool,
) -> None:
    """« Suivis », the season's panel and the show's sheet: the three episodes held, or on their way."""
    row = screens.world.season_row(1, 1)
    step(Taken(screens.world.app_store, tmp_path / "follow", [row], SHOW.wire, CARRIED))
    if indexed:
        (item,) = world.index.conn.execute("SELECT id FROM media_item").fetchone()
        world.index.episodes(item, 1, LACKED)
        screens.world.ownership.pairs |= set(CARRIED)

    (follow,) = screens.world.follows.read_follows(actor(ALICE))
    (season,) = screens.world.completeness.read(actor(ALICE), SHOW).seasons
    sheet = screens.seasons()
    held, comes = (8, 0) if indexed else (5, 3)
    assert (follow.owned, follow.on_its_way, follow.only_asked) == (held, comes, 0)
    assert (season.owned, season.on_its_way) == (held, comes)
    assert {one.state for one in season.episodes if one.episode in LACKED} == {"in_library" if indexed else "acquiring"}
    # UP TO DATE ONLY ONCE PLEX ANSWERED: the episodes are held, and their journey still asks it.
    assert follow.status == ("up_to_date" if indexed and not checking else "acquiring")
    assert sheet.on_its_way.get(1, ()) == (() if indexed else LACKED)
    assert sheet.missing.get(1, ()) == (() if indexed else LACKED)
