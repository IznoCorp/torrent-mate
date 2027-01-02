"""The save of a configuration file: the seven steps of DESIGN § 2.7, in their order."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import nullcontext
from pathlib import Path
from typing import Any

import json5
import pytest
import requests

from personalscraper.acquire._filters import apply_hard_filters
from personalscraper.acquire.cost_limits import CostLimits, cost_limits_of
from personalscraper.acquire.desired import QualityProfile
from personalscraper.acquire.domain import CrossSeedPair, SeedObligation
from personalscraper.acquire.events import SeedObligationReleased, TorrentRemoved, TrackerReenabled
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.acquire.title_ids import AcquireTitleIds
from personalscraper.api.torrent._errors import TorrentUnreachableError
from personalscraper.api.tracker import build_tracker_client
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._errors import TrackerAuthError
from personalscraper.api.tracker._quality import parse_title_quality
from personalscraper.api.transport._policy import RetryPolicy
from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.rights import Right
from personalscraper.app.configuration import save as save_module
from personalscraper.app.configuration.events import ConfigurationChanged
from personalscraper.app.configuration.save import ConfigurationSave, SaveOutcome
from personalscraper.app.errors import AppForbidden, AppNotFound, AppUnavailable, AppValidationError, RefusalCode
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.service import RunService
from personalscraper.app.trackers.cross_seed import CrossSeedService
from personalscraper.app.trackers.health import TrackerHealth
from personalscraper.app.trackers.pairs import PairsRead
from personalscraper.conf.config_git import commit_config_dir, ensure_config_repo
from personalscraper.conf.isolation import ENVIRONMENT_MARKER, IsolationKind
from personalscraper.conf.json5_edit import Json5EditRefused
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import TrackerConfig, TrackerEconomyConfig, TrackerProviderConfig
from personalscraper.conf.models.config import Config
from personalscraper.core.event_bus import Event, EventBus
from personalscraper.core.units import ByteSize
from tests.unit.app.trackers.read_fixtures import FakeClient, NoTunnels, entry

#: A value that must appear in no answer, no log and no file the save writes.
CANARY = "s3cr3t-canary-9f2c"


class _Probe:
    """A tracker client whose one call answers by the key it was built with."""

    def __init__(self, key: str) -> None:
        self.key = key

    def get_categories(self) -> dict[str, str]:
        if self.key != "good-key":
            raise TrackerAuthError(provider="c411", http_status=401, message="bad key")
        return {"Movies": "2000"}


class _SeedingClient(FakeClient):
    """The fake download client that also deletes, or does not answer."""

    def __init__(self) -> None:
        super().__init__([])
        self.deletes: list[tuple[str, bool]] = []
        self.refuses: set[str] = set()
        self.down = False

    def get_all_hashes(self) -> set[str]:
        if self.down:
            raise TorrentUnreachableError(provider="qbittorrent", http_status=0, message="down")
        return super().get_all_hashes()

    def delete(self, hash: str, *, delete_files: bool = False) -> None:
        if hash in self.refuses:
            raise TorrentUnreachableError(provider="qbittorrent", http_status=0, message="down")
        self.deletes.append((hash, delete_files))
        self.items = [item for item in self.items if item.hash != hash]


class Rig:
    """A save over a copy of the example directory, with its events and the clients it built."""

    def __init__(self, config_dir: Path, env_path: Path, store: ConcreteAcquireStore) -> None:
        """Wire the save.

        Args:
            config_dir: The configuration directory.
            env_path: The environment's env file.
            store: The acquire store holding the trackers' health.
        """
        self.config_dir = config_dir
        self.env_path = env_path
        self.store = store
        self.bus = EventBus()
        self.events: list[ConfigurationChanged] = []
        self.bus.subscribe(ConfigurationChanged, self.events.append)
        self.health = TrackerHealth(store.tracker_health, time.time, event_bus=self.bus, trackers=("c411",))
        self.built: list[tuple[str, bool, str | None]] = []
        self.restart_owed = True
        self.client = _SeedingClient()
        self.removals: list[Event] = []
        self.bus.subscribe(TorrentRemoved, self.removals.append)
        self.bus.subscribe(SeedObligationReleased, self.removals.append)
        acquire_db = AcquireConfig(db_path=env_path.parent / "acquire.db")
        # C411 and v3x declare their seeding rules: a met obligation of theirs is known to owe nothing more,
        # so a switch turned off may remove its cross-seed (one still owed, or unknown, is kept seeding).
        ruled = TrackerProviderConfig(enabled=True, economy=TrackerEconomyConfig(target_ratio=1.0, min_seed_time=60))
        cross_seed = CrossSeedService(
            config=Config.model_construct(tracker=TrackerConfig(providers={"c411": ruled, "v3x": ruled})),
            session=lambda: nullcontext(self.client),
            open_store=lambda: build_acquire_store(acquire_db),
            event_bus=self.bus,
            title_ids=AcquireTitleIds,
            # What the hand search takes, which a save never asks.
            pairs=PairsRead(NoTunnels(), list),
            switches=Config.model_construct,
            runs=RunService(store=AppStore(env_path.parent / "app.db"), data_dir=env_path.parent),
        )
        self.save = ConfigurationSave(
            config_dir,
            env_path=env_path,
            health=self.health,
            event_bus=self.bus,
            restart_owed=lambda: self.restart_owed,
            cross_seeds=cross_seed,
            build_client=self._build_client,
        )

    def _build_client(
        self, name: str, tracker_config: Any, *, event_bus: EventBus, env: Mapping[str, str], retry: RetryPolicy
    ) -> object:
        key = env.get(f"{name.upper()}_API_KEY")
        self.built.append((name, tracker_config.providers[name].enabled, key))
        return _Probe(key or "")

    def digest(self, name: str) -> str:
        """Digest a file as a reader of it would.

        Args:
            name: The file's name.

        Returns:
            Its SHA-256; empty when there is none.
        """
        path = self.config_dir / f"{name}.json5"
        return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else ""

    def values(self, name: str) -> dict[str, Any]:
        """Parse a file of the directory.

        Args:
            name: The file's name.

        Returns:
            What it holds.
        """
        return dict(json5.loads((self.config_dir / f"{name}.json5").read_text(encoding="utf-8")))

    def snapshot(self) -> dict[str, bytes]:
        """Read every configuration file and backup of the directory.

        Returns:
            Their bytes by path, the lock and the git directory left out.
        """
        return {
            str(path.relative_to(self.config_dir)): path.read_bytes()
            for path in self.config_dir.rglob("*")
            if path.is_file() and ".git" not in path.parts and path.name != ".save.lock"
        }


@pytest.fixture
def env_path(tmp_path: Path) -> Path:
    """Give an env file holding a refused tracker key.

    Args:
        tmp_path: Pytest temp directory.

    Returns:
        Its path.
    """
    path = tmp_path / "env-file"
    path.write_text("C411_API_KEY=wrong-key\n", encoding="utf-8")
    return path


@pytest.fixture
def rig(tmp_path: Path, config_dir: Path, env_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Rig]:
    """Give the save over a copy of the example directory.

    Args:
        tmp_path: Pytest temp directory.
        config_dir: The configuration directory.
        env_path: The env file.
        monkeypatch: Pytest monkeypatch.

    Yields:
        The rig.
    """
    for variable in ("GIT_AUTHOR_NAME", "GIT_COMMITTER_NAME"):
        monkeypatch.setenv(variable, "Test")
    for variable in ("GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL"):
        monkeypatch.setenv(variable, "test@example.invalid")
    store = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield Rig(config_dir, env_path, store)
    finally:
        store.close()


@pytest.fixture
def writer(actor_with: Callable[..., Actor]) -> Actor:
    """Give an actor who may write the configuration.

    Args:
        actor_with: The actor builder.

    Returns:
        The actor.
    """
    return actor_with(Right.CONFIGURATION_WRITE)


def _git(config_dir: Path, *args: str) -> str:
    """Run git in a configuration directory.

    Args:
        config_dir: The directory.
        *args: The git arguments.

    Returns:
        Its standard output, stripped.
    """
    run = subprocess.run(["git", "-C", str(config_dir), *args], capture_output=True, text=True, check=True)
    return run.stdout.rstrip("\n")


def test_a_save_writes_backs_up_commits_and_says_so(rig: Rig, writer: Actor) -> None:
    """The file is written 600, its old bytes kept, the change committed alone and said.

    RE-AIMED OUT LOUD (row 541 E2, the orchestrator's agreement 2026-12-22): this test asserted the
    commit's subject to be the account id, the opaque message E2 reports as the defect. The subject
    now says what changed, the account id lies in the body, and the commit holds the saved file only.
    """
    assert ensure_config_repo(rig.config_dir) and commit_config_dir(rig.config_dir, "baseline")
    # Other people's edits and a stray backup, uncommitted: a save is not theirs to commit.
    with (rig.config_dir / "tracker.json5").open("a", encoding="utf-8") as other:
        other.write("// someone else's edit\n")
    (rig.config_dir / "pipeline.json5.bak-1").write_text("{}\n", encoding="utf-8")
    before = (rig.config_dir / "thresholds.json5").read_bytes()

    outcome = rig.save.update(writer, "thresholds", {"thresholds.min_free_space_disk_gb": 42}, rig.digest("thresholds"))

    assert outcome == SaveOutcome(conflict=False, restart_required=True)
    assert rig.values("thresholds")["thresholds"]["min_free_space_disk_gb"] == 42
    assert (rig.config_dir / "thresholds.json5").stat().st_mode & 0o777 == 0o600
    (backup,) = (rig.config_dir / ".backups").glob("thresholds.json5.*.json5")
    assert backup.read_bytes() == before
    # RE-AIMED OUT LOUD (row 541 E2): written literally, never recomputed by the code under test.
    assert _git(rig.config_dir, "log", "-1", "--format=%s") == (
        "config_edit: thresholds.json5 thresholds.min_free_space_disk_gb (web-UI)"
    )
    assert _git(rig.config_dir, "log", "-1", "--format=%b") == f"Account: {writer.account_id}"
    assert _git(rig.config_dir, "show", "--name-only", "--format=", "HEAD").splitlines() == ["thresholds.json5"]
    assert sorted(_git(rig.config_dir, "status", "--porcelain").splitlines()) == [
        " M tracker.json5",
        "?? pipeline.json5.bak-1",
    ]
    assert [event.file for event in rig.events] == ["thresholds"]


def test_a_save_changes_the_value_and_nothing_else(rig: Rig, writer: Actor) -> None:
    """The explanations and the rest of the file stay byte for byte."""
    path = rig.config_dir / "tracker.json5"
    before = path.read_bytes()

    rig.save.update(writer, "tracker", {"tracker.providers.c411.accepts_uploads": True}, rig.digest("tracker"))

    assert path.read_bytes() == before.replace(b"accepts_uploads: false", b"accepts_uploads: true", 1)


def test_a_decimal_value_saved_whole_keeps_its_decimal(rig: Rig, writer: Actor) -> None:
    """The interface sends ``4.0`` as ``4``: a value the file writes with a decimal is written so again."""
    path = rig.config_dir / "encoding.json5"
    before = path.read_bytes()
    assert b"max_size_movie_gb: 4.0" in before

    rig.save.update(writer, "encoding", {"library.video.max_size_movie_gb": 6}, rig.digest("encoding"))

    assert path.read_bytes() == before.replace(b"max_size_movie_gb: 4.0", b"max_size_movie_gb: 6.0", 1)


def test_declaring_a_new_overlay_keeps_the_master_s_comments(rig: Rig, writer: Actor) -> None:
    """The master gains one entry at the end of its list."""
    master = rig.config_dir / "config.json5"
    shipped = master.read_bytes()
    master.write_bytes(shipped.replace(b'    "schedules.json5",\n', b""))
    (rig.config_dir / "schedules.json5").unlink()

    rig.save.update(writer, "schedules", {"schedules.enabled": True}, "")

    assert master.read_bytes() == shipped


def test_a_file_the_editor_cannot_place_is_rewritten_and_logged(
    rig: Rig, writer: Actor, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The save still lands, as before, and the log says the comments were not kept."""

    def refuse(text: str, values: Mapping[str, Any]) -> Any:
        raise Json5EditRefused("mismatch")

    monkeypatch.setattr(save_module, "edit_json5", refuse)

    rig.save.update(writer, "thresholds", {"thresholds.min_free_space_disk_gb": 42}, rig.digest("thresholds"))

    assert rig.values("thresholds")["thresholds"]["min_free_space_disk_gb"] == 42
    assert (rig.config_dir / "thresholds.json5").read_text(encoding="utf-8").startswith("// Written by TorrentMate")
    assert "configuration_comments_not_kept" in caplog.text


def test_the_default_profile_s_audio_saved_is_what_the_search_filters_on(rig: Rig, writer: Actor) -> None:
    """The quality screen's default profile saves ``acquire.accepted_audio``; the hard filter keeps by that list.

    The key the screen writes is the one ``build_acquire_services`` hands the orchestrator
    (``accepted_audio=frozenset(config.acquire.accepted_audio)``): a release with French subtitles only is
    refused under the example's list and kept under the saved one.
    """
    title = "Quiet.Harbour.2021.VOSTFR.1080p.WEB-NOGRP"
    subtitled = TrackerResult(
        provider="c411",
        tracker_id="quiet",
        title=title,
        size=ByteSize(8_000_000_000),
        seeders=20,
        leechers=0,
        resolution="1080p",
        language=parse_title_quality(title)["language"],
    )

    def kept() -> list[TrackerResult]:
        accepted = frozenset(AcquireConfig.model_validate(rig.values("acquire")["acquire"]).accepted_audio)
        return apply_hard_filters([subtitled], QualityProfile(), None, original_language="en", accepted_audio=accepted)

    assert kept() == []

    rig.save.update(writer, "acquire", {"acquire.accepted_audio": ["VF", "VOSTFR"]}, rig.digest("acquire"))

    assert kept() == [subtitled]


def test_a_rewrite_the_loader_would_refuse_is_written_as_plain_json(rig: Rig, writer: Actor) -> None:
    """NUL then a digit is dumped by JSON5 as an escape it refuses: the file written still loads."""
    value = "\x001"

    rig.save.update(writer, "categories", {"categories.movies.folder_name": value}, rig.digest("categories"))

    assert rig.values("categories")["categories"]["movies"]["folder_name"] == value


def test_a_save_keeps_a_crlf_file_s_line_ends(rig: Rig, writer: Actor) -> None:
    """The value changes; every line still ends as it did."""
    path = rig.config_dir / "tracker.json5"
    before = path.read_bytes().replace(b"\n", b"\r\n")
    path.write_bytes(before)

    rig.save.update(writer, "tracker", {"tracker.providers.c411.accepts_uploads": True}, rig.digest("tracker"))

    assert path.read_bytes() == before.replace(b"accepts_uploads: false", b"accepts_uploads: true", 1)


def test_a_list_written_whole_logs_the_comments_it_drops(
    rig: Rig, writer: Actor, caplog: pytest.LogCaptureFixture
) -> None:
    """A reordered list loses the comments between its items, and the log says so."""
    criteria = rig.values("ranking")["ranking"]["criteria"]

    rig.save.update(writer, "ranking", {"ranking.criteria": criteria[::-1]}, rig.digest("ranking"))

    assert "configuration_comments_dropped" in caplog.text


def test_an_old_digest_is_a_conflict_that_writes_nothing(rig: Rig, writer: Actor) -> None:
    """The file moved since it was read: ``conflict``, the bytes unchanged, no backup."""
    before = rig.snapshot()

    outcome = rig.save.update(writer, "thresholds", {"thresholds.min_free_space_disk_gb": 42}, "0" * 64)

    assert outcome.conflict is True
    assert rig.snapshot() == before
    assert rig.events == []


def test_two_saves_at_once_write_one_and_refuse_one(rig: Rig, writer: Actor, monkeypatch: pytest.MonkeyPatch) -> None:
    """The digest is compared and the file written under one lock: the second save meets the first's bytes."""
    validate = save_module.validate_candidate

    def slow(*args: Any, **kwargs: Any) -> Any:
        time.sleep(0.2)
        return validate(*args, **kwargs)

    monkeypatch.setattr(save_module, "validate_candidate", slow)
    digest = rig.digest("thresholds")
    outcomes: list[SaveOutcome] = []
    threads = [
        threading.Thread(
            target=lambda value=value: outcomes.append(
                rig.save.update(writer, "thresholds", {"thresholds.min_free_space_disk_gb": value}, digest)
            )
        )
        for value in (41, 43)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sorted(outcome.conflict for outcome in outcomes) == [False, True]


def test_an_invalid_value_is_refused_with_its_key(rig: Rig, writer: Actor) -> None:
    """422 ``configuration.invalid`` with each key and its code; nothing written, no value echoed."""
    before = rig.snapshot()

    with pytest.raises(AppValidationError) as refused:
        rig.save.update(writer, "thresholds", {"thresholds.min_free_space_disk_gb": CANARY}, rig.digest("thresholds"))

    assert refused.value.code is RefusalCode.CONFIGURATION_INVALID
    assert refused.value.params == {"keys": ["thresholds.min_free_space_disk_gb"], "codes": ["float_parsing"]}
    assert CANARY not in refused.value.detail
    assert rig.snapshot() == before


@pytest.mark.parametrize(
    ("name", "edits", "code", "limits"),
    [
        ("thresholds", {"thresholds.min_free_space_disk_gb": -1}, "greater_than_equal", ["0"]),
        ("scraper", {"process_clean.verify_seed_pure": True}, "reserved", None),
        ("schedules", {"schedules.jobs.search.cron": "never"}, "schedule_unread", None),
        ("web", {"web.plex_forward_url": "a-bare-host"}, "web_address", None),
        ("acquire", {"acquire.cadence.cutoff_days": 1}, "cutoff_before_last_tier", None),
    ],
)
def test_a_value_a_rule_refuses_says_which_rule_and_its_bound(
    rig: Rig, writer: Actor, name: str, edits: dict[str, Any], code: str, limits: list[str] | None
) -> None:
    """A rule of the models was answered ``value_error``, whatever it was: the screen could not say why."""
    before = rig.snapshot()

    with pytest.raises(AppValidationError) as refused:
        rig.save.update(writer, name, edits, rig.digest(name))

    assert refused.value.params["codes"] == [code]
    assert refused.value.params.get("limits") == limits
    assert rig.snapshot() == before


@pytest.mark.parametrize("folder", ["../x", "a/b", "/abs/olute", ".", "..", "", "   ", "a\\b"])
def test_a_category_folder_that_is_no_single_folder_is_refused(rig: Rig, writer: Actor, folder: str) -> None:
    """Filing joins it under a disk: anything but one folder's name files elsewhere, or nowhere."""
    before = rig.snapshot()

    with pytest.raises(AppValidationError) as refused:
        rig.save.update(writer, "categories", {"categories.movies.folder_name": folder}, rig.digest("categories"))

    assert refused.value.params["keys"] == ["categories.movies.folder_name"]
    assert refused.value.params["codes"] == ["folder_name_invalid"]
    assert rig.snapshot() == before


@pytest.mark.parametrize("folder", ["tv shows", "TV Shows", "audiobooks", "Séries", "Se\u0301ries"])
def test_a_category_folder_another_category_uses_is_refused(rig: Rig, writer: Actor, folder: str) -> None:
    """Compared as the disks compare: whatever the case or the accents' Unicode form."""
    rig.save.update(writer, "categories", {"categories.anime.folder_name": "séries"}, rig.digest("categories"))
    before = rig.snapshot()

    with pytest.raises(AppValidationError) as refused:
        rig.save.update(writer, "categories", {"categories.movies.folder_name": folder}, rig.digest("categories"))

    assert refused.value.params["keys"] == ["categories.movies.folder_name"]
    assert refused.value.params["codes"] == ["folder_name_taken"]
    assert rig.snapshot() == before


@pytest.mark.parametrize(("category", "other"), [("anime", "tv shows"), ("movies_animation", "Movies")])
def test_categories_of_one_kind_may_share_a_folder(rig: Rig, writer: Actor, category: str, other: str) -> None:
    """Shows with shows, films with films: the folder holds what is filed one way."""
    key = f"categories.{category}.folder_name"

    rig.save.update(writer, "categories", {key: other}, rig.digest("categories"))

    assert rig.values("categories")["categories"][category]["folder_name"] == other


@pytest.mark.parametrize("folder", [" films", "films ", "films\t", " movies animation "])
def test_a_folder_name_with_blanks_around_it_is_refused(rig: Rig, writer: Actor, folder: str) -> None:
    """The disks keep them, and nobody sees them: two folders that read the same."""
    before = rig.snapshot()

    with pytest.raises(AppValidationError) as refused:
        rig.save.update(writer, "categories", {"categories.movies.folder_name": folder}, rig.digest("categories"))

    assert refused.value.params["codes"] == ["folder_name_invalid"]
    assert rig.snapshot() == before


@pytest.mark.parametrize("value", [1e9, 1e20])
@pytest.mark.parametrize("key", ["thresholds.min_free_space_staging_gb", "thresholds.min_free_space_disk_gb"])
def test_an_absurd_minimum_of_free_space_is_refused(rig: Rig, writer: Actor, key: str, value: float) -> None:
    """No disk has it: nothing would ever be taken in."""
    before = rig.snapshot()

    with pytest.raises(AppValidationError) as refused:
        rig.save.update(writer, "thresholds", {key: value}, rig.digest("thresholds"))

    assert refused.value.params == {"keys": [key], "codes": ["less_than_equal"], "limits": ["10000"]}
    assert rig.snapshot() == before


def test_an_absurd_free_space_floor_is_refused(rig: Rig, writer: Actor) -> None:
    """The floor kept on a disk takes the same bound."""
    before = rig.snapshot()
    key = "rwk.free_space_floor_gb"

    with pytest.raises(AppValidationError) as refused:
        rig.save.update(writer, "watch_seed", {key: 1e20}, rig.digest("watch_seed"))

    assert refused.value.params == {"keys": [key], "codes": ["less_than_equal"], "limits": ["10000"]}
    assert rig.snapshot() == before


def test_two_categories_already_sharing_a_folder_keep_saving(rig: Rig, writer: Actor) -> None:
    """A share written by hand is meant: only a save that makes one is refused."""
    path = rig.config_dir / "categories.json5"
    path.write_text(path.read_text().replace('folder_name: "anime"', 'folder_name: "tv shows"'), encoding="utf-8")

    rig.save.update(writer, "categories", {"categories.movies.folder_name": "films"}, rig.digest("categories"))

    assert rig.values("categories")["categories"]["movies"]["folder_name"] == "films"


def test_a_staging_folder_that_is_not_there_is_refused(rig: Rig, writer: Actor, tmp_path: Path) -> None:
    """The pipeline would stage into a folder nobody made."""
    before = rig.snapshot()

    with pytest.raises(AppValidationError) as refused:
        rig.save.update(writer, "paths", {"paths.staging_dir": str(tmp_path / "no-such")}, rig.digest("paths"))

    assert refused.value.params == {"keys": ["paths.staging_dir"], "codes": ["folder_missing"]}
    assert rig.snapshot() == before


@pytest.mark.parametrize("key", ["acquire.max_film_size_gb", "acquire.max_season_size_gb"])
def test_an_absurd_maximum_size_is_refused(rig: Rig, writer: Actor, key: str) -> None:
    """A ceiling of an exabyte forbids nothing while the settings read as if it did."""
    before = rig.snapshot()

    with pytest.raises(AppValidationError) as refused:
        rig.save.update(writer, "acquire", {key: 1e9}, rig.digest("acquire"))

    assert refused.value.params == {"keys": [key], "codes": ["less_than_equal"], "limits": ["10000"]}
    assert rig.snapshot() == before


def test_every_rule_of_the_models_is_worded_in_both_languages() -> None:
    """A code with no words of its own is said « a value is not accepted », which tells the operator nothing."""
    root = Path(__file__).resolve().parents[4]
    codes = {
        code
        for model in (root / "personalscraper" / "conf" / "models").glob("*.py")
        for code in re.findall(r'refused_value\(\s*"([a-z_]+)"', model.read_text(encoding="utf-8"))
    }
    assert len(codes) > 20
    codes |= set(IsolationKind)
    for language in ("fr", "en"):
        catalogue = json.loads((root / f"webui/design/src/i18n/{language}.json").read_text(encoding="utf-8"))
        assert codes <= catalogue["settings"]["invalidReasons"].keys(), language


@pytest.mark.parametrize("field", ["path_regex", "title_regex"])
def test_a_category_rule_pattern_that_does_not_compile_is_refused(rig: Rig, writer: Actor, field: str) -> None:
    """A rule whose regex cannot compile is refused at the save, typed, instead of raising at classification."""
    before = rig.snapshot()
    rules = [{field: "([unclosed", "category": "movies"}]

    with pytest.raises(AppValidationError) as refused:
        rig.save.update(writer, "categories", {"category_rules": rules}, rig.digest("categories"))

    assert refused.value.code is RefusalCode.CONFIGURATION_INVALID
    assert refused.value.params == {"keys": [f"category_rules.0.{field}"], "codes": ["invalid_pattern"]}
    assert "unclosed" not in refused.value.detail
    assert rig.snapshot() == before


@pytest.mark.parametrize(
    ("name", "key", "code"),
    [
        ("thresholds", "thresholds.no_such_key", "extra_forbidden"),
        ("thresholds", "paths.data_dir", "unknown_key"),
        ("thresholds", "overlays", "unknown_key"),
        ("thresholds", "", "unknown_key"),
        ("thresholds", "thresholds.min_free_space_disk_gb.deeper", "unknown_key"),
    ],
)
def test_a_key_the_file_does_not_hold_is_refused(rig: Rig, writer: Actor, name: str, key: str, code: str) -> None:
    """A key of another file, of the master, or of no model is not written."""
    before = rig.snapshot()

    with pytest.raises(AppValidationError) as refused:
        rig.save.update(writer, name, {key: 1}, rig.digest(name))

    assert refused.value.params == {"keys": [key], "codes": [code]}
    assert rig.snapshot() == before


def test_a_text_no_file_can_hold_is_refused(rig: Rig, writer: Actor) -> None:
    """A lone surrogate is valid JSON and cannot be written: refused before any backup."""
    before = rig.snapshot()

    with pytest.raises(AppValidationError) as refused:
        rig.save.update(writer, "web", {"web.username": "a\ud800"}, rig.digest("web"))

    assert refused.value.params == {"keys": ["web.username"], "codes": ["unreadable"]}
    assert rig.snapshot() == before


def test_a_key_local_json5_overrides_is_refused(rig: Rig, writer: Actor) -> None:
    """Writing the key's own file would change nothing that applies."""
    (rig.config_dir / "local.json5").write_text("{ thresholds: { min_free_space_disk_gb: 7 } }", encoding="utf-8")

    with pytest.raises(AppValidationError) as refused:
        rig.save.update(writer, "thresholds", {"thresholds.min_free_space_disk_gb": 42}, rig.digest("thresholds"))

    assert refused.value.params == {"keys": ["thresholds.min_free_space_disk_gb"], "codes": ["overridden_locally"]}


@pytest.mark.parametrize("name", ["../config/paths", "config", "local", "nothing", "paths.json5.bak"])
def test_a_name_that_is_no_overlay_of_this_environment_is_unknown(rig: Rig, writer: Actor, name: str) -> None:
    """No path comes from the request, and the master and ``local.json5`` are no overlays."""
    before = rig.snapshot()

    with pytest.raises(AppNotFound) as refused:
        rig.save.update(writer, name, {"paths.data_dir": "./elsewhere"}, "")

    assert refused.value.code is RefusalCode.CONFIGURATION_FILE_UNKNOWN
    assert rig.snapshot() == before


def test_an_absolute_name_is_unknown(rig: Rig, writer: Actor) -> None:
    """An absolute name reaches no file, not even the directory's own."""
    with pytest.raises(AppNotFound):
        rig.save.update(writer, str(rig.config_dir / "paths"), {"paths.data_dir": "./x"}, rig.digest("paths"))


def test_a_link_out_of_the_directory_is_unknown(rig: Rig, writer: Actor, tmp_path: Path) -> None:
    """No write crosses environments: the resolved file must lie inside the directory."""
    outside = tmp_path / "other-environment-thresholds.json5"
    outside.write_bytes((rig.config_dir / "thresholds.json5").read_bytes())
    (rig.config_dir / "thresholds.json5").unlink()
    (rig.config_dir / "thresholds.json5").symlink_to(outside)
    before = outside.read_bytes()

    with pytest.raises(AppNotFound) as refused:
        rig.save.update(writer, "thresholds", {"thresholds.min_free_space_disk_gb": 42}, rig.digest("thresholds"))

    assert refused.value.code is RefusalCode.CONFIGURATION_FILE_UNKNOWN
    assert outside.read_bytes() == before


def _as_staging(rig: Rig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the directory a preprod's: a data directory it marked, a stream key of its own, no torrent client on.

    Args:
        rig: The configuration.
        tmp_path: The test's directory.
        monkeypatch: Pytest's monkeypatch fixture.
    """
    own = tmp_path / "preprod-data"
    own.mkdir()
    (own / ENVIRONMENT_MARKER).write_text("staging\n", encoding="utf-8")
    paths = rig.values("paths")
    paths["paths"]["data_dir"] = str(own)
    (rig.config_dir / "paths.json5").write_text(json.dumps(paths), encoding="utf-8")
    web = rig.values("web")
    web["web"]["stream_key"] = "preprod:events"
    (rig.config_dir / "web.json5").write_text(json.dumps(web), encoding="utf-8")
    torrent = rig.values("torrent")
    for client in torrent["torrent"]["clients"].values():
        client["enabled"] = False
    (rig.config_dir / "torrent.json5").write_text(json.dumps(torrent), encoding="utf-8")
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "staging")


def test_a_preprod_configuration_pointed_at_prod_s_data_is_refused(
    rig: Rig, writer: Actor, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The isolation rule judges the candidate: preprod's data directory cannot become an unmarked one."""
    _as_staging(rig, tmp_path, monkeypatch)
    before = rig.snapshot()

    with pytest.raises(AppValidationError) as refused:
        rig.save.update(writer, "paths", {"paths.data_dir": str(tmp_path / "prod-data")}, rig.digest("paths"))

    assert refused.value.code is RefusalCode.CONFIGURATION_INVALID
    assert refused.value.params["codes"] == ["isolation_unmarked"]
    assert refused.value.params["keys"] == ["paths.data_dir"]
    assert rig.snapshot() == before


def test_a_client_with_no_scope_of_its_own_is_named_when_it_is_switched_on(
    rig: Rig, writer: Actor, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The refusal named no setting, and said « another environment » of a client that merely had no scope."""
    _as_staging(rig, tmp_path, monkeypatch)
    key = "torrent.clients.qbittorrent.enabled"

    with pytest.raises(AppValidationError) as refused:
        rig.save.update(writer, "torrent", {key: True}, rig.digest("torrent"))

    assert refused.value.params == {"keys": [key], "codes": ["isolation_no_scope"]}


def test_a_failing_tracker_is_not_switched_on_until_its_key_is_replaced(rig: Rig, writer: Actor) -> None:
    """The probe is made with the env file as it is now, from the candidate configuration."""
    edits = {"tracker.providers.c411.enabled": True}
    before = rig.snapshot()

    with pytest.raises(AppValidationError) as refused:
        rig.save.update(writer, "tracker", edits, rig.digest("tracker"))

    assert refused.value.code is RefusalCode.TRACKER_STILL_FAILING
    assert refused.value.params == {"tracker": "c411", "reason": "key_refused"}
    assert rig.snapshot() == before

    rig.env_path.write_text("C411_API_KEY=good-key\n", encoding="utf-8")
    outcome = rig.save.update(writer, "tracker", edits, rig.digest("tracker"))

    assert outcome.conflict is False
    assert rig.values("tracker")["tracker"]["providers"]["c411"]["enabled"] is True
    assert rig.built == [("c411", True, "wrong-key"), ("c411", True, "good-key")]


def test_a_tracker_already_on_is_not_probed_again(rig: Rig, writer: Actor) -> None:
    """Only a switch-on asks the engine."""
    rig.env_path.write_text("C411_API_KEY=good-key\n", encoding="utf-8")
    rig.save.update(writer, "tracker", {"tracker.providers.c411.enabled": True}, rig.digest("tracker"))
    rig.built.clear()

    rig.save.update(writer, "tracker", {"tracker.providers.c411.cross_seed": True}, rig.digest("tracker"))

    assert rig.built == []


def test_a_silent_tracker_switched_on_is_asked_once(rig: Rig, writer: Actor, monkeypatch: pytest.MonkeyPatch) -> None:
    """Three attempts of fifteen seconds held the save for a minute, longer than its page waits for an answer."""
    asked: list[str] = []

    def silent(_session: object, _method: str, url: str, **_kw: object) -> object:
        asked.append(url)
        raise requests.ReadTimeout("silent")

    monkeypatch.setattr(requests.Session, "request", silent)
    monkeypatch.setattr("tenacity.nap.time.sleep", lambda _seconds: None)
    rig.save._build_client = build_tracker_client

    with pytest.raises(AppValidationError) as refused:
        rig.save.update(writer, "tracker", {"tracker.providers.c411.enabled": True}, rig.digest("tracker"))

    assert refused.value.params == {"tracker": "c411", "reason": "no_answer"}
    assert len(asked) == 1


def _switched_off_by_failure(rig: Rig) -> None:
    """Leave c411 on in the file and off in ``tracker_health``, as a refused identifier does.

    Args:
        rig: The rig.
    """
    tracker = rig.values("tracker")
    tracker["tracker"]["providers"]["c411"]["enabled"] = True
    (rig.config_dir / "tracker.json5").write_text(json.dumps(tracker), encoding="utf-8")
    rig.store.tracker_health.disable("c411", "identifierRefused", "refused", int(time.time()))


@pytest.mark.parametrize(
    "edits",
    [
        {"tracker.providers.c411.enabled": True},
        {"tracker.providers.c411.enabled": True, "tracker.providers.c411.cross_seed": True},
        {"tracker.providers.c411": {"enabled": True, "cross_seed": True}},
    ],
)
def test_a_tracker_off_by_failure_is_not_switched_on_while_it_fails(
    rig: Rig, writer: Actor, edits: dict[str, Any]
) -> None:
    """The effective state decides: the file reads on, ``tracker_health`` holds it off, the probe is asked."""
    _switched_off_by_failure(rig)
    before = rig.snapshot()

    with pytest.raises(AppValidationError) as refused:
        rig.save.update(writer, "tracker", edits, rig.digest("tracker"))

    assert refused.value.code is RefusalCode.TRACKER_STILL_FAILING
    assert refused.value.params == {"tracker": "c411", "reason": "key_refused"}
    assert rig.health.disabled("c411") is True
    assert rig.snapshot() == before


def test_a_tracker_off_by_failure_is_lifted_with_nothing_to_write(rig: Rig, writer: Actor) -> None:
    """A new key, then the switch: the file already reads on, the passing probe lifts the switch-off."""
    _switched_off_by_failure(rig)
    rig.env_path.write_text("C411_API_KEY=good-key\n", encoding="utf-8")
    before = rig.snapshot()

    outcome = rig.save.update(writer, "tracker", {"tracker.providers.c411.enabled": True}, rig.digest("tracker"))

    assert outcome.conflict is False
    assert rig.health.disabled("c411") is False
    assert rig.built == [("c411", True, "good-key")]
    assert rig.snapshot() == before
    assert rig.events == []


def _two_off_by_failure(rig: Rig) -> list[str]:
    """Leave c411 and digitalcore on in the file and off in ``tracker_health``, and listen for a lift.

    Args:
        rig: The rig.

    Returns:
        The trackers served again, filled as ``TrackerReenabled`` is published.
    """
    served_again: list[str] = []
    rig.bus.subscribe(TrackerReenabled, lambda event: served_again.append(event.tracker))
    tracker = rig.values("tracker")
    for name in ("c411", "digitalcore"):
        tracker["tracker"]["providers"][name]["enabled"] = True
        rig.store.tracker_health.disable(name, "identifierRefused", "refused", int(time.time()))
    (rig.config_dir / "tracker.json5").write_text(json.dumps(tracker), encoding="utf-8")
    return served_again


_BOTH_ON = {"tracker.providers.c411.enabled": True, "tracker.providers.digitalcore.enabled": True}


def test_a_refused_save_lifts_no_tracker(rig: Rig, writer: Actor) -> None:
    """One tracker still failing refuses the whole save: the one that answered stays off too."""
    served_again = _two_off_by_failure(rig)
    rig.env_path.write_text("C411_API_KEY=good-key\nDIGITALCORE_API_KEY=wrong-key\n", encoding="utf-8")

    with pytest.raises(AppValidationError) as refused:
        rig.save.update(writer, "tracker", _BOTH_ON, rig.digest("tracker"))

    assert refused.value.params == {"tracker": "digitalcore", "reason": "key_refused"}
    assert (rig.health.disabled("c411"), rig.health.disabled("digitalcore")) == (True, True)
    assert served_again == []


def test_two_trackers_that_answer_are_both_lifted(rig: Rig, writer: Actor) -> None:
    """None refused: each switch-off is lifted."""
    served_again = _two_off_by_failure(rig)
    rig.env_path.write_text("C411_API_KEY=good-key\nDIGITALCORE_API_KEY=good-key\n", encoding="utf-8")

    rig.save.update(writer, "tracker", _BOTH_ON, rig.digest("tracker"))

    assert (rig.health.disabled("c411"), rig.health.disabled("digitalcore")) == (False, False)
    assert served_again == ["c411", "digitalcore"]


def test_a_save_whose_write_fails_lifts_no_tracker(rig: Rig, writer: Actor, monkeypatch: pytest.MonkeyPatch) -> None:
    """The switch-off is lifted once the switch is written, not before."""
    rig.store.tracker_health.disable("c411", "identifierRefused", "refused", int(time.time()))
    rig.env_path.write_text("C411_API_KEY=good-key\n", encoding="utf-8")

    def no_room(*args: Any, **kwargs: Any) -> None:
        raise OSError("no room")

    monkeypatch.setattr(save_module, "atomic_write_text", no_room)

    with pytest.raises(OSError, match="no room"):
        rig.save.update(writer, "tracker", {"tracker.providers.c411.enabled": True}, rig.digest("tracker"))

    assert rig.health.disabled("c411") is True


def test_a_save_that_names_no_switch_probes_nothing(rig: Rig, writer: Actor) -> None:
    """Another setting of a tracker held off is saved without a call to it."""
    _switched_off_by_failure(rig)

    rig.save.update(writer, "tracker", {"tracker.providers.c411.cross_seed": True}, rig.digest("tracker"))

    assert rig.built == []
    assert rig.health.disabled("c411") is True


@pytest.mark.parametrize(
    ("edits", "key"),
    [
        ({"ranking.no_such_key": 1}, "ranking.no_such_key"),
        ({"ranking.bonuses.freeleeech": 5}, "ranking.bonuses.freeleeech"),
        ({"ranking.criteria": [{"field": "codec", "wieght": 2}]}, "ranking.criteria.0.wieght"),
        ({"ranking.bonuses": {"freeleeech": 5}}, "ranking.bonuses.freeleeech"),
        (
            {"ranking.criteria": [{"field": "seeders", "thresholds": [{"at": 0, "score": 0, "scroe": 1}]}]},
            "ranking.criteria.0.thresholds.0.scroe",
        ),
    ],
)
def test_a_key_the_ranking_models_do_not_hold_is_refused(
    rig: Rig, writer: Actor, edits: dict[str, Any], key: str
) -> None:
    """Those models would load and ignore a mistyped key: the save refuses it itself."""
    before = rig.snapshot()

    with pytest.raises(AppValidationError) as refused:
        rig.save.update(writer, "ranking", edits, rig.digest("ranking"))

    assert refused.value.params == {"keys": [key], "codes": ["unknown_key"]}
    assert rig.snapshot() == before


def test_the_ranking_screen_saves_its_whole_list(rig: Rig, writer: Actor) -> None:
    """The criteria as the file holds them, one weight changed, are one edit and are written."""
    criteria = rig.values("ranking")["ranking"]["criteria"]
    criteria[0]["weight"] = 9

    outcome = rig.save.update(writer, "ranking", {"ranking.criteria": criteria}, rig.digest("ranking"))

    assert outcome.conflict is False
    assert rig.values("ranking")["ranking"]["criteria"][0]["weight"] == 9


def test_an_undeclared_overlay_is_created_then_declared(rig: Rig, writer: Actor) -> None:
    """The first save of a file the environment does not declare makes it and adds it to the master."""
    master = rig.values("config")
    master["overlays"].remove("schedules.json5")
    (rig.config_dir / "config.json5").write_text(json.dumps(master), encoding="utf-8")
    (rig.config_dir / "schedules.json5").unlink()

    outcome = rig.save.update(writer, "schedules", {"schedules.enabled": True}, "")

    assert outcome.conflict is False
    assert rig.values("schedules") == {"schedules": {"enabled": True}}
    assert rig.values("config")["overlays"][-1] == "schedules.json5"


def test_an_overlay_a_killed_save_left_undeclared_holds_nothing_and_the_next_save_declares_it(
    rig: Rig, writer: Actor
) -> None:
    """Killed between the overlay and the master: its value is not in force, and never comes back by itself."""
    master = rig.values("config")
    master["overlays"].remove("schedules.json5")
    (rig.config_dir / "config.json5").write_text(json.dumps(master), encoding="utf-8")
    (rig.config_dir / "schedules.json5").write_text('{"left": {"by": "a killed save"}}', encoding="utf-8")

    outcome = rig.save.update(writer, "schedules", {"schedules.enabled": True}, "")

    assert outcome.conflict is False
    assert rig.values("schedules") == {"schedules": {"enabled": True}}
    assert rig.values("config")["overlays"][-1] == "schedules.json5"


def test_a_failed_declaration_removes_the_new_overlay(rig: Rig, writer: Actor, monkeypatch: pytest.MonkeyPatch) -> None:
    """If the second write fails, the first is removed: neither stays."""
    master = rig.values("config")
    master["overlays"].remove("schedules.json5")
    (rig.config_dir / "config.json5").write_text(json.dumps(master), encoding="utf-8")
    (rig.config_dir / "schedules.json5").unlink()
    before = (rig.config_dir / "config.json5").read_bytes()
    write = save_module.atomic_write_text

    def refuse_the_master(path: Path, content: str, **kwargs: Any) -> None:
        if path.name == "config.json5":
            raise OSError("no room")
        write(path, content, **kwargs)

    monkeypatch.setattr(save_module, "atomic_write_text", refuse_the_master)

    with pytest.raises(OSError, match="no room"):
        rig.save.update(writer, "schedules", {"schedules.enabled": True}, "")

    assert not (rig.config_dir / "schedules.json5").exists()
    assert (rig.config_dir / "config.json5").read_bytes() == before
    assert rig.events == []


def test_one_entry_of_a_table_is_edited_alone(rig: Rig, writer: Actor) -> None:
    """A dotted key inside a table changes that entry; a name holding a dot is read as one name."""
    held = rig.values("categories")["genre_mapping"]["tmdb_movies"]

    rig.save.update(writer, "categories", {"genre_mapping.tmdb_movies.99": "movies"}, rig.digest("categories"))

    table = rig.values("categories")["genre_mapping"]["tmdb_movies"]
    assert table == {**held, "99": "movies"}


def test_a_name_holding_a_dot_is_one_entry(rig: Rig, writer: Actor) -> None:
    """An entry already held under a dotted name is the one written."""
    tracker = rig.values("tracker")
    tracker["tracker"]["providers"]["my.tracker"] = {"enabled": False}
    (rig.config_dir / "tracker.json5").write_text(json.dumps(tracker), encoding="utf-8")

    rig.save.update(writer, "tracker", {"tracker.providers.my.tracker.cross_seed": True}, rig.digest("tracker"))

    providers = rig.values("tracker")["tracker"]["providers"]
    assert providers["my.tracker"] == {"enabled": False, "cross_seed": True}
    assert "my" not in providers


@pytest.mark.parametrize(
    "address",
    [
        f"redis://:{CANARY}@127.0.0.1:6379/0",
        f"redis://user:{CANARY}@127.0.0.1:6379/0",
        f"redis://127.0.0.1:6379/0?password={CANARY}",
        f"redis://:{CANARY}/x@127.0.0.1:6379/0",
    ],
)
def test_a_redis_address_carrying_a_password_is_refused(
    rig: Rig, writer: Actor, address: str, caplog: pytest.LogCaptureFixture
) -> None:
    """The password belongs to the env file: refused by code, the value in no answer, log or file."""
    before = rig.snapshot()

    with pytest.raises(AppValidationError) as refused:
        rig.save.update(writer, "web", {"web.redis_url": address}, rig.digest("web"))

    assert refused.value.code is RefusalCode.CONFIGURATION_PASSWORD_IN_URL
    assert refused.value.params == {"key": "web.redis_url"}
    assert CANARY not in refused.value.detail
    assert CANARY not in caplog.text
    assert rig.snapshot() == before


#: Two origins, and the cross-seed entry of each (origin, tracker) pair the tests seed.
_ORIGIN, _OTHER_ORIGIN = "a" * 40, "b" * 40
_ON_C411, _OTHER_ON_C411, _ON_V3X = "c" * 40, "d" * 40, "e" * 40


def _switch_on(rig: Rig, writer: Actor, *trackers: str) -> None:
    """Turn these trackers' ``cross_seed`` on in the file.

    Args:
        rig: The save.
        writer: Who saves.
        trackers: The trackers.
    """
    edits = {f"tracker.providers.{name}.cross_seed": True for name in trackers}
    rig.save.update(writer, "tracker", edits, rig.digest("tracker"))


def _running(rig: Rig, origin: str, tracker: str, entry_hash: str) -> None:
    """Seed a running cross-seed: its pair, its client entry and its obligation.

    Args:
        rig: The save.
        origin: The origin's hash.
        tracker: The other tracker.
        entry_hash: The cross-seed's own entry.
    """
    rig.client.items.append(entry(entry_hash))
    rig.store.cross_seed_pairs.write_outcome(
        origin, tracker, state="active", at=1000.0, via="search", entry_hash=entry_hash
    )
    # Met: the cross-seed owes nothing more, so a switch turned off with its running pairs may remove it.
    rig.store.seed.add(
        SeedObligation(
            info_hash=entry_hash,
            source_tracker=tracker,
            min_seed_time_s=60,
            min_ratio=1.0,
            added_at=1000,
            satisfied_at=1100,
            satisfied_by="seedTime",
        )
    )


def _pair(rig: Rig, origin: str, tracker: str) -> CrossSeedPair:
    """Read a pair that must exist.

    Args:
        rig: The save.
        origin: The origin's hash.
        tracker: The other tracker.

    Returns:
        The pair.
    """
    pair = rig.store.cross_seed_pairs.get(origin, tracker)
    assert pair is not None
    return pair


def _turn_off(rig: Rig, writer: Actor, *, stop: bool, tracker: str = "c411") -> SaveOutcome:
    """Turn one tracker's ``cross_seed`` off.

    Args:
        rig: The save.
        writer: Who saves.
        stop: ``stopRunningCrossSeeds``.
        tracker: The tracker.

    Returns:
        The save's outcome.
    """
    return rig.save.update(
        writer,
        "tracker",
        {f"tracker.providers.{tracker}.cross_seed": False},
        rig.digest("tracker"),
        stop_running_cross_seeds=stop,
    )


@pytest.fixture
def seeding(rig: Rig, writer: Actor) -> Rig:
    """Give the save with two cross-seeds running on C411 and one on v3x, both switches on.

    Args:
        rig: The save.
        writer: Who saves.

    Returns:
        The rig.
    """
    _switch_on(rig, writer, "c411", "v3x")
    _running(rig, _ORIGIN, "c411", _ON_C411)
    _running(rig, _OTHER_ORIGIN, "c411", _OTHER_ON_C411)
    _running(rig, _ORIGIN, "v3x", _ON_V3X)
    return rig


def test_without_the_flag_a_switch_turned_off_stops_nothing(seeding: Rig, writer: Actor) -> None:
    """The switch is written, every cross-seed keeps seeding and the client is not read."""
    _turn_off(seeding, writer, stop=False)

    assert seeding.values("tracker")["tracker"]["providers"]["c411"]["cross_seed"] is False
    assert _pair(seeding, _ORIGIN, "c411").state == "active"
    assert (seeding.client.listings, seeding.client.deletes, seeding.removals) == (0, [], [])


def test_the_flag_stops_every_running_pair_of_the_tracker_turned_off(seeding: Rig, writer: Actor) -> None:
    """Each entry leaves without its files, its obligation released, the pair stopped ``switch``."""
    _turn_off(seeding, writer, stop=True)

    assert seeding.values("tracker")["tracker"]["providers"]["c411"]["cross_seed"] is False
    assert sorted(seeding.client.deletes) == [(_ON_C411, False), (_OTHER_ON_C411, False)]
    for origin in (_ORIGIN, _OTHER_ORIGIN):
        pair = _pair(seeding, origin, "c411")
        assert (pair.state, pair.stop_cause, pair.entry_hash) == ("stopped", "switch", None)
        assert pair.stopped_at is not None
        assert not seeding.store.cross_seed_pairs.is_excluded(origin, "c411", ())
    assert [o.info_hash for o in seeding.store.seed.list_unreleased()] == [_ON_V3X]
    removed = sorted(e.info_hash for e in seeding.removals if isinstance(e, TorrentRemoved))
    released = sorted(e.info_hash for e in seeding.removals if isinstance(e, SeedObligationReleased))
    assert removed == released == [_ON_C411, _OTHER_ON_C411]
    assert _pair(seeding, _ORIGIN, "v3x").state == "active"


def test_a_tracker_written_as_a_whole_without_the_switch_is_turned_off(seeding: Rig, writer: Actor) -> None:
    """The switch's default is off: a tracker rewritten without it stops its cross-seeds too."""
    seeding.save.update(
        writer,
        "tracker",
        {"tracker.providers.c411": {"enabled": False}},
        seeding.digest("tracker"),
        stop_running_cross_seeds=True,
    )

    assert sorted(seeding.client.deletes) == [(_ON_C411, False), (_OTHER_ON_C411, False)]


def test_a_flagged_save_that_drops_a_tracker_stops_its_cross_seeds_alone(seeding: Rig, writer: Actor) -> None:
    """The save itself takes v3x out of the files: its entry leaves, C411's stay."""
    tracker = seeding.values("tracker")["tracker"]
    del tracker["providers"]["v3x"]

    seeding.save.update(
        writer,
        "tracker",
        {"tracker.providers": tracker["providers"], "tracker.priority": ["c411", "draupnirr", "digitalcore"]},
        seeding.digest("tracker"),
        stop_running_cross_seeds=True,
    )

    assert "v3x" not in seeding.values("tracker")["tracker"]["providers"]
    assert seeding.client.deletes == [(_ON_V3X, False)]
    assert _pair(seeding, _ORIGIN, "v3x").stop_cause == "switch"
    assert _pair(seeding, _ORIGIN, "c411").state == "active"


def test_a_directory_that_does_not_load_has_no_switch_to_turn_off(seeding: Rig, writer: Actor) -> None:
    """The files cannot say what was on: the save that mends them stops nothing."""
    path = seeding.config_dir / "tracker.json5"
    path.write_bytes(path.read_bytes().replace(b"accepts_uploads: false", b'accepts_uploads: "many"', 1))

    seeding.save.update(
        writer,
        "tracker",
        {"tracker.providers.c411.accepts_uploads": False, "tracker.providers.c411.cross_seed": False},
        seeding.digest("tracker"),
        stop_running_cross_seeds=True,
    )

    assert seeding.values("tracker")["tracker"]["providers"]["c411"]["cross_seed"] is False
    assert (seeding.client.listings, seeding.client.deletes) == (0, [])
    assert _pair(seeding, _ORIGIN, "c411").state == "active"


@pytest.mark.parametrize("down", ["unreachable", "not configured"])
def test_without_the_client_nothing_is_written(seeding: Rig, writer: Actor, down: str) -> None:
    """503 ``download.client_unavailable``: the file, the pairs and the obligations stay."""
    before = seeding.snapshot()
    if down == "unreachable":
        seeding.client.down = True
    else:
        seeding.client = None  # type: ignore[assignment]

    with pytest.raises(AppUnavailable) as refused:
        _turn_off(seeding, writer, stop=True)

    assert refused.value.code is RefusalCode.DOWNLOAD_CLIENT_UNAVAILABLE
    assert seeding.snapshot() == before
    assert _pair(seeding, _ORIGIN, "c411").state == "active"
    assert len(seeding.store.seed.list_unreleased()) == 3


def test_a_digest_conflict_stops_nothing(seeding: Rig, writer: Actor) -> None:
    """The file moved since it was read: nothing written, nothing read, nothing stopped."""
    before = seeding.snapshot()

    outcome = seeding.save.update(
        writer, "tracker", {"tracker.providers.c411.cross_seed": False}, "stale", stop_running_cross_seeds=True
    )

    assert outcome.conflict is True
    assert seeding.snapshot() == before
    assert (seeding.client.listings, seeding.client.deletes) == (0, [])


@pytest.mark.parametrize(
    "edits",
    [
        {"tracker.providers.c411.accepts_uploads": True},
        {"tracker.providers.c411.cross_seed": True},
        {"tracker.providers.digitalcore.cross_seed": False},
        {"tracker.providers.c411.enabled": False},
    ],
    ids=["another key", "already on", "already off", "the tracker, not its switch"],
)
def test_a_write_that_turns_no_switch_off_stops_nothing(seeding: Rig, writer: Actor, edits: dict[str, Any]) -> None:
    """The flag over such a write reads no client and stops nothing, even with the client away."""
    seeding.client.down = True

    outcome = seeding.save.update(writer, "tracker", edits, seeding.digest("tracker"), stop_running_cross_seeds=True)

    assert outcome.conflict is False
    assert _pair(seeding, _ORIGIN, "c411").state == "active"
    assert (seeding.client.listings, seeding.client.deletes) == (0, [])


def test_an_entry_the_client_refuses_to_remove_stays_running(
    seeding: Rig, writer: Actor, caplog: pytest.LogCaptureFixture
) -> None:
    """The switch is written and the others stop; the refused one stays ``active``, logged."""
    seeding.client.refuses.add(_ON_C411)

    outcome = _turn_off(seeding, writer, stop=True)

    assert outcome.conflict is False
    assert seeding.values("tracker")["tracker"]["providers"]["c411"]["cross_seed"] is False
    pair = _pair(seeding, _ORIGIN, "c411")
    assert (pair.state, pair.entry_hash) == ("active", _ON_C411)
    assert _pair(seeding, _OTHER_ORIGIN, "c411").stop_cause == "switch"
    assert sorted(o.info_hash for o in seeding.store.seed.list_unreleased()) == [_ON_C411, _ON_V3X]
    assert "app.trackers.cross_seed.switch_stop_failed" in caplog.text


def test_an_entry_already_gone_is_stopped_and_released(seeding: Rig, writer: Actor) -> None:
    """Nothing to remove: the pair is stopped ``switch``, its obligation released, no removal announced."""
    seeding.client.items = [item for item in seeding.client.items if item.hash != _ON_C411]

    _turn_off(seeding, writer, stop=True)

    assert _pair(seeding, _ORIGIN, "c411").stop_cause == "switch"
    assert _ON_C411 not in {o.info_hash for o in seeding.store.seed.list_unreleased()}
    assert [e.info_hash for e in seeding.removals if isinstance(e, TorrentRemoved)] == [_OTHER_ON_C411]


@pytest.mark.parametrize(
    ("name", "key", "other", "default"),
    [
        ("pipeline", "pipeline.tunnels.max_parallel", 3, 2),
        ("trailers", "trailers.filters.max_filesize_mb", 501, 500),
    ],
    ids=["beside a commented default", "inside a table the file did not have"],
)
def test_putting_back_the_default_returns_the_file_to_its_state(
    rig: Rig, writer: Actor, name: str, key: str, other: int, default: int
) -> None:
    """Row 541 E3: the default is no explicit entry; a later change of the default still applies."""
    before = (rig.config_dir / f"{name}.json5").read_bytes()

    rig.save.update(writer, name, {key: other}, rig.digest(name))
    assert (rig.config_dir / f"{name}.json5").read_bytes() != before
    rig.save.update(writer, name, {key: default}, rig.digest(name))

    assert (rig.config_dir / f"{name}.json5").read_bytes() == before


_MAX_PARALLEL = "pipeline.tunnels.max_parallel"
_SETTLE = "pipeline.tunnels.settle_s"


def _save_pipeline(rig: Rig, writer: Actor, **edits: int) -> None:
    """Save keys of ``pipeline.json5``, named by their last segment.

    Args:
        rig: The save.
        writer: Who saves.
        **edits: ``max_parallel`` and ``settle_s``, each with its value.
    """
    keys = {"max_parallel": _MAX_PARALLEL, "settle_s": _SETTLE}
    rig.save.update(writer, "pipeline", {keys[name]: value for name, value in edits.items()}, rig.digest("pipeline"))


@pytest.mark.parametrize("between", [1, 12], ids=["one save between", "more saves than backups are kept"])
def test_a_default_put_back_leaves_the_file_whichever_saves_came_between(rig: Rig, writer: Actor, between: int) -> None:
    """Row 541 E3, round 1: the key a save wrote goes out on its revert, other saves in between or not.

    The directory is a repository with a baseline commit, as a configured one is: with more saves than
    backups kept, the file's first committed version is what shows the key was not there.
    """
    assert ensure_config_repo(rig.config_dir) and commit_config_dir(rig.config_dir, "baseline")
    _save_pipeline(rig, writer, max_parallel=3)
    for step in range(between):
        _save_pipeline(rig, writer, settle_s=10 + step)

    _save_pipeline(rig, writer, max_parallel=2)

    assert "max_parallel: " not in (rig.config_dir / "pipeline.json5").read_text(encoding="utf-8").replace(
        "// max_parallel: 2,", ""
    )
    assert "max_parallel" not in rig.values("pipeline")["pipeline"]["tunnels"]
    assert rig.values("pipeline")["pipeline"]["tunnels"]["settle_s"] == 10 + between - 1


def test_a_key_written_by_hand_stays_explicit_when_put_back_to_the_default(rig: Rig, writer: Actor) -> None:
    """A file with no earlier version has no proof a save wrote the key: it stays written."""
    path = rig.config_dir / "pipeline.json5"
    path.write_text(
        path.read_text(encoding="utf-8").replace("// max_parallel: 2,", "max_parallel: 3,"), encoding="utf-8"
    )

    _save_pipeline(rig, writer, max_parallel=2)

    assert rig.values("pipeline")["pipeline"]["tunnels"]["max_parallel"] == 2


def test_a_key_every_version_holds_stays_explicit_when_put_back_to_the_default(rig: Rig, writer: Actor) -> None:
    """The kept backups and the first committed version all hold it: it was there before any save."""
    path = rig.config_dir / "pipeline.json5"
    path.write_text(
        path.read_text(encoding="utf-8").replace("// max_parallel: 2,", "max_parallel: 3,"), encoding="utf-8"
    )
    assert ensure_config_repo(rig.config_dir) and commit_config_dir(rig.config_dir, "baseline")
    _save_pipeline(rig, writer, settle_s=10)

    _save_pipeline(rig, writer, max_parallel=2)

    assert rig.values("pipeline")["pipeline"]["tunnels"]["max_parallel"] == 2


def test_a_value_the_file_already_holds_is_left_where_it_is(rig: Rig, writer: Actor) -> None:
    """An explicit default, written by hand after a save, is no edit and is not taken out with another."""
    _save_pipeline(rig, writer, settle_s=10)
    path = rig.config_dir / "pipeline.json5"
    path.write_text(
        path.read_text(encoding="utf-8").replace("// max_parallel: 2,", "max_parallel: 2,"), encoding="utf-8"
    )

    _save_pipeline(rig, writer, max_parallel=2, settle_s=11)

    assert rig.values("pipeline")["pipeline"]["tunnels"] == {"enabled": False, "max_parallel": 2, "settle_s": 11}


def test_the_master_is_committed_with_the_overlay_it_declares(rig: Rig, writer: Actor) -> None:
    """Row 541 E2, round 1: a save that declares an overlay commits the overlay and ``config.json5``."""
    master = rig.values("config")
    master["overlays"].remove("schedules.json5")
    (rig.config_dir / "config.json5").write_text(json.dumps(master), encoding="utf-8")
    (rig.config_dir / "schedules.json5").unlink()
    assert ensure_config_repo(rig.config_dir) and commit_config_dir(rig.config_dir, "baseline")

    rig.save.update(writer, "schedules", {"schedules.enabled": True}, "")

    assert sorted(_git(rig.config_dir, "show", "--name-only", "--format=", "HEAD").splitlines()) == [
        "config.json5",
        "schedules.json5",
    ]
    assert _git(rig.config_dir, "status", "--porcelain") == ""


def test_a_value_other_than_the_default_is_still_written_explicitly(rig: Rig, writer: Actor) -> None:
    """Only the value the configuration would read anyway is left out of the file."""
    rig.save.update(writer, "pipeline", {"pipeline.tunnels.max_parallel": 3}, rig.digest("pipeline"))

    assert rig.values("pipeline")["pipeline"]["tunnels"]["max_parallel"] == 3


def test_a_save_that_changes_nothing_writes_nothing(rig: Rig, writer: Actor) -> None:
    """The values already there: no rewrite, no backup, no event."""
    held = rig.values("thresholds")["thresholds"]["min_free_space_disk_gb"]
    before = rig.snapshot()

    outcome = rig.save.update(
        writer, "thresholds", {"thresholds.min_free_space_disk_gb": held}, rig.digest("thresholds")
    )

    assert outcome.conflict is False
    assert rig.snapshot() == before
    assert rig.events == []


def test_a_reader_cannot_save(rig: Rig, actor_with: Callable[..., Actor]) -> None:
    """``configuration.view`` writes nothing."""
    before = rig.snapshot()

    with pytest.raises(AppForbidden) as refused:
        rig.save.update(actor_with(Right.CONFIGURATION_VIEW), "thresholds", {}, rig.digest("thresholds"))

    assert refused.value.code is RefusalCode.RIGHT_MISSING
    assert rig.snapshot() == before


def test_the_cost_limits_saved_are_what_the_search_filters_on(rig: Rig, writer: Actor) -> None:
    """The settings screen saves the ceiling and the freeleech-only trackers; the hard filters refuse by them."""
    title = "Quiet.Harbour.2021.MULTi.1080p.WEB-NOGRP"
    heavy = TrackerResult(
        provider="c411",
        tracker_id="quiet",
        title=title,
        size=ByteSize(8_000_000_000),
        seeders=20,
        leechers=0,
        resolution="1080p",
        language=parse_title_quality(title)["language"],
    )

    def limits() -> CostLimits:
        return cost_limits_of(AcquireConfig.model_validate(rig.values("acquire")["acquire"]))

    def kept() -> list[TrackerResult]:
        return apply_hard_filters(
            [heavy], QualityProfile(), None, original_language="en", cost_limits=limits().asked("movie")
        )

    assert limits() == CostLimits(max_episode_gb=3, max_film_gb=15, max_season_gb=50)
    assert kept() == [heavy]

    rig.save.update(writer, "acquire", {"acquire.max_film_size_gb": 1.5}, rig.digest("acquire"))
    assert kept() == []

    rig.save.update(writer, "acquire", {"acquire.max_film_size_gb": 20}, rig.digest("acquire"))
    assert kept() == [heavy]

    rig.save.update(writer, "acquire", {"acquire.freeleech_only_trackers": ["C411"]}, rig.digest("acquire"))
    assert limits().freeleech_only == frozenset({"c411"})
    assert kept() == [], "c411 states no freeleech of it: unknown is never free"


def test_a_freeleech_only_tracker_that_is_not_configured_is_refused(rig: Rig, writer: Actor) -> None:
    """A mistyped tracker would forbid nothing: the save is refused, naming the key, and nothing is written."""
    before = rig.snapshot()

    with pytest.raises(AppValidationError) as refused:
        rig.save.update(writer, "acquire", {"acquire.freeleech_only_trackers": ["no-such"]}, rig.digest("acquire"))

    assert refused.value.code is RefusalCode.CONFIGURATION_INVALID
    assert rig.snapshot() == before


def test_a_relative_path_is_refused_where_the_path_must_be_absolute(rig: Rig, writer: Actor) -> None:
    """A relative transit folder typed in the interface is refused: the loader would resolve it under the checkout.

    Preprod reading of 2026-12-26: « relatif/dossier » was taken for ``paths.staging_dir``; saved, the media in
    transit would have been staged inside the deployment's own directory.
    """
    before = rig.snapshot()

    with pytest.raises(AppValidationError) as refusal:
        rig.save.update(writer, "paths", {"paths.staging_dir": "relative/folder"}, rig.digest("paths"))

    assert refusal.value.params == {"keys": ["paths.staging_dir"], "codes": ["path_relative"]}
    assert rig.snapshot() == before


def test_an_absent_economy_block_is_created_by_its_two_required_keys_written_together(rig: Rig, writer: Actor) -> None:
    """Row 887: the keys now offered for a tracker with no ``economy`` create the block in one save."""
    economy = "tracker.providers.draupnirr.economy"

    outcome = rig.save.update(
        writer, "tracker", {f"{economy}.target_ratio": 1.5, f"{economy}.min_seed_time": "72h"}, rig.digest("tracker")
    )

    assert outcome.conflict is False
    assert rig.values("tracker")["tracker"]["providers"]["draupnirr"]["economy"] == {
        "target_ratio": 1.5,
        "min_seed_time": "72h",
    }


def test_one_required_key_of_an_absent_economy_block_is_refused_naming_the_other(rig: Rig, writer: Actor) -> None:
    """Half a block writes nothing: the refusal names the key still missing."""
    economy = "tracker.providers.draupnirr.economy"
    before = rig.snapshot()

    with pytest.raises(AppValidationError) as refused:
        rig.save.update(writer, "tracker", {f"{economy}.target_ratio": 1.5}, rig.digest("tracker"))

    assert refused.value.code is RefusalCode.CONFIGURATION_INVALID
    assert refused.value.params == {"keys": [f"{economy}.min_seed_time"], "codes": ["missing"]}
    assert rig.snapshot() == before
