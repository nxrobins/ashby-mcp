"""Load the tool catalog once. The same policy gates discovery and execution."""

import os
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
from importlib.resources import files
from typing import NamedTuple

import mcp.types as types
import yaml
from jsonschema import Draft202012Validator

from . import policy


class Hints(NamedTuple):
    read_only: bool
    destructive: bool
    idempotent: bool


# Explicit classification is mandatory. Only reads can be retried.
_EFFECTS = {
    "read": Hints(True, False, True),
    "add": Hints(False, False, False),
    "attach": Hints(False, False, True),
    "change": Hints(False, True, False),
    "replace": Hints(False, True, True),
}


@dataclass(frozen=True)
class Route:
    effect: str
    label: str
    endpoint: str | None = None  # Composite reports call multiple endpoints.
    upload: str | None = None


DEFINITIONS = yaml.safe_load(files(__package__).joinpath("catalog.yaml").read_bytes())["tools"]
ROUTES = {name: Route(**spec["route"]) for name, spec in DEFINITIONS.items()}
_HINTS = {name: _EFFECTS[route.effect] for name, route in ROUTES.items()}
ALL_TOOL_NAMES = frozenset(ROUTES)
READ_ONLY_TOOLS = frozenset(name for name, hints in _HINTS.items() if hints.read_only)
WRITE_TOOLS = ALL_TOOL_NAMES - READ_ONLY_TOOLS
LOCAL_FILE_TOOLS = frozenset(name for name, route in ROUTES.items() if route.upload)


def _close_schema(schema: dict) -> None:
    """Reject undeclared keys, including in array elements and alternative object types."""
    if schema.get("type") == "object":
        schema["additionalProperties"] = False
    for child in schema.get("properties", {}).values():
        _close_schema(child)
    if "items" in schema:
        _close_schema(schema["items"])
    for key in ("oneOf", "anyOf", "allOf"):
        for child in schema.get(key, []):
            _close_schema(child)


def _tool(name: str, spec: dict) -> types.Tool:
    hints = _HINTS[name]
    # Isolate YAML aliases so a tool's schema cannot mutate a sibling's schema.
    schema = {"type": "object", **deepcopy(spec["input"])}
    _close_schema(schema)
    description = spec["description"]
    if not hints.read_only:
        description += (
            " Requires independent, single-use operator approval for the exact arguments."
        )
    return types.Tool(
        name=name,
        description=description,
        inputSchema=schema,
        annotations=types.ToolAnnotations(
            readOnlyHint=hints.read_only,
            destructiveHint=hints.destructive,
            idempotentHint=hints.idempotent,
        ),
    )


_CATALOG = [_tool(name, spec) for name, spec in DEFINITIONS.items()]
_VALIDATORS = {tool.name: Draft202012Validator(tool.inputSchema) for tool in _CATALOG}


def _timestamp(value: str) -> datetime:
    result = datetime.fromisoformat(
        value.removesuffix("Z") + ("+00:00" if value.endswith("Z") else "")
    )
    if result.tzinfo is None:
        raise ValueError("A timezone is required")
    return result


def validate_arguments(name: str, arguments: dict) -> None:
    """Same checks for direct dispatch, MCP and the independent approval CLI."""
    error = next(_VALIDATORS[name].iter_errors(arguments), None)
    if error:
        # ValidationError.message can echo entire applicant records.
        raise ValueError(f"Invalid input for {name} ({error.validator})")
    for key, value in arguments.items():
        if (
            (key == "id" or key.endswith("Id") or key in {"cursor", "syncToken"})
            and isinstance(value, str)
            and not value.strip()
        ):
            raise ValueError("Empty identifier")
    events = arguments.get("interviewEvents", [])
    if "interviewEvent" in arguments:
        events = [arguments["interviewEvent"]]
    for event in events:
        if _timestamp(event["startTime"]) >= _timestamp(event["endTime"]):
            raise ValueError("Interview must end after it starts")
    field = arguments.get("fieldValue")
    if isinstance(field, dict) and field["minValue"] > field["maxValue"]:
        raise ValueError("Invalid range")
    if (
        "createdBefore" in arguments
        and "createdAfter" in arguments
        and arguments["createdBefore"] <= arguments["createdAfter"]
    ):
        raise ValueError("Invalid date range")


def tool_blocked_reason(name: str) -> str | None:
    role = policy.actor().role
    if name in WRITE_TOOLS and policy.read_only_mode():
        return "read-only session"
    if (role == "reporter" and name in policy.SENSITIVE) or (
        role != "admin" and name in policy.ADMIN_ONLY
    ):
        return "not authorized for this role"
    if name in LOCAL_FILE_TOOLS and not policy.upload_dir():
        return "uploads require ASHBY_UPLOAD_DIR"
    if name in WRITE_TOOLS and not os.getenv("ASHBY_APPROVAL_DB"):
        return "writes require an operator approval store"
    return None


def all_tools() -> list[types.Tool]:
    return [t for t in _CATALOG if tool_blocked_reason(t.name) is None]
