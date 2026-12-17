"""Transport layer — stdio (for Claude Code) and HTTP+SSE (for Claude Cowork / Render)."""

import hmac
import ipaddress
import json
import logging
import os
import re
from importlib.metadata import PackageNotFoundError, version

import mcp.server.stdio
from mcp.server import NotificationOptions, Server
from mcp.server.models import InitializationOptions

from . import policy

logger = logging.getLogger("ashby.transport")

_LOOPBACK_NAMES = frozenset({"localhost", "127.0.0.1", "::1"})
# Distribution name from pyproject.toml `[project] name`.
_DIST_NAME = "mcp-ashby-connector"
_DEV_VERSION = "0.0.0+dev"


def server_version() -> str:
    """The version advertised to MCP clients during `initialize`.

    Read from the installed distribution's metadata so it tracks
    `pyproject.toml` automatically. Falls back to a dev marker when the
    package isn't installed (e.g. running straight from a checkout with
    `src/` on PYTHONPATH).
    """
    try:
        return version(_DIST_NAME)
    except PackageNotFoundError:
        return _DEV_VERSION


def _init_options(server: Server) -> InitializationOptions:
    return InitializationOptions(
        server_name="ashby-mcp",
        server_version=server_version(),
        instructions=server.instructions,
        capabilities=server.get_capabilities(
            notification_options=NotificationOptions(),
            experimental_capabilities={},
        ),
    )


async def run_stdio(server: Server) -> None:
    """Run the MCP server over stdio — for Claude Code and other local clients."""
    async with mcp.server.stdio.stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, _init_options(server))


# ---------------------------------------------------------------------------
# HTTP+SSE — auth
# ---------------------------------------------------------------------------


def is_loopback_host(host: str) -> bool:
    """True only for binds that cannot be reached from another machine.

    Anything that is not provably loopback (0.0.0.0, ::, a LAN address, a
    hostname we can't resolve here) counts as public, so the caller fails
    closed.
    """
    host = host.strip().strip("[]").lower()
    if host in _LOOPBACK_NAMES:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _users(token: str | None) -> dict[str, policy.Actor]:
    credentials = {}
    if token:
        credentials[token] = policy.Actor("shared", "reporter")
    try:
        users = json.loads(os.environ.get("MCP_USERS", "{}"))
        if not isinstance(users, dict):
            raise ValueError
        for name, settings in users.items():
            role = settings["role"]
            secret = settings["token"]
            if (
                not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", name)
                or name in {"shared", "local"}
                or role not in {"reporter", "recruiter", "admin"}
                or not isinstance(secret, str)
                or len(secret) < 32
                or not secret.isascii()
                or not secret.isprintable()
                or " " in secret
                or secret in credentials
            ):
                raise ValueError
            credentials[secret] = policy.Actor(name, role)
    except (ValueError, KeyError, TypeError):
        raise SystemExit("Invalid MCP_USERS configuration") from None
    return credentials


def resolve_bearer_token(host: str) -> str | None:
    token = os.getenv("MCP_BEARER_TOKEN", "").strip() or None
    if token and (
        len(token) < 32 or not token.isascii() or not token.isprintable() or " " in token
    ):
        raise SystemExit(
            "MCP_BEARER_TOKEN must be at least 32 printable ASCII characters without spaces"
        )
    if _users(token) or (is_loopback_host(host) and policy.env_flag("MCP_ALLOW_INSECURE")):
        return token
    raise SystemExit("Set MCP_BEARER_TOKEN or MCP_USERS. Only loopback tests may opt out.")


def bearer_authorized(authorization: str | None, expected_token: str) -> bool:
    """Constant-time check of an `Authorization: Bearer <token>` header value."""
    if not authorization or not expected_token:
        return False
    scheme, _, credential = authorization.strip().partition(" ")
    if scheme.lower() != "bearer":
        return False
    return hmac.compare_digest(credential.strip().encode("utf-8"), expected_token.encode("utf-8"))


# ---------------------------------------------------------------------------
# HTTP+SSE — app
# ---------------------------------------------------------------------------


def build_http_app(server: Server, bearer_token: str | None):
    """Bind SSE sessions to credential identities. Shared credentials are reporting-only."""
    from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
    from mcp.server.auth.provider import AccessToken
    from mcp.server.sse import SseServerTransport
    from mcp.server.transport_security import TransportSecuritySettings
    from starlette.applications import Starlette
    from starlette.datastructures import Headers
    from starlette.requests import Request
    from starlette.responses import JSONResponse, Response
    from starlette.routing import Mount, Route

    users = _users(bearer_token)
    hosts = ["localhost", "localhost:*", "127.0.0.1", "127.0.0.1:*", "[::1]", "[::1]:*"]
    extra = os.getenv("MCP_ALLOWED_HOSTS", "").split(",") + [
        os.getenv("RENDER_EXTERNAL_HOSTNAME", "")
    ]
    hosts.extend(h.strip() for h in extra if h.strip())
    origins = [o.strip() for o in os.getenv("MCP_ALLOWED_ORIGINS", "").split(",") if o.strip()]
    security = TransportSecuritySettings(allowed_hosts=hosts, allowed_origins=origins)
    sse = SseServerTransport("/messages/", security_settings=security)

    def authenticate(scope) -> policy.Actor | None:
        header = Headers(scope=scope).get("authorization")
        actor = None if users else policy.Actor("shared", "reporter")
        for token, identity in users.items():
            if bearer_authorized(header, token):
                actor = identity
        if actor:
            # SDK compares this principal on the SSE and POST requests. Keep bearer
            # material out of the session and its diagnostic representation.
            scope["user"] = AuthenticatedUser(
                AccessToken(token="", client_id=actor.name, scopes=[])
            )
        return actor

    def _unauthorized() -> Response:
        return JSONResponse(
            {"error": "unauthorized"}, status_code=401, headers={"WWW-Authenticate": "Bearer"}
        )

    async def handle_sse(request: Request) -> Response:
        actor = authenticate(request.scope)
        if actor is None:
            return _unauthorized()
        context = policy.session_actor.set(actor)
        try:
            # Validate before streaming so invalid hosts/origins get ordinary HTTP errors.
            from mcp.server.transport_security import TransportSecurityMiddleware

            if error := await TransportSecurityMiddleware(security).validate_request(
                request, is_post=False
            ):
                return error
            async with sse.connect_sse(request.scope, request.receive, request._send) as streams:
                await server.run(*streams, _init_options(server))
        finally:
            policy.session_actor.reset(context)
        return Response()

    async def handle_messages(scope, receive, send) -> None:
        if authenticate(scope) is None:
            await _unauthorized()(scope, receive, send)
            return
        await sse.handle_post_message(scope, receive, send)

    async def healthz(_request: Request) -> Response:
        return JSONResponse({"ok": True, "auth_required": bool(users)})

    async def readyz(_request: Request) -> Response:
        ready = bool(os.getenv("ASHBY_API_KEY", "").strip())
        return JSONResponse({"ready": ready}, status_code=200 if ready else 503)

    return Starlette(
        routes=[
            Route("/healthz", endpoint=healthz),
            Route("/readyz", endpoint=readyz),
            Route("/sse", endpoint=handle_sse),
            Mount("/messages/", app=handle_messages),
        ]
    )


async def run_http(server: Server, host: str, port: int) -> None:
    import uvicorn

    token = resolve_bearer_token(host)
    if not os.getenv("ASHBY_API_KEY", "").strip():
        raise SystemExit("ASHBY_API_KEY is required for HTTP")
    if not _users(token):
        logger.warning("Serving local HTTP without authentication")
    config = uvicorn.Config(
        build_http_app(server, token),
        host=host,
        port=port,
        limit_concurrency=64,
        log_level="info",
        access_log=False,
    )
    await uvicorn.Server(config).serve()
