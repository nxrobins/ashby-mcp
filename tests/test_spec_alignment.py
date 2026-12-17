"""Every markdown accessor must resolve against Ashby's OpenAPI spec.

The column maps in handlers.py were once written against invented
response shapes (`archiveReason.title`, `candidate.linkedInUrl`,
`department.name`, `note`), so in production those cells rendered as
"—" while the eval fake, built from the same guesses, passed. This test
walks every dotted path (and every path a callable declares with
@reads) through the endpoint's 200 `results` schema in openapi.json.
"""

import json
import pathlib

import pytest

from ashby.formatting import accessor_paths
from ashby.handlers import _LIST_FORMATS, _RECORD_FORMATS
from ashby.tools import _CATALOG, LOCAL_FILE_TOOLS, ROUTES

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
SPEC = json.loads((REPO_ROOT / "openapi.json").read_text())


def _deref(node):
    """Follow $ref, keeping sibling keys: the spec nests `properties` beside a $ref."""
    hops = 0
    while isinstance(node, dict) and "$ref" in node and hops < 20:
        target = SPEC
        for part in node["$ref"][2:].split("/"):
            part = part.replace("~1", "/")
            target = target[int(part)] if isinstance(target, list) else target[part]
        merged = dict(target) if isinstance(target, dict) else target
        if isinstance(merged, dict):
            for key, value in node.items():
                if key == "$ref":
                    continue
                if key == "properties" and isinstance(merged.get("properties"), dict):
                    merged["properties"] = {**merged["properties"], **value}
                else:
                    merged[key] = value
        node = merged
        hops += 1
    return node


def _variants(node, depth=0):
    """Visit union and intersection branches for request and response checks."""
    schema = _deref(node)
    yield schema
    if depth < 8:
        for key in ("allOf", "oneOf", "anyOf"):
            for child in schema.get(key, ()):
                yield from _variants(child, depth + 1)


def _properties(schema):
    props = {}
    for variant in _variants(schema):
        for name, field in variant.get("properties", {}).items():
            props.setdefault(name, field)
    return props


def _items(schema):
    return next((node["items"] for node in _variants(schema) if "items" in node), None)


def _results_schema(endpoint):
    response = SPEC["paths"][endpoint]["post"]["responses"]["200"]
    props = _properties(response["content"]["application/json"]["schema"])
    assert "results" in props, f"{endpoint}: no `results` in the 200 response schema"
    return props["results"]


def _resolves(schema, path):
    node = schema
    for part in path.split("."):
        node = _deref(node)
        if not isinstance(node, dict):
            return False
        if part.isdigit():
            items = _items(node)
            if items is None:
                return False
            node = items
            continue
        props = _properties(node)
        if part in props:
            node = props[part]
            continue
        # A free-form object (no declared properties) may hold anything.
        return not props and node.get("additionalProperties") is not False and "items" not in node
    return True


def _cases():
    for tool, (_title, columns) in _LIST_FORMATS.items():
        item = _items(_results_schema(ROUTES[tool].endpoint))
        assert item is not None, f"{tool}: results is not an array in the spec"
        for column in columns:
            for path in accessor_paths(column[1]):
                yield pytest.param(item, path, id=f"{tool}:{column[0]}={path}")
    for tool, fmt in _RECORD_FORMATS.items():
        record = _results_schema(ROUTES[tool].endpoint)
        for path in accessor_paths(fmt.title):
            yield pytest.param(record, path, id=f"{tool}:<title>={path}")
        for column in fmt.fields:
            for path in accessor_paths(column[1]):
                yield pytest.param(record, path, id=f"{tool}:{column[0]}={path}")


@pytest.mark.parametrize("schema,path", list(_cases()))
def test_accessor_path_exists_in_spec(schema, path):
    assert _resolves(schema, path), f"{path!r} is not in the endpoint's response schema"


def test_every_callable_accessor_declares_what_it_reads():
    undeclared = []
    for tool, (_title, columns) in _LIST_FORMATS.items():
        undeclared += [
            f"{tool}:{c[0]}" for c in columns if callable(c[1]) and not accessor_paths(c[1])
        ]
    for tool, fmt in _RECORD_FORMATS.items():
        undeclared += [
            f"{tool}:{c[0]}" for c in fmt.fields if callable(c[1]) and not accessor_paths(c[1])
        ]
    assert not undeclared, f"callable accessors without @reads: {undeclared}"


# Request contracts are independently checked against the same upstream snapshot.
# Conditional parameters handled by the server are intentionally absent upstream.
LOCAL_FIELDS = {
    "list_custom_fields": {"objectType"},
    "get_custom_field": {"optionOffset"},
    "list_all_candidates": {"countOnly"},
    "list_application_feedback": {"fields"},
}


def _compare_request(client, upstream, path):
    upstream = _deref(upstream)
    options = list(_variants(upstream))
    types = {node["type"] for node in options if isinstance(node.get("type"), str)}
    scope = client.get("type")
    if types and scope:
        for kind in scope if isinstance(scope, list) else [scope]:
            assert kind in types or (kind == "integer" and "number" in types), path
    enums = {v for node in options for v in node.get("enum", [])}
    if enums and "enum" in client:
        assert set(client["enum"]) <= enums, path
    for key in ("minimum", "maximum", "minLength", "maxLength", "minItems", "maxItems"):
        if key in client:
            bounds = [opt[key] for opt in options if key in opt]
            for bound in bounds:
                if key.startswith("min"):
                    assert client[key] >= bound, path
                else:
                    assert client[key] <= bound, path
    if "properties" in client:
        assert client.get("additionalProperties") is False, path
        props = _properties(upstream)
        assert set(upstream.get("required", [])) <= set(client.get("required", [])), path
        for field, child in client["properties"].items():
            assert field in props, f"{path}.{field}"
            _compare_request(child, props[field], f"{path}.{field}")
    if "items" in client:
        item = _items(upstream)
        assert item is not None, path
        _compare_request(client["items"], item, path + "[]")
    for branch in client.get("oneOf", []):
        _compare_request(branch, upstream, path)


def _input_cases():
    from copy import deepcopy

    for tool in _CATALOG:
        name = tool.name
        schema = deepcopy(tool.inputSchema)
        if name in {"get_job_funnel", "get_outreach_context"}:
            # These compose existing reads and have dedicated wire tests.
            continue
        endpoint = ROUTES[name].endpoint
        if name in LOCAL_FILE_TOOLS:
            part = ROUTES[name].upload
            description = SPEC["paths"][endpoint]["post"]["description"]
            assert "multipart/form-data" in description and f"`{part}`" in description
            schema["properties"].pop("file_path")
        for field in LOCAL_FIELDS.get(name, set()):
            schema["properties"].pop(field)
        if name == "list_hiring_team_roles":
            schema["properties"]["namesOnly"] = {"type": "boolean"}
            schema["required"] = ["namesOnly"]
        yield pytest.param(schema, endpoint, id=name)


@pytest.mark.parametrize("schema,endpoint", list(_input_cases()))
def test_advertised_request_matches_upstream(schema, endpoint):
    operation = SPEC["paths"][endpoint]["post"]
    assert not operation.get("deprecated")
    assert not operation["description"].startswith("**Deprecated")
    request = operation["requestBody"]["content"]["application/json"]["schema"]
    _compare_request(schema, request, endpoint)


def test_feedback_projection_only_offers_published_fields():
    feedback = next(t for t in _CATALOG if t.name == "list_application_feedback")
    offered = feedback.inputSchema["properties"]["fields"]["items"]["enum"]
    actual = _properties(_items(_results_schema(ROUTES[feedback.name].endpoint)))
    assert set(offered) <= set(actual)


def test_ashby_version_matches_snapshot():
    from ashby.client import API_VERSION

    assert SPEC["info"]["version"] == API_VERSION


def test_snapshot_contains_transitive_closure_of_routes():
    from scripts.refresh_openapi import snapshot

    assert snapshot(SPEC) == SPEC
