"""Check formatter primitives and the exact output of dispatched tools."""

import pytest

from ashby.formatting import format_list, format_record, get_value, table
from ashby.handlers import ToolError, dispatch
from evals import workspace as ws

ADA = {
    "id": "c1",
    "name": "Ada Lovelace",
    "position": "Engineer",
    "company": "Analytical Engines Ltd",
    "school": "Cambridge",
    "socialLinks": [{"type": "LinkedIn", "url": "https://linkedin.com/in/ada"}],
    "primaryEmailAddress": {"value": "ada@example.com"},
    "source": {"title": "LinkedIn"},
    "createdAt": "2024-12-01T10:00:00Z",
}


@pytest.mark.parametrize(
    "obj,key,expected",
    [
        ({"a": {"b": {"c": 7}}}, "a.b.c", 7),
        ({"a": {"b": {"c": 7}}}, "a.b.missing", "—"),
        ({"a": 1}, "missing", "—"),
        ({"a": None}, "a", "—"),
        ({"a": ""}, "a", "—"),
        (None, "a", "—"),
        ({"city": "SF", "country": "US"}, lambda r: f"{r['city']}, {r['country']}", "SF, US"),
    ],
)
def test_lookup(obj, key, expected):
    assert get_value(obj, key) == expected


def test_get_value_list_index():
    obj = {"locations": [{"locationName": "SF"}, {"locationName": "NYC"}]}
    assert get_value(obj, "locations.0.locationName") == "SF"
    assert get_value(obj, "locations.1.locationName") == "NYC"
    assert get_value(obj, "locations.5.locationName") == "—"


def test_table_empty_gives_placeholder():
    assert table([], [("id", "id")]) == "_(no results)_"


def test_table_shape():
    rows = [dict(id="c1", name="Ada"), dict(id="c2", name="Alan")]
    out = table(rows, [("id", "id"), ("name", "name")])
    lines = out.splitlines()
    assert lines[0] == "| id | name |"
    assert "---" in lines[1]
    assert lines[2] == "| c1 | Ada |"
    assert lines[3] == "| c2 | Alan |"


def test_table_escapes_pipes_and_truncates():
    rows = [{"note": "a|b"}, {"note": "x" * 80}]
    out = table(rows, [("note", "note")])
    assert r"a\|b" in out
    assert "…" in out  # long cell was truncated


def test_format_list_includes_count_and_cursor():
    rows = [dict(id="c1", name="Ada")]
    response = dict(success=True, results=rows, moreDataAvailable=True, nextCursor="abc")
    out = format_list(response, "Candidates", [("id", "id"), ("name", "name")])
    assert "## Candidates (1, more available)" in out
    assert "| c1 | Ada |" in out
    assert "Next cursor: `abc`" in out


def test_format_record_basic():
    out = format_record(ADA, "name", [("email", "primaryEmailAddress.value")])
    assert out.startswith("## Ada Lovelace (`c1`)")
    assert "- **email**: ada@example.com" in out


async def test_list_candidates_renders_table(markdown):
    alan = dict(
        id="c2",
        name="Alan Turing",
        primaryEmailAddress={"value": "alan@example.com"},
        source={"title": "Referral"},
    )
    text = await markdown(
        "list_candidates",
        [ADA, alan],
        {"limit": 2},
        path="/candidate.list",
        moreDataAvailable=False,
    )
    assert "## Candidates (2)" in text
    assert (
        "| id | name | position | company | school | linkedin | email | source | created |" in text
    )
    assert (
        "| c1 | Ada Lovelace | Engineer | Analytical Engines Ltd | Cambridge "
        "| https://linkedin.com/in/ada | ada@example.com | LinkedIn |"
    ) in text
    assert "| c2 | Alan Turing | — | — | — | — | alan@example.com | Referral |" in text
    assert '"success": true' not in text


@pytest.mark.parametrize("more", [True, False])
async def test_all_candidates_distinguishes_page_cap_from_completion(markdown, monkeypatch, more):
    monkeypatch.setattr("ashby.handlers._LIST_ALL_MAX_PAGES", 1)
    meta = dict(nextCursor="cursor-2") if more else dict(syncToken="sync-abc")
    text = await markdown(
        "list_all_candidates", [ADA], path="/candidate.list", moreDataAvailable=more, **meta
    )
    if more:
        assert "## All candidates (1, more available)" in text
        assert "Next cursor: `cursor-2`" in text and "Truncated at 1 results" in text
    else:
        assert "## All candidates (1)" in text and "Truncated" not in text
        assert "Sync token: `sync-abc`" in text


async def test_list_sources_table_uses_source_type(markdown):
    text = await markdown(
        "list_sources", [ws.SOURCES[0]], path="/source.list", moreDataAvailable=False
    )
    assert "## Sources (1)" in text and "| s_linkedin | LinkedIn | Job Board | no |" in text


async def test_get_candidate_renders_record(markdown):
    row = dict(
        ADA,
        primaryPhoneNumber={"value": "555-0100"},
        primaryLocation={"locationSummary": "London, UK"},
        tags=[{"id": "t1", "title": "referral"}, {"id": "t2", "title": "ex-google"}],
        applicationIds=["a1", "a2"],
        customFields=[{"title": "Referred By", "value": "Bob"}],
        fileHandles=[{"id": "f1", "name": "cv.pdf", "handle": "h1"}],
    )
    text = await markdown("get_candidate", row, {"id": "c1"}, path="/candidate.info")
    assert text.startswith("Candidate: ") and "## Ada Lovelace (`c1`)" in text
    assert "- **email**: ada@example.com" in text and "- **phone**: 555-0100" in text
    assert "- **source**: LinkedIn" in text and "- **tags**: referral, ex-google" in text
    assert "- **linkedin**: https://linkedin.com/in/ada" in text
    assert "- **location**: London, UK" in text and "- **applications**: a1, a2" in text
    assert "- **custom_fields**: Referred By: Bob" in text
    assert '- **fileHandles**: {"id":"f1","name":"cv.pdf","handle":"h1"}' in text


async def test_unformatted_tool_falls_back_to_json(markdown, write_access):
    text = await markdown(
        "create_candidate", {"id": "c_new"}, {"name": "New Person"}, path="/candidate.create"
    )
    assert text.startswith("Created candidate: ") and '"id": "c_new"' in text


@pytest.mark.parametrize("listing", [True, False])
async def test_error_envelope_never_renders_a_result(monkeypatch, api_error, listing):
    if listing:
        name, path, args = "list_applications", "/application.list", {"jobId": "not-a-uuid"}
        code, message = "invalid_input", "jobId must be a UUID"
    else:
        name, path, args = "get_candidate", "/candidate.info", {"id": "c_missing"}
        code, message = "not_found", "Candidate not found"
    monkeypatch.setenv("ASHBY_OUTPUT", "markdown")
    info_code = "INVALID_ARGUMENT" if listing else "NOT_FOUND"
    api_error(path, code, errorInfo={"code": info_code, "message": message})
    with pytest.raises(ToolError) as error:
        await dispatch(name, args)
    text = str(error.value)
    assert text.startswith(f"Ashby returned an error for {name}: ") and code in text
    assert message not in text and "errorInfo" not in text
    forbidden = ["(no results)", "## Applications", "## Record", "- **email**: —"]
    assert not any(value in text for value in forbidden)


async def test_list_applications_reads_ashby_shapes(markdown):
    row = dict(ws.APPLICATIONS[0], archiveReason=ws.ARCHIVE_REASONS[0])
    text = await markdown(
        "list_applications", [row], {"status": "Archived"}, path="/application.list"
    )
    assert (
        "| id | candidate_id | candidate | email | job | stage | status | archive_reason "
        "| source | created |"
    ) in text
    assert (
        "| a_01 | c_sales_01 | Priya Raman | priya@example.com | Account Executive "
        "| Archived | Archived | Timing (not right now) | LinkedIn |"
    ) in text


async def test_candidate_notes_show_full_content_and_author(markdown):
    note = ("Strong discovery skills; closed a $2M pipeline. " * 5).strip()
    row = dict(
        ws.CANDIDATE_NOTES["c_sales_01"][0], content=note, author={"email": "hm@example.com"}
    )
    text = await markdown(
        "list_candidate_notes", [row], {"candidateId": "c_sales_01"}, path="/candidate.listNotes"
    )
    assert "| hm@example.com |" in text and note in text


async def test_jobs_location_uses_expanded_name_or_falls_back_to_id(markdown):
    first, second = ws.JOBS[:2]
    rows = [dict(first, location=ws.LOCATIONS[first["locationId"]]), second]
    text = await markdown("list_jobs", rows, {"expand": ["location"]}, path="/job.list")
    assert (
        "| j_eng_senior | Senior Software Engineer | Open | FullTime | San Francisco | d_eng |"
        in text
    )
    assert (
        "| j_eng_staff | Staff Software Engineer | Open | FullTime | loc_remote | d_eng |" in text
    )


async def test_custom_fields_table_lists_selectable_values(markdown):
    options = [dict(label=s, value=s.lower()) for s in ("Junior", "Senior")]
    field = dict(
        id="f1",
        title="Level",
        fieldType="ValueSelect",
        objectType="Candidate",
        isArchived=False,
        selectableValues=options,
    )
    text = await markdown("list_custom_fields", [field], path="/customField.list")
    assert (
        "| f1 | Level | ValueSelect | Candidate | Junior = junior, Senior = senior | no |" in text
    )


async def test_record_view_keeps_expanded_objects_and_hides_noise(markdown):
    row = dict(
        ws.APPLICATIONS[0],
        openings=[{"id": "op1", "openingState": "Open"}],
        submitterClientIp="203.0.113.5",
    )
    args = {"applicationId": "a_01", "expand": ["openings"]}
    text = await markdown("get_application", row, args, path="/application.info")
    assert "## Priya Raman (`a_01`)" in text and "- **email**: priya@example.com" in text
    assert '- **openings**: {"id":"op1","openingState":"Open"}' in text
    assert "203.0.113.5" not in text
