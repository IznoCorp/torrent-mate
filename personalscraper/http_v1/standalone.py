"""The standalone v1 server: the v1 sub-application in a process of its own, behind a reverse proxy.

This is v1's web process in every environment. It mounts
:func:`~personalscraper.http_v1.app.create_v1_app` at :data:`~personalscraper.http_v1.app.V1_PREFIX`
(its routes are prefix-less) and, when it is given one, the published interface on every other
path (:mod:`~personalscraper.http_v1.interface`), and the MCP endpoint at ``/mcp``
(:mod:`~personalscraper.http_v1.mcp`); no v0 route. Building it brings an
existing index to the code's schema, and refuses one newer than the code. Answers over 1 KB are
compressed here, whatever the reverse proxy does. Starlette runs no mounted application's
lifespan, so the parent's enters :func:`~personalscraper.http_v1.app.v1_lifespan`.

The reverse proxy terminates TLS and keeps ``Host``; its ``X-Forwarded-Proto`` is trusted
from the given proxy addresses only, so the perimeter's cross-origin check compares an
``https`` Origin with the scheme the proxy received, and a forged header from anywhere
else changes nothing.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Final

from fastapi import FastAPI
from starlette.middleware.gzip import GZipMiddleware
from starlette.routing import Route
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from personalscraper import __version__
from personalscraper.app.composition import build_app_services, ensure_index_schema
from personalscraper.conf.environment import current_environment
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.http_v1.app import V1_PREFIX, create_v1_app, v1_lifespan
from personalscraper.http_v1.interface import add_interface
from personalscraper.http_v1.mcp import MCP_PATH
from personalscraper.http_v1.mcp.endpoint import McpEndpoint
from personalscraper.http_v1.security_headers import SecurityHeaders

if TYPE_CHECKING:
    from personalscraper.api.metadata.registry import ProviderRegistry

#: The reverse proxy runs on the same machine: only loopback is trusted by default.
DEFAULT_TRUSTED_PROXIES: Final = "127.0.0.1"

#: The smallest answer worth compressing, in bytes.
_COMPRESS_FROM_BYTES: Final = 1024


def build_standalone_v1_app(
    config: Config,
    settings: Settings,
    *,
    event_bus: EventBus,
    providers: ProviderRegistry | None = None,
    trusted_proxies: str = DEFAULT_TRUSTED_PROXIES,
    interface: Path | None = None,
) -> FastAPI:
    """Build the standalone v1 application: v1 mounted at ``/api/v1``, behind the trusted proxy.

    Args:
        config: The typed configuration; its ``data_dir`` and ``PERSONALSCRAPER_ENV`` name
            the ``app`` store the services open on first use.
        settings: The env-var settings.
        trusted_proxies: The addresses whose ``X-Forwarded-*`` headers are believed, in
            uvicorn's ``trusted_hosts`` form (comma-separated).
        event_bus: The process's bus, which the caller may stream to Redis.
        providers: The process's registry, from its application context, so a provider's
            health is one per process; its owner closes it. ``None`` lets the services
            build their own on first use.
        interface: A published application build to serve behind the session; ``None``
            serves ``/api/v1`` alone.

    Returns:
        The parent application; its lifespan closes the v1 services on exit.

    Raises:
        SqliteSchemaNewerError: The index's schema is newer than the code's.
        FileNotFoundError: ``interface`` is no published build.
    """
    ensure_index_schema(config)
    services = build_app_services(config, settings, event_bus=event_bus, providers=providers)
    v1_app = create_v1_app(config, settings, services)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        """Enter the mounted v1 application's lifespan.

        Args:
            _app: The parent application.

        Yields:
            Nothing; on exit, the v1 services are closed.
        """
        async with v1_lifespan(v1_app):
            yield

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.mount(V1_PREFIX, v1_app)
    # Before the interface, whose route takes every other path. A class instance: Starlette hands it
    # every method.
    endpoint = McpEndpoint(v1_app, services.assistant_accesses, enabled=config.mcp.enabled, version=__version__)
    app.router.routes.append(Route(MCP_PATH, endpoint=endpoint))
    if interface is not None:
        add_interface(app, interface, services.sessions, current_environment().value, services.build_info.commit)
    app.add_middleware(GZipMiddleware, minimum_size=_COMPRESS_FROM_BYTES)
    app.add_middleware(ProxyHeadersMiddleware, trusted_hosts=trusted_proxies)
    # Outside the mount: a path v1 does not own (the parent's 404) carries them too.
    app.add_middleware(SecurityHeaders)
    return app
