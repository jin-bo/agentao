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


# ── revision 5: ten groups, rule 3b, locations, the empty group ─────────────

#: Run 1's refusal from api.anthropic.com, as ``api_error_text`` gives it; only
#: the request id differs between two refusals.
ANTHROPIC = (
    "Error code: 400 - {'type': 'error', 'error': {'type': 'invalid_request_error', "
    "'message': \"tools.0.custom.input_schema.properties: Property keys should match "
    "pattern '^[a-zA-Z0-9_.-]{1,64}$'\"}, 'request_id': 'req_%s'}"
)
RUN1_MESSAGE = ("tools.0.custom.input_schema.properties: Property keys should match "
                "pattern '^[a-zA-Z0-9_.-]{1,64}$'")


def _refusal(request_id: str) -> "script.Attempt":
    """Run 1's refusal as the SDK hands it over: the whole text, and the body's message."""
    return A(ok=False, status=400, kind="http", text=ANTHROPIC % request_id,
             detail={"message": RUN1_MESSAGE})


TOP_NAMED = "input_schema.properties.$vectorSearch: invalid key"
NESTED_NAMED = "input_schema.properties.filter.properties.$vectorSearch: invalid key"


def test_every_category_is_probed_at_both_depths_with_matching_shapes():
    assert len(script.GROUPS) == 10
    by_category = {}
    for gid, _h, category, test, control, nested in script.GROUPS:
        by_category.setdefault((category, test), set()).add(nested)
        c, t = (script.tool_for(n, nested=nested)["function"]["parameters"] for n in (control, test))
        if nested:
            c, t = c["properties"]["filter"], t["properties"]["filter"]
        assert list(c["properties"]) == [control] and list(t["properties"]) == [test], gid
    assert all(depths == {False, True} for depths in by_category.values())


@pytest.mark.parametrize("gid", [g[0] for g in script.GROUPS])
def test_anthropics_refusal_backs_the_top_level_groups_only(gid):
    group = _group(gid)
    send = _Scripted(OK, _refusal("a"), _refusal("b"))
    result = script.run_group(send, group)
    if group[5]:  # nested: the path stops at the top-level map
        assert result.outcome == INCONCLUSIVE
    else:
        assert (result.outcome, result.basis) == (REJECTED, "constraint")
        assert script._cell(result) == "rejected (constraint)"
    assert len(send.sent) == 3


@pytest.mark.parametrize(
    "texts, name, nested, outcome",
    [
        # 3a: a structured path to the property must be the tested location.
        pytest.param([TOP_NAMED, NESTED_NAMED], "$vectorSearch", False, INCONCLUSIVE, id="3a-paths-differ"),
        pytest.param([NESTED_NAMED] * 2, "$vectorSearch", False, INCONCLUSIVE, id="3a-wrong-location"),
        pytest.param([NESTED_NAMED] * 2, "$vectorSearch", True, REJECTED, id="3a-nested-location"),
        pytest.param([TOP_NAMED] * 2, "$vectorSearch", True, INCONCLUSIVE, id="3a-top-path-for-nested"),
        pytest.param([NAMED] * 2, "$vectorSearch", True, INCONCLUSIVE, id="3a-map-path-at-another-level"),
        pytest.param([TOP_NAMED + " (req_1)", TOP_NAMED + " (req_2)"], "$vectorSearch", False,
                     REJECTED, id="3a-request-ids-differ"),
        pytest.param(["parameters.properties.StartTime&lt; is invalid"] * 2, "StartTime<", False,
                     REJECTED, id="3a-html-escaped-in-path"),
        # 3b: same map path, same constraint; nothing else compared.
        # Without an error body the whole text is the statement, request id and all.
        pytest.param([ANTHROPIC % "a", ANTHROPIC % "b"], "$vectorSearch", False, INCONCLUSIVE,
                     id="3b-no-body-request-ids-differ"),
        pytest.param(["tools.0.input_schema.properties: Property keys should match pattern '^[a-z]{1,64}$'",
                      "tools.0.input_schema.properties: Property keys should match pattern '^[A-Z]{1,64}$'"],
                     "$x", False, INCONCLUSIVE, id="3b-constraints-differ"),
        pytest.param(["tools[0].function.parameters.properties: property names must match the rule"] * 2,
                     "$x", False, REJECTED, id="3b-phrase-without-pattern"),
        pytest.param(["tools.0.input_schema.properties: invalid tool schema"] * 2, "$x", False,
                     INCONCLUSIVE, id="3b-no-name-constraint"),
        pytest.param(["tools.0.input_schema.properties.filter.properties: Property keys should "
                      "match pattern '^[a-z]+$'"] * 2, "$x", False, INCONCLUSIVE, id="3b-another-level"),
        pytest.param(["tools.0.input_schema.properties.filter.properties: Property keys should "
                      "match pattern '^[a-z]+$'"] * 2, "$x", True, REJECTED, id="3b-nested-level"),
    ],
)
def test_rule_3_needs_the_same_evidence_at_the_tested_place(texts, name, nested, outcome):
    assert script.classify(OK, [_http(400, t) for t in texts], name, nested)[0] == outcome


def test_3b_reads_the_bodys_message_so_request_ids_do_not_matter():
    assert script.classify(OK, [_refusal("a"), _refusal("b")], "$vectorSearch")[0] == REJECTED


@pytest.mark.parametrize(
    "text, nested, outcome",
    [
        # A credentials error is not an empty property name (review, round 3).
        ("Invalid API key: empty value", False, INCONCLUSIVE),
        ("API key must not be empty", False, INCONCLUSIVE),
        ("field must not be empty", False, INCONCLUSIVE),
        ("Property names must be non-empty", False, REJECTED),
        ("empty property key at tools.0.input_schema.properties.filter.properties.: x", True, REJECTED),
        # A full stop after the map is not an empty segment.
        ("Invalid schema at tools.0.input_schema.properties.", False, INCONCLUSIVE),
        ("tools.0.input_schema.properties.: invalid key", True, INCONCLUSIVE),
    ],
)
def test_the_empty_group_reads_only_property_names(text, nested, outcome):
    assert script.classify(OK, [_http(400, text)] * 2, "", nested)[0] == outcome


def test_a_credentials_error_in_the_empty_group_is_not_retried():
    send = _Scripted(OK, _http(400, "Invalid API key: empty value"))
    assert script.run_group(send, _group("empty_top")).outcome == INCONCLUSIVE
    assert len(send.sent) == 2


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
    assert script.run_group(send, _group("empty_top")).outcome == INCONCLUSIVE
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


# ── --show-base-url ─────────────────────────────────────────────────────────


def _target(base_url: str, api_format: str = "anthropic-messages") -> "script.Target":
    return script.Target(provider="GW", api_key="k", base_url=base_url, model="m", api_format=api_format)


@pytest.mark.parametrize(
    "base_url, shown",
    [
        ("https://API.anthropic.com:443/v1/", "https://api.anthropic.com"),
        ("https://gw.example.test/tenant/v1", "https://gw.example.test/tenant"),
        (SECRET_URL, "https://gw.example.test:8443 (no canonical form: cannot back a rule)"),
        ("https://gw.example.test/v1?tenant=A", "https://gw.example.test (no canonical form: cannot back a rule)"),
        ("https://gw.example.test/gateway///v1", "https://gw.example.test (no canonical form: cannot back a rule)"),
    ],
)
def test_show_base_url_prints_the_canonical_form_or_marks_the_row(base_url, shown):
    assert script.endpoint_label(_target(base_url), show_base_url=True) == shown
    assert script.endpoint_label(_target(base_url), show_base_url=False) == script.show_endpoint(base_url)


def test_without_the_flag_the_path_is_never_printed(capsys):
    env = {**ENV, "GW_BASE_URL": "https://gw.example.test/tenant-acme/v1"}
    script.main(["--provider", "GW"], env=env)
    assert "tenant-acme" not in capsys.readouterr().out
    script.main(["--provider", "GW", "--show-base-url"], env=env)
    assert "https://gw.example.test/tenant-acme" in capsys.readouterr().out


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
    assert len(row) == 14
    # The text names the property but points at the top-level map, so it is
    # evidence for the top-level group only (3a's location rule).
    assert row[4:6] == ["rejected (400)", "inconclusive"]
    assert "Not accepted:" in out
    for secret in ("hunter2", "tenant-acme", "customer", "sk-test"):
        assert secret not in out


def test_anthropics_real_refusal_through_the_sdk_is_a_constraint_rejection():
    def refusal(request_id: str):
        return (400, {
            "type": "error", "request_id": request_id,
            "error": {"type": "invalid_request_error", "message":
                      "tools.0.custom.input_schema.properties: Property keys should match "
                      "pattern '^[a-zA-Z0-9_.-]{1,64}$'"},
        })

    wire = Wire(_ok(), refusal("req_1"), refusal("req_2"))
    result = script.run_group(script.sender_for(_client(wire)), _group("dollar_top"))
    assert (result.outcome, result.basis, result.status) == (REJECTED, "constraint", 400)
    assert len(wire.requests) == 3


# ── review of the revision 5 script: each case through the real SDK ────────


def _through_sdk(gid: str, *messages: str) -> "script.GroupResult":
    refusals = [(400, {"type": "error", "request_id": f"req_{i}",
                       "error": {"type": "invalid_request_error", "message": text}})
                for i, text in enumerate(messages)]
    wire = Wire(_ok(), *refusals)
    return script.run_group(script.sender_for(_client(wire)), _group(gid))


ANTHROPIC_MESSAGE = ("tools.0.custom.input_schema.properties: Property keys should match "
                     "pattern '^[a-zA-Z0-9_.-]{1,64}$'")


@pytest.mark.parametrize(
    "gid, messages, cell",
    [
        pytest.param("dollar_top", [ANTHROPIC_MESSAGE] * 2, "rejected (constraint)", id="run-1-top"),
        pytest.param("dollar_nested", [ANTHROPIC_MESSAGE] * 2, "inconclusive", id="run-1-nested"),
        # P2-1: repr's quote after a full stop is not an empty segment.
        pytest.param("empty_top", ["Invalid schema at tools.0.input_schema.properties."] * 2,
                     "inconclusive", id="full-stop-is-not-an-empty-name"),
        pytest.param("empty_top", ["tools.0.input_schema.properties.: must not be empty"] * 2,
                     "rejected (400)", id="a-real-empty-segment"),
        # P2-2: the whole constraint, quoted parts and case included.
        pytest.param("dollar_top", ["input_schema.properties: Property names must match '[a-z]+'",
                                    "input_schema.properties: Property names must match '[A-Z]+'"],
                     "inconclusive", id="unanchored-patterns-differ"),
        pytest.param("dollar_top", ["input_schema.properties: Property names must start with 'a'",
                                    "input_schema.properties: Property names must start with 'b'"],
                     "inconclusive", id="quoted-parts-differ"),
        pytest.param("dollar_top", ["input_schema.properties: Property names must match '[a-z]+'"] * 2,
                     "rejected (constraint)", id="same-unanchored-pattern"),
        # P2-3: punctuation after the name does not bypass the location check.
        pytest.param("dollar_nested",
                     ["Invalid key at tools[0].function.parameters.properties.$vectorSearch; please retry"] * 2,
                     "inconclusive", id="punctuated-name-wrong-place"),
        pytest.param("dollar_top",
                     ["Invalid key at tools[0].function.parameters.properties.$vectorSearch; please retry"] * 2,
                     "rejected (400)", id="punctuated-name-right-place"),
        pytest.param("dollar_nested",
                     ["Invalid key at parameters.properties.$vectorSearchX: retry"] * 2,
                     "inconclusive", id="a-segment-that-only-contains-the-name"),
        # P2-4: a URL with a port is a link, not an error path.
        pytest.param("dollar_top", ["See https://gw.test:8443/input_schema/properties for more details. "
                                    "Property names must match pattern '^[a-z]+$'"] * 2,
                     "inconclusive", id="url-with-a-port"),
    ],
)
def test_review_cases_through_the_sdk(gid, messages, cell):
    assert script._cell(_through_sdk(gid, *messages)) == cell


@pytest.mark.parametrize(
    "text, name, outcome",
    [
        # With no error body to read, the whole text is the evidence.
        ("'message': 'Invalid schema at tools.0.input_schema.properties.'", "", INCONCLUSIVE),
        ("parameters.properties.StartTime&lt; is invalid", "StartTime<", REJECTED),
    ],
)
def test_without_a_body_the_text_is_read_the_same_way(text, name, outcome):
    assert script.classify(OK, [_http(400, text)] * 2, name)[0] == outcome


@pytest.mark.parametrize(
    "body, detail",
    [
        ({"type": "error", "error": {"message": "m"}, "request_id": "r"}, {"message": "m"}),
        ({"message": "m", "param": "tools[0].function.parameters", "code": None},
         {"message": "m", "param": "tools[0].function.parameters"}),
        ({"error": "plain"}, None),
        ("not a dict", None),
        (None, None),
    ],
)
def test_the_detail_is_the_bodys_own_message(body, detail):
    assert script.error_detail(body) == detail


# ── review of the revision 5 script, round 2 ────────────────────────────────


@pytest.mark.parametrize(
    "gid, messages, cell",
    [
        # P2-1: the constraint is read from the original text, whole.
        pytest.param("dollar_top", ["input_schema.properties: Property names must match '^[0]$'",
                                    "input_schema.properties: Property names must match '^.0$'"],
                     "inconclusive", id="brackets-in-the-pattern-are-not-a-path"),
        pytest.param("dollar_top", ["input_schema.properties: Property names must match pattern:\n'^[a-z]+$'",
                                    "input_schema.properties: Property names must match pattern:\n'^[A-Z]+$'"],
                     "inconclusive", id="a-pattern-on-the-next-line-is-compared"),
        pytest.param("dollar_top", ["input_schema.properties: Property names must match pattern:"] * 2,
                     "inconclusive", id="a-constraint-cut-off-after-the-colon"),
        pytest.param("dollar_top", ["input_schema.properties: Property names must match pattern '^[a-z]+"] * 2,
                     "inconclusive", id="an-unclosed-quote"),
        pytest.param("dollar_top", ["input_schema.properties: Property names must match pattern:\n'^[a-z]+$'"] * 2,
                     "rejected (constraint)", id="the-same-two-line-constraint"),
        # P2-3: a name inside an ordinary sentence, or a URL, is not a field name.
        pytest.param("non_ascii_top", ["查询模型失败，请检查配置"] * 2, "inconclusive",
                     id="a-common-word-is-not-the-property"),
        pytest.param("dollar_nested",
                     ["Invalid API key. See https://gw.test:8443/input_schema/properties/$vectorSearch"] * 2,
                     "inconclusive", id="a-name-inside-a-url"),
        pytest.param("non_ascii_top", ["property '查询' is not allowed"] * 2, "rejected (400)",
                     id="a-quoted-property-name"),
        pytest.param("non_ascii_top", ["invalid property name 查询"] * 2, "rejected (400)",
                     id="a-name-after-property"),
    ],
)
def test_round_2_cases_through_the_sdk(gid, messages, cell):
    assert script._cell(_through_sdk(gid, *messages)) == cell


def test_a_name_inside_a_url_does_not_exempt_a_credentials_error_from_rule_1():
    text = "Invalid API key. See https://gw.test:8443/input_schema/properties/$vectorSearch"
    assert script._not_about_the_schema(_http(400, text), "$vectorSearch") is True


P = "tools[0].function.parameters.properties"
C = "Property names must match '^[a-z]+$'"


def _through_openai(gid: str, message: str, param):
    import httpx
    import openai

    error = {"error": {"message": message, "type": "invalid_request_error", "param": param, "code": None}}
    answers = [httpx.Response(200, json={
        "id": "c", "object": "chat.completion", "created": 0, "model": "m",
        "choices": [{"index": 0, "finish_reason": "stop",
                     "message": {"role": "assistant", "content": "OK"}}],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
    })] + [httpx.Response(400, json=error), httpx.Response(400, json=error)]
    sent = []

    def handler(request):
        sent.append(request)
        return answers.pop(0)

    llm = LLMClient(api_key="k", base_url="http://wire.test/v1", model="m",
                    api_format="openai-completions", max_tokens=16, log_file=None,
                    logger=logging.getLogger("test.probe"))
    llm.client = openai.OpenAI(api_key="k", base_url="http://wire.test/v1", max_retries=0,
                               http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    result = script.run_group(script.sender_for(llm), _group(gid))
    assert len(sent) == 3
    return script._cell(result)


@pytest.mark.parametrize(
    "message, param, cell",
    [
        (f"{P}: {C}", None, "rejected (constraint)"),
        (f"{P}: {C}", P, "rejected (constraint)"),  # the same path twice merges
        (C, P, "rejected (constraint)"),  # the path in param, the constraint in message
        # A param at another place invalidates the evidence for 3a and 3b alike.
        (f"{P}: {C}", f"{P}.filter.properties.$vectorSearch", "inconclusive"),
        (f"{P}: {C}", "tools[0].function.parameters.properties.filter.properties", "inconclusive"),
    ],
)
def test_message_and_param_through_the_openai_sdk(message, param, cell):
    assert _through_openai("dollar_top", message, param) == cell


# ── review of the revision 5 script, round 3 ────────────────────────────────


@pytest.mark.parametrize(
    "param, cell",
    [
        (f"{P}.filter.properties.$vectorSearch", "inconclusive"),
        # A relative path is placed from ``properties``, and checked.
        ("properties.filter.properties.$vectorSearch", "inconclusive"),
        ("properties.$vectorSearch", "rejected (400)"),
        # A path whose place is unknown refuses the evidence.
        ("filter.properties.$vectorSearch", "inconclusive"),
        # The probe sends one tool: an explicit index must be 0.
        ("tools[1].function.parameters.properties.$vectorSearch", "inconclusive"),
        ("tools[0].function.parameters.properties.$vectorSearch", "rejected (400)"),
    ],
)
def test_3a_places_every_path_it_is_given(param, cell):
    assert _through_openai("dollar_top", "Invalid key", param) == cell


@pytest.mark.parametrize(
    "message, cell",
    [
        # A pattern alone could constrain anything.
        ("Invalid schema. Model ID must match '^[A-Z]+$'", "inconclusive"),
        ("Invalid schema: '^[a-z]+$'", "inconclusive"),
        ("Property names must match '^[a-z]+$'", "rejected (constraint)"),
    ],
)
def test_3b_needs_a_constraint_on_property_names(message, cell):
    assert _through_openai("dollar_top", message, P) == cell


def test_whitespace_inside_a_pattern_is_compared():
    first = "input_schema.properties: Property names must match '^[a-z] [a-z]$'"
    second = "input_schema.properties: Property names must match '^[a-z]  [a-z]$'"
    assert script._cell(_through_sdk("dollar_top", first, second)) == "inconclusive"
    assert script._cell(_through_sdk("dollar_top", first, first)) == "rejected (constraint)"


# ── --sweep-other-char (design §9 R1) ───────────────────────────────────────


def test_the_sweep_covers_every_printable_ascii_character_outside_the_set():
    allowed = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-")
    expected = [chr(c) for c in range(0x20, 0x7F) if chr(c) not in allowed]
    assert list(script.SWEEP_CHARS) == expected
    # The design lists them: the space and 29 marks.
    assert script.SWEEP_CHARS == " " + "!\"#$%&'()*+,/:;<=>?@[\\]^`{|}~"
    assert len(script.SWEEP_CHARS) == 30


def test_each_character_is_probed_at_both_depths_inside_a_fixed_stem():
    assert len(script.SWEEP_GROUPS) == 60
    assert len({g[0] for g in script.SWEEP_GROUPS}) == 60
    for gid, label, category, test, control, nested in script.SWEEP_GROUPS:
        char = test[len("probe"):-len("name")]
        assert test == f"probe{char}name" and char in script.SWEEP_CHARS
        assert control == "probe_name" and len(control) == len(test)
        assert category == "other_char"
        assert gid == f"char_{ord(char):04x}_{'nested' if nested else 'top'}"
        assert label.startswith(f"U+{ord(char):04X} ")
    assert {(g[1], g[5]) for g in script.SWEEP_GROUPS} == {
        (script.sweep_label(c), nested) for c in script.SWEEP_CHARS for nested in (False, True)
    }


def test_the_sweep_plans_without_sending(capsys):
    def no_sender(**_kw):
        pytest.fail("built a sender")

    assert script.main(["--provider", "GW", "--sweep-other-char"], env=ENV, make_sender=no_sender) == 0
    out = capsys.readouterr().out
    assert "30 characters × 2 depths = 60 paired groups" in out
    assert "120–180 in all if every control succeeds" in out and "180 at most" in out
    assert "--yes" in out


def test_a_failed_control_spends_one_request_per_group():
    """The plan's lower bound holds only when controls succeed: a failed
    control skips its test, so a sweep can cost 60, and never more than 180."""
    sent = []

    def make_sender(**_kw):
        def send(tool):
            sent.append(tool)
            return _http(401, "authentication_error: invalid x-api-key")
        return send

    assert script.main(["--provider", "GW", "--yes", "--sweep-other-char"],
                       env=ENV, make_sender=make_sender) == 0
    assert len(sent) == 60


def _sweep_group(char: str, nested: bool):
    gid = f"char_{ord(char):04x}_{'nested' if nested else 'top'}"
    return next(g for g in script.SWEEP_GROUPS if g[0] == gid)


@pytest.mark.parametrize("char", list(script.SWEEP_CHARS), ids=lambda c: f"U+{ord(c):04X}")
def test_anthropics_refusal_of_any_swept_character_is_a_constraint_rejection(char):
    """Run 2's message, sent back for each character: 3b reads the tested
    map and the pattern, whatever punctuation the name holds."""
    top = _sweep_group(char, nested=False)
    wire = Wire(_ok(), *[(400, {"type": "error", "request_id": f"req_{i}",
                                "error": {"type": "invalid_request_error", "message": ANTHROPIC_MESSAGE}})
                         for i in range(2)])
    result = script.run_group(script.sender_for(_client(wire)), top)
    assert (result.outcome, result.basis) == (REJECTED, "constraint")
    control, test, _repeat = wire.requests
    assert control["tools"][0]["input_schema"]["properties"] == {"probe_name": {"type": "string"}}
    assert test["tools"][0]["input_schema"]["properties"] == {f"probe{char}name": {"type": "string"}}
    # The same message for the nested group points at another map.
    assert script._cell(_through_sdk_group(_sweep_group(char, nested=True), ANTHROPIC_MESSAGE)) == INCONCLUSIVE


def _through_sdk_group(group, *messages: str) -> "script.GroupResult":
    refusals = [(400, {"type": "error", "request_id": f"req_{i}",
                       "error": {"type": "invalid_request_error", "message": text}})
                for i, text in enumerate(messages * 2 if len(messages) == 1 else messages)]
    wire = Wire(_ok(), *refusals)
    return script.run_group(script.sender_for(_client(wire)), group)


@pytest.mark.parametrize("char, message, cell", [
    # The name, quoted, at the tested map: 3a.
    (":", "tools.0.custom.input_schema.properties: property 'probe:name' is not allowed", "rejected (400)"),
    ("'", "tools.0.custom.input_schema.properties: property \"probe'name\" is not allowed", "rejected (400)"),
    # A path that runs through a name with a separator in it cannot be placed:
    # never a rejection on the strength of it.
    ("/", "Invalid key at tools.0.custom.input_schema.properties.probe/name", "inconclusive"),
    # Another name than the one sent.
    ("#", "tools.0.custom.input_schema.properties: property 'probe$name' is not allowed", "inconclusive"),
], ids=["colon-named", "quote-named", "slash-path", "another-name"])
def test_swept_names_are_read_like_any_other(char, message, cell):
    assert script._cell(_through_sdk_group(_sweep_group(char, nested=False), message)) == cell


def _sweep_run(capsys, refuse_nested=()):
    """A whole sweep against a stand-in endpoint that refuses every swept
    name at the top level with run 2's message, and accepts it nested
    unless listed in ``refuse_nested``."""
    def make_sender(**_kw):
        def send(tool):
            props = tool["function"]["parameters"]["properties"]
            nested = "filter" in props
            names = set(props["filter"]["properties"] if nested else props)
            if names == {"probe_name"}:
                return OK
            (name,) = names
            if nested and name[5:-4] not in refuse_nested:
                return OK
            where = "properties.filter.properties" if nested else "properties"
            return _http(400, f"tools.0.custom.input_schema.{where}: Property keys should match "
                              "pattern '^[a-zA-Z0-9_.-]{1,64}$'")
        return send

    assert script.main(["--provider", "GW", "--yes", "--sweep-other-char"],
                       env=ENV, make_sender=make_sender) == 0
    return capsys.readouterr().out


def test_a_sweep_prints_one_row_per_character(capsys):
    out = _sweep_run(capsys)
    lines = out.splitlines()
    assert lines[0] == "| " + " | ".join(script.SWEEP_HEADER) + " |"
    rows = lines[2:32]
    assert len(rows) == 30 and lines[32] == ""
    for char, row in zip(script.SWEEP_CHARS, rows):
        cells = [c.strip() for c in __import__("re").split(r"(?<!\\)\|", row)[1:-1]]
        assert len(cells) == 7, row
        assert cells[4].split()[0] == f"U+{ord(char):04X}"
        assert cells[5:] == ["rejected (constraint)", "accepted"]
    assert "U+007C \\|" in out and "U+0020 (space)" in out
    for secret in ("hunter2", "tenant-acme", "customer", "sk-test"):
        assert secret not in out
