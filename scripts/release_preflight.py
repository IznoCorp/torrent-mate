"""The preflight of the switchover day: every line green, else the day stops.

Step D1 of the day (docs/reference/operations.md, « The day »), run again after the settings are
carried (D3b). Run with v1's venv:

    ~/deploy/torrentmate-app-venv/bin/python scripts/release_preflight.py [--live]

It reads and writes nothing. One line per check:

- the two PM2 apps name their environment, overlay and secrets file;
- the secrets file holds each name production needs, and none that was not to be copied;
- production's overlay loads in ``prod`` and holds the four settings v1's production needs;
- while RWK is on, production has its ratio tag and its folder;
- each enabled tracker, and each metadata provider the settings name, has its key in the secrets file;
- its torrent client carries production's scope, and its data folder is not v0's and is marked
  ``prod``;
- the index says how many videos in place have no track read: step D7 reads them, so the count is said and
  stops nothing;
- every disk is mounted, and the data folder, the staging folder and a disk keep their room;
- no v0 run holds ``pipeline.lock``, and no v0 ``scrape-resolve`` holds its item's lock;
- v0's overlay has not moved since production's was copied from it (production's is a git clone
  of it: v0's head is part of its history);
- v1's clone is built on the commit ``staging`` serves, the rehearsed one;
- with ``--live``, Plex lists its libraries, Firebase accepts the service account, and each provider key the
  secrets file holds (TMDB, TheTVDB, OMDb, Trakt, YouTube) is taken by its provider: one light read each. A
  refused key names what the person loses. No tracker is ever asked.

NO VALUE of the secrets file is ever printed: names are judged by presence, and a refusal from
Plex, Firebase or a provider is said by its kind, never by the error's text.

Exit status 0 when every line is green, 1 otherwise.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import sqlite3
import subprocess
import sys
from collections.abc import Callable, Iterator, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import requests
from dotenv import dotenv_values
from structlog.testing import capture_logs

from personalscraper.api._activation import PROVIDER_CREDS
from personalscraper.api.notify.fcm import FcmSender, PushMessage
from personalscraper.api.plex import PlexClient
from personalscraper.conf.environment import ENV_VAR, Environment
from personalscraper.conf.isolation import (
    ENVIRONMENT_MARKER,
    EnvironmentIsolationError,
    assert_prod_scoped,
    read_marker,
)
from personalscraper.conf.loader import validate_candidate
from personalscraper.conf.models.config import Config
from personalscraper.core import disk_space
from personalscraper.core.sqlite import connect_read_only
from personalscraper.core.sqlite._fs_probe import is_mounted
from personalscraper.indexer.unread_videos import count_unread
from personalscraper.lock import any_scrape_resolve_active, is_lock_held

#: The PM2 apps of v1's production (ecosystem.config.js), and the names each must carry.
_APPS = ("torrentmate-app", "torrentmate-supervisor")
_APP_NAMES = ("PERSONALSCRAPER_ENV", "PERSONALSCRAPER_CONFIG", "PERSONALSCRAPER_ENV_FILE")

#: The names production's secrets file must hold.
_SECRET_NAMES = ("FCM_SERVICE_ACCOUNT_FILE", "PLEX_TOKEN_KEYS", "PLEX_URL", "PLEX_TOKEN", "C411_API_KEY")

#: The names that stay in the old files: whole families, and two names.
_LEFT_FAMILIES = ("TELEGRAM_", "LACALE_", "TORR9_", "TR4KER_")
_LEFT_NAMES = ("WEB_PASSWORD_HASH", "WEB_JWT_SECRET")

#: The values of ``push.fcm.web`` without which no phone can subscribe.
_FCM_WEB_FIELDS = ("api_key", "project_id", "messaging_sender_id", "app_id", "vapid_key")

#: Not a registration token: Firebase refuses it only once the credentials have passed.
_PLACEHOLDER_TOKEN = "release-preflight-placeholder-token"
_GOOD_REFUSAL = "INVALID_ARGUMENT"

#: How long a provider has to answer, in seconds.
_PROVIDER_TIMEOUT_S = 15

_GIB = 1024**3


@dataclass(frozen=True)
class ProviderKey:
    """One provider's key, and the lightest read that proves it.

    Attributes:
        name: Its name in the secrets file.
        provider: The provider, as it is said.
        lost: What the person loses when it is refused.
        ask: The request of ``requests.request`` made with the key.
    """

    name: str
    provider: str
    lost: str
    ask: Callable[[str], dict[str, Any]]


_PROVIDER_KEYS: Final = (
    ProviderKey(
        "TMDB_API_KEY",
        "TMDB",
        "no film is identified, and the pages lose their film posters",
        lambda key: {
            "method": "GET",
            "url": "https://api.themoviedb.org/3/configuration",
            "headers": {"Authorization": f"Bearer {key}"},
        },
    ),
    ProviderKey(
        "TVDB_API_KEY",
        "TheTVDB",
        "no show is identified, and no new episode of a followed show is seen",
        lambda key: {"method": "POST", "url": "https://api4.thetvdb.com/v4/login", "json": {"apikey": key}},
    ),
    ProviderKey(
        "OMDB_API_KEY",
        "OMDb",
        "the IMDb and Rotten Tomatoes ratings are not read",
        lambda key: {
            "method": "GET",
            "url": "https://www.omdbapi.com/",
            "params": {"i": "tt0111161", "apikey": key},
        },
    ),
    ProviderKey(
        "TRAKT_CLIENT_ID",
        "Trakt",
        "« Découvrir » has no suggestion of Trakt's, and says its key is refused",
        lambda key: {
            "method": "GET",
            "url": "https://api.trakt.tv/movies/trending",
            "params": {"limit": "1"},
            "headers": {"trakt-api-key": key, "trakt-api-version": "2", "User-Agent": "torrentmate-preflight"},
        },
    ),
    ProviderKey(
        "YOUTUBE_API_KEY",
        "YouTube",
        "the trailers are looked for without the search of Google's, slower and less sure",
        lambda key: {
            "method": "GET",
            "url": "https://www.googleapis.com/youtube/v3/i18nLanguages",
            "params": {"part": "id", "key": key},
        },
    ),
)

#: What a provider says of a good key whose allowance of the day is spent, on the status of a refusal.
_SPENT: Final = ("Request limit reached", "quotaExceeded", "dailyLimitExceeded", "rateLimitExceeded")
_REFUSED: Final = (400, 401, 403)


@dataclass(frozen=True)
class Line:
    """One check's outcome.

    Attributes:
        ok: Whether it holds.
        text: What was checked, or what is wrong.
    """

    ok: bool
    text: str


def app_lines(clone: Path) -> list[Line]:
    """Judge the PM2 apps as ``ecosystem.config.js`` of v1's clone declares them.

    Args:
        clone: v1's clone.

    Returns:
        One line per missing name, or one green line per app.
    """
    ecosystem = clone / "ecosystem.config.js"
    node = shutil.which("node")
    if node is None or not ecosystem.is_file():
        return [Line(False, f"{ecosystem} cannot be read (node and the clone are needed)")]
    script = "process.stdout.write(JSON.stringify(require(process.argv[1]).apps))"
    done = subprocess.run([node, "-e", script, str(ecosystem)], capture_output=True, text=True, check=False, timeout=60)
    if done.returncode != 0:
        return [Line(False, f"{ecosystem} does not evaluate")]
    apps = {app["name"]: app.get("env") or {} for app in json.loads(done.stdout)}
    lines: list[Line] = []
    for name in _APPS:
        if name not in apps:
            lines.append(Line(False, f"{ecosystem} declares no app {name}"))
            continue
        missing = [key for key in _APP_NAMES if not apps[name].get(key)]
        if apps[name].get(ENV_VAR) not in (None, "", Environment.PROD.value):
            missing.append(f"{ENV_VAR}={Environment.PROD.value}")
        lines += [Line(False, f"PM2 app {name} does not name {key}") for key in missing]
        if not missing:
            lines.append(Line(True, f"PM2 app {name} names its environment, overlay and secrets file"))
    return lines


def secret_lines(env_file: Path) -> list[Line]:
    """Judge the names of production's secrets file, never their values.

    Args:
        env_file: The secrets file.

    Returns:
        One line per missing or forbidden name, or one green line.
    """
    if not env_file.is_file():
        return [Line(False, f"the secrets file {env_file} does not exist")]
    held = {name for name, value in dotenv_values(env_file).items() if value}
    written = set(dotenv_values(env_file))
    lines = [Line(False, f"{env_file} holds no {name}") for name in _SECRET_NAMES if name not in held]
    lines += [
        Line(False, f"{env_file} holds {name}, which was not to be copied")
        for name in sorted(written)
        if name.startswith(_LEFT_FAMILIES) or name in _LEFT_NAMES
    ]
    return lines or [Line(True, f"{env_file} holds the {len(_SECRET_NAMES)} names, and none of the old ones")]


def overlay_lines(config: Config) -> list[Line]:
    """Judge the settings v1's production needs.

    Args:
        config: Production's overlay, loaded.

    Returns:
        One line per setting.
    """
    web = config.push.fcm.web
    settings = (
        ("web.plex_forward_url", config.web.plex_forward_url is not None),
        ("push.fcm.web", web is not None and all(getattr(web, field) for field in _FCM_WEB_FIELDS)),
        ("pipeline.tunnels.enabled", config.pipeline.tunnels.enabled),
        ("schedules.enabled", config.schedules.enabled),
    )
    return [Line(ok, f"overlay: {key} set" if ok else f"overlay: {key} is not set") for key, ok in settings]


def tracker_lines(config: Config, env_file: Path) -> list[Line]:
    """Judge that each enabled tracker has its key: without it v1 does not boot.

    Args:
        config: Production's overlay, loaded.
        env_file: The secrets file.

    Returns:
        One line per missing name, or one green line.
    """
    held = {name for name, value in dotenv_values(env_file).items() if value} if env_file.is_file() else set()
    enabled = [name for name, entry in config.tracker.providers.items() if entry.enabled]
    lines = [
        Line(False, f"{env_file} holds no {key}, and the tracker {name} is enabled")
        for name in enabled
        for key in PROVIDER_CREDS.get(name, [])
        if key not in held
    ]
    return lines or [Line(True, f"the {len(enabled)} enabled trackers have their key")]


def provider_lines(config: Config, env_file: Path) -> list[Line]:
    """Judge that each metadata provider the settings name has its key.

    Args:
        config: Production's overlay, loaded.
        env_file: The secrets file.

    Returns:
        One line per missing name, or one green line.
    """
    held = {name for name, value in dotenv_values(env_file).items() if value} if env_file.is_file() else set()
    named = {name for chain in config.providers.model_dump().values() if isinstance(chain, dict) for name in chain}
    needed = sorted({key for name in named for key in PROVIDER_CREDS.get(name, [])})
    lines = [Line(False, f"{env_file} holds no {key}, which the settings need") for key in needed if key not in held]
    return lines or [Line(True, f"the {len(named)} metadata providers of the settings have their key")]


def scope_lines(config: Config) -> list[Line]:
    """Judge that production takes its own part of the shared torrent client.

    The day's silent sweep relies on this reading, and v1 refuses to start without it.

    Args:
        config: Production's overlay, loaded.

    Returns:
        One line.
    """
    try:
        assert_prod_scoped(config, Environment.PROD)
    except EnvironmentIsolationError as exc:
        return [Line(False, f"overlay: {exc}")]
    active = config.torrent.active
    entry = config.torrent.clients.get(active)
    if entry is None or entry.production_scope is None:
        return [Line(False, f"overlay: the active torrent client {active!r} has no production_scope")]
    return [Line(True, f"overlay: torrent client {active!r} has its production_scope")]


def ratio_lines(config: Config) -> list[Line]:
    """Judge that RWK, switched on, has the tag and the folder it takes a torrent with.

    Args:
        config: Production's overlay, loaded.

    Returns:
        One line per fault, or one green line; none while RWK is off.
    """
    if config.rwk.mode == "off":
        return []
    scope = config.torrent.active_scope()
    folder = config.rwk.download_dir
    lines: list[Line] = []
    if scope is None or not scope.ratio_tags:
        lines.append(Line(False, "overlay: RWK is on and the torrent client's production_scope has no ratio_tag"))
    if folder is None or not folder.is_dir():
        lines.append(Line(False, f"RWK is on and its folder (rwk.download_dir) does not exist: {folder}"))
    return lines or [Line(True, f"RWK is on, with its tag and its folder {folder}")]


def data_folder_lines(config: Config, v0_data: Path) -> list[Line]:
    """Judge that production's data folder is its own.

    Args:
        config: Production's overlay, loaded.
        v0_data: v0's data folder.

    Returns:
        One line per fault, or one green line.
    """
    data = config.paths.data_dir
    lines: list[Line] = []
    # samefile, not the two paths compared: a link or another case names the same folder.
    if data.is_dir() and v0_data.is_dir() and data.samefile(v0_data):
        lines.append(Line(False, f"production's data folder {data} is v0's"))
    if read_marker(data) is not Environment.PROD:
        lines.append(Line(False, f"production's data folder {data} is not marked 'prod' ({ENVIRONMENT_MARKER})"))
    return lines or [Line(True, f"production's data folder {data} is its own, marked 'prod'")]


def disk_lines(config: Config) -> list[Line]:
    """Judge that the disks are mounted and that there is room.

    Args:
        config: Production's overlay, loaded.

    Returns:
        One line per disk not mounted, per folder short of room, and for the disks' room.
    """
    mounted = [disk for disk in config.disks if is_mounted(disk.path)]
    lines = [Line(False, f"disk {disk.id} is not mounted: {disk.path}") for disk in config.disks if disk not in mounted]
    if not lines:
        lines.append(Line(True, f"the {len(mounted)} disks are mounted"))
    thresholds = config.thresholds
    for label, folder in (("data", config.paths.data_dir), ("staging", config.paths.staging_dir)):
        free = disk_space.usage(folder).free / _GIB if folder.is_dir() else 0.0
        ok = folder.is_dir() and free >= thresholds.min_free_space_staging_gb
        text = f"{label} folder {folder}: {free:.0f} GB free (at least {thresholds.min_free_space_staging_gb})"
        lines.append(Line(ok, text))
    room = max((disk_space.usage(disk.path).free / _GIB for disk in mounted), default=0.0)
    ok = bool(mounted) and room >= thresholds.min_free_space_disk_gb
    text = f"the roomiest disk has {room:.0f} GB free (at least {thresholds.min_free_space_disk_gb:.0f})"
    lines.append(Line(ok, text))
    return lines


def track_lines(config: Config) -> list[Line]:
    """Say how many videos of production's index have no track read, which step D7 repairs by itself.

    Args:
        config: Production's overlay, loaded.

    Returns:
        One line, green whatever the count; red when the index cannot be read, and none while there is no index yet.
    """
    index = config.indexer.db_path
    if not isinstance(index, Path) or not index.is_file():
        return []
    try:
        # A store closed cleanly has no journal beside it: read as the file it is, nothing is written beside it.
        journal = index.with_name(f"{index.name}-wal")
        settled = not journal.exists() or journal.stat().st_size == 0
        opened = (
            sqlite3.connect(f"{index.resolve().as_uri()}?mode=ro&immutable=1", uri=True)
            if settled
            else connect_read_only(index)
        )
        with closing(opened) as conn:
            unread = count_unread(conn)
    except sqlite3.Error as exc:
        return [Line(False, f"production's index cannot be read: {type(exc).__name__}")]
    if not unread.total:
        return [Line(True, "every video of the index has its tracks read")]
    left = f", {unread.given_up} of them no longer tried" if unread.given_up else ""
    return [Line(True, f"{unread.total} videos of the index have no track read{left}: step D7 reads them again")]


def v0_run_lines(v0_data: Path) -> list[Line]:
    """Judge that v0 runs nothing: its ``pipeline.lock`` and its scrape locks are only read.

    Args:
        v0_data: v0's data folder.

    Returns:
        One line per run in progress, or one line.
    """
    if not v0_data.is_dir():
        return [Line(False, f"v0's data folder {v0_data} does not exist")]
    lines: list[Line] = []
    lock = v0_data / "pipeline.lock"
    if is_lock_held(lock):
        lines.append(Line(False, f"a v0 run holds {lock}"))
    # v0's web spawns scrape-resolve, which holds its item's lock and never pipeline.lock.
    scrape_locks = v0_data / "locks" / "scrape"
    if any_scrape_resolve_active(scrape_locks):
        lines.append(Line(False, f"a v0 scrape-resolve holds a lock in {scrape_locks}"))
    return lines or [Line(True, "no v0 run in progress")]


def _git(repository: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Run one read-only git command, never prompting.

    Args:
        repository: Where.
        *args: The arguments.

    Returns:
        The finished process.
    """
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0"}
    return subprocess.run(
        ["git", "-C", str(repository), *args], capture_output=True, text=True, check=False, timeout=60, env=env
    )


def config_copy_lines(v0_config: Path, config_dir: Path) -> list[Line]:
    """Judge that v0's overlay has not moved since production's was copied from it.

    Args:
        v0_config: v0's overlay, a git repository.
        config_dir: Production's, a clone of it with v1's changes.

    Returns:
        One line.
    """
    head = _git(v0_config, "rev-parse", "HEAD")
    status = _git(v0_config, "status", "--porcelain")
    if head.returncode != 0 or status.returncode != 0:
        return [Line(False, f"{v0_config} is not a git repository: its changes cannot be compared")]
    if status.stdout.strip():
        return [Line(False, f"{v0_config} has uncommitted changes: they are not in {config_dir}")]
    if _git(config_dir, "merge-base", "--is-ancestor", head.stdout.strip(), "HEAD").returncode != 0:
        return [Line(False, f"{v0_config} changed since {config_dir} was copied from it")]
    return [Line(True, f"v0's overlay has not changed since {config_dir} was copied from it")]


def build_lines(clone: Path) -> list[Line]:
    """Judge that v1's clone is built on the commit ``staging`` serves.

    Args:
        clone: v1's clone.

    Returns:
        One line.
    """
    stamp = clone / "personalscraper" / "build_stamp" / "BUILD_COMMIT"
    if not stamp.is_file():
        return [Line(False, f"v1's clone is not built: {stamp} does not exist")]
    built = stamp.read_text(encoding="utf-8").strip().rpartition(" @ ")[2]
    listed = _git(clone, "ls-remote", "origin", "refs/heads/staging")
    rehearsed = listed.stdout.split()[0] if listed.returncode == 0 and listed.stdout else ""
    if not rehearsed:
        return [Line(False, f"{clone}: origin's staging cannot be read")]
    if built != rehearsed:
        return [Line(False, f"v1's build is {built}, staging serves {rehearsed}")]
    return [Line(True, f"v1's clone is built on staging's commit {rehearsed}")]


@contextmanager
def _silenced() -> Iterator[None]:
    """Send the clients' logs nowhere while they hold the credentials.

    An unreachable Plex is logged with its address, which is a value of the secrets file.

    Yields:
        Nothing.
    """
    disabled = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        with capture_logs():
            yield
    finally:
        logging.disable(disabled)


def live_lines(env_file: Path) -> list[Line]:
    """Ask Plex and Firebase whether the secrets file's credentials work.

    Args:
        env_file: The secrets file.

    Returns:
        One line per service.
    """
    values = dotenv_values(env_file) if env_file.is_file() else {}
    lines: list[Line] = []
    try:
        sections = PlexClient(values.get("PLEX_URL") or "", values.get("PLEX_TOKEN") or "").sections()
        ok = bool(sections)
        lines.append(Line(ok, "Plex lists its libraries" if ok else "Plex gave no library: unreachable or refused"))
    except Exception as exc:  # noqa: BLE001 — the kind alone: an error's text may carry the token
        lines.append(Line(False, f"Plex was not asked: {type(exc).__name__}"))
    try:
        sender = FcmSender.from_service_account_file(Path(values.get("FCM_SERVICE_ACCOUNT_FILE") or "").expanduser())
        result = sender.send(_PLACEHOLDER_TOKEN, PushMessage(code="probe.validate_only", link="/"), validate_only=True)
        ok = result.fcm_error == _GOOD_REFUSAL
        said = "FCM accepts the service account" if ok else f"FCM refused: {result.outcome.value} {result.fcm_error}"
        lines.append(Line(ok, said))
    except Exception as exc:  # noqa: BLE001 — the kind alone: an error's text may carry the key
        lines.append(Line(False, f"FCM was not asked: {type(exc).__name__}"))
    return lines


def key_lines(env_file: Path) -> list[Line]:
    """Ask each provider, once and for next to nothing, whether it takes the key of the secrets file.

    Args:
        env_file: The secrets file.

    Returns:
        One line per key it holds.
    """
    values = dotenv_values(env_file) if env_file.is_file() else {}
    lines: list[Line] = []
    for one in _PROVIDER_KEYS:
        key = values.get(one.name)
        if not key:
            continue
        try:
            answer = requests.request(timeout=_PROVIDER_TIMEOUT_S, **one.ask(key))
        except requests.RequestException as exc:  # the kind alone: its text carries the address, and the key in it
            lines.append(Line(False, f"{one.provider} did not answer ({type(exc).__name__}): {one.name} is not proved"))
            continue
        if answer.ok:
            lines.append(Line(True, f"{one.provider} takes {one.name}"))
        elif answer.status_code == 429 or (
            answer.status_code in _REFUSED and any(word in answer.text for word in _SPENT)
        ):
            lines.append(Line(True, f"{one.provider} knows {one.name}: its allowance is spent for now"))
        elif answer.status_code in _REFUSED:
            lines.append(
                Line(False, f"{one.provider} refuses {one.name} (HTTP {answer.status_code}): on the day, {one.lost}")
            )
        else:
            lines.append(Line(False, f"{one.provider} answered HTTP {answer.status_code}: {one.name} is not proved"))
    return lines


def main(argv: Sequence[str] | None = None) -> int:
    """Run every check and print one line each.

    Args:
        argv: The arguments, ``sys.argv[1:]`` when ``None``.

    Returns:
        0 when every line is green, 1 otherwise.
    """
    home = Path.home()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--clone", type=Path, default=home / "deploy" / "torrentmate-app")
    parser.add_argument("--config", type=Path, default=home / ".torrentmate" / "config-prod")
    parser.add_argument("--env-file", type=Path, default=home / ".torrentmate" / ".env-prod")
    parser.add_argument("--v0-config", type=Path, default=home / ".torrentmate" / "config")
    parser.add_argument("--v0-data", type=Path, default=home / "dev" / "PersonalScraper" / ".data")
    parser.add_argument("--live", action="store_true", help="also ask Plex, Firebase and the metadata providers")
    args = parser.parse_args(argv)

    # The overlay is loaded, and judged, as production's processes would.
    os.environ[ENV_VAR] = Environment.PROD.value
    lines = app_lines(args.clone) + secret_lines(args.env_file)
    try:
        # Not load_config_dir: it opens production's library.db to read its categories, and writes beside it.
        config, _ = validate_candidate(args.config, {})
    except (OSError, ValueError) as exc:
        lines.append(Line(False, f"the overlay {args.config} does not load in 'prod': {' '.join(str(exc).split())}"))
    else:
        lines.append(Line(True, f"the overlay {args.config} loads in 'prod'"))
        lines += overlay_lines(config) + tracker_lines(config, args.env_file)
        lines += provider_lines(config, args.env_file) + scope_lines(config) + ratio_lines(config)
        lines += data_folder_lines(config, args.v0_data) + disk_lines(config) + track_lines(config)
    lines += v0_run_lines(args.v0_data)
    lines += config_copy_lines(args.v0_config, args.config)
    lines += build_lines(args.clone)
    if args.live:
        with _silenced():
            lines += live_lines(args.env_file) + key_lines(args.env_file)

    for line in lines:
        print(f"{'✓' if line.ok else '✗'} {line.text}")
    return 0 if all(line.ok for line in lines) else 1


if __name__ == "__main__":
    sys.exit(main())
