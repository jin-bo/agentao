# Agentao（Agent + 道）

```
   ___                      _
  / _ \ ___ _ ___  ___  ___| |_  ___  ___
 /  _  // _` / -_)| _ \/ _ \  _|/ _` / _ \
/_/ |_| \__, \___||_// \___/\__|\__,_\___/
        |___/        (The Way of Agents)
```

> **"秩序生于混沌，路径藏于智能。"**
>
> **Agentao** 是一套**Governed Agent Runtime（受治理的 Agent 运行时）** —— 面向 Python 宿主、本地优先、私有优先、可嵌入的 agent harness。权限、协议、记忆、插件、多会话控制都是一等公民。

[English README.md](README.md)

---

## 📚 文档 — 先读这里

完整手册在 `developer-guide/`（VitePress，双语）。生产站点：**[agentao.cn](https://agentao.cn)**。

| 受众 | 阅读 | 站点 |
|---|---|---|
| **CLI 用户** —— 终端跑 `agentao` | [`developer-guide/zh/cli/`](developer-guide/zh/cli/)（13 章：slash 命令 · plan 模式 · 记忆 · 回放 · …） | [agentao.cn/zh/cli/](https://agentao.cn/zh/cli/) |
| **嵌入式开发者** —— 把 Agentao 嵌进自己的 app | [`developer-guide/zh/`](developer-guide/zh/)（Part 1–7 + 附录） | [agentao.cn/zh/](https://agentao.cn/zh/) |
| **English** | [`developer-guide/en/cli/`](developer-guide/en/cli/) · [`developer-guide/en/`](developer-guide/en/) | [agentao.cn/en/cli/](https://agentao.cn/en/cli/) · [agentao.cn](https://agentao.cn) |

本地浏览：

```bash
cd developer-guide && npx vitepress dev
```

要 schema 级参考（每个配置文件、每个环境变量、每个公开 API），权威文档是 [`docs/reference/configuration.md`](docs/reference/configuration.md)。其余内容都在 Developer Guide。

---

## 30 行嵌入

```bash
pip install agentao
```

```python
from pathlib import Path
from agentao import Agentao
from agentao.llm import LLMClient
from agentao.transport import NullTransport

with Agentao(
    working_directory=Path("/tmp/agent-run-1"),
    llm_client=LLMClient(
        api_key="sk-...",
        base_url="https://api.openai.com/v1",
        model="gpt-5.4",
    ),
    transport=NullTransport(),
) as agent:
    reply = agent.chat("总结今天的日志。")
    print(reply)
```

构造出来的 agent **不读环境变量、不开隐式网络、没有全局状态** —— 所有输入由宿主显式提供。要走环境发现路径（CLI 内部就是这个），改用 `agentao.embedding.build_from_environment(working_directory=...)`。

嵌入细节：[Developer Guide · Part 2（生命周期）](https://agentao.cn/zh/part-2/) 与 [Part 4（Host 合约）](https://agentao.cn/zh/part-4/7-host-contract)。

---

## CLI 速通

```bash
pip install 'agentao[cli]'

# 写入你的 ~/.env，任何项目都会读取（三个变量都必填）。项目自己的
# .env 只有在你信任该项目之后才会加载（`agentao trust allow`）：
printf "OPENAI_API_KEY=sk-your-key\nOPENAI_BASE_URL=https://api.openai.com/v1\nOPENAI_MODEL=gpt-5.4\n" >> ~/.env

# 烟雾测试 —— 非交互
agentao -p "Reply with the single word: OK"

# 交互式 REPL
agentao
```

> **从 0.5.x 升级？** 0.6.0 把长期记忆放在 Markdown 文件里，不再读取 `memory.db`。执行一次 `agentao memory import`，把已保存的用户记忆复制过来。项目记忆要在每个启动过 0.5.x 的目录里加 `--project` 执行，但只在你信任该目录的 `.agentao/memory.db` 时才这样做：它可能是随仓库一起来的（[详情](developer-guide/zh/cli/6-memory.md#导入-05x-的记忆)）。Python 宿主和 ACP 客户端请按 [docs/migration/0.5.x-to-0.6.x.zh.md](docs/migration/0.5.x-to-0.6.x.zh.md) 操作，其中也包括项目信任。
>
> **从 0.4.x 升级？** 0.5.0 移除了 0.4.x 期间已弃用的东西 —— `agentao.harness`（改用 `agentao.host`）、`agentao.session`（改用 `agentao.embedding.sessions`）、`Agentao(...)` 上的八个回调参数（改用 `transport=`，或 `build_compat_transport`）—— 另有两处从未告警：会话函数的 `project_root` 变为必填，`Agentao(...)` 只有前五个参数可以按位置传。详见 [docs/migration/0.4.x-to-0.5.0.zh.md](docs/migration/0.4.x-to-0.5.0.zh.md)。
>
> **从 0.3.x 升级？** 0.4.0 起 CLI 依赖移到了 `[cli]` extra 里。零行为变更升级用 `pip install 'agentao[full]'`。详见 [docs/migration/0.3.x-to-0.4.0.md](docs/migration/0.3.x-to-0.4.0.md)。

REPL 起来后最先用的几个命令：

```text
/help       按组列出 slash 命令（/help all：完整参考）
/status     模型、模式、token 用量、激活的 skills
/model      在当前 provider 下切换模型
/mode       切换权限模式（read-only · workspace-write · full-access）
/plan       开关 plan 模式（agent 只提方案，不能写入）
/memory     查看长期记忆文件
/mcp list   MCP 服务器状态
/exit       干净地退出（不要 Ctrl+C）
```

CLI 手册：**[agentao.cn/zh/cli/](https://agentao.cn/zh/cli/)** —— 13 章覆盖每一个 slash 命令以及背后的心智模型。

---

## 为什么是 Agentao？

名字本身就是设计：*Agent*（能力）+ *Tao*（治理）。受治理的 agent 运行时三大支柱：

| 支柱 | 含义 | Agentao 怎么做的 |
|---|---|---|
| **约束**（Constraint） | Agent 不能未经同意就动手 | 工具确认 · 四种权限模式（`read-only` / `workspace-write` / `full-access` / `plan`）· macOS `sandbox-exec` |
| **连接**（Connectivity） | Agent 必须能伸到训练数据之外的世界 | MCP（stdio / Streamable HTTP / SSE）· ACP（完整 agent 之间的 JSON-RPC）· 插件 · hooks |
| **可观测**（Observability） | Agent 必须摆出它做了什么 | 实时思考显示 · 流式工具输出 · 完整 LLM 日志 · JSONL 回放 |

与 Claude Agent SDK、OpenAI Agents SDK、Strands 相比如何，以及什么情况下它们更合适：**[与厂商 SDK 的对比](https://agentao.cn/zh/part-1/6-compared-to-vendor-sdks)**。

---

## 能力总览

| 领域 | 你拿到的 | 深读 |
|---|---|---|
| **治理** | 工具确认、四种权限模式、plan 模式、macOS 沙箱 | [CLI 第 3 章](developer-guide/zh/cli/3-permissions-modes.md) · [第 4 章](developer-guide/zh/cli/4-plan-mode.md) |
| **上下文** | token 跟踪、LLM 摘要式压缩、溢出恢复、文件重注入 | [CLI 第 7 章](developer-guide/zh/cli/7-context-status.md) |
| **记忆** | 长期记忆放在你和 agent 都能编辑的 Markdown 文件里（用户一份、每个项目一份），会话摘要跨会话延续 | [CLI 第 6 章](developer-guide/zh/cli/6-memory.md) |
| **Skills** | `skills/` 自动发现、GitHub 安装（`agentao skill install owner/repo[:path][@ref]`）、`/crystallize` 工作流 | [CLI 第 5 章](developer-guide/zh/cli/5-skills-crystallize.md) |
| **协议** | MCP（stdio / Streamable HTTP / SSE）接工具 · ACP（stdio JSON-RPC）接整个 agent · 插件生命周期 | [CLI 第 8 章](developer-guide/zh/cli/8-mcp-acp-plugins.md) |
| **会话** | 每轮结束自动保存 · `/sessions` 恢复、改名、克隆 · `agentao --resume` | [CLI 第 11 章](developer-guide/zh/cli/11-sessions-agents.md) |
| **子 Agent** | 内建 `codebase-investigator` / `generalist`、自定义 `.agentao/agents/<name>.md`、前/后台仪表盘 | [CLI 第 11 章](developer-guide/zh/cli/11-sessions-agents.md) |
| **回放与输出** | JSONL 会话录制（`.agentao/replays/`）· markdown 切换 · `/copy` 最近回复 · `/export` 把对话导出为 Markdown | [CLI 第 9 章](developer-guide/zh/cli/9-replay-output.md) |
| **嵌入** | `Agentao(...)` 构造器 · `events()` 流 · `active_permissions()` · 能力注入 · ACP Pydantic schema | [DG Part 2](https://agentao.cn/zh/part-2/) · [Part 4](https://agentao.cn/zh/part-4/) |

---

## 安装

```bash
# 嵌入式宿主（Python `from agentao import Agentao`）—— 最小依赖闭包
pip install agentao

# CLI 用户（`agentao` 命令行）—— 加上 rich/prompt-toolkit/readchar/pygments
pip install 'agentao[cli]'

# 从 0.3.x 平迁、行为零变化
pip install 'agentao[full]'
```

**要求 Python：** 3.10+。**必填环境变量：** `OPENAI_API_KEY`、`OPENAI_BASE_URL`、`OPENAI_MODEL` —— 三个都必须有，否则启动直接 `ValueError`。

要用 Anthropic / Gemini / DeepSeek / 任意 OpenAI 兼容 provider，配 `<NAME>_API_KEY` + `<NAME>_BASE_URL` + `<NAME>_MODEL`，再用 `LLM_PROVIDER` 或运行时 `/provider` 切。要原生对接 Anthropic 自家 API（Messages API —— 真正生效的提示缓存、签名 thinking），再加一行 `<NAME>_API_FORMAT=anthropic-messages`；要走 OpenAI 的 Responses API（推理模型的推理跨请求保留），用 `<NAME>_API_FORMAT=openai-responses`。它从不根据 URL 或名字推断。完整清单：[`docs/reference/configuration.md`](docs/reference/configuration.md)。

---

## 给贡献者

```bash
git clone https://github.com/jin-bo/agentao
cd agentao
cp .env.example .env

# 从源码跑 CLI
uv run --extra cli agentao
# 或
./run.sh

# 测试（与 CI 相同的 extras）
uv run --extra cli --extra web --extra playwright python -m pytest tests/
```

入口：

| 想做什么 | 看哪里 |
|---|---|
| 项目结构、编码约定 | [`CLAUDE.md`](CLAUDE.md) |
| 加 tool / agent / skill | [Developer Guide · Part 5](https://agentao.cn/zh/part-5/) |
| 插件作者指南 | [Developer Guide · §5.7](https://agentao.cn/zh/part-5/7-plugin-hooks) |
| 嵌入合约与 ACP schema | [Developer Guide · Part 4](https://agentao.cn/zh/part-4/) |
| 例子（skills · personas · 集成蓝图） | [`examples/`](examples/) |

---

## 设计原则

1. **极简（Minimalism）** —— `pip install agentao` 就能跑。没有数据库依赖，没有云依赖。
2. **透明（Transparency）** —— 推理链实时打到屏幕上。每次 LLM 调用、每次工具调用都写进 `agentao.log`。
3. **完整（Integrity）** —— 上下文不会悄悄丢：LLM 摘要式压缩、长期记忆进入提示词、跨重启的会话连续性。

---

## 词源

**Agentao** = *Agent* + *道*（Tao）—— 万物背后的自然秩序。三层互相缠绕的含义：

- **法则（Laws）** —— 约束和塑形行为的规则
- **方法（Methods）** —— 完成目标的路径与技巧
- **路径（Paths）** —— 事物流动与连接的通道

无道之 agent，强大但不可预期。*Agentao* 就是让那种力量值得被信任的结构。

---

## License

开源。可自由使用和修改。

## 致谢

- LLM 客户端：[OpenAI Python SDK](https://github.com/openai/openai-python) · [Anthropic Python SDK](https://github.com/anthropics/anthropic-sdk-python)
- CLI：[Rich](https://github.com/Textualize/rich) · [prompt_toolkit](https://github.com/prompt-toolkit/python-prompt-toolkit) · [readchar](https://github.com/magmax/python-readchar)
- `web_fetch` 的可选本地 JS 渲染：[Playwright](https://github.com/microsoft/playwright-python)
- MCP：[Model Context Protocol SDK](https://github.com/modelcontextprotocol/python-sdk) —— 架构灵感来自 [Gemini CLI](https://github.com/google-gemini/gemini-cli)
- 灵感来源：[Claude Code](https://github.com/anthropics/claude-code)
