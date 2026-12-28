"""Tests for personalscraper.config — Settings loading and validation."""

from personalscraper.config import Settings


def test_settings_defaults(monkeypatch):
    """Settings loads secret/credential defaults when no .env file is present."""
    for key in ("TMDB_API_KEY", "TVDB_API_KEY", "YOUTUBE_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    settings = Settings(_env_file=None)
    assert settings.tmdb_api_key == ""
    assert settings.tvdb_api_key == ""
    assert settings.youtube_api_key == ""


def test_settings_from_env(tmp_path, monkeypatch):
    """Settings reads values from environment variables."""
    monkeypatch.setenv("PLEX_URL", "http://192.168.1.100:32400")
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.plex_url == "http://192.168.1.100:32400"


def test_pipeline_tunables_are_ignored_by_settings(monkeypatch):
    """Pipeline tunables live in Config and are ignored by Settings."""
    monkeypatch.setenv("MIN_FREE_SPACE_DISK_GB", "200.5")
    monkeypatch.setenv("MIN_FREE_SPACE_STAGING_GB", "50")
    monkeypatch.setenv("SCRAPER_LANGUAGE", "en-US")
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    rendered = s.model_dump()
    assert "min_free_space_disk_gb" not in rendered
    assert "min_free_space_staging_gb" not in rendered
    assert "scraper_language" not in rendered


def test_rich_repr_masks_secrets(monkeypatch):
    """Rich traceback renderer must not leak secrets when inspecting Settings.

    Reason: Rich's Traceback calls ``__rich_repr__`` if present; otherwise it
    walks ``__dict__`` directly and bypasses ``__repr__``'s masking. A missing
    ``__rich_repr__`` leaks qbit_password / API keys into any crash report.
    """
    monkeypatch.setenv("QBIT_PASSWORD", "supersecret")
    monkeypatch.delenv("PLEX_URL", raising=False)
    monkeypatch.setenv("TMDB_API_KEY", "tmdb-secret-key")
    monkeypatch.setenv("TVDB_API_KEY", "tvdb-secret-key")
    s = Settings(_env_file=None)  # type: ignore[call-arg]

    rendered = dict(s.__rich_repr__())
    assert rendered["qbit_password"] == "<masked>"
    assert rendered["tmdb_api_key"] == "<masked>"
    assert rendered["tvdb_api_key"] == "<masked>"
    # Non-secret fields must still be visible
    assert rendered["plex_url"] == "http://localhost:32400"


def test_repr_masks_secret_fields(monkeypatch):
    """``__repr__`` masks secret fields to prevent accidental traceback leaks.

    Design: docs/reference/architecture.md#directory-structure
    Contract: ``repr(Settings(...))`` renders secret fields as
    ``<masked>`` while non-secret fields appear with their actual
    values. This is the minimal safety net — even where rich is not
    installed, secrets never appear in ``repr()`` output.
    """
    monkeypatch.setenv("QBIT_PASSWORD", "supersecret")
    monkeypatch.delenv("PLEX_URL", raising=False)
    monkeypatch.setenv("TMDB_API_KEY", "tmdb-key")
    monkeypatch.setenv("PLEX_TOKEN", "jwt12345:abc")
    s = Settings(_env_file=None)  # type: ignore[call-arg]

    r = repr(s)
    assert "qbit_password=<masked>" in r
    assert "tmdb_api_key=<masked>" in r
    assert "plex_token=<masked>" in r
    assert "supersecret" not in r
    assert "tmdb-key" not in r
    assert "jwt12345" not in r
    # Non-secret fields visible
    assert "plex_url='http://localhost:32400'" in r
