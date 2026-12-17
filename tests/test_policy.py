import pytest

from ashby import policy, tools


def test_every_tool_is_classified_and_nothing_is_stale():
    assert set(tools._HINTS) == tools.ALL_TOOL_NAMES
    assert tools.LOCAL_FILE_TOOLS <= tools.WRITE_TOOLS
    assert tools.READ_ONLY_TOOLS | tools.WRITE_TOOLS == tools.ALL_TOOL_NAMES


def test_read_only_classification_matches_tool_naming():
    for name in tools.ALL_TOOL_NAMES:
        expected = name.startswith(("list_", "get_", "search_"))
        assert (name in tools.READ_ONLY_TOOLS) is expected, name


def test_annotations_are_published_on_every_tool(upload_dir, write_access):
    advertised = tools.all_tools()
    assert {t.name for t in advertised} == tools.ALL_TOOL_NAMES
    for tool in advertised:
        hints = tool.model_dump(by_alias=True, exclude_none=True)["annotations"]
        assert {"readOnlyHint", "destructiveHint", "idempotentHint"} <= set(hints), tool.name
        assert hints["readOnlyHint"] is (tool.name in tools.READ_ONLY_TOOLS), tool.name
        if hints["readOnlyHint"]:
            assert hints["destructiveHint"] is False, tool.name


DESTRUCTIVE = (
    "anonymize_candidate set_job_status cancel_interview_schedule "
    "change_application_stage transfer_application"
).split()


@pytest.mark.parametrize("name", DESTRUCTIVE)
def test_irreversible_tools_are_flagged_destructive(name):
    assert tools._HINTS[name].read_only is False
    assert tools._HINTS[name].destructive is True


def test_default_policy_requires_approval_store():
    assert {t.name for t in tools.all_tools()} == tools.READ_ONLY_TOOLS
    assert all(tools.tool_blocked_reason(name) for name in tools.WRITE_TOOLS)


@pytest.fixture
def operator(monkeypatch, write_access):
    monkeypatch.setenv("ASHBY_READ_ONLY", "0")
    monkeypatch.setenv("MCP_TRANSPORT", "http")
    marker = policy.session_actor.set(policy.Actor("operator", "admin"))
    yield
    policy.session_actor.reset(marker)


def test_unknown_tool_is_not_a_policy_matter():
    assert tools.tool_blocked_reason("definitely_not_a_tool") is None


@pytest.mark.parametrize("value", ["1", "true", "TRUE", "yes", "on", "0", "false", "no", "off"])
def test_read_only_flag(monkeypatch, value):
    monkeypatch.setenv("ASHBY_READ_ONLY", value)
    assert policy.read_only_mode() is (value not in {"0", "false", "no", "off"})


def test_read_only_mode_hides_write_tools(monkeypatch):
    monkeypatch.setenv("ASHBY_READ_ONLY", "1")
    exposed = {t.name for t in tools.all_tools()}
    assert exposed == tools.READ_ONLY_TOOLS
    assert not exposed & tools.WRITE_TOOLS


@pytest.mark.parametrize(
    "name,args",
    [
        ("anonymize_candidate", {"candidateId": "c1"}),
        ("set_job_status", {"jobId": "j1", "status": "Archived"}),
        ("cancel_interview_schedule", {"id": "s1"}),
        ("change_application_stage", {"applicationId": "a1", "interviewStageId": "st1"}),
        ("transfer_application", {"applicationId": "a1", "jobId": "j2"}),
        ("create_candidate", {"name": "Ada"}),
        ("upload_candidate_file", {"candidateId": "c1", "file_path": "/etc/passwd"}),
    ],
)
async def test_read_only_mode_rejects_write_tools_in_dispatch(
    monkeypatch, httpx_mock, call_tool, name, args
):
    monkeypatch.setenv("ASHBY_READ_ONLY", "1")
    result = await call_tool(name, args)
    assert isinstance(result, str) and "read-only" in result
    assert httpx_mock.get_requests() == []  # nothing left the process


async def test_read_only_mode_still_serves_reads(monkeypatch, respond, call_tool):
    monkeypatch.setenv("ASHBY_READ_ONLY", "1")
    respond([], path="/job.list")
    assert await call_tool("list_jobs", {}) == {"success": True, "results": []}


def test_http_transport_hides_upload_tools(operator):
    assert {t.name for t in tools.all_tools()} == tools.ALL_TOOL_NAMES - tools.LOCAL_FILE_TOOLS


@pytest.mark.parametrize("name", sorted(tools.LOCAL_FILE_TOOLS))
async def test_http_transport_rejects_uploads_before_touching_the_file(
    httpx_mock, call_tool, tmp_path, name, operator
):
    secret = tmp_path / "environ"
    secret.write_text("ASHBY_API_KEY=hunter2")
    result = await call_tool(name, {"candidateId": "c1", "file_path": str(secret)})
    assert isinstance(result, str) and "ASHBY_UPLOAD_DIR" in result
    assert httpx_mock.get_requests() == []


def test_http_transport_with_upload_dir_exposes_upload_tools(monkeypatch, tmp_path, operator):
    monkeypatch.setenv("ASHBY_UPLOAD_DIR", str(tmp_path))
    assert tools.LOCAL_FILE_TOOLS <= {t.name for t in tools.all_tools()}


def test_read_only_wins_over_upload_dir(monkeypatch, tmp_path, operator):
    monkeypatch.setenv("ASHBY_UPLOAD_DIR", str(tmp_path))
    monkeypatch.setenv("ASHBY_READ_ONLY", "1")
    assert {t.name for t in tools.all_tools()} == tools.READ_ONLY_TOOLS


@pytest.fixture
def upload_dir(tmp_path, monkeypatch):
    root = tmp_path / "uploads"
    root.mkdir()
    (root / "resume.pdf").write_bytes(b"%PDF-1.4 inside")
    (tmp_path / "secret.txt").write_text("outside")
    monkeypatch.setenv("ASHBY_UPLOAD_DIR", str(root))
    return root


def test_resolve_upload_path_accepts_files_inside(upload_dir):
    inside = str((upload_dir / "resume.pdf").resolve())
    for path in (inside, "resume.pdf", "./sub/../resume.pdf"):
        assert policy.resolve_upload_path(path) == inside


ESCAPES = ["{outside}", "../secret.txt", "/etc/passwd", "/proc/self/environ", "{root}-other/x.pdf"]


@pytest.mark.parametrize("path", ESCAPES)
def test_resolve_upload_path_refuses_escapes(upload_dir, tmp_path, path):
    path = path.format(outside=tmp_path / "secret.txt", root=upload_dir)
    with pytest.raises(PermissionError):
        policy.resolve_upload_path(path)


def test_resolve_upload_path_refuses_symlink_escape(upload_dir, tmp_path):
    (upload_dir / "link.txt").symlink_to(tmp_path / "secret.txt")
    for path in (str(upload_dir / "link.txt"), "link.txt"):
        with pytest.raises(PermissionError):
            policy.resolve_upload_path(path)


async def test_confined_upload_goes_through(upload_dir, httpx_mock, call_tool, operator, respond):
    respond({}, path="/candidate.uploadResume")
    await call_tool("upload_candidate_resume", {"candidateId": "c1", "file_path": "resume.pdf"})
    req = httpx_mock.get_request()
    assert b"%PDF-1.4 inside" in req.content
    assert b'filename="resume.pdf"' in req.content


async def test_upload_dir_confines_stdio_too(
    upload_dir, tmp_path, httpx_mock, call_tool, write_access
):
    result = await call_tool(
        "upload_candidate_file", {"candidateId": "c1", "file_path": str(tmp_path / "secret.txt")}
    )
    assert isinstance(result, str) and "ASHBY_UPLOAD_DIR" in result
    assert httpx_mock.get_requests() == []


def test_stdio_requires_upload_dir(tmp_path):
    with pytest.raises(PermissionError):
        policy.resolve_upload_path(str(tmp_path / "anywhere.pdf"))
