from importlib.metadata import PackageNotFoundError, version

import pytest
from mcp.server import Server
from starlette.testclient import TestClient

from ashby import transport

TOKEN = "correct-horse-battery-staple-for-tests"
LOCAL = ["127.0.0.1", "localhost", "::1"]
PUBLIC = ["0.0.0.0", "::", "10.0.0.5", "ashby-mcp.internal"]


def _client(token):
    app = transport.build_http_app(Server("ashby-test"), token)
    return TestClient(app, base_url="http://localhost")


@pytest.fixture
def client():
    return _client(TOKEN)


@pytest.mark.parametrize("token", [TOKEN, None])
def test_healthz_discloses_only_auth_mode(token):
    response = _client(token).get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"ok": True, "auth_required": bool(token)}


@pytest.mark.parametrize("path", ["/sse", "/messages/?session_id=" + "0" * 32])
def test_both_endpoints_challenge_missing_credentials(client, path):
    r = client.get(path) if path == "/sse" else client.post(path, json={})
    assert r.status_code == 401 and r.json() == {"error": "unauthorized"}
    assert r.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize(
    "headers",
    [
        {"Authorization": "Bearer wrong-token"},
        {"Authorization": f"Bearer {TOKEN[:-1]}"},  # one char short
        {"Authorization": f"Bearer {TOKEN}x"},  # one char long
        {"Authorization": f"Basic {TOKEN}"},  # wrong scheme
        {"Authorization": TOKEN},  # no scheme
        {"X-Api-Key": TOKEN},  # wrong header
    ],
)
def test_sse_with_bad_credentials_is_401(client, headers):
    assert client.get("/sse", headers=headers).status_code == 401


@pytest.mark.parametrize(
    "token,header,status", [(TOKEN, "wrong-token", 401), (TOKEN, TOKEN, 400), (None, None, 400)]
)
def test_messages_without_session_id(token, header, status):
    headers = {"Authorization": f"Bearer {header}"} if header else {}
    response = _client(token).post("/messages/", headers=headers, json={})
    assert response.status_code == status
    if status == 400:
        assert b"session_id" in response.content


@pytest.mark.parametrize(
    "header,ok",
    [
        (f"Bearer {TOKEN}", True),
        (f"bearer {TOKEN}", True),  # scheme is case-insensitive (RFC 7235)
        (f"  Bearer {TOKEN}  ", True),
        (f"Bearer {TOKEN[:-1]}", False),
        (f"Bearer {TOKEN}x", False),
        ("Bearer wrong", False),
        (f"Basic {TOKEN}", False),
        (TOKEN, False),
        ("Bearer ", False),
        ("", False),
        (None, False),
    ],
)
def test_bearer_authorized(header, ok):
    assert transport.bearer_authorized(header, TOKEN) is ok


def test_bearer_authorized_never_accepts_an_empty_expected_token():
    assert transport.bearer_authorized("Bearer ", "") is False
    assert transport.bearer_authorized("Bearer x", "") is False


@pytest.mark.parametrize("host", LOCAL + ["127.0.0.2", "LOCALHOST", "[::1]"] + PUBLIC + [""])
def test_is_loopback_host(host):
    assert transport.is_loopback_host(host) is (host not in PUBLIC and host != "")


@pytest.mark.parametrize("host", LOCAL + PUBLIC)
def test_unconfigured_binds_refuse_to_start(host):
    with pytest.raises(SystemExit, match="MCP_BEARER_TOKEN") as exc:
        transport.resolve_bearer_token(host)
    assert exc.value.code


@pytest.mark.parametrize("value", ["", "   ", "\n"])
def test_blank_token_counts_as_unset(monkeypatch, value):
    monkeypatch.setenv("MCP_BEARER_TOKEN", value)
    with pytest.raises(SystemExit):
        transport.resolve_bearer_token("0.0.0.0")


def test_allow_insecure_is_the_only_escape_hatch(monkeypatch):
    monkeypatch.setenv("MCP_ALLOW_INSECURE", "1")
    assert transport.resolve_bearer_token("127.0.0.1") is None
    with pytest.raises(SystemExit):
        transport.resolve_bearer_token("0.0.0.0")
    monkeypatch.setenv("MCP_ALLOW_INSECURE", "0")
    with pytest.raises(SystemExit):
        transport.resolve_bearer_token("0.0.0.0")


def test_configured_token_is_returned_stripped(monkeypatch):
    monkeypatch.setenv("MCP_BEARER_TOKEN", f"  {TOKEN}\n")
    assert transport.resolve_bearer_token("0.0.0.0") == TOKEN


async def test_run_http_refuses_public_bind_without_token():
    with pytest.raises(SystemExit, match="MCP_BEARER_TOKEN"):
        await transport.run_http(Server("ashby-test"), "0.0.0.0", 8000)


def test_server_version_matches_installed_distribution():
    assert transport.server_version() == version("mcp-ashby-connector")
    assert transport.server_version() != transport._DEV_VERSION


def test_server_version_falls_back_when_not_installed(monkeypatch):
    def _missing(name: str) -> str:
        raise PackageNotFoundError(name)

    monkeypatch.setattr(transport, "version", _missing)
    assert transport.server_version() == "0.0.0+dev"


def test_init_options_advertise_name_and_version():
    opts = transport._init_options(Server("test"))
    assert opts.server_name == "ashby-mcp"
    assert opts.server_version == transport.server_version()
