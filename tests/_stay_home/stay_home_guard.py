"""Refuses every connection of a test to anything else than what the tests serve on this machine, and remembers it.

A name to resolve, or an address to connect to, is refused with an ``OSError`` that names it, as a machine with no
network would, and WRITTEN DOWN: the application catches a failed connection, and the test would pass. ``conftest.py``
reads what was written at the end of each test and fails it.

ONE FILE, READ BY THE CHILDREN TOO. A test that starts the application in a process of its own names the ledger to it in
the environment, and ``sitecustomize.py`` beside this file installs the same guard there. The ports the tests serve are
in it as well, so that a child may be called by its test, or the other way round. Nothing is imported here but the
standard library: a child installs the guard before any other code.
"""

from __future__ import annotations

import ipaddress
import os
import socket
import traceback
from pathlib import Path
from typing import Any

__all__ = ["LEDGER", "OUTSIDE", "OutsideConnection", "install", "open_ledger", "refused_since"]

#: The variable that names the ledger's folder to a child process.
LEDGER = "TM_TESTS_STAY_HOME"
#: The variable set while a test that reaches a real service runs, for its children too.
OUTSIDE = "TM_TESTS_OUTSIDE"
#: The ledger this process opened. Kept apart from the environment: the last test of a worker is torn down with the
#: session's fixtures, one of which puts back the environment of before, and the variable is gone when it is read.
_opened: Path | None = None
_REFUSED = "refused"
_SERVED = "served"
#: The frames of the tests' tools, of the HTTP transport and of the metadata clients, which say nothing of who asked.
_NOT_THE_ASKER = ("site-packages", "stay_home_guard", "/lib/python", "/api/transport/", "/api/metadata/")


class OutsideConnection(ConnectionRefusedError):
    """A test tried to reach something it does not serve."""


def open_ledger(folder: Path) -> None:
    """Start the ledger of this session, for this process and its children.

    Args:
        folder: Where it is kept.
    """
    global _opened
    _opened = folder
    folder.mkdir(parents=True, exist_ok=True)
    os.environ[LEDGER] = str(folder)
    os.environ["PYTHONPATH"] = os.pathsep.join(
        one for one in (str(Path(__file__).parent), os.environ.get("PYTHONPATH")) if one
    )


def refused_since(read: int) -> tuple[list[str], int]:
    """What was refused past a point of the ledger.

    Args:
        read: How much of it was read already.

    Returns:
        Each refusal, and how much of the ledger is read now.
    """
    named = os.environ.get(LEDGER)
    folder = Path(named) if named else _opened
    if folder is None:
        return [], read
    try:
        with (folder / _REFUSED).open("rb") as ledger:
            ledger.seek(read)
            new = ledger.read()
    except FileNotFoundError:
        return [], read
    return new.decode().splitlines(), read + len(new)


def _write(name: str, line: str) -> None:
    """Add a line to the ledger, whole: several processes and threads write it.

    Args:
        name: Its file.
        line: The line.
    """
    ledger = os.open(Path(os.environ[LEDGER]) / name, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.write(ledger, f"{line}\n".encode())
    finally:
        os.close(ledger)


def _refuse(address: str) -> None:
    """Refuse an address, and write down who asked.

    Args:
        address: It, as it is to be said.

    Raises:
        OutsideConnection: Always.
    """
    if LEDGER in os.environ:
        asker = [
            f"{Path(one.filename).name}:{one.lineno} {one.name}"
            for one in traceback.extract_stack()
            if not any(part in one.filename for part in _NOT_THE_ASKER)
        ]
        _write(_REFUSED, f"{address} — asked by {' > '.join(asker[-7:]) or 'no code of this repository'}")
    raise OutsideConnection(f"a test may not connect to {address}: it does not serve it")


def _is_loopback(host: str) -> bool:
    """Whether a host is this machine's own loopback.

    Args:
        host: A name or an address.

    Returns:
        Whether it is.
    """
    if host in ("", "localhost"):
        return True
    try:
        return ipaddress.ip_address(host.partition("%")[0]).is_loopback
    except ValueError:
        return False


def _check(family: int, address: Any) -> None:
    """Refuse an address the tests do not serve.

    Args:
        family: The socket's.
        address: Where it goes.
    """
    if family not in (socket.AF_INET, socket.AF_INET6) or OUTSIDE in os.environ:
        return
    host, port = str(address[0]), int(address[1])
    if not _is_loopback(host):
        _refuse(f"{host}:{port}")
    try:
        served = (Path(os.environ[LEDGER]) / _SERVED).read_text().split()
    except (FileNotFoundError, KeyError):
        served = []
    if str(port) not in served:
        _refuse(f"{host}:{port}")


def install() -> None:
    """Put the guard on every socket this process opens from now on, and on every name it resolves."""
    kept = socket.socket
    resolve, resolve_one = socket.getaddrinfo, socket.gethostbyname

    def connect(self: socket.socket, address: Any) -> None:
        _check(self.family, address)
        super(kept, self).connect(address)

    def connect_ex(self: socket.socket, address: Any) -> int:
        _check(self.family, address)
        return super(kept, self).connect_ex(address)

    def bind(self: socket.socket, address: Any) -> None:
        super(kept, self).bind(address)
        if self.family in (socket.AF_INET, socket.AF_INET6) and LEDGER in os.environ:
            _write(_SERVED, str(self.getsockname()[1]))

    def getaddrinfo(host: Any, port: Any, *args: Any, **kwargs: Any) -> Any:
        named = host.decode() if isinstance(host, bytes) else host
        if named is not None and not _is_address(named):
            _refuse(f"{named}:{port}")
        return resolve(host, port, *args, **kwargs)

    def gethostbyname(host: str) -> str:
        if not _is_address(host):
            _refuse(host)
        return resolve_one(host)

    kept.connect = connect  # type: ignore[method-assign]
    kept.connect_ex = connect_ex  # type: ignore[method-assign]
    kept.bind = bind  # type: ignore[method-assign]
    socket.getaddrinfo = getaddrinfo
    socket.gethostbyname = gethostbyname


def _is_address(host: str) -> bool:
    """Whether a host needs no name server.

    Args:
        host: A name or an address.

    Returns:
        Whether it is an address, this machine's loopback by name, or asked by a test that reaches a real service.
    """
    if _is_loopback(host) or OUTSIDE in os.environ:
        return True
    try:
        ipaddress.ip_address(host.partition("%")[0])
    except ValueError:
        return False
    return True
