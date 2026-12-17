"""Restrict responses before either JSON or Markdown rendering."""

from . import policy
from .reporting import public_notes

# Explicitly allow only reporting fields. Nested objects are separately projected.
_REPORT_FIELDS = frozenset(
    """
    id name title stageId stageNumber enteredStageAt leftStageAt status stageType type
    order orderInInterviewPlan interviewStageGroupId interviewPlanId isArchived isRemote
    reasonType text position company school createdAt updatedAt archivedAt openedAt closedAt
    doNotContact applicationId jobId interviewId interviewStageId interviewScheduleId
    startTime endTime hasSubmittedFeedback isDebrief defaultInterviewPlanId employmentType
    confidential locationId departmentId fieldType objectType isPrivate isRequired
    customRequisitionId descriptionPlain
""".split()
)
_SUMMARIES = {
    "source",
    "sourceType",
    "candidate",
    "job",
    "currentInterviewStage",
    "archiveReason",
    "location",
    "primaryLocation",
    "interview",
}
_METADATA = {
    "success",
    "nextCursor",
    "syncToken",
    "moreDataAvailable",
    "truncated",
    "total",
    "filteredBy",
    "nextOptionOffset",
    "withheldNotes",
    "warnings",
    "results",
}


def _report_row(row: dict) -> dict:
    result = {
        k: v for k, v in row.items() if k in _REPORT_FIELDS and not isinstance(v, (dict, list))
    }
    for key in _SUMMARIES:
        nested = row.get(key)
        if isinstance(nested, dict):
            result[key] = {
                k: v
                for k, v in nested.items()
                if k in {"id", "name", "title", "text", "locationSummary", "isRemote", "type"}
                and not isinstance(v, (dict, list))
            }
    for key, allowed in (
        ("selectableValues", {"label", "value", "isArchived"}),
        ("openings", {"id", "openingState"}),
    ):
        if isinstance(row.get(key), list):
            result[key] = [
                {k: v for k, v in item.items() if k in allowed and not isinstance(v, (dict, list))}
                for item in row[key]
            ]
    return result


def visible(name: str, payload: dict) -> dict:
    response = {k: v for k, v in payload.items() if k in _METADATA}
    if response.get("warnings"):
        # Upstream text can include the request, even on success.
        response["warnings"] = ["Ashby returned warnings. Verify completeness in Ashby."]
    rows = response["results"]
    if name == "list_candidate_notes":
        response["results"] = public_notes(rows)
        response["withheldNotes"] = len(rows) - len(response["results"])
    if policy.actor().role == "reporter" and name != "get_job_funnel":
        response["results"] = (
            [_report_row(r) for r in rows] if isinstance(rows, list) else _report_row(rows)
        )
    return response
