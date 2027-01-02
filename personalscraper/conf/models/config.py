"""Top-level Config model with all validators and helper methods."""

import re
from pathlib import Path
from typing import Annotated

from pydantic import Field, field_validator, model_validator

from personalscraper.conf.environment import StoreName, store_path
from personalscraper.conf.ids import BUILTIN_CATEGORY_IDS
from personalscraper.conf.isolation import assert_isolated
from personalscraper.conf.models._base import _StrictModel
from personalscraper.conf.models._refusals import refused_value
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import (
    MetadataConfig,
    NotifyConfig,
    PushConfig,
    RankingConfig,
    TorrentConfig,
    TrackerConfig,
)
from personalscraper.conf.models.categories import (
    AnimeRule,
    CategoryConfig,
    CategoryRule,
    GenreMapping,
)
from personalscraper.conf.models.disks import DiskConfig
from personalscraper.conf.models.fuzzy import FuzzyMatchConfig
from personalscraper.conf.models.indexer import IndexerConfig
from personalscraper.conf.models.mcp import McpConfig
from personalscraper.conf.models.paths import PathConfig
from personalscraper.conf.models.pipeline import PipelineConfig
from personalscraper.conf.models.playback import PlaybackConfig
from personalscraper.conf.models.preferences import LibraryPrefs
from personalscraper.conf.models.providers import ProvidersConfig
from personalscraper.conf.models.rwk import RwkConfig
from personalscraper.conf.models.schedules import SchedulesConfig
from personalscraper.conf.models.scraper import (
    IngestConfig,
    ProcessCleanConfig,
    ScraperConfig,
    SortConfig,
    ThresholdsConfig,
)
from personalscraper.conf.models.staging import StagingDirConfig
from personalscraper.conf.models.trailers import TrailersConfig
from personalscraper.conf.models.watch_seed import CrossSeedConfig, WatchConfig
from personalscraper.conf.models.web import WebConfig

# ---------------------------------------------------------------------------
# Type alias re-exported for consumers that import from conf.models
# ---------------------------------------------------------------------------


class Config(_StrictModel):
    """Top-level config.json5 parsed model.

    Attributes:
        config_version: Schema version for future migrations.
        paths: Non-disk paths used by the pipeline.
        disks: Storage disks with accepted categories.
        custom_categories: User-defined category IDs beyond the 11 builtins.
        categories: Category configuration (folder name, aliases).
        category_rules: Pattern-based classification rules, evaluated in order.
        anime_rule: Special anime detection rule (TMDB has no dedicated Anime genre).
        genre_mapping: Genre ID → category_id mapping by API provider.
        library: Library maintenance preferences.
        ingest: Ingest step tunables (min_ratio threshold, etc.).
        sort: Sort step tunables (verify_seed_pure opt-in guard, enforced).
        process_clean: Process clean sub-step tunables (verify_seed_pure flag is
            reserved — not yet enforced; see ``ProcessCleanConfig``).
        trailers: Trailer download feature configuration. Disabled by default (enabled=False).
        indexer: Media indexer sub-system configuration.
        acquire: Acquisition lobe SQLite store configuration (RP3).
        cross_seed: Cross-seeding engine configuration (watch-seed feature).
            Disabled by default (enabled=False).
        watch: Watcher daemon configuration (watch-seed feature).
            Disabled by default (enabled=False).
        rwk: RWK's switches and the room its ratio torrents may take; off until a person turns it on.
        web: TorrentMate web UI server configuration (tm-shell feature).
        mcp: The MCP server assistants connect to; without an access key it answers nothing.
        pipeline: The pipeline's tunnels (K4b). Off by default (tunnels.enabled=False).
        playback: PlexRemote's recording of the viewings. On by default.
        schedules: The scheduled jobs' cadences (K8). Off by default (enabled=False).
    """

    config_version: int = Field(default=1, description="Schema version, kept for a future migration.")

    paths: PathConfig
    disks: Annotated[list[DiskConfig], Field(min_length=1)]

    # Categories: the 11 builtin IDs + user-declared customs
    custom_categories: list[str] = Field(
        default_factory=list,
        description="User-defined category IDs beyond the built-in ones.",
    )
    categories: dict[str, CategoryConfig] = Field(default_factory=dict)

    # Classification layers (priority 2-5, see DESIGN §Classification pipeline)
    category_rules: list[CategoryRule] = Field(
        default_factory=list,
        description="Pattern-based classification rules, evaluated in order.",
    )
    anime_rule: AnimeRule = Field(default_factory=AnimeRule)
    genre_mapping: GenreMapping = Field(default_factory=GenreMapping)

    fuzzy_match: FuzzyMatchConfig = Field(default_factory=FuzzyMatchConfig)

    scraper: ScraperConfig = Field(default_factory=ScraperConfig)

    ingest: IngestConfig = Field(default_factory=IngestConfig)

    sort: SortConfig = Field(default_factory=SortConfig)

    process_clean: ProcessCleanConfig = Field(default_factory=ProcessCleanConfig)

    library: LibraryPrefs = Field(default_factory=LibraryPrefs)

    staging_dirs: list[StagingDirConfig] = Field(
        ...,
        description=("Staging subdirectory layout. Required. See MANUAL.md §Staging layout for migration steps."),
    )

    trailers: TrailersConfig = Field(default_factory=TrailersConfig)

    thresholds: ThresholdsConfig = Field(default_factory=ThresholdsConfig)

    indexer: IndexerConfig = Field(default_factory=IndexerConfig)

    acquire: AcquireConfig = Field(default_factory=AcquireConfig)

    cross_seed: CrossSeedConfig = Field(default_factory=CrossSeedConfig)
    watch: WatchConfig = Field(default_factory=WatchConfig)
    rwk: RwkConfig = Field(default_factory=RwkConfig)
    web: WebConfig = Field(default_factory=WebConfig)
    mcp: McpConfig = Field(default_factory=McpConfig)
    pipeline: PipelineConfig = Field(default_factory=PipelineConfig)
    playback: PlaybackConfig = Field(default_factory=PlaybackConfig)
    schedules: SchedulesConfig = Field(default_factory=SchedulesConfig)

    metadata: MetadataConfig = Field(default_factory=MetadataConfig)
    torrent: TorrentConfig = Field(default_factory=TorrentConfig)
    tracker: TrackerConfig = Field(default_factory=TrackerConfig)
    ranking: RankingConfig = Field(default_factory=RankingConfig)
    notify: NotifyConfig = Field(default_factory=NotifyConfig)
    push: PushConfig = Field(default_factory=PushConfig)

    providers: ProvidersConfig = Field(default_factory=ProvidersConfig)

    @model_validator(mode="after")
    def _validate_freeleech_only_trackers(self) -> "Config":
        """Refuse a freeleech-only tracker that is no configured tracker.

        ``acquire.freeleech_only_trackers`` forbids by name: a mistyped name would forbid
        nothing and say nothing, on a setting whose whole purpose is to forbid.

        Returns:
            self after validation.

        Raises:
            ValueError: If a name is not a key of ``tracker.providers``.
        """
        unknown = sorted(set(self.acquire.freeleech_only_trackers) - set(self.tracker.providers))
        if unknown:
            raise refused_value(
                "unknown_tracker",
                f"acquire.freeleech_only_trackers names {unknown}, not configured under tracker.providers "
                f"(known: {sorted(self.tracker.providers)}).",
            )
        return self

    @model_validator(mode="after")
    def _validate_rwk_folder(self) -> "Config":
        """Refuse an RWK folder the ingest or the sort reads, or one that holds what they read.

        The folder is the second protection of a ratio torrent, beside its tag: without it, a torrent that
        lost its tag would be filed as a medium.

        Returns:
            self after validation.

        Raises:
            ValueError: The folder is the completed downloads' or the staging area, is under one of them,
                or holds one of them.
        """
        folder = self.rwk.download_dir
        for read in (self.paths.torrent_complete_dir, self.paths.staging_dir):
            if folder is not None and (folder.is_relative_to(read) or read.is_relative_to(folder)):
                raise refused_value("folder_shared", f"rwk.download_dir: {folder} meets {read}, which is filed from")
        return self

    @model_validator(mode="after")
    def _resolve_derived_paths(self) -> "Config":
        """Resolve derived paths from ``paths.data_dir`` when not explicitly set.

        - ``indexer.db_path`` → the library store in ``paths.data_dir``
        - ``acquire.db_path`` → the acquire store in ``paths.data_dir``
        - ``trailers.state_file`` → ``paths.data_dir / 'trailers_state.json'``

        The store file names follow ``PERSONALSCRAPER_ENV`` (``prod`` keeps the
        historical ``library.db`` / ``acquire.db``; absent is refused). Then the isolation guard checks
        that ``paths.data_dir``, the store paths, ``web.stream_key``, the disks and
        ``paths.staging_dir`` belong to this environment.

        Returns:
            self with derived paths resolved.

        Raises:
            EnvironmentSettingError: ``PERSONALSCRAPER_ENV`` is unset or set to an unknown
                value (a ``ValueError``, so Pydantic wraps it as a load error).
            EnvironmentIsolationError: ``paths.data_dir`` is marked for another
                environment or its marker is unreadable, is unmarked outside prod, a
                store lies outside it outside prod, or, outside prod, the stream key is
                prod's, an enabled torrent client has no scope, or a mounted disk or staging
                directory lacks the environment's root marker (a ``ValueError`` too).
        """
        if self.indexer.db_path is None:
            object.__setattr__(self.indexer, "db_path", store_path(self.paths.data_dir, StoreName.LIBRARY))
        if self.acquire.db_path is None:
            object.__setattr__(self.acquire, "db_path", store_path(self.paths.data_dir, StoreName.ACQUIRE))
        if self.trailers.state_file is None:
            object.__setattr__(self.trailers, "state_file", str(self.paths.data_dir / "trailers_state.json"))
        assert_isolated(self)
        return self

    @property
    def app_db_path(self) -> Path:
        """Locate the environment's ``app`` store: the file the history, the decisions and the journal live in.

        Unlike ``indexer.db_path`` and ``acquire.db_path`` it is not a setting: the file is the one
        ``paths.data_dir`` holds for the environment (``app.db``, ``app-staging.db``, ``app-dev.db``).

        Returns:
            The ``app`` store's path.

        Raises:
            EnvironmentSettingError: ``PERSONALSCRAPER_ENV`` is unset or invalid.
        """
        return store_path(self.paths.data_dir, StoreName.APP)

    @property
    def all_category_ids(self) -> frozenset[str]:
        """Return union of builtin and custom category IDs.

        Returns:
            Frozenset of all known category IDs.
        """
        return BUILTIN_CATEGORY_IDS | frozenset(self.custom_categories)

    @field_validator("custom_categories")
    @classmethod
    def _validate_custom_ids(cls, v: list[str]) -> list[str]:
        """Validate custom category IDs format and no builtin collision.

        Args:
            v: List of custom category ID strings.

        Returns:
            Validated list of custom category IDs.

        Raises:
            ValueError: If any ID has invalid format or conflicts with a builtin.
        """
        pattern = r"^[a-z][a-z0-9_]*$"
        for cid in v:
            if not re.match(pattern, cid):
                raise refused_value(
                    "invalid_category_name", f"Invalid custom category ID '{cid}'. Must match {pattern}"
                )
            if cid in BUILTIN_CATEGORY_IDS:
                raise refused_value("category_name_taken", f"Custom category '{cid}' conflicts with builtin ID")
        return v

    @model_validator(mode="after")
    def _validate_cross_references(self) -> "Config":
        """Validate all category ID references are consistent.

        Checks: categories dict keys ⊆ known, disks[*].categories ⊆ known,
        disk IDs unique, genre_mapping values ⊆ known, anime_rule.maps_to ⊆ known,
        category_rules[*].category ⊆ known.

        Returns:
            self after validation.

        Raises:
            ValueError: If any cross-reference is invalid or inconsistent.
        """
        known = self.all_category_ids

        # categories dict keys must be known IDs
        unknown_cats = set(self.categories.keys()) - known
        if unknown_cats:
            raise refused_value(
                "unknown_category",
                f"Unknown category IDs in 'categories': {sorted(unknown_cats)}. Known: {sorted(known)}",
            )

        # disks[*].categories must be known IDs
        for disk in self.disks:
            unknown = set(disk.categories) - known
            if unknown:
                raise refused_value(
                    "unknown_category", f"Disk '{disk.id}' references unknown categories: {sorted(unknown)}"
                )

        # disk IDs must be unique
        dids = [d.id for d in self.disks]
        if len(dids) != len(set(dids)):
            raise refused_value("duplicate_id", f"Duplicate disk IDs: {dids}")

        # genre_mapping values must be known IDs
        for provider, mapping in (
            ("tmdb_movies", self.genre_mapping.tmdb_movies),
            ("tmdb_tv", self.genre_mapping.tmdb_tv),
            ("tvdb", self.genre_mapping.tvdb),
        ):
            unknown = set(mapping.values()) - known
            if unknown:
                raise refused_value(
                    "unknown_category", f"genre_mapping.{provider} references unknown categories: {sorted(unknown)}"
                )

        if self.genre_mapping.default_movies_category not in known:
            raise refused_value(
                "unknown_category", f"default_movies_category '{self.genre_mapping.default_movies_category}' unknown"
            )
        if self.genre_mapping.default_tv_category not in known:
            raise refused_value(
                "unknown_category", f"default_tv_category '{self.genre_mapping.default_tv_category}' unknown"
            )

        # anime_rule.maps_to must be a known ID
        if self.anime_rule.maps_to not in known:
            raise refused_value("unknown_category", f"anime_rule.maps_to '{self.anime_rule.maps_to}' unknown")

        # category_rules[*].category must be known IDs
        for i, rule in enumerate(self.category_rules):
            if rule.category not in known:
                raise refused_value("unknown_category", f"category_rules[{i}].category '{rule.category}' unknown")

        return self

    @model_validator(mode="before")
    @classmethod
    def _check_staging_dirs_present(cls, data: dict[str, object]) -> dict[str, object]:
        """Emit a friendly error when staging_dirs is missing.

        Args:
            data: Raw config dict[str, object] before field validation.

        Returns:
            data unchanged (validation continues normally).

        Raises:
            ValueError: With a human-readable migration hint if staging_dirs is absent.
        """
        if isinstance(data, dict) and "staging_dirs" not in data:
            raise ValueError(
                "`staging_dirs` missing from config.json5 — see MANUAL.md §Staging layout for migration steps."
            )
        return data

    @model_validator(mode="after")
    def _validate_staging_dirs(self) -> "Config":
        """Validate staging_dirs entries when present.

        Checks: unique IDs, exactly one role='ingest' entry, all file_type
        values reference valid FileType members (already checked at field level,
        but cross-entry uniqueness of IDs is checked here).

        Returns:
            self after validation.

        Raises:
            ValueError: If IDs are duplicated or ingest role count != 1.
        """
        # Unique IDs
        seen_ids: set[int] = set()
        for entry in self.staging_dirs:
            if entry.id in seen_ids:
                raise refused_value(
                    "duplicate_id", f"Duplicate staging_dirs id={entry.id}. Each entry must have a unique id."
                )
            seen_ids.add(entry.id)

        # Exactly one ingest role
        ingest_entries = [e for e in self.staging_dirs if e.role == "ingest"]
        if len(ingest_entries) != 1:
            raise refused_value(
                "one_ingest_folder",
                f"staging_dirs must have exactly one entry with role='ingest' "
                f"(found {len(ingest_entries)}). "
                "One entry (the ingest staging dir) must declare role='ingest'.",
            )

        return self

    def category(self, category_id: str) -> CategoryConfig:
        """Return category config for an ID, falling back to default label.

        Args:
            category_id: A builtin or custom category ID.

        Returns:
            CategoryConfig from ``self.categories`` if present, otherwise a
            default constructed from ``default_label(category_id)``.
        """
        return self.categories.get(category_id) or CategoryConfig.default_for(category_id)

    def disks_accepting(self, category_id: str) -> list[DiskConfig]:
        """Return all disks that accept a given category.

        Args:
            category_id: Category ID to filter by.

        Returns:
            List of DiskConfig instances whose categories include category_id.
        """
        return [d for d in self.disks if category_id in d.categories]

    def resolve_category_alias(self, user_input: str) -> str | None:
        """Resolve a CLI --category input to a category_id.

        Accepts: (1) a valid ID directly, (2) an explicit alias in
        ``categories[id].aliases``. Does NOT accept folder_name as alias
        (many-to-one collision possible).

        Args:
            user_input: The --category argument value.

        Returns:
            Resolved category_id, or None if no match.
        """
        if user_input in self.all_category_ids:
            return user_input
        for cid, cfg in self.categories.items():
            if user_input in cfg.aliases:
                return cid
        return None
