"""Tests for `scripts/release_preflight.py`, the day's first step (docs/reference/operations.md, « The day »).

Each test builds an invented, complete production in ``tmp_path`` — v1's clone with its build and
the real ``ecosystem.config.js``, its overlay (a git copy of v0's), its secrets file with a planted
value for every name, a data directory marked ``prod``, v0's overlay and data directory, and a bare
origin carrying ``staging`` — then spoils one thing and reads which line turns red. Plex and Firebase
are fakes; no value of the secrets file may ever appear in what is printed.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from types import ModuleType

import pytest
import requests

from personalscraper.conf import ids as CID
from personalscraper.indexer.db import apply_migrations
from personalscraper.indexer.migrations import MIGRATIONS_DIR
from tests.fixtures.config import CANONICAL_STAGING_DIRS

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "release_preflight.py"

#: The names the secrets file must hold, each with a value that must never be printed.
_SECRETS = {
    "FCM_SERVICE_ACCOUNT_FILE": "/planted/fcm-service-account.json",
    "PLEX_TOKEN_KEYS": "planted-token-keys-value",
    "PLEX_URL": "http://planted-plex-host:32400",
    "PLEX_TOKEN": "planted-plex-token-value",
    "C411_API_KEY": "planted-c411-value",
    "TMDB_API_KEY": "planted-tmdb-value",
    "TVDB_API_KEY": "planted-tvdb-value",
}

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node reads ecosystem.config.js")


def _load() -> ModuleType:
    """Import the script as a module.

    Returns:
        The loaded module.
    """
    spec = importlib.util.spec_from_file_location("release_preflight", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _git(cwd: Path, *args: str) -> str:
    """Run git with an identity of its own.

    Args:
        cwd: The repository.
        *args: The arguments.

    Returns:
        Its output, stripped.
    """
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env |= {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
    env |= {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    return subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True).stdout.strip()


class Production:
    """An invented production, complete."""

    def __init__(self, root: Path) -> None:
        """Lay it out under ``root``.

        Args:
            root: The test's directory.
        """
        self.root = root
        self.home = root / "home"
        torrentmate = self.home / ".torrentmate"
        self.v0_config = torrentmate / "config"
        self.config = torrentmate / "config-prod"
        self.env_file = torrentmate / ".env-prod"
        self.data = torrentmate / "data"
        self.v0_data = self.home / "v0-data"
        self.clone = self.home / "deploy" / "torrentmate-app"
        self.disk = root / "disk1" / "medias"
        for folder in (self.v0_config, self.data, self.v0_data, self.clone, self.disk, root / "staging-dir"):
            folder.mkdir(parents=True)
        (self.data / ".tm-environment").write_text("prod\n", encoding="utf-8")
        self.env_file.write_text("".join(f"{k}={v}\n" for k, v in _SECRETS.items()), encoding="utf-8")

        _git(self.v0_config, "init", "-q", "-b", "main")
        (self.v0_config / "config.json5").write_text("{}\n", encoding="utf-8")
        _git(self.v0_config, "add", "-A")
        _git(self.v0_config, "commit", "-q", "-m", "v0's overlay")
        _git(root, "clone", "-q", str(self.v0_config), str(self.config))
        self.overlay: dict[str, object] = {
            "paths": {
                "torrent_complete_dir": str(root / "complete"),
                "staging_dir": str(root / "staging-dir"),
                "data_dir": str(self.data),
            },
            "disks": [{"id": "disk_1", "path": str(self.disk), "categories": list(CID.BUILTIN_CATEGORY_IDS)}],
            "staging_dirs": [entry.model_dump(mode="json") for entry in CANONICAL_STAGING_DIRS],
            "thresholds": {"min_free_space_staging_gb": 0, "min_free_space_disk_gb": 0},
            "web": {"plex_forward_url": "https://example.org/plex"},
            "push": {
                "fcm": {
                    "web": {
                        "api_key": "public-api-key",
                        "project_id": "public-project",
                        "messaging_sender_id": "1",
                        "app_id": "public-app",
                        "vapid_key": "public-vapid",
                    }
                }
            },
            "pipeline": {"tunnels": {"enabled": True}},
            "schedules": {"enabled": True},
            "providers": {"Searchable": {"tvdb": 1, "tmdb": 2}},
            "torrent": {
                "active": "qbittorrent",
                "clients": {"qbittorrent": {"production_scope": {"sandbox_categories": ["tm-preprod"]}}},
            },
        }
        self.write_overlay()

        origin = root / "origin.git"
        _git(root, "init", "-q", "--bare", str(origin))
        _git(self.clone, "init", "-q", "-b", "prod")
        shutil.copy(ROOT / "ecosystem.config.js", self.clone / "ecosystem.config.js")
        _git(self.clone, "add", "-A")
        _git(self.clone, "commit", "-q", "-m", "the rehearsed commit")
        _git(self.clone, "remote", "add", "origin", str(origin))
        _git(self.clone, "push", "-q", "origin", "HEAD:refs/heads/staging")
        self.sha = _git(self.clone, "rev-parse", "HEAD")
        self.stamp = self.clone / "personalscraper" / "build_stamp" / "BUILD_COMMIT"
        self.stamp.parent.mkdir(parents=True)
        self.stamp.write_text(f"{self.sha}\n", encoding="utf-8")

    def write_overlay(self) -> None:
        """Write the overlay as it now reads, committed like the other."""
        (self.config / "config.json5").write_text(json.dumps(self.overlay), encoding="utf-8")
        _git(self.config, "commit", "-q", "-a", "--allow-empty", "-m", "v1's changes")

    def argv(self, *extra: str) -> list[str]:
        """The command line of a run over this production.

        Args:
            *extra: Arguments added.

        Returns:
            The arguments.
        """
        return [
            "--clone", str(self.clone),
            "--config", str(self.config),
            "--env-file", str(self.env_file),
            "--v0-config", str(self.v0_config),
            "--v0-data", str(self.v0_data),
            *extra,
        ]  # fmt: skip


@pytest.fixture
def production(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Production:
    """A complete production, its disk counted as mounted.

    Args:
        tmp_path: Pytest tmp_path fixture value.
        monkeypatch: Pytest monkeypatch fixture.

    Returns:
        The production.
    """
    built = Production(tmp_path)
    monkeypatch.setenv("HOME", str(built.home))
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "prod")
    return built


@pytest.fixture
def preflight(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    """The script, with a mount check that accepts a folder of the system disk.

    Args:
        monkeypatch: Pytest monkeypatch fixture.

    Returns:
        The module.
    """
    module = _load()
    monkeypatch.setattr(module, "is_mounted", lambda path: Path(path).is_dir())
    monkeypatch.setattr(module.requests, "request", _Providers())
    return module


class _Providers:
    """The metadata providers: each request is kept, and answered by the host it goes to."""

    def __init__(self, **answers: tuple[int, str] | Exception) -> None:
        """Answer 200 everywhere but where the test says.

        Args:
            **answers: By a word of the host, the status and the body, or the error raised.
        """
        self.answers = answers
        self.asked: list[str] = []

    def __call__(self, *, method: str, url: str, timeout: float, **kwargs: object) -> requests.Response:
        """Answer one request.

        Args:
            method: Its method.
            url: Its address.
            timeout: How long it may take.
            **kwargs: What carries the key.

        Returns:
            The answer.

        Raises:
            Exception: The one the test set.
        """
        assert timeout and "planted" in str(kwargs), "the key goes with the request"
        self.asked.append(url)
        said = next((answer for word, answer in self.answers.items() if word in url), (200, "{}"))
        if isinstance(said, Exception):
            raise said
        answer = requests.Response()
        answer.status_code, answer._content = said[0], said[1].encode()
        return answer


def _run(preflight: ModuleType, argv: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, list[str], str]:
    """Run the preflight.

    Args:
        preflight: The module.
        argv: Its arguments.
        capsys: Pytest capture fixture.

    Returns:
        The exit status, the red lines, and everything printed.
    """
    status = preflight.main(argv)
    out, err = capsys.readouterr()
    return status, [line for line in out.splitlines() if line.startswith("✗")], out + err


def _no_value(printed: str) -> None:
    """No value of the secrets file is anywhere in what was printed.

    Args:
        printed: Standard output and error.
    """
    for value in _SECRETS.values():
        assert value not in printed
    assert "planted" not in printed


def test_a_complete_production_is_green(
    production: Production, preflight: ModuleType, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every line green, and the run says nothing of the values."""
    status, red, printed = _run(preflight, production.argv(), capsys)
    assert (status, red) == (0, []), printed
    _no_value(printed)


@pytest.mark.parametrize("read", [True, False])
def test_the_videos_with_no_track_are_counted_and_stop_nothing(
    production: Production, preflight: ModuleType, capsys: pytest.CaptureFixture[str], read: bool
) -> None:
    """Step D7 reads them: the count is said, the day goes on, and nothing is written beside the index."""
    with closing(sqlite3.connect(production.data / "library.db")) as conn:
        apply_migrations(conn, MIGRATIONS_DIR)
        conn.execute("INSERT INTO disk (uuid, label, mount_path, is_mounted) VALUES ('u', 'd', '/d', 1)")
        conn.execute("INSERT INTO path (disk_id, rel_path) VALUES (1, 'films/A')")
        conn.execute(
            "INSERT INTO media_file (path_id, filename, size_bytes, mtime_ns, scan_generation, last_verified_at,"
            " enriched_at) VALUES (1, 'A.avi', 10, 0, 1, 0, 1)"
        )
        if read:
            conn.execute("INSERT INTO media_stream (file_id, idx, kind) VALUES (1, 0, 'video')")
        conn.commit()
    before = sorted(production.data.iterdir())
    status, _, printed = _run(preflight, production.argv(), capsys)
    assert status == 0, printed
    said = "every video of the index has its tracks read" if read else "1 videos of the index have no track read"
    assert f"✓ {said}" in printed
    assert sorted(production.data.iterdir()) == before


@pytest.mark.parametrize("name", sorted(_SECRETS))
@pytest.mark.parametrize("empty", [False, True])
def test_each_missing_name_of_the_secrets_file_is_said(
    production: Production, preflight: ModuleType, capsys: pytest.CaptureFixture[str], name: str, empty: bool
) -> None:
    """A name absent, or present with nothing: its own line, and the others' values unsaid."""
    lines = [f"{k}={v}" for k, v in _SECRETS.items() if k != name] + ([f"{name}="] if empty else [])
    production.env_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    status, red, printed = _run(preflight, production.argv(), capsys)
    assert status == 1
    assert len(red) == 1 and name in red[0], printed
    _no_value(printed)


@pytest.mark.parametrize(
    "name",
    ["TELEGRAM_BOT_TOKEN", "LACALE_API_KEY", "TORR9_PASSKEY", "TR4KER_KEY", "WEB_PASSWORD_HASH", "WEB_JWT_SECRET"],
)
def test_a_name_that_was_not_to_be_copied_is_said(
    production: Production, preflight: ModuleType, capsys: pytest.CaptureFixture[str], name: str
) -> None:
    """The old files' names stay in the old files."""
    with production.env_file.open("a", encoding="utf-8") as env:
        env.write(f"{name}=planted-old-value\n")
    status, red, printed = _run(preflight, production.argv(), capsys)
    assert status == 1
    assert len(red) == 1 and name in red[0], printed
    _no_value(printed)


def test_a_missing_secrets_file_is_said(
    production: Production, preflight: ModuleType, capsys: pytest.CaptureFixture[str]
) -> None:
    """No file at all: said with its path."""
    production.env_file.unlink()
    status, red, _ = _run(preflight, production.argv(), capsys)
    assert status == 1
    assert any(str(production.env_file) in line for line in red)


@pytest.mark.parametrize("app", ["torrentmate-app", "torrentmate-supervisor"])
@pytest.mark.parametrize("name", ["PERSONALSCRAPER_ENV", "PERSONALSCRAPER_CONFIG", "PERSONALSCRAPER_ENV_FILE"])
def test_each_name_missing_from_a_pm2_app_is_said(
    production: Production, preflight: ModuleType, capsys: pytest.CaptureFixture[str], app: str, name: str
) -> None:
    """The two PM2 apps carry their three names."""
    ecosystem = production.clone / "ecosystem.config.js"
    ecosystem.write_text(
        ecosystem.read_text(encoding="utf-8")
        + f"\ndelete module.exports.apps.find((a) => a.name === '{app}').env.{name};\n",
        encoding="utf-8",
    )
    status, red, printed = _run(preflight, production.argv(), capsys)
    assert status == 1
    assert len(red) == 1 and app in red[0] and name in red[0], printed


@pytest.mark.parametrize(
    ("spoil", "said"),
    [
        (lambda o: o["web"].pop("plex_forward_url"), "web.plex_forward_url"),
        (lambda o: o["push"]["fcm"]["web"].pop("vapid_key"), "push.fcm.web"),
        (lambda o: o.pop("push"), "push.fcm.web"),
        (lambda o: o["pipeline"]["tunnels"].update(enabled=False), "pipeline.tunnels"),
        (lambda o: o["schedules"].update(enabled=False), "schedules.enabled"),
    ],
)
def test_each_key_missing_from_the_overlay_is_said(
    production: Production, preflight: ModuleType, capsys: pytest.CaptureFixture[str], spoil: object, said: str
) -> None:
    """The overlay's four settings, each on its line."""
    spoil(production.overlay)  # type: ignore[operator]
    production.write_overlay()
    status, red, printed = _run(preflight, production.argv(), capsys)
    assert status == 1
    assert len(red) == 1 and said in red[0], printed


def test_an_enabled_tracker_without_its_key_is_said(
    production: Production, preflight: ModuleType, capsys: pytest.CaptureFixture[str]
) -> None:
    """Such a tracker stops v1 from booting: its own line, and none for a tracker switched off."""
    production.overlay["tracker"] = {"providers": {"c411": {"enabled": True}, "v3x": {"enabled": True}}}
    production.write_overlay()
    status, red, printed = _run(preflight, production.argv(), capsys)
    assert status == 1
    assert len(red) == 1 and "V3X_API_KEY" in red[0], printed
    production.overlay["tracker"]["providers"]["v3x"]["enabled"] = False  # type: ignore[index]
    production.write_overlay()
    assert _run(preflight, production.argv(), capsys)[0] == 0


def test_nothing_is_written_in_the_data_folder(
    production: Production, preflight: ModuleType, capsys: pytest.CaptureFixture[str]
) -> None:
    """The preflight reads production: its library.db keeps its bytes and gains no file beside it."""
    store = sqlite3.connect(production.data / "library.db")
    apply_migrations(store, MIGRATIONS_DIR)
    store.commit()
    store.close()
    before = {path.name: path.read_bytes() for path in production.data.iterdir()}
    assert _run(preflight, production.argv(), capsys)[0] == 0
    assert {path.name: path.read_bytes() for path in production.data.iterdir()} == before


def test_an_overlay_that_does_not_load_is_said(
    production: Production, preflight: ModuleType, capsys: pytest.CaptureFixture[str]
) -> None:
    """A data directory not marked `prod`: the overlay does not load there."""
    (production.data / ".tm-environment").write_text("staging\n", encoding="utf-8")
    status, red, printed = _run(preflight, production.argv(), capsys)
    assert status == 1
    assert any(".tm-environment" in line for line in red), printed


def test_a_disk_that_is_not_mounted_is_said(
    production: Production, preflight: ModuleType, capsys: pytest.CaptureFixture[str]
) -> None:
    """Every disk of the overlay is mounted."""
    production.disk.rmdir()
    status, red, printed = _run(preflight, production.argv(), capsys)
    assert status == 1
    assert any("disk_1" in line for line in red), printed


@pytest.mark.parametrize("key", ["min_free_space_staging_gb", "min_free_space_disk_gb"])
def test_too_little_free_space_is_said(
    production: Production, preflight: ModuleType, capsys: pytest.CaptureFixture[str], key: str
) -> None:
    """The data and staging folders keep their room, and at least one disk can take a medium."""
    production.overlay["thresholds"][key] = 10**9  # type: ignore[index]
    production.write_overlay()
    status, red, printed = _run(preflight, production.argv(), capsys)
    assert status == 1
    assert red and all("free" in line for line in red), printed


def test_a_v0_run_in_progress_is_said(
    production: Production, preflight: ModuleType, capsys: pytest.CaptureFixture[str]
) -> None:
    """v0's `pipeline.lock` held by a live process; the lock is left as it is."""
    lock = production.v0_data / "pipeline.lock"
    lock.write_text(str(os.getpid()), encoding="utf-8")
    status, red, printed = _run(preflight, production.argv(), capsys)
    assert status == 1
    assert len(red) == 1 and "pipeline.lock" in red[0], printed
    assert lock.read_text(encoding="utf-8") == str(os.getpid())


def test_a_v0_scrape_resolve_in_progress_is_said(
    production: Production, preflight: ModuleType, capsys: pytest.CaptureFixture[str]
) -> None:
    """v0's web spawns `scrape-resolve`, which holds its item's lock and never `pipeline.lock`."""
    lock = production.v0_data / "locks" / "scrape" / "item.lock"
    lock.parent.mkdir(parents=True)
    lock.write_text(str(os.getpid()), encoding="utf-8")
    status, red, printed = _run(preflight, production.argv(), capsys)
    assert status == 1
    assert len(red) == 1 and "scrape-resolve" in red[0], printed
    assert lock.read_text(encoding="utf-8") == str(os.getpid())


@pytest.mark.parametrize(
    "client",
    [
        {},  # the whole client: the sandboxes' torrents would be taken for production's
        {"enabled": False},  # no scope, and nothing v1's own start check would refuse
    ],
)
def test_a_torrent_client_without_production_scope_is_said(
    production: Production, preflight: ModuleType, capsys: pytest.CaptureFixture[str], client: dict[str, object]
) -> None:
    """The silent sweep does not check it, and v1 refuses to start on it, v0 already stopped."""
    production.overlay["torrent"]["clients"]["qbittorrent"] = client  # type: ignore[index]
    production.write_overlay()
    status, red, printed = _run(preflight, production.argv(), capsys)
    assert status == 1
    assert len(red) == 1 and "production_scope" in red[0], printed


@pytest.mark.parametrize("lacking", ["the tag", "the folder", "nothing"])
def test_rwk_on_without_its_tag_or_its_folder_is_said(
    production: Production, preflight: ModuleType, capsys: pytest.CaptureFixture[str], lacking: str
) -> None:
    """RWK carried on takes nothing without them, and says so on its page alone."""
    folder = production.root / "rwk"
    if lacking != "the folder":
        folder.mkdir()
    production.overlay["rwk"] = {"mode": "on", "download_dir": str(folder)}
    if lacking != "the tag":
        scope = production.overlay["torrent"]["clients"]["qbittorrent"]["production_scope"]  # type: ignore[index]
        scope["ratio_tag"] = "rwk-prod"
    production.write_overlay()
    status, red, printed = _run(preflight, production.argv(), capsys)
    if lacking == "nothing":
        assert (status, red) == (0, []), printed
    else:
        assert status == 1
        assert len(red) == 1 and "RWK" in red[0], printed


def test_a_data_folder_that_is_v0s_is_said(
    production: Production, preflight: ModuleType, capsys: pytest.CaptureFixture[str]
) -> None:
    """v1 on v0's folder would write v0's stores, and the way back would find them changed."""
    (production.v0_data / ".tm-environment").write_text("prod\n", encoding="utf-8")
    production.overlay["paths"]["data_dir"] = str(production.v0_data)  # type: ignore[index]
    production.write_overlay()
    status, red, printed = _run(preflight, production.argv(), capsys)
    assert status == 1
    assert len(red) == 1 and "is v0's" in red[0], printed


def test_a_data_folder_not_marked_prod_is_said(
    production: Production, preflight: ModuleType, capsys: pytest.CaptureFixture[str]
) -> None:
    """Production's processes accept an unmarked folder: the preflight does not."""
    (production.data / ".tm-environment").unlink()
    status, red, printed = _run(preflight, production.argv(), capsys)
    assert status == 1
    assert len(red) == 1 and "not marked 'prod'" in red[0], printed


@pytest.mark.parametrize("committed", [True, False])
def test_v0s_overlay_changed_since_its_copy_is_said(
    production: Production, preflight: ModuleType, capsys: pytest.CaptureFixture[str], committed: bool
) -> None:
    """v0's overlay moved on after production's was copied from it, committed or not."""
    (production.v0_config / "config.json5").write_text('{"changed": 1}\n', encoding="utf-8")
    if committed:
        _git(production.v0_config, "commit", "-q", "-a", "-m", "changed since")
    status, red, printed = _run(preflight, production.argv(), capsys)
    assert status == 1
    assert len(red) == 1 and str(production.v0_config) in red[0], printed


def test_a_build_other_than_stagings_is_said(
    production: Production, preflight: ModuleType, capsys: pytest.CaptureFixture[str]
) -> None:
    """v1's clone is built on the commit the preprod rehearsed."""
    production.stamp.write_text("0" * 40 + "\n", encoding="utf-8")
    status, red, printed = _run(preflight, production.argv(), capsys)
    assert status == 1
    assert len(red) == 1 and "0" * 40 in red[0] and production.sha in red[0], printed


class _Plex:
    """A Plex client that answers what the test says."""

    answers: object = ["a section"]

    def __init__(self, base_url: str, token: str) -> None:
        """Hold nothing: the values are the secrets file's.

        Args:
            base_url: The server.
            token: Its token.
        """
        assert (base_url, token) == (_SECRETS["PLEX_URL"], _SECRETS["PLEX_TOKEN"])

    def sections(self) -> object:
        """The server's libraries.

        Returns:
            What the test set.

        Raises:
            Exception: What the test set, when it is one.
        """
        if isinstance(_Plex.answers, Exception):
            raise _Plex.answers
        return _Plex.answers


def _fcm(preflight: ModuleType, monkeypatch: pytest.MonkeyPatch, code: str) -> None:
    """Make Firebase answer one outcome to the validate-only message.

    Args:
        preflight: The module.
        monkeypatch: Pytest monkeypatch fixture.
        code: ``INVALID_ARGUMENT`` for good credentials, anything else for a refusal.
    """
    from personalscraper.api.notify.fcm import PushOutcome, PushResult

    class Sender:
        def send(self, token: str, message: object, *, validate_only: bool = False) -> PushResult:
            assert validate_only
            return PushResult(outcome=PushOutcome.REJECTED, fcm_error=code)

    def build(path: Path) -> Sender:
        assert str(path) == _SECRETS["FCM_SERVICE_ACCOUNT_FILE"]
        return Sender()

    monkeypatch.setattr(preflight.FcmSender, "from_service_account_file", build)


def test_the_live_checks_ask_plex_and_firebase(
    production: Production,
    preflight: ModuleType,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With `--live`, Plex lists its libraries and Firebase reads the credentials."""
    monkeypatch.setattr(preflight, "PlexClient", _Plex)
    _Plex.answers = ["a section"]
    _fcm(preflight, monkeypatch, "INVALID_ARGUMENT")
    status, red, printed = _run(preflight, production.argv("--live"), capsys)
    assert (status, red) == (0, []), printed
    assert "Plex" in printed and "FCM" in printed
    _no_value(printed)


@pytest.mark.parametrize("answers", [[], RuntimeError("planted-plex-token-value in an error")])
def test_a_refusing_plex_or_firebase_is_said_without_a_value(
    production: Production,
    preflight: ModuleType,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    answers: object,
) -> None:
    """A refusal turns its line red; an error's text is never repeated."""
    monkeypatch.setattr(preflight, "PlexClient", _Plex)
    _Plex.answers = answers
    _fcm(preflight, monkeypatch, "UNREGISTERED")
    status, red, printed = _run(preflight, production.argv("--live"), capsys)
    assert status == 1
    assert len(red) == 2, printed
    _no_value(printed)


def test_without_live_nothing_is_asked_of_plex_or_firebase(
    production: Production,
    preflight: ModuleType,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The offline run reaches neither."""

    def never(*args: object, **kwargs: object) -> None:
        raise AssertionError("a service was asked without --live")

    monkeypatch.setattr(preflight, "PlexClient", never)
    monkeypatch.setattr(preflight.FcmSender, "from_service_account_file", never)
    monkeypatch.setattr(preflight.requests, "request", never)
    status, _, printed = _run(preflight, production.argv(), capsys)
    assert status == 0, printed


def test_the_real_clients_log_no_value_either(production: Production, dead_host: str) -> None:
    """The script run whole with the real clients, against a port nothing listens on: no value out.

    The Plex client logs the address it could not reach, and that address is the secrets file's.
    """
    values = {**_SECRETS, "PLEX_URL": f"{dead_host}/planted-plex-path"}
    del values["TMDB_API_KEY"], values["TVDB_API_KEY"]  # their providers are not to be reached from a test
    production.env_file.write_text("".join(f"{k}={v}\n" for k, v in values.items()), encoding="utf-8")
    done = subprocess.run(
        [sys.executable, str(SCRIPT), *production.argv("--live")],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 1
    assert "✗ Plex" in done.stdout, done.stdout + done.stderr
    assert "planted" not in done.stdout + done.stderr


#: Every provider key, with the word of its host and what a refusal costs.
_KEYS = {
    "TMDB_API_KEY": ("themoviedb", "no film is identified"),
    "TVDB_API_KEY": ("thetvdb", "no show is identified"),
    "OMDB_API_KEY": ("omdbapi", "ratings"),
    "TRAKT_CLIENT_ID": ("trakt", "suggestion of Trakt's"),
    "YOUTUBE_API_KEY": ("googleapis", "trailers"),
}


def _live(production: Production, preflight: ModuleType, monkeypatch: pytest.MonkeyPatch, asked: _Providers) -> None:
    """Hold every provider key, with a Plex and a Firebase that answer.

    Args:
        production: The production.
        preflight: The module.
        monkeypatch: Pytest monkeypatch fixture.
        asked: The providers.
    """
    env = {**_SECRETS, **{name: f"planted-{name}" for name in _KEYS}}
    production.env_file.write_text("".join(f"{k}={v}\n" for k, v in env.items()), encoding="utf-8")
    monkeypatch.setattr(preflight, "PlexClient", _Plex)
    _Plex.answers = ["a section"]
    _fcm(preflight, monkeypatch, "INVALID_ARGUMENT")
    monkeypatch.setattr(preflight.requests, "request", asked)


def test_each_provider_key_is_proved_by_one_read_and_no_tracker_is_asked(
    production: Production,
    preflight: ModuleType,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Five keys, five requests, each to its own provider."""
    asked = _Providers()
    _live(production, preflight, monkeypatch, asked)
    status, red, printed = _run(preflight, production.argv("--live"), capsys)
    assert (status, red) == (0, []), printed
    assert len(asked.asked) == len(_KEYS)
    for name, (host, _) in _KEYS.items():
        assert sum(host in url for url in asked.asked) == 1
        assert f"takes {name}" in printed
    _no_value(printed)


@pytest.mark.parametrize("name", sorted(_KEYS))
@pytest.mark.parametrize("status_code", [400, 401, 403])
def test_a_refused_provider_key_says_what_is_lost(
    production: Production,
    preflight: ModuleType,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    status_code: int,
) -> None:
    """The key's name and its cost, on one red line; the provider's own text is not repeated."""
    host, lost = _KEYS[name]
    _live(production, preflight, monkeypatch, _Providers(**{host: (status_code, "Forbidden planted-key")}))
    status, red, printed = _run(preflight, production.argv("--live"), capsys)
    assert status == 1
    assert len(red) == 1 and name in red[0] and lost in red[0] and str(status_code) in red[0], printed
    _no_value(printed)


@pytest.mark.parametrize(
    ("host", "said"),
    [
        ("omdbapi", (401, '{"Response":"False","Error":"Request limit reached!"}')),
        ("googleapis", (403, '{"error":{"errors":[{"reason":"quotaExceeded"}]}}')),
        ("trakt", (429, "")),
    ],
)
def test_a_spent_allowance_is_no_refused_key(
    production: Production,
    preflight: ModuleType,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    host: str,
    said: tuple[int, str],
) -> None:
    """The provider knew the key: the day is not stopped, and the line says it."""
    _live(production, preflight, monkeypatch, _Providers(**{host: said}))
    status, red, printed = _run(preflight, production.argv("--live"), capsys)
    assert (status, red) == (0, []), printed
    assert "its allowance is spent" in printed


@pytest.mark.parametrize("said", [(503, ""), requests.ConnectionError("https://host/?apikey=planted-key")])
def test_a_provider_that_does_not_answer_proves_nothing(
    production: Production,
    preflight: ModuleType,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    said: tuple[int, str] | Exception,
) -> None:
    """Red, and told apart from a refusal; the error's text, which carries the key, stays unsaid."""
    _live(production, preflight, monkeypatch, _Providers(omdbapi=said))
    status, red, printed = _run(preflight, production.argv("--live"), capsys)
    assert status == 1
    assert len(red) == 1 and "OMDB_API_KEY is not proved" in red[0], printed
    _no_value(printed)
