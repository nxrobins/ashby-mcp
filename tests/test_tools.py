"""Tests for the tool registry — schema/handler consistency and the
handful of `required` lists that must mirror Ashby's OpenAPI spec.
"""

import pathlib
import re

from ashby.handlers import _DEFAULTS, _LOCAL_FIELDS, _SPECIAL
from ashby.tools import _CATALOG, DEFINITIONS, READ_ONLY_TOOLS, ROUTES

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent


def _tools_by_name() -> dict:
    return {t.name: t for t in _CATALOG}


def test_every_tool_is_routed_and_every_route_is_a_tool():
    """A schema without a handler is an unusable tool; a handler without a
    schema is dead code. Keep the two tables in lockstep."""
    advertised = set(_tools_by_name())
    routed = {key for key, route in ROUTES.items() if route.endpoint} | set(_SPECIAL)
    assert advertised == routed, (
        f"unrouted tools: {sorted(advertised - routed)}; "
        f"routes without a schema: {sorted(routed - advertised)}"
    )


def test_readme_tool_count_matches_registry():
    readme = (REPO_ROOT / "README.md").read_text()
    match = re.search(r"(\d+) tools across", readme)
    assert match, "README 'What's included' should state the tool count"
    assert int(match.group(1)) == len(_CATALOG), (
        "README tool count is stale — update the 'What's included' section"
    )


def test_required_fields_mirror_ashby_spec():
    """Pinned against openapi.json: these endpoints reject calls missing
    any of the listed fields, so the schema should say so up front."""
    tools = _tools_by_name()
    assert tools["create_job"].inputSchema["required"] == ["title", "teamId", "locationId"]
    assert tools["transfer_application"].inputSchema["required"] == [
        "applicationId",
        "jobId",
        "interviewPlanId",
        "interviewStageId",
        "startAutomaticActivities",
    ]


def test_search_jobs_has_two_lookup_options():
    schema = _tools_by_name()["search_jobs"].inputSchema
    assert set(schema["properties"]) == {"title", "limit", "requisitionId"}
    assert schema["additionalProperties"] is False


def test_catalog_is_complete_and_only_reads_transform_inputs():
    from jsonschema import Draft202012Validator

    assert set(_DEFAULTS) | set(_LOCAL_FIELDS) | set(_SPECIAL) <= READ_ONLY_TOOLS
    for tool in _CATALOG:
        spec = DEFINITIONS[tool.name]
        assert set(spec) <= {"route", "description", "input", "table", "record", "fields", "hide"}
        assert tool.description and ROUTES[tool.name].label
        Draft202012Validator.check_schema(tool.inputSchema)
        assert tool.inputSchema["additionalProperties"] is False


def test_common_schemas_are_isolated():
    tools = _tools_by_name()
    users = tools["list_users"].inputSchema["properties"]
    locations = tools["list_locations"].inputSchema["properties"]
    assert users["limit"] == locations["limit"]
    assert users["limit"] is not locations["limit"]
