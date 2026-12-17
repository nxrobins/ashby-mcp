"""Independent wire examples for the connector, including local transformations."""

import json
from copy import deepcopy

import pytest

from ashby.handlers import ToolError, dispatch

pytestmark = pytest.mark.usefixtures("write_access")
# Keep wire examples independent of the runtime catalog. An optional fourth
# value specifies the exact body when the connector supplies defaults.
CONTACT = dict(
    name="Ada Lovelace",
    email="ada@example.com",
    phoneNumber="555-0100",
    linkedInUrl="https://linkedin.com/in/ada",
)
TRANSFER = dict(
    applicationId="a1",
    jobId="j2",
    interviewPlanId="plan-2",
    interviewStageId="st-2",
    startAutomaticActivities=False,
)
MEMBER = dict(applicationId="a1", teamMemberId="u1", roleId="r1")
RANGE = dict(type="number-range", minValue=100000, maxValue=150000)
FIELD = dict(objectId="c1", objectType="Candidate", fieldId="f1", fieldValue="Alice")
SALARY = dict(objectId="j1", objectType="Job", fieldId="f-salary", fieldValue=RANGE)


def event(start, end, **extra):
    return dict(
        startTime=f"2026-05-01T{start}:00:00.000Z",
        endTime=f"2026-05-01T{end}:00:00.000Z",
        interviewers=[{"email": "bob@example.com"}],
        **extra,
    )


CASES = [
    ("create_candidate", "/candidate.create", CONTACT),
    ("search_candidates", "/candidate.search", dict(name="Ada")),
    ("list_candidates", "/candidate.list", dict(limit=25, cursor="abc")),
    ("get_candidate", "/candidate.info", dict(id="cand-123")),
    (
        "update_candidate",
        "/candidate.update",
        dict(candidateId="cand-123", email="new@example.com", sendNotifications=False),
    ),
    ("add_candidate_tag", "/candidate.addTag", dict(candidateId="c1", tagId="t1")),
    ("list_candidate_tags", "/candidateTag.list", dict(includeArchived=True)),
    ("add_candidate_to_project", "/candidate.addProject", dict(candidateId="c1", projectId="p1")),
    (
        "create_candidate_note",
        "/candidate.createNote",
        dict(candidateId="c1", note="hello", isPrivate=False),
    ),
    ("list_candidate_notes", "/candidate.listNotes", dict(candidateId="c1")),
    ("list_candidate_client_info", "/candidate.listClientInfo", dict(candidateId="c1")),
    ("anonymize_candidate", "/candidate.anonymize", dict(candidateId="c1")),
    ("get_project", "/project.info", dict(projectId="p1")),
    ("list_projects", "/project.list", dict(limit=10)),
    ("search_projects", "/project.search", dict(title="BizOps")),
    ("get_custom_field", "/customField.info", dict(customFieldId="cf-1")),
    (
        "create_custom_field",
        "/customField.create",
        dict(title="Referral Source", fieldType="String", objectType="Candidate"),
    ),
    ("set_custom_field_value", "/customField.setValue", FIELD),
    ("set_custom_field_value", "/customField.setValue", SALARY),
    ("create_job", "/job.create", dict(title="SWE", teamId="t1", locationId="l1")),
    ("search_jobs", "/job.search", dict(title="Engineer")),
    ("list_jobs", "/job.list", {}, dict(status=["Open"])),
    ("list_jobs", "/job.list", dict(status=["Closed", "Archived"])),
    ("get_job", "/job.info", dict(id="j1")),
    ("update_job", "/job.update", dict(jobId="j1", title="New title")),
    ("set_job_status", "/job.setStatus", dict(jobId="j1", status="Closed")),
    (
        "create_application",
        "/application.create",
        dict(candidateId="c1", jobId="j1", sourceId="s1"),
    ),
    ("list_applications", "/application.list", dict(status="Active", limit=50)),
    ("get_application", "/application.info", dict(applicationId="a1", expand=["openings"])),
    (
        "update_application",
        "/application.update",
        dict(applicationId="a1", sourceId="s2", sendNotifications=False),
    ),
    (
        "change_application_stage",
        "/application.changeStage",
        dict(applicationId="a1", interviewStageId="st1"),
    ),
    (
        "change_application_source",
        "/application.changeSource",
        dict(applicationId="a1", sourceId="s1"),
    ),
    ("transfer_application", "/application.transfer", TRANSFER),
    ("add_application_hiring_team_member", "/application.addHiringTeamMember", MEMBER),
    ("remove_application_hiring_team_member", "/application.removeHiringTeamMember", MEMBER),
    ("get_interview", "/interview.info", dict(id="iv1")),
    ("list_interviews", "/interview.list", dict(includeArchived=False)),
    (
        "create_interview_schedule",
        "/interviewSchedule.create",
        dict(applicationId="a1", interviewEvents=[event(15, 16)]),
    ),
    ("list_interview_schedules", "/interviewSchedule.list", dict(applicationId="a1")),
    (
        "update_interview_schedule",
        "/interviewSchedule.update",
        dict(interviewScheduleId="sch-1", interviewEvent=event(17, 18, interviewEventId="ev-1")),
    ),
    (
        "cancel_interview_schedule",
        "/interviewSchedule.cancel",
        dict(id="sch-1", allowReschedule=True),
    ),
    (
        "list_interview_events",
        "/interviewEvent.list",
        dict(interviewScheduleId="sch-1", expand=["interview"]),
    ),
    ("list_interview_plans", "/interviewPlan.list", dict(includeArchived=True)),
    ("list_interview_stages", "/interviewStage.list", dict(interviewPlanId="plan-1")),
    ("get_interview_stage", "/interviewStage.info", dict(interviewStageId="st-1")),
    ("list_interview_stage_groups", "/interviewStageGroup.list", {}),
    ("list_sources", "/source.list", {}, dict(includeArchived=False)),
    ("list_sources", "/source.list", dict(includeArchived=True)),
    ("list_application_feedback", "/applicationFeedback.list", dict(applicationId="a1")),
]


@pytest.mark.parametrize("case", CASES, ids=[c[0] for c in CASES])
async def test_json_route(case, httpx_mock, respond):
    name, endpoint, args, *override = case
    listing = name.startswith(("list_", "search_"))
    respond([] if listing else {}, path=endpoint)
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
async def test_upload(endpoint, part, filename, data, httpx_mock, tmp_path, monkeypatch, respond):
    monkeypatch.setenv("ASHBY_UPLOAD_DIR", str(tmp_path))
    path = tmp_path / filename
    path.write_bytes(data)
    respond({}, path="/candidate." + endpoint)
    await dispatch("upload_candidate_" + part, {"candidateId": "c1", "file_path": str(path)})
    request = httpx_mock.get_request()
    assert request.headers["content-type"].startswith("multipart/form-data")
    for value in (b'name="candidateId"', b"c1", f'name="{part}"'.encode(), data):
        assert value in request.content


@pytest.mark.parametrize(
    "kind,ids", [(None, ["f1", "f2", "f3"]), ("Candidate", ["f1", "f3"]), ("Job", [])]
)
async def test_filter_fields_locally(kind, ids, httpx_mock, call_tool, respond):
    rows = [
        {"id": "f1", "objectType": "Candidate", "title": "Referred By"},
        {"id": "f2", "objectType": "Application", "title": "Offer Amount"},
        {"id": "f3", "objectType": "Candidate", "title": "Source Detail"},
    ]
    respond(rows, path="/customField.list", moreDataAvailable=True, nextCursor="more")
    args = {"objectType": kind, "limit": 100} if kind else {}
    result = await call_tool("list_custom_fields", args)
    assert json.loads(httpx_mock.get_request().content) == ({"limit": 100} if kind else {})
    assert [row["id"] for row in result["results"]] == ids
    assert result["nextCursor"] == "more"


async def test_list_all_candidates_single_page(respond, call_tool):
    respond(
        [{"id": "c1"}, {"id": "c2"}],
        path="/candidate.list",
        moreDataAvailable=False,
        syncToken="sync-1",
    )
    result = await call_tool("list_all_candidates", {})
    assert result["total"] == len(result["results"]) == 2
    assert result["truncated"] is False and "nextCursor" not in result
    assert result["syncToken"] == "sync-1"


async def test_list_all_candidates_marks_truncation_at_page_cap(
    httpx_mock, call_tool, monkeypatch, respond
):
    monkeypatch.setattr("ashby.handlers._LIST_ALL_MAX_PAGES", 2)
    for i in (1, 2):
        respond(
            [{"id": f"c{i}"}],
            path="/candidate.list",
            moreDataAvailable=True,
            nextCursor=f"cursor-{i + 1}",
            syncToken="partial",
        )
    result = await call_tool("list_all_candidates", {})
    assert len(httpx_mock.get_requests()) == result["total"] == 2
    assert result["truncated"] is result["moreDataAvailable"] is True
    assert result["nextCursor"] == "cursor-3" and "syncToken" not in result


@pytest.mark.parametrize("error", [True, False])
async def test_auto_pagination_checks_every_page(httpx_mock, call_tool, error, respond, api_error):
    respond([{"id": "c1"}], path="/candidate.list", moreDataAvailable=True, nextCursor="cursor-2")
    if error:
        api_error("/candidate.list", "invalid_cursor")
        with pytest.raises(
            ToolError, match="^Ashby returned an error for list_all_candidates: .*invalid_cursor"
        ):
            await dispatch("list_all_candidates", {})
    else:
        respond([{"id": "c2"}], path="/candidate.list", moreDataAvailable=False)
        assert (await call_tool("list_all_candidates", {}))["total"] == 2
    _, second = httpx_mock.get_requests()
    assert json.loads(second.content)["cursor"] == "cursor-2"


async def test_auth_uses_http_basic(httpx_mock, call_tool, ashby_client, respond):
    import base64

    respond([], path="/candidate.search")
    await call_tool("search_candidates", {"name": "x"})
    sent_auth = httpx_mock.get_request().headers["authorization"]
    expected = "Basic " + base64.b64encode(f"{ashby_client.api_key}:".encode()).decode()
    assert sent_auth == expected


async def test_error_response_surfaced_to_caller(api_error):
    api_error("/candidate.search", "invalid_input")
    with pytest.raises(ToolError) as exc_info:
        await dispatch("search_candidates", {"name": "x"})
    text = str(exc_info.value)
    assert text.startswith("Ashby returned an error for search_candidates: ")
    assert "invalid_input" in text


async def test_unknown_tool_is_a_tool_error():
    with pytest.raises(ToolError, match="Unknown tool"):
        await dispatch("definitely_not_a_tool", {})
