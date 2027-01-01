# 12. 非交互入口

`agentao` 不只是一套 REPL。顶层命令还支持初始化、一次性 prompt、会话恢复、ACP server 模式，以及 skill / plugin 管理。

## `agentao init` — 写 `.env`

第一次在项目里使用时，可以让向导生成 `.env`：

```bash
agentao init
```

向导会询问 provider、API key、base URL、model，然后写入：

```bash
LLM_PROVIDER=OPENAI
OPENAI_API_KEY=...
OPENAI_BASE_URL=https://api.openai.com/v1
OPENAI_MODEL=gpt-5.4
```

已有 `.env` 时会先询问是否覆盖。

## `agentao -p` / `--print` — 一次性运行

打印模式发送一个 prompt，输出回答，然后退出。

```bash
agentao -p "总结 README"
cat issue.md | agentao --print "根据下面内容生成修复计划"
```

从 0.4.x 起，`-p` 是 `agentao run --format text --prompt …` 的薄壳，两者共用下文 [`agentao run`](#agentao-run-—-自动化结构化入口) 一节里的统一退出码表。

> **升级提示（0.3.x → 0.4.x）：** 旧版 `-p` 把"达到最大工具迭代数"映射为退出码 `2`。0.4.x 起这种情况是 `4`；`2` 现在表示"用法或 spec 校验失败"。

## `agentao run` — 自动化结构化入口

`agentao run` 是面向自动化的稳定面：把结构化 spec（来自 stdin 或 `--spec`）与显式 CLI 覆盖合并，跑一个 Agentao turn，输出机器可读的结果。

```bash
# spec 从 stdin 进入
agentao run --format json < task.yaml

# spec 从文件进入，并用 flag 覆盖
agentao run --spec .agentao/tasks/review.yaml --model gpt-5.5 --format json

# 不写 spec 文件，直接给 prompt
agentao run --prompt "总结当前目录" --format json
```

`--spec` 与管道 stdin 互斥，同时给会以退出码 `2` 失败。

**项目信任。** 运行按你已保存的[项目信任](/zh/cli/10-config-reference#project-trust)决定执行，从不询问。在你尚未信任的项目里，它的 MCP 服务器、插件、ACP 服务器和 skill 被暂缓：运行会在 stderr、`warnings` 和 `withheld` 中列出它们，然后在没有它们的情况下继续（只由项目提供的 `skills:` 条目因此会作为缺失的 skill 以 `2` 退出）。`--trust-project` 只对本次运行信任项目，不保存任何内容。它只能在命令行上给出：spec 文件可能就放在它要信任的仓库里，所以不能设置它。

**插件。** 运行像交互式 CLI 一样加载插件。不带 hook 的插件自身失败（skill 或 agent 无法加载）时整体跳过，运行继续；MCP 服务器名称已被占用只丢弃该插件的服务器。带 hook 的插件中有 skill 或 agent 无法加载（#761），或其 hooks 文件整体失败（#760），按加载器出错的方式结束运行。如果插件加载器抛出异常，运行在任何回合和 `SessionStart` 之前结束，退出码为 `1`，错误类型为 `runtime_error`，message 以 `plugin load failed:` 开头（0.5.28，#757）。继续运行会留下只加载了一半的插件，它的 skill 会在没有 hook 的情况下运行。

### M0 spec 结构

```yaml
prompt: string                 # 必填（或用 --prompt 传入）。可模板化。
instructions: string           # 追加到 system prompt。可模板化。`.strip()` 后非空时
                               # 经 Agentao(project_instructions=…) 注入，并跳过
                               # AGENTAO.md 的磁盘读取。
parameters:                    # spec 级 --param 替换所用的类型化参数槽
  - name: string               # ASCII 标识符；不能是 Jinja 保留名
    required: boolean          # 默认 false；与 `default` 互斥
    default: string            # v1 仅支持字符串；若有 `choices` 必须在其中
    choices: [string]          # 可选枚举
cwd: string                    # 这次 run 的工作目录
model: string                  # 覆盖环境里的 LLM model
base_url: string               # 覆盖环境里的 base URL
permission_mode: read-only | workspace-write | full-access | plan
interaction_policy: reject | deny   # 默认 reject；见下文
max_denials: int               # 仅 deny；默认 5
permissions:
  allow:
    - tool: string             # glob — 与 ~/.agentao/permissions.json 同语法
      args: { ... }            # 可选参数模式
      domain:                  # 可选 URL/domain 匹配
        url_arg: string
        allowlist: [string]
        blocklist: [string]
  deny:
    - tool: string
      args: { ... }
      domain: { ... }
max_iterations: int            # 默认 100
skills: [string]               # 在自动发现的激活 skills 之上追加
thinking: string               # 思考深度（0.5.15）：minimal | low | medium
                               # | high、模型接受的其他档位，或 "off"
replay: boolean                # 这次 run 启用 ReplayManager
memory: boolean                # 默认 true；false 表示不用长期记忆（0.6.1）
read_paths: [string]           # 仅 read-only 模式：文件工具可读的范围（0.6.4）；
                               # 不写 = 不限制，[] = 全部禁止
output:
  format: text | json
```

`extra="forbid"` —— 未知 spec 字段会以退出码 `2` 失败。secrets（`api_key`）**绝不**在 spec 里接收，必须留在环境变量或宿主注入的 client 里。

CLI flag 只在用户**显式**提供时才覆盖 spec 值，argparse 默认值不会抹掉 spec 字段。

#### 思考深度（`thinking`、`--thinking`）

`thinking`（或 `--thinking LEVEL`，后者优先于 spec）设置思考深度，与交互式的 `/thinking` 是同一个设置。Agentao 把档位写进该线路读取的请求字段：

| 线路 | 请求字段 | 档位 |
|---|---|---|
| `openai-completions` | `reasoning_effort` | `minimal`、`low`、`medium`、`high`。其他单个词原样发送，由 provider 校验 |
| `anthropic-messages` | `output_config.effort` | `low`、`medium`、`high`、`xhigh`、`max`。其他词在发出任何请求前以退出码 `2` 失败 |
| `openai-responses` | `reasoning.effort` | 同 `openai-completions` |

`off` 移除显式设置的档位（例如 `LLM_EXTRA_BODY` 设置的），恢复 provider 的默认行为。它不承诺关闭模型的推理：默认就推理的模型仍会推理。请加引号写成 `thinking: "off"`。YAML 会把裸写的 `off`、`false`、`no` 读成布尔值 `false`，spec 也把它当作 `off`。`true` 和数字会被拒绝（退出码 `2`）。加了引号的 `"false"`、`"no"` 仍是字符串，会作为档位发送。多于一个词以退出码 `2` 失败。宿主的 LLM client 没有可写入的 `extra_body` dict 时，以退出码 `1` 失败（`runtime_error`）。结果 envelope 里的 `thinking` 给出该线路读取的字段里的档位（其他线路遗留的 `reasoning_effort` 不算），无论它来自 `thinking` 还是 `LLM_EXTRA_BODY`。它不保证请求里没有另一条线路的字段：宿主在 `LLM_EXTRA_BODY` 里设置的字段会原样发送。没有设置档位时不输出该字段。没有自动恢复：模型拒绝该档位时，每个请求都会失败。其他 provider 字段仍通过 `LLM_EXTRA_BODY` 发送。

#### 长期记忆（`memory`、`--no-memory`）

运行和交互式会话一样使用[长期记忆](./6-memory)。在每种权限模式下，记忆文件和之前会话的摘要都在 system prompt 里。在 `workspace-write` 下，模型写记忆文件不需要批准；压缩成功时还会为以后的会话保存一条摘要。

如果批处理步骤不能依赖之前的运行，请传 `--no-memory`，或在 spec 里写 `memory: false`（0.6.1）。flag 优先于 spec。这时运行既不读取也不保存记忆文件和会话摘要，prompt 里不提它们，也没有规则允许写入它们。

它只关闭记忆。其他用户级配置（skill、插件、`mcp.json`、`permissions.json`、`~/.env`）仍然生效。它也不是沙箱：权限规则允许的 shell 命令仍能访问这些文件。`agentao -p` 没有这个 flag，请用 `agentao run --no-memory --prompt "..."`。

#### 读取范围（`read_paths`）

`read_paths` 限制内置文件工具（`read_file`、`list_directory`、`glob`、`search_file_content`）可以读取的范围，对主 agent 和子代理都生效（0.6.4）。适用于提问者只能看到磁盘上一部分内容的场景：

```yaml
permission_mode: read-only
read_paths:
  - wiki                       # 相对于 cwd
  - raw
  - ~/.agentao/skills/my-skill # skill 的参考文件由 read_file 读取
```

- 不写这个字段表示不限制。`[]` 表示全部禁止。空的 `read_paths:`（YAML null）或空白条目以退出码 `2` 失败。
- 必须配合 `permission_mode: read-only`；其他模式以退出码 `2` 失败，因为 shell 命令可以绕过限制。
- 按真实路径判断。指向范围外的符号链接会被拒绝。条目自身是符号链接时，放行它的目标。
- 读取范围外的文件是工具错误，模型可以继续。列目录和搜索会略去范围外的内容，匹配数也不计入。搜索仍使用 `git grep` 或 `rg`。
- 长期记忆会关闭，写了 `memory: true` 也一样。超出上下文容量的工具结果仍保存在 `.agentao/tool-outputs/`，但只有列出该目录，模型才能读回。其他运行的结果也保存在那里。

它不是沙箱。它不限制 Agentao 自身加载的内容（`AGENTAO.md`、skill、配置），也不限制 MCP 工具：在设置了 `"trust": true` 的服务器上，声明自己只读的工具仍会执行。

#### 交互策略（`interaction_policy`、`--interaction-policy`）

运行时没有人能批准需要审批的工具调用（规则判为 *ask* 的调用，例如不在只读白名单里的 shell 命令）。策略决定这个调用的结果：

| 策略 | 需要审批的调用 | `ask_user` |
|---|---|---|
| `reject`（默认） | 结束运行：`permission_required`，退出码 `3`。此前的写入留在磁盘上，但这一轮到不了收尾步骤。 | `interaction_required`，退出码 `3` |
| `deny`（0.5.16） | 不执行。模型收到一条工具结果：非交互模式下无法审批，不要重试这个调用，可以改用当前权限规则允许的替代方式。这一轮继续。 | `interaction_required`，退出码 `3`，与 `reject` 相同 |

由 MCP Skills gate 发起的确认（同意使用服务器 skill 的内容，或在 skill 已加载时执行的调用）改为返回普通的“未获批准”结果，不提供替代路径，但仍计入 `max_denials`。`deny` 只改变 *ask* 的情形。被规则或 `read-only` 模式拒绝（deny）的调用，在两种策略下都仍以 `permission_denied` 结束运行。

`max_denials`（或 `--max-denials N`，默认 `5`）给 `deny` 设上限。它累计整个运行中每一次被拒绝的调用，前台子代理的调用也计入。（运行中没有后台子代理，见下文“输出契约”。）前 `N` 次拒绝返回给模型。第 `N + 1` 次与 `reject` 一样结束运行（`permission_required`，退出码 `3`，消息中注明 `max_denials`），同一批次的其他调用被取消。`0` 让 `deny` 等同于 `reject`。不设 `interaction_policy: deny` 却设了 `max_denials` 时退出码为 `2`，负值也是。

结果的 `denials` 列出每一个被拒绝的调用（`tool_name`、`tool_call_id`，由引擎规则发起 ask 时还有 `matched_rule`），成功和失败时都有。子代理的调用记为 `[<agent>] <tool>`，带子代理自己的 `tool_call_id`，没有 `matched_rule`（它的权限事件留在子代理那里）。`tool_call_id` 是 provider 给这次调用的 id，跨轮次不保证唯一：有的 provider 在每次响应里都把调用编号为 `call_0`、`call_1`……`--format text` 下每条写一行到 stderr。**`deny` 下的退出码 `0` 表示模型给出了最终回答，不表示任务已经完成**：模型想做的某一步可能在 `denials` 里，并且没有任何回滚。把结果当作完成之前，先检查 `denials`。

### 参数与模板渲染（`--param`）

`prompt` 与 `instructions` 是 Jinja2 模板，对类型化参数值做替换。其他 spec 字段**不**做模板化（给 `permissions` 或 `skills` 加模板容易引发陷阱）。

```yaml
# .agentao/runs/review-pr.yaml
parameters:
  - name: pr_number
    required: true
  - name: depth
    default: shallow
    choices: [shallow, deep]
instructions: |
  你正在审查 PR #{{ pr_number }}。
  使用 {{ depth }} 模式：shallow = 只看表层；deep = 跨文件追踪数据流。
prompt: 审查 PR #{{ pr_number }}，专注于正确性 bug。
permission_mode: workspace-write
max_iterations: 30
```

```bash
agentao run --spec .agentao/runs/review-pr.yaml \
            --param pr_number=142 --param depth=deep
```

`--param KEY=VALUE` 可重复。只在**第一个** `=` 处切分 —— value 可以包含更多 `=`（如 `--param expr=a=b` → `expr` → `a=b`）。

**触发规则。** 当 `spec.parameters` 与 `--param` 两侧均为空时，渲染器完全不调用 —— 没声明 parameters 的 spec 里的字面 <span v-pre>`{{ }}`</span> 会**原样**透传给 LLM。当 spec 没有 `parameters` 但 CLI 传了 `--param` 时，运行退出码 `2`，确保拼写错误不会被吃掉。

**错误（一律退出码 `2` / `invalid_spec`）：**

- 缺 required 参数、未知参数、不在 choices 中。
- `--param` 形态错误（`expected KEY=VALUE`、重复 key、非标识符 key）。
- 模板里用到未声明变量（StrictUndefined）：`template uses undefined variable 'X' (declare it in spec.parameters)`。
- Jinja 渲染期抛出的其他异常（<span v-pre>`{{ 1/0 }}`</span> → `ZeroDivisionError`、缺 loader 的 `{% include %}` 等）会被捕获并报为 `template error in spec.<field>`。
- 沙箱拒绝：渲染器使用 `jinja2.sandbox.SandboxedEnvironment`，所以走属性链的逃逸（如 <span v-pre>`{{ ''.__class__.__mro__ }}`</span>）会被拒绝 —— 共享 / 不可信来源的 recipe 无法在 `permission_mode` 与工具权限生效之前访问 Python 内部。

**保留参数名。** 看起来是 ASCII 标识符、但被 Jinja 保留的名字会在 spec 校验阶段被拒：常量（`true`/`True`/`false`/`False`/`none`/`None`）、关键字（`for`/`if`/`in`/`set`/`is`/`not`/`or`/…）以及 Jinja runtime 注入的 `self` / `parent`。完整清单见 `agentao/cli/run_models.py::_JINJA_RESERVED_NAMES`。

**Instructions 优先级。** 渲染后的 `spec.instructions` 非空、且至少包含一个非空白字符时，会经 `Agentao(project_instructions=…)` 注入并跳过 `AGENTAO.md` 磁盘读取。**全空白**的输出（例如 YAML block scalar 渲染成 `"\n"`）会回落到 `AGENTAO.md`，从而保证渲染成空的模板不会静默把项目说明给抹掉。

完整设计动机 —— 包括 v1 范围、延迟落地的 `number` / `boolean` 类型，以及 goose-recipes 的对比 —— 见 [docs/design/run-spec-parameters.zh.md](https://github.com/jin-bo/agentao/blob/main/docs/design/run-spec-parameters.zh.md)。

#### 示例：审查本地改动

按你自己的审查标准，只读地审查你改了什么。`read-only` 会禁止 shell，所以这次运行没法自己调用 `git`。先把 diff 写进文件，`read_file` 仍然可以读它和改动的文件。spec 的 stdin 用来传 spec 本身，而把大 diff 放进 `--param` 可能超过命令行长度限制，所以写文件是可靠的做法。

```yaml
# .agentao/runs/review-changes.yaml
parameters:
  - name: diff_file
    default: .agentao/review.diff
prompt: |
  Review the code changes in {{ diff_file }}. Read it with read_file, and
  read the changed files where you need context. Do not change any file.
  Report correctness bugs, ordered by severity (high, medium, low). For each
  give `path:line`, the problem, the evidence, and the fix.
  If nothing needs action, reply exactly: No actionable findings.
permission_mode: read-only
max_iterations: 30
```

```bash
git diff HEAD > .agentao/review.diff      # staged + unstaged 改动
agentao run --spec .agentao/runs/review-changes.yaml
```

- **审查范围**就是文件里的内容。`git diff HEAD` 只包含已跟踪文件的改动，新文件要先 `git add -N <file>`。审查整个分支用 `git diff $(git merge-base main HEAD)`：包含 `main` 之后的提交和还没提交的改动。
- **审查标准**在 `prompt` 里，按项目需要改。这个 spec 没有设 `instructions`，所以 `AGENTAO.md` 仍然生效。
- 交互场景里，`/diff` 不经过模型就能显示同样的改动；`/plan` 允许模型自己运行只读的 `git diff` / `git log` / `git show`，所有写入仍被禁止。

### 输出契约

`--format text`：stdout 上只写最终 assistant 文本；诊断信息走 stderr。最接近老 `agentao -p` 的形态。

`--format json`：run 结束后输出一个 envelope：

```json
{
  "status": "ok",
  "session_id": "...",
  "turn_id": "...",
  "cwd": "/abs/path/to/project",
  "model": "gpt-5.5",
  "final_text": "...",
  "replay_path": ".agentao/replays/<id>.jsonl",
  "usage": {
    "prompt_tokens": 12000,
    "completion_tokens": 900,
    "total_tokens": 12900,
    "cache_read_tokens": 9500,
    "cache_creation_tokens": 0,
    "reasoning_tokens": 600
  },
  "tool_calls": 7,
  "thinking": "high",
  "denials": [],
  "warnings": [],
  "withheld": {}
}
```

`withheld`（0.5.27）按类别（`mcp_servers`、`plugins`、`acp_servers`、`skills`、`skill_settings`）列出因项目未受信任而未加载的项目资源名称。项目受信任或没有受约束的内容时为 `{}`。它从不改变 `status` 或退出码。

`usage` 是本次运行各个 LLM 请求上报用量的总和：agent 自己的调用、它的压缩摘要请求，以及——自 0.5.1 起——它委派出去的每个**前台子代理**（此前子代理的请求不计入任何地方，所以有委派的运行会少报）。**`usage` 是一份快照，在写出 envelope 的那一刻读取**，写出之后不会再修订。自 0.5.6 起，`agentao run` 完全不提供后台子代理（它的工厂传入 `bg_store=None`，schema 里没有 `run_in_background`）：这一轮结束进程就退出，而后台 worker 是 daemon 线程，会随之被截断。因此一次运行委派出去的子代理都是前台的，在写出 envelope 之前就已结束并计入。需要按子代理拆分的数字时，宿主应改读 `SubagentLifecycleEvent.usage`。`prompt_tokens` 含缓存命中的输入，而 provider 对这部分按另一个价格计费；`cache_read_tokens` 与 `cache_creation_tokens`（0.5.1）说明其中有多少 —— 它们是 `prompt_tokens` **之中**的一部分，不是额外相加的量，也不会在 `total_tokens` 里再算一次。`reasoning_tokens`（0.5.15）同样是 `completion_tokens` **之中**的一部分：模型用于思考的输出，推理模式的 provider 按输出计费但不显示。Chat Completions（`completion_tokens_details.reasoning_tokens`）和 `openai-responses`（`output_tokens_details.reasoning_tokens`）会给出它。`anthropic-messages` 上为 0，因为 `output_tokens` 已含思考部分，没有单独的计数。Agentao 只报这些量，不套任何价格。流中失败的请求按服务端当时**已上报**的量计入（0.5.2）：在 `anthropic-messages` 线路上那是完整的输入量，流的第一个事件里就给了；Chat Completions 的 usage 只在最后一个 chunk 里，流在那之前断掉就什么也加不上。一次失败的尝试和随后的重试是两个请求，都会计入。上报不等于计费 —— 请把 `usage` 当用量，不要当账单。

失败时 `final_text` 为 `null`，`error` 字段携带 `{ type, message, reason?, tool_name?, tool_call_id?, question?, matched_rule? }`。`type` 取值：`permission_required`、`permission_denied`、`interaction_required`、`max_iterations`、`runtime_error`、`invalid_spec`、`interrupted`、`empty_response`、`length_truncated`、`doom_loop`、`hook_stop`。消费方应把 envelope 视为前向兼容（多余字段直接忽略）。

下面这些 type 表示 turn 结束但没有可交回的答案，且它们的 `reason` 都携带运行时的精确分类——请基于 `reason` 分支，而不是 `message`：

| `type` | `reason` | 含义 |
|---|---|---|
| `empty_response` | `no_output` | 模型什么都没输出。 |
| `empty_response` | `reasoning_only` | 只有推理内容，没有答案正文。 |
| `length_truncated` | `length_truncated` | 输出在 token 上限处被截断——要么是工具调用的参数被截断（harness 随即中止该 turn），要么是最终答案在半句处被切断。 |
| `doom_loop` | `doom_loop` | 模型重复同一个调用，直至检测器 halt 了该 turn。 |
| `hook_stop` | `hook_stop` | 插件 hook 结束了该 turn。`PreToolUse` 与 `PostToolUse` / `PostToolUseFailure` 经由 `continue: false` 走到这里；`UserPromptSubmit` 在调用模型之前拦下或停止提示词时也走到这里。message 里带 hook 给出的原因。 |
| `runtime_error` | `llm_error` | LLM API 调用失败（provider 5xx / 限流 / 认证）且重试后仍失败；message 里带 provider 的真实报错。 |

这样拆分是刻意的：`empty_response` 表示模型什么都没说，`length_truncated` / `doom_loop` 表示 harness 停掉了一个不收敛的 turn（往往值得用更小的任务重试，而前者通常不值得），`hook_stop` 表示你自己的配置有意停止了它，`llm_error` 表示 provider 调用失败。它们的退出码均为 `1`，且这套词表是封闭的——每一个没有完整答案就结束的 turn 都会被分类，流水线绝不会在退出码 `0` 处把它读成成功。

注意：turn 可能在**执行过工具之后**以这种方式结束——模型可能已经完成了工作，只是没有做总结。同一 envelope 上的 `tool_calls` 会报告实际执行了多少次工具调用，其副作用**已经落盘**——`empty_response` 失败**不**代表工作区未被改动。

### 统一退出码（`agentao run` 与 `agentao -p` 共用）

| 退出码 | 含义 |
|--------|------|
| `0`    | 正常完成。`interaction_policy: deny` 下请检查 `denials`：退出码 `0` 不表示每个调用都执行了 |
| `1`    | 运行时错误，或 turn 没有产出答案（`runtime_error`、`empty_response`、`length_truncated`、`doom_loop`、`hook_stop`） |
| `2`    | 用法错误 / spec 校验失败 / 未知 spec 字段 |
| `3`    | 需要权限或交互（非交互环境无人审批；`deny` 下超过 `max_denials`） |
| `4`    | 达到最大工具迭代数，回答可能不完整 |
| `130`  | 被 SIGINT（Ctrl+C）中断。`error.message` 为 `interrupted (sigint)` |
| `143`  | 被 SIGTERM 终止（`kill`、systemd、容器或 CI 关停）。`error.message` 为 `interrupted (sigterm)`。0.5.23 之前退出码为 `130`。以第一个信号为准：先 Ctrl+C 再收到 SIGTERM，仍退出 `130` |

信号（0.5.23 起）：第一个 SIGINT 或 SIGTERM 在任何阶段都会取消运行，包括构建 agent、SessionStart 或 SessionEnd hook 运行期间以及写出结果时。在运行仍可取消时，它会向 stderr 写 `agentao run: cancelling; send the signal again to exit now`。turn 结束后它会写另一行提示，而且这个信号不改变已有的结果和退出码。在 turn 开始前就被取消的运行会跳过剩余的启动步骤（skill 激活、replay、SessionStart hook），不会开始 turn，并以 `130` / `143` 报告 `interrupted`，即使之后构建或某项前置检查失败也是如此。当前 turn 在下一次检查时停止，结果文档照常写出。

**第二个**信号如果在第一个之后至少 0.5 秒到达，会立即退出，并向 stderr 写 `agentao run: second signal, exiting now`。当某个工具卡住、没有响应第一个信号时使用。卡住的模型请求会被第一个信号停下，大约 0.1 秒内生效。比这更早到达的第二个信号会被视为同一次中断被投递了两次，直接忽略。终端向进程组发信号、包装层又转发一次，或者 supervisor 同时向进程组和进程本身发信号时，就会出现这种情况。这里同样以第一个信号决定退出码：Ctrl+C 之后再收到 SIGTERM，以 `130` 退出。如果结果文档已经写出，则改用结果本身的退出码退出。

立即退出有两个代价：

- **在结果写出之前退出会丢掉结果。** 不会写结果文档。要保留结果，只发一个信号并等待。
- **不做任何清理。** SessionEnd hook、replay 写盘和 `agent.close()` 都会被跳过。shell 命令运行在自己的会话里，agentao 退出时仍在运行的命令会继续运行。需要时请自行杀掉它的进程组。

完整 M0 设计 —— 合并规则、Non-goals、Post-MVP 范围（`jsonl` 事件流、`attachments`、`provider`、每次 run 的 `plugins`、session resume）—— 见 [docs/history/implementation/non-interactive-run-plan.md](https://github.com/jin-bo/agentao/blob/main/docs/history/implementation/non-interactive-run-plan.md)。

## `--resume` — 启动即恢复会话

```bash
agentao --resume
agentao --resume a1b2c3
```

不带 id 恢复最近会话；带 id 时恢复该会话；前缀只匹配一个会话时也可以。匹配多个或没有匹配时，CLI 会说明，并开始新会话。REPL 内同等命令是 `/sessions resume <id>`。

与 `--acp` 同时使用时，`--resume` 改为在**第一个 `session/new`** 上恢复——见下方 [`--acp --stdio`](#acp-stdio-—-作为-acp-server)。

## `--acp --stdio` — 作为 ACP Server

```bash
agentao --acp --stdio
agentao --acp --resume               # 第一个 session/new 恢复最近会话
agentao --acp --resume <SESSION_ID>  # 第一个 session/new 恢复指定会话
agentao --acp --stdio --trust-project ~/src/repo   # 信任这个项目根下的会话（可重复）
agentao --acp --plugin-dir ./my-plugin             # 在每个会话中额外加载这个插件（可重复）
agentao --acp --no-plugins                         # 所有会话都不加载插件
```

这会把 Agentao 作为 ACP stdio JSON-RPC server 启动，供 IDE、宿主进程或其他 agent 调用。`--stdio` 当前只在 `--acp` 下有效。加上 `--resume` 会装载一个一次性指令，由第一个 `session/new` 消费来注入并重放持久化会话（任何未命中都降级为全新会话）。见 [3.2 Agentao 作为 ACP Server → 启动时恢复会话](/zh/part-3/2-agentao-as-server#启动时恢复会话)。

每个会话按其 `cwd` 所在项目根取得[项目信任](/zh/cli/10-config-reference#project-trust)决定。`--trust-project PATH` 在本服务器进程内只信任恰好这个根目录，不保存任何内容；其他项目里的会话（包括嵌套在其中、带自己 `.git` 的项目）按已保存的决定执行。客户端不能授予信任，它自己的 `mcpServers` 不受约束。`PATH` 必须是目录，且该参数需要 `--acp`。

**插件。** 每个会话像 CLI 一样加载插件：`~/.agentao/plugins/` 中你自己的插件；项目的 `.agentao/plugins/`，仅当会话信任该项目时；以及每个 `--plugin-dir` 目录（这是你自己的选择，不受项目信任约束）。插件在 `SessionStart` 触发之前、在恢复会话重新激活 skill 之前加载，每个 hook 都拿到 ACP session id。未加载的项目插件只记日志，不向客户端发通知。`--no-plugins` 不加载任何插件；它需要 `--acp`，且不能与 `--plugin-dir` 同用。使用你自己的 `agent_factory` 构造的服务端不加载插件，除非该工厂调用 `register_plugins`（[5.7 · ACP 下的插件](/zh/part-5/7-plugin-hooks#plugins-under-acp)）。

## `--plugin-dir` — 临时加载插件

```bash
agentao --plugin-dir ./my-plugin
agentao plugin --plugin-dir ./my-plugin list
```

`--plugin-dir` 可重复。适合本地开发插件时不安装包，直接指向目录。与 `--acp` 同用时，它在每个 ACP 会话中加载该插件（见上文），且每个目录都必须存在。

## `agentao skill ...`

顶层 `skill` 子命令用于管理受管安装的 skills：

```bash
agentao skill install owner/repo[:path][@ref]
agentao skill list
agentao skill list --installed
agentao skill remove <name>
agentao skill update <name>
agentao skill update --all
```

REPL 内的 `/skills` 管“当前会话看见什么、激活什么”；顶层 `agentao skill ...` 管“磁盘上安装了什么”。

## `agentao memory import`

```bash
agentao memory import
agentao memory import --project
```

把 0.5.x 存在 SQLite 里的长期记忆复制到 Markdown 记忆文件。数据库或文件出错时退出码为 `1`。见 [6. 记忆](./6-memory#导入-0-5-x-的记忆)。

## `agentao plugin list`

```bash
agentao plugin list
agentao plugin list --json
```

这会加载插件并输出诊断，适合 CI 或发布前检查。REPL 内的 `/plugins` 是同一类诊断的交互版。

## `agentao doctor` —— 健康快照

```bash
agentao doctor
agentao doctor --json
```

把 harness 已经能给出的所有健康信号汇总到一份报告里：`.env` 的 provider 检查（只看 API key **是否存在**，绝不输出 key 值）、你的项目设置（`~/.agentao/project_settings.json`；项目的 `.agentao/settings.json` 会被指出为已忽略）、permissions、MCP、replay 配置、ACP schema 导出状态、记忆文件、插件诊断、可选依赖探测。`--json` 是给 CI / 宿主用的契约面，人类可读输出是终端默认。

输出契约：

- `{"ok": bool, "sections": {...}, "findings": [...]}`
- `ok` 为 `false` 当且仅当至少一条 finding 的 `"level": "error"`，此时退出码为 **1**。Warning（例如刚 clone 时的 "API key not set"）保持 `ok=true`、退出 **0**，不会误绊 CI。
- 每条 finding 含 `level`（`info` / `warning` / `error`）、`area`（所属 section）、可读 `message`、`source`（路径或环境变量标签）。
- Doctor 是**只读**的：不创建目录，也不创建文件。关于记忆，它报告两个 Markdown 文件和本项目的摘要文件（路径、大小、是否为符号链接）以及目录权限；不打印其中内容，也不打开任何数据库。
- 未知 flag 退出码 **2**（与 `agentao run` 一致）—— 一旦 CI 写错（如 `--jsno`）会立即报错，不会用错误参数静默 exit 0。

## `agentao config validate` —— 显式配置校验

```bash
agentao config validate
agentao config validate --json
```

`doctor` 的窄版伙伴，**只**校验用户可编辑配置：你的项目设置（`~/.agentao/project_settings.json`）、`.env` provider 变量、`permissions.json`、`mcp.json`、这些设置里的 `replay` 段、记忆文件（只看路径、大小和权限，不看内容）。插件发现刻意排除（用 `doctor` 或 `plugin list`）。

会显式报出运行时通常会**默默吞掉**的问题：

- 上述文件的 JSON 损坏 / 顶层非 object 形态；
- `LLM_TEMPERATURE` / `LLM_MAX_TOKENS` 解析失败；
- MCP 单条 server 条目非 object，或其 `env` / `headers` / `args` 含非 string（运行时 `expand_env_vars` 会抛 `TypeError`）；
- 用户级与项目级 `mcp.json` 同名碰撞（运行时会丢掉项目级条目，validate 会 warn 让你知道）；
- `ReplayConfig.from_mapping` 会静默吞掉的 replay 设置（`max_instances: 0`、非 bool 的 capture flag、未知 flag 键等）。

运行时行为**不变**——`agentao config validate` 是显式校验面。factory 仍是 best-effort，这样宿主带着可选配置坏掉时也不会被卡住启动。

两个命令都支持 `--plugin-dir DIR`（doctor 用它来发现插件），且都依赖 `[cli]` extra；缺依赖时会走标准 missing-dep 守卫并打印安装提示。

---

::: tip 真相源头
顶层参数 parser 在 [`agentao/cli/entrypoints.py:_build_parser`](https://github.com/jin-bo/agentao/blob/main/agentao/cli/entrypoints.py)。非交互 print 模式在同文件的 `run_print_mode`（薄壳，转发到 [`agentao/cli/run.py:execute`](https://github.com/jin-bo/agentao/blob/main/agentao/cli/run.py)）。Spec 模型在 [`agentao/cli/run_models.py`](https://github.com/jin-bo/agentao/blob/main/agentao/cli/run_models.py)；Jinja2 沙箱化渲染器（负责 `prompt` 与 `instructions`）在 [`agentao/cli/run_template.py`](https://github.com/jin-bo/agentao/blob/main/agentao/cli/run_template.py)。Skill / plugin 子命令在 [`agentao/cli/subcommands.py`](https://github.com/jin-bo/agentao/blob/main/agentao/cli/subcommands.py)。
:::
