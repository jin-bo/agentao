"""``agentao/llm/_base_url.py``: the wire's SDK base URL and its canonical form.

Design: ``docs/design/mcp-tool-schema-compat.md`` D3. The canonical form must
never merge two configurations that reach different request targets, and the
adapter and the canonical form must read the wire's trimming from one place.
"""

from __future__ import annotations

import pytest

from agentao.llm._base_url import anthropic_sdk_base_url, canonical_base_url, sdk_base_url
from agentao.llm.client import LLMClient

MESSAGES, COMPLETIONS, RESPONSES = "anthropic-messages", "openai-completions", "openai-responses"


@pytest.mark.parametrize(
    "api_format, base_url, canonical",
    [
        (MESSAGES, "https://api.anthropic.com", "https://api.anthropic.com"),
        (MESSAGES, "https://api.anthropic.com/", "https://api.anthropic.com"),
        (MESSAGES, "https://api.anthropic.com/v1", "https://api.anthropic.com"),
        (MESSAGES, "https://API.anthropic.com:443/v1/", "https://api.anthropic.com"),
        (MESSAGES, "http://gw.test:80/x", "http://gw.test/x"),
        (MESSAGES, "https://gw.test:8443/x", "https://gw.test:8443/x"),
        (MESSAGES, "http://[::1]:9000/v1", "http://[::1]:9000"),
        # Chat Completions keeps its path; /v1 is part of it.
        (COMPLETIONS, "https://api.anthropic.com/v1", "https://api.anthropic.com/v1"),
        (COMPLETIONS, "https://gw.test/gateway/", "https://gw.test/gateway"),
        (COMPLETIONS, "https://gw.test/gateway", "https://gw.test/gateway"),
        (RESPONSES, "https://api.openai.com/v1/", "https://api.openai.com/v1"),
        # The SDKs keep a doubled slash: those targets differ, so no form (review, round 3).
        (COMPLETIONS, "https://gw.test/gateway//", None),
        (MESSAGES, "https://gw.test/gateway/v1", "https://gw.test/gateway"),
        (MESSAGES, "https://gw.test/gateway///v1", None),
        (MESSAGES, "https://gw.test/a//b", None),
        # A query or user info is never dropped to make a match (review, round 2).
        (MESSAGES, "https://gw.test/v1?tenant=A", None),
        (MESSAGES, "https://gw.test/v1?", None),
        (MESSAGES, "https://user:pw@api.anthropic.com", None),
        (MESSAGES, "https://api.anthropic.com/#x", None),
        (MESSAGES, "not a url", None),
        (MESSAGES, "https://gw.test:notaport/x", None),
        (MESSAGES, None, None),
    ],
)
def test_canonical_form(api_format, base_url, canonical):
    assert canonical_base_url(api_format, base_url) == canonical


def test_two_tenants_never_share_a_key():
    a = canonical_base_url(MESSAGES, "https://gw.test/v1?tenant=A")
    b = canonical_base_url(MESSAGES, "https://gw.test/v1?tenant=B")
    assert a is None and b is None


@pytest.mark.parametrize(
    "base_url, sent, dropped",
    [
        ("https://h/v1", "https://h", True),
        ("https://h/v1///", "https://h", True),
        ("https://h/x/", "https://h/x", False),
        ("https://h/v1?tenant=A", "https://h/v1?tenant=A", False),
        (None, None, False),
    ],
)
def test_the_messages_wire_trims_as_before(base_url, sent, dropped):
    assert anthropic_sdk_base_url(base_url) == (sent, dropped)
    assert sdk_base_url(MESSAGES, base_url) == sent
    assert sdk_base_url(COMPLETIONS, base_url) == base_url


@pytest.mark.parametrize("base_url", ["https://gw.test/x/v1", "https://gw.test/x/", "https://gw.test/x"])
def test_the_adapter_builds_its_client_from_the_shared_function(base_url):
    llm = LLMClient(api_key="k", base_url=base_url, model="m",
                    api_format=MESSAGES, log_file=None)
    built = str(llm._adapter.create_client().base_url).rstrip("/")
    assert built == sdk_base_url(MESSAGES, base_url).rstrip("/")
