"""``Agentao`` accepts ``replay_config`` / ``sandbox_policy`` /
``bg_store`` as opt-in keyword args.

When ``None`` (the default), each subsystem is fully disabled:

- ``bg_store=None`` → ``check_background_agent`` /
  ``cancel_background_agent`` are not registered, ``run_in_background``
  is omitted from sub-agent tool schemas, the chat loop's background
  notification drain short-circuits.
- ``sandbox_policy=None`` → ``ToolRunner`` runs shell commands without
  the macOS sandbox-exec wrapper.
- ``replay_config=None`` → no ``ReplayManager`` is attached
  (``agent.replay_manager is None``), and the ``replay`` block of
  ``<wd>/.agentao/settings.json`` is not read.

The factory (:func:`agentao.embedding.build_from_environment`) wires
all three up from disk so CLI / ACP behavior is preserved. Passing any
of them as an explicit ``None`` to the factory disables it the same way.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from agentao.agent import Agentao
from agentao.agents.bg_store import BackgroundTaskStore
from agentao.embedding import build_from_environment
from agentao.embedding.factory import discover_llm_kwargs
from agentao.sandbox import SandboxPolicy


# ---------------------------------------------------------------------------
# Bare construction with all three None → fully disabled
# ---------------------------------------------------------------------------


def _bare(tmp_path: Path) -> Agentao:
    """Bare-construction Agentao with all opt-in subsystems left at None."""
    return Agentao(
        working_directory=tmp_path,
        api_key="k",
        base_url="https://test.local/v1",
        model="m",
    )


class TestDefaultsAreNone:
    def test_bg_store_default_is_none(self, tmp_path):
        agent = _bare(tmp_path)
        assert agent.bg_store is None

    def test_sandbox_policy_default_is_none(self, tmp_path):
        agent = _bare(tmp_path)
        assert agent.sandbox_policy is None

    def test_replay_config_default_is_disabled(self, tmp_path):
        """No disk read, and no manager: recording is off, not defaulted."""
        agent = _bare(tmp_path)
        assert agent.replay_manager is None
        # No ``<wd>/.agentao/replay.json`` was touched — confirm by
        # asserting the directory wasn't created as a side effect.
        assert not (tmp_path / ".agentao" / "replay.json").exists()


# ---------------------------------------------------------------------------
# bg_store=None → tool surface collapses
# ---------------------------------------------------------------------------


class TestBgStoreNoneRemovesTools:
    def test_check_and_cancel_tools_absent(self, tmp_path):
        agent = _bare(tmp_path)
        names = set(agent.tools.tools.keys())
        assert "check_background_agent" not in names
        assert "cancel_background_agent" not in names

    def test_check_and_cancel_tools_present_when_bg_store_supplied(self, tmp_path):
        agent = Agentao(
            working_directory=tmp_path,
            api_key="k",
            base_url="https://test.local/v1",
            model="m",
            bg_store=BackgroundTaskStore(persistence_dir=tmp_path),
        )
        names = set(agent.tools.tools.keys())
        assert "check_background_agent" in names
        assert "cancel_background_agent" in names

    def test_run_in_background_omitted_from_sub_agent_schema(self, tmp_path):
        """Sub-agent tools must NOT advertise ``run_in_background`` when
        the bg subsystem is disabled — the LLM should not see a phantom
        feature."""
        from agentao.agents.tools import AgentToolWrapper

        wrapper = AgentToolWrapper(
            definition={
                "name": "test-agent",
                "description": "stub",
                "tools": [],
            },
            all_tools={},
            llm_config_getter=discover_llm_kwargs,
            working_directory=tmp_path,
            bg_store=None,
        )
        params = wrapper.parameters
        assert set(params["properties"].keys()) == {"task"}, (
            "run_in_background must be absent from the schema when bg_store is None"
        )
        assert params["required"] == ["task"]

    def test_run_in_background_present_when_bg_store_supplied(self, tmp_path):
        from agentao.agents.tools import AgentToolWrapper

        wrapper = AgentToolWrapper(
            definition={
                "name": "test-agent",
                "description": "stub",
                "tools": [],
            },
            all_tools={},
            llm_config_getter=discover_llm_kwargs,
            working_directory=tmp_path,
            bg_store=BackgroundTaskStore(persistence_dir=tmp_path),
        )
        params = wrapper.parameters
        assert "run_in_background" in params["properties"]


# ---------------------------------------------------------------------------
# sandbox_policy=None → ToolRunner sees no sandbox shim
# ---------------------------------------------------------------------------


class TestSandboxPolicyNone:
    def test_tool_runner_receives_none(self, tmp_path):
        agent = _bare(tmp_path)
        assert agent.tool_runner._sandbox_policy is None


# ---------------------------------------------------------------------------
# Chat loop's background drain short-circuits when bg_store is None
# ---------------------------------------------------------------------------


def test_chat_loop_inject_background_notifications_handles_none(tmp_path):
    """The chat loop must not crash when ``agent.bg_store is None``."""
    agent = _bare(tmp_path)
    # Use the real ChatLoopRunner; its method takes the messages list
    # and a system prompt and returns the (possibly augmented) messages.
    runner = agent._chat_loop_runner if hasattr(agent, "_chat_loop_runner") else None
    if runner is None:
        # ChatLoopRunner is constructed lazily on the first chat() call;
        # build one directly to test the drain path.
        from agentao.runtime.chat_loop import ChatLoopRunner

        runner = ChatLoopRunner(agent)

    msgs = [{"role": "user", "content": "hi"}]
    # The drain method is private but stable; testing through chat()
    # would require a live LLM, so probe the helper directly.
    out = runner._inject_background_notifications(msgs, system_prompt="")
    assert out is msgs  # untouched — no notifications drained


# ---------------------------------------------------------------------------
# Sub-agent construction propagates the parent's working_directory
# ---------------------------------------------------------------------------


def test_sub_agent_construction_inherits_working_directory(tmp_path, monkeypatch):
    """Spawning a sub-agent must construct ``Agentao`` with the parent's
    ``working_directory`` — regression for the missing required kwarg that
    made every sub-agent invocation raise ``TypeError``.

    We assert on the *construction kwargs*, not on a returned handle: the
    sub-agent is a local inside ``_run_sync`` and never returned, and a real
    ``.execute()`` would run a full (networked) LLM turn.
    """

    class _Sentinel(Exception):
        pass

    # 1) Build the REAL parent first. enable_builtin_agents wires up the
    #    sub-agent tools during construction (agent.py:545); patching before
    #    this would turn the parent into the recorder too.
    parent = Agentao(
        working_directory=tmp_path,
        api_key="k",
        base_url="https://test.local/v1",
        model="m",
        enable_builtin_agents=True,
    )

    # 2) Fetch a sub-agent tool off the parent (builtin definitions ship as
    #    ``generalist`` → tool name ``agent_generalist``).
    sub_tool = parent.tools.tools["agent_generalist"]

    # 3) Patch the symbol _build_sub_agent imports locally (`from ...agent
    #    import Agentao`). Record kwargs, then abort the turn before it runs.
    captured: dict = {}

    def _recorder(*args, **kwargs):
        captured.update(kwargs)
        raise _Sentinel

    monkeypatch.setattr("agentao.agent.Agentao", _recorder)

    # 4) Drive the construction path and assert the kwarg is threaded through.
    with pytest.raises(_Sentinel):
        sub_tool.execute(task="x")

    # The construction path resolves the dir (agent.py:185 + manager.py:25), so
    # compare against the resolved form rather than the raw tmp_path — pytest's
    # basetemp is not guaranteed unresolved (symlinked TMPDIR on macOS, etc.).
    assert captured.get("working_directory") == tmp_path.resolve()


# ---------------------------------------------------------------------------
# Factory wires up all three to CLI defaults
# ---------------------------------------------------------------------------


@pytest.fixture
def _stub_factory_env(monkeypatch):
    """Defang the factory's ``.env`` auto-discovery and pin the LLM
    provider/credentials so the test sees a deterministic env."""
    monkeypatch.setattr(
        "agentao.embedding.factory.load_user_env", lambda *a, **kw: None
    )
    monkeypatch.setenv("LLM_PROVIDER", "OPENAI")
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://test.local/v1")
    monkeypatch.setenv("OPENAI_MODEL", "m")


class TestFactoryDefaults:
    def test_factory_supplies_bg_store(self, tmp_path, _stub_factory_env):
        agent = build_from_environment(working_directory=tmp_path)
        assert agent.bg_store is not None
        assert isinstance(agent.bg_store, BackgroundTaskStore)

    def test_factory_supplies_sandbox_policy(self, tmp_path, _stub_factory_env):
        agent = build_from_environment(working_directory=tmp_path)
        assert agent.sandbox_policy is not None
        assert isinstance(agent.sandbox_policy, SandboxPolicy)

    def test_factory_caller_can_disable(self, tmp_path, _stub_factory_env):
        """Embedded host explicitly passing ``bg_store=None`` to the
        factory must survive — the override wins over the CLI default."""
        agent = build_from_environment(
            working_directory=tmp_path,
            bg_store=None,
            sandbox_policy=None,
            replay_config=None,
        )
        assert agent.bg_store is None
        assert agent.sandbox_policy is None
        assert agent.replay_manager is None
        # No bg-related tools advertised through the factory either.
        assert "check_background_agent" not in agent.tools.tools


def _enable_replay_on_disk(wd: Path) -> None:
    # The user's settings for this project (T4b), not the project's file.
    from tests.support.project_settings import write_settings

    write_settings(wd, {"replay": {"enabled": True}})


class TestFactoryReplayConfig:
    """An omitted ``replay_config`` reads the project settings; an explicit
    ``None`` disables replay like ``bg_store=None`` / ``sandbox_policy=None``.
    It used to read ``settings.json`` too, so a host that passed ``None``
    to turn replay off still recorded whenever that file enabled it."""

    def test_omitted_loads_settings(self, tmp_path, _stub_factory_env):
        _enable_replay_on_disk(tmp_path)
        agent = build_from_environment(working_directory=tmp_path)
        try:
            assert agent.replay_manager is not None
            assert agent.replay_manager.config.enabled is True
        finally:
            agent.close()

    def test_explicit_none_skips_the_loader(
        self, tmp_path, _stub_factory_env, monkeypatch
    ):
        # Record rather than raise: the factory swallows any exception
        # from the loader, so a raising stub would pass either way.
        calls = []
        monkeypatch.setattr(
            "agentao.replay.load_replay_config",
            lambda *a, **kw: calls.append(a),
        )
        agent = build_from_environment(
            working_directory=tmp_path, replay_config=None
        )
        try:
            assert calls == []
            assert agent.replay_manager is None
        finally:
            agent.close()

    def test_explicit_none_disables_despite_settings(
        self, tmp_path, _stub_factory_env
    ):
        _enable_replay_on_disk(tmp_path)
        agent = build_from_environment(
            working_directory=tmp_path, replay_config=None
        )
        try:
            assert agent.replay_manager is None
            # Same as a bare ``Agentao``: start_replay() builds a manager
            # with replay off and records nothing.
            assert agent.start_replay() is None
            assert not (tmp_path / ".agentao" / "replays").exists()
        finally:
            agent.close()


class TestFactoryReplayGoesThroughConstructor:
    """The factory hands ``replay_config`` to ``Agentao(replay_config=)``
    and builds no manager of its own, so ``_init_replay`` is the one place
    a manager is built from a config. Before, the factory popped the key
    and replaced the agent's manager after construction."""

    @pytest.fixture
    def seen(self, monkeypatch):
        seen: dict = {"loads": 0, "init": []}
        original = Agentao._init_replay

        def _spy(agent, replay_config):
            original(agent, replay_config)
            seen["init"].append((replay_config, agent.replay_manager))

        monkeypatch.setattr(Agentao, "_init_replay", _spy)
        return seen

    def _stub_loader(self, monkeypatch, seen, result):
        def _load(*_a, **_kw):
            seen["loads"] += 1
            if isinstance(result, BaseException):
                raise result
            return result

        monkeypatch.setattr("agentao.replay.load_replay_config", _load)

    @pytest.mark.parametrize("enabled", [True, False])
    def test_explicit_config_passes_through_unloaded(
        self, tmp_path, _stub_factory_env, monkeypatch, seen, enabled
    ):
        from agentao.replay import ReplayConfig

        self._stub_loader(monkeypatch, seen, ReplayConfig(enabled=not enabled))
        cfg = ReplayConfig(enabled=enabled)
        agent = build_from_environment(
            working_directory=tmp_path, replay_config=cfg
        )
        try:
            assert seen["loads"] == 0
            [(passed, built)] = seen["init"]
            assert passed is cfg
            assert agent.replay_manager is built
            assert agent.replay_manager.config is cfg
        finally:
            agent.close()

    def test_explicit_none_passes_through_unloaded(
        self, tmp_path, _stub_factory_env, monkeypatch, seen
    ):
        from agentao.replay import ReplayConfig

        self._stub_loader(monkeypatch, seen, ReplayConfig(enabled=True))
        agent = build_from_environment(
            working_directory=tmp_path, replay_config=None
        )
        try:
            assert seen["loads"] == 0
            assert seen["init"] == [(None, None)]
            assert agent.replay_manager is None
        finally:
            agent.close()

    def test_omitted_passes_the_loaded_config(
        self, tmp_path, _stub_factory_env, monkeypatch, seen
    ):
        from agentao.replay import ReplayConfig

        loaded = ReplayConfig(enabled=True)
        self._stub_loader(monkeypatch, seen, loaded)
        agent = build_from_environment(working_directory=tmp_path)
        try:
            assert seen["loads"] == 1
            [(passed, built)] = seen["init"]
            assert passed is loaded
            assert agent.replay_manager is built
            assert agent.replay_manager.config is loaded
        finally:
            agent.close()

    def test_omitted_loader_failure_degrades_to_none(
        self, tmp_path, _stub_factory_env, monkeypatch, seen
    ):
        self._stub_loader(monkeypatch, seen, RuntimeError("bad settings"))
        agent = build_from_environment(working_directory=tmp_path)
        try:
            assert seen["loads"] == 1
            assert seen["init"] == [(None, None)]
            assert agent.replay_manager is None
        finally:
            agent.close()
