#!/usr/bin/env python3
"""The lot's meter (served-state P33): every served answer agrees, for every medium.

A READ-ONLY walk of the v1 API of one environment, by its PUBLIC address. For every medium,
follow and acquisition the environment holds, it reads every operation that serves an answer
about it and prints ONE LINE PER DISAGREEMENT between two operations:

    [check] TITLE | kind:provider:id | operationA = valueA <> operationB = valueB

WHAT IT CANNOT SEE: it compares served answers to each other, so a wrong number served alike everywhere
passes. The last line gives the split by kind (``counter`` is a same-rule disagreement, the others are two
rules or an approximation), never one bare total.

Exit 0 only when nothing disagrees, nothing failed to read and the walk reached every medium,
follow and acquisition the server says it holds. Exit 1 otherwise. Exit 2: a usage error.

The checks today's contract allows (PLAN P33 « What », DESIGN § 13):

- ``counter`` — each counter equals the length of the list it counts: the category pills against
  the listing walked to its last page, the listing's totals, a follow's « owned / aired » against
  the follow panel, the media's seasons and the incomplete list, a season's counters against its
  own episodes.
- ``owned-approx`` — the same rule, but the walk read no catalogue to rebuild the server's exact set
  intersection (owned held AND aired), so the derivation from the aired counts is approximate: a
  difference it cannot tell from a gap in the catalogue. P7 settles it. A count served ABOVE what the
  rule can ever give for those seasons stays a ``counter``.
- ``owned-rule`` — two operations that count « owned » by two rules (among aired, or every held pair) and
  serve two numbers for one show: P7 settles which rule is right, the meter keeps the line. A seasons read
  that serves its ``tally`` (row 801) counts by the follows' rule: its difference is a ``counter``.
- ``one-tab`` — each acquisition sits in exactly ONE tab, the same on every list and on its
  journey. The tab is today's client derivation (``arrival-slots.ts``), ported here until the
  server serves it (P5).
- ``held`` and ``followed`` — one value per medium on every operation that serves it: the library
  listing, the incomplete list, the membership read, the media sheet, the follows, the follow
  panel, the acquisition cards.

The auditor's three baseline checks (audit 11, read model):

- ``carded-but-done`` (RM-1) — no acquisition is both in a queue section and either has its
  journey ended or its medium held.
- ``queue-vs-follow`` (RM-3, RM-4) — the queue section against the follow status of the same
  episode.
- ``outage-waiting`` (RM-6) — each outage's ``waiting`` against the cards that show a wait on
  that tracker.

What today's contract cannot serve prints ``cannot be checked yet: <name> (<phase>)``: never a
silent skip. Each later phase ADDS the check of the answer it starts serving.

IT CANNOT PASS BY SEEING NOTHING. An operation that answers an error, a page that cannot be read
or a sign-in that fails is a ``[read-failure]`` line and exit 1. The ``coverage:`` line prints
the media, follows and acquisitions walked against the totals the server serves, and exit is 1
when it walked fewer. Beside it, ``served commit:`` prints what ``GET /api/v1/health`` says the
environment runs, so a baseline on one commit is not read as another.

THE MACHINE. Sequential GETs only, no parallelism, a pause after every call (``--pause``).
About ``2 x media + 1 x follows + 2 x acquisitions`` calls, plus ten for the lists: on the
rehearsal's 1 030 media and 46 follows (measured at the baseline): 2 332 calls in 1 028 s with ``--pause`` 0.25 s.

SIGN-IN. The public address's password sign-in with ``TM_STAGING_LOGIN`` and
``TM_STAGING_PASSWORD`` of ``~/.env`` (or the environment). The values are never printed; no
session is minted, no cookie copied, no session revoked; the sign-out is POSTed in a ``finally``.
A loopback address is refused.

Usage:
    python scripts/check-served-agreement.py --base-url https://tm-staging.iznogoudatall.xyz
"""

from __future__ import annotations

import argparse
import http.cookiejar
import json
import os
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, TextIO
from urllib.parse import quote, urlencode, urlparse

API = "/api/v1"

#: The environment variables of the staging pair, read from ``~/.env`` or the process.
LOGIN_VARIABLE = "TM_STAGING_LOGIN"
PASSWORD_VARIABLE = "TM_STAGING_PASSWORD"

#: A body the transport could not read as JSON: a read failure, never an empty answer.
UNREADABLE = object()

#: The tokens a ``Transport`` answers its status with when no HTTP answer came at all.
NO_ANSWER = 0

#: The checks today's contract cannot serve, each with the phase that will serve its answer.
NOT_YET: tuple[tuple[str, str], ...] = (
    ("served tab (the tab each card sits in, served by the server, not derived by the client)", "P5"),
    ("current rung, « n of m » and the verb's tense", "P6"),
    ("tab counters, pills and nav badge (computed by the client until the server counts them)", "P7"),
    ("episode state (one rule for the sheet, the follow panel and the card)", "P10"),
    ("followed by whom and requested by, one value on every operation", "P11"),
    ("followed on a search result (searchProviderById calls the external providers: not a read of this server)", "P11"),
    ("queue-vs-follow for stopped and set-aside cards (the follow status has no equivalent state)", "P5"),
)

#: The keys a medium is named by, in the order the contract prefers them for each kind.
PREFERRED = {"show": ("tvdb", "tmdb", "imdb"), "movie": ("tmdb", "tvdb", "imdb")}

#: The season the providers file the specials under: never counted as a season.
SPECIALS = "0"

#: The cause a tracker's outage holds a card by (``BlockReason``).
TRACKER_OUTAGE = "tracker_unreachable"

#: The tabs a card can sit in, and the lists that are not a tab.
LIVE_TABS = ("now", "todo", "takeable")

#: The queue's lists, then the staging's: every card carries the same ladder.
QUEUE_LISTS = ("takeable", "blocked", "inFlight", "arrivals")
STAGING_LISTS = ("stuck", "moving", "settled")

#: What the follow status calls an episode on its way, and one the engine can take.
STATES_ON_THE_WAY = ("acquiring", "absorbed")
STATES_TAKEABLE = ("to_grab",)
STATES_NOT_HELD_YET = ("to_grab", "acquiring", "pending", "unverified", "absorbed")

#: How many pages at most one listing is walked: a server that never ends is a failure.
PAGE_CEILING = 5000

Transport = Callable[[str, str, "Mapping[str, Any] | None", Any], "tuple[int, Any]"]


class ReadFailure(Exception):
    """An operation that answered an error, or a page that cannot be read."""


# ---------------------------------------------------------------------------
# What the walk finds
# ---------------------------------------------------------------------------


@dataclass
class Disagreement:
    """Two operations that serve two values for one thing.

    Attributes:
        check: The check that found it.
        title: The medium's title (or the thing counted).
        key: The medium's key with its kind, ``show:tvdb:100`` (plus its season and episode).
        op_a: The first operation.
        value_a: What it serves.
        op_b: The second operation.
        value_b: What it serves.
    """

    check: str
    title: str
    key: str
    op_a: str
    value_a: object
    op_b: str
    value_b: object

    def line(self) -> str:
        """The disagreement as one printed line.

        Returns:
            ``[check] title | key | opA = valueA <> opB = valueB``.
        """
        return (
            f"[{self.check}] {self.title} | {self.key} | {self.op_a} = {self.value_a} <> {self.op_b} = {self.value_b}"
        )


@dataclass
class Registry:
    """Which provider ids name the same medium, whatever answer they come in.

    Attributes:
        canonical: ``(kind, provider, id)`` to the medium's label.
        titles: The medium's label to its title.
        kinds: The medium's label to its kind.
        ids: The medium's label to every id it is known by.
    """

    canonical: dict[tuple[str, str, str], str] = field(default_factory=dict)
    titles: dict[str, str] = field(default_factory=dict)
    kinds: dict[str, str] = field(default_factory=dict)
    ids: dict[str, dict[str, str]] = field(default_factory=dict)

    def register(self, kind: str | None, ids: Mapping[str, Any] | None, title: str | None) -> str | None:
        """Learn one medium's ids, merging with a medium already known by one of them.

        Args:
            kind: ``movie`` or ``show``; None when the answer does not say.
            ids: The provider ids the answer carries.
            title: The title the answer carries.

        Returns:
            The medium's label, or None when the answer carries no usable id or kind.
        """
        if kind not in PREFERRED or not ids:
            return None
        pairs = [(p, str(ids[p])) for p in PREFERRED[kind] if ids.get(p) is not None]
        if not pairs:
            return None
        label = next((self.canonical[(kind, p, v)] for p, v in pairs if (kind, p, v) in self.canonical), None)
        if label is None:
            label = f"{kind}:{pairs[0][0]}:{pairs[0][1]}"
            self.titles[label] = title or label
            self.kinds[label] = kind
            self.ids[label] = {}
        for provider, value in pairs:
            self.canonical[(kind, provider, value)] = label
            self.ids[label].setdefault(provider, value)
        return label

    def resolve(self, kind: str | None, ids: Mapping[str, Any] | None) -> str | None:
        """The label of a medium already registered, by any of its ids.

        Args:
            kind: ``movie`` or ``show``; None tries both.
            ids: The provider ids the answer carries.

        Returns:
            The label, or None when no registered medium carries one of the ids.
        """
        for each in (kind,) if kind in PREFERRED else tuple(PREFERRED):
            for provider, value in (ids or {}).items():
                if value is not None and (each, provider, str(value)) in self.canonical:
                    return self.canonical[(each, provider, str(value))]
        return None

    def preferred(self, label: str) -> tuple[str, str]:
        """The provider and id a medium is addressed by.

        Args:
            label: The medium's label.

        Returns:
            The provider and the id, the contract's preferred pair for its kind.
        """
        known = self.ids[label]
        provider = next(p for p in PREFERRED[self.kinds[label]] if p in known)
        return provider, known[provider]


@dataclass
class Snapshot:
    """Every answer the walk read.

    Attributes:
        items: The listing's items, every page.
        counts: The listing's ``total``, ``matching`` and ``loaded`` of its first page.
        categories: The category pills.
        incomplete: The incomplete shows.
        follows: The follows.
        queue: The queue's answer (lists of cards, and the outages).
        staging: The staging's answer.
        journeys: A journey's ladder by its id.
        completeness: The follow panel by the medium's label; None when the follow is unknown to it (404).
        seasons: The media's seasons by the medium's label.
        membership: The membership read by the medium's label.
        sheets: The media sheet by the medium's label.
        registry: The ids of every medium seen.
        failures: Every read that failed, one line each.
        calls: How many requests the walk sent.
        unidentified: Cards that carry no id a medium is known by.
        today: The reference date of the aired episodes (the server's, by its local clock).
    """

    items: list[dict[str, Any]] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)
    categories: list[dict[str, Any]] = field(default_factory=list)
    incomplete: list[dict[str, Any]] = field(default_factory=list)
    follows: list[dict[str, Any]] = field(default_factory=list)
    queue: dict[str, Any] = field(default_factory=dict)
    staging: dict[str, Any] = field(default_factory=dict)
    journeys: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    completeness: dict[str, dict[str, Any] | None] = field(default_factory=dict)
    seasons: dict[str, dict[str, Any]] = field(default_factory=dict)
    membership: dict[str, dict[str, Any]] = field(default_factory=dict)
    sheets: dict[str, dict[str, Any]] = field(default_factory=dict)
    registry: Registry = field(default_factory=Registry)
    failures: list[str] = field(default_factory=list)
    calls: int = 0
    unidentified: int = 0
    today: date = field(default_factory=date.today)


@dataclass
class Group:
    """One acquisition, as every list that serves a card of it says it.

    Attributes:
        cards: ``(list name, tab, card)`` for each card of it.
        journey_id: Its journey, when a card names one.
        label: The medium's label, or None when no card carries an identity.
        title: Its title.
        season: Its season, when it is of one.
        episode: Its episode, when it is of one.
    """

    cards: list[tuple[str, str, dict[str, Any]]] = field(default_factory=list)
    journey_id: str | None = None
    label: str | None = None
    title: str = ""
    season: int | None = None
    episode: int | None = None

    def key(self) -> str:
        """The key the output names the acquisition by.

        Returns:
            The medium's label, with its season and episode when it is of one.
        """
        base = self.label or "unidentified"
        if self.season is None:
            return base
        return f"{base} S{self.season:02d}" + (f"E{self.episode:02d}" if self.episode is not None else "")


# ---------------------------------------------------------------------------
# The tab: today's client derivation, ported until the server serves it (P5)
# ---------------------------------------------------------------------------


def tab_of(card: Mapping[str, Any], section: str) -> str:
    """The tab a card sits in, by the rule the client applies today (``arrival-slots.ts``).

    Args:
        card: A card of any list; only its ``ladder`` and ``closure`` are read.
        section: The list that serves it.

    Returns:
        ``takeable`` (the list is its own), ``aside`` (« Mis de côté »), ``todo`` (« À traiter »),
        ``now`` (« En cours »), ``covered`` (absorbed by a season's card: drawn in no tab), or ``left``
        (shelved: it has left every tab).
    """
    if section == "takeable":
        return "takeable"
    ladder = card.get("ladder") or []
    if any(rung.get("state") == "aside" for rung in ladder):
        return "aside"
    if section == "blocked":
        return "todo"
    waits_on_outage = any(rung.get("reason") == TRACKER_OUTAGE for rung in ladder)
    stopped = any(rung.get("state") == "blocked" or rung.get("resumes") is not None for rung in ladder)
    if card.get("closure") is not None or (stopped and not waits_on_outage):
        return "todo"
    if section != "inFlight" and any(r.get("rung") == "shelved" and r.get("state") == "done" for r in ladder):
        return "left"
    # A card a whole season's recovery COVERS is drawn in no tab (arrival-slots.ts, inFlightCards).
    return "covered" if card.get("absorbedBy") is not None else "now"


def journey_ended(ladder: list[dict[str, Any]]) -> bool:
    """Whether a journey's every rung was lived or never was.

    Args:
        ladder: The journey's rungs.

    Returns:
        True for a non-empty ladder whose every rung is ``done`` or ``skipped``.
    """
    return bool(ladder) and all(rung.get("state") in ("done", "skipped") for rung in ladder)


def acquisition_groups(snap: Snapshot) -> list[Group]:
    """Group every card of the queue and the staging by the acquisition it stands for.

    Two cards are one acquisition when they share an acquisition id, a journey id or a staged
    medium id, directly or through a third card.

    Args:
        snap: What the walk read.

    Returns:
        The acquisitions, in the order their first card was served.
    """
    entries: list[tuple[str, dict[str, Any]]] = []
    for name in QUEUE_LISTS:
        entries += [(f"readAcquisitionQueue.{name}", c) for c in snap.queue.get(name) or []]
    for name in STAGING_LISTS:
        entries += [(f"readStaging.{name}", c) for c in snap.staging.get(name) or []]
    parent = list(range(len(entries)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    owner: dict[str, int] = {}
    for index, (_op, entry) in enumerate(entries):
        for prefix, field_name in (("a", "acquisitionId"), ("j", "journeyId"), ("m", "mediaId")):
            if entry.get(field_name):
                other = owner.setdefault(f"{prefix}:{entry[field_name]}", index)
                parent[find(index)] = find(other)
    grouped: dict[int, Group] = {}
    for index, (op, entry) in enumerate(entries):
        group = grouped.setdefault(find(index), Group())
        section = op.split(".")[1]
        group.cards.append((op, tab_of(entry, section), entry))
        group.journey_id = group.journey_id or entry.get("journeyId")
        group.title = group.title or entry.get("title") or ""
        if group.season is None and entry.get("season") is not None:
            group.season, group.episode = entry["season"], entry.get("episode")
        group.label = group.label or snap.registry.resolve(entry.get("kind"), entry.get("ids"))
    return list(grouped.values())


# ---------------------------------------------------------------------------
# The checks: pure functions of what the walk read
# ---------------------------------------------------------------------------


def _sum(values: Any) -> int:
    return sum(v for v in values if isinstance(v, int))


def check_counters(snap: Snapshot) -> list[Disagreement]:
    """Each counter equals the length of the list it counts.

    Args:
        snap: What the walk read.

    Returns:
        One disagreement per counter that differs from its list.
    """
    found: list[Disagreement] = []
    walked = len(snap.items)
    for name in ("total", "matching", "loaded"):
        if name in snap.counts and snap.counts[name] != walked:
            found.append(
                Disagreement(
                    "counter",
                    "(library listing)",
                    f"listing.{name}",
                    f"readLibraryItems.{name}",
                    snap.counts[name],
                    "readLibraryItems (walked to its last page)",
                    walked,
                )
            )
    per_category: dict[str, int] = {}
    for item in snap.items:
        per_category[item.get("category", "")] = per_category.get(item.get("category", ""), 0) + 1
    for pill in snap.categories:
        listed = per_category.get(pill.get("id", ""), 0)
        if pill.get("count") != listed:
            found.append(
                Disagreement(
                    "counter",
                    f"(category {pill.get('id')})",
                    f"category:{pill.get('id')}",
                    "readLibraryCategories.count",
                    pill.get("count"),
                    "readLibraryItems (items of that category)",
                    listed,
                )
            )
    if (
        snap.categories
        and "total" in snap.counts
        and _sum(p.get("count") for p in snap.categories) != snap.counts["total"]
    ):
        found.append(
            Disagreement(
                "counter",
                "(library listing)",
                "listing.categories",
                "readLibraryCategories (sum of counts)",
                _sum(p.get("count") for p in snap.categories),
                "readLibraryItems.total",
                snap.counts["total"],
            )
        )
    found += _follow_counters(snap)
    return found


@dataclass(frozen=True)
class Derived:
    """What a show's seasons read holds of what aired, by the rule the follows and the incomplete list serve.

    Attributes:
        owned: Held episodes that aired.
        aired: Episodes that aired, by the seasons read's counts.
        exact: True when the SET intersection the server computes was rebuilt from the catalogue the media sheet
            serves, False when only the seasons read's aired COUNTS were left to go by.
        ceiling: The most the server's rule can serve for these seasons: ``owned`` when exact, else the held
            episodes of each season capped at its aired count.
    """

    owned: int
    aired: int
    exact: bool
    ceiling: int


def aired_pairs_of(sheet: Mapping[str, Any] | None, today: date) -> set[tuple[int, int]] | None:
    """The ``(season, episode)`` pairs that aired, from the catalogue a media sheet serves.

    The server's rule (``aired_pairs``, ``app/library/catalogue.py``): season 1 or later, an air date, on or
    before today.

    Args:
        sheet: The ``readMediaSheet`` answer of a show, or None when it was not read.
        today: The reference date.

    Returns:
        The aired pairs, or None when the sheet serves no catalogue (it was never fetched).
    """
    if sheet is None or not isinstance(sheet.get("episodes"), dict):
        return None
    pairs: set[tuple[int, int]] = set()
    for season, episodes in sheet["episodes"].items():
        for episode in episodes or []:
            try:
                aired_on = date.fromisoformat(str(episode.get("airDate")))
            except ValueError:
                continue
            if int(season) >= 1 and aired_on <= today:
                pairs.add((int(season), int(episode["number"])))
    return pairs


def derive_owned(snap: Snapshot, label: str) -> Derived | None:
    """What the seasons read holds of what aired, exactly when the media sheet serves which episodes aired.

    A COUNT of aired episodes does not say WHICH numbers aired: a catalogue with a gap (1, 2, 3, 5, 6) or an
    absolute numbering differs from ``1..aired``. When the walk read a catalogue (the media sheet's
    ``episodes``), the server's intersection ``owned_pairs & aired_pairs`` is rebuilt as it computes it.

    Args:
        snap: What the walk read.
        label: The show's label.

    Returns:
        The derivation, or None when the seasons read names no aired count at all (no catalogue: nothing to derive).
    """
    seasons = snap.seasons.get(label)
    if seasons is None or not seasons.get("aired"):
        return None
    aired_by_season = {k: v for k, v in seasons["aired"].items() if k != SPECIALS and isinstance(v, int)}
    held = {k: set(v) for k, v in (seasons.get("owned") or {}).items() if k != SPECIALS}
    aired = sum(aired_by_season.values())
    pairs = aired_pairs_of(snap.sheets.get(label), snap.today)
    if pairs is not None:
        owned = sum(1 for season, numbers in held.items() for n in numbers if (int(season), n) in pairs)
        return Derived(owned, aired, True, owned)
    ceiling = sum(min(len(numbers), aired_by_season.get(season, 0)) for season, numbers in held.items())
    owned = sum(len({n for n in numbers if n <= aired_by_season.get(season, 0)}) for season, numbers in held.items())
    return Derived(owned, aired, False, ceiling)


def _derived_owned_lines(title: str, label: str, op: str, served: int, derived: Derived | None) -> list[Disagreement]:
    """An operation's owned-among-aired count against the one derived from the seasons read, by kind.

    Same rule, same quantity: ``counter``. When the derivation is only an approximation (the walk read no
    catalogue), a number served ABOVE what the rule can ever give for these seasons (``ceiling``) is still sure
    to be wrong, a ``counter``. Any other difference may come from a gap in the catalogue or from the seasons
    read counting held numbers above the aired count: ``owned-approx``.

    Args:
        title: The medium's title.
        label: The medium's label.
        op: The operation that serves the count.
        served: What it serves.
        derived: What the seasons read gives by the same rule, or None when it cannot be derived.

    Returns:
        At most one disagreement.
    """
    if derived is None or served == derived.owned:
        return []
    if derived.exact:
        return [
            Disagreement("counter", title, label, op, served, "readMediaSeasons (owned among aired)", derived.owned)
        ]
    if served > derived.ceiling:
        return [
            Disagreement(
                "counter", title, label, op, served, "readMediaSeasons (at most owned among aired)", derived.ceiling
            )
        ]
    return [
        Disagreement(
            "owned-approx",
            title,
            label,
            op,
            served,
            "readMediaSeasons (owned among aired, derived from the aired counts: approximate)",
            derived.owned,
        )
    ]


KIND_ORDER = ("counter", "owned-rule", "owned-approx")


def split_by_kind(disagreements: list[Disagreement]) -> str:
    """The count of disagreements per kind, the established ones apart from the two-rules and approximate.

    Args:
        disagreements: Every disagreement found.

    Returns:
        ``counter: 5, owned-rule: 26, owned-approx: 0, other: 1``: every kind named, even at 0.
    """
    named = [(kind, sum(1 for d in disagreements if d.check == kind)) for kind in KIND_ORDER]
    other = sum(1 for d in disagreements if d.check not in KIND_ORDER)
    return ", ".join(f"{kind}: {count}" for kind, count in [*named, ("other", other)])


def follows_without_counts(snap: Snapshot) -> list[str]:
    """The follows of a show that serve no ``owned`` and no ``aired``: read as 0, kept visible.

    Args:
        snap: What the walk read.

    Returns:
        One info line per follow, never a disagreement.
    """
    lines = []
    for follow in snap.follows:
        label = snap.registry.resolve(follow.get("kind"), follow.get("ids"))
        if label is not None and follow.get("kind") == "show" and "owned" not in follow and "aired" not in follow:
            lines.append(
                f"[info] {snap.registry.titles[label]} | {label} | readFollows serves no owned and no aired (read as 0)"
            )
    return lines


def every_held(sheet: Mapping[str, Any] | None) -> int | None:
    """What a seasons read counts as owned: every held pair, specials and off-catalogue episodes included.

    This is the rule of ``readMediaSeasons`` (``app/library/reads.py``), which is NOT the rule of the follows
    and the incomplete list (owned among aired, ``app/library/catalogue.py``): two rules under one word.

    Args:
        sheet: The ``readMediaSeasons`` answer of a show, or None when it was not read.

    Returns:
        The number of distinct held episodes, or None when the seasons were not read.
    """
    if sheet is None:
        return None
    return sum(len(set(numbers)) for numbers in (sheet.get("owned") or {}).values())


def _owned_rule_line(
    title: str, label: str, op: str, value: int, sheet: Mapping[str, Any] | None
) -> list[Disagreement]:
    """The line that says two operations count « owned » by two rules and serve two numbers.

    Args:
        title: The medium's title.
        label: The medium's label.
        op: The operation that counts owned among aired.
        value: What it serves.
        sheet: The ``readMediaSeasons`` answer of the same show.

    Returns:
        One ``owned-rule`` disagreement when the numbers differ, else none. When the seasons read serves its
        ``tally`` (row 801: owned among aired, the very ``completeness()`` the follows and the incomplete list
        count by), the two operations count by ONE rule, and a difference is a ``counter`` against it.
    """
    tally = (sheet or {}).get("tally")
    if isinstance(tally, Mapping) and isinstance(tally.get("owned"), int):
        if tally["owned"] == value:
            return []
        return [Disagreement("counter", title, label, op, value, "readMediaSeasons.tally.owned", tally["owned"])]
    held = every_held(sheet)
    if held is None or held == value:
        return []
    return [
        Disagreement(
            "owned-rule",
            title,
            label,
            f"{op} (owned among aired)",
            value,
            "readMediaSeasons owned (every held pair)",
            held,
        )
    ]


def _follow_counters(snap: Snapshot) -> list[Disagreement]:
    """A follow's « owned / aired », and a season's counters, against the lists they count.

    Args:
        snap: What the walk read.

    Returns:
        One disagreement per counter that differs from its list.
    """
    found: list[Disagreement] = []
    registry = snap.registry
    for follow in snap.follows:
        label = registry.resolve(follow.get("kind"), follow.get("ids"))
        if label is None or follow.get("kind") != "show":
            continue
        # AN ABSENT COUNT IS 0, as the client reads it (follow-vocabulary.ts, followFraction): the line that says
        # « a follow serves no count » is `follows_without_counts`, apart from the disagreements.
        title, owned, aired = registry.titles[label], follow.get("owned") or 0, follow.get("aired") or 0
        panel = snap.completeness.get(label)
        if panel is not None:
            for name, mine, theirs in (
                ("owned", owned, _sum(s.get("owned") for s in panel["seasons"])),
                ("aired", aired, _sum(s.get("total") for s in panel["seasons"])),
            ):
                if mine != theirs:
                    found.append(
                        Disagreement(
                            "counter",
                            title,
                            label,
                            f"readFollows.{name}",
                            mine,
                            f"readFollowCompleteness (sum of seasons {name})",
                            theirs,
                        )
                    )
        found += _owned_rule_line(title, label, "readFollows.owned", owned, snap.seasons.get(label))
        derived = derive_owned(snap, label)
        found += _derived_owned_lines(title, label, "readFollows.owned", owned, derived)
        if derived is not None and aired != derived.aired:
            found.append(
                Disagreement(
                    "counter", title, label, "readFollows.aired", aired, "readMediaSeasons (aired)", derived.aired
                )
            )
    for show in snap.incomplete:
        label = registry.resolve("show", show.get("ids"))
        if label is None:
            continue
        found += _owned_rule_line(
            registry.titles[label],
            label,
            "readLibraryIncomplete.owned",
            show.get("owned") or 0,
            snap.seasons.get(label),
        )
        found += _derived_owned_lines(
            registry.titles[label],
            label,
            "readLibraryIncomplete.owned",
            show.get("owned") or 0,
            derive_owned(snap, label),
        )
    for label, panel in snap.completeness.items():
        for season in (panel or {}).get("seasons", []):
            episodes = season.get("episodes", [])
            held = sum(1 for e in episodes if e.get("state") == "in_library")
            announced = sum(1 for e in episodes if e.get("state") == "announced")
            for name, counter, listed in (
                ("owned", season.get("owned"), held),
                ("announced", season.get("announced"), announced),
                ("total", season.get("total"), len(episodes) - announced),
            ):
                if counter != listed:
                    found.append(
                        Disagreement(
                            "counter",
                            registry.titles[label],
                            f"{label} S{season.get('season', 0):02d}",
                            f"readFollowCompleteness.seasons[{season.get('season')}].{name}",
                            counter,
                            f"readFollowCompleteness.seasons[{season.get('season')}].episodes",
                            listed,
                        )
                    )
    return found


def check_one_tab(snap: Snapshot) -> list[Disagreement]:
    """Each acquisition sits in exactly one tab, the same on every list and on its journey.

    Args:
        snap: What the walk read.

    Returns:
        One disagreement per acquisition that sits in two tabs: its first two sources that differ.
    """
    found: list[Disagreement] = []
    for group in acquisition_groups(snap):
        sources = [(op, tab) for op, tab, _card in group.cards]
        ladder = snap.journeys.get(group.journey_id or "")
        if ladder is not None:
            closure = next((c.get("closure") for _o, _t, c in group.cards if c.get("closure") is not None), None)
            absorbed = next((c.get("absorbedBy") for _o, _t, c in group.cards if c.get("absorbedBy") is not None), None)
            journey = {"ladder": ladder, "closure": closure, "absorbedBy": absorbed}
            sources.append(("readJourney", tab_of(journey, "arrivals")))
        first = sources[0]
        other = next((s for s in sources[1:] if s[1] != first[1]), None)
        if other is not None:
            found.append(Disagreement("one-tab", group.title, group.key(), first[0], first[1], other[0], other[1]))
    return found


def _held_values(snap: Snapshot) -> dict[str, list[tuple[str, bool]]]:
    """What every operation says about whether the library holds each medium.

    Args:
        snap: What the walk read.

    Returns:
        By the medium's label, ``(operation, held)`` in the order the operations were read.
    """
    registry, held = snap.registry, {}

    def add(label: str | None, op: str, value: bool) -> None:
        if label is not None:
            held.setdefault(label, []).append((op, value))

    for item in snap.items:
        add(registry.resolve(item.get("kind"), item.get("ids")), "readLibraryItems", True)
    for show in snap.incomplete:
        add(registry.resolve("show", show.get("ids")), "readLibraryIncomplete", True)
    for label, answer in snap.membership.items():
        add(label, "readLibraryMembership", bool(answer.get("inLibrary")))
    for label, answer in snap.sheets.items():
        add(label, "readMediaSheet", bool(answer.get("owned")))
    for follow in snap.follows:
        if follow.get("kind") == "show" and (follow.get("owned") or 0) > 0:
            add(registry.resolve("show", follow.get("ids")), "readFollows", True)
    for label, panel in snap.completeness.items():
        if panel is not None and _sum(s.get("owned") for s in panel["seasons"]) > 0:
            add(label, "readFollowCompleteness", True)
    for group in acquisition_groups(snap):
        for op, _tab, card in group.cards:
            if any(r.get("rung") == "shelved" and r.get("state") == "done" for r in card.get("ladder") or []):
                add(group.label, op, True)
    return held


def check_held(snap: Snapshot) -> list[Disagreement]:
    """One value per medium for « the library holds it », on every operation that serves it.

    Args:
        snap: What the walk read.

    Returns:
        One disagreement per medium that one operation says is held and another says is not.
    """
    found: list[Disagreement] = []
    for label, values in _held_values(snap).items():
        said_yes = next((op for op, value in values if value), None)
        said_no = next((op for op, value in values if not value), None)
        if said_yes and said_no:
            found.append(
                Disagreement("held", snap.registry.titles[label], label, said_yes, "held", said_no, "not held")
            )
    return found


def _followed_values(snap: Snapshot) -> dict[str, list[tuple[str, bool]]]:
    """What every operation says about whether a medium is followed.

    Args:
        snap: What the walk read.

    Returns:
        By the medium's label, ``(operation, followed)``.
    """
    registry, followed = snap.registry, {}

    def add(label: str | None, op: str, value: bool) -> None:
        if label is not None:
            followed.setdefault(label, []).append((op, value))

    in_follows = {registry.resolve(f.get("kind"), f.get("ids")) for f in snap.follows}
    for label in in_follows:
        add(label, "readFollows", True)
    for label, panel in snap.completeness.items():
        add(label, "readFollowCompleteness", panel is not None)
    for group in acquisition_groups(snap):
        for op, _tab, card in group.cards:
            asked_by_follow = [a for a in card.get("requesters") or [] if a.get("via") == "follow"]
            if asked_by_follow and group.label is not None:
                add(group.label, f"{op}.requesters", True)
                if group.label not in in_follows:
                    add(group.label, "readFollows", False)
    return followed


def check_followed(snap: Snapshot) -> list[Disagreement]:
    """One value per medium for « it is followed », on every operation that serves it.

    Args:
        snap: What the walk read.

    Returns:
        One disagreement per medium that one operation says is followed and another says is not.
    """
    found: list[Disagreement] = []
    for label, values in _followed_values(snap).items():
        said_yes = next((op for op, value in values if value), None)
        said_no = next((op for op, value in reversed(values) if not value), None)
        if said_yes and said_no:
            found.append(
                Disagreement(
                    "followed", snap.registry.titles[label], label, said_yes, "followed", said_no, "not followed"
                )
            )
    return found


def _work_held(snap: Snapshot, group: Group) -> tuple[str, str] | None:
    """The operation that says the library holds the very work a card is of.

    Args:
        snap: What the walk read.
        group: The acquisition.

    Returns:
        The operation and what it says, or None when the work is not held (or cannot be told).
    """
    label = group.label
    if label is None:
        return None
    if snap.registry.kinds[label] == "movie":
        if (snap.membership.get(label) or {}).get("inLibrary"):
            return "readLibraryMembership", "held"
        return None
    sheet = snap.seasons.get(label)
    if sheet is None or group.season is None:
        return None
    owned = set(sheet.get("owned", {}).get(str(group.season), []))
    if group.episode is not None:
        return (
            ("readMediaSeasons", f"owned S{group.season:02d}E{group.episode:02d}") if group.episode in owned else None
        )
    aired = sheet.get("aired", {}).get(str(group.season))
    if aired and len(owned) >= aired:
        return "readMediaSeasons", f"owned {len(owned)} of {aired} aired of S{group.season:02d}"
    return None


def check_carded_but_done(snap: Snapshot) -> list[Disagreement]:
    """RM-1: no acquisition is both in a queue section and either has its journey ended or its medium held.

    Args:
        snap: What the walk read.

    Returns:
        One disagreement per live acquisition that is done by its journey or by the library.
    """
    found: list[Disagreement] = []
    for group in acquisition_groups(snap):
        live = next(((op, tab) for op, tab, _c in group.cards if tab in LIVE_TABS), None)
        if live is None:
            continue
        ladder = snap.journeys.get(group.journey_id or "")
        if ladder is not None and journey_ended(ladder):
            found.append(
                Disagreement(
                    "carded-but-done",
                    group.title,
                    group.key(),
                    live[0],
                    live[1],
                    "readJourney",
                    "ended (every rung done)",
                )
            )
        held = _work_held(snap, group)
        if held is not None:
            found.append(Disagreement("carded-but-done", group.title, group.key(), live[0], live[1], held[0], held[1]))
    return found


def check_queue_vs_follow(snap: Snapshot) -> list[Disagreement]:
    """RM-3, RM-4: the queue section against the follow status of the same episode.

    Judged: a card in flight (``now``) must read ``acquiring`` or ``absorbed`` on the follow, a card
    ``takeable`` must read ``to_grab``. The stopped and set-aside cards have no equivalent state on
    the follow status today, which ``NOT_YET`` says.

    Args:
        snap: What the walk read.

    Returns:
        One disagreement per judged card whose follow reads another state.
    """
    found: list[Disagreement] = []
    followed = {snap.registry.resolve(f.get("kind"), f.get("ids")): f for f in snap.follows}
    for group in acquisition_groups(snap):
        judged = next(((op, tab) for op, tab, _c in group.cards if tab in ("now", "takeable")), None)
        follow = followed.get(group.label)
        if judged is None or follow is None or group.label is None:
            continue
        accepted = STATES_ON_THE_WAY if judged[1] == "now" else STATES_TAKEABLE
        panel = snap.completeness.get(group.label)
        if follow.get("kind") == "movie" or panel is None or group.season is None:
            if follow.get("status") not in ({"now": "acquiring", "takeable": "to_grab"}[judged[1]],):
                found.append(
                    Disagreement(
                        "queue-vs-follow",
                        group.title,
                        group.key(),
                        judged[0],
                        judged[1],
                        "readFollows.status",
                        follow.get("status"),
                    )
                )
            continue
        season = next((s for s in panel["seasons"] if s.get("season") == group.season), None)
        states = [e for e in (season or {}).get("episodes", []) if group.episode in (None, e.get("episode"))]
        if group.episode is not None:
            state = states[0].get("state") if states else "not listed"
            verdict = state if state not in accepted else None
            value = state
        else:
            seen = sorted({e.get("state") for e in states})
            verdict = None if any(s in accepted for s in seen) else "x"
            value = ",".join(seen) or "not listed"
        if verdict is not None:
            label = f"S{group.season:02d}" + (f"E{group.episode:02d}" if group.episode is not None else "")
            found.append(
                Disagreement(
                    "queue-vs-follow",
                    group.title,
                    group.key(),
                    judged[0],
                    judged[1],
                    f"readFollowCompleteness {label}",
                    value,
                )
            )
    return found


def check_outage_waiting(snap: Snapshot) -> list[Disagreement]:
    """RM-6: each outage's ``waiting`` against the cards that show a wait on that tracker.

    Args:
        snap: What the walk read.

    Returns:
        One disagreement per tracker whose waiting count is not the number of acquisitions that
        wait on it, including a tracker cards wait on that no outage names.
    """
    waiting_on: dict[str, int] = {}
    for group in acquisition_groups(snap):
        trackers = {
            rung.get("tracker") or "(no tracker named)"
            for _op, _tab, card in group.cards
            for rung in card.get("ladder") or []
            if rung.get("reason") == TRACKER_OUTAGE
        }
        for tracker in trackers:
            waiting_on[tracker] = waiting_on.get(tracker, 0) + 1
    found: list[Disagreement] = []
    outages = snap.queue.get("outages") or []
    named = {o.get("tracker") for o in outages}
    for outage in outages:
        tracker, cards = outage.get("tracker"), waiting_on.get(outage.get("tracker"), 0)
        if outage.get("waiting") != cards:
            found.append(
                Disagreement(
                    "outage-waiting",
                    f"(outage {tracker})",
                    f"tracker:{tracker}",
                    f"readAcquisitionQueue.outages[{tracker}].waiting",
                    outage.get("waiting"),
                    f"readAcquisitionQueue cards waiting on {tracker}",
                    cards,
                )
            )
    for tracker, cards in waiting_on.items():
        if tracker not in named:
            found.append(
                Disagreement(
                    "outage-waiting",
                    f"(outage {tracker})",
                    f"tracker:{tracker}",
                    f"readAcquisitionQueue.outages[{tracker}]",
                    "absent",
                    f"readAcquisitionQueue cards waiting on {tracker}",
                    cards,
                )
            )
    return found


CHECKS = (
    check_counters,
    check_one_tab,
    check_held,
    check_followed,
    check_carded_but_done,
    check_queue_vs_follow,
    check_outage_waiting,
)


# ---------------------------------------------------------------------------
# The walk
# ---------------------------------------------------------------------------


class Api:
    """Sequential reads of one environment, each followed by a pause.

    Attributes:
        calls: How many requests were sent.
    """

    def __init__(self, base_url: str, transport: Transport, pause: float, sleep: Callable[[float], None]) -> None:
        """Bind the walk to one environment.

        Args:
            base_url: The environment's public address.
            transport: Sends one request and answers its status and its JSON body.
            pause: The pause after each GET, in seconds.
            sleep: The sleep that makes the pause.
        """
        self.base_url = base_url.rstrip("/")
        self.transport = transport
        self.pause = pause
        self.sleep = sleep
        self.calls = 0

    def get(self, path: str, params: Mapping[str, Any] | None = None, *, allow_404: bool = False) -> Any:
        """Read one operation; its answer, or a ``ReadFailure``.

        Args:
            path: The path under ``/api/v1``.
            params: The query parameters.
            allow_404: Whether a 404 is an answer (the follow panel of a medium nobody follows).

        Returns:
            The JSON answer; None for an allowed 404.

        Raises:
            ReadFailure: The operation answered an error or its page cannot be read.
        """
        self.calls += 1
        try:
            status, body = self.transport("GET", API + path, params, None)
        finally:
            self.sleep(self.pause)
        if status == 404 and allow_404:
            return None
        if status != 200:
            raise ReadFailure(f"answered {status}" if status != NO_ANSWER else "no answer")
        if body is UNREADABLE:
            raise ReadFailure("answered a page that cannot be read")
        return body


def read_env_file(path: Path) -> dict[str, str]:
    """Read ``KEY=VALUE`` lines, ignoring comments and blank lines.

    Args:
        path: The file; a missing file is an empty mapping.

    Returns:
        The variables, their quotes removed.
    """
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip().removeprefix("export ")
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, _, value = line.partition("=")
        values[name.strip()] = value.strip().strip("'\"")
    return values


def _read(
    snap: Snapshot,
    api: Api,
    operation: str,
    path: str,
    params: Mapping[str, Any] | None = None,
    *,
    allow_404: bool = False,
) -> Any:
    """Read one operation into the snapshot's failures when it fails.

    Args:
        snap: The snapshot that collects failures.
        api: The environment.
        operation: The operation's id, named in a failure line.
        path: The path under ``/api/v1``.
        params: The query parameters.
        allow_404: Whether a 404 is an answer.

    Returns:
        The answer, or the ``UNREADABLE`` sentinel when it failed.
    """
    try:
        return api.get(path, params, allow_404=allow_404)
    except ReadFailure as failure:
        snap.failures.append(f"[read-failure] {operation} GET {API}{path} {failure}")
        return UNREADABLE


def _walk_listing(snap: Snapshot, api: Api) -> None:
    """Read the library listing to its last page.

    Args:
        snap: The snapshot to fill.
        api: The environment.
    """
    seen = 0
    for page in range(PAGE_CEILING):
        answer = _read(snap, api, "readLibraryItems", "/library/items", {"page": page, "sort": "az"})
        if answer is UNREADABLE:
            return
        if page == 0:
            snap.counts = {k: answer[k] for k in ("total", "matching", "loaded") if isinstance(answer.get(k), int)}
        snap.items += answer["items"]
        seen += len(answer["items"])
        if not answer["items"] or seen >= answer.get("matching", 0):
            return
    snap.failures.append(
        f"[read-failure] readLibraryItems GET {API}/library/items still paging after {PAGE_CEILING} pages"
    )


def _fetch_medium(snap: Snapshot, api: Api, label: str, *, sheet: bool, membership: bool, seasons: bool) -> bool:
    """Read the per-medium operations a medium still lacks.

    Args:
        snap: The snapshot to fill.
        api: The environment.
        label: The medium's label.
        sheet: Whether to read the media sheet.
        membership: Whether to read the library membership.
        seasons: Whether to read the seasons.

    Returns:
        True when every read asked for is in the snapshot.
    """
    registry = snap.registry
    provider, value = registry.preferred(label)
    kind = registry.kinds[label]
    ok = True
    if membership and label not in snap.membership:
        answer = _read(
            snap, api, "readLibraryMembership", "/library/membership", {"provider": provider, "providerId": value}
        )
        if answer is UNREADABLE:
            ok = False
        else:
            snap.membership[label] = answer
            registry.register(answer.get("kind"), answer.get("ids"), registry.titles[label])
    if sheet and label not in snap.sheets:
        answer = _read(snap, api, "readMediaSheet", f"/media/{provider}/{quote(value, safe='')}", {"kind": kind})
        if answer is UNREADABLE:
            ok = False
        else:
            snap.sheets[label] = answer
    if seasons and kind == "show" and label not in snap.seasons:
        answer = _read(
            snap, api, "readMediaSeasons", f"/media/{provider}/{quote(value, safe='')}/seasons", {"kind": kind}
        )
        if answer is UNREADABLE:
            ok = False
        else:
            snap.seasons[label] = answer
    return ok


def walk(api: Api) -> tuple[Snapshot, dict[str, tuple[int, int]]]:
    """Read every operation that serves an answer about a medium, a follow or an acquisition.

    Args:
        api: The signed-in environment.

    Returns:
        What was read, and the coverage: ``(walked, served)`` for media, follows and acquisitions.
    """
    snap = Snapshot()
    registry = snap.registry
    _walk_listing(snap, api)
    for operation, path, attribute in (
        ("readLibraryCategories", "/library/categories", "categories"),
        ("readLibraryIncomplete", "/library/incomplete", "incomplete"),
        ("readFollows", "/acquisition/followed", "follows"),
        ("readAcquisitionQueue", "/acquisition/to-handle", "queue"),
        ("readStaging", "/staging/media", "staging"),
    ):
        answer = _read(snap, api, operation, path)
        if answer is not UNREADABLE:
            setattr(snap, attribute, answer)
    for entry in [*snap.items, *snap.incomplete, *snap.follows]:
        registry.register(entry.get("kind"), entry.get("ids"), entry.get("title"))
    for lists in (snap.queue, snap.staging):
        for cards in lists.values():
            for entry in cards if isinstance(cards, list) else []:
                if "journeyId" in entry or "acquisitionId" in entry or "mediaId" in entry:
                    registry.register(entry.get("kind"), entry.get("ids"), entry.get("title"))
    media = {registry.resolve(i.get("kind"), i.get("ids")) for i in snap.items} - {None}
    follows = {registry.resolve(f.get("kind"), f.get("ids")) for f in snap.follows} - {None}
    incomplete = {registry.resolve("show", s.get("ids")) for s in snap.incomplete} - {None}

    media_ok = sum(
        _fetch_medium(snap, api, label, sheet=True, membership=True, seasons=label in follows | incomplete)
        for label in sorted(media)
    )
    follows_ok = 0
    for follow in snap.follows:
        label = registry.resolve(follow.get("kind"), follow.get("ids"))
        if label is None:
            snap.failures.append(
                f"[read-failure] readFollows follow {follow.get('title')!r} carries no id to address it by"
            )
            continue
        ok = label in media or _fetch_medium(snap, api, label, sheet=True, membership=True, seasons=False)
        ok = _fetch_medium(snap, api, label, sheet=False, membership=False, seasons=True) and ok
        provider, value = registry.preferred(label)
        answer = _read(
            snap,
            api,
            "readFollowCompleteness",
            f"/acquisition/followed/{quote(f'{provider}:{value}', safe='')}/completeness",
            allow_404=True,
        )
        if answer is not UNREADABLE:
            snap.completeness[label] = answer
            follows_ok += int(ok)
    groups = acquisition_groups(snap)
    acquisitions_ok = 0
    for group in groups:
        snap.unidentified += int(group.label is None)
        group_ok = True
        if group.journey_id and group.journey_id not in snap.journeys:
            ladder = _read(snap, api, "readJourney", f"/acquisition/journeys/{quote(group.journey_id, safe='')}")
            if ladder is UNREADABLE:
                group_ok = False
            else:
                snap.journeys[group.journey_id] = ladder
        if group.label is not None and any(tab in LIVE_TABS for _o, tab, _c in group.cards):
            group_ok = _fetch_medium(snap, api, group.label, sheet=False, membership=True, seasons=True) and group_ok
        acquisitions_ok += int(group_ok)
    snap.calls = api.calls
    coverage = {
        "media": (media_ok, snap.counts.get("total", len(media))),
        "follows": (follows_ok, len(snap.follows)),
        "acquisitions": (acquisitions_ok, len(groups)),
    }
    return snap, coverage


# ---------------------------------------------------------------------------
# The environment
# ---------------------------------------------------------------------------


def _urllib_transport(base_url: str, timeout: float = 60.0) -> Transport:
    """The real transport: urllib over HTTPS with the session's cookie jar.

    Args:
        base_url: The environment's public address.
        timeout: The seconds a request may take.

    Returns:
        A transport that answers ``(status, JSON)``, status 0 when nothing answered.
    """
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def send(method: str, path: str, params: Mapping[str, Any] | None, body: Any) -> tuple[int, Any]:
        url = base_url.rstrip("/") + path + (f"?{urlencode(params)}" if params else "")
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(url, data=data, method=method)  # noqa: S310 - the public address, https only
        request.add_header("Accept", "application/json")
        request.add_header("User-Agent", "check-served-agreement")
        if data is not None:
            request.add_header("Content-Type", "application/json")
        try:
            with opener.open(request, timeout=timeout) as response:
                status, raw = response.status, response.read()
        except urllib.error.HTTPError as error:
            status, raw = error.code, error.read()
        except (urllib.error.URLError, TimeoutError, OSError):
            return NO_ANSWER, UNREADABLE
        try:
            return status, json.loads(raw) if raw else None
        except ValueError:
            return status, UNREADABLE

    return send


def _is_loopback(host: str) -> bool:
    """Whether a host is this machine.

    Args:
        host: The host of the address.

    Returns:
        True for ``localhost``, ``127.*``, ``::1`` and ``0.0.0.0``.
    """
    return host in ("localhost", "::1", "0.0.0.0") or host.startswith("127.")  # noqa: S104 - a refusal list, not a bind


def main(
    argv: list[str] | None = None,
    *,
    transport: Transport | None = None,
    env: Mapping[str, str] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    out: TextIO | None = None,
) -> int:
    """Walk one environment and print what disagrees.

    Args:
        argv: The command line; ``sys.argv`` by default.
        transport: Sends the requests; urllib on the public address by default (the tests' door).
        env: The variables that hold the sign-in pair; ``~/.env`` and the process by default.
        sleep: The sleep that makes the pause between calls.
        out: Where the report goes; stdout by default.

    Returns:
        0 when every answer agrees and the walk reached everything; 1 otherwise; 2 on a usage error.
    """
    out = out or sys.stdout

    def say(text: str) -> None:
        print(text, file=out)

    parser = argparse.ArgumentParser(description="Read-only walk of the v1 API: every served answer agrees.")
    parser.add_argument("--base-url", required=True, help="the environment's PUBLIC address, https://...")
    parser.add_argument("--pause", type=float, default=0.25, help="seconds to pause after every call (default 0.25)")
    arguments = parser.parse_args(argv)
    parsed = urlparse(arguments.base_url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or _is_loopback(parsed.hostname):
        say("the walk goes through the environment's public address, never the machine's own port")
        return 2
    variables = dict(env) if env is not None else {**read_env_file(Path.home() / ".env"), **os.environ}
    missing = [v for v in (LOGIN_VARIABLE, PASSWORD_VARIABLE) if not variables.get(v)]
    if missing:
        say(f"sign-in pair missing: {', '.join(missing)} (set them in ~/.env)")
        return 1
    send = transport or _urllib_transport(arguments.base_url)
    api = Api(arguments.base_url, send, arguments.pause, sleep)
    started = time.monotonic()
    status, _answer = send(
        "POST",
        f"{API}/auth/login",
        None,
        {"email": variables[LOGIN_VARIABLE], "password": variables[PASSWORD_VARIABLE]},
    )
    if status != 200:
        say(f"sign-in failed: the environment answered {status}")
        return 1
    try:
        try:
            commit = api.get("/health").get("buildCommit", "unknown")
        except (ReadFailure, AttributeError):
            commit = "unreadable"
        snap, coverage = walk(api)
    finally:
        send("POST", f"{API}/auth/logout", None, None)
    disagreements = [d for check in CHECKS for d in check(snap)]
    short = [name for name, (walked, served) in coverage.items() if walked < served]
    saw_nothing = not any(walked for walked, _served in coverage.values())
    say(f"served commit: {commit}")
    say(
        "coverage: "
        + ", ".join(f"{name} {walked}/{served}" for name, (walked, served) in coverage.items())
        + (f", cards with no usable id {snap.unidentified}" if snap.unidentified else "")
    )
    for name, phase in NOT_YET:
        say(f"cannot be checked yet: {name} ({phase})")
    for failure in snap.failures:
        say(failure)
    for disagreement in disagreements:
        say(disagreement.line())
    for info in follows_without_counts(snap):
        say(info)
    if saw_nothing:
        say("walked nothing: no medium, no follow, no acquisition — an empty answer is not proof")
    if short:
        say(f"walked fewer than served: {', '.join(short)}")
    failed = bool(disagreements or snap.failures or short or saw_nothing or commit == "unreadable")
    say(
        f"{len(disagreements)} disagreement(s) ({split_by_kind(disagreements)}), {len(snap.failures)} read failure(s), {api.calls + 1} calls "
        f"in {time.monotonic() - started:.0f} s: " + ("FAIL" if failed else "every served answer agrees")
    )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
