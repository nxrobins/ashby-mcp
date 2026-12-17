"""Error redaction, bounded read retries and MCP error semantics."""

import logging

import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from ashby.server import server

SEARCH = "/candidate.search"


async def test_http_400_body_preserved(api_error, call_tool):
    api_error(SEARCH, "bad_input", 400, errorInfo={"reason": "name_too_short"})
    result = await call_tool("search_candidates", {"name": "x"})
    assert isinstance(result, str) and "bad_input" in result and "name_too_short" not in result


async def test_http_500_body_preserved_after_retries(api_error, httpx_mock, call_tool, monkeypatch):
    monkeypatch.setattr("ashby.client._delay", lambda header, attempt: 0)
    for _ in range(4):
        api_error(SEARCH, "service_unavailable", 503)
    result = await call_tool("search_candidates", {"name": "x"})
    assert isinstance(result, str) and "service_unavailable" in result and "503" in result
    assert len(httpx_mock.get_requests()) == 4


async def test_missing_api_key_returns_clean_error(call_tool, monkeypatch):
    monkeypatch.delenv("ASHBY_API_KEY", raising=False)
    result = await call_tool("search_candidates", {"name": "x"})
    assert isinstance(result, str) and "ASHBY_API_KEY is not configured" in result


def _logs(caplog):
    return [r.getMessage() for r in caplog.records if r.name.startswith("ashby")]


async def test_successful_call_is_logged(respond, call_tool, caplog):
    respond([], path=SEARCH)
    with caplog.at_level(logging.INFO, logger="ashby"):
        await call_tool("search_candidates", {"name": "Ada"})
    assert any("search_candidates" in m and "outcome=success" in m for m in _logs(caplog))


async def test_failure_is_logged_with_detail(api_error, call_tool, caplog):
    api_error(SEARCH, "bad_input", 400)
    with caplog.at_level(logging.WARNING, logger="ashby"):
        await call_tool("search_candidates", {"name": "x"})
    assert any("400" in m and "bad_input" in m for m in _logs(caplog))


async def test_error_bodies_are_redacted(api_error, call_tool, caplog):
    api_error(SEARCH, "bad_input", 400, echo="x" * 5000)
    with caplog.at_level(logging.WARNING, logger="ashby"):
        result = await call_tool("search_candidates", {"name": "x"})
    assert isinstance(result, str) and _logs(caplog)
    for message in [result, *_logs(caplog)]:
        assert len(message) < 1000 and "xxx" not in message


@pytest.mark.parametrize(
    "code,status", [("Unknown tool", None), ("forbidden", 403), ("invalid_input", 200), (None, 200)]
)
async def test_mcp_error_semantics(api_error, respond, code, status):
    if code is None:
        respond([], path=SEARCH)
    elif status:
        api_error(SEARCH, code, status, errorInfo={"message": "missing scope: candidates:read"})
    async with create_connected_server_and_client_session(server) as client:
        if status:
            result = await client.call_tool("search_candidates", {"name": "Ada"})
        else:
            result = await client.call_tool("definitely_not_a_tool", {})
    assert result.isError is (code is not None)
    if code is None:
        assert result.structuredContent == {"success": True, "results": []}
    else:
        text = result.content[0].text
        assert code in text and "missing scope" not in text
        if status:
            assert text.startswith("Ashby returned an error") and str(status) in text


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
