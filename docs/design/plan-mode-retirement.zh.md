---
status: partial
shipped_in: "0.6.1"
---

# Plan 模式：保留权限模式，退役草稿与审批

**状态：** PR 1、PR 2 和 PR 3 已随 0.6.1 发布，PR 4 留到 0.7.0，尚未实施。撰写于 2026-12-23，同日修订：行为变化全部提前到 0.6.1，0.7.0 只删除公开接口的空壳。
**读者：** agentao 维护者；传入 `plan_session=`、自定义 CLI `agent_factory` 或调用 `to_openai_format(plan_mode=)` 的宿主。
**来源：** 本地评审报告 `agentao-plan-mode-retirement-2026-12-22.zh.md`（不在仓库中）。与报告的差异见 §7。
**基线：** agentao `main@b69586c7`。下文“现在”指这个版本。
**对照件：** `plan-mode-retirement.md`。

## 1. 决定

**保留 `PermissionMode.PLAN` 和 `/plan`，删除草稿、归档和审批。** 用户在对话里审阅方案，退出规划后自行决定何时实施。引擎的 `active_mode` 是“是否在规划”的唯一依据。

| 版本 | PR | 内容 |
|---|---|---|
| 0.6.1 | 1 | 权限判定和确认框（§3） |
| 0.6.1 | 2 | 按引擎判断状态，共用短提示（§4.1–§4.3） |
| 0.6.1 | 3 | 切换命令语义，删除旧流程，开放委派，更新文档（§4.4–§4.7） |
| 0.7.0 | 4 | 删除 0.6.1 留下的接口空壳（§5） |

**行为在 0.6.1 改完，公开接口到 0.7.0 才删。** 0.6.1 是补丁版本，chahua 和 kanban 的依赖范围（`<0.7`）会自动装上它，所以传 `plan_session=` 的宿主代码和现有 CLI 工厂在这一版不能报错。唯一例外是 `PlanController` 和 `build_plan_prompt`，它们在 0.6.1 就删除（§5）。

PR 1 是安全修复，不依赖退役决定，最先合并。PR 2 和 PR 3 必须在同一版本发布。如果发布前的真实模型抽查（§6）不理想，0.6.1 只带 PR 1 发布，PR 2 和 PR 3 移到 0.6.2。

**不做：** 不重建审批，不新增 diff 工具，不开放 `/mode plan`，不把 PLAN 存进项目设置，不动态同步后台子代理的权限，不扩大 `Agentao(permission_mode=)` 接受的模式。

## 2. 问题

**同一个模式名，两套状态。** `/plan` 激活 `PlanSession` 并切换引擎；`agentao run --permission-mode plan`、ACP `session/set_mode` 和 SDK `set_permission_mode("plan")` 只切换引擎。而 `Agentao._plan_mode` 读的是 `PlanSession.is_active`。因此后三个入口拒绝写入，却仍让模型“自主完成任务”。#675 和 #676 也出在这两套状态的配合上。

**两个权限漏洞：**

1. **确认框里的“2”会解除规划限制。** 规划期间，任何询问（例如 `web_fetch`）都提供“本会话全部允许”。按 `2` 后引擎切到 `full-access`，`PlanSession` 仍激活，之后的 `write_file` 会被允许（`agentao/cli/transport.py::confirm_tool_execution`）。
2. **未声明只读的工具可以执行。** PLAN 预设按名称列出规则，没有覆盖 `mcp_*` 和宿主工具。它们会落到用户规则，再落到工具自己的 `requires_confirmation`。受信任、没有标注的 MCP 工具该值为 `False`，结果如下：

| 用户规则 | 引擎结果（PLAN） | 现在的最终判定 |
|---|---|---|
| 无 | 无匹配 | 放行 |
| `allow`（含 `agentao run` 规格里的 `permissions.allow`） | `ALLOW`，`user-rule:<工具>` | 放行 |
| `ask` | `ASK`，`user-rule:<工具>` | 放行 |
| `deny` | `DENY` | 拒绝 |

**保留模式的理由。** `read-only` 拒绝一切 Shell，`plan` 允许 `git diff` 等只读命令，两者不能互换。ACP 对未知的 `modeId` 会回显成功但不改权限，所以删掉枚举值后，旧客户端可能显示正在规划，实际仍可写入。`PermissionMode.PLAN`、宿主事件 schema 和回放格式里的 `"plan"` 全部保留。

**不重建审批的理由。** 维护者本机近 8 个月未使用 `/plan`。这不能代表外部用户，但没有显示出值得投入的需求。

ACP 的 `sessionUpdate: "plan"` 是 `todo_write` 的进度清单，与本文无关，不变。

## 3. PR 1：权限修复（0.6.1）

### 3.1 PLAN 默认拒绝非只读工具

> 在 PLAN 下，非只读工具只有命中 PLAN 预设自身的 `allow` 才放行，其余一律拒绝。只读工具仍走原有规则。

实现在 `agentao/runtime/tool_planning.py::ToolCallPlanner._decide`，位于引擎的 DENY 返回之后、MCP Skills 检查之前：

```python
if (
    is_plan_mode(self._permission_engine)
    and not declares_read_only(tool)
    and not _allowed_by_mode_preset(engine_detail)
):
    return DENY, _synth(PermissionDecision.DENY, "mode-preset:plan")
```

`is_plan_mode`（`agentao/permissions.py`）读取引擎的 `active_mode`。没有引擎时为假；读取抛异常时为真，即限制这次调用，而不中断整轮。

`declares_read_only` 只认 `is_read_only is True`：漏写 `@property` 的宿主工具返回的是绑定方法（真值），属性抛异常也不能中断整轮，两者都按非只读处理。

`_allowed_by_mode_preset` 要求判定为 `ALLOW`，**并且** `reason` 以 `mode-preset:` 开头。这个前缀是 `decide_detail` 已有的稳定格式，用户规则和运行规格的 `allow` 都是 `user-rule:`，所以不需要新字段。只看判定结果会放过用户的 `allow`；只处理“无匹配”会漏掉 `ask`。

- 非只读例外只有：预设允许的 Shell 命令，以及 PR 3 之前的 `plan_save`、`plan_finalize`。
- 放在 `_decide` 而不是预设规则里，因为引擎只知道工具名，不知道 `is_read_only`。
- hook 改写参数后的重新判定也走 `_decide`，自动受同一规则约束。
- 检查放在 MCP Skills 之前，因为该检查只能收紧，不能把 DENY 变成 ASK。
- 子代理持有引擎快照，所以同样受约束。

**行为变化，须写入 CHANGELOG：** 即使用户配置了 `allow`，没有有效只读标注的 MCP 工具和宿主工具在 PLAN 下也不可用。受信任且标注 `readOnlyHint` 的 MCP 工具不受影响。

### 3.2 规划期间不提供会话级授权

`confirm_tool_execution` 用一个布尔值同时决定菜单和按键：规划中或存在 `gate_note` 时，只有“1 仅此一次”和“3 拒绝”。按 `2` 等同未识别的按键，继续等待。进入规划前已有的临时授权在规划期间也不自动确认，这一点现在就成立，由测试固定。

## 4. PR 2 和 PR 3：统一状态，删除旧流程（0.6.1）

### 4.1 引擎是唯一状态

```python
@property
def _plan_mode(self) -> bool:
    return is_plan_mode(self.permission_engine)
```

退出时，CLI 恢复 `cli.current_mode`。规划不会把它改成 `plan`，所以它不能用来判断是否在规划。CLI 只另存一个 `_plan_held_grant`：进入时是否有临时授权，退出后继续有效。

- 进入时若有临时授权，先把 `current_mode` 还原为授权之前的模式。否则它仍是 `full-access`，宿主一旦结束规划，确认框就会被跳过。
- 退出时不读项目保存的模式。同一项目的另一个会话可能保存了更宽的模式，只读会话退出规划后权限反而变宽。
- 宿主直接把引擎切到 PLAN 时，退出同样回到 `current_mode`，仍有效的临时授权随之结束。
- `/mode`、`/clear`、`/new` 和 `/sessions resume` 会结束留存的授权，即使宿主已先结束规划。
- PLAN 永远不是恢复目标。

PR 2 把退出时要恢复的内容从 `PlanSession` 移到 CLI（`agentao/cli/plan_mode.py`）。留在 `PlanSession` 的草稿和审批状态已由 PR 3 删除。所有用 `_plan_session` 判断是否在规划的 CLI 位置一起迁移：

| 位置 | 应保持的行为 |
|---|---|
| `cli/commands/permission.py`（`/mode`） | 规划中拒绝切换。提示改为“用 `/plan` 退出” |
| `cli/commands/goal.py` | 规划中拒绝启动目标。提示同上 |
| `cli/transport.py`（确认框） | §3.2 的条件改读引擎 |
| `cli/input_loop.py`（输入提示、状态栏、后台唤醒） | 显示 `plan`；规划中不自动唤醒 |
| `cli/commands/reset.py`（`/new`、`/clear`） | 清除临时授权（包括留存的），回到 `workspace-write` |
| `cli/commands/sessions.py`（`/sessions resume`） | 仍处于 PLAN；结束临时授权（包括留存的），退出时不得复活 |

### 4.2 共用短提示

```text
You are in plan mode.
Research the task and propose an approach.
Use tools only to inspect and verify information.
The shell accepts one simple read-only command per call, for example `git --no-pager diff`, `ls` or `grep`. It denies pipes, `&&`, quotes, redirection, globs, and commands that run programs or tests.
List unresolved decisions as open questions in the proposal.
Do not implement changes. Stop when the proposal is ready for review.
```

- 放在现有位置，即易变尾部的 `plan_prompt` 段（`builder.py::_build_volatile_sections`）。尾部按请求重建，不写入历史。
- 引擎处于 PLAN 时，去掉执行协议第 3 步（`agentao/prompts/sections.py::build_execution_protocol_section`）和待办列表末尾（`builder.py::_todos_block`）中的 `todo_write` 指令，因为 PLAN 拒绝它。已有待办仍显示。这不会增加缓存失效：切换 PLAN 时，操作指南段本来就会改变稳定前缀。
- `build_operational_guidelines(plan_mode=)` 已有的规划分支继续使用，但“ask the user or list the open questions”改为只列出未决问题。
- **所有入口用同一份文本，不区分能否交互。** `agentao run` 中调用 `ask_user` 会以 `interaction_required` 结束整次运行，而运行时没有“能否交互”的统一信号。把未决事项写进方案在两种情况下都成立，交互用户可以直接在下一条消息里回答。`ask_user` 仍可用，通用的“何时询问用户”规则不变。

### 4.3 轮次中途切换

系统提示和工具列表在轮次开始时构建，尾部按请求重建。宿主若在轮次中途切换到 PLAN，权限和短提示从下一次请求起生效，稳定前缀要到下一轮才更新。权限判定始终读取当前引擎，所以这只影响措辞，不影响安全。不为此重建前缀。

### 4.4 `/plan` 命令

| 输入 | 行为 |
|---|---|
| `/plan`，不在规划中 | 进入规划 |
| `/plan`，在规划中 | 退出，恢复之前的模式，**不**开始实施 |
| `/plan show`、`implement`、`clear`、`history` | 提示子命令已移除、权限未变 |
| `/plan <其他>` | 只提示用法 |

**只有不带参数的 `/plan` 能切换模式。** 第二次输入在 0.6.0 中只是查看状态，从 0.6.1 起可能恢复写权限，而且没有经过一个版本的预告。所以这项变化放在发布说明开头，退出时也必须醒目显示实际恢复的模式，以及仍有效的临时授权：

```text
> /plan
Plan mode OFF. Permission mode: workspace-write (file writes allowed)
```

进入前为 `read-only` 的会话，退出后仍为 `read-only`。现在的审批会自动把它提升到 `workspace-write`，这个行为随审批一起删除。

### 4.5 删除内容（PR 3）

- `PlanController`、`build_plan_prompt`、`agentao/tools/plan.py`，以及 `plan_save`、`plan_finalize` 在预设中的规则。
- `cli/input_loop.py` 中的自动存稿和 `_handle_plan_approval`，原因标签 `cli-plan-implement` 不再产生。
- CLI 对工厂返回值的 `PlanSession` 身份校验。
- `ToolRegistry._PLAN_ONLY_TOOLS`、`TOOL_ORIGINS` 中的 `"plan"`，以及 hook 别名 `PlanSave`、`PlanFinalize`。两个工具名不再保留，宿主可以使用。`agentao/agent.py` 和 `agentao/tooling/registry.py` 中读取 `_PLAN_ONLY_TOOLS` 的保留名校验和注释一并清理；`mcp_` 前缀仍保留。
- 帮助、补全和指南中的旧子命令。

**保留：**

- 接口空壳，到 0.7.0 删除（§5）。
- 磁盘上的 `.agentao/plan.md` 和 `.agentao/plan-history/`，不迁移、不删除。
- ACP 的工具类型映射中这两个名称，以及回放对 `cli-plan-implement` 的显示。旧会话和旧回放仍含有它们。
- hook 载荷中的权限模式映射 `plan → plan`。

### 4.6 允许委派只读调查

删除旧提示中的禁止委派，以及 PLAN 下隐藏子代理目录的分支。子代理通过引擎快照继承 PLAN，因此 §3.1 的限制和 §4.2 的提示无需额外状态即可生效。这是新增行为，在 CHANGELOG 中单列。

**边界：** 子代理的权限在取得引擎快照时确定，之后不变。进入规划前已取得可写快照的后台子代理仍可能写文件；规划期间取得快照的子代理，在用户退出规划后仍受限。指南写明这一点，不承诺“规划期间项目零写入”。

### 4.7 文档

重写 `developer-guide/{en,zh}/cli/4-plan-mode.md`：

- 新的 `/plan` 用法，以及旧子命令已移除。
- 部分只读 Shell 命令可用；网络访问可能询问。
- 删去不存在的 `agent.enter_plan_mode()`、`exit_plan_mode()`、`show_plan()`。
- 后台子代理的边界（§4.6）。

CHANGELOG 分别列出：MCP 和宿主工具在 PLAN 下的限制（§3.1）、`/plan` 的新语义、删除的工具和子命令、`run`、ACP 和 SDK 在 PLAN 下的提示变化、委派、弃用的接口（§5）。

## 5. 接口：0.6.1 留空壳，0.7.0 删除

| 接口 | 0.6.1 | 0.7.0 | 迁移方式 |
|---|---|---|---|
| `Agentao(plan_session=)`、`build_from_environment(plan_session=)` | 接受但忽略；非 `None` 时发 `DeprecationWarning` | 删除，传入报 `TypeError` | 不再传。用 `agent.set_permission_mode("plan")` 进入规划 |
| CLI `agent_factory` 收到的 `plan_session` | 仍传入，值固定为 `None`，不再校验 | 不再传入 | 工厂用 `**kwargs` 接收并原样转发，同一份代码可用于两个版本 |
| `agentao.plan` 的 `PlanSession`、`PlanPhase` | 保留，不再影响运行时 | 删除整个包 | 无替代 |
| `agentao.plan` 的 `PlanController`、`build_plan_prompt` | 删除 | — | 无替代的草稿或审批 API |
| `ToolRegistry.to_openai_format(plan_mode=)` | 保留关键字，忽略其值 | 同左 | 无需改动 |
| `ActivePermissions.mode`、ACP `modeId`、`PermissionMode.PLAN` | 不变 | 不变 | 无需改动 |

- **CLI 传 `None`，所以警告只会出现在宿主自己传值时。** 若 CLI 继续传真实对象，用户看到警告也无法消除。
- **忽略已激活的 `PlanSession` 不会放宽权限。** 它过去只改变提示词和工具列表，权限一直由引擎决定。警告文字要写明改用 `set_permission_mode("plan")`。
- **`PlanController` 和 `build_plan_prompt` 在 0.6.1 就删除**，因为它们依附的流程已不存在，空壳只会让调用者误以为草稿仍会保存。它们没有写进开发者指南；相邻项目中只有 dstation 的提示词测量脚本用到后者。

`plan_mode=` 必须保留，因为 guanlan 的 `_context_stats` 正在传它，并捕获所有异常。直接删除不会报错，但上下文统计会悄悄漏算系统提示和工具。chahua 只引用 `PermissionMode.PLAN`，不受影响。dstation 的那几个脚本在测量 0.6.1 时需要调整。

## 6. 测试

**PR 1**

| 场景 | 预期 |
|---|---|
| PLAN，非只读 MCP 和宿主工具：无规则、用户 `allow`、`ask`、`deny`、运行规格 `allow` | 全部拒绝，工具不执行 |
| PLAN，受信任且标注只读的 MCP 工具 | 与现在相同 |
| PLAN，`read_file`、`ask_user` | 放行 |
| PLAN，`todo_write` | 拒绝，尽管它是只读工具 |
| PLAN，`web_fetch` 普通域名、`web_search` | 询问；`web_fetch` 的域名允许和拒绝规则不变 |
| PLAN，`git diff HEAD`、`plan_save`、`plan_finalize` | 放行 |
| PLAN，用户规则允许 `make` | 拒绝 |
| 规划中确认框按 `2`，随后调用 `write_file` | 不提权，写入被拒绝；菜单不显示 `2` |
| 进入规划前已有临时授权 | 规划中仍询问 |
| 其他模式 | 判定不变 |

**PR 2**

- CLI、`run`、ACP 和 SDK 切到 PLAN 后，请求都不含自主执行指令。四个入口都含短提示（CLI 从 PR 3 起）。
- PLAN 下的提示词不含 `todo_write` 指令。无引擎时 `_plan_mode` 为假。
- §4.1 表格中每个位置各有一条测试。另测：规划中 `/sessions resume` 后退出，临时授权不复活；由宿主而非 `/plan` 切换引擎时的退出。

**PR 3**

- 分别从 PLAN 和普通模式输入每个旧子命令和未知参数：模式不变，不调用模型，不改动旧文件。
- 从三种模式进入再退出，各自恢复；进入前有临时授权时也恢复正确。
- `to_openai_format()` 省略参数、传真、传假时结果一致。
- 前台和后台子代理在 PLAN 下都收到短提示，能读，不能写。
- `Agentao(plan_session=PlanSession())` 能构造，并发出一次 `DeprecationWarning`；传 `None` 或省略时不发。默认 CLI 启动不发。
- 显式声明 `plan_session` 参数的旧工厂，以及使用 `**kwargs` 的工厂，都能启动 CLI。
- 加载含 `plan_save` 调用的旧会话和旧回放仍正常。

**PR 4（0.7.0）**

- 传 `plan_session=` 报 `TypeError`，`import agentao.plan` 失败，使用 `**kwargs` 的工厂无需改动。

**发布前用真实模型抽查**：在 CLI 和 `agentao run` 中各做几个“只要方案”的任务，确认模型给出方案后停止，且 `run` 不以 `interaction_required` 结束。单元测试无法证明短提示足够有效。若效果不足，先修改文字，不恢复审批。

**抽查结果，2026-12-23**（DeepSeek Flash 和 Gemini，4 个任务，没有一次改动文件）：

| `agentao run --permission-mode plan` | 给出方案并正常结束 |
|---|---|
| 退役之前（`b69586c7`） | 2/16 |
| PR 3，短提示不含 shell 说明 | 1/16 |
| 加上 shell 说明，并放行 `git --no-pager` | 31/32 |

- 失败都是 shell 调用被拒：模型会串联命令（`python3 --version && git log`），或使用 `git --no-pager log`，而后者正是我们自己的 shell 说明要求的写法。在 `agentao run` 中，一次拒绝就以退出码 `3` 结束运行。
- 改动之前，CLI 的 4 次会话都在给出方案后停止。命令被拒后，模型会改用其他工具继续。
- 因此短提示写明 shell 的限制，只读 shell 列表也接受在 git 子命令前加 `--no-pager`。

## 7. 与评审报告的差异

- **提示词。** 报告让交互入口询问未决事项，并要求测试交互和非交互两种提示。本文改为所有入口都把未决事项写进方案，省去检测能否交互的机制（§4.2）。
- **删除范围。** 补上来源标签、保留工具名、hook 别名，以及为旧会话和旧回放保留的映射（§4.5）。
- **发布顺序。** 报告在 0.6.1 预告，在 0.7.0 改行为。本文在 0.6.1 改行为，只把公开接口的删除留到 0.7.0（§1、§5）。代价是 `/plan` 的变化没有预告期；好处是不必为即将删除的草稿流程修指南，也不必让两套状态多留一个版本。
- **接口空壳、`DeprecationWarning` 和工厂兼容写法。** 报告只要求预告（§5）。
- **轮次中途切换。** 报告没有涉及（§4.3）。

## 8. 重新考虑的条件

如果用户反映缺少计划存稿或一键批准，优先考虑让用户要求模型在退出规划后把方案写入文件，或做成插件。只有多名用户说明这两种方式不够用时，才重新讨论内置审批。
