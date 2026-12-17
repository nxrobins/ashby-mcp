"""Opt-in read-only smoke tests. Requires --live and a sandbox ASHBY_TEST_API_KEY."""

import pytest

pytestmark = pytest.mark.live


async def _read(call_tool, name, args):
    result = await call_tool(name, args)
    if isinstance(result, str) and "HTTP 403" in result:
        pytest.skip(f"{name} outside the test key's permissions")
    if not isinstance(result, dict) or result.get("success") is not True:
        pytest.fail(f"{name} failed to return a success envelope")
    return result["results"]


@pytest.mark.parametrize(
    "name,args",
    [
        ("list_candidates", {"limit": 1}),
        ("list_jobs", {"limit": 1}),
        ("list_projects", {"limit": 1}),
        ("list_custom_fields", {"objectType": "Candidate", "limit": 100}),
        ("list_candidate_tags", {"limit": 5}),
        ("list_interviews", {"limit": 1}),
        ("list_interview_plans", {}),
    ],
)
async def test_live_list(call_tool, name, args):
    rows = await _read(call_tool, name, args)
    assert isinstance(rows, list)
    if name == "list_custom_fields":
        assert all(row.get("objectType") == "Candidate" for row in rows)


async def test_live_get_candidate_roundtrip(call_tool):
    rows = await _read(call_tool, "list_candidates", {"limit": 1})
    if not rows:
        pytest.skip("Workspace has no candidates to round-trip")
    candidate_id = rows[0]["id"]
    detail = await _read(call_tool, "get_candidate", {"id": candidate_id})
    assert detail["id"] == candidate_id
