"""Exercise direct and MCP dispatch with a real, one-use approval store."""

import asyncio
import json
from unittest.mock import AsyncMock

import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from ashby import approvals, policy
from ashby.handlers import ToolError, dispatch
from ashby.server import server
from ashby.tools import WRITE_TOOLS, all_tools

BASE = "https://api.ashbyhq.com"
NOTE = {"candidateId": "c1", "note": "private draft", "isPrivate": True}


@pytest.fixture
def database(monkeypatch, tmp_path):
    monkeypatch.setenv("ASHBY_APPROVAL_DB", str(tmp_path / "approvals.db"))


def approve(name="create_candidate_note", args=None, actor="local", data=None):
    key = approvals.fingerprint(actor, name, args or NOTE, data)
    approvals.grant(key)
    return key


async def test_write_does_not_replay_and_approval_is_spent(database, httpx_mock):
    approve()
    httpx_mock.add_response(url=BASE + "/candidate.createNote", status_code=503)
    with pytest.raises(ToolError, match="Verify the outcome"):
        await dispatch("create_candidate_note", NOTE)
    with pytest.raises(ToolError, match="approval"):
        await dispatch("create_candidate_note", NOTE)
    assert len(httpx_mock.get_requests()) == 1


async def test_receipts_bound_to_actor_target_tool_and_expiry(database, monkeypatch):
    key = approve()
    assert not approvals.consume(
        approvals.fingerprint("other", "create_candidate_note", NOTE, None)
    )
    assert not approvals.consume(approvals.fingerprint("local", "create_candidate", NOTE, None))
    for other in ({"candidateId": "c2"}, {"isPrivate": False}, {"note": "different"}):
        assert not approvals.consume(
            approvals.fingerprint("local", "create_candidate_note", NOTE | other, None)
        )
    assert (
        sum(await asyncio.gather(*(asyncio.to_thread(approvals.consume, key) for _ in range(5))))
        == 1
    )
    key = approve()
    now = approvals.time.time()
    monkeypatch.setattr(approvals.time, "time", lambda: now + 301)
    assert not approvals.consume(key)


async def test_sdk_rejects_undeclared_archive_email_without_contacting_ashby(database, httpx_mock):
    args = {"applicationId": "app", "interviewStageId": "stage"}
    approve("change_application_stage", args)
    async with create_connected_server_and_client_session(server) as session:
        await session.list_tools()
        result = await session.call_tool(
            "change_application_stage",
            args | {"archiveEmail": {"communicationTemplateId": "unexpected"}},
        )
        assert result.isError
        assert "unexpected" not in result.content[0].text
        assert not httpx_mock.get_requests()
        httpx_mock.add_response(
            url=BASE + "/application.changeStage", json={"success": True, "results": {"id": "app"}}
        )
        assert not (await session.call_tool("change_application_stage", args)).isError
        assert json.loads(httpx_mock.get_request().content) == args


@pytest.mark.parametrize("name", sorted(WRITE_TOOLS))
async def test_each_write_rejects_unknown_fields(name, database, httpx_mock, monkeypatch, tmp_path):
    from ashby.tools import _VALIDATORS

    monkeypatch.setenv("ASHBY_UPLOAD_DIR", str(tmp_path))
    with pytest.raises(ToolError, match="Invalid arguments"):
        await dispatch(name, {"unexpected": True})
    assert not httpx_mock.get_requests()
    errors = _VALIDATORS[name].iter_errors({"unexpected": True})
    assert any(e.validator == "additionalProperties" for e in errors)


@pytest.mark.parametrize(
    "name,arguments",
    [
        ("update_candidate", {"candidateId": "c", "sendNotifications": False, "socialLinks": [{}]}),
        (
            "update_candidate",
            {
                "candidateId": "c",
                "sendNotifications": False,
                "location": {"country": "US", "unexpected": True},
            },
        ),
        ("update_interview_schedule", {"interviewScheduleId": "s", "interviewEvent": {}}),
        (
            "create_interview_schedule",
            {
                "applicationId": "a",
                "interviewEvents": [
                    {
                        "startTime": "2026-05-02T10:00:00Z",
                        "endTime": "2026-05-02T09:00:00Z",
                        "interviewers": [{"email": "user@example.org"}],
                    }
                ],
            },
        ),
        ("get_application", {}),
        ("get_application", {"submittedFormInstanceId": "f", "expand": ["referrals"]}),
        ("list_candidates", {"limit": 0}),
        ("list_candidates", {"limit": 101}),
        ("search_jobs", {}),
        ("search_jobs", {"title": "  "}),
        ("search_candidates", {"email": ""}),
        ("list_interview_stage_groups", {"interviewPlanId": "obsolete"}),
        ("create_candidate_note", {"candidateId": "c", "note": "private?"}),
        (
            "transfer_application",
            {"applicationId": "a", "jobId": "j", "interviewStageId": "s", "interviewPlanId": "p"},
        ),
        (
            "create_custom_field",
            {"title": "Level", "fieldType": "ValueSelect", "objectType": "Candidate"},
        ),
        (
            "set_custom_field_value",
            {
                "objectId": "c",
                "objectType": "Candidate",
                "fieldId": "f",
                "fieldValue": {"type": "number-range", "minValue": 5, "maxValue": 4},
            },
        ),
    ],
)
async def test_invalid_inputs_never_reach_http(database, httpx_mock, name, arguments):
    with pytest.raises(ToolError, match="Invalid arguments"):
        await dispatch(name, arguments)
    assert not httpx_mock.get_requests()


@pytest.mark.parametrize("status", [200, 400, 503])
async def test_no_raw_error_values(database, httpx_mock, caplog, status):
    approve()
    payload = {
        "success": False,
        "errors": ["invalid_input"],
        "errorInfo": {
            "message": "private@example.invalid",
            "requestId": "01JSJ8FEK5ZN4XQBZP7DBKK7ZC",
        },
        "echo": NOTE,
        "path": "/private/candidate.pdf",
    }
    httpx_mock.add_response(url=BASE + "/candidate.createNote", status_code=status, json=payload)
    with pytest.raises(ToolError) as exc:
        await dispatch("create_candidate_note", NOTE)
    for text in (str(exc.value), caplog.text):
        assert "invalid_input" in text and "01JSJ8FEK5ZN4XQBZP7DBKK7ZC" in text
        assert all(
            value not in text for value in ("private@example", "private draft", "candidate.pdf")
        )
    assert len([r for r in caplog.records if r.name.startswith("ashby")]) == 1


async def test_429_honors_retry_after_for_reads(httpx_mock, monkeypatch):
    sleep = AsyncMock()
    monkeypatch.setattr("ashby.client.asyncio.sleep", sleep)
    httpx_mock.add_response(status_code=429, headers={"Retry-After": "7"})
    httpx_mock.add_response(json={"success": True, "results": []})
    await dispatch("list_candidates", {})
    sleep.assert_any_await(7)
    assert len(httpx_mock.get_requests()) == 2


async def test_no_retry_past_deadline(httpx_mock):
    httpx_mock.add_response(status_code=429, headers={"Retry-After": "3600"})
    with pytest.raises(ToolError, match="429"):
        await dispatch("list_jobs", {})
    assert len(httpx_mock.get_requests()) == 1


async def test_upload_binds_approved_bytes(database, tmp_path, monkeypatch, httpx_mock):
    root = tmp_path / "staging"
    root.mkdir()
    monkeypatch.setenv("ASHBY_UPLOAD_DIR", str(root))
    args = {"candidateId": "c", "file_path": "resume.pdf"}
    path = root / "resume.pdf"
    path.write_bytes(b"changed")
    approve("upload_candidate_resume", args, data=b"approved")
    with pytest.raises(ToolError, match="approval"):
        await dispatch("upload_candidate_resume", args)
    assert not httpx_mock.get_requests()
    path.write_bytes(b"approved")
    httpx_mock.add_response(json={"success": True, "results": {}})
    await dispatch("upload_candidate_resume", args)
    assert b"approved" in httpx_mock.get_request().content


def test_uploads_reject_special_files_and_oversize(monkeypatch, tmp_path):
    import os

    monkeypatch.setenv("ASHBY_UPLOAD_DIR", str(tmp_path))
    os.mkfifo(tmp_path / "pipe")
    with pytest.raises(PermissionError):
        policy.read_upload("pipe")
    with open(tmp_path / "big", "wb") as file:
        file.truncate(policy.MAX_UPLOAD_BYTES + 1)
    with pytest.raises(PermissionError):
        policy.read_upload("big")


async def test_reporters_cannot_call_sensitive_tools_or_see_extra_fields(
    database, httpx_mock, monkeypatch
):
    monkeypatch.setenv("ASHBY_READ_ONLY", "false")
    ctx = policy.session_actor.set(policy.Actor("reporting", "reporter"))
    try:
        assert not {t.name for t in all_tools()} & (WRITE_TOOLS | policy.SENSITIVE)
        for name in (
            "anonymize_candidate",
            "list_candidate_client_info",
            "list_application_feedback",
        ):
            with pytest.raises(ToolError):
                await dispatch(name, {})
        assert not httpx_mock.get_requests()
        httpx_mock.add_response(
            json={
                "success": True,
                "results": {
                    "id": "c",
                    "doNotContact": True,
                    "primaryEmailAddress": {"value": "secret@example.org"},
                    "customFields": [{"value": "secret"}],
                    "unreviewed": "secret",
                    "location": {"locationSummary": "London", "extraData": "secret"},
                },
            }
        )
        content = await dispatch("get_candidate", {"id": "c"})
        assert "secret" not in content[0].text
        assert "doNotContact" in content[0].text
    finally:
        policy.session_actor.reset(ctx)


@pytest.mark.parametrize("confirmation", ["APPROVE", "no"])
def test_approval_requires_separate_terminal_confirmation(database, monkeypatch, confirmation):
    import io
    from unittest.mock import mock_open

    terminal = mock_open(read_data=confirmation + "\n")
    monkeypatch.setattr("ashby.approvals.open", terminal, raising=False)
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(NOTE)))
    monkeypatch.setattr("sys.argv", ["ashby-approve", "local", "create_candidate_note"])
    key = approvals.fingerprint("local", "create_candidate_note", NOTE, None)
    if confirmation == "APPROVE":
        approvals.main()
        assert approvals.consume(key)
    else:
        with pytest.raises(SystemExit):
            approvals.main()
        assert not approvals.consume(key)
    assert all(call.args[0] == "/dev/tty" for call in terminal.call_args_list)
    prompt = terminal().write.call_args.args[0]
    assert "candidateId" in prompt and "create_candidate_note" in prompt and "local" in prompt
    assert not approvals.consume(key)
