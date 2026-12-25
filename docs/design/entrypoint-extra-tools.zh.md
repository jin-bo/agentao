---
status: proposal
---

# `entrypoint(extra_tools_factory=)`：在所有模式下加入宿主工具

**状态：** 2026-12-25 已实现，尚未发布；随 0.6.2 发布。
**延伸自：** [cli-host-agent-factory](cli-host-agent-factory.zh.md)。它的 §8 和 Q5 把 `agentao run` 留到有真实宿主需要时再做。
**英文版：** [entrypoint-extra-tools.md](entrypoint-extra-tools.md)

**原则：agentao 负责创建 agent，宿主负责提供工具。**

## 1. 需求

宿主想带着自己的工具提供完整的 `agentao` 命令：交互式 CLI、`-p`、`agentao run` 和 `--acp`。`agentao.cli.entrypoint()` 负责解析所有这些参数，但原来不接受任何参数。`AgentaoCLI` 和 `cli.main()` 上的 `agent_factory=` 只覆盖交互式 CLI。

`dstation` 就是这样的宿主。因为 `app.py` 在导入时复制了 `build_from_environment` 这个名字，它必须在 `agentao.cli.app` 被导入之前替换 `agentao.embedding.build_from_environment`。它会检查这个顺序，不对就抛错，所以不会静默失败；但它依赖 agentao 内部模块之间的导入关系。

## 2. 决定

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

每种模式为每个 agent 调用一次工厂，把结果作为 `extra_tools=` 传给它本来就在做的构造。校验、注册、按名字替换内置工具、来源 `host` 和能力绑定，都是现有的 `extra_tools=` 契约。

| 模式 | 何时调用工厂 | 工厂抛错时 |
|---|---|---|
| 交互式 | 启动时一次 | `Fatal error:`，退出码 `1` |
| `-p`、`agentao run` | 这一轮之前一次 | `runtime_error`，退出码 `1` |
| ACP | 每次 `session/new` 和 `session/load` | 该请求失败，服务继续 |

工厂返回 `None` 也会抛错，所以漏写 `return` 不会启动一个缺少工具的 agent。

不创建 agent 的子命令和 `--login` 不会调用它。`agent_factory=` 的契约不变；`AgentaoCLI` 和 `main()` 拒绝同时传两者，因为自己创建 agent 的宿主会自己传 `extra_tools=`。

## 3. 为什么是工厂而不是列表

注册工具时，agent 的 `working_directory`、`filesystem` 和 `shell` 会写到工具实例上。在 `5df95499` 上实测：两个 agent 共用一个实例时，第二个 agent 一创建，第一个 agent 的工具就改在第二个的目录里解析 `x`。一个 ACP 进程服务多个会话，所以传列表会让一个会话的工具写进另一个会话的项目。

工厂如果每次都返回同一个实例，仍有这个问题。文档有说明，代码不检测。

## 4. 备选方案

| 方案 | 不采用的原因 |
|---|---|
| `entrypoint(agent_factory=)`，在每种模式下代替 `build_from_environment` | 宿主就要对整个构造过程负责。用 `agentao run` 实测：工厂丢掉 `transport=` 时会得到 `NullTransport`，它批准每一次确认，于是规则为 `ask` 的 shell 命令**执行了**，退出码是 `0` 而不是 `3`。要防止它，每种模式都得加检查，而目前没有宿主需要工具以外的东西。等有宿主需要时再考虑 |
| 转发给现有的 `agent_factory` 注入点 | 它们表示“agent 由宿主创建”：CLI 不再询问项目信任，ACP 会跳过登录检查、`--trust-project` 和插件 |
| 进程级的设置函数 | 隐藏的全局状态 |
| 在配置文件或插件清单里写工具 | 等于从数据加载代码，需要单独的信任设计 |
