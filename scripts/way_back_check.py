"""Read whether the previous version may search again after a way back, or would download what v1 filed.

The last gesture before v0's crons start (docs/reference/operations.md, « The way back »). Run with v1's venv::

    ~/deploy/torrentmate-app-venv/bin/python scripts/way_back_check.py --v0-data <v0 data>

v0 kept its requests open while v1 answered them, and its index of the library is the one of the day it stopped: its
next search closes a request only when that index ties a file to the medium. Until v0's ``library-index --mode full`` and
its ``library-relink --apply`` have BOTH run, it would take again each release v1 took, which costs the account its ratio. This reads the four stores, writes nothing, and says:

- what v1 grabbed and its library does not hold yet: v0 has no way to know it is on its way;
- each film and episode v1's library holds, of what v0 asks for or follows, that v0's index does not.

Exit status 0 when v0 may start; 1 when a line is red, or a store cannot be read: v0's crons then stay stopped.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections.abc import Sequence
from contextlib import closing
from pathlib import Path
from typing import Any, Final, NamedTuple

from personalscraper.acquire.domain import OPEN_WANTED_STATUSES
from personalscraper.core.sqlite import connect_read_only
from personalscraper.indexer.ownership import is_owned, owned_episode_pairs

#: The v1 requests whose release is taken and not known to be filed.
_ON_ITS_WAY: Final = "grabbed"


class Medium(NamedTuple):
    """A film or a show, by its ids, as both versions keep them.

    Attributes:
        kind: ``movie`` or ``show``.
        ids: ``tvdb_id``, ``tmdb_id`` and ``imdb_id``, each ``None`` when unknown.
        title: How its follow is titled.
    """

    kind: str
    ids: tuple[int | None, int | None, str | None]
    title: str

    def named(self) -> dict[str, Any]:
        """The ids, as the library's reads take them."""
        return dict(zip(("tvdb_id", "tmdb_id", "imdb_id"), self.ids, strict=True))


def _ids(ref_json: str) -> tuple[int | None, int | None, str | None]:
    """Read a stored media reference.

    Args:
        ref_json: Its JSON.

    Returns:
        Its three ids.
    """
    ref = json.loads(ref_json)
    return ref.get("tvdb_id"), ref.get("tmdb_id"), ref.get("imdb_id")


def asked_by_v0(acquire: sqlite3.Connection) -> list[Medium]:
    """List what v0 may search for again: what it follows, and what its open requests name.

    Args:
        acquire: v0's ``acquire.db``.

    Returns:
        Each medium once.
    """
    marks = ",".join("?" * len(OPEN_WANTED_STATUSES))
    rows = acquire.execute(
        f"""SELECT kind, media_ref_json, title FROM followed_series WHERE active = 1
            UNION ALL
            SELECT CASE w.kind WHEN 'movie' THEN 'movie' ELSE 'show' END, COALESCE(f.media_ref_json, w.media_ref_json),
                   COALESCE(f.title, w.media_ref_json)
            FROM wanted w LEFT JOIN followed_series f ON f.id = w.followed_id WHERE w.status IN ({marks})""",  # noqa: S608
        tuple(sorted(OPEN_WANTED_STATUSES)),
    )
    found: dict[tuple[str, tuple[int | None, int | None, str | None]], Medium] = {}
    for kind, ref_json, title in rows:
        medium = Medium(kind, _ids(ref_json), title)
        found.setdefault((medium.kind, medium.ids), medium)
    return list(found.values())


def on_its_way(acquire: sqlite3.Connection, library: sqlite3.Connection) -> list[str]:
    """Name what v1 grabbed and its library does not hold.

    Args:
        acquire: v1's ``acquire.db``.
        library: v1's ``library.db``.

    Returns:
        One line each.
    """
    rows = acquire.execute(
        """SELECT w.kind, w.season, w.episode, COALESCE(f.media_ref_json, w.media_ref_json), COALESCE(f.title, '')
           FROM wanted w LEFT JOIN followed_series f ON f.id = w.followed_id WHERE w.status = ?""",
        (_ON_ITS_WAY,),
    )
    lines = []
    for kind, season, episode, ref_json, title in rows:
        medium = Medium(kind, _ids(ref_json), title or ref_json)
        # A season grabbed is held whole or not at all known here: it is waited for.
        if kind != "season" and is_owned(library, kind=kind, season=season, episode=episode, **medium.named()):
            continue
        where = "" if season is None else f" S{season:02d}" + ("" if episode is None else f"E{episode:02d}")
        lines.append(f"{medium.title}{where} is on its way for v1: v0 would ask for it again")
    return lines


def unknown_to_v0(asked: Sequence[Medium], v1: sqlite3.Connection, v0: sqlite3.Connection) -> tuple[int, list[str]]:
    """Compare the two libraries on what v0 may search for again.

    Args:
        asked: What v0 asks for or follows.
        v1: v1's ``library.db``.
        v0: v0's.

    Returns:
        How many films and episodes v1 holds of it, and one line per medium v0's index lacks some of.
    """
    held, lines = 0, []
    for medium in asked:
        if medium.kind == "movie":
            if is_owned(v1, kind="movie", **medium.named()):
                held += 1
                if not is_owned(v0, kind="movie", **medium.named()):
                    lines.append(f"{medium.title}: v1 filed it, v0's index does not hold it")
            continue
        ours = owned_episode_pairs(v1, **medium.named())
        held += len(ours)
        lacking = sorted(ours - owned_episode_pairs(v0, **medium.named()))
        if lacking:
            names = ", ".join(f"S{season:02d}E{episode:02d}" for season, episode in lacking)
            lines.append(f"{medium.title}: v1's library holds {names}, v0's index does not")
    return held, lines


def main(argv: Sequence[str] | None = None) -> int:
    """Compare the stores and print what stops v0's crons.

    Args:
        argv: The arguments, ``sys.argv[1:]`` when ``None``.

    Returns:
        0 when v0 may start, else 1.
    """
    home = Path.home()
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--v0-data", type=Path, default=home / "dev" / "PersonalScraper" / ".data")
    parser.add_argument("--v1-data", type=Path, default=home / ".torrentmate" / "data")
    args = parser.parse_args(argv)
    try:
        with (
            closing(connect_read_only(args.v0_data / "acquire.db")) as v0_acquire,
            closing(connect_read_only(args.v0_data / "library.db")) as v0_library,
            closing(connect_read_only(args.v1_data / "acquire.db")) as v1_acquire,
            closing(connect_read_only(args.v1_data / "library.db")) as v1_library,
        ):
            asked = asked_by_v0(v0_acquire)
            waited = on_its_way(v1_acquire, v1_library)
            held, lacking = unknown_to_v0(asked, v1_library, v0_library)
    except (sqlite3.Error, OSError, ValueError) as exc:
        print(f"✗ a store cannot be read ({type(exc).__name__}: {exc}): nothing is proved, v0's crons stay stopped")
        return 1
    for line in waited:
        print(f"✗ {line}: let v1 file it first")
    for line in lacking:
        print(f"✗ {line}: v0's full index, then its relink, have not both run since")
    if not waited and not lacking:
        print(
            f"✓ v0 follows or asks for {len(asked)} media; its index holds the {held} films and episodes v1 has of them"
        )
    return 1 if waited or lacking else 0


if __name__ == "__main__":
    sys.exit(main())
