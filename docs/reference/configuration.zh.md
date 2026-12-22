# 配置参考（Configuration Reference）

> **本文档定位。** 这是 Agentao 在启动或运行期读取的**全部配置面**的参考手册：文件路径、schema、默认值、优先级。它**只**记录"事实"，不解释"为什么这样设计"或"怎么用"——后者请跳到对应的 feature 文档。
>
> 如果你发现自己开始在这份文档里写动机段落，把它挪到 feature 文档里，这里只留一行链接。

英文原版：[CONFIGURATION.md](configuration.md)。两份文档结构、段号、字段表完全一致；如果某次改动只更新了其中一份，请同步另一份。

> **快速校验。** 想不启动 agent 直接检查下面任意文件，跑 `agentao config validate`（或 `agentao doctor`，同时还覆盖插件 / ACP / 可选依赖）。两者都支持 `--json`：error 退出 1，warning 退出 0。详见 [developer-guide CLI 第 12 章](https://github.com/jin-bo/agentao/blob/main/developer-guide/zh/cli/12-non-interactive.md#agentao-doctor--健康快照)。

---

## 1. 配置面总览

**用户可手动编辑的配置文件**：

| # | 配置面 | 项目路径 | 用户（全局）路径 | Loader | Feature 文档 |
|---|---|---|---|---|---|
| 1 | LLM 环境变量 | 项目根目录 `.env`（仅限受信任项目）、`~/.env` | shell env | `_env.py::load_env_files` / `session_env` → `discover_llm_kwargs` | —（参见 `.env.example`） |
| 2 | 项目设置：模式、内置子代理、replay、`/goal`、后台唤醒 | — *（从不读取项目的 `.agentao/settings.json`，见 §3）* | `~/.agentao/project_settings.json`，按项目分条 | `project_settings.py::load_project_settings` | [开发者指南 5.4](../../developer-guide/zh/part-5/4-permissions.md) |
| 3 | 工具权限规则 | — *（仅用户级；项目级文件被忽略）* | `~/.agentao/permissions.json` | `permissions.py::PermissionEngine` | [开发者指南 5.4](../../developer-guide/zh/part-5/4-permissions.md) |
| 4 | MCP 服务器 | `.agentao/mcp.json` *（仅受信任项目，§12；仅可新增名字，不能覆盖用户级同名服务器）* | `~/.agentao/mcp.json` | `mcp/FileBackedMCPRegistry`（见 `mcp/config.py`） | `CLAUDE.md` § MCP |
| 5 | ACP 子代理 | `.agentao/acp.json` *（仅受信任项目，§12）* | — *（仅项目级）* | `acp_client/config.py` | [CLI 8 · `/acp`](../../developer-guide/zh/cli/8-mcp-acp-plugins.md) / [开发者指南 3.4](../../developer-guide/zh/part-3/4-reverse-acp-call.md) |
| 6 | 禁用 skill 列表 | `.agentao/skills_config.json` | — | `skills/manager.py` | [开发者指南 5.2](../../developer-guide/zh/part-5/2-skills.md) |
| 7 | 项目说明 | `AGENTAO.md`（cwd），不存在时读 `AGENTS.md` | — | `prompts/helpers.py::load_project_instructions` | [开发者指南 5.6](../../developer-guide/zh/part-5/6-system-prompt.md) |
| 8 | 记忆库 | `.agentao/memory.db` | `~/.agentao/memory.db` | `memory/manager.py::MemoryManager` | [开发者指南 5.5](../../developer-guide/zh/part-5/5-memory.md) |
| 9 | Run spec（`agentao run`） | `--spec` 传入的任意路径（或 stdin） | — | `cli/run_models.py::RunSpec`、`cli/run_template.py::render_spec` | [run-spec-parameters.zh.md](../design/run-spec-parameters.zh.md) |
| 10 | 插件 hooks | `<plugin>/hooks/hooks.json`，或经插件 manifest 的 `hooks` 声明/内联 | — *（随插件走）* | `embedding/plugins/manager.py`（发现）→ `plugins/hooks/_parser.py`（解析） | 见下文 §11；Developer Guide §5.7 |
| 11 | LLM 登录配置（ACP session） | — | `~/.agentao/llm.json` *（由 `agentao --login` 写入）* | `embedding/llm_config.py::resolve_session_llm_config` | 见下文 §2a；[开发者指南 3.2 · 提供方配置与登录](../../developer-guide/zh/part-3/2-agentao-as-server.md) |
| 12 | 项目信任 | — *（永远不在项目下）* | `~/.agentao/trusted_projects.json` | `trust/record.py::TrustRecord`、`trust/decision.py::decide` | 见下文 §12；[CLI 10 · 项目信任](../../developer-guide/zh/cli/10-config-reference.md#project-trust) |

**内部状态文件**（自动管理；列出仅为告知，请勿手动编辑）：

| 配置面 | 路径 | 维护者 | 备注 |
|---|---|---|---|
| 后台子代理任务状态 | `.agentao/background_tasks.json` | `agents/bg_store.py::BackgroundTaskStore` | 锚定到 `working_directory`；未传 `persistence_dir` 时只在内存中。手改会与运行中的线程脱钩。来自之前对话和之前运行的已结束记录最多保留 50 条（按 `finished_at` 保留最新的），在启动时和每次启动后台子代理时清理；本次对话的记录和仍在运行的记录永远不会被清掉。这个 store 自己 pending 或 running 的任务同时最多 `max_concurrent` 个（构造参数，默认 6，`None` 表示不设上限；0.5.7）——超出时拒绝启动；这个文件里其他进程的记录不计入。`status: "failed"` 的记录在"跑完未抛异常但没答出来"时会带 `incomplete_reason`——它的有无用来区分"崩溃"（无 `result`）与"没跑完"（`result` 仍在且值得读）。0.4.15 之前写入的记录没有该字段。自 0.4.24 起，`status: "cancelled"` 的记录在**运行中**被取消时会保留这次跑出来的 `result` 与计数，在**开跑前**被取消时两者都没有；两种情况下 `incomplete_reason` 都是 `None`——status 本身已经说明了原因。**不做密钥扫描**——见下方注记。 |
| 回放事件 | `.agentao/replays/*.jsonl` | `replay/` | 见 [开发者指南 6.6](../../developer-guide/zh/part-6/6-observability.md)。 |
| 会话 / 计划 | `.agentao/sessions/`、`.agentao/plan-history/` | 多模块 | 单次会话产物。会话文件在 POSIX 上以 `0600` 权限写入。**不做密钥扫描**——见下方注记。 |
| 工具产物 | `.agentao/tool-outputs/` | `runtime/tool_result_formatter.py::_save_and_truncate` | 超长工具输出溢写到磁盘，由上下文中的摘录引用其路径。锚定到 `working_directory`（自 0.5.7；此前是进程 cwd——ACP 服务器或嵌入式宿主的会话并不与它共享这个目录）。按 mtime 超过 7 天的文件在会话第一次溢写时清理。**落盘前会做密钥扫描。** |
| `/goal` 续跑状态 | `.agentao/goal.json` | `cli/goal_state.py::GoalState` | 一个长任务目标（目标描述、状态、时间/轮次上限、已用量）。跨重启存活；损坏或缺失一律按「没有目标」处理。见 [开发者指南 CLI 13](../../developer-guide/zh/cli/13-goal.md)。 |

> **密钥扫描是有意不对称的。** `.agentao/tool-outputs/` 在落盘前会过一遍 `security/secret_scan.py::scan_and_redact`——形似凭据的字符串被替换成 `[REDACTED:<kind>]`。而 `.agentao/sessions/*.json`（`embedding/sessions.py::save_session`）与 `.agentao/background_tasks.json` **不扫描**，这是权衡而非疏漏：两者在恢复会话时都会原样回灌进 `agent.messages`，对它们做脱敏会静默污染一次被恢复的对话，正如对实时工具结果做脱敏会污染当前对话一样。**产物是终点就脱敏，产物会被回读就不脱敏。**
>
> 交给模型的工具结果同样从不脱敏——正则无法区分真实凭据和测试用的假 key。当某次工具产物落盘**确实**发生了脱敏，交给模型的那段摘录会附上一句提示，避免模型把被改写过的文本抄回真实文件：`(credential-shaped strings in the saved copy are replaced with [REDACTED:<kind>]; the excerpt below is verbatim)`。

**优先级规则**（仅适用于同时存在项目与用户两份的配置面）：

- **Permissions** —— user 文件是**唯一**的规则来源。项目级 `.agentao/permissions.json` 会被**忽略**并打 warning（一条 checked-in `{"tool": "*", "action": "allow"}` 会因首个命中规则胜出而当场作废用户策略）。custom 规则之后，当前 mode 的 **preset** 规则放在最后求值（例外：`full-access` / `plan` 模式下，preset 规则放在**最前**且无法被覆盖）。
- **MCP** —— 两份文件都会读；项目文件只在项目受信任时读（§12），其中的 `trust` 字段永远不生效。**项目级仅可新增**：项目级条目可以声明*新的* server name，但不能覆盖用户级同名条目（冲突时打 warning + 跳过项目项）。这防止了 checked-in `mcp.json` 静默把已知 server name（如 `github`）重定向到不同 transport。
- **Memory** —— project DB 与 user DB **独立读取**；prompt 里两者都可见，project 不会覆盖 user。
- 其他用户级配置面均为项目级独占——不存在合并。

---

## 2. `.env` — LLM provider 配置

- **路径。** 两个文件，由 `_env.py::load_env_files` 加载进 `os.environ`（CLI 的各个进程；`build_from_environment()` 不同，见下文），不覆盖环境里已有的非空变量（shell 优先，其次是项目，最后是用户文件）：
  1. `<项目根目录>/.env`，**仅限受信任的项目**（§12，设计文档 §6.3）。项目根目录按 §12 解析，不是进程的 cwd：子目录里的 `.env` 不会被读取。
  2. `~/.env`，用户自己的文件，在任何项目中都会读取。在主目录本身，`~/.env` 就是这个文件，从不算作项目的文件。ACP 服务端的会话不读取它（§2a），在主目录中启动的会话除外，那里它就是根目录的 `.env`。

  **不再查找其他位置。** 0.5.27 之前，没有项目 `.env` 时会回退到 cwd 上层任一目录中最近的 `.env`（`find_dotenv`）；这一查找已删除，所以主目录以外的上层目录里的 `.env` 不再被读取。请把它移到 `~/.env`，或在 shell 中导出这些变量。
- **时机。** CLI 先作出信任决定（需要时先询问），再加载这些文件；`agentao run`、`agentao doctor` 和 `agentao mcp login` 按记录决定（`agentao run --trust-project` 信任本次运行）。这些进程各自只服务一个项目。
- **`build_from_environment()`**（`project_trust=`，默认 `"record"`）可能在一个进程中为多个项目调用，所以从不把项目的 `.env` 加载进 `os.environ`；它只把 `~/.env`（在任何项目中都是同一个文件）加载进去。受信任项目的 `.env` 按同样顺序叠加到该会话自己的映射中（`_env.py::session_env`），会话的 LLM 设置和 MCP `${VAR}` 引用从这个映射读取。其他读取进程环境的地方（web 工具的 key、`GITHUB_TOKEN`、子进程）只看到 shell 和 `~/.env`，与 ACP 路径相同。为不同项目先后或同时构造的 agent 永远看不到彼此的项目变量（设计文档 §6.3）。两个文件中的 `${VAR}` 引用与 CLI 中的解析方式相同：依据 shell（而不是 `~/.env`）和同一文件中先前设置的值，shell 优先。CLI 和 `agentao run` 把各自加载得到的环境传给工厂（`environment=`），所以每次构造只解析一遍这些文件。直接构造的 `Agentao(...)` 不读取任何 `.env`。**ACP 服务端的 session 路径例外**（0.5.8）：那里只在会话信任项目时读取项目 `.env`，不加载进进程环境，且只使用其中的 LLM 变量——见 §2a。
- **Loader。** `embedding/factory.py::discover_llm_kwargs`。
- **机制。** Provider 前缀化：`LLM_PROVIDER`（缺省 `OPENAI`）选定要读哪一组 `{PROVIDER}_API_KEY` / `{PROVIDER}_BASE_URL` / `{PROVIDER}_MODEL`，外加该块可选的 `{PROVIDER}_API_FORMAT`。

### Schema

| 变量 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `LLM_PROVIDER` | 否 | `OPENAI` | 选定后续三个变量的前缀。例如：`OPENAI`、`DEEPSEEK`、`GEMINI`、`ANTHROPIC`。 |
| `{PROVIDER}_API_KEY` | **是** | — | 缺失则启动失败。 |
| `{PROVIDER}_BASE_URL` | **是** | — | 缺失则启动抛 `ValueError`。 |
| `{PROVIDER}_MODEL` | **是** | — | 缺失则启动抛 `ValueError`。 |
| `{PROVIDER}_API_FORMAT` | 否 | `openai-completions` | 对该 provider 块的端点说哪种**线路协议**：`openai-completions`（Chat Completions）、`anthropic-messages`（Anthropic 的 Messages API，走官方 `anthropic` SDK，它是核心依赖）或 `openai-responses`（OpenAI 的 Responses API，与 Chat Completions 同一个 `openai` SDK；0.5.3）。它挂在 provider 前缀下，因为它是端点的属性；并且**从不推断** —— 不看 base URL、不看 provider 名、不看模型名：`LLM_PROVIDER=ANTHROPIC` 指向一个 OpenAI 兼容网关是今天就能用的配置，在你明说之前它仍走 Chat Completions。未知或尚未实现的值（`gemini-api`）在启动时**抛错**并列出有效值；空 / 不设即默认值。**切换 provider 时随之切换：**`/provider` 读取目标块的这个值，连同凭据一起换线路 —— 清掉模型或端点切换时会清的那些状态（历史里的 thinking 产物、token 锚点、观测到的上下文上限、能力闩锁、显式 prompt-cache 断点），保留 `LLM_EXTRA_BODY` 并列出它的键（它们是为另一种协议写的）；目标块的值不合法时，会话停在原处。子代理按父级当前的线路构建。在 `anthropic-messages` 上：`{PROVIDER}_BASE_URL` 是 API 根（`https://api.anthropic.com` —— 从兼容端点带过来的结尾 `/v1` 会被去掉，因为 SDK 自己追加 `/v1/messages`）；**`LLM_TEMPERATURE` 和 `/temperature` 不起作用** —— `anthropic` 1.6.0 的 `messages.create` 根本没有 `temperature` 参数，确实接受它的网关请通过 `LLM_EXTRA_BODY` 传；协议要求必须带 `max_tokens`，所以没指定的调用会发 `LLM_MAX_TOKENS`（默认 65536），模型的上限取自 provider 的 Models API（`GET /v1/models/{id}`，每个模型在第一个请求前查一次），更大的值会被收到上限内、而不是被拒绝；端点没有这条路由时（兼容网关大多回 404，此时一切照旧），模型若回答 `max_tokens: N > M`，则在本会话余下时间采用 `M`，代价是那一次被拒的请求 —— 把 `LLM_MAX_TOKENS` 设成模型上限即可避免。同一次查询得到的 `max_input_tokens` 可以收窄上下文窗口（`AGENTAO_CONTEXT_TOKENS` / `max_context_tokens=` 仍是上限；见 host-api「两个上下文窗口」）；扩展思考通过 `LLM_EXTRA_BODY` 打开 —— 新模型用 `{"thinking": {"type": "adaptive"}, "output_config": {"effort": "high"}}`（`claude-sonnet-5` 会以 400 拒绝旧写法），旧模型用 `{"thinking": {"type": "enabled", "budget_tokens": 8000}}`；新模型返回的 thinking **文本**可能为空、只有签名，此时 CLI 没有可显示的思考内容，**`/thinking <level>` 在这条线路上写的是 `output_config.effort`**，而不是这个协议不接受的 `reasoning_effort`（可选 `low | medium | high | xhigh | max`，或 Models API 的 `capabilities.effort` 标为支持的那些；其余一律拒绝、不写入；`off` 清除）；`LLM_PROMPT_CACHE=anthropic` 以原生方式放置同样的三个断点。带签名的 thinking 块完整保存在 assistant 消息的 `anthropic_thinking_blocks` 键下（session 文件和 replay 同样带着）并原样发回；切换模型或端点、`/resume`、ACP `session/load` 会丢弃它们。Claude Fable 5.1、Opus 5.5、Sonnet 5.5 会把块绑定到产生它时的 `system` 文本与工具，在 2026-08-31 及之后创建的账号上，两者任一改变就会拒绝它；此时 agentao 带 `thinking.block_binding.prefix_mismatch_behavior: "drop_block"`（以及 `thinking-binding-controls-2026-08-01` beta 请求头）重发一次，并在本会话余下时间持续要求丢弃，除非 `LLM_EXTRA_BODY` 自己设置了 `block_binding`，或用了 `adaptive` 以外的 thinking 类型。见 `agentao/llm/_anthropic_messages.py` 与 `docs/design/llm-api-adapters.zh.md` §6。在 `openai-responses` 上：`{PROVIDER}_BASE_URL` 与 Chat Completions 用的一样（`https://api.openai.com/v1`；SDK 自己追加 `/responses`）；请求是**无状态**的 —— `store: false`，不用 `previous_response_id`，每次发完整历史，因为压缩、`/clear` 和 replay 操作的都是 agentao 自己的历史；`LLM_MAX_TOKENS` 以 `max_output_tokens` 发出（不足 16 时抬到 API 的下限 16），`LLM_TEMPERATURE` 照发、直到模型拒绝它为止，与 Chat Completions 相同；`LLM_PROMPT_CACHE` 在这条线路上不放任何标记（API 自己缓存，命中部分记入 `cache_read_tokens`）；工具以 `strict: false` 发送。推理模型的推理会跨请求保留：每个请求都要 `reasoning.encrypted_content`，推理项完整保存在 assistant 消息的 `openai_reasoning_items` 键下（session 文件和 replay 同样带着），并在所属轮次之前原样发回；切换模型或端点、`/resume`、ACP `session/load` 会丢弃它们；端点拒绝这个字段时，会不带它重发一次，此后既不要这个字段、也不发这些推理项。**`/thinking <level>` 在这条线路上写的是 `reasoning.effort`**（`minimal | low | medium | high`；其它词原样透传、由 provider 校验；`off` 清除，并一并清掉从别的线路带过来的 `reasoning_effort`）；推理**摘要** —— 这个 API 唯一会显示的推理文本 —— 默认不返回，要用 `LLM_EXTRA_BODY='{"reasoning": {"summary": "auto"}}'` 打开。工具调用在历史里记作 `call_id|fc_…`；切到 Chat Completions 之后只发 `call_id`，因为复合 id（83 个字符）超过了 OpenAI 在那里允许的 64 个字符。见 `agentao/llm/_openai_responses.py` 与 `docs/design/llm-api-adapters.zh.md` 附录 A。 |
| `LLM_TEMPERATURE` | 否 | 不设 | 范围 `0.0`–`2.0`。不设即**不发送**：请求里没有 `temperature`，由 provider 自己的默认值决定（0.5.7；此前会发送 `0.2`）。在 `anthropic-messages` 线路上不发送 —— 见 `{PROVIDER}_API_FORMAT`。 |
| `LLM_MAX_TOKENS` | 否 | — | 不设则使用 provider 缺省。 |
| `LLM_EXTRA_BODY` | 否 | — | 一个 JSON **对象**，原样转发给 LLM 的 `.create()` 调用，作为 SDK 的 `extra_body` 请求选项 —— 这是那些封闭的请求构造没有暴露出来的参数（`reasoning_effort`、`top_p`、`seed`、`response_format` 以及各 provider 自有字段）的逃生口。示例：`LLM_EXTRA_BODY='{"reasoning_effort":"high"}'`。与上面两项不同，畸形的**或**合法但不是对象的取值都只**告警并跳过**（不是启动错误）。端点由宿主自己配置，取值由 SDK / provider 校验。日志中凭据形状的键会被脱敏。见 `docs/design/host-llm-extra-params.md`。 |
| `LLM_PROMPT_CACHE` | 否 | 关闭 | 在普通 Chat Completions 线路上打显式提示缓存断点。取 `anthropic`，或 `off` / 空 / 不设表示不打。开启后，每个 agent 回合的请求最多带 **3** 个 `cache_control: {"type":"ephemeral"}` 标记 —— system 消息、最后一个工具定义、稳定历史的末尾 —— 把第 4 个断点槽留给端点自己的自动缓存。**刻意做成 opt-in：** agentao 核实过 OpenAI SDK 会原样转发这个键（openai 2.24.0），但**没有**核实任何具体网关是否认它，所以绝不从 base URL 或模型名去推断 —— 由你为自己已经验证过的端点显式指定。取值无法识别时**启动即抛错**（与 `LLM_EXTRA_BODY` 不同）：这里写错字会静默关掉它本来要开启的东西。标记不会进入历史、会话文件或 replay 记录；`/provider` 换掉 base URL 时会自动丢弃（那是断言覆盖不到的新部署）。 宿主自己在消息上打的标记计入这 3 个额度、且永不被覆盖（它的 `ttl` 得以保留）—— 并且会约束 agentao 还能在哪里加自己的：Anthropic 要求保留更久的条目必须排在更短的之前，所以会把配置的 `1h` 放到调用方 `5m` 之后、或把配置的 `5m` 放到调用方 `1h` 之前的位置，都是**跳过**而不是改时长。遇到 agentao 不认识的 `ttl` 则干脆不打自己的标记，而不是猜一个档位。 **有三件事要在你验证端点时自己确认**，agentao 无法代你确认：(1) 它转发 `cache_control` 而不是对它 400；(2) 它接受 `content` 为文本 part 数组的 `role: "tool"` 消息 —— 这是合法的 OpenAI 形状，但只要上一个迭代跑过工具，会话断点就会落在一条工具结果上，而有些网关那里只接受纯字符串；(3) 它的 `usage.prompt_tokens` 是把缓存 token **算进去**的，而不是扣掉缓存读取之后的净值。(3) 要紧是因为 Tier-1 token 锚点把这个字段当作持久前缀的真实成本：网关若把 Anthropic 那个不含缓存的 `input_tokens` 报成这个名字，一段已缓存的 40k 历史就会读成几百 tokens，压缩从此不再触发，直到 provider 自己的上下文超长错误把这一轮推进溢出阶梯。锚点如果一路塌到零会被丢弃而不是采信，但仅仅「不合理地小」无法从单次响应判定 —— 这是阶段 0b 的已知局限，不是已解决的问题。 见 `agentao/llm/_cache_control.py` 与 `docs/design/llm-api-adapters.zh.md` §2.3。 |
| `LLM_PROMPT_CACHE_TTL` | 否 | `5m` | 上面那些标记的保留时长提示：`5m`（provider 缺省，等同不设）或 `1h`。`LLM_PROMPT_CACHE` 关闭时忽略 —— **校验也一起忽略**：只有格式开着时取值无法识别才**启动即抛错**，否则这个值根本不会被读到。 |
| `TAVILY_API_KEY` | 否 | — | `web_search` 的 Tavily key。`web_search` 走一条有序回退链，某个后端**出错**（而非返回空结果）时退到下一个：`deepseek` → `tavily`（设了 `TAVILY_API_KEY`）→ `jina`（设了 `JINA_API_KEY`）。每次回退都会在结果里标注并记日志。**每个后端都需要 key：一个都没有时不注册 `web_search`**（记一条 INFO 日志）。用 `WebSearchTool(backend="deepseek"\|"tavily"\|"jina")` 显式钉死某个后端时，**只**用那一个，不做自动回退。显式构造参数（`deepseek_api_key=`、`tavily_api_key=`、`jina_api_key=`）优先于环境变量；传 `""` 强制关闭该后端。`bocha` 和 `duckduckgo` **已在 0.5.21 退役**：钉死它们会抛 `ValueError`，也不再读取 `BOCHA_API_KEY`。 子进程（shell、MCP、ACP、hooks）都不会继承它（见 `AGENTAO_SCRUB_CHILD_ENV`）。 |
| `DEEPSEEK_API_KEY` + `DEEPSEEK_BASE_URL`（搜索、抓取） | 否 | — | `web_search` 的 `deepseek` 后端（`POST https://api.deepseek.com/v1/tools/search`）和 `web_fetch` 的 `deepseek` 回退（`AGENTAO_WEB_FETCH_FALLBACK=deepseek`）**复用聊天 key**，但只在 `DEEPSEEK_BASE_URL` 是主机为 `api.deepseek.com` 的 `https` URL 时启用（路径不限；端口只能是 443；URL 里不能带凭据）。base URL 指向其他地方（代理、转售商、网关）时该后端保持关闭，并记一条 INFO 日志，只写变量名、不写值。显式传 `WebSearchTool(deepseek_api_key=...)` 时跳过这项检查。Search API 的 URL 是固定的，从不由 base URL 推出。按成功的搜索次数计费。超过 128 个字符的查询会被拒绝而不是截断，于是回退到下一个后端。 |
| `AGENTAO_WEB_FETCH_FALLBACK` | 否 | `none` | `web_fetch` 的 JS 渲染回退。可选值：`none` / `jina` / `deepseek` / `playwright`。默认 `none` —— 工具不会把用户给定的 URL 静默代理到第三方。`jina` 把 URL 发到 `https://r.jina.ai`（工具描述和结果首部的 `Fallback:` 行会显式说明）。`deepseek`（0.5.22）把 URL 发到 DeepSeek 的 Fetch API（`POST https://api.deepseek.com/v1/tools/fetch`），同样会显式说明；它沿用上面 `DEEPSEEK_API_KEY` + `DEEPSEEK_BASE_URL` 的规则，没有这样的 key 时不启用回退，工具描述也会写明。带凭据的 URL 从不发出；DeepSeek 返回 404 表示拿不到可用内容。按成功的抓取次数计费。`playwright` 在本地无头 Chromium 里渲染，URL 不出本机，需要 `pip install 'agentao[playwright]'` **外加** `playwright install chromium`（浏览器二进制是单独下载的；缺它会在渲染时而非 import 时报错）。仅在 `WebFetchTool` 构造时读一次；无效值会 warn 并降级到 `none`。**0.4.18 重命名** —— 退役值 `crawl4ai` 仍被接受、映射到 `playwright`，并打一条 warning；迁移说明见 `CHANGELOG.md`。 |
| `AGENTAO_WEB_FETCH_ALLOW_CIDRS` | 否 | — | `web_fetch` 的 opt-in SSRF 白名单：逗号/空格分隔的 CIDR（或裸 IP），即便它们**不是公网可路由地址**也放行。给跑在 fake-IP 代理后面的 host 用的逃生口（Clash/V2Ray 把所有域名映射到保留段，通常是 `198.18.0.0/15`，否则会被 SSRF 防护拦掉），或放行可信的内网服务。对初始 URL **以及每一个重定向跳转**都生效；白名单是**有作用域的**——列了 `198.18.0.0/15` **不会**顺带放行 `169.254.169.254`。云元数据端点（`169.254.169.254`、`169.254.170.2`、Azure 的公网地址 `168.63.129.16`、`100.100.100.200`、`192.0.0.192`、`fd00:ec2::254` 等），无论以哪种 IPv4 或 IPv6 编码出现，只有白名单写出它的确切地址才放行；包含它的网段（即使是 `169.254.0.0/16`）不算。**这是放松一项安全控制** —— 启动时记一条日志、并在工具描述里透出；范围要尽量窄，绝不要写 `0.0.0.0/0`。默认空 = 完全严格。（更干净的做法：把代理 DNS 从 `fake-ip` 改成 `redir-host`/真实 IP。）见 `agentao/security/url_policy.py`。 |
| `JINA_API_KEY` | 否 | — | Jina key，作为 `Authorization: Bearer <key>` 发出。两个 Jina 端点不同：**`web_search`**（`jina` 后端，走 `s.jina.ai`）**必须**有它——2026-07-22 实测无 key 时端点返回 `401 AuthenticationRequiredError`，所以无 key 钉死 `jina` 每次查询都失败，无 key 的自动回退链直接不含 `jina`。**`web_fetch`** 在 `AGENTAO_WEB_FETCH_FALLBACK=jina` 时（`r.jina.ai`）无 key 仍可用，key 只用来提高速率上限。 子进程（shell、MCP、ACP、hooks）都不会继承它（见 `AGENTAO_SCRUB_CHILD_ENV`）。 |
| `AGENTAO_SCRUB_CHILD_ENV` | 否 | 开启 | 子进程（shell、MCP、ACP、hooks）是否继承 agentao **自己的**凭据：provider 密钥和 `web_search` 密钥。默认（除 `0`/`false`/`no`/`off` 之外的任何值）会把 `HARNESS_ENV_KEYS` —— `OPENAI_API_KEY`、`ANTHROPIC_API_KEY`、`LLM_EXTRA_BODY`……，以及 `web_search` 的 `TAVILY_API_KEY` 和 `JINA_API_KEY` —— 从子进程环境里剔除，这样被 prompt 注入的 `run_shell_command("env")` 捞不到任何值钱的东西。agent 与运行它的人是**两个不同的主体**，LLM 决定要跑的东西没有一个需要那把给 LLM 付费的 key。**设为 `0` 可恢复完整继承** —— 如果你要在 agent 自己的 shell 里跑 `agentao run`、或任何会调用 provider 或 Tavily / Jina API 的脚本，就需要这么做。MCP 或 ACP 服务器则可以只通过自己的 `env` 块拿到那一个 key。只有 agentao 自己的 key 会被剔除；用户的其他密钥（AWS、GitHub、`DATABASE_URL`）原样保留 —— 要不要连它们一起扫是 host 的决定，想要更严格环境的 host 在自己的 `ShellExecutor` 里决定（请求携带完整的 `launch.env`，宿主执行器决定真正传给 `Popen` 的是什么）。这是纵深防御，不是密封：`cat .env` 依然有效。见 `agentao/capabilities/process.py::build_child_env`。 |

> 标准范例：仓库根目录的 `.env.example`。

### 2a. `~/.agentao/llm.json` 与 ACP session 的配置解析（0.5.8）

`agentao --login`（手动运行，或由 ACP 客户端的 Terminal Auth 启动）把一组 provider 配置写入 `~/.agentao/llm.json`，权限为 `0600`：

```json
{"provider": "DEEPSEEK", "api_key": "sk-…", "base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat", "api_format": "openai-completions"}
```

`api_format` 取值同 `{PROVIDER}_API_FORMAT`。登录时总会写入它（ANTHROPIC 默认 `anthropic-messages`，其他默认 `openai-completions`；替换同一 provider 的旧配置时，默认沿用旧文件里的值）；手写的文件可以省略，省略即默认传输格式。未知字段忽略；字段不是字符串或 JSON 非法属于配置错误。

只有 ACP 服务端（`agentao --acp`）的默认 session 路径读取这个文件；交互式 CLI、`agentao run` 和 `build_from_environment()` 都不读。每次 `session/new` / `session/load` 都会重新解析该 session 的 LLM 配置（`embedding/llm_config.py::resolve_session_llm_config`）：

1. **三层，优先级从高到低：** 服务端的启动环境（启动时快照）→ session 的项目 `.env`，仅在会话信任该项目时读取（§12；位于从 `cwd` 解析出的项目根目录，从不向上层查找；其中的 `${VAR}` 引用按启动环境快照展开，而不是当前的进程环境）→ `~/.agentao/llm.json`。任何一层里，空值或仅含空白的值都视为未设置。
2. **先选 provider：** 取最高一层里显式指定的（`LLM_PROVIDER`，或文件中的 `provider`），都没有则为 `OPENAI`。某一层是否有 API key 不参与选择。
3. **再读字段：** 只针对选定的 provider，逐层读取 `{PROVIDER}_MODEL` 以及共用的 `LLM_*` 变量。文件只有在其 `provider` 与选定的一致时才参与。
4. **key、base URL 与传输格式一起取：** `{PROVIDER}_API_KEY`、`{PROVIDER}_BASE_URL` 和 `{PROVIDER}_API_FORMAT` 都取自设置了 key 的最高一层。那一层没有 base URL 时视为缺失（`auth_required`），不从下层借用——这样给别的工具导出的 `OPENAI_API_KEY` 不会被发到你登录时填的网关地址；那一层没有格式时用默认传输格式——登录文件里的 `anthropic-messages` 不会套到项目的 OpenAI 兼容网关上。key、URL 和格式要放在同一处。
5. **快照：** 解析结果固定在 session 上。`session/set_config_option` 切换 provider 时按这份快照解析；之后重新登录也不会改变它。

不会向 `os.environ` 写入任何内容。**此路径只从项目 `.env` 读取 LLM 变量**——MCP `${VAR}` 展开、`TAVILY_API_KEY` / `JINA_API_KEY`（以及要让 `web_search` 复用时的 `DEEPSEEK_API_KEY` + `DEEPSEEK_BASE_URL`）、`GITHUB_TOKEN`、`AGENTAO_WEB_FETCH_*` 等须由启动环境提供（即 ACP 客户端配置里的 `env`）。三层都缺 `api_key`、`base_url` 或 `model` 时返回 `auth_required`（`-32000`）；某个来源存在但不可用时返回 `-32603`，消息只写文件或变量名，不含其值。宿主注入了自己的 `agent_factory` 或 `provider_resolver` 时，以上都不适用，沿用上文的环境变量行为。

---

## 3. 项目设置 — `~/.agentao/project_settings.json`

- **路径。** `~/.agentao/project_settings.json`，每个工作目录一条，以其真实路径为键（文件系统不区分大小写时统一大小写）：`{"version": 1, "projects": {"<key>": {"path": "<绝对路径>", "settings": {...}}}}`。`settings` 对象包含下面 schema 中的字段。`/mode` 和 `/replay on|off` 写入这里，其余字段手工编辑。
- **从不读取项目自己的 `.agentao/settings.json`**，无论项目是否受信任（项目信任见 §12；设计 §5.3）：提交进仓库的 `{"mode": "full-access"}` 不能让 CLI 以完全访问模式启动。`agentao doctor` 以 warning 指出这类文件及其字段名（从不显示值）。
- **迁移。** 某目录在用户侧还没有条目、而项目 `.agentao/settings.json` 含有字段时，交互式 CLI 在该目录第一次启动时只复制 `"mode": "read-only"`（升级不会放宽已有的限制），从不复制 `"full-access"`（CLI 以 `workspace-write` 启动，并提示运行 `/mode full-access`，之后保存在用户侧），也不复制其他字段。它列出被忽略的字段以及各自的保存方式（`/replay on`，或编辑此文件），并在条目上标记 `"migrated": true`，因此提示只出现一次；宿主先创建的条目（`save_replay_enabled()`）仍会迁移。只有条目中保存的合法模式优先于保留的 `read-only`（`null`、`"plan"` 或未知值不算），提示会说明最终生效的模式。项目文件保持原样。用户侧文件无法写入时，迁移出的 `read-only` 仍在本次会话中生效，`/permission` 也把它列为来源。`agentao run`、ACP 和 `build_from_environment()` 不做迁移。
- **Loaders。**
  - `embedding/factory.py::_load_settings` — 读取 `agents.enable_builtin` / `enable_builtin_agents` 用作构造器的 `enable_builtin_agents` 默认值，以及 `replay`（`replay/config.py::load_replay_config`）。
  - `cli/app.py::_read_project_settings` — 交互式 CLI 启动时读取 `mode`。
  - `plan/controller.py::_load_settings` — 临时完全访问授权（回答 `2`）期间退出 plan 模式、且没有记录授权前的模式时读取 `mode`。CLI 在按下 `2` 时会记录该模式，所以这只是兜底。
  - `cli/app.py::_read_auto_wake` — 交互式 CLI 启动时读取一次 `background_agents.auto_wake`。
- **失败行为。** 文件缺失或没有条目 → 静默当作 `{}`。文件不可读、不是合法 UTF-8、JSON 损坏、顶层不是对象、`version` 未知、项目条目不是 `{"path": ..., "settings": {...}}`、或不是普通文件（目录或命名管道）→ **打一条带路径的 warning**，再当作 `{}`（仍不会启动报错）。超过 Python 转换上限（默认 4300 位）的整数字面量算作 JSON 损坏，agentao 读取的其他 JSON 文件也一样。按 `utf-8-sig` 读取，因此带 BOM 的文件能正常加载，而不是被整份丢弃。`/replay on` / `/replay off` 会回写这份文件（持文件锁、重新读取、只改本项目的条目，并用 `0600` 临时文件替换；无法创建临时文件时不写入），因此改为拒绝：文件无法使用，或在 `replay.max_instances` 之外含有 JSON 无法表示的数时，打印错误并保持文件不变，因为覆盖写入会丢掉其他项目的设置。`/mode` 也会写这份文件，同样拒绝写入，该模式仍在本次会话中生效。非有限的 `replay.max_instances`（`1e309` 读出来是无穷大）回写为实际生效的数量 20。该 warning 走 `agentao` logger：只有在尚未挂上任何 handler 时才会到终端（Python 的 `lastResort`）。实际上项目设置的读取在此之前，`mcp.json` / `skills_config.json` 在 LLM client 挂上 file handler 之后，因此后两者只进 `agentao.log`。`agentao doctor` 三者都会呈现。
- **重要。** factory 启动时**不会**把 `mode` 应用到引擎；`PermissionEngine` 始终以 `workspace-write` 初始化。`mode` 字段是"上次持久化的模式"，用于恢复路径与 CLI 展示——运行期模式切换走 CLI 命令或 `PermissionEngine.set_mode()`。

### Schema

```json
{
  "mode": "workspace-write",
  "agents": {
    "enable_builtin": false
  },
  "background_agents": {
    "auto_wake": true
  }
}
```

| 键 | 类型 | 默认 | 合法值 | 说明 |
|---|---|---|---|---|
| `mode` | string | `"workspace-write"`（键缺失时） | `"read-only"`、`"workspace-write"`、`"full-access"` | CLI 从不保存 `"plan"`；保存的 `"plan"` 回退为 `"workspace-write"`，`/permission` 会显示原因。进入计划模式请用 `/plan`。`"full-access"` 关闭所有按工具的二次确认，请审慎使用。 |
| `agents.enable_builtin` | bool | `false` | — | 启用内置子代理集合。兼容老的顶层别名 `enable_builtin_agents`（bool）。 |
| `goal.enabled` | bool | `true`（键缺失时） | — | `/goal` 长任务续跑的总开关。设为 `false` 即禁用该命令。 |
| `goal.default_max_turns` | int | `25` | 正整数，或 `0` 表示不限轮次 | `/goal` 没带 `--turns`（且不是 `--unbounded`）时套用的轮次上限。一个*轮次* = 一次外层续跑的 `chat()` —— **不是** `max_iterations`（那个约束的是内层工具循环）。这是主要的失控护栏。 |
| `goal.default_time_budget` | string | `"120m"` | 时长 `90s` / `30m` / `2h` / `1h30m`；留空或缺失表示无时间上限默认值 | `/goal` 没带 `--for` 时套用的活动墙钟上限。它被刻意设得**高于**轮次上限，因此只兜住墙钟层面的异常，不会盖过轮次上限（见 `docs/design/codex-goal-mechanism-review.md` §11.1 C）。 |
| `background_agents.auto_wake` | bool | `true`（键缺失时） | `true`、`false` | 仅交互式 CLI。CLI 停在空提示符上、有后台子代理的更新排队时，自动开一轮（`⟳ background agent finished — continuing`），不必再手动输入 `continue` 才能读到更新。正在输入、有 `/image` 暂存的图片、或处于 plan 模式时不会触发；连续唤醒 3 次后暂停，直到你提交一行输入。设为 `false` 关闭；其他值会报告并按 `true` 处理。`agentao run`、ACP 和嵌入宿主不会自行唤醒（见 host-api《后台子 Agent 结束后继续》）。 |

每个 `mode` 的具体放行/拦截语义详见 [开发者指南 5.4](../../developer-guide/zh/part-5/4-permissions.md)。

> **子代理的工具集。** 模型能看到哪些工具，由 `Agentao(...)` 构造时的 `enabled_tools=` / `disable_tools=` / `extra_tools=` 决定，不在任何配置文件里。子代理拿到的是父代理启动它那一刻已有的工具，再按代理定义的 `tools:` 列表收窄（没有列表则全部保留）。所以上述三个选项从父代理身上去掉的工具，子代理同样没有。剩下的工具里，子代理只保留：
> - **内置工具**：用子代理自己的实例，绑定到父代理的 `filesystem` 和 `shell`；
> - **MCP 工具**：走父代理的连接，所以子代理不会读 `mcp.json`，也不会自己启动服务器；
> - `complete_task`：总是提供。
>
> 宿主工具（`extra_tools=`、`add_tool`、裸 `register`）只有在工具对象自身声明了 `copies_to_subagents` 时才会进入子代理，且只以 spawn 时做的一份浅拷贝形式进入。未声明的宿主工具缺席，**它占的那个名字也一起缺席**——替换了某个内置工具的宿主工具，不会让内置实现从它底下露出来；拷贝本身或声明本身抛异常的也一样缺席，并打一条点名异常的警告。代理工具和 plan 工具永远不会包含在内。代理定义的 `tools:` 列表若点名了拿不到的工具，会记录一条警告；这份白名单对已声明的宿主工具同样有效。实现见 `agents/tools/_wrapper.py::_narrow_tools`。
>
> 子代理用启动时父代理权限引擎的快照判定工具调用：规则相同（包括宿主在代码里传入的 `rules=` 和 `agentao run` spec 的规则），模式也相同。**后台**子代理没人可问，所以一切需要确认的调用都会被拒绝；规则或模式直接允许的调用照常执行。

---

## 4. `permissions.json` — 按工具的权限规则

- **路径。**
  1. `~/.agentao/permissions.json`（用户级）—— 唯一基于文件的规则来源。
  2. `<cwd>/.agentao/permissions.json`（项目级）—— **被忽略**并打 warning。原因见下方"为何不再支持项目级？"。
- **Loader。** `embedding/permission_loader.py::load_permission_rules`。引擎在传入 `rules=` 时不做任何文件 I/O（`Agentao(permission_mode=)` 就是这样）；以 `rules=None` 构造时，它会调用这个加载器。
- **失败行为 —— 这份文件 fail closed**（0.4.20 变更；此前是降级为空规则列表、不报错）。文件缺失 → 静默返回空规则列表。其余任何情况 —— 不可读、不是普通文件（目录或命名管道）、不是合法 UTF-8、JSON 损坏、顶层不是 object、出现未知的顶层键（`rules` 是唯一合法键，因此 `{"rule": [...]}` 会被拒绝，而不是静默加载出零条规则）、或某条规则校验不通过 —— 都会抛出带路径的 `PermissionConfigError`，并中止会话构造。与其他配置文件的这种不对称是刻意的：丢掉一条 shell/web 工具的 `deny` 会降级成 *ask*，而丢掉一条 `mcp_*` 工具的 `deny` 会降级成**什么都不剩**（引擎返回无决策，runtime 落到工具自身的 `requires_confirmation`，于是 `trust: true` server 的工具直接无提示执行）。`agentao doctor` 会报告同样的失败但不会中止。按 `utf-8-sig` 读取，带 BOM 的文件能正常加载。
- **来源标记。** 成功加载的文件会贡献 `loaded_sources` 标签（`user:<path>`），由 `PermissionEngine.active_permissions()` 与 `Agentao.active_permissions()` 暴露 —— 详见 [`docs/reference/host-api.md`](host-api.md)。
- **公共 getter。** `PermissionEngine.active_permissions()` 返回一个缓存的、JSON 安全的 `ActivePermissions` 快照（`mode`、`rules`、`loaded_sources`）。叠加策略的宿主可调用 `add_loaded_source("injected:<name>")` 让快照反映其 provenance。`set_mode()` 与 `add_loaded_source()` 会使缓存失效。
- **求值顺序。**
  - `read-only` / `workspace-write` 模式：`[用户规则] → [当前 mode 的 preset 规则]`，首个命中胜出。在 `read-only` 下，这个顺序只作用于只读模式放行的工具：其他工具在查任何规则之前就被拒绝，因此没有规则能放行它们。
  - `full-access` / `plan` 模式：`[当前 mode 的 preset 规则] → [用户规则]`——preset 不可被覆盖。
  - 没有命中 → `decide()` 返回 `None`；runner 退回到工具自身的 `requires_confirmation` 属性。

> **为何不再支持项目级？** 权限是用户/host 的事，不是 cwd 的事 —— 与 OS 权限模型、IDE workspace-trust 同构。一份 checked-in 的 `{"tool": "*", "action": "allow"}` 会因引擎首个命中即返回，**当场作废整个用户策略**。如果确需项目感知策略，请由 host 通过 `add_loaded_source("injected:<name>")` + 自定义规则层注入。

### Schema

```json
{
  "rules": [
    {"tool": "run_shell_command", "args": {"command": "^git (status|branch)$"}, "action": "allow"},
    {"tool": "write_file", "action": "ask"},
    {"tool": "run_shell_command", "args": {"command": "rm\\s+-rf"}, "action": "deny"},
    {
      "tool": "web_fetch",
      "domain": {"allowlist": [".example.com"], "url_arg": "url"},
      "action": "allow"
    }
  ]
}
```

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `tool` | string | 是 | 工具名；通过 `re.fullmatch` 当作 regex 匹配（`"*"` 表示通配）。 |
| `args` | object | 否 | `<arg_name>` → regex 的映射；**所有**条目都需 `re.search` 命中规则才生效。坏 regex 会回退为字面相等比较。对 `read_file` / `write_file` / `replace` 的 `file_path`，`deny` 或 `ask` 的 pattern 会分别对原始参数、resolve 后的绝对路径、（项目内时）resolve 后的项目相对 POSIX 路径做匹配，任一命中即算命中 —— 因此 `^secrets/` 也覆盖 `./secrets/k`、`sub/../secrets/k`、绝对路径写法和符号链接别名。`allow` 的 pattern 只匹配原始参数：匹配的写法越多放行得越多，而且像 `^(?!secrets/)` 这样的负向前瞻会命中它本想排除的那个文件的绝对路径写法。 **`run_shell_command` 上带 `args.command` 条件的自定义 `allow` 只对简单命令生效**（0.5.23 起）：命令不含串联（`;` `&&` `||` `|` `&` 换行）、重定向、子 shell、命令或进程替换，也不含开头的变量赋值（`NAME=value cmd`）或变量、glob、花括号展开；按实际执行该命令的 shell 方言判断（POSIX 会识别引号，PowerShell 和 cmd 按字符检查）。其他命令会跳过这条规则，由后续规则决定，因此后面的 `deny` 仍然生效。此前 `^git ` 会放行 `git status && curl … | sh`。命令其余部分仍由 pattern 负责，请写明具体子命令，并用 `$` 锚定结尾：`git fetch --upload-pack=<cmd> .` 是简单命令，却会执行 `<cmd>`。preset 的只读命令列表也经过同样的检查，这在 cmd 和 PowerShell 下有影响。不带 `args.command` 条件的 `allow` 规则不受影响。shell `command` 上的 `deny` 或 `ask` 正则匹配时不区分大小写（0.5.23 起），因为在 macOS 和 Windows 默认文件系统上 `GIT push` 运行的就是 git，PowerShell 和 cmd 也不区分大小写：`Remove-Item` 同样能拦住 `remove-item`。这样可能顺带匹配到本意之外的选项（`-x` 也匹配 `-X`），只会多拒绝或多询问；要让某部分区分大小写，写成 `(?-i:-x)`。它还会对去掉引号、转义（`\`、cmd 的 `^`、PowerShell 的反引号）、开头的 `&` / `@`、程序所在目录（包括带空格的加引号路径）和 `.exe` / `.cmd` / `.bat` / `.com` 后缀、并把连续空格合并后的命令再匹配一次，所以 `g''it push`、`/usr/bin/git push`、`& "C:\Program Files\Git\bin\git.exe" push`、`git.exe  push` 也会被拦下。程序前的包装（`command git push`、`env git push`、`(git push)`）或子命令前的选项（`git -C . push`）拦不住，所以命令 `deny` 只能尽力而为，能不写 `^` 就不写。`allow` 正则仍区分大小写，并且只匹配原文。 |
| `domain` | object | 否 | URL 类工具专用（如 `web_fetch`）。键：`url_arg`（默认 `"url"`）、`allowlist`、`blocklist`。以 `.` 开头的 pattern 做后缀匹配（如 `.github.com` 同时匹配 `github.com` 与 `api.github.com`）；否则做精确匹配。带 `domain` 的规则**只有**当 hostname 命中其中一个列表时才匹配。 |
| `action` | string | 是 | `"allow"` \| `"deny"` \| `"ask"`。大小写不敏感。**未知值一律拒绝**（0.4.20 变更）—— 此前按 `"ask"` 处理，正是这一点让 `{"action": "alow"}` 静静躺在配置里什么也不做，而 `/permissions` 还把它原样打印成 `[? ALOW]`。 |

**键集合是封闭的，且 `tool` / `action` 必填。** `tool`、`args`、`domain`、`action`，以及 `domain` 下的 `url_arg` / `allowlist` / `blocklist`。其余任何键都是校验错误，而不再是被静默忽略的字段（0.4.20）。**存在性**同样会校验，因为引擎对*缺失*键的兜底是改写规则而不是拒绝它：`rule.get("tool", "*")` 会把 `{"action": "allow"}` 变成放行**一切**的规则，而 `rule.get("action", "ask")` 会悄悄把作者本意为 deny 的规则改标成 ask。要显式通配请写 `{"tool": "*"}`。引擎只读这四个键，所以在校验存在之前，一个词的拼写错误会丢掉规则的**条件**并把它放宽：`{"tool": "run_shell_command", "pattern": "^git ", "action": "allow"}`（`pattern` 本该是 `args`）会放行**任意** shell 命令，而且显示成一条普通的 `[✓ ALLOW]`。类型同样会校验；文件规则、`PermissionEngine(rules=...)`、run spec 的 `permissions:` 块共用同一个 validator。

**内置 preset** 在 `permissions.py::_PRESET_RULES`，按上述顺序追加在自定义规则之后（或在 `full-access` / `plan` 下放在前面）：

- `workspace-write` —— 自动放行 `write_file` / `replace`，但目标位于任意层级的 `.git` 或 `.agentao` 目录下（或是 `.git` 文件）时改为 ask：`.git/config` 能让下一次 `git status` 执行命令（`core.fsmonitor`），`.agentao/` 里有 MCP server、hook 和插件。凭据文件同样 ask，不限层级：`.env` 与 `.env.*`（`.env.example`、`.sample`、`.template`、`.dist` 除外）、`*.pem`、`*.key`。只读 shell（`ls`、`cat`、`grep`、`head`、`tail`、`wc`、`diff`、`du`、`df`、`ps`、`pwd`、`which`、`echo`、`git status|log|diff|show|…`）仅在命令不含 shell 运算符、引号、反斜杠、括号、glob/花括号字符（cmd 下还不能含 `%`、`^`、`!`，PowerShell 下不能含 `@`；0.5.23 起），且 git 命令不带 `--output`、`--ext-diff`、`--textconv`（含其缩写）时才放行，其余 ask。git 配置中已有的驱动仍可能由这些 git 命令触发；拒绝任意选项写法的递归强制 `rm`（`-rf`、`-fr`、`-r -f`、`--recursive --force`；0.5.23 起）/ `sudo` / `mkfs` / `dd if=`；放行受信任文档站点（`.github.com`、`.docs.python.org`、`.wikipedia.org`、`.pypi.org`、`.readthedocs.io`、`r.jina.ai`）；屏蔽 SSRF 目标（`localhost`、`127.0.0.1`、`0.0.0.0`、`169.254.169.254`、`.internal`、`.local`、`::1`）；其余 → ask。
- `read-only` —— preset 为空；`ToolRunner` 用 `tool.is_read_only` 直接短路，拒绝所有非只读工具。无论模式来自 runner 的标志（CLI、`agentao run`），还是只设了引擎（ACP 的 `session/set_mode`、嵌入宿主调用 `set_mode`），都会生效。只读工具是各读取类工具，外加只改会话状态的 `activate_skill` 和 `todo_write`；`save_memory` 会写 SQLite，因此被拒绝。
- `full-access` —— 单条 `{"tool": "*", "action": "allow"}`。
- `plan` —— 拒绝所有写入与记忆改动；放行只读 shell allowlist；web 规则与 `workspace-write` 相同。

完整的规则分类、示例、运行期语义 → [开发者指南 5.4](../../developer-guide/zh/part-5/4-permissions.md)。

### `shell` 块 —— 选择解释器

`permissions.json` 另接受一个顶层 `shell` 对象，**只**从用户级文件（`<home>/.agentao/permissions.json`）读，
永不从工作区那份读 —— 一份签进仓库的块等于让仓库来选 agent 跑哪个解释器。

| 键 | 类型 | 说明 |
|---|---|---|
| `dialect` | `"posix"` / `"cmd"` / `"powershell"` | 该解释器读的语法。命令地板按它扫描，提示词里的 shell 指引也按它写。单独给它就够了：`{"dialect": "powershell"}` 就是打开 PowerShell 的常规写法。 |
| `path` | string | 某个解释器的绝对路径。**必须同时给 `dialect`** —— 一个改过名的启动器说明不了它读的是什么语法，所以只给路径是报错而不是猜测。反过来只给 `dialect` 是允许的。 |

键集合是封闭的：其余任何键都会在启动时点名报错，而不是被静默忽略。

**每种配置的行为**

| 配置 | Windows | macOS / Linux |
|---|---|---|
| 不配置，或 `{"dialect": "cmd"}` | `%COMSPEC% /c <command>` —— 默认，未改变 | 报错：`cmd` 只在 Windows 上存在 |
| `{"dialect": "powershell"}` | 自动发现 `pwsh.exe`，其次 `powershell.exe`；**两者都没有则报错**，绝不回落到 cmd | 报错：`powershell` 只在 Windows 上存在 |
| `{"dialect": "posix"}` | 报错 —— 请显式给 `path`；agentao 不会去找 Git Bash / WSL / MSYS，它们在路径翻译和可达范围上并不一致 | `/bin/bash -c <command>`，没有 bash 的镜像上是 `/bin/sh` |
| `{"path": …, "dialect": …}` | 就用这个解释器，按这种语法读 | 同左 |

本平台跑不了的配置会**报错**，不会被悄悄换成别的，随后每次 shell 调用都会返回这条拒绝。回落才是真正有意思的
缺陷：cmd 读一段按 PowerShell 写的正文不会失败，它会变成别的意思。

改配置后需要重建会话或重启才生效。

**PowerShell 怎么启动。** `<解释器> -NoLogo -NoProfile -NonInteractive -OutputFormat Text -EncodedCommand <base64>`，
直接启动、中间不经过任何 shell。正文夹在固定前缀与固定退出尾行之间，按 UTF-16LE 编码后转 Base64 —— 引用问题就此消失，
反斜杠、百分号、引号、换行全都原样通过。三条值得知道的后果：

- **`-NoProfile`** 意味着不加载你的 PowerShell profile，写在那里的函数和 alias 对 agent 不存在。
- **退出码跟随最后一条语句。** 原生命令自己的非零码会保留；只报了错的 cmdlet 返回 1；显式 `exit N` 与终止错误由
  PowerShell 自己决定。正文中途失败、末条成功则整体是成功 —— 不会把正文改写成 fail-fast。
- **长度。** Base64 of UTF-16LE 大约是每 3 个字符的命令换 8 个字符的命令行，而 Windows 的命令行上限是 32,767 个单位，
  所以超过大约 12,000 字符的命令会被明确拒绝。既不截断，也不自动改写成临时脚本。

**编码。** 前缀把 `$OutputEncoding` 与 `[Console]::OutputEncoding` 都设为 UTF-8，于是非 ASCII 输出、以及管道写给原生
程序的非 ASCII 都能正常通过。原生程序若自己用**别的**编码写，仍然不会被转码 —— 那是那个程序自己的选择，这里无从得知。

**Windows PowerShell 5.1 有两个实测怪癖**，都是解释器自身的行为，前缀都够不着：

- **它管道写给原生命令的内容开头带一个 UTF-8 BOM**，读这段 stdin 的程序会先看到 `\ufeff` 再看到第一个字符。
  PowerShell 7 没有这个行为，前缀也改变不了它 —— 在 Windows runner 上实测了五种前缀写法，包括**完全不加前缀**，
  5.1 五种都带。如果你管道写入的程序不认这个标记，自己去掉开头的 `\ufeff`。
- **写文件的 cmdlet 默认用系统 ANSI 代码页。** 5.1 下 `Set-Content -Value '中文'` 会静默写成 `??`；
  PowerShell 7 默认 UTF-8，写出来是对的。前缀只设两个**流**的编码，到此为止 —— 改 cmdlet 的默认值就是改
  你命令本身的含义，而且 5.1 的 `utf8` 是**带 BOM** 的 UTF-8。要紧的地方就把编码写出来：
  `Set-Content -Encoding utf8`，或者用 `[System.IO.File]::WriteAllText(...)` 自己指定编码器。

**后台命令**（`is_background: true`）启动解释器时给它一个从不显示的自有控制台窗口，并置于新的进程组。输出不落地：模型
拿到的是进程号，不是输出。

**自动发现**按已知安装位置（`Program Files` 与 `%LOCALAPPDATA%` 下的 PowerShell 7 目录、Store 别名目录，以及
Windows PowerShell 5.1 的 `System32` / `SysWOW64`）再加 `PATH` 中的绝对目录逐个查找。它**不**搜索当前工作目录，也
**不**会选中 Git Bash。新装的解释器对已经在跑的 agentao 不可见：重启它，或者给一个绝对 `path`。

**命令地板。** 与方言无关的那道地板 —— 拒绝 `rm -rf /`、`mkfs`、写块设备的 `dd` 等等 —— 在**每种方言上始终执行**。
PowerShell 上会在它之上再叠一张 Windows 专属的不可恢复类别表：格式化卷、清空磁盘、删除卷影副本、关闭 BitLocker，以及
对盘符根的递归 `Remove-Item` —— 后者按 PowerShell 的内置别名（`rm`、`ri`、`del`、`rd`…）与合法参数缩写（`-r` 即
`-Recurse`）识别。Windows 的**默认** cmd 路径刻意仍然只跑与方言无关的那道地板，所以在 cmd 里敲 `format C:` 不会被它拦住；
这是维持现状，不代表该命令安全，权限规则照常执行。

设计：`docs/design/powershell-support-lightweight.zh.md`。


---

## 5. `mcp.json` — MCP 服务器注册表

- **路径。**
  1. `~/.agentao/mcp.json`（用户级）—— 任何在该文件声明的 server name 都以此为准。
  2. `<cwd>/.agentao/mcp.json`（项目级）—— **仅可新增**：可以声明*新*的 server name，但不能覆盖用户级同名条目。冲突时打 warning + 跳过项目项。
- **Loader。** `mcp/config.py`。`env`、`headers`、`args` 和 `oauth.client_secret` 里的环境变量会被展开（`$VAR` 和 `${VAR}` 形式）。`headers` 或 `oauth.client_secret` 引用了未设置或为空的变量时，该服务器不会连接，报错写明变量名：否则 `"Authorization": "Bearer ${TOKEN}"` 在 `TOKEN` 未设置时会发出 `Bearer `，而 `Authorization` 头会关闭 OAuth。`env` 或 `args` 里未设置的变量展开为空字符串，并记一条写明变量名的警告。
- **工具名。** 每个工具注册为 `mcp_<server>_<tool>`，`[A-Za-z0-9_]` 以外的字符替换为 `_`。超过 64 个字符（Chat Completions 的上限）的名字，以及由含非 ASCII 字符的服务器名或工具名生成的名字，会被截断并加上一个由原始服务器名和工具名算出的 8 位哈希，每次连接都相同。仍然映射到同一名字的两个工具（`my-srv` 与 `my_srv`）不会都注册：先列出的保留这个名字，另一个不注册，并在 `agentao.log` 记一条错误。
- **失败行为。** 文件缺失 → 静默。文件不可读、不是普通文件（目录或命名管道）、不是合法 UTF-8、或 JSON 损坏 → 打一条带路径的 warning，然后退回默认值（该文件不贡献任何 server）。按 `utf-8-sig` 读取，带 BOM 的文件能正常加载。`/mcp add` 和 `/mcp remove` 会回写项目文件，因此改为拒绝：文件无法读成 JSON object、其 `mcpServers` 不是 object、或含有 JSON 无法表示的数、或 UTF-8 无法编码的文本（如孤立代理项 `"\ud800"`）时，打印错误并保持文件不变，因为覆盖写入会删掉其中所有 server。`save_mcp_config` 在同样情况下抛出 `McpConfigWriteError`。该 warning 走 `agentao` logger：只有在尚未挂上任何 handler 时才会到终端（Python 的 `lastResort`）。实际上 `settings.json` 的读取在此之前，`mcp.json` / `skills_config.json` 在 LLM client 挂上 file handler 之后，因此后两者只进 `agentao.log`。`agentao doctor` 三者都会呈现。

### Schema

```json
{
  "mcpServers": {
    "<name>": {
      "command": "...",
      "args": ["..."],
      "env": { "TOKEN": "$MY_TOKEN" },
      "trust": false
    },
    "<remote-name>": {
      "url": "https://.../mcp",
      "headers": { "Authorization": "Bearer $API_KEY" },
      "timeout": 30
    }
  }
}
```

| Transport | `type` | 必填键 | 可选键 |
|---|---|---|---|
| stdio 子进程 | `"stdio"`（或从 `command` 推断） | `command`、`args` | `env`、`trust`、`cwd`、`timeout` |
| Streamable HTTP | `"http"`（或从 `url` 推断） | `url` | `headers`、`timeout`、`trust` |
| SSE（legacy） | `"sse"` | `url` | `headers`、`timeout`、`trust` |

所有传输都接受 **`resources`**（默认 `true`）。`"resources": false` 会把该 server 从通用资源入口中隐去 —— `list_mcp_resources`、`list_mcp_resource_templates`、`read_mcp_resource`、`/mcp resources`，以及工具结果里 resource link 附带的 `read_mcp_resource` 提示 —— 显式点名它也会在发出任何请求之前被拒绝（`resources are disabled for server '<name>'`）。除 `true` 或缺省以外的任何值都按禁用处理。这三个工具只在至少一个已连接 server 声明了 MCP `resources` capability 时才注册；它们是只读的（只读模式和 plan 模式下都允许），无论 server 的 `trust` 如何都不弹确认。二进制资源保存到 `<working_directory>/.agentao/tool-outputs/mcp-resource_*`（权限 0600，与其他保存的输出一起 7 天后清理）；超过 10 MiB 的 blob 只报告、从不解码。`https://` 资源一律经由其 server 读取，从不直接抓取。详见 `docs/design/mcp-resources.md`。

所有传输也都接受 **`skills`**（默认 `false`）—— 即 MCP Skills 扩展（`io.modelcontextprotocol/skills`）的开关。只有 `true` 才算开启（非布尔值会被 `agentao doctor` 指出）。开启的 server 以 **discover 优先**方式连接（先发 `server/discover`，被拒再退回 `initialize`），在连接时、列出工具之后列出一次它的 skill；列出失败只关闭该 server 的 skill，工具照常可用。该扩展需要 **mcp 2.x**，且 server 协议版本不低于 **2026-07-28**、同时声明该扩展和 `resources`；不满足时 `/mcp list` 会说明原因，只说一次。每个 skill 以 `mcp:<server>:<SKILL.md URI>` 的名字进入目录，并标明来自哪个 server。激活时每个会话问用户一次（任何模式下都问，有 `allow` 规则也问；无人值守的运行一律拒绝），随后取回 `SKILL.md`，按 server 给出的条目核对大小、SHA-256 摘要和 frontmatter。其余文件用 `read_skill_file` 读取，只接受该 skill 清单里列出的文件。一旦加载了 MCP skill，`run_shell_command`、派生可执行 shell 的子代理、以及对其他 server 的 `read_mcp_resource` 都会询问，直到 `/clear` 为止；`deny` 规则仍然拒绝。`SKILL.md` 超过 100,000 字节的 skill 列为不可用（激活后它随每次请求发送；长内容应放进辅助文件，由 `read_skill_file` 分页读取）。skill 内容从不写入 `.agentao/tool-outputs/`，但 replay 文件和 `agentao.log` 会原样保留工具结果，包括 MCP skill 内容，之后用 `read_file` 读取它们不受闸门限制。会话恢复不会重新激活 MCP skill，并会在恢复的对话记录中隐去 MCP skill 的内容。不支持：`"dynamic"` skill（列为不可用）、持久化的批准、磁盘缓存、不重启就刷新列表。经 ACP 传入的 server 永远没有 `skills`。详见 `docs/design/mcp-skills.md`。

所有传输也都接受 **`refresh_tools`**（默认 `false`）。只有 `true` 才算开启（非布尔值会被 `agentao doctor` 指出）。关闭时，server 的工具就是它在连接时列出的那些，整个会话不变，它发来的 `notifications/tools/list_changed` 会被忽略。开启时，这个通知会把该 server 的列表标为过期；在下一次模型请求之前（轮次进行中也一样），在 `min(10 秒, startup)` 内重新列出工具（超时则保留现有工具、记一条警告，不影响其他 server 的结果，下一个通知再试），并只替换该 server 已注册的工具：被删除的工具注销，新增的工具按常规的命名和冲突规则注册。那次请求之前的多个通知只花一次 `tools/list`；列表未变时注册表不动；重新列出失败时保留现有工具并记一条警告。重连也会重新列出工具，并以同样方式更新注册表，不再多发一次 `tools/list`；之前连接失败、随后首次连接成功时也一样：启动时需要登录的 server 在 `/mcp login` 之后就能拿到工具，无须重启。`/mcp reconnect <name>` 手动重连一个 server——这是启动时连接失败、随后恢复的 server 的恢复手段；开启 `refresh_tools` 时它的工具在同一会话加载，未开启时命令只报告连接状态，重启后才加载工具。如果它是第一个声明 `resources` 的 server，三个 resource 工具也在这时注册（仍受 `disable_tools` 和 `enabled_tools` 约束，也不会覆盖同名的宿主工具）；它的 MCP skills 仍需重启。已知限制：使用 `refresh_tools` 时，每个 `Agentao` 应使用独立的 MCP 管理器；两个 agent 共用一个管理器会共用变化标记，只有先发请求的那个能看到变化。工具变化会改变发给服务商的工具列表，所以它对工具部分的提示缓存会重新开始。已经在运行的子代理保留派生时拿到的工具。详见 `docs/design/mcp-tool-list-changed.md`。

所有传输也都接受 **`images`**（默认 `false`）。只有 `true` 才算开启（非布尔值会被 `agentao doctor` 指出）。关闭时，工具结果中的 `image` 块以一行 `[image: <mime>, <size>]` 到达模型。开启时，第一张通过检查的图片（不超过 20 MB、base64 合法、按字节识别为 PNG、JPEG、GIF 或 WebP）只附在模型下一次请求中的该工具结果上，它的说明行带 `sha256=<hash>`；历史、replay、hook、会话文件和 `agentao.log` 只保留文本。每次请求一张：一批调用中取计划顺序的第一个。端点拒绝时不带图片重发一次；错误表明该端点在该位置不接受图片部分时，在该 `Agentao` 实例的生命周期内（`/new` 和 `/sessions resume` 之后仍保留）对该 `(api_format, base_url, model)` 不再附图片。带图片的请求失败时只报告 HTTP 状态码和异常类名。详见 `docs/design/tool-result-media.md`。

URL 类 server（`http` 或 `sse`）默认使用 **OAuth**，不需要任何键来开启。以下情况不适用：stdio server、`"oauth": false`，以及 `headers` 里已经带 `Authorization`（不区分大小写）的 server。带 `Bearer` 质询的 401 会把 server 标记为 `needs login`；agentao 从不自己打开浏览器。登录方式是 CLI 里的 `/mcp login <name> [--no-browser]`，或 shell 里的 `agentao mcp login <name> [--no-browser]`；`agentao run` 和 ACP 会话从不发起登录，它们会在该 server 下一次连接或调用时读取新凭据。可选的 **`oauth`** 对象接受 `client_id`、`client_secret`（需要同时有 `client_id`，支持 `$VAR` 展开）、`callback_port`（1–65535 的整数）、`redirect_host`（`localhost` 或回环地址）、`profile`（非空字符串，首尾不能有空白，精确比较）和 `authorization_params`（值为字符串的对象，追加到授权 URL，例如 Google 签发 refresh token 需要的 `{"access_type": "offline", "prompt": "consent"}`；登录自己设置的参数，如 `state`、`scope`、`resource`，会报错）；其他键，或者既不是 `false` 也不是对象的值，都是配置错误。没有 `scopes` 键：登录时申请的是 server 在 401 中指明的 scope。不带 token 也能完成握手、只拒绝 `tools/call` 的 server（Google 的远程 MCP server 就是这样）同样可以登录：握手成功时，登录会去 `/.well-known/oauth-protected-resource` 查找 RFC 9728 受保护资源元数据，并据此开始授权流程。不设 `client_id` 时，agentao 以公共客户端 `agentao` 的身份动态注册。凭据保存在 **`~/.agentao/mcp-oauth/`**，每个规范化后的 server URL 加 `oauth.profile` 一个 JSON 文件（文件 0600、目录 0700，原子写入），不使用操作系统钥匙串。URL 相同且都没有档案的两个名字共用一份凭据；给每个名字设置各自的 `profile`，就能以两个账号登录同一 URL。设了档案的条目从不回退到该 URL 无档案的凭据，`/mcp logout` 只删除它自己档案的凭据，档案出现之前保存的凭据仍是无档案的那一份。token 在过期前 60 秒自动刷新，收到 401 后再刷新一次；刷新被拒时 server 回到 `needs login`，网络故障只报普通错误。启动时就需要登录的 server，要重启后才会加载它的工具；除非它设置了 `"refresh_tools": true`，并且你在该会话里用 `/mcp login` 登录（从 shell 登录是另一个进程，到不了正在运行的会话）。经 ACP 传入的 server 总是 `"oauth": false`。限制：在 mcp 1.x 上 SDK 不检查授权服务器的 `iss`（RFC 9207），在 mcp 1.26 上每次登录都会注册一个新客户端；`403 insufficient_scope` 会被报出，但重新登录不能解决；登录会读取 SDK 的内部字段，所以移动了这些字段的 SDK 版本会让登录停止并给出提示，已经登录的 server 不受影响。详见 `docs/design/mcp-oauth.md`。

> **`env` 与基础环境。** stdio server 的 `env` 条目是叠加在一份**已被清洗**的 agentao 环境之上的：`mcp/client.py` 通过 `build_child_env()` 构造子进程环境，会剔除 agentao 自己的凭据（`HARNESS_ENV_KEYS`：provider key，以及 `web_search` 的 `TAVILY_API_KEY` / `JINA_API_KEY`）。原本靠*继承* `GEMINI_API_KEY`、`OPENAI_API_KEY`、`TAVILY_API_KEY` 等变量工作的 MCP server 现在会拿到 401 —— 请在 `env` 里显式传（`{"GEMINI_API_KEY": "$GEMINI_API_KEY"}`，它在清洗之后才应用），或设 `AGENTAO_SCRUB_CHILD_ENV=0`（§2）恢复完整继承。环境里的其他变量照常继承，不受影响。

**传输选择（`mcp/config.py :: resolve_transport`）。** 可选的 `type` 字段选择传输：`"stdio"` / `"sse"` / `"http"`（别名 `"streamable-http"` / `"streamable_http"` 归一到 `"http"`）。省略 `type` 时按以下规则推断：`command` → stdio，`url` → **Streamable HTTP**。因此裸 `{"url": ...}` 表示 Streamable HTTP——旧版 SSE 传输需显式写 `"type": "sse"`。未知的 `type`、或缺少所需键的传输，会**快速失败**（`McpTransportConfigError`），而不是静默连到错误的协议。

> **迁移（破坏性变更）。** 裸 `url` 的 server 以前表示 SSE，现在默认走 Streamable HTTP 传输（即 MCP 规范中替代已弃用 HTTP+SSE 传输的方案）。如果你的 server 是旧版 SSE 端点，请在其条目中加上 `"type": "sse"`。

> **重定向（URL 传输）。** 安装的 `mcp` 为 2.2 及以上（agentao 接受 `mcp>=1.26.0,<3`，全新安装就会装到它）或 1.x 线的 1.30 时，SDK 只跟随不离开端点源的重定向（协议、主机、端口都相同，或同一主机上 `http` → `https`）。其他重定向——包括只换了端口的——会让连接失败，报错为 `Redirect to <url> not followed; use that URL as the endpoint…`：把报错里的 URL 填进 `url` 即可。从 `https` 降级到 `http` 的重定向则报 `Redirect to <url> not followed: it would downgrade this HTTPS endpoint…`，并给出应尝试的 `https` URL——填那个，不要填明文 `http` 的目标地址。改 `type` 没有用，因为 SSE 传输同样遵守这条规则，所以 agentao 不会给这个错误附加「设 `"type": "sse"`」的提示。更早的 SDK 会跟随这类重定向。

**`timeout`** 接受两种形式（`mcp/config.py :: resolve_timeouts`）：

- **int / float**（旧形式）—— *连接 / 启动*阶段的秒数（默认 `60`）：约束 URL 传输的 HTTP 连接建立**以及** `initialize()` / `list_tools()` 握手（所有传输都生效）。单次工具调用**不设上限**（沿用 MCP SDK 默认值）。现有配置行为不变。
- **对象 `{ "startup": int, "request": int }`** —— 两个键都可选。`startup` 即上述连接/握手上限（默认 `60`）；`request` 约束初始化后的*每次工具调用*（省略则不设上限）。不配 `request` 时，挂起的工具调用在 stdio 下永不自终止，在 SSE 或 Streamable HTTP 下也要连续约 300 秒收不到 server 的数据才断开——配上 `request` 才能确定性封顶（`request` 超过 300 秒时还会同步抬高这个读超时）。提前结束的调用（超过 `request`，或因轮次被取消而放弃，比如 Ctrl+C、ACP `session/cancel`）会立即向模型报告错误或取消。server 端收到什么，取决于装的 SDK 版本。**mcp 2.x** 下，Agentao 会发送 `notifications/cancelled`，遵守它的 server 会停止这次调用。**mcp 1.x** 下什么都不会发送：server 不知道调用已被放弃，工具可能一直运行到结束，副作用也会照常发生。这是 1.x 的已知限制，不会在 1.x 上修复，因为 1.x 只接收严重缺陷和安全修复。需要工具在取消时真正停下来的场合，请安装 mcp 2.x（`mcp>=2`）。无论哪个版本，server 已经完成的工作都不会回滚。

```json
"slow-server": { "url": "https://...", "timeout": { "startup": 15, "request": 90 } }
```

工具会以 `mcp_{server}_{tool}` 名称注册。完整生命周期请见 `CLAUDE.md` 的 "MCP" 段。

> 如果 MCP 后续单独有了 user-facing feature 文档（`features/mcp.md`），请同步更新 §1 表中这一行的链接。

---

## 6. `.agentao/acp.json` — ACP 子代理注册表

- **路径。** 仅 `<cwd>/.agentao/acp.json`。**没有用户级变体**——ACP 服务器明确按项目隔离。
- **Loader。** `acp_client/config.py::load_acp_config`（解析后通过 `acp_client/models.py::AcpServerConfig.from_dict` 转为 `AcpServerConfig`）。
- **失败行为。** `command` / `args` / `env` / `cwd` 缺失会在配置加载时抛 `AcpConfigError`——直接启动失败。文件不可读、不是合法 UTF-8、JSON 损坏、或路径不是普通文件，同样如此：这个面 fail closed，且所有失败都以 `AcpConfigError` 形式抛出，不会变成裸 traceback。按 `utf-8-sig` 读取。
- **热加载。** CLI 监听文件 mtime；编辑会在下一次 inbox 轮询时被发现（`cli/acp_inbox.py`）。
- **子进程环境。** ACP 服务器是从配置里拉起的第三方二进制——和 MCP 服务器处在同一信任位置——所以它的基础环境来自 `capabilities/process.py::build_child_env()`，**不会**继承 agentao 自己的 provider 凭据和 `web_search` 密钥（`TAVILY_API_KEY`、`JINA_API_KEY`）。原本靠继承 `OPENAI_API_KEY` 跑通的 server 现在会拿到 401；请在它的 `env` 块里显式声明，或设 `AGENTAO_SCRUB_CHILD_ENV=0` 在整个进程范围恢复完整继承。

### Schema

```json
{
  "servers": {
    "<name>": {
      "command": "/abs/or/PATH/binary",
      "args": ["..."],
      "env": { "TOKEN": "$MY_TOKEN" },
      "cwd": ".",
      "description": "human-readable",
      "capabilities": { "chat": true, "web": true },
      "autoStart": true,
      "startupTimeoutMs": 10000,
      "requestTimeoutMs": 60000,
      "maxRecoverableRestarts": 3,
      "nonInteractivePolicy": { "mode": "reject_all" }
    }
  }
}
```

| 键 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `command` | string | 是 | — | 绝对路径或可在 PATH 中解析的可执行文件。 |
| `args` | string[] | 是 | — | 空列表 `[]` 合法。 |
| `env` | object | 是 | — | 值支持 `$VAR` 环境变量展开。在基础环境清洗**之后**应用——见上方说明。 |
| `cwd` | string | 是 | — | 相对路径会按 `project_root` 解析为绝对路径。 |
| `description` | string | 否 | `""` | 自由文本。 |
| `capabilities` | object | 否 | `{}` | 自由 KV（如 `chat`、`web`、`role: "worker"`）。loader 不做强校验。 |
| `autoStart` | bool | 否 | `true` | 为 `false` 时服务在首次调用前保持冷启状态。 |
| `startupTimeoutMs` | int | 否 | `10000` | 握手预算。 |
| `requestTimeoutMs` | int | 否 | `60000` | 单次请求预算。 |
| `maxRecoverableRestarts` | int | 否 | `3` | 可恢复型子进程死亡时的自动重启上限；首次成功一轮后清零。 |
| `nonInteractivePolicy` | object | 否 | `{"mode": "reject_all"}` | **只**接受对象形式——裸字符串形式会被拒绝并提示迁移信息。`mode` 合法值：`"reject_all"`、`"accept_all"`。 |

完整 ACP 语义 → [CLI 8 · `/acp`](../../developer-guide/zh/cli/8-mcp-acp-plugins.md) 与 [开发者指南 3.4](../../developer-guide/zh/part-3/4-reverse-acp-call.md)。

---

## 7. `.agentao/skills_config.json` — 禁用 skill 列表

- **路径。** `<项目根>/.agentao/skills_config.json`（仅项目级）。只在项目受信任时读取（§12）；未受信任项目的文件被忽略，在那里执行 `/skills disable|enable` 只改变本次会话。
- **Loader。** `skills/manager.py`。
- **失败行为。** 文件缺失 → 静默。文件不可读、不是普通文件（目录或命名管道）、不是合法 UTF-8、JSON 损坏、顶层不是对象、或 `disabled_skills` 的值不是数组 → 打一条带路径的 warning，然后退回默认值（不禁用任何 skill）；数组里的非字符串条目会被丢弃并打 warning，其余保留。按 `utf-8-sig` 读取，带 BOM 的文件能正常加载。该 warning 走 `agentao` logger：只有在尚未挂上任何 handler 时才会到终端（Python 的 `lastResort`）。实际上 `settings.json` 的读取在此之前，`mcp.json` / `skills_config.json` 在 LLM client 挂上 file handler 之后，因此后两者只进 `agentao.log`。`agentao doctor` 三者都会呈现。
- **写入行为。** `/skills disable` 与 `/skills enable` 做的是**单个名字**的读—改—写：先拿 `skills_config.json.lock` 上的 `filelock`（10 秒，与 `skills/registry.py` 同一套协议），**读和写都在锁内**，再经同目录临时文件 + `os.replace` 换入。文件里其余的禁用名字、以及其余的配置字段都会保留 —— 包括本进程启动之后由第二个 agentao 进程写入的；「已经禁用／未禁用」也以文件为准，而不是以本进程构造时读到的那份快照为准。写入路径的解析**比上面的加载严格**：JSON 损坏、顶层不是对象、`disabled_skills` 不是数组、数组里有非字符串条目、或解码失败，都会**拒绝写入**并返回带路径的错误 —— 加载时那套宽容视图一旦被写回去，删掉的正是文件里原有的那些名字。锁超时或写入失败同理。以上任一情况下，文件、内存集合、已激活技能三者都不动，也不会报告成功。该锁只约束遵循同一协议的 agentao 进程；文本编辑器同时保存不在保证范围内。

### Schema

```json
{
  "disabled_skills": []
}
```

| 键 | 类型 | 说明 |
|---|---|---|
| `disabled_skills` | string[] | 要从自动发现中**排除**的 skill 名。CLI 里用 `/skills disable <name>` 管理。被禁用的 skill **激活时也会被拒绝** —— `activate_skill` 工具、`/skills activate`、以及继承该集合的子代理都一样（子代理继承的是它启动那一刻的集合：运行中的子代理收不到之后的禁用，要到下一个子代理才生效）。工具侧回答「Unknown skill」（对想激活它的调用方而言，被禁用的 skill 就是不存在）；`/skills activate` 则直接说明状态与补救办法。要激活须先 `/skills enable <name>` 重新启用。这份名单**从不与扫描结果对账**：一次扫不到该 skill 的 reload（共享盘未挂载、目录运行中被改名）会原样保留名字、也不写盘，于是 skill 回来时仍是禁用状态 —— 扫描分不清「已删除」和「此刻发现不到」，而禁用本身是激活门禁，猜错就等于静默把这个 skill 重新放行给模型。只有 `/skills disable` / `/skills enable` 会改动名单；代价是名字可能比它禁用的 skill 活得更久 —— 这类名字会在 `/skills list` 里单列为 **Disabled, not found by the last scan**，而 `/skills enable <name>` 不论该 skill 当前是否存在都能清掉它。 |

skill 的发现与激活规则见 [开发者指南 5.2](../../developer-guide/zh/part-5/2-skills.md)。

---

## 8. `AGENTAO.md` — 项目说明

- **路径。** `<cwd>/AGENTAO.md`。可选。不存在时改读 `<cwd>/AGENTS.md`（跨工具通用的 [agents.md](https://agents.md/) 约定）。只用第一个存在的文件，两者从不合并，也不在 `<cwd>` 以下做嵌套查找。`AGENTAO.md` 存在但读取失败时，不会退而读 `AGENTS.md`。
- **Loader。** `prompts/helpers.py::load_project_instructions`，构造时调用一次；文件存在时其内容会被前置到 system prompt。
- **信任。** 两个文件都按原样从工作目录读取。因此克隆来的仓库、或存放租户上传文件的工作目录，都能把指令放进 system prompt —— 而 `AGENTS.md` 远比 `AGENTAO.md` 常见。不希望读取任何文件的宿主可传 `Agentao(project_instructions="")`，两个文件都会跳过。
- **Schema。** 自由 Markdown，无强制结构。

prompt 组成规则与约定见 [开发者指南 5.6](../../developer-guide/zh/part-5/6-system-prompt.md)。

---

## 9. 记忆库（`memory.db`）

- **路径。**
  - 项目：`<cwd>/.agentao/memory.db`
  - 用户：`~/.agentao/memory.db`
- **格式。** SQLite；schema 由 `memory/manager.py::MemoryManager` 拥有。**不要手编辑**。
- **删除是软删除，所以库文件不会变小。** `/memory delete`、`/memory clear` 和 `MemoryManager.wipe_all()` 都只是打上 `deleted_at`；行里的 `content` 原文还在 `memory.db` 里，只是任何读路径都不会再返回它。只有你自己 `DELETE` 加 `VACUUM`、或者直接处理掉这个文件，那些字节才真的消失 —— 要在清除之上建「抹除」承诺的话，这条是关键。
- **长期记忆文件也不在这里**（0.6.0）。`build_from_environment()` 开启两个由模型用文件工具编辑的 Markdown 文件：`~/.agentao/memory/user.md` 和 `~/.agentao/memory/projects/<name>-<hash12>.md`。裸构造的 `Agentao(...)` 不开启，传了 `memory_manager=`、或 `filesystem=` 不恰好是 `LocalFileSystem` 的工厂调用也不开启；`memory_dir=` 可以换一个根目录，`None` 表示关闭。每个文件在 prompt 里最多显示 4 KB，并已脱敏。见[开发者指南 5.5](../../developer-guide/zh/part-5/5-memory.md#markdown-记忆文件)。
- **会话摘要不在这里**（0.6.0）。`build_from_environment()` 把它们追加到 `~/.agentao/memory/projects/<name>-<hash12>.sessions.jsonl`，每行一个 JSON 对象，项目里任何位置启动的会话共用；裸构造的 `Agentao(...)` 除非传了 `memory_dir=`，只放在内存里；注入的 `memory_manager=` 放在它自己的存储里。清除就是删掉这个文件。0.5.x 写进 `session_summaries` 表的摘要还留在库里，但不再被读取。见[开发者指南 5.5](../../developer-guide/zh/part-5/5-memory.md#会话摘要)。
- **优先级。** 两个 DB 独立读取；prompt 渲染器都会看到。Project 不会覆盖 user。
- **没有配置 user store 时。** user scope 的写入会改存为 `project` —— 裸构造的 `Agentao(...)` 一直是这个行为，因为它的 manager 只带 project store。但不再无声：显式的 `scope="user"` 记 warning，推断出来的（`user_` 前缀的 key、`preference` / `profile` 标签）以 debug 记进 `agentao.log`。两条都不写 key 和 value。想要 user scope，就给 manager 传 `user_store=` —— `agentao.embedding.build_from_environment()` 就是这么做的。（#260）
- **子代理也写这里 —— 但一个字也不从这里读。** 子代理的 `save_memory` 走**父级**的 manager，所以它存下的记忆落在同一批库、同一个 scope 里；宿主注入过 manager 的话也会经过它（#260）。它记忆的其余部分都归自己：自 #234 起它建在 transient（`:memory:`）库上，**会话摘要**与结晶器的审阅提案都留在那里，随它一起丢弃 —— 在此之前这两样都落进上面那个项目库，因为子代理的默认值打开的正是同一个文件。那个库同时也是空的，这是同一个决定的读侧：**子代理没有 `<memory-stable>` 块，也没有召回**，只靠父级最近的**对话消息**（`parent_context`）交代背景，而那里面不含任何记忆 —— 所以它能存下一条自己读不回来的长期记忆。#234 之前子代理写进项目库的行没有任何来源标记；`/clear` 与 `/memory clear` 会清掉全部会话摘要和全部长期记忆，但都碰不到审阅队列。（#234）

完整 schema、表结构、生命周期 → [开发者指南 5.5](../../developer-guide/zh/part-5/5-memory.md)。

---

## 10. Run spec —— `agentao run` 调用规约

- **路径。** 无固定位置 —— `agentao run --spec PATH`（YAML 或 JSON），或从 stdin 管道传入。
- **加载器。** `agentao/cli/run.py::_load_spec` + `_parse_spec_text` → `RunSpec.model_validate`。模板渲染：`cli/run_template.py::render_spec`。
- **作用域。** 每次调用一份；不与任何全局文件合并。

### Schema（顶层）

| 字段 | 类型 | 说明 |
|---|---|---|
| `prompt` | `str` | CLI 合并 + 渲染后必填。可模板化。 |
| `instructions` | `str?` | 可模板化。`.strip()` 后非空时通过 `Agentao(project_instructions=…)` 注入，并跳过 `AGENTAO.md`。 |
| `parameters` | `list[RunParameter]?` | 子 schema 见下；重名直接拒绝。 |
| `cwd` | `str?` | 工作目录；默认 `os.getcwd()`。 |
| `model` / `base_url` | `str?` | LLM 覆盖项。 |
| `permission_mode` | enum | `read-only` / `workspace-write` / `full-access` / `plan`。 |
| `interaction_policy` | `"reject"` \| `"deny"` | 默认 `reject`：需要审批的调用结束运行（退出码 3）。`deny`（0.5.16）把它拒绝回模型，并列入结果的 `denials`。两种策略下 `ask_user` 都结束运行。 |
| `max_denials` | `int?` | 仅用于 `deny`（否则退出码 2）。拒绝回模型的调用次数上限，超过后下一次按 `reject` 结束运行。默认 5，`>= 0`。 |
| `permissions` | `{allow, deny}` | `RunPermissionRule` 列表。Spec 不允许手写 `action:` —— 由 loader 注入。 |
| `max_iterations` | `int?` | 默认 100。 |
| `skills` | `list[str]?` | 必须已存在；缺失 skill 退出 2。 |
| `thinking` | `str?` | 思考深度，取值同 `/thinking`：一个级别，或用 `off` 清除 `LLM_EXTRA_BODY` 设的级别。写入线路读取的字段（`agentao/llm/thinking.py`）。`--thinking` 优先。多于一个词，或 `anthropic-messages` 上不在 `low\|medium\|high\|xhigh\|max` 之内的级别，退出 2。YAML 裸写的 `off` 也接受。 |
| `replay` | `bool?` | 权威；设置后绕过 factory 的磁盘自动加载。 |
| `output` | `{format: "text"\|"json"}?` | 等效于 `--format`。 |

`RunSpec` 的 `extra="forbid"` —— 顶层未知字段会失败。

### `parameters[]` 子 schema（`RunParameter`）

| 字段 | 类型 | 说明 |
|---|---|---|
| `name` | `str` | 必须符合 ASCII 标识符（`[A-Za-z_][A-Za-z0-9_]*`）**且**不是 Jinja 保留名（常量 `true/True/false/False/none/None`、关键字 `for/if/in/set/…`、runtime 注入名 `self/parent`）。 |
| `required` | `bool` | 与 `default` 互斥。 |
| `default` | `str?` | v1 只支持字符串。若同时配置 `choices`，`default` 必须在其中。 |
| `choices` | `list[str]?` | 枚举式校验。 |

`RunParameter` 的 `extra="forbid"` —— 像 `requierd:` 这种拼写错误会被校验拒绝。

### `--param KEY=VALUE`（CLI）

- 可重复。只在**第一个** `=` 处切分 —— value 可以包含更多 `=` 字符。
- 空 key 或缺 `=` → exit 2 "expected KEY=VALUE"。
- 重复 key → exit 2 "supplied multiple times"（不做 last-wins）。
- 非标识符 key → exit 2，附带 identifier-rule 的提示。

### 模板渲染

- Jinja2 `SandboxedEnvironment` + `StrictUndefined` + `keep_trailing_newline=True`、`autoescape=False`。
- 仅 `spec.prompt` 与 `spec.instructions` 走渲染。
- 触发规则（两侧都空时不调用 Jinja2）：

  | `spec.parameters` | CLI `--param` | 行为 |
  |---|---|---|
  | 空 / 未设置 | 空 | no-op（字面量 `{{ }}` 原样透传）。 |
  | 空 / 未设置 | 非空 | exit 2（unknown parameter）。 |
  | 非空 | 任意 | 校验 + 渲染。 |

- 渲染期错误 → exit 2 / `invalid_spec`：
  - `SecurityError` → "sandbox-blocked operation"。
  - `UndefinedError`（StrictUndefined） → "template uses undefined variable 'X' (declare it in spec.parameters)"。
  - `template.render()` 抛出的其他任意异常（`ZeroDivisionError`、`TypeError`、`TemplateNotFound` 等）→ "template error in spec.\<field\>: …"。

### 退出码（`agentao run`）

| Code | 含义 |
|---|---|
| 0 | OK |
| 1 | 运行时错误，或 turn 没有产出答案（`runtime_error`、`empty_response`、`length_truncated`、`doom_loop`、`hook_stop`） |
| 2 | 无效用法 / 无效 spec |
| 3 | 权限拒绝或需要交互 |
| 4 | 达到最大迭代次数 |
| 130 | 被打断（SIGINT） |
| 143 | 被终止（SIGTERM）。0.5.23 起；此前为 `130` |

`error.type` 用于区分共用同一退出码的不同结果。每一个被运行时分类为无完整答案的 turn（下表六种 `reason`）退出码都为 1 而不是 0——这样流水线就不会把它们当成成功；这是一套单一封闭的词表，不存在未被分类的结束。`error.reason` 携带精确变体——请基于 `reason` 分支，而不是 `message`：

| `type` | `reason` | 含义 |
|---|---|---|
| `empty_response` | `no_output` | 模型什么都没输出。 |
| `empty_response` | `reasoning_only` | 只有推理，没有答案正文。 |
| `length_truncated` | `length_truncated` | 输出在 token 上限处被截断——要么是工具调用的参数被截断（harness 随即中止该 turn），要么是最终答案在半句处被切断。 |
| `doom_loop` | `doom_loop` | 模型重复同一个调用，直至检测器 halt 了该 turn。 |
| `hook_stop` | `hook_stop` | 某个插件 hook 把这个 turn 结束了。`PreToolUse` 与 `PostToolUse` / `PostToolUseFailure` 经由 `continue: false` 走到这里；`UserPromptSubmit` 拦截或停止提示时也走到这里，此时模型还没被调用。 |
| `runtime_error` | `llm_error` | LLM API 调用失败（provider 错误 / 限流 / 认证）且重试后仍失败；message 里带 provider 的真实报错。 |

`empty_response` 表示模型什么都没说；`length_truncated` / `doom_loop` 表示 harness 停掉了一个不收敛的 turn；`hook_stop` 表示是你自己的配置主动把它停了；`llm_error` 表示 provider 调用失败。它们都在最后判定，因此权限拒绝、max-iterations、取消或抛出的错误都会保留各自更具体的退出码。

`max_iterations` 是 `agent.last_turn` 上的第七种 `reason`，但它永远不会出现在这张表里：它同时会翻起一个 sticky 的 transport 标志，而 `_classify_outcome` **先**判那个标志，所以 `agentao run` 对它的退出码是 **4**，不是 1。

turn 可能在**执行过工具之后**以这种方式结束——模型可能已经完成工作，只是没有做总结。`tool_calls` 会报告实际执行了多少次，其副作用**已经落盘**，因此 `empty_response` 失败**不**意味着工作区未被改动。

完整设计动机 → [run-spec-parameters.zh.md](../design/run-spec-parameters.zh.md)。

---

## 11. 插件 hooks —— `hooks/hooks.json`

agentao 在一个 turn 的八个位置执行的 shell 命令。这个文件随插件走、不放在 `.agentao/` 下：manifest 没有
声明 `hooks` 时，会在 `<plugin>/hooks/hooks.json` 自动发现；manifest 的 `hooks` 键也可以给一个路径、
一组路径，或直接内联一个对象。

**两套契约，按文件形状逐文件选定** —— 从 Claude Code 配置拷过来的文件不带任何可供门控的标记，所以解析器
看的是条目本身。带 `hooks: []` 数组且没有 `type` 的条目属**官方**形状；带 `type` 且没有数组的属 agentao 的
**扁平**形状。条目之间互相矛盾的文件整份作废（它同时自称两种形状）；两个键都没有的单个条目只是一个畸形
handler，单独告警，所以一处笔误不会让一份能用的文件整体失效。显式的 `"contract"` 键可覆盖自动识别；取值
不认识则禁用该文件。

**整个文件失败时停止启动（0.5.28，#760）。** 以下情况导致整个文件失败：声明的 hooks 文件不存在，文件无法读取或不是合法 JSON，顶层不是对象，`"contract"` 不认识，条目与 contract 或彼此之间不一致。内联 `hooks` 对象中的同类错误同样算。任何一种都会在注册任何东西之前结束插件加载，所以插件绝不会在缺少它自带的 hook 时运行。交互式 CLI 不会启动，ACP 会话失败，`agentao run` 以退出码 `1` 结束，错误信息为 `plugin load failed: plugin hooks configuration could not be loaded: …`，并给出插件名、目录和原因。被跳过的**单条规则**仍只是警告：agentao 未实现的事件、`http` / `agent` handler、`Stop` 上的 `prompt`。所以为 Claude Code 编写的 hooks 文件仍能加载。

**带 hook 的插件要么整体加载，要么停止启动（0.5.28，#761）。** 加载器在注册任何东西之前，先解析并检查所有插件的 skill 和 agent。如果一个带有至少一条 agentao 会执行的 hook 规则的插件中，有 skill 或 agent 无法加载（command 映射条目既无 `source` 也无 `content`，或 `source` 不存在；插件内两个 skill、command 或 agent 同名；名字已被占用；使用了保留的 `mcp:` 前缀），启动按上文方式停止，错误信息为 `plugin load failed: a plugin with hooks could not be loaded: …`。不带这类规则的插件出现同样失败时，失败写入日志并在 `/plugins hooks` 中显示，该插件的任何部分都不加载：没有 skill、agent、MCP 服务器或 hook。其他插件照常加载。agentao 跳过的规则不算 hook。不覆盖的情况：发现阶段被丢弃的插件（`plugin.json` 损坏）根本不会读取其 hooks；MCP 服务器同名冲突只丢弃该插件的服务器。

| 契约 | 形状 | 状态 |
|---|---|---|
| `agentao-v1` | 扁平：handler 直接挂在事件数组下 | **冻结。** 行为与 0.4.21 之前完全一致 |
| `claude-code@profile-1` | 官方：事件 → matcher 组 → `hooks[]` → handler | Claude Code hook 契约的一个**列举式 profile** |

### Schema —— 官方形状（`claude-code@profile-1`）

```json
{
  "PreToolUse": [
    {
      "matcher": "Read|Write",
      "hooks": [
        { "type": "command", "command": "./guard.sh ${CLAUDE_PLUGIN_ROOT}", "timeout": 600 }
      ]
    }
  ]
}
```

| 键 | 必填 | 默认 | 说明 |
|---|---|---|---|
| *（事件名）* | 是 | — | 取 `PreToolUse`、`PostToolUse`、`PostToolUseFailure`、`UserPromptSubmit`、`Stop`、`SessionStart`、`SessionEnd`、`PreCompact` 之一。其余事件不在 profile 内 |
| `matcher` | 否 | 全匹配 | 一个**字符串**。`re.fullmatch` 语义，`*` 与 `""` 是通配符 —— `ead` **匹配不上** `Read`。工具事件上比工具名，`SessionStart` 比 `source`，`SessionEnd` 比 `reason`，`PreCompact` 比 `trigger`。不是合法正则的 pattern 按字面文本比较，并在文件加载时报一条插件警告 |
| `hooks[].type` | 是 | — | 只支持 `command`。`prompt`、`agent`、`mcp_tool`、`http` 会被跳过并告警（agentao 的 `prompt` hook 是同名的另一个特性） |
| `hooks[].command` | 是¹ | — | shell 字符串，在 `/bin/sh` 下执行 |
| `hooks[].args` | 否 | — | exec 形式；用它代替 `command` 可绕过 shell |
| `hooks[].timeout` | 否 | `600`（`UserPromptSubmit` 为 `30`） | 秒 |
| `hooks[].shell` | 否 | — | **忽略并告警。** 实测：Claude Code 2.1.251 也在 `sh` 下执行命令 hook，同样不兑现该字段 |
| `hooks[].async`、`asyncRewake`、`if` | 否 | — | **跳过该规则并告警** —— agentao 没有后台 hook runner，而 `if` 是权限子特性、不是一个字段 |
| `hooks[].once`、`statusMessage` | 否 | — | 认识，但无效果 |

¹ `command` 与 `args` 二选一；两者皆无的 handler 会被跳过。

**`SessionStart` / `SessionEnd`实际上报什么。** 这两个事件的 `matcher` 就是拿这两个字段来比的，
所以匹配其他取值的规则永远不会触发：

| 入口 | `SessionStart.source` | `SessionEnd.reason` |
|---|---|---|
| 交互式启动 | `startup` | —— |
| 交互式退出（`/exit`、`/quit`） | —— | `prompt_input_exit` |
| `agentao --resume`（加载成功） | `resume` | —— |
| `agentao --resume`（加载失败，CLI 照常启动） | `startup` | —— |
| `/sessions resume`（加载成功） | `resume` | `resume` |¹
| `/sessions resume`（加载失败） | —— | —— |
| `/clear` 与 `/new` | `clear` | `clear` |
| `agentao run` | `startup` | `other` |

¹ 仅派发 hook。`/sessions resume` 不会持久化被切走的会话（它一直如此）；事件只报告这个边界，
不改变该命令保存什么。

**ACP** 上这两个事件同样会发，走它自己的路径：

| ACP 路径 | `SessionStart.source` | `SessionEnd.reason` |
|---|---|---|
| `session/new` | `startup` | —— |
| `session/load`，以及被首次 `session/new` 消费的启动 `--resume` | `resume` | —— |
| 启动 `--resume` 没找到可恢复的、回退成新建 | `startup` | —— |
| 会话真正关闭（客户端断连、服务器关停） | —— | `other` |
| 加载失败、重复加载、取消单轮 | —— | —— |

新建或加载一个会话**不意味着**另一个会话结束 —— ACP 同时持有多个会话；取消单轮也不是会话结束。
`SessionStart` 在历史恢复之后、会话可以跑 turn 之前派发，所以 hook 注入的 `additionalContext`
排在首轮 prompt 前面。它的用户提示（exit 2）以 `session/update` 分片送达，尽力而为：`session/new`
上提示先于告知客户端新 sessionId 的响应，关闭时流可能已经没了。

**成功的 full 压缩**之后 `SessionStart` 也会以 `source: "compact"` 派发 —— 手动 `/compact`、
自动阈值层、以及 API 溢出的第一级。`microcompact` 与 `minimal_history` **不派发**（它们是裁剪而非重建），
被取消、失败、跳过的压缩同样不派发。session id 不变，不发 `SessionEnd`，不跨越 replay 或记忆会话边界：
只跑 hook。hook 注入的上下文在下一次模型请求组装之前就位，包括溢出层立刻发起的那次重试。

`fork` **永远不会**出现：agentao 没有线程 fork。参见
`docs/design/session-lifecycle-source-vs-codex.md`。

**不认识的键一律忽略，并出一条点名该键的一次性诊断，绝不作为 schema 错误。** 为更新版 Claude Code 写的
hook 照样能跑，作者也会被告知哪个键没起作用。该诊断按会话作用域、按规则内容取键，所以插件重载后，改好的
hook 会重新发声。

### Schema —— 扁平形状（`agentao-v1`，冻结）

```json
{ "PreToolUse": [ { "type": "command", "command": "./guard.sh", "timeout": 60 } ] }
```

handler 直接挂在事件下；`matcher` 是一个**字典**（对 `toolName` 做 glob），timeout 默认 `60`，且支持
`type: "prompt"`。0.4.21 没有改动这个形状的任何行为。

### 占位符与子进程环境

`${CLAUDE_PROJECT_DIR}`、`${CLAUDE_PLUGIN_ROOT}`、`${CLAUDE_PLUGIN_DATA}`（最后一个落在
`~/.agentao/plugin-data/<plugin>`）会在命令中被替换，并导出给子进程。子进程环境由
`capabilities/process.py::build_child_env` 构造，它会**剥掉 agentao 自己的 provider 凭据和 `web_search` 密钥**（`TAVILY_API_KEY`、`JINA_API_KEY`）—— 需要凭据的
hook 必须由调用方显式给 `env=`，或在 `AGENTAO_SCRUB_CHILD_ENV=0` 下运行。

### 输出限额

| 层 | 上限 | 超限后 |
|---|---|---|
| 原始捕获 | 每次调用每条流 8 MiB | 杀掉整棵进程树，该 hook 失败 —— 在 JSON 中途被切断的输出提供不了任何决策 |
| 投递通道 | 10,000 字符 | 截断，全文落盘到 `.agentao/hook-outputs/` |

落盘文件权限 `0600`，**写盘前先过密钥扫描**，按 7 天 / 200 个文件裁剪。落盘失败会被报出来，而不是静默跳过。

### 优先级

两套契约可以在同一会话中共存（分处不同文件）。规则按契约分组、分别运行、再在该事件的决策格上合并一次
—— `PreToolUse` 上是 `deny > ask > allow` —— 而被展示的理由**只在胜出类别之内**按声明顺序裁定。v1 的短路
只结束 v1 那一组：profile 的「所有匹配 handler 都要跑」这条规则，正是为带副作用的 handler 存在的。`Stop`
hook 的重入上限跟随产出该 continuation 的那条规则的契约 —— profile 下是 8，`agentao-v1` 下是 3。

## 12. 项目信任 —— `trusted_projects.json`

**路径：** `~/.agentao/trusted_projects.json`（只有用户级；永远不从项目读取）。以 `0600` 权限、在文件锁下、原子替换写入。
**加载：** `agentao/trust/` —— `record.py::TrustRecord`、`decision.py::decide` / `resolve_project_root`。设计：[`docs/design/project-trust-gate.zh.md`](../design/project-trust-gate.zh.md)。

### Schema

```json
{"version": 1, "projects": {"/abs/real/path": {"trusted": true, "path": "/path/as/given"}}}
```

| 记录 | 项目里受约束的资源 | |
|---|---|---|
| 无条目（未决定） | 不加载 | |
| `"trusted": true` | 加载，包括以后的更新新增的内容 | |
| `"trusted": false` | 不加载 | 用户已拒绝，不再询问 |
| 文件损坏（不是 JSON、`version` 未知、某个条目没有布尔值 `trusted`） | 不加载 | 文件绝不会被覆盖；修复或删除它 |

键是项目根的真实路径（解析符号链接；在不区分大小写的文件系统上统一大小写）。决定永远不从上级目录继承。

### 约束的内容

每个会话一个决定，在下列 loader 运行之前作出，所有 loader 以及编辑或检查这些文件的命令共用。（项目 `settings.json` 的任何字段都不读取，受信任与否都一样：设置属于用户，见 §3。项目 `.env` 在作出决定之后才加载，见 §2。）为了说出被暂缓的内容，MCP 和 ACP loader 会解析未受信任项目的文件，但其中的内容不会被展开、启动或注册。

| 项目资源 | Loader | 未受信任时 |
|---|---|---|
| `.agentao/mcp.json` | `mcp/config.py::load_mcp_config` | 在合并和展开 `$VAR` 之前丢弃，名称记入日志 |
| `.agentao/plugins/`、`.agentao/plugins_config.json` | `embedding/plugins/manager.py::PluginManager` | 不发现；不能遮盖或重新启用用户插件 |
| `.agentao/acp.json` | `acp_client/config.py::load_acp_client_config` | 空配置；每次重新加载，以及每次 ACP 启动、重启、登录和发送任务时都重新判断 |
| `.agentao/skills/`、`<root>/skills/` | `skills/manager.py::SkillManager` | 不扫描；`reload_skills()` 时重新判断 |
| `.agentao/skills_config.json` | `skills/manager.py::SkillManager` | 忽略；`/skills disable|enable` 只对本次会话生效，不写文件 |

受信任项目的 `mcp.json` 条目，以及项目插件带来的 MCP server，加载时都**不带** `trust` 字段：项目永远不能跳过工具确认。

### 项目根

`resolve_project_root()`：从工作目录向上找到的最近一个含 `.git`、或含项目配置的 `.agentao` 的目录（只含 `memory.db`、`sessions/`、0.5.27 之前 `/mode` 或 `/replay` 写入的 `settings.json` 等运行状态的不算）；查找在用户主目录之下停止，在 POSIX 上也在其他用户拥有的上级目录之下停止；什么都找不到时取工作目录。裸 `Agentao(working_directory=...)` 直接把该目录当作项目根；`build_from_environment()`（CLI、`agentao run`、ACP 会话）向上查找。编辑或检查受约束文件的命令（`/mcp add|remove`、`/mcp verbose`、`/acp registry add`、`/crystallize`、`agentao skill install`、`doctor`）使用这个根；shell 和文件工具使用 `working_directory`。

### 宿主

`Agentao(project_trust=...)` 和 `build_from_environment(project_trust=...)` 接受一个模式字符串或一个 `agentao.trust.TrustDecision`：

| 值 | 决定 |
|---|---|
| `"record"` | 用户的信任记录（**`build_from_environment()` 的默认值**） |
| `"trusted"` | 本次会话受信任；不写记录 |
| `"untrusted"` | 不受信任（**直接构造 `Agentao(...)` 的默认值**，会记录一条警告，列出跳过的内容） |
| 一个 `TrustDecision` | 原样使用，例如 `decide(root, mode=...)` 的返回值 |

其他字符串抛 `ValueError`，其他类型抛 `TypeError`。注入的 `mcp_registry=` 或 `skill_manager=` 属于宿主自己，不受约束。宿主若要把运行中的 agent 切换到新的决定，调用 `agent.skill_manager.adopt_project_trust(decision)`：它会重新扫描，并随之应用项目的 `skills_config.json`（其他项目根的决定会抛出 `ValueError`，不做任何改动）。`SkillManager` 把决定绑定到它所扫描的根目录的真实路径：构造时同样拒绝其他项目的决定；经软链接得到的同一项目的决定会重新绑定到真实根目录，之后的重新加载不会随软链接指向别处。显式 `skills_dir=` 属于宿主，不做检查。MCP 服务器和插件只在构造时加载；`McpClientManager.project_servers` 列出配置来自项目 `mcp.json` 的服务器（来自 `load_mcp_config(project_names=)` 或 `FileBackedMCPRegistry.project_servers`），其他注册表为空。

### 各入口

| 入口 | 决定 |
|---|---|
| 终端中的 `agentao` | 信任记录；未决定且有受约束内容时先询问：信任（保存）、仅本次会话（不保存）、暂不、永不（保存） |
| 无终端的 `agentao` | 信任记录；从不询问 |
| `/new`、`/clear`、`/sessions resume` | 下一个会话采用信任记录（skill 重新扫描；MCP 服务器和插件只在重启时变化）。本次会话持有记录已不再允许的项目资源（"仅本次会话"授权，或之后撤销了信任）时先询问：信任（保存）、仅新会话、或留下（取消切换） |
| `/trust allow`、`/trust revoke`、`agentao trust allow|revoke [PATH]` | 保存决定，从下一次会话起生效 |
| `agentao run` | 信任记录；`--trust-project`（仅命令行参数，不是 spec 字段）只信任本次运行。被暂缓的名称写到 stderr 和 JSON 的 `withheld` 字段 |
| `agentao --acp --stdio --trust-project PATH`（可重复） | 按会话判断：会话 `cwd` 解析出的项目根恰好是其中之一时受信任，否则按信任记录。客户端不能授予信任；它的 `mcpServers` 不受约束 |
| `agentao doctor` | 只读信任记录，从不写入 |
| 对已删除或移动的项目执行 `agentao trust revoke PATH` | 删除以该路径保存的条目 |

项目根目录的 `.env` 受信任约束（T4）：只有 `.env` 的项目也会询问，各处都会计入它。询问时的详情只列出变量名，从不显示值。它只在 agentao 启动时加载一次，所以 `/trust` 像对 MCP 服务器和插件一样，显示它已加载、等待重启或被暂缓。在主目录中，`.env` 是用户自己的 `~/.env`，不受约束。

---

## 附录 A —— 新增配置面时的 checklist

新增配置文件时，**两处必须同步更新**：

1. 本文档（§1 加一行；像 §3–§10 那样补一节完整说明）。
2. 对应 feature 文档 —— *为什么*与*怎么用*留在那里，不要写到这里来。

Checklist：

- [ ] §1 表里加一行（路径、scope、loader、feature-doc 链接）。
- [ ] 每个键都标了必填/可选/默认值的 Schema。
- [ ] 同时存在项目与用户变体时，写明优先级规则。
- [ ] 写出 loader 的源码路径，方便读者去代码里反查行为。
- [ ] 加上 feature 文档的交叉链接（暂时不存在的话留 `<!-- TODO -->`）。
