"""Live smoke tests against the real Ashby API.

These hit only **read-only** endpoints so the tests can never corrupt
workspace data. They exist to catch contract drift — if Ashby changes
a field name or a pagination shape, these tests fail before anyone
sees a silently-broken tool.

Opt-in only:  `uv run pytest --live -m live`
Requires a dedicated exported `ASHBY_TEST_API_KEY`.
"""

import pytest

pytestmark = [pytest.mark.live]


def _assert_ok_or_skip_on_403(result, tool_name: str) -> dict:
    """Skip endpoints outside the configured test credential scopes."""
    if isinstance(result, str):
        if "403" in result:
            pytest.skip(f"{tool_name}: API key lacks permission ({result})")

    assert isinstance(result, dict), (
        f"{tool_name} returned unexpected type: {type(result)} ({result!r})"
    )
    assert result.get("success") is True, f"{tool_name} returned {result}"
    return result


async def test_live_list_candidates(call_tool):
    result = await call_tool("list_candidates", {"limit": 1})
    res = _assert_ok_or_skip_on_403(result, "list_candidates")
    assert isinstance(res.get("results"), list)


async def test_live_list_jobs(call_tool):
    res = _assert_ok_or_skip_on_403(await call_tool("list_jobs", {"limit": 1}), "list_jobs")
    assert isinstance(res.get("results"), list)


async def test_live_list_projects(call_tool):
    res = _assert_ok_or_skip_on_403(await call_tool("list_projects", {"limit": 1}), "list_projects")
    assert isinstance(res.get("results"), list)


async def test_live_list_custom_fields_candidate_filter(call_tool):
    """Verifies both the endpoint and the client-side objectType filter."""
    res = _assert_ok_or_skip_on_403(
        await call_tool("list_custom_fields", {"objectType": "Candidate", "limit": 100}),
        "list_custom_fields",
    )
    for field in res.get("results", []):
        assert field.get("objectType") == "Candidate"


async def test_live_list_candidate_tags(call_tool):
    _assert_ok_or_skip_on_403(
        await call_tool("list_candidate_tags", {"limit": 5}), "list_candidate_tags"
    )


async def test_live_list_interviews(call_tool):
    _assert_ok_or_skip_on_403(await call_tool("list_interviews", {"limit": 1}), "list_interviews")


async def test_live_list_interview_plans(call_tool):
    _assert_ok_or_skip_on_403(await call_tool("list_interview_plans", {}), "list_interview_plans")


async def test_live_get_candidate_roundtrip(call_tool):
    """List → info: ensure list results can actually be fed back into info."""
    listing = await call_tool("list_candidates", {"limit": 1})
    if isinstance(listing, str) and "403" in listing:
        pytest.skip(f"list_candidates lacks permission: {listing}")
    results = _assert_ok_or_skip_on_403(listing, "list_candidates").get("results") or []
    if not results:
        pytest.skip("Workspace has no candidates to round-trip")
    candidate_id = results[0]["id"]
    detail = _assert_ok_or_skip_on_403(
        await call_tool("get_candidate", {"id": candidate_id}), "get_candidate"
    )
    assert detail.get("results", {}).get("id") == candidate_id
