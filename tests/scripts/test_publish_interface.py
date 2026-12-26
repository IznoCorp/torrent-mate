"""The build writes the pages in front of the session, and its copy into a served folder holds real files.

``webui/gate_pages.py`` is the build's second half (``npm run build:app``); ``scripts/publish-interface.py``
copies a build into the folder v1's web process serves, the links followed and the mocks' artwork left out.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from _repo_paths import DESIGN, MAQUETTE

from tests._served_interface import gate_pages, stand_in_build

PUBLISH = Path(__file__).resolve().parents[2] / "scripts" / "publish-interface.py"
VARIANTS = (
    "signin.html",
    "signin-refused.html",
    "signin-reasonExpired.html",
    "signin-reasonDisabled.html",
    "signin-reasonAccountDeleted.html",
    "signin-reasonPasswordReset.html",
)


def publish(build: Path, served: Path) -> subprocess.CompletedProcess[str]:
    """Run the copy as the deploy runs it.

    Args:
        build: The build's folder.
        served: The folder to publish into.

    Returns:
        The finished run, its output captured.
    """
    return subprocess.run(
        [sys.executable, str(PUBLISH), str(build), str(served)], capture_output=True, text=True, timeout=120
    )


def a_build(tmp_path: Path) -> Path:
    """A stand-in build whose folders are links, as vite writes them.

    Args:
        tmp_path: The test's directory.

    Returns:
        The build's folder.
    """
    sources = tmp_path / "design"
    (sources / "assets" / "posters").mkdir(parents=True)
    (sources / "assets" / "posters" / "invented.webp").write_bytes(b"artwork")
    build = stand_in_build(sources / "dist")
    shutil.move(str(build / "fonts"), str(sources / "fonts"))
    os.symlink("../fonts", build / "fonts")
    os.symlink("../assets", build / "assets")
    return build


def test_the_writer_writes_every_page_in_both_languages(tmp_path: Path) -> None:
    """Each reason, the manifest and the offline notice, per language; the styles and icons once."""
    shutil.copyfile(DESIGN / "index.html", tmp_path / "index.html")
    gate_pages().write_pages(DESIGN, tmp_path)

    gate = tmp_path / "gate"
    described = json.loads((gate / "gate.json").read_text(encoding="utf-8"))
    assert described["languages"] == ["fr", "en"]
    assert described["default"] == "en"
    assert described["reasons"] == {
        "auth.required": "reasonExpired",
        "auth.access_disabled": "reasonDisabled",
        "auth.account_deleted": "reasonAccountDeleted",
        "auth.password_reset": "reasonPasswordReset",
    }
    assert described["environments"] == ["prod", "staging", "dev"]
    for environment in described["environments"]:
        for language in described["languages"]:
            for name in (*VARIANTS, "manifest.webmanifest", "offline.html"):
                assert (gate / environment / language / name).stat().st_size > 0, f"{environment}/{language}/{name}"
        for icon in ("pwa-192.png", "pwa-512.png", "maskable-192.png", "maskable-512.png", "apple-touch-icon.png"):
            assert (gate / environment / "icons" / icon).read_bytes()[:4] == b"\x89PNG", icon
        assert (gate / environment / "icons" / "favicon.svg").read_bytes()
        assert (gate / environment / "index.html").stat().st_size > 0
    assert (gate / "login.css").read_bytes().count(b".loginalt {") == 1
    assert b"body.offline" in (gate / "host.css").read_bytes()


def test_the_build_command_writes_them(tmp_path: Path) -> None:
    """``npm run build:app`` ends on the writer, so a build never lacks its pages."""
    scripts = json.loads((DESIGN / "package.json").read_text(encoding="utf-8"))["scripts"]
    assert scripts["build:app"] == "vite build --mode app && python3 ../gate_pages.py dist"

    shutil.copytree(MAQUETTE, tmp_path / "webui", ignore=shutil.ignore_patterns("node_modules", "dist", "harness"))
    (tmp_path / "webui" / "design" / "dist").mkdir()
    shutil.copyfile(DESIGN / "index.html", tmp_path / "webui" / "design" / "dist" / "index.html")
    subprocess.run(
        [sys.executable, "../gate_pages.py", "dist"], cwd=tmp_path / "webui" / "design", check=True, timeout=120
    )
    assert (tmp_path / "webui" / "design" / "dist" / "gate" / "prod" / "en" / "signin.html").is_file()


def test_the_copy_follows_the_links_and_leaves_the_artwork_out(tmp_path: Path) -> None:
    """Real files in the served folder, and no ``assets``: the mocks' artwork never reaches production."""
    served = tmp_path / "served"

    run = publish(a_build(tmp_path), served)

    assert run.returncode == 0, run.stderr
    assert not (served / "assets").exists()
    assert (served / "fonts" / "geist-variable.woff2").is_file()
    assert not any(path.is_symlink() for path in served.rglob("*"))
    assert (served / "gate" / "prod" / "icons" / "pwa-192.png").is_file()


def test_a_tool_folder_left_in_the_build_is_not_published(tmp_path: Path) -> None:
    """A hidden folder a tool wrote under the sources is no part of the build."""
    build = a_build(tmp_path)
    for folder in (build / ".tool", build / "boot" / ".tool"):
        folder.mkdir()
        (folder / "notes.log").write_text("a tool's own", encoding="utf-8")

    run = publish(build, tmp_path / "served")

    assert run.returncode == 0, run.stderr
    assert not [path for path in (tmp_path / "served").rglob(".*")]


def test_a_second_copy_replaces_the_first_whole(tmp_path: Path) -> None:
    """A bundle of the former build does not linger beside the new one."""
    build, served = a_build(tmp_path), tmp_path / "served"
    assert publish(build, served).returncode == 0
    (served / "vite" / "former-Zz99.js").write_text("former", encoding="utf-8")

    run = publish(build, served)

    assert run.returncode == 0, run.stderr
    assert not (served / "vite" / "former-Zz99.js").exists()
    assert sorted(path.name for path in tmp_path.iterdir()) == ["design", "served"]


@pytest.mark.parametrize("missing", ["index.html", "addresses.json", "gate/gate.json"])
def test_an_incomplete_build_is_refused(tmp_path: Path, missing: str) -> None:
    """Nothing is published from a build that lacks its document, its addresses or its pages."""
    build = a_build(tmp_path)
    (build / missing).unlink()

    run = publish(build, tmp_path / "served")

    assert run.returncode != 0
    assert missing in run.stderr
    assert not (tmp_path / "served").exists()


def test_a_maquette_build_is_refused(tmp_path: Path) -> None:
    """The build with the mocks and the phone frame is never published."""
    build = a_build(tmp_path)
    (build / "index.html").write_text('<input id="desktop-switch">', encoding="utf-8")

    run = publish(build, tmp_path / "served")

    assert run.returncode != 0
    assert "build:app" in run.stderr


def test_a_folder_that_is_no_publication_is_left_alone(tmp_path: Path) -> None:
    """A wrong destination is refused, never emptied."""
    precious = tmp_path / "precious"
    precious.mkdir()
    (precious / "kept.txt").write_text("kept", encoding="utf-8")

    run = publish(a_build(tmp_path), precious)

    assert run.returncode != 0
    assert (precious / "kept.txt").read_text(encoding="utf-8") == "kept"
