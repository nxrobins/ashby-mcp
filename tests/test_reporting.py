import json

import pytest

from ashby.handlers import ToolError, dispatch


def respond(mock, results, **extra):
    mock.add_response(json={"success": True, "results": results, **extra})


@pytest.mark.parametrize("status", [True, None, "false"])
async def test_outreach_abstains_on_restricted_or_unknown(status, httpx_mock):
    respond(httpx_mock, {"id": "c", "doNotContact": status})
    with pytest.raises(ToolError, match="Do not draft"):
        await dispatch("get_outreach_context", {"candidateId": "c"})
    assert len(httpx_mock.get_requests()) == 1


@pytest.mark.parametrize("fmt", ["markdown", "json"])
async def test_privacy_markers_and_outreach_context(httpx_mock, monkeypatch, fmt):
    monkeypatch.setenv("ASHBY_OUTPUT", fmt)
    notes = [
        {"content": "internal", "isPrivate": True},
        {"content": "unknown flag"},
        {"content": "permitted", "isPrivate": False},
    ]
    respond(httpx_mock, [{"id": "c", "doNotContact": True}])
    respond(httpx_mock, notes)
    respond(httpx_mock, {"id": "c", "name": "Ada", "doNotContact": False})
    respond(httpx_mock, notes)
    rows = (await dispatch("list_candidates", {}))[0].text
    assert "doNotContact" in rows and ("yes" in rows or "true" in rows)
    for name in ("list_candidate_notes", "get_outreach_context"):
        text = (await dispatch(name, {"candidateId": "c"}))[0].text
        assert "permitted" in text and "unknown flag" not in text and '"internal"' not in text
        assert "private" in text.lower()
        assert "| internal |" not in text


async def test_funnel_deduplicates_reentry_and_traverses_every_page(httpx_mock, call_tool):
    def app(i):
        return {"id": i, "job": {"id": "j"}, "source": {"id": "s", "title": "Referral"}}

    def event(i, stage):
        return {
            "id": i,
            "stageId": stage,
            "title": stage,
            "enteredStageAt": "2026-01-01T00:00:00Z",
            "leftStageAt": "2026-01-01T01:00:00Z",
        }

    respond(httpx_mock, [app("a")], moreDataAvailable=True, nextCursor="apps")
    respond(httpx_mock, [event("1", "onsite")], moreDataAvailable=True, nextCursor="history")
    respond(httpx_mock, [event("2", "onsite"), event("3", "archived")])
    respond(httpx_mock, [app("b")])
    respond(httpx_mock, [event("4", "onsite")])
    report = (await call_tool("get_job_funnel", {"jobId": "j"}))["results"]
    assert report["applications"] == 2 and report["applicationsBySource"] == {"s": 2}
    onsite = report["stages"][0]
    assert onsite["reached"] == 2 and onsite["completedSeconds"] == 10800
    assert [json.loads(r.content).get("cursor") for r in httpx_mock.get_requests()] == [
        None,
        None,
        "history",
        "apps",
        None,
    ]


@pytest.mark.parametrize(
    "invalid",
    [
        {},
        {"success": True},
        {"success": True, "results": {}},
        {"success": True, "results": [], "moreDataAvailable": True},
    ],
)
async def test_malformed_envelope_never_implies_empty_or_complete(httpx_mock, invalid):
    httpx_mock.add_response(json=invalid)
    with pytest.raises(ToolError):
        await dispatch("list_all_candidates", {})


async def test_repeated_cursor_fails_closed(httpx_mock):
    for cursor in ("a", "b", "a"):
        respond(httpx_mock, [{"id": "c"}], moreDataAvailable=True, nextCursor=cursor)
    with pytest.raises(ToolError, match="Repeated"):
        await dispatch("list_all_candidates", {})


async def test_byte_budget_stops_at_last_whole_page(httpx_mock, call_tool, monkeypatch):
    monkeypatch.setattr("ashby.handlers.MAX_OUTPUT_BYTES", 500)
    respond(httpx_mock, [{"id": "first"}], moreDataAvailable=True, nextCursor="next")
    respond(httpx_mock, [{"id": "second", "extra": "x" * 1000}], syncToken="not-yet")
    data = await call_tool("list_all_candidates", {"syncToken": "old", "createdAfter": 100})
    assert data["truncated"] and data["nextCursor"] == "next" and "syncToken" not in data
    assert data["results"] == [{"id": "first"}]
    assert json.loads(httpx_mock.get_requests()[1].content) == {
        "cursor": "next",
        "syncToken": "old",
        "createdAfter": 100,
        "limit": 100,
    }


async def test_count_only_and_warnings(httpx_mock, call_tool):
    respond(httpx_mock, [{"name": "private"}], warnings=["echo private"])
    data = await call_tool("list_all_candidates", {"countOnly": True})
    assert data["total"] == 1 and data["results"] == [] and data["warnings"]
    assert "private" not in str(data)


async def test_options_page_keeps_codes_and_archive_status(httpx_mock, monkeypatch):
    monkeypatch.setenv("ASHBY_OUTPUT", "markdown")
    options = [{"label": "London", "value": f"code-{i}", "isArchived": i == 1} for i in range(12)]
    options[8]["label"] = "L" * 1200
    for _ in range(2):
        respond(httpx_mock, {"id": "f", "title": "City", "selectableValues": options})
    text = (await dispatch("get_custom_field", {"customFieldId": "f"}))[0].text
    assert "code-9" in text
    assert "optionOffset=10" in text and "London = code-1 [archived]" in text
    rest = (await dispatch("get_custom_field", {"customFieldId": "f", "optionOffset": 10}))[0].text
    assert "code-11" in rest and "optionOffset" not in rest
    assert all(json.loads(r.content) == {"customFieldId": "f"} for r in httpx_mock.get_requests())


async def test_current_and_legacy_display(httpx_mock, monkeypatch):
    monkeypatch.setenv("ASHBY_OUTPUT", "markdown")
    for key in ("location", "primaryLocation"):
        respond(httpx_mock, {"id": "c", key: {"locationSummary": "London"}})
        text = (await dispatch("get_candidate", {"id": "c"}))[0].text
        assert text.count("London") == 1
    for key in ("descriptionPlain", "description"):
        respond(httpx_mock, {"id": "p", key: "Text", "descriptionHtml": "<b>Text</b>"})
        assert (await dispatch("get_project", {"projectId": "p"}))[0].text.count("Text") == 1
    respond(
        httpx_mock,
        {"id": "j", "locationId": "city", "location": {"name": "London", "isRemote": True}},
    )
    text = (await dispatch("get_job", {"id": "j", "expand": ["location"]}))[0].text
    assert "city" in text and "London" in text and "isRemote" in text


@pytest.mark.parametrize(
    "tool,endpoint,body",
    [
        ("list_hiring_team_roles", "hiringTeamRole.list", {"namesOnly": False}),
        ("list_archive_reasons", "archiveReason.list", {}),
        ("list_departments", "department.list", {"cursor": "next"}),
        ("list_locations", "location.list", {"limit": 1}),
        ("list_users", "user.list", {"limit": 5}),
        (
            "list_interview_events",
            "interviewEvent.list",
            {"cursor": "next", "interviewScheduleId": "s"},
        ),
        ("list_interview_plans", "interviewPlan.list", {"cursor": "next"}),
        (
            "list_application_history",
            "application.listHistory",
            {"applicationId": "a", "cursor": "next"},
        ),
        ("search_jobs", "job.search", {"requisitionId": "req-1", "limit": 10}),
    ],
)
async def test_discovery_and_continuation(tool, endpoint, body, httpx_mock):
    respond(httpx_mock, [])
    await dispatch(tool, {} if tool == "list_hiring_team_roles" else body)
    request = httpx_mock.get_request()
    assert request.url.path == "/" + endpoint
    assert json.loads(request.content) == body


async def test_select_feedback_fields_locally(httpx_mock, call_tool):
    row = {
        "id": "f",
        "applicationId": "a",
        "submittedValues": [{"value": "example"}],
        "submittedByUser": {"email": "user@example.org"},
        "futureField": "sensitive",
    }
    for _ in range(2):
        respond(httpx_mock, [row])
    query = {"applicationId": "a"}
    default = (await call_tool("list_application_feedback", query))["results"][0]
    assert "submittedValues" in default and "submittedByUser" not in default
    assert "futureField" not in default
    selected = await call_tool("list_application_feedback", {**query, "fields": ["id"]})
    assert selected["results"] == [{"id": "f"}]
    assert all(json.loads(r.content) == query for r in httpx_mock.get_requests())
    with pytest.raises(ToolError):
        await dispatch("list_application_feedback", {**query, "fields": ["futureField"]})


async def test_explicit_search_limit_is_marked_incomplete(httpx_mock, call_tool):
    respond(httpx_mock, [{"id": "c"}])
    results = await call_tool("search_candidates", {"name": "A", "limit": 1})
    assert results["truncated"]


async def test_funnel_refuses_to_publish_totals_past_page_cap(httpx_mock):
    respond(httpx_mock, [{"id": "a", "job": {"id": "j"}}])
    for i in range(10):
        respond(
            httpx_mock,
            [{"id": str(i), "stageId": "s"}],
            moreDataAvailable=True,
            nextCursor=str(i + 1),
        )
    with pytest.raises(ToolError, match="Incomplete report"):
        await dispatch("get_job_funnel", {"jobId": "j"})
    assert len(httpx_mock.get_requests()) == 11
