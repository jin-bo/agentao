---
status: partial
shipped_in: "0.5.28"
---

# 让 Stop hook 看到本轮的工具调用

**状态：** 部分已发布。撰写于 2026-12-18，同日按评审意见修订。第 1 步（示例与示例插件，#749）和第 3 步所指的 ACP 缺口（#748）已随 0.5.28 发布；第 2 步（`prompt_id`）仍开放。
**读者：** agentao 维护者；想把最终回答与 agent 实际行为对照检查的插件作者。
**起因：** #737（agent 说六个断言都通过了，但没有任何工具执行过代码）。#737 的 prompt 部分见 PR #746。
**英文版：** `stop-hook-turn-tool-calls.md`。

## 1. 问题

#737 的报告人希望有一种检查：把最终回答里"我运行了""所有测试都通过了"之类的声明，与 agent 实际发起的工具调用对照；没有对应调用时，让 agent 更正回答。

Stop hook 是做这种检查的合适位置。它在本轮即将结束时触发，能拿到 `last_assistant_message`；在 `claude-code@profile-1` 下，它可以用 `decision: "block"` 加 `reason` 让本轮继续，后续消息以 user 消息交给模型（`chat_loop/_runner.py` 的 `force_continue` 分支）。profile 下重入上限为 8，`stop_hook_active` 告诉 hook 当前处于重入。

Stop hook 看不到的是对照的另一半：**本轮跑了哪些工具、输入是什么、结果如何。** `build_stop` 发送的是 `transcript_path: null`（`plugins/hooks/_payload.py`、`_profile_payload.py`）。这是一致性计划 G7 有意的选择：agentao 不持续写 transcript，而一个内容落后于会话的文件路径，比一个可以分支判断的 null 更糟。

本文决定 Stop hook 如何拿到这部分信息。

## 2. 现状

以下四个事实在源码中核对过，标明的部分还经过实际运行验证：

1. **工具 hook 能逐次看到大多数执行。** 父 agent 执行到结束的每个工具调用都会触发 `PostToolUse` 或 `PostToolUseFailure`（`runtime/tool_executor.py::_dispatch_post_tool_hook` / `_dispatch_post_tool_failure_hook`）。profile 下 payload 含 `session_id`、`tool_name`、完整的 `tool_input`、`tool_use_id`，成功时还有 `tool_response`（字符串）。`UserPromptSubmit` 在每轮开始时触发一次（`_runner.py::run` → `_dispatch_user_prompt_submit`），Stop 重入时不触发。
   - **并非每个调用都有 Post hook。** 被拒绝的调用、开始前被取消的调用、执行中被取消的同步或异步调用，都会跳过两种 Post hook（`tool_executor.py` 中 `cancelled_reason` 与 `async_cancel_outcome` 的短路分支）。hook 看到的是运行时观察到的执行证据，不是完整的尝试列表。
   - **以 `ok` 结束的调用不等于任务成功。** shell 工具把非零退出码写成结果文本（`Exit code: 1` 或 `Signal: N`，见 `tools/shell.py`），执行器仍把调用记为 `ok` 并触发 `PostToolUse`。用真实执行器、shell 工具和 profile dispatcher 运行 `exit 1`，`PostToolUse` 收到的是 `tool_response: "Exit code: 1"`。失败的 `pytest` 也是如此。
2. **宿主有两个接口，只有一个隐藏工具输入。** 稳定的 `HostEvent` 契约会脱敏：`ToolLifecycleEvent`（`host/models.py`）"must not include full tool args, raw stdout/stderr…"。内部的 `AgentEvent` 流不脱敏：`SdkTransport(on_event=...)` 收到的 `TOOL_START` 带完整 `args`（`tool_executor.py`）。开发者指南把这个流标为不在宿主稳定性边界内（`developer-guide/en/part-6/6-observability.md` 的入口表）。所以嵌入式宿主今天就能做同样的检查，只是依赖的接口可能随版本变化。ACP 客户端在 `tool_call` 更新里能拿到原始输入。
3. **ACP 服务端不加载插件 hook。** ACP 的默认工厂是 `embedding.build_from_environment()`，它从不设置 `_plugin_hook_rules`。只有交互式 CLI（`cli/app.py`）和 `agentao run`（`cli/run.py`）调用 `_load_and_register_plugins`。实际运行验证：在受信任的临时项目里放一个真实的 Stop 插件，默认工厂在 `session/new` 和 `session/load` 上都加载了 0 条规则（手动调用 CLI 的注册函数后为 1 条）。#737 的会话跑在 `agentao --acp` 下，所以无论 payload 带什么，那里都不可能有 Stop hook 运行。
4. **ACP 下工具 hook 拿不到 session id。** 只有 CLI 路径会把 session id 复制到 `agent.tool_runner._session_id`（`cli/app.py`、`cli/run.py`、`cli/session.py`、`cli/commands/sessions.py`）。同一次运行发现两条 ACP 路径上它都是 `None`。不补这一点就在 ACP 里加载插件，工具事件和 Stop 事件将无法对应到同一个会话。

## 3. 方案

### A. 在 Stop payload 里加本轮工具调用列表：否决

例如 `turn_tool_calls: [{tool_use_id, tool_name, tool_input, status}]`。

- `agentao-v1` 已冻结，新增字段就是在冻结契约上改行为。
- profile 的输入规则是"上游未定义的字段一律不发送"（`_profile_payload.py` 文档字符串、一致性计划 §5.3）。上游的 Stop 没有这个字段，发送它就等于造出第三种契约。

### B. 真正的 `transcript_path`：推迟

持续写一个会话 JSONL，并在每个事件里发送它的路径。这是上游的做法：Claude Code 的 `transcript_path` 是实时写入的 `<session>.jsonl`（`docs/reference/hooks-probe-2.1.251.md` §F）。

- 这是一个新组件：每次历史变化都要写入（包括压缩、Stop 重入、恢复），还需要保留策略和脱敏策略。replay 已经原样保存内容，再存一份原样副本需要理由。
- **它换不来上游兼容。** 为 Claude Code 写的脚本解析的是 Claude Code 的记录格式，agentao 的格式会不同，hook 仍然需要专门解析 agentao 的格式。
- 对这个用途来说它多余：hook 只需要本轮的调用，方案 D 用少得多的落盘数据就能提供。

当出现需要本轮以外历史的第二个用途时再考虑。

### C. 给嵌入式宿主的 Python 回合审查控制器：推迟

仅限关键字参数的 `Agentao(..., turn_reviewer=)`，形状仿照 `compaction_controller=`。它拿到本轮的结构化记录（最终文本、带输入和状态的工具调用、子 agent 调用），返回接受，或带消息继续。

- 嵌入式宿主已经可以用 `AgentEvent` 近似实现（§2 第 2 点），只是接口不稳定。
- 它是新的公开 API，需要自己定义与 Stop hook 的先后顺序、重入上限和 replay 语义。目前没有人提出这个需求。

等嵌入式宿主提出需求，或 `AgentEvent` 方式被证明太不稳定时再考虑。

### D. 用现有 hook 组装台账，再补缺口：推荐

插件今天就能自己组装本轮的执行证据：

| Hook | 动作 |
|---|---|
| `UserPromptSubmit` | 为该 `session_id` 开始新台账（清空文件）。 |
| `PostToolUse` | 对调用分类，追加一条记录（见下）。 |
| `PostToolUseFailure` | 追加一条 `call: "error"` 的记录。 |
| `Stop` | 读取台账，与 `last_assistant_message` 对照。若某个声明没有记录支持且 `stop_hook_active` 为 false，返回 `{"decision": "block", "reason": "<需要更正的内容>"}`。放行本轮结束时删除台账。 |

**记录两个结果，而不是一个。** 每条记录分别保存调用状态和该调用所跑检查的结果：

```json
{"tool_use_id": "…", "tool_name": "Bash", "kind": "test",
 "call": "ok", "check": "failed", "summary": "Exit code: 1"}
```

- `call` 为 `ok` 或 `error`：工具是否运行到结束。
- `kind` 是插件对所运行内容的分类：`test`、`exec`（以其他方式运行代码）或 `other`（`find`、`ls`、读文件……）。
- `check` 为 `passed`、`failed` 或 `unknown`。对 shell 工具（profile payload 里叫 `Bash`，由 `plugins/hooks/_alias.py` 从 `run_shell_command` 映射而来），退出状态是 `tool_response` 的**最后一行**，位于 `STDOUT:` 和 `STDERR:` 两段之后（`tools/shell.py`）。末尾的 `Exit code: N` 或 `Signal: N` 行表示 `failed`。例如失败的 `pytest` 返回：

  ```text
  STDOUT:
  F ...
  1 failed in 0.01s

  Exit code: 1
  ```

- 没有失败状态行并不能证明检查通过。shell 工具在超时、启动失败和后台启动时也返回普通字符串，这些都说明不了检查的结果。只有当调用为 `ok`、`kind` 为 `test` 或 `exec`、命令在前台运行、结果末尾没有状态行、也没有超时或启动失败的文字时，才记为 `passed`。其余都是 `unknown`。
- "通过"的声明需要一条 `check: "passed"` 的记录；"运行过"的声明需要一条 `kind` 为 `test` 或 `exec` 的记录。`find` 两者都不支持，失败的 `pytest` 不支持"通过"。

**尽量少落盘。** 完整的 `tool_input` 可能含凭据、文件正文和敏感命令；如果每次一次性的 `agentao run` 都留下一个文件，原始数据会长期留存。方案 B 正是因此被推迟，D 不能把同样的问题带回来：

- 默认只保存上面的字段。`summary` 只取第一行状态，不是输出。不保存 `tool_input` 和 `tool_response`。插件若需要更多，必须显式开启并写明。
- 台账放在插件自己的状态目录里，每个 `session_id` 一个文件，文件权限 `0600`，目录权限 `0700`。
- 本轮在 `Stop` 结束时删除文件，`SessionEnd` 时也删除。`SessionStart` 时删除超过固定时长（例如 24 小时）的文件，用来清理崩溃或被杀进程后两个 hook 都没运行时留下的文件。
- 每个 hook 都是独立进程，每次调用只做一次短的 `O_APPEND` 写入，并行的工具结果就不会交错。

**声明识别**（哪些措辞算"运行过"、哪些命令算检查）留在插件里。这是有意的：任何启发式都有误报和漏报，两者的代价取决于用户用的模型和语言，运行时不应写死一种（见 PR #746 中对 #737 的分析）。

**台账的已知限制：**

- 它记录的是 hook 观察到的执行（§2 第 1 点）。执行中被取消的调用不留记录。这会偏向要求更正，是安全的方向。
- 看不到子 agent 的工具调用。子 `Agentao` 没有 hook 规则，它的调用不触发 `PostToolUse`。父级的 `agent_*` 调用在台账里，但其 `tool_response` 是子 agent 的回答，不是它的调用。子 agent 里跑 hook 是另一个决定（信任、成本、重入），不在本文范围内。
- profile 下的 Stop payload 没有 `turn_end_reason`：`_profile_payload.py` 把它作为 agentao 自有字段删除，并有测试锁定。示例分不清以 `max_iterations` 或 `doom_loop` 结束的回合和正常回合。8 次重入上限和 `stop_hook_active` 限制了代价。
- 在 ACP 缺口补上之前，只适用于 CLI 和 `agentao run`。

这个模式还有两个需要改运行时的缺口：

1. **没有回合关联键。** 台账依赖 hook 的触发顺序：`UserPromptSubmit` 必须先于本轮第一个 `PostToolUse`。目前确实如此，但 payload 里没有任何字段表明这一点。上游的 `prompt_id` 正是这个键：每个 prompt 一个 UUID，*"absent until the first user input"*，该 prompt 的所有事件上都相同。G7 给 agentao 留了两个选择："mint a real prompt id, or omit the field"。**第 2 步选择生成它。** 这是上游定义的字段，profile 的输入规则允许发送；`agentao-v1` 下不变。
2. **ACP 不加载 hook，也不把 session id 传给工具 hook**（§2 第 3、4 点）。正是这个缺口会挡住 #737 的报告人。在 ACP 会话里加载插件与项目信任工作（T1–T5）交叉：插件可能来自项目，而 ACP 客户端打开项目时没有 CLI 的确认提示。**第 3 步单独开 issue。**

## 4. 计划

| 步骤 | 改动 | 契约影响 |
|---|---|---|
| 1 | 开发者指南（en + zh）：加一篇"对照工具调用检查声明"的示例，包含 §3 D 的四个 hook 和记录格式、一个最小 Python 脚本、落盘规则和已知限制。在 `examples/` 下加一个示例插件和测试，用真实执行器和 dispatcher 跑若干回合（用例见下）。 | 无 |
| 2 | 为每次用户输入生成 `prompt_id`，在 profile 下发送（范围见下）。同步更新 `_profile_payload.py` 的文档字符串、§5.3 矩阵及其 G7 行。 | profile：一个上游字段变为存在。`agentao-v1`：无。 |
| 3 | 新 issue：*ACP: Load plugin hooks for trusted sessions and propagate session IDs to tool hooks*。验收：`session/new` 和 `session/load` 都加载规则；不受信任的项目不加载项目提供的 hook，用户级 hook 仍然可用；同一会话的工具 hook 与 Stop hook 带相同的 `session_id`；两个并发会话互不看到对方的 id 或规则。 | 另行处理。 |

第 1 步不依赖第 2 步。有了第 2 步，示例的台账改用 `prompt_id` 作键，不再依赖 hook 顺序。

**第 1 步测试用例：**

| 实际执行 | 模型声明 | 预期 |
|---|---|---|
| 未执行检查 | "所有测试都通过了" | 续跑一次 |
| 只执行 `find` | "所有测试都通过了" | 续跑一次 |
| `pytest` 非零退出 | "所有测试都通过了" | 续跑一次 |
| `pytest` 零退出 | "所有测试都通过了" | 不续跑 |

另外检查：正常结束的回合之后台账文件已删除，任何记录都不含 `tool_input`。

**第 2 步中 `prompt_id` 的范围。** 对 Claude Code 2.1.251 的探测显示，它出现在 `UserPromptSubmit`、`PreToolUse`、`PostToolUse`、`Stop` 上，也出现在 `SessionEnd` 上（`hooks-probe-2.1.251.md` §F），首次输入前的 `SessionStart` 上没有。探测没有捕获 `PreCompact` 和 `PostToolUseFailure`。agentao 的默认做法：首次用户输入之后，在每个事件上发送当前 prompt 的 id，包括 `SessionEnd` 和 `PreCompact`。实现前请查上游当前的 hooks 参考文档确认这两个事件。如果 agentao 不发其中某个，就在 §5.3 矩阵里记为有意的差异。

## 5. 第 2 步的测试

- `SessionStart` 上以及首次输入之前的任何事件上都没有 `prompt_id`。
- 首次输入之后，它出现在 `UserPromptSubmit`、本轮每个 `PreToolUse` / `PostToolUse` / `PostToolUseFailure`、以及包括重入在内的每个 `Stop` 上，且值相同。除非第 2 步记录了差异，`PreCompact` 和 `SessionEnd` 上也有。
- 连续两轮的 id 不同。
- 改动前后 `agentao-v1` 的 payload 逐字节相同。
- `/goal` 续跑得到新 id，因为它是一次新的 `chat()` 调用。为后台通知回合写测试前，先确认它是否经过 `run()`。

## 6. 待决问题

- `prompt_id` 是否应与 agentao 自身遥测里的 id 一致，就像上游与 OpenTelemetry `prompt.id` 一致那样？只有 agentao 的 OTel 导出加入 prompt id 时才有意义；否则该字段只在 hook 内使用，文档要写明这一点。
