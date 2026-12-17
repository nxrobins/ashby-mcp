"""Load the tool catalog once. The same policy gates discovery and execution."""

import os
from collections import namedtuple
from datetime import datetime
from importlib.resources import files

import mcp.types as types
import yaml
from jsonschema import Draft202012Validator

from . import policy

Hints = namedtuple("Hints", "read_only destructive idempotent")
# Explicit classification is mandatory. Only reads can be retried.
_EFFECTS = {
    "read": Hints(True, False, True),
    "add": Hints(False, False, False),
    "attach": Hints(False, False, True),
    "change": Hints(False, True, False),
    "replace": Hints(False, True, True),
}
Route = namedtuple("Route", "name effect endpoint label upload", defaults=[None])
_specs = yaml.safe_load(files(__package__).joinpath("catalog.yaml").read_bytes())["tools"]
DEFINITIONS = {spec["route"][0]: spec for spec in _specs}
ROUTES = {name: Route(*spec["route"]) for name, spec in DEFINITIONS.items()}
_HINTS = {name: _EFFECTS[route.effect] for name, route in ROUTES.items()}
ALL_TOOL_NAMES = frozenset(ROUTES)
READ_ONLY_TOOLS = frozenset(name for name, hints in _HINTS.items() if hints.read_only)
WRITE_TOOLS = ALL_TOOL_NAMES - READ_ONLY_TOOLS
LOCAL_FILE_TOOLS = frozenset(name for name, route in ROUTES.items() if route.upload)


def _schema(node):
    """Expand string descriptions, isolate aliases and close every nested object."""
    if isinstance(node, list):
        return list(map(_schema, node))
    if not isinstance(node, dict):
        return node
    schema = {key: _schema(value) for key, value in node.items()}
    for name, prop in schema.get("properties", {}).items():
        if isinstance(prop, str):
            schema["properties"][name] = {"type": "string", "description": prop}
    if node.get("type") == "object":
        schema["additionalProperties"] = False
    return schema


def _tool(name: str, spec: dict) -> types.Tool:
    hints = _HINTS[name]
    approval = " Requires independent, single-use operator approval for the exact arguments."
    return types.Tool(
        name=name,
        description=spec["description"] + ("" if hints.read_only else approval),
        inputSchema=_schema({"type": "object", **spec["input"]}),
        annotations=types.ToolAnnotations(
            readOnlyHint=hints.read_only,
            destructiveHint=hints.destructive,
            idempotentHint=hints.idempotent,
        ),
    )


_CATALOG = [_tool(name, spec) for name, spec in DEFINITIONS.items()]
_VALIDATORS = {tool.name: Draft202012Validator(tool.inputSchema) for tool in _CATALOG}


def timestamp(value: str, error: Exception | None = None) -> datetime:
    result = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
    if result.tzinfo is None:
        raise error or ValueError("A timezone is required")
    return result


def validate_arguments(name: str, arguments: dict) -> None:
    """Same checks for direct dispatch, MCP and the independent approval CLI."""
    error = next(_VALIDATORS[name].iter_errors(arguments), None)
    if error:
        # ValidationError.message can echo entire applicant records.
        raise ValueError(f"Invalid input for {name} ({error.validator})")
    for key, value in arguments.items():
        identifier = key in {"id", "cursor", "syncToken"} or key.endswith("Id")
        if identifier and isinstance(value, str) and not value.strip():
            raise ValueError("Empty identifier")
    events = arguments.get("interviewEvents", [])
    if event := arguments.get("interviewEvent"):
        events = [event]
    for event in events:
        if timestamp(event["startTime"]) >= timestamp(event["endTime"]):
            raise ValueError("Interview must end after it starts")
    field = arguments.get("fieldValue")
    if isinstance(field, dict) and field["minValue"] > field["maxValue"]:
        raise ValueError("Invalid range")
    start, end = arguments.get("createdAfter"), arguments.get("createdBefore")
    if start is not None and end is not None and end <= start:
        raise ValueError("Invalid date range")


def tool_blocked_reason(name: str) -> str | None:
    role = policy.actor().role
    if name in WRITE_TOOLS and policy.read_only_mode():
        return "read-only session"
    sensitive = role == "reporter" and name in policy.SENSITIVE
    if sensitive or (role != "admin" and name in policy.ADMIN_ONLY):
        return "not authorized for this role"
    if name in LOCAL_FILE_TOOLS and not policy.upload_dir():
        return "uploads require ASHBY_UPLOAD_DIR"
    if name in WRITE_TOOLS and not os.getenv("ASHBY_APPROVAL_DB"):
        return "writes require an operator approval store"
    return None


def all_tools() -> list[types.Tool]:
    return [t for t in _CATALOG if tool_blocked_reason(t.name) is None]
