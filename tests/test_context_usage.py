"""``Agentao.get_context_usage()``: the context usage as data."""

import mcp.types
import pytest

from agentao import Agentao
from agentao.mcp.tool import McpTool

BREAKDOWN = ("system", "messages", "tail", "tools")
HISTORY = [
    {"role": "user", "content": "please look at the parser"},
    {"role": "assistant", "content": "It reads one token at a time."},
]


@pytest.fixture
def make(tmp_path):
    made = []

    def _make(**kw):
        args = dict(
            api_key="k", base_url="https://api.anthropic.com/v1", model="claude-sonnet-5-5",
            api_format="anthropic-messages", working_directory=tmp_path,
        )
        args.update(kw)
        made.append(Agentao(**args))
        return made[-1]

    yield _make
    for agent in made:
        agent.close()


def _mcp(name, properties):
    schema = {"type": "object", "properties": properties}
    return McpTool("demo", mcp.types.Tool(name=name, inputSchema=schema),
                   call_fn=lambda *a, **k: None, trusted=True)


def test_the_keys_are_the_contract(make):
    # ``get_usage_stats`` carries compaction diagnostics too; they stay out.
    usage = make().get_context_usage()
    assert set(usage) == {
        "estimated_tokens", "token_count_source", "max_tokens", "effective_max_tokens",
        "usage_percent", "message_count", "token_breakdown",
    }
    assert set(usage["token_breakdown"]) == {*BREAKDOWN, "total"}


def test_a_fresh_and_a_cleared_session_are_all_zero(make):
    agent = make()
    fresh = agent.get_context_usage()
    agent.messages.extend(HISTORY)
    agent.context_manager.record_api_usage(5000, len(HISTORY) + 1)
    assert agent.get_context_usage()["estimated_tokens"] == 5000
    agent.clear_history()
    for usage in (fresh, agent.get_context_usage()):
        assert usage["message_count"] == usage["estimated_tokens"] == usage["usage_percent"] == 0
        assert usage["token_count_source"] == "local"
        assert set(usage["token_breakdown"].values()) == {0}


def test_the_headline_is_local_until_the_api_counts(make):
    agent = make()
    agent.messages.extend(HISTORY)
    local = agent.get_context_usage()
    parts = local["token_breakdown"]
    assert local["token_count_source"] == "local"
    assert local["estimated_tokens"] == parts["messages"] > 0
    assert parts["system"] > 0 and parts["tools"] > 0
    assert parts["total"] == sum(parts[k] for k in BREAKDOWN)

    agent.context_manager.record_api_usage(5000, len(HISTORY) + 1)
    counted = agent.get_context_usage()
    assert (counted["token_count_source"], counted["estimated_tokens"]) == ("api", 5000)
    assert counted["token_breakdown"] == parts  # still the local estimate


def test_todos_and_an_active_skill_count_in_the_tail(make, tmp_path):
    skill = tmp_path / ".agentao" / "skills" / "demo"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: demo\ndescription: d\n---\nBody.\n", encoding="utf-8")
    agent = make(project_trust="trusted")
    agent.messages.extend(HISTORY)
    before = agent.get_context_usage()["token_breakdown"]
    assert before["tail"] == 0

    agent.todo_tool.execute(todos=[{"content": "read the parser", "status": "pending"}])
    todos = agent.get_context_usage()["token_breakdown"]
    assert todos["tail"] > 0
    assert (todos["system"], todos["messages"]) == (before["system"], before["messages"])

    agent.skill_manager.activate_skill("demo", "try it")
    assert agent.get_context_usage()["token_breakdown"]["tail"] > todos["tail"]


def test_a_tool_the_endpoint_excludes_is_not_counted(make):
    agent = make()
    agent.messages.extend(HISTORY)
    tools = lambda: agent.get_context_usage()["token_breakdown"]["tools"]  # noqa: E731
    base = tools()
    agent.tools.register(_mcp("refused", {"$vectorSearch": {"type": "string"}}), origin="mcp")
    assert tools() == base
    agent.tools.register(_mcp("plain", {"q": {"type": "string"}}), origin="mcp")
    assert tools() > base


def test_the_percentage_is_of_the_window_in_use(make):
    agent = make(max_context_tokens=100_000)
    agent.llm.model_input_limit = 20_000
    agent.messages.extend(HISTORY)
    agent.context_manager.record_api_usage(5000, len(HISTORY) + 1)
    usage = agent.get_context_usage()
    assert (usage["max_tokens"], usage["effective_max_tokens"]) == (100_000, 20_000)
    assert usage["usage_percent"] == 25.0


def test_a_message_appended_meanwhile_is_in_no_count(make, monkeypatch):
    agent = make()
    agent.messages.extend(HISTORY)
    expected = agent.get_context_usage()
    build_tail = agent._build_volatile_tail

    def append_then_build():
        agent.messages.append({"role": "user", "content": "a late message " * 50})
        return build_tail()

    monkeypatch.setattr(agent, "_build_volatile_tail", append_then_build)
    assert agent.get_context_usage() == expected
    assert len(agent.messages) == len(HISTORY) + 1


@pytest.mark.parametrize("read", ["get_context_usage", "get_conversation_summary"])
def test_reading_the_usage_does_not_hide_a_memory_write_from_the_turn(make, tmp_path, read):
    # The runner rebuilds the system prompt when the files differ from what
    # the last prompt showed. A host polling during the turn is not a prompt.
    agent = make(memory_dir=tmp_path / "mem")
    agent.messages.extend(HISTORY)
    agent._build_system_prompt()
    agent.memory_files.user_path.parent.mkdir(parents=True, exist_ok=True)
    agent.memory_files.user_path.write_text("Prefers short answers.\n", encoding="utf-8")
    assert agent._memory_files_changed()
    getattr(agent, read)()
    assert agent._memory_files_changed()
    assert "Prefers short answers." in agent._build_system_prompt()
    assert not agent._memory_files_changed()


def test_an_overridden_system_prompt_is_the_one_counted(make, monkeypatch):
    # The developer guide (part 5.6) tells hosts to override this method.
    agent = make()
    agent.messages.extend(HISTORY)
    before = agent.get_context_usage()["token_breakdown"]
    build = agent._build_system_prompt
    monkeypatch.setattr(agent, "_build_system_prompt", lambda: "Our charter. " * 200 + build())
    after = agent.get_context_usage()["token_breakdown"]
    assert after["system"] > before["system"] + 200
    assert after["messages"] == before["messages"]


def test_the_summary_shows_the_same_numbers(make):
    agent = make(max_context_tokens=100_000)
    agent.messages.extend(HISTORY)
    agent.context_manager.record_api_usage(5000, len(HISTORY) + 1)
    parts = agent.get_context_usage()["token_breakdown"]
    summary = agent.get_conversation_summary()
    assert summary.startswith("Messages: 2\n")
    assert (
        "Context: ~5,000 (api) / 100,000 tokens (5.0%)\n"
        f"  system: {parts['system']:,}  messages: {parts['messages']:,}  "
        f"tail: {parts['tail']:,}  tools: {parts['tools']:,}\n"
    ) in summary
