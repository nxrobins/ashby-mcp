"""Real loopback transport checks with synthetic credentials and data."""

import asyncio
import json
import socket
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
import uvicorn
from async_timeout import timeout
from mcp import ClientSession
from mcp.client.sse import sse_client
from mcp.client.stdio import StdioServerParameters, stdio_client
from starlette.testclient import TestClient

from ashby import policy
from ashby.client import AshbyClient
from ashby.server import server
from ashby.transport import build_http_app, resolve_bearer_token, run_http

TOKEN = "A" * 40
USERS = {
    "alice": {"role": "recruiter", "token": "B" * 40},
    "bob": {"role": "admin", "token": "C" * 40},
}


def auth(token):
    return {"Authorization": "Bearer " + token}


@asynccontextmanager
async def serve(app):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        instance = uvicorn.Server(
            uvicorn.Config(
                app,
                access_log=False,
                log_level="error",
                lifespan="off",
                timeout_graceful_shutdown=2,
            )
        )
        task = asyncio.create_task(instance.serve(sockets=[sock]))
        try:
            async with timeout(10):
                while not instance.started:
                    await asyncio.sleep(0.01)
                yield f"http://127.0.0.1:{sock.getsockname()[1]}"
        finally:
            instance.should_exit = True
            await task


async def test_http_identity_isolation_and_session_ownership(monkeypatch, tmp_path, ashby_client):
    monkeypatch.setenv("MCP_TRANSPORT", "http")
    monkeypatch.setenv("MCP_USERS", json.dumps(USERS))
    monkeypatch.setenv("ASHBY_READ_ONLY", "0")
    monkeypatch.setenv("ASHBY_APPROVAL_DB", str(tmp_path / "db"))
    ashby_client._http_client = httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda req: httpx.Response(200, json={"success": True, "results": [{"id": "j1"}]})
        )
    )
    async with serve(build_http_app(server, TOKEN)) as url:
        async with sse_client(url + "/sse", headers=auth(USERS["alice"]["token"])) as streams:
            async with ClientSession(*streams) as session:
                await session.initialize()
                names = {t.name for t in (await session.list_tools()).tools}
                assert "create_candidate" in names and "anonymize_candidate" not in names
                assert (
                    await session.call_tool("anonymize_candidate", {"candidateId": "x"})
                ).isError
                result = await session.call_tool("list_jobs", {})
                assert result.structuredContent["results"] == [{"id": "j1"}]
                async with sse_client(url + "/sse", headers=auth(TOKEN)) as reporter:
                    async with ClientSession(*reporter) as limited:
                        await limited.initialize()
                        assert "create_candidate" not in {
                            t.name for t in (await limited.list_tools()).tools
                        }
                        assert (
                            await limited.call_tool("create_candidate", {"name": "Test"})
                        ).isError
                assert "create_candidate" in {t.name for t in (await session.list_tools()).tools}
        async with httpx.AsyncClient(base_url=url) as client:
            async with client.stream("GET", "/sse", headers=auth(USERS["alice"]["token"])) as r:
                async for line in r.aiter_lines():
                    if line.startswith("data: "):
                        endpoint = line.removeprefix("data: ")
                        break
                response = await client.post(endpoint, headers=auth(USERS["bob"]["token"]), json={})
                assert response.status_code == 404
    # Revocation takes effect at restart, which also drops any existing sessions.
    monkeypatch.setenv("MCP_USERS", "{}")
    async with (
        serve(build_http_app(server, TOKEN)) as url,
        httpx.AsyncClient(base_url=url) as client,
    ):
        assert (await client.get("/sse", headers=auth(USERS["alice"]["token"]))).status_code == 401


def test_allowed_hosts_origins_and_readiness(monkeypatch):
    monkeypatch.setenv("MCP_ALLOWED_HOSTS", "mcp.example.org")
    monkeypatch.setenv("MCP_ALLOWED_ORIGINS", "https://example.org")
    client = TestClient(build_http_app(server, TOKEN), base_url="https://mcp.example.org")
    assert client.get("/readyz").status_code == 200
    monkeypatch.setenv("ASHBY_API_KEY", "  ")
    assert client.get("/readyz").status_code == 503
    assert client.get("/healthz").status_code == 200
    assert (
        client.get("/sse", headers={**auth(TOKEN), "Host": "untrusted.invalid"}).status_code == 421
    )
    assert (
        client.get("/sse", headers={**auth(TOKEN), "Origin": "https://unknown.invalid"}).status_code
        == 403
    )
    for headers in (auth(TOKEN), {**auth(TOKEN), "Origin": "https://example.org"}):
        assert client.post("/messages/", headers=headers, json={}).status_code == 400


@pytest.mark.parametrize(
    "name,value",
    [
        ("MCP_TRANSPORT", "htttp"),
        ("ASHBY_READ_ONLY", "treu"),
        ("ASHBY_READ_ONLY", ""),
        ("ASHBY_OUTPUT", "raw"),
        ("ASHBY_APPROVAL_DB", "relative.db"),
    ],
)
def test_invalid_policy_rejected_at_startup(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError):
        policy.validate_settings()


async def test_bad_credentials_refuse_startup(monkeypatch):
    monkeypatch.setenv("MCP_BEARER_TOKEN", TOKEN)
    monkeypatch.setenv("ASHBY_API_KEY", "  ")
    with pytest.raises(SystemExit, match="ASHBY_API_KEY"):
        await run_http(server, "127.0.0.1", 0)
    monkeypatch.setenv("MCP_USERS", json.dumps({"alice": {"token": TOKEN, "role": "admin"}}))
    with pytest.raises(SystemExit, match="MCP_USERS"):
        resolve_bearer_token("0.0.0.0")


async def test_keep_alive_reuse_and_shutdown():
    async def upstream(scope, receive, send):
        await receive()
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b'{"success": true, "results": []}'})

    async with serve(upstream) as url:
        client = AshbyClient()
        client.base_url = url
        for _ in range(3):
            assert (await client._make_request("/job.list", {}, read_only=True))["success"]
        await client.aclose()
        assert client._http_client is None


async def test_installed_stdio_server_starts_without_credentials():
    config = StdioServerParameters(
        command=str(Path(sys.executable).parent / "ashby-mcp"),
        env={"PYTHON_DOTENV_DISABLED": "1", "MCP_TRANSPORT": "stdio", "ASHBY_API_KEY": ""},
    )
    async with timeout(15), stdio_client(config) as streams, ClientSession(*streams) as session:
        info = await session.initialize()
        assert "get_outreach_context" in info.instructions
        tools = (await session.list_tools()).tools
        assert len(tools) == 35 and all(t.annotations.readOnlyHint for t in tools)
        result = await session.call_tool("list_jobs", {})
        assert result.isError and "ASHBY_API_KEY" in result.content[0].text


def test_message_size_limit_and_method_enforced():
    client = TestClient(build_http_app(server, TOKEN), base_url="http://localhost")
    assert client.get("/messages/", headers=auth(TOKEN)).status_code == 405
    headers = {**auth(TOKEN), "content-length": str(4 * 1024 * 1024 + 1)}
    assert client.post("/messages/", headers=headers, json={}).status_code == 413
