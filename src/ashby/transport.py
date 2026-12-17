"""Local stdio and authenticated HTTP/SSE transports."""

import hmac
import ipaddress
import json
import logging
import os
import re
from importlib.metadata import PackageNotFoundError, version

import uvicorn
from mcp.server import Server
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.auth.provider import AccessToken
from mcp.server.sse import SseServerTransport
from mcp.server.stdio import stdio_server
from mcp.server.transport_security import TransportSecurityMiddleware, TransportSecuritySettings
from starlette.applications import Starlette
from starlette.datastructures import Headers
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route

from . import policy

_DEV_VERSION = "0.0.0+dev"


def server_version() -> str:
    try:
        return version("mcp-ashby-connector")
    except PackageNotFoundError:
        return _DEV_VERSION


def _init_options(server: Server):
    options = server.create_initialization_options()
    options.server_name, options.server_version = "ashby-mcp", server_version()
    return options


async def run_stdio(server: Server) -> None:
    async with stdio_server() as streams:
        await server.run(*streams, _init_options(server))


def is_loopback_host(host: str) -> bool:
    host = host.strip().strip("[]").lower()
    try:
        return host == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _valid_token(value: str) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[!-~]{32,}", value) is not None


def _users(token: str | None) -> dict[str, policy.Actor]:
    credentials = {token: policy.SHARED} if token else {}
    try:
        users = json.loads(os.getenv("MCP_USERS", "{}"))
        if not isinstance(users, dict):
            raise ValueError
        for name, settings in users.items():
            role, secret = settings["role"], settings["token"]
            if (
                not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", name)
                or name in {"shared", "local"}
                or role not in {"reporter", "recruiter", "admin"}
                or not _valid_token(secret)
                or secret in credentials
            ):
                raise ValueError
            credentials[secret] = policy.Actor(name, role)
    except (ValueError, KeyError, TypeError):
        raise SystemExit("Invalid MCP_USERS configuration") from None
    return credentials


def resolve_bearer_token(host: str) -> str | None:
    token = os.getenv("MCP_BEARER_TOKEN", "").strip() or None
    if token and not _valid_token(token):
        raise SystemExit(
            "MCP_BEARER_TOKEN must be at least 32 printable ASCII characters without spaces"
        )
    if _users(token) or (is_loopback_host(host) and policy.env_flag("MCP_ALLOW_INSECURE")):
        return token
    raise SystemExit("Set MCP_BEARER_TOKEN or MCP_USERS. Only loopback tests may opt out.")


def bearer_authorized(authorization: str | None, expected_token: str) -> bool:
    scheme, _, token = (authorization or "").strip().partition(" ")
    if scheme.lower() != "bearer" or not expected_token:
        return False
    return hmac.compare_digest(token.strip().encode(), expected_token.encode())


def _allowed(name, *extra):
    values = [*os.getenv(name, "").split(","), *extra]
    return [value.strip() for value in values if value.strip()]


def build_http_app(server: Server, bearer_token: str | None):
    users = _users(bearer_token)
    hosts = ["localhost", "localhost:*", "127.0.0.1", "127.0.0.1:*", "[::1]", "[::1]:*"]
    hosts += _allowed("MCP_ALLOWED_HOSTS", os.getenv("RENDER_EXTERNAL_HOSTNAME", ""))
    security = TransportSecuritySettings(
        allowed_hosts=hosts,
        allowed_origins=_allowed("MCP_ALLOWED_ORIGINS"),
    )
    sse = SseServerTransport("/messages/", security_settings=security)
    guard = TransportSecurityMiddleware(security)

    async def stream(scope, receive, send):
        if error := await guard.validate_request(Request(scope, receive), is_post=False):
            return await error(scope, receive, send)
        async with sse.connect_sse(scope, receive, send) as streams:
            await server.run(*streams, _init_options(server))

    class Authorized:
        """Bind both sides of each SDK session to a principal without storing its secret."""

        def __init__(self, app):
            self.app = app

        async def __call__(self, scope, receive, send):
            header = Headers(scope=scope).get("authorization")
            actor = None if users else policy.SHARED
            for token, identity in users.items():
                if bearer_authorized(header, token):
                    actor = identity
            if actor is None:
                error = JSONResponse({"error": "unauthorized"}, 401, {"WWW-Authenticate": "Bearer"})
                return await error(scope, receive, send)
            principal = AccessToken(token="", client_id=actor.name, scopes=[])
            scope["user"] = AuthenticatedUser(principal)
            context = policy.session_actor.set(actor)
            try:
                await self.app(scope, receive, send)
            finally:
                policy.session_actor.reset(context)

    async def healthz(request):
        return JSONResponse({"ok": True, "auth_required": bool(users)})

    async def readyz(request):
        ready = bool(os.getenv("ASHBY_API_KEY", "").strip())
        return JSONResponse({"ready": ready}, 200 if ready else 503)

    return Starlette(
        routes=[
            Route("/healthz", healthz),
            Route("/readyz", readyz),
            Route("/sse", Authorized(stream), methods=["GET"]),
            Mount("/messages/", app=Authorized(sse.handle_post_message)),
        ]
    )


async def run_http(server: Server, host: str, port: int) -> None:
    token = resolve_bearer_token(host)
    if not os.getenv("ASHBY_API_KEY", "").strip():
        raise SystemExit("ASHBY_API_KEY is required for HTTP")
    if not _users(token):
        logging.getLogger(__name__).warning("Serving local HTTP without authentication")
    app = build_http_app(server, token)
    config = uvicorn.Config(
        app, host, port, limit_concurrency=64, access_log=False, log_level="info"
    )
    await uvicorn.Server(config).serve()
