# 4. Plan 模式

在 plan 模式下，agent 只调查任务并提出方案，不能改动你的文件。你在对话里审阅方案，退出 plan 模式，再自己决定何时实施。

## `/plan` — 开启或关闭 plan 模式

```text
> /plan
Plan mode ON  (the LLM researches and proposes; file writes are denied)
Ask what to plan. /plan again leaves plan mode and restores workspace-write.

> 我们要加 OAuth 登录。先读代码，提一个方案。
[agent 读文件，回复方案]
> 复用现有的 session middleware，别再加一份新的。
[agent 修改方案]

> /plan
Plan mode OFF. Permission mode: workspace-write (file writes allowed)

> 按这个方案实施。
```

::: warning 第二次 `/plan` 可能恢复写权限
退出 plan 模式会恢复进入之前的权限模式：`read-only`、`workspace-write` 或 `full-access`，退出提示会写明是哪一个。如果进入 `/plan` 之前回答过 `2`（本会话全部允许），这个授权会重新生效，CLI 会提示。用 `/mode <模式>` 可以结束它。
:::

退出 plan 模式不会开始实施。需要实施时，再发一条消息。

`/plan` 不带参数。`/plan show`、`/plan implement`、`/plan clear` 和 `/plan history` 已在 0.6.1 移除：输入后只显示说明，不改变权限模式。

## Plan 模式下能用什么

| 工具 | Plan 模式下 |
|------|-------------|
| 读取和搜索文件、`ask_user` | 允许 |
| `write_file`、`replace`、`todo_write` | 拒绝 |
| Shell | 每次可以运行一条简单的只读命令，例如 `git diff`、`ls` 或 `grep`。管道、`&&`、引号、通配符和其他命令一律拒绝 |
| 联网 | 与 `workspace-write` 相同：受信任的文档域名直接放行，其他域名会询问 |
| 子代理 | 允许，受同样的限制，见下文 |
| MCP 和宿主工具 | 拒绝，除非工具是只读的：受信任服务器标了 `readOnlyHint` 的工具，或设置了 `is_read_only` 的宿主工具 |

- 被拒绝的工具，你的 `allow` 规则也不能在 plan 模式下放行。
- 确认框只对这一次调用有效，不提供“本会话全部允许”。
- 退出 plan 模式之前，不能用 `/mode` 切换，也不能启动或恢复目标。
- agent 不能停掉后台代理，请自己用 `/agent cancel <id>`。

## 子代理

agent 可以把调查工作委派出去。子代理启动时取得当时的权限，之后不再变化：

- 在 plan 模式下启动的子代理不能写入，你退出 plan 模式后也一样。
- **在 `/plan` 之前启动的后台子代理保留原来的权限，仍然可以写文件。** 用 `/agent status` 查看，必要时用 `/agent cancel <id>` 停掉。

## 其他进入方式

- `agentao run --permission-mode plan` 以 plan 模式运行一次（[12. 非交互入口](./12-non-interactive)）。有调用被拒绝时，运行以退出码 `3` 结束。
- 宿主调用 `agent.set_permission_mode("plan")`，ACP 客户端用 `session/set_mode` 并传 `modeId: "plan"`。在 CLI 里，宿主开启的 plan 模式也可以用 `/plan` 退出。

无论从哪里进入，模型收到的指令都一样。

## 容易踩的坑

- **什么都不会保存。** 方案只在对话里。要留下来，请先退出 plan 模式，再让 agent 写进文件。
- **plan 模式中 `/clear` 或 `/new`** — 新会话从 `workspace-write` 开始，与进入 `/plan` 之前的模式无关。
- **plan 模式中 `/sessions resume`** — 仍留在 plan 模式，并结束“全部允许”的授权。
- **旧版本的计划文件**（`.agentao/plan.md`、`.agentao/plan-history/`）留在磁盘上，agentao 不读也不删。

## 接下来读什么

| 想做的事 | 读 |
|---|---|
| 了解其他权限模式 | [3. 权限与模式](./3-permissions-modes) |
| 让 agent 围绕一个目标连续干很多轮 | [13. 长任务目标](./13-goal) |
| 把一套做法存成可复用的 skill | [5. Skills 与 Crystallize](./5-skills-crystallize) → `/crystallize` |
| 看 plan 模式的指令在提示里的位置 | [Part 5.6 · 系统提示定制](/zh/part-5/6-system-prompt) |

---

::: tip 真相源头
命令语法：`/help`。行为：[`agentao/cli/commands/planning.py:handle_plan_command`](https://github.com/jin-bo/agentao/blob/main/agentao/cli/commands/planning.py)。设计：[`plan-mode-retirement.zh.md`](https://github.com/jin-bo/agentao/blob/main/docs/design/plan-mode-retirement.zh.md)。
:::
