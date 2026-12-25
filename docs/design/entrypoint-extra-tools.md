---
status: proposal
---

# `entrypoint(extra_tools_factory=)`: a host's tools in every mode

**Status:** built 2026-12-25, not released yet; it ships in 0.6.2.
**Extends:** [cli-host-agent-factory](cli-host-agent-factory.md), whose §8 and Q5 left `agentao run` out until a real host needed it.
**Chinese version:** [entrypoint-extra-tools.zh.md](entrypoint-extra-tools.zh.md)

**The principle: agentao creates the agent, the host provides the tools.**

## 1. The need

A host wants to ship the whole `agentao` command with its own tools: the interactive CLI, `-p`, `agentao run` and `--acp`. `agentao.cli.entrypoint()` parses the arguments for all of them, but took no parameter. `agent_factory=` on `AgentaoCLI` and `cli.main()` covers the interactive CLI alone.

`dstation` is such a host. It replaces `agentao.embedding.build_from_environment` before `agentao.cli.app` is imported, because `app.py` copies the name at import time. It checks that order and raises when it is wrong, so it does not fail silently, but it depends on how agentao's modules import each other.

## 2. Decision

```python
def entrypoint(
    *, extra_tools_factory: Optional[Callable[[], Sequence[RegistrableTool]]] = None,
) -> None
```

```python
from agentao.cli import entrypoint
from dstation.jina_tools import build_jina_tools

entrypoint(extra_tools_factory=build_jina_tools)
```

Each mode calls the factory once for each agent and passes the result as `extra_tools=` to the construction it already does. Validation, registration, replacement of a built-in by name, origin `host` and capability binding are the existing `extra_tools=` contract.

| Mode | When the factory is called | When it raises |
|---|---|---|
| Interactive | once, at start | `Fatal error:`, exit `1` |
| `-p`, `agentao run` | once, before the turn | `runtime_error`, exit `1` |
| ACP | for each `session/new` and `session/load` | that request fails; the server goes on |

A factory that returns `None` raises too, so a missing `return` does not start an agent without its tools.

Subcommands that build no agent, and `--login`, do not call it. `agent_factory=` keeps its contract; `AgentaoCLI` and `main()` refuse both together, because a host that builds the agent passes `extra_tools=` itself.

## 3. Why a factory and not a list

Registration writes the agent's `working_directory`, `filesystem` and `shell` onto the tool instance. Checked on `5df95499`: with one instance and two agents, the first agent's tool resolves `x` in the second agent's directory as soon as the second is built. One ACP process serves many sessions, so a list would let one session's tool write into another session's project.

A factory that returns the same instance each time still has this problem. It is documented, not detected.

## 4. Alternatives

| Alternative | Why not |
|---|---|
| `entrypoint(agent_factory=)`, a replacement for `build_from_environment` in every mode | The host would then answer for the whole construction. Measured with `agentao run`: a factory that drops `transport=` gets a `NullTransport`, which approves every confirmation, so a shell command under an `ask` rule **ran** and the exit code was `0` instead of `3`. Preventing that needs checks in every mode, and no host needs more than tools. Reconsider when one does |
| Forward to the existing `agent_factory` seams | They mean "the host builds the agent": the CLI stops asking about project trust, and ACP skips the login check, `--trust-project` and plugins |
| A process-wide setter | Hidden global state |
| Tools named in a config file or plugin manifest | Loads code from data, which needs its own trust design |
