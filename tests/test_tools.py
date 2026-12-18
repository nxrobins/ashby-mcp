import json
import pathlib
import re

from ashby.handlers import _DEFAULTS, _LOCAL_FIELDS, _SPECIAL
from ashby.tools import _CATALOG, DEFINITIONS, READ_ONLY_TOOLS, ROUTES, validate_arguments

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
SCHEMAS = {tool.name: tool.inputSchema for tool in _CATALOG}


def test_every_tool_is_routed_and_every_route_is_a_tool():
    routed = {key for key, route in ROUTES.items() if route.endpoint} | set(_SPECIAL)
    assert set(SCHEMAS) == routed


def test_readme_tool_count_matches_registry():
    readme = (REPO_ROOT / "README.md").read_text()
    match = re.search(r"(\d+) tools across", readme)
    assert match and int(match.group(1)) == len(_CATALOG)


def test_migration_examples_match_tool_inputs():
    guide = (REPO_ROOT / "MIGRATION.md").read_text()
    examples = json.loads(guide.split("```json\n", 1)[1].split("```", 1)[0])
    assert {
        "update_interview_schedule",
        "update_candidate",
        "set_custom_field_value",
    } <= examples.keys()
    for name, arguments in examples.items():
        validate_arguments(name, arguments)


def test_required_fields_mirror_ashby_spec():
    assert SCHEMAS["create_job"]["required"] == ["title", "teamId", "locationId"]
    assert SCHEMAS["transfer_application"]["required"] == [
        "applicationId",
        "jobId",
        "interviewPlanId",
        "interviewStageId",
        "startAutomaticActivities",
    ]


def test_search_jobs_has_two_lookup_options():
    schema = SCHEMAS["search_jobs"]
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
    users = SCHEMAS["list_users"]["properties"]
    locations = SCHEMAS["list_locations"]["properties"]
    assert users["limit"] == locations["limit"]
    assert users["limit"] is not locations["limit"]
