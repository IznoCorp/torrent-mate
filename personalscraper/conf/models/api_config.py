"""Pydantic models for the 5 API config files.

Implements DESIGN SS8.2-S8.6: MetadataConfig, TorrentConfig, TrackerConfig,
RankingConfig, and NotifyConfig. RankingConfig and friends are sourced from
their config-layer home conf/models/_ranking.py (arch-cleanup-2 Phase 2) and
re-exported by api/tracker/_ranking.py so config validation and runtime
ranking share one source of truth.
"""

import math
import re
from pathlib import Path
from typing import ClassVar, Final

from pydantic import ConfigDict, Field, field_validator, model_validator

from personalscraper.conf.models._base import _StrictModel
from personalscraper.conf.models._duration import parse_duration
from personalscraper.conf.models._ranking import (
    RankingBonuses,
    RankingConfig,
    RankingCriterion,
    ThresholdEntry,
)
from personalscraper.conf.models._refusals import refused_value
from personalscraper.core.tags import RATIO_TAG_PREFIX, SEED_ONLY, SEED_PURE

__all__ = [
    "DEFAULT_ALERT_THRESHOLD",
    "FcmConfig",
    "FcmWebConfig",
    "MetadataConfig",
    "MetadataEpisodeScrapingPolicy",
    "MetadataPriorities",
    "MetadataSeasonPackPolicy",
    "NotifyConfig",
    "NotifyProviderConfig",
    "PushConfig",
    "RankingBonuses",
    "RankingConfig",
    "RankingCriterion",
    "ThresholdEntry",
    "TorrentClientEntry",
    "TorrentConfig",
    "TorrentScope",
    "ProductionScope",
    "ClientScope",
    "TrackerConfig",
    "TrackerEconomyConfig",
    "TrackerProviderConfig",
    "alert_threshold_of",
]

# ---------------------------------------------------------------------------
# Metadata config (DESIGN S8.2)
# ---------------------------------------------------------------------------


class MetadataPriorities(_StrictModel):
    """Per-use-case provider priority ordering.

    Attributes:
        episode_scraping: The order of the providers an episode is fetched from (lower = first).
    """

    retired_keys: ClassVar[frozenset[str]] = frozenset(
        {"movie_scraping", "series_scraping", "recommendations", "notations"}
    )

    episode_scraping: dict[str, int] = Field(default_factory=dict)


class MetadataEpisodeScrapingPolicy(_StrictModel):
    """Episode scraping behavior contract (provider lock + rename policy).

    These flags lock the episode-scraping flow against a recurring regression:
    previously, when a series matched on TVDB but its episodes were missing
    (empty season payload), the code fell back to TMDB at episode level.
    This violates the invariant "TVDB-first for series; once matched on a
    provider, stay on that provider for its episodes".

    Attributes:
        lock_to_series_provider: When True (default), episodes are fetched
            ONLY from the provider that matched the series. The
            ``episode_scraping`` priority list is bypassed in this mode.
            When False, the legacy behavior is restored: providers are tried
            in order of ``priorities.episode_scraping`` regardless of which
            provider matched the series.
        allow_synthetic_rename_on_unmatched: When False (default), files
            whose (season, episode) is absent from the locked provider's
            catalog stay at the show-folder root with their raw filename —
            no rename, no ``Saison NN/`` directory created. When True,
            the legacy behavior is restored: file is renamed with a
            synthetic ``"{episode_default_name} N"`` title.
            NOTE: this is distinct from the case where the provider returns
            an episode object with an empty/None ``name`` — that case
            legitimately produces ``"Episode N"`` and is unaffected.
    """

    lock_to_series_provider: bool = True
    allow_synthetic_rename_on_unmatched: bool = False


class MetadataSeasonPackPolicy(_StrictModel):
    """Whole-season single-file ("Integrale" / "Complete") handling.

    A season pack is ONE video file holding an entire season (no per-episode
    split), e.g. ``Show.Integrale.S01.mkv``. Such files carry a season number
    but no episode number, so the per-episode matcher skips them and verify
    blocks them (they never dispatch).

    When ``enabled`` AND all four detection gates hold, the file is renamed to
    the Kodi multi-episode form ``SxxE01-Eyy - <title>`` under ``Saison XX/``
    and gets a multi-episode NFO. The gates (ALL required, else the pre-existing
    skip behavior is preserved byte-for-byte):

    1. an explicit complete-season ``marker`` appears in the filename
       (accent- and case-insensitive),
    2. the file has a season number but NO episode number,
    3. it is the ONLY video file for that ``(show, season)``,
    4. the locked provider (TVDB, or TMDB on fallback) returns a non-empty
       episode list for that season (used to derive the ``E01-Eyy`` range).

    The new path lives entirely inside the ``episode is None`` branch, so no
    normal ``SxxExx`` file can ever be affected.

    Attributes:
        enabled: Master switch for season-pack range naming.
        markers: Complete-season tokens matched (accent/case-insensitive) as a
            delimited token in the filename. Stored without accents; the
            detector strips accents before comparing.
    """

    enabled: bool = True
    markers: list[str] = Field(
        default_factory=lambda: [
            "integrale",
            "integral",
            "complete",
            "complet",
            "coffret",
            "full.season",
            "full season",
            "season.pack",
            "season pack",
        ]
    )


class MetadataConfig(_StrictModel):
    """Top-level metadata.json5 model.

    Attributes:
        priorities: Per-use-case priority ordering.
        episode_scraping_policy: Provider-lock and rename-on-unmatched contract.
        season_pack_policy: Whole-season single-file (Integrale) handling.
    """

    #: ``providers``: a provider runs because ``providers.json5`` lists it and its key is provisioned.
    retired_keys: ClassVar[frozenset[str]] = frozenset({"providers", "defaults"})

    priorities: MetadataPriorities = Field(default_factory=MetadataPriorities)
    episode_scraping_policy: MetadataEpisodeScrapingPolicy = Field(default_factory=MetadataEpisodeScrapingPolicy)
    season_pack_policy: MetadataSeasonPackPolicy = Field(default_factory=MetadataSeasonPackPolicy)


# ---------------------------------------------------------------------------
# Torrent config (DESIGN S8.3)
# ---------------------------------------------------------------------------


def _checked_instance_tags(tags: tuple[str, ...]) -> tuple[str, ...]:
    """Refuse no instance tag, an empty tag, and a triage tag among the instance tags.

    An empty tag filter lists every torrent of the client, so one empty tag
    would put the whole client in scope. Without a tag the instance would own
    no torrent. A triage tag (``seed-pure``, ``seed-only``) on every grab would
    hide the grabs from this instance's or prod's triage: those tags are added
    per kind of torrent (``grab_tags``, ``cross_seed_tags``), never configured.

    Args:
        tags: The instance tags as configured.

    Returns:
        The tags, unchanged.

    Raises:
        ValueError: No tag, a tag is empty, or a tag is ``seed-pure`` or ``seed-only``.
    """
    if not tags:
        raise refused_value("tag_required", "instance_tags: an instance tag is required")
    if any(not tag.strip() for tag in tags):
        raise refused_value("name_empty", "instance_tags: a tag is empty")
    for triage_tag in (SEED_PURE, SEED_ONLY):
        if triage_tag in tags:
            raise refused_value("tag_reserved", f"instance_tags: {triage_tag!r} is a triage tag, not an instance tag")
    if any(tag.startswith(RATIO_TAG_PREFIX) for tag in tags):
        raise refused_value("tag_reserved", f"instance_tags: {RATIO_TAG_PREFIX!r} starts a ratio tag")
    return tags


def _checked_ratio_tag(tag: str | None) -> str | None:
    """Refuse a ratio tag that does not start with ``rwk-`` or names nothing after it.

    Every reader knows a ratio torrent by that prefix: under another tag it would be filed as a medium.

    Args:
        tag: The tag as configured; ``None`` = this instance keeps no torrent for the ratio.

    Returns:
        The tag, unchanged.

    Raises:
        ValueError: The tag does not start with ``rwk-``, names nothing after it, or holds a space or a comma.
    """
    if tag is None:
        return None
    if not re.fullmatch(rf"{re.escape(RATIO_TAG_PREFIX)}[^\s,]+", tag):
        raise refused_value("tag_prefix", f"ratio_tag: {tag!r} must be {RATIO_TAG_PREFIX!r} and the environment's name")
    return tag


def _checked_sandbox_categories(categories: tuple[str, ...]) -> tuple[str, ...]:
    """Refuse a blank or padded sandbox category.

    A blank category would match every uncategorised torrent, i.e. prod's own; a padded one
    (``" tm-dev"``) matches nothing, qBittorrent categories being exact, so prod would fail open.

    Args:
        categories: The categories as configured.

    Returns:
        The categories, unchanged.

    Raises:
        ValueError: A category is blank or padded.
    """
    if any(not category.strip() for category in categories):
        raise refused_value("name_empty", "sandbox_categories: a category is empty")
    if any(category != category.strip() for category in categories):
        raise refused_value("name_spaces", "sandbox_categories: a category has surrounding whitespace")
    return categories


class TorrentScope(_StrictModel):
    """What a sandbox owns in a shared client. Absent = the whole client (today).

    Two instances may share one client: each keeps to its own category and save
    path, and tags every torrent it adds with its instance tags. Its triage
    (ingest, sort, watcher, cross-seed) takes a torrent of its category that
    carries every instance tag, and skips one also tagged ``seed-only`` (its
    cross-seeds); it never reads ``seed-pure``. An unscoped instance (v0 prod)
    keeps skipping ``seed-pure``, which every torrent added here also carries
    while ``v0_seed_pure`` is on.

    Attributes:
        category: Client category of every torrent this instance adds and reads.
        download_root: Save path root of this instance's torrents.
        instance_tags: Tags naming this instance, added to every torrent it adds.
        ratio_tag: The tag of the torrents this instance keeps for the ratio alone (RWK), ``rwk-`` and
            its name; different in each instance. ``None`` = it keeps none.
        v0_seed_pure: Deprecated: add seed-pure so v0 prod skips this torrent; set
            false, then remove, once v1 replaces v0 in prod.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    category: str = Field(min_length=1)
    download_root: Path
    instance_tags: tuple[str, ...] = ("tm-preprod",)
    ratio_tag: str | None = None
    v0_seed_pure: bool = Field(
        default=True,
        description=(
            "Deprecated: add seed-pure so v0 prod skips this torrent; "
            "set false, then remove, once v1 replaces v0 in prod"
        ),
    )

    @property
    def grab_tags(self) -> tuple[str, ...]:
        """Return the tags of a torrent this instance grabs (the provider tag aside).

        Returns:
            The instance tags, then ``seed-pure`` while ``v0_seed_pure`` is on.
        """
        return (*self.instance_tags, *self._v0_tags())

    @property
    def cross_seed_tags(self) -> tuple[str, ...]:
        """Return the tags of a torrent this instance cross-seeds.

        Returns:
            The instance tags, ``seed-only``, then ``seed-pure`` while ``v0_seed_pure`` is on.
        """
        return (*self.instance_tags, SEED_ONLY, *self._v0_tags())

    @property
    def ratio_tags(self) -> tuple[str, ...]:
        """Return the tags of a torrent this instance keeps for the ratio alone (RWK).

        Returns:
            The instance tags, the ratio tag, then ``seed-pure`` while ``v0_seed_pure`` is on; empty with no ratio tag.
        """
        return () if self.ratio_tag is None else (*self.instance_tags, self.ratio_tag, *self._v0_tags())

    def _v0_tags(self) -> tuple[str, ...]:
        """Return the tag v0 prod needs to skip this instance's torrents.

        Returns:
            ``(seed-pure,)`` while ``v0_seed_pure`` is on, else ``()``.
        """
        return (SEED_PURE,) if self.v0_seed_pure else ()

    @field_validator("ratio_tag")
    @classmethod
    def _ratio_tag_valid(cls, v: str | None) -> str | None:
        """Refuse what :func:`_checked_ratio_tag` refuses.

        Args:
            v: The ratio tag as configured.

        Returns:
            The tag, unchanged.

        Raises:
            ValueError: The tag is not ``rwk-`` and a name.
        """
        return _checked_ratio_tag(v)

    @field_validator("category")
    @classmethod
    def _category_not_blank(cls, v: str) -> str:
        """Refuse a whitespace-only category, as a blank tag is refused.

        ``min_length`` counts spaces, so ``"   "`` would pass it and scope nothing.

        Args:
            v: The category as configured.

        Returns:
            The category, unchanged.

        Raises:
            ValueError: The category is blank.
        """
        if not v.strip():
            raise refused_value("name_empty", "category: the category is empty")
        return v

    @field_validator("download_root")
    @classmethod
    def _download_root_absolute(cls, v: Path) -> Path:
        """Refuse a relative download root.

        A relative path would resolve against each process's working directory,
        and the web server and the cron jobs do not share one.

        Args:
            v: The download root as configured.

        Returns:
            The download root, unchanged.

        Raises:
            ValueError: The download root is relative.
        """
        if not v.is_absolute():
            raise refused_value("path_relative", f"download_root: {v} is not an absolute path")
        return v

    @field_validator("instance_tags")
    @classmethod
    def _instance_tags_valid(cls, v: tuple[str, ...]) -> tuple[str, ...]:
        """Refuse what :func:`_checked_instance_tags` refuses.

        Args:
            v: The instance tags as configured.

        Returns:
            The tags, unchanged.

        Raises:
            ValueError: No tag, a tag is empty, or a tag is ``seed-pure`` or ``seed-only``.
        """
        return _checked_instance_tags(v)


class ProductionScope(_StrictModel):
    """Production's part of a shared client: the whole of it, less the sandboxes' categories.

    A torrent of a sandbox category, or of a subcategory of one, is never production's: no
    reader takes, judges, tags or removes it. Every other one is, uncategorised and added by
    hand included. Production tags what it adds and what its ingest takes with its instance
    tags, files it under no category, and skips its own ``seed-only`` torrents;
    ``seed-pure`` is not read.

    Attributes:
        sandbox_categories: The categories of the sandboxes sharing the client.
        instance_tags: Tags naming production.
        ratio_tag: The tag of the torrents this instance keeps for the ratio alone (RWK), ``rwk-`` and
            its name; different in each instance. ``None`` = it keeps none.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    sandbox_categories: tuple[str, ...] = Field(min_length=1)
    instance_tags: tuple[str, ...] = ("tm-prod",)
    ratio_tag: str | None = None

    @property
    def grab_tags(self) -> tuple[str, ...]:
        """Return the tags of a torrent production grabs (the provider tag aside).

        Returns:
            The instance tags.
        """
        return self.instance_tags

    @property
    def cross_seed_tags(self) -> tuple[str, ...]:
        """Return the tags of a torrent production cross-seeds.

        Returns:
            The instance tags, then ``seed-only``.
        """
        return (*self.instance_tags, SEED_ONLY)

    @property
    def ratio_tags(self) -> tuple[str, ...]:
        """Return the tags of a torrent this instance keeps for the ratio alone (RWK).

        Returns:
            The instance tags, the ratio tag; empty with no ratio tag.
        """
        return () if self.ratio_tag is None else (*self.instance_tags, self.ratio_tag)

    @field_validator("ratio_tag")
    @classmethod
    def _ratio_tag_valid(cls, v: str | None) -> str | None:
        """Refuse what :func:`_checked_ratio_tag` refuses.

        Args:
            v: The ratio tag as configured.

        Returns:
            The tag, unchanged.

        Raises:
            ValueError: The tag is not ``rwk-`` and a name.
        """
        return _checked_ratio_tag(v)

    @field_validator("sandbox_categories")
    @classmethod
    def _sandbox_categories_valid(cls, v: tuple[str, ...]) -> tuple[str, ...]:
        """Refuse what :func:`_checked_sandbox_categories` refuses.

        Args:
            v: The categories as configured.

        Returns:
            The categories, unchanged.

        Raises:
            ValueError: A category is blank or padded.
        """
        return _checked_sandbox_categories(v)

    @field_validator("instance_tags")
    @classmethod
    def _instance_tags_valid(cls, v: tuple[str, ...]) -> tuple[str, ...]:
        """Refuse what :func:`_checked_instance_tags` refuses.

        Args:
            v: The instance tags as configured.

        Returns:
            The tags, unchanged.

        Raises:
            ValueError: No tag, a tag is empty, or a tag is ``seed-pure`` or ``seed-only``.
        """
        return _checked_instance_tags(v)


#: What an instance owns in a shared client: a sandbox's category, or production's whole client.
type ClientScope = TorrentScope | ProductionScope


#: The torrent client removed from the code. An overlay may still list it: the entry is inert, told to be deleted
#: (``loader.collect_warnings``) and offered by no setting; naming it as the active client is refused.
RETIRED_TORRENT_CLIENT: Final = "transmission"


class TorrentClientEntry(_StrictModel):
    """Configuration for a single torrent client.

    Attributes:
        enabled: Whether this client is available.
        host: Hostname or IP address.
        port: WebUI port number.
        scope: The category a sandbox owns in the client; ``None`` = the whole client.
        production_scope: Production's share of a client with sandboxes: the whole of it less
            their categories. Never beside ``scope``.
        sandbox_categories: For an UNSCOPED instance (v0 prod) sharing the client with sandboxes: the
            categories that belong to them. It refuses to grab a hash held there and does not
            count their downloads in its watcher's quiescence gate. Empty = today's behaviour.
    """

    enabled: bool = True
    host: str = "localhost"
    port: int = Field(default=8080, ge=1, le=65535)
    scope: TorrentScope | None = None
    production_scope: ProductionScope | None = None
    sandbox_categories: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _one_shape(self) -> "TorrentClientEntry":
        """Refuse a bad sandbox category, two shapes on one client, or two lists of sandboxes.

        A sandbox (``scope``) owns one category and lists no other's; production
        (``production_scope``) holds its own list, so the entry's would be a second answer.

        Returns:
            The entry, unchanged.

        Raises:
            ValueError: A category is blank or padded, both shapes are set, or the entry's sandbox
                categories sit beside a shape.
        """
        _checked_sandbox_categories(self.sandbox_categories)
        if self.scope is not None and self.production_scope is not None:
            raise refused_value(
                "scope_conflict", "production_scope: a client is a sandbox's (scope) or production's, never both"
            )
        if self.scope is not None and self.sandbox_categories:
            raise refused_value(
                "scope_conflict", "sandbox_categories: only an unscoped instance lists the sandboxes' categories"
            )
        if self.production_scope is not None and self.sandbox_categories:
            raise refused_value(
                "scope_conflict", "sandbox_categories: production_scope already holds the sandboxes' categories"
            )
        return self


class TorrentConfig(_StrictModel):
    """Top-level torrent.json5 model.

    Attributes:
        active: Name of the ONE client the pipeline uses.
        clients: Per-client configuration keyed by provider name.
    """

    active: str = ""
    clients: dict[str, TorrentClientEntry] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _not_the_retired_client(self) -> "TorrentConfig":
        """Refuse the removed client as the active one, saying what to set instead.

        Returns:
            The section, unchanged.

        Raises:
            ValueError: ``active`` names the removed client.
        """
        if self.active == RETIRED_TORRENT_CLIENT:
            raise refused_value(
                "client_removed",
                'torrent.active: Transmission was removed; set torrent.active to "qbittorrent" and delete '
                "torrent.clients.transmission",
            )
        return self

    def active_scope(self) -> ClientScope | None:
        """Return the scope of the active client.

        Returns:
            The active client's ``scope`` or ``production_scope``; ``None`` when no client is active,
            the active one is not configured, or it has neither (the whole client, as today).
        """
        entry = self.clients.get(self.active)
        if entry is None:
            return None
        return entry.scope or entry.production_scope

    def active_sandbox_categories(self) -> tuple[str, ...]:
        """Return the sandbox categories this instance keeps out of.

        Returns:
            The active client's ``production_scope`` list, else its ``sandbox_categories``; empty
            when no client is active or the active one is not configured.
        """
        entry = self.clients.get(self.active)
        if entry is None:
            return ()
        if entry.production_scope is not None:
            return entry.production_scope.sandbox_categories
        return entry.sandbox_categories

    def active_client_disabled(self) -> bool:
        """Tell whether the active client is configured but switched off.

        The one decision behind « a disabled active client means no client »: the composition root
        builds no client for it, so the supervisor admits runs without its watcher and a worker
        starts. An empty or unknown ``active`` is not « disabled »: the first is no client already,
        the second stays the factory's loud misconfiguration.

        Returns:
            True when ``active`` names a configured client whose ``enabled`` is false.
        """
        entry = self.clients.get(self.active)
        return entry is not None and not entry.enabled

    def client_off(self) -> bool:
        """Tell whether nobody asked a torrent client to answer.

        The one rule behind « off, not an outage » for the downloads read and the media sheet's
        cross-seed read: no client is active at all, or the active one is switched off. An enabled
        client that does not answer is an outage, never this.

        Returns:
            True when ``active`` is empty or names a configured client whose ``enabled`` is false.
        """
        return not self.active or self.active_client_disabled()


# ---------------------------------------------------------------------------
# Tracker config (DESIGN S8.4)
# ---------------------------------------------------------------------------


#: Ratio under which a tracker's account raises the ratio alert, for every tracker with no
#: custom value (DESIGN O-5 A). An explicit ``alert_threshold: null`` switches the alert off.
DEFAULT_ALERT_THRESHOLD = 1.2


class TrackerEconomyConfig(_StrictModel):
    """Per-tracker seeding economy. Data-carrier for Ratio C1 + Seed-Safety O2 (Vague 5).

    Each key serves ONE rule (rows 826, 832): ``min_ratio`` is the per-torrent ratio an obligation is
    met by, nothing else (the ingest deferral reads the global ``ingest.min_ratio``); the account's
    standing floor is ``account_min_ratio``.

    Attributes:
        target_ratio: The account ratio Ratio-C1 loops toward. Must be >= min_ratio and >= account_min_ratio.
        min_ratio: The seed obligation's per-torrent ratio floor, snapshotted on each obligation
            row (met at this floor plus the 0.1 margin). Default 1.0.
        account_min_ratio: The ACCOUNT ratio under which the tracker's standing reads
            ``under_floor`` (ranking and dedup only). ``None`` (absent) = no floor written: no
            ``under_floor`` verdict. Finite and >= 0 when set.
        seed_time_only: An obligation of this tracker is met by seed time alone, never by ratio
            (snapshotted on each obligation row). Default ``False``: seed time OR ratio.
        min_seed_time: Minimum seed obligation, stored as integer seconds.
            Accepts a humanized string (e.g. "72h") or a bare int at config load.
        hit_and_run_grace: Grace seconds after download before H&R counting. Default 0.
        hit_and_run_min_downloaded: The part downloaded, in ]0, 1], from which a torrent owes its seeding
            although it never completed. ``None`` (absent) = only a completed download owes.
        alert_threshold: Account ratio under which the ratio alert fires. Default
            :data:`DEFAULT_ALERT_THRESHOLD`; an explicit ``null`` switches the alert off (the
            key given as ``None`` is told apart from the absent key by ``model_fields_set``).
            Finite and >= 0 when set.
    """

    # The floors are declared on the fields as well as checked below: Réglages reads a number's bounds from
    # its field, and refuses a negative ratio where it is typed.
    target_ratio: float = Field(ge=0)
    min_ratio: float = Field(default=1.0, ge=0)
    account_min_ratio: float | None = Field(default=None, ge=0)
    seed_time_only: bool = False
    # Marked ``duration``, the setting type Réglages reads: the file writes them with a unit.
    min_seed_time: int = Field(ge=0, json_schema_extra={"duration": True})
    hit_and_run_grace: int = Field(default=0, ge=0, json_schema_extra={"duration": True})
    hit_and_run_min_downloaded: float | None = Field(default=None, gt=0, le=1)
    alert_threshold: float | None = Field(default=DEFAULT_ALERT_THRESHOLD, ge=0)

    @field_validator("min_seed_time", "hit_and_run_grace", mode="before")
    @classmethod
    def _parse_duration_field(cls, v: object) -> int:
        """Coerce humanized duration string to integer seconds.

        Args:
            v: Raw config value — humanized string or bare int.

        Returns:
            Integer seconds.

        Raises:
            ValueError: Propagated from :func:`parse_duration` when the value is
                malformed — an unknown duration unit, a non-integer magnitude,
                an empty string, or a non-int/``bool`` type.
        """
        return parse_duration(v)  # type: ignore[arg-type]

    @model_validator(mode="after")
    def _validate_ratio_ordering(self) -> "TrackerEconomyConfig":
        """Enforce target_ratio >= min_ratio and >= account_min_ratio, and all values >= 0.

        Returns:
            Self after validation.

        Raises:
            ValueError: If target_ratio < min_ratio or < account_min_ratio, or any field is
                negative or not finite.
        """
        # Guard non-finite float ratios first: NaN comparisons are always False,
        # so NaN/inf would otherwise defeat both the ordering check below and the
        # ``>= 0`` loop. Only the float fields can carry NaN/inf; the int fields
        # are already coerced to ints by _parse_duration_field.
        for name in ("target_ratio", "min_ratio"):
            value = getattr(self, name)
            if not math.isfinite(value):
                raise refused_value("finite_number", f"{name} must be finite, got {value}")
        # An explicit null is legal (alert off); a value must be finite and non-negative.
        if self.alert_threshold is not None:
            if not math.isfinite(self.alert_threshold):
                raise refused_value("finite_number", f"alert_threshold must be finite, got {self.alert_threshold}")
            if self.alert_threshold < 0:
                raise refused_value("negative", f"alert_threshold must be >= 0, got {self.alert_threshold}")
        if self.account_min_ratio is not None:
            if not math.isfinite(self.account_min_ratio) or self.account_min_ratio < 0:
                raise refused_value(
                    "negative", f"account_min_ratio must be finite and >= 0, got {self.account_min_ratio}"
                )
            if self.target_ratio < self.account_min_ratio:
                raise refused_value(
                    "target_below_minimum",
                    f"target_ratio ({self.target_ratio}) must be >= account_min_ratio ({self.account_min_ratio})",
                )
        if self.target_ratio < self.min_ratio:
            raise refused_value(
                "target_below_minimum", f"target_ratio ({self.target_ratio}) must be >= min_ratio ({self.min_ratio})"
            )
        for name in ("target_ratio", "min_ratio", "min_seed_time", "hit_and_run_grace"):
            if getattr(self, name) < 0:
                raise refused_value("negative", f"{name} must be >= 0, got {getattr(self, name)}")
        return self


class TrackerProviderConfig(_StrictModel):
    """Per-tracker toggle in tracker.json5.

    Attributes:
        enabled: Whether this tracker is active.
        economy: Optional seeding economy policy. None = activation-only mode.
        cross_seed: Allow this tracker to receive cross-seed injections.
            Defaults to False — trackers must opt in (D9).
        accepts_uploads: Whether the operator uploads to this tracker. Defaults to False —
            opt-in, like ``cross_seed``.
    """

    enabled: bool = False
    # ``offered_unset``: Réglages lists the block's required keys while the block is absent, so a tracker
    # with no economy can be given one (row 887); written together they create the block.
    economy: TrackerEconomyConfig | None = Field(default=None, json_schema_extra={"offered_unset": True})
    cross_seed: bool = False
    accepts_uploads: bool = False


def alert_threshold_of(provider_cfg: TrackerProviderConfig) -> float | None:
    """Resolve the ratio alert threshold of one tracker (DESIGN O-5 A).

    Args:
        provider_cfg: The tracker's ``tracker.providers.<name>`` block.

    Returns:
        :data:`DEFAULT_ALERT_THRESHOLD` when the tracker has no economy block or the block has no
        ``alert_threshold`` key; the configured value otherwise; ``None`` when the key is an
        explicit ``null`` (the alert is off).
    """
    if provider_cfg.economy is None:
        return DEFAULT_ALERT_THRESHOLD
    return provider_cfg.economy.alert_threshold


class TrackerConfig(_StrictModel):
    """Top-level tracker.json5 model.

    Attributes:
        providers: Per-tracker enable/disable toggles.
        priority: Ordered list of tracker names (first = highest priority).
            Used as the fallback when no ``priority_by_media_type``
            override applies to the call.
        priority_by_media_type: Optional ``{media_type: [tracker, …]}``
            overrides used by :class:`~personalscraper.api.tracker._registry.TrackerRegistry`
            (provider-ids feature, sub-phase 12.3 — DESIGN §6.7).
            Every list must be a subset of ``providers.keys()`` —
            references to unknown trackers are rejected at validation
            time so the runtime never silently skips a typo.
    """

    retired_keys: ClassVar[frozenset[str]] = frozenset({"max_total_results", "max_per_tracker", "timeout_per_tracker"})

    providers: dict[str, TrackerProviderConfig] = Field(default_factory=dict)
    priority: list[str] = Field(default_factory=list)
    priority_by_media_type: dict[str, list[str]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_priority_by_media_type(self) -> "TrackerConfig":
        """Reject ``priority_by_media_type`` references to unknown trackers.

        DESIGN §6.7 — every list value must be a subset of
        ``providers.keys()``. Typos are surfaced at config-load time
        rather than silently producing an empty search at runtime.
        """
        known = set(self.providers)
        for media_type, order in self.priority_by_media_type.items():
            unknown = [name for name in order if name not in known]
            if unknown:
                raise refused_value(
                    "unknown_tracker", f"priority_by_media_type[{media_type!r}] references unknown trackers: {unknown}"
                )
        return self


# ---------------------------------------------------------------------------
# Notify config (DESIGN S8.6)
# ---------------------------------------------------------------------------


class NotifyProviderConfig(_StrictModel):
    """Per-notifier toggle in notify.json5.

    Attributes:
        enabled: Whether this notifier is active.
    """

    enabled: bool = False


class NotifyConfig(_StrictModel):
    """Top-level notify.json5 model.

    Attributes:
        healthchecks: Healthchecks ping configuration.
    """

    #: The removed Telegram channel's.
    retired_keys: ClassVar[frozenset[str]] = frozenset({"telegram", "acquire_notify_enabled"})

    healthchecks: NotifyProviderConfig = Field(default_factory=NotifyProviderConfig)


# ---------------------------------------------------------------------------
# Push config (public FCM web values, K5 P6)
# ---------------------------------------------------------------------------


class FcmWebConfig(_StrictModel):
    """The PWA's public Firebase web config and VAPID key.

    Every value is public by design (it ships in the web app's bundle), so none is a secret;
    the one secret of the push channel is the service-account file, kept out of config. All
    fields are optional: the operator fills them in his own overlay.

    Attributes:
        api_key: Firebase web ``apiKey`` (public).
        auth_domain: Firebase ``authDomain``.
        project_id: Firebase ``projectId``.
        messaging_sender_id: Firebase ``messagingSenderId``.
        app_id: Firebase web ``appId``.
        vapid_key: The public VAPID key the browser passes to ``getToken``.
    """

    api_key: str | None = None
    auth_domain: str | None = None
    project_id: str | None = None
    messaging_sender_id: str | None = None
    app_id: str | None = None
    vapid_key: str | None = None


class FcmConfig(_StrictModel):
    """The ``push.fcm`` block.

    Attributes:
        web: The public web config; ``None`` while the operator has not set it.
    """

    web: FcmWebConfig | None = None


class PushConfig(_StrictModel):
    """The ``push`` block of the notify overlay.

    Attributes:
        fcm: The FCM settings.
    """

    fcm: FcmConfig = Field(default_factory=FcmConfig)
