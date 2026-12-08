#!/usr/bin/env python3
"""Writes the pages a visitor meets before a session, as static files beside the application's build.

The second half of `npm run build:app`: `python3 gate_pages.py <dist>`, the design root being the
folder `<dist>` sits in. v1's web process serves what this writes (`personalscraper/http_v1/
interface.py`) and imports nothing of this folder.

ONE BUILDER FOR THE TWO HOSTS. Every page, stylesheet and icon here is composed by the design
host's own functions (`serve.py`, `installable.py`), so tm-design and v1 say the same page.

One build serves every environment, so everything that names the application is written once per
environment (`installable.ENVIRONMENTS`); the server picks its own. Under `<dist>/gate/`:

  · `<environment>/<language>/signin.html`, `signin-refused.html` and one `signin-<reason>.html`
    per reason v1 may give — the server sets each one's return place before sending it;
  · `<environment>/<language>/manifest.webmanifest` and `offline.html`;
  · `<environment>/icons/`, and `<environment>/index.html`, the build's document under that name;
  · `login.css` and `host.css`;
  · `gate.json`: the environments, the languages, the default one, and the reason each refusal
    code is worded by.
"""

from __future__ import annotations

import functools
import importlib.util
import json
import os
import shutil
import sys
from pathlib import Path
from types import ModuleType

HERE = Path(__file__).resolve().parent


def composer(design_root: Path) -> ModuleType:
    """Loads the design host over one design root.

    `serve.py` reads its root from the environment once, at import: it is loaded here by its
    location, the variable set for that import alone.

    Args:
        design_root: The design root whose sources the pages are composed from.

    Returns:
        A fresh instance of the module.

    Raises:
        ImportError: When `serve.py` cannot be loaded.
    """
    former = os.environ.get("TM_DESIGN_ROOT")
    os.environ["TM_DESIGN_ROOT"] = str(design_root)
    sys.path.insert(0, str(HERE))
    try:
        spec = importlib.util.spec_from_file_location("gate_pages_composer", HERE / "serve.py")
        if spec is None or spec.loader is None:
            raise ImportError(f"{HERE / 'serve.py'} cannot be loaded")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.remove(str(HERE))
        if former is None:
            del os.environ["TM_DESIGN_ROOT"]
        else:
            os.environ["TM_DESIGN_ROOT"] = former


def write_pages(design_root: Path, dist: Path) -> None:
    """Writes the pages, styles and icons of every environment into `<dist>/gate`.

    Args:
        design_root: The design root whose sources they are composed from.
        dist: The build's folder, its `index.html` already built.

    Raises:
        KeyError: When a word is missing from a catalogue.
        ValueError: When a source no longer holds what a page is extracted from, or the built
            document does not name the application where it is renamed.
        FileNotFoundError: When a source or the built document is missing.
    """
    host = composer(design_root)
    gate = dist / "gate"
    shutil.rmtree(gate, ignore_errors=True)
    document = (dist / "index.html").read_text(encoding="utf-8")
    reasons = host.v1_door.REASONS
    pages = {"signin": (False, None), "signin-refused": (True, None)}
    pages.update({f"signin-{reason}": (False, reason) for reason in reasons.values()})
    for environment in host.ENVIRONMENTS:
        own = gate / environment
        (own / "icons").mkdir(parents=True)
        for language in host.LANGUAGES:
            folder = own / language
            folder.mkdir()
            for name, (refused, reason) in pages.items():
                (folder / f"{name}.html").write_bytes(host.login_page(refused, reason, "/", language, environment))
            texts = functools.partial(host.served_texts, language)
            (folder / "manifest.webmanifest").write_bytes(host.manifest(texts, language, environment))
            (folder / "offline.html").write_bytes(host.offline_page(texts, language, environment))
        for address, file_ in host.icon_files(environment).items():
            shutil.copyfile(design_root / "assets" / file_, own / "icons" / address.lstrip("/"))
        (own / "index.html").write_text(host.named_document(document, environment), encoding="utf-8")
    (gate / "login.css").write_bytes(host.login_styles())
    (gate / "host.css").write_bytes(host.HOST_PAGES_CSS)
    described = {
        "environments": list(host.ENVIRONMENTS),
        "languages": list(host.LANGUAGES),
        "default": host.DEFAULT_LANGUAGE,
        "reasons": reasons,
    }
    (gate / "gate.json").write_text(json.dumps(described, indent=2) + "\n", encoding="utf-8")


def main() -> int:
    """Writes the pages of the build named on the command line.

    Returns:
        Process exit status.
    """
    if len(sys.argv) != 2:
        print("usage: gate_pages.py <dist>", file=sys.stderr)
        return 2
    dist = Path(sys.argv[1]).resolve()
    write_pages(dist.parent, dist)
    print(f"gate pages written under {dist / 'gate'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
