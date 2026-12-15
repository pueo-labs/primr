"""A2A server for Primr — exposes research capabilities via Agent-to-Agent protocol.

Builds a Starlette app with A2A routes. Shares the PrimrMCPServer instance
for unified job store, rate limiter, and security middleware.

Requires: pip install primr[a2a]
"""

from __future__ import annotations

import logging
from typing import Any

from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes import create_agent_card_routes, create_jsonrpc_routes
from a2a.utils.constants import AGENT_CARD_WELL_KNOWN_PATH
from starlette.applications import Starlette

from primr.a2a.agent_card import build_agent_card
from primr.a2a.call_context import PrimrA2ACallContextBuilder
from primr.a2a.executor import PrimrAgentExecutor
from primr.a2a.task_store import PrimrTaskStore
from primr.mcp_server.resource_auth import TRUSTED_LOCAL_A2A_AUTH_CONTEXT
from primr.mcp_server.server_context import MCPServerContext

logger = logging.getLogger(__name__)


class PrimrA2AServer:
    """A2A server wrapping Primr's research pipeline.

    Can run standalone or be co-hosted with the MCP server.
    """

    def __init__(
        self,
        mcp_server: MCPServerContext,
        host: str = "127.0.0.1",
        port: int = 9000,
        require_auth: bool = True,
        public_path: str = "/",
        allow_plaintext: bool = False,
    ):
        """
        Args:
            public_path: The URL path the A2A app is reachable at. Must
                match the actual mount: "/" when running standalone (the
                A2A app owns the uvicorn server), "/a2a/" when co-hosted
                under the MCP Starlette app. The advertised interface URL
                is built from (host, port, public_path) so clients that
                follow the agent card land on a real listener.
        """
        self._mcp = mcp_server
        self.host = host
        self.port = port
        self.require_auth = require_auth
        self.public_path = public_path
        self.allow_plaintext = allow_plaintext
        self._trusted_local_unauthenticated = not require_auth and _is_loopback_host(host)
        if not require_auth and not self._trusted_local_unauthenticated:
            raise ValueError("Unauthenticated A2A requires a loopback host")

        # A2A components
        self._task_store = PrimrTaskStore(mcp_server.job_store, mcp_server=mcp_server)
        self._executor = PrimrAgentExecutor(mcp_server, self._task_store)
        self._agent_card = build_agent_card(host=host, port=port, path=public_path)

    @property
    def task_store(self) -> PrimrTaskStore:
        return self._task_store

    @property
    def agent_card(self):
        return self._agent_card

    def build_app(self) -> Starlette:
        """Build the Starlette ASGI application with A2A routes.

        Returns:
            Configured Starlette application.
        """
        request_handler = DefaultRequestHandler(
            agent_executor=self._executor,
            task_store=self._task_store,
            agent_card=self._agent_card,
        )
        context_builder = PrimrA2ACallContextBuilder(
            trusted_local_unauthenticated=self._trusted_local_unauthenticated,
        )
        # Protocol 1.0 serves the card at agent-card.json. The 0.3 path stays
        # as an alias. JSON-RPC keeps tasks/get and the other 0.3 methods on
        # the same endpoint so existing clients keep working.
        legacy_card_path = "/.well-known/agent.json"
        app = Starlette(
            routes=[
                *create_agent_card_routes(
                    self._agent_card,
                    card_url=AGENT_CARD_WELL_KNOWN_PATH,
                ),
                *create_agent_card_routes(
                    self._agent_card,
                    card_url=legacy_card_path,
                ),
                *create_jsonrpc_routes(
                    request_handler,
                    "/",
                    context_builder=context_builder,
                    enable_v0_3_compat=True,
                ),
            ]
        )
        app = self._with_auth_context(app)

        # Add auth middleware if required. Fail CLOSED: if auth setup raises
        # (e.g. AuthConfig.from_env() rejects a short/placeholder MCP_JWT_SECRET
        # in cloud mode), let the exception abort startup rather than silently
        # serving the agent unauthenticated. This matches the MCP server, which
        # also does not swallow auth-setup failures.
        if self.require_auth:
            from primr.mcp_server.auth import (
                AuthConfig,
                PrimrTokenVerifier,
                create_auth_middleware,
            )

            config = AuthConfig.from_env()
            verifier = PrimrTokenVerifier(config)
            auth_middleware = create_auth_middleware(verifier)
            app = auth_middleware(app)
            logger.info("A2A server: authentication enabled")

        app = self._with_transport_security(app)
        return app

    def _with_transport_security(self, app: Any) -> Any:
        """Enforce Host and Origin allowlists to block DNS-rebinding and cross-origin POSTs."""
        import fnmatch

        from starlette.responses import JSONResponse

        from primr.config.mcp import mcp_http_allowlists

        allowed_hosts, allowed_origins = mcp_http_allowlists(self.host, self.port)
        host_patterns = tuple(allowed_hosts)
        origin_patterns = tuple(allowed_origins)

        async def _guarded_app(scope, receive, send):
            if scope.get("type") == "http":
                in_process_asgi_test = (
                    isinstance(scope.get("server"), tuple)
                    and len(scope["server"]) == 2
                    and scope["server"][0] in {"test", "testserver"}
                )
                host_values: list[str] = []
                origin_values: list[str] = []
                for k, v in scope.get("headers") or ():
                    name = k.decode("latin-1").lower()
                    val = v.decode("latin-1").strip()
                    if name == "host":
                        host_values.append(val)
                    elif name == "origin":
                        origin_values.append(val)
                if not in_process_asgi_test:
                    if (
                        len(host_values) != 1
                        or not host_values[0]
                        or not any(
                            fnmatch.fnmatchcase(host_values[0].lower(), p.lower())
                            for p in host_patterns
                        )
                    ):
                        response = JSONResponse({"error": "invalid_host"}, status_code=421)
                        await response(scope, receive, send)
                        return
                    if len(origin_values) > 1 or (
                        len(origin_values) == 1
                        and origin_values[0]
                        and not any(
                            fnmatch.fnmatchcase(origin_values[0].lower(), p.lower())
                            for p in origin_patterns
                        )
                    ):
                        response = JSONResponse({"error": "invalid_origin"}, status_code=403)
                        await response(scope, receive, send)
                        return
            await app(scope, receive, send)

        return _guarded_app

    def _with_auth_context(self, app: Any) -> Any:
        """Bridge authenticated A2A HTTP requests into shared tool context."""

        async def _app(scope, receive, send):
            auth_context = self._mcp._auth_context_from_scope(scope)
            if auth_context is None and self._trusted_local_unauthenticated:
                auth_context = TRUSTED_LOCAL_A2A_AUTH_CONTEXT
            token = self._mcp._auth_context_var.set(auth_context)
            try:
                await app(scope, receive, send)
            finally:
                self._mcp._auth_context_var.reset(token)

        return _app

    async def run(self) -> None:
        """Run the A2A server standalone with uvicorn."""
        import uvicorn

        if not _is_loopback_host(self.host) and not self.allow_plaintext:
            raise ValueError(
                f"Refusing to bind plaintext A2A HTTP on non-loopback host {self.host!r} "
                "without allow_plaintext=True (terminate TLS in front and opt in explicitly)."
            )

        app = self.build_app()

        logger.info(
            "Starting Primr A2A server on %s:%d",
            self.host,
            self.port,
        )

        config = uvicorn.Config(
            app,
            host=self.host,
            port=self.port,
            log_level="info",
        )
        server = uvicorn.Server(config)
        async with self._mcp.controller_lifecycle():
            await server.serve()


def _is_loopback_host(host: str) -> bool:
    """Return whether a listener host is explicitly loopback-only."""
    return host.casefold() in {"127.0.0.1", "localhost", "::1"}
