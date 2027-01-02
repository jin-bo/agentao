# 1. 起步

最小循环就 4 个命令：启动、对话、结束当前会话开新的、退出。这四步过了，其他 slash 命令都是可选的。

## 启动

```bash
uv run --extra cli agentao
# 或
./run.sh
```

进 REPL。当前 shell 的工作目录会成为 agent 的 `working_directory` — agent 跑的所有 file / glob / shell 工具都以这里为根。**启动前先 `cd` 到你要让 agent 操作的项目目录。**

```text
🌟 Agentao — terminal agent
Working dir: /Users/you/projects/my-app
Model: gpt-5.4 · Mode: workspace-write

输入消息，或 /help 看命令列表。
>
```

`agentao --version` 打印 `agentao <版本号>` 后退出，只装了库也能用。不认识的顶层参数（比如拼错的 `agentao --sandbox-of`）会以 `unrecognized arguments: …` 和退出码 2 拒绝，而不是被悄悄忽略。

## 普通消息 vs. slash 命令

| 你输入 | 发生了什么 |
|---|---|
| `找出最大的 3 个文件` | 发给 agent。触发 LLM 循环（思考 → 工具 → 观察 → 回答）。 |
| `/help` | **不**发给 agent。CLI 本地处理。 |

规则就这一条。以 `/` 开头的是 CLI 命令（会话级别）；其他都是 agent 的一轮对话（agent 级别）。

## Agent 工作时的显示

转圈行显示 agent 正在做什么，以及用了多久：

```text
⠋ Thinking… 12s · Ctrl+C to interrupt
⠹ $ pytest tests/ · 8s · 12 passed
```

`Thinking…` 和 `Writing…` 显示整轮的用时。工具显示它自己的用时，shell 命令还会显示最后一行输出。多个工具并行时，显示最先开始的那个，并加上 `+N more`。有后台 agent 在运行时，行尾显示它们的数量，例如 `bg 3`。

超过 10 秒的一轮，结束时会多一行：`Done · 26s · 4 tool calls`；没有得到完整回答时是 `Stopped · 26s · <原因>`。

底栏显示模型、权限模式、上下文用量、目录、后台 agent 的数量和待处理的 ACP 请求。终端较窄时，先把最后两项缩写为 `bg 3` 和 `ACP 1`；还放不下时省略一部分，最先省略目录。权限模式始终保留。

## `/help` — 列出所有命令

```text
> /help
```

在一屏内按组列出 slash 命令。`/help <命令>` 解释一个命令，例如 `/help mcp`。`/help all` 打印完整参考和 agent 拥有的工具清单。

## `/status` — 我现在是什么状态

```text
> /status
```

按这个顺序展示：

1. **会话摘要** — 模型名、消息数、token 估算、激活的 skills
2. **权限模式** — `read-only` / `workspace-write` / `full-access` / `plan` 之一，附一行说明（详见 [3. 权限与模式](./3-permissions-modes)）
3. **规则来源** — 当前权限规则从哪些文件加载（defaults / project / user）
4. **Markdown 渲染** — `ON` / `OFF`（用 `/markdown` 切换，见 [9. 回放与输出](./9-replay-output)）
5. **任务列表** — 如果本次会话 agent 用过 `todo_write` 工具，会显示 `X/Y completed`
6. **ACP 服务器** — `X/Y 运行中`，加 inbox / pending interaction 计数（见 [8. MCP / ACP / 插件](./8-mcp-acp-plugins)）

`/status` 不改任何东西 — 纯只读诊断。任何时候搞不清现在用的什么模型 / 模式 / skills，敲一下就行。

## `/diff` — 仓库里改了什么

```text
> /diff
```

显示工作目录所在 Git 仓库的改动，分三部分：**Staged changes**（`git diff --cached`）、**Unstaged changes**（`git diff`）和 **Untracked files**（只列文件名，不读内容）。不发模型请求，不改 index，也不改工作树。树是干净的就打印 `Working tree clean`；不在 Git 仓库里就打印 `Not a Git repository`。

- **长输出会截断，并且说明。** 每个 diff 最多显示 500 行，之后打印 `… N more lines omitted`。超过 4 MB 的 diff 整段不显示。untracked 列表最多 200 个文件名，之后打印 `… and N more`。改动的二进制文件只占一行 `Binary files … differ`。
- **不运行仓库配置的命令。** `/diff` 关掉了 `core.fsmonitor`、外部 diff 程序和 `textconv`。`filter.<name>.clean` 仍可能在 git 重新读取已修改文件时运行。
- 从仓库根目录运行，所以工作目录是子目录时也覆盖整个仓库。不接受参数。

## `/clear` 与 `/new` — 开一个新会话

同一个命令的两个名字：先保存当前会话，然后启动一个新的空对话。

| 清掉什么 | 保留什么 |
|---|---|
| 对话历史、上下文计数、已激活的 skill | 长期记忆文件、会话摘要、模型、已发现的 skills |

权限模式会重置成 `workspace-write`。`/clear all` 是兼容别名。

不接受参数。带其他参数（如 `/clear 只清对话`）时只打印提示，什么也不做：不重置会话，不触发 `SessionEnd` / `SessionStart` hook。

0.6.0 之前，`/clear` 还会删除所有记忆和会话摘要。现在只有 [`/memory clear`](./6-memory#memory-clear、-clear-和-new) 会删除它们。

什么时候用：
- 当前任务做完，不想让它的 context 污染下一个任务
- token 用量在攀升（见 [7. 上下文与状态](./7-context-status) 里的 `/context`）
- 改主意了，想重新开始。如果旧会话压缩过，它的摘要仍可能有一小段进入新会话，见 [6. 记忆](./6-memory#memory-clear、-clear-和-new)

要恢复或删除已保存会话，用 `/sessions` — 见 [11. 会话、子 Agent 与任务](./11-sessions-agents)。

## `/exit` 与 `/quit` — 干净地离开

```text
> /exit
```

两个等价：把进行中的工作刷盘、关掉 MCP / ACP 子进程、保存会话，然后回到 shell。**不要用 `Ctrl+C` 退出** — 会跳过清理、留下子进程残留。`Ctrl+C` 留给"取消当前这一轮"用（agent 停，REPL 继续开着）。

## 第一天容易踩的坑

| 现象 | 原因 |
|---|---|
| Slash 命令打到一半被当成消息发出去了 | Slash 命令只在**第一个非空白字符**就是 `/` 时才生效 |
| Agent 看不见你确认存在的文件 | 启动目录不对 — `working_directory` 在启动那一刻就锁定了 |
| 不小心 `/clear` 了，想找回 | 会话是持久化的；用 `/sessions list` 和 `/sessions resume <id>` |
| `/help` 列出来的命令用不了 | 跑的是老版本 — `uv sync` 后重启 |

## 接下来读什么

| 想做的事 | 读 |
|---|---|
| 切换模型 / provider | [2. 模型与 Provider](./2-models-providers) |
| 看懂确认提示 | [3. 权限与模式](./3-permissions-modes) |
| 先想好再动手 | [4. Plan 模式](./4-plan-mode) |

---

::: info 这一章在体系里的位置
本页这些命令（`/help` `/status` `/clear` `/new` `/exit`）都是纯 CLI 会话控制。嵌入式宿主用 `Agentao(...)` / `agent.close()` 管理生命周期，用 `active_permissions()` / 事件流读状态。见 [Part 2 · 生命周期](/zh/part-2/3-lifecycle) 和 [Part 4 · Host 合约](/zh/part-4/7-host-contract)。
:::

::: tip 真相源头
本页讲行为；命令语法的权威定义在 `/help` 和 [`agentao/cli/help_text.py`](https://github.com/jin-bo/agentao/blob/main/agentao/cli/help_text.py)。两边不一致以 `/help` 为准。
:::
