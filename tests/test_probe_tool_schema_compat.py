"""``scripts/probe_tool_schema_compat.py``: phase A of the schema-compat design.

The script spends money when it runs for real, so everything that can be wrong
without a network is pinned here (design §7, *Probe script, offline*): that it
sends nothing without ``--yes``; that the outcome order decides the overlaps
right; that a request is sent once, with no retry and no repair; and that
nothing it prints carries the full ``base_url`` or a credential. The send path
runs through the real ``anthropic`` SDK over a scripted socket.
"""

from __future__ import annotations

import importlib.util
import logging
import sys
from pathlib import Path
from typing import List

import pytest

from agentao.llm.client import LLMClient

from tests.support.anthropic_wire import Wire, attach, message_end, message_start, stream_of, text_block

_SPEC = importlib.util.spec_from_file_location(
    "probe_tool_schema_compat",
    Path(__file__).resolve().parent.parent / "scripts" / "probe_tool_schema_compat.py",
)
script = importlib.util.module_from_spec(_SPEC)
# Its dataclasses resolve their module through ``sys.modules``.
sys.modules[_SPEC.name] = script
_SPEC.loader.exec_module(script)

A = script.Attempt
OK = A(ok=True)
ACCEPTED, REJECTED, INCONCLUSIVE = script.ACCEPTED, script.REJECTED, script.INCONCLUSIVE

SECRET_URL = "https://user:hunter2@gw.example.test:8443/tenant-acme/v1?customer=42"
ENV = {
    "GW_API_KEY": "sk-test-not-a-real-key",
    "GW_BASE_URL": SECRET_URL,
    "GW_MODEL": "model-x",
    "GW_API_FORMAT": "anthropic-messages",
}


def _http(status: int, text: str) -> "script.Attempt":
    return A(ok=False, status=status, kind="http", text=text)


# ── nothing without --yes ───────────────────────────────────────────────────


def test_nothing_is_sent_without_yes(capsys):
    def no_sender(**_kw):
        pytest.fail("built a sender")

    assert script.main(["--provider", "GW"], env=ENV, make_sender=no_sender) == 0
    out = capsys.readouterr().out
    assert "spends money" in out and "--yes" in out
    assert "https://gw.example.test:8443" in out
    for secret in ("hunter2", "tenant-acme", "customer", "sk-test"):
        assert secret not in out


def test_a_missing_setting_is_named():
    with pytest.raises(SystemExit, match="GW_BASE_URL"):
        script.main(["--provider", "GW"], env={"GW_API_KEY": "k", "GW_MODEL": "m"})


def test_a_model_on_the_command_line_overrides_the_block():
    target = script.resolve_target("gw:model-y", ENV)
    assert (target.provider, target.model, target.api_format) == ("GW", "model-y", "anthropic-messages")


# ── the outcome order ───────────────────────────────────────────────────────

NAMED = "tools.0.input_schema.properties: '$vectorSearch' does not match '^[a-zA-Z0-9_.-]{1,64}$'"


@pytest.mark.parametrize(
    "control, tests, name, outcome",
    [
        pytest.param(OK, [OK], "$vectorSearch", ACCEPTED, id="both-succeed"),
        pytest.param(_http(400, "x"), [OK], "$vectorSearch", INCONCLUSIVE,
                     id="control-fails-test-succeeds"),
        pytest.param(OK, [_http(429, NAMED), _http(429, NAMED)], "$vectorSearch", INCONCLUSIVE,
                     id="two-429s-naming-the-property"),
        pytest.param(OK, [_http(503, NAMED), _http(503, NAMED)], "$vectorSearch", INCONCLUSIVE,
                     id="two-5xx"),
        pytest.param(OK, [A(ok=False, kind="timeout")], "$vectorSearch", INCONCLUSIVE, id="timeout"),
        pytest.param(OK, [_http(400, NAMED), _http(400, NAMED)], "$vectorSearch", REJECTED,
                     id="two-400s-naming-the-property"),
        pytest.param(OK, [_http(422, NAMED), _http(422, NAMED)], "$vectorSearch", REJECTED,
                     id="two-422s"),
        pytest.param(OK, [_http(400, NAMED)], "$vectorSearch", INCONCLUSIVE, id="only-one-failure"),
        pytest.param(OK, [_http(400, NAMED), _http(422, NAMED)], "$vectorSearch", INCONCLUSIVE,
                     id="two-different-statuses"),
        pytest.param(OK, [_http(400, NAMED), OK], "$vectorSearch", INCONCLUSIVE,
                     id="second-attempt-succeeds"),
        pytest.param(OK, [_http(400, "invalid tool schema"), _http(400, "invalid tool schema")],
                     "$vectorSearch", INCONCLUSIVE, id="schema-error-not-naming-the-property"),
        pytest.param(OK, [_http(400, "Your credit balance is too low to access the API.")] * 2,
                     "$vectorSearch", INCONCLUSIVE, id="billing-error"),
        pytest.param(OK, [_http(400, "Incorrect API key provided")] * 2,
                     "$vectorSearch", INCONCLUSIVE, id="credentials-error"),
        pytest.param(OK, [_http(400, "The model `model-x` does not exist")] * 2,
                     "$vectorSearch", INCONCLUSIVE, id="model-missing-as-400"),
        # Schema refusals whose wording overlaps the phrases of rule 1.
        pytest.param(OK, [_http(400, "Invalid tool schema for model 'gpt-x': property "
                                     "'$vectorSearch' is not supported")] * 2,
                     "$vectorSearch", REJECTED, id="schema-error-says-model-not-supported"),
        pytest.param(OK, [_http(400, "insufficient permission to use property name "
                                     "'$vectorSearch'")] * 2,
                     "$vectorSearch", REJECTED, id="schema-error-says-permission"),
        pytest.param(OK, [_http(429, "rate limit: '$vectorSearch'")] * 2,
                     "$vectorSearch", INCONCLUSIVE, id="a-429-naming-the-property"),
        pytest.param(OK, [_http(404, "model: model-x not found")] * 2, "$vectorSearch",
                     INCONCLUSIVE, id="model-unavailable"),
        pytest.param(OK, [_http(400, "properties.StartTime\\u003c is invalid")] * 2, "StartTime<",
                     REJECTED, id="json-escaped-name"),
        pytest.param(OK, [_http(400, "property StartTime&lt; is invalid")] * 2, "StartTime<",
                     REJECTED, id="html-escaped-name"),
        pytest.param(OK, [_http(400, "property \\u67e5\\u8be2 is invalid")] * 2, "查询",
                     REJECTED, id="ascii-escaped-non-ascii-name"),
    ],
)
def test_outcomes_follow_the_documented_order(control, tests, name, outcome):
    assert script.classify(control, tests, name)[0] == outcome


@pytest.mark.parametrize(
    "text, outcome",
    [
        # The empty string is in every text: none of these may count.
        ("tools.0.input_schema.properties: does not match pattern", INCONCLUSIVE),
        ("invalid request", INCONCLUSIVE),
        ("Property names must be non-empty", REJECTED),
        ("tools.0.input_schema.properties.: invalid key", REJECTED),
        ("error at ['tools'][0]['input_schema']['properties'][''] ", REJECTED),
    ],
)
def test_the_empty_group_never_matches_by_substring(text, outcome):
    assert script.classify(OK, [_http(400, text)] * 2, "")[0] == outcome


# ── one group, by the requests it sends ─────────────────────────────────────


class _Scripted:
    def __init__(self, *answers: "script.Attempt") -> None:
        self.answers = list(answers)
        self.sent: List[dict] = []

    def __call__(self, tool: dict) -> "script.Attempt":
        self.sent.append(tool)
        return self.answers.pop(0)


def _group(gid: str):
    return next(g for g in script.GROUPS if g[0] == gid)


def test_an_accepted_group_costs_two_requests_of_the_same_shape():
    send = _Scripted(OK, OK)
    result = script.run_group(send, _group("lt_nested"))
    assert result.outcome == ACCEPTED and len(send.sent) == 2
    control, test = (t["function"]["parameters"] for t in send.sent)
    assert control["properties"]["filter"]["properties"].keys() == {"StartTime"}
    assert test["properties"]["filter"]["properties"].keys() == {"StartTime<"}
    # Same shape: only the name differs.
    assert {**control, "properties": None} == {**test, "properties": None}


def test_a_rejection_is_sent_twice_and_its_error_is_cleaned():
    text = NAMED + f" (endpoint {SECRET_URL})"
    send = _Scripted(OK, _http(400, text), _http(400, text))
    result = script.run_group(send, _group("dollar_top"))
    assert result.outcome == REJECTED and len(send.sent) == 3
    assert result.status == 400
    assert "hunter2" not in result.error and "tenant-acme" not in result.error
    assert "https://gw.example.test:8443" in result.error


@pytest.mark.parametrize("failure", [_http(429, NAMED), _http(500, NAMED), A(ok=False, kind="network")])
def test_a_failure_not_about_the_schema_is_not_retried(failure):
    send = _Scripted(OK, failure)
    assert script.run_group(send, _group("dollar_top")).outcome == INCONCLUSIVE
    assert len(send.sent) == 2


def test_a_schema_refusal_worded_like_rule_1_still_gets_its_second_request():
    text = "Invalid tool schema for model 'gpt-x': property '$vectorSearch' is not supported"
    send = _Scripted(OK, _http(400, text), _http(400, text))
    assert script.run_group(send, _group("dollar_top")).outcome == REJECTED
    assert len(send.sent) == 3


def test_a_billing_error_is_not_retried():
    send = _Scripted(OK, _http(400, "Your credit balance is too low to access the API."))
    assert script.run_group(send, _group("dollar_top")).outcome == INCONCLUSIVE
    assert len(send.sent) == 2


def test_a_failed_control_stops_the_group():
    send = _Scripted(_http(401, "invalid x-api-key"))
    assert script.run_group(send, _group("empty")).outcome == INCONCLUSIVE
    assert len(send.sent) == 1


# ── what may be printed ─────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "url, shown",
    [
        (SECRET_URL, "https://gw.example.test:8443"),
        ("https://api.anthropic.com", "https://api.anthropic.com"),
        ("http://[::1]:9000/v1?k=1", "http://[::1]:9000"),
        ("not a url", "(unparseable URL)"),
    ],
)
def test_the_endpoint_shows_scheme_and_host_only(url, shown):
    assert script.show_endpoint(url) == shown


def test_error_text_is_cut_redacted_and_escaped():
    text = (
        f"gateway {SECRET_URL} said: key sk-ant-api03-{'A' * 40} | bad\nname\x1b[31m "
        + "y" * 400
    )
    cleaned = script.clean_error(text)
    for secret in ("hunter2", "tenant-acme", "customer=42", "A" * 40):
        assert secret not in cleaned
    assert "\n" not in cleaned and "\x1b" not in cleaned
    assert "\\|" in cleaned and " | " not in cleaned.replace("\\|", "")
    assert len(cleaned.replace("\\|", "|")) <= script.ERROR_CHARS + 1


@pytest.mark.parametrize(
    "text",
    [
        # Characters legal in a path or query must not end the URL early,
        # or what follows the cut (a tenant, a token) is printed.
        "see https://gw.example.com/v1/t(enant)/SECRETXYZ for details",
        "see https://gw.example.com/v1/t[0]/SECRETXYZ?a=1,SECRETXYZ",
        "see https://gw.example.com/v1/{SECRETXYZ}|x",
        # A Python-repr error body: the quote ends the URL.
        "{'error': {'message': 'bad key at https://gw.example.com/SECRETXYZ', 'type': 'x'}}",
    ],
)
def test_a_whole_echoed_url_is_cut_to_its_host(text):
    cleaned = script.clean_error(text)
    assert "SECRETXYZ" not in cleaned and "enant" not in cleaned
    assert "https://gw.example.com" in cleaned


# ── the real send path, below the SDK ───────────────────────────────────────


def _client(wire: Wire) -> LLMClient:
    client = LLMClient(
        api_key="test-key", base_url="http://wire.test", model="claude-test",
        api_format="anthropic-messages", max_tokens=16, log_file=None,
        logger=logging.getLogger("test.probe"),
    )
    attach(client, wire)
    return client


def _ok() -> bytes:
    return stream_of(message_start(), text_block(0, "OK"), message_end("end_turn", output_tokens=1))


def test_the_test_name_reaches_the_wire_translated():
    wire = Wire(_ok())
    send = script.sender_for(_client(wire))
    assert send(script.tool_for("$vectorSearch", nested=False)).ok
    (body,) = wire.requests
    assert body["tools"][0]["input_schema"]["properties"] == {"$vectorSearch": {"type": "string"}}
    assert body["max_tokens"] == 16


@pytest.mark.parametrize("status", [400, 429, 500])
def test_each_send_is_one_request_with_no_retry_and_no_repair(status):
    error = {"type": "error", "error": {"type": "invalid_request_error", "message": NAMED}}
    wire = Wire((status, error))
    attempt = script.sender_for(_client(wire))(script.tool_for("$vectorSearch", nested=False))
    assert len(wire.requests) == 1
    assert attempt.ok is False and attempt.status == status
    assert "$vectorSearch" in attempt.text


# ── the whole run, and the table it prints ──────────────────────────────────


def test_a_run_prints_the_design_docs_table(capsys):
    def make_sender(**kw):
        assert kw["base_url"] == SECRET_URL  # used inside, never printed
        rejected_once = {"n": 0}

        def send(tool):
            props = tool["function"]["parameters"]["properties"]
            names = set(props) | set(props.get("filter", {}).get("properties", {}))
            if "$vectorSearch" in names:
                rejected_once["n"] += 1
                return _http(400, NAMED + f" at {SECRET_URL}")
            return OK

        return send

    assert script.main(["--provider", "GW", "--yes"], env=ENV, make_sender=make_sender) == 0
    out = capsys.readouterr().out
    lines = out.splitlines()
    design = (Path(__file__).resolve().parent.parent / "docs/design/mcp-tool-schema-compat.md").read_text(
        encoding="utf-8").splitlines()
    assert lines[0] == next(l for l in design if l.startswith("| Date |"))
    row = lines[2].split(" | ")
    assert row[1:4] == ["https://gw.example.test:8443", "anthropic-messages", "model-x"]
    assert row[4:6] == ["rejected (400)", "rejected (400)"]
    assert "Not accepted:" in out
    for secret in ("hunter2", "tenant-acme", "customer", "sk-test"):
        assert secret not in out
