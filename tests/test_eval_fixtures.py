"""Check every rendered field against the synthetic workspace."""

import pytest

from ashby.formatting import get_value
from ashby.handlers import _LIST_FORMATS, _RECORD_FORMATS, dispatch
from evals import fake_server
from evals import workspace as WS

DATASETS = {
    "candidates": (
        WS.CANDIDATES,
        [*_LIST_FORMATS["list_candidates"][1], *_RECORD_FORMATS["get_candidate"].fields],
    ),
    "jobs": (
        [
            {**j, "location": WS.LOCATIONS[j["locationId"]], "openings": [{"id": "opening"}]}
            for j in WS.JOBS
        ],
        [*_LIST_FORMATS["list_jobs"][1], *_RECORD_FORMATS["get_job"].fields],
    ),
    "applications": (
        [{**a, "openings": [{"id": "opening"}]} for a in WS.APPLICATIONS],
        [*_LIST_FORMATS["list_applications"][1], *_RECORD_FORMATS["get_application"].fields],
    ),
    "notes": (
        [note for notes in WS.CANDIDATE_NOTES.values() for note in notes],
        _LIST_FORMATS["list_candidate_notes"][1],
    ),
    "sources": (WS.SOURCES, _LIST_FORMATS["list_sources"][1]),
    "interview_stages": (WS.INTERVIEW_STAGES, _LIST_FORMATS["list_interview_stages"][1]),
}


# These literal display values catch mappings to a different, valid response property.
CANDIDATE = {
    "resume_id": "file_01",
    "resume_name": "Priya-Raman.pdf",
    "credited_to": "rec@example.com",
    "custom_fields": "Language: English",
}
JOB = {
    "interview_plan_id": "ip_default",
    "requisition": "DES-042",
    "hiring_team": "hm@example.com (Hiring Manager)",
    "custom_fields": "Region: West",
    "job_posting_ids": "post_sf, post_remote",
    "opened": "2025-03-01T00:00:00Z",
    "closed": "2025-09-01T00:00:00Z",
}
APPLICATION = {
    "credited_to": "hm@example.com",
    "hiring_team": "rec@example.com (Recruiter)",
    "custom_fields": "Channel: Direct",
}


@pytest.mark.parametrize(
    "tool,args,expected",
    [
        ("get_candidate", {"id": "c_sales_01"}, CANDIDATE),
        ("get_job", {"id": "j_design_lead"}, JOB),
        ("get_application", {"applicationId": "a_01"}, APPLICATION),
    ],
    ids=["candidate", "job", "application"],
)
async def test_record_values(tool, args, expected, ashby_client, monkeypatch):
    fake_server.install(ashby_client)
    monkeypatch.setenv("ASHBY_OUTPUT", "markdown")
    lines = (await dispatch(tool, args))[0].text.splitlines()
    for label, value in expected.items():
        assert f"- **{label}**: {value}" in lines


def _cases():
    for name, (records, columns) in DATASETS.items():
        seen = set()
        for label, key, *_ in columns:
            if (label, key) not in seen:
                yield pytest.param(records, key, id=f"{name}:{label}")
                seen.add((label, key))


@pytest.mark.parametrize("records,key", list(_cases()))
def test_fixture_populates_field(records, key):
    assert any(get_value(r, key, None) not in (None, "", [], {}) for r in records)
