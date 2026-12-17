"""Synthetic recruiting data with a fixed clock shared by every evaluation case."""

from datetime import datetime, timedelta, timezone

TODAY = datetime(2026, 4, 22, tzinfo=timezone.utc)


def _iso(days_ago: int) -> str:
    return (TODAY - timedelta(days=days_ago)).isoformat().replace("+00:00", "Z")


def _source(sid, title, type_id, type_title):
    return {
        "id": sid,
        "title": title,
        "isArchived": False,
        "sourceType": {"id": type_id, "title": type_title, "isArchived": False},
    }


SOURCES = [
    _source("s_linkedin", "LinkedIn", "st_jb", "Job Board"),
    _source("s_referral", "Referral", "st_ref", "Referral"),
    _source("s_inbound", "Inbound", "st_inb", "Inbound"),
    _source("s_agency", "Bridgepoint Talent", "st_agency", "Agency"),
]


def _reason(rid, text, kind="RejectedByCandidate"):
    return {"id": rid, "text": text, "reasonType": kind, "isArchived": False}


ARCHIVE_REASONS = [
    _reason("ar_timing", "Timing (not right now)"),
    _reason("ar_comp", "Compensation misalignment"),
    _reason("ar_location", "Location mismatch", "RejectedByOrg"),
    _reason("ar_performance", "Failed bar (performance)", "RejectedByOrg"),
    _reason("ar_nli", "No longer interested"),
    _reason("ar_offer_declined", "Offer declined"),
    _reason("ar_role_scope", "Role-scope mismatch", "RejectedByOrg"),
]

INTERVIEW_STAGES = [
    {"id": "is_lead", "title": "Lead", "type": "PreInterviewScreen", "orderInInterviewPlan": 0},
    {"id": "is_screen", "title": "Recruiter Screen", "type": "Active", "orderInInterviewPlan": 1},
    {"id": "is_tech", "title": "Technical Screen", "type": "Active", "orderInInterviewPlan": 2},
    {
        "id": "is_onsite",
        "interviewStageGroupId": "group_onsite",
        "title": "Onsite",
        "type": "Active",
        "orderInInterviewPlan": 3,
    },
    {"id": "is_offer", "title": "Offer", "type": "Offer", "orderInInterviewPlan": 4},
    {"id": "is_hired", "title": "Hired", "type": "Hired", "orderInInterviewPlan": 5},
    {"id": "is_archived", "title": "Archived", "type": "Archived", "orderInInterviewPlan": 99},
]


LOCATIONS = {
    "loc_sf": {"id": "loc_sf", "name": "San Francisco", "isArchived": False, "isRemote": False},
    "loc_nyc": {"id": "loc_nyc", "name": "New York", "isArchived": False, "isRemote": False},
    "loc_remote": {"id": "loc_remote", "name": "Remote", "isArchived": False, "isRemote": True},
}

DEPARTMENTS = {
    "d_eng": "Engineering",
    "d_sales": "Sales",
    "d_design": "Design",
    "d_product": "Product",
}


def _member(uid, first, last, email, role):
    return dict(userId=uid, firstName=first, lastName=last, email=email, role=role)


def _credit(member):
    return dict(
        id=member["userId"],
        firstName=member["firstName"],
        lastName=member["lastName"],
        email=member["email"],
        globalRole="Limited Access",
        isEnabled=True,
        updatedAt=_iso(30),
    )


def _field(key, title, value):
    return dict(id=key, title=title, value=value, isPrivate=False)


MANAGER = _member("u_hm", "Hana", "Morales", "hm@example.com", "Hiring Manager")
RECRUITER = _member("u_rec", "Reese", "Carter", "rec@example.com", "Recruiter")


def _job(jid, title, status, department, location, created, updated, **details):
    return {
        "id": jid,
        "title": title,
        "status": status,
        "departmentId": department,
        "locationId": location,
        "employmentType": "FullTime",
        "confidential": False,
        "createdAt": _iso(created),
        "updatedAt": _iso(updated),
        **details,
    }


JOBS = [
    _job("j_eng_senior", "Senior Software Engineer", "Open", "d_eng", "loc_sf", 180, 10),
    _job("j_eng_staff", "Staff Software Engineer", "Open", "d_eng", "loc_remote", 90, 5),
    _job("j_sales_ae_closed", "Account Executive", "Closed", "d_sales", "loc_nyc", 540, 320),
    _job("j_sales_ae_open", "Senior Account Executive", "Open", "d_sales", "loc_nyc", 60, 3),
    _job(
        "j_design_lead",
        "Design Lead",
        "Closed",
        "d_design",
        "loc_sf",
        420,
        220,
        defaultInterviewPlanId="ip_default",
        customRequisitionId="DES-042",
        hiringTeam=[MANAGER],
        customFields=[_field("cf_region", "Region", "West")],
        jobPostingIds=["post_sf", "post_remote"],
        openedAt="2025-03-01T00:00:00Z",
        closedAt="2025-09-01T00:00:00Z",
    ),
    _job("j_product_hod", "Head of Product", "Closed", "d_product", "loc_sf", 360, 150),
]


def _cand(
    cid: str,
    name: str,
    email: str,
    source_id: str,
    created_days_ago: int,
    location: str = "San Francisco, US",
    tags: list[str] | None = None,
    position: str | None = None,
    company: str | None = None,
    school: str | None = None,
    **details,
) -> dict:
    """A Candidate in the shape /candidate.list and /candidate.info return.

    LinkedIn lives in `socialLinks`, location in `location`, tags
    are objects, and `applicationIds` is filled in once APPLICATIONS exist.
    """
    source = next(s for s in SOURCES if s["id"] == source_id)
    city, _, country = (part.strip() for part in location.partition(","))
    primary_email = {"value": email, "type": "Personal", "isPrimary": True}
    primary_phone = {"value": "+1-555-0100", "type": "Mobile", "isPrimary": True}
    return {
        "id": cid,
        "doNotContact": cid == "c_sales_04",
        "name": name,
        "primaryEmailAddress": primary_email,
        "emailAddresses": [primary_email],
        "primaryPhoneNumber": primary_phone,
        "phoneNumbers": [primary_phone],
        "socialLinks": [{"type": "LinkedIn", "url": f"https://linkedin.com/in/{cid}"}],
        "tags": [
            {"id": "tag_" + t.lower().replace(" ", "_"), "title": t, "isArchived": False}
            for t in tags or []
        ],
        "position": position,
        "company": company,
        "school": school,
        "applicationIds": [],
        "fileHandles": [],
        "customFields": [],
        "profileUrl": f"https://app.ashbyhq.com/candidates/{cid}",
        "source": {"id": source["id"], "title": source["title"], "isArchived": False},
        "timezone": "America/Los_Angeles",
        "location": {
            "id": f"pl_{cid}",
            "locationSummary": location,
            "locationComponents": [
                {"type": "City", "name": city},
                {"type": "Country", "name": country or city},
            ],
        },
        "createdAt": _iso(created_days_ago),
        "updatedAt": _iso(max(0, created_days_ago - 5)),
        **details,
    }


CANDIDATES = [
    # Sales — silver medalists from closed AE role (archived timing/comp, not performance)
    _cand(
        "c_sales_01",
        "Priya Raman",
        "priya@example.com",
        "s_linkedin",
        400,
        position="Enterprise Account Executive",
        company="Segment",
        school="UC Berkeley",
        tags=["Silver medalist"],
        resumeFileHandle={"id": "file_01", "name": "Priya-Raman.pdf", "handle": "resume_token_01"},
        creditedToUser=_credit(RECRUITER),
        customFields=[_field("cf_language", "Language", "English")],
    ),
    _cand(
        "c_sales_02",
        "Marcus Webb",
        "marcus@example.com",
        "s_referral",
        380,
        position="Senior Account Executive",
        company="Datadog",
    ),
    _cand("c_sales_03", "Sonia Garcia", "sonia@example.com", "s_linkedin", 360),
    _cand("c_sales_04", "Devon Blake", "devon@example.com", "s_agency", 340),  # archived perf
    _cand("c_sales_05", "Tomás Oliveira", "tomas@example.com", "s_inbound", 320),  # hired
    _cand("c_sales_06", "Kira Nakamura", "kira@example.com", "s_linkedin", 50),  # active AE2
    # Engineering — mix of active and historical
    _cand("c_eng_01", "Ada Khoury", "ada@example.com", "s_referral", 160),  # active staff
    _cand("c_eng_02", "Jon Park", "jon@example.com", "s_linkedin", 140),
    _cand("c_eng_03", "Ravi Sethi", "ravi@example.com", "s_inbound", 100),  # active senior
    _cand("c_eng_04", "Lena Brodsky", "lena@example.com", "s_linkedin", 80),
    _cand(
        "c_eng_05",
        "Fiona Zhao",
        "fiona@example.com",
        "s_referral",
        550,
        position="Staff Engineer",
        company="Stripe",
        school="MIT",
        tags=["Silver medalist", "Systems"],
    ),  # historical
    # Design Lead search (closed)
    _cand("c_design_01", "Ian Ruiz", "ian@example.com", "s_agency", 380),
    _cand("c_design_02", "Nadia Okafor", "nadia@example.com", "s_linkedin", 360),  # hired
    _cand(
        "c_design_03",
        "Ben Carver",
        "ben@example.com",
        "s_inbound",
        340,
        position="Design Lead",
        company="Notion",
    ),
    # Head of Product search (closed)
    _cand("c_prod_01", "Harper Velez", "harper@example.com", "s_referral", 320),  # hired
    _cand(
        "c_prod_02",
        "Gavin Ishii",
        "gavin@example.com",
        "s_linkedin",
        300,
        position="VP Product",
        company="Figma",
    ),
    _cand("c_prod_03", "Ruth Alvarez", "ruth@example.com", "s_referral", 280),
]


def _app(
    aid: str,
    candidate_id: str,
    job_id: str,
    created_days_ago: int,
    stage_id: str = "is_archived",
    *,
    reason: str | None = None,
    source_id: str | None = None,
    **details,
) -> dict:
    """An Application in the shape /application.list and /application.info return.

    `candidate` is the summary Ashby embeds (id, name, primary email and
    phone — not the full profile) and `archiveReason` uses `text`.
    """
    cand = next(c for c in CANDIDATES if c["id"] == candidate_id)
    job = next(j for j in JOBS if j["id"] == job_id)
    stage = next(s for s in INTERVIEW_STAGES if s["id"] == stage_id)
    source = cand["source"]
    if source_id:
        source = next(s for s in SOURCES if s["id"] == source_id)
    app = {
        "id": aid,
        "candidate": {
            k: cand[k] for k in ("id", "name", "primaryEmailAddress", "primaryPhoneNumber")
        },
        "job": {k: job[k] for k in ("id", "title", "locationId", "departmentId")},
        "currentInterviewStage": {
            **{k: stage[k] for k in ("id", "title", "type", "orderInInterviewPlan")},
            "interviewPlanId": "ip_default",
        },
        "status": stage["type"],
        "source": {k: source[k] for k in ("id", "title", "isArchived")},
        "customFields": [],
        "hiringTeam": [],
        "archiveReason": None,
        "archivedAt": None,
        "createdAt": _iso(created_days_ago),
        "updatedAt": _iso(max(0, created_days_ago - 15)),
        **details,
    }
    if reason:
        app["archiveReason"] = next(r.copy() for r in ARCHIVE_REASONS if r["id"] == reason)
        app["archivedAt"] = _iso(max(0, created_days_ago - 30))
    cand["applicationIds"].append(aid)
    return app


APPLICATIONS = [
    _app(
        "a_01",
        "c_sales_01",
        "j_sales_ae_closed",
        390,
        reason="ar_comp",
        creditedToUser=_credit(MANAGER),
        hiringTeam=[RECRUITER],
        customFields=[_field("cf_channel", "Channel", "Direct")],
    ),
    _app("a_02", "c_sales_02", "j_sales_ae_closed", 370, reason="ar_timing"),
    _app("a_03", "c_sales_03", "j_sales_ae_closed", 350, reason="ar_nli"),
    _app("a_04", "c_sales_04", "j_sales_ae_closed", 330, reason="ar_performance"),
    _app("a_05", "c_sales_05", "j_sales_ae_closed", 310, "is_hired"),
    _app("a_06", "c_sales_06", "j_sales_ae_open", 40, "is_onsite"),
    _app("a_07", "c_sales_01", "j_sales_ae_open", 20, "is_screen", source_id="s_referral"),
    _app("a_08", "c_eng_03", "j_eng_senior", 90, "is_onsite"),
    _app("a_09", "c_eng_04", "j_eng_senior", 70, "is_tech"),
    _app("a_10", "c_eng_01", "j_eng_staff", 150, "is_onsite"),
    _app("a_11", "c_eng_02", "j_eng_staff", 130, "is_screen"),
    _app("a_12", "c_eng_05", "j_eng_senior", 540, reason="ar_timing"),
    _app("a_13", "c_design_01", "j_design_lead", 380, reason="ar_role_scope"),
    _app("a_14", "c_design_02", "j_design_lead", 360, "is_hired"),
    _app("a_15", "c_design_03", "j_design_lead", 340, reason="ar_offer_declined"),
    _app("a_16", "c_prod_01", "j_product_hod", 320, "is_hired"),
    _app("a_17", "c_prod_02", "j_product_hod", 300, reason="ar_comp"),
    _app("a_18", "c_prod_03", "j_product_hod", 280, reason="ar_timing"),
]

_AUTHORS = {m["email"]: (m["firstName"], m["lastName"]) for m in (MANAGER, RECRUITER)}


def _note(nid: str, note: str, days_ago: int, author_email: str = "hm@example.com") -> dict:
    """A note in the shape /candidate.listNotes returns: `content` + `author`."""
    first, last = _AUTHORS.get(author_email, ("Ashby", "User"))
    return {
        "id": nid,
        "isPrivate": False,
        "content": note,
        "createdAt": _iso(days_ago),
        "author": {
            "id": "u_" + author_email.split("@")[0],
            "firstName": first,
            "lastName": last,
            "email": author_email,
        },
    }


CANDIDATE_NOTES = {
    "c_sales_01": [
        _note(
            "n_01a",
            "Strong discovery skills; closed $2M pipeline at Segment. "
            "Declined because we couldn't match their variable comp target — "
            "willing to revisit if base moves up or equity grows.",
            385,
        ),
        _note(
            "n_01b",
            "Hiring manager on-hire retro: 'Would've been a top pick if comp had aligned — "
            "recommend re-engaging if new role lands in $220-260 OTE band.'",
            300,
        ),
    ],
    "c_sales_02": [
        _note(
            "n_02a",
            "Clean run through onsite. Timing was the blocker — their spouse was "
            "mid-relocation and they needed to pause all searches for 4-6 months. "
            "Exceptional at enterprise motion, not transactional.",
            365,
        ),
    ],
    "c_sales_03": [
        _note(
            "n_03a",
            "Candidate withdrew at offer stage — took counteroffer from current employer. "
            "Was our #2 pick. Worth watching; counteroffers rarely hold past 18 months.",
            345,
        ),
    ],
    "c_eng_05": [
        _note(
            "n_12a",
            "Brilliant systems designer; we lost them to timing in 2024. "
            "Kept in touch — they're open to conversations again per LinkedIn in March.",
            30,
            "rec@example.com",
        ),
    ],
    "c_prod_02": [
        _note(
            "n_17a",
            "Deeply impressive product vision; would've been the hire but they needed "
            "HoP comp that was out of band for the role level.",
            295,
        ),
    ],
    "c_design_03": [
        _note(
            "n_15a",
            "Declined offer — family reasons (parent's illness). Strong Notion + Figma "
            "background. Would likely be re-open in 6-9 months.",
            335,
        ),
    ],
}


def workspace() -> dict:
    """Return the workspace as a single dict (for inspection / snapshotting)."""
    return {
        "today": TODAY.isoformat(),
        "sources": SOURCES,
        "locations": LOCATIONS,
        "departments": DEPARTMENTS,
        "archive_reasons": ARCHIVE_REASONS,
        "interview_stages": INTERVIEW_STAGES,
        "jobs": JOBS,
        "candidates": CANDIDATES,
        "applications": APPLICATIONS,
        "candidate_notes": CANDIDATE_NOTES,
        "histories": HISTORIES,
    }


# Stage histories are independent of an application's current (often archived) stage.
def _history(app: dict) -> list[dict]:
    path = {
        "a_01": ["is_onsite", "is_offer"],
        "a_02": ["is_onsite"],
        "a_03": ["is_onsite", "is_offer"],
        "a_04": ["is_onsite"],
    }.get(app["id"], [])
    stages = [*path, app["currentInterviewStage"]["id"]]
    created = datetime.fromisoformat(app["createdAt"].replace("Z", "+00:00"))
    archived = app.get("archivedAt")
    times = [(created + timedelta(days=i * 5)).isoformat() for i in range(len(stages))]
    if archived:
        times[-1] = archived
    labels = {stage["id"]: stage["title"] for stage in INTERVIEW_STAGES}
    return [
        {
            "id": f"{app['id']}-{i}",
            "stageNumber": i,
            "stageId": stage,
            "title": labels[stage],
            "enteredStageAt": times[i],
            "leftStageAt": times[i + 1] if i + 1 < len(times) else None,
            "allowedActions": [],
        }
        for i, stage in enumerate(stages)
    ]


HISTORIES = {app["id"]: _history(app) for app in APPLICATIONS}
CANDIDATE_NOTES["c_sales_01"].append(
    {**_note("private", "INTERNAL-ONLY", 3, "hm@example.com"), "isPrivate": True}
)
