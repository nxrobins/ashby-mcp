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
_SUMMARY_FIELDS = {"id", "name", "title", "text", "locationSummary", "isRemote", "type"}
_METADATA = frozenset(
    "success nextCursor syncToken moreDataAvailable truncated total filteredBy "
    "nextOptionOffset withheldNotes warnings results".split()
)


def _scalars(row, allowed):
    return {k: v for k, v in row.items() if k in allowed and not isinstance(v, (dict, list))}


def _report_row(row: dict) -> dict:
    result = _scalars(row, _REPORT_FIELDS)
    for key in _SUMMARIES:
        if isinstance(nested := row.get(key), dict):
            result[key] = _scalars(nested, _SUMMARY_FIELDS)
    for key, allowed in (
        ("selectableValues", {"label", "value", "isArchived"}),
        ("openings", {"id", "openingState"}),
    ):
        if isinstance(row.get(key), list):
            result[key] = [_scalars(item, allowed) for item in row[key]]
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
