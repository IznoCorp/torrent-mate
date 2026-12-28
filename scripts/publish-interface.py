#!/usr/bin/env python3
"""Copies an application build into the folder v1's web process serves.

    python3 scripts/publish-interface.py webui/design/dist <served folder>

The build (`npm run build:app`) links its artwork, boot scripts and fonts in rather than copying
them: the copy FOLLOWS the links, so the served folder holds real files, and LEAVES OUT `assets/`
— the mocks' artwork, which the application never asks a server for — and every hidden file or
folder, which is a tool's own and no part of a build.

The new folder is written beside the served one and put in its place whole, so a running process
never reads one build's document with another's bundles. A destination that is no former
publication is refused rather than replaced.
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

#: What a build of the application always holds, relative to its folder.
REQUIRED = ("index.html", "addresses.json", "gate/gate.json")
#: The folder of the build that is never copied: the mocks' artwork.
LEFT_OUT = "assets"
#: What only the mock layer writes in a bundle (`webui/design/app-bundle.mjs`): the application holds none.
MOCK_LAYER = "no mock route"


def refusal(build: Path, served: Path) -> str | None:
    """Why this copy cannot be made.

    Args:
        build: The build's folder.
        served: The destination.

    Returns:
        The reason, or None when the copy may be made.
    """
    for name in REQUIRED:
        if not (build / name).is_file():
            return f"{build} holds no {name}: build it with `npm run build:app` in webui/design"
    if any(MOCK_LAYER in bundle.read_text(encoding="utf-8") for bundle in (build / "vite").glob("*.js")):
        return f"{build} is a maquette build: build the application with `npm run build:app`"
    if served.exists() and any(served.iterdir()) and not (served / "gate" / "gate.json").is_file():
        return f"{served} is not empty and holds no former publication: left as it is"
    return None


def publish(build: Path, served: Path) -> None:
    """Puts a copy of the build in the served folder's place.

    Args:
        build: The build's folder.
        served: The destination, replaced whole.
    """
    incoming = served.with_name(f"{served.name}.incoming")
    outgoing = served.with_name(f"{served.name}.outgoing")
    for leftover in (incoming, outgoing):
        if leftover.exists():
            shutil.rmtree(leftover)
    shutil.copytree(
        build,
        incoming,
        symlinks=False,
        ignore=lambda folder, names: {
            name for name in names if name.startswith(".") or (name == LEFT_OUT and Path(folder) == build)
        },
    )
    if served.exists():
        served.rename(outgoing)
    incoming.rename(served)
    if outgoing.exists():
        shutil.rmtree(outgoing)


def main() -> int:
    """Copies the build named on the command line.

    Returns:
        Process exit status: 0 on success, 1 on a refused copy, 2 on a bad command line.
    """
    if len(sys.argv) != 3:
        print("usage: publish-interface.py <build> <served folder>", file=sys.stderr)
        return 2
    build, served = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    reason = refusal(build, served)
    if reason is not None:
        print(reason, file=sys.stderr)
        return 1
    publish(build, served)
    print(f"published {build} into {served}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
