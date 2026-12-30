"""Plex match coherence guard — align Plex's match with the pipeline's IDs.

The problem this closes: Plex's modern agents ignore the Kodi NFOs the pipeline
writes, so Plex matches on folder/file names alone — and its fuzzy match has
picked the WRONG entry for films the pipeline had identified exactly (an empty
IMDb stub for « The Gentlemen », a non-existent IMDb id for « On l'appelait
Robin des Bois », both 2026-08-24). Folder and file names are the settled Kodi
canonical contract and are NEVER modified to carry a match hint, so the
correction is applied over the Plex API instead:

- the section listing locates the item's Plex entry by path — movies via
  ``Media/Part.file``, shows via the episode listing (``?type=4``,
  ``grandparentRatingKey``), because a show-level listing carries no path;
- ``GET /library/metadata/{key}`` reads the item's provider ``Guid`` set;
- ``GET …/matches?manual=1&title={tmdb|tvdb}-{id}`` resolves the pipeline's
  canonical id — and only a resolution to EXACTLY ONE candidate is ever acted
  on, never ``candidates[0]`` on faith;
- ``PUT …/match?guid=…`` applies it — no prior ``unmatch`` needed, so a failed
  repair never leaves an item unmatched behind — and the item is re-read after
  the PUT: ``repaired`` is only reported when the canonical guid is there.

Fail-soft is the whole contract: a Plex outage, a read-only token or an item
Plex has not scanned yet must never break anything — the guard is an
operator-upkeep layer (maintenance family), not a dispatch gate. Every Plex
failure degrades to a reported per-item state; nothing raises.

One caller is not an operator: the Plex subscriber runs :func:`align_dispatched_movie`
once per dispatched film, because the Movie agent does not read the ``.plexmatch``
hint (« L'Odyssée », 2026-12-12) and nothing else compares Plex's guid with the
folder's id right after a dispatch; and :func:`align_dispatched_show` once per
dispatched show, on the ``tvshow.nfo`` tvdb id, for the same reason. Those two never replace
a match a person confirmed, nor one on an item that was in Plex before the filing
(:class:`Filing`): Plex does not say whether a match was made by hand.

Import direction: maintenance leaf — may import api/ and indexer/; the CLI,
:func:`check_folder`'s caller (a tunnel's Plex check) and the Plex subscriber import
it (lazily, from the thread that already talks to Plex).
"""

from __future__ import annotations

import re
import sqlite3
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from personalscraper.api.plex import PlexClient, PlexItem
from personalscraper.conf.sandbox_guard import under_own_root
from personalscraper.indexer.external_ids import ExternalIds, ProviderIds
from personalscraper.logger import get_logger

log = get_logger("maintenance.plex_guard")

#: Canonical provider per media family, by indexer ``kind``, then the one that
#: names a medium the first does not know (a show known by TMDB only). Movies are
#: identified by TMDB, shows by TVDB — the same authority the scraper's
#: provider resolution settles on. The provider name feeds the
#: ``{provider}-{id}`` match hint.
_PROVIDERS_BY_KIND: dict[str, tuple[str, str]] = {"movie": ("tmdb", "tvdb"), "show": ("tvdb", "tmdb")}

#: Placeholder series ids the indexer refuses to treat as identity — the same
#: values as ``item_repo._PLACEHOLDER_PROVIDER_IDS``, applied the same way
#: (stripped and lowercased before the comparison).
_PLACEHOLDER_IDS = frozenset({"", "0", "none"})

#: Post-match verification: how many re-reads, how far apart. The live server
#: proved the match is eventual-consistent: the first re-read still showed the
#: old guids while Plex had applied the match, and a SHOW's new guid took about
#: 20 s to read back (Plex fetches the show's metadata first) — a 2.4 s window
#: reported ``repair_failed`` for a match that had taken. The window is 30 s
#: (16 reads, 2 s apart); a repair that took exits on the first read that sees
#: it, so only a match that really did not take pays the whole wait. Bounded,
#: because a guard that hangs on a broken server would be the one thing the
#: fail-soft contract forbids.
_VERIFY_ATTEMPTS = 16
_VERIFY_DELAY = 2.0

#: Finding states — a closed set so the CLI and the JSON output speak one
#: language and the tests can pin the transitions.
STATE_ALIGNED = "aligned"
STATE_MISALIGNED = "misaligned"
STATE_REPAIRED = "repaired"
STATE_REPAIR_FAILED = "repair_failed"
STATE_NOT_FOUND = "not_found"
STATE_NO_IDS = "no_ids"
STATE_PLEX_ERROR = "plex_error"
STATE_NO_CANDIDATE = "no_candidate"
STATE_AMBIGUOUS = "ambiguous"
#: A sandbox (preprod, dev) shares prod's Plex server: it re-matches no item outside its own roots.
STATE_OUTSIDE_SANDBOX = "outside_sandbox"
#: After a dispatch: Plex shows another medium on an item it had before the filing, which is left as it is.
STATE_KEPT = "kept"
#: After a dispatch: Plex shows another medium, which a person confirmed for this folder.
STATE_CONFIRMED = "confirmed"

#: What opens the guid Plex gives an item it recognised as nothing.
_LOCAL_GUID: Final = "local://"

#: Post-dispatch alignment: how often, how far apart, Plex is asked for the
#: dispatched folder's item. The refresh is asynchronous — Plex scans the folder
#: after answering — so the item may not exist yet on the first read. Bounded,
#: because the caller is the dispatch's own thread and a Plex that never learns
#: the folder must end in a warning, not a hang.
_ALIGN_ATTEMPTS = 8
_ALIGN_DELAY = 5.0

#: The ``.plexmatch`` lines the alignment reads. A movie's file carries a
#: ``tmdbid`` and no ``tvdbid``; a show's carries a ``tvdbid``. Hint names are
#: case-insensitive in Plex, and so are these.
_PLEXMATCH_TMDB = re.compile(r"^\s*tmdbid\s*:\s*(\d+)\s*$", re.IGNORECASE | re.MULTILINE)
_PLEXMATCH_TVDB = re.compile(r"^\s*tvdbid\s*:", re.IGNORECASE | re.MULTILINE)


def norm_path(path: str) -> str:
    """Fold a path for comparison: NFC + casefold.

    The indexer stores NFC while macFUSE/NTFS directories can surface NFD
    (a documented divergence on these disks), and the same folder can come
    back with different casing after a rename — the repo's own linker joins
    with ``COLLATE NOCASE`` for exactly this reason. The guard compares
    paths the same way: comparing raw strings would report « not found »
    for an item Plex holds under a cosmetically different path.

    Args:
        path: Any absolute path.

    Returns:
        The folded form, for equality/prefix comparison only.
    """
    return unicodedata.normalize("NFC", path).casefold()


#: The year Plex appends to a title it displays: « Vina (2025) ».
_TITLE_YEAR: Final = re.compile(r"\s*\((?:18|19|20)\d{2}\)\s*$")


def _norm_title(title: str) -> str:
    """Fold a title for comparison: NFC + casefold + punctuation stripped.

    Titles on Plex and in the indexer can differ cosmetically (accents,
    case, apostrophes, punctuation). The guard never matches ON the title —
    the id is the identity — but it compares titles to SURFACE a suspicious
    pair, and that comparison must not cry wolf over cosmetics.

    Args:
        title: A stored or displayed title.

    Returns:
        The folded form.
    """
    folded = unicodedata.normalize("NFC", title).casefold()
    return "".join(ch for ch in folded if ch.isalnum())


@dataclass
class PlexGuardFinding:
    """One item's verdict against Plex.

    Attributes:
        item_id: Indexer ``media_item.id``.
        title: Stored title — logged and reported, never used for matching.
        state: One of the ``STATE_*`` constants.
        canonical_provider: Provider the pipeline identifies the item with
            (``"tmdb"`` / ``"tvdb"``), ``None`` when the item carries no
            usable id.
        canonical_id: The provider id itself, ``None`` when absent.
        rating_key: Plex item id, when Plex could be asked.
        plex_guids: The guids Plex reported for the item (empty when the item
            was not read).
        plex_own_guid: The item's own guid, what Plex matched it to; ``local://…`` or empty when to nothing.
        plex_title: The title Plex displays for the item — surfaced so the
            operator can spot a right-guid/wrong-title entry by eye.
        dispatch_path: The folder the guard looked for, as stored in the
            indexer — surfaced so a ``not_found`` is inspectable.
        title_suspect: True when the item is ALIGNED by guid but Plex's
            displayed title matches neither the stored title nor the original
            title. An informational flag, NOT a repair target: the id is the
            identity, and the repair API could not fix a title that already
            carries the right guid. The operator decides.
        plex_files: The media files Plex lists for the item, a show's being its episodes': what tells
            an episode Plex shows from one it has not scanned.
        plex_updated_at: When Plex last changed the item, epoch seconds; ``None`` when it was not read or gives none.
        plex_year: The year Plex displays for the item, on the same terms.
        plex_added_at: When the item entered Plex's library, on the same terms.
    """

    item_id: int
    title: str
    state: str
    canonical_provider: str | None = None
    canonical_id: str | None = None
    rating_key: str | None = None
    plex_guids: list[str] = field(default_factory=list)
    plex_own_guid: str = field(default="", repr=False)
    plex_title: str | None = None
    dispatch_path: str | None = None
    title_suspect: bool = False
    plex_files: tuple[str, ...] = field(default=(), repr=False)
    plex_updated_at: int | None = field(default=None, repr=False)
    plex_year: int | None = field(default=None, repr=False)
    plex_added_at: int | None = field(default=None, repr=False)


@dataclass
class PlexGuardResult:
    """Top-level container for ``library_plex_guard.json`` (repair mode only).

    The dry-run writes NOTHING, the report included; a repair run persists the
    result so the operator can re-read what the run changed without trusting
    the console scrollback.

    Attributes:
        checked_at: ISO 8601 timestamp of the run.
        dry_run: Whether repairs were only reported (no ``match`` PUT).
        item_ids: The targeted item ids, or ``None`` for a full sweep.
        aligned_count: Items whose Plex guids already carry the canonical id.
        repaired_count: Items re-matched over the API AND verified after.
        skipped_count: Everything else: no usable ids, not found, Plex error,
            no/ambiguous candidate, repair failed, title mismatch, and — in
            dry-run — the misaligned items themselves (the CLI subtracts them
            for its « would repair » line).
        findings: Per-item verdicts, in indexer order.
    """

    checked_at: str
    dry_run: bool
    item_ids: list[int] | None
    aligned_count: int
    repaired_count: int
    skipped_count: int
    findings: list[PlexGuardFinding] = field(default_factory=list)


@dataclass(frozen=True)
class _Target:
    """One indexer item the guard must check (internal)."""

    item_id: int
    title: str
    kind: str
    dispatch_path: Path
    external_ids_json: str
    original_title: str | None = None


def run_plex_guard(
    *,
    client: PlexClient,
    connection: sqlite3.Connection | None,
    repair: bool,
    item_ids: list[int] | None = None,
    now: str | None = None,
) -> PlexGuardResult:
    """Compare Plex's match against the pipeline's ids, and repair on request.

    The sweep requires the indexer DB (an open ``connection``): both the dispatch
    path and the canonical ids live there, and a filesystem walk cannot
    substitute — a folder name is exactly what must never carry the identity.
    With *item_ids* set, only those items are checked, bypassing no predicate
    (aligned items are checked too — that IS the check).

    Args:
        connection: Open indexer SQLite connection, or ``None`` (empty sweep —
            the CLI validates this before calling).
        client: Plex client whose methods are all fail-soft already.
        repair: When True, a misaligned item with an exact candidate gets the
            ``match`` PUT. When False, it is reported as ``misaligned`` and
            nothing is written.
        item_ids: Target exactly these indexer item ids (``--item-id`` is
            repeatable), or ``None`` for every dispatched item with canonical
            ids.
        now: ISO 8601 timestamp for the report (tests inject a fixed one;
            production passes ``datetime.now(timezone.utc).isoformat()``).

    Returns:
        The aggregated result. Never raises: a Plex failure is a per-item
        ``plex_error`` finding, not an exception.
    """
    targets = _collect_targets(connection, item_ids)

    # The path index is shared across the sweep: each section is listed once
    # (movies by their part paths, shows by their episode paths), and the
    # listing does not change between items of the same run.
    path_index: dict[str, PlexItem] = {}
    failed_sections: set[str] = set()
    listed_sections: set[str] = set()

    result = PlexGuardResult(
        checked_at=now or "unknown",
        dry_run=not repair,
        item_ids=item_ids,
        aligned_count=0,
        repaired_count=0,
        skipped_count=0,
    )

    for target in targets:
        finding = _check_target(client, target, path_index, failed_sections, listed_sections, repair)
        result.findings.append(finding)
        if finding.state == STATE_ALIGNED:
            result.aligned_count += 1
        elif finding.state == STATE_REPAIRED:
            result.repaired_count += 1
        else:
            result.skipped_count += 1

    log.info(
        "plex_guard_done",
        checked=len(result.findings),
        aligned=result.aligned_count,
        repaired=result.repaired_count,
        skipped=result.skipped_count,
        dry_run=result.dry_run,
    )
    return result


def provider_guids(finding: PlexGuardFinding) -> list[str]:
    """The guids of the item Plex lists that name a provider's medium.

    Args:
        finding: The comparison, of an item Plex lists.

    Returns:
        Them; none for an item not matched yet, or matched to a medium of Plex's own no provider numbers.
    """
    return [guid for guid in finding.plex_guids if not guid.startswith(_LOCAL_GUID)]


def is_recognised(finding: PlexGuardFinding) -> bool:
    """Whether Plex matched the item it lists to some medium.

    Args:
        finding: The comparison, of an item Plex lists.

    Returns:
        ``False`` when what it displays is the file's own name.
    """
    own = finding.plex_own_guid
    return bool(provider_guids(finding)) or bool(own and not own.startswith(_LOCAL_GUID))


def brought_since(finding: PlexGuardFinding, since: int) -> bool:
    """Whether the item Plex lists entered its library with a filing, rather than before it.

    Plex does not say whether a match was made by hand: one on an item that was there before may be.

    Args:
        finding: The comparison, of an item Plex lists.
        since: When the filing began, epoch seconds.

    Returns:
        Whether it did, an item Plex gives no date for included.
    """
    if finding.plex_added_at is None or finding.plex_added_at >= since:
        return True
    # A NEW FILM MAY TAKE ITS FILE'S DATE for its own: a film kept from before keeps the date of the file replaced.
    files = [Path(name) for name in finding.plex_files]
    return len(files) == 1 and files[0].exists() and int(files[0].stat().st_mtime) == finding.plex_added_at


@dataclass(frozen=True)
class Filing:
    """What tells a match that came with a filing, which may be put right, from one a person may have made.

    Attributes:
        since: When the filing began, epoch seconds.
        confirmed: Says whether a person confirmed the match Plex shows on a folder. It raises when it cannot be
            read: nothing is then sent.
        new_folder: Whether the filing made the folder.
    """

    since: int
    confirmed: Callable[[Path, PlexGuardFinding], bool]
    new_folder: bool = False

    def may_replace(self, folder: Path, finding: PlexGuardFinding) -> bool:
        """Whether another match may be sent over the one Plex shows.

        Args:
            folder: The filed folder.
            finding: The comparison, of an item Plex lists.

        Returns:
            ``True`` for an item matched to nothing, and for one this filing brought.
        """
        if not is_recognised(finding) or brought_since(finding, self.since):
            return True
        # A show too may take the date of its files, which are all this filing's when it made the folder.
        return self.new_folder and any(
            int(path.stat().st_mtime) == finding.plex_added_at for path in folder.rglob("*") if path.is_file()
        )


def check_folder(
    client: PlexClient,
    *,
    folder: Path,
    kind: str,
    title: str,
    original_title: str | None,
    external_ids: ExternalIds,
) -> PlexGuardFinding:
    """Compare Plex's match on one dispatched folder with the identity given, writing nothing.

    The guard's own comparison, for a caller that holds the folder and its identity without the
    indexer (a tunnel's Plex check). A misaligned item is reported ``misaligned`` as read, no
    candidate searched: the caller acts on none, and a failed search must not hide what was read.

    Args:
        client: Plex client.
        folder: The media folder, as Plex would index it.
        kind: ``"movie"`` or ``"show"``.
        title: The title held, which a right guid's displayed title is compared with.
        original_title: Its original title, when known.
        external_ids: The provider ids held; the family's canonical one is compared.

    Returns:
        The finding, its ``item_id`` ``0`` (no indexer item). Never raises: a Plex failure is
        ``plex_error``.
    """
    target = _Target(
        item_id=0,
        title=title,
        kind=kind,
        dispatch_path=folder,
        external_ids_json=external_ids.model_dump_json(),
        original_title=original_title,
    )
    return _check_target(client, target, {}, set(), set(), repair=False, resolve=False)


def _collect_targets(connection: sqlite3.Connection | None, item_ids: list[int] | None) -> list[_Target]:
    """Build the guard's target list from the indexer DB.

    Both paths require the DB — the CLI exits before calling when it is not
    openable. A target without a dispatch path is dropped here and reported
    nowhere: there is nothing Plex could be asked about it, and it must not
    inflate the skipped count as if a check had been attempted.

    Args:
        connection: Open indexer connection (``None`` yields an empty sweep).
        item_ids: Item fast-path, mirroring ``library-rescrape``'s ``--item-id``
            but repeatable — ``None`` means the full dispatched sweep.

    Returns:
        The targets to check, in indexer order (insertion order — the
        repository's listing query has no explicit ORDER BY).
    """
    if connection is None:
        return []
    from personalscraper.indexer.repos import item_repo as _item_repo  # noqa: PLC0415

    targets: list[_Target] = []
    if item_ids is not None:
        for item_id in item_ids:
            item = _item_repo.get_by_id(connection, item_id)
            if item is None:
                log.warning("plex_guard_item_id_not_found", item_id=item_id)
                continue
            path_attribute = _item_repo.get_attr(connection, item_id, _item_repo._ATTR_DISPATCH_PATH)
            if path_attribute is None or not path_attribute.value:
                log.warning("plex_guard_item_id_no_dispatch_path", item_id=item_id, title=item.title)
                continue
            targets.append(
                _Target(
                    item_id=item.id,
                    title=item.title,
                    kind=item.kind,
                    dispatch_path=Path(path_attribute.value),
                    external_ids_json=item.external_ids_json or "",
                )
            )
        return targets

    for row_item, _dispatch_disk, dispatch_path in _item_repo.list_all_dispatch_items(connection):
        targets.append(
            _Target(
                item_id=row_item.id,
                title=row_item.title,
                kind=row_item.kind,
                dispatch_path=Path(dispatch_path),
                external_ids_json=row_item.external_ids_json or "",
                original_title=row_item.original_title,
            )
        )
    return targets


def _canonical_ids(target: _Target) -> tuple[str, str] | None:
    """Extract the item's canonical (provider, id) pair.

    The provider is the media family's, else the other one when it alone names
    the medium (:data:`_PROVIDERS_BY_KIND`); the id is that provider's
    series-level id in ``external_ids_json``. A missing, placeholder or
    non-string id means « no identity » — the guard must not invent a hint out
    of it, so with neither it returns ``None`` and the item is skipped.

    Args:
        target: The indexer item to read.

    Returns:
        ``(provider, id)``, or ``None`` when the item carries no usable id.
    """
    providers = _PROVIDERS_BY_KIND.get(target.kind)
    if providers is None:
        # Not a movie or a show — the guard's scope is the two matchable
        # families; anything else is deliberately not checked.
        return None
    try:
        ids = ExternalIds.model_validate_json(target.external_ids_json)
    except Exception as exc:  # noqa: BLE001 — a broken payload skips the item, never the run
        log.warning(
            "plex_guard_external_ids_unparseable",
            item_id=target.item_id,
            title=target.title,
            error=type(exc).__name__,
        )
        return None
    for provider in providers:
        raw_id = getattr(ids, provider).series_id
        if isinstance(raw_id, str) and raw_id.strip().lower() not in _PLACEHOLDER_IDS:
            return provider, raw_id.strip()
    return None


def _plex_item_for(
    target: _Target,
    client: PlexClient,
    path_index: dict[str, PlexItem],
    failed_sections: set[str],
    listed_sections: set[str],
) -> PlexItem | None:
    """Resolve the target's folder to its Plex item, by path.

    The dispatched folder is a directory; the join is a prefix test on a path
    boundary (same discipline as ``PlexClient.section_for`` — ``/medias`` must
    never match ``/medias-old``), and BOTH sides are NFC-casefolded before the
    comparison: the indexer stores NFC while these disks can surface NFD, and
    casing can drift after a rename. The section is resolved by the SAME
    method the refresh trigger uses (longest Location prefix), so the guard
    and the refresh can never disagree about which library a folder belongs
    to.

    The index is shared across the sweep and covers BOTH families: movies join
    by their ``Part.file`` paths from the plain listing; shows join by their
    episode paths from the ``?type=4`` listing (their own listing carries no
    path at all — verified live). A failed listing is remembered in
    *failed_sections* so a broken section is not re-queried once per item.

    Args:
        target: The indexer item to locate in Plex.
        client: Plex client (``sections`` is cached by the client itself).
        path_index: Mutable sweep-level ``folded path → PlexItem`` map, filled
            once per section.
        failed_sections: Mutable sweep-level set of section keys whose listing
            could not be read — the signal that re-asking is a waste.
        listed_sections: Mutable sweep-level set of section keys whose listing
            succeeded (their items already live in *path_index*).

    Returns:
        The Plex item, or ``None`` when Plex does not know the folder (the
        caller decides whether that is ``not_found`` or ``plex_error`` by
        looking at *failed_sections* and the target's own section).
    """
    wanted = str(target.dispatch_path)
    if not wanted:
        return None
    wanted_norm = norm_path(wanted)

    section = client.section_for(target.dispatch_path)
    if section is None:
        return None
    if section.key not in listed_sections and section.key not in failed_sections:
        items = client.section_show_items(section) if target.kind == "show" else client.section_items(section)
        for item in items or ():
            for path in [*item.files, *item.locations]:
                path_index.setdefault(norm_path(path), item)
        if items is None:
            # Unreachable, 401, unparseable: remembered so the same broken section is not re-queried for every item
            # it hosts. A section with nothing in it yet answered: its first medium is only not read yet.
            failed_sections.add(section.key)
        else:
            listed_sections.add(section.key)
    for folded_path, item in path_index.items():
        if folded_path == wanted_norm or folded_path.startswith(f"{wanted_norm}/"):
            return item
    return None


def _check_target(
    client: PlexClient,
    target: _Target,
    path_index: dict[str, PlexItem],
    failed_sections: set[str],
    listed_sections: set[str],
    repair: bool,
    resolve: bool = True,
    locate: Callable[[], PlexItem | None] | None = None,
    filing: Filing | None = None,
) -> PlexGuardFinding:
    """Produce one item's verdict.

    Order matters: ids first (nothing to compare without them), then the
    Plex item (nothing to compare against), then the comparison. The
    ``plex_error`` state is reserved for « Plex could not be asked » — the
    target's OWN section could not be listed (or the sections call itself
    failed) — while ``not_found`` means « Plex answered, and it does not know
    this folder yet ». One section failing must never paint items of a healthy
    section with the same brush.

    Args:
        client: Plex client.
        target: The indexer item under check.
        path_index: Sweep-level path index (see :func:`_plex_item_for`).
        failed_sections: Sweep-level set of sections whose listing failed —
            re-listing them per item would multiply requests against a broken
            server for the same empty answer.
        listed_sections: Sweep-level set of sections whose listing succeeded
            (their items already live in *path_index*).
        repair: Whether a misaligned item may be re-matched.
        resolve: Whether a misaligned item's candidates are searched; ``False`` reports it
            ``misaligned`` as read.
        locate: Finds the Plex item without the section listing (the post-dispatch
            show alignment, whose listing would be 53 MB per read). ``None`` keeps
            the path-index join.
        filing: After a dispatch, what tells which matches may be replaced; ``None`` replaces any
            (the operator's own ``--repair``).

    Returns:
        The finding. Never raises, but for what *filing* raises.
    """
    base = PlexGuardFinding(
        item_id=target.item_id,
        title=target.title,
        state=STATE_PLEX_ERROR,
        dispatch_path=str(target.dispatch_path) if target.dispatch_path else None,
    )
    ids = _canonical_ids(target)
    if ids is None:
        base.state = STATE_NO_IDS
        return base
    provider, canonical_id = ids
    base.canonical_provider = provider
    base.canonical_id = canonical_id

    item = (
        locate() if locate is not None else _plex_item_for(target, client, path_index, failed_sections, listed_sections)
    )
    if item is None:
        # Only the target's OWN section failing (or the sections call itself)
        # is « Plex could not be asked ». A healthy answer that does not know
        # the folder is not_found.
        section = client.section_for(target.dispatch_path)
        if not client.sections() or (section is not None and section.key in failed_sections):
            return base
        base.state = STATE_NOT_FOUND
        return base
    base.rating_key = item.rating_key
    base.plex_files = tuple(item.files)

    # The path index entry may come from a LISTING (movies), which carries the
    # rating_key but never the provider guids — the item endpoint is the only
    # place they live. An index entry WITH guids (shows, read at listing time)
    # skips the re-read; otherwise this is step 2 of the design: locate, then
    # read.
    full_item = item if item.guids else client.item(item.rating_key)
    if full_item is None:
        return base
    base.plex_guids = full_item.guids
    base.plex_own_guid = full_item.own_guid
    base.plex_title = full_item.title or None
    base.plex_updated_at = full_item.updated_at
    base.plex_year = full_item.year
    base.plex_added_at = full_item.added_at

    expected_guid = f"{provider}://{canonical_id}"
    guid_aligned = any(guid == expected_guid for guid in full_item.guids)
    # A right guid on a wrong display title is a real phenomenon (a live item
    # carries the correct guid triple while displaying another entry's title).
    # The id IS the identity, so the item is aligned — but the operator must
    # see the pair. The flag compares against BOTH the stored title and the
    # original title, so Plex's own French localisations (« Frères d'armes »
    # for Band of Brothers) do not read as suspicious.
    if guid_aligned:
        base.state = STATE_ALIGNED
        if full_item.title and _norm_title(full_item.title):
            stored = {_norm_title(target.title)}
            if target.original_title:
                stored.add(_norm_title(target.original_title))
            # OUR TITLE AND A YEAR IS OUR TITLE: Plex adds the year where several media bear one name.
            shown = {_norm_title(full_item.title), _norm_title(_TITLE_YEAR.sub("", full_item.title))}
            if stored.isdisjoint(shown):
                base.title_suspect = True
        return base

    if not resolve:
        base.state = STATE_MISALIGNED
        return base

    if filing is not None and filing.confirmed(target.dispatch_path, base):
        base.state = STATE_CONFIRMED
        return base

    # Misaligned: resolve the canonical id to Plex's own candidate. Dry-run
    # reports; repair applies — and only an EXACT resolution (exactly ONE
    # candidate) is ever acted on, because applying the first of several
    # would be guessing, the failure class this guard exists to prevent.
    matches_ok, candidates = client.matches(item.rating_key, f"{provider}-{canonical_id}")
    if not matches_ok:
        return base
    if len(candidates) != 1:
        base.state = STATE_AMBIGUOUS if len(candidates) > 1 else STATE_NO_CANDIDATE
        return base
    candidate = candidates[0]
    if not repair:
        base.state = STATE_MISALIGNED
        return base
    if not under_own_root(target.dispatch_path):
        log.warning("plex_guard_outside_sandbox", item_id=target.item_id, path=str(target.dispatch_path))
        base.state = STATE_OUTSIDE_SANDBOX
        return base
    if filing is not None and candidate.guid == base.plex_own_guid:
        # ALREADY THE MEDIUM HELD: its provider ids read back after its own guid, and some media have none.
        if not any(guid.startswith(f"{provider}://") for guid in base.plex_guids):
            base.state = STATE_ALIGNED
            return base
    elif filing is not None and not filing.may_replace(target.dispatch_path, base):
        base.state = STATE_KEPT
        return base
    if not client.match(item.rating_key, candidate):
        return base
    # The PUT was accepted — but « repaired » is claimed only after the item
    # is re-read and the canonical guid is really there. A match that does
    # not take is reported repair_failed, never green.
    #
    # The re-read is RETRIED, because the live server proved the match is
    # eventual-consistent: the first re-read right after the PUT still showed
    # the pre-match guids (19/19 items reported repair_failed while Plex had
    # applied every one of them). A single instant re-read measures the race,
    # not the outcome.
    for _attempt in range(_VERIFY_ATTEMPTS):
        verify = client.item(item.rating_key)
        if verify is not None and any(guid == expected_guid for guid in verify.guids):
            base.state = STATE_REPAIRED
            return base
        if _attempt < _VERIFY_ATTEMPTS - 1:
            time.sleep(_VERIFY_DELAY)
    base.state = STATE_REPAIR_FAILED
    return base


def movie_tmdb_hint(folder: Path) -> str | None:
    """Read the TMDB id a dispatched film folder's ``.plexmatch`` carries.

    Args:
        folder: The dispatched folder.

    Returns:
        The id, or ``None`` when the file is absent or unreadable, carries no
        ``tmdbid``, or carries a ``tvdbid`` (a show's hint — not this fix's).
    """
    try:
        body = (folder / ".plexmatch").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    if _PLEXMATCH_TVDB.search(body):
        return None
    found = _PLEXMATCH_TMDB.search(body)
    return found.group(1) if found else None


def align_dispatched_movie(
    client: PlexClient,
    folder: Path,
    filing: Filing,
    *,
    attempts: int = _ALIGN_ATTEMPTS,
    delay: float = _ALIGN_DELAY,
    sleep: Callable[[float], None] = time.sleep,
) -> PlexGuardFinding | None:
    """Make Plex's match of a just-dispatched film agree with its folder's TMDB id.

    The Plex Movie agent does not honour the ``tmdbid`` of ``.plexmatch``: its
    auto-match goes by title and year, and picked another 2026 film for
    « L'Odyssée » with the file in the folder. The scraper writes that id from the
    same scrape as the NFO, so the folder is the authority and this re-matches
    Plex to it over the API — the guard's own sequence (``matches`` →
    exactly one candidate → ``match`` → verified re-read), without the indexer.

    The item may not exist in Plex right after the refresh (the scan is
    asynchronous), so a ``not_found`` is retried, bounded. Every outcome other
    than an aligned or repaired film is logged as ``plex.match_not_aligned``
    naming the folder and the expected id: an id Plex does not resolve to a
    single candidate is never guessed, and never silent.

    Args:
        client: Plex client (fail-soft: none of its methods raises).
        folder: The dispatched film folder.
        filing: What tells a match of this filing's from a person's.
        attempts: Reads of Plex before giving up on ``not_found``.
        delay: Seconds between two reads.
        sleep: Injected for tests.

    Returns:
        The last finding, or ``None`` when the folder carries no movie hint
        (nothing was asked of Plex).
    """
    tmdb_id = movie_tmdb_hint(folder)
    if tmdb_id is None:
        return None
    return _align(client, folder, "movie", tmdb_id, filing, attempts=attempts, delay=delay, sleep=sleep)


def show_tvdb_id(folder: Path) -> str | None:
    """Read the TVDB id a dispatched show folder's ``tvshow.nfo`` carries.

    The NFO is the authority, not the ``.plexmatch``: the scraper writes both from
    one scrape, but the library holds hand-written ``.plexmatch`` files that name
    other series (« Goldorak » → Doraemon, 2026-12-13) and an alignment that trusted
    them would re-match a correct show to the wrong one.

    Args:
        folder: The dispatched show folder.

    Returns:
        The id as digits, or ``None`` when there is no ``tvshow.nfo``, it does not
        parse, or it carries no numeric tvdb ``uniqueid`` (a TMDB-only show).
    """
    from personalscraper.nfo_utils import extract_nfo_metadata  # noqa: PLC0415

    nfo = folder / "tvshow.nfo"
    if not nfo.is_file():
        return None
    tvdb_id = extract_nfo_metadata(nfo)["tvdb_id"]
    return tvdb_id if isinstance(tvdb_id, str) and tvdb_id.isdigit() and tvdb_id not in _PLACEHOLDER_IDS else None


def align_dispatched_show(
    client: PlexClient,
    folder: Path,
    filing: Filing,
    *,
    attempts: int = _ALIGN_ATTEMPTS,
    delay: float = _ALIGN_DELAY,
    sleep: Callable[[float], None] = time.sleep,
) -> PlexGuardFinding | None:
    """Make Plex's match of a just-dispatched show agree with its folder's TVDB id.

    The show half of :func:`align_dispatched_movie`: Plex's auto-match of a show goes
    by title and year too (a stale ``.plexmatch`` in the folder changed nothing in the
    measured cases), so the folder's ``tvshow.nfo`` id is applied over the API by the
    guard's own sequence (``matches`` → exactly one candidate → ``match`` → verified
    re-read). A show is located by the episodes under its folder
    (:meth:`PlexClient.show_for_folder`), never by the section-wide episode listing.

    A show Plex has no episode of yet is retried, bounded; every outcome other than an
    aligned or repaired show is logged as ``plex.match_not_aligned`` naming the folder
    and the expected id. An id Plex does not resolve to a single candidate is never
    guessed.

    Args:
        client: Plex client (fail-soft: none of its methods raises).
        folder: The dispatched show folder.
        filing: What tells a match of this filing's from a person's.
        attempts: Reads of Plex before giving up on ``not_found``.
        delay: Seconds between two reads.
        sleep: Injected for tests.

    Returns:
        The last finding, or ``None`` when the folder's NFO carries no tvdb id
        (nothing was asked of Plex).
    """
    tvdb_id = show_tvdb_id(folder)
    if tvdb_id is None:
        return None
    return _align(client, folder, "show", tvdb_id, filing, attempts=attempts, delay=delay, sleep=sleep)


def _align(
    client: PlexClient,
    folder: Path,
    kind: str,
    held_id: str,
    filing: Filing,
    *,
    attempts: int,
    delay: float,
    sleep: Callable[[float], None],
) -> PlexGuardFinding:
    """Compare one dispatched folder with the id it holds, and match it to that id where the filing may.

    Args:
        client: Plex client.
        folder: The dispatched folder.
        kind: ``"movie"`` or ``"show"``.
        held_id: The id held, at the family's canonical provider.
        filing: What tells a match of this filing's from a person's.
        attempts: Reads of Plex before giving up on ``not_found``.
        delay: Seconds between two reads.
        sleep: Waits between two reads.

    Returns:
        The last finding.
    """
    provider = _PROVIDERS_BY_KIND[kind][0]
    ids = ProviderIds(series_id=held_id)
    held = ExternalIds(tmdb=ids) if kind == "movie" else ExternalIds(tvdb=ids)
    target = _Target(
        item_id=0, title=folder.name, kind=kind, dispatch_path=folder, external_ids_json=held.model_dump_json()
    )
    locate = (lambda: client.show_for_folder(folder)) if kind == "show" else None
    finding = PlexGuardFinding(item_id=0, title=folder.name, state=STATE_NOT_FOUND)
    for attempt in range(attempts):
        # A fresh index per read: the listing changes while Plex scans.
        finding = _check_target(client, target, {}, set(), set(), repair=True, locate=locate, filing=filing)
        if finding.state != STATE_NOT_FOUND:
            break
        if attempt < attempts - 1:
            sleep(delay)
    said = {"path": str(folder), f"{provider}_id": held_id, "state": finding.state}
    if finding.state in (STATE_ALIGNED, STATE_REPAIRED, STATE_CONFIRMED):
        log.info("plex.match_aligned", **said)
    else:
        log.warning("plex.match_not_aligned", plex_title=finding.plex_title, **said)
    return finding
