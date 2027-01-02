"""What the preprod's settings hold that production's do not, key by key, and their carrying on the day.

Run with v1's venv (docs/reference/operations.md, « The day », step D3b)::

    ~/deploy/torrentmate-app-venv/bin/python scripts/switchover_settings.py
    … scripts/switchover_settings.py --take tracker.providers.c411.cross_seed --leave acquire.freeleech_only_trackers
    … scripts/switchover_settings.py --apply --day 2026-12-30
    … scripts/switchover_settings.py --verify --leave tracker.providers.c411.cross_seed

Without ``--apply`` it reads and writes nothing. Each key whose value differs between the two overlays is one of:

- ``stays``: it says which environment this is (disks, folders, port, client's scope, alerts); never carried;
- ``carried``: a setting; the ones the operator set in the interface are marked, read from the overlay's git history;
- ``asked``: it spends or publishes on a tracker account; carried only when ``--take`` names it;
- ``derived``: production's own value of what RWK, carried on, cannot go without and the preprod's cannot give:
  its ratio tag (``rwk-prod``) and its folder (``rwk``, beside production's download folder), each written only
  where production names none. The folder is made by hand: the preflight says while it is absent;
- ``retired``: a tracker the engine has no client for, or a key it reads no more (the former size ceiling, whose three
  successors have their values in the code); never carried.

Production's genre table may still hold the TVDB numbers ``config.example/`` seeded at first, which are not TVDB's
(``conf/genre_table.py``). ``--apply`` corrects it in production's own file, each line shown first as ``corrected``; a
line production holds that is not the right table's is a person's, and the preprod's never replaces it.

``--leave KEY`` keeps production's value of one key; a prefix names every key under it. It then checks production's
secrets file by name: what the resulting settings need, present or missing. No value of it is ever printed.

A file the preprod's overlay has and production's does not, one a later release added, is made in production and
listed in its ``config.json5``.

``--apply`` writes production's overlay and adds the missing names it can take from the preprod's secrets file (a
tracker account is the same in every environment). It replaces a name production already holds in one case alone: a key
the preprod had renewed since production's file was copied from v0's (``TRAKT_CLIENT_ID``, which Trakt refuses in its
former value). v0 reads its own secrets file and is not touched. It is refused
unless ``--day`` is today in Paris, v0's apps are out of PM2 with no run in progress, and v1's are not running. The
result is validated as production loads it BEFORE anything is written; the files replaced are kept in
``<config-prod>/.backups/switchover-<stamp>/`` and ``<secrets file>.bak-<stamp>``, and the overlay is committed.

``--verify``, once applied and with the same ``--take`` and ``--leave``, reads back every key that was to be carried:
the list is made anew from the files kept in ``.backups/``, never taken from what ``--apply`` said. One line a key, and
one for c411's ``account_min_ratio`` as production will load it.

Exit status 0, or 1 when something is missing or refused.
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Collection, Iterator, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, Final, NamedTuple
from zoneinfo import ZoneInfo

import json5
from dotenv import dotenv_values

from personalscraper.api._activation import PROVIDER_CREDS, PROVIDER_OPTIONAL_SECRETS
from personalscraper.app.reprise.plan import check_pipeline_stopped
from personalscraper.app.reprise.refusals import RepriseRefused
from personalscraper.conf.config_git import commit_config_dir
from personalscraper.conf.environment import ENV_VAR, Environment
from personalscraper.conf.envfile import write_env_keys
from personalscraper.conf.genre_table import SHIPPED_TVDB_TABLE, renumbered
from personalscraper.conf.ids import ANIME
from personalscraper.conf.json5_edit import Json5EditRefused, edit_json5
from personalscraper.conf.loader import load_json5_file, validate_candidate
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.config import Config
from personalscraper.core.tags import RATIO_TAG_PREFIX
from personalscraper.io_utils import atomic_write_text

#: Absent from an overlay, told apart from ``null``.
ABSENT: Final = object()

#: The keys that say which environment an overlay is.
_ENVIRONMENT: Final = (
    "disks",
    "paths",
    "torrent.clients.*.scope",
    "torrent.clients.*.production_scope",
    "rwk.download_dir",
    "web.port",
    "web.plex_forward_url",
    "web.stream_key",
    "notify",
)
#: The leaves that act on a tracker account by themselves once true.
_ASKED: Final = ("cross_seed", "accepts_uploads")
#: What names the preprod inside a value: such a value is never production's.
_PREPROD_MARKS: Final = ("tm-preprod", "-staging", "tm-dev")
#: The overlay's master file, which lists the others.
_MASTER: Final = "config.json5"
#: What a file production does not have yet is edited from, and what is kept of it.
_NO_FILE: Final = "{}\n"
#: The lines of the TVDB genre table.
_GENRES: Final = "genre_mapping.tvdb"
#: TVDB's « Anime », whose line was first shipped naming ``anime``.
_ANIME_GENRE: Final = "27"
#: The names v1's production needs whatever its settings (scripts/release_preflight.py holds the first five).
_ALWAYS: Final = ("FCM_SERVICE_ACCOUNT_FILE", "PLEX_TOKEN_KEYS", "PLEX_URL", "PLEX_TOKEN")

#: The keys renewed on the preprod since production's file was copied: its value there is the one that works.
_RENEWED: Final = ("TRAKT_CLIENT_ID",)

_V1_APPS: Final = ("torrentmate-app", "torrentmate-supervisor")


class Refused(Exception):
    """Nothing was written. The message names keys and files, never a secret."""


class Difference(NamedTuple):
    """One key the two overlays hold differently.

    Attributes:
        key: Its dotted path.
        kind: ``stays``, ``carried``, ``asked``, ``derived`` or ``retired``.
        staging: The preprod's value, or ``ABSENT``.
        prod: Production's, or ``ABSENT``.
        file: The overlay file it goes in.
        by_hand: The operator set it in the interface.
    """

    key: str
    kind: str
    staging: Any
    prod: Any
    file: str
    by_hand: bool


def leaves(value: Any, prefix: str = "") -> Iterator[tuple[str, Any]]:
    """Walk an overlay down to its values; a list is one value.

    Args:
        value: The overlay, or a part of it.
        prefix: The path so far.

    Yields:
        Each dotted path and its value; an empty object is a value too.
    """
    if isinstance(value, dict) and value:
        for key, inner in value.items():
            yield from leaves(inner, f"{prefix}.{key}" if prefix else key)
    else:
        yield prefix, value


def read_overlay(config_dir: Path, former: Path | None = None) -> tuple[dict[str, Any], dict[str, str]]:
    """Read an overlay's files as they are written, without loading them as an environment.

    Args:
        config_dir: The overlay.
        former: A folder whose files are read in place of the overlay's of the same name.

    Returns:
        Each value by its dotted path, and the file each top-level key is in.

    Raises:
        Refused: It holds a ``local.json5``, which would win over whatever is written.
    """
    if (config_dir / "local.json5").exists():
        raise Refused(f"{config_dir}/local.json5 wins over the other files: fold it into them first")
    files: dict[str, str] = {}
    held: dict[str, Any] = {}

    def load(name: str) -> dict[str, Any]:
        """Load one file, the former one when it was kept."""
        kept = former is not None and (former / name).is_file()
        return load_json5_file((former if kept and former else config_dir) / name)

    for name in [_MASTER, *load(_MASTER).get("overlays", [])]:
        for key, value in load(name).items():
            if key != "overlays":
                held[key], files[key] = value, name
    return dict(leaves(held)), files


def set_by_hand(config_dir: Path) -> set[str]:
    """List the keys the operator last changed in the interface, from the overlay's git history.

    Args:
        config_dir: The overlay, whose interface edits are commits saying ``(web-UI)``.

    Returns:
        Their dotted paths; empty when it has no history.
    """

    def git(*args: str) -> str:
        """Run one read-only git command there; empty when it fails."""
        command = ["git", "-C", str(config_dir), *args]
        env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0"}
        return subprocess.run(command, capture_output=True, text=True, check=False, timeout=60, env=env).stdout

    def at(commit: str, name: str) -> dict[str, Any]:
        """Read a file as one commit held it; empty when it did not."""
        text = git("show", f"{commit}:{name}")
        return dict(leaves(json5.loads(text))) if text else {}

    keys: set[str] = set()
    for commit in git("log", "--fixed-strings", "--grep=(web-UI)", "--format=%H").split():
        for name in git("show", "--format=", "--name-only", commit).split():
            if name.endswith(".json5"):
                before, after = at(f"{commit}^", name), at(commit, name)
                keys |= {key for key in before.keys() | after.keys() if before.get(key) != after.get(key)}
    return keys


def _under(key: str, prefix: str) -> bool:
    """Say whether a key is a prefix's, ``*`` standing for one part.

    Args:
        key: The dotted path.
        prefix: The prefix.

    Returns:
        Whether it is that key or one under it.
    """
    parts, wanted = key.split("."), prefix.split(".")
    return len(parts) >= len(wanted) and all(w in ("*", p) for p, w in zip(parts, wanted, strict=False))


def genre_corrections(prod_dir: Path, former: Path | None = None) -> tuple[str, dict[str, tuple[Any, Any]]]:
    """Name the lines of production's genre table the former TVDB numbers make wrong.

    Args:
        prod_dir: Production's overlay.
        former: The files kept before the day's write, to read it as it was.

    Returns:
        The file holding the table, and each wrong key with what it says and what it is to say (``ABSENT`` for no
        line); empty when the table is right.
    """
    _, files = read_overlay(prod_dir, former)
    name = files.get("genre_mapping")
    if name is None:
        return "", {}
    kept = former is not None and (former / name).is_file()
    # The file's own text: ``load_json5_file`` already reads the former numbers as the right ones.
    held = json5.loads((former if kept and former else prod_dir).joinpath(name).read_text(encoding="utf-8"))
    right, misnumbered = renumbered(held)
    if not misnumbered:
        return name, {}
    was, becomes = dict(leaves(held)), dict(leaves(right))
    return name, {
        key: (was.get(key, ABSENT), becomes.get(key, ABSENT))
        for key in sorted(was.keys() | becomes.keys())
        if was.get(key, ABSENT) != becomes.get(key, ABSENT)
    }


def _persons_genre_line(key: str, prod: Mapping[str, Any]) -> bool:
    """Whether production's line of the genre table is one a person chose: not what the right table gives.

    Args:
        key: The dotted path.
        prod: Production's values, as they apply.

    Returns:
        Whether it is; never for another key, nor for an overlay with no table.
    """
    table, _, genre = key.rpartition(".")
    if table != _GENRES or not any(one.startswith(f"{_GENRES}.") for one in prod):
        return False
    # What was shipped for « Anime » before it became one with the animated series was chosen by nobody.
    if (genre, prod.get(key)) == (_ANIME_GENRE, ANIME):
        return False
    return prod.get(key) != SHIPPED_TVDB_TABLE.get(genre)


def kind_of(key: str, staging: Any) -> str:
    """Say what is to be done of a key that differs.

    Args:
        key: The dotted path.
        staging: The preprod's value, or ``ABSENT``.

    Returns:
        ``stays``, ``carried``, ``asked`` or ``retired``.
    """
    parts = key.split(".")
    if any(_under(key, prefix) for prefix in _ENVIRONMENT):
        return "stays"
    if staging is not ABSENT and any(mark in json.dumps(staging) for mark in _PREPROD_MARKS):
        return "stays"
    if parts[:2] == ["tracker", "providers"] and parts[2] not in PROVIDER_CREDS:
        return "retired"
    if parts[0] == "acquire" and parts[-1] in AcquireConfig.retired_keys:
        return "retired"
    return "asked" if parts[-1] in _ASKED and staging is True else "carried"


def differences(staging_dir: Path, prod_dir: Path, former: Path | None = None) -> list[Difference]:
    """Compare the two overlays.

    Args:
        staging_dir: The preprod's.
        prod_dir: Production's.
        former: The files of production's kept before the day's write, to compare it as it was.

    Returns:
        One entry per key that differs, sorted.
    """
    staging, staging_files = read_overlay(staging_dir)
    prod, prod_files = read_overlay(prod_dir, former)
    by_hand = set_by_hand(staging_dir)
    found = []
    for key in sorted(staging.keys() | prod.keys()):
        ours, theirs = staging.get(key, ABSENT), prod.get(key, ABSENT)
        # An empty object on one side, its keys on the other: the keys say it.
        if ours == theirs or (ours is ABSENT and theirs == {}) or (theirs is ABSENT and ours == {}):
            continue
        top = key.partition(".")[0]
        file = prod_files.get(top) or staging_files[top]
        kind = "stays" if _persons_genre_line(key, prod) else kind_of(key, ours)
        found.append(Difference(key, kind, ours, theirs, file, key in by_hand))
    return _with_ratio_place(found, staging, prod, {**staging_files, **prod_files})


def _with_ratio_place(
    found: list[Difference], staging: Mapping[str, Any], prod: Mapping[str, Any], files: Mapping[str, str]
) -> list[Difference]:
    """Give production its own ratio tag and folder where RWK, on in the preprod, would find neither.

    Args:
        found: What differs.
        staging: The preprod's values.
        prod: Production's.
        files: The overlay file of each top-level key, production's first.

    Returns:
        What differs, the derived values in place of any entry of the same key.
    """
    if staging.get("rwk.mode", "off") == "off":
        return found
    wanted: dict[str, str] = {}
    scope = f"torrent.clients.{prod.get('torrent.active')}.production_scope."
    if any(key.startswith(scope) for key in prod) and not prod.get(f"{scope}ratio_tag"):
        wanted[f"{scope}ratio_tag"] = f"{RATIO_TAG_PREFIX}{Environment.PROD.value}"
    complete = prod.get("paths.torrent_complete_dir")
    if complete and not prod.get("rwk.download_dir"):
        # Beside the download folder, never in it: no ingest and no sort reads it.
        wanted["rwk.download_dir"] = str(Path(complete).parent / "rwk")
    derived = [
        Difference(key, "derived", value, prod.get(key, ABSENT), files[key.partition(".")[0]], False)
        for key, value in wanted.items()
    ]
    return sorted([*(one for one in found if one.key not in wanted), *derived], key=lambda one: one.key)


def candidate(prod_dir: Path, chosen: Sequence[Difference], corrected: str = "") -> dict[str, dict[str, Any]]:
    """Make production's files hold the values carried, in memory.

    Args:
        prod_dir: Production's overlay.
        chosen: What is carried.
        corrected: The file whose genre table is corrected, or nothing.

    Returns:
        Each file that changes, whole; one production does not have yet starts empty.
    """
    # Loaded as it applies, so a corrected file is one that is only written back.
    files: dict[str, dict[str, Any]] = {corrected: load_json5_file(prod_dir / corrected)} if corrected else {}
    for one in chosen:
        if one.file not in files:
            path = prod_dir / one.file
            files[one.file] = load_json5_file(path) if path.is_file() else {}
        values = files[one.file]
        *parents, leaf = one.key.split(".")
        for part in parents:
            if not isinstance(values.get(part), dict):
                values[part] = {}
            values = values[part]
        if one.staging is ABSENT:
            values.pop(leaf, None)
        else:
            values[leaf] = copy.deepcopy(one.staging)
    return files


def undeclared(prod_dir: Path, files: Mapping[str, dict[str, Any]]) -> tuple[str, ...]:
    """Name the files about to be written that production's master file does not list.

    Args:
        prod_dir: Production's overlay.
        files: The files that change.

    Returns:
        Their names: a release added them, and production's overlay was copied before it.
    """
    declared = load_json5_file(prod_dir / _MASTER).get("overlays", [])
    return tuple(name for name in files if name != _MASTER and name not in declared)


def declaring(prod_dir: Path, names: Sequence[str]) -> dict[str, Any]:
    """Make production's master file list some more files, in memory.

    Args:
        prod_dir: Production's overlay.
        names: The files to list.

    Returns:
        The master file, whole.
    """
    master = load_json5_file(prod_dir / _MASTER)
    return {**master, "overlays": [*master.get("overlays", []), *names]}


def secret_state(config: Config, held: Mapping[str, str | None]) -> tuple[list[str], list[str]]:
    """Name what production's settings need of its secrets file and do not find.

    Args:
        config: The settings, with what is carried.
        held: The secrets file.

    Returns:
        The names without which a service is off or the boot fails, and those that only close one act
        (publishing on a tracker).
    """
    trackers = [name for name, entry in config.tracker.providers.items() if entry.enabled]
    sources = {name for chain in config.providers.model_dump().values() if isinstance(chain, dict) for name in chain}
    services = [*trackers, *sorted(sources), config.torrent.active]
    services += [name for name, entry in config.notify.model_dump().items() if (entry or {}).get("enabled")]
    needed = [*_ALWAYS, *(key for name in services for key in PROVIDER_CREDS.get(name, []))]
    optional = [key for name in trackers for key in PROVIDER_OPTIONAL_SECRETS.get(name, [])]
    missing = [key for key in dict.fromkeys(needed) if not held.get(key)]
    return missing, [key for key in dict.fromkeys(optional) if not held.get(key)]


def _shown(value: Any, other: Any) -> str:
    """Write a setting on one line, long ones cut; of two lists, only what the other does not hold.

    Args:
        value: The value, or ``ABSENT``.
        other: What the other overlay holds.

    Returns:
        Its text.
    """
    if isinstance(value, list) and isinstance(other, list) and any(isinstance(item, dict) for item in value):
        value = [item for item in value if item not in other]
    text = "absent" if value is ABSENT else json.dumps(value, ensure_ascii=False)
    return text if len(text) <= 100 else f"{text[:97]}…"


def check_day(day: str | None, v0_data: Path) -> None:
    """Refuse outside the day, or while anything of either version runs.

    Args:
        day: What ``--day`` said.
        v0_data: v0's data folder.

    Raises:
        Refused: The date is not today's, v0 is held by PM2 or runs, or v1 runs.
    """
    today = datetime.now(ZoneInfo("Europe/Paris")).date().isoformat()
    if day != today:
        raise Refused(f"--apply is for the day of the switchover alone: --day must be today's date, {today}")
    try:
        check_pipeline_stopped(v0_data, writes_source=True)
    except RepriseRefused as exc:
        said = ", ".join([exc.code.value, *(str(value) for value in exc.params.values())])
        raise Refused(f"v0 is not stopped: {said}") from exc
    done = subprocess.run(["pm2", "jlist"], capture_output=True, text=True, check=False, timeout=30)
    try:
        apps = {app["name"]: app["pm2_env"]["status"] for app in json.loads(done.stdout)}
    except (ValueError, KeyError, TypeError) as exc:
        raise Refused("PM2 cannot be read") from exc
    if running := [name for name in _V1_APPS if apps.get(name, "stopped") != "stopped"]:
        raise Refused(f"{', '.join(running)} runs and has read its settings: stop it first")


def written_today(prod_dir: Path) -> set[str]:
    """The overlay files a run of today rewrote, by the copies it kept of them.

    Args:
        prod_dir: Production's overlay.

    Returns:
        Their names.
    """
    today = datetime.now(ZoneInfo("Europe/Paris")).strftime("%Y%m%d")
    return {one.name for one in (prod_dir / ".backups").glob(f"switchover-{today}-*/*")}


def write(prod_dir: Path, env_file: Path, files: Mapping[str, dict[str, Any]], names: Mapping[str, str]) -> list[Path]:
    """Write the overlay's files and the missing names, after a copy of each file.

    Args:
        prod_dir: Production's overlay.
        env_file: Its secrets file.
        files: Each overlay file that changes, whole.
        names: The names to add to the secrets file, or to replace there, with their values.

    Returns:
        The copies made.

    Raises:
        Refused: The overlay is written but git did not commit it.
    """
    stamp = datetime.now(ZoneInfo("Europe/Paris")).strftime("%Y%m%d-%H%M%S")
    kept: list[Path] = []
    # Every edit is made before the first write: one that cannot be made leaves everything as it was.
    edits = {}
    # The master file comes last in ``files``: it never lists a file that is not written yet.
    for name, values in files.items():
        path = prod_dir / name
        text = path.read_text(encoding="utf-8") if path.is_file() else _NO_FILE
        gone = dict(leaves(json5.loads(text))).keys() - dict(leaves(values)).keys()
        edits[name] = edit_json5(text, values, removed=[tuple(key.split(".")) for key in gone]).text
    if edits:
        backups = prod_dir / ".backups" / f"switchover-{stamp}"
        backups.mkdir(mode=0o700, parents=True)
        mode = (prod_dir / _MASTER).stat().st_mode & 0o777
        for name in edits:
            # A new file is kept empty: putting the kept files back leaves it saying nothing.
            if (prod_dir / name).is_file():
                kept.append(Path(shutil.copy2(prod_dir / name, backups / name)))
            else:
                (backups / name).write_text(_NO_FILE, encoding="utf-8")
                kept.append(backups / name)
        for name, text in edits.items():
            path = prod_dir / name
            atomic_write_text(path, text, mode=path.stat().st_mode & 0o777 if path.is_file() else mode)
    if names:
        copy_of = env_file.with_name(f"{env_file.name}.bak-{stamp}")
        kept.append(Path(shutil.copy2(env_file, copy_of)))
        copy_of.chmod(0o600)
        write_env_keys(dict(names), env_file)
    # A run cut before its commit left its files written: this one commits them with its own.
    changed = sorted({*edits, *written_today(prod_dir)})
    if changed and not commit_config_dir(prod_dir, "switchover: the preprod's settings carried", changed):
        raise Refused(f"the overlay is written, but git did not commit it in {prod_dir}: commit it by hand")
    return kept


def held_alike(staging_dir: Path, prod_dir: Path) -> set[str]:
    """The keys production already holds at the preprod's value: what a run cut midway had written.

    Args:
        staging_dir: The preprod's overlay.
        prod_dir: Production's.

    Returns:
        Their dotted paths.
    """
    staging, _ = read_overlay(staging_dir)
    prod, _ = read_overlay(prod_dir)
    return {key for key, value in staging.items() if prod.get(key, ABSENT) == value}


def chosen_of(
    found: Sequence[Difference], take: Sequence[str], leave: Sequence[str], alike: Collection[str] = ()
) -> list[Difference]:
    """Say what is carried of what differs.

    Args:
        found: What differs.
        take: The ``--take`` keys.
        leave: The ``--leave`` keys.
        alike: The keys both overlays hold alike (:func:`held_alike`): a ``--take`` of one is already done.

    Returns:
        What is carried.

    Raises:
        Refused: A key named takes or leaves nothing.
    """
    differs = [one.key for one in found]
    # The day's command is written once and run again after a cut: what it took is then in production already.
    for key, known in [*((one, [*differs, *alike]) for one in take), *((one, differs) for one in leave)]:
        if not any(_under(other, key) for other in known):
            raise Refused(f"{key} names no key that differs")
    ratio_left = any(_under("rwk.mode", key) for key in leave)
    return [
        one
        for one in found
        if not any(_under(one.key, key) for key in leave)
        and (
            one.kind == "carried"
            or (one.kind == "derived" and not ratio_left)
            or (one.kind == "asked" and any(_under(one.key, key) for key in take))
        )
    ]


def renewed(prod_env: Mapping[str, str | None], staging_env: Mapping[str, str | None]) -> dict[str, str]:
    """The renewed keys production's secrets file does not hold as the preprod's does.

    Args:
        prod_env: Production's secrets file.
        staging_env: The preprod's.

    Returns:
        Each name and the preprod's value; none the preprod's file lacks.
    """
    return {key: value for key in _RENEWED if (value := staging_env.get(key)) and value != prod_env.get(key)}


def verify(args: argparse.Namespace) -> int:
    """Read back, in production's files, each key the day was to carry.

    Args:
        args: The command line.

    Returns:
        0 when every one is there, else 1.

    Raises:
        Refused: No write of the day was kept, or the overlay does not load.
    """
    kept = sorted((args.prod / ".backups").glob("switchover-*"))
    if not kept:
        raise Refused(f"{args.prod}/.backups keeps no file of the day: --apply was not run")
    # The oldest of the day: a second --apply keeps files the first had already written.
    of_the_day = [one for one in kept if one.name[:19] == kept[-1].name[:19]]
    former = differences(args.staging, args.prod, of_the_day[0])
    carried = chosen_of(former, args.take, args.leave, held_alike(args.staging, args.prod))
    now, _ = read_overlay(args.prod)
    _, corrections = genre_corrections(args.prod, of_the_day[0])
    name, left = genre_corrections(args.prod)
    written = dict(leaves(json5.loads((args.prod / name).read_text(encoding="utf-8")))) if name else {}
    wrong = 0
    for one in carried:
        read = now.get(one.key, ABSENT)
        ok = read == one.staging
        wrong += not ok
        wanted = "" if ok else f", expected {_shown(one.staging, read)}"
        # Read back as carried, a list has nothing of its own to show against the preprod's: production's former one tells.
        print(f"{'✓' if ok else '✗'} {one.key}: {_shown(read, one.prod if ok else one.staging)}{wanted}")
    print(f"{len(carried) - wrong} of {len(carried)} keys carried are in {args.prod}")
    # A line also carried from the preprod has been read back above.
    for key in sorted((corrections.keys() | left.keys()) - {one.key for one in carried}):
        wanted = left[key][1] if key in left else corrections[key][1]
        read = written.get(key, ABSENT)
        ok = read == wanted
        wrong += not ok
        expected = "" if ok else f", expected {_shown(wanted, read)}"
        print(f"{'✓' if ok else '✗'} {key}: {_shown(read, wanted)}{expected}")

    config, _ = validate_candidate(args.prod, {})
    c411 = config.tracker.providers.get("c411")
    floor = c411.economy.account_min_ratio if c411 is not None and c411.economy is not None else None
    ok = floor is not None
    wrong += not ok
    lost = " — nothing says when the account nears the ratio at which c411 closes downloads"
    print(f"{'✓' if ok else '✗'} production loads c411's account_min_ratio: {floor}{'' if ok else lost}")

    prod_env = dotenv_values(args.prod_env)
    missing, _ = secret_state(config, prod_env)
    missing += [f"{key} (not the renewed one)" for key in renewed(prod_env, dotenv_values(args.staging_env))]
    for key in missing:
        print(f"✗ secrets file: {key}")
    if not missing:
        print("✓ the secrets file holds every name these settings need, the renewed ones included")
    return 1 if wrong or missing else 0


def main(argv: Sequence[str] | None = None) -> int:
    """Print the differences and the secrets file's state, and carry them with ``--apply``.

    Args:
        argv: The arguments, ``sys.argv[1:]`` when ``None``.

    Returns:
        0, or 1 when a needed name is missing or the run was refused.
    """
    home = Path.home()
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--staging", type=Path, default=home / ".torrentmate" / "config-staging")
    parser.add_argument("--prod", type=Path, default=home / ".torrentmate" / "config-prod")
    parser.add_argument("--staging-env", type=Path, default=home / ".torrentmate" / ".env-staging")
    parser.add_argument("--prod-env", type=Path, default=home / ".torrentmate" / ".env-prod")
    parser.add_argument("--v0-data", type=Path, default=home / "dev" / "PersonalScraper" / ".data")
    parser.add_argument("--take", action="append", default=[], metavar="KEY", help="carry a key that is asked")
    parser.add_argument("--leave", action="append", default=[], metavar="KEY", help="keep production's value")
    parser.add_argument("--apply", action="store_true", help="write; refused outside the day")
    parser.add_argument("--verify", action="store_true", help="read back what the day carried")
    parser.add_argument("--day", help="the day of the switchover, YYYY-MM-DD: today's date")
    args = parser.parse_args(argv)
    os.environ[ENV_VAR] = Environment.PROD.value
    try:
        if args.verify:
            if args.apply:
                raise Refused("--verify reads what --apply wrote: run it after, alone")
            return verify(args)
        found = differences(args.staging, args.prod)
        chosen = chosen_of(found, args.take, args.leave, held_alike(args.staging, args.prod))
        for one in found:
            mark = "→" if one in chosen else " "
            hand = ", set in the interface" if one.by_hand else ""
            print(
                f"{mark} [{one.kind}{hand}] {one.key}: {_shown(one.prod, one.staging)} ⇐ {_shown(one.staging, one.prod)}"
            )
        name, corrections = genre_corrections(args.prod)
        for key, (was, becomes) in corrections.items():
            print(f"→ [corrected] {key}: {_shown(was, becomes)} ⇐ {_shown(becomes, was)}")
        files = candidate(args.prod, chosen, name if corrections else "")
        new = undeclared(args.prod, files)
        config, _ = validate_candidate(args.prod, files, extra_overlays=new)
        if new:
            files[_MASTER] = declaring(args.prod, new)
        print(f"{len(chosen)} keys to carry into {len(files)} files; the result loads as production")

        prod_env, staging_env = dotenv_values(args.prod_env), dotenv_values(args.staging_env)
        missing, closed = secret_state(config, prod_env)
        # The settings' own trackers and sources alone: what identifies an environment is never copied.
        shared = {
            key for table in (PROVIDER_CREDS, PROVIDER_OPTIONAL_SECRETS) for keys in table.values() for key in keys
        }
        added = {key: staging_env[key] or "" for key in [*missing, *closed] if key in shared and staging_env.get(key)}
        changed = {key: value for key, value in renewed(prod_env, staging_env).items() if key not in missing}
        for key in changed:
            print(f"→ secrets file: {key} is not the preprod's, renewed since — --apply replaces it")
        for key in missing:
            where = "the preprod's file holds it, --apply adds it" if key in added else "the operator gives it"
            print(f"✗ secrets file: {key} is missing — {where}")
        for key in closed:
            where = "the preprod's file holds it, --apply adds it" if key in added else "publishing there stays closed"
            print(f"  secrets file: {key} is absent — {where}")
        account = Path(prod_env.get("FCM_SERVICE_ACCOUNT_FILE") or "/absent").expanduser()
        if not account.is_file():
            missing.append("the push channel's service account")
            print("✗ the file FCM_SERVICE_ACCOUNT_FILE names does not exist")
        if not missing:
            print("✓ the secrets file holds every name these settings need")
        if not args.apply:
            print("Read only: nothing was written.")
            return 1 if missing else 0

        check_day(args.day, args.v0_data)
        if left := [name for name in missing if name not in added]:
            raise Refused(f"missing, and not in the preprod's file: {', '.join(left)}")
        for path in write(args.prod, args.prod_env, files, {**added, **changed}):
            print(f"kept: {path}")
        print(
            f"Written: {len(files)} files of {args.prod}, {len(added)} names added to {args.prod_env}, "
            f"{len(changed)} replaced."
        )
    except (Refused, OSError, ValueError, Json5EditRefused) as refused:
        print(f"REFUSED: {refused}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
