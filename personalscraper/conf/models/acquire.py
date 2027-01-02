"""Config model for the acquisition lobe (RP3).

Owns the ``acquire`` top-level key in the overlay layout.
Mirrors the WAL-safety validator from ``conf/models/indexer.py`` but imports
``probe_mount`` from ``core/sqlite/`` (no ``# layering: allow`` needed —
conf→core is a clean downward import).
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import ClassVar, Literal, get_args

from pydantic import Field, ValidationInfo, field_validator, model_validator

from personalscraper.conf.models import paths as _paths_model
from personalscraper.conf.models._base import _StrictModel
from personalscraper.conf.models._refusals import refused_value
from personalscraper.core.units import ByteSize


class CadenceTierConfig(_StrictModel):
    """Config for one Hot/Warm/Cold tier.

    Attributes:
        max_age_hours: Upper age bound (exclusive) for this tier, in hours.
        interval_minutes: Minimum gap between searches in this tier, in minutes.
    """

    max_age_hours: int = Field(gt=0)
    interval_minutes: int = Field(gt=0)


def _default_tiers() -> list[CadenceTierConfig]:
    """Return the canonical Hot/Warm/Cold tier defaults (DESIGN §3 frozen decision).

    Returns:
        Ordered list of the three canonical tiers (Hot, Warm, Cold).
    """
    return [
        CadenceTierConfig(max_age_hours=72, interval_minutes=120),  # Hot
        CadenceTierConfig(max_age_hours=336, interval_minutes=1440),  # Warm (14d)
        CadenceTierConfig(max_age_hours=720, interval_minutes=10080),  # Cold (30d)
    ]


class CadenceConfig(_StrictModel):
    """Global cadence policy config for the acquisition lobe.

    Attributes:
        tiers: Ordered list of :class:`CadenceTierConfig` (ascending max_age_hours).
            Defaults to the canonical Hot/Warm/Cold policy (DESIGN §3).
        cutoff_days: Age in days at which a season not found is split into its episodes. Must exceed
            the last tier's max_age_hours / 24. Default: 30.
    """

    tiers: list[CadenceTierConfig] = Field(default_factory=_default_tiers)
    cutoff_days: int = Field(default=30, gt=0)

    @model_validator(mode="after")
    def _validate_tier_ladder(self) -> CadenceConfig:
        """Reject invalid tier ladders (DESIGN §4, ACCEPTANCE criterion 3).

        Enforces:
            - ``tiers`` is non-empty;
            - every ``max_age_hours > 0`` and every ``interval_minutes > 0``;
            - ``tiers`` are strictly increasing by ``max_age_hours``;
            - ``cutoff_days * 24 >= tiers[-1].max_age_hours`` (cutoff at or
              beyond the last tier — the canonical policy sets them equal at
              720h/30d, so the bound is ``>=`` not strict ``>``).

        Returns:
            The validated model instance.

        Raises:
            ValueError: If any invariant is violated (Pydantic wraps this into
                a ``ValidationError``).
        """
        if not self.tiers:
            raise refused_value("tiers_empty", "CadenceConfig.tiers must be non-empty.")

        for tier in self.tiers:
            if tier.max_age_hours <= 0:
                raise refused_value(
                    "tier_not_positive", f"CadenceConfig tier max_age_hours must be > 0, got {tier.max_age_hours}."
                )
            if tier.interval_minutes <= 0:
                raise refused_value(
                    "tier_not_positive",
                    f"CadenceConfig tier interval_minutes must be > 0, got {tier.interval_minutes}.",
                )

        for prev, curr in zip(self.tiers, self.tiers[1:]):
            if curr.max_age_hours <= prev.max_age_hours:
                raise refused_value(
                    "tiers_not_increasing",
                    "CadenceConfig.tiers must be strictly increasing by max_age_hours; "
                    f"got {prev.max_age_hours} >= {curr.max_age_hours}.",
                )

        if self.cutoff_days * 24 < self.tiers[-1].max_age_hours:
            raise refused_value(
                "cutoff_before_last_tier",
                "CadenceConfig.cutoff_days must reach at least the last tier; "
                f"cutoff_days*24 ({self.cutoff_days * 24}h) must be >= "
                f"the last tier max_age_hours ({self.tiers[-1].max_age_hours}h).",
            )

        return self


class BandwidthConfig(_StrictModel):
    """Per-torrent and global bandwidth caps for seed safety (O4).

    Values are in bytes per second.  Human-readable strings like ``"5MB"`` are
    coerced via :class:`ByteSize`.  ``None`` means "leave the current client
    setting untouched" (D2: zero is NOT the unlimited sentinel — it is rejected).

    Attributes:
        per_torrent_down: Per-torrent download cap, bytes/s. ``None`` = no cap.
        per_torrent_up: Per-torrent upload cap, bytes/s. ``None`` = no cap.
        global_down: Global download cap applied to the client, bytes/s.
            ``None`` = leave the current qBittorrent setting alone.
        global_up: Global upload cap applied to the client, bytes/s.
            ``None`` = leave the current qBittorrent setting alone.
    """

    # The floor is the field's own, so the settings screen refuses 0 and a negative where they are typed.
    per_torrent_down: int | None = Field(default=None, gt=0)
    per_torrent_up: int | None = Field(default=None, gt=0)
    global_down: int | None = Field(default=None, gt=0)
    global_up: int | None = Field(default=None, gt=0)

    @field_validator(
        "per_torrent_down",
        "per_torrent_up",
        "global_down",
        "global_up",
        mode="before",
    )
    @classmethod
    def _coerce_bytesize(cls, v: object) -> object:
        """Coerce human-readable byte-size strings to integer bytes.

        Delegates to :class:`ByteSize.parse` for string values; passes integers
        and ``None`` through unchanged (D10).

        Args:
            v: Raw value from config — can be ``str``, ``int``, or ``None``.

        Returns:
            Integer byte count, or ``None``.
        """
        if isinstance(v, str):
            return ByteSize.parse(v).bytes
        return v


#: A language a release's audio may be accepted in (row 857).
AudioChoice = Literal["VF", "VOSTFR", "VO"]


#: The lowest resolution a release may have; ``any`` refuses none.
FloorChoice = Literal["any", "720p", "1080p", "2160p"]
#: What a release may be made from, and what it may be encoded with, as the ranking spells them.
SourceChoice = Literal["BluRay", "WEB-DL", "WEBRip", "HDTV", "DVDRip"]
CodecChoice = Literal["x265", "x264", "AV1"]
#: The one put first; ``ranking`` leaves the order to the ranking.
SourceFirst = Literal["ranking", "BluRay", "WEB-DL", "WEBRip", "HDTV", "DVDRip"]
CodecFirst = Literal["ranking", "x265", "x264", "AV1"]


def _every_source() -> list[SourceChoice]:
    """Return the default accepted sources: every one.

    Returns:
        The five of them.
    """
    return ["BluRay", "WEB-DL", "WEBRip", "HDTV", "DVDRip"]


def _h265_and_h264() -> list[CodecChoice]:
    """Return the default accepted codecs: H.265 and H.264.

    Returns:
        ``["x265", "x264"]``.
    """
    return ["x265", "x264"]


def _french_audio() -> list[AudioChoice]:
    """Return the default accepted audio: French alone.

    Returns:
        ``["VF"]``.
    """
    return ["VF"]


class AcquireConfig(_StrictModel):
    """Configuration for the acquire lobe SQLite store.

    The ``db_path`` defaults to ``None``; ``Config._resolve_derived_paths``
    fills it as ``paths.data_dir / <store>[-<env>].db`` (see ``conf/environment.py``) when unset.

    Attributes:
        db_path: Path to the acquire SQLite database. ``None`` = auto-derive.
        cadence: Global Hot/Warm/Cold cadence policy (DESIGN §3). Defaults to
            the canonical policy via :class:`CadenceConfig`.
        bandwidth: Per-torrent and global bandwidth caps for seed safety (O4).
            Defaults to all-``None`` (no caps).
        accepted_audio: The audio a release must carry to be taken, for a follow whose
            quality profile lists none (row 857): ``VF`` (French audio, the default),
            ``VOSTFR`` (French subtitles only), ``VO`` (the original version). A release
            outside the list is refused by the acquisition's hard filter.
        min_resolution: The general profile's minimum resolution (the operator, 2027-01-02): 1080p. A follow may set its
            own, higher or lower, for itself alone.
        accepted_sources: The sources the general profile accepts: every one. A release that names another is refused,
            one that names none is not.
        accepted_codecs: The video codecs it accepts, read the same way: H.265 and H.264, not AV1.
        preferred_source: The source it puts first; ``ranking`` leaves it to the ranking.
        preferred_codec: The codec it puts first: H.265.
        max_episode_size_gb: The size above which no release of an episode is taken, in decimal gigabytes
            (``acquire/cost_limits.py``): 3, for each episode a release names. Zero and below, NaN and Infinity are
            refused, for the three. A hard filter of the search, of the grab's own choice and of a release a person
            names.
        max_film_size_gb: The same for a film: 15.
        max_season_size_gb: The same for a whole season: 50.
        freeleech_only_trackers: The trackers, by their ``tracker.providers`` name, of which
            only a release the tracker states freeleech is taken; a release it states counted,
            or says nothing of, is refused. Empty by default. A name that is no configured
            tracker is refused when the whole configuration loads.
        prefer_low_ratio_cost: Whether, among releases of one quality for the profile, the pick takes freeleech
            first, then the lightest; the tracker's comfort decides between releases of one weight and copies of one
            release (``acquire/cost_order.py``). Never a lesser quality for its cost. Off by default.

    Raises:
        ValueError: If ``db_path`` resolves to a WAL-unsafe filesystem
            (ntfs_macfuse or unknown mount under /Volumes/).
    """

    retired_keys: ClassVar[frozenset[str]] = frozenset({"max_release_size_gb"})

    db_path: Path | None = Field(
        default=None,
        validate_default=True,
        description=(
            "Path to acquire.db. None = auto-derive: paths.data_dir / <store>[-<env>].db (see conf/environment.py)."
        ),
    )
    cadence: CadenceConfig = Field(default_factory=CadenceConfig)
    bandwidth: BandwidthConfig = Field(default_factory=BandwidthConfig)
    accepted_audio: list[AudioChoice] = Field(
        default_factory=_french_audio,
        min_length=1,
        description=(
            "The audio a release must carry to be taken, for a follow whose quality profile lists none: "
            "VF (French audio), VOSTFR (French subtitles only), VO (the original version)."
        ),
    )
    # THE GENERAL QUALITY PROFILE (the operator, 2027-01-02), the same in every environment: « 1080p ou mieux », every
    # source, H.265 first then H.264. What a follow changes, it changes for itself.
    min_resolution: FloorChoice = Field(
        default="1080p",
        description="The lowest resolution a release may have, for a follow that sets none; any refuses none.",
    )
    accepted_sources: list[SourceChoice] = Field(
        default_factory=_every_source,
        min_length=1,
        json_schema_extra={"choices": list(get_args(SourceChoice))},
        description=(
            "The sources a release may be made from, for a follow that keeps to none. All of them refuse nothing, and "
            "a release that names no source is never refused by this list."
        ),
    )
    accepted_codecs: list[CodecChoice] = Field(
        default_factory=_h265_and_h264,
        min_length=1,
        json_schema_extra={"choices": list(get_args(CodecChoice))},
        description=(
            "The video codecs a release may be encoded with, for a follow that keeps to none. All of them refuse "
            "nothing, and a release that names no codec is never refused by this list."
        ),
    )
    preferred_source: SourceFirst = Field(
        default="ranking",
        description="The source put first among the releases accepted; ranking leaves the order to the ranking.",
    )
    preferred_codec: CodecFirst = Field(
        default="x265",
        description="The video codec put first among the releases accepted; ranking leaves the order to the ranking.",
    )
    # The operator, 2026-12-30: 3 for an episode, 15 for a film, 50 for a season, in every environment. The bound is
    # declared on the field, not only in the validator below: Réglages reads it here and refuses a zero as it is typed.
    max_episode_size_gb: float = Field(
        default=3.0,
        gt=0,
        description="The size above which no release of an episode is taken, in decimal gigabytes, per episode named.",
    )
    max_film_size_gb: float = Field(
        default=15.0,
        gt=0,
        description="The size above which no release of a film is taken, in decimal gigabytes.",
    )
    max_season_size_gb: float = Field(
        default=50.0,
        gt=0,
        description="The size above which no release of a season is taken, in decimal gigabytes.",
    )
    freeleech_only_trackers: list[str] = Field(
        default_factory=list,
        # Réglages serves the configured trackers' names with this list, and refuses another where typed.
        json_schema_extra={"choices_from": "tracker.providers"},
        description=(
            "The trackers (their tracker.providers name) of which only a freeleech release is taken. "
            "A release the tracker does not state freeleech is refused: unknown is never free."
        ),
    )

    prefer_low_ratio_cost: bool = Field(
        default=False,
        description=(
            "Among releases of one quality, take freeleech first, then the lightest; at one weight, the most "
            "comfortable tracker's. A lesser quality is never taken for its cost."
        ),
    )

    @field_validator("max_episode_size_gb", "max_film_size_gb", "max_season_size_gb", mode="after")
    @classmethod
    def _reject_no_finite_ceiling(cls, v: float, info: ValidationInfo) -> float:
        """Refuse a ceiling that is no finite number: JSON5 writes ``NaN`` and ``Infinity``.

        An infinite ceiling forbids nothing while the configuration reads as one that has a ceiling, and every
        comparison with NaN is false, so no release would be above it.

        Args:
            v: The value after coercion.
            info: The field.

        Returns:
            The value unchanged if valid.

        Raises:
            ValueError: If the value is NaN or infinite.
        """
        if not math.isfinite(v):
            raise refused_value("not_positive", f"{info.field_name} must be a finite number > 0; got {v}.")
        return v

    @field_validator("freeleech_only_trackers", mode="after")
    @classmethod
    def _normalise_tracker_names(cls, v: list[str]) -> list[str]:
        """Lowercase and trim the tracker names, once each, in their order.

        A release names its tracker by the lowercase key of ``tracker.providers``; a name
        typed « C411 » must still forbid.

        Args:
            v: The names as the file holds them.

        Returns:
            The names lowercased and trimmed, duplicates dropped.

        Raises:
            ValueError: If a name is empty.
        """
        names = [name.strip().lower() for name in v]
        if any(not name for name in names):
            raise refused_value("name_empty", "freeleech_only_trackers holds an empty tracker name.")
        return list(dict.fromkeys(names))

    @field_validator("db_path", mode="after")
    @classmethod
    def _reject_external_mount(cls, v: Path | None) -> Path | None:
        """Resolve db_path and reject WAL-unsafe filesystem types.

        Mirrors IndexerConfig._reject_external_mount but imports probe_mount
        from core/sqlite/ (conf→core is a clean downward import; no marker needed).

        Args:
            v: Raw Path value (may be relative, may be None).

        Returns:
            Absolute Path with ``~`` expanded, or None if not set.

        Raises:
            ValueError: If the resolved path is on a WAL-unsafe filesystem.
        """
        if v is None:
            return v
        resolved = v.expanduser()
        if not resolved.is_absolute():
            project_root = _paths_model._PROJECT_ROOT.get()
            base = project_root if project_root is not None else Path.cwd()
            resolved = (base / resolved).resolve()

        try:
            from personalscraper.core.sqlite._fs_probe import probe_mount

            info = probe_mount(str(resolved))
            fs_type = info.fs_type if info is not None else None

            if (
                info is not None
                and str(resolved).startswith("/Volumes/")
                and not info.mount_point.startswith("/Volumes/")
            ):
                fs_type = None

            if fs_type in ("ntfs_macfuse", "unknown"):
                raise refused_value(
                    "unsafe_disk",
                    f"acquire.db_path {resolved} is on a WAL-unsafe filesystem "
                    f"({fs_type}). The acquire database must reside on an APFS volume.",
                )

            if fs_type is None and str(resolved).startswith("/Volumes/"):
                raise refused_value(
                    "unsafe_disk",
                    f"acquire.db_path {resolved} appears to be on an external volume "
                    "whose filesystem type could not be determined. "
                    "The acquire database must reside on the internal APFS disk.",
                )
        except ImportError:
            pass

        return resolved


__all__ = ["AcquireConfig", "BandwidthConfig", "CadenceConfig", "CadenceTierConfig"]
