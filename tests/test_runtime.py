"""Regression checks across startup, catalog loading and the dispatch boundary."""

import hashlib
import io
import json
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from email.utils import format_datetime
from unittest.mock import AsyncMock, Mock, mock_open

import httpx
import pytest

import ashby
from ashby import approvals, client, formatting, policy, server, tools, transport
from ashby.handlers import ToolError, dispatch


@pytest.mark.parametrize("mode", ["stdio", "http"])
def test_entry_point_selects_transport_and_closes_client(mode, monkeypatch):
    monkeypatch.setenv("MCP_TRANSPORT", mode)
    monkeypatch.setenv("MCP_HOST", "localhost")
    monkeypatch.setenv("MCP_PORT", "8099")
    monkeypatch.setenv("PORT", "9000")
    for name in ("ashby", "mcp.server.sse", "mcp.server.transport_security"):
        logger = logging.getLogger(name)
        monkeypatch.setattr(logger, "level", logger.level)
    run = AsyncMock(side_effect=RuntimeError("stopped"))
    close = AsyncMock()
    monkeypatch.setattr(server, f"run_{mode}", run)
    monkeypatch.setattr(client.ashby_client, "aclose", close)
    with pytest.raises(RuntimeError, match="stopped"):
        ashby.main()
    expected = ("localhost", 8099) if mode == "http" else ()
    run.assert_awaited_once_with(server.server, *expected)
    close.assert_awaited_once()


async def test_stdio_initializes_both_streams_and_instructions(monkeypatch):
    @asynccontextmanager
    async def streams():
        yield "input", "output"

    run = AsyncMock()
    monkeypatch.setattr(transport, "stdio_server", streams)
    monkeypatch.setattr(server.server, "run", run)
    await transport.run_stdio(server.server)
    read, write, options = run.await_args.args
    assert (read, write) == ("input", "output")
    assert options.instructions == server.server.instructions
    assert options.capabilities.tools is not None


@pytest.mark.parametrize("authenticated", [True, False])
async def test_http_server_bounds_concurrency_and_disables_access_logs(monkeypatch, authenticated):
    if authenticated:
        monkeypatch.setenv("MCP_BEARER_TOKEN", "a" * 40)
    else:
        monkeypatch.setenv("MCP_ALLOW_INSECURE", "1")

    serve = AsyncMock()
    server_class = Mock(return_value=Mock(serve=serve))
    monkeypatch.setattr("uvicorn.Config.configure_logging", lambda self: None)
    monkeypatch.setattr("uvicorn.Server", server_class)
    await transport.run_http(server.server, "127.0.0.1", 9000)
    serve.assert_awaited_once_with()
    config = server_class.call_args.args[0]
    assert (config.host, config.port) == ("127.0.0.1", 9000)
    assert config.limit_concurrency == 64 and not config.access_log


@pytest.mark.parametrize("name, value", [("MCP_USERS", "[]"), ("MCP_BEARER_TOKEN", "too short")])
def test_invalid_credentials_fail_even_on_loopback(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    monkeypatch.setenv("MCP_ALLOW_INSECURE", "1")
    with pytest.raises(SystemExit, match=name):
        transport.resolve_bearer_token("localhost")


def test_retry_after_http_date_and_invalid_fallback(monkeypatch):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)

    monkeypatch.setattr(client, "datetime", Mock(now=Mock(return_value=now)))
    monkeypatch.setattr(client.random, "uniform", lambda low, high: 0.5)
    assert client._delay(format_datetime(now.replace(second=8), usegmt=True), 1) == 8
    assert client._delay("malformed", 1) == 0.5


def test_staged_upload_receipt_matches_the_bytes_shown_to_the_operator(monkeypatch, tmp_path):
    root = tmp_path / "files"
    root.mkdir()
    (root / "cv").write_bytes(b"sample")
    monkeypatch.setenv("ASHBY_UPLOAD_DIR", str(root))
    monkeypatch.setenv("ASHBY_APPROVAL_DB", str(tmp_path / "db"))
    args = {"candidateId": "c", "file_path": "cv"}
    terminal = mock_open(read_data="APPROVE\n")
    monkeypatch.setattr(approvals, "open", terminal, raising=False)
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(args)))
    monkeypatch.setattr("sys.argv", ["ashby-approve", "local", "upload_candidate_file"])
    approvals.main()
    prompt = terminal().write.call_args.args[0]
    assert hashlib.sha256(b"sample").hexdigest() in prompt
    assert "sample" not in prompt
    key = approvals.fingerprint("local", "upload_candidate_file", args, b"sample")
    assert approvals.consume(key) and not approvals.consume(key)
    monkeypatch.setenv("ASHBY_APPROVAL_DB", str(root / "db"))
    with pytest.raises(ValueError, match="outside"):
        policy.validate_settings()


def test_approval_fails_closed_without_an_absolute_store(monkeypatch):
    assert not approvals.consume("key")
    monkeypatch.setattr("sys.argv", ["ashby-approve", "local", "create_candidate"])
    with pytest.raises(SystemExit):
        approvals.main()
    monkeypatch.setenv("ASHBY_APPROVAL_DB", "relative")
    with pytest.raises(ValueError, match="absolute"):
        approvals.grant("key")


def test_upload_requires_dedicated_directory_and_secure_open(monkeypatch, tmp_path):
    monkeypatch.setenv("ASHBY_UPLOAD_DIR", "/")
    with pytest.raises(ValueError, match="dedicated"):
        policy.validate_settings()
    monkeypatch.setenv("ASHBY_UPLOAD_DIR", str(tmp_path))
    policy.validate_settings()
    monkeypatch.setattr("os.supports_dir_fd", set())
    with pytest.raises(PermissionError, match="unavailable"):
        policy.read_upload("cv")


def test_schema_shorthand_and_aliases_preserve_independent_nested_objects():
    schemas = {tool.name: tool.inputSchema["properties"] for tool in tools._CATALOG}
    assert schemas["create_candidate"]["name"] == {"type": "string", "description": "Full name"}
    create = schemas["create_interview_schedule"]["interviewEvents"]["items"]
    update = schemas["update_interview_schedule"]["interviewEvent"]
    first = create["properties"]["interviewers"]["items"]
    second = update["properties"]["interviewers"]["items"]
    assert first == second and first is not second
    assert first["required"] is not second["required"]
    assert first["additionalProperties"] is False


NAIVE_EVENT = dict(
    startTime="2026-03-01T11:00:00",
    endTime="2026-03-01T12:00:00Z",
    interviewers=[{"email": "a@example.com"}],
)


@pytest.mark.parametrize(
    "name, args",
    [
        ("get_candidate", {"id": " "}),
        ("list_candidates", {"createdAfter": 11, "createdBefore": 10}),
        ("create_interview_schedule", dict(applicationId="a", interviewEvents=[NAIVE_EVENT])),
    ],
)
def test_cross_field_and_identifier_validation(name, args):
    with pytest.raises(ValueError):
        tools.validate_arguments(name, args)


async def test_unexpected_response_and_transport_errors_are_sanitized(httpx_mock):
    httpx_mock.add_response(text="private upstream body")
    httpx_mock.add_response(json={"success": False, "errorInfo": {"code": "bad_input"}})
    httpx_mock.add_exception(httpx.ReadTimeout("private upstream details"))
    for expected in ("upstream_error", "bad_input", "timed out"):
        with pytest.raises(ToolError, match=expected) as error:
            await dispatch("list_jobs", {})
        assert "private upstream" not in str(error.value)


async def test_size_limit_distinguishes_reads_from_completed_writes(
    httpx_mock, write_access, monkeypatch, respond
):
    monkeypatch.setattr("ashby.handlers.MAX_OUTPUT_BYTES", 200)
    row = {"id": "x", "name": "é" * 160}
    for results in ([row], row, row):
        respond(results)
    with pytest.raises(ToolError, match="First page too large"):
        await dispatch("list_all_candidates", {})
    with pytest.raises(ToolError, match="Result too large"):
        await dispatch("get_candidate", {"id": "x"})
    data = json.loads((await dispatch("create_candidate", {"name": "x"}))[0].text)
    assert data["success"] and data["truncated"] and "Verify" in data["message"]
    assert len(httpx_mock.get_requests()) == 3


async def test_markdown_count_walk_retains_earlier_warning(respond, monkeypatch):
    monkeypatch.setenv("ASHBY_OUTPUT", "markdown")
    rows = [{"name": "hidden"}]
    respond(rows, warnings=["hidden"], moreDataAvailable=True, nextCursor="next")
    respond(rows, syncToken="done")
    result = await server.handle_call_tool("list_all_candidates", {"countOnly": True})
    text = result[0].text
    assert text.startswith("Warning:") and "Count only" in text and "hidden" not in text
    assert "All candidates (2)" in text and "done" in text and "next" not in text


def test_formatting_fallbacks_and_empty_expansions():
    assert json.loads(formatting.format_list([1], "Jobs", [])) == [1]
    assert json.loads(formatting.format_record(None, "title", [])) is None
    record = formatting.format_record({"empty": [], "flag": False, "count": 0}, "name", [])
    assert "empty" not in record and "no" in record and "0" in record
    assert "1, 2, 3…" in formatting.table([{"items": [1, 2, 3, 4]}], [("items", "items")])


EVENT = dict(id="event", stageId="s")
FIRST = "2026-01-01T00:00:00Z"
SECOND = "2026-01-02T00:00:00Z"


@pytest.mark.parametrize(
    "history, message",
    [
        ([], "Missing application history"),
        ([EVENT] * 2, "duplicate history"),
        ([dict(EVENT, enteredStageAt=SECOND, leftStageAt=FIRST)], "Invalid history timestamps"),
        ([dict(EVENT, enteredStageAt=FIRST[:-1], leftStageAt=SECOND)], "Missing stage timezone"),
    ],
)
async def test_funnel_rejects_unusable_history(history, message, respond):
    respond([{"id": "a", "job": {"id": "j"}}])
    respond(history)
    with pytest.raises(ToolError, match=message):
        await dispatch("get_job_funnel", {"jobId": "j"})


@pytest.mark.parametrize(
    "extra, message",
    [
        ({"warnings": ["partial"]}, "partial data"),
        ({"moreDataAvailable": 1}, "pagination state"),
        ({"results": [{"job": {"id": "different"}, "id": "a"}]}, "mismatched"),
    ],
)
async def test_funnel_never_shows_incomplete_totals(extra, message, httpx_mock):
    httpx_mock.add_response(json={"success": True, "results": [], **extra})
    with pytest.raises(ToolError, match=message):
        await dispatch("get_job_funnel", {"jobId": "j"})
    assert len(httpx_mock.get_requests()) == 1


async def test_reporter_expansions_are_filtered_in_both_output_modes(monkeypatch, respond):
    monkeypatch.setenv("MCP_TRANSPORT", "http")
    result = {
        "id": "a",
        "openings": [{"id": "allowed", "openingState": {"extra": "private"}, "notes": "private"}],
    }
    for mode in ("json", "markdown"):
        monkeypatch.setenv("ASHBY_OUTPUT", mode)
        respond(result)
        args = {"applicationId": "a", "expand": ["openings"]}
        output = (await dispatch("get_application", args))[0].text
        assert "allowed" in output and "private" not in output


async def test_markdown_custom_fields_and_capped_search(markdown):
    person = {
        "id": "c",
        "name": "Mo",
        "socialLinks": [{"type": "Other", "url": "first"}, {"type": "LinkedIn", "url": "profile"}],
        "customFields": [{"title": "Range", "value": {"min": 1}}],
    }
    text = await markdown("get_candidate", person, {"id": "c"})
    assert "**linkedin**: profile" in text and 'Range: {"min":1}' in text
    capped = await markdown("search_candidates", [person], {"name": "Mo"}, moreDataAvailable=True)
    assert "Search capped" in capped and "Next cursor" not in capped
    history = {"id": "a", "applicationHistory": [{}]}
    preview = await markdown("get_application", history, {"applicationId": "a"})
    assert "History preview only" in preview and "list_application_history" in preview


def test_upload_cannot_grow_past_limit_after_stat(monkeypatch, tmp_path):
    monkeypatch.setenv("ASHBY_UPLOAD_DIR", str(tmp_path))
    monkeypatch.setattr(policy, "MAX_UPLOAD_BYTES", 3)
    path = tmp_path / "cv"
    path.write_bytes(b"abc")
    original = policy.os.fstat

    def grow_after_check(fd):
        metadata = original(fd)
        with path.open("ab") as file:
            file.write(b"d")
        return metadata

    monkeypatch.setattr(policy.os, "fstat", grow_after_check)
    with pytest.raises(PermissionError, match="too large"):
        policy.read_upload("cv")


async def test_bad_record_shape_is_never_an_empty_success(respond):
    respond([])
    with pytest.raises(ToolError, match="Invalid upstream record"):
        await dispatch("get_candidate", {"id": "c"})


async def test_funnel_caps_work_before_reading_the_101st_history(ashby_client, monkeypatch):
    apps = [{"id": str(n), "job": {"id": "j"}} for n in range(101)]
    histories = []

    async def read(endpoint, args, *, read_only):
        assert read_only
        if endpoint == "/application.list":
            if args.get("cursor") == "last":
                return {"results": apps[100:]}
            return {"results": apps[:100], "moreDataAvailable": True, "nextCursor": "last"}
        assert endpoint == "/application.listHistory"
        histories.append(args["applicationId"])
        return {"results": [{"id": "event", "stageId": "s"}]}

    monkeypatch.setattr(ashby_client, "_make_request", read)
    with pytest.raises(ToolError, match="More than 100 applications"):
        await dispatch("get_job_funnel", {"jobId": "j"})
    assert histories == [str(n) for n in range(100)]
