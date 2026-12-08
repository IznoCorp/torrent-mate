"""A served interface folder without a Node build: the real sign-in pages beside a stand-in application.

The pages in front of the session are written by the build's own writer from the real sources, so a
test reads what a visitor reads. The application itself — the document, its bundle, the worker and
the address list vite writes — is stand-in text: what the server does with a file does not depend on
what is in it. The real build's files are swept by ``tests/app_e2e``.
"""

from __future__ import annotations

import importlib.util
import json
import shutil
from pathlib import Path
from types import ModuleType
from typing import Final

_WEBUI: Final = Path(__file__).resolve().parents[1] / "webui"
_DESIGN: Final = _WEBUI / "design"

# The head names the application where the shell writes it: each environment serves it under its own.
DOCUMENT: Final = (
    b'<!doctype html><meta name="apple-mobile-web-app-title" content="TorrentMate Design" />'
    b"<title>TorrentMate Design</title><p>the application</p>"
)
BUNDLE: Final = b"export const application = 1;\n"


def gate_pages() -> ModuleType:
    """Loads the build's page writer by its location: ``webui`` is no package.

    Returns:
        The module.
    """
    spec = importlib.util.spec_from_file_location("gate_pages", _WEBUI / "gate_pages.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def stand_in_build(dist: Path) -> Path:
    """Writes what ``npm run build:app`` leaves in ``dist``, its application replaced by stand-ins.

    Args:
        dist: The folder to write, created.

    Returns:
        ``dist``.
    """
    (dist / "vite").mkdir(parents=True)
    (dist / "index.html").write_bytes(DOCUMENT)
    (dist / "vite" / "app-Ab12.js").write_bytes(BUNDLE)
    (dist / "sw.js").write_text("// the worker\n", encoding="utf-8")
    (dist / "build.json").write_text('{"build": "stand-in"}\n', encoding="utf-8")
    (dist / "addresses.json").write_text(
        json.dumps(
            {
                "pages": ["/", "/acquisition", "/media", "/login"],
                "screens": ["/media/$provider/$id", "/resolution/$folder"],
                "signIn": "/login",
            }
        ),
        encoding="utf-8",
    )
    for folder in ("boot", "fonts"):
        shutil.copytree(_DESIGN / folder, dist / folder)
    gate_pages().write_pages(_DESIGN, dist)
    return dist
