"""The v1 sub-application, mounted under ``/api/v1`` by ``http_v1/standalone.py``.

A mounted sub-application rather than a router: it carries its own exception
handlers (``Problem``) and its own OpenAPI document. Starlette never runs a
mounted application's lifespan, so the parent's lifespan enters :func:`v1_lifespan`.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
from typing import Any, Final

from fastapi import APIRouter, Depends, FastAPI
from fastapi.routing import APIRoute

from personalscraper.app.accounts.requirements import OPERATION_RIGHTS
from personalscraper.app.accounts.rights import Public
from personalscraper.app.library.cut_short import settle_what_is_due
from personalscraper.app.relay import init_redis_pool, read_stream_loop
from personalscraper.app.services import AppServices
from personalscraper.app.system.components import ComponentWatch, LeaseWatch
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.http_v1.body_limit import BodyLimit
from personalscraper.http_v1.contract import PROBLEM_RESPONSES
from personalscraper.http_v1.contract import V1_PREFIX as V1_PREFIX  # re-exported: the standalone host mounts v1 there
from personalscraper.http_v1.idempotency import idempotency_guard, install_idempotency
from personalscraper.http_v1.perimeter import ActorResolver, v1_perimeter
from personalscraper.http_v1.problem import ProblemOnCrash, install_problem_handlers
from personalscraper.http_v1.relay_registry import AddressedRegistry
from personalscraper.http_v1.routes import (
    accounts,
    acquisition,
    acquisition_queue,
    acquisition_reads,
    acquisition_runs,
    acts,
    assistant,
    authentication,
    configuration,
    cross_seed,
    decisions,
    downloads,
    events,
    explore,
    library,
    maintenance,
    maintenance_runs,
    media,
    notifications,
    off_catalogue,
    owed,
    pipeline,
    playback,
    remote,
    staging,
    system,
    trackers,
)
from personalscraper.http_v1.security_headers import SecurityHeaders
from personalscraper.http_v1.session_cookie import SessionActorResolver, SessionRenewalCookie
from personalscraper.logger import get_logger

log = get_logger("http_v1.app")

#: The OpenAPI document's ``info.version``, fixed as v0's is: the package version would
#: move the committed ``contract/openapi.generated.json`` with every release. ``readVersion``
#: serves the running version.
_DOCUMENT_VERSION: Final = "0.1.0"

#: The methods that write: a route taking one honours an ``Idempotency-Key``.
_UNSAFE_METHODS: Final = frozenset({"POST", "PUT", "PATCH", "DELETE"})

#: The writes whose answer carries a secret shown once: no ``Idempotency-Key`` keeps it in ``app.db``.
_ANSWER_NEVER_STORED: Final = frozenset({"createAssistantAccess"})

#: What a write taking an ``Idempotency-Key`` may answer besides its own answers: the 409 of
#: ``request.key_reused`` and ``request.in_progress``.
_IDEMPOTENCY_RESPONSES: Final[dict[int | str, dict[str, Any]]] = {409: PROBLEM_RESPONSES[409]}

#: The schemas FastAPI adds for the 422 it declares on every operation with a body or a parameter.
_VALIDATION_SCHEMAS: Final = ("HTTPValidationError", "ValidationError")


def _is_validation_answer(answer: dict[str, Any] | None) -> bool:
    """Whether an operation's answer is the one FastAPI declares for an invalid request.

    Args:
        answer: The declared answer, if any.

    Returns:
        True when its body is FastAPI's ``HTTPValidationError``.
    """
    schema = (answer or {}).get("content", {}).get("application/json", {}).get("schema", {})
    return str(schema.get("$ref", "")).endswith("/HTTPValidationError")


def _without_validation_answers(build: Callable[[], dict[str, Any]]) -> Callable[[], dict[str, Any]]:
    """Wrap an application's ``openapi`` so its document declares none of FastAPI's 422.

    FastAPI declares a 422 ``HTTPValidationError`` on every operation with a body or a
    parameter; v1 answers an invalid request 400 ``request.invalid`` (``problem.py``), so
    that 422 would be a status v1 never answers, against the contract (DESIGN C.4). A 422
    a route declares itself is a refusal it does answer: it stays.

    Args:
        build: FastAPI's own ``openapi``, which builds the document once and caches it.

    Returns:
        The replacement, removing those 422 answers and their then orphan schemas.
    """

    def openapi() -> dict[str, Any]:
        """Build (or read back) the document, without FastAPI's 422.

        Returns:
            The document.
        """
        document = build()
        for item in document.get("paths", {}).values():
            for operation in item.values():
                if isinstance(operation, dict) and _is_validation_answer(operation.get("responses", {}).get("422")):
                    del operation["responses"]["422"]
        schemas = document.get("components", {}).get("schemas", {})
        for name in _VALIDATION_SCHEMAS:
            schemas.pop(name, None)
        return document

    return openapi


def _takes_idempotency_key(route: object) -> bool:
    """Whether a route writes for a signed-in account, and so honours an ``Idempotency-Key``.

    A public door (signing in) is left out: no account scopes its key, and its answer's
    worth is a session cookie, which is never stored.

    Args:
        route: One route of a route module's router.

    Returns:
        True for an API route taking a mutating method whose operation is not public and whose
        answer may be stored.
    """
    if not isinstance(route, APIRoute) or not (route.methods or set()) & _UNSAFE_METHODS:
        return False
    if route.operation_id in _ANSWER_NEVER_STORED:
        return False
    return not isinstance(OPERATION_RIGHTS.get(route.operation_id or ""), Public)


def include_v1_router(app: FastAPI, router: APIRouter) -> None:
    """Include one route module under the perimeter — the only way a v1 route is added.

    Each route is included on its own, in the module's order, so a write for a signed-in
    account carries :func:`~personalscraper.http_v1.idempotency.idempotency_guard` right
    after the perimeter (it reads the account the perimeter resolves), and no other does;
    such a write declares the 409 the guard's refusals answer.

    Args:
        app: The v1 sub-application.
        router: The route module's router.
    """
    for route in router.routes:
        if _takes_idempotency_key(route):
            app.include_router(
                APIRouter(routes=[route]),
                dependencies=[Depends(v1_perimeter), Depends(idempotency_guard)],
                responses=_IDEMPOTENCY_RESPONSES,
            )
        else:
            app.include_router(APIRouter(routes=[route]), dependencies=[Depends(v1_perimeter)])


def create_v1_app(
    config: Config,
    settings: Settings,
    services: AppServices,
    *,
    resolver: ActorResolver | None = None,
) -> FastAPI:
    """Build the v1 sub-application: its routes, its ``Problem`` handlers, its own OpenAPI document.

    No interactive documentation and no served OpenAPI route: every route it serves goes
    through the perimeter but the event stream, which authorises its own deliveries. Its
    document is read with ``.openapi()``.

    Args:
        config: The typed configuration.
        settings: The env-var settings.
        services: The application services every route calls.
        resolver: Resolves a request's session to an actor; ``None`` reads the
            ``tm_v1_session`` cookie through ``services.sessions``
            (:class:`SessionActorResolver`).

    Returns:
        The sub-application, ready to mount at :data:`V1_PREFIX`.
    """
    app = FastAPI(
        title="TorrentMate",
        version=_DOCUMENT_VERSION,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.config = config
    app.state.settings = settings
    app.state.services = services
    app.state.actor_resolver = resolver if resolver is not None else SessionActorResolver(services.sessions)
    app.openapi = _without_validation_answers(app.openapi)  # type: ignore[method-assign]
    app.state.relay_registry = AddressedRegistry(services.sessions.actor_of)
    # The stream's client, built by ``v1_lifespan``; ``None`` where nothing relays.
    app.state.redis = None
    install_problem_handlers(app)
    # Innermost: the body is counted before anything reads it.
    app.add_middleware(BodyLimit)
    app.add_middleware(ProblemOnCrash)
    # Outside ``ProblemOnCrash``: a crash's 500 releases the key's claim instead of storing it.
    install_idempotency(app)
    # Outermost: a renewed session's cookie rides even on the 500 ``ProblemOnCrash`` answers.
    app.add_middleware(SessionRenewalCookie, web=config.web)
    app.add_middleware(SecurityHeaders)
    include_v1_router(app, authentication.router)
    include_v1_router(app, assistant.router)
    include_v1_router(app, accounts.router)
    include_v1_router(app, notifications.router)
    include_v1_router(app, system.router)
    include_v1_router(app, maintenance.router)
    include_v1_router(app, media.router)
    include_v1_router(app, explore.router)
    include_v1_router(app, library.router)
    include_v1_router(app, off_catalogue.router)
    include_v1_router(app, owed.router)
    include_v1_router(app, acts.router)
    include_v1_router(app, pipeline.router)
    include_v1_router(app, maintenance_runs.router)
    include_v1_router(app, acquisition.router)
    include_v1_router(app, acquisition_reads.router)
    include_v1_router(app, acquisition_runs.router)
    include_v1_router(app, acquisition_queue.router)
    include_v1_router(app, staging.router)
    include_v1_router(app, decisions.router)
    include_v1_router(app, trackers.router)
    include_v1_router(app, downloads.router)
    include_v1_router(app, cross_seed.router)
    include_v1_router(app, playback.router)
    include_v1_router(app, remote.router)
    include_v1_router(app, configuration.router)
    # Outside the perimeter, which authorises requests: the stream refuses by close code and
    # authorises every delivery itself (``routes/events.py``). The only such route.
    app.include_router(events.router)
    return app


@asynccontextmanager
async def _relaying(v1_app: FastAPI) -> AsyncIterator[None]:
    """Serve the event stream while the sub-application does: its pings and, where ``web.enabled``, its read loop.

    v1 reads the stream with its own loop on its own pool; v0's relay is untouched.

    Args:
        v1_app: The sub-application; one with no relay registry (none built by
            :func:`create_v1_app`) relays nothing.

    Yields:
        Nothing; on exit, the tasks are cancelled and the pool closed.
    """
    registry: AddressedRegistry | None = getattr(v1_app.state, "relay_registry", None)
    if registry is None:
        yield
        return
    config: Config = v1_app.state.config
    tasks = [asyncio.create_task(registry.ping_forever())]
    if config.web.enabled:
        v1_app.state.redis = await init_redis_pool(config.web)
        tasks.append(asyncio.create_task(read_stream_loop(v1_app.state.redis, registry, config.web.stream_key)))
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        if v1_app.state.redis is not None:
            await v1_app.state.redis.aclose()
            v1_app.state.redis = None


@asynccontextmanager
async def v1_lifespan(v1_app: FastAPI | None) -> AsyncIterator[None]:
    """The v1 sub-application's lifespan, entered by the parent's (Starlette runs no mount's).

    Args:
        v1_app: The mounted sub-application, or ``None`` where v1 is not mounted.

    Yields:
        Nothing; while it serves, the supervisor's lease is watched (K8 DESIGN § 2.5, O-2) and, where
        ``web.enabled``, the event stream is read to v1's sockets; on exit, the sub-application's
        services are closed.
    """
    if v1_app is None:
        yield
        return
    services: AppServices = v1_app.state.services
    lease_watch = LeaseWatch(services.app_store, ComponentWatch(services.app_store, services.event_bus))
    lease_watch.start()
    # THE SUPERVISOR MAY BE DOWN: a web process that died while it deleted or filed settles it as it starts again.
    threading.Thread(target=settle_what_is_due, args=(services,), name="cut-deletions", daemon=True).start()
    try:
        # Left before the services close: the relay reads sessions in their store.
        async with _relaying(v1_app):
            yield
    finally:
        # First: its look reads the store the services close, and its push goes out through their relay.
        lease_watch.stop()
        services.close()
