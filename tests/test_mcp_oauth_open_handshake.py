"""``/mcp login`` against servers that guard only some methods (#701).

Google's remote MCP servers answer ``initialize`` and ``tools/list`` without a
token and refuse only ``tools/call``. A login that waits for the handshake's
401 never starts; RFC 9728 metadata at the well-known location is what says
the server is protected. Also here: the issuer spelling those servers use
(``https://as/`` in the metadata, ``https://as`` as the issuer) and the extra
authorization parameters Google needs for a refresh token.

Same harness as ``test_mcp_oauth.py``: the SDK's real transport and provider
over a mocked socket.
"""

from __future__ import annotations

import asyncio
import importlib
import time

import pytest

from agentao.mcp._compat import AuthorizationCodeResult
from agentao.mcp.client import McpClient, McpClientManager, ServerStatus
from agentao.mcp.config import McpOAuthConfigError, resolve_oauth
from agentao.mcp.oauth import (
    OAuthLoginError,
    _parsed_like_an_issuer,
    _protected_resource_metadata_urls,
    _with_authorization_params,
    _without_root_slash,
    login,
)
from agentao.mcp.oauth_store import OAuthRuntime
from tests.support.oauth_server import BASE, MCP_URL, SSE_URL, FakeLoginUI, FakeOAuthOrigin, patched, query_of

CONFIG = {"url": MCP_URL, "timeout": 10}
#: 2.x compares the metadata's issuer with the one discovery used (SEP-2468).
SDK_CHECKS_METADATA_ISSUER = hasattr(
    importlib.import_module("mcp.client.auth.utils"), "validate_metadata_issuer"
)
OPEN = ("initialize", "tools/list")


@pytest.fixture
def origin():
    o = FakeOAuthOrigin()
    o.open_methods = OPEN
    return o


@pytest.fixture
def runtime(tmp_path):
    return OAuthRuntime(tmp_path / "mcp-oauth", token_timeout=5.0)


def _manager(runtime, config=CONFIG):
    return McpClientManager({"svr": config}, oauth_runtime=runtime)


class TestOpenHandshake:
    def test_the_issue_scenario_connect_refused_call_login_call(self, runtime, origin):
        manager = _manager(runtime)
        with patched(origin):
            manager.connect_all()
            client = manager.get_client("svr")
            assert client.status == ServerStatus.CONNECTED  # the handshake is open
            refused = manager.call_tool("svr", "echo", {})
            assert "needs login" in refused and client.status == ServerStatus.NEEDS_AUTH
            ui = FakeLoginUI(origin)
            assert manager.login("svr", ui) == ServerStatus.CONNECTED
            assert manager.call_tool("svr", "echo", {}) == "ok"
            manager.disconnect_all()
        record = runtime.store.load(MCP_URL)
        assert record is not None and record.refresh_token
        assert record.issuer.rstrip("/") == BASE  # 1.x's pydantic adds the slash
        assert record.resource == MCP_URL and len(ui.opened) == 1

    def test_login_before_any_call(self, runtime, origin):
        manager = _manager(runtime)
        ui = FakeLoginUI(origin)
        with patched(origin):
            assert manager.login("svr", ui) == ServerStatus.CONNECTED
            manager.disconnect_all()
        assert runtime.store.load(MCP_URL) is not None
        # The scope comes from the metadata the challenge named; this fake
        # publishes none, so none is asked for — but the resource is.
        assert query_of(ui.opened[0])["resource"] == MCP_URL

    def test_the_login_closes_every_session_it_opened(self, runtime, origin):
        with patched(origin):
            run_login(runtime, origin)
        # The first handshake (answered 2xx, read), the one the provider saw as
        # a 401, and the authenticated retry.
        assert sorted(origin.deleted_sessions) == ["session-1", "session-2", "session-3"]

    def test_no_metadata_still_means_no_authorization(self, runtime, origin):
        origin.publish_prm = False
        ui = FakeLoginUI(origin)
        manager = _manager(runtime)
        with patched(origin):
            with pytest.raises(OAuthLoginError, match="did not ask for authorization"):
                manager.login("svr", ui)
            manager.disconnect_all()
        assert ui.opened == [] and ui.closed == 1 and runtime.store.load(MCP_URL) is None

    def test_metadata_that_is_not_metadata_is_ignored(self, runtime, origin):
        real = origin.handle

        async def handle(request):
            if "/.well-known/oauth-protected-resource" in str(request.url):
                return origin._json(200, {"hello": "world"})
            return await real(request)

        origin.handle = handle
        with patched(origin):
            with pytest.raises(OAuthLoginError, match="did not ask for authorization"):
                run_login(runtime, origin)

    def test_a_server_that_challenges_the_handshake_needs_no_discovery(self, runtime):
        origin = FakeOAuthOrigin()  # every method guarded: the existing path
        seen = []
        real = origin.handle

        async def handle(request):
            seen.append(str(request.url))
            return await real(request)

        origin.handle = handle
        with patched(origin):
            run_login(runtime, origin)
        # Only the SDK's own fetch of the document its 401 named; no discovery.
        prm_gets = [u for u in seen if "/.well-known/oauth-protected-resource" in u]
        assert len(prm_gets) == 1 and len(origin.authorize_requests) == 1
        assert runtime.store.load(MCP_URL) is not None

    def test_an_open_legacy_sse_stream_does_not_hold_the_login(self, runtime):
        # The challenged GET's 2xx is an event stream that never ends; httpx
        # reads the replaced response before the provider's next request.
        origin = FakeOAuthOrigin()
        guarded = origin._unauthorized

        def unauthorized(request):
            if request.method == "GET" and request.headers.get("authorization") is None:
                return None
            return guarded(request)

        origin._unauthorized = unauthorized
        real = origin.handle

        async def handle(request):
            if "/.well-known/oauth-protected-resource" in str(request.url):
                return origin._json(200, {"resource": SSE_URL, "authorization_servers": [BASE]})
            return await real(request)

        origin.handle = handle
        config = {"type": "sse", "url": SSE_URL, "timeout": 10}
        with patched(origin):
            record = asyncio.run(login("svr", config, {}, FakeLoginUI(origin), runtime, timeout=5))
        assert record.access_token

    def test_steady_state_never_discovers(self, runtime, origin):
        seen = []
        real = origin.handle

        async def handle(request):
            seen.append(str(request.url))
            return await real(request)

        origin.handle = handle

        async def scenario():
            client = McpClient("svr", CONFIG, oauth=runtime)
            await client.connect()
            result = await client.call_tool("echo", {})
            await client.disconnect()
            return result

        with patched(origin):
            assert "needs login" in asyncio.run(scenario())
        assert not [u for u in seen if "/.well-known/" in u]


def run_login(runtime, origin, ui=None, config=CONFIG):
    manager = _manager(runtime, config)
    try:
        return manager.login("svr", ui or FakeLoginUI(origin))
    finally:
        manager.disconnect_all()


class TestIssuerSpelling:
    """PRM ``https://as/`` with issuer ``https://as`` — Google's shape (#701).

    On a server that challenges the handshake, so these test the spelling alone.
    """

    @pytest.fixture
    def origin(self):
        return FakeOAuthOrigin()

    def test_a_root_slash_in_the_metadata_is_one_issuer(self, runtime, origin):
        origin.prm_authorization_server = BASE + "/"
        with patched(origin):
            assert run_login(runtime, origin) == ServerStatus.CONNECTED
        assert runtime.store.load(MCP_URL).issuer.rstrip("/") == BASE

    def test_a_root_slash_in_the_issuer_is_one_issuer(self, runtime, origin):
        origin.issuer = BASE + "/"
        with patched(origin):
            assert run_login(runtime, origin) == ServerStatus.CONNECTED

    def test_a_root_slash_on_both_sides_still_works(self, runtime, origin):
        origin.prm_authorization_server = origin.issuer = BASE + "/"
        with patched(origin):
            assert run_login(runtime, origin) == ServerStatus.CONNECTED

    @pytest.mark.skipif(not SDK_CHECKS_METADATA_ISSUER, reason="this SDK compares no issuers")
    def test_a_different_issuer_is_still_refused(self, runtime, origin):
        origin.prm_authorization_server = "https://other.example"
        with patched(origin):
            with pytest.raises(Exception, match="issuer mismatch"):
                run_login(runtime, origin)
        assert runtime.store.load(MCP_URL) is None

    @pytest.mark.skipif(AuthorizationCodeResult is None, reason="this SDK reads no RFC 9207 iss")
    @pytest.mark.parametrize("iss", [BASE, BASE + "/"])
    def test_the_callback_iss_in_either_spelling(self, runtime, origin, iss):
        origin.iss_supported = True
        origin.prm_authorization_server = BASE + "/"
        with patched(origin):
            assert run_login(runtime, origin, FakeLoginUI(origin, iss=iss)) == ServerStatus.CONNECTED

    @pytest.mark.skipif(AuthorizationCodeResult is None, reason="this SDK reads no RFC 9207 iss")
    def test_a_foreign_iss_is_still_refused(self, runtime, origin):
        origin.iss_supported = True
        with patched(origin):
            with pytest.raises(Exception, match="iss"):
                run_login(runtime, origin, FakeLoginUI(origin, iss="https://evil.example"))
        assert runtime.store.load(MCP_URL) is None


class TestAuthorizationParams:
    def test_appended_to_the_authorization_request(self, runtime, origin):
        config = {**CONFIG, "oauth": {"authorization_params": {
            "access_type": "offline", "prompt": "consent",
        }}}
        ui = FakeLoginUI(origin)
        with patched(origin):
            run_login(runtime, origin, ui, config)
        query = query_of(ui.opened[0])
        assert query["access_type"] == "offline" and query["prompt"] == "consent"
        assert query["code_challenge_method"] == "S256"  # the SDK's own, kept

    @pytest.mark.parametrize("value", [
        "offline", ["a"], {"access_type": 1}, {"": "x"}, {"state": "x"}, {"scope": "x"},
    ])
    def test_malformed_or_reserved_values_fail_the_config(self, value):
        with pytest.raises(McpOAuthConfigError, match="authorization_params"):
            resolve_oauth({**CONFIG, "oauth": {"authorization_params": value}})

    def test_a_clash_at_login_is_refused_not_overridden(self):
        url = "https://as/authorize?state=s&prompt=login"
        with pytest.raises(OAuthLoginError, match="prompt"):
            _with_authorization_params(url, {"prompt": "consent"})
        assert _with_authorization_params(url, {}) == url
        assert _with_authorization_params("https://as/a", {"x": "1 2"}) == "https://as/a?x=1+2"


class TestHelpers:
    def test_metadata_urls(self):
        assert _protected_resource_metadata_urls("https://h/mcp") == [
            "https://h/.well-known/oauth-protected-resource/mcp",
            "https://h/.well-known/oauth-protected-resource",
        ]
        assert _protected_resource_metadata_urls("https://h:8443/a/b/") == [
            "https://h:8443/.well-known/oauth-protected-resource/a/b",
            "https://h:8443/.well-known/oauth-protected-resource",
        ]
        assert _protected_resource_metadata_urls("https://h") == [
            "https://h/.well-known/oauth-protected-resource",
        ]

    @pytest.mark.parametrize("value,expected", [
        ("https://accounts.google.com/", "https://accounts.google.com"),
        ("https://accounts.google.com", "https://accounts.google.com"),
        ("https://as/tenant/", "https://as/tenant/"),  # a path is not a root
        ("https://as/?q=1", "https://as/?q=1"),
        ("not a url/", "not a url/"),
        (None, None),
    ])
    def test_without_root_slash(self, value, expected):
        assert _without_root_slash(value) == expected

    def test_iss_parses_like_the_issuer(self):
        from mcp.shared.auth import OAuthMetadata

        for spelled in ("https://as.example", "https://as.example/"):
            issuer = str(OAuthMetadata.model_validate({
                "issuer": _without_root_slash(spelled),
                "authorization_endpoint": "https://as.example/a",
                "token_endpoint": "https://as.example/t",
                "response_types_supported": ["code"],
            }).issuer)
            assert _parsed_like_an_issuer("https://as.example") == issuer
            assert _parsed_like_an_issuer("https://as.example/") == issuer
        assert _parsed_like_an_issuer(None) is None
        assert _parsed_like_an_issuer("::bad::") == "::bad::"


def test_expiry_is_recorded_for_an_open_handshake_login(runtime, origin):
    with patched(origin):
        run_login(runtime, origin)
    record = runtime.store.load(MCP_URL)
    assert record.expires_at and record.expires_at > time.time()
