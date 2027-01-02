---
status: proposal
---

# 交互式 CLI：审批范围、终端输出与运行反馈

**状态：** 已实施，尚未发布。六个 PR 都以 0.6.5 为目标（§12）。撰写于 2027-01-01。
**读者：** agentao 维护者；用 `agent_factory` 嵌入 `AgentaoCLI`，或直接使用 `ACPManager` 的宿主。
**来源：** 本地评审报告 `agentao-cli-ui-improvement-lean.zh.md`（不在仓库中）。与它的差异见 §11。同日按一次设计评审修订。
**基线：** agentao `main@90b76f4e`。下文“现在”指这个版本。
**对照件：** `cli-ui-improvements.md`。

## 1. 决定

**保留 Rich、prompt_toolkit 和终端原生滚动，分六个 PR 改进。** 先让审批说的和做的一致，再保证终端输出不崩溃、不失真，最后改善反馈和输入。

| PR | 内容 | 章节 |
|---|---|---|
| 1 | `Esc` 立即生效；ACP 审批只发送用户选中的选项 | §3 |
| 2 | 防崩溃、终端净化、纯文本流的状态、单独的 `/` | §4 |
| 3 | 本地审批：`replace` 显示 diff，full-access 二次确认 | §5 |
| 4 | 状态显示：上下文用量、思考等级、权限模式、迭代菜单 | §6 |
| 5 | 运行反馈：统一的状态行、任务清单、窄屏底栏 | §7 |
| 6 | 帮助、补全与会话选择 | §8 |

PR 1 和 PR 2 是缺陷修复，互不依赖，可以进最近的补丁版本。PR 3 依赖 PR 1 的读键函数（§3.1），PR 5 依赖 PR 2 的流状态（§4.3）。其余 PR 互相独立，按表中顺序合并即可。发布版本见 §12。

**本轮不做**，原因见 §9：流式 Markdown、拒绝并说明、按范围的会话授权、运行中输入、全屏界面。

## 2. 问题

标“复现”的由探针脚本运行真实代码得到，标“读码”的来自源码。

| # | 现在的行为 | 位置 | 依据 |
|---|---|---|---|
| 1 | ACP 服务端只提供 `allow_always` 时，按 `1` 显示 “Approved (once)”，发送的却是长期许可 | `cli/commands_ext/acp.py::_handle_inline_interaction` | 复现 |
| 2 | 服务端没有给出匹配的选项时，客户端发送对方没提供过的 ID，例如 `reject_once` | `acp_client/manager/interactions.py` | 复现 |
| 3 | 错误文本含 `[/…]` 时，`run_loop` 的异常处理自己抛出 `MarkupError`，CLI 退出。输入 `/[/x]` 即可触发 | `cli/input_loop.py::run_loop` | 复现 |
| 4 | shell 输出里的 `ESC c`（重置终端）和 OSC 序列的开头到达终端 | `cli/display.py::_strip_ansi` | 复现 |
| 5 | 关闭 Markdown 后，模型文本未经净化直接写入终端 | `cli/transport.py::on_llm_text` | 读码 |
| 6 | 关闭 Markdown 后，首段正文出现，本回合就不再有 spinner | 同上 | 复现 |
| 7 | 删除 `-- old` 这样的行时，diff 把它当成文件头，`+N −M` 也漏算 | `cli/display.py::_render_replace_diff`、`_diff_stats` | 复现 |
| 8 | 状态栏只在 `openai-completions` 下显示思考等级 | `cli/input_loop.py::get_status_toolbar` | 复现 |
| 9 | `/sessions resume` 后，`ctx %` 是上一个会话的值 | `cli/commands/sessions.py::resume_session` | 读码 |
| 10 | 迭代上限菜单是中文，并写死 “100 次” | `cli/transport.py::on_max_iterations` | 读码 |
| 11 | 在 macOS 和 Linux 上，单按 `Esc` 没有反应：`readchar` 继续等下一个字符，并把它并入转义序列，所以随后的 `3` 也被吞掉 | 所有调用 `readchar.readkey()` 的菜单 | 复现（PTY） |
| 12 | 同一会话有两个文件时，`/export` 按旧文件名查找，导出的却是新文件的内容 | `cli/commands/export.py::_saved_session` | 复现 |

## 3. PR 1：ACP 审批

### 3.1 统一的读键函数

新增 `cli/_keys.py::read_key()`，代替 `agentao/cli` 中全部 7 处 `readchar.readkey()`：ACP 审批、工具确认、迭代上限、`/goal`、`/replay`、`/sessions delete all` 和技能提炼反馈。

- **POSIX：** 读到 `Esc` 后最多再等 0.1 秒。没有后续字节就返回 `Esc`，否则读完整个序列并作为一个键返回，方向键因此不会被当成 `Esc`。序列若在慢速连接上隔得更久才到，会被当成 `Esc`，结果是拒绝，方向安全。
- **Windows：** 仍用 `readchar`，它在那里不会等待。
- `Ctrl+C` 仍然抛出 `KeyboardInterrupt`。
- **读键前丢弃已输入的字符**（`TCSAFLUSH`），与 `readchar` 相同。否则用户在运行中敲的 `1` 会批准随后弹出的请求。

不用 prompt_toolkit 的输入层：它能区分 `Esc`，但切换终端模式时用 `TCSANOW`，会保留提前输入的字符。探针中，上述 POSIX 做法对 `Esc`、方向键、分两段到达的方向键、`Ctrl+C`、中文和提前输入的 `1` 都正确。

### 3.2 菜单由服务端的选项生成

菜单只列出服务端提供的选项，每个选项绑定一个按键，按键对应唯一的 `optionId`：

1. 四种标准 `kind` 中，每种的第一个选项使用固定键：`1` = `allow_once`，`2` = `allow_always`，`3` = `reject_once`，`4` = `reject_always`。
2. 其余选项（缺少 `kind`、未知 `kind`、同类的第二个）依次使用 `5` 到 `9`。
3. 没有 ID 的选项不显示。超出 `9` 的选项不可选，菜单要说明还有几个。
4. 同一个 `optionId` 出现多次时，这些选项都不可选，菜单要说明原因。发送这个 ID 时，客户端无法知道服务端会按哪一个处理。

没有提供的标准选项不占行，按它的键没有反应。这样固定键的含义不变，`1` 永远不会变成长期许可。

每行先显示客户端按 `kind` 写出的效果，再显示服务端给的名称。客户端的文字在前，因为服务端可以给长期许可取名 `Yes, once`。名称只占一行，规则见 §3.5。没有可识别的 `kind` 时显示 `Scope not stated`，不猜测。

```text
Permission request from 'reviewer' (remote)
      Run command
      command: make release

  2  Allow all future calls, as the server decides — Allow always
  3  Reject this call — Reject

Esc  Reject this call
```

远端的长期许可由服务端记录和解释，与本地的 `full-access` 无关，文案不得混用。

### 3.3 `Esc` 与 `Ctrl+C`

`Esc` 永远不选长期选项：

- 有可选的 `reject_once` 时，发送它，菜单显示 `Esc  Reject this call`。
- 否则发送 ACP 的 `{"outcome": {"outcome": "cancelled"}}`，菜单显示 `Esc  Cancel the request`。没有任何选项的请求也走这条路。

读键时 `Ctrl+C` 会抛 `KeyboardInterrupt`，不会返回按键，所以现有的 `CTRL_C` 分支从不执行。两条路径分别处理：

| 场景 | 现在 | 改后 |
|---|---|---|
| `/acp send` 进行中 | 取消整个回合，不应答这次请求 | 先应答 `cancelled`，再取消回合 |
| 空闲时的收件箱 | 请求仍待处理，菜单再次弹出 | 应答 `cancelled`，回到输入 |

### 3.4 新增 `ACPManager.answer_permission`

```python
def answer_permission(self, name: str, request_id: str, option_id: str | None) -> bool
```

- 请求不存在、已了结或属于另一个服务器时，返回 `False`，与 `approve_interaction` 相同。
- 发出请求的服务器进程已停止或重启时，也返回 `False`：请求就此了结，什么也不发送。
- 请求不是权限请求时，抛 `ValueError`。
- `option_id` 必须恰好对应该请求的一个选项。不存在或重复时抛 `ValueError`。
- `None` 发送 `cancelled`。
- 以上检查都在发送之前，失败时什么也不发送，请求保持待处理。已在本地了结时返回 `True`。

CLI 改用它。`approve_interaction` 和 `reject_interaction` 保持原样，因为宿主可能依赖其回退行为；它们的 docstring 要说明会回退。非交互策略（`accept_all` / `reject_all`）也不变。

只在 CLI 里改不够：现有的两个方法都不能发送 `cancelled`，也不能指定选项 ID。

**回显。** 先调用，再按选中的选项回显，例如 `Answered: Reject this call — Reject`。返回 `False` 时显示 `This request is no longer pending.`。发送失败目前只记日志，所以文案不得声称服务端已收到。

### 3.5 显示完整请求，且不能伪造菜单

参数值和文本内容完整显示，取消 6 个参数、80 字符和 2 段内容的上限。选项放在内容之后，长内容不会把它顶出屏幕。

所有服务端文本先经过 `sanitize_terminal_text`，再以 `rich.text.Text` 打印。但该函数有意保留换行和制表符，所以还要限制布局，否则一个多行的选项名就能画出假的菜单行：

- **单行字段**（服务名、标题、`kind`、参数名、选项名）：空白合并为一个空格。选项名超过该行剩余宽度时用 `…` 截断，不折行。
- **多行字段**（参数值、文本内容）：每一行都缩进，包括自动折行产生的行。菜单行从不使用这个缩进。

## 4. PR 2：终端输出

### 4.1 一个纯文本出口

在 `cli/_globals.py` 增加 `plain_text(value, style)`：先经过 `sanitize_terminal_text`，并替换终端无法编码的半个 emoji，再返回 `rich.text.Text`，所以不解析标记。

**第一批使用它的地方：** `run_loop` 的未知命令和两个异常分支、`confirm_tool_execution` 的错误行、`resume_session`、`/model` 的列表错误、`/todos` 的正文、`commands_ext/acp.py` 中的错误和服务端文本、纯文本模式的最终回答。

`agentao/cli` 里还有几十处直接插值的打印。**它们不在本 PR 范围内**：`run_loop` 的异常处理修好以后，别处的 `MarkupError` 只会显示成一条错误，不再让 CLI 退出。

Markdown 的最终回答和中断残片先净化，再交给 `Markdown`。`/copy`、历史和日志保留原文。

### 4.2 shell 输出

`_OutputBuffer.render` 先去掉完整的转义序列，再对每行调用 `sanitize_terminal_text`。正则增加 OSC 序列（到 `BEL` 或 `ESC \` 为止），否则净化后会留下 `]0;title` 这样的残字。`\r` 的覆盖处理在此之前完成，保持不变。

截断时另存的完整输出文件不变。

### 4.3 纯文本流的状态

`_streaming_started` 现在同时表示“当前行未结束”和“最终回答已显示”。工具启动前若只把它重置，回合可能把同一句话打印两遍：模型说一句话并调用工具，随后到达迭代上限，`chat()` 返回的就是那句已经流过的话（已复现）。

改为两个状态，放在每回合新建一次的 `cli/plain_stream.py::PlainStream` 里：

| 状态 | 含义 | 何时改变 |
|---|---|---|
| `line_open` | 光标停在流式正文的行尾 | `LLM_TEXT` 打开；下面的 `close_stream` 关闭 |
| `_shown` | 最近一次模型调用已显示的正文 | 一次调用的首个 `LLM_TEXT` 重新开始；`LLM_CALL_COMPLETED` 标记调用结束 |

**`close_stream`** 输出净化器暂存的尾部，换行，关闭该行。`emit_event` 在处理除 `LLM_TEXT`、`LLM_RETRY` 和空白推理以外的任何事件前调用它，回合结束时再调用一次。这样 hook 通知、推理文本、审批和工具标题都会另起一行，不必逐个列举事件。

`LLM_RETRY` 丢弃暂存的尾部。重试只发生在正文尚未显示时，没有需要结束的行。

**回合结束时**比较 `chat()` 的返回值与 `_shown`，两者先做相同的净化并去掉首尾空白：

- 相同：不再打印。
- 返回值以已显示的正文开头，并且后面是空白：只打印剩余部分。要求空白，是因为把 `No` 改写成 `Notable` 也以它开头。
- 其他情况（Stop hook 改写、中断提示、错误）：打印完整的返回值。

第三种情况也修正了一个遗漏：现在只要流过正文，`[Interrupted by user]` 和被改写的回答就不会显示。

每次模型调用使用一个 `StreamTextSanitizer`，输出再经过 `sanitize_terminal_text`。前者处理跨片段的 emoji 标签序列，后者去掉控制字符，两者不能互相代替。

`on_llm_text` 只停止 spinner，不再把 `current_status` 设为 `None`，所以工具运行时 spinner 会恢复。

### 4.4 单独的 `/`

单独的 `/` 显示一行提示，不调用模型。其他以 `/` 开头的输入仍是斜杠命令。

## 5. PR 3：本地审批

### 5.1 `replace` 显示为 diff

审批框用 diff 代替 `old_text` 和 `new_text`，其余参数照常全部列出。

- diff 包含全部行，不折叠上下文。审批时不能省略将要执行的内容。
- 标题是 `Proposed replacement`，并注明 `first match` 或 `all matches`。工具的匹配规则可能与字面文本不同，所以它是提案，不是执行结果。
- 超出终端宽度的行，续行以 `↪` 开头，避免把折行文本误认成另一行 diff。
- 行内的控制字符不输出，并在下一行注明个数。
- 结尾换行不同要标出；回车符显示为 `␍`，但全部行都用 CRLF 时，行尾的回车符不显示。diff 为空时，退回显示两个参数的原文。

其他工具仍显示完整参数。

### 5.2 diff 的行类型

`_render_replace_diff` 和 `_diff_stats` 共用一个函数，返回 `(类型, 文本)` 列表。`difflib.unified_diff` 的前两行固定是文件头，其余行按首字符分类，不再用 `---` / `+++` 前缀判断。

### 5.3 full-access 二次确认

按 `2` 后先显示范围，再等一次按键：

```text
Give full access for this session?
Tools that normally ask will run without asking. Mandatory checks still apply.
End it with /mode workspace-write.
y  Allow this call and grant it    Esc  Reject this call    other keys  Back
```

| 按键 | 结果 |
|---|---|
| `y` / `Y` | 放行本次调用，并切换到 full-access |
| `Esc`、`Ctrl+C`、读取失败 | 拒绝本次调用，权限不变 |
| 其他键，包括再按 `2` | 回到菜单，权限不变，调用仍待决定 |

第二行不说“所有工具都不再询问”，因为 MCP Skills 门控仍会询问。第三行写授权前的模式，即 `_pre_grant_mode` 将要记录的值。不带参数的 `/mode` 只显示模式，不结束授权，所以不能只写 `/mode`。

误按返回菜单，而不是拒绝。否则模型会收到一次用户并未做出的拒绝。

plan 模式和 MCP Skills 门控下仍然不提供 `2`。授权继续经过 `apply_permission_mode(cause="cli-allow-all")`。

## 6. PR 4：状态显示

- **上下文用量。** 新增 `refresh_ctx_pct(cli)`，在回合结束、`SessionStart` hook 之后（启动、`/clear`、恢复会话）、`/context limit`、切换模型或 provider 之后调用。`/compact` 沿用自己算出的值。估算失败时显示 `ctx —`。颜色使用 `ContextManager` 的两个压缩阈值，与 `/context` 一致。
- **思考等级** 使用 `llm/thinking.py::sent_thinking`，三种协议都显示实际发送的值。
- **权限模式。** 输入提示、底栏、`/mode` 和 `/status` 都读引擎的 `active_mode`。规划时 `/mode` 显示 `plan`，并说明退出后恢复的模式。`current_mode` 的含义不变，仍是“要回到的模式”。
- **迭代菜单** 改为英文，使用传入的 `max_iterations`，例如 `Continue for up to 7 more iterations`。默认指令也改为英文 `Continue`。

## 7. PR 5：运行反馈

### 7.1 一个状态行

用一个 Rich renderable 代替每个工具的 `threading.Timer`，做法与 `commands/compact.py::_CompactingStatus` 相同：每次刷新时自己计算耗时。

```text
⠋ Thinking… 12s · Ctrl+C to interrupt
⠙ Writing… 14s · Ctrl+C to interrupt
⠹ $ pytest tests/ · 8s · 12 passed
```

- `Thinking` 和 `Writing` 显示整个回合的耗时，工具显示自己的耗时。Markdown 模式收到首段正文时切换到 `Writing`，正文仍在最后整段渲染。
- 多个工具并行时，显示最早启动且仍在运行的一个，加上 `+N more`。子 Agent 的工具运行时，不计入它的 `agent_*` 工具：后者总是先开始，会一直挡住实际的工作。
- shell 命令显示最后一个非空行。`_OutputBuffer.feed` 顺便记录它，刷新时不读取整个缓冲区。该行要净化并按显示宽度截断。
- 确认、提问、推理文本和流式正文期间停止重绘。自动压缩仍使用自己的状态行，结束后交还。

### 7.2 回合小结

回合超过 10 秒时，结尾显示一行：

| `agent.last_turn` | 显示 |
|---|---|
| `status` 是 `ok`，且没有 `incomplete_reason` | `Done · 26s · 4 tool calls` |
| 其他 `TurnOutcome` | `Stopped · 26s · <原因>`，原因取 `incomplete_reason`，没有时取 `status` |
| 不是 `TurnOutcome`，或仍是回合开始前的那个对象 | `26s`，不说结果 |

第三行是必需的：`last_turn` 不在 `agent_factory` 的契约里（`cli/app.py::_REQUIRED_AGENT_ATTRS`）。要检查类型，不能只检查属性是否存在。`tool_count` 是模型发出的调用数，包含被拒绝的调用。

### 7.3 任务清单

主会话的 `todo_write` 成功后显示清单，与 `/todos` 共用渲染函数。超过 10 项时显示进行中的项、完成计数和 `/todos` 提示。不显示子 Agent 的清单：它的事件带有 `child_task_id`。不能靠 `[name n/max]` 标签区分，因为 `TOOL_COMPLETE` 不带这个标签。

### 7.4 底栏宽度

分隔线按终端宽度生成，不再固定 300 列。内容放不下时，先缩写后台 Agent 和 ACP 请求（`bg 3`、`ACP 1`），再从末尾开始省略，保留顺序是：权限模式、待处理的 ACP 请求、上下文用量、后台 Agent、模型、目录。按显示列宽计算，中文字符占两列。

## 8. PR 6：帮助、补全与会话

- **帮助。** `/help` 显示分组简表，80 列下不超过 16 行。`/help <命令>` 显示该命令的说明，`/help all` 显示完整参考。`CLI_HELP_TEXT` 保留，因为 `cli_help` 工具要用。
- **补全。** 一级命令带一行说明，补上 `/mcp login`、`/mcp logout`、`/mcp resources`。`/sessions resume` 和 `/skills activate` 补全参数值，只用本地数据。`/model` 只用已取得的列表，按键不触发网络请求。光标后的草稿保持不变。
- **会话选择器。** 交互终端中，`/sessions` 打开可筛选的列表，结构参照 `cli/skills_picker.py`。`/sessions list` 和非终端环境仍输出文本。
- **会话匹配。** `/sessions resume`、`/export` 和 `/sessions clone` 共用一个纯函数，输入是未去重的列表，依次尝试：
  1. 完整会话 ID，取最新文件。
  2. 完整文件名（不含扩展名），取该文件，即使同一会话有更新的文件。
  3. 前缀。对匹配到的文件按会话 ID 去重，保留最新的。剩下多个会话时，列出候选，不切换。

  去重只能放在最后，否则第 2 步找不到旧文件。前两步与 `embedding/sessions.py::_resolve_session_file` 一致。
- **读取匹配到的文件。** `/export` 现在用会话 ID 再查一次，因此读到最新文件。改为用匹配结果的文件名读取。

**行为变化：** `/sessions resume ab` 和 `agentao --resume ab` 现在取最新的匹配，改后会报歧义。启动时报歧义后开始新会话，与其他恢复失败一致。ACP 的 `--acp --resume` 使用另一个解析函数，不变。

## 9. 本轮不做

| 项目 | 原因 |
|---|---|
| 流式 Markdown | 收益最大，但需要单独设计。Stop hook 可以改写回答，已写入滚动记录的内容收不回来；表格和代码围栏也要暂缓输出。`Writing…` 先解决“没有反馈” |
| 拒绝并说明 | 要把说明送进工具结果，涉及 transport 接口，不只是界面 |
| 按范围的会话授权 | 属于权限语义：范围、撤销、与 hook 改写和门控的关系都要先定 |
| 运行中输入或排队 | 输入框要与输出并存，还会和单键审批争用键盘 |
| 全屏界面 | 失去终端原生的滚动和复制，收益不抵重写成本 |
| 以路径开头的消息直接交给模型 | 要看首段目录是否存在，同一输入在不同机器上结果不同，也会让拼错的命令发给模型。有实际需求时再设计 |
| 提示音、OSC 52 复制、Git 分支 | 可独立加入，不影响本设计 |

## 10. 测试与交付

每个 PR 的回归用例要先在基线上失败，再证明修复。

| PR | 必须覆盖 |
|---|---|
| 1 | 在真实 PTY 中运行 `read_key`（Windows 上跳过）：单独的 `Esc`、方向键、`Ctrl+C`、提前输入的 `1`；只模拟返回值发现不了这个缺陷。菜单：只有 `allow_always`、只有 `allow_once`、只有 `reject_always`、无选项、无 `kind`、同类两个选项、非标准 ID；每项断言菜单、按键和发出的 JSON 一致。`Ctrl+C` 用抛出 `KeyboardInterrupt` 模拟，不能返回 `"\x03"`。第七个参数可见。多行的选项名只占一行，多行参数每行都缩进。重复 ID、已了结的请求、错误的服务器、非权限请求都不发送任何内容 |
| 2 | 依次输入 `/[/x]`、`/`、`/status`、`/exit`，正常退出。异常及其 `cause` 含 `[/tmp/x]`。shell 输出含 `ESC c`、OSC 52 和标题序列。纯文本模式：正文 → 工具 → 迭代上限，正文只出现一次；正文 → hook 通知另起一行；中断提示可见；跨片段的旗帜 emoji 完整 |
| 3 | 删除 `-- old`、增加 `++ new` 的颜色和计数。`2` 后接 `y`、`2`、`n`、`Esc`、`Ctrl+C`，断言返回值和权限模式。固定返回 `"2"` 的用例要改为有限的按键序列，见表下 |
| 4 | 三种协议的思考等级。恢复会话后的用量包含 hook 追加的内容。恢复失败时不变。预算为 7 的菜单 |
| 5 | 宿主没有 `last_turn`，或它没有更新。48、60、80、120 列和中文内容。并行工具、子 Agent、审批暂停、压缩、`Ctrl+C` 之后没有残留的状态行 |
| 6 | `abc` 与 `abcdef`：`abc` 精确匹配，`ab` 报歧义，`abcd` 唯一。同一会话的两个文件不算歧义；用旧文件名时，恢复、`/export` 和 `/sessions clone` 都取旧文件。恢复只触发一次生命周期事件 |

**现有测试。** PR 1 之后，约 12 个测试文件中对 `readchar.readkey` 的替换要改为 `read_key`。PR 3 之后，在工具确认中固定返回 `"2"` 的用例会一直循环，要改为 `["2", "y"]` 这样的序列。它们在 `tests/test_menu_confirmation.py`、`tests/test_readchar_confirmation.py`、`tests/test_permission_mode_events.py`、`tests/cli/test_plan_mode_state.py`、`tests/cli/test_session_diagnostics.py` 和 `tests/cli/test_resume_ends_session_grant.py`。

**影响范围。** `agentao run`、`-p` 和 ACP stdio 的输出不得变化。

**文档。** 每个 PR 更新 `CHANGELOG.md` 的 `[Unreleased]`，并同时更新中英文开发者指南：PR 1 改 `cli/8-mcp-acp-plugins.md`，PR 3 改 `cli/3-permissions-modes.md`，PR 4 改 `cli/7-context-status.md`，PR 6 改 `cli/11-sessions-agents.md` 和 `cli/12-non-interactive.md`。§3.4 的新方法、§5.3 的二次确认和 §8 的歧义规则要写进 CHANGELOG。

## 11. 与评审报告的差异

| 报告 | 本设计 | 原因 |
|---|---|---|
| ACP 修复放在第二个 PR，与状态显示合并 | 单独成为 PR 1 | 它会扩大用户的授权，应最先发布 |
| 未提 `Esc` 卡住 | 新增读键函数，放进 PR 1 | 不修它，审批中的 `Esc` 规则无法生效 |
| 改动限定在 `agentao/cli/` | 给 `ACPManager` 增加一个方法 | 现有方法不能取消，也不能指定选项 |
| `3`、`Esc`、`Ctrl+C` 都可能选中长期拒绝，用文案提示 | `Esc` 和 `Ctrl+C` 从不选长期选项 | 提示不能代替正确的行为，且 `Ctrl+C` 分支从不执行 |
| 工具启动前重置流状态 | 拆成两个状态 | 只重置会重复打印正文 |
| 只在两种工具事件前输出尾部 | 除两种事件外都先结束该行 | hook 通知和推理也会接在正文后面 |
| 未提 shell 输出 | 纳入净化 | 命令输出同样不可信 |
| 重复按 `2` 不放行，未说明去向 | 回到菜单 | 避免误按成为拒绝 |

## 12. 发布与待定问题

六个 PR 都以 0.6.5 为目标，按编号顺序合并。

- **PR 1 和 PR 2 是 0.6.5 的必需项。** 其余的赶不上就顺延到下一个 0.6.x，不推迟发布。
- PR 6 中 `/export` 读错文件是独立的缺陷，可以先单独合并。
- PR 3 的二次确认和 PR 6 的歧义规则改变行为，写进 CHANGELOG 的 `Changed`。歧义规则不必等 0.7.0：0.6.5 的 `/sessions delete` 已经这样做，而 `--resume` 只用于交互式 CLI。

**待定：`approve_interaction` 和 `reject_interaction` 的回退。** 0.6.x 保持不变。0.7.0 是否改为严格匹配，取决于是否有宿主依赖。
