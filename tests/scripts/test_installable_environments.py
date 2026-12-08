"""The installed app's name, identity and icons, per environment.

WHAT IT PAYS FOR. v0 declares no identity, so a phone that installed it knows it as ``/``. A v1
manifest naming another identity would install a SECOND application beside the first, and one
naming the design host would call production « TorrentMate Design ». Production and the preprod
keep the identity and the name the phone already has; the design host keeps its own.

WHAT MAKES IT NON-VACUOUS. Each environment's manifest, head block, offline page and icon files
are read from the module that writes them, over the interface's real words; the expected values
are written here, and every icon named is a file of the tree.
"""

from __future__ import annotations

import importlib.util
import json
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
DESIGN = ROOT / "webui" / "design"
#: The paths a host answers with an environment's icons.
ICON_PATHS = (
    "/pwa-192.png",
    "/pwa-512.png",
    "/maskable-192.png",
    "/maskable-512.png",
    "/apple-touch-icon.png",
    "/favicon.svg",
)


def _load() -> ModuleType:
    """Import ``webui/installable.py`` by path (``webui`` is no package).

    Returns:
        The loaded module.
    """
    spec = importlib.util.spec_from_file_location("installable_under_test", ROOT / "webui" / "installable.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


installable = _load()


def _words(language: str) -> Callable[[], dict[str, Any]]:
    """A reader of one language's served words.

    Args:
        language: ``fr`` or ``en``.

    Returns:
        A callable answering the ``server`` namespace.
    """

    def read() -> dict[str, Any]:
        document = json.loads((DESIGN / "src" / "i18n" / f"{language}.json").read_text(encoding="utf-8"))
        served: dict[str, Any] = document["server"]
        return served

    return read


def _manifest(environment: str, language: str = "fr") -> dict[str, Any]:
    """One environment's manifest, parsed.

    Args:
        environment: The environment's name.
        language: The manifest's language.

    Returns:
        The manifest.
    """
    parsed: dict[str, Any] = json.loads(installable.manifest(_words(language), language, environment))
    return parsed


@pytest.mark.parametrize("environment", ["prod", "staging"])
def test_production_and_preprod_are_the_application_a_phone_already_has(environment: str) -> None:
    """Identity ``/`` and the name « TorrentMate », as v0 installed them."""
    manifest = _manifest(environment)

    assert manifest["id"] == "/"
    assert manifest["name"] == "TorrentMate"
    assert manifest["short_name"] == "TorrentMate"


@pytest.mark.parametrize(
    ("environment", "description"),
    [
        ("prod", "Interface de supervision du pipeline média self-hosted TorrentMate."),
        ("staging", "Interface de supervision TorrentMate — build de staging (liseré cyan)."),
        ("dev", "Prototype de référence de l'interface TorrentMate."),
    ],
)
def test_each_environment_describes_itself(environment: str, description: str) -> None:
    """Production and the preprod keep v0's sentences, the design host its own."""
    assert _manifest(environment)["description"] == description


def test_the_design_host_keeps_its_own_name_and_identity() -> None:
    """The default environment is the design host's, and it has not moved."""
    manifest = _manifest("dev")

    assert manifest["id"] == "/?app=torrentmate-design"
    assert manifest["name"] == manifest["short_name"] == "TorrentMate Design"
    assert installable.manifest(_words("fr"), "fr") == installable.manifest(_words("fr"), "fr", "dev")


@pytest.mark.parametrize("environment", ["prod", "staging", "dev"])
@pytest.mark.parametrize("language", ["fr", "en"])
def test_every_manifest_keeps_the_install_criteria_and_entry_points(environment: str, language: str) -> None:
    """Only the name, the identity, the description and the icons' bytes differ."""
    manifest = _manifest(environment, language)

    assert manifest["lang"] == language
    assert manifest["start_url"] == manifest["scope"] == "/"
    assert manifest["display"] == "standalone"
    assert [icon["src"] for icon in manifest["icons"]] == list(ICON_PATHS[:4])
    assert manifest["share_target"]["action"] == "/add"
    assert manifest["launch_handler"] == {"client_mode": "navigate-existing"}


@pytest.mark.parametrize(
    ("environment", "files"),
    [
        (
            "prod",
            (
                "pwa-192.png",
                "pwa-512.png",
                "maskable-192.png",
                "maskable-512.png",
                "apple-touch-icon.png",
                "icon.svg",
            ),
        ),
        (
            "staging",
            (
                "pwa-192-staging.png",
                "pwa-512-staging.png",
                "maskable-192-staging.png",
                "maskable-512-staging.png",
                "apple-touch-icon-staging.png",
                "icon-staging.svg",
            ),
        ),
        (
            "dev",
            (
                "pwa-192-design.png",
                "pwa-512-design.png",
                "maskable-192-design.png",
                "maskable-512-design.png",
                "apple-touch-icon-design.png",
                "favicon.svg",
            ),
        ),
    ],
)
def test_each_environment_answers_the_icon_paths_with_its_own_files(environment: str, files: tuple[str, ...]) -> None:
    """The URLs are the same everywhere; the files behind them are the environment's."""
    answered = installable.icon_files(environment)

    assert answered == dict(zip(ICON_PATHS, files, strict=True))
    assert [name for name in files if not (DESIGN / "assets" / name).is_file()] == []


def test_the_three_sets_of_icons_differ() -> None:
    """Three entries on one home screen are told apart by the picture."""
    for path in ICON_PATHS:
        pictures = {
            (DESIGN / "assets" / installable.icon_files(environment)[path]).read_bytes()
            for environment in ("prod", "staging", "dev")
        }
        assert len(pictures) == 3, path


@pytest.mark.parametrize("environment", ["prod", "staging"])
def test_the_head_and_the_title_name_the_application(environment: str) -> None:
    """IOS reads the head's label, never the manifest's: it must say the same name."""
    document = (DESIGN / "index.html").read_text(encoding="utf-8")

    for named in (
        installable.named_document(document, environment),
        installable.pwa_head(DESIGN, environment),
    ):
        assert '<meta name="apple-mobile-web-app-title" content="TorrentMate" />' in named
        assert 'content="TorrentMate Design"' not in named
    assert "<title>TorrentMate</title>" in installable.named_document(document, environment)


def test_the_design_hosts_head_is_left_as_written() -> None:
    """The envelope is the design host's own: nothing is rewritten for it."""
    document = (DESIGN / "index.html").read_text(encoding="utf-8")

    assert installable.named_document(document, "dev") == document
    assert 'content="TorrentMate Design"' in installable.pwa_head(DESIGN)


@pytest.mark.parametrize("environment", ["prod", "staging"])
def test_the_offline_page_of_the_application_speaks_of_the_application(environment: str) -> None:
    """Offline, production does not say it is a mockup of a design server."""
    page = installable.offline_page(_words("fr"), "fr", environment).decode()

    assert "<title>TorrentMate — hors ligne</title>" in page
    assert "Design" not in page and "maquette" not in page
    english = installable.offline_page(_words("en"), "en", environment).decode()
    assert "<title>TorrentMate — offline</title>" in english
    assert "mockup" not in english


def test_the_design_hosts_offline_page_still_says_it_is_the_mockup() -> None:
    """The design host's notice is unchanged."""
    page = installable.offline_page(_words("fr"), "fr").decode()

    assert "<title>TorrentMate Design — hors ligne</title>" in page
    assert "La maquette est servie par le serveur de design." in page


def test_an_unknown_environment_is_refused() -> None:
    """A misspelt environment never falls back on another's name."""
    with pytest.raises(KeyError):
        installable.manifest(_words("fr"), "fr", "production")
    with pytest.raises(KeyError):
        installable.icon_files("production")
