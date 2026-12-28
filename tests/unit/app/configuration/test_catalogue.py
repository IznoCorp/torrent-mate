"""The settings by topic: every file and key placed once, typed from the model, filtered by right."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from pathlib import Path
from typing import Any

import json5
import pytest

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.rights import Right
from personalscraper.app.configuration.catalogue import (
    FILE_TOPICS,
    HOME_FILES,
    Setting,
    SettingsCatalogue,
    SettingsTopic,
    SettingType,
    TopicId,
)
from personalscraper.app.errors import AppForbidden
from personalscraper.app.schedulers.jobs import JOBS
from personalscraper.conf.environment import Environment
from personalscraper.conf.ids import BUILTIN_CATEGORY_IDS
from personalscraper.conf.models.api_config import DEFAULT_ALERT_THRESHOLD, MetadataPriorities
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.preferences import RESOLUTIONS, VIDEO_CODECS
from personalscraper.conf.models.schedules import JobId

from .conftest import EXAMPLE_DIR

_TRACKER_ECONOMY = """{
  tracker: {
    providers: {
      "v3x.club": {
        enabled: true,
        economy: { target_ratio: 2.0, min_ratio: 1.0, min_seed_time: "72h" },
      },
    },
  },
}
"""


def _topics(config_dir: Path, actor: Actor, environment: Environment = Environment.DEV) -> list[SettingsTopic]:
    """Read the topics as one actor.

    Args:
        config_dir: The configuration directory.
        actor: Who reads.
        environment: The environment of the instance.

    Returns:
        The topics.
    """
    return SettingsCatalogue(config_dir, environment).topics(actor)


def _settings(topics: list[SettingsTopic]) -> dict[str, tuple[TopicId, Setting]]:
    """Index the settings by their key, refusing a key placed twice.

    Args:
        topics: The topics read.

    Returns:
        Each key with its topic and its setting.
    """
    found: dict[str, tuple[TopicId, Setting]] = {}
    for topic in topics:
        for setting in topic.settings:
            assert setting.key not in found, f"{setting.key} is placed twice"
            found[setting.key] = (topic.id, setting)
    return found


def _example_leaves(value: Any, prefix: str) -> list[str]:
    """List the keys of an example file's values, a list being one value.

    Args:
        value: The value under ``prefix``.
        prefix: Its dotted key.

    Returns:
        The dotted keys of the leaves; an empty object has none.
    """
    if not isinstance(value, dict):
        return [prefix]
    return [leaf for name, inner in value.items() for leaf in _example_leaves(inner, f"{prefix}.{name}")]


def test_every_example_file_and_key_has_one_topic(config_dir: Path, actor_with: Callable[..., Actor]) -> None:
    """Each file of ``config.example`` has a topic, and each key it holds is a setting of exactly one."""
    found = _settings(_topics(config_dir, actor_with(Right.CONFIGURATION_VIEW)))

    for path in sorted(EXAMPLE_DIR.glob("*.json5")):
        assert path.stem in FILE_TOPICS, f"{path.name} has no topic"
        for name, value in json5.loads(path.read_text(encoding="utf-8")).items():
            for key in _example_leaves(value, name):
                assert key in found, f"{path.name}: {key} has no setting"
                topic, setting = found[key]
                assert (setting.file, topic) == (path.stem, FILE_TOPICS[path.stem])


def test_every_key_of_the_model_has_a_home_file(config_dir: Path) -> None:
    """A top-level key added to ``Config`` fails here until a file, and so a topic, holds it."""
    assert set(HOME_FILES) == set(Config.model_fields)
    assert set(HOME_FILES.values()) <= set(FILE_TOPICS)


def test_the_parallelism_bound_is_in_service(config_dir: Path, actor_with: Callable[..., Actor]) -> None:
    """``max_parallel``, commented out in the file, is served with its default in ``service``."""
    topic, setting = _settings(_topics(config_dir, actor_with(Right.CONFIGURATION_VIEW)))[
        "pipeline.tunnels.max_parallel"
    ]

    assert topic is TopicId.SERVICE
    assert (setting.file, setting.type, setting.raw) == ("pipeline", SettingType.NUMBER, 2)


def test_a_setting_says_whether_its_file_writes_it(config_dir: Path, actor_with: Callable[..., Actor]) -> None:
    """Preprod reading 2026-12-26: a key absent from the file was drawn « Valeur enregistrée » over its default.

    ``max_parallel`` is commented out in the file: its default is served, ``written`` false. A key the file
    holds is ``written``, and so is one under an object the file holds only in part.
    """
    (config_dir / "tracker.json5").write_text(_TRACKER_ECONOMY, encoding="utf-8")
    found = _settings(_topics(config_dir, actor_with(Right.CONFIGURATION_VIEW)))

    assert found["pipeline.tunnels.max_parallel"][1].written is False
    assert found["tracker.providers.v3x.club.economy.min_seed_time"][1].written is True
    assert found["tracker.providers.v3x.club.economy.alert_threshold"][1].written is False


def test_a_topic_carries_the_digest_of_each_of_its_files(config_dir: Path, actor_with: Callable[..., Actor]) -> None:
    """``files`` names the same files as ``file_names``, each with the SHA-256 of its bytes."""
    topics = _topics(config_dir, actor_with(Right.CONFIGURATION_VIEW))

    assert [topic.id for topic in topics] == list(TopicId)
    for topic in topics:
        assert tuple(entry.name for entry in topic.files) == topic.file_names
        for entry in topic.files:
            content = (config_dir / f"{entry.name}.json5").read_bytes()
            assert entry.digest == hashlib.sha256(content).hexdigest()


def test_an_undeclared_file_answers_its_defaults_and_an_empty_digest(
    config_dir: Path, actor_with: Callable[..., Actor]
) -> None:
    """A file the master does not list is served from the model, whatever lies on disk."""
    master = config_dir / "config.json5"
    master.write_text(master.read_text(encoding="utf-8").replace('"pipeline.json5",', ""), encoding="utf-8")
    (config_dir / "pipeline.json5").write_text("{ pipeline: { tunnels: { max_parallel: 7 } } }", encoding="utf-8")

    topics = _topics(config_dir, actor_with(Right.CONFIGURATION_VIEW))

    service = next(topic for topic in topics if topic.id is TopicId.SERVICE)
    assert {entry.name: entry.digest for entry in service.files}["pipeline"] == ""
    assert _settings(topics)["pipeline.tunnels.max_parallel"][1].raw == 2


def test_the_types_and_precisions_follow_the_model(config_dir: Path, actor_with: Callable[..., Actor]) -> None:
    """Each kind of field is typed, a whole number written with a decimal keeps its precision."""
    (config_dir / "tracker.json5").write_text(_TRACKER_ECONOMY, encoding="utf-8")
    found = _settings(_topics(config_dir, actor_with(Right.CONFIGURATION_VIEW)))

    expected = {
        "paths.staging_dir": SettingType.PATH,
        "indexer.db_path": SettingType.PATH,
        "disks": SettingType.STRUCTURE,
        "custom_categories": SettingType.LIST,
        "anime_rule.enabled": SettingType.BOOLEAN,
        "anime_rule.applies_to": SettingType.TEXT,
        "library.video.max_size_movie_gb": SettingType.NUMBER,
        "acquire.cadence.tiers": SettingType.STRUCTURE,
        "acquire.max_release_size_gb": SettingType.NUMBER,
        "acquire.freeleech_only_trackers": SettingType.LIST,
        "tracker.providers.v3x.club.economy.min_seed_time": SettingType.DURATION,
        "tracker.providers.v3x.club.economy.hit_and_run_grace": SettingType.DURATION,
        "tracker.providers.v3x.club.economy.alert_threshold": SettingType.NUMBER,
        "schedules.jobs.grab.cron": SettingType.SCHEDULE,
        "schedules.jobs.grab.enabled": SettingType.BOOLEAN,
    }
    assert {key: found[key][1].type for key in expected} == expected
    assert found["tracker.providers.v3x.club.economy.min_seed_time"][1].raw == "72h"
    # The two cost limits are settings of the acquisition, unset by default: no ceiling, no tracker.
    assert found["acquire.max_release_size_gb"][1].raw is None
    assert found["acquire.freeleech_only_trackers"][1].raw == []
    assert found["acquire.max_release_size_gb"][0] is found["acquire.accepted_audio"][0]
    assert found["tracker.providers.v3x.club.economy.target_ratio"][1].precision == 1
    assert found["library.video.max_size_movie_gb"][1].precision == 1
    assert found["thresholds.min_free_space_disk_gb"][1].precision is None
    assert found["fuzzy_match.min_length_ratio"][1].precision is None


def test_the_passes_are_every_job_with_the_environment_cadence(
    config_dir: Path, actor_with: Callable[..., Actor]
) -> None:
    """The switch, then twelve cadences and their switches; an unset key follows the environment."""
    (config_dir / "schedules.json5").write_text(
        '{ schedules: { enabled: false, jobs: { grab: { cron: "5 1 * * *" } } } }', encoding="utf-8"
    )
    topics = _topics(config_dir, actor_with(Right.CONFIGURATION_VIEW), Environment.PROD)

    passes = next(topic for topic in topics if topic.id is TopicId.SCHEDULES)
    values = {setting.key: setting.raw for setting in passes.settings}
    assert passes.file_names == ("schedules",)
    assert len(passes.settings) == 25
    assert values["schedules.jobs.grab.cron"] == "5 1 * * *"
    assert values["schedules.jobs.grab.enabled"] is True
    assert values["schedules.jobs.search.cron"] == "10 3,15 * * *"
    assert values["schedules.jobs.seed-purge.enabled"] is False


def test_trackers_view_alone_reads_the_tracker_settings_and_no_path(
    config_dir: Path, actor_with: Callable[..., Actor]
) -> None:
    """The Trackers page's right answers the tracker file's settings only."""
    topics = _topics(config_dir, actor_with(Right.TRACKERS_VIEW))

    assert [(topic.id, topic.file_names) for topic in topics] == [(TopicId.ACQUISITION, ("tracker",))]
    assert all(setting.key.startswith("tracker.") for setting in topics[0].settings)
    assert not any(setting.type is SettingType.PATH for setting in topics[0].settings)


def test_system_view_alone_reads_the_parallelism_bound(config_dir: Path, actor_with: Callable[..., Actor]) -> None:
    """The Système page's right answers the one bound its levers draw."""
    topics = _topics(config_dir, actor_with(Right.SYSTEM_VIEW))

    assert [(topic.id, [setting.key for setting in topic.settings]) for topic in topics] == [
        (TopicId.SERVICE, ["pipeline.tunnels.max_parallel"])
    ]


def test_two_narrow_rights_read_both_and_no_right_reads_nothing(
    config_dir: Path, actor_with: Callable[..., Actor]
) -> None:
    """The narrow rights add up; an actor holding none of the three is refused."""
    both = _topics(config_dir, actor_with(Right.TRACKERS_VIEW, Right.SYSTEM_VIEW))

    assert [topic.id for topic in both] == [TopicId.ACQUISITION, TopicId.SERVICE]
    with pytest.raises(AppForbidden):
        _topics(config_dir, actor_with(Right.LIBRARY_READ))


def test_a_key_only_local_holds_is_answered_with_its_value(config_dir: Path, actor_with: Callable[..., Actor]) -> None:
    """``local.json5`` alone holds ``web``: its values apply, under its name and digest."""
    (config_dir / "web.json5").write_text("{}", encoding="utf-8")
    (config_dir / "local.json5").write_text("{ web: { port: 9999, cookie_secure: false } }", encoding="utf-8")

    topics = _topics(config_dir, actor_with(Right.CONFIGURATION_VIEW))

    found = _settings(topics)
    assert [(found[key][1].file, found[key][1].raw) for key in ("web.port", "web.cookie_secure")] == [
        ("local", 9999),
        ("local", False),
    ]
    service = next(topic for topic in topics if topic.id is TopicId.SERVICE)
    digest = hashlib.sha256((config_dir / "local.json5").read_bytes()).hexdigest()
    assert {entry.name: entry.digest for entry in service.files}["local"] == digest


def test_a_key_local_overrides_is_answered_as_it_applies(config_dir: Path, actor_with: Callable[..., Actor]) -> None:
    """The bound the processes run with is ``local.json5``'s, whatever its home file says."""
    (config_dir / "pipeline.json5").write_text("{ pipeline: { tunnels: { max_parallel: 3 } } }", encoding="utf-8")
    (config_dir / "local.json5").write_text("{ pipeline: { tunnels: { max_parallel: 5 } } }", encoding="utf-8")

    setting = _settings(_topics(config_dir, actor_with(Right.SYSTEM_VIEW)))["pipeline.tunnels.max_parallel"][1]

    assert (setting.file, setting.raw) == ("local", 5)


_UNREAD_ORDERS = (
    "metadata.priorities.movie_scraping",
    "metadata.priorities.series_scraping",
    "metadata.priorities.recommendations",
    "metadata.priorities.notations",
)


def test_an_order_nothing_reads_is_not_served_as_a_setting_even_when_a_file_holds_it(
    config_dir: Path, actor_with: Callable[..., Actor]
) -> None:
    """The settings page shows only what acts: the TV scraper reads ``episode_scraping``, nobody the four others."""
    (config_dir / "metadata.json5").write_text(
        """{
  metadata: {
    priorities: {
      movie_scraping: { tmdb: 1 },
      series_scraping: { tvdb: 1 },
      episode_scraping: { tvdb: 1, tmdb: 2 },
      recommendations: { trakt: 1 },
      notations: { omdb: 1 },
    },
  },
}
""",
        encoding="utf-8",
    )

    found = _settings(_topics(config_dir, actor_with(Right.CONFIGURATION_VIEW)))

    # An order is served by its entries: ``episode_scraping.tvdb`` is one setting.
    assert "metadata.priorities.episode_scraping.tvdb" in found
    assert [key for key in found if key.startswith(tuple(f"{order}." for order in _UNREAD_ORDERS))] == []


def test_a_switch_nothing_reads_is_no_setting_even_when_a_file_holds_it(
    config_dir: Path, actor_with: Callable[..., Actor]
) -> None:
    """Trakt's switch read « inactif » while Trakt answered: a provider runs by its chain and its key alone."""
    (config_dir / "metadata.json5").write_text(
        """{
  metadata: {
    providers: { trakt: { enabled: false }, tmdb: { enabled: true } },
    priorities: { episode_scraping: { tvdb: 1 } },
    defaults: { language: "fr-FR", fallback_language: "en-US", prefer_local_title: true },
  },
}
""",
        encoding="utf-8",
    )

    found = _settings(_topics(config_dir, actor_with(Right.CONFIGURATION_VIEW)))

    assert "metadata.priorities.episode_scraping.tvdb" in found
    assert [key for key in found if key.startswith(("metadata.providers.", "metadata.defaults."))] == []


def test_a_configuration_still_holding_an_unread_order_loads(config_dir: Path) -> None:
    """The field stays accepted and ignored: no deployed file is refused for the order it carries."""
    held = MetadataPriorities.model_validate({"recommendations": {"trakt": 1}, "notations": {"omdb": 1}})

    assert held.recommendations == {"trakt": 1}


def test_a_number_carries_the_bounds_its_field_declares(config_dir: Path, actor_with: Callable[..., Actor]) -> None:
    """The bounds of a number are the model's own, so the interface refuses where it is typed what a save refuses.

    Preprod reading of 2026-12-26: a port 99999 or 0, a free-space floor of -5 and zero tunnels were each filed as a
    pending edit, the catalogue serving nothing to check them against.
    """
    found = _settings(_topics(config_dir, actor_with(Right.CONFIGURATION_VIEW)))

    bounds = {
        key: (found[key][1].minimum, found[key][1].maximum)
        for key in (
            "web.port",
            "pipeline.tunnels.max_parallel",
            "thresholds.min_free_space_disk_gb",
            "web.session_idle_days",
            "ranking.bonuses.freeleech",
            "paths.staging_dir",
        )
    }
    assert bounds == {
        "web.port": (1, 65535),
        "pipeline.tunnels.max_parallel": (1, None),
        "thresholds.min_free_space_disk_gb": (0, None),
        # A strict bound on a whole number is the next whole number.
        "web.session_idle_days": (1, None),
        # No bound declared, none served: a negative weight is a penalty.
        "ranking.bonuses.freeleech": (None, None),
        "paths.staging_dir": (None, None),
    }


def test_a_decimal_carries_its_strict_bound_and_a_whole_number_says_it_is_one(
    config_dir: Path, actor_with: Callable[..., Actor]
) -> None:
    """A strict bound on a decimal and whole-ness are served, so each is refused where typed as the save refuses it.

    Preprod reading of 2026-12-26: a size ceiling of -5 or 0, a target ratio of -1 and a port 80.5 were each filed as
    a pending edit; the catalogue served no strict bound, no bound at all for a ratio, and never said a port is whole.
    """
    (config_dir / "tracker.json5").write_text(_TRACKER_ECONOMY, encoding="utf-8")

    found = _settings(_topics(config_dir, actor_with(Right.CONFIGURATION_VIEW)))

    ceiling = found["acquire.max_release_size_gb"][1]
    assert (ceiling.minimum, ceiling.exclusive_minimum, ceiling.whole) == (None, 0, False)
    economy = "tracker.providers.v3x.club.economy"
    assert {key: found[f"{economy}.{key}"][1].minimum for key in ("target_ratio", "min_ratio", "alert_threshold")} == {
        "target_ratio": 0,
        "min_ratio": 0,
        "alert_threshold": 0,
    }
    assert found["web.port"][1].whole is True
    assert found["thresholds.min_free_space_disk_gb"][1].exclusive_minimum is None


def test_no_size_no_duration_and_no_count_is_served_without_its_floor(
    config_dir: Path, actor_with: Callable[..., Actor]
) -> None:
    """Rehearsal of 2026-12-27: the largest film took -3, shown « -3,0 Go » and offered to be saved.

    A priority and a score may be of any sign, or hold no bound of their own: they are not in this list.
    """
    (config_dir / "tracker.json5").write_text(_TRACKER_ECONOMY, encoding="utf-8")

    found = _settings(_topics(config_dir, actor_with(Right.CONFIGURATION_VIEW)))

    floors = {
        key: (found[key][1].minimum, found[key][1].exclusive_minimum)
        for key in (
            "library.video.max_size_movie_gb",
            "library.video.max_size_episode_gb",
            "acquire.cadence.cutoff_days",
            "web.stream_maxlen",
            "tracker.max_total_results",
            "tracker.max_per_tracker",
            "tracker.timeout_per_tracker",
            "ranking.min_seeders",
        )
    }
    assert floors == {
        "library.video.max_size_movie_gb": (None, 0),
        "library.video.max_size_episode_gb": (None, 0),
        "acquire.cadence.cutoff_days": (1, None),
        "web.stream_maxlen": (1, None),
        "tracker.max_total_results": (0, None),
        "tracker.max_per_tracker": (0, None),
        "tracker.timeout_per_tracker": (1, None),
        "ranking.min_seeders": (0, None),
    }


def test_v0_s_session_lifetime_is_no_setting(config_dir: Path, actor_with: Callable[..., Actor]) -> None:
    """``web.session_ttl_hours`` is read by nothing on v1: served, it took 0 and -3 and changed no session."""
    found = _settings(_topics(config_dir, actor_with(Right.CONFIGURATION_VIEW)))

    assert "web.session_ttl_hours" not in found
    assert "web.session_idle_days" in found


def test_a_path_says_it_is_required_and_absolute(config_dir: Path, actor_with: Callable[..., Actor]) -> None:
    """The transit folder cannot be emptied nor typed relative: the catalogue says both, to refuse them where typed."""
    found = _settings(_topics(config_dir, actor_with(Right.CONFIGURATION_VIEW)))

    said = {
        key: (found[key][1].required, found[key][1].absolute)
        for key in ("paths.staging_dir", "paths.torrent_complete_dir", "paths.data_dir")
    }
    assert said == {
        "paths.staging_dir": (True, True),
        "paths.torrent_complete_dir": (True, True),
        # Its default changes nothing: emptied, it is saved as null, which its field refuses.
        "paths.data_dir": (True, True),
    }


def test_a_typed_setting_is_required_when_the_save_would_refuse_it_empty(
    config_dir: Path, actor_with: Callable[..., Actor]
) -> None:
    """Whatever its default: the retries emptied were taken by the panel, then refused by the save (dev, 2026-12-26)."""
    found = _settings(_topics(config_dir, actor_with(Right.CONFIGURATION_VIEW)))

    assert found["trailers.ytdlp.retries"][1].required is True
    assert found["web.host"][1].required is True
    # An optional field takes null: emptied, it has no value.
    assert found["acquire.max_release_size_gb"][1].required is False
    # A switch and a list are never emptied that way.
    assert found["trailers.enabled"][1].required is False
    assert found["acquire.accepted_audio"][1].required is False


def test_the_freeleech_only_list_names_the_trackers_it_can_hold(
    config_dir: Path, actor_with: Callable[..., Actor]
) -> None:
    """The list takes a configured tracker's name and no other: the names are served, to refuse another where typed."""
    (config_dir / "tracker.json5").write_text(_TRACKER_ECONOMY, encoding="utf-8")

    found = _settings(_topics(config_dir, actor_with(Right.CONFIGURATION_VIEW)))

    assert found["acquire.freeleech_only_trackers"][1].choices == ("v3x.club",)
    # A list that takes any value names none.
    assert found["acquire.accepted_audio"][1].choices is None


def test_a_category_a_codec_and_a_resolution_name_the_words_they_take(
    config_dir: Path, actor_with: Callable[..., Actor]
) -> None:
    """« nimporte » was taken for a category and « zzz » for a codec: the words are served, to choose among them."""
    (config_dir / "categories.json5").write_text(
        '{ custom_categories: ["concerts"], genre_mapping: { tmdb_movies: { "16": "movies_animation" } } }',
        encoding="utf-8",
    )

    found = _settings(_topics(config_dir, actor_with(Right.CONFIGURATION_VIEW)))

    genre = found["genre_mapping.tmdb_movies.16"][1].choices
    assert genre is not None
    assert set(genre) == {*BUILTIN_CATEGORY_IDS, "concerts"}
    assert found["genre_mapping.default_movies_category"][1].choices == genre
    assert found["anime_rule.maps_to"][1].choices == genre
    assert found["anime_rule.applies_to"][1].choices == ("movie", "tv", "both")
    for key in ("preferred_codec", "fallback_codecs", "rejected_codecs"):
        assert found[f"library.video.{key}"][1].choices == VIDEO_CODECS
    assert found["library.video.preferred_resolution"][1].choices == RESOLUTIONS


def test_a_rate_is_served_with_its_floor(config_dir: Path, actor_with: Callable[..., Actor]) -> None:
    """-1 octets per second was taken where it is typed: the model refused it in a validator, which serves no bound."""
    found = _settings(_topics(config_dir, actor_with(Right.CONFIGURATION_VIEW)))

    rates = {key: setting.minimum for key, (_topic, setting) in found.items() if ".bandwidth." in key}

    assert len(rates) == 4
    assert set(rates.values()) == {1}


def test_a_schedule_says_what_applies_when_it_is_emptied(config_dir: Path, actor_with: Callable[..., Actor]) -> None:
    """An emptied schedule read « not set »: the job follows its catalogue's cadence, which the setting carries."""
    (config_dir / "schedules.json5").write_text(
        '{ schedules: { jobs: { "health-check": { cron: "5 4 * * *" } } } }', encoding="utf-8"
    )

    found = _settings(_topics(config_dir, actor_with(Right.CONFIGURATION_VIEW)))

    setting = found["schedules.jobs.health-check.cron"][1]
    assert setting.raw == "5 4 * * *"
    assert setting.fallback == JOBS[JobId.HEALTH_CHECK].default(Environment.DEV).cron
    assert found["schedules.enabled"][1].fallback is None


def test_a_number_that_may_be_emptied_says_its_default(config_dir: Path, actor_with: Callable[..., Actor]) -> None:
    """An alert threshold emptied is switched off, not put back: the number that puts it back is served beside it."""
    (config_dir / "tracker.json5").write_text(
        "{ tracker: { providers: { c411: { enabled: true, economy: "
        "{ target_ratio: 2, min_seed_time: '72h', alert_threshold: null } } } } }",
        encoding="utf-8",
    )

    found = _settings(_topics(config_dir, actor_with(Right.CONFIGURATION_VIEW)))

    economy = "tracker.providers.c411.economy."
    threshold = found[f"{economy}alert_threshold"][1]
    assert (threshold.raw, threshold.written, threshold.default_number) == (None, True, DEFAULT_ALERT_THRESHOLD)
    assert found[f"{economy}account_min_ratio"][1].default_number is None
    assert found[f"{economy}min_ratio"][1].default_number is None


_TRACKER_NO_ECONOMY = """{
  tracker: {
    providers: {
      "v3x.club": { enabled: true },
    },
  },
}
"""


def test_a_tracker_without_its_economy_block_is_offered_the_block_s_required_keys(
    config_dir: Path, actor_with: Callable[..., Actor]
) -> None:
    """Row 887: no ``economy`` block showed no economy setting at all, so the settings screen could never give one.

    The two keys the block cannot exist without are listed, with no value; the others are not: their
    defaults apply to nothing while the block is absent.
    """
    (config_dir / "tracker.json5").write_text(_TRACKER_NO_ECONOMY, encoding="utf-8")
    found = _settings(_topics(config_dir, actor_with(Right.CONFIGURATION_VIEW)))

    economy = "tracker.providers.v3x.club.economy"
    listed = sorted(key for key in found if key.startswith(economy))
    assert listed == [f"{economy}.min_seed_time", f"{economy}.target_ratio"]
    for key in listed:
        setting = found[key][1]
        assert (setting.raw, setting.written, setting.required) == (None, False, True)
    assert found[f"{economy}.min_seed_time"][1].type is SettingType.DURATION
