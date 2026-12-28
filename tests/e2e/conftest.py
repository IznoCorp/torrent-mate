"""Pytest fixtures for E2E tests — session-scoped setup for real pipeline testing.

Fixtures provide: unique session UUID, test registry, qBittorrent client,
and torrent file discovery. All skip gracefully if dependencies are unavailable.

Logging is initialized once per session so that all pipeline steps
(ingest, sort, scrape, verify, dispatch) produce structured JSON logs
in logs/personalscraper.json — same as the real CLI.
"""

import os
import uuid
from pathlib import Path

import pytest

from personalscraper.logger import configure_logging
from tests.e2e.registry import TestRegistry

# .torrent files live in tests/e2e/golden/torrents/, beside their golden files
ASSETS_DIR = Path(__file__).resolve().parent / "golden" / "torrents"


@pytest.fixture(scope="session", autouse=True)
def _e2e_logging():
    """Initialize structured logging for E2E tests.

    Calls configure_logging() once per session so that all pipeline
    steps produce JSON logs in logs/personalscraper.json — same output
    as the real CLI.
    """
    configure_logging(verbose=True)


@pytest.fixture(scope="session")
def e2e_session_id():
    """Generate a unique UUID for this test session.

    Returns:
        A UUID4 string identifying all resources created in this session.
    """
    return str(uuid.uuid4())


@pytest.fixture(scope="session")
def e2e_registry(e2e_session_id):
    """Create a TestRegistry for tracking test-created files.

    Yields:
        A TestRegistry instance. Cleaned up after all tests complete.
    """
    # Store registry in the configured data directory.
    # ``data_dir`` was migrated from ``Settings`` to ``Config.paths`` in
    # P6.1; the E2E registry still keys off the same on-disk root, but the
    # accessor must read it from the loaded config now.
    from personalscraper.conf.loader import load_config, resolve_config_path

    cfg = load_config(resolve_config_path())
    reg = TestRegistry(session_id=e2e_session_id, base_dir=cfg.paths.data_dir.parent)
    yield reg
    # Registry file cleanup happens in the E2E cleanup phase, not here


@pytest.fixture(scope="session")
def e2e_qbit_client():
    """Connect to qBittorrent. Skip all E2E torrent tests if unavailable.

    Returns:
        A qbittorrentapi.Client connected to the local instance.
    """
    try:
        import qbittorrentapi
    except ImportError:
        pytest.skip("qbittorrent-api not installed")

    try:
        from personalscraper.conf.loader import load_config, resolve_config_path

        entry = load_config(resolve_config_path()).torrent.clients["qbittorrent"]
        client = qbittorrentapi.Client(
            host=entry.host,
            port=entry.port,
            username=os.environ.get("QBIT_USERNAME", ""),
            password=os.environ.get("QBIT_PASSWORD", ""),
        )
        client.auth_log_in()
        return client
    except Exception as exc:
        pytest.skip(f"qBittorrent not available: {exc}")


@pytest.fixture(scope="session")
def e2e_torrent_files():
    """Discover .torrent files in tests/e2e/golden/torrents/.

    Skip if no torrent files are found.

    Returns:
        List of Path objects to .torrent files.
    """
    if not ASSETS_DIR.is_dir():
        pytest.skip(f"tests/e2e/golden/torrents/ directory not found at {ASSETS_DIR}")
    files = sorted(ASSETS_DIR.glob("*.torrent"))
    if not files:
        pytest.skip("No .torrent files in tests/e2e/golden/torrents/")
    return files


@pytest.fixture(scope="session")
def e2e_settings():
    """Load pipeline settings. Skip if .env is not configured.

    Returns:
        A Settings instance.
    """
    from personalscraper.config import get_settings

    return get_settings()
