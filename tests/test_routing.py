"""Independent wire examples for the connector, including local transformations."""

import json
from copy import deepcopy

import pytest

from ashby.handlers import ToolError, dispatch

pytestmark = pytest.mark.usefixtures("write_access")
BASE = "https://api.ashbyhq.com"


def _ok(mock, endpoint, results, **meta):
    mock.add_response(
        method="POST", url=BASE + endpoint, json={"success": True, "results": results, **meta}
    )


# These examples are intentionally independent of the runtime route registry.
# The optional fourth entry is the expected body when a default is injected.
CASES = [
    (
        "create_candidate",
        "/candidate.create",
        {
            "name": "Ada Lovelace",
            "email": "ada@example.com",
            "phoneNumber": "555-0100",
            "linkedInUrl": "https://linkedin.com/in/ada",
        },
    ),
    ("search_candidates", "/candidate.search", {"name": "Ada"}),
    ("list_candidates", "/candidate.list", {"limit": 25, "cursor": "abc"}),
    ("get_candidate", "/candidate.info", {"id": "cand-123"}),
    (
        "update_candidate",
        "/candidate.update",
        {"candidateId": "cand-123", "email": "new@example.com", "sendNotifications": False},
    ),
    ("add_candidate_tag", "/candidate.addTag", {"candidateId": "c1", "tagId": "t1"}),
    ("list_candidate_tags", "/candidateTag.list", {"includeArchived": True}),
    ("add_candidate_to_project", "/candidate.addProject", {"candidateId": "c1", "projectId": "p1"}),
    (
        "create_candidate_note",
        "/candidate.createNote",
        {"candidateId": "c1", "note": "hello", "isPrivate": False},
    ),
    ("list_candidate_notes", "/candidate.listNotes", {"candidateId": "c1"}),
    ("list_candidate_client_info", "/candidate.listClientInfo", {"candidateId": "c1"}),
    ("anonymize_candidate", "/candidate.anonymize", {"candidateId": "c1"}),
    ("get_project", "/project.info", {"projectId": "p1"}),
    ("list_projects", "/project.list", {"limit": 10}),
    ("search_projects", "/project.search", {"title": "BizOps"}),
    ("get_custom_field", "/customField.info", {"customFieldId": "cf-1"}),
    (
        "create_custom_field",
        "/customField.create",
        {"title": "Referral Source", "fieldType": "String", "objectType": "Candidate"},
    ),
    (
        "set_custom_field_value",
        "/customField.setValue",
        {"objectId": "c1", "objectType": "Candidate", "fieldId": "f1", "fieldValue": "Alice"},
    ),
    (
        "set_custom_field_value",
        "/customField.setValue",
        {
            "objectId": "j1",
            "objectType": "Job",
            "fieldId": "f-salary",
            "fieldValue": {"type": "number-range", "minValue": 100000, "maxValue": 150000},
        },
    ),
    ("create_job", "/job.create", {"title": "SWE", "teamId": "t1", "locationId": "l1"}),
    ("search_jobs", "/job.search", {"title": "Engineer"}),
    ("list_jobs", "/job.list", {}, {"status": ["Open"]}),
    ("list_jobs", "/job.list", {"status": ["Closed", "Archived"]}),
    ("get_job", "/job.info", {"id": "j1"}),
    ("update_job", "/job.update", {"jobId": "j1", "title": "New title"}),
    ("set_job_status", "/job.setStatus", {"jobId": "j1", "status": "Closed"}),
    (
        "create_application",
        "/application.create",
        {"candidateId": "c1", "jobId": "j1", "sourceId": "s1"},
    ),
    ("list_applications", "/application.list", {"status": "Active", "limit": 50}),
    ("get_application", "/application.info", {"applicationId": "a1", "expand": ["openings"]}),
    (
        "update_application",
        "/application.update",
        {"applicationId": "a1", "sourceId": "s2", "sendNotifications": False},
    ),
    (
        "change_application_stage",
        "/application.changeStage",
        {"applicationId": "a1", "interviewStageId": "st1"},
    ),
    (
        "change_application_source",
        "/application.changeSource",
        {"applicationId": "a1", "sourceId": "s1"},
    ),
    (
        "transfer_application",
        "/application.transfer",
        {
            "applicationId": "a1",
            "jobId": "j2",
            "interviewPlanId": "plan-2",
            "interviewStageId": "st-2",
            "startAutomaticActivities": False,
        },
    ),
    (
        "add_application_hiring_team_member",
        "/application.addHiringTeamMember",
        {"applicationId": "a1", "teamMemberId": "u1", "roleId": "r1"},
    ),
    (
        "remove_application_hiring_team_member",
        "/application.removeHiringTeamMember",
        {"applicationId": "a1", "teamMemberId": "u1", "roleId": "r1"},
    ),
    ("get_interview", "/interview.info", {"id": "iv1"}),
    ("list_interviews", "/interview.list", {"includeArchived": False}),
    (
        "create_interview_schedule",
        "/interviewSchedule.create",
        {
            "applicationId": "a1",
            "interviewEvents": [
                {
                    "startTime": "2026-05-01T15:00:00.000Z",
                    "endTime": "2026-05-01T16:00:00.000Z",
                    "interviewers": [{"email": "bob@example.com"}],
                }
            ],
        },
    ),
    ("list_interview_schedules", "/interviewSchedule.list", {"applicationId": "a1"}),
    (
        "update_interview_schedule",
        "/interviewSchedule.update",
        {
            "interviewScheduleId": "sch-1",
            "interviewEvent": {
                "interviewEventId": "ev-1",
                "startTime": "2026-05-01T17:00:00.000Z",
                "endTime": "2026-05-01T18:00:00.000Z",
                "interviewers": [{"email": "bob@example.com"}],
            },
        },
    ),
    (
        "cancel_interview_schedule",
        "/interviewSchedule.cancel",
        {"id": "sch-1", "allowReschedule": True},
    ),
    (
        "list_interview_events",
        "/interviewEvent.list",
        {"interviewScheduleId": "sch-1", "expand": ["interview"]},
    ),
    ("list_interview_plans", "/interviewPlan.list", {"includeArchived": True}),
    ("list_interview_stages", "/interviewStage.list", {"interviewPlanId": "plan-1"}),
    ("get_interview_stage", "/interviewStage.info", {"interviewStageId": "st-1"}),
    ("list_interview_stage_groups", "/interviewStageGroup.list", {}),
    ("list_sources", "/source.list", {}, {"includeArchived": False}),
    ("list_sources", "/source.list", {"includeArchived": True}),
    ("list_application_feedback", "/applicationFeedback.list", {"applicationId": "a1"}),
]


@pytest.mark.parametrize("case", CASES, ids=[c[0] for c in CASES])
async def test_json_route(case, httpx_mock):
    name, endpoint, args, *override = case
    listing = name.startswith(("list_", "search_"))
    _ok(httpx_mock, endpoint, [] if listing else {})
    expected = deepcopy(override[0] if override else args)
    await dispatch(name, args)
    request = httpx_mock.get_request()
    assert json.loads(request.content) == expected


@pytest.mark.parametrize(
    "endpoint,part,filename,data",
    [
        ("uploadResume", "resume", "resume.pdf", b"%PDF-1.4 dummy"),
        ("uploadFile", "file", "doc.txt", b"hello"),
    ],
)
async def test_upload(endpoint, part, filename, data, httpx_mock, tmp_path, monkeypatch):
    monkeypatch.setenv("ASHBY_UPLOAD_DIR", str(tmp_path))
    path = tmp_path / filename
    path.write_bytes(data)
    _ok(httpx_mock, "/candidate." + endpoint, {})
    await dispatch("upload_candidate_" + part, {"candidateId": "c1", "file_path": str(path)})
    request = httpx_mock.get_request()
    assert request.headers["content-type"].startswith("multipart/form-data")
    for value in (b'name="candidateId"', b"c1", f'name="{part}"'.encode(), data):
        assert value in request.content


@pytest.mark.parametrize(
    "kind,ids", [(None, ["f1", "f2", "f3"]), ("Candidate", ["f1", "f3"]), ("Job", [])]
)
async def test_filter_fields_locally(kind, ids, httpx_mock, call_tool):
    rows = [
        {"id": "f1", "objectType": "Candidate", "title": "Referred By"},
        {"id": "f2", "objectType": "Application", "title": "Offer Amount"},
        {"id": "f3", "objectType": "Candidate", "title": "Source Detail"},
    ]
    _ok(httpx_mock, "/customField.list", rows, moreDataAvailable=True, nextCursor="more")
    args = {"objectType": kind, "limit": 100} if kind else {}
    result = await call_tool("list_custom_fields", args)
    assert json.loads(httpx_mock.get_request().content) == ({"limit": 100} if kind else {})
    assert [row["id"] for row in result["results"]] == ids
    assert result["nextCursor"] == "more"


async def test_list_all_candidates_single_page(httpx_mock, call_tool):
    _ok(
        httpx_mock,
        "/candidate.list",
        [{"id": "c1"}, {"id": "c2"}],
        moreDataAvailable=False,
        syncToken="sync-1",
    )
    result = await call_tool("list_all_candidates", {})
    assert result["total"] == len(result["results"]) == 2
    assert result["truncated"] is False and "nextCursor" not in result
    assert result["syncToken"] == "sync-1"


async def test_list_all_candidates_marks_truncation_at_page_cap(httpx_mock, call_tool, monkeypatch):
    monkeypatch.setattr("ashby.handlers._LIST_ALL_MAX_PAGES", 2)
    for i in (1, 2):
        _ok(
            httpx_mock,
            "/candidate.list",
            [{"id": f"c{i}"}],
            moreDataAvailable=True,
            nextCursor=f"cursor-{i + 1}",
            syncToken="partial",
        )
    result = await call_tool("list_all_candidates", {})
    assert len(httpx_mock.get_requests()) == result["total"] == 2
    assert result["truncated"] is result["moreDataAvailable"] is True
    assert result["nextCursor"] == "cursor-3" and "syncToken" not in result


@pytest.mark.parametrize("error", [True, False])
async def test_auto_pagination_checks_every_page(httpx_mock, call_tool, error):
    _ok(
        httpx_mock, "/candidate.list", [{"id": "c1"}], moreDataAvailable=True, nextCursor="cursor-2"
    )
    if error:
        httpx_mock.add_response(
            method="POST",
            url=BASE + "/candidate.list",
            json={"success": False, "errors": ["invalid_cursor"]},
        )
        with pytest.raises(
            ToolError, match="^Ashby returned an error for list_all_candidates: .*invalid_cursor"
        ):
            await dispatch("list_all_candidates", {})
    else:
        _ok(httpx_mock, "/candidate.list", [{"id": "c2"}], moreDataAvailable=False)
        assert (await call_tool("list_all_candidates", {}))["total"] == 2
    _, second = httpx_mock.get_requests()
    assert json.loads(second.content)["cursor"] == "cursor-2"


async def test_auth_uses_http_basic(httpx_mock, call_tool, ashby_client):
    """Every request must carry HTTP Basic auth built from the loaded
    API key — regardless of what value that key actually has, the
    shape must be `Basic base64(api_key:)`."""
    import base64

    _ok(httpx_mock, "/candidate.search", [])
    await call_tool("search_candidates", {"name": "x"})
    sent_auth = httpx_mock.get_request().headers["authorization"]
    expected = "Basic " + base64.b64encode(f"{ashby_client.api_key}:".encode()).decode()
    assert sent_auth == expected


async def test_error_response_surfaced_to_caller(httpx_mock):
    """Ashby reports validation/permission failures as HTTP 200 with
    `success: false`. That must surface as a tool *error* carrying the
    sanitized diagnostic — never as content that looks like a result. This
    is JSON mode; markdown mode is covered in test_formatting.py."""
    httpx_mock.add_response(
        method="POST",
        url=f"{BASE}/candidate.search",
        json={"success": False, "errors": ["invalid_input"]},
        status_code=200,
    )
    with pytest.raises(ToolError) as exc_info:
        await dispatch("search_candidates", {"name": "x"})
    text = str(exc_info.value)
    assert text.startswith("Ashby returned an error for search_candidates: ")
    assert "invalid_input" in text


async def test_unknown_tool_is_a_tool_error():
    """Unknown names fail as a ToolError (→ MCP `isError: true`) with a
    readable message — not a crash, and not a successful-looking string."""
    with pytest.raises(ToolError, match="Unknown tool"):
        await dispatch("definitely_not_a_tool", {})
