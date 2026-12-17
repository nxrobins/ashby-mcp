"""Route validated and authorized calls, then apply field policy and output limits."""

import asyncio
import json
import logging
import os
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import mcp.types as types

from . import approvals, policy
from .client import AshbyAPIError, ashby_client, response_diagnostics
from .formatting import (
    Accessor,
    Column,
    format_json,
    format_list,
    format_record,
    output_format,
    reads,
)
from .reporting import ToolError, check_result, funnel, outreach, pages
from .tools import (
    ALL_TOOL_NAMES,
    DEFINITIONS,
    READ_ONLY_TOOLS,
    ROUTES,
    tool_blocked_reason,
    validate_arguments,
)
from .visibility import visible

logger = logging.getLogger("ashby.handlers")


@reads("socialLinks")
def _linkedin(record: dict) -> str | None:
    """LinkedIn lives in `socialLinks[]`; Ashby has no top-level LinkedIn field on responses."""
    for link in record.get("socialLinks") or []:
        if str(link.get("type", "")).lower() == "linkedin":
            return link.get("url")
    return None


@reads("socialLinks")
def _social_links(record: dict) -> list[str]:
    return [f"{link.get('type')}: {link.get('url')}" for link in record.get("socialLinks") or []]


@reads("tags")
def _tag_titles(record: dict) -> list[str]:
    """Tags are `{id, title, isArchived}` objects; show the titles."""
    return [
        t.get("title") or t.get("id") if isinstance(t, dict) else str(t)
        for t in record.get("tags") or []
    ]


@reads("emailAddresses")
def _emails(record: dict) -> list[str]:
    return [e.get("value") for e in record.get("emailAddresses") or []]


@reads("phoneNumbers")
def _phones(record: dict) -> list[str]:
    return [p.get("value") for p in record.get("phoneNumbers") or []]


def _custom_field_lines(key: str) -> Callable[[dict], list[str]]:
    """`title: value` per custom field entry under `key` (customFields /
    customFieldEntries); structured values are rendered as compact JSON."""

    @reads(key)
    def entries(record: dict) -> list[str]:
        out = []
        for field in record.get(key) or []:
            value = field.get("value")
            if isinstance(value, (dict, list)):
                value = json.dumps(value, separators=(",", ":"), default=str)
            out.append(f"{field.get('title')}: {value}")
        return out

    return entries


@reads("selectableValues")
def _selectable_values(record: dict) -> list[str]:
    return [
        f"{v.get('label')} = {v.get('value')}" + (" [archived]" if v.get("isArchived") else "")
        for v in record.get("selectableValues") or []
    ]


@reads("location.locationSummary")
def _candidate_location(record: dict) -> str | None:
    return (record.get("location") or record.get("primaryLocation") or {}).get("locationSummary")


@reads("descriptionPlain")
def _project_description(record: dict) -> str | None:
    return record.get("descriptionPlain") or record.get("description")


@reads("hiringTeam")
def _hiring_team(record: dict) -> list[str]:
    return [
        f"{m.get('email') or m.get('userId')} ({m.get('role')})"
        for m in record.get("hiringTeam") or []
    ]


@reads("location", "locationId")
def _job_location(record: dict) -> str | None:
    """Jobs carry `locationId`; the `location` object only arrives with expand=["location"]."""
    return (record.get("location") or {}).get("name") or record.get("locationId")


@reads("interviewEvents")
def _event_count(record: dict) -> int:
    return len(record.get("interviewEvents") or [])


@reads("interviewerUserIds")
def _interviewer_count(record: dict) -> int:
    return len(record.get("interviewerUserIds") or [])


@dataclass(frozen=True)
class RecordFormat:
    title: Accessor
    fields: Sequence[Column]
    hide: Sequence[str] = ()


_COMPUTED = {
    "linkedin": _linkedin,
    "social_links": _social_links,
    "tag_titles": _tag_titles,
    "emails": _emails,
    "phones": _phones,
    "customFields": _custom_field_lines("customFields"),
    "customFieldEntries": _custom_field_lines("customFieldEntries"),
    "selectable_values": _selectable_values,
    "candidate_location": _candidate_location,
    "project_description": _project_description,
    "hiring_team": _hiring_team,
    "job_location": _job_location,
    "event_count": _event_count,
    "interviewer_count": _interviewer_count,
}


def _columns(fields: dict) -> list[Column]:
    """Bind catalog paths and named accessors without evaluating Python from YAML."""
    columns = []
    for label, field in fields.items():
        if isinstance(field, str):
            columns.append((label, field))
        else:
            accessor = _COMPUTED[field["compute"]] if "compute" in field else field["path"]
            columns.append(
                (label, accessor, field["width"]) if "width" in field else (label, accessor)
            )
    return columns


_LIST_FORMATS = {}
_RECORD_FORMATS = {}
for name, spec in DEFINITIONS.items():
    if "fields" not in spec:
        continue
    fields = _columns(spec["fields"])
    if "record" in spec:
        _RECORD_FORMATS[name] = RecordFormat(spec["record"], fields, spec.get("hide", ()))
    else:
        _LIST_FORMATS[name] = (spec.get("table", ROUTES[name].label), fields)


def _render(name: str, payload: dict) -> str:
    if table := _LIST_FORMATS.get(name):
        return format_list(payload, *table)
    if record := _RECORD_FORMATS.get(name):
        return format_record(payload["results"], record.title, record.fields, hide=record.hide)
    return format_json(payload)


MAX_OUTPUT_BYTES = 64 * 1024
_LIST_ALL_MAX_PAGES = 50


def _render_result(name: str, payload: dict) -> str:
    """Put continuation and warning metadata before the potentially long body."""
    if output_format() == "json":
        return format_json(
            {k: v for k, v in payload.items() if k != "results"} | {"results": payload["results"]}
        )
    notices = []
    if payload.get("warnings"):
        notices.append("Warning: verify partial results in Ashby.")
    if payload.get("withheldNotes"):
        notices.append("Private or unclassified notes withheld.")
    if "nextOptionOffset" in payload:
        notices.append(f"More options: request optionOffset={payload['nextOptionOffset']}.")
    if name in {"list_applications", "get_application"}:
        notices.append("Contact status unverified. Use get_outreach_context before drafting.")
    if name == "get_application" and payload["results"].get("applicationHistory"):
        notices.append("History preview only. Use list_application_history for complete stages.")
    if name == "list_all_candidates" and payload.get("total") and not payload["results"]:
        notices.append("Count only. Rows omitted.")
    return "\n".join([*notices, f"{ROUTES[name].label}: {_render(name, payload)}"])


async def _list_all_candidates(arguments: dict) -> dict:
    """Stop on whole page boundaries so a cursor never skips unseen rows."""
    count_only = arguments.pop("countOnly", False)
    response = {}
    rows = []
    total = 0
    warnings = False
    endpoint = ROUTES["list_all_candidates"].endpoint
    async for current in pages(endpoint, arguments, _LIST_ALL_MAX_PAGES):
        warnings = warnings or bool(current.get("warnings"))
        count = total + len(current["results"])
        combined = rows if count_only else rows + current["results"]
        proposal = {
            "success": True,
            "total": count,
            "results": combined,
            "truncated": bool(current.get("moreDataAvailable")),
        }
        if warnings:
            proposal["warnings"] = True
        if proposal["truncated"]:
            proposal.update(moreDataAvailable=True, nextCursor=current["nextCursor"])
        elif current.get("syncToken"):
            proposal["syncToken"] = current["syncToken"]
        preview = visible("list_all_candidates", proposal)
        if len(_render_result("list_all_candidates", preview).encode()) > MAX_OUTPUT_BYTES:
            if not response:
                raise ToolError("First page too large. Use list_candidates with a smaller limit.")
            return response
        response = proposal
        total, rows = count, combined
    return response


_SPECIAL = {
    "list_all_candidates": _list_all_candidates,
    "get_outreach_context": outreach,
    "get_job_funnel": funnel,
}
_DEFAULTS = {
    "list_jobs": {"status": ["Open"]},
    "list_sources": {"includeArchived": False},
    "list_hiring_team_roles": {"namesOnly": False},
}
_LOCAL_FIELDS = {
    "list_custom_fields": "objectType",
    "get_custom_field": "optionOffset",
    "list_application_feedback": "fields",
}


async def _execute(name: str, arguments: dict) -> dict:
    route = ROUTES[name]
    read_only = name in READ_ONLY_TOOLS
    if read_only and (handler := _SPECIAL.get(name)):
        return await handler(arguments)
    data = None
    if route.upload:
        try:
            data = await asyncio.to_thread(policy.read_upload, arguments["file_path"])
        except (ValueError, OSError):
            raise ToolError(
                "Invalid staged file. Check ASHBY_UPLOAD_DIR and the 10 MiB limit."
            ) from None
    if not read_only:
        key = approvals.fingerprint(policy.actor().name, name, arguments, data)
        if not await asyncio.to_thread(approvals.consume, key):
            raise ToolError("Independent operator approval required for these exact arguments.")
    if data is not None:
        filename = os.path.basename(arguments["file_path"])
        response = await ashby_client._make_multipart_request(
            route.endpoint,
            {"candidateId": arguments["candidateId"]},
            {route.upload: (filename, data)},
        )
        return check_result(response, listing=False)

    # Keep JSON writes identical to the approved snapshot.
    body = arguments
    if read_only:
        body = {**_DEFAULTS.get(name, {}), **arguments}
        if local := _LOCAL_FIELDS.get(name):
            body.pop(local, None)
    response = await ashby_client._make_request(route.endpoint, body, read_only=read_only)
    search = name.startswith("search_")
    listing = search or name.startswith("list_")
    # Search endpoints signal that the result cap was reached without offering a cursor.
    if search and response.get("moreDataAvailable") is True and not response.get("nextCursor"):
        response = {**response, "moreDataAvailable": False, "warnings": True, "truncated": True}
    result = check_result(response, listing=listing, cursor=arguments.get("cursor"))
    if search and len(result["results"]) >= arguments.get("limit", 100):
        result["truncated"] = True
    rows = result["results"]
    if name == "list_custom_fields" and (kind := arguments.get("objectType")):
        result["results"] = [row for row in rows if row.get("objectType") == kind]
        result["filteredBy"] = {"objectType": kind}
    elif name == "get_custom_field" and (options := rows.get("selectableValues")):
        start = int(arguments.get("optionOffset", 0))
        rows["selectableValues"] = options[start : start + 10]
        if start + 10 < len(options):
            result["nextOptionOffset"] = start + 10
    elif name == "list_application_feedback":
        fields = arguments.get(
            "fields", ["id", "applicationId", "submittedAt", "interviewId", "submittedValues"]
        )
        result["results"] = [{key: row[key] for key in fields if key in row} for row in rows]
    return result


async def dispatch(name: str, arguments: dict[str, Any]) -> list[types.TextContent]:
    """The sole authorization and validation boundary, including direct calls."""
    actor = policy.actor().name
    if name not in ALL_TOOL_NAMES:
        raise ToolError("Unknown tool")
    token = response_diagnostics.set("")
    try:
        if reason := tool_blocked_reason(name):
            raise ToolError(reason)
        try:
            # Validate the exact JSON snapshot used for approval and submission.
            values = json.loads(json.dumps(arguments, allow_nan=False))
            validate_arguments(name, values)
        except (ValueError, TypeError, OverflowError):
            raise ToolError(
                f"Invalid arguments for {name}. Check required fields, types and bounds."
            ) from None
        raw = await _execute(name, values)
        text = _render_result(name, visible(name, raw))
        if len(text.encode()) > MAX_OUTPUT_BYTES:
            if name in READ_ONLY_TOOLS:
                raise ToolError(
                    "Result too large. Narrow filters, lower limit or request fewer expansions."
                )
            text = format_json(
                {"success": True, "truncated": True, "message": "Write succeeded. Verify in Ashby."}
            )
    except ToolError as exc:
        logger.warning("actor=%s tool=%s rejected=%s", actor, name, exc)
        raise
    except Exception as exc:
        if isinstance(exc, AshbyAPIError):
            detail = str(exc)
        elif not ashby_client.api_key and not os.getenv("ASHBY_API_KEY", "").strip():
            detail = "ASHBY_API_KEY is not configured"
        else:
            detail = "Request failed or timed out"
        if name not in READ_ONLY_TOOLS:
            detail += ". Verify the outcome in Ashby before retrying."
        logger.warning(
            "actor=%s tool=%s failure=%s %s", actor, name, detail, response_diagnostics.get()
        )
        raise ToolError(f"Ashby returned an error for {name}: {detail}") from None
    else:
        logger.info("actor=%s tool=%s outcome=success %s", actor, name, response_diagnostics.get())
        return [types.TextContent(type="text", text=text)]
    finally:
        response_diagnostics.reset(token)
