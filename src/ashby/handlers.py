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
    RECORD_FIELD_CHARS,
    Accessor,
    Column,
    format_json,
    format_list,
    format_record,
    output_format,
    reads,
)
from .reporting import ToolError, check_result, funnel, outreach, page
from .tools import (
    ALL_TOOL_NAMES,
    LOCAL_FILE_TOOLS,
    READ_ONLY_TOOLS,
    tool_blocked_reason,
    validate_arguments,
)
from .visibility import visible

logger = logging.getLogger("ashby.handlers")


# ---------------------------------------------------------------------------
# Tool routes
# ---------------------------------------------------------------------------


_SIMPLE: dict[str, tuple[str, str]] = {
    "list_application_history": ("/application.listHistory", "Stage history"),
    "list_archive_reasons": ("/archiveReason.list", "Archive reasons"),
    "list_locations": ("/location.list", "Locations"),
    "list_departments": ("/department.list", "Departments"),
    "list_users": ("/user.list", "Users"),
    # Candidates
    "create_candidate": ("/candidate.create", "Created candidate"),
    "search_candidates": ("/candidate.search", "Search results"),
    "list_candidates": ("/candidate.list", "Candidate list"),
    "get_candidate": ("/candidate.info", "Candidate"),
    "update_candidate": ("/candidate.update", "Updated candidate"),
    "add_candidate_tag": ("/candidate.addTag", "Tag added"),
    "list_candidate_tags": ("/candidateTag.list", "Candidate tags"),
    "add_candidate_to_project": ("/candidate.addProject", "Project added"),
    "create_candidate_note": ("/candidate.createNote", "Note created"),
    "list_candidate_notes": ("/candidate.listNotes", "Candidate notes"),
    "list_candidate_client_info": ("/candidate.listClientInfo", "Candidate client info"),
    "anonymize_candidate": ("/candidate.anonymize", "Anonymized"),
    # Projects
    "get_project": ("/project.info", "Project"),
    "list_projects": ("/project.list", "Projects"),
    "search_projects": ("/project.search", "Project search results"),
    # Custom fields
    "create_custom_field": ("/customField.create", "Custom field created"),
    "set_custom_field_value": ("/customField.setValue", "Custom field value set"),
    # Jobs
    "create_job": ("/job.create", "Created job"),
    "search_jobs": ("/job.search", "Job search results"),
    "get_job": ("/job.info", "Job"),
    "update_job": ("/job.update", "Job updated"),
    "set_job_status": ("/job.setStatus", "Job status set"),
    # Applications
    "create_application": ("/application.create", "Created application"),
    "list_applications": ("/application.list", "Applications"),
    "get_application": ("/application.info", "Application"),
    "update_application": ("/application.update", "Application updated"),
    "change_application_stage": ("/application.changeStage", "Stage changed"),
    "change_application_source": ("/application.changeSource", "Source changed"),
    "transfer_application": ("/application.transfer", "Application transferred"),
    "add_application_hiring_team_member": (
        "/application.addHiringTeamMember",
        "Hiring team member added",
    ),
    "remove_application_hiring_team_member": (
        "/application.removeHiringTeamMember",
        "Hiring team member removed",
    ),
    # Interviews
    "get_interview": ("/interview.info", "Interview"),
    "list_interviews": ("/interview.list", "Interviews"),
    "create_interview_schedule": ("/interviewSchedule.create", "Interview scheduled"),
    "list_interview_schedules": ("/interviewSchedule.list", "Interview schedules"),
    "update_interview_schedule": ("/interviewSchedule.update", "Interview schedule updated"),
    "cancel_interview_schedule": ("/interviewSchedule.cancel", "Interview schedule cancelled"),
    "list_interview_events": ("/interviewEvent.list", "Interview events"),
    "list_interview_plans": ("/interviewPlan.list", "Interview plans"),
    "list_interview_stages": ("/interviewStage.list", "Interview stages"),
    "get_interview_stage": ("/interviewStage.info", "Interview stage"),
    "list_interview_stage_groups": ("/interviewStageGroup.list", "Interview stage groups"),
    "list_application_feedback": ("/applicationFeedback.list", "Application feedback"),
}


# ---------------------------------------------------------------------------
# Output formatting — per-tool column maps feed formatting.py to turn
# verbose Ashby JSON into compact markdown tables (for lists) or labeled
# sections (for single records). Tools without a map fall back to JSON.
# Set ASHBY_OUTPUT=json to disable formatting entirely.
#
# Every dotted path below is checked against openapi.json by
# tests/test_spec_alignment.py; callables declare what they read with
# @reads so the same test covers them.
# ---------------------------------------------------------------------------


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


_custom_fields = _custom_field_lines("customFields")
_custom_field_entries = _custom_field_lines("customFieldEntries")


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


@reads("location")
def _location_details(record: dict) -> dict | None:
    return record.get("location")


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


_CANDIDATE_COLS: Sequence[Column] = [
    ("id", "id"),
    ("name", "name"),
    ("position", "position"),
    ("company", "company"),
    ("school", "school"),
    ("linkedin", _linkedin),
    ("email", "primaryEmailAddress.value"),
    ("source", "source.title"),
    ("created", "createdAt"),
    ("doNotContact", "doNotContact"),
]

_JOB_COLS: Sequence[Column] = [
    ("id", "id"),
    ("title", "title"),
    ("status", "status"),
    ("employment", "employmentType"),
    ("location", _job_location),
    ("department_id", "departmentId"),
    ("updated", "updatedAt"),
    ("location_id", "locationId"),
    ("openings", "openings", 320),
]

# /job.search has no `expand`, so the location object never appears there.
_JOB_SEARCH_COLS: Sequence[Column] = [
    ("id", "id"),
    ("title", "title"),
    ("status", "status"),
    ("employment", "employmentType"),
    ("location_id", "locationId"),
    ("department_id", "departmentId"),
    ("updated", "updatedAt"),
]

_PROJECT_COLS: Sequence[Column] = [
    ("id", "id"),
    ("title", "title"),
    ("archived", "isArchived"),
    ("confidential", "confidential"),
]

_LIST_FORMATS: dict[str, tuple[str, Sequence[Column]]] = {
    "list_application_history": (
        "Stage history",
        [
            ("id", "id"),
            ("stage_id", "stageId"),
            ("stage", "title"),
            ("entered", "enteredStageAt"),
            ("left", "leftStageAt"),
            ("order", "stageNumber"),
        ],
    ),
    "list_archive_reasons": (
        "Archive reasons",
        [("id", "id"), ("reason", "text"), ("type", "reasonType"), ("archived", "isArchived")],
    ),
    "list_locations": (
        "Locations",
        [("id", "id"), ("name", "name"), ("remote", "isRemote"), ("archived", "isArchived")],
    ),
    "list_departments": (
        "Departments",
        [("id", "id"), ("team", "name"), ("archived", "isArchived")],
    ),
    "list_users": (
        "Users",
        [
            ("id", "id"),
            ("first", "firstName"),
            ("last", "lastName"),
            ("email", "email"),
            ("enabled", "isEnabled"),
        ],
    ),
    "list_candidates": ("Candidates", _CANDIDATE_COLS),
    "list_all_candidates": ("All candidates", _CANDIDATE_COLS),
    "search_candidates": ("Candidate search results", _CANDIDATE_COLS),
    "list_jobs": ("Jobs", _JOB_COLS),
    "search_jobs": ("Job search results", _JOB_SEARCH_COLS),
    "list_applications": (
        "Applications",
        [
            ("id", "id"),
            ("candidate_id", "candidate.id"),
            ("candidate", "candidate.name"),
            # Application.candidate is a summary (id, name, primary email /
            # phone) — position, company and school need get_candidate.
            ("email", "candidate.primaryEmailAddress.value"),
            ("job", "job.title"),
            ("stage", "currentInterviewStage.title"),
            ("status", "status"),
            ("archive_reason", "archiveReason.text"),
            ("source", "source.title"),
            ("created", "createdAt"),
            ("job_id", "job.id"),
            ("openings", "openings", 320),
        ],
    ),
    "list_projects": ("Projects", _PROJECT_COLS),
    "search_projects": ("Project search results", _PROJECT_COLS),
    "list_sources": (
        "Sources",
        [
            ("id", "id"),
            ("title", "title"),
            ("type", "sourceType.title"),
            ("archived", "isArchived"),
        ],
    ),
    "list_candidate_tags": (
        "Candidate tags",
        [
            ("id", "id"),
            ("title", "title"),
            ("archived", "isArchived"),
        ],
    ),
    "list_custom_fields": (
        "Custom fields",
        [
            ("id", "id"),
            ("title", "title"),
            ("type", "fieldType"),
            ("object", "objectType"),
            # The allowed values set_custom_field_value needs for select fields.
            ("values", _selectable_values, 160),
            ("archived", "isArchived"),
        ],
    ),
    "list_interviews": (
        "Interviews",
        [
            ("id", "id"),
            ("title", "title"),
            ("debrief", "isDebrief"),
            ("job_id", "jobId"),
            ("archived", "isArchived"),
        ],
    ),
    "list_interview_plans": (
        "Interview plans",
        [
            ("id", "id"),
            ("title", "title"),
            ("archived", "isArchived"),
        ],
    ),
    "list_interview_stages": (
        "Interview stages",
        [
            ("id", "id"),
            ("title", "title"),
            ("type", "type"),
            ("order", "orderInInterviewPlan"),
            ("group_id", "interviewStageGroupId"),
        ],
    ),
    "list_interview_stage_groups": (
        "Interview stage groups",
        [
            ("id", "id"),
            ("title", "title"),
            ("order", "order"),
            ("stage_type", "stageType"),
        ],
    ),
    "list_interview_schedules": (
        "Interview schedules",
        [
            ("id", "id"),
            ("application_id", "applicationId"),
            ("stage_id", "interviewStageId"),
            ("status", "status"),
            ("events", _event_count),
        ],
    ),
    "list_interview_events": (
        "Interview events",
        [
            ("id", "id"),
            ("interview", "interview.title"),
            ("start", "startTime"),
            ("end", "endTime"),
            ("interviewers", _interviewer_count),
            ("interviewer_ids", "interviewerUserIds", 250),
            ("feedback_submitted", "hasSubmittedFeedback"),
            ("meeting", "meetingLink"),
        ],
    ),
    "list_candidate_notes": (
        "Candidate notes",
        [
            ("id", "id"),
            ("created", "createdAt"),
            ("author", "author.email"),
            # The note text is the point of this tool — never cut it to a table cell.
            ("private", "isPrivate"),
            ("note", "content", RECORD_FIELD_CHARS),
        ],
    ),
}


@dataclass(frozen=True)
class RecordFormat:
    """How a single-object response is rendered: title, labeled fields, and
    top-level keys to leave out. Anything else in the record is appended
    under its raw key (see formatting.format_record)."""

    title: Accessor
    fields: Sequence[Column]
    hide: Sequence[str] = ()


_RECORD_FORMATS: dict[str, RecordFormat] = {
    "get_candidate": RecordFormat(
        "name",
        [
            # Profile signals first so they're visible at a glance.
            ("doNotContact", "doNotContact"),
            ("position", "position"),
            ("company", "company"),
            ("school", "school"),
            ("linkedin", _linkedin),
            ("social_links", _social_links),
            ("profile_url", "profileUrl"),
            ("resume_id", "resumeFileHandle.id"),
            ("resume_name", "resumeFileHandle.name"),
            ("email", "primaryEmailAddress.value"),
            ("emails", _emails),
            ("phone", "primaryPhoneNumber.value"),
            ("phones", _phones),
            ("location", _candidate_location),
            ("timezone", "timezone"),
            ("source", "source.title"),
            ("credited_to", "creditedToUser.email"),
            ("tags", _tag_titles),
            ("applications", "applicationIds"),
            ("custom_fields", _custom_fields),
            ("created", "createdAt"),
            ("updated", "updatedAt"),
        ],
        hide=("primaryLocation",),
    ),
    "get_job": RecordFormat(
        "title",
        [
            ("status", "status"),
            ("employment", "employmentType"),
            ("confidential", "confidential"),
            ("location", _job_location),
            ("location_id", "locationId"),
            ("location_details", _location_details),
            ("department_id", "departmentId"),
            ("interview_plan_id", "defaultInterviewPlanId"),
            ("requisition", "customRequisitionId"),
            ("hiring_team", _hiring_team),
            ("custom_fields", _custom_fields),
            ("job_posting_ids", "jobPostingIds"),
            ("opened", "openedAt"),
            ("closed", "closedAt"),
            ("created", "createdAt"),
            ("updated", "updatedAt"),
        ],
    ),
    "get_application": RecordFormat(
        "candidate.name",
        [
            ("candidate_id", "candidate.id"),
            ("email", "candidate.primaryEmailAddress.value"),
            ("phone", "candidate.primaryPhoneNumber.value"),
            ("job", "job.title"),
            ("job_id", "job.id"),
            ("stage", "currentInterviewStage.title"),
            ("stage_id", "currentInterviewStage.id"),
            ("status", "status"),
            ("archive_reason", "archiveReason.text"),
            ("archived_at", "archivedAt"),
            ("source", "source.title"),
            ("credited_to", "creditedToUser.email"),
            ("hiring_team", _hiring_team),
            ("custom_fields", _custom_fields),
            ("created", "createdAt"),
            ("updated", "updatedAt"),
        ],
        hide=("submitterClientIp", "submitterUserAgent"),
    ),
    "get_project": RecordFormat(
        "title",
        [
            ("description", _project_description),
            ("archived", "isArchived"),
            ("confidential", "confidential"),
            ("author_id", "authorId"),
            ("custom_fields", _custom_field_entries),
            ("created", "createdAt"),
        ],
        hide=("descriptionHtml", "description"),
    ),
    "get_custom_field": RecordFormat(
        "title",
        [
            ("type", "fieldType"),
            ("object", "objectType"),
            ("private", "isPrivate"),
            ("archived", "isArchived"),
            ("values", _selectable_values, 64 * 1024),
        ],
    ),
    "get_interview_stage": RecordFormat(
        "title",
        [
            ("type", "type"),
            ("order", "orderInInterviewPlan"),
            ("plan_id", "interviewPlanId"),
            ("group_id", "interviewStageGroupId"),
        ],
    ),
    "get_interview": RecordFormat(
        "title",
        [
            ("debrief", "isDebrief"),
            ("job_id", "jobId"),
            ("archived", "isArchived"),
            ("feedback_form_id", "feedbackFormDefinitionId"),
            ("instructions", "instructionsPlain"),
        ],
    ),
}


def _render(tool_name: str, payload: Any) -> str:
    """Render an Ashby response for LLM consumption (markdown or JSON)."""
    if output_format() == "json":
        return format_json(payload)
    if fmt := _LIST_FORMATS.get(tool_name):
        title, columns = fmt
        return format_list(payload, title, columns)
    if fmt := _RECORD_FORMATS.get(tool_name):
        # Ashby wraps single-object responses as {success, results: {...}}.
        # Unwrap so the configured accessors see the record directly.
        record = (
            payload.get("results")
            if isinstance(payload, dict) and isinstance(payload.get("results"), dict)
            else payload
        )
        return format_record(record, fmt.title, fmt.fields, hide=fmt.hide)
    return format_json(payload)


MAX_OUTPUT_BYTES = 64 * 1024
_LIST_ALL_MAX_PAGES = 50
_LIST_ALL_PAGE_SIZE = 100


def _render_result(name: str, prefix: str, payload: dict) -> str:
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
    if (
        name == "list_all_candidates"
        and "results" in payload
        and payload.get("total")
        and not payload["results"]
    ):
        notices.append("Count only. Rows omitted.")
    return "\n".join([*notices, f"{prefix}: {_render(name, payload)}"])


async def _list_all_candidates(arguments: dict) -> dict:
    """Stop on whole page boundaries so a cursor never skips unseen rows."""
    body = {k: v for k, v in arguments.items() if k != "countOnly"}
    body["limit"] = _LIST_ALL_PAGE_SIZE
    seen = set()
    rows = []
    total = 0
    warnings = False
    response = {}
    for _ in range(_LIST_ALL_MAX_PAGES):
        current = await page("/candidate.list", body)
        warnings = warnings or bool(current.get("warnings"))
        if current.get("moreDataAvailable"):
            cursor = current["nextCursor"]
            if cursor in seen:
                raise ToolError("Repeated cursor. Results are incomplete.")
            seen.add(cursor)
        count = total + len(current["results"])
        combined = rows if arguments.get("countOnly") else rows + current["results"]
        proposal = {
            "success": True,
            "total": count,
            "results": combined,
            "truncated": bool(current.get("moreDataAvailable")),
        }
        if warnings:
            proposal["warnings"] = True
        if proposal["truncated"]:
            proposal.update(moreDataAvailable=True, nextCursor=cursor)
        elif current.get("syncToken"):
            proposal["syncToken"] = current["syncToken"]
        preview = visible("list_all_candidates", proposal)
        if (
            len(_render_result("list_all_candidates", "All candidates", preview).encode())
            > MAX_OUTPUT_BYTES
        ):
            if not response:
                raise ToolError("First page too large. Use list_candidates with a smaller limit.")
            return response
        response = proposal
        total, rows = count, combined
        if not proposal["truncated"]:
            break
        body["cursor"] = cursor
    return response


async def _list_jobs(arguments: dict) -> dict:
    return await page("/job.list", {"status": ["Open"], **arguments})


async def _list_custom_fields(arguments: dict) -> dict:
    body = {k: v for k, v in arguments.items() if k != "objectType"}
    response = await page("/customField.list", body)
    if kind := arguments.get("objectType"):
        response["results"] = [r for r in response["results"] if r.get("objectType") == kind]
        response["filteredBy"] = {"objectType": kind}
    return response


async def _get_custom_field(arguments: dict) -> dict:
    body = {"customFieldId": arguments["customFieldId"]}
    response = check_result(
        await ashby_client._make_request("/customField.info", body, read_only=True), listing=False
    )
    record = response["results"]
    options = record.get("selectableValues") or []
    if options:
        start = int(arguments.get("optionOffset", 0))
        end = min(start + 10, len(options))
        record["selectableValues"] = options[start:end]
        if end < len(options):
            response["nextOptionOffset"] = end
    return response


async def _list_sources(arguments: dict) -> dict:
    return await page("/source.list", {"includeArchived": arguments.get("includeArchived", False)})


async def _roles(arguments: dict) -> dict:
    return await page("/hiringTeamRole.list", {"namesOnly": False})


_SPECIAL = {
    "list_jobs": _list_jobs,
    "get_custom_field": _get_custom_field,
    "list_custom_fields": _list_custom_fields,
    "list_all_candidates": _list_all_candidates,
    "list_sources": _list_sources,
    "list_hiring_team_roles": _roles,
    "get_outreach_context": outreach,
    "get_job_funnel": funnel,
}
_UPLOADS = {
    "upload_candidate_resume": ("/candidate.uploadResume", "resume"),
    "upload_candidate_file": ("/candidate.uploadFile", "file"),
}


async def _execute(name: str, arguments: dict) -> tuple[str, dict]:
    if name in READ_ONLY_TOOLS and (handler := _SPECIAL.get(name)):
        prefix = {
            "list_all_candidates": "All candidates",
            "list_custom_fields": "Custom fields",
            "list_jobs": "Job list",
            "list_sources": "Sources",
            "get_custom_field": "Custom field",
        }.get(name, name.replace("_", " ").capitalize())
        return prefix, await handler(arguments)
    data = None
    if name in LOCAL_FILE_TOOLS:
        try:
            data = await asyncio.to_thread(policy.read_upload, arguments["file_path"])
        except (ValueError, OSError):
            raise ToolError(
                "Invalid staged file. Check ASHBY_UPLOAD_DIR and the 10 MiB limit."
            ) from None
    read_only = name in READ_ONLY_TOOLS
    if not read_only:
        key = approvals.fingerprint(policy.actor().name, name, arguments, data)
        if not await asyncio.to_thread(approvals.consume, key):
            raise ToolError("Independent operator approval required for these exact arguments.")
    if data is not None:
        endpoint, field = _UPLOADS[name]
        filename = os.path.basename(arguments["file_path"])
        response = await ashby_client._make_multipart_request(
            endpoint, {"candidateId": arguments["candidateId"]}, {field: (filename, data)}
        )
        return "Uploaded", check_result(response, listing=False)
    endpoint, prefix = _SIMPLE[name]
    if name == "list_application_feedback":
        fields = arguments.pop(
            "fields", ["id", "applicationId", "submittedAt", "interviewId", "submittedValues"]
        )
        result = await page(endpoint, arguments)
        result["results"] = [
            {field: row[field] for field in fields if field in row} for row in result["results"]
        ]
        return prefix, result
    response = await ashby_client._make_request(endpoint, arguments, read_only=read_only)
    search = name.startswith("search_")
    listing = search or name.startswith("list_")
    # Search endpoints signal that the result cap was reached without offering a cursor.
    if search and response.get("moreDataAvailable") is True and not response.get("nextCursor"):
        response = {**response, "moreDataAvailable": False, "warnings": True, "truncated": True}
    result = check_result(response, listing=listing, cursor=arguments.get("cursor"))
    if search and len(result["results"]) >= arguments.get("limit", 100):
        result["truncated"] = True
    return prefix, result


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
        prefix, raw = await _execute(name, values)
        text = _render_result(name, prefix, visible(name, raw))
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
