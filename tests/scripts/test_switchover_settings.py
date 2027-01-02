"""Tests for `scripts/switchover_settings.py`: what is carried to production, what is not, and when it may be written.

Two invented overlays, git repositories with JSON5 files and comments, and two invented secrets files, all under
``tmp_path``. PM2 is a fake; no real overlay is ever read.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, tzinfo
from pathlib import Path
from types import ModuleType, SimpleNamespace
from zoneinfo import ZoneInfo

import json5
import pytest

from personalscraper.conf import ids as CID
from tests.fixtures.config import CANONICAL_STAGING_DIRS

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "switchover_settings.py"
#: The day of the switchover, as these tests set the script's clock: a run that crosses midnight changes nothing.
_NOW = datetime(2027, 1, 4, 10, 0, tzinfo=ZoneInfo("Europe/Paris"))
_TODAY = _NOW.date().isoformat()

_STAGING_TRACKER = """{
  // the preprod's own words
  tracker: {
    providers: {
      lacale: { enabled: false },
      c411: {
        enabled: true, cross_seed: true, accepts_uploads: true,
        economy: { target_ratio: 2.0, min_seed_time: "72h", account_min_ratio: 0.8 },
      },
      v3x: { enabled: true, cross_seed: false },
    },
    priority: ["c411", "v3x"],
  },
}
"""
_PROD_TRACKER = """{
  // production's own words
  tracker: {
    providers: {
      // kept as it is
      c411: { enabled: true, cross_seed: false, economy: { target_ratio: 2.0, min_seed_time: "72h", min_ratio: 1.0 } },
    },
    priority: ["c411"],
  },
}
"""


def _git(cwd: Path, *args: str) -> str:
    """Run git with an identity of its own.

    Args:
        cwd: The repository.
        *args: The arguments.

    Returns:
        Its output.
    """
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env |= {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
    named = ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args]
    return subprocess.run(named, cwd=cwd, env=env, check=True, capture_output=True, text=True).stdout


class Machine:
    """The two overlays, the two secrets files, and the script run over them."""

    def __init__(self, root: Path, module: ModuleType) -> None:
        """Lay them out.

        Args:
            root: The test's directory.
            module: The script.
        """
        self.module = module
        self.staging, self.prod = root / "config-staging", root / "config-prod"
        self.staging_env, self.prod_env = root / ".env-staging", root / ".env-prod"
        self.v0_data = root / "v0-data"
        self.v0_data.mkdir()
        account = root / "account.json"
        account.write_text("{}", encoding="utf-8")
        for folder, environment, tracker in (
            (self.staging, "staging", _STAGING_TRACKER),
            (self.prod, "prod", _PROD_TRACKER),
        ):
            data = root / f"data-{environment}"
            for made in (folder, data, root / environment):
                made.mkdir()
            (data / ".tm-environment").write_text(f"{environment}\n", encoding="utf-8")
            base = {
                "overlays": ["tracker.json5", "acquire.json5"],
                "paths": {
                    "torrent_complete_dir": str(root / environment / "complete"),
                    "staging_dir": str(root / environment),
                    "data_dir": str(data),
                },
                "disks": [
                    {"id": "disk_1", "path": str(root / environment), "categories": list(CID.BUILTIN_CATEGORY_IDS)}
                ],
                "staging_dirs": [entry.model_dump(mode="json") for entry in CANONICAL_STAGING_DIRS],
                "web": {"port": 8711 if environment == "staging" else 8710},
                "torrent": {
                    "active": "qbittorrent",
                    "clients": {"qbittorrent": {"production_scope": {"sandbox_categories": ["tm-preprod"]}}},
                },
            }
            (folder / "config.json5").write_text(json.dumps(base), encoding="utf-8")
            (folder / "tracker.json5").write_text(tracker, encoding="utf-8")
            (folder / "acquire.json5").write_text('{ acquire: { accepted_audio: ["VF"] } }\n', encoding="utf-8")
            (folder / ".gitignore").write_text(".backups/\n", encoding="utf-8")
            _git(folder, "init", "-q")
            _git(folder, "add", "-A")
            _git(folder, "commit", "-q", "-m", "copied")
            _git(folder, "config", "user.name", "t")
            _git(folder, "config", "user.email", "t@t")
        wanted = '{ acquire: { accepted_audio: ["VF"], max_release_size_gb: 15, max_film_size_gb: 12 } }\n'
        (self.staging / "acquire.json5").write_text(wanted, encoding="utf-8")
        _git(self.staging, "commit", "-q", "-a", "-m", "config_edit: acquire.json5 (web-UI)")
        names = ("PLEX_TOKEN_KEYS", "PLEX_URL", "PLEX_TOKEN", "QBIT_USERNAME", "QBIT_PASSWORD", "TMDB_API_KEY")
        names += ("TVDB_API_KEY", "C411_API_KEY", "OMDB_API_KEY", "TRAKT_CLIENT_ID", "HEALTHCHECK_URL")
        held = [f"FCM_SERVICE_ACCOUNT_FILE={account}", *(f"{name}=planted-prod-{name}" for name in names)]
        self.prod_env.write_text("\n".join(held) + "\n", encoding="utf-8")
        staging = "PLEX_TOKEN=planted-staging\nV3X_API_KEY=planted-v3x\n"
        self.staging_env.write_text(staging, encoding="utf-8")

    def run(self, *extra: str) -> int:
        """Run the script.

        Args:
            *extra: Its arguments.

        Returns:
            The exit status.
        """
        places = {
            "--staging": self.staging,
            "--prod": self.prod,
            "--staging-env": self.staging_env,
            "--prod-env": self.prod_env,
            "--v0-data": self.v0_data,
        }
        return self.module.main([*(str(part) for place in places.items() for part in place), *extra])

    def written(self) -> dict[str, bytes]:
        """Every file of production's overlay, git's aside, and its secrets file."""
        files = [path for path in self.prod.rglob("*") if path.is_file() and ".git" not in path.parts]
        return {str(path): path.read_bytes() for path in [*files, self.prod_env]}


@pytest.fixture
def machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Machine:
    """The two overlays, with v0 and v1 out of PM2."""
    spec = importlib.util.spec_from_file_location("switchover_settings", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "prod")
    _pm2(monkeypatch, {})
    _clock(monkeypatch, module, _NOW)
    return Machine(tmp_path, module)


def _clock(monkeypatch: pytest.MonkeyPatch, module: ModuleType, now: datetime) -> None:
    """Set the script's clock.

    Args:
        monkeypatch: Pytest monkeypatch fixture.
        module: The script.
        now: The instant it reads.
    """

    class _Set(datetime):
        """A clock that stands still."""

        @classmethod
        def now(cls, tz: tzinfo | None = None) -> datetime:  # type: ignore[override]
            """Answer the instant, in the zone asked."""
            return now.astimezone(tz)

    monkeypatch.setattr(module, "datetime", _Set)


def _pm2(monkeypatch: pytest.MonkeyPatch, apps: dict[str, str]) -> None:
    """Make ``pm2 jlist`` answer some apps; every other command runs.

    Args:
        monkeypatch: Pytest monkeypatch fixture.
        apps: Each app's status.
    """
    listing = json.dumps([{"name": name, "pm2_env": {"status": status}} for name, status in apps.items()])
    run = subprocess.run

    def fake(command: list[str], **kwargs: object) -> object:
        if command == ["pm2", "jlist"]:
            return SimpleNamespace(stdout=listing, returncode=0)
        return run(command, **kwargs)  # type: ignore[call-overload]

    monkeypatch.setattr(subprocess, "run", fake)


def test_the_comparison_tells_the_kinds_apart_and_writes_nothing(
    machine: Machine, capsys: pytest.CaptureFixture[str]
) -> None:
    """Paths and port stay, settings are carried, what acts on an account is asked, a dead tracker is retired."""
    before = machine.written()
    assert machine.run() == 1  # V3X_API_KEY is missing
    printed = capsys.readouterr()
    lines = printed.out.splitlines()
    assert "→ [carried, set in the interface] acquire.max_film_size_gb: absent ⇐ 12" in lines
    assert any(line.startswith("  [retired, set in the interface] acquire.max_release_size_gb") for line in lines), (
        lines
    )
    assert "  [stays] web.port: 8710 ⇐ 8711" in lines
    assert any(line.startswith("  [stays] paths.data_dir") for line in lines)
    assert "  [asked] tracker.providers.c411.cross_seed: false ⇐ true" in lines
    assert "  [asked] tracker.providers.c411.accepts_uploads: absent ⇐ true" in lines
    assert "  [retired] tracker.providers.lacale.enabled: absent ⇐ false" in lines
    assert "→ [carried] tracker.providers.c411.economy.min_ratio: 1.0 ⇐ absent" in lines
    assert any("V3X_API_KEY is missing — the preprod's file holds it" in line for line in lines)
    assert "planted" not in printed.out + printed.err
    assert machine.written() == before


def test_the_day_writes_keeps_and_commits(machine: Machine, capsys: pytest.CaptureFixture[str]) -> None:
    """The result is what was printed, production's comments stay, the old files are kept, a second run is empty."""
    before = machine.written()
    assert machine.run("--apply", "--day", _TODAY, "--take", "tracker.providers.c411.cross_seed") == 0
    text = (machine.prod / "tracker.json5").read_text(encoding="utf-8")
    assert "// production's own words" in text and "// kept as it is" in text
    tracker = json5.loads(text)["tracker"]
    assert tracker["priority"] == ["c411", "v3x"]
    assert tracker["providers"] == {
        "c411": {
            "enabled": True,
            "cross_seed": True,
            "economy": {"target_ratio": 2.0, "min_seed_time": "72h", "account_min_ratio": 0.8},
        },
        "v3x": {"enabled": True, "cross_seed": False},
    }
    secrets = machine.prod_env.read_text(encoding="utf-8")
    assert "V3X_API_KEY=planted-v3x" in secrets
    assert "PLEX_TOKEN=planted-prod-PLEX_TOKEN" in secrets and "planted-staging" not in secrets
    assert machine.prod_env.stat().st_mode & 0o777 == 0o600
    (kept,) = (machine.prod / ".backups").iterdir()
    assert (kept / "tracker.json5").read_bytes() == before[str(machine.prod / "tracker.json5")]
    (old_env,) = machine.prod_env.parent.glob(".env-prod.bak-*")
    assert old_env.read_bytes() == before[str(machine.prod_env)]
    assert old_env.stat().st_mode & 0o777 == 0o600
    assert _git(machine.prod, "status", "--porcelain") == ""
    assert "switchover" in _git(machine.prod, "log", "-1", "--format=%s")
    capsys.readouterr()
    assert machine.run() == 0
    assert "0 keys to carry" in capsys.readouterr().out


def test_a_file_production_lacks_is_made_declared_and_committed(
    machine: Machine, capsys: pytest.CaptureFixture[str]
) -> None:
    """A setting whose file only the preprod has (a later release added it) makes that file in production."""
    master = json.loads((machine.staging / "config.json5").read_text(encoding="utf-8"))
    master["overlays"].append("playback.json5")
    (machine.staging / "config.json5").write_text(json.dumps(master), encoding="utf-8")
    (machine.staging / "playback.json5").write_text("{ playback: { record: false } }\n", encoding="utf-8")
    assert machine.run("--apply", "--day", _TODAY) == 0, capsys.readouterr().err
    declared = json5.loads((machine.prod / "config.json5").read_text(encoding="utf-8"))["overlays"]
    assert declared == ["tracker.json5", "acquire.json5", "playback.json5"]
    assert json5.loads((machine.prod / "playback.json5").read_text(encoding="utf-8")) == {"playback": {"record": False}}
    assert _git(machine.prod, "status", "--porcelain") == ""
    capsys.readouterr()
    assert machine.run("--verify") == 0, capsys.readouterr().out
    assert "✓ playback.record: false" in capsys.readouterr().out
    assert machine.run() == 0
    assert "0 keys to carry" in capsys.readouterr().out


def test_a_key_left_keeps_production_s_value(machine: Machine) -> None:
    """``--leave`` holds for a key and for everything under it; a key that names nothing is refused."""
    assert machine.run("--apply", "--day", _TODAY, "--leave", "tracker") == 0
    assert (machine.prod / "tracker.json5").read_text(encoding="utf-8") == _PROD_TRACKER
    assert machine.run("--leave", "tracker.priorty") == 1


@pytest.mark.parametrize("when", ["no day", "another day", "v0 runs", "v1 runs", "local", "a run of v0"])
def test_apply_is_refused_outside_the_day(
    machine: Machine, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], when: str
) -> None:
    """Refused, and not a byte of production changed."""
    arguments = ["--apply", "--day", _TODAY]
    if when == "no day":
        arguments = ["--apply"]
    elif when == "another day":
        arguments = ["--apply", "--day", "2020-01-01"]
    elif when == "v0 runs":
        _pm2(monkeypatch, {"torrentmate-web": "online"})
    elif when == "v1 runs":
        _pm2(monkeypatch, {"torrentmate-app": "online"})
    elif when == "local":
        (machine.prod / "local.json5").write_text("{}", encoding="utf-8")
    else:
        (machine.v0_data / "pipeline.lock").write_text(str(os.getpid()), encoding="utf-8")
        monkeypatch.setattr("personalscraper.app.reprise.plan.is_lock_held", lambda path: True)
    before = machine.written()
    assert machine.run(*arguments) == 1
    assert "REFUSED" in capsys.readouterr().err
    assert machine.written() == before


def test_past_midnight_yesterday_s_date_is_refused_and_the_new_one_written(
    machine: Machine, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The day is Paris's: refused whole a second after midnight, the refusal naming the date to give."""
    midnight = _NOW.replace(hour=0) + timedelta(days=1)
    _clock(monkeypatch, machine.module, midnight.astimezone(ZoneInfo("UTC")))
    before = machine.written()
    assert machine.run("--apply", "--day", _TODAY) == 1
    assert "2027-01-05" in capsys.readouterr().err
    assert machine.written() == before
    assert machine.run("--apply", "--day", "2027-01-05") == 0


def test_settings_that_do_not_load_are_never_written(machine: Machine) -> None:
    """The result is validated whole before the first write."""
    path = machine.staging / "acquire.json5"
    path.write_text('{ acquire: { accepted_audio: "many" } }\n', encoding="utf-8")
    before = machine.written()
    assert machine.run("--apply", "--day", _TODAY) == 1
    assert machine.written() == before


def test_a_name_nobody_holds_stops_the_write(machine: Machine, capsys: pytest.CaptureFixture[str]) -> None:
    """An enabled tracker without its key stops v1 from booting: the operator gives the key first."""
    machine.staging_env.write_text("PLEX_TOKEN=planted-staging\n", encoding="utf-8")
    before = machine.written()
    assert machine.run("--apply", "--day", _TODAY) == 1
    said = capsys.readouterr()
    assert "V3X_API_KEY is missing — the operator gives it" in said.out
    assert "V3X_API_KEY" in said.err
    assert machine.written() == before


def test_the_renewed_trakt_key_replaces_production_s(machine: Machine, capsys: pytest.CaptureFixture[str]) -> None:
    """Trakt refuses the key production's file was copied with: the preprod's goes in, no other name is replaced."""
    with machine.staging_env.open("a", encoding="utf-8") as env:
        env.write("TRAKT_CLIENT_ID=planted-renewed\nOMDB_API_KEY=planted-other\n")
    before = machine.written()
    machine.run()
    said = capsys.readouterr().out
    assert "TRAKT_CLIENT_ID is not the preprod's, renewed since — --apply replaces it" in said
    assert "OMDB_API_KEY" not in said and "planted" not in said
    assert machine.written() == before

    assert machine.run("--apply", "--day", _TODAY) == 0
    said = capsys.readouterr().out
    assert "1 replaced" in said and "planted" not in said
    secrets = machine.prod_env.read_text(encoding="utf-8")
    assert "TRAKT_CLIENT_ID=planted-renewed\n" in secrets and secrets.count("TRAKT_CLIENT_ID=") == 1
    assert "OMDB_API_KEY=planted-prod-OMDB_API_KEY" in secrets
    (old_env,) = machine.prod_env.parent.glob(".env-prod.bak-*")
    assert old_env.read_bytes() == before[str(machine.prod_env)], "the way back is the file as it was"
    machine.run()
    assert "TRAKT_CLIENT_ID" not in capsys.readouterr().out


def test_a_preprod_without_the_renewed_key_replaces_nothing(machine: Machine) -> None:
    """An absent or empty name on the preprod's side never empties production's."""
    with machine.staging_env.open("a", encoding="utf-8") as env:
        env.write("TRAKT_CLIENT_ID=\n")
    assert machine.run("--apply", "--day", _TODAY) == 0
    assert "TRAKT_CLIENT_ID=planted-prod-TRAKT_CLIENT_ID" in machine.prod_env.read_text(encoding="utf-8")


_LEFT = ("--leave", "tracker.priority")


def test_what_was_carried_is_read_back(machine: Machine, capsys: pytest.CaptureFixture[str]) -> None:
    """Each key carried on the day has its line, c411's floor too; what was left is not asked for."""
    assert machine.run("--apply", "--day", _TODAY, *_LEFT) == 0
    capsys.readouterr()
    before = machine.written()
    assert machine.run("--verify", *_LEFT) == 0
    lines = capsys.readouterr().out.splitlines()
    assert "✓ tracker.providers.c411.economy.account_min_ratio: 0.8" in lines
    assert "✓ tracker.providers.c411.economy.min_ratio: absent" in lines
    assert "✓ acquire.max_film_size_gb: 12" in lines
    assert "✓ production loads c411's account_min_ratio: 0.8" in lines
    assert any(line.startswith("5 of 5 keys carried are in") for line in lines), lines
    assert not any("priority" in line for line in lines)
    assert machine.written() == before


@pytest.mark.parametrize("lost", ["a key", "the floor", "a secret", "the renewed key"])
def test_a_key_lost_since_is_said(machine: Machine, capsys: pytest.CaptureFixture[str], lost: str) -> None:
    """What --apply said is not believed: production's files are read."""
    with machine.staging_env.open("a", encoding="utf-8") as env:
        env.write("TRAKT_CLIENT_ID=planted-renewed\n")
    assert machine.run("--apply", "--day", _TODAY, *_LEFT) == 0
    capsys.readouterr()
    tracker, secrets = machine.prod / "tracker.json5", machine.prod_env
    if lost == "a key":
        (machine.prod / "acquire.json5").write_text('{ acquire: { accepted_audio: ["VF"] } }\n', encoding="utf-8")
        expected = "✗ acquire.max_film_size_gb: absent, expected 12"
    elif lost == "the floor":
        text = tracker.read_text(encoding="utf-8")
        assert "account_min_ratio: 0.8" in text.replace('"', "")
        tracker.write_text(re.sub(r',\s*"?account_min_ratio"?: 0\.8', "", text), encoding="utf-8")
        expected = "✗ production loads c411's account_min_ratio: None"
    elif lost == "a secret":
        secrets.write_text(re.sub(r"V3X_API_KEY=.*\n", "", secrets.read_text(encoding="utf-8")), encoding="utf-8")
        expected = "✗ secrets file: V3X_API_KEY"
    else:
        text = secrets.read_text(encoding="utf-8").replace("planted-renewed", "planted-former")
        secrets.write_text(text, encoding="utf-8")
        expected = "✗ secrets file: TRAKT_CLIENT_ID (not the renewed one)"
    assert machine.run("--verify", *_LEFT) == 1
    said = capsys.readouterr().out
    assert expected in said
    assert "planted" not in said


def test_nothing_is_read_back_before_the_day(machine: Machine, capsys: pytest.CaptureFixture[str]) -> None:
    """With no file kept, there is no list to read back: refused, never green."""
    assert machine.run("--verify") == 1
    assert "--apply was not run" in capsys.readouterr().err


#: The TVDB table ``config.example/`` seeded at first: three of its ids are not what it took them for.
_SEEDED = {"27": "anime", "17": "tv_shows_animation", "3": "tv_shows_documentary", "10": "tv_programs"}
_SEEDED |= {"11": "tv_programs", "8": "tv_programs"}


def _genres(folder: Path, table: dict[str, str]) -> None:
    """Give an overlay a categories file holding a TVDB table, and commit it."""
    lines = "".join(f'      "{genre}": "{category}",\n' for genre, category in table.items())
    text = f"{{\n  // the genres\n  genre_mapping: {{\n    tvdb: {{\n{lines}    }},\n  }},\n}}\n"
    (folder / "categories.json5").write_text(text, encoding="utf-8")
    base = json.loads((folder / "config.json5").read_text(encoding="utf-8"))
    base["overlays"] = [*dict.fromkeys([*base["overlays"], "categories.json5"])]
    (folder / "config.json5").write_text(json.dumps(base), encoding="utf-8")
    _git(folder, "add", "-A")
    _git(folder, "commit", "-q", "-m", "genres")


def _tvdb(folder: Path) -> dict[str, str]:
    """The TVDB table an overlay's file holds."""
    return json5.loads((folder / "categories.json5").read_text(encoding="utf-8"))["genre_mapping"]["tvdb"]


def test_the_seeded_genre_table_is_corrected_in_production(
    machine: Machine, capsys: pytest.CaptureFixture[str]
) -> None:
    """Both overlays hold the old numbers: shown, written with the day, read back; comments stay."""
    for folder in (machine.staging, machine.prod):
        _genres(folder, _SEEDED)

    machine.run()
    shown = capsys.readouterr().out

    assert re.search(r"→ \[corrected\] genre_mapping\.tvdb\.3: .*tv_shows_documentary.*tv_programs", shown)
    assert re.search(r"→ \[corrected\] genre_mapping\.tvdb\.13: absent .*tv_shows_documentary", shown)
    assert re.search(r"→ \[corrected\] genre_mapping\.tvdb\.10: .*absent", shown)
    assert _tvdb(machine.prod) == _SEEDED

    assert machine.run("--apply", "--day", _TODAY) == 0

    table = _tvdb(machine.prod)
    assert (table["3"], table["13"], table["4"]) == ("tv_programs", "tv_shows_documentary", "tv_programs")
    assert "10" not in table and "11" not in table
    assert "// the genres" in (machine.prod / "categories.json5").read_text(encoding="utf-8")
    capsys.readouterr()
    assert machine.run("--verify") == 0
    assert "✓ genre_mapping.tvdb.13" in capsys.readouterr().out
    machine.run()
    assert "[corrected]" not in capsys.readouterr().out


def test_a_genre_line_he_changed_is_never_overwritten(machine: Machine) -> None:
    """A line of production's table that is not the seeded one stays, against the preprod's right table too."""
    _genres(machine.staging, _SEEDED)
    _genres(machine.prod, _SEEDED | {"17": "anime", "99": "tv_programs"})

    assert machine.run("--apply", "--day", _TODAY) == 0

    table = _tvdb(machine.prod)
    assert (table["17"], table["99"], table["13"]) == ("anime", "tv_programs", "tv_shows_documentary")
    assert machine.run("--verify") == 0


def test_the_former_anime_line_is_carried(machine: Machine) -> None:
    """The preprod's animated category replaces production's « anime »: the two are one, nobody chose between them."""
    _genres(machine.staging, {"27": "tv_shows_animation", "17": "tv_shows_animation", "13": "tv_shows_documentary"})
    _genres(machine.prod, {"27": "anime", "17": "tv_shows_animation", "13": "tv_shows_documentary"})

    assert machine.run("--apply", "--day", _TODAY) == 0

    assert _tvdb(machine.prod)["27"] == "tv_shows_animation"


def test_a_genre_table_put_back_is_said(machine: Machine, capsys: pytest.CaptureFixture[str]) -> None:
    """``--verify`` reads production's file, not what was said."""
    for folder in (machine.staging, machine.prod):
        _genres(folder, _SEEDED)
    assert machine.run("--apply", "--day", _TODAY) == 0
    _genres(machine.prod, _SEEDED)
    capsys.readouterr()

    assert machine.run("--verify") == 1
    assert "✗ genre_mapping.tvdb.13" in capsys.readouterr().out


def _torrent_of_its_own(folder: Path) -> None:
    """Move an overlay's torrent client to its own file, as the operator's overlays hold it."""
    base = json.loads((folder / "config.json5").read_text(encoding="utf-8"))
    (folder / "torrent.json5").write_text(json.dumps({"torrent": base.pop("torrent")}), encoding="utf-8")
    base["overlays"].append("torrent.json5")
    (folder / "config.json5").write_text(json.dumps(base), encoding="utf-8")


def test_rwk_switched_on_gets_production_s_own_tag_and_folder(
    machine: Machine, capsys: pytest.CaptureFixture[str]
) -> None:
    """The preprod's folder and tag stay its own: without production's, RWK carried on would take nothing."""
    preprod = machine.staging.parent / "staging"
    held = f'{{ acquire: {{ accepted_audio: ["VF"] }}, rwk: {{ mode: "on", download_dir: "{preprod}/rwk" }} }}\n'
    (machine.staging / "acquire.json5").write_text(held, encoding="utf-8")
    _torrent_of_its_own(machine.staging)
    _torrent_of_its_own(machine.prod)
    # His downloads are a folder of their own: not under the staging folder nor a disk.
    downloads = machine.prod.parent / "downloads"
    base = (machine.prod / "config.json5").read_text(encoding="utf-8")
    complete = str(machine.prod.parent / "prod" / "complete")
    (machine.prod / "config.json5").write_text(base.replace(complete, str(downloads / "complete")), encoding="utf-8")
    assert machine.run("--apply", "--day", _TODAY) == 0
    carried = json5.loads((machine.prod / "acquire.json5").read_text(encoding="utf-8"))["rwk"]
    assert carried == {"mode": "on", "download_dir": str(downloads / "rwk")}
    base = json5.loads((machine.prod / "torrent.json5").read_text(encoding="utf-8"))
    assert base["torrent"]["clients"]["qbittorrent"]["production_scope"]["ratio_tag"] == "rwk-prod"
    capsys.readouterr()
    assert machine.run("--verify") == 0, capsys.readouterr().out
    assert "✓ torrent.clients.qbittorrent.production_scope.ratio_tag" in capsys.readouterr().out


def test_rwk_left_writes_no_tag_and_no_folder(machine: Machine) -> None:
    """Left with ``--leave rwk``, production's overlay names neither."""
    held = '{ acquire: { accepted_audio: ["VF"] }, rwk: { mode: "on" } }\n'
    (machine.staging / "acquire.json5").write_text(held, encoding="utf-8")
    _torrent_of_its_own(machine.prod)
    assert machine.run("--apply", "--day", _TODAY, "--leave", "rwk") == 0
    assert "rwk" not in (machine.prod / "acquire.json5").read_text(encoding="utf-8")
    assert "ratio_tag" not in (machine.prod / "torrent.json5").read_text(encoding="utf-8")


def test_a_day_cut_while_it_wrote_the_secrets_is_finished_by_the_same_command(
    machine: Machine, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The overlay is written and not committed, the secrets not completed: the day's command is run again."""
    day = ("--apply", "--day", _TODAY, "--take", "tracker.providers.c411.cross_seed")

    def cut(*_args: object) -> None:
        raise OSError("cut")

    with monkeypatch.context() as patch:
        patch.setattr(machine.module, "write_env_keys", cut)
        assert machine.run(*day) == 1
    assert _git(machine.prod, "status", "--porcelain") != ""
    capsys.readouterr()

    assert machine.run(*day) == 0, capsys.readouterr().err
    assert "V3X_API_KEY=planted-v3x" in machine.prod_env.read_text(encoding="utf-8")
    assert _git(machine.prod, "status", "--porcelain") == ""
    assert machine.run("--verify", "--take", "tracker.providers.c411.cross_seed") == 0, capsys.readouterr().out


def test_a_take_of_a_key_neither_overlay_holds_is_still_refused(machine: Machine) -> None:
    """A mistyped key takes nothing: it is refused, as before."""
    assert machine.run("--take", "tracker.providers.c411.cross_sed") == 1
