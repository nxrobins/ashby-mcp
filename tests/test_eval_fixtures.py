"""Check every rendered field against the synthetic workspace."""

import pytest

from ashby.formatting import get_value
from ashby.handlers import _LIST_FORMATS, _RECORD_FORMATS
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

# Optional Ashby fields the fixture deliberately leaves empty everywhere
# (no eval case needs them). Everything else must be populated in at least
# one record so the formatter's reads are exercised against real shapes.
ALLOWED_EMPTY = {
    "candidates": {"resume_id", "resume_name", "credited_to", "custom_fields"},
    "jobs": {
        "interview_plan_id",
        "requisition",
        "hiring_team",
        "custom_fields",
        "job_posting_ids",
        "opened",
        "closed",
    },
    "applications": {"credited_to", "hiring_team", "custom_fields"},
}


def _populated(value) -> bool:
    if isinstance(value, bool):
        return True
    return value is not None and value != "" and value != [] and value != {}


def _cases():
    for name, (records, columns) in DATASETS.items():
        seen = set()
        for column in columns:
            if column[0] in seen:
                continue
            seen.add(column[0])
            yield pytest.param(name, records, column, id=f"{name}:{column[0]}")


@pytest.mark.parametrize("name,records,column", list(_cases()))
def test_fixture_populates_field(name, records, column):
    label, accessor = column[0], column[1]
    if label in ALLOWED_EMPTY.get(name, set()):
        pytest.skip("optional in Ashby; intentionally empty in the fixture")
    assert any(_populated(get_value(r, accessor, default=None)) for r in records), (
        f"no {name} record populates {label!r}: the eval fake no longer matches "
        "the shape the formatter reads"
    )
