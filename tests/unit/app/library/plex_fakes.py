"""Fakes of the deletion tests: a Plex server that records its calls, and a clock that sleeping advances."""

from __future__ import annotations

import os
from pathlib import Path

from personalscraper.api.plex import PlexSection


class FakePlex:
    """Records every Plex call; scan states are replayed per section.

    It takes a medium out as the real server does: a scan marks what it no longer finds under the path it was asked,
    once it ends, and only in a location that is there and not empty (an empty one looks the same as a disk away);
    emptying the trash takes out what a scan marked, and nothing else.
    """

    def __init__(
        self,
        sections: dict[str, str],
        *,
        scans: dict[str, list[bool | None]] | None = None,
        refresh_ok: bool = True,
        trash_ok: bool = True,
        bundles_ok: bool = True,
    ) -> None:
        """Name the sections by root and what each call answers.

        Args:
            sections: ``{section root: section key}``.
            scans: Per section key, the scan states read in turn (idle once exhausted).
            refresh_ok: What every partial scan answers.
            trash_ok: What every trash emptying answers.
            bundles_ok: What the bundle clean answers.
        """
        self._sections = sections
        self._scans = scans or {}
        self._refresh_ok = refresh_ok
        self._trash_ok = trash_ok
        self._bundles_ok = bundles_ok
        self.calls: list[tuple[str, str]] = []
        self.extra_locations: dict[str, list[str]] = {}
        #: The files it lists.
        self.listed: set[str] = set()
        #: Those a scan found gone, which its trash holds.
        self.marked: set[str] = set()
        self._scanned: list[tuple[str, Path]] = []
        self.trash_keeps = False
        self.answers = True

    def section_for(self, target: Path) -> PlexSection | None:
        """The section whose root prefixes *target*, with its root and its extra locations."""
        for root, key in self._sections.items():
            if str(target) == root or str(target).startswith(f"{root}/"):
                return PlexSection(key, key, [root, *self.extra_locations.get(key, [])])
        return None

    def refresh(self, target: Path) -> bool:
        """Record the partial scan, which looks at the disk when it ends."""
        self.calls.append(("refresh", str(target)))
        section = self.section_for(target)
        if self._refresh_ok and section is not None:
            self._scanned.append((section.key, target))
        return self._refresh_ok

    def _end_scans(self, section_key: str) -> None:
        """End the scans of a section: mark what they no longer find, where the location is there and not empty."""
        for _key, target in [one for one in self._scanned if one[0] == section_key]:
            section = self.section_for(target)
            assert section is not None  # refresh() kept it for its section
            for file in self.listed:
                locations = [one for one in section.locations if file.startswith(f"{one}/")]
                if not locations or not file.startswith(f"{target}/") or Path(file).exists():
                    continue
                location = Path(max(locations, key=len))
                if location.is_dir() and os.listdir(location):
                    self.marked.add(file)
        self._scanned = [one for one in self._scanned if one[0] != section_key]

    def section_refreshing(self, section_key: str) -> bool | None:
        """Replay the next scan state (idle once exhausted)."""
        self.calls.append(("scan_state", section_key))
        states = self._scans.get(section_key, [])
        state = states.pop(0) if states else False
        if state is False:
            self._end_scans(section_key)
        return state

    def empty_trash(self, section_key: str) -> bool:
        """Record the trash emptying."""
        self.calls.append(("empty_trash", section_key))
        if self._trash_ok and not self.trash_keeps:
            roots = [root for root, key in self._sections.items() if key == section_key]
            gone = {one for one in self.marked if any(one.startswith(f"{root}/") for root in roots)}
            self.listed, self.marked = self.listed - gone, self.marked - gone
        return self._trash_ok

    def lists_under(self, folder: Path) -> bool | None:
        """Whether it lists something under a folder; ``None`` while it does not answer."""
        return any(one == str(folder) or one.startswith(f"{folder}/") for one in self.listed) if self.answers else None

    def clean_bundles(self) -> bool:
        """Record the bundle clean."""
        self.calls.append(("clean_bundles", ""))
        return self._bundles_ok


class FakeTime:
    """A fake monotonic clock that sleeping advances."""

    def __init__(self) -> None:
        """Start at zero, nothing slept."""
        self.now = 0.0
        self.slept: list[float] = []

    def sleep(self, seconds: float) -> None:
        """Advance the clock."""
        self.slept.append(seconds)
        self.now += seconds

    def clock(self) -> float:
        """Read the clock."""
        return self.now
