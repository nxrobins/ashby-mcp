"""Use synthetic credentials unless a test opts into a live sandbox explicitly."""

import json
import os

import pytest

# Preserve an exported key only for tests explicitly run with --live.
_live_key = os.getenv("ASHBY_TEST_API_KEY", "").strip()
os.environ["ASHBY_API_KEY"] = "test-key-not-real"
os.environ["PYTHON_DOTENV_DISABLED"] = "1"
# Routing tests assert on structured JSON output. Formatter tests opt into
# markdown mode via `monkeypatch.setenv("ASHBY_OUTPUT", "markdown")`.
os.environ["ASHBY_OUTPUT"] = "json"

from ashby.client import ashby_client as _module_client  # noqa: E402
from ashby.handlers import ToolError, dispatch  # noqa: E402

_POLICY_ENV = """
    MCP_TRANSPORT ASHBY_READ_ONLY ASHBY_UPLOAD_DIR MCP_BEARER_TOKEN MCP_ALLOW_INSECURE
    MCP_USERS MCP_ALLOWED_ORIGINS MCP_ALLOWED_HOSTS RENDER_EXTERNAL_HOSTNAME ASHBY_APPROVAL_DB
""".split()
BASE = "https://api.ashbyhq.com"


@pytest.fixture
def respond(httpx_mock):
    """Queue POST responses. Wire tests supply independent expected endpoint paths."""

    def queue(results, *, path=None, **metadata):
        body = {"success": True, "results": results, **metadata}
        httpx_mock.add_response(method="POST", url=BASE + path if path else None, json=body)

    return queue


@pytest.fixture
def api_error(httpx_mock):
    def queue(path, code, status=200, **extra):
        body = {"success": False, "errors": [code], **extra}
        httpx_mock.add_response(method="POST", url=BASE + path, status_code=status, json=body)

    return queue


@pytest.fixture
def markdown(monkeypatch, respond):
    monkeypatch.setenv("ASHBY_OUTPUT", "markdown")

    async def render(tool, results, args=None, **metadata):
        respond(results, **metadata)
        (content,) = await dispatch(tool, args or {})
        return content.text

    return render


def pytest_addoption(parser):
    parser.addoption(
        "--live", action="store_true", help="Allow tests against Ashby with a dedicated test key"
    )


@pytest.fixture(autouse=True)
async def _default_policy(monkeypatch, request):
    if request.node.get_closest_marker("live"):
        if (
            not request.config.getoption("--live")
            or not _live_key
            or _live_key == "test-key-not-real"
        ):
            pytest.skip("requires --live and an exported ASHBY_TEST_API_KEY")
        monkeypatch.setenv("ASHBY_API_KEY", _live_key)
    _module_client.api_key = None
    for name in _POLICY_ENV:
        monkeypatch.delenv(name, raising=False)
    try:
        yield
    finally:
        await _module_client.aclose()
        _module_client.api_key = None


@pytest.fixture
def call_tool():
    """Parse JSON success envelopes and keep sanitized tool errors as text."""

    async def _call(name: str, arguments: dict | None = None) -> dict | str:
        try:
            result = await dispatch(name, arguments or {})
        except ToolError as exc:
            return str(exc)
        return json.loads(result[0].text)

    return _call


@pytest.fixture
def write_access(tmp_path, monkeypatch):
    """Isolate routing tests from approval checks, tested separately with real receipts."""
    monkeypatch.setenv("ASHBY_APPROVAL_DB", str(tmp_path / "approvals.sqlite"))
    monkeypatch.setattr("ashby.approvals.consume", lambda key: True)


@pytest.fixture
def ashby_client():
    """The module-level AshbyClient — re-used so tests can inspect it."""
    return _module_client
