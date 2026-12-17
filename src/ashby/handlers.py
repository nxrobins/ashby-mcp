"""Route validated and authorized calls, then apply field policy and output limits."""

import asyncio
import json
import logging
import os
from collections import namedtuple

import mcp.types as types

from . import approvals, formatting, policy, reporting, tools
from .client import AshbyAPIError, ashby_client, response_diagnostics
from .formatting import format_json, reads
from .reporting import ToolError, check_result
from .tools import READ_ONLY_TOOLS, ROUTES
from .visibility import visible

logger = logging.getLogger(__name__)
MAX_OUTPUT_BYTES = 64 * 1024
_LIST_ALL_MAX_PAGES = 50


def _custom_field(field):
    value = field.get("value")
    if isinstance(value, (dict, list)):
        value = json.dumps(value, separators=(",", ":"), default=str)
    return f"{field.get('title')}: {value}"


def _items(key, render):
    return reads(key)(lambda row: [render(item) for item in row.get(key) or []])


def _count(key):
    return reads(key)(lambda row: len(row.get(key) or []))


@reads("socialLinks")
def _linkedin(row):
    for link in row.get("socialLinks") or []:
        if str(link.get("type", "")).lower() == "linkedin":
            return link.get("url")


_COMPUTED = {
    "linkedin": _linkedin,
    "social_links": _items("socialLinks", lambda s: f"{s.get('type')}: {s.get('url')}"),
    "tag_titles": _items(
        "tags", lambda t: t.get("title") or t.get("id") if isinstance(t, dict) else str(t)
    ),
    "emails": _items("emailAddresses", lambda e: e.get("value")),
    "phones": _items("phoneNumbers", lambda p: p.get("value")),
    "customFields": _items("customFields", _custom_field),
    "customFieldEntries": _items("customFieldEntries", _custom_field),
    "selectable_values": _items(
        "selectableValues",
        lambda v: (
            f"{v.get('label')} = {v.get('value')}" + (" [archived]" if v.get("isArchived") else "")
        ),
    ),
    "candidate_location": reads("location.locationSummary")(
        lambda r: (r.get("location") or r.get("primaryLocation") or {}).get("locationSummary")
    ),
    "project_description": reads("descriptionPlain")(
        lambda r: r.get("descriptionPlain") or r.get("description")
    ),
    "hiring_team": _items(
        "hiringTeam", lambda m: f"{m.get('email') or m.get('userId')} ({m.get('role')})"
    ),
    "job_location": reads("location", "locationId")(
        lambda r: (r.get("location") or {}).get("name") or r.get("locationId")
    ),
    "event_count": _count("interviewEvents"),
    "interviewer_count": _count("interviewerUserIds"),
}
RecordFormat = namedtuple("RecordFormat", "title fields hide", defaults=[()])


def _column(label, field):
    if isinstance(field, str):
        return label, field
    key = _COMPUTED[field["compute"]] if "compute" in field else field["path"]
    return (label, key, field["width"]) if "width" in field else (label, key)


_LIST_FORMATS, _RECORD_FORMATS = {}, {}
for name, spec in tools.DEFINITIONS.items():
    if "fields" in spec:
        fields = [_column(k, v) for k, v in spec["fields"].items()]
        if "record" in spec:
            _RECORD_FORMATS[name] = RecordFormat(spec["record"], fields, spec.get("hide", ()))
        else:
            _LIST_FORMATS[name] = (spec.get("table", ROUTES[name].label), fields)


def _render_result(name: str, payload: dict) -> str:
    """Put continuation and warning metadata before the potentially long body."""
    if formatting.output_format() == "json":
        ordered = payload.copy()
        ordered["results"] = ordered.pop("results")
        return format_json(ordered)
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
    if table := _LIST_FORMATS.get(name):
        body = formatting.format_list(payload, *table)
    elif record := _RECORD_FORMATS.get(name):
        body = formatting.format_record(payload["results"], *record)
    else:
        body = format_json(payload)
    return "\n".join([*notices, f"{ROUTES[name].label}: {body}"])


async def _list_all_candidates(arguments: dict) -> dict:
    """Stop on whole page boundaries so a cursor never skips unseen rows."""
    count_only = arguments.pop("countOnly", False)
    name = "list_all_candidates"
    response = {}
    async for current in reporting.pages(name, arguments, _LIST_ALL_MAX_PAGES):
        count = response.get("total", 0) + len(current["results"])
        rows = [] if count_only else response.get("results", []) + current["results"]
        more = bool(current.get("moreDataAvailable"))
        proposal = dict(success=True, total=count, results=rows, truncated=more)
        if response.get("warnings") or current.get("warnings"):
            proposal["warnings"] = True
        if more:
            proposal.update(moreDataAvailable=True, nextCursor=current["nextCursor"])
        elif current.get("syncToken"):
            proposal["syncToken"] = current["syncToken"]
        if len(_render_result(name, visible(name, proposal)).encode()) > MAX_OUTPUT_BYTES:
            if not response:
                raise ToolError("First page too large. Use list_candidates with a smaller limit.")
            return response
        response = proposal
    return response


_SPECIAL = {
    "list_all_candidates": _list_all_candidates,
    "get_outreach_context": reporting.outreach,
    "get_job_funnel": reporting.funnel,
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
        files = {route.upload: (os.path.basename(arguments["file_path"]), data)}
        form = {"candidateId": arguments["candidateId"]}
        response = await ashby_client._make_multipart_request(route.endpoint, form, files)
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


async def dispatch(name: str, arguments: dict) -> list[types.TextContent]:
    """The sole authorization and validation boundary, including direct calls."""
    if name not in ROUTES:
        raise ToolError("Unknown tool")
    context = f"actor={policy.actor().name} tool={name}"
    token = response_diagnostics.set("")
    try:
        if reason := tools.tool_blocked_reason(name):
            raise ToolError(reason)
        try:
            # Validate the exact JSON snapshot used for approval and submission.
            values = json.loads(json.dumps(arguments, allow_nan=False))
            tools.validate_arguments(name, values)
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
            message = "Write succeeded. Verify in Ashby."
            text = format_json(dict(success=True, truncated=True, message=message))
    except ToolError as exc:
        logger.warning("%s rejected=%s", context, exc)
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
        logger.warning("%s failure=%s %s", context, detail, response_diagnostics.get())
        raise ToolError(f"Ashby returned an error for {name}: {detail}") from None
    else:
        logger.info("%s outcome=success %s", context, response_diagnostics.get())
        return [types.TextContent(type="text", text=text)]
    finally:
        response_diagnostics.reset(token)
