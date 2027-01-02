"""Where a request the server makes on its own may go, and how much it may bring back.

A download or image address comes from an outside answer (a tracker, a metadata provider). It is
asked only over HTTP(S) and only when every address its host resolves to is on the public Internet:
never this machine, its private network or a link-local address. The hosts the operator configured
are the exception: they may live on the local network.

:class:`PublicOnlyAdapter` does this at the ``requests`` adapter, which every hop of a redirect goes
through, so each one is judged as the first address is. The name is judged before anything is
asked, and the address really connected to is judged again before a byte is sent: a name may
answer differently from one resolution to the next.

The same adapter keeps a session's credential headers for the configured address
(:func:`same_home`): a request or a redirect's hop towards any other leaves without them.
"""

from __future__ import annotations

import ipaddress
import socket
import time
from collections.abc import Collection, Mapping
from typing import Any, Final

import requests
from requests.adapters import HTTPAdapter
from urllib3.connection import HTTPConnection, HTTPSConnection
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool
from urllib3.exceptions import HTTPError, LocationParseError
from urllib3.util import parse_url

#: The resolver, by a name of its own so a test answers it without the network.
_resolve = socket.getaddrinfo

#: The prefix under which a NAT64 gateway reads an IPv4 address in an IPv6 one.
_NAT64: Final = ipaddress.ip_network("64:ff9b::/96")

#: IPv6 forms that carry an IPv4 address and that no public host is reached by: compatible, translated, 6to4, Teredo.
_IPV4_CARRIERS: Final = tuple(
    ipaddress.ip_network(one) for one in ("::/96", "::ffff:0:0:0/96", "2002::/16", "2001::/32")
)

#: The bytes read at a time from a body that has a ceiling.
_CHUNK: Final = 65536


class OutboundRefused(requests.exceptions.InvalidURL):
    """The request is not made, or its answer not kept.

    A ``RequestException`` and a ``ValueError``: every caller that takes a failed download or a
    malformed address takes this one too.
    """


def same_home(home_url: str, url: str) -> bool:
    """Whether an address is where the configured one's credentials may go.

    Args:
        home_url: The configured address.
        url: The address about to be requested.

    Returns:
        True for the same scheme, host and port, or the ``https`` form of an ``http`` configured
        address on the default ports. False when either cannot be read.
    """
    try:
        home, asked = parse_url(home_url), parse_url(url)
    except LocationParseError:
        return False
    if not home.host or not asked.host or _host_name(home.host) != _host_name(asked.host):
        return False
    ports = {"http": 80, "https": 443}
    home_port = home.port or ports.get(home.scheme or "")
    asked_port = asked.port or ports.get(asked.scheme or "")
    if home.scheme == asked.scheme:
        return home_port == asked_port
    return (home.scheme, home_port, asked.scheme, asked_port) == ("http", 80, "https", 443)


class _PeerRefused(Exception):
    """The address connected to is refused. No ``OSError``: ``urllib3`` must neither retry nor reword it."""


def _is_public(address: str) -> bool:
    """Whether an address is on the public Internet.

    Args:
        address: An IPv4 or IPv6 address, as the resolver writes it.

    Returns:
        True for a global unicast address, judged on the IPv4 address an IPv6 one carries.
    """
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address = ipaddress.ip_address(address.partition("%")[0])
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        elif ip in _NAT64:
            ip = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        elif ip.is_site_local or any(ip in carrier for carrier in _IPV4_CARRIERS):
            return False
    return ip.is_global and not ip.is_multicast


def check_address(url: str, trusted_hosts: Collection[str] = ()) -> None:
    """Refuse an address the server must not ask.

    Args:
        url: The address about to be requested.
        trusted_hosts: The host names the operator configured, asked wherever they are.

    Raises:
        OutboundRefused: Not HTTP(S), no host, or a host that is not wholly on the public Internet.
        requests.exceptions.ConnectionError: The host's name does not resolve.
    """
    # Parsed as the connection parses it (``urllib3``): two readings of one address must not differ.
    parsed = parse_url(url)
    if parsed.scheme not in ("http", "https") or not parsed.host:
        raise OutboundRefused("address refused: only http and https are asked")
    host = _host_name(parsed.host)
    if host in trusted_hosts:
        return
    try:
        found = _resolve(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as exc:
        raise requests.exceptions.ConnectionError(f"{host}: the name does not resolve") from exc
    if not found or not all(_is_public(str(one[4][0])) for one in found):
        raise OutboundRefused(f"address refused: {host} is not on the public Internet")


def _host_name(host: str) -> str:
    """Write a host as the trusted ones are written.

    Args:
        host: A host, an IPv6 address bracketed or not.

    Returns:
        It, bare and in lower case.
    """
    return host.strip("[]").lower()


def _judged_pools(trusted: Collection[str]) -> Mapping[str, type[HTTPConnectionPool]]:
    """Build the pools whose connections judge the address they reached.

    Args:
        trusted: The hosts connected to wherever they are.

    Returns:
        The pool of each scheme.
    """

    def judge(host: str, sock: socket.socket) -> socket.socket:
        """Keep a fresh connection only when its other end may be asked.

        Args:
            host: The name asked.
            sock: The connection, on which nothing was sent yet.

        Returns:
            It.

        Raises:
            _PeerRefused: Its other end is not on the public Internet.
        """
        if _host_name(host) not in trusted and not _is_public(str(sock.getpeername()[0])):
            sock.close()
            raise _PeerRefused(f"address refused: {host} is not on the public Internet")
        return sock

    class JudgedConnection(HTTPConnection):
        """An HTTP connection to a judged address."""

        def _new_conn(self) -> socket.socket:
            """Connect, then judge the other end.

            Returns:
                The connection.
            """
            return judge(self.host, super()._new_conn())

    class JudgedSecureConnection(HTTPSConnection):
        """An HTTPS connection to an address judged before the handshake."""

        def _new_conn(self) -> socket.socket:
            """Connect, then judge the other end.

            Returns:
                The connection.
            """
            return judge(self.host, super()._new_conn())

    class JudgedPool(HTTPConnectionPool):
        """The HTTP pool of judged connections."""

        ConnectionCls = JudgedConnection

    class JudgedSecurePool(HTTPSConnectionPool):
        """The HTTPS pool of judged connections."""

        ConnectionCls = JudgedSecureConnection

    return {"http": JudgedPool, "https": JudgedSecurePool}


class PublicOnlyAdapter(HTTPAdapter):
    """A ``requests`` adapter that judges every address before it connects, and bounds what it reads."""

    def __init__(
        self,
        *,
        trusted_url: str = "",
        max_bytes: int | None = None,
        deadline_s: float | None = None,
        credential_headers: Collection[str] = (),
    ) -> None:
        """Build the adapter.

        Args:
            trusted_url: The configured address whose host is asked wherever it is; empty for none.
            max_bytes: The heaviest body read for a caller that does not stream; ``None`` sets no ceiling.
            deadline_s: The longest such a body may take to arrive; ``None`` sets no deadline.
            credential_headers: Headers sent only to ``trusted_url`` (:func:`same_home`).
        """
        super().__init__()
        self._home = trusted_url
        self._credential_headers = tuple(credential_headers)
        try:
            host = parse_url(trusted_url).host if trusted_url else None
        except LocationParseError:
            # An address nobody can read trusts no host: its own requests fail, and never what builds the client.
            host = None
        self._trusted = frozenset({_host_name(host)}) if host else frozenset[str]()
        self.poolmanager.pool_classes_by_scheme = dict(_judged_pools(self._trusted))
        self._max_bytes = max_bytes
        self._deadline_s = deadline_s

    def send(
        self,
        request: requests.PreparedRequest,
        stream: bool = False,
        timeout: Any = None,
        verify: bool | str = True,
        cert: Any = None,
        proxies: Any = None,
    ) -> requests.Response:
        """Send one request, a redirect's hop included.

        Args:
            request: The prepared request.
            stream: Whether the caller reads the body itself, under its own ceiling.
            timeout: Seconds to connect, and between two reads.
            verify: Whether the certificate is verified.
            cert: The client certificate.
            proxies: The proxies.

        Returns:
            The response, its body already read when the adapter bounds it.

        Raises:
            OutboundRefused: The address is refused, or the body is too heavy or too slow.
            requests.exceptions.ConnectionError: The host's name does not resolve.
        """
        check_address(request.url or "", self._trusted)
        if self._credential_headers and not same_home(self._home, request.url or ""):
            # A copy: the redirects are built from the caller's request, so a hop back home carries them again.
            request = request.copy()
            for name in self._credential_headers:
                request.headers.pop(name, None)
        bounded = self._max_bytes is not None and not stream
        try:
            response = super().send(
                request, stream=stream or bounded, timeout=timeout, verify=verify, cert=cert, proxies=proxies
            )
        except _PeerRefused as exc:
            raise OutboundRefused(str(exc)) from exc
        if bounded:
            self._read(response)
        return response

    def _read(self, response: requests.Response) -> None:
        """Read a response's body whole, never past the ceiling nor the deadline.

        Args:
            response: The response, its body still on the wire.

        Raises:
            OutboundRefused: The body passes the ceiling or the deadline.
            requests.exceptions.ConnectionError: The connection broke, or stayed silent past its read timeout.
        """
        ends = None if self._deadline_s is None else time.monotonic() + self._deadline_s
        body = bytearray()
        try:
            # ``read1`` gives what has arrived: a full chunk waited for would let a slow sender past the deadline.
            while chunk := response.raw.read1(_CHUNK, decode_content=True):
                body.extend(chunk)
                if self._max_bytes is not None and len(body) > self._max_bytes:
                    raise OutboundRefused(f"answer refused: heavier than {self._max_bytes} bytes")
                if ends is not None and time.monotonic() > ends:
                    raise OutboundRefused("answer refused: slower than the time it may take")
        except HTTPError as exc:
            raise requests.exceptions.ConnectionError(f"the answer broke off: {exc}") from exc
        finally:
            response.close()
        # What ``Response.content`` answers once read: ``requests`` offers no other way to hand a body back.
        response._content = bytes(body)
        response._content_consumed = True  # type: ignore[attr-defined]


def guard_session(
    session: requests.Session,
    *,
    trusted_url: str = "",
    max_bytes: int | None = None,
    deadline_s: float | None = None,
    credential_headers: Collection[str] = (),
) -> None:
    """Send every HTTP(S) request of a session through :class:`PublicOnlyAdapter`.

    Args:
        session: The session.
        trusted_url: The configured address whose host is asked wherever it is.
        max_bytes: The heaviest body read for a call that does not stream.
        deadline_s: The longest such a body may take to arrive.
        credential_headers: Headers sent only to ``trusted_url``.
    """
    adapter = PublicOnlyAdapter(
        trusted_url=trusted_url, max_bytes=max_bytes, deadline_s=deadline_s, credential_headers=credential_headers
    )
    session.mount("http://", adapter)
    session.mount("https://", adapter)
