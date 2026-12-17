"""Error redaction, bounded read retries and MCP error semantics."""

import logging
from contextlib import asynccontextmanager

import pytest

BASE = "https://api.ashbyhq.com"


def _ok(httpx_mock, endpoint: str):
    httpx_mock.add_response(
        method="POST",
        url=f"{BASE}{endpoint}",
        json={"success": True, "results": []},
    )


@pytest.fixture
def no_retry_backoff(monkeypatch):
    monkeypatch.setattr("ashby.client._delay", lambda header, attempt: 0)


async def test_http_400_body_preserved(httpx_mock, call_tool):
    """A 4xx response with a structured error body should have that body
    surfaced to the caller, not flattened to the HTTPStatusError repr."""
    httpx_mock.add_response(
        method="POST",
        url=f"{BASE}/candidate.search",
        status_code=400,
        json={"success": False, "errors": ["bad_input"], "errorInfo": {"reason": "name_too_short"}},
    )
    result = await call_tool("search_candidates", {"name": "x"})
    # The caller sees a string (error path). The body's error detail must appear in it.
    assert isinstance(result, str), f"expected error string, got {type(result).__name__}"
    assert "bad_input" in result or "name_too_short" in result, (
        f"structured error body was not surfaced. Got: {result!r}"
    )


async def test_http_500_body_preserved_after_retries(httpx_mock, call_tool, no_retry_backoff):
    """After retries are exhausted, a 5xx body should still be surfaced."""
    # Transient read failures allow up to four attempts.
    for _ in range(4):
        httpx_mock.add_response(
            method="POST",
            url=f"{BASE}/candidate.search",
            status_code=503,
            json={"success": False, "errors": ["service_unavailable"]},
        )
    result = await call_tool("search_candidates", {"name": "x"})
    assert isinstance(result, str)
    assert "service_unavailable" in result or "503" in result
    # All four attempts were actually made (not short-circuited by the patch).
    assert len(httpx_mock.get_requests()) == 4


# ---------------------------------------------------------------------------
# Missing / unconfigured API key
# ---------------------------------------------------------------------------


async def test_missing_api_key_returns_clean_error(call_tool, ashby_client, monkeypatch):
    """If the client has no api_key (user forgot to set ASHBY_API_KEY),
    the caller should see a helpful error — not a traceback.

    Because connect() now runs lazily on first use, we clear both the
    env var AND the cached key to simulate the 'never configured' state.
    """
    monkeypatch.delenv("ASHBY_API_KEY", raising=False)
    original = ashby_client.api_key
    ashby_client.api_key = None
    try:
        result = await call_tool("search_candidates", {"name": "x"})
        assert isinstance(result, str)
        lowered = result.lower()
        assert "api" in lowered or "connect" in lowered or "key" in lowered, (
            f"error text should mention the missing key/connection. Got: {result!r}"
        )
    finally:
        ashby_client.api_key = original


# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------


async def test_successful_call_is_logged(httpx_mock, call_tool, caplog):
    """Every tool invocation should leave an INFO-level breadcrumb under
    the `ashby` logger so operators can trace activity on Render."""
    _ok(httpx_mock, "/candidate.search")
    with caplog.at_level(logging.INFO, logger="ashby"):
        await call_tool("search_candidates", {"name": "Ada"})
    messages = [r.getMessage() for r in caplog.records if r.name.startswith("ashby")]
    assert any("candidate.search" in m or "search_candidates" in m for m in messages), (
        f"expected an INFO log mentioning the endpoint or tool. Got: {messages!r}"
    )


async def test_failure_is_logged_with_detail(httpx_mock, call_tool, caplog):
    """When a call fails, the logger should capture enough detail to
    debug — status code and/or response body."""
    httpx_mock.add_response(
        method="POST",
        url=f"{BASE}/candidate.search",
        status_code=400,
        json={"success": False, "errors": ["bad_input"]},
    )
    with caplog.at_level(logging.WARNING, logger="ashby"):
        await call_tool("search_candidates", {"name": "x"})
    records = [r for r in caplog.records if r.name.startswith("ashby")]
    assert records, "expected at least one warning/error log for the 400 response"
    combined = " ".join(r.getMessage() for r in records)
    assert "400" in combined or "bad_input" in combined, (
        f"expected failure log to mention status or error body. Got: {combined!r}"
    )


async def test_error_bodies_are_redacted(httpx_mock, call_tool, caplog):
    """Check both logs and errors returned to the model."""
    echoed = {"success": False, "errors": ["bad_input"], "echo": "x" * 5000}
    httpx_mock.add_response(
        method="POST",
        url=f"{BASE}/candidate.search",
        status_code=400,
        json=echoed,
    )
    with caplog.at_level(logging.WARNING, logger="ashby"):
        result = await call_tool("search_candidates", {"name": "x"})
    records = [r for r in caplog.records if r.name.startswith("ashby")]
    assert records
    for record in records:
        message = record.getMessage()
        assert len(message) < 1000, message[:120]
        assert "xxx" not in message
    assert isinstance(result, str)
    assert "xxx" not in result


# ---------------------------------------------------------------------------
# MCP layer — failures must arrive as `isError: true` results
# ---------------------------------------------------------------------------


@asynccontextmanager
async def _mcp_session():
    """A real `ClientSession` connected to the ashby server over in-memory
    streams — the same initialize/call_tool handshake a stdio or SSE client
    performs, minus the transport.

    A plain context manager rather than an async fixture: the anyio task
    group inside must be entered and exited from the same task, which
    pytest-asyncio does not guarantee for generator fixtures.
    """
    from mcp.shared.memory import create_connected_server_and_client_session

    from ashby.server import server

    async with create_connected_server_and_client_session(server) as client:
        yield client


async def test_mcp_unknown_tool_is_error_result():
    """`dispatch` used to catch everything and return "Error executing …"
    as ordinary content, so the CallToolResult said `isError: false` and
    agent loops treated the failure as a success."""
    async with _mcp_session() as client:
        result = await client.call_tool("definitely_not_a_tool", {})
    assert result.isError is True
    assert "Unknown tool" in result.content[0].text


async def test_mcp_http_4xx_is_error_result(httpx_mock):
    httpx_mock.add_response(
        method="POST",
        url=f"{BASE}/candidate.search",
        status_code=403,
        json={
            "success": False,
            "errors": ["forbidden"],
            "errorInfo": {"message": "missing scope: candidates:read"},
        },
    )
    async with _mcp_session() as client:
        result = await client.call_tool("search_candidates", {"name": "Ada"})
    assert result.isError is True
    text = result.content[0].text
    # The message stays human-readable so the model can recover from it.
    assert "403" in text
    assert "forbidden" in text and "missing scope" not in text


async def test_mcp_success_false_envelope_is_error_result(httpx_mock):
    """HTTP 200 + `success: false` is how Ashby reports validation and
    permission errors; it must be an MCP error too, not a successful result."""
    httpx_mock.add_response(
        method="POST",
        url=f"{BASE}/candidate.search",
        status_code=200,
        json={"success": False, "errors": ["invalid_input"]},
    )
    async with _mcp_session() as client:
        result = await client.call_tool("search_candidates", {"name": "x"})
    assert result.isError is True
    text = result.content[0].text
    assert text.startswith("Ashby returned an error")
    assert "invalid_input" in text


async def test_mcp_success_is_not_error_result(httpx_mock):
    """Control: a normal response still comes back with `isError: false`."""
    _ok(httpx_mock, "/candidate.search")
    async with _mcp_session() as client:
        result = await client.call_tool("search_candidates", {"name": "Ada"})
    assert result.isError is False
    assert result.structuredContent == {"success": True, "results": []}


async def test_version_and_request_diagnostics_are_sanitized(httpx_mock, call_tool, caplog):
    headers = {
        "Ashby-Version": "2026-01-01",
        "Ashby-Version-Status": "deprecated",
        "X-Request-Id": "01JSJ8FEK5ZN4XQBZP7DBKK7ZC",
    }
    for values in (headers, dict.fromkeys(headers, "private@example.org")):
        httpx_mock.add_response(headers=values, json={"success": True, "results": []})
        with caplog.at_level(logging.INFO, logger="ashby"):
            await call_tool("list_jobs")
    assert "private@example.org" not in caplog.text
    assert "version=2026-01-01 version_status=deprecated" in caplog.text
    assert "request_id=01JSJ8FEK5ZN4XQBZP7DBKK7ZC" in caplog.text
    assert "version=unknown version_status=unknown" in caplog.text
    assert all(req.headers["Ashby-Version"] == "2026-01-01" for req in httpx_mock.get_requests())
